import json
import re
import threading
import requests
import config
from config import GEMINI_MODEL, get_base_pool
from champion_builds import (
    EXPERT_CHAMPION_PROFILES,
    get_expert_profile,
    get_opponent_punish_window,
    get_skill_and_runes,
)
from ddragon_sync import META_BUILDS_PATCH_PATH
from history import get_champ_memory_status, get_coach_memory, get_recent_5_profile
from visual_icons import (
    build_visual_rune_matrix,
    get_champion_icon,
    get_rune_icon,
    get_shard_icon,
    get_summoner_icons,
)
from item_data import (
    compute_affordable_buy_plan,
    get_crit_item_ids,
    get_ddragon_version,
    get_item_components,
    get_item_icon_url,
    get_item_total_gold,
    get_mana_item_ids,
    get_owned_completed_item_ids,
    get_owned_tier2_boot_id,
    get_valid_items_for_archetype,
    is_trinket_item,
    map_id_for_mode,
    resolve_item,
    translate_english_item_names_in_text,
)
from champion_data import (
    AD_ASSASSIN_DIVE_CHAMPS,
    AD_ITEM_KEYWORDS,
    ADC_CHAMPS,
    AP_ASSASSIN_SKIRMISHER_CHAMPS,
    AP_ITEM_KEYWORDS,
    AP_THREAT_CHAMPS,
    AP_TANK_SUPPORT_CHAMPS,
    ARMOR_ITEM_KEYWORDS,
    ENGAGE_INITIATOR_CHAMPS,
    HEALING_CHAMPS,
    HEALING_ITEM_KEYWORDS,
    HEAVY_CC_CHAMPS,
    MR_ITEM_KEYWORDS,
    POKE_CHAMPS,
    PURE_FRONTLINE_TANK_CHAMPS,
    SUPPORT_MAGE_ENCHANTER_CHAMPS,
    SUPPORT_TANK_CHAMPS,
    TANK_CHAMPS,
    get_champion_archetype,
    get_support_subarchetype,
    infer_role_from_champ,
    is_champion_melee,
    normalize_champ_name,
)

# Caché en memoria + disco (cache/meta_builds_patch.json) que se invalida sola al cambiar de parche
_gemini_cache: dict[str, dict] = {}
_gemini_build_cache: dict[str, dict] = {}
_gemini_cp_cache: dict[str, dict] = {}
_gemini_in_flight: set[str] = set()
_gemini_lock = threading.Lock()


def _load_patch_meta_cache():
    if META_BUILDS_PATCH_PATH.exists():
        try:
            data = json.loads(META_BUILDS_PATCH_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _gemini_build_cache.update(data)
        except Exception:
            pass


def _save_patch_meta_cache():
    try:
        META_BUILDS_PATCH_PATH.parent.mkdir(parents=True, exist_ok=True)
        META_BUILDS_PATCH_PATH.write_text(
            json.dumps(_gemini_build_cache, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass


_load_patch_meta_cache()


def _count_matches(enemies: list[str], group: set[str]) -> list[str]:
    return [c for c in enemies if normalize_champ_name(c) in group]


def _request_worker_tip_async(cache_key: str, payload: dict):
    """Pide consejo corto al Cloudflare Worker (/v1/coach-tip) con datos estructurados (sin prompt libre ni clave local)."""
    worker_url = getattr(config, "WORKER_URL", "").strip().rstrip("/")
    if not worker_url:
        return
    with _gemini_lock:
        if cache_key in _gemini_cache or cache_key in _gemini_in_flight:
            return
        _gemini_in_flight.add(cache_key)

    def _worker():
        try:
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            tok = getattr(config, "WORKER_CLIENT_TOKEN", "").strip()
            if tok:
                headers["X-EloForge-Client"] = tok
            resp = requests.post(f"{worker_url}/v1/coach-tip", json=payload, headers=headers, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                tip = str(data.get("tip") or "").strip()
                if len(tip) >= 12:
                    with _gemini_lock:
                        _gemini_cache[cache_key] = {"tip": tip, "model": data.get("model", "worker")}
        except Exception:
            pass
        finally:
            with _gemini_lock:
                _gemini_in_flight.discard(cache_key)

    threading.Thread(target=_worker, daemon=True).start()


def _request_gemini_async(cache_key: str, prompt: str):
    """Llama a Gemini de forma asíncrona SOLO si GEMINI_API_KEY está configurada (nota corta)."""
    if not config.GEMINI_API_KEY:
        return

    with _gemini_lock:
        if cache_key in _gemini_cache or cache_key in _gemini_in_flight:
            return
        _gemini_in_flight.add(cache_key)

    def _worker():
        try:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{GEMINI_MODEL}:generateContent?key={config.GEMINI_API_KEY}"
            )
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 650},
            }
            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", []) or []
                non_thought = [str(p.get("text", "")).strip() for p in parts if p.get("text") and not p.get("thought")]
                text = " ".join(non_thought).strip()
                if len(text) >= 12:
                    with _gemini_lock:
                        _gemini_cache[cache_key] = {"tip": text, "model": GEMINI_MODEL}
        except Exception:
            pass
        finally:
            with _gemini_lock:
                _gemini_in_flight.discard(cache_key)

    threading.Thread(target=_worker, daemon=True).start()


def _extract_json_object(raw_text: str) -> dict | None:
    """Extrae un objeto JSON aunque venga envuelto en bloques markdown ```json ... ```."""
    if not raw_text:
        return None
    txt = raw_text.strip()
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else None
    except Exception:
        pass
    start = txt.find("{")
    end = txt.rfind("}")
    if start != -1 and end > start:
        try:
            obj = json.loads(txt[start : end + 1])
            return obj if isinstance(obj, dict) else None
        except Exception:
            return None
    return None


def _request_gemini_build_json_async(cache_key: str, prompt: str, use_grounding: bool = True):
    """
    Pide a Gemini una build completa en JSON (temp 0.2).
    Intenta primero con Google Search Grounding (tools=[{"google_search": {}}]) para consultar
    el meta real Esmeralda+/Maestro+ del parche actual; si no está disponible o da 429/400,
    hace fallback automático a JSON estricto sin Grounding.
    """
    if not config.GEMINI_API_KEY:
        return

    with _gemini_lock:
        if cache_key in _gemini_build_cache or cache_key in _gemini_in_flight:
            return
        _gemini_in_flight.add(cache_key)

    def _call_once(with_search: bool) -> dict | None:
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{GEMINI_MODEL}:generateContent?key={GEMINI_API_KEY}"
        )
        if with_search:
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "tools": [{"google_search": {}}],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 450},
            }
        else:
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.2,
                    "maxOutputTokens": 420,
                    "responseMimeType": "application/json",
                },
            }
        resp = requests.post(url, json=payload, timeout=14)
        if resp.status_code != 200:
            return None
        data = resp.json()
        raw = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
            .strip()
        )
        return _extract_json_object(raw)

    def _worker():
        try:
            parsed = _call_once(with_search=True) if use_grounding else None
            grounded = parsed is not None
            if parsed is None:
                parsed = _call_once(with_search=False)
            if not parsed:
                return
            required = ("boots", "item1", "item2", "item3", "item4", "item5")
            if all(isinstance(parsed.get(k), str) and parsed[k].strip() for k in required):
                reasons = parsed.get("reasons", [])
                if not isinstance(reasons, list):
                    reasons = []
                reasons = [str(r).strip() for r in reasons if str(r).strip()][:2]
                tip = str(parsed.get("tip", "")).strip()
                style = str(parsed.get("style", "")).strip()
                with _gemini_lock:
                    _gemini_build_cache[cache_key] = {
                        "style": style,
                        "boots": parsed["boots"].strip(),
                        "core": [parsed["item1"].strip(), parsed["item2"].strip()],
                        "situational": [
                            parsed["item3"].strip(),
                            parsed["item4"].strip(),
                            parsed["item5"].strip(),
                        ],
                        "reasons": reasons,
                        "tip": tip,
                        "grounded": grounded,
                        "model": GEMINI_MODEL,
                    }
                    _save_patch_meta_cache()
        except Exception:
            pass
        finally:
            with _gemini_lock:
                _gemini_in_flight.discard(cache_key)

    threading.Thread(target=_worker, daemon=True).start()


BAN_PRIORITY_BY_ROLE = {
    "ADC": [
        ("Nautilus", "Su R point-and-click y cadena de CC te neutralizan sin opción de kitear."),
        ("Blitzcrank", "Un solo gancho castiga errores de posicionamiento en línea y objetivos."),
        ("Draven", "Domina los trades tempranos 2v2 y snowballea la botlane con 1 kill."),
        ("Caitlyn", "Te supera en rango y presión de torre, dificultando tu farmeo limpio."),
        ("Nocturne", "Su R apaga la visión y te borra en mid-game aunque juegues atrás."),
    ],
    "Mid": [
        ("Syndra", "Te supera en rango y te desgasta fuera de línea antes de poder intercambiar."),
        ("Orianna", "Controla la oleada desde lejos y castiga cada intento de farmear."),
        ("Viktor", "Te out-rangea en línea y escala más fuerte si no logras cazarlo temprano."),
        ("Hwei", "Te empuja y pokea a distancia sin exponerse en línea."),
        ("LeBlanc", "Demasiada movilidad y presión de gank en mid-game."),
    ],
    "Support": [
        ("Morgana", "Su Escudo Negro anula cadenas de CC y frena tus iniciaciones en pelea."),
        ("Milio", "Limpia tu iniciación con su R y mantiene a su ADC fuera de rango."),
        ("Lux", "Desgasta desde muy lejos y castiga líneas cuerpo a cuerpo antes de acercarse."),
        ("Zyra", "Sus plantas bloquean skillshots y generan demasiada presión en línea."),
        ("Nautilus", "Control de masas constante en línea y teamfights."),
    ],
    "Top": [
        ("Darius", "Castiga cualquier error de oleada y snowballea Top si te atrapa."),
        ("Illaoi", "Su E te obliga a esquivar todo el tiempo y domina el 1v2 bajo torre."),
        ("Jax", "Anula autoataques con su E y te supera en duelos y splitpush."),
        ("Aatrox", "Sustain abusivo y demasiado control de línea en intercambios."),
        ("Ambessa", "Demasiada movilidad y daño sostenido en peleas largas."),
    ],
    "Jungla": [
        ("Viego", "Snowballea escaramuzas y peleas de equipo con sus resets de pasiva."),
        ("Nocturne", "Presión global con R desde nivel 6 y duelos muy fuertes en río."),
        ("Shaco", "Invade temprano y desordena rutas de jungla y líneas."),
        ("Briar", "Cura demasiado en peleas desordenadas y castiga mal posicionamiento."),
        ("Kayn", "Limpia rápido, cruza paredes y escala muy fuerte en mid-game."),
    ],
}

# Campeones altamente dependientes de voz/coordinación (penalizados en Sinergia sin Premade 5)
_COORD_DEPENDENT_CHAMPS = {
    "Kalista", "Renata Glasc", "Renata", "Taric", "Bard", "Bardo",
    "Ivern", "Kog'Maw", "Aphelios", "Ryze", "Zilean",
}


def clear_live_tip_cache() -> None:
    """Limpia la caché en memoria de consejos/builds en vivo al iniciar una nueva partida."""
    with _gemini_lock:
        _gemini_cache.clear()
        _gemini_build_cache.clear()
        _gemini_in_flight.clear()


def _resolve_draft_role(my_role: str, my_champ: str = "") -> str:
    """Mapea los 5 valores oficiales de assignedPosition (LCU) o infiere por hover si viene vacío."""
    pos = (my_role or "").strip().lower()
    mapping = {
        "top": "Top",
        "jungle": "Jungla",
        "jungla": "Jungla",
        "middle": "Mid",
        "mid": "Mid",
        "bottom": "ADC",
        "bot": "ADC",
        "adc": "ADC",
        "utility": "Support",
        "support": "Support",
        "sup": "Support",
    }
    if pos in mapping:
        return mapping[pos]
    if my_champ and my_champ != "Sin elegir":
        return infer_role_from_champ(my_champ, "")
    return "ADC"


def get_ban_recommendation(
    my_role: str,
    my_champ: str = "",
    ally_hovers: list[str] | None = None,
    banned_champs: list[str] | None = None,
    personal_matchups: list[dict] | None = None,
) -> dict:
    """
    Recomienda 1 ban principal + 1 alternativa 100% dinámico para los 5 roles:
    1) Peor rival personal en ese rol (Matchups Personales del Ciclo de Hábito, >= 2p y WR < 45%).
    2) Counter #1 real del campeón en hover (o de tu mejor campeón activo de ese rol).
    3) Fallback por rol (excluyendo SIEMPRE hovers/picks aliados y campeones ya baneados).
    """
    role = _resolve_draft_role(my_role, my_champ)
    blocked = {
        normalize_champ_name(c).lower()
        for c in (ally_hovers or []) + (banned_champs or [])
        if c and c != "Sin elegir"
    }
    clean_hover = normalize_champ_name(my_champ) if (my_champ and my_champ != "Sin elegir") else ""

    ordered_cands: list[tuple[str, str]] = []
    seen_low: set[str] = set()

    def _push(cname: str, reason: str) -> None:
        cn = normalize_champ_name(cname)
        cl = cn.lower()
        if not cn or cl in blocked or cl in seen_low or (clean_hover and cl == clean_hover.lower()):
            return
        seen_low.add(cl)
        ordered_cands.append((cn, reason))

    # 1) Peor rival personal en este rol (>= 2p y bajo WR%)
    for pm in (personal_matchups or []):
        if not isinstance(pm, dict):
            continue
        opp_name = str(pm.get("champ") or pm.get("enemy") or "").strip()
        games = int(pm.get("games", 0) or 0)
        wr = float(pm.get("wr_pct", 50.0) if pm.get("wr_pct") is not None else 50.0)
        pm_role = str(pm.get("role") or "").strip()
        if pm_role and _resolve_draft_role(pm_role, "") != role:
            continue
        if opp_name and games >= 2 and wr < 45.0:
            _push(
                opp_name,
                f"Tu peor rival personal en {role} ({int(round(wr))}% WR en {games}p): bloquearlo protege tu winrate.",
            )

    # 2) Counter #1 real del campeón en hover (o de tu mejor pick activo de ese rol)
    ref_champ = clean_hover
    if not ref_champ:
        try:
            mem = get_coach_memory()
            for hc in (mem.get("hot_pool") or []):
                hcn = normalize_champ_name(hc)
                if hcn and infer_role_from_champ(hcn, "") == role:
                    ref_champ = hcn
                    break
        except Exception:
            pass

    if ref_champ:
        try:
            entry = _lookup_champ_matchups(ref_champ, role)
            for weak_opp in (entry.get("weak") or [])[:3]:
                _push(
                    weak_opp,
                    f"Counter directo de {ref_champ} en {role}: te complica el intercambio y el control de línea.",
                )
        except Exception:
            pass

    # 3) Respaldo meta del rol
    for name, reason in BAN_PRIORITY_BY_ROLE.get(role, BAN_PRIORITY_BY_ROLE["ADC"]):
        _push(name, reason)

    if not ordered_cands:
        fallback_list = BAN_PRIORITY_BY_ROLE.get(role, BAN_PRIORITY_BY_ROLE["ADC"])
        ordered_cands = [fallback_list[0]]

    primary_ban, reason = ordered_cands[0]
    alt_ban = ordered_cands[1][0] if len(ordered_cands) > 1 else None
    voice_text = (
        f"Fase de ban en {role}: bloquea a {primary_ban} para proteger tu {ref_champ}."
        if ref_champ
        else f"Fase de ban en {role}: bloquea a {primary_ban}."
    )

    return {
        "role": role,
        "primary": primary_ban,
        "primary_icon": get_champion_icon(primary_ban),
        "alt": alt_ban,
        "reason": reason,
        "voice_text": voice_text,
    }


def _request_gemini_counterpick_async(cache_key: str, prompt: str):
    """Pide a Gemini en JSON el mejor counter fácil de jugar para autofill (Top/Jungla)."""
    if not config.GEMINI_API_KEY:
        return
    with _gemini_lock:
        if cache_key in _gemini_cp_cache or cache_key in _gemini_in_flight:
            return
        _gemini_in_flight.add(cache_key)

    def _worker():
        try:
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{GEMINI_MODEL}:generateContent?key={config.GEMINI_API_KEY}"
            )
            payload = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {
                    "temperature": 0.2,
                    "maxOutputTokens": 200,
                    "responseMimeType": "application/json",
                },
            }
            resp = requests.post(url, json=payload, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                raw = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                    .strip()
                )
                parsed = json.loads(raw)
                pick = str(parsed.get("pick", "")).strip()
                reason = str(parsed.get("reason", "")).strip()
                alt = str(parsed.get("alt", "")).strip() or None
                if pick and reason:
                    with _gemini_lock:
                        _gemini_cp_cache[cache_key] = {"pick": pick, "alt": alt, "reason": reason}
        except Exception:
            pass
        finally:
            with _gemini_lock:
                _gemini_in_flight.discard(cache_key)

    threading.Thread(target=_worker, daemon=True).start()


def analyze_ally_comp(allies: list[str] | None) -> dict:
    """
    Analiza myTeam para detectar balance de daño (Full AD / Full AP) y diferenciar
    tanque frontline resistente vs. iniciador/engage y CC real.
    """
    clean = [normalize_champ_name(a) for a in (allies or []) if a and a != "Sin elegir"]
    ap_allies = [c for c in clean if c in AP_THREAT_CHAMPS]
    ad_allies = [c for c in clean if c not in AP_THREAT_CHAMPS]
    frontline_tanks = [c for c in clean if c in PURE_FRONTLINE_TANK_CHAMPS]
    engagers = [c for c in clean if c in ENGAGE_INITIATOR_CHAMPS]
    cc_engage = [c for c in clean if c in HEAVY_CC_CHAMPS]

    needs: list[str] = []
    need_ap = False
    need_ad = False
    need_frontline = False
    has_frontline = len(frontline_tanks) > 0
    has_engage = len(engagers) > 0
    has_cc = len(cc_engage) > 0

    if len(clean) >= 2:
        if len(ap_allies) == 0:
            need_ap = True
            needs.append("Equipo Full AD → falta daño AP")
        elif len(ad_allies) == 0:
            need_ad = True
            needs.append("Equipo Full AP → falta daño AD")
        if not has_frontline and not has_engage:
            need_frontline = True
            needs.append("Sin tanque ni iniciación")
        elif not has_frontline and has_engage:
            need_frontline = True
            needs.append(f"Con iniciación ({engagers[0]}), falta tanque frontline")
        elif not has_engage and not has_cc:
            needs.append("Poco CC / iniciación")

    return {
        "allies_count": len(clean),
        "need_ap": need_ap,
        "need_ad": need_ad,
        "need_frontline": need_frontline,
        "has_frontline": has_frontline,
        "has_engage": has_engage,
        "has_cc": has_cc,
        "frontline_tanks": frontline_tanks,
        "engagers": engagers,
        "needs": needs,
        "summary": " · ".join(needs) if needs else "Composición balanceada",
    }


def champ_covers_team_need(champ: str, allies: list[str] | None) -> tuple[bool, str]:
    """Evalúa si un campeón cubre una necesidad real detectada en el equipo aliado."""
    c = normalize_champ_name(champ)
    comp = analyze_ally_comp(allies)
    if comp["need_ap"] and (c in AP_THREAT_CHAMPS or c in ("Varus", "Kai'Sa", "Kog'Maw", "Corki", "Smolder")):
        return True, "Cubre falta de daño AP"
    if comp["need_ad"] and c not in AP_THREAT_CHAMPS:
        return True, "Cubre falta de daño AD"
    if comp["need_frontline"] and (c in TANK_CHAMPS or c in SUPPORT_TANK_CHAMPS):
        return True, "Aporta frontline/engage"
    return False, ""


def _build_flex_option(
    role: str,
    comp: dict,
    unavailable: set[str],
    divers: list[str],
    tanks: list[str],
    premade_5: bool = False,
    hot_pool: set[str] | None = None,
) -> dict:
    """
    Genera la Opción Flex (Sinergia de Equipo) según el hueco detectado en myTeam y el rol.
    Sin Premade 5 (SoloQ 420 y Flexible Mixto 440): prioriza sinergia unilateral (sin exigir voz)
    y penaliza campeones dependientes de coordinación (_COORD_DEPENDENT_CHAMPS) salvo que sean Confort.
    """
    hot_set = {normalize_champ_name(h).lower() for h in (hot_pool or set()) if h}
    coord_low = {normalize_champ_name(c).lower() for c in _COORD_DEPENDENT_CHAMPS}

    def _pick(options: list[tuple[str, str]]) -> dict:
        avail = [(p, r) for p, r in options if normalize_champ_name(p).lower() not in unavailable]
        if not avail:
            avail = options
        if not premade_5:
            unilateral = [
                (p, r) for p, r in avail
                if normalize_champ_name(p).lower() not in coord_low
                or normalize_champ_name(p).lower() in hot_set
            ]
            if unilateral:
                avail = unilateral
        return {"pick": avail[0][0], "reason": avail[0][1]}

    if role == "ADC":
        if comp["need_ap"]:
            return _pick([
                ("Ziggs", "Equipo Full AD: aporta daño mágico constante y derrite torres con seguridad."),
                ("Seraphine", "Equipo Full AD: daño AP, empuje seguro y utilidad masiva con R en peleas."),
                ("Kai'Sa", "Equipo Full AD: escala daño mágico/híbrido para castigar armadura enemiga."),
                ("Varus", "Equipo Full AD: puede buildear híbrido/AP para romper armadura rival."),
            ])
        if len(divers) >= 2:
            return _pick([
                ("Xayah", f"Muy segura cuando {', '.join(divers[:2])} se lanzan encima: tu R te salva al instante."),
                ("Ezreal", "Muy seguro con su E para escapar y farmear desde lejos cuando el rival se tira encima."),
            ])
        if len(tanks) >= 2:
            opts_t = [
                ("Vayne", "Excelente contra varios tanques: hace daño verdadero con W y se defiende sola con Q y E."),
                ("Varus", "Baja tanques rápido con su W y puede iniciar peleas con su R desde lejos."),
                ("Kai'Sa", "Derrite tanques con su pasiva y tiene movilidad propia (E/R) para reposicionarse."),
                ("Kog'Maw", "Derrite tanques enemigos por % de vida máxima si tu equipo te protege."),
            ]
            if premade_5:
                opts_t = [opts_t[3], opts_t[1], opts_t[0], opts_t[2]]
            return _pick(opts_t)
        if premade_5:
            return _pick([
                ("Kalista", "Premade 5 en voz: asegura objetivos con E y lanza a tu soporte con R."),
                ("Aphelios", "Premade 5 en voz: enorme daño en peleas 5v5 protegido por tu equipo."),
                ("Caitlyn", "Presión de línea, control de objetivos con trampas (W) y gran alcance."),
            ])
        return _pick([
            ("Caitlyn", "Presión de línea, control de objetivos con trampas (W) y gran alcance."),
            ("Jhin", "Muy buena opción con tu equipo: aprovechas fácil las entradas de tus aliados desde lejos con W y R."),
        ])

    if role == "Support":
        if premade_5 and not comp["need_ap"]:
            return _pick([
                ("Renata Glasc", "Premade 5 en voz: frena entradas enemigas con R y salva aliados con W."),
                ("Taric", "Premade 5 en voz: tu R sincronizada gana peleas de equipo casi sola."),
                ("Nautilus", "Inicia peleas fácil con Q y R para jugar coordinado con tu equipo."),
            ])
        if comp["need_frontline"]:
            return _pick([
                ("Nautilus", "A tu equipo le falta alguien que aguante adelante: inicia peleas seguro con Q y R."),
                ("Braum", "Aguanta al frente y bloquea proyectiles y saltos enemigos con tu E."),
                ("Leona", "Inicia peleas con facilidad donde a tu equipo le falta un tanque."),
            ])
        if comp["need_ap"]:
            return _pick([
                ("Neeko", "Tu equipo tiene puro daño físico: aporta daño mágico e iniciación en área con E + R."),
                ("Lux", "Tu equipo tiene puro daño físico: desgaste mágico y control de zona a distancia."),
            ])
        return _pick([
            ("Milio", "Muy completo para ayudar a tu tirador: limpia control con R, cura y da rango extra."),
            ("Nami", "Curación, velocidad de movimiento y buen control de peleas con Q y R."),
        ])

    if role == "Mid":
        if comp["need_ad"]:
            return _pick([
                ("Tristana", "Equipo Full AP: aporta daño AD constante y presión de torres."),
                ("Yone", "Equipo Full AP: daño mixto/AD y gran iniciación con R."),
            ])
        if comp["need_frontline"]:
            return _pick([
                ("Galio", "Aporta frontline, taunt en área (W) y cobertura global con R."),
                ("Swain", "Frontline AP que aguanta peleas largas con R."),
            ])
        return _pick([
            ("Orianna", "Control total de zonas y sinergia de R con cualquier iniciador aliado."),
            ("Syndra", "Presión de línea y burst seguro sobre el carry rival."),
        ])

    if role == "Top":
        if comp["need_ap"]:
            return _pick([
                ("Mordekaiser", "Equipo Full AD: aporta daño AP y aísla al carry/jungla rival con R."),
                ("Malphite", "Daño mágico + frontline dura para iniciar teamfights con R."),
            ])
        if comp["need_frontline"]:
            return _pick([
                ("Ornn", "Frontline pura, engage global con R y mejora de ítems para el equipo."),
                ("Malphite", "Tanque simple y decisivo en peleas de equipo."),
            ])
        return _pick([
            ("Garen", "Pick seguro de presión lateral y ejecución limpia con R."),
            ("Dr. Mundo", "Escala en vida y absorbe todo el CC enemigo con su pasiva."),
        ])

    # Jungla
    if comp["need_ap"] or comp["need_frontline"]:
        return _pick([
            ("Amumu", "Cubre falta de AP y frontline/engage con doble Q + R."),
            ("Sejuani", "Frontline confiable y mucho CC para activar a tu equipo."),
            ("Zac", "Iniciación desde niebla de guerra y daño mágico en área."),
        ])
    return _pick([
        ("Nocturne", "Control de mapa con R desde nivel 6 y castigo a líneas adelantadas."),
        ("Vi", "Engage directo con R sobre el carry enemigo más peligroso."),
    ])


_TRUE_DAMAGE_CHAMPS = {
    "Vayne", "Fiora", "Camille", "Gwen", "Darius", "Garen", "Cho'Gath",
    "Master Yi", "Vel'Koz", "Ahri", "Sett", "Olaf", "Bel'Veth", "Smolder",
    "K'Sante", "Lillia", "Twitch", "Pyke", "Rek'Sai",
}
_HYBRID_DAMAGE_CHAMPS = {
    "Kai'Sa", "Varus", "Kog'Maw", "Corki", "Jax", "Kayle", "Katarina",
    "Shyvana", "Udyr", "Volibear", "Yone", "Ezreal", "Smolder", "Twitch",
}


def _get_known_champ_set() -> set[str]:
    """Conjunto de campeones reconocidos por EloForge (Data Dragon + perfiles locales de kit)."""
    from champion_data import FALLBACK_CHAMPION_ID_TO_NAME, load_ddragon_champions
    known = set(FALLBACK_CHAMPION_ID_TO_NAME.values())
    try:
        known |= set((load_ddragon_champions() or {}).values())
    except Exception:
        pass
    known |= AP_THREAT_CHAMPS | AP_TANK_SUPPORT_CHAMPS | AD_ASSASSIN_DIVE_CHAMPS
    known |= ADC_CHAMPS | TANK_CHAMPS | HEAVY_CC_CHAMPS | HEALING_CHAMPS | POKE_CHAMPS
    known |= _TRUE_DAMAGE_CHAMPS | _HYBRID_DAMAGE_CHAMPS
    return {normalize_champ_name(c).lower() for c in known if c}


def compute_ally_damage_mix(allies: list[str]) -> dict:
    """
    Calcula la «Distribución estimada de daño» del equipo aliado (% Físico, % Mágico, % Verdadero)
    basada en los kits base de cada campeón (sin pesos ficticios de daño verdadero).
    Si algún campeón no tiene perfil reconocido, lo marca como dato incompleto sin inventar porcentajes.
    """
    clean = [normalize_champ_name(a) for a in (allies or []) if a and a != "Sin elegir"]
    if not clean:
        return {
            "phys_pct": 0,
            "magic_pct": 0,
            "true_pct": 0,
            "unknown_pct": 0,
            "count": 0,
            "known_count": 0,
            "incomplete": False,
            "unknown_champs": [],
            "warning": "",
            "model_note": "Estimación basada en kits base (puede variar según builds en partida).",
        }

    known_set = _get_known_champ_set()
    phys_w = 0.0
    magic_w = 0.0
    true_w = 0.0
    unknown_champs: list[str] = []

    for ch in clean:
        if ch.lower() not in known_set:
            unknown_champs.append(ch)
            continue
        is_ap = (ch in AP_THREAT_CHAMPS) or (ch in AP_TANK_SUPPORT_CHAMPS)
        is_true = ch in _TRUE_DAMAGE_CHAMPS
        is_hyb = ch in _HYBRID_DAMAGE_CHAMPS
        if is_hyb:
            p, m, t = 0.58, 0.42, 0.0
        elif is_ap:
            p, m, t = 0.10, 0.90, 0.0
        else:
            p, m, t = 0.92, 0.08, 0.0
        if is_true:
            t = 0.25
            scale = 0.75
            p = round(p * scale, 4)
            m = round(m * scale, 4)
        phys_w += p
        magic_w += m
        true_w += t

    total_n = len(clean)
    known_n = total_n - len(unknown_champs)
    incomplete = len(unknown_champs) > 0

    if known_n == 0:
        return {
            "phys_pct": 0,
            "magic_pct": 0,
            "true_pct": 0,
            "unknown_pct": 100,
            "count": total_n,
            "known_count": 0,
            "incomplete": True,
            "unknown_champs": unknown_champs,
            "warning": f"Sin perfil de daño para {', '.join(unknown_champs)}",
            "model_note": "Estimación basada en kits base (puede variar según builds en partida).",
        }

    # Reparto sobre el total de aliados: si hay desconocidos, reservan su fracción sin inventar Fís/Mág/Verd
    unknown_pct = int(round((len(unknown_champs) / total_n) * 100)) if incomplete else 0
    known_budget = 100 - unknown_pct
    known_tot = max(0.001, phys_w + magic_w + true_w)
    phys_pct = int(round((phys_w / known_tot) * known_budget))
    true_pct = int(round((true_w / known_tot) * known_budget)) if true_w > 0 else 0
    magic_pct = max(0, known_budget - phys_pct - true_pct)

    warning = ""
    if incomplete:
        warning = f"Datos incompletos: sin perfil reconocido para {', '.join(unknown_champs)}"
    elif known_n >= 2:
        if phys_pct >= 74:
            warning = "Mucho daño físico — conviene sumar daño mágico"
        elif magic_pct >= 74:
            warning = "Mucho daño mágico — conviene sumar daño físico"

    return {
        "phys_pct": phys_pct,
        "magic_pct": magic_pct,
        "true_pct": true_pct,
        "unknown_pct": unknown_pct,
        "count": total_n,
        "known_count": known_n,
        "incomplete": incomplete,
        "unknown_champs": unknown_champs,
        "warning": warning,
        "model_note": "Estimación basada en kits base (puede variar según builds en partida).",
    }


def compute_dominion_with_confidence(
    games: int,
    wr_pct: float | None,
    is_manual_main: bool = False,
) -> dict:
    """
    Separa la puntuación estimada de Dominio de la confianza de la muestra (universal para los 5 roles y ambas colas).
    - 0 partidas: base neutra (55, o 60 si es main manual); techo 60 (no comprobado).
    - 1–2 partidas: ponderación progresiva (25% / 40%), techo estrictamente creciente (68 / 74); nunca S/A comprobado.
    - 3–9 partidas: ponderación media (55%–85%), techo 88.
    - ≥10 partidas: historial sólido (92%), techo 96.
    Jugar la primera partida jamás reduce el techo respecto a 0 partidas.
    """
    g = max(0, int(games or 0))
    prior = 60.0 if is_manual_main else 55.0

    if g == 0 or wr_pct is None:
        score = int(round(prior))
        return {
            "score": score,
            "tier": "none",
            "label": "Sin historial reciente",
            "games": 0,
            "proven": False,
            "verified": False,
            "ceiling": 60,
        }

    wr = max(0.0, min(100.0, float(wr_pct)))
    raw_perf = max(38.0, min(96.0, 70.0 + (wr - 50.0) * 1.5))

    if g <= 2:
        weight = 0.25 if g == 1 else 0.40
        ceiling = 68 if g == 1 else 74
        tier = "low"
        label = "Muestra baja"
        proven = False
        verified = False
    elif g <= 9:
        weight = 0.55 + (g - 3) * 0.05
        ceiling = 88
        tier = "medium"
        label = "Muestra media"
        proven = True
        verified = False
    else:
        weight = 0.92
        ceiling = 96
        tier = "high"
        label = "Historial sólido"
        proven = True
        verified = True

    blended = prior * (1.0 - weight) + raw_perf * weight
    score = int(round(max(38.0, min(float(ceiling), blended))))
    return {
        "score": score,
        "tier": tier,
        "label": label,
        "games": g,
        "proven": proven,
        "verified": verified,
        "ceiling": ceiling,
    }


def get_draft_counterpick(
    my_role: str,
    enemies: list[str],
    allies: list[str] | None = None,
    my_champ: str = "",
    banned_champs: list[str] | None = None,
    direct_opponent: str | None = None,
    allow_gemini: bool = True,
    queue_id: int | None = None,
    premade_5: bool = False,
) -> dict:
    """
    FASE 1 (antes de fijar campeón): analiza myTeam + enemigos y devuelve 2 vistas estilo iTero:
    - ⭐ Tus Mains (#1 → #N): tus campeones reales del rol ranqueados para este draft con tus stats propias.
    - ✨ Ideales del Rol: 3 mejores picks generales del rol + extras (solo si sabes jugarlos).
    """
    is_flex_queue = int(queue_id or 0) == 440
    use_premade_5 = bool(is_flex_queue and premade_5)
    queue_focus = "flex" if is_flex_queue else "solo"
    queue_focus_label = (
        "Flexible · Premade 5 (en voz)"
        if use_premade_5
        else ("Flexible · Enfoque de equipo" if is_flex_queue else "SoloQ · Enfoque individual")
    )
    clean_enemies = [normalize_champ_name(e) for e in enemies if e and e != "Sin elegir"]
    clean_allies = [normalize_champ_name(a) for a in (allies or []) if a and a != "Sin elegir"]
    my_champ_norm = normalize_champ_name(my_champ) if (my_champ and my_champ != "Sin elegir") else ""
    # Composición aliada efectiva: incluye tu propio campeón una vez elegido/preseleccionado
    # para contabilizar su iniciación, CC y daño sin bloquearlo en Tus Mains.
    effective_allies = list(clean_allies)
    if my_champ_norm and all(a.lower() != my_champ_norm.lower() for a in effective_allies):
        effective_allies.append(my_champ_norm)
    unavailable = {
        normalize_champ_name(c).lower()
        for c in (banned_champs or []) + clean_enemies + clean_allies
        if c and c != "Sin elegir"
    }
    role = _resolve_draft_role(my_role, my_champ)
    opp = normalize_champ_name(direct_opponent) if direct_opponent else None
    memory = get_coach_memory()
    hot_pool = set(memory.get("hot_pool", []))
    comp = analyze_ally_comp(effective_allies)

    # Advertencia si el jugador tiene pre-seleccionado un Pick frío (quema LP)
    cold_warning = None
    if my_champ and my_champ != "Sin elegir":
        st = get_champ_memory_status(my_champ, memory)
        if st["tier"] == "cold":
            cold_warning = f"⚠️ {my_champ} está clasificado como {st['label']} (quema LP). Considera tu Opción Segura o Flex."

    tanks = _count_matches(clean_enemies, TANK_CHAMPS)
    healers = _count_matches(clean_enemies, HEALING_CHAMPS)
    divers = _count_matches(clean_enemies, AD_ASSASSIN_DIVE_CHAMPS)
    poke = _count_matches(clean_enemies, POKE_CHAMPS)
    ap_enemies = _count_matches(clean_enemies, AP_THREAT_CHAMPS)
    ad_enemy_count = max(0, len(clean_enemies) - len(ap_enemies))
    ap_allies = _count_matches(effective_allies, AP_THREAT_CHAMPS)
    cc_allies = _count_matches(effective_allies, HEAVY_CC_CHAMPS)

    def _pick_first_available(options: list[tuple[str, str]], role_label: str) -> dict:
        # Priorizar campeones en forma (hot_pool) que estén disponibles
        avail = [(p, r) for p, r in options if normalize_champ_name(p).lower() not in unavailable]
        if not avail:
            avail = options
        hot_avail = [(p, r) for p, r in avail if normalize_champ_name(p) in hot_pool]
        ordered = hot_avail + [x for x in avail if x not in hot_avail]
        primary, reason = ordered[0]
        alt = ordered[1][0] if len(ordered) > 1 else None
        return {"role": role_label, "pick": primary, "alt": alt, "reason": reason}

    flex_opt = _build_flex_option(role, comp, unavailable, divers, tanks, premade_5=use_premade_5, hot_pool=hot_pool)

    if role == "Top":
        ad_count = max(0, len(clean_enemies) - len(ap_enemies))
        if ad_count >= 3 or len(divers) >= 2:
            safe = _pick_first_available(
                [
                    ("Malphite", "Pick seguro contra mucho daño AD; escala con armadura y gana teamfights con tu R."),
                    ("Garen", "Sustain con pasiva, limpia rápido y ejecuta fácil en autofill."),
                    ("Dr. Mundo", "Farmea seguro con Q y aguanta peleas largas."),
                ],
                "Top (Autofill)",
            )
        elif len(ap_enemies) >= 2:
            safe = _pick_first_available(
                [
                    ("Dr. Mundo", "Farmea seguro con Q, ignora CC con pasiva y aguanta fácil su daño AP."),
                    ("Garen", "Pick simple y resistente con W y sustain en línea."),
                    ("Mordekaiser", "Domina peleas 1v1 aislando al objetivo clave con tu R."),
                ],
                "Top (Autofill)",
            )
        else:
            safe = _pick_first_available(
                [
                    ("Garen", "Pick seguro y simple para autofill: sustain con pasiva, limpia rápido y ejecuta con R."),
                    ("Mordekaiser", "Fuerte en duelos contra melees y útil en peleas con tu R."),
                    ("Malphite", "Iniciación confiable con R incluso si vas atrás en línea."),
                ],
                "Top (Autofill)",
            )
    elif role == "Jungla":
        if len(cc_allies) <= 1 or len(divers) >= 1:
            safe = _pick_first_available(
                [
                    ("Amumu", "Limpieza sencilla y doble Q + R para asegurar peleas de equipo sin depender de mecánicas."),
                    ("Nocturne", "Farmea rápido hasta nivel 6 y castiga líneas adelantadas con tu R."),
                    ("Sejuani", "Frontline confiable y mucho CC para preparar peleas."),
                ],
                "Jungla (Autofill)",
            )
        else:
            safe = _pick_first_available(
                [
                    ("Nocturne", "Farmea rápido hasta nivel 6 y borra carries inmóviles con tu R."),
                    ("Amumu", "Mucho CC en área con Q y R para ganar escaramuzas."),
                ],
                "Jungla (Autofill)",
            )
    elif role == "Mid":
        vex_reason = (
            f"Tu pasiva y W cortan en seco los dashes de {', '.join(divers[:2])}."
            if divers
            else "Control de oleada y pickoffs en bot/objetivos con tu R desde nivel 6."
        )
        safe = _pick_first_available(
            [
                ("Vex", vex_reason),
                ("Neeko", "Alternativa en forma si Vex está baneada: buen empuje y engage en área con E + R."),
            ],
            "Mid",
        )
    elif role == "Support":
        if len(divers) >= 2 or (len(divers) >= 1 and len(tanks) >= 1):
            safe = _pick_first_available(
                [
                    ("Braum", f"Tu E y pasiva frenan el dive de {', '.join((divers + tanks)[:2])} y protegen a tu ADC."),
                    ("Neeko", "Alternativa con root en línea (E) y contra-engage con R."),
                ],
                "Support",
            )
        elif len(ap_allies) == 0:
            safe = _pick_first_available(
                [
                    ("Neeko", "Tu equipo necesita daño AP y presión en línea; busca E + R sobre sus carries."),
                    ("Braum", "Alternativa sólida de peel y frontline para tu ADC."),
                ],
                "Support",
            )
        else:
            safe = _pick_first_available(
                [
                    ("Neeko", "Castiga con poke y root en línea a un draft enemigo sin dive pesado."),
                    ("Braum", "Alternativa segura si necesitas proteger a tu ADC de engages."),
                ],
                "Support",
            )
    else:
        # ADC: usar Pool Activo dinámico (priorizando Ashe/Varus + cualquier ADC promovido en forma)
        adc_hot_extra = [
            (c, "Promovido a tu Pool Activo por alto rendimiento reciente en historial.")
            for c in memory.get("hot_pool", [])
            if c not in ("Ashe", "Varus") and c in ADC_CHAMPS
        ]
        if len(tanks) >= 2 or (len(tanks) >= 1 and len(healers) >= 1):
            targets = list(dict.fromkeys(tanks + healers))[:2]
            safe = _pick_first_available(
                [
                    ("Varus", f"Tu daño por % de vida (W) y anti-curación (E) derriten a {', '.join(targets)}."),
                    ("Ashe", "Alternativa de utilidad y kiteo constante con R + E."),
                    *adc_hot_extra,
                ],
                "ADC",
            )
        elif len(poke) >= 2 and len(divers) == 0:
            safe = _pick_first_available(
                [
                    ("Varus", f"Iguala el rango y responde el poke de {', '.join(poke[:2])} con Q + E."),
                    ("Ashe", "Alternativa con buen rango y control de mapa con E + R."),
                    *adc_hot_extra,
                ],
                "ADC",
            )
        elif len(cc_allies) <= 1:
            safe = _pick_first_available(
                [
                    ("Ashe", "Aporta iniciación global con R, visión con E y kiteo constante donde falta CC."),
                    ("Varus", "Alternativa con engage en área con R y gran daño en línea."),
                    *adc_hot_extra,
                ],
                "ADC",
            )
        else:
            safe = _pick_first_available(
                [
                    ("Ashe", "Máxima consistencia de kiteo y utilidad (R + E) para controlar este draft enemigo."),
                    ("Varus", "Alternativa fuerte en línea y contra tanques con W."),
                    *adc_hot_extra,
                ],
                "ADC",
            )

    # Pool ampliado por rol (100% genérico para los 5 roles) para Counter / Blind y +3 Opciones Extra
    role_meta_pools: dict[str, list[tuple[str, str, str]]] = {
        "Top": [
            ("Ornn", "Sinergia", "Frontline pura, engage global con R y mejora de ítems para tu equipo."),
            ("Malphite", "Counter", "Escala con armadura y decide teamfights con R contra daño físico."),
            ("Mordekaiser", "Counter", "Aísla al carry o jungla enemigo con R y aporta daño AP en Top."),
            ("Garen", "Main / Confort", "Sustain con pasiva, limpia oleadas rápido y ejecución limpia con R."),
            ("Aatrox", "Meta / Blind", "Blind-pick sólido con sustain en peleas y presión fuerte en línea."),
            ("Renekton", "Meta / Blind", "Prioridad temprana en línea y stun directo (W) para preparar ganks."),
            ("Shen", "Sinergia", "Presencia global con R para proteger carries y voltear escaramuzas."),
            ("Dr. Mundo", "Counter", "Ignora CC con pasiva y escala en vida contra daño mágico y poke."),
            ("Darius", "Counter", "Castiga melees en duelos largos y genera snowball en Top."),
            ("Poppy", "Counter", "Frena en seco dashes enemigos con W y saca amenazas con R."),
        ],
        "Jungla": [
            ("Amumu", "Sinergia", "Doble Q + R en área que cubre falta de frontline y CC del equipo."),
            ("Vi", "Counter", "Engage garantizado con R sobre el carry enemigo más peligroso."),
            ("Jarvan IV", "Meta / Blind", "Ganks tempranos confiables y encierro en área con R para tu comp."),
            ("Nocturne", "Meta / Blind", "Limpia rápido hasta nivel 6 y castiga líneas adelantadas con R."),
            ("Sejuani", "Sinergia", "Frontline confiable y mucho CC para activar a aliados cuerpo a cuerpo."),
            ("Poppy", "Counter", "Anula composiciones de dashes/dive con W y controla objetivos."),
            ("Viego", "Main / Confort", "Resets explosivos en escaramuzas y buen escalado en mid-game."),
            ("Zac", "Sinergia", "Iniciación desde niebla de guerra y daño mágico en área."),
            ("Volibear", "Counter", "Fuerte en duelos tempranos, dives de torre con R y aguante."),
            ("Xin Zhao", "Meta / Blind", "Presión temprana de escaramuzas y zona segura con R."),
        ],
        "Mid": [
            ("Orianna", "Meta / Blind", "Blind-pick estable con control de zona y combo de R con iniciadores."),
            ("Ahri", "Meta / Blind", "Movilidad segura con R, buen push y pickoffs con E en mid-game."),
            ("Vex", "Counter", "Tu pasiva y W cortan en seco los dashes de asesinos y divers."),
            ("Syndra", "Counter", "Presión de línea a rango y burst directo sobre el carry rival."),
            ("Galio", "Sinergia", "Frontline anti-AP con taunt en área (W) y cobertura global con R."),
            ("Neeko", "Sinergia", "Empuje sólido y engage/contra-engage decisivo en área con E + R."),
            ("Malzahar", "Counter", "Push seguro y supresión con R para frenar hipercarries o asesinos."),
            ("Viktor", "Sinergia", "Daño AP sostenido en área y control de pasillos en objetivos."),
            ("Lissandra", "Counter", "CC garantizado con W + R para congelar dives sobre tu equipo."),
            ("Yone", "Sinergia", "Aporta daño AD/mixto en Mid e iniciación en área con R."),
        ],
        "ADC": [
            ("Ashe", "Main / Confort", "Máxima consistencia de kiteo, visión con E e iniciación global con R."),
            ("Varus", "Counter", "Daño por % de vida (W) y anti-curación (E) contra tanques y heals."),
            ("Caitlyn", "Meta / Blind", "Mayor rango base para dominar línea y controlar objetivos con trampas."),
            ("Jinx", "Meta / Blind", "Escala a late game con resets de pasiva y enorme daño en área."),
            ("Xayah", "Counter", "Tu R te hace intocable ante asesinos y castiga dives con E."),
            ("Kai'Sa", "Sinergia", "Daño híbrido/AP opcional, movilidad con E y follow-up con R."),
            ("Ezreal", "Main / Confort", "Máxima seguridad con E y poke constante en líneas difíciles."),
            ("Jhin", "Sinergia", "Utilidad a distancia con W + R y gran remate en escaramuzas."),
            ("Vayne", "Counter", "Derrite composiciones con múltiples tanques gracias al daño verdadero (W)."),
            ("Tristana", "Sinergia", "Salto seguro (W), empuje rápido de torres y autoprotección con R."),
        ],
        "Support": [
            ("Braum", "Counter", "Escudo (E) y pasiva que frenan en seco dives y protegen al ADC."),
            ("Nautilus", "Meta / Blind", "Engage confiable con Q + R y enorme cadena de CC en línea."),
            ("Thresh", "Meta / Blind", "Versátil en cualquier draft: linterna (W) para salvar y Q/E para iniciar."),
            ("Lulu", "Counter", "Polimorfia (W) y R para neutralizar asesinos y potenciar a tu carry."),
            ("Milio", "Sinergia", "Limpieza de CC en área con R, rango extra y peel constante."),
            ("Neeko", "Sinergia", "Daño AP extra en bot y engage sorpresa en área con E + R."),
            ("Leona", "Sinergia", "Frontline dura e iniciación directa para castigar líneas inmóviles."),
            ("Nami", "Main / Confort", "Sustain en línea, velocidad de movimiento y contra-engage con Q + R."),
            ("Rakan", "Sinergia", "Engage rápido desde lejos con W + R y gran movilidad en equipo."),
            ("Morgana", "Counter", "Escudo Negro (E) que anula ganchos y cadenas de CC enemigas."),
        ],
    }

    safe_lower = normalize_champ_name(safe["pick"]).lower()

    role_champ_sets: dict[str, set[str]] = {
        "ADC": ADC_CHAMPS | {"Caitlyn", "Jinx", "Xayah", "Kai'Sa", "Ezreal", "Jhin", "Vayne", "Tristana", "Draven", "Nilah", "Kog'Maw", "Lucian", "Samira", "Miss Fortune", "Sivir", "Twitch", "Smolder", "Zeri", "Aphelios", "Kalista", "Corki"},
        "Support": SUPPORT_TANK_CHAMPS | {"Lulu", "Janna", "Milio", "Nami", "Soraka", "Sona", "Karma", "Yuumi", "Seraphine", "Renata Glasc", "Morgana", "Neeko", "Lux", "Brand", "Senna", "Thresh", "Rakan", "Pyke", "Braum", "Nautilus", "Leona", "Alistar", "Blitzcrank", "Taric", "Zyra", "Vel'Koz", "Xerath", "Swain", "Bard", "Poppy"},
        "Mid": AP_THREAT_CHAMPS | {"Yasuo", "Yone", "Zed", "Talon", "Akali", "Tristana", "Galio", "Vex", "Lissandra", "Malzahar", "Orianna", "Syndra", "Ahri", "Viktor", "Hwei", "Neeko", "Pantheon", "Renekton", "Sylas", "Fizz", "Katarina", "LeBlanc", "Lux", "Veigar", "Aurelion Sol", "Cassiopeia", "Taliyah", "Anivia", "Azir", "Ryze", "Vladimir", "Swain", "Kassadin"},
        "Top": TANK_CHAMPS | {"Garen", "Darius", "Aatrox", "Renekton", "Mordekaiser", "Camille", "Fiora", "Jax", "Sett", "Irelia", "Shen", "Poppy", "Dr. Mundo", "Ornn", "Malphite", "Quinn", "Vayne", "Kayle", "Yorick", "Illaoi", "Urgot", "K'Sante", "Riven", "Gangplank", "Gnar", "Jayce", "Kennen", "Rumble", "Teemo", "Volibear", "Trundle", "Nasus", "Sion", "Cho'Gath", "Tahm Kench", "Ambessa", "Aurora", "Gwen"},
        "Jungla": {"Amumu", "Vi", "Jarvan IV", "Nocturne", "Sejuani", "Poppy", "Viego", "Zac", "Volibear", "Xin Zhao", "Lee Sin", "Kayn", "Kha'Zix", "Hecarim", "Udyr", "Kindred", "Evelynn", "Lillia", "Wukong", "Rammus", "Warwick", "Master Yi", "Bel'Veth", "Briar", "Diana", "Ekko", "Elise", "Fiddlesticks", "Gragas", "Graves", "Ivern", "Karthus", "Maokai", "Nidalee", "Nunu & Willump", "Rek'Sai", "Rengar", "Shaco", "Shyvana", "Skarner", "Taliyah", "Trundle", "Pantheon"},
    }
    valid_role_champs = {normalize_champ_name(x).lower() for x in role_champ_sets.get(role, set())}

    frontline_allies = [a for a in clean_allies if a in TANK_CHAMPS or a in SUPPORT_TANK_CHAMPS]

    # Campeones realmente autosuficientes (1v9) por rol vs hipercarries inmóviles dependientes de peel
    _SELF_SUFFICIENT_1V9: dict[str, set[str]] = {
        "ADC": {"Ezreal", "Xayah", "Tristana", "Lucian", "Caitlyn", "Kai'Sa", "Vayne", "Samira", "Nilah", "Zeri", "Corki"},
        "Top": {"Fiora", "Camille", "Jax", "Aatrox", "Mordekaiser", "Gwen", "Darius", "Riven", "Ambessa", "Irelia", "Yone", "K'Sante"},
        "Jungla": {"Viego", "Graves", "Kindred", "Kha'Zix", "Lee Sin", "Ekko", "Kayn", "Bel'Veth", "Master Yi", "Nocturne", "Vi", "Xin Zhao"},
        "Mid": {"Ahri", "Akali", "LeBlanc", "Sylas", "Yone", "Yasuo", "Zed", "Fizz", "Ekko", "Aurora", "Locke", "Katarina", "Kassadin", "Tristana"},
        "Support": {"Pyke", "Senna", "Brand", "Zyra", "Lux", "Bard", "Pantheon", "Swain", "Vel'Koz", "Xerath", "Camille"},
    }
    _IMMOBILE_PEEL_DEPENDENT = {
        "Kog'Maw", "Jinx", "Aphelios", "Varus", "Ashe", "Twitch", "Miss Fortune", "Jhin", "Sivir", "Smolder",
        "Xerath", "Vel'Koz", "Orianna", "Viktor", "Syndra", "Hwei", "Lux", "Brand",
    }
    _TEAMFIGHT_WOMBO_PEEL = {
        "Ornn", "Malphite", "Shen", "Maokai", "Gnar", "Poppy",
        "Sejuani", "Amumu", "Jarvan IV", "Vi", "Zac", "Wukong",
        "Orianna", "Syndra", "Galio", "Lissandra", "Azir", "Hwei", "Viktor", "Taliyah",
        "Ashe", "Varus", "Jinx", "Sivir", "Miss Fortune", "Xayah", "Jhin",
        "Braum", "Nautilus", "Leona", "Rakan", "Lulu", "Milio", "Nami", "Thresh", "Taric", "Neeko",
    }
    self_suff_set = _SELF_SUFFICIENT_1V9.get(role, set())

    # Excluir picks marcados en Evitar (coach_memory + perfil guardado) del Top 3 de Draft
    avoid_names_lower: set[str] = {
        normalize_champ_name(c).lower()
        for c in (memory.get("cold_picks") or [])
        if c
    }
    try:
        from history import get_saved_profile_analysis as _get_saved_pa
        _pa_cold = (_get_saved_pa() or {}).get("cold_champs") or []
        for _cc in _pa_cold:
            if _cc:
                avoid_names_lower.add(normalize_champ_name(_cc).lower())
    except Exception:
        pass

    # 2) Tarjeta 👑 Carrileo Independiente (1v9 / Counter) — autosuficiencia real o Counter de línea / Escalado
    def _build_counter_option(excluded: set[str]) -> dict:
        strict_excl = excluded | avoid_names_lower
        if opp:
            opp_entry = _lookup_champ_matchups(opp, role)
            weak_cands = [
                normalize_champ_name(c)
                for c in opp_entry.get("weak", [])
                if normalize_champ_name(c).lower() not in strict_excl
                and normalize_champ_name(c).lower() != opp.lower()
                and (not valid_role_champs or normalize_champ_name(c).lower() in valid_role_champs)
            ]
            # En Flexible (440) priorizar un counter que además aporte teamfight/peel/sinergia coordinada
            # (prefiriendo uno distinto al carry egoísta 1v9 de SoloQ cuando exista);
            # en SoloQ (420) priorizar un counter autosuficiente (1v9).
            if is_flex_queue:
                for cn in weak_cands:
                    if cn in _TEAMFIGHT_WOMBO_PEEL and cn not in self_suff_set:
                        return {
                            "pick": cn,
                            "reason": f"Responde a {opp} y aporta control/sinergia en peleas coordinadas de Flexible.",
                            "is_blind": False,
                            "tag": "🤝 Respuesta de Equipo (Flexible)",
                        }
                for cn in weak_cands:
                    if cn in _TEAMFIGHT_WOMBO_PEEL:
                        return {
                            "pick": cn,
                            "reason": f"Responde a {opp} y suma control/sinergia en peleas coordinadas de Flexible.",
                            "is_blind": False,
                            "tag": "🤝 Respuesta de Equipo (Flexible)",
                        }
                # Si ninguno de weak_cands aporta teamfight/peel, priorizar una respuesta coordinada del rol
                _flex_opp_fallbacks = {
                    "Top": ["Ornn", "Shen", "Malphite", "Gnar"],
                    "Jungla": ["Sejuani", "Amumu", "Jarvan IV", "Vi"],
                    "Mid": ["Orianna", "Galio", "Lissandra", "Viktor"],
                    "ADC": ["Ashe", "Varus", "Xayah", "Jhin"],
                    "Support": ["Braum", "Rakan", "Nautilus", "Lulu"],
                }
                for fb_cn in _flex_opp_fallbacks.get(role, []):
                    fb_norm = normalize_champ_name(fb_cn)
                    if fb_norm.lower() not in strict_excl and fb_norm.lower() != opp.lower():
                        return {
                            "pick": fb_norm,
                            "reason": f"Alternativa de equipo para responder a {opp} con iniciación/peel en peleas 5v5 de Flexible.",
                            "is_blind": False,
                            "tag": "🤝 Respuesta de Equipo (Flexible)",
                        }
            for cn in weak_cands:
                if cn in self_suff_set and cn not in _IMMOBILE_PEEL_DEPENDENT:
                    return {
                        "pick": cn,
                        "reason": f"Muy fuerte contra {opp}: gana intercambios y pelea bien por su cuenta.",
                        "is_blind": False,
                        "tag": "👑 Carrileo Independiente (1v9 / Counter)",
                    }
            if weak_cands:
                cn = weak_cands[0]
                return {
                    "pick": cn,
                    "reason": f"Gran respuesta en línea contra {opp} y escala muy bien con tu equipo.",
                    "is_blind": False,
                    "tag": "🎯 Counter de línea / Escalado",
                }
        # Si no hay rival directo pero sí enemigos revelados -> pick adaptado a SoloQ (1v9) vs Flexible (equipo)
        if clean_enemies:
            if is_flex_queue:
                flex_counter_map = {
                    "ADC": [("Ashe", f"Iniciación coordinada (R) y visión (E) para castigar a {', '.join(clean_enemies[:2])} en equipo."), ("Xayah", f"Peel propio con R + E en peleas 5v5 contra {', '.join(clean_enemies[:2] )}.")],
                    "Support": [("Rakan", f"Engage coordinado en área (W+R) para castigar a {', '.join(clean_enemies[:2])}."), ("Braum", f"Escudo (E) y contra-engage para proteger la pelea 5v5 contra {', '.join(clean_enemies[:2])}.")],
                    "Mid": [("Orianna", f"Wombo-combo con R y control de zona en peleas 5v5 contra {', '.join(clean_enemies[:2])}."), ("Galio", f"R global para responder jugadas coordinadas de {', '.join(clean_enemies[:2])}.")],
                    "Top": [("Ornn", f"Frontline dura, engage global con R y mejoras de ítems para peleas 5v5."), ("Shen", f"Presión lateral + R global para empatar rotaciones coordinadas en Flexible.")],
                    "Jungla": [("Sejuani", f"Frontline + cadenas de CC coordinadas sobre {', '.join(clean_enemies[:2])}."), ("Amumu", f"Iniciación masiva en área (Q+R) para decidir peleas de objetivo en equipo.")],
                }
                for cn_raw, creason in flex_counter_map.get(role, []):
                    cn = normalize_champ_name(cn_raw)
                    if cn.lower() not in strict_excl:
                        return {
                            "pick": cn,
                            "reason": creason,
                            "is_blind": False,
                            "tag": "🤝 Respuesta de Equipo (Flexible)",
                        }
            if role == "ADC":
                cands = (
                    [("Vayne", f"Baja tanques ({', '.join(tanks[:2])}) con daño verdadero (W) y se defiende sola."), ("Kai'Sa", f"Escala contra {', '.join(tanks[:2])} con daño por % de vida y buena movilidad (E/R).")]
                    if len(tanks) >= 2
                    else (
                        [("Xayah", f"Muy segura frente a {', '.join(divers[:2])}: tu R te salva cuando se lanzan encima."), ("Ezreal", f"Muy seguro contra {', '.join(divers[:2])} gracias a su E para escapar.")]
                        if len(divers) >= 2
                        else [("Caitlyn", f"Domina la línea por alcance contra {', '.join(clean_enemies[:2])} y saca ventaja temprano."), ("Ezreal", "Muy seguro en línea y peleas gracias a su E sin depender de que te protejan.")]
                    )
                )
            elif role == "Support":
                cands = (
                    [("Braum", f"Anula por sí solo el dive de {', '.join(divers[:2])} con E + pasiva."), ("Lulu", f"Neutraliza a {', '.join(divers[:2])} con Polimorfia (W) y R.")]
                    if len(divers) >= 2
                    else [("Nautilus", f"Iniciación propia para castigar a {', '.join(clean_enemies[:2])} desde nivel 2."), ("Morgana", "Escudo Negro (E) para anular CC enemigo y controlar línea solo.")]
                )
            elif role == "Mid":
                cands = (
                    [("Vex", f"Corta en seco los dashes de {', '.join(divers[:2])} y snowball en solitario con R."), ("Lissandra", f"Congela el dive de {', '.join(divers[:2])} y decide peleas con W + R.")]
                    if len(divers) >= 2
                    else [("Ahri", f"Movilidad propia con R para presionar a {', '.join(clean_enemies[:2])} sin depender de peel."), ("Syndra", f"Presión de línea y burst individual sobre {', '.join(clean_enemies[:2])}.")]
                )
            elif role == "Top":
                cands = (
                    [("Malphite", "Escala en armadura y domina teamfights por cuenta propia contra daño AD."), ("Poppy", "Bloquea dashes enemigos con W y gana duelos cortos.")]
                    if ad_enemy_count >= 3 or len(divers) >= 2
                    else [("Mordekaiser", "Aísla 1v1 al carry o tanque rival con R sin depender del equipo."), ("Aatrox", "Sustain individual en peleas y presión dominante en línea.")]
                )
            else:
                cands = (
                    [("Poppy", f"Frena los dashes de {', '.join(divers[:2])} con W y controla objetivos solo."), ("Viego", "Carrileo individual con resets en escaramuzas y buen escalado.")]
                    if len(divers) >= 2
                    else [("Vi", f"Engage directo con R sobre {', '.join(clean_enemies[:2])} para cerrar peleas."), ("Jarvan IV", "Presión temprana de mapa y encierro en área con R.")]
                )
            for cn_raw, creason in cands:
                cn = normalize_champ_name(cn_raw)
                if cn.lower() not in strict_excl:
                    is_imm = cn in _IMMOBILE_PEEL_DEPENDENT
                    return {
                        "pick": cn,
                        "reason": creason,
                        "is_blind": False,
                        "tag": "🎯 Counter de línea / Escalado" if is_imm else "👑 Carrileo Independiente (1v9 / Counter)",
                    }
        # Sin enemigos revelados -> priorizar SIEMPRE un pick realmente autosuficiente (no inmóvil ni en Evitar)
        is_bl = not bool(clean_enemies or opp)
        pool_entries = role_meta_pools.get(role, role_meta_pools["ADC"])
        for cn_raw, ctag, creason in pool_entries:
            cn = normalize_champ_name(cn_raw)
            if cn.lower() not in strict_excl and cn in self_suff_set and cn not in _IMMOBILE_PEEL_DEPENDENT:
                return {
                    "pick": cn,
                    "reason": (
                        f"Autosuficiente como blind-pick en {role} mientras se revela el draft rival: {creason[0].lower() + creason[1:]}"
                        if is_bl
                        else creason
                    ),
                    "is_blind": is_bl,
                    "tag": "👑 Carrileo Independiente (Blind)" if is_bl else "👑 Carrileo Independiente (1v9 / Counter)",
                }
        for cn_raw, ctag, creason in pool_entries:
            cn = normalize_champ_name(cn_raw)
            if cn.lower() not in strict_excl:
                is_imm = cn in _IMMOBILE_PEEL_DEPENDENT
                return {
                    "pick": cn,
                    "reason": (
                        f"Pick sólido de blind-pick en {role} mientras se revela el draft rival: {creason[0].lower() + creason[1:]}"
                        if (is_bl and is_imm)
                        else (
                            f"Autosuficiente como blind-pick en {role} mientras se revela el draft rival: {creason[0].lower() + creason[1:]}"
                            if is_bl
                            else creason
                        )
                    ),
                    "is_blind": is_bl,
                    "tag": "🛡️ Blind Pick Sólido" if (is_bl and is_imm) else ("👑 Carrileo Independiente (Blind)" if is_bl else "👑 Carrileo Independiente (1v9 / Counter)"),
                }
        fallback_p = pool_entries[0]
        return {"pick": fallback_p[0], "reason": fallback_p[2], "is_blind": True, "tag": "👑 Carrileo Independiente (Blind)"}

    counter_opt = _build_counter_option(unavailable | {safe_lower})
    counter_lower = normalize_champ_name(counter_opt["pick"]).lower()

    # 3) Tarjeta 🤝 Sinergia de Equipo — potencia a tus aliados y cubre huecos de comp (excluye Evitar)
    used_main_2 = unavailable | avoid_names_lower | {safe_lower, counter_lower}
    if normalize_champ_name(flex_opt["pick"]).lower() in used_main_2:
        flex_opt = _build_flex_option(role, comp, used_main_2, divers, tanks, premade_5=use_premade_5, hot_pool=hot_pool)
    # Si _build_flex_option agotó sus 2 opciones por bans/colisión, tomar del pool del rol sin repetir
    if normalize_champ_name(flex_opt["pick"]).lower() in used_main_2:
        for cn_raw, ctag, creason in role_meta_pools.get(role, role_meta_pools["ADC"]):
            cn = normalize_champ_name(cn_raw)
            if cn.lower() not in used_main_2:
                flex_opt = {"pick": cn, "reason": creason}
                break

    # Enriquecimiento opcional con Gemini para Sinergia de Equipo si hay enemigos revelados
    if allow_gemini and config.GEMINI_API_KEY and clean_enemies:
        c_key = f"flex_v2:{role}:{opp or ''}:{comp['summary']}:{','.join(sorted(clean_enemies))}"
        with _gemini_lock:
            g_cp = _gemini_cp_cache.get(c_key)
        if g_cp and normalize_champ_name(g_cp["pick"]).lower() not in used_main_2:
            flex_opt = {"pick": g_cp["pick"], "reason": g_cp["reason"]}
        elif not g_cp:
            prompt = (
                f'Devuelve SOLO JSON con claves exactas "pick", "reason" (1 frase corta en español LAS). '
                f"Eres coach de LoL. Mi rol es {role}. Aliados: {', '.join(clean_allies) or 'por revelar'}. "
                f"Necesidades de mi equipo: {comp['summary']}. Rival directo: {opp or 'no revelado'}. "
                f"Enemigos: {', '.join(clean_enemies)}. "
                f"No repitas {safe['pick']} ni {counter_opt['pick']} ni uses ninguno de [{', '.join(unavailable)}]. "
                f"Recomienda 1 campeón de alta sinergia con el equipo que tape el hueco de mi comp, "
                f"explicando en 1 línea cómo potencia a mis aliados (usa Q, W, E, R o pasiva)."
            )
            _request_gemini_counterpick_async(c_key, prompt)

    # Enriquecer frases cortas de Aliados vs. Enemigos en lenguaje natural y directo
    safe_reason = safe["reason"]
    if frontline_allies and clean_enemies:
        safe_reason = f"Muy buena opción junto a {'/'.join(frontline_allies[:2])} contra {', '.join(clean_enemies[:2])}: {safe_reason[0].lower() + safe_reason[1:]}"
    elif clean_allies and opp:
        safe_reason = f"Buen equilibrio junto a {', '.join(clean_allies[:2])} contra {opp}: {safe_reason[0].lower() + safe_reason[1:]}"

    flex_reason = str(flex_opt.get("reason") or "")
    if frontline_allies and not flex_reason.lower().startswith("con "):
        flex_reason = f"Con {'/'.join(frontline_allies[:2])} adelante: {flex_reason[0].lower() + flex_reason[1:]}" if flex_reason else f"Aprovecha bien las entradas de {'/'.join(frontline_allies[:2])}."
    elif clean_allies and not any(a.lower() in flex_reason.lower() for a in clean_allies[:2]):
        flex_reason = f"Encaja muy bien con {'/'.join(clean_allies[:2])}: {flex_reason[0].lower() + flex_reason[1:]}" if flex_reason else f"Encaja muy bien con {'/'.join(clean_allies[:2])}."
    flex_opt = {**flex_opt, "reason": flex_reason}

    flex_lower = normalize_champ_name(flex_opt.get("pick", "")).lower()

    # Puntaje visual unificado (0-100 + Nota S+/S/A/B + 3 factores: Counter, Sinergia, Dominio)
    # Fuente única de verdad para ⭐ Tus Mains y ✨ Ideales del Rol (un mismo campeón siempre tiene el mismo Counter).
    opp_l_score = opp.lower() if opp else ""
    _champ_flavor_map = {
        "ashe": "aporta ralentización, visión con E e iniciación con R desde lejos",
        "lucian": "tiene intercambios explosivos en línea y movilidad con su E",
        "varus": "castiga a distancia con su Q y corta curaciones/tanques con su kit",
        "jinx": "escala con muchísimo daño en área apenas consigue una asistencia",
        "caitlyn": "domina la línea por alcance y controla objetivos con trampas",
        "ezreal": "juega muy seguro con su E y desgasta desde lejos sin exponerse",
        "xayah": "se protege sola con su R cuando los enemigos se lanzan encima",
        "kai'sa": "tiene gran movilidad (E/R) y derrite objetivos con su pasiva",
        "jhin": "acompaña jugadas desde muy lejos con su W y su R",
        "vayne": "derrite tanques con daño verdadero (W) y esquiva habilidades con Q",
        "draven": "castiga muy fuerte los primeros niveles y presiona toda la línea",
        "nilah": "castiga en peleas cuerpo a cuerpo y comparte curación/escudos en bot",
        "kog'maw": "derrite cualquier tanque enemigo por % de vida a gran distancia",
        "braum": "bloquea proyectiles con su E y frena entradas enemigas con su pasiva",
        "nautilus": "inicia peleas de forma segura con su Q y asegura objetivos con su R",
        "leona": "aguanta mucho al frente y encadena control sobre el carry rival",
        "lulu": "protege a tu carry con escudos, Polimorfia (W) y su R",
        "nami": "da curación, velocidad y frena entradas enemigas con su Q y R",
        "neeko": "sorprende en peleas en área con su E + R y aporta daño mágico",
        "thresh": "crea jugadas con su Q y rescata aliados mal posicionados con su linterna",
        "milio": "limpia control con su R, cura y da alcance extra a tu tirador",
    }

    # Leer historial del jugador estrictamente aislado al rol actual (usado tanto en Ideales como en Tus Mains)
    from history import get_player_role_champion_stats
    role_champ_stats = get_player_role_champion_stats(role, valid_role_champs=valid_role_champs)
    role_stats_by_low = {normalize_champ_name(k).lower(): v for k, v in role_champ_stats.items()}

    def _score_draft_pick(pick_name: str, kind: str = "safe") -> dict:
        pn = normalize_champ_name(pick_name)
        pl = pn.lower()
        in_hot = pn in set(memory.get("hot_pool", []))
        st_rec = role_stats_by_low.get(pl) or {}
        dom = compute_dominion_with_confidence(
            games=int(st_rec.get("games") or 0),
            wr_pct=st_rec.get("wr_pct"),
            is_manual_main=bool(st_rec.get("is_manual_main")),
        )
        mastery = dom["score"]

        # Fórmula única de Counter (basada en el matchup real contra opp + perfil del equipo rival)
        mu_sc = _lookup_champ_matchups(pn, role)
        weak_vs_sc = {normalize_champ_name(x).lower() for x in (mu_sc.get("weak") or [])}
        strong_vs_sc = {normalize_champ_name(x).lower() for x in (mu_sc.get("strong") or [])}
        is_c_win = bool(opp_l_score and opp_l_score in strong_vs_sc)
        is_c_bad = bool(opp_l_score and opp_l_score in weak_vs_sc)

        counter = 84 if len(clean_enemies) >= 2 else 77
        if is_c_win:
            counter = 92
        elif is_c_bad:
            counter = 62
        if pn in ("Varus", "Kog'Maw", "Vayne") and len(tanks) >= 2:
            counter = max(counter, 94)
        elif pn in ("Vex", "Braum", "Poppy") and len(divers) >= 2:
            counter = max(counter, 93)
        elif pn in ("Malphite", "Rammus") and ad_enemy_count >= 3:
            counter = max(counter, 95)

        synergy = 90 if (kind == "flex" and (comp.get("needs") or clean_allies)) else (83 if kind == "safe" else 78)
        if comp.get("need_ap") and pn in AP_THREAT_CHAMPS:
            synergy = 95
        elif comp.get("need_frontline") and (pn in TANK_CHAMPS or pn in SUPPORT_TANK_CHAMPS):
            synergy = 95

        # Diferenciar Nota de encaje en el draft (Counter + Sinergia) del Dominio personal:
        # Un campeón ideal sin historial (0p) puede obtener nota A/S por encaje de draft aunque su Dominio sea 55.
        has_history = dom["games"] > 0
        if is_flex_queue:
            if pn in _TEAMFIGHT_WOMBO_PEEL:
                synergy = min(98, synergy + 8)
            elif pn in self_suff_set:
                synergy = max(62, synergy - 5)
            if (not use_premade_5) and (pn in _COORD_DEPENDENT_CHAMPS) and (not in_hot):
                synergy = max(55, synergy - 14)
            elif use_premade_5 and (pn in _COORD_DEPENDENT_CHAMPS):
                synergy = min(98, synergy + 10)
            if not has_history:
                total = int(round(synergy * 0.60 + counter * 0.40)) if kind == "flex" else int(round(counter * 0.50 + synergy * 0.50))
            elif kind == "flex":
                total = int(round(synergy * 0.60 + counter * 0.22 + mastery * 0.18))
            elif kind == "counter":
                total = int(round(counter * 0.42 + synergy * 0.40 + mastery * 0.18))
            else:
                total = int(round(synergy * 0.46 + mastery * 0.28 + counter * 0.26))
        else:
            if pn in self_suff_set and pn not in _IMMOBILE_PEEL_DEPENDENT:
                counter = min(96, counter + 4)
            if (pn in _COORD_DEPENDENT_CHAMPS) and (not in_hot):
                synergy = max(52, synergy - 16)
            if not has_history:
                if kind == "counter":
                    total = int(round(counter * 0.62 + synergy * 0.38))
                elif kind == "flex":
                    total = int(round(synergy * 0.58 + counter * 0.42))
                else:
                    total = int(round(counter * 0.54 + synergy * 0.46))
            elif kind == "counter":
                total = int(round(counter * 0.50 + mastery * 0.36 + synergy * 0.14))
            elif kind == "flex":
                total = int(round(synergy * 0.38 + counter * 0.32 + mastery * 0.30))
            else:
                total = int(round(mastery * 0.46 + counter * 0.34 + synergy * 0.20))

        grade = "S+" if total >= 90 else ("S" if total >= 84 else ("A" if total >= 76 else "B"))
        stat_line_sc = st_rec.get("stat_line") or ""
        if dom["games"] == 0:
            stat_line_sc = ""
        elif dom["games"] == 1:
            stat_line_sc = "1p reciente"
        return {
            "score": total,
            "grade": grade,
            "is_counter_win": is_c_win,
            "is_counter_bad": is_c_bad,
            "dominion_confidence": dom,
            "stat_line": stat_line_sc,
            "games": dom["games"],
            "factors": [
                {"label": "Counter", "val": counter},
                {"label": "Sinergia", "val": synergy},
                {"label": "Dominio", "val": mastery, "confidence": dom["label"], "proven": dom["proven"], "verified": dom["verified"], "games": dom["games"]},
            ],
        }

    safe_sc = _score_draft_pick(safe["pick"], "safe")
    counter_sc = _score_draft_pick(counter_opt["pick"], "counter")
    flex_sc = _score_draft_pick(flex_opt.get("pick", ""), "flex")

    # 4) +3 Opciones Extra colapsables (sin repetir ninguno de los 3 principales ni baneados/pickeados)
    used_all = set(unavailable) | {safe_lower, counter_lower, flex_lower}
    extra_candidates: list[tuple[str, str, str]] = []
    # a) Campeones en forma del jugador que correspondan al rol
    for hc in memory.get("hot_pool", []):
        hcn = normalize_champ_name(hc)
        if hcn.lower() in valid_role_champs:
            extra_candidates.append((hcn, "Main / Confort", "Alto rendimiento reciente en tu historial para este rol."))
    # b) Counters adicionales contra el rival directo si existe (solo campeones válidos del rol, con razón diferenciada)
    if opp:
        opp_entry = _lookup_champ_matchups(opp, role)
        pool_reason_by_champ = {
            normalize_champ_name(cn_r).lower(): cr_r
            for cn_r, _, cr_r in role_meta_pools.get(role, role_meta_pools["ADC"])
        }
        for cname in opp_entry.get("weak", []):
            cn = normalize_champ_name(cname)
            if not valid_role_champs or cn.lower() in valid_role_champs:
                flav = _champ_flavor_map.get(cn.lower())
                if flav:
                    c_rsn = f"Fuerte contra {opp}: {flav}."
                elif cn.lower() in pool_reason_by_champ:
                    pr = pool_reason_by_champ[cn.lower()]
                    c_rsn = f"Buen cruce contra {opp} · {pr}"
                else:
                    c_rsn = f"Ventaja directa contra {opp} en fase de líneas."
                extra_candidates.append((cn, "Counter", c_rsn))
    # c) Pool curado del rol
    extra_candidates.extend(role_meta_pools.get(role, role_meta_pools["ADC"]))

    extra_options: list[dict] = []
    seen_extra: set[str] = set()
    for cn_raw, ctag, creason in extra_candidates:
        cn = normalize_champ_name(cn_raw)
        cl = cn.lower()
        if not cl or cl in used_all or cl in seen_extra:
            continue
        seen_extra.add(cl)
        kind = "counter" if "Counter" in ctag else ("safe" if "Main" in ctag else "flex")
        sc = _score_draft_pick(cn, kind)
        extra_options.append({
            "pick": cn,
            "icon": get_champion_icon(cn),
            "tag": ctag,
            "reason": creason,
            "grade": sc["grade"],
            "score": sc["score"],
        })
        if len(extra_options) >= 3:
            break

    # Fallback de seguridad si los bans/picks dejaron < 3 extras (nunca duplica los 3 principales)
    if len(extra_options) < 3:
        main_only = {safe_lower, counter_lower, flex_lower}
        for cn_raw, ctag, creason in role_meta_pools.get(role, role_meta_pools["ADC"]):
            cn = normalize_champ_name(cn_raw)
            cl = cn.lower()
            if cl in main_only or cl in seen_extra:
                continue
            seen_extra.add(cl)
            sc = _score_draft_pick(cn, "flex")
            extra_options.append({
                "pick": cn,
                "icon": get_champion_icon(cn),
                "tag": ctag,
                "reason": creason,
                "grade": sc["grade"],
                "score": sc["score"],
            })
            if len(extra_options) >= 3:
                break

    comp_meter = [
        {"label": "AD", "ok": not comp.get("need_ad", False)},
        {"label": "AP", "ok": not comp.get("need_ap", False)},
        {"label": "Frontline", "ok": comp.get("has_frontline", False) or len(effective_allies) < 2},
        {"label": "Engage", "ok": comp.get("has_engage", False) or len(effective_allies) < 2},
        {"label": "CC", "ok": len(cc_allies) >= 1 or len(effective_allies) < 2},
    ]

    ally_damage_mix = compute_ally_damage_mix(effective_allies)

    # 5) Pestaña 1 estilo iTero: ⭐ Tus Mains (#1 → #N) estrictamente aislados al rol actual
    mains_candidates: list[dict] = []
    seen_mains: set[str] = set()
    for cname, st in role_champ_stats.items():
        cn = normalize_champ_name(cname)
        cl = cn.lower()
        if not cl or cl in seen_mains:
            continue
        if cl in unavailable and cl != normalize_champ_name(my_champ).lower():
            continue
        seen_mains.add(cl)

        # Usar la misma fórmula unificada de Counter y Dominio con confianza de muestra que ✨ Ideales del Rol
        kind = "flex" if (comp.get("need_ap") and cn in AP_THREAT_CHAMPS) else "safe"
        sc = _score_draft_pick(cn, kind)
        is_counter_win = bool(sc.get("is_counter_win"))
        is_counter_bad = bool(sc.get("is_counter_bad"))
        dom_info = sc.get("dominion_confidence") or {}
        c_val = sc["factors"][0]["val"]
        s_val = sc["factors"][1]["val"]
        m_val = sc["factors"][2]["val"]

        g_cnt = int(st.get("games") or 0)
        wr_v = st.get("wr_pct")
        is_cold = (
            (cn in set(memory.get("cold_picks", [])))
            or (st.get("tier") == "cold")
            or (g_cnt >= 3 and wr_v is not None and wr_v <= 42.0)
        )

        if is_flex_queue:
            total = int(round(s_val * 0.44 + c_val * 0.28 + m_val * 0.28))
        else:
            total = int(round(m_val * 0.44 + c_val * 0.34 + s_val * 0.22))
        total = max(45, min(98, total))
        grade = "S+" if total >= 90 else ("S" if total >= 84 else ("A" if total >= 76 else "B"))

        stat_line = st.get("stat_line") or ""
        if g_cnt == 0 and st.get("is_manual_main"):
            stat_line = "Pool manual"
        elif g_cnt == 1:
            stat_line = "1p reciente"

        # Razón natural diferenciada por campeón/arquetipo (cero frases literales repetidas)
        flav = _champ_flavor_map.get(cl)
        if is_cold and wr_v is not None and g_cnt >= 3:
            m_reason = f"Vienes con {int(round(wr_v))}% WR ({g_cnt}p) aquí; hoy conviene priorizar tus opciones de arriba."
        elif is_counter_bad and opp:
            m_reason = f"Cuidado en línea contra {opp}; prioriza jugar seguro con tu rango y esperar apoyo."
        elif is_counter_win and opp:
            m_reason = (
                f"Muy buen cruce contra {opp}: {flav}."
                if flav
                else f"Muy buen cruce contra {opp}: puedes presionar la línea con comodidad."
            )
        elif comp.get("need_ap") and cn in AP_THREAT_CHAMPS:
            m_reason = "Aporta el daño mágico que le falta a tu equipo para que el rival no arme solo armadura."
        elif comp.get("need_frontline") and (cn in TANK_CHAMPS or cn in SUPPORT_TANK_CHAMPS):
            m_reason = "A tu equipo le falta aguante adelante: puedes abrir peleas y proteger a tus aliados."
        elif flav and frontline_allies:
            m_reason = f"Gran encaje con {'/'.join(frontline_allies[:2])}: {flav}."
        elif flav:
            m_reason = f"Muy sólida en {role}: {flav}."
        elif g_cnt >= 3 and wr_v is not None and wr_v >= 55:
            m_reason = f"Tu pick más confiable aquí ({int(round(wr_v))}% WR en {g_cnt}p en {role})."
        elif clean_allies:
            m_reason = f"Pick cómodo de tu pool que encaja bien junto a {', '.join(clean_allies[:2])}."
        else:
            m_reason = f"Buen pick de tu pool personal para jugar cómodo en {role}."

        mains_candidates.append({
            "pick": cn,
            "icon": get_champion_icon(cn),
            "score": total,
            "grade": grade,
            "dominion_confidence": dom_info,
            "factors": [
                {"label": "Counter", "val": c_val},
                {"label": "Sinergia", "val": s_val},
                {"label": "Dominio", "val": m_val, "confidence": dom_info.get("label", ""), "proven": bool(dom_info.get("proven")), "verified": bool(dom_info.get("verified")), "games": g_cnt},
            ],
            "stat_line": stat_line,
            "games": g_cnt,
            "wr_pct": wr_v,
            "reason": m_reason,
            "is_manual_main": bool(st.get("is_manual_main")),
            "is_cold": is_cold,
        })

    mains_candidates.sort(key=lambda x: (int(x["score"]), int(x["games"]), float(x["wr_pct"] or 0.0)), reverse=True)
    rank_labels = {1: "#1 Mejor opción", 2: "#2 Muy sólida", 3: "#3 Alternativa"}
    for idx_m, item in enumerate(mains_candidates, start=1):
        item["rank"] = idx_m
        item["tag"] = rank_labels.get(idx_m, f"#{idx_m} En tu pool")

    role_es_upper = {
        "Top": "TOP",
        "Jungla": "JUNGLA",
        "Mid": "MID",
        "ADC": "ADC",
        "Support": "SOPORTE",
    }.get(role, role.upper())
    user_mains_empty_msg = (
        f"Aún no tenemos suficiente historial tuyo en {role_es_upper}. "
        f"Revisa ✨ Ideales del Rol o agrega tus mains en ⚙️ Configuración."
        if len(mains_candidates) == 0
        else ""
    )

    extra_options.sort(key=lambda x: int(x.get("score", 0) or 0), reverse=True)

    return {
        "role": safe["role"],
        "role_es": role_es_upper,
        "queue_focus": queue_focus,
        "queue_focus_label": queue_focus_label,
        "premade_5": use_premade_5,
        "is_flex_queue": is_flex_queue,
        "pick": safe["pick"],
        "alt": safe["alt"],
        "reason": safe_reason,
        "user_mains_ranking": mains_candidates,
        "user_mains_empty_msg": user_mains_empty_msg,
        "ideals_note": "Recomendados por el draft — úsalos solo si sabes jugarlos.",
        "ally_damage_mix": ally_damage_mix,
        "safe_option": {
            "pick": safe["pick"],
            "alt": safe["alt"],
            "reason": safe_reason,
            "tag": "⚖️ Punto Medio / Segura",
            "icon": get_champion_icon(safe["pick"]),
            **safe_sc,
        },
        "counter_option": {
            **counter_opt,
            "icon": get_champion_icon(counter_opt.get("pick")),
            **counter_sc,
        },
        "flex_option": {
            **flex_opt,
            "tag": "🤝 Sinergia de Equipo",
            "icon": get_champion_icon(flex_opt.get("pick")),
            **flex_sc,
        },
        "extra_options": extra_options,
        "comp_meter": comp_meter,
        "team_needs": comp["needs"],
        "team_summary": comp["summary"],
        "cold_warning": cold_warning,
    }


# Supresiones y Levantamientos (Airborne/Knockup) NO limpiables por Purificación (Cleanse)
_SUPPRESSION_CHAMPS = {"Malzahar", "Warwick", "Skarner"}
_NON_CLEANSEABLE_CC_CHAMPS = _SUPPRESSION_CHAMPS | {
    "Vi", "Malphite", "Yasuo", "Rell", "Wukong", "Zac", "Alistar", "Sett",
    "Blitzcrank", "Lee Sin", "Jarvan IV", "Rek'Sai", "Gragas", "Poppy",
}


def _get_coherent_summoner_for_role(
    role: str,
    direct_opponent: str | None,
    cc_enemies: list[str],
    dive_enemies: list[str],
    tank_enemies: list[str],
    heal_enemies: list[str],
) -> dict:
    """Devuelve SIEMPRE un hechizo de invocador coherente con la línea real asignada."""
    opp = normalize_champ_name(direct_opponent) if direct_opponent else ""
    cleanseable_cc = [c for c in (cc_enemies or []) if normalize_champ_name(c) not in _NON_CLEANSEABLE_CC_CHAMPS]
    opp_is_cleanseable_cc = bool(opp and opp in HEAVY_CC_CHAMPS and opp not in _NON_CLEANSEABLE_CC_CHAMPS)
    if role == "Jungla":
        return {"hechizo": "Destello + Castigo", "razon": "Obligatorio para limpiar campamentos y asegurar objetivos."}
    if role == "Top":
        if opp in HEALING_CHAMPS:
            return {
                "hechizo": "Destello + Prender",
                "razon": f"Corta la curación de {opp} en duelos 1v1 tempranos.",
            }
        return {
            "hechizo": "Destello + Teletransporte",
            "razon": "Control de oleadas en Top y presión lateral para rotar a objetivos.",
        }
    if role == "Mid":
        if opp_is_cleanseable_cc or len(cleanseable_cc) >= 3:
            return {
                "hechizo": "Destello + Purificación",
                "razon": f"Limpia el CC clave de {opp if opp_is_cleanseable_cc else ', '.join(cleanseable_cc[:2])} en línea y teamfights.",
            }
        if opp in AD_ASSASSIN_DIVE_CHAMPS:
            return {
                "hechizo": "Destello + Barrera",
                "razon": f"Sobrevive el burst temprano de {opp} en Mid.",
            }
        if opp in HEALING_CHAMPS:
            return {
                "hechizo": "Destello + Prender",
                "razon": f"Presión de kill y anti-curación directa contra {opp}.",
            }
        if opp in _SUPPRESSION_CHAMPS:
            return {
                "hechizo": "Destello + Teletransporte",
                "razon": f"Purificación NO limpia la supresión de {opp} (R); usa TP para igualar su empuje y rotar.",
            }
        return {
            "hechizo": "Destello + Teletransporte",
            "razon": "Control de oleada y rotaciones a bot/objetivos.",
        }
    if role == "Support":
        if len(dive_enemies) >= 2 or opp in AD_ASSASSIN_DIVE_CHAMPS:
            return {
                "hechizo": "Destello + Extenuación",
                "razon": f"Frena el burst y dive de {', '.join(dive_enemies[:2]) or opp}.",
            }
        return {
            "hechizo": "Destello + Prender",
            "razon": "Presión de kill en nivel 2–3 y anti-curación en botlane.",
        }
    # ADC
    if len(cleanseable_cc) >= 2:
        return {
            "hechizo": "Destello + Purificación",
            "razon": f"Mucho CC duro limpiable enemigo ({', '.join(cleanseable_cc[:3])}).",
        }
    if len(tank_enemies) >= 2 and len(dive_enemies) == 0:
        return {
            "hechizo": "Destello + Fantasmal",
            "razon": "Kiteo extendido contra frontline lenta.",
        }
    return {
        "hechizo": "Destello + Barrera",
        "razon": "Protección directa en intercambios 2v2 y contra burst.",
    }


ROLE_QUESTS_2026 = {
    "ADC": {
        "badge": "🏹 Misión Bot",
        "reward": "Slot dedicado de Botas → espacio para 6º ítem + bono de oro.",
    },
    "Support": {
        "badge": "🛡️ Misión Support",
        "reward": "Pinks (40g) en slot de misión → espacio libre para tu 4º ítem completo (Solsticio/etc. + Botas + 4).",
    },
    "Mid": {
        "badge": "🔮 Misión Mid",
        "reward": "Mejora gratuita a Botas Tier 3 + Recall potenciado de 4 s.",
    },
    "Top": {
        "badge": "⚔️ Misión Top",
        "reward": "Límite Nivel 20 + bonus de XP + TP potenciado (progresa más rápido en tu carril).",
    },
    "Jungla": {
        "badge": "🌲 Misión Jungla",
        "reward": "Evolución de mascota al limpiar campamentos (tempo y daño/utilidad).",
    },
}


# Clasificación universal de resistencia y escalado (5 roles)
FRONT_BATTLE_MAGES = {"Swain", "Vladimir", "Galio", "Sylas", "Mordekaiser", "Rumble", "Gragas", "Aurelion Sol"}
ON_HIT_HYBRID_CHAMPS = {"Kai'Sa", "Kog'Maw", "Vayne", "Kalista"}
AD_CASTER_NO_CRIT_CHAMPS = {"Ezreal"}
BURST_CRIT_ADCS = {"Jhin", "Draven", "Samira", "Miss Fortune", "Caitlyn", "Lucian", "Tristana", "Graves"}
# IDs de ítems de crítico (fallback; se deriva dinámicamente desde Data Dragon vía get_crit_item_ids)
CRIT_ITEM_IDS = {
    "2512", "2523", "3031", "3032", "3033", "3036",
    "3046", "3085", "3094", "3095", "3508", "6673", "6675", "6676",
}

# Campeones con escudo propio real en su kit (elegibles para Golpe de Escudo / Shield Bash)
_SHIELD_KIT_CHAMPS = {
    "Ambessa", "Annie", "Blitzcrank", "Camille", "Diana", "Ekko", "Fiora", "Galio",
    "Garen", "Ivern", "Janna", "Jarvan IV", "K'Sante", "Kai'Sa", "Karma", "Kled",
    "Lee Sin", "Lulu", "Lux", "Malphite", "Mel", "Milio", "Mordekaiser", "Morgana",
    "Nautilus", "Neeko", "Nilah", "Orianna", "Poppy", "Rakan", "Rell", "Renata Glasc",
    "Riven", "Rumble", "Seraphine", "Sett", "Shen", "Sion", "Skarner", "Sona",
    "Tahm Kench", "Taric", "Thresh", "Udyr", "Urgot", "Vex", "Vi", "Viktor",
    "Volibear", "Yasuo", "Yone", "Yuumi",
}
_AD_SUPPORT_CHAMPS = {"Pyke", "Senna", "Pantheon", "Camille", "Ashe"}
_NON_MANA_CHAMPS_CACHE: set[str] | None = None


def _is_non_mana_champ(champ: str) -> bool:
    """Detecta desde el caché local Data Dragon (partype) si un campeón NO usa Maná."""
    global _NON_MANA_CHAMPS_CACHE
    if _NON_MANA_CHAMPS_CACHE is None:
        non_mana: set[str] = {
            "Aatrox", "Akali", "Ambessa", "Bel'Veth", "Briar", "Dr. Mundo", "Garen", "Gnar",
            "Katarina", "Kennen", "Kled", "Lee Sin", "Mordekaiser", "Rek'Sai", "Renekton",
            "Rengar", "Riven", "Rumble", "Sett", "Shen", "Shyvana", "Tryndamere", "Viego",
            "Vladimir", "Yasuo", "Yone", "Zac", "Zed",
        }
        try:
            from ddragon_sync import CHAMPION_ES_MX_PATH, read_json_cache
            raw = read_json_cache(CHAMPION_ES_MX_PATH)
            for obj in (raw.get("data", {}) if isinstance(raw, dict) else {}).values():
                pt = str(obj.get("partype", "") or "").strip().lower()
                if pt and pt not in ("maná", "mana"):
                    nm = str(obj.get("name", "") or "").strip()
                    if nm:
                        non_mana.add(nm)
                        non_mana.add(normalize_champ_name(nm))
        except Exception:
            pass
        _NON_MANA_CHAMPS_CACHE = {x.lower() for x in non_mana}
    cn = normalize_champ_name(champ)
    return bool(cn and cn.lower() in _NON_MANA_CHAMPS_CACHE)


def _sanitize_impossible_runes(runes_dict: dict, champ: str, role: str) -> dict:
    """
    Validador automático de sinergias imposibles en runas:
    1) Campeones sin maná (partype != Mana): jamás Banda de Maná / Anillo de Flujo / Presencia de Mente.
    2) Golpe de Escudo: jamás en campeones sin escudo propio en su kit (ej. Amumu, Rammus, Sejuani, Zac).
    """
    if not isinstance(runes_dict, dict):
        return runes_dict
    cn = normalize_champ_name(champ)
    non_mana = _is_non_mana_champ(cn)
    has_shield = cn in _SHIELD_KIT_CHAMPS

    def _fix_list(items: list[str]) -> list[str]:
        out: list[str] = []
        for x in items or []:
            nx = x
            if non_mana:
                if nx in ("Banda de Maná", "Anillo de Flujo de Maná"):
                    nx = "Capa del Nimbo"
                elif nx in ("Presencia de Mente", "Concentración Profunda"):
                    nx = "Triunfo"
            if nx == "Golpe de Escudo" and not has_shield:
                nx = "Fuente de Vida" if role in ("Jungla", "Support") else "Demoler"
            if nx not in out:
                out.append(nx)
        return out

    if "menores_primarias" in runes_dict:
        runes_dict["menores_primarias"] = _fix_list(list(runes_dict.get("menores_primarias") or []))
    if "menores_secundarias" in runes_dict:
        runes_dict["menores_secundarias"] = _fix_list(list(runes_dict.get("menores_secundarias") or []))
    return runes_dict


def get_durability_class(champ: str, archetype: str) -> str:
    """Clasifica al campeón en squishy_carry vs bruiser_tank_frontline vs support_utility."""
    cn = normalize_champ_name(champ)
    if archetype in ("Tanque", "Luchador AD") or cn in SUPPORT_TANK_CHAMPS or cn in FRONT_BATTLE_MAGES:
        return "bruiser_tank_frontline"
    if archetype in ("Tirador AD", "Mago AP"):
        return "squishy_carry"
    return "support_utility"


def get_champion_build_class(champ: str, archetype: str) -> str:
    """Clasifica el estilo de escalado del campeón para mantener coherencia estricta Runas <-> Build."""
    cn = normalize_champ_name(champ)
    if cn in ON_HIT_HYBRID_CHAMPS:
        return "on_hit_hybrid"
    if cn in AD_CASTER_NO_CRIT_CHAMPS:
        return "ad_caster"
    if archetype == "Tirador AD":
        return "crit_marksman"
    if archetype == "Mago AP":
        return "ap_dps" if cn in {"Cassiopeia", "Azir", "Ryze", "Brand", "Aurelion Sol", "Karthus"} else "ap_burst"
    if archetype == "Luchador AD":
        return "bruiser"
    if archetype == "Tanque":
        return "tank"
    if archetype == "Soporte":
        return "engage_support" if cn in SUPPORT_TANK_CHAMPS else "enchanter"
    return "ad_caster"


def _clean_gemini_text(raw: str) -> str:
    """Limpia espacios rotos en tokens de Gemini (ej. 'Rel oj' -> 'Reloj', 'Z honya' -> 'Zhonya')."""
    txt = re.sub(r"\s+", " ", str(raw or "")).strip()
    if not txt:
        return ""
    fixes = (
        (r"\bRel\s+oj\b", "Reloj"),
        (r"\bBot\s+as\b", "Botas"),
        (r"\bZ\s+honya\b", "Zhonya"),
        (r"\bZhon\s+ya\b", "Zhonya"),
        (r"\bB\s+anshee\b", "Banshee"),
        (r"\bBans\s+hee\b", "Banshee"),
        (r"\bM\s+ikael\b", "Mikael"),
        (r"\bMika\s+el\b", "Mikael"),
        (r"\bR\s+unaan\b", "Runaan"),
        (r"\bD\s+ominik\b", "Dominik"),
        (r"\bDomi\s+nik\b", "Dominik"),
        (r"\bS\s+erylda\b", "Serylda"),
        (r"\bY\s+oumuu\b", "Youmuu"),
        (r"\bM\s+orello\b", "Morello"),
        (r"\bL\s+iche\b", "Liche"),
        (r"\bRuker\s+no\b", "Rukerno"),
        (r"\bSol\s+ari\b", "Solari"),
        (r"\bMer\s+curio\b", "Mercurio"),
        (r"\bCimitar\s+ra\b", "Cimitarra"),
        (r"\bJak'\s+Sho\b", "Jak'Sho"),
        (r"\boleajes\b", "oleadas"),
        (r"\boleaje\b", "oleada"),
    )
    for pat, rep in fixes:
        txt = re.sub(pat, rep, txt, flags=re.IGNORECASE)
    return txt


def get_prepick_role_counters(role: str, enemies: list[str], banned: list[str] | None = None) -> dict:
    """
    Devuelve los 5 mejores counters puros del rol contra los enemigos ya revelados en Champ Select
    (independiente del champion pool del jugador). Si hay 0 enemigos, devuelve los mejores blind picks del rol.
    """
    from meta_loader import get_meta_section
    role_norm = _normalize_diag_role(role)
    role_key = {"Top": "TOP", "Jungla": "JUNGLA", "Mid": "MID", "ADC": "ADC", "Support": "SUPPORT"}.get(role_norm, "ADC")
    banned_set = {normalize_champ_name(b).lower() for b in (banned or []) if b}
    enemy_list = [normalize_champ_name(e) for e in (enemies or []) if e]
    enemy_set = {e.lower() for e in enemy_list}

    role_pools = {
        "TOP": ["Ornn", "Renekton", "Jax", "Aatrox", "Gnar", "Camille", "Mordekaiser", "Malphite", "Fiora", "Ambessa"],
        "JUNGLA": ["Viego", "Jarvan IV", "Vi", "Amumu", "Nocturne", "Sejuani", "Lee Sin", "Xin Zhao", "Lillia", "Volibear"],
        "MID": ["Orianna", "Ahri", "Syndra", "Hwei", "Viktor", "Galio", "Lissandra", "Vex", "Taliyah", "Sylas"],
        "ADC": ["Caitlyn", "Ashe", "Ezreal", "Jhin", "Xayah", "Kai'Sa", "Varus", "Tristana", "Sivir", "Miss Fortune"],
        "SUPPORT": ["Nautilus", "Thresh", "Leona", "Braum", "Lulu", "Nami", "Milio", "Rakan", "Poppy", "Karma"],
    }
    blind_picks = {
        "TOP": ["Ornn", "Renekton", "Aatrox", "Gnar", "Jax"],
        "JUNGLA": ["Jarvan IV", "Viego", "Vi", "Sejuani", "Amumu"],
        "MID": ["Orianna", "Ahri", "Syndra", "Hwei", "Viktor"],
        "ADC": ["Caitlyn", "Ashe", "Ezreal", "Jhin", "Varus"],
        "SUPPORT": ["Thresh", "Nautilus", "Nami", "Lulu", "Braum"],
    }
    counters_db = get_meta_section("champion_counters", {})
    candidates = [c for c in role_pools.get(role_key, role_pools["ADC"]) if c.lower() not in banned_set and c.lower() not in enemy_set]

    if not enemy_list:
        picks = [c for c in blind_picks.get(role_key, blind_picks["ADC"]) if c.lower() not in banned_set][:5]
        return {
            "mode": "blind",
            "title": f"Mejores Blind Picks ({_role_display_es(role_norm)})",
            "subtitle": "Sin enemigos revelados aún — picks seguros de tu rol",
            "picks": [{"name": c, "icon": get_champion_icon(c), "in_draft": False, "hits": []} for c in picks],
        }

    scored: list[tuple[int, int, str, list[str]]] = []
    for idx, cand in enumerate(candidates):
        entry = counters_db.get(f"{cand}|{role_key}") or counters_db.get(cand) or {}
        strong_vs = {normalize_champ_name(x).lower() for x in (entry.get("strong_against") or [])}
        weak_vs = {normalize_champ_name(x).lower() for x in (entry.get("weak_against") or [])}
        hits = [e for e in enemy_list if e.lower() in strong_vs]
        penalties = sum(1 for e in enemy_list if e.lower() in weak_vs)
        score = len(hits) * 3 - penalties * 2
        scored.append((score, -idx, cand, hits))
    scored.sort(reverse=True)
    top5 = scored[:5]
    return {
        "mode": "counter",
        "title": f"Counters puros de {_role_display_es(role_norm)} vs. Draft Rival",
        "subtitle": f"Mejores respuestas puras del rol contra {', '.join(enemy_list[:3])}",
        "picks": [
            {"name": c, "icon": get_champion_icon(c), "in_draft": bool(hits), "hits": hits}
            for _, _, c, hits in top5
        ],
    }


_FRONTLINE_JUGGERNAUTS = {
    "Sion", "Garen", "Pantheon", "Darius", "Mordekaiser", "Sett", "Volibear", "Aatrox",
    "Cho'Gath", "Dr. Mundo", "Tahm Kench", "Ornn", "Shen", "Malphite", "Nasus", "Urgot",
    "Illaoi", "K'Sante", "Swain", "Jarvan IV", "Vi", "Xin Zhao", "Warwick", "Sejuani",
    "Zac", "Amumu", "Leona", "Nautilus", "Alistar", "Braum", "Rell", "Maokai", "Poppy",
    "Galio", "Udyr", "Skarner", "Trundle", "Renekton", "Olaf", "Briar", "Hecarim",
    "Ambessa", "Rammus", "Gragas", "Nunu & Willump", "Yorick", "Gnar", "Kled", "Wukong",
    "Taric", "Thresh", "Blitzcrank",
}


def detect_enemy_comp_profile(
    clean_enemies: list[str],
    tanks: list[str],
    divers: list[str],
    poke: list[str],
    ap_enemies: list[str],
) -> dict:
    """Lectura realista del equipo enemigo: tank_frontline | burst_squishy | heavy_poke | sustained_dps."""
    frontline = list(dict.fromkeys(
        list(tanks or []) + [e for e in (clean_enemies or []) if e in _FRONTLINE_JUGGERNAUTS]
    ))
    if len(frontline) >= 2:
        return {
            "id": "tank_frontline",
            "label": "Frontline / Tanques",
            "detail": f"Múltiples frontline/colosos ({', '.join(frontline[:3])}): prioriza Corte (+8% daño > 60% HP) + DPS sostenido y % penetración.",
        }
    if len(frontline) <= 1 and (len(divers) >= 2 or (len(divers) >= 1 and len(ap_enemies) >= 2)):
        threats = list(dict.fromkeys(divers + ap_enemies))[:2]
        return {
            "id": "burst_squishy",
            "label": "Burst / Objetivos blandos",
            "detail": f"Alto burst sobre blandos ({', '.join(threats)}): prioriza Golpe de Gracia + Valor y 1er ítem de impacto.",
        }
    if len(poke) >= 2:
        return {
            "id": "heavy_poke",
            "label": "Poke a distancia",
            "detail": f"Mucho desgaste ({', '.join(poke[:2])}): prioriza sustain en runas (Galletas/Segundo Aire) y Grebas Glotonas.",
        }
    return {
        "id": "sustained_dps",
        "label": "Comp equilibrada / DPS",
        "detail": "Composición balanceada: sigue tu núcleo de mayor sinergia con tus runas principales.",
    }


def get_role_quest_2026(role: str, game_mode: str = "CLASSIC") -> dict | None:
    if (game_mode or "CLASSIC").upper() != "CLASSIC":
        return None
    r_low = str(role or "").strip().lower()
    role_map = {
        "top": "Top",
        "jungle": "Jungla",
        "jungla": "Jungla",
        "jg": "Jungla",
        "middle": "Mid",
        "mid": "Mid",
        "bottom": "ADC",
        "bot": "ADC",
        "adc": "ADC",
        "utility": "Support",
        "support": "Support",
        "soporte": "Support",
        "sup": "Support",
    }
    norm = role_map.get(r_low, role)
    return ROLE_QUESTS_2026.get(norm)


def get_champ_select_advice(
    my_champ: str,
    my_role: str,
    enemies: list[str],
    allies: list[str] | None = None,
    direct_opponent: str | None = None,
    allow_gemini: bool = True,
    game_mode: str = "CLASSIC",
) -> dict:
    """FASE 1: Runas exactas, hechizo coherente con la línea y plan Lvl 1-3 adaptado al rival directo."""
    champ = normalize_champ_name(my_champ)
    role = _resolve_draft_role(my_role, champ)
    opp = normalize_champ_name(direct_opponent) if direct_opponent else None
    clean_enemies = [normalize_champ_name(e) for e in enemies if e and e != "Sin elegir"]
    clean_allies = [normalize_champ_name(a) for a in (allies or []) if a and a != "Sin elegir"]

    cc_enemies = _count_matches(clean_enemies, HEAVY_CC_CHAMPS)
    cleanseable_cc_enemies = [c for c in cc_enemies if c not in _NON_CLEANSEABLE_CC_CHAMPS]
    dive_enemies = _count_matches(clean_enemies, AD_ASSASSIN_DIVE_CHAMPS)
    ap_enemies = _count_matches(clean_enemies, AP_THREAT_CHAMPS)
    tank_enemies = _count_matches(clean_enemies, TANK_CHAMPS)
    poke_enemies = _count_matches(clean_enemies, POKE_CHAMPS)
    heal_enemies = _count_matches(clean_enemies, HEALING_CHAMPS)

    _BOT_POKE_CHAMPS = POKE_CHAMPS | {
        "Morgana", "Lux", "Karma", "Brand", "Zyra", "Seraphine", "Sona",
        "Senna", "Ezreal", "Caitlyn", "Ashe", "Varus", "Vel'Koz", "Xerath", "Nami", "Jhin",
    }
    bot_poke_enemies = _count_matches(clean_enemies, _BOT_POKE_CHAMPS) if role in ("ADC", "Support") else []
    vs_poke_lane = (
        (opp in _BOT_POKE_CHAMPS or len(bot_poke_enemies) >= 2)
        if role in ("ADC", "Support")
        else ((opp in POKE_CHAMPS) if opp else (len(poke_enemies) >= 2))
    )
    vs_allin_lane = (opp in AD_ASSASSIN_DIVE_CHAMPS or opp in HEAVY_CC_CHAMPS) if opp else (len(dive_enemies) >= 2)
    vs_tank_comp = (opp in TANK_CHAMPS) or (len(tank_enemies) >= 2)
    archetype = get_champion_archetype(champ, role)
    durability = get_durability_class(champ, archetype)
    build_class = get_champion_build_class(champ, archetype)
    enemy_profile = detect_enemy_comp_profile(clean_enemies, tank_enemies, dive_enemies, poke_enemies, ap_enemies)
    ep_id = enemy_profile["id"]

    # Hechizo de invocador 100% coherente con la línea asignada
    summoner = _get_coherent_summoner_for_role(
        role, opp, cc_enemies, dive_enemies, tank_enemies, heal_enemies
    )

    # ---- Motor experto para el pool principal ----
    if champ == "Ashe":
        heavy_poke = len(poke_enemies) >= 2
        runes = {
            "primaria": "Precisión",
            "clave": "Cadencia Letal",
            "menores_primarias": [
                "Presencia de Mente",
                "Leyenda: Linaje" if heavy_poke else "Leyenda: Celeridad",
                "Corte" if len(tank_enemies) >= 2 else "Golpe de Gracia",
            ],
            "secundaria": "Inspiración" if len(dive_enemies) < 2 else "Valor",
            "menores_secundarias": (
                ["Entrega de Galletas", "Velocidad de Aproximación"]
                if len(dive_enemies) < 2
                else ["Revestimiento de Huesos", "Sobrecrecimiento"]
            ),
            "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
        }
        if len(cleanseable_cc_enemies) >= 2:
            summoner = {
                "hechizo": "Destello + Purificación",
                "razon": f"Mucho CC duro limpiable enemigo ({', '.join(cleanseable_cc_enemies[:3])}).",
            }
        elif len(dive_enemies) >= 2 or len(ap_enemies) >= 2:
            summoner = {
                "hechizo": "Destello + Barrera",
                "razon": "Protección directa contra burst/dive en peleas.",
            }
        else:
            summoner = {
                "hechizo": "Destello + Fantasmal" if len(tank_enemies) >= 2 else "Destello + Barrera",
                "razon": (
                    "Kiteo extendido contra frontline lenta."
                    if len(tank_enemies) >= 2
                    else "Intercambios seguros en línea 2v2."
                ),
            }
        if heavy_poke:
            plan = [
                "Lvl 1–2: Empuja los primeros 3 melees con W para evitar quedar bajo torre contra su poke; mantén vida alta.",
                "Lvl 3: Tradea solo cuando fallen su skillshot clave y prioriza farmeo limpio + visión de río.",
            ]
        elif dive_enemies:
            plan = [
                "Lvl 1–2: Busca nivel 2 primero con rango/W y congela cerca de tu torre al rebotar la oleada.",
                "Lvl 3: Respeta ganks de asesinos/divers; usa E (Halcón) al jungla rival antes de pasar medio río.",
            ]
        else:
            plan = [
                "Lvl 1–2: Presiona por nivel 2 con autos + W y castiga cada last-hit enemigo aprovechando tu rango (600).",
                "Lvl 3: Extiende trades largos solo con Cadencia Letal cargada y guarda E para rastrear al jungla.",
            ]

    elif champ == "Varus":
        go_onhit = len(tank_enemies) >= 2
        runes = {
            "primaria": "Precisión" if go_onhit else "Brujería",
            "clave": "Cadencia Letal" if go_onhit else "Cometa Arcano",
            "menores_primarias": (
                ["Presencia de Mente", "Leyenda: Celeridad", "Corte"]
                if go_onhit
                else ["Banda de Maná", "Trascendencia", "Quemadura"]
            ),
            "secundaria": "Inspiración",
            "menores_secundarias": ["Calzado Mágico", "Entrega de Galletas"],
            "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
        }
        if len(cleanseable_cc_enemies) >= 2:
            summoner = {
                "hechizo": "Destello + Purificación",
                "razon": f"Sin movilidad propia ante CC limpiable ({', '.join(cleanseable_cc_enemies[:3])}).",
            }
        else:
            summoner = {
                "hechizo": "Destello + Barrera",
                "razon": "Varus es inmóvil; Barrera cubre all-ins y burst en línea.",
            }
        plan = [
            "Lvl 1–2: Usa E o Q para asegurar nivel 2 y pokear al ADC rival cuando intente farmear.",
            "Lvl 3: Aplica 2–3 cargas de W (Infección) antes de detonar con E/Q; no avances sin ward en río.",
        ]

    elif champ == "Vex":
        vs_melee = len(dive_enemies) >= 1
        runes = {
            "primaria": "Dominación",
            "clave": "Electrocutar",
            "menores_primarias": ["Golpe Bajo", "Recuerdo Siniestro", "Cazador Definitivo"],
            "secundaria": "Brujería",
            "menores_secundarias": ["Banda de Maná", "Trascendencia"],
            "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
        }
        summoner = (
            {
                "hechizo": "Destello + Teletransporte",
                "razon": "Control de oleadas y presión lateral para rotar con R.",
            }
            if not vs_melee
            else {
                "hechizo": "Destello + Ignición",
                "razon": "Presión de kill temprana contra asesinos/melees que saltan.",
            }
        )
        plan = [
            "Lvl 1–2: Guarda tu pasiva (Miedo) para castigar cualquier dash enemigo o asegurar push rápido.",
            "Lvl 3: Tradea E + Q + AA (Electrocutar) y busca prioridad para ayudar al jungla en cangrejo.",
        ]

    elif champ == "Neeko":
        runes = {
            "primaria": "Brujería",
            "clave": "Cometa Arcano",
            "menores_primarias": ["Banda de Maná", "Trascendencia", "Quemadura"],
            "secundaria": "Inspiración",
            "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
            "fragmentos": ["Fuerza Adaptable", "Fuerza Adaptable", "Vida Fija"],
        }
        summoner = {
            "hechizo": "Destello + Ignición" if len(dive_enemies) < 2 else "Destello + Extenuación",
            "razon": (
                "Kill pressure en nivel 2–3 con E potenciada + Q."
                if len(dive_enemies) < 2
                else "Frena el burst de asesinos/divers enemigos."
            ),
        }
        plan = [
            "Lvl 1–2: Empuja para nivel 2 y busca E atravesando súbditos (raíz más larga) + Q sobre el ADC rival.",
            "Lvl 3: Usa tu clon (W) para bloquear skillshots/ganchos y controlar arbustos de bot.",
        ]

    elif champ == "Ezreal":
        is_ez_poke_or_squishy = bool(vs_poke_lane or len(poke_enemies) >= 2 or ep_id in ("heavy_poke", "burst_squishy"))
        ez_key = (
            "Ataque Intensificado"
            if is_ez_poke_or_squishy
            else ("Conquistador" if len(tank_enemies) >= 2 else "Cadencia Letal")
        )
        runes = {
            "primaria": "Precisión",
            "clave": ez_key,
            "menores_primarias": [
                "Presencia de Mente",
                "Leyenda: Celeridad",
                "Corte" if len(tank_enemies) >= 2 else "Golpe de Gracia",
            ],
            "secundaria": "Inspiración",
            "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
            "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
        }
        summoner = (
            {"hechizo": "Destello + Purificación", "razon": "Mucho CC duro limpiable enemigo."}
            if len(cleanseable_cc_enemies) >= 2
            else {"hechizo": "Destello + Barrera", "razon": "Supervivencia segura en línea para escalar a Trinidad + Muramana."}
        )
        plan = [
            "Lvl 1–2: Mantén cargas de pasiva con Q desde rango seguro y castiga al rival cuando falle habilidades en la oleada.",
            "Lvl 3: Guarda tu E (Salto Arcano) para reposicionarte o esquivar engage; no te expongas sin visión en río.",
        ]

    elif champ == "Braum":
        runes = {
            "primaria": "Valor",
            "clave": "Guardián",
            "menores_primarias": [
                "Fuente de Vida",
                "Revestimiento de Huesos" if dive_enemies else "Segundo Aire",
                "Inquebrantable" if len(cc_enemies) >= 2 else "Sobrecrecimiento",
            ],
            "secundaria": "Inspiración",
            "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
            "fragmentos": ["Velocidad de Habilidad", "Vida Progresiva", "Vida Fija"],
        }
        summoner = {
            "hechizo": "Destello + Extenuación" if dive_enemies else "Destello + Ignición",
            "razon": (
                "Anula al asesino/carry enemigo cuando salte sobre tu ADC."
                if dive_enemies
                else "Asegura el kill en all-ins de nivel 2–3 con tu pasiva."
            ),
        }
        plan = [
            "Lvl 1–2: Juega al lado de tu ADC, usa cargas de ítem de soporte en los 2 primeros melees para llegar a lvl 2.",
            "Lvl 3: No fuerces engages a ciegas; contraataca con W + E (Escudo) y marca la pasiva sobre el rival que entre.",
        ]

    else:
        # Reglas generales por arquetipo real (Data Dragon es_MX)
        archetype = get_champion_archetype(champ, role)
        if archetype == "Tirador AD":
            runes = {
                "primaria": "Precisión",
                "clave": "Pies Veloces" if len(poke_enemies) >= 2 else "Cadencia Letal",
                "menores_primarias": ["Presencia de Mente", "Leyenda: Celeridad", "Golpe de Gracia"],
                "secundaria": "Inspiración",
                "menores_secundarias": ["Calzado Mágico", "Entrega de Galletas"],
                "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
            }
            summoner = (
                {"hechizo": "Destello + Purificación", "razon": "Mucho CC duro limpiable enemigo."}
                if len(cleanseable_cc_enemies) >= 2
                else {"hechizo": "Destello + Barrera", "razon": "Supervivencia estándar de tirador AD."}
            )
            plan = [
                "Lvl 1–2: Prioriza nivel 2 sin perder más del 25% de vida y evita trades desfavorables.",
                "Lvl 3: Mantén el CS alto (≥ 6.8/m) y guarda visión en río contra ganks.",
            ]
        elif archetype == "Luchador AD":
            runes = {
                "primaria": "Precisión",
                "clave": "Conquistador",
                "menores_primarias": [
                    "Triunfo",
                    "Leyenda: Celeridad",
                    "Derribado" if vs_tank_comp else "Último Esfuerzo",
                ],
                "secundaria": "Valor",
                "menores_secundarias": [
                    "Segundo Aire" if vs_poke_lane else "Revestimiento de Huesos",
                    "Sobrecrecimiento",
                ],
                "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
            }
            plan = [
                f"Lvl 1–2: Contra {opp or 'tu rival'} busca intercambios largos con Conquistador solo cuando gaste su habilidad clave.",
                "Lvl 3: Controla el rebote de la oleada y acompaña a tu jungla en escaramuzas de río.",
            ]
        elif archetype == "Asesino AD":
            runes = {
                "primaria": "Dominación",
                "clave": "Electrocutar",
                "menores_primarias": ["Impacto Súbito", "Recuerdo Siniestro", "Cazador de Tesoros"],
                "secundaria": "Valor" if vs_poke_lane else "Precisión",
                "menores_secundarias": (
                    ["Segundo Aire", "Sobrecrecimiento"]
                    if vs_poke_lane
                    else ["Triunfo", "Golpe de Gracia"]
                ),
                "fragmentos": ["Fuerza Adaptable", "Fuerza Adaptable", "Vida Progresiva"],
            }
            plan = [
                "Lvl 1–2: Farmea seguro sin regalar vida; busca tu pico de daño en nivel 3.",
                "Lvl 3: Busca ángulos de flanco y combos cortos para sacar ventaja temprana.",
            ]
        elif archetype == "Tanque":
            _SHIELD_TANK_CHAMPS = {"Nautilus", "Shen", "Tahm Kench", "Poppy", "Jarvan IV", "Skarner", "Sion", "Vi", "Camille", "Riven", "K'Sante"}
            val_r1 = "Golpe de Escudo" if champ in _SHIELD_TANK_CHAMPS else ("Demoler" if role == "Top" else "Fuente de Vida")
            runes = {
                "primaria": "Valor",
                "clave": "Aliento del Agónico" if role == "Top" else "Réplica",
                "menores_primarias": [
                    val_r1,
                    "Segundo Aire" if vs_poke_lane else "Revestimiento de Huesos",
                    "Sobrecrecimiento",
                ],
                "secundaria": "Inspiración",
                "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
                "fragmentos": ["Velocidad de Habilidad", "Vida Progresiva", "Vida Fija"],
            }
            plan = [
                f"Lvl 1–2: Juega disciplinado contra {opp or 'tu rival'}, farmea sin forzar trades largos y escala a tu 1º ítem.",
                "Lvl 3: Absorbe presión y guarda tu CC/R para ganar las peleas de equipo.",
            ]
        elif archetype == "Soporte":
            sup_sub = get_support_subarchetype(champ)
            if sup_sub == "engage_catcher":
                # Soportes de iniciación / movilidad / protección (ej. Rakan, Thresh)
                is_guard_pref = champ in ("Rakan", "Braum", "Taric")
                val_r1 = "Fuente de Vida"
                val_r2 = "Segundo Aire" if vs_poke_lane else "Revestimiento de Huesos"
                val_r3 = "Revitalizar" if champ in ("Rakan", "Taric") else "Sobrecrecimiento"
                runes = {
                    "primaria": "Valor",
                    "clave": "Guardián" if is_guard_pref else "Réplica",
                    "menores_primarias": [val_r1, val_r2, val_r3],
                    "secundaria": "Inspiración" if vs_poke_lane else "Brujería",
                    "menores_secundarias": (
                        ["Entrega de Galletas", "Perspicacia Cósmica"]
                        if vs_poke_lane
                        else ["Capa del Nimbo", "Trascendencia"]
                    ),
                    "fragmentos": ["Velocidad de Habilidad", "Vida Progresiva", "Vida Fija"],
                }
                plan = [
                    "Lvl 1–2: Protege el nivel 2 en botlane sin regalar desgaste innecesario; busca ángulo de engage al subir a nivel 2.",
                    "Lvl 3: Combina tu iniciación/CC con escudo de regreso o peel sobre tu ADC y controla la visión del río.",
                ]
            elif sup_sub == "hybrid_utility":
                # Utilidad híbrida / roam (ej. Bard)
                runes = {
                    "primaria": "Dominación",
                    "clave": "Electrocutar",
                    "menores_primarias": ["Golpe Bajo", "Recuerdo Siniestro", "Cazador Implacable"],
                    "secundaria": "Valor" if vs_poke_lane else "Brujería",
                    "menores_secundarias": (
                        ["Segundo Aire", "Sobrecrecimiento"]
                        if vs_poke_lane
                        else ["Celeridad", "Caminata Sobre Agua"]
                    ),
                    "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
                }
                plan = [
                    "Lvl 1–2: Busca trades cortos con tu pasiva y CC para presionar la línea.",
                    "Lvl 3: Aprovecha ventanas de oleada empujada para roamear con visión profunda en río.",
                ]
            else:
                # Encantadores reales (escudos/curaciones a distancia: Lulu, Nami, Soraka, Janna, Milio, Sona, etc.)
                runes = {
                    "primaria": "Brujería",
                    "clave": "Invocar a Aery",
                    "menores_primarias": ["Banda de Maná", "Trascendencia", "Quemadura"],
                    "secundaria": "Inspiración" if vs_poke_lane else "Valor",
                    "menores_secundarias": (
                        ["Entrega de Galletas", "Perspicacia Cósmica"]
                        if vs_poke_lane
                        else ["Revestimiento de Huesos", "Revitalizar"]
                    ),
                    "fragmentos": ["Velocidad de Habilidad", "Fuerza Adaptable", "Vida Progresiva"],
                }
                plan = [
                    "Lvl 1–2: Protege el push de nivel 2 y pokéa con seguridad sin quedar mal parado.",
                    "Lvl 3: Guarda tus escudos/curaciones para el trade fuerte y wardeá el río.",
                ]
            summoner = {
                "hechizo": "Destello + Extenuación" if dive_enemies else "Destello + Prender",
                "razon": "Protección de carry y presión de línea.",
            }
        else:
            # Mago AP (diferenciar asesinos/escaramuzadores AP de magos de poke)
            if champ in AP_ASSASSIN_SKIRMISHER_CHAMPS:
                runes = {
                    "primaria": "Dominación",
                    "clave": "Electrocutar",
                    "menores_primarias": ["Impacto Súbito", "Recuerdo Siniestro", "Cazador Definitivo"],
                    "secundaria": "Inspiración" if role == "Jungla" else ("Valor" if vs_poke_lane else "Brujería"),
                    "menores_secundarias": (
                        ["Calzado Mágico", "Perspicacia Cósmica"]
                        if role == "Jungla"
                        else (["Segundo Aire", "Sobrecrecimiento"] if vs_poke_lane else ["Trascendencia", "Quemadura"])
                    ),
                    "fragmentos": ["Fuerza Adaptable", "Fuerza Adaptable", "Vida Progresiva"],
                }
            else:
                runes = {
                    "primaria": "Brujería",
                    "clave": "Cometa Arcano",
                    "menores_primarias": ["Banda de Maná", "Trascendencia", "Quemadura"],
                    "secundaria": "Inspiración",
                    "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
                    "fragmentos": ["Velocidad de Habilidad", "Fuerza Adaptable", "Vida Progresiva"],
                }
            summoner = {
                "hechizo": "Destello + Teletransporte",
                "razon": "Estabilidad en línea y presencia en mapa.",
            }
            plan = [
                "Lvl 1–2: Controla el empuje de la oleada y tradea cuando el rival use habilidades en súbditos.",
                "Lvl 3: Wardeá un lado del río y busca prioridad para objetivos tempranos.",
            ]

    # Garantizar coherencia absoluta del hechizo con la línea asignada y nombres LAS
    summoner = _get_coherent_summoner_for_role(role, opp, cc_enemies, dive_enemies, tank_enemies, heal_enemies)

    # Orden de habilidades + runa clave específica del campeón (solo sobrescribir si existe entrada explícita en meta_patch.json)
    arch_for_cs = get_champion_archetype(champ, role)
    sr_prof = get_skill_and_runes(champ, arch_for_cs)
    skill_order = {"max": sr_prof["max"], "lvl13": sr_prof["lvl13"]}
    from meta_loader import get_meta_section as _get_meta_sec
    explicit_sr = champ in (_get_meta_sec("skill_and_runes", {}) or {})
    if explicit_sr and champ not in ("Ashe", "Varus", "Vex", "Neeko", "Braum", "Ezreal"):
        # Respetar rol real: jamás imponer Aliento del Agónico (Top) a un Soporte/Jungla
        sr_tree = sr_prof["tree"]
        sr_key = sr_prof["key"]
        if role == "Support" and sr_key == "Aliento del Agónico":
            sr_tree, sr_key = "Valor", "Réplica"
        old_prim = runes.get("primaria")
        new_prim = sr_tree
        runes["primaria"] = new_prim
        runes["clave"] = sr_key
        if new_prim != old_prim:
            val_r1 = "Fuente de Vida" if role in ("Support", "Jungla") else "Demoler"
            val_r2 = "Segundo Aire" if vs_poke_lane else "Revestimiento de Huesos"
            val_r3 = "Revitalizar" if champ in ("Rakan", "Taric", "Renata Glasc") else "Sobrecrecimiento"
            _TREE_DEFAULT_MINORS = {
                "Precisión": ["Triunfo" if _is_non_mana_champ(champ) else "Presencia de Mente", "Leyenda: Celeridad", "Golpe de Gracia"],
                "Dominación": ["Impacto Súbito" if is_champion_melee(champ) else "Golpe Bajo", "Recuerdo Siniestro", "Cazador Definitivo"],
                "Brujería": ["Banda de Maná", "Trascendencia", "Quemadura"],
                "Valor": [val_r1, val_r2, val_r3],
                "Inspiración": ["Calzado Mágico", "Entrega de Galletas", "Perspicacia Cósmica"],
            }
            if new_prim in _TREE_DEFAULT_MINORS:
                runes["menores_primarias"] = list(_TREE_DEFAULT_MINORS[new_prim])
            if runes.get("secundaria") == new_prim:
                fallback_sec = "Valor" if new_prim != "Valor" else "Inspiración"
                runes["secundaria"] = fallback_sec
                runes["menores_secundarias"] = (
                    ["Segundo Aire" if vs_poke_lane else "Revestimiento de Huesos", "Sobrecrecimiento"]
                    if fallback_sec == "Valor"
                    else ["Entrega de Galletas", "Perspicacia Cósmica"]
                )

    # Ventanas de castigo flexibles según rival directo (calibradas al rol real: jamás farmear en Support)
    def _opp_key_ability(opp_name: str | None) -> str:
        if not opp_name:
            return "su habilidad clave"
        try:
            from meta_loader import load_meta_patch
            ka_map = (load_meta_patch() or {}).get("key_abilities") or {}
            hit = ka_map.get(opp_name) or ka_map.get(normalize_champ_name(opp_name))
            if hit:
                return str(hit).strip()
        except Exception:
            pass
        return "su habilidad de engage/CC"

    punish_pair = get_opponent_punish_window(opp)
    opp_ka = _opp_key_ability(opp)
    if role == "Support":
        if punish_pair and not any(k in (punish_pair[0] + " " + punish_pair[1]).lower() for k in ("farmea", "farmear", "cs", "súbdito", "subdito")):
            plan = [punish_pair[0], punish_pair[1]]
        elif opp:
            plan = [
                f"Castigar: pelea el nivel 2 en botlane (3 melees de la 2ª oleada), controla arbustos y castiga a {opp} cada vez que gaste {opp_ka}.",
                f"Respetar: si {opp} tiene ventaja de oleada o {opp_ka} disponible, protege a tu ADC, mantén visión en río/tribush y guarda tu CC para peel o contra-engage.",
            ]
        else:
            plan = [
                "Nivel 1–2 en botlane: controla el arbusto de línea y busca llegar primero a nivel 2 para presionar al ADC rival.",
                "Visión y peel: coloca visión temprana en río/tribush al min 3:00 y guarda tu CC principal para frenar engages sobre tu ADC.",
            ]
    elif role == "Jungla":
        if opp:
            plan = [
                f"Ruta y Cangrejo: define si buscas limpieza completa a nivel 4 o gank temprano de 3 campamentos según prioridad de líneas; vigila {opp_ka} de {opp} antes de disputar el Cangrejo del Río.",
                f"Visión y countergank: coloca visión defensiva en las entradas de tu jungla/río y juega hacia el carril con mejor ángulo de gank o CC aliado para responder a {opp}.",
            ]
        else:
            plan = [
                "Ruta inicial: define si te conviene limpieza completa a nivel 4 (escalado) o presión temprana de 3 campamentos hacia tu carril con mejor CC.",
                "Cangrejo y entradas: coloca visión defensiva en las entradas de tu jungla y disputa el Cangrejo del Río solo cuando tus carriles adyacentes tengan prioridad.",
            ]
    else:
        if punish_pair:
            plan = [punish_pair[0], punish_pair[1]]
        elif opp:
            plan = [
                f"Castigar: busca nivel 2 primero y castiga a {opp} cada vez que gaste {opp_ka} en la oleada.",
                f"Respetar: si {opp} mantiene ventaja de oleada o {opp_ka} disponible, farmea seguro y guarda visión en río.",
            ]

    # Enriquecimiento opcional con Gemini si GEMINI_API_KEY o WORKER_URL está configurada (respeta debounce allow_gemini)
    gemini_note = None
    recommended_spell_str = str((summoner or {}).get("hechizo") or "Destello + Ignición").strip()
    player_profile = get_recent_5_profile()
    # Solo inyectar prompt del perfil reciente si coincide con el rol real de esta partida (jamás inyectar ADC en Support)
    prof_role_norm = _resolve_draft_role(str(player_profile.get("main_role") or ""), "") if player_profile else ""
    profile_line_for_prompt = (
        str(player_profile.get("prompt_line") or "")
        if (player_profile and prof_role_norm == role)
        else ""
    )
    if (config.GEMINI_API_KEY or config.WORKER_URL) and champ and champ != "Sin elegir" and clean_enemies:
        cache_key = f"cs_v3:{champ}:{role}:{recommended_spell_str}:{opp or ''}:{','.join(sorted(clean_enemies))}"
        with _gemini_lock:
            gemini_note = _gemini_cache.get(cache_key)
        if not gemini_note and allow_gemini:
            if config.WORKER_URL and not config.GEMINI_API_KEY:
                _request_worker_tip_async(
                    cache_key,
                    {
                        "phase": "champ_select",
                        "champ": champ,
                        "role": role,
                        "summoner": recommended_spell_str,
                        "opponent": opp or "no revelado",
                        "enemies": clean_enemies[:5],
                    },
                )
            else:
                sup_rule = (
                    "ROL SOPORTE: PROHIBIDO hablar de farmear, CS o last-hit; enfócate en arbustos, nivel 2 en bot, visión y peel/engage. "
                    if role == "Support"
                    else ""
                )
                prompt = (
                    f"Eres coach profesional de League of Legends en español Latinoamérica (LAS) natural. Responde en máximo 2 frases cortas, sin markdown. "
                    f"REGLAS ESTRICTAS: Nunca inventes nombres ni efectos falsos de habilidades o pasivas; refiérete a ellas SIEMPRE como Q, W, E, R o pasiva. "
                    f"No uses español de España. Tono profesional, respetuoso y constructivo. "
                    f"Hechizos YA elegidos: {recommended_spell_str} (PROHIBIDO contradecirlos ni sugerir Purificación/Barrera/Curación si no están ahí). "
                    f"{sup_rule}{profile_line_for_prompt} "
                    f"Rol REAL en esta partida: {role}. Juego {champ}. Rival directo probable: {opp or 'no revelado'}. "
                    f"Enemigos: {', '.join(clean_enemies)}. "
                    f"Dame el consejo más importante de línea nivel 1–3 para este rol y matchup."
                )
                _request_gemini_async(cache_key, prompt)

    # Regla universal 5 roles: NUNCA recomendar Coraza Ósea (Revestimiento de Huesos) contra poke pesado
    is_poke_threat = bool(ep_id == "heavy_poke" or vs_poke_lane or len(poke_enemies) >= 2)

    # Lectura realista Runas <-> 1er ítem según perfil enemigo (antes de generar íconos y tablero visual)
    if durability == "squishy_carry" and runes.get("primaria") == "Precisión":
        m_list = list(runes.get("menores_primarias") or [])
        if len(m_list) >= 3:
            if ep_id == "tank_frontline":
                m_list[2] = "Corte"
            elif ep_id == "burst_squishy":
                m_list[2] = "Golpe de Gracia"
            runes["menores_primarias"] = m_list
        if is_poke_threat:
            # Contra poke, Inspiración (Galletas + Perspicacia/Calzado) para carries blandos — JAMÁS Coraza Ósea
            runes["secundaria"] = "Inspiración"
            runes["menores_secundarias"] = ["Entrega de Galletas", "Perspicacia Cósmica"]
        elif ep_id == "burst_squishy":
            runes["secundaria"] = "Valor"
            runes["menores_secundarias"] = ["Revestimiento de Huesos", "Sobrecrecimiento"]

    # Guard universal (los 5 roles): si el rival/línea es poke, sustituir cualquier rastro de Coraza Ósea
    if is_poke_threat and role != "Jungla":
        mp = list(runes.get("menores_primarias") or [])
        if "Revestimiento de Huesos" in mp:
            runes["menores_primarias"] = ["Segundo Aire" if x == "Revestimiento de Huesos" else x for x in mp]
        ms = list(runes.get("menores_secundarias") or [])
        if "Revestimiento de Huesos" in ms or (durability in ("squishy_carry", "support_utility") and runes.get("secundaria") == "Valor"):
            if durability in ("squishy_carry", "support_utility"):
                if runes.get("primaria") != "Inspiración":
                    runes["secundaria"] = "Inspiración"
                    runes["menores_secundarias"] = ["Entrega de Galletas", "Perspicacia Cósmica"]
                else:
                    runes["secundaria"] = "Brujería"
                    runes["menores_secundarias"] = ["Banda de Maná", "Trascendencia"]
            else:
                runes["menores_secundarias"] = ["Segundo Aire" if x == "Revestimiento de Huesos" else x for x in ms]

    # Guard específico para JUNGLA: nunca llevar runas exclusivas de fase de líneas (Galletas, Coraza Ósea)
    if role == "Jungla":
        mp = list(runes.get("menores_primarias") or [])
        if runes.get("primaria") == "Valor":
            row1_jg = "Golpe de Escudo" if champ in _SHIELD_KIT_CHAMPS else "Fuente de Vida"
            mp = [
                row1_jg if x in ("Fuente de Vida", "Demoler", "Golpe de Escudo") else ("Condicionamiento" if x in ("Revestimiento de Huesos", "Segundo Aire") else x)
                for x in mp
            ]
            runes["menores_primarias"] = mp
        elif runes.get("primaria") == "Inspiración":
            mp = ["Calzado Mágico" if x == "Entrega de Galletas" else x for x in mp]
            runes["menores_primarias"] = mp
        sec_tree = runes.get("secundaria")
        ms = list(runes.get("menores_secundarias") or [])
        has_lane_only_sec = any(x in ("Entrega de Galletas", "Revestimiento de Huesos", "Fuente de Vida", "Demoler") for x in ms)
        if sec_tree in ("Inspiración", "Valor") and (has_lane_only_sec or sec_tree == "Valor"):
            if runes.get("primaria") != "Inspiración":
                runes["secundaria"] = "Inspiración"
                runes["menores_secundarias"] = ["Calzado Mágico", "Perspicacia Cósmica"]
            else:
                runes["secundaria"] = "Dominación"
                runes["menores_secundarias"] = ["Golpe Bajo", "Cazador Definitivo"]

    # Validador universal de sinergias imposibles (sin maná / sin escudo)
    runes = _sanitize_impossible_runes(runes, champ, role)

    # Lectura 100% coherente con la matriz REAL de runas pintada en pantalla (mecánicas y sinergias 26.24)
    r_prim = str(runes.get("primaria") or "")
    r_clave = str(runes.get("clave") or "Runas")
    r_sec = str(runes.get("secundaria") or "")
    r_min_p = list(runes.get("menores_primarias") or [])
    r_min_s = list(runes.get("menores_secundarias") or [])
    all_minors_l = " | ".join(str(x).lower() for x in (r_min_p + r_min_s))

    clave_l = r_clave.lower()
    if "cadencia letal" in clave_l:
        if build_class == "on_hit_hybrid" or champ in ("Ashe", "Kai'Sa", "Kog'Maw", "Vayne", "Varus", "Jinx"):
            key_mech = f"{r_clave} acumula Vel. de Ataque y a 6 cargas dispara daño adaptable que escala con la Vel. de Ataque de tus ítems (Matakrakens/Guinsoo/Huracán/Bailarín)"
        else:
            key_mech = f"{r_clave} acumula Vel. de Ataque y a 6 cargas dispara daño adaptable escalando con la Vel. de Ataque de tus ítems"
    elif "ataque intensificado" in clave_l or "estrategia ofensiva" in clave_l:
        key_mech = f"{r_clave} dispara burst adaptable al 3er básico + +8% de daño amplificado para dominar trades cortos"
    elif "conquistador" in clave_l:
        key_mech = f"{r_clave} acumula Fuerza Adaptable y curación sostenida para peleas largas contra frontline"
    elif "lluvia de espadas" in clave_l or "lluvia de cuchillas" in clave_l:
        key_mech = f"{r_clave} da ráfaga de 3 básicos con Vel. de Ataque + daño verdadero adicional en trades explosivos"
    elif "réplica" in clave_l or "replica" in clave_l:
        key_mech = f"{r_clave} otorga resistencias bonus (+45 + 75% resistencias bonus) tras inmovilizar para aguantar el engage"
    elif "cabalgatormentas" in clave_l:
        key_mech = f"{r_clave} otorga Vel. de Movimiento y resistencia a slows tras infligir 25% de la Vida Máxima en 3 s"
    elif "muerte ígnea" in clave_l or "muerte ignea" in clave_l:
        key_mech = f"{r_clave} aplica quemadura prolongada con cada habilidad para desgastar en peleas sostenidas"
    elif "cometa" in clave_l:
        key_mech = f"{r_clave} añade daño en área a tu poke de habilidades" + (" junto a Youmuu" if champ == "Varus" else "")
    elif "aery" in clave_l:
        key_mech = f"{r_clave} suma poke constante y potencia tus escudos/curaciones en línea"
    elif "electrocutar" in clave_l:
        key_mech = f"{r_clave} dispara daño adaptable explosivo con 3 golpes/habilidades para castigar objetivos blandos"
    elif "cosecha" in clave_l:
        key_mech = f"{r_clave} escala daño adaptable ejecutando objetivos bajos de vida en teamfights"
    elif "agónico" in clave_l or "agonico" in clave_l or "perpetuo" in clave_l:
        key_mech = f"{r_clave} otorga daño mágico, curación y vida máxima permanente en trades cortos"
    elif "guardián" in clave_l or "guardian" in clave_l:
        key_mech = f"{r_clave} activa escudo y velocidad para salvar a tu aliado frente al burst/engage"
    elif "glacial" in clave_l:
        key_mech = f"{r_clave} proyecta rayos de ralentización y reduce el daño enemigo tras inmovilizar"
    elif "pies veloces" in clave_l or "sobre la marcha" in clave_l:
        key_mech = f"{r_clave} aporta curación y estallido de velocidad para sostener líneas de desgaste"
    elif "primer golpe" in clave_l:
        key_mech = f"{r_clave} otorga +7% de daño adicional y oro extra al golpear primero"
    else:
        key_mech = f"{r_clave} ({r_prim} + {r_sec}) alineadas con tu rol de {role}"

    minor_synergies: list[str] = []
    if "golpe de escudo" in all_minors_l:
        minor_synergies.append("Golpe de Escudo potencia tus trades tras cada escudo (W/Solari/Sterak)")
    if "velocidad de aproximación" in all_minors_l or "velocidad de aproximacion" in all_minors_l:
        minor_synergies.append("Velocidad de Aproximación acelera tu persecución sobre rivales ralentizados")
    if "arcanista" in all_minors_l:
        minor_synergies.append("Arcanista Axiomático amplifica tu R y reduce su enfriamiento")
    if "centinela profundo" in all_minors_l:
        minor_synergies.append("Centinela profundo extiende tu visión en jungla enemiga")
    if "perspicacia" in all_minors_l and len(minor_synergies) < 2:
        minor_synergies.append("Perspicacia Cósmica reduce el CD de hechizos e ítems activos")
    elif "calzado mágico" in all_minors_l or "calzado magico" in all_minors_l:
        if len(minor_synergies) < 1:
            minor_synergies.append("Calzado Mágico ahorra 300g y da +10 Vel. de Movimiento")

    syn_tail = f" · {minor_synergies[0]}." if minor_synergies else "."
    synergy_note = f"Lectura vs. {enemy_profile['label']}: {key_mech}{syn_tail}"

    rune_icons = {
        "primaria": get_rune_icon(runes.get("primaria")),
        "clave": get_rune_icon(runes.get("clave")),
        "menores_primarias": [
            {"name": rn, "icon": get_rune_icon(rn)} for rn in (runes.get("menores_primarias") or [])
        ],
        "secundaria": get_rune_icon(runes.get("secundaria")),
        "menores_secundarias": [
            {"name": rn, "icon": get_rune_icon(rn)} for rn in (runes.get("menores_secundarias") or [])
        ],
        "fragmentos": [
            {"name": sh, "icon": get_shard_icon(sh)} for sh in (runes.get("fragmentos") or [])
        ],
    }

    def _build_alt_variant(cn: str | None, rl: str, base_runes: dict) -> dict:
        """Genera una variante alternativa/situacional válida (desde meta_patch.json o inteligente por arquetipo)."""
        from meta_loader import get_meta_section
        alt_presets = get_meta_section("alt_presets", {})
        if cn == "Ezreal":
            if base_runes.get("clave") != "Conquistador":
                alt_r = {
                    "primaria": "Precisión",
                    "clave": "Conquistador",
                    "menores_primarias": ["Presencia de Mente", "Leyenda: Celeridad", "Corte"],
                    "secundaria": "Inspiración",
                    "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
                    "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
                }
                return {
                    "id": "alt",
                    "label": "⚔️ Alternativa: Conquistador (Peleas largas)",
                    "subtitle": "Solo contra 2+ frontlines/tanques donde puedas acumular cargas en peleas extendidas",
                    "runes": alt_r,
                    "rune_matrix": build_visual_rune_matrix(alt_r),
                    "alt_items": ["Fuerza de la Trinidad", "Manamune", "Rencor de Serylda"],
                }
            alt_r = {
                "primaria": "Precisión",
                "clave": "Cadencia Letal",
                "menores_primarias": ["Presencia de Mente", "Leyenda: Celeridad", "Golpe de Gracia"],
                "secundaria": "Inspiración",
                "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
                "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
            }
            return {
                "id": "alt",
                "label": "🏹 Alternativa: Cadencia Letal (Ritmo / DPS)",
                "subtitle": "Mayor velocidad de ataque en trades y peleas medias sin esperar cargas de Conquistador",
                "runes": alt_r,
                "rune_matrix": build_visual_rune_matrix(alt_r),
                "alt_items": ["Fuerza de la Trinidad", "Manamune", "Rencor de Serylda"],
            }
        if cn == "Varus":
            if base_runes.get("clave") == "Cometa Arcano":
                alt_r = {
                    "primaria": "Precisión",
                    "clave": "Cadencia Letal",
                    "menores_primarias": ["Presencia de Mente", "Leyenda: Celeridad", "Corte"],
                    "secundaria": "Inspiración",
                    "menores_secundarias": ["Calzado Mágico", "Entrega de Galletas"],
                    "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
                }
                return {
                    "id": "alt",
                    "label": "⚔️ Alternativa: On-Hit / Anti-Tanques",
                    "subtitle": "Cadencia Letal + Rey Arruinado + Guinsoo para derretir tanques en peleas largas",
                    "runes": alt_r,
                    "rune_matrix": build_visual_rune_matrix(alt_r),
                    "alt_items": ["Espada del Rey Arruinado", "Espadafuria de Guinsoo", "Terminus"],
                }
            alt_r = {
                "primaria": "Brujería",
                "clave": "Cometa Arcano",
                "menores_primarias": ["Banda de Maná", "Trascendencia", "Quemadura"],
                "secundaria": "Inspiración",
                "menores_secundarias": ["Calzado Mágico", "Entrega de Galletas"],
                "fragmentos": ["Fuerza Adaptable", "Fuerza Adaptable", "Vida Progresiva"],
            }
            return {
                "id": "alt",
                "label": "🏹 Alternativa: Letalidad / Poke",
                "subtitle": "Cometa Arcano + Youmuu + Oportunidad para castigar objetivos blandos a distancia",
                "runes": alt_r,
                "rune_matrix": build_visual_rune_matrix(alt_r),
                "alt_items": ["Espada Fantasma de Youmuu", "Oportunidad", "Rencor de Serylda"],
            }
        if cn and cn in alt_presets:
            ap = alt_presets[cn]
            alt_r = _sanitize_impossible_runes(dict(ap["runes"]), cn, rl)
            if alt_r.get("clave") != base_runes.get("clave"):
                return {
                    "id": "alt",
                    "label": ap.get("label", "🔀 Alternativa / Situacional"),
                    "subtitle": ap.get("subtitle", "Estilo alternativo para matchups difíciles"),
                    "runes": alt_r,
                    "rune_matrix": build_visual_rune_matrix(alt_r),
                    "alt_items": ap.get("items") or [],
                }
        # Fallback inteligente por arquetipo/rama y rol (sin hardcodear listas por campeón)
        prim = str(base_runes.get("primaria") or "Precisión")
        sup_sub = get_support_subarchetype(cn) if (rl == "Support" and cn) else ""
        if rl == "Support" and sup_sub == "hybrid_utility" and cn == "Senna":
            alt_r = {
                "primaria": "Precisión",
                "clave": "Ataque Intensificado",
                "menores_primarias": ["Presencia de Mente", "Leyenda: Celeridad", "Corte"],
                "secundaria": "Inspiración",
                "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
                "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
            }
            sub = "Mayor daño en trades cortos y presión de línea con Q + básicos"
        elif rl == "Support" and prim == "Dominación":
            # Soportes de Dominación (ej. Pyke Lluvia de Cuchillas, Bard Electrocutar) -> Valor defensivo/engage
            alt_key = "Réplica" if is_champion_melee(cn) else "Guardián"
            alt_r = {
                "primaria": "Valor",
                "clave": alt_key,
                "menores_primarias": [
                    "Fuente de Vida",
                    "Segundo Aire" if is_poke_threat else "Revestimiento de Huesos",
                    "Sobrecrecimiento",
                ],
                "secundaria": "Inspiración",
                "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
                "fragmentos": ["Velocidad de Habilidad", "Fuerza Adaptable", "Vida Fija"],
            }
            sub = "Mayor aguante al iniciar o proteger al ADC en matchups difíciles"
        elif rl == "ADC" or prim == "Precisión":
            if base_runes.get("clave") == "Pies Veloces":
                alt_r = {
                    "primaria": "Precisión",
                    "clave": "Cadencia Letal",
                    "menores_primarias": ["Presencia de Mente", "Leyenda: Celeridad", "Golpe de Gracia"],
                    "secundaria": "Inspiración" if is_poke_threat else "Valor",
                    "menores_secundarias": (
                        ["Entrega de Galletas", "Perspicacia Cósmica"]
                        if is_poke_threat
                        else ["Revestimiento de Huesos", "Sobrecrecimiento"]
                    ),
                    "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
                }
                sub = "Máximo DPS sostenido contra composiciones con frontline"
            else:
                alt_r = {
                    "primaria": "Precisión",
                    "clave": "Pies Veloces",
                    "menores_primarias": ["Presencia de Mente", "Leyenda: Linaje", "Golpe de Gracia"],
                    "secundaria": "Inspiración" if is_poke_threat else "Valor",
                    "menores_secundarias": (
                        ["Calzado Mágico", "Perspicacia Cósmica"]
                        if rl == "Jungla"
                        else (["Entrega de Galletas", "Perspicacia Cósmica"] if is_poke_threat else ["Segundo Aire", "Sobrecrecimiento"])
                    ),
                    "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Fija"],
                }
                sub = "Sustain y movilidad segura para líneas de poke o matchups difíciles"
        elif prim == "Brujería":
            alt_r = {
                "primaria": "Dominación",
                "clave": "Electrocutar",
                "menores_primarias": ["Golpe Bajo", "Recuerdo Siniestro", "Cazador Definitivo"],
                "secundaria": "Brujería",
                "menores_secundarias": ["Banda de Maná", "Trascendencia"],
                "fragmentos": ["Velocidad de Habilidad", "Fuerza Adaptable", "Vida Progresiva"],
            }
            sub = "Mayor daño explosivo (burst) para trades cortos y snowball"
        elif prim == "Dominación":
            if rl == "Jungla":
                alt_r = {
                    "primaria": "Precisión",
                    "clave": "Conquistador",
                    "menores_primarias": ["Triunfo", "Leyenda: Celeridad", "Golpe de Gracia"],
                    "secundaria": "Inspiración",
                    "menores_secundarias": ["Calzado Mágico", "Perspicacia Cósmica"],
                    "fragmentos": ["Fuerza Adaptable", "Fuerza Adaptable", "Vida Progresiva"],
                }
                sub = "Mejor desempeño en escaramuzas largas contra composiciones con frontline"
            else:
                alt_r = {
                    "primaria": "Brujería",
                    "clave": "Cometa Arcano",
                    "menores_primarias": ["Banda de Maná", "Trascendencia", "Quemadura"],
                    "secundaria": "Inspiración" if is_poke_threat else "Valor",
                    "menores_secundarias": (
                        ["Entrega de Galletas", "Perspicacia Cósmica"]
                        if is_poke_threat
                        else ["Revestimiento de Huesos", "Sobrecrecimiento"]
                    ),
                    "fragmentos": ["Velocidad de Habilidad", "Fuerza Adaptable", "Vida Fija"],
                }
                sub = "Poke seguro a distancia + aguante extra en línea difícil"
        elif prim == "Valor":
            if rl == "Jungla":
                # Tanques de jungla (ej. Amumu, Sejuani, Zac): alternativa Conquistador (cero runas de línea)
                alt_r = {
                    "primaria": "Precisión",
                    "clave": "Conquistador",
                    "menores_primarias": ["Triunfo", "Leyenda: Celeridad", "Último Esfuerzo"],
                    "secundaria": "Inspiración",
                    "menores_secundarias": ["Calzado Mágico", "Perspicacia Cósmica"],
                    "fragmentos": ["Velocidad de Habilidad", "Fuerza Adaptable", "Vida Progresiva"],
                }
                sub = "Más daño y curación en escaramuzas prolongadas contra composiciones con frontline"
            else:
                alt_key = "Réplica" if (rl == "Support" and base_runes.get("clave") == "Guardián") else ("Guardián" if rl == "Support" else "Aliento del Agónico")
                alt_r = {
                    "primaria": "Valor",
                    "clave": alt_key,
                    "menores_primarias": [
                        "Fuente de Vida" if rl == "Support" else "Demoler",
                        "Segundo Aire" if is_poke_threat else "Revestimiento de Huesos",
                        "Revitalizar" if cn in ("Rakan", "Taric", "Braum") else "Sobrecrecimiento",
                    ],
                    "secundaria": "Inspiración",
                    "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
                    "fragmentos": ["Velocidad de Habilidad", "Vida Progresiva", "Vida Fija"],
                }
                sub = (
                    "Resistencias bonus al iniciar con W/R para aguantar el foco enemigo"
                    if alt_key == "Réplica"
                    else "Escudo protector para salvar a tu ADC frente a burst o poke"
                )
        else:
            alt_r = {
                "primaria": "Valor",
                "clave": "Aliento del Agónico",
                "menores_primarias": ["Demoler", "Revestimiento de Huesos", "Sobrecrecimiento"],
                "secundaria": "Precisión",
                "menores_secundarias": ["Triunfo", "Leyenda: Celeridad"],
                "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Fija"],
            }
            sub = "Estilo seguro con mayor durabilidad en intercambios"
        alt_r = _sanitize_impossible_runes(alt_r, cn, rl)
        return {
            "id": "alt",
            "label": "🔀 Alternativa / Situacional",
            "subtitle": sub,
            "runes": alt_r,
            "rune_matrix": build_visual_rune_matrix(alt_r),
            "alt_items": [],
        }

    std_matrix = build_visual_rune_matrix(runes)
    alt_variant = _build_alt_variant(champ, role, runes)
    rune_variants = [
        {
            "id": "standard",
            "label": "⭐ Estándar (Recomendada)",
            "subtitle": f"Óptima para {champ or role} según el draft actual",
            "runes": runes,
            "rune_matrix": std_matrix,
            "alt_items": [],
        },
        alt_variant,
    ]

    clean_gemini_tip = _validate_gemini_tip(
        (gemini_note or {}).get("tip"),
        role=role,
        build_items=None,
        build_style=build_class,
        recommended_spell=recommended_spell_str,
        archetype=get_champion_archetype(champ, role),
    )
    if clean_gemini_tip:
        clean_gemini_tip = _clean_gemini_text(clean_gemini_tip)
    elif champ and champ != "Sin elegir":
        clean_gemini_tip = _build_deterministic_cs_tip(
            champ=champ,
            role=role,
            opp=opp,
            clean_enemies=clean_enemies,
            summoner_str=recommended_spell_str,
            cc_enemies=cc_enemies,
            dive_enemies=dive_enemies,
        )

    return {
        "champ": champ,
        "champ_icon": get_champion_icon(champ),
        "role": role,
        "direct_opponent": opp,
        "direct_opponent_icon": get_champion_icon(opp) if opp else None,
        "role_quest": get_role_quest_2026(role, game_mode),
        "support_evolution": get_support_evolution_advice(
            champ,
            get_champion_archetype(champ, role),
            clean_enemies,
            map_id=map_id_for_mode(game_mode),
        ) if (role == "Support" and (game_mode or "CLASSIC").upper() == "CLASSIC") else None,
        "skill_order": skill_order,
        "runes": runes,
        "rune_icons": rune_icons,
        "rune_matrix": std_matrix,
        "rune_variants": rune_variants,
        "synergy_note": synergy_note,
        "enemy_profile": enemy_profile,
        "build_class": build_class,
        "counters": get_champion_counters(champ, role, clean_enemies, direct_opponent=opp),
        "summoner": summoner,
        "summoner_icons": get_summoner_icons(summoner.get("hechizo")),
        "enemy_icons": [{"name": en, "icon": get_champion_icon(en)} for en in clean_enemies],
        "plan_lvl_1_3": plan,
        "enemy_tags": {
            "cc_fuerte": cc_enemies,
            "curacion": _count_matches(clean_enemies, HEALING_CHAMPS),
            "tanques": tank_enemies,
            "dive_ad": dive_enemies,
            "ap": ap_enemies,
        },
        "gemini_tip": clean_gemini_tip,
        "gemini_enabled": bool(config.GEMINI_API_KEY),
    }


def _lookup_champ_matchups(cn: str, role: str) -> dict[str, list[str]]:
    from meta_loader import get_meta_section
    champ_ct = get_meta_section("champion_counters", {})
    role_key_map = {
        "support": "SUPPORT", "sup": "SUPPORT", "utility": "SUPPORT", "soporte": "SUPPORT",
        "top": "TOP", "jungla": "JUNGLA", "jungle": "JUNGLA", "mid": "MID", "middle": "MID",
        "adc": "ADC", "bottom": "ADC", "bot": "ADC",
    }
    rk = role_key_map.get(str(role or "").strip().lower(), "")
    if rk and f"{cn}|{rk}" in champ_ct:
        return champ_ct[f"{cn}|{rk}"]
    if cn in champ_ct:
        if rk == "SUPPORT":
            entry = champ_ct[cn]
            role_ct = get_meta_section("role_fallback_counters", {})
            sup_fb = role_ct.get("Support") or {"weak": ["Morgana", "Milio", "Nautilus", "Blitzcrank", "Lux"], "strong": ["Sona", "Yuumi", "Soraka", "Braum", "Tahm Kench"]}
            sup_pool = set(sup_fb.get("weak", [])) | set(sup_fb.get("strong", [])) | {
                "Thresh", "Leona", "Rell", "Alistar", "Braum", "Nautilus", "Pyke", "Blitzcrank", "Lulu", "Janna",
                "Nami", "Soraka", "Milio", "Morgana", "Lux", "Zyra", "Brand", "Karma", "Sona", "Seraphine",
                "Senna", "Bard", "Rakan", "Renata Glasc", "Taric", "Tahm Kench", "Poppy", "Pantheon", "Swain",
                "Vel'Koz", "Xerath", "Neeko", "Zilean", "Yuumi", "Maokai", "Amumu",
            }
            w_sup = [c for c in (entry.get("weak") or []) if c in sup_pool]
            s_sup = [c for c in (entry.get("strong") or []) if c in sup_pool]
            if len(w_sup) >= 2 and len(s_sup) >= 2:
                return {"weak": w_sup, "strong": s_sup}
            return sup_fb
        return champ_ct[cn]
    arch = get_champion_archetype(cn, role)
    arch_ct = get_meta_section("archetype_counters", {})
    if arch in arch_ct:
        return arch_ct[arch]
    role_ct = get_meta_section("role_fallback_counters", {})
    return role_ct.get(role) or role_ct.get("ADC") or {"weak": [], "strong": []}


def get_champion_counters(
    champ: str | None,
    role: str,
    enemies: list[str],
    direct_opponent: str | None = None,
) -> dict:
    """
    Motor 100% dinámico de Counters para cualquier jugador y los 170+ campeones:
    - Si aún no elegiste campeón y hay rival directo -> muestra los 5 mejores counters contra ese rival.
    - Si aún no elegiste campeón y solo hay draft enemigo -> adapta recomendaciones al draft (tanques/dive/AP/curas).
    - Si ya marcaste/elegiste un campeón -> muestra Débil contra / Fuerte contra resaltando enemigos en el draft.
    """
    cn = normalize_champ_name(champ) if (champ and champ != "Sin elegir") else None
    opp = normalize_champ_name(direct_opponent) if (direct_opponent and direct_opponent != "Sin elegir") else None
    clean_en = [normalize_champ_name(e) for e in (enemies or []) if e and e != "Sin elegir"]
    enemy_set = {e.lower() for e in clean_en}

    def _build_list(names: list[str], exclude: str | None = None, mark_draft: bool = True) -> list[dict]:
        out = []
        seen = set()
        for n in names:
            nl = n.lower()
            if nl in seen or (exclude and nl == exclude.lower()):
                continue
            seen.add(nl)
            out.append(
                {
                    "name": n,
                    "icon": get_champion_icon(n),
                    "in_draft": (nl in enemy_set) if mark_draft else False,
                }
            )
            if len(out) >= 5:
                break
        return out

    # Modo 1: Aún no elegiste campeón y tu rival directo ya está revelado -> Counters contra el rival
    if not cn and opp:
        opp_entry = _lookup_champ_matchups(opp, role)
        return {
            "mode": "vs_opponent",
            "title": f"Counters para ganarle a {opp}",
            "subtitle": f"Tu rival directo ({opp}) ya está revelado · elige uno de sus counters",
            "left_type": "strong",
            "left_label": f"🎯 Mejores picks contra {opp}",
            "left": _build_list(opp_entry["weak"], exclude=opp, mark_draft=False),
            "right_type": "weak",
            "right_label": f"🔻 Evita pickear contra {opp}",
            "right": _build_list(opp_entry["strong"], exclude=opp, mark_draft=False),
            "champ": opp,
            "weak": _build_list(opp_entry["strong"], exclude=opp, mark_draft=False),
            "strong": _build_list(opp_entry["weak"], exclude=opp, mark_draft=False),
        }

    # Modo 2: Aún no elegiste campeón y no hay rival directo -> Counters dinámicos al draft enemigo
    if not cn:
        tanks = _count_matches(clean_en, TANK_CHAMPS)
        divers = _count_matches(clean_en, AD_ASSASSIN_DIVE_CHAMPS)
        ap_en = _count_matches(clean_en, AP_THREAT_CHAMPS)
        if role == "ADC":
            best = ["Vayne", "Kog'Maw", "Varus", "Kai'Sa", "Jinx"] if len(tanks) >= 2 else (
                ["Xayah", "Ezreal", "Tristana", "Kai'Sa", "Caitlyn"] if len(divers) >= 2 else ["Jinx", "Ashe", "Caitlyn", "Kai'Sa", "Jhin"]
            )
            avoid = ["Jhin", "Ezreal", "Lucian", "Samira", "Miss Fortune"] if len(tanks) >= 2 else ["Kog'Maw", "Jinx", "Varus", "Ashe", "Twitch"]
        elif role == "Support":
            best = ["Braum", "Lulu", "Janna", "Alistar", "Taric"] if len(divers) >= 2 else ["Nautilus", "Leona", "Thresh", "Rakan", "Morgana"]
            avoid = ["Sona", "Soraka", "Senna", "Lux", "Xerath"] if len(divers) >= 2 else ["Yuumi", "Sona", "Vel'Koz", "Brand", "Senna"]
        elif role == "Mid":
            best = ["Vex", "Lissandra", "Malzahar", "Ahri", "Syndra"] if len(divers) >= 2 else ["Orianna", "Syndra", "Ahri", "Viktor", "Hwei"]
            avoid = ["Veigar", "Lux", "Xerath", "Vel'Koz", "Aurelion Sol"]
        elif role == "Top":
            best = ["Malphite", "Ornn", "Shen", "Garen", "Poppy"] if len(ap_en) < 2 else ["Dr. Mundo", "Mordekaiser", "Garen", "Ornn", "Aatrox"]
            avoid = ["Teemo", "Quinn", "Kayle", "Vayne", "Gangplank"]
        else:
            best = ["Poppy", "Amumu", "Sejuani", "Vi", "Jarvan IV"] if len(divers) >= 2 else ["Vi", "Jarvan IV", "Viego", "Nocturne", "Amumu"]
            avoid = ["Karthus", "Evelynn", "Nidalee", "Kindred", "Master Yi"]
        return {
            "mode": "vs_draft",
            "title": f"Mejores picks para {role} según el Draft Enemigo",
            "subtitle": "Se actualiza automáticamente al marcar tu campeón o revelarse tu rival",
            "left_type": "strong",
            "left_label": "🎯 Recomendados contra este Draft",
            "left": _build_list(best, mark_draft=False),
            "right_type": "weak",
            "right_label": "🔻 Picks arriesgados contra este Draft",
            "right": _build_list(avoid, mark_draft=False),
            "champ": role,
            "weak": _build_list(avoid, mark_draft=False),
            "strong": _build_list(best, mark_draft=False),
        }

    # Modo 3: Ya elegiste o marcaste tu campeón -> Débil contra / Fuerte contra cruzado con draft enemigo
    entry = _lookup_champ_matchups(cn, role)
    weak_list = _build_list(entry["weak"], exclude=cn, mark_draft=True)
    strong_list = _build_list(entry["strong"], exclude=cn, mark_draft=True)
    return {
        "mode": "my_champ",
        "title": f"{cn} · Counters y Matchups",
        "subtitle": "Enemigos en tu draft actual se resaltan automáticamente",
        "left_type": "weak",
        "left_label": "🔻 Débil contra (cuidado en línea)",
        "left": weak_list,
        "right_type": "strong",
        "right_label": "🔺 Fuerte contra (ventaja de matchup)",
        "right": strong_list,
        "champ": cn,
        "weak": weak_list,
        "strong": strong_list,
    }


_MIKAEL_ELIGIBLE_SUPPORTS = {
    # Enchanters
    "Lulu", "Janna", "Milio", "Nami", "Soraka", "Sona", "Yuumi", "Renata Glasc", "Seraphine", "Karma",
    # Utilidad / Peel / Engage de Soporte
    "Thresh", "Braum", "Rakan", "Bard", "Taric", "Tahm Kench", "Leona", "Nautilus", "Alistar",
}
_CLEANSEABLE_HARD_CC_CHAMPS = {
    # Stun, Root, Charm, Fear, Taunt, Sleep (SÍ limpiables por Bendición de Mikael; excluye Knockups y Supresiones)
    "Ashe", "Varus", "Twisted Fate", "Morgana", "Leona", "Sejuani", "Lissandra", "Ahri", "Lux",
    "Amumu", "Zoe", "Fiddlesticks", "Annie", "Veigar", "Elise", "Seraphine", "Neeko", "Vex",
    "Rammus", "Shen", "Galio", "Taric", "Pantheon", "Syndra", "Lillia", "Bard", "Swain", "Zyra",
    "Irelia", "Renekton", "Jax", "Hwei",
}
_AP_ITEM_IDS = {
    "4633", "4629", "3115", "3100", "4645", "4646", "3089", "3157", "3135", "3137",
    "6655", "6653", "3116", "3102", "3152", "2503", "3118", "3165", "6657", "4628",
    "3040", "3003", "3041", "3020", "4005", "3802", "3145", "1058", "1026", "3108",
}
_AD_ITEM_IDS = {
    "6672", "3031", "3072", "6676", "6692", "3153", "3078", "3071", "3074", "3748",
    "6698", "3142", "3814", "6697", "6701", "3036", "3033", "3508", "3032", "6610",
    "3161", "3053", "6333", "3026", "6694", "3139", "6673", "3091", "3302", "2523",
}


def _detect_damage_type(cname: str, items_lower: list[str], item_ids: list[str] | None = None) -> str:
    """Detecta el tipo de daño real (AP vs AD) priorizando ítems comprados (IDs y nombres), con respaldo por campeón."""
    clean_ids = {str(x).strip() for x in (item_ids or []) if str(x).strip().isdigit() and int(str(x).strip()) > 0}
    ap_id_cnt = len(clean_ids & _AP_ITEM_IDS)
    ad_id_cnt = len(clean_ids & _AD_ITEM_IDS)
    ap_kw_cnt = sum(1 for it in items_lower if any(k in it for k in AP_ITEM_KEYWORDS))
    ad_kw_cnt = sum(1 for it in items_lower if any(k in it for k in AD_ITEM_KEYWORDS))
    ap_score = max(ap_id_cnt, ap_kw_cnt)
    ad_score = max(ad_id_cnt, ad_kw_cnt)
    if ap_score > ad_score:
        return "AP"
    if ad_score > ap_score:
        return "AD"
    return "AP" if (cname in AP_THREAT_CHAMPS or cname in AP_TANK_SUPPORT_CHAMPS) else "AD"


def _build_deterministic_cs_tip(
    champ: str,
    role: str,
    opp: str | None,
    clean_enemies: list[str],
    summoner_str: str,
    cc_enemies: list[str],
    dive_enemies: list[str],
) -> str:
    """Fallback determinista corto (1-2 frases) para ⚒️ Consejo del Coach en Fase 1 (5 roles)."""
    vs_txt = f"contra {opp}" if opp else (f"contra {', '.join(clean_enemies[:2])}" if clean_enemies else "en fase de líneas")
    threat_note = ""
    _immobile_fallback = {
        "Kog'Maw", "Jinx", "Aphelios", "Varus", "Ashe", "Twitch", "Miss Fortune", "Jhin", "Sivir", "Smolder",
        "Xerath", "Vel'Koz", "Orianna", "Viktor", "Syndra", "Hwei", "Lux", "Brand",
    }
    if dive_enemies:
        if normalize_champ_name(champ) in _immobile_fallback:
            threat_note = f" Guarda tu CC y posicionamiento (Flash) para frenar la entrada de {dive_enemies[0]}."
        else:
            threat_note = f" Guarda tu movilidad o CC para frenar la entrada de {dive_enemies[0]}."
    elif cc_enemies:
        threat_note = f" Respeta el rango de control de {cc_enemies[0]} antes de comprometer tu posición."
    if role == "Support":
        return f"Con {champ} {vs_txt}, pelea el control de arbustos y el nivel 2 en botlane para marcar el ritmo de la línea.{threat_note or ' Prioriza visión en río al min 3:00 y protege a tu ADC en cada intercambio.'}"
    if role == "Jungla":
        return f"Con {champ} en Jungla, planifica tu primer recorrido hacia el carril con más CC aliado y llega a tiempo al cangrejo.{threat_note or ' Trackea el inicio del jungla rival para avisar posibles ganks al min 3:15.'}"
    if role == "Top":
        return f"Con {champ} {vs_txt}, gestiona el rebote de las primeras 3 oleadas para intercambiar con ventaja de nivel.{threat_note or ' Coloca visión en río antes de empujar hacia su torre.'}"
    if role == "Mid":
        return f"Con {champ} {vs_txt}, busca prioridad de oleada para apoyar al jungla en río sin regalarte a ganks.{threat_note or ' Castiga sus enfriamientos clave y rota primero a objetivos tempranos.'}"
    return f"Con {champ} {vs_txt}, prioriza llegar primero a nivel 2 sin regalar vida gratis y sostén tu posicionamiento detrás de tu frontline.{threat_note or f' Aprovecha {summoner_str} para salir limpio de los intercambios clave.'}"


def _build_deterministic_live_tip(
    champ: str,
    role: str,
    build_style: str,
    ordered_slots: list[dict],
    threats: dict,
    game_mode: str = "CLASSIC",
    is_full_build: bool = False,
    elixir_name: str | None = None,
) -> str:
    """Fallback determinista corto (1-2 frases) para ⚒️ Consejo del Coach en Fase 2 (5 roles)."""
    next_slot = next((s for s in ordered_slots if s.get("status") == "next"), None)
    core1 = ordered_slots[0].get("name") if ordered_slots else ""
    next_name = (next_slot or {}).get("name") or core1
    fed_list = threats.get("fed_enemies") or []
    cc_list = threats.get("cc_threats") or []
    healers = threats.get("healers") or []

    if fed_list:
        focus = f"Tu mayor amenaza ahora es {fed_list[0]}: respeta su rango y no pelees sin tu equipo cerca."
    elif cc_list:
        focus = f"Espera a que {cc_list[0]} gaste su control de masas antes de comprometer tu posición en la pelea."
    elif healers:
        focus = f"Coordina el foco sobre {healers[0]} para cortar su sustain en teamfights."
    else:
        focus = "Juega alrededor de tus picos de poder y evita peleas aisladas sin ventaja numérica."

    if is_full_build:
        elx_txt = f"Compra {elixir_name} (500g)" if elixir_name else "Compra tu Elixir (500g)"
        if role == "Support":
            return f"Build completa con {champ}: {elx_txt} antes de la pelea decisiva, prioriza visión en accesos y guarda tu CC para proteger a tu carry. {focus}"
        if role == "Jungla":
            return f"Build completa con {champ}: {elx_txt}, controla el flanco del objetivo decisivo y asegura el Smite sin aislarte. {focus}"
        if role == "Top":
            return f"Build completa con {champ}: {elx_txt}, prepara ángulo de flanqueo o frontline sobre el carry enemigo en la pelea final. {focus}"
        if role == "Mid":
            return f"Build completa con {champ}: {elx_txt}, busca ángulo seguro de poke/burst sobre objetivos prioritarios sin quedar expuesto. {focus}"
        return f"Build completa con {champ}: {elx_txt} antes de la pelea decisiva, mantén posicionamiento al máximo alcance y golpea al objetivo más cercano seguro. {focus}"

    if role == "Support":
        return f"Con {champ} ({build_style}), prioriza {next_name} mientras aseguras visión en accesos a objetivos y proteges a tu carry principal. {focus}"
    if role == "Jungla":
        return f"Con {champ} ({build_style}), acelera {next_name} y llega primero al setup de Dragón o Heraldo con tu equipo. {focus}"
    if role == "Top":
        return f"Con {champ} ({build_style}), busca tu pico con {next_name} para presionar línea lateral o flanquear en peleas de objetivo. {focus}"
    if role == "Mid":
        return f"Con {champ} ({build_style}), aprovecha tu pico de {next_name} para controlar el centro del mapa y golpear desde ángulo seguro. {focus}"
    return f"Con {champ} ({build_style}), completa {next_name} para maximizar tu DPS sostenido desde la retaguardia sin exponerte al engage rival. {focus}"


def _validate_gemini_tip(
    tip: str | None,
    role: str,
    build_items: list[str] | None = None,
    build_style: str = "",
    recommended_spell: str = "",
    archetype: str = "",
    enemy_names: list[str] | None = None,
) -> str | None:
    """
    Filtro de seguridad post-respuesta para ⚒️ CONSEJO DEL COACH (Fase 1 y Fase 2).
    Descarta consejos que violen reglas de rol o mencionen ítems de _STRICT_GHOST_ITEMS
    que NO estén en build_items (sin depender solo de verbos de compra), permitiendo únicamente
    menciones explícitamente ligadas a un campeón rival (ej. 'el Velo de la Banshee de Ahri').
    """
    raw = str(tip or "").strip()
    if len(raw) < 12:
        return None
    # Normalizar apóstrofes tipográficos y comas para atrapar variantes ("Jak’Sho", "Jak'Sho, el Proteico", etc.)
    def _norm_txt(s: str) -> str:
        return re.sub(r"[’`´]", "'", str(s or "").lower())

    low = _norm_txt(raw)
    role_l = str(role or "").strip().lower()
    is_sup = role_l in ("support", "soporte", "utility", "sup")
    style_l = str(build_style or "").lower()
    arch_l = str(archetype or "").lower()
    is_ap_or_tank_or_sup = is_sup or ("ap" in style_l) or ("mago" in arch_l) or ("tanque" in arch_l) or ("soporte" in arch_l)

    if is_sup and any(
        k in low
        for k in ("farmea", "farmear", "farmeo", "cs/m", "last-hit", "lasthit", "líneas laterales", "lineas laterales", "línea lateral", "linea lateral")
    ):
        return None

    spell_l = str(recommended_spell or "").lower()
    if ("purific" in low or "cleanse" in low) and ("purific" not in spell_l):
        return None

    enemy_lows = [_norm_txt(normalize_champ_name(e)) for e in (enemy_names or []) if e]

    def _is_explicitly_enemy_item(text_low: str, item_kw: str) -> bool:
        # Si el ítem va precedido por "tu / tus / su" ("tu Jak'Sho"), SIEMPRE es atribución propia -> rechazar
        if re.search(r"\b(?:tu|tus|su)\s+" + re.escape(item_kw), text_low):
            return False
        # Permitir únicamente si en una ventana local de ±35 caracteres alrededor de la mención aparece ligado a un rival real
        for m in re.finditer(re.escape(item_kw), text_low):
            start_w = max(0, m.start() - 35)
            end_w = min(len(text_low), m.end() + 35)
            win = text_low[start_w:end_w]
            if re.search(re.escape(item_kw) + r"[^.;,]{0,16}\b(?:del\s+rival|de\s+los\s+rivales|enemig\w*)", win):
                continue
            linked_to_enemy = False
            for en in enemy_lows:
                if re.search(re.escape(item_kw) + r"[^.;,]{0,14}\bde\s+" + re.escape(en) + r"\b", win):
                    linked_to_enemy = True
                    break
                if re.search(r"\b" + re.escape(en) + r"\b[^.;,]{0,24}\b(?:tiene|lleva|arm[óo]|compr[óo])\b[^.;,]{0,24}" + re.escape(item_kw), win):
                    linked_to_enemy = True
                    break
            if not linked_to_enemy:
                return False
        return True

    build_joined = _norm_txt(" | ".join(str(x or "") for x in (build_items or [])))
    if build_items:
        _STRICT_GHOST_ITEMS = [
            (("lord dominik", "recuerdos de lord dominik"), ("dominik",)),
            (("recordatorio mortal", "recordatorio letal"), ("recordatorio",)),
            (("fajín de mercurio", "fajin de mercurio", "qss"), ("cimitarra", "mercurial", "fajín", "fajin")),
            (("cimitarra mercurial",), ("cimitarra",)),
            (("rencor de serylda", "serylda"), ("serylda",)),
            (("matakrakens", "verdugo de krakens"), ("kraken",)),
            (("rey arruinado",), ("arruinado",)),
            (("cuchilla oscura",), ("cuchilla oscura",)),
            (("bendición de mikael", "bendicion de mikael", "mikael"), ("mikael",)),
            (("grebas glotonas",), ("glotonas",)),
            (("filo del infinito", "filo infinito"), ("infinito",)),
            # Defensivos / AP / Botas / Soporte que NO deben aparecer si no están en build_items
            (("velo de la banshee", "banshee"), ("banshee",)),
            (("reloj de arena de zhonya", "zhonya"), ("zhonya",)),
            (("promesa del caballero",), ("promesa del caballero",)),
            (("botas de mercurio",), ("botas de mercurio",)),
            (("punteras de acero",), ("punteras de acero",)),
            (("relicario de los solari", "solari"), ("solari",)),
            (("convergencia de zeke", "zeke"), ("zeke",)),
            # Ítems de tanque / frontline / luchador
            (("jak'sho", "jaksho"), ("jak'sho", "jaksho")),
            (("corazón de acero", "corazon de acero"), ("corazón de acero", "corazon de acero")),
            (("fuerza de la naturaleza",), ("fuerza de la naturaleza",)),
            (("guantelete de hielo", "guantelete de escarcha"), ("guantelete",)),
            (("presagio de randuin", "randuin"), ("randuin",)),
            (("placa del hombre muerto", "hombre muerto"), ("hombre muerto",)),
            (("máscara abisal", "mascara abisal"), ("abisal",)),
            (("rukerno kaénico", "rukerno kaenico", "rookern", "rukerno"), ("rukerno", "rookern", "kaénico", "kaenico")),
            (("cielo desgarrado",), ("desgarrado",)),
            (("rostro espiritual",), ("rostro espiritual",)),
            (("armadura de warmog", "warmog"), ("warmog",)),
            (("desesperanza eterna", "desesperación infinita", "desesperacion infinita"), ("desesper",)),
        ]
        for mention_keys, allowed_keys in _STRICT_GHOST_ITEMS:
            for mk in mention_keys:
                if mk in low and not _is_explicitly_enemy_item(low, mk):
                    if not any(ak in build_joined for ak in allowed_keys):
                        return None

    if is_ap_or_tank_or_sup:
        _FORBIDDEN_AD_FOR_AP = (
            "lord dominik", "recordatorio mortal", "serylda", "matakrakens",
            "rey arruinado", "cuchilla oscura", "grebas glotonas", "fajín de mercurio", "fajin de mercurio",
        )
        for mk in _FORBIDDEN_AD_FOR_AP:
            if mk in low and not _is_explicitly_enemy_item(low, mk):
                if not build_items or not any(k in build_joined for k in ("dominik", "recordatorio", "serylda", "kraken", "arruinado", "cuchilla oscura", "glotonas")):
                    return None

    return raw


# Palabras clave de ítems conocidos para verificar coherencia entre "POR QUÉ ESTA BUILD AHORA" y los ítems reales
_REASON_ITEM_SIGNATURES: list[tuple[tuple[str, ...], tuple[str, ...]]] = [
    (("velo de la banshee", "banshee"), ("banshee",)),
    (("reloj de arena de zhonya", "zhonya"), ("zhonya",)),
    (("morellonomicón", "morellonomicon", "morello"), ("morello",)),
    (("báculo del vacío", "baculo del vacio"), ("vacío", "vacio")),
    (("flor de la cripta", "cripta"), ("cripta",)),
    (("sombrero mortífero de rabadon", "rabadon"), ("rabadon",)),
    (("llamasombría", "llamasombria"), ("llamasombr",)),
    (("lumbría", "lumbria", "tormento de liandry", "liandry"), ("lumbr", "liandry")),
    (("maldición del liche", "perdición del liche", "liche"), ("liche",)),
    (("compañero de luden", "luden"), ("luden",)),
    (("cinturón cohete", "cinturon cohete"), ("cohete",)),
    (("diente de nashor", "nashor"), ("nashor",)),
    (("recordatorio mortal", "recordatorio letal"), ("recordatorio",)),
    (("recuerdos de lord dominik", "lord dominik"), ("dominik",)),
    (("cimitarra mercurial",), ("cimitarra",)),
    (("fauces de malmortius", "malmortius"), ("malmortius",)),
    (("ángel guardián", "angel guardian"), ("guardián", "guardian")),
    (("filo del infinito", "filo infinito"), ("infinito",)),
    (("huracán de runaan", "runaan"), ("runaan",)),
    (("bailarín espectral", "bailarin espectral"), ("bailarín", "bailarin")),
    (("matakrakens", "verdugo de krakens"), ("kraken",)),
    (("espada del rey arruinado", "rey arruinado"), ("arruinado",)),
    (("espadafuria de guinsoo", "guinsoo"), ("guinsoo",)),
    (("terminus",), ("terminus",)),
    (("rencor de serylda", "serylda"), ("serylda",)),
    (("cuchilla oscura",), ("cuchilla oscura",)),
    (("danza de la muerte", "baile de la muerte"), ("muerte",)),
    (("guantelete de sterak", "sterak"), ("sterak",)),
    (("sierraespada quimopunk", "sierraespada quimpunk", "quimopunk", "quimpunk"), ("quimopunk", "quimpunk")),
    (("malla de espinas", "cota de espinas"), ("espinas",)),
    (("rookern kaénico", "rukerno kaénico", "rukerno kaenico", "rookern", "rukerno"), ("rookern", "rukerno", "kaénico", "kaenico")),
    (("jak'sho",), ("jak'sho",)),
    (("presagio de randuin", "randuin"), ("randuin",)),
    (("corazón de hielo", "corazon de hielo"), ("corazón de hielo", "corazon de hielo")),
    (("bendición de mikael", "mikael"), ("mikael",)),
    (("fuerza de la trinidad", "trinidad"), ("trinidad",)),
    (("manamune", "muramana"), ("manamune", "muramana")),
    (("lanza de shojin", "shojin"), ("shojin",)),
    (("espada fantasma de youmuu", "youmuu"), ("youmuu",)),
    (("el coleccionista", "la recaudadora"), ("coleccionista", "recaudadora")),
    (("eclipse",), ("eclipse",)),
    (("cielo desgarrado", "sundered sky"), ("cielo desgarrado", "desgarrado")),
    (("descarga tormentosa", "sobrecarga tormentosa", "stormsurge"), ("tormentosa", "stormsurge")),
    (("hexoptics", "c44"), ("hexoptics", "c44")),
    (("arcoescudo inmortal", "arcoescudo"), ("arcoescudo",)),
    (("hidra voraz", "hidra titánica", "hidra titanica", "hidra profana"), ("hidra",)),
    (("medallón de los solari", "relicario de los solari", "solari"), ("solari", "relicario")),
    (("promesa del caballero", "voto del caballero"), ("caballero", "promesa")),
    (("convergencia de zeke", "zeke"), ("zeke",)),
    (("antorcha de fuego negro", "fuego negro"), ("fuego negro", "antorcha")),
    (("vara de las edades",), ("edades",)),
    (("creagrietas",), ("creagrietas",)),
    (("impulso cósmico", "impulso cosmico"), ("impulso",)),
    (("cañón de fuego rápido", "canon de fuego rapido"), ("cañón", "canon")),
    (("hojas de aceleración de navori", "navori"), ("navori",)),
    (("puñal de statikk", "statikk"), ("statikk",)),
    (("flechas salvajes de yun tal", "yun tal"), ("yun tal",)),
    (("la sanguinaria", "sanguinaria"), ("sanguinaria",)),
    (("filo de la noche",), ("filo de la noche",)),
    (("oportunidad",), ("oportunidad",)),
    (("cicloespada voltaica", "cicloespada"), ("cicloespada",)),
    (("rompecascos",), ("rompecascos",)),
    (("corazón de acero", "corazon de acero"), ("acero",)),
    (("égida de fuego solar", "egida de fuego solar", "fuego solar"), ("fuego solar",)),
    (("redención", "redencion"), ("redención", "redencion")),
    (("pebetero ardiente", "incensario ardiente", "pebetero", "incensario"), ("pebetero", "incensario")),
    (("báculo de agua fluyente", "baculo de agua fluyente", "agua fluyente"), ("agua fluyente",)),
    (("renovador de piedra lunar", "piedra lunar", "moonstone"), ("piedra lunar", "renovador", "moonstone")),
    (("núcleo del alba", "nucleo del alba", "dawncore"), ("núcleo del alba", "nucleo del alba", "dawncore")),
    (("mandato imperial",), ("mandato",)),
    (("canción de batalla de shurelya", "cancion de batalla de shurelya", "shurelya"), ("shurelya",)),
    (("ecos de helia", "helia"), ("helia",)),
    (("abrecaminos", "pionero", "trailblazer"), ("abrecaminos", "pionero", "trailblazer")),
    (("placa del hombre muerto", "hombre muerto", "dead man"), ("hombre muerto", "dead man")),
    (("desesperanza eterna", "desesperación eterna", "unending despair"), ("desesperanza", "desesperación", "despair")),
    (("rostro espiritual", "spirit visage"), ("rostro espiritual", "visage")),
    (("armadura de warmog", "warmog"), ("warmog",)),
    (("máscara abisal", "mascara abisal", "abyssal"), ("abisal", "abyssal")),
    (("fuerza de la naturaleza", "force of nature"), ("naturaleza",)),
    (("guantelete de hielo", "iceborn"), ("guantelete de hielo", "iceborn")),
    (("resplandor vacío", "resplandor vacio", "hollow radiance"), ("resplandor", "radiance")),
    (("malignidad", "maldad", "malignance"), ("malignidad", "maldad", "malignance")),
    (("final del ingenio", "wit's end"), ("ingenio", "wit's end")),
    (("rompeavances", "stridebreaker"), ("rompeavances", "stridebreaker")),
    (("filo de la tormenta", "stormrazor"), ("filo de la tormenta", "stormrazor")),
    (("cetro de cristal de rylai", "rylai"), ("rylai",)),
    (("enfoque al horizonte", "horizon focus"), ("horizonte", "horizon")),
    (("colmillos de serpiente", "serpent's fang"), ("serpiente", "serpent")),
    (("abrazo del serafín", "abrazo del serafin", "serafín", "serafin", "báculo del arcángel", "arcángel", "arcangel"), ("serafín", "serafin", "arcángel", "arcangel")),
]

_DDRAGON_COMPLETED_ITEM_NAMES_CACHE: list[str] | None = None


def _get_ddragon_completed_item_names() -> list[str]:
    """Carga una sola vez los nombres oficiales es_MX de ítems completos (>= 1800g) desde Data Dragon."""
    global _DDRAGON_COMPLETED_ITEM_NAMES_CACHE
    if _DDRAGON_COMPLETED_ITEM_NAMES_CACHE is None:
        names: list[str] = []
        try:
            from ddragon_sync import ITEM_ES_MX_PATH, read_json_cache
            raw = read_json_cache(ITEM_ES_MX_PATH)
            data = raw.get("data", {}) if isinstance(raw, dict) else {}
            seen: set[str] = set()
            for obj in data.values():
                if not isinstance(obj, dict):
                    continue
                gold = int((obj.get("gold") or {}).get("total", 0) or 0)
                if gold < 1800:
                    continue
                nm = str(obj.get("name") or "").strip().lower()
                if len(nm) >= 6 and nm not in seen:
                    seen.add(nm)
                    names.append(nm)
        except Exception:
            pass
        _DDRAGON_COMPLETED_ITEM_NAMES_CACHE = names
    return _DDRAGON_COMPLETED_ITEM_NAMES_CACHE


def _describe_actual_item_reason(item_name: str, threats: dict) -> str:
    """Genera una razón breve y precisa en español LAS basada en un ítem realmente presente en la build."""
    low = item_name.lower()
    if "zeke" in low:
        return f"{item_name} potencia tus engages con ralentización y daño en área alrededor de tu definitiva."
    if any(k in low for k in ("rukerno", "kaénico", "kaenico", "rookern")):
        return f"{item_name} te da un escudo mágico regenerable y gran resistencia mágica contra el burst/poke AP rival."
    if any(k in low for k in ("promesa del caballero", "promesa", "caballero")):
        return f"{item_name} redirige parte del daño que recibe tu carry principal y te cura con su daño en teamfights."
    if any(k in low for k in ("solari", "relicario")):
        return f"{item_name} aporta un escudo en área decisivo para absorber el burst y los engages rivales sobre tu equipo."
    if "mikael" in low:
        return f"{item_name} limpia al instante el CC duro sobre tu carry principal y lo cura en plena pelea."
    if any(k in low for k in ("redención", "redencion")):
        return f"{item_name} ofrece curación en área de gran alcance para girar teamfights alrededor de objetivos."
    if any(k in low for k in ("corazón de hielo", "corazon de hielo", "corazón congelado", "corazon congelado")):
        return f"{item_name} reduce la velocidad de ataque de los auto-atacantes rivales y suma armadura + maná."
    if "randuin" in low:
        return f"{item_name} reduce el daño crítico recibido y frena a los carries AD rivales con su activa."
    if any(k in low for k in ("hombre muerto", "pionero", "abrecaminos", "trailblazer")):
        return f"{item_name} suma velocidad de movimiento y armadura para rotar primero y forzar engages."
    if any(k in low for k in ("máscara abisal", "mascara abisal")):
        return f"{item_name} reduce la resistencia mágica cercana para amplificar el daño AP de tu equipo mientras tanqueas."
    if any(k in low for k in ("shurelya", "incensario", "pebetero", "agua fluyente", "renovador", "piedra lunar", "núcleo del alba", "nucleo del alba", "helia", "mandato")):
        return f"{item_name} amplifica la utilidad, curaciones/escudos o velocidad de tu equipo en peleas."
    if "zhonya" in low:
        return f"{item_name} te da estasis clave para sobrevivir al burst o engage enemigo tras entrar."
    if "banshee" in low:
        return f"{item_name} aporta resistencia mágica y escudo de hechizos para evitar que un CC corte tu entrada."
    if any(k in low for k in ("cota de espinas", "malla de espinas", "espinas")):
        healers = threats.get("healers") or []
        all_en = threats.get("all_enemy_names") or []
        ad_en = [en for en in all_en if (threats.get("damage_types") or {}).get(en) == "AD"]
        targets = list(dict.fromkeys(healers + ad_en))[:3]
        target_txt = f" de {', '.join(targets)}" if targets else " rivales"
        return f"Cota de Espinas corta la curación y castiga los autoataques{target_txt}."
    if any(k in low for k in ("morello", "recordatorio", "quimopunk", "quimpunk")):
        healers = ", ".join(threats.get("healers", [])[:3])
        extra = f" frente a {healers}" if healers else ""
        return f"{item_name} aplica Heridas Graves{extra} para cortar la curación rival."
    if any(k in low for k in ("vacío", "vacio", "cripta", "dominik", "serylda", "terminus", "cuchilla oscura")):
        return f"{item_name} aporta penetración clave para derretir a la frontline enemiga."
    if any(k in low for k in ("liche", "tormentosa", "rabadon", "llamasombr", "infinito", "lumbr", "liandry")):
        return f"{item_name} multiplica tu pico de daño en mid/late game para cerrar peleas rápido."
    if any(k in low for k in ("malmortius", "fuerza de la naturaleza", "final del ingenio")):
        return f"{item_name} refuerza tu resistencia mágica contra las amenazas AP del equipo rival."
    if "cimitarra" in low:
        return f"{item_name} te da limpieza contra el control de masas pesado del rival."
    if any(k in low for k in ("cañón de fuego rápido", "canon de fuego rapido", "fuego rápido", "fuego rapido", "rapid firecannon")):
        return f"{item_name} añade alcance extra seguro para poke, headshots y golpear sin exponerte al engage rival."
    if "yun tal" in low:
        return f"{item_name} acelera tu escalado de crítico y velocidad de ataque para dominar peleas sostenidas."
    if "rey arruinado" in low:
        return f"{item_name} derrite objetivos con alta vida y te da robo de vida + ralentización para kitear."
    if "sanguinaria" in low:
        return f"{item_name} suma alto robo de vida y escudo defensivo para sostenerte en peleas prolongadas."
    if "coleccionista" in low:
        return f"{item_name} potencia tu pico temprano con letalidad, crítico y ejecución sobre objetivos blandos."
    if any(k in low for k in ("matakrakens", "kraken")):
        return f"{item_name} añade daño sostenido cada tres ataques para castigar objetivos en peleas largas."
    if "runaan" in low:
        return f"{item_name} multiplica tu daño en área y presión de oleadas en teamfights agrupadas."
    if any(k in low for k in ("bailarín", "bailarin")):
        return f"{item_name} maximiza tu velocidad de ataque y movilidad para kitear sin perder posición."
    if any(k in low for k in ("hexóptica", "hexoptica", "filo de la tormenta")):
        return f"{item_name} potencia tu primer disparo y movilidad para controlar trades cortos y teamfights."
    if "navori" in low:
        return f"{item_name} reduce tus enfriamientos con cada ataque básico para encadenar habilidades sin pausa."
    if "guinsoo" in low:
        return f"{item_name} amplifica tus efectos al impacto para escalar tu DPS sostenido contra frontline."
    if any(k in low for k in ("trinidad", "cielo desgarrado", "eclipse", "shojin", "hidra", "rompeavances")):
        return f"{item_name} refuerza tu duelo, aguante y presión sostenida en escaramuzas y peleas de equipo."
    if any(k in low for k in ("luden", "antorcha", "malignidad", "vara de las edades", "impulso cósmico", "impulso cosmico", "rylai")):
        return f"{item_name} potencia tu control de pelea, enfriamientos y daño mágico constante en teamfights."
    if any(k in low for k in ("guardián", "guardian", "arcoescudo", "sterak", "muerte", "jak'sho")):
        return f"{item_name} suma supervivencia decisiva para aguantar el foco en teamfights."
    return f"{item_name} complementa tu núcleo actual y mantiene presión constante contra la composición rival."


def _ensure_reasons_match_build(
    reasons: list[str],
    resolved_items: list[dict],
    threats: dict,
) -> list[str]:
    """
    Garantiza que las razones en 'POR QUÉ ESTA BUILD AHORA' jamás mencionen ítems
    que no estén realmente presentes en la build actual; si alguno fue reemplazado,
    genera una razón coherente desde los ítems situacionales/defensivos reales.
    """
    actual_names = [str(x.get("name") or "").strip() for x in resolved_items if x and x.get("name")]
    actual_joined = " | ".join(actual_names).lower()
    dd_completed_names = _get_ddragon_completed_item_names()

    filtered: list[str] = []
    seen_item_sigs: set[int] = set()
    has_enemy_marksman = any(en in ADC_CHAMPS for en in (threats.get("all_enemy_names") or []))
    for txt in reasons or []:
        t_clean = re.sub(r"\bMalla de Espinas\b", "Cota de Espinas", str(txt or ""), flags=re.IGNORECASE)
        t_low = t_clean.lower()
        if "espinas" in t_low and "tirador" in t_low and not has_enemy_marksman:
            t_clean = _describe_actual_item_reason("Cota de Espinas", threats)
            t_low = t_clean.lower()
        has_ghost_item = False
        matched_sigs: list[int] = []
        for sig_idx, (mention_keys, build_keys) in enumerate(_REASON_ITEM_SIGNATURES):
            if any(mk in t_low for mk in mention_keys):
                if not any(bk in actual_joined for bk in build_keys):
                    has_ghost_item = True
                    break
                matched_sigs.append(sig_idx)
        # Barrido dinámico contra Data Dragon: cualquier ítem completo (>=1800g) mencionado que NO esté en la build final
        if not has_ghost_item and dd_completed_names:
            for dd_nm in dd_completed_names:
                if dd_nm in t_low and dd_nm not in actual_joined:
                    has_ghost_item = True
                    break
        # Evitar dos viñetas hablando del mismo ítem (ej. Zhonya repetido en 2 líneas en Locke)
        if not has_ghost_item and matched_sigs and any(si in seen_item_sigs for si in matched_sigs):
            continue
        if not has_ghost_item and t_clean not in filtered:
            filtered.append(t_clean)
            seen_item_sigs.update(matched_sigs)

    # Completar hasta 2 razones coherentes usando exclusivamente ítems reales de la build mostrada (situacionales primero, luego núcleo)
    non_boot_names = [
        str(x.get("name") or "").strip()
        for x in resolved_items
        if x and x.get("name") and str(x.get("slot") or "").lower() != "botas"
    ]
    sit_candidates = non_boot_names[2:] + non_boot_names[:2]
    for cname in sit_candidates:
        if len(filtered) >= 2:
            break
        gen = _describe_actual_item_reason(cname, threats)
        gen_low = gen.lower()
        gen_sigs = [si for si, (mks, _) in enumerate(_REASON_ITEM_SIGNATURES) if any(mk in gen_low for mk in mks)]
        if gen_sigs and any(si in seen_item_sigs for si in gen_sigs):
            continue
        if gen not in filtered:
            filtered.append(gen)
            seen_item_sigs.update(gen_sigs)

    if not filtered:
        core_candidates = [x.get("name", "") for x in resolved_items[1:3] if x and x.get("name")]
        if core_candidates:
            filtered.append(_describe_actual_item_reason(core_candidates[0], threats))
        else:
            filtered.append("Comp equilibrada: sigue el núcleo estándar y adapta tus últimos ítems según el rival más feedeado.")
    return filtered[:2]


_BLOODSONG_SUPPORTS = {"Senna", "Poppy", "Pyke", "Pantheon", "Camille", "Ashe", "Bard"}
_ZAZZAK_SUPPORTS = {"Lux", "Brand", "Zyra", "Xerath", "Vel'Koz", "Neeko", "Morgana", "Swain", "Hwei", "Mel", "Karma", "Teemo"}
_DREAM_MAKER_SUPPORTS = {"Lulu", "Janna", "Nami", "Soraka", "Milio", "Sona", "Seraphine", "Yuumi", "Renata Glasc", "Ivern"}


def get_support_evolution_advice(
    champ: str,
    archetype: str,
    enemies: list[str] | list[dict],
    map_id: str = "11",
) -> dict | None:
    """
    Recomienda la evolución oficial del Atlas Mundial para Soporte según campeón y draft enemigo:
    3876 Trineo del Solsticio | 3869 Oposición Celestial | 3877 Canto de Sangre |
    3871 Reino de Zaz'Zak | 3870 Creador de Sueños.
    """
    if map_id != "11":
        return None
    cn = normalize_champ_name(champ)
    enemy_names = [
        normalize_champ_name(e.get("champion", "") if isinstance(e, dict) else str(e))
        for e in (enemies or [])
    ]
    burst_enemies = sum(1 for en in enemy_names if en in AD_ASSASSIN_DIVE_CHAMPS)

    if cn in _BLOODSONG_SUPPORTS:
        iid, fallback_name = "3877", "Canto de Sangre"
        reason = f"Activa Brillo tras tus habilidades con {cn} para amplificar el daño de tu equipo sobre el objetivo."
    elif cn in _ZAZZAK_SUPPORTS:
        iid, fallback_name = "3871", "Reino de Zaz'Zak"
        reason = f"Añade daño mágico extra en área a tu poke de habilidades con {cn}."
    elif cn in _DREAM_MAKER_SUPPORTS:
        iid, fallback_name = "3870", "Creador de Sueños"
        reason = f"Potencia tus escudos y curaciones con {cn} dando daño extra y reducción al aliado."
    elif cn in SUPPORT_TANK_CHAMPS or archetype == "Tanque":
        if burst_enemies >= 2 or cn in ("Blitzcrank", "Alistar"):
            iid, fallback_name = "3869", "Oposición Celestial"
            reason = "Escudo de reducción de daño al entrar frente a composición rival con alto burst/asesinos."
        else:
            iid, fallback_name = "3876", "Trineo del Solsticio"
            reason = f"Tu CC con {cn} cura y da velocidad de movimiento al instante a ti y a tu aliado cercano."
    else:
        iid, fallback_name = "3870", "Creador de Sueños"
        reason = "Opción segura de utilidad para potenciar a tu carry en peleas de equipo."

    resolved = resolve_item(iid, map_id="11", archetype="Soporte")
    name = resolved.get("name") if (resolved.get("valid") and not resolved.get("replaced")) else fallback_name
    icon = resolved.get("icon") or get_item_icon_url(iid)
    return {
        "id": iid,
        "name": name,
        "icon": icon,
        "reason": reason,
    }


_ALL_CRIT_25_IDS = {
    "3031", "3094", "3046", "3032", "6675", "3095", "2523", "6676",
    "3036", "3033", "6673", "3085", "3508",
}
_SWAP_BOOTS_IDS = {
    "1001", "3006", "3008", "3009", "3020", "3047", "3111", "3158",
    "3168", "3170", "3171", "3172", "3173", "3174", "3175",
}
_PURE_AS_NO_AD_IDS = {"3046", "3094", "3085", "6675"}
_SWAP_UNIQUE_GROUPS = (
    {"3033", "6609", "3165", "3075"},  # Heridas Graves
    {"3036", "3033", "6694"},          # % Penetración Armadura
    {"3135", "3137"},                  # % Penetración Mágica
    {"3053", "3156", "6673"},          # Salvavidas / Lifeline
)
_ARMOR_TANK_SWAP_IDS = {"3143", "3110", "3075", "3742", "3068", "3109", "3002"}
_MR_TANK_SWAP_IDS = {"2504", "4401", "3065", "8020", "2502"}
_DEFENSIVE_SWAP_IDS = {
    "3026", "3157", "3102", "3139", "3053", "3156", "6673", "6333",
    "6665", "3143", "2504", "3110", "3065", "4401", "3075", "3190", "3109",
}


def _truthful_swap_label(item_id: str) -> str:
    """Devuelve una etiqueta 100% veraz según las estadísticas reales del ítem."""
    iid = str(item_id or "").strip()
    if iid == "3033":
        return "Penetración / Anti-curación"
    if iid in {"3036", "6694", "3135", "3137", "3071", "3302"}:
        return "Penetración"
    if iid in {"6609", "3165", "3075"}:
        return "Anti-curación"
    if iid == "3072":
        return "Sustain / Escudo"
    if iid == "3153":
        return "Anti-Tanques / Sustain"
    if iid == "3139":
        return "Anti-CC / Defensa"
    if iid in {"2504", "4401", "3065", "3111"}:
        return "Anti-AP / Defensa"
    if iid in {"3143", "3110", "3047"}:
        return "Anti-AD / Defensa"
    if iid in {"3026", "3157", "3102", "3053", "3156", "6673", "6333", "6665", "3190", "3109"}:
        return "Más aguante / Defensa"
    return "Para más daño"


def _build_full_build_advice(
    champ: str,
    archetype: str,
    ordered_slots: list[dict],
    threats: dict,
    map_id: str = "11",
    role: str = "ADC",
    build_class: str = "",
    durability: str = "",
    is_full_build: bool = True,
) -> dict | None:
    """
    Modo Build Completa (6/6) + Cambios inteligentes de ítems ya comprados en Late Game (5+ ítems).
    Reglas Challenger estrictas:
    - Etiquetas 100% veraces según stats reales del ítem.
    - <= 100% de crítico (jamás sugerir un 5º ítem de crítico).
    - Cero pasivas únicas duplicadas (Heridas Graves, % Pen, Salvavidas).
    - Cero crítico en híbridos/AP/tanques/soportes y cero Botas defensivas en carries blandos.
    - Jamás proponer reemplazar un ítem AD+Crítico por uno de 0 AD bajo 'Para más daño'.
    - En Early/Mid (< 5 ítems), jamás recomendar vender ítems completos (única excepción opcional:
      Botas T2 en frontline/tanques si el daño rival supera 75% de un solo tipo).
    """
    b_class = build_class or get_champion_build_class(champ, archetype)
    dur = durability or get_durability_class(champ, archetype)
    bought_slots = [s for s in (ordered_slots or []) if s.get("status") == "bought" and s.get("id")]
    if not bought_slots:
        return None

    bought_ids = {str(s["id"]).strip() for s in bought_slots}
    boots_slot = next(
        (s for s in bought_slots if str(s["id"]).strip() in _SWAP_BOOTS_IDS and not s.get("in_mission_slot")),
        None,
    )
    non_boots_bought = [s for s in bought_slots if str(s["id"]).strip() not in _SWAP_BOOTS_IDS]
    # Nunca tocar los 2 ítems del núcleo principal (índices 0 y 1 no-botas)
    situational_pool = list(reversed(non_boots_bought[2:]))
    last_sit = situational_pool[0] if situational_pool else None

    dp = threats.get("damage_profile") or {}
    ap_pct = int(dp.get("ap_pct", 50) or 50)
    ad_pct = int(dp.get("ad_pct", 50) or 50)
    heavy_armor = list(threats.get("heavy_armor_enemies") or [])
    heavy_mr = list(threats.get("heavy_mr_enemies") or [])
    healers = list(threats.get("healers") or [])
    fed_enemies = list(threats.get("fed_enemies") or [])
    fed_ap = list(threats.get("fed_ap") or [])
    fed_ad = list(threats.get("fed_ad") or [])
    cc_threats = list(threats.get("cc_threats") or [])

    used_target_ids: set[str] = set()
    used_old_ids: set[str] = set()

    def _try_swap(
        old_slot: dict | None,
        target_id: str,
        reason: str,
        allow_reuse_old: bool = False,
    ) -> dict | None:
        if not old_slot or not old_slot.get("id"):
            return None
        old_id = str(old_slot["id"]).strip()
        tid = str(target_id).strip()
        if not tid or tid == old_id or tid in bought_ids or tid in used_target_ids:
            return None
        if not allow_reuse_old and old_id in used_old_ids:
            return None
        # Regla: cero botas defensivas en carries blandos
        if dur == "squishy_carry" and tid in {"3111", "3047"}:
            return None
        # Regla: jamás bajar daño reemplazando un ítem AD/núcleo por un ítem de 0 AD (ej. Yun Tal -> Bailarín)
        if tid in _PURE_AS_NO_AD_IDS and old_id not in _SWAP_BOOTS_IDS:
            return None
        # Regla: crítico solo en crit_marksman y jamás > 100% (máx 4 ítems de 25% crit)
        if tid in _ALL_CRIT_25_IDS:
            if b_class != "crit_marksman":
                return None
            crit_without_old = sum(
                1 for s in bought_slots
                if s is not old_slot and str(s.get("id") or "").strip() in _ALL_CRIT_25_IDS
            )
            if crit_without_old + 1 > 4:
                return None
        # Regla: cero pasivas únicas duplicadas (Heridas Graves, % Pen, Salvavidas)
        rem_ids = {str(s.get("id") or "").strip() for s in bought_slots if s is not old_slot}
        for grp in _SWAP_UNIQUE_GROUPS:
            if tid in grp and (rem_ids & grp):
                return None

        # Resolver EXACTAMENTE target_id en Data Dragon del mapa actual (rechazar si fue reemplazado por fallback)
        new_obj = resolve_item(tid, map_id=map_id, archetype=archetype)
        if not new_obj.get("valid") or new_obj.get("replaced") or str(new_obj.get("id") or "").strip() != tid:
            return None

        old_g = get_item_total_gold(old_id, map_id=map_id) or 2800
        new_g = get_item_total_gold(tid, map_id=map_id) or 3000
        sell_val = int(round(old_g * 0.70))
        net_cost = max(0, new_g - sell_val)
        used_target_ids.add(tid)
        used_old_ids.add(old_id)
        return {
            "label": _truthful_swap_label(tid),
            "old_id": old_id,
            "old_name": old_slot.get("name", ""),
            "old_icon": old_slot.get("icon", ""),
            "new_id": tid,
            "new_name": new_obj.get("name", ""),
            "new_icon": new_obj.get("icon", ""),
            "net_gold": net_cost,
            "reason": reason,
        }

    # Early / Mid (< 5 ítems comprados y no full build): jamás recomendar vender ítems completos.
    # Única excepción opcional: cambio de Botas T2 en frontline/tanques si el daño enemigo > 75% a un solo tipo.
    if not is_full_build and len(bought_slots) < 5:
        if dur == "bruiser_tank_frontline" and boots_slot:
            b_id = str(boots_slot["id"]).strip()
            boot_swap = None
            if b_id == "3047" and ap_pct >= 76:
                boot_swap = _try_swap(
                    boots_slot,
                    "3111",
                    f"El daño rival es {ap_pct}% mágico — cambiar a Botas de Mercurio te da RM y Tenacidad.",
                )
            elif b_id == "3111" and ad_pct >= 76:
                boot_swap = _try_swap(
                    boots_slot,
                    "3047",
                    f"El daño rival es {ad_pct}% físico — Punteras de Acero Revestidas reducen mucho más daño.",
                )
            if boot_swap:
                return {"elixir": None, "is_late_swap_only": True, "swaps": [boot_swap]}
        return None

    swaps: list[dict] = []

    def _add_swap(cand: dict | None) -> bool:
        if cand and len(swaps) < 3:
            swaps.append(cand)
            return True
        return False

    # === 1) SWAPS INTELIGENTES REACTIVOS (Late Game: >= 5 ítems o Full Build, los 5 roles) ===
    is_ap_dmg = b_class in ("ap_burst", "ap_dps") or archetype == "Mago AP"
    is_ad_dmg = b_class in ("crit_marksman", "on_hit_hybrid", "ad_caster", "bruiser") or archetype in ("Tirador AD", "Luchador AD", "Asesino AD")
    has_ad_pen = bool(bought_ids & {"3036", "3033", "6694", "3071", "3302"})
    has_ap_pen = bool(bought_ids & {"3135", "3137"})
    has_gw = bool(bought_ids & {"3033", "6609", "3165", "3075"})
    has_def = bool(bought_ids & _DEFENSIVE_SWAP_IDS)

    # 1a. Tanque/Frontline con resistencias contra el tipo de daño equivocado (> 75% del otro tipo)
    if dur == "bruiser_tank_frontline":
        if ap_pct >= 75:
            wrong_armor = next((s for s in situational_pool if str(s["id"]).strip() in _ARMOR_TANK_SWAP_IDS), None)
            if wrong_armor:
                _add_swap(_try_swap(
                    wrong_armor,
                    "2504",
                    f"El equipo rival inflige {ap_pct}% daño mágico — cambia armadura sobrante por Rukerno Kaénico.",
                ))
            elif boots_slot and str(boots_slot["id"]).strip() == "3047":
                _add_swap(_try_swap(
                    boots_slot,
                    "3111",
                    f"El equipo rival inflige {ap_pct}% daño mágico — Botas de Mercurio rinden mucho más aquí.",
                ))
        elif ad_pct >= 75:
            wrong_mr = next((s for s in situational_pool if str(s["id"]).strip() in _MR_TANK_SWAP_IDS), None)
            if wrong_mr:
                _add_swap(_try_swap(
                    wrong_mr,
                    "3143",
                    f"El equipo rival inflige {ad_pct}% daño físico — cambia RM sobrante por Presagio de Randuin.",
                ))
            elif boots_slot and str(boots_slot["id"]).strip() == "3111":
                _add_swap(_try_swap(
                    boots_slot,
                    "3047",
                    f"El equipo rival inflige {ad_pct}% daño físico — Punteras de Acero Revestidas te dan más aguante.",
                ))

    # 1b. Falta % Penetración ante 2+ rivales con alta Armadura / RM
    if is_ad_dmg and len(heavy_armor) >= 2 and not has_ad_pen and last_sit:
        en_str = " y ".join(heavy_armor[:2])
        pen_cands = (
            (["3033", "3036", "3071"] if healers else ["3036", "3033", "3071"])
            if b_class == "crit_marksman"
            else (["3302", "3071"] if b_class == "on_hit_hybrid" else ["6694", "3071"])
        )
        for pid in pen_cands:
            if _add_swap(_try_swap(last_sit, pid, f"{en_str} acumulan Armadura — te falta % Penetración para derretir su frontline.", allow_reuse_old=True)):
                break
    elif is_ap_dmg and len(heavy_mr) >= 2 and not has_ap_pen and last_sit:
        en_str = " y ".join(heavy_mr[:2])
        for pid in ("3135", "3137"):
            if _add_swap(_try_swap(last_sit, pid, f"{en_str} acumulan Resistencia Mágica — necesitas % Penetración Mágica.", allow_reuse_old=True)):
                break

    # 1c. Falta Anti-curación ante 2+ curadores fuertes
    if len(healers) >= 2 and not has_gw and last_sit:
        h_str = " y ".join(healers[:2])
        gw_cands = (
            ["3033", "6609"] if b_class == "crit_marksman"
            else (["3165"] if is_ap_dmg else (["3075"] if dur == "bruiser_tank_frontline" and not is_ad_dmg else ["6609", "3075"]))
        )
        for gid in gw_cands:
            if _add_swap(_try_swap(last_sit, gid, f"{h_str} tienen curación alta — necesitas Heridas Graves en peleas decisivas.", allow_reuse_old=True)):
                break

    # 1d. Falta ítem defensivo ante carry enemigo feedeado
    if fed_enemies and not has_def and last_sit:
        top_fed = fed_enemies[0]
        if is_ap_dmg:
            def_cands = ["3102", "3157"] if (fed_ap and not fed_ad) else ["3157", "3102"]
        elif b_class == "crit_marksman" or archetype == "Tirador AD":
            def_cands = []
            if cc_threats:
                def_cands.append("3139")
            if map_id == "11":
                def_cands.append("3026")
            if fed_ap:
                def_cands.append("3156")
            def_cands.extend(["3072", "6673"])
        elif dur == "bruiser_tank_frontline":
            def_cands = ["2504", "6665"] if (fed_ap and not fed_ad) else (["3143", "6665"] if archetype == "Tanque" else ["3053", "3026", "6333"])
        else:
            def_cands = ["3190", "3109", "3157"]
        for did in def_cands:
            def_rsn = (
                f"Limpia el control de masas de {cc_threats[0]} y te da supervivencia frente a {top_fed}."
                if (did == "3139" and cc_threats)
                else f"Frente a {top_fed}, ganas supervivencia decisiva para la pelea final."
            )
            if _add_swap(_try_swap(last_sit, did, def_rsn, allow_reuse_old=True)):
                break

    # Si aún no está en Full Build (5 ítems), solo mostrar si hubo cambios reactivos reales
    if not is_full_build:
        return {"elixir": None, "is_late_swap_only": True, "swaps": swaps[:2]} if swaps else None

    # === 2) MODO FULL BUILD (6/6 o 5/5+Evo Soporte): ELIXIR + SWAPS OPCIONALES DE LATE GAME ===
    if is_ap_dmg or (archetype == "Soporte" and champ in _ZAZZAK_SUPPORTS):
        elx_id, elx_name = "2139", "Elixir de Brujería"
        elx_reason = "+50 PH y daño verdadero a campeones y torres para cerrar peleas decisivas."
    elif archetype == "Tanque" or (archetype == "Soporte" and champ in SUPPORT_TANK_CHAMPS):
        elx_id, elx_name = "2138", "Elixir de Hierro"
        elx_reason = "+300 Vida, +25% Tenacidad y estela de velocidad para tu equipo al iniciar."
    else:
        elx_id, elx_name = "2140", "Elixir de Furia"
        elx_reason = "+30 DA y curación por daño físico infligido en peleas de late game."

    elx_res = resolve_item(elx_id, map_id=map_id, archetype=archetype)
    elixir = {
        "id": elx_id,
        "name": elx_res.get("name") if (elx_res.get("valid") and not elx_res.get("replaced")) else elx_name,
        "icon": elx_res.get("icon") or get_item_icon_url(elx_id),
        "gold": 500,
        "reason": elx_reason,
    }

    # Completar hasta 2-3 swaps opcionales válidos (respetando TODAS las reglas Challenger)
    if len(swaps) < 3:
        if archetype == "Tirador AD":
            # Swap de botas (SOLO si realmente tienes botas compradas y no están en slot de misión)
            if boots_slot:
                b_cand = "3046" if b_class == "crit_marksman" else "3072"
                _add_swap(_try_swap(
                    boots_slot,
                    b_cand,
                    "Con oro de sobra, cambia Botas por más DPS y movilidad en la última pelea.",
                ))
            # Swap defensivo / sustain sobre el último situacional
            if last_sit:
                for did, rsn in (
                    ("3026", "Seguro de vida (resurrección) en la última pelea por Barón o Anciano."),
                    ("3139", "Limpia el control de masas enemigo y suma RM en la pelea decisiva.") if cc_threats else ("", ""),
                    ("3072", "Añade gran robo de vida y escudo defensivo para aguantar peleas largas."),
                    ("3156", "Escudo anti-magia (Salvavidas) contra el burst AP rival.") if fed_ap else ("", ""),
                ):
                    if did and len(swaps) < 3:
                        _add_swap(_try_swap(last_sit, did, rsn, allow_reuse_old=True))
        elif is_ap_dmg:
            if boots_slot:
                _add_swap(_try_swap(boots_slot, "4645", "Maximiza tu burst final sacrificando botas si tienes buen posicionamiento."))
            if last_sit:
                for did, rsn in (
                    ("3157", "Estasis clave para sobrevivir al engage enemigo en la pelea decisiva."),
                    ("3102", "Escudo de hechizos + RM para evitar que un CC te atrape."),
                    ("3135", "Atraviesa la resistencia mágica acumulada en late game."),
                ):
                    if len(swaps) < 3:
                        _add_swap(_try_swap(last_sit, did, rsn, allow_reuse_old=True))
        elif archetype in ("Luchador AD", "Asesino AD"):
            if boots_slot:
                _add_swap(_try_swap(boots_slot, "3142", "Mantiene movilidad fuera de combate y añade DA/Letalidad final."))
            if last_sit:
                for did, rsn in (
                    ("3026", "Te permite entrar primero y sobrevivir el foco en la pelea final."),
                    ("3053", "Escudo Salvavidas y Tenacidad para resistir el burst en teamfights."),
                    ("6333", "Retrasa el daño físico recibido para sobrevivir en peleas largas."),
                ):
                    if len(swaps) < 3:
                        _add_swap(_try_swap(last_sit, did, rsn, allow_reuse_old=True))
        else:
            if boots_slot:
                _add_swap(_try_swap(boots_slot, "6665", "Escala tus resistencias al máximo en peleas largas de late game."))
            if last_sit:
                for did, rsn in (
                    ("2504", "Escudo anti-magia regenerable frente a la amenaza AP rival.") if fed_ap or ap_pct >= 55 else ("3143", "Reduce daño crítico y frena carries AD en la pelea final."),
                    ("3075", "Aplica Heridas Graves constantes al recibir foco.") if healers else ("6665", "Resistencia híbrida para aguantar ambos tipos de daño."),
                ):
                    if len(swaps) < 3:
                        _add_swap(_try_swap(last_sit, did, rsn, allow_reuse_old=True))

    return {"elixir": elixir, "is_late_swap_only": False, "swaps": swaps[:3]}


def _analyze_live_threats(enemies_data: list[dict]) -> dict:
    """Analiza los 5 enemigos en vivo: ítems de armadura/MR/curación, balance % Mágico/% Físico y ranking de feed."""
    armor_stackers = []
    mr_stackers = []
    heavy_armor_items_champs = []
    heavy_mr_items_champs = []
    healers = []
    cc_threats = []
    fed_scored = []
    fed_ap_scored = []
    fed_ad_scored = []
    damage_types: dict[str, str] = {}
    ap_enemy_count = 0
    ap_weight = 0.0
    ad_weight = 0.0

    for e in enemies_data:
        cname = normalize_champ_name(e.get("champion", ""))
        kills = int(e.get("kills", 0))
        deaths = int(e.get("deaths", 0))
        assists = int(e.get("assists", 0))
        items_lower = [str(i).lower() for i in e.get("items", [])]
        raw_item_ids = [str(i).strip() for i in (e.get("item_ids") or []) if str(i).strip()]

        dmg_type = _detect_damage_type(cname, items_lower, raw_item_ids)
        damage_types[cname] = dmg_type
        e["damage_type"] = dmg_type
        # Peso pasivo para estimar % Mágico vs % Físico (1.0 base + kills/ítems visibles)
        w_dmg = 1.0 + max(0, kills) * 0.25 + len(items_lower) * 0.15
        if dmg_type == "AP":
            ap_enemy_count += 1
            ap_weight += w_dmg
        else:
            ad_weight += w_dmg

        armor_items = sum(1 for it in items_lower if any(k in it for k in ARMOR_ITEM_KEYWORDS))
        mr_items = sum(1 for it in items_lower if any(k in it for k in MR_ITEM_KEYWORDS))
        heal_items = sum(1 for it in items_lower if any(k in it for k in HEALING_ITEM_KEYWORDS))

        if cname in TANK_CHAMPS or armor_items >= 1:
            armor_stackers.append(cname)
        if armor_items >= 1:
            heavy_armor_items_champs.append(cname)
        if mr_items >= 1:
            mr_stackers.append(cname)
            heavy_mr_items_champs.append(cname)
        if cname in HEALING_CHAMPS or heal_items >= 1:
            healers.append(cname)
        if cname in HEAVY_CC_CHAMPS:
            cc_threats.append(cname)

        # Puntuación de amenaza dando mucho peso a Kills y diferencia K - D
        k_diff = kills - deaths
        threat_score = round(kills * 2.2 + k_diff * 1.5 + assists * 0.3, 2)
        e["threat_score"] = threat_score

        is_fed = (kills >= 4 and k_diff >= 2) or kills >= 6
        if is_fed:
            score_tag = f"{cname} ({kills}/{deaths}/{assists} · {dmg_type})"
            entry = (threat_score, score_tag, cname)
            fed_scored.append(entry)
            if dmg_type == "AP":
                fed_ap_scored.append(entry)
            else:
                fed_ad_scored.append(entry)

    fed_scored.sort(key=lambda x: x[0], reverse=True)
    fed_ap_scored.sort(key=lambda x: x[0], reverse=True)
    fed_ad_scored.sort(key=lambda x: x[0], reverse=True)

    tot_w = max(0.01, ap_weight + ad_weight)
    ap_pct = int(round((ap_weight / tot_w) * 100.0)) if enemies_data else 50
    ad_pct = 100 - ap_pct

    heavy_armor_u = list(dict.fromkeys(heavy_armor_items_champs))
    heavy_mr_u = list(dict.fromkeys(heavy_mr_items_champs))
    res_note_ad = (
        f"Rivales con alta Armadura ({', '.join(heavy_armor_u[:3])}) → prioriza Penetración de Armadura."
        if len(heavy_armor_u) >= 2
        else None
    )
    res_note_ap = (
        f"Rivales con alta RM ({', '.join(heavy_mr_u[:3])}) → prioriza Penetración Mágica."
        if len(heavy_mr_u) >= 2
        else None
    )

    return {
        "armor_stackers": list(dict.fromkeys(armor_stackers)),
        "mr_stackers": list(dict.fromkeys(mr_stackers)),
        "heavy_armor_enemies": heavy_armor_u,
        "heavy_mr_enemies": heavy_mr_u,
        "resistance_note_ad": res_note_ad,
        "resistance_note_ap": res_note_ap,
        "healers": list(dict.fromkeys(healers)),
        "cc_threats": list(dict.fromkeys(cc_threats)),
        "fed_enemies": [x[1] for x in fed_scored],
        "most_fed_champ": fed_scored[0][2] if fed_scored else None,
        "fed_ap": [x[1] for x in fed_ap_scored],
        "fed_ad": [x[1] for x in fed_ad_scored],
        "damage_types": damage_types,
        "all_enemy_names": list(damage_types.keys()),
        "ap_enemy_count": ap_enemy_count,
        "damage_profile": {"ap_pct": ap_pct, "ad_pct": ad_pct},
    }


def get_live_build_advice(
    my_champ: str,
    my_role: str,
    enemies_data: list[dict],
    game_time_sec: float,
    game_mode: str = "CLASSIC",
    my_items: list[str] | None = None,
    my_item_ids: list[str] | None = None,
    locked_core: list[dict] | None = None,
    direct_opponent: str | None = None,
    current_gold: int = 0,
    is_demo: bool = False,
    my_stats: dict | None = None,
    seen_boots_id: str | None = None,
    boots_in_mission_slot: bool = False,
) -> dict:
    """FASE 2: Build dinámica en vivo (Botas + Núcleo 1/2 + 3/4/5 situacional)."""
    me = my_stats if isinstance(my_stats, dict) else {}
    champ = normalize_champ_name(my_champ)
    role = infer_role_from_champ(champ, my_role)
    archetype = get_champion_archetype(champ, role)
    threats = _analyze_live_threats(enemies_data)

    need_pen = len(threats["armor_stackers"]) >= 2 or (
        role in ("Mid", "Support") and len(threats["mr_stackers"]) >= 2
    )
    need_antiheal = len(threats["healers"]) >= 1
    heavy_cc = len(threats["cc_threats"]) >= 2
    fed_ap = len(threats["fed_ap"]) >= 1 or threats["ap_enemy_count"] >= 3
    fed_ad = len(threats["fed_ad"]) >= 1 or (
        len([e for e in enemies_data if e.get("damage_type") == "AD" and normalize_champ_name(e.get("champion", "")) in AD_ASSASSIN_DIVE_CHAMPS]) >= 2
    )

    reasons = []
    if threats["healers"]:
        reasons.append(f"Curación fuerte detectada ({', '.join(threats['healers'][:3])}) → Heridas Graves.")
    if threats["armor_stackers"]:
        reasons.append(f"Tanques/Armadura ({', '.join(threats['armor_stackers'][:3])}) → Penetración.")
    if threats["fed_ap"]:
        reasons.append(f"AP feedeado ({', '.join(threats['fed_ap'][:2])}) → Resistencia Mágica.")
    if threats["fed_ad"]:
        reasons.append(f"AD/Dive fuerte ({', '.join(threats['fed_ad'][:2])}) → Armadura / supervivencia.")
    if heavy_cc:
        reasons.append(f"CC pesado ({', '.join(threats['cc_threats'][:3])}) → Tenacidad o QSS.")

    # ---- Builds específicas con estilo explícito, sinergia real con el kit y reglas anti-troll ----
    durability = get_durability_class(champ, archetype)
    build_class = get_champion_build_class(champ, archetype)
    enemy_names_live = [normalize_champ_name(e.get("champion", "")) for e in enemies_data if e.get("champion")]
    live_tanks = _count_matches(enemy_names_live, TANK_CHAMPS)
    live_divers = _count_matches(enemy_names_live, AD_ASSASSIN_DIVE_CHAMPS)
    live_poke = _count_matches(enemy_names_live, POKE_CHAMPS)
    live_ap = _count_matches(enemy_names_live, AP_THREAT_CHAMPS)
    enemy_profile = detect_enemy_comp_profile(enemy_names_live, live_tanks, live_divers, live_poke, live_ap)
    ep_id = enemy_profile["id"]

    # Prohibir ítems de crítico en campeones que NO escalan con crítico (Kai'Sa, Kog'Maw, Vayne, Ezreal)
    # y prohibir ítems de Maná en campeones sin maná (partype != Mana en Data Dragon)
    live_crit_ids = get_crit_item_ids(map_id_for_mode(game_mode))
    forbidden_ids: set[str] = set()
    if _is_non_mana_champ(champ):
        forbidden_ids |= get_mana_item_ids(map_id_for_mode(game_mode))
    if build_class in ("on_hit_hybrid", "ad_caster"):
        forbidden_ids |= set(live_crit_ids)
        if champ in ("Kalista", "Kog'Maw", "Varus"):
            forbidden_ids.discard("3085")
        if champ in ("Kai'Sa", "Vayne", "Ezreal"):
            forbidden_ids.add("3085")
    build_style = f"Estilo: {archetype}"
    kit_reasons: list[str] = []

    if champ == "Ezreal":
        build_style = "Estilo: Brillo / Poke"
        forbidden_ids |= set(CRIT_ITEM_IDS) | {"3085"}
        boots = "Botas Jonias de la Lucidez"
        core_1 = "Fuerza de la Trinidad"
        core_2 = "Manamune"
        item_3 = "Rencor de Serylda" if (need_pen or threats["armor_stackers"]) else "Lanza de Shojin"
        item_4 = (
            "Sierraespada Quimopunk (Anti-curación)"
            if need_antiheal
            else ("Lanza de Shojin" if "Serylda" in item_3 else "Rencor de Serylda")
        )
        if heavy_cc:
            item_5 = "Cimitarra Mercurial"
        elif fed_ap:
            item_5 = "Fauces de Malmortius"
        elif fed_ad:
            item_5 = "Corazón de Hielo"
        else:
            item_5 = "La Sanguinaria"
        kit_reasons = [
            "Fuerza de la Trinidad activa Brillo en cada Q de Ezreal y Manamune dispara tu daño al evolucionar a Muramana.",
            f"{item_3.split('(')[0].strip()} amplifica tu spam de Q y te da control + penetración contra su comp.",
        ]

    elif champ == "Ashe":
        if len(threats["armor_stackers"]) >= 2 or ep_id == "tank_frontline":
            build_style = "Estilo: On-Hit / DPS Sostenido"
            core_1 = "Matakrakens"
            core_2 = "Huracán de Runaan"
        elif ep_id == "burst_squishy":
            build_style = "Estilo: Crítico / Rango (Anti-Burst)"
            core_1 = "Filo de la Tormenta"
            core_2 = "Bailarín Espectral"
        else:
            build_style = "Estilo: Crítico / Utilidad"
            core_1 = "Matakrakens"
            core_2 = "Bailarín Espectral"
        # ADC blando: priorizar Grebas Glotonas (3008) de sustain/omnivampirismo; CC se resuelve con Purificación + Cimitarra
        boots = "Grebas Glotonas (Omnivampirismo + sustain)"
        if need_antiheal:
            item_3 = "Recordatorio Mortal (Anti-curación + Pen)"
        elif need_pen or len(threats["armor_stackers"]) >= 1:
            item_3 = "Recuerdos de Lord Dominik (Pen Armadura)"
        else:
            item_3 = "Filo del Infinito"
        item_4 = "Filo del Infinito" if "Filo" not in item_3 else "La Sanguinaria"
        if heavy_cc:
            item_5 = "Cimitarra Mercurial (QSS contra CC)"
        elif fed_ap:
            item_5 = "Fauces de Malmortius (Anti-AP)"
        elif fed_ad:
            item_5 = "Arcoescudo Inmortal" if map_id_for_mode(game_mode) == "12" else "Ángel Guardián"
        else:
            item_5 = "La Sanguinaria"
        _item3_clean = item_3.split('(')[0].strip()
        if "Recordatorio Mortal" in item_3:
            _item3_reason = f"{_item3_clean} aporta penetración de armadura y heridas graves frente a frontline con curación."
        elif "Dominik" in item_3:
            _item3_reason = f"{_item3_clean} aporta penetración de armadura frente a composiciones con alta armadura."
        else:
            _item3_reason = f"{_item3_clean} aporta daño crítico sostenido y escalado en peleas prolongadas."
        kit_reasons = [
            f"{core_1} + {core_2} potencian velocidad de ataque, crítico y alcance de área en tu núcleo principal.",
            _item3_reason,
        ]

    elif champ == "Varus":
        # Multi-estilo: On-Hit Anti-Tanques vs 2+ tanques | Letalidad / Poke vs 4-5 blandos
        forbidden_ids |= set(CRIT_ITEM_IDS)
        if len(threats["armor_stackers"]) >= 2:
            build_style = "Estilo: On-Hit Anti-Tanques"
            boots = "Grebas Glotonas (Omnivampirismo + sustain)"
            core_1 = "Espada del Rey Arruinado"
            core_2 = "Espadafuria de Guinsoo"
            item_3 = "Terminus"
            item_4 = "Recordatorio Mortal (Anti-curación)" if need_antiheal else ("Final del Ingenio" if fed_ap else "Huracán de Runaan")
            item_5 = "Cimitarra Mercurial" if heavy_cc else ("Fauces de Malmortius" if fed_ap else "Arcoescudo Inmortal")
            kit_reasons = [
                "Rey Arruinado + Guinsoo aplican doble carga de tu W para derretir tanques por % de vida.",
                "Terminus y velocidad de ataque sostienen DPS constante sin depender solo del poke de Q.",
            ]
        else:
            build_style = "Estilo: Letalidad / Poke"
            boots = "Botas Jonias de la Lucidez"
            core_1 = "Espada Fantasma de Youmuu"
            core_2 = "Manamune"
            item_3 = "Rencor de Serylda" if not need_antiheal else "Sierraespada Quimopunk (Anti-curación)"
            item_4 = "Filo de la Noche"
            item_5 = "Fauces de Malmortius" if fed_ap else "Arco Axiomático"
            kit_reasons = [
                "Youmuu + Manamune (Muramana) disparan el burst de tu Q cargada con W y resuelven tu maná para poke constante.",
                "Botas Jonias y Serylda reducen el enfriamiento de Q/R y agregan slow para encadenar poke.",
            ]

    elif champ == "Kog'Maw":
        build_style = "Estilo: On-Hit Hipercarry"
        forbidden_ids |= set(CRIT_ITEM_IDS)
        boots = "Grebas Glotonas (Omnivampirismo + sustain)"
        core_1 = "Espada del Rey Arruinado"
        core_2 = "Espadafuria de Guinsoo"
        item_3 = "Huracán de Runaan"
        item_4 = "Terminus"
        item_5 = "Final del Ingenio" if fed_ap else "Cimitarra Mercurial"
        kit_reasons = [
            "Rey Arruinado + Guinsoo multiplican el daño mágico por % de vida de tu W.",
            "Huracán de Runaan aplica el daño On-Hit de tu W en área durante las teamfights.",
        ]

    elif champ == "Vayne":
        build_style = "Estilo: On-Hit Anti-Tanques"
        forbidden_ids |= set(CRIT_ITEM_IDS) | {"3085"}
        boots = "Grebas Glotonas (Omnivampirismo + sustain)"
        core_1 = "Espada del Rey Arruinado"
        core_2 = "Espadafuria de Guinsoo"
        item_3 = "Terminus"
        item_4 = "Final del Ingenio" if fed_ap else "Recordatorio Mortal"
        item_5 = "Jak'Sho, el Proteico" if not heavy_cc else "Cimitarra Mercurial"
        kit_reasons = [
            "Guinsoo duplica la aplicación de tu W (daño verdadero) cada 2 golpes en vez de 3.",
            "Terminus + Jak'Sho te dan resistencias para duelos largos mientras kiteas con Q y R.",
        ]

    elif champ == "Kai'Sa":
        forbidden_ids |= set(CRIT_ITEM_IDS) | {"3085"}
        if len(threats["armor_stackers"]) >= 2:
            build_style = "Estilo: Híbrida / AP"
            boots = "Grebas Glotonas (Omnivampirismo + sustain)"
            core_1 = "Matakrakens"
            core_2 = "Espadafuria de Guinsoo"
            item_3 = "Diente de Nashor"
            item_4 = "Reloj de Arena de Zhonya"
            item_5 = "Sombrero Mortífero de Rabadon"
            kit_reasons = [
                "Matakrakens + Guinsoo + Nashor evolucionan tus 3 habilidades (Q, W y E) rápido sin desperdiciar crítico.",
                "Zhonya te permite entrar con R sobre carries y sobrevivir el foco enemigo.",
            ]
        else:
            build_style = "Estilo: On-Hit / DPS"
            boots = "Grebas Glotonas (Omnivampirismo + sustain)"
            core_1 = "Matakrakens"
            core_2 = "Espadafuria de Guinsoo"
            item_3 = "Terminus"
            item_4 = "Final del Ingenio" if fed_ap else "Reloj de Arena de Zhonya"
            item_5 = "Cimitarra Mercurial (QSS contra CC)" if heavy_cc else "Ángel Guardián"
            kit_reasons = [
                "Matakrakens + Guinsoo activan rápidamente tu pasiva de plasma y evolucionan Q + E sin ítems de crítico.",
                "Terminus penetra tanto daño físico como el mágico de tu pasiva.",
            ]

    elif champ == "Graves":
        if len(threats["fed_ad"]) >= 2 or len(threats["armor_stackers"]) >= 2:
            build_style = "Estilo: Bruiser / Sustento"
            boots = "Botas de Mercurio" if (heavy_cc or fed_ap) else "Botas Blindadas"
            core_1 = "Espada Fantasma de Youmuu"
            core_2 = "El Coleccionista"
            item_3 = "Cuchilla Oscura" if not need_antiheal else "Recordatorio Mortal"
            item_4 = "Danza de la Muerte"
            item_5 = "Fauces de Malmortius" if fed_ap else "Arcoescudo Inmortal"
            kit_reasons = [
                "Cuchilla Oscura acumula armadura reducida al instante con los perdigones de tus básicos.",
                "Danza de la Muerte + tu E te convierten en un duelista muy difícil de explotar.",
            ]
        else:
            build_style = "Estilo: Letalidad / Crítico"
            boots = "Botas de Mercurio" if heavy_cc else "Botas Blindadas"
            core_1 = "Espada Fantasma de Youmuu"
            core_2 = "El Coleccionista"
            item_3 = "Recordatorio Mortal" if need_antiheal else "Recuerdos de Lord Dominik"
            item_4 = "Filo del Infinito"
            item_5 = "Fauces de Malmortius" if fed_ap else "La Sanguinaria"
            kit_reasons = [
                "Youmuu + El Coleccionista maximizan el burst de tu Q + R sobre objetivos frágiles.",
                "El crítico multiplica los perdigones adicionales de tus ataques básicos de cerca.",
            ]

    elif champ == "Vex":
        build_style = "Estilo: Burst / Anti-Dive"
        boots = "Botas de Mercurio" if heavy_cc and fed_ap else "Botas de Hechicero"
        core_1 = "Compañero de Luden"
        core_2 = "Llamasombría"
        item_3 = "Reloj de Arena de Zhonya" if fed_ad else "Sombrero Mortífero de Rabadon"
        if need_antiheal:
            item_4 = "Morellonomicón (Anti-curación)"
        elif len(threats["mr_stackers"]) >= 1 or len(threats["armor_stackers"]) >= 2:
            item_4 = "Báculo del Vacío"
        else:
            item_4 = "Reloj de Arena de Zhonya"
        item_5 = "Velo de la Banshee" if fed_ap else "Báculo del Vacío"
        kit_reasons = [
            "Compañero de Luden + Llamasombría garantizan one-shot al entrar con R + W con Miedo.",
            "Zhonya te compra tiempo tras lanzarte con R al centro de la pelea.",
        ]

    elif champ == "Neeko":
        build_style = "Estilo: Engage AP / Utilidad"
        boots = "Botas de Hechicero"
        core_1 = "Cinturón Cohete Hextech"
        core_2 = "Reloj de Arena de Zhonya"
        item_3 = "Morellonomicón (Anti-curación)" if need_antiheal else "Llamasombría"
        item_4 = "Flor de la Cripta"
        item_5 = "Velo de la Banshee" if fed_ap else "Sombrero Mortífero de Rabadon"
        kit_reasons = [
            "Cinturón Cohete cierra la distancia para asegurar tu R en área sobre los carries.",
            "Zhonya te permite canalizar tu R sin morir antes del stun.",
        ]

    elif champ == "Ezreal":
        is_ez_poke_or_squishy = bool(vs_poke_lane or len(poke_enemies) >= 2 or ep_id in ("heavy_poke", "burst_squishy"))
        ez_key = (
            "Ataque Intensificado"
            if is_ez_poke_or_squishy
            else ("Conquistador" if len(tank_enemies) >= 2 else "Cadencia Letal")
        )
        runes = {
            "primaria": "Precisión",
            "clave": ez_key,
            "menores_primarias": [
                "Presencia de Mente",
                "Leyenda: Celeridad",
                "Corte" if len(tank_enemies) >= 2 else "Golpe de Gracia",
            ],
            "secundaria": "Inspiración",
            "menores_secundarias": ["Entrega de Galletas", "Perspicacia Cósmica"],
            "fragmentos": ["Velocidad de Ataque", "Fuerza Adaptable", "Vida Progresiva"],
        }
        summoner = (
            {"hechizo": "Destello + Purificación", "razon": "Mucho CC duro limpiable enemigo."}
            if len(cleanseable_cc_enemies) >= 2
            else {"hechizo": "Destello + Barrera", "razon": "Supervivencia segura en línea para escalar a Trinidad + Muramana."}
        )
        plan = [
            "Lvl 1–2: Mantén cargas de pasiva con Q desde rango seguro y castiga al rival cuando falle habilidades en la oleada.",
            "Lvl 3: Guarda tu E (Salto Arcano) para reposicionarte o esquivar engage; no te expongas sin visión en río.",
        ]

    elif champ == "Braum":
        build_style = "Estilo: Peel / Frontline"
        _dp_braum = threats.get("damage_profile") or {}
        _ap_pct_b = int(_dp_braum.get("ap_pct", 50) or 50)
        _ad_pct_b = int(_dp_braum.get("ad_pct", 50) or 50)
        _crit_ids_b = get_crit_item_ids(map_id_for_mode(game_mode))
        _CRIT_CARRIES_PURE = {
            "Jinx", "Caitlyn", "Jhin", "Draven", "Lucian", "Tristana", "Xayah",
            "Aphelios", "Sivir", "Miss Fortune", "Samira", "Nilah", "Twitch",
            "Yasuo", "Yone", "Tryndamere", "Graves", "Kindred", "Gangplank",
        }
        _crit_enemies_cnt = 0
        _has_50pct_crit_carry = False
        for _e in (enemies_data or []):
            _en = normalize_champ_name(_e.get("champion", ""))
            _e_iids = [str(x).strip() for x in (_e.get("item_ids") or []) if str(x).strip()]
            _e_crit_cnt = sum(1 for iid in _e_iids if iid in _crit_ids_b)
            if _e_crit_cnt >= 2:
                _has_50pct_crit_carry = True
                _crit_enemies_cnt += 1
            elif _en in _CRIT_CARRIES_PURE and (_e_crit_cnt >= 1 or not _e_iids):
                _crit_enemies_cnt += 1
        _need_randuin = (_crit_enemies_cnt >= 2) or _has_50pct_crit_carry
        _ARMOR_TANK_IDS = {"3109", "3075", "3110", "3143", "3742", "3068", "3025"}
        _owned_armor_cnt = sum(1 for iid in (my_item_ids or []) if str(iid).strip() in _ARMOR_TANK_IDS)

        boots = (
            "Botas de Mercurio"
            if (heavy_cc or (_ap_pct_b >= 50 and not (_ad_pct_b >= 65 and len(live_ap) <= 1)))
            else ("Botas Blindadas" if fed_ad else "Botas de Rapidez")
        )
        core_1 = "Relicario de los Solari de Hierro"
        core_2 = "Promesa del Caballero"
        _owned_str_b = {str(x).strip() for x in (my_item_ids or [])}
        if need_antiheal and "3075" not in _owned_str_b:
            item_3 = "Cota de Espinas (Anti-curación)"
        elif _ap_pct_b >= 45 or (fed_ap and not (_ad_pct_b >= 65 and len(live_ap) <= 1)):
            item_3 = "Rukerno Kaénico (Anti-AP)"
        else:
            item_3 = "Convergencia de Zeke"

        # Si ya compró >= 2 ítems de Armadura frente a >= 45% daño Mágico -> priorizar MR (Rukerno / Máscara Abisal)
        if _owned_armor_cnt >= 2 and _ap_pct_b >= 45 and "Rukerno" not in item_3:
            item_4 = "Rukerno Kaénico (Anti-AP)"
        elif _ap_pct_b >= 50 and "Rukerno" not in item_3:
            item_4 = "Rukerno Kaénico (Anti-AP)"
        elif _need_randuin:
            item_4 = "Presagio de Randuin"
        else:
            item_4 = "Corazón de Hielo"
        item_5 = "Piedra de Visión Vigilante"
        kit_reasons = [
            "Solari + Promesa del Caballero potencian tu W + E para salvar a tu ADC del burst.",
            (
                "Rukerno Kaénico equilibra tu Resistencia Mágica frente a su alto daño AP tras armar armadura."
                if "Rukerno" in (item_3 + " " + item_4)
                else (
                    "Presagio de Randuin mitiga el crítico enemigo mientras aplicas tu pasiva."
                    if "Randuin" in item_4
                    else "Corazón de Hielo frena la velocidad de ataque rival mientras aplicas tu pasiva."
                )
            ),
        ]

    elif get_expert_profile(champ):
        prof = get_expert_profile(champ)
        build_style = prof["style"]
        forbidden_ids |= set(prof.get("forbidden", set()))
        boots = prof["boots"]
        core_1, core_2 = prof["core"][0], prof["core"][1]
        item_3, item_4, item_5 = prof["item3"], prof["item4"], prof["item5"]
        kit_reasons = list(prof.get("reasons", []))

        # Adaptación realista de 1er ítem según perfil enemigo (solo en crit_marksman)
        if build_class == "crit_marksman" and ep_id == "burst_squishy" and champ in BURST_CRIT_ADCS:
            if champ in ("Jhin", "Draven", "Samira", "Miss Fortune", "Graves"):
                core_1 = "The Collector"
            elif champ in ("Caitlyn", "Tristana", "Lucian"):
                core_1 = "Hexoptics C44"
            kit_reasons.insert(0, f"Vs. comp de burst/blandos: prioriza {core_1} + Golpe de Gracia para castigar rápido.")
        elif build_class == "crit_marksman" and ep_id == "tank_frontline" and core_1 in ("The Collector", "Stormrazor", "Hexoptics C44"):
            core_1 = "Kraken Slayer"
            kit_reasons.insert(0, "Vs. frontline de tanques: prioriza Matakrakens + Derribar y % Penetración.")

        # Adaptación de botas SOLO en bruiser/tank/frontline (jamás Mercurio/Blindadas en squishy_carry)
        if durability == "bruiser_tank_frontline":
            if heavy_cc or (fed_ap and not fed_ad):
                boots = "Mercury's Treads"
            elif fed_ad and len(threats["fed_ad"]) >= 2:
                boots = "Plated Steelcaps"

        # Adaptación en vivo de slots situacionales (3/4/5) según amenazas reales de la partida
        if archetype == "Tirador AD":
            if need_antiheal:
                item_3 = "Mortal Reminder (Anti-curación + Pen)"
                if item_4 in ("Mortal Reminder", "Lord Dominik's Regards"):
                    item_4 = prof["item3"] if prof["item3"] != "Mortal Reminder" else "Bloodthirster"
            elif need_pen and "Lord Dominik" not in (item_3, item_4):
                item_4 = "Lord Dominik's Regards (Pen Armadura)"
            if heavy_cc:
                item_5 = "Mercurial Scimitar (QSS contra CC)"
            elif fed_ap:
                item_5 = "Maw of Malmortius (Anti-AP)"
            elif fed_ad:
                item_5 = "Immortal Shieldbow" if map_id_for_mode(game_mode) == "12" else "Guardian Angel (Anti-AD)"
        elif archetype == "Mago AP":
            if need_antiheal and "Morellonomicon" not in (core_1, core_2, item_3):
                item_4 = "Morellonomicon (Anti-curación)"
            if fed_ap and item_5 != "Banshee's Veil":
                item_5 = "Banshee's Veil (Anti-AP)"
            elif fed_ad and "Zhonya" not in (core_1, core_2, item_3):
                item_3 = "Zhonya's Hourglass (Anti-AD)"
        elif archetype in ("Luchador AD", "Asesino AD"):
            if need_antiheal:
                item_4 = "Chempunk Chainsword (Anti-curación)"
            if fed_ap:
                item_5 = "Maw of Malmortius (Anti-AP)"
        elif archetype == "Tanque":
            if need_antiheal and "Thornmail" not in (core_1, core_2):
                item_3 = "Thornmail (Anti-curación)"
            # No forzar Rukerno Kaénico ante >= 65% daño físico con 1 solo campeón AP;
            # pero si ya compró >= 2 ítems de Armadura frente a >= 45% Mágico, sí priorizar MR
            _dp_tk = threats.get("damage_profile") or {}
            _ad_pct_live = int(_dp_tk.get("ad_pct", 50) or 50)
            _ap_pct_live = int(_dp_tk.get("ap_pct", 50) or 50)
            _ARMOR_TANK_IDS_G = {"3109", "3075", "3110", "3143", "3742", "3068", "3025"}
            _owned_armor_g = sum(1 for iid in (my_item_ids or []) if str(iid).strip() in _ARMOR_TANK_IDS_G)
            if (_owned_armor_g >= 2 and _ap_pct_live >= 45) or (fed_ap and not (_ad_pct_live >= 65 and len(live_ap) <= 1)):
                item_4 = "Kaenic Rookern (Anti-AP)"
        elif archetype == "Soporte":
            if need_antiheal:
                item_4 = (
                    "Chempunk Chainsword (Anti-curación)"
                    if champ in _AD_SUPPORT_CHAMPS
                    else "Morellonomicon (Anti-curación)"
                )

    else:
        # 6 plantillas de respaldo separadas por arquetipo real (Data Dragon es_MX)
        if archetype == "Tirador AD":
            # Squishy carry: mantener Grebas Glotonas (3008) de sustain/omnivampirismo; CC se resuelve con Purificación + Cimitarra
            boots = "Grebas Glotonas (Omnivampirismo + sustain)"
            if ep_id == "burst_squishy":
                core_1 = "El Coleccionista" if champ in BURST_CRIT_ADCS else "Filo de la Tormenta"
            elif ep_id == "tank_frontline":
                core_1 = "Matakrakens"
            else:
                core_1 = "El Coleccionista" if champ in BURST_CRIT_ADCS else "Matakrakens"
            core_2 = "Filo del Infinito" if core_1 in ("El Coleccionista", "Filo de la Tormenta", "Hexóptica C44") else "Bailarín Espectral"
            item_3 = (
                "Recordatorio Mortal (Anti-curación + Pen)"
                if need_antiheal
                else ("Recuerdos de Lord Dominik (Pen Armadura)" if (need_pen or threats["armor_stackers"]) else "Filo del Infinito")
            )
            item_4 = "La Sanguinaria" if "Filo del Infinito" in (core_2, item_3) else "Filo del Infinito"
            item_5 = (
                "Cimitarra Mercurial (QSS contra CC)"
                if heavy_cc
                else ("Fauces de Malmortius (Anti-AP)" if fed_ap else "Ángel Guardián")
            )
        elif archetype == "Luchador AD":
            boots = "Botas de Mercurio" if (heavy_cc or fed_ap) else "Punteras de Acero Revestidas"
            core_1 = "Cielo Desgarrado"
            core_2 = "Cuchilla Oscura" if threats["armor_stackers"] else "Lanza de Shojin"
            item_3 = "Guantelete de Sterak"
            item_4 = "Sierraespada Quimopunk (Anti-curación)" if need_antiheal else ("Fauces de Malmortius" if fed_ap else "Baile de la Muerte")
            item_5 = "Ángel Guardián" if not fed_ap else "Rostro Espiritual"
        elif archetype == "Asesino AD":
            boots = "Botas de Mercurio" if (heavy_cc or fed_ap) else "Botas Jonias de la Lucidez"
            core_1 = "Espada Fantasma de Youmuu"
            core_2 = "Oportunidad"
            item_3 = "Rencor de Serylda" if threats["armor_stackers"] else "Filo de la Noche"
            item_4 = "Sierraespada Quimopunk (Anti-curación)" if need_antiheal else "Filo de la Noche"
            item_5 = "Fauces de Malmortius" if fed_ap else "Ángel Guardián"
        elif archetype == "Tanque":
            boots = "Botas de Mercurio" if (heavy_cc or fed_ap) else "Punteras de Acero Revestidas"
            core_1 = "Égida de Fuego Solar" if role != "Support" else "Relicario de los Solari de Hierro"
            _ad_pct_fb = int((threats.get("damage_profile") or {}).get("ad_pct", 50) or 50)
            core_2 = (
                "Cota de Espinas (Anti-curación)"
                if need_antiheal
                else (
                    "Rukerno Kaénico"
                    if (fed_ap and not (_ad_pct_fb >= 65 and len(live_ap) <= 1))
                    else "Corazón de Hielo"
                )
            )
            item_3 = "Jak'Sho, el Proteico"
            item_4 = "Fuerza de la Naturaleza" if fed_ap else "Presagio de Randuin"
            item_5 = "Armadura de Warmog"
        elif archetype == "Soporte":
            boots = "Botas Jonias de la Lucidez" if not fed_ad else "Punteras de Acero Revestidas"
            core_1 = "Renovador de Piedra Lunar"
            core_2 = "Redención"
            item_3 = "Morellonomicón (Anti-curación)" if need_antiheal else "Báculo de Agua Fluyente"
            item_4 = "Pebetero Ardiente"
            item_5 = "Piedra de Visión Vigilante"
        else:
            # Mago AP
            boots = "Botas de Mercurio" if (heavy_cc and fed_ap) else "Botas de Hechicero"
            core_1 = "Compañero de Luden"
            core_2 = "Llamasombría"
            item_3 = "Reloj de Arena de Zhonya" if fed_ad else "Sombrero Mortífero de Rabadon"
            item_4 = "Morellonomicón (Anti-curación)" if need_antiheal else "Báculo del Vacío"
            item_5 = "Velo de la Banshee" if fed_ap else "Reloj de Arena de Zhonya"

    # Lógica situacional real de Bendición de Mikael (3222):
    # Solo para Enchanters y Soportes de utilidad/peel (nunca magos AP puros como Neeko/Brand/Lux/Zyra)
    # y SOLO contra CC duro limpiable (jamás por knockups como Malphite/Yasuo/Rell ni supresiones como Malzahar/WW).
    cleanseable_cc_enemies = [
        normalize_champ_name(e.get("champion", ""))
        for e in (enemies_data or [])
        if normalize_champ_name(e.get("champion", "")) in _CLEANSEABLE_HARD_CC_CHAMPS
    ]
    if role == "Support" and champ in _MIKAEL_ELIGIBLE_SUPPORTS and len(cleanseable_cc_enemies) >= 2:
        item_5 = "Mikael's Blessing (Limpia CC)"

    # Resolver siempre los 6 slots con cero duplicados, botas Tier 2, Core congelado y respeto a ítems ya comprados
    map_id = map_id_for_mode(game_mode)
    patch_ver = get_ddragon_version()
    force_mortal_reminder = (len(threats["healers"]) >= 2) and (archetype == "Tirador AD")
    owned_t2_boot_id = get_owned_tier2_boot_id(my_item_ids or [], map_id=map_id)
    owned_completed_ids = get_owned_completed_item_ids(my_item_ids or [], map_id=map_id)

    def _resolve_6_slots(
        raw_list: list[str],
        fb_list: list[str] | None = None,
        freeze_core: list[dict] | None = None,
    ) -> list[dict]:
        used_ids: set[str] = set()
        out: list[dict] = []
        owned_queue = list(owned_completed_ids)

        for idx, raw_val in enumerate(raw_list):
            if idx == 0:
                if owned_t2_boot_id:
                    obj = resolve_item(owned_t2_boot_id, map_id=map_id, archetype=archetype, is_boots=True)
                elif freeze_core and len(freeze_core) > 0 and freeze_core[0]:
                    obj = dict(freeze_core[0])
                else:
                    obj = resolve_item(raw_val, map_id=map_id, archetype=archetype, is_boots=True)
                if obj.get("id"):
                    used_ids.add(str(obj["id"]))
                out.append(obj)
                continue

            # Si el jugador ya compró un ítem completo para este slot (1..5), mostrar lo que realmente compró
            if owned_queue:
                owned_iid = owned_queue.pop(0)
                if owned_iid not in used_ids:
                    obj = resolve_item(owned_iid, map_id=map_id, archetype=archetype)
                    if obj.get("id"):
                        used_ids.add(str(obj["id"]))
                    out.append(obj)
                    continue

            if freeze_core and idx < 3 and idx < len(freeze_core) and freeze_core[idx]:
                frozen_item = dict(freeze_core[idx])
                fid = str(frozen_item.get("id") or "")
                if fid and fid not in used_ids:
                    used_ids.add(fid)
                    out.append(frozen_item)
                    continue

            fb_val = fb_list[idx] if (fb_list and idx < len(fb_list)) else None
            cand_raw = raw_val
            if force_mortal_reminder and ("lord dominik" in str(cand_raw).lower() or str(cand_raw).strip() == "3036"):
                cand_raw = "Mortal Reminder (Anti-curación + Pen)"
            obj = resolve_item(
                cand_raw,
                fallback_value=fb_val,
                map_id=map_id,
                archetype=archetype,
                is_boots=False,
                is_defensive=(idx == 5),
                exclude_ids=used_ids | forbidden_ids,
            )
            if force_mortal_reminder and obj.get("id") == "3036" and "3033" not in used_ids:
                obj = resolve_item(
                    "Mortal Reminder (Anti-curación + Pen)",
                    map_id=map_id,
                    archetype=archetype,
                    exclude_ids=used_ids | forbidden_ids,
                )
            if obj.get("id"):
                used_ids.add(str(obj["id"]))
            out.append(obj)
        return out

    local_raw_6 = [boots, core_1, core_2, item_3, item_4, item_5]
    local_resolved_6 = _resolve_6_slots(local_raw_6, freeze_core=locked_core)

    # Prioridad defensiva real cuando vas muy por detrás frente a burst feedeado (ej. 0/10/8 vs 60% AP -> Banshee tras Zhonya)
    my_k_live = int(me.get("kills", 0) or 0)
    my_d_live = int(me.get("deaths", 0) or 0)
    severely_behind = (my_d_live >= 6) or (my_d_live >= 4 and (my_k_live / max(1, my_d_live)) <= 0.35)
    magic_pct_live = int((threats.get("damage_profile") or {}).get("ap_pct", 0) or 0)
    phys_pct_live = int((threats.get("damage_profile") or {}).get("ad_pct", 0) or 0)
    is_ap_champ = (build_class in ("ap_burst", "ap_dps")) or (archetype == "Mago AP")
    if severely_behind and (fed_ap or magic_pct_live >= 55) and is_ap_champ:
        # Asegurar Zhonya + Velo de la Banshee en los primeros slots libres antes de ítems puramente ofensivos
        zh_id, ban_id = "3157", "3102"
        zh_idx = next((i for i, x in enumerate(local_resolved_6) if str(x.get("id") or "") == zh_id), -1)
        insert_idx = max(3, zh_idx + 1) if zh_idx >= 1 else 3
        cur_ban_idx = next((i for i, x in enumerate(local_resolved_6) if str(x.get("id") or "") == ban_id), -1)
        if cur_ban_idx == -1 and insert_idx < 6:
            ban_obj = resolve_item("Velo de la Banshee (Anti-AP / Escudo)", map_id=map_id, archetype=archetype)
            local_resolved_6.insert(insert_idx, ban_obj)
            local_resolved_6 = local_resolved_6[:6]
            reasons.insert(0, "Velo de la Banshee (prioridad defensiva): vas por detrás contra daño mágico feedeado — su escudo frena el burst antes de seguir armando daño.")
        elif cur_ban_idx > insert_idx:
            ban_obj = local_resolved_6.pop(cur_ban_idx)
            local_resolved_6.insert(insert_idx, ban_obj)
            reasons.insert(0, "Velo de la Banshee (prioridad defensiva): vas por detrás contra daño mágico feedeado — su escudo frena el burst antes de seguir armando daño.")
    elif severely_behind and (fed_ad or phys_pct_live >= 60) and is_ap_champ:
        zh_id = "3157"
        if zh_id not in {str(x.get("id") or "") for x in local_resolved_6}:
            zh_obj = resolve_item("Reloj de Arena de Zhonya (Anti-AD)", map_id=map_id, archetype=archetype)
            local_resolved_6.insert(2, zh_obj)
            local_resolved_6 = local_resolved_6[:6]
            reasons.insert(0, "Reloj de Arena de Zhonya (prioridad defensiva): estás por detrás frente a daño físico alto — te da armadura y estasis para sobrevivir.")

    # Regla estricta de pasivas únicas (CERO duplicados: Heridas Graves, % Pen física, % Pen mágica, Salvavidas)
    _UNIQUE_PASSIVE_GROUPS = (
        {"3033", "6609", "3165", "3075"},  # Heridas Graves (Recordatorio Mortal, Quimopunk, Morello, Malla de Espinas)
        {"3036", "3033", "6694"},          # % Penetración Armadura (Lord Dominik, Recordatorio Mortal, Serylda)
        {"3135", "3137"},                  # % Penetración Mágica (Báculo del Vacío, Criptorretoño)
        {"3053", "3156", "6673"},          # Salvavidas / Lifeline (Sterak, Fauces, Arcoescudo Inmortal)
    )

    def _dedup_unique_passives(slots_list: list[dict]) -> list[dict]:
        seen_groups: set[int] = set()
        used_all = {str(x.get("id") or "") for x in slots_list if x.get("id")}
        fallback_pool = (
            ["Llamasombra", "Velo de la Banshee", "Impulso Cósmico", "Sombrero Mortífero de Rabadon"]
            if is_ap_champ
            else (
                ["Ángel Guardián", "Danza de la Muerte", "Rostro Espiritual", "Presagio de Randuin", "Cielo Desgarrado"]
                if (archetype == "Luchador AD" or build_class == "bruiser")
                else (
                    ["Filo de la Noche", "Arco Axiomático", "Ángel Guardián", "Cimitarra Mercurial"]
                    if build_class == "ad_caster"
                    else ["Filo del Infinito", "Ángel Guardián", "Cimitarra Mercurial", "Bailarín Espectral"]
                )
            )
        )
        out_slots = []
        for idx_s, s_obj in enumerate(slots_list):
            sid = str(s_obj.get("id") or "")
            hit_groups = [gi for gi, grp in enumerate(_UNIQUE_PASSIVE_GROUPS) if sid in grp]
            conflict = any(gi in seen_groups for gi in hit_groups)
            if conflict and idx_s >= 1:
                replaced_obj = None
                for fb_name in fallback_pool:
                    cand = resolve_item(fb_name, map_id=map_id, archetype=archetype, exclude_ids=used_all | forbidden_ids)
                    cid = str(cand.get("id") or "")
                    c_groups = [gi for gi, grp in enumerate(_UNIQUE_PASSIVE_GROUPS) if cid in grp]
                    if cid and cid not in used_all and not any(gi in seen_groups for gi in c_groups):
                        replaced_obj = cand
                        used_all.add(cid)
                        for gi in c_groups:
                            seen_groups.add(gi)
                        break
                out_slots.append(replaced_obj or s_obj)
            else:
                for gi in hit_groups:
                    seen_groups.add(gi)
                out_slots.append(s_obj)
        return out_slots

    local_resolved_6 = _dedup_unique_passives(local_resolved_6)
    final_resolved_6 = list(local_resolved_6)

    # Traducir los ítems ya comprados por los 5 enemigos a es_MX y detectar ítems del más feedeado
    most_fed_champ = threats.get("most_fed_champ")
    most_fed_items_es: list[str] = []
    enemy_items_lines: list[str] = []
    for e in enemies_data:
        cname = normalize_champ_name(e.get("champion", ""))
        resolved_es = []
        item_icons = []
        enemy_ignored_ids = {"2003", "2010", "2031", "2052", "2055", "2138", "2139", "2140", "3340", "3363", "3364", "3330", "3513"}
        raw_ids = [
            str(i).strip()
            for i in (e.get("item_ids") or [])
            if str(i).strip().isdigit()
            and int(str(i).strip()) > 0
            and str(i).strip() not in enemy_ignored_ids
            and not is_trinket_item(str(i).strip(), map_id=map_id)
        ]
        if raw_ids:
            for iid in raw_ids:
                r_it = resolve_item(iid, map_id=map_id, archetype=archetype)
                name_es = r_it["name"] if r_it.get("valid") and not r_it.get("replaced") else iid
                icon_url = get_item_icon_url(iid)
                resolved_es.append(name_es)
                if icon_url:
                    item_icons.append({"id": iid, "name": name_es, "icon": icon_url})
        else:
            for raw_it in e.get("items", []):
                r_it = resolve_item(raw_it, map_id=map_id, archetype=archetype)
                rid = str(r_it.get("id") or "").strip()
                if rid and (rid in enemy_ignored_ids or is_trinket_item(rid, map_id=map_id)):
                    continue
                if r_it.get("valid") and not r_it.get("replaced"):
                    resolved_es.append(r_it["name"])
                    if r_it.get("icon"):
                        item_icons.append({"id": rid, "name": r_it["name"], "icon": r_it["icon"]})
                else:
                    resolved_es.append(str(raw_it))
        e["items_es_mx"] = resolved_es
        e["item_icons"] = item_icons[:6]
        e["champion_icon"] = get_champion_icon(cname)
        if most_fed_champ and cname == most_fed_champ:
            most_fed_items_es = resolved_es
        items_str = ", ".join(resolved_es) if resolved_es else "sin ítems"
        enemy_items_lines.append(
            f"{cname} ({e.get('kills')}/{e.get('deaths')}, {e.get('damage_type', 'AD')}): {items_str}"
        )

    enemy_full_context = " | ".join(enemy_items_lines)
    # Firma de ítems del enemigo más feedeado: si completa un ítem nuevo, dispara recálculo inmediato
    fed_items_sig = f"{most_fed_champ or 'none'}:{len(most_fed_items_es)}:{','.join(sorted(most_fed_items_es))}"
    player_profile = {} if is_demo else get_recent_5_profile()

    # Enriquecimiento con Gemini:
    # - En modo Demo, usar una nota coherente con la partida Demo (sin mezclar historial real del usuario).
    # - Recalcula máximo cada 5 minutos (300s) para no spamear cambios de build.
    # - Si el Core ya está congelado, Gemini solo ajusta los slots situacionales (3º, 4º, 5º).
    gemini_note = None
    build_source = "local"
    mode_upper = (game_mode or "CLASSIC").upper()
    has_expert_local = (
        champ in ("Ashe", "Varus", "Vex", "Neeko", "Braum", "Ezreal", "Kog'Maw", "Vayne", "Kai'Sa", "Graves")
        or champ in EXPERT_CHAMPION_PROFILES
    )
    use_gemini_full_build = (not is_demo) and bool(config.GEMINI_API_KEY) and (
        (not has_expert_local) or mode_upper != "CLASSIC"
    )

    # Filtrar banner de resistencias ESTRICTAMENTE según TU tipo de daño (AP vs AD vs Tanque/Enchanter)
    is_player_ap = (build_class in ("ap_burst", "ap_dps")) or (archetype == "Mago AP")
    is_player_ad = (
        (archetype in ("Tirador AD", "Luchador AD", "Asesino AD"))
        or (build_class in ("crit_marksman", "on_hit_hybrid", "ad_caster", "bruiser"))
    )
    if is_player_ap:
        threats["resistance_note_ad"] = None
        threats["resistance_note_active"] = threats.get("resistance_note_ap")
    elif is_player_ad:
        threats["resistance_note_ap"] = None
        threats["resistance_note_active"] = threats.get("resistance_note_ad")
    else:
        threats["resistance_note_ad"] = None
        threats["resistance_note_ap"] = None
        threats["resistance_note_active"] = None

    closed_build_names = [str(x.get("name") or "").strip() for x in final_resolved_6 if x and x.get("name")]

    # Riot Game Integrity (P0): no generar consejos tácticos situacionales IA en tiempo real (in_game).
    # El coaching IA se mantiene exclusivamente en pre-partida (Champ Select) y post-partida (Perfil / Revisión).
    gemini_note = None

    # Combinar razones de sinergia real del kit con amenazas enemigas si vienen del motor local
    if build_source == "local" and kit_reasons:
        reasons = kit_reasons[:2]

    # Normalizar 100% a español LAS las razones y nota de Gemini (traducir cualquier ítem suelto en inglés)
    clean_reasons = []
    seen_reason_keys: set[str] = set()
    for r_txt in (reasons or ["Comp equilibrada: sigue el núcleo estándar y compra 1 Pink antes de objetivos."]):
        t = _clean_gemini_text(translate_english_item_names_in_text(r_txt, map_id=map_id))
        if force_mortal_reminder and "Recuerdos de Lord Dominik" in t:
            t = t.replace("Recuerdos de Lord Dominik", "Recordatorio Mortal")
        rk = t.lower()
        if "complementa tu núcleo actual" in rk and any("complementa tu núcleo actual" in x for x in seen_reason_keys):
            continue
        if rk not in seen_reason_keys:
            seen_reason_keys.add(rk)
            clean_reasons.append(t)
    reasons = clean_reasons

    if gemini_note and gemini_note.get("tip"):
        t_tip = _clean_gemini_text(translate_english_item_names_in_text(gemini_note["tip"], map_id=map_id))
        if force_mortal_reminder and "Recuerdos de Lord Dominik" in t_tip:
            t_tip = t_tip.replace("Recuerdos de Lord Dominik", "Recordatorio Mortal")
        validated_tip = _validate_gemini_tip(
            t_tip,
            role=role,
            build_items=[str(x.get("name") or "") for x in final_resolved_6 if x and x.get("name")],
            build_style=build_style,
            archetype=archetype,
            enemy_names=[normalize_champ_name(e.get("champion", "")) for e in (enemies_data or []) if e.get("champion")],
        )
        gemini_note = {"tip": _clean_gemini_text(validated_tip)} if validated_tip else None

    boots_obj = final_resolved_6[0]
    core_objs = [final_resolved_6[1], final_resolved_6[2]]
    # En Soporte (Grieta del Invocador), la evolución del ítem de Soporte (Solsticio, Oposición Celestial, etc.)
    # ocupa 1 de los 6 slots normales -> máximo 5 ítems comprables (1 Botas + 2 Núcleo + 2 Situacionales = 6/6 total).
    if role == "Support" and mode_upper == "CLASSIC":
        sit_objs = [final_resolved_6[3], final_resolved_6[4]]
    else:
        sit_objs = [final_resolved_6[3], final_resolved_6[4], final_resolved_6[5]]

    # Misión de Carril 2026 (ADC en Grieta): las Botas van a su slot dedicado -> 6º ítem completo
    # Evitar overcap de crítico (> 100%): si ya hay >= 4 ítems de crítico (25% c/u), prohibir un 5º ítem de crítico
    quest_item_6 = None
    if role == "ADC" and mode_upper == "CLASSIC":
        used_6 = {str(x.get("id")) for x in final_resolved_6 if x.get("id")}
        crit_ids_map = get_crit_item_ids(map_id)
        crit_count_in_6 = sum(1 for x in final_resolved_6 if str(x.get("id") or "") in crit_ids_map)
        extra_crit_excl = set(crit_ids_map) if crit_count_in_6 >= 4 else set()
        # Si el jugador ya compró un 6º ítem completo real, respetarlo
        extra_owned = [iid for iid in owned_completed_ids if iid not in used_6]
        if extra_owned:
            quest_item_6 = resolve_item(extra_owned[0], map_id=map_id, archetype=archetype)
        else:
            has_hp_tanks = len(threats.get("armor_stackers") or []) >= 1 or any(
                normalize_champ_name(e.get("champion", "")) in TANK_CHAMPS
                for e in (enemies_data or [])
            )
            if heavy_cc:
                cand_6 = "Mercurial Scimitar (Anti-CC)"
            elif crit_count_in_6 >= 4 and has_hp_tanks:
                cand_6 = "Blade of the Ruined King (Anti-Tanques / HP)"
            elif fed_ap:
                cand_6 = "Wit's End (Vel. Ataque + RM)" if build_class == "on_hit_hybrid" else "Maw of Malmortius (Anti-AP)"
            elif fed_ad:
                cand_6 = "Guardian Angel (Supervivencia)"
            elif build_class == "on_hit_hybrid":
                cand_6 = "Zhonya's Hourglass" if champ == "Kai'Sa" else "Wit's End (Vel. Ataque + RM)"
            else:
                cand_6 = "Bloodthirster"
            fb_6 = (
                "Guardian Angel (Supervivencia)"
                if (build_class in ("on_hit_hybrid", "ad_caster") or crit_count_in_6 >= 4)
                else "Rapid Firecannon (Alcance / Crítico)"
            )
            quest_item_6 = resolve_item(
                cand_6,
                fallback_value=fb_6,
                map_id=map_id,
                archetype=archetype,
                is_boots=False,
                is_defensive=False,
                exclude_ids=used_6 | forbidden_ids | extra_crit_excl,
            )

    # Marcar tickets visuales ESTRICTAMENTE contra itemIDs reales del inventario (sin fallbacks ni fuzzy)
    ignored_ids = {"2003", "2010", "2031", "2052", "2055", "2138", "2139", "2140", "3340", "3363", "3364"}
    owned_ids: set[str] = {
        str(i).strip()
        for i in (my_item_ids or [])
        if str(i).strip() and str(i).strip() not in ignored_ids
    }
    owned_exact_names: set[str] = {
        str(n).strip().lower()
        for n in (my_items or [])
        if str(n).strip()
    }

    # Orden real 26.24: 1º Núcleo -> Botas (T2) -> 2º Núcleo -> 3º..6º
    # (Excepción: Botas T2 antes del 1º Núcleo solo en SUP roamers, MID roamers o TOP vs 2+ auto-atacantes)
    _BOOTS_RUSH_SUP = {"Bard", "Pyke", "Thresh", "Blitzcrank", "Rakan", "Alistar", "Nautilus", "Leona"}
    _BOOTS_RUSH_MID = {"Twisted Fate", "Taliyah", "Galio", "Aurelion Sol"}
    boots_before_core1 = (
        (role == "Support" and champ in _BOOTS_RUSH_SUP)
        or (role == "Mid" and champ in _BOOTS_RUSH_MID)
        or (role == "Top" and len(threats.get("ad_carries") or []) >= 2)
    )
    if boots_before_core1:
        ordered_slots = [boots_obj, core_objs[0], core_objs[1], *sit_objs]
    else:
        ordered_slots = [core_objs[0], boots_obj, core_objs[1], *sit_objs]
    if quest_item_6:
        ordered_slots.append(quest_item_6)
    ordered_slots = _dedup_unique_passives(ordered_slots)
    # Workaround RiotGames/developer-relations #1211: al completar Misión Bot 2026,
    # las Botas pasan al slot 8 (que liveclientdata 127.0.0.1:2999 no expone).
    _BOOTS_ALL_IDS = {
        "1001", "3006", "3008", "3009", "3020", "3047", "3111", "3158",
        "3168", "3170", "3171", "3172", "3173", "3174", "3175",
    }
    has_any_boots_now = bool(owned_ids & _BOOTS_ALL_IDS)
    seen_b = str(seen_boots_id or "").strip()
    auto_boots_mission = (
        role == "ADC"
        and mode_upper == "CLASSIC"
        and not has_any_boots_now
        and seen_b in _BOOTS_ALL_IDS
        and (len(owned_completed_ids) >= 1 or float(game_time_sec or 0.0) >= 600.0)
    )
    boots_moved_to_mission = bool(boots_in_mission_slot or auto_boots_mission)

    # Respetar Calzado Mágico: si el jugador lleva Magical Footwear (8304), no sugerir comprar Botas básicas (300g)
    raw_runes_str = " ".join(str(x) for x in (me.get("runes") or []) + [me.get("keystone_name") or "", me.get("sub_style_name") or ""]).lower()
    has_magical_footwear = (
        "calzado" in raw_runes_str
        or "magical footwear" in raw_runes_str
        or "8304" in raw_runes_str
    )
    boots_hint = (
        None
        if (has_magical_footwear or boots_before_core1 or has_any_boots_now or boots_moved_to_mission)
        else "💡 Botas básicas (300g) en un back temprano si te sobra oro."
    )
    # Asegurar coherencia 100%: ninguna razón puede mencionar ítems que no estén en la build actual
    reasons = _ensure_reasons_match_build(reasons, ordered_slots, threats)
    next_assigned = False
    pen_ad_keys = ("dominik", "recordatorio", "serylda", "terminus", "cuchilla oscura")
    pen_ap_keys = ("vacío", "vacio", "cripta", "llamasombr")
    for slot in ordered_slots:
        sid = str(slot.get("id") or "").strip()
        sname = str(slot.get("name") or "").strip().lower()
        is_boots_slot = (slot is boots_obj)
        # Nota pasiva discreta de resistencias sobre el ítem de penetración correspondiente
        if threats.get("resistance_note_ad") and any(k in sname for k in pen_ad_keys):
            slot["passive_note"] = threats["resistance_note_ad"]
        elif threats.get("resistance_note_ap") and any(k in sname for k in pen_ap_keys):
            slot["passive_note"] = threats["resistance_note_ap"]
        else:
            slot["passive_note"] = None
        # Coincidencia estricta: itemID exacto en inventario, botas en slot de misión 2026, o nombre exacto
        is_bought = (
            (is_boots_slot and boots_moved_to_mission)
            or (bool(sid) and sid in owned_ids)
            or (not owned_ids and bool(sname) and sname in owned_exact_names)
        )
        if is_bought:
            slot["status"] = "bought"
            if is_boots_slot and boots_moved_to_mission and not has_any_boots_now:
                slot["in_mission_slot"] = True
                slot["status_label"] = "✅ Comprado (slot de misión)"
            else:
                slot["in_mission_slot"] = False
                slot["status_label"] = "✅ Comprado"
            slot["recipe"] = None
            slot["buy_plan"] = None
        elif not next_assigned:
            slot["status"] = "next"
            slot["status_label"] = "➡️ Siguiente"
            slot["recipe"] = get_item_components(sid, map_id=map_id, owned_ids=my_item_ids)
            slot["buy_plan"] = compute_affordable_buy_plan(sid, current_gold, map_id=map_id, owned_ids=my_item_ids)
            next_assigned = True
        else:
            slot["status"] = "pending"
            slot["status_label"] = "⏳ Pendiente"
            # No pasar owned_ids en slots futuros para que componentes del ítem 'Siguiente' (ej. Solari)
            # no oculten el 1º sub-ítem de otro ítem con receta compartida (ej. Zeke)
            slot["recipe"] = get_item_components(sid, map_id=map_id, owned_ids=None)
            slot["buy_plan"] = None

    show_boots_mission_btn = (
        role == "ADC"
        and mode_upper == "CLASSIC"
        and not is_demo
        and boots_obj.get("status") != "bought"
        and (len(owned_completed_ids) >= 1 or float(game_time_sec or 0.0) >= 600.0)
    )

    # Ítem Inicial + Objetivo de 1er Back (Early Pathing — derivado estrictamente del 1er ítem real mostrado en ordered_slots)
    early_pathing = None
    first_core_slot = next((s for s in ordered_slots if s is not boots_obj and s.get("id")), None)
    if mode_upper == "CLASSIC" and first_core_slot:
        _STARTER_IDS = {"1054", "1055", "1056", "1086", "1120", "3070", "3865", "3866", "3867", "1101", "1102", "1103", "1082", "1083"}
        has_starter = bool(owned_ids & _STARTER_IDS)
        core1_obj = first_core_slot
        core1_id = str(core1_obj.get("id") or "").strip()
        core1_bought = core1_obj.get("status") == "bought"

        starter_info = None
        if not has_starter and not owned_completed_ids and float(game_time_sec or 0.0) < 300.0:
            _MOBILITY_JG = {
                "Evelynn", "Nidalee", "Elise", "Hecarim", "Kayn", "Lillia", "Graves",
                "Kindred", "Ekko", "Talon", "Zed", "Shaco", "Kha'Zix", "Rengar", "Nocturne",
            }
            _TEAR_START = {"Ryze", "Cassiopeia", "Anivia", "Kassadin"}
            _ALLIN_BOT_THREATS = {
                "Draven", "Samira", "Lucian", "Tristana", "Nilah", "Kalista",
                "Leona", "Nautilus", "Pyke", "Blitzcrank", "Alistar", "Rell", "Thresh",
            }
            enemy_names_live = [normalize_champ_name(e.get("champion", "")) for e in (enemies_data or [])]
            live_divers = [en for en in enemy_names_live if en in AD_ASSASSIN_DIVE_CHAMPS]
            has_allin_kill_lane = (
                len(live_divers) >= 2
                or (direct_opponent and normalize_champ_name(direct_opponent) in _ALLIN_BOT_THREATS)
                or any(en in _ALLIN_BOT_THREATS for en in enemy_names_live)
            )
            is_poke_lane_live = (
                len(threats.get("poke_threats") or []) >= 2
                or (direct_opponent and normalize_champ_name(direct_opponent) in POKE_CHAMPS)
            )
            if role == "Support":
                st_id, st_reason = "3865", "Misión de soporte y oro pasivo"
            elif role == "Jungla":
                if archetype == "Tanque" or build_class == "tank" or champ in TANK_CHAMPS:
                    st_id, st_reason = "1103", "Escudo y aguante en peleas"
                elif champ in _MOBILITY_JG:
                    st_id, st_reason = "1102", "Velocidad de movimiento y rotaciones"
                else:
                    st_id, st_reason = "1101", "Daño extra y ralentización en ganks"
            elif champ in _TEAR_START or (champ == "Varus" and build_class == "ad_caster"):
                st_id, st_reason = "3070", "Empieza a cargar maná desde nivel 1"
            elif archetype == "Mago AP" or build_class in ("ap_burst", "ap_dps"):
                st_id, st_reason = "1056", "Poder de habilidad y maná en línea"
            elif (archetype == "Tanque" or build_class == "tank" or champ in TANK_CHAMPS) and role == "Top":
                if is_poke_lane_live:
                    st_id, st_reason = "1054", "Sustain frente a desgaste constante a distancia"
                else:
                    st_id, st_reason = "1120", "+150 Vida y +8 Armadura/RM para aguantar línea y escalar como frontline"
            elif archetype == "Tirador AD" or role == "ADC":
                if has_allin_kill_lane:
                    st_id, st_reason = "1055", "+80 Vida extra y DA para aguantar all-in / kill lane temprana"
                else:
                    st_id, st_reason = "1086", "+7 DA, +15% Vel. Ataque y omnivampirismo para ritmo y sustain en línea"
            elif is_poke_lane_live:
                st_id, st_reason = "1054", "Sustain frente a desgaste constante"
            else:
                st_id, st_reason = "1055", "Presión de línea y robo de vida"

            st_res = resolve_item(st_id, map_id="11", archetype=archetype)
            starter_info = {
                "id": st_res.get("id", st_id),
                "name": st_res.get("name", ""),
                "icon": st_res.get("icon"),
                "gold": get_item_total_gold(st_res.get("id", st_id)),
                "reason": st_reason,
            }

        first_back_info = None
        if not core1_bought and not owned_completed_ids and float(game_time_sec or 0.0) < 840.0 and core1_id:
            c1_rec = get_item_components(core1_id, map_id="11", owned_ids=my_item_ids)
            raw_comps = [c for c in (c1_rec.get("components") or []) if isinstance(c, dict) and c.get("id")]
            pending_comps = [c for c in raw_comps if not c.get("owned")]
            if raw_comps:
                # Si el componente principal más caro del 1º Núcleo ya fue comprado, ocultar 1er Back
                top_all = max(raw_comps, key=lambda x: int(x.get("gold", 0) or 0))
                if not top_all.get("owned") and int(top_all.get("gold", 0) or 0) >= 600:
                    alt_label = None
                    if champ == "Ezreal" and "3070" not in owned_ids and "3004" not in owned_ids:
                        # Ezreal compra Lágrima (400g) en 1er Back (nunca al minuto 0) junto a componente de Trinidad
                        sheen = next((c for c in pending_comps if str(c.get("id")) == "3057"), None)
                        if sheen:
                            top_all = sheen
                        alt_label = "Lágrima de la Diosa (400g) + Espada Larga (350g)"
                    else:
                        cheaper = [
                            c for c in pending_comps
                            if c.get("id") != top_all.get("id") and int(c.get("gold", 0) or 0) > 0
                        ]
                        if cheaper:
                            ch_pick = max(cheaper, key=lambda x: int(x.get("gold", 0) or 0))
                            ch_g = int(ch_pick.get("gold", 0) or 0)
                            if (not has_magical_footwear) and (not has_any_boots_now) and ch_g <= 500:
                                alt_label = f"{ch_pick['name']} + Botas ({ch_g + 300}g)"
                            else:
                                alt_label = f"{ch_pick['name']} ({ch_g}g)"
                        elif (not has_magical_footwear) and (not has_any_boots_now):
                            alt_label = "Botas (300g) + componente básico"
                    first_back_info = {
                        "id": str(top_all["id"]),
                        "name": str(top_all.get("name") or ""),
                        "icon": top_all.get("icon"),
                        "gold": int(top_all.get("gold", 0) or 0),
                        "alt": alt_label,
                        "core_item_id": core1_id,
                        "core_item_name": str(core1_obj.get("name") or ""),
                    }

        if starter_info or first_back_info:
            early_pathing = {
                "starter": starter_info,
                "first_back": first_back_info,
            }

    is_full_build = bool(ordered_slots) and all(s.get("status") == "bought" for s in ordered_slots)
    full_build_advice = _build_full_build_advice(
        champ,
        archetype,
        ordered_slots,
        threats,
        map_id=map_id,
        role=role,
        build_class=build_class,
        durability=durability,
        is_full_build=is_full_build,
    )
    support_evo = (
        get_support_evolution_advice(champ, archetype, enemies_data, map_id=map_id)
        if (role == "Support" and mode_upper == "CLASSIC")
        else None
    )

    return {
        "archetype": archetype,
        "build_style": build_style,
        "build_source": build_source,
        "gemini_pending": bool(use_gemini_full_build and build_source != "gemini"),
        "boots": boots_obj["display"],
        "core": [c["display"] for c in core_objs],
        "situational": [s["display"] for s in sit_objs],
        "boots_item": boots_obj,
        "core_items": core_objs,
        "situational_items": sit_objs,
        "quest_item_6": quest_item_6,
        "boots_hint": boots_hint,
        "boots_before_core1": boots_before_core1,
        "show_boots_mission_btn": show_boots_mission_btn,
        "early_pathing": early_pathing,
        "skill_order": get_skill_and_runes(champ, role),
        "role_quest": get_role_quest_2026(role, game_mode),
        "support_evolution": support_evo,
        "full_build_advice": full_build_advice,
        "reasons": reasons or ["Comp equilibrada: sigue el núcleo estándar y compra 1 Pink antes de objetivos."],
        "threats": threats,
        "gemini_tip": "",
        "gemini_enabled": bool(config.GEMINI_API_KEY),
    }


def compute_player_style(analysis: dict) -> dict:
    """
    Genera un perfil táctico de estilo de jugador 100% aislado al rol principal (TOP, JUNGLA, MID, ADC, SOPORTE),
    separando claramente 'Tu estilo actual' (current_style) y 'Qué mejorar' (what_to_improve).
    Jamás recomienda abrir peleas ni entrar solo a poner visión profunda a un carry blando/mago, ni CS/m a Soporte.
    """
    from riot_api import build_calibrated_gpi, get_primary_role_metrics
    pm = get_primary_role_metrics(analysis)
    role = _normalize_diag_role(pm.get("role") or analysis.get("main_role", "ADC"))
    role_es = _role_display_es(role)
    k = float(pm.get("avg_kills", 0.0) or 0.0)
    d = float(pm.get("avg_deaths", 0.0) or 0.0)
    a = float(pm.get("avg_assists", 0.0) or 0.0)
    cs = float(pm.get("avg_cs_min", 0.0) or 0.0)
    pinks = float(pm.get("avg_pinks", 0.0) or 0.0)
    vis = float(pm.get("avg_vision_score", 0.0) or 0.0)
    kp = float(pm.get("avg_kp", 0.0) or 0.0)

    is_sup = role == "Support"
    is_jg = role == "Jungla"

    # Sincronizar las 4 píldoras directamente con los puntajes calibrados del Radar GPI (<40 Baja, 40-65 Media, >65 Alta)
    gpi_list, _ = build_calibrated_gpi(analysis)
    def _gpi_lvl(score: int) -> str:
        return "Alta" if score > 65 else ("Media" if score >= 40 else "Baja")
    gpi_by_idx = [int(x.get("val", 50) or 50) for x in gpi_list] if len(gpi_list) >= 4 else [50, 50, 50, 50]
    aggr = _gpi_lvl(gpi_by_idx[0])
    farm_lvl = _gpi_lvl(gpi_by_idx[1])
    surv = _gpi_lvl(gpi_by_idx[2])
    vis_lvl = _gpi_lvl(gpi_by_idx[3])
    farm_trait = f"Utilidad: {farm_lvl}" if is_sup else f"Farmeo: {farm_lvl}"

    if is_sup:
        if d >= 6.0:
            archetype = "🛡️ Soporte Playmaker de Alto Riesgo"
            current_style = f"Buscas jugadas y presencia constante en {role_es} ({a:.1f} asist./p, {kp:.0f}% KP), pero te expones demasiado ({d:.1f} muertes/p)."
            what_to_improve = "Elige mejores ventanas de engage/peel, controla tus muertes antes de objetivos y prepara visión 45 s antes de cada Dragón o Barón."
        elif vis_lvl == "Alta" and kp >= 55:
            archetype = "🧭 Soporte Controlador y Playmaker"
            current_style = f"Aportas visión sólida ({vis:.0f} vis, {pinks:.1f} pinks/p) y buena presencia en peleas ({kp:.0f}% KP)."
            what_to_improve = "Acompaña los timings de tu jungla para transformar tu control de visión en torres y objetivos tempranos."
        else:
            archetype = "🛡️ Soporte de Utilidad en Crecimiento"
            current_style = f"Juegas un {role_es} estable ({a:.1f} asist./p, {vis:.0f} vis/p) acompañando a tu carrilero."
            what_to_improve = "Sube tu participación en rotaciones a Mid/río y lleva siempre 1 Pink al volver a base antes de cada objetivo."
    elif is_jg:
        if d >= 6.0:
            archetype = "⚔️ Jungla Agresivo de Alto Riesgo"
            current_style = f"Fuerzas escaramuzas frecuentes ({k:.1f}/{d:.1f}/{a:.1f}) buscando ritmo temprano en {role_es}."
            what_to_improve = "Evita invasiones o ganks sin prioridad de carriles; asegura tu full clear antes de pelear objetivos."
        elif cs >= 6.2 and d <= 4.8:
            archetype = "🎯 Jungla Metódico y Controlador"
            current_style = f"Equilibras bien campamentos ({cs:.1f} CS/m) con muertes controladas ({d:.1f}/p)."
            what_to_improve = "Convierte tu ventaja de tempo en Larvas, Dragones y presión sobre la línea ganadora."
        else:
            archetype = "⚖️ Jungla Versátil en Crecimiento"
            current_style = f"Alternas limpieza ({cs:.1f} CS/m) con presencia en peleas ({kp:.0f}% KP) en {role_es}."
            what_to_improve = "Define un plan claro desde el minuto 1 (jugar hacia tu línea fuerte) y compra 1 Pink por objetivo."
    else:
        # Carrileros: TOP, MID, ADC (jamás recomendar abrir peleas ni visión profunda en solitario a carries)
        if k >= 7.5 and d >= 5.8:
            archetype = f"⚔️ {role_es} Agresivo Sin Freno"
            current_style = f"Generas mucha presión y kills en {role_es} ({k:.1f} kills/p), pero regalas bounties ({d:.1f} muertes/p)."
            what_to_improve = "Mantén tu daño sin sobreextender en mid-game: juega detrás de tu frontline y baja 1.5 muertes por partida."
        elif cs >= 7.0 and d <= 4.6:
            archetype = f"🎯 {role_es} Metódico y Consistente"
            current_style = f"Farmeas limpio ({cs:.1f} CS/m) y cuidas bien tu vida ({d:.1f} muertes/p) en {role_es}."
            what_to_improve = "Acelera la conversión de tu ventaja de oro en torres y presencia en peleas clave (KP%)."
        elif d >= 6.0:
            archetype = f"🎲 {role_es} de Alto Riesgo"
            current_style = f"Entras en demasiados intercambios 50/50 en {role_es} ({d:.1f} muertes/p, {cs:.1f} CS/m)."
            what_to_improve = (
                "Prioriza oleadas seguras, espera a que tu frontline absorba el primer CC y compra al menos 1 Pink defensivo."
                if role in ("ADC", "Mid")
                else "Trackea al jungla rival antes de empujar sin visión y pelea solo con ventaja de oleada o enfriamientos."
            )
        elif cs >= 6.4 and pinks < 0.8:
            archetype = f"🔥 {role_es} Enfocado en Farm"
            current_style = f"Sostienes buen ritmo de farmeo en {role_es} ({cs:.1f} CS/m), pero inviertes poco en visión ({pinks:.1f} pinks/p)."
            what_to_improve = "Compra 1 Pink defensivo para cubrir tu flanco al empujar y acompaña las rotaciones a objetivos."
        else:
            archetype = f"⚖️ {role_es} Equilibrado en Crecimiento"
            current_style = f"Base estable en {role_es} ({k:.1f}/{d:.1f}/{a:.1f}, {cs:.1f} CS/m) sin extremos negativos."
            what_to_improve = "Afina tu pool a 2–3 campeones sólidos de tu rol y sube tu impacto en daño/objetivos en mid-game."

    return {
        "archetype": archetype,
        "traits": [
            f"Agresividad: {aggr}",
            f"Supervivencia: {surv}",
            farm_trait,
            f"Visión: {vis_lvl}",
        ],
        "current_style": current_style,
        "what_to_improve": what_to_improve,
        "tactical_note": f"{current_style} {what_to_improve}",
        "role": role,
        "role_es": role_es,
        "basis_label": pm.get("basis_label", ""),
    }


def _normalize_diag_role(raw_role: str) -> str:
    r = str(raw_role or "").strip().lower()
    if r in ("top",):
        return "Top"
    if r in ("jungla", "jungle", "jg"):
        return "Jungla"
    if r in ("mid", "middle"):
        return "Mid"
    if r in ("support", "soporte", "utility", "sup"):
        return "Support"
    return "ADC"


def _role_display_es(role: str) -> str:
    return {
        "Top": "TOP",
        "Jungla": "JUNGLA",
        "Mid": "MID",
        "ADC": "ADC",
        "Support": "SOPORTE",
    }.get(role, role.upper())


def _rank_tier_offset(rank_label: str) -> float:
    """Ajuste sutil de exigencia de metas según la liga actual del invocador."""
    rl = str(rank_label or "").lower()
    if any(k in rl for k in ("maestro", "gran maestro", "retador", "challenger", "master")):
        return 0.8
    if "diamante" in rl:
        return 0.6
    if "esmeralda" in rl:
        return 0.4
    if "platino" in rl:
        return 0.2
    if any(k in rl for k in ("hierro", "bronce")):
        return -0.4
    if "plata" in rl:
        return -0.2
    return 0.0


def generate_profile_diagnosis(analysis: dict) -> dict:
    """
    Genera un diagnóstico honesto y 100% calibrado para los 5 roles (TOP, JUNGLA, MID, ADC, SOPORTE):
    - Filtra estrictamente el Champion Pool por el rol principal real de cada partida.
    - Ordena ✅ Deja fijos por WR%, KDA y consistencia (≥ 2p, WR ≥ 50%, muertes controladas).
    - Clasifica ⚠️ Evita / En pausa para WR bajo (< 45%), 0% WR o muertes excesivas.
    - Calibra errores y 3 metas numéricas según rol y liga (sin castigar CS/m a Soporte ni usar 6.8 en Jungla).
    """
    from riot_api import get_primary_role_metrics
    pm = get_primary_role_metrics(analysis)
    role = _normalize_diag_role(pm.get("role") or analysis.get("main_role", "ADC"))
    role_es = _role_display_es(role)
    rank_label = str(analysis.get("rank_label") or "Sin clasificar")
    tier_off = _rank_tier_offset(rank_label)

    avg_k = float(pm.get("avg_kills", 0.0) or 0.0)
    avg_d = float(pm.get("avg_deaths", 0.0) or 0.0)
    avg_a = float(pm.get("avg_assists", 0.0) or 0.0)
    avg_cs = float(pm.get("avg_cs_min", 0.0) or 0.0)
    avg_pinks = float(pm.get("avg_pinks", 0.0) or 0.0)
    avg_vis = float(pm.get("avg_vision_score", 0.0) or 0.0)
    avg_kp = float(pm.get("avg_kp", 0.0) or 0.0)
    wr = float(pm.get("recent_wr", 0.0) or 0.0)
    role_games_n = int(pm.get("games", analysis.get("games_analyzed", 0)) or 0)
    cold = analysis.get("cold_champs", []) or []
    champs = analysis.get("champions", []) or []

    # 1) Filtrar campeones estrictamente al rol principal (jamás mezclar autofill en el pool del rol)
    def _champ_matches_main_role(c_row: dict) -> bool:
        c_role_raw = str(c_row.get("role") or "").strip()
        if c_role_raw:
            return _normalize_diag_role(c_role_raw) == role
        c_name = str(c_row.get("champ") or "")
        c_cs = float(c_row.get("avg_cs", 0.0) or 0.0)
        if role in ("ADC", "Mid", "Top") and c_cs < 2.8:
            return False
        if role == "Support" and c_cs >= 4.5:
            return False
        return _normalize_diag_role(infer_role_from_champ(c_name, "")) == role

    role_champs = [c for c in champs if _champ_matches_main_role(c)]
    max_solid_deaths = 7.0 if role == "Support" else 6.5

    # Ranking inteligente de ✅ Deja fijos: ≥ 2p, WR ≥ 50%, muertes controladas; ordenado por WR%, KDA, partidas y menos muertes
    solid_rows = sorted(
        [
            c
            for c in role_champs
            if int(c.get("games", 0) or 0) >= 2
            and float(c.get("wr_pct", 0) or 0) >= 50.0
            and float(c.get("avg_deaths", 99) or 99) <= max_solid_deaths
        ],
        key=lambda x: (
            -float(x.get("wr_pct", 0) or 0),
            -float(x.get("kda", 0) or 0),
            -int(x.get("games", 0) or 0),
            float(x.get("avg_deaths", 99) or 99),
        ),
    )
    solid_picks = [c["champ"] for c in solid_rows[:3]]

    # ⚠️ Evita / En pausa: exigir ≥ 2p con WR < 45% (o derrota real 0% WR con muertes altas) — jamás castigar 1V 0D (100% WR)
    avoid_picks: list[str] = []
    for c in role_champs:
        cname = c["champ"]
        if cname in solid_picks:
            continue
        g = int(c.get("games", 0) or 0)
        c_wins = int(c.get("wins", 0) or 0)
        c_wr = float(c.get("wr_pct", 0) or 0)
        c_d = float(c.get("avg_deaths", 0) or 0)
        if (g >= 2 and (c_wr < 45.0 or c_d >= 9.0)) or (c_wins == 0 and c_wr == 0.0 and (g >= 2 or c_d >= 7.0)):
            avoid_picks.append(cname)
    for c_name in cold:
        if c_name not in solid_picks and c_name not in avoid_picks:
            c_match = next((x for x in role_champs if x.get("champ") == c_name), None)
            if c_match and (int(c_match.get("games", 0) or 0) >= 2 or int(c_match.get("wins", 0) or 0) == 0):
                avoid_picks.append(c_name)

    if len(solid_picks) >= 2:
        pool_line = f"Rol {role_es} · ✅ Deja fijos (≥ 2p, ≥ 50% WR y muertes controladas): {', '.join(solid_picks[:3])}."
    elif len(solid_picks) == 1:
        pool_line = f"Rol {role_es} · ✅ Base sólida: {solid_picks[0]} · Falta muestra (≥ 2–3p con ≥ 50% WR y muertes controladas en {role_es}) para definir tu 2º pick fijo."
    else:
        pool_line = f"Rol {role_es} · Falta muestra sólida (≥ 2p con ≥ 50% WR y muertes controladas en {role_es}) para fijar tu pool; consolida 2 campeones cómodos en tu rol."

    if avoid_picks:
        pool_line += f" ⚠️ Evita / en pausa: {', '.join(avoid_picks[:3])}."

    # 1b) Detección dinámica de Rol Secundario (100% genérica para los 5 roles, solo si el #2 tiene ≥ 2p)
    sec_role: str | None = None
    sec_games = 0
    raw_sec = analysis.get("secondary_role")
    if raw_sec:
        cand_sec = _normalize_diag_role(raw_sec)
        cand_g = int(analysis.get("secondary_role_games", 0) or 0)
        if cand_sec != role and (cand_g == 0 or cand_g >= 2):
            sec_role = cand_sec
            sec_games = cand_g
    if not sec_role:
        rc = analysis.get("role_counts")
        if isinstance(rc, dict) and rc:
            norm_rc: dict[str, int] = {}
            for rk, rv in rc.items():
                nr = _normalize_diag_role(rk)
                norm_rc[nr] = norm_rc.get(nr, 0) + int(rv or 0)
            s_roles = sorted(norm_rc.items(), key=lambda x: (-x[1], x[0]))
            if len(s_roles) >= 2 and s_roles[1][0] != role and s_roles[1][1] >= 2:
                sec_role, sec_games = s_roles[1][0], int(s_roles[1][1])
        elif isinstance(analysis.get("roles_breakdown"), list) and analysis["roles_breakdown"]:
            rb = sorted(analysis["roles_breakdown"], key=lambda x: -int(x.get("games", 0) or 0))
            others = [r for r in rb if _normalize_diag_role(r.get("role", "")) != role and int(r.get("games", 0) or 0) >= 2]
            if others:
                sec_role = _normalize_diag_role(others[0].get("role", ""))
                sec_games = int(others[0].get("games", 0) or 0)

    sec_pool_line = None
    if sec_role:
        sec_role_es = _role_display_es(sec_role)
        sec_champs = [
            c
            for c in champs
            if (
                _normalize_diag_role(c.get("role")) == sec_role
                if str(c.get("role") or "").strip()
                else _normalize_diag_role(infer_role_from_champ(c.get("champ", ""), "")) == sec_role
            )
        ]
        # Elegir los 1–2 mejores respaldos jugados en ese rol secundario (priorizando WR%, KDA y menos muertes; nunca 0% WR)
        sec_ranked = sorted(
            [
                c
                for c in sec_champs
                if float(c.get("wr_pct", 0) or 0) >= 50.0 and float(c.get("avg_deaths", 99) or 99) <= 7.5
            ],
            key=lambda x: (
                -float(x.get("wr_pct", 0) or 0),
                -float(x.get("kda", 0) or 0),
                -int(x.get("games", 0) or 0),
                float(x.get("avg_deaths", 99) or 99),
            ),
        )
        sec_picks = [c["champ"] for c in sec_ranked[:2]]
        g_tag = f" · {sec_games}p" if sec_games >= 2 else ""
        if sec_picks:
            sec_pool_line = f"🔄 Rol Secundario ({sec_role_es}{g_tag}): Respaldo sugerido: {', '.join(sec_picks)}."
        else:
            sec_pool_line = f"🔄 Rol Secundario ({sec_role_es}{g_tag}): Sin respaldo consolidado aún (ningún pick con ≥ 50% WR)."
        pool_line = f"{pool_line}\n{sec_pool_line}"

    # 2) Metas y errores calibrados por rol y liga
    if role == "Support":
        death_cap = round(max(4.2, min(5.2, 5.0 - tier_off * 0.4)), 1)
        vis_target = int(round(36 + tier_off * 12))
        pink_target = 4 if tier_off >= 0.4 else 3
        kp_target = int(round(60 + max(0.0, tier_off * 5)))
        errors = []
        if avg_d > death_cap + 0.5:
            errors.append(f"Demasiadas muertes promedio ({avg_d}/p vs meta ≤ {death_cap}): evita morir al wardear sin cobertura.")
        if avg_vis > 0 and avg_vis < vis_target:
            errors.append(f"Visión mejorable para Soporte ({avg_vis} vis/p vs meta ≥ {vis_target}): rota a limpiar visión 45 s antes de objetivos.")
        if avg_pinks < pink_target:
            errors.append(f"Pocos Pinks para Soporte ({avg_pinks}/p vs meta ≥ {pink_target}): prioriza control de río y arbustos clave.")
        if avg_kp > 0 and avg_kp < kp_target:
            errors.append(f"Baja participación en peleas ({avg_kp}% KP vs meta ≥ {kp_target}%): acompaña los roams de tu jungla.")
        if avoid_picks:
            errors.append(f"Fuga de LP en picks de {role_es} en pausa ({', '.join(avoid_picks[:2])}).")
        if not errors:
            errors.append(f"Base sólida como Soporte ({wr}% WR reciente): mantén tu control de visión y presencia en objetivos.")
        goals = [
            f"Muertes ≤ {round(max(3.8, min(death_cap, avg_d - 0.8 if avg_d > death_cap else death_cap)), 1)} por partida",
            f"Visión ≥ {max(vis_target, int(round(avg_vis + 4))) if avg_vis > 0 else vis_target}/p y al menos {pink_target} Pinks por partida",
            f"KP% ≥ {kp_target}% (o ≥ {max(11, int(round(avg_a + 1)))} asistencias/p)",
        ]
        summary_line = f"{rank_label} · {role_es} · {wr}% WR en {analysis.get('games_analyzed')}p ({avg_d} muertes, {avg_vis} vis/p, {avg_pinks} Pinks/p)."

    elif role == "Jungla":
        death_cap = round(max(4.0, min(5.0, 4.8 - tier_off * 0.4)), 1)
        cs_target = round(max(5.2, min(6.4, 5.6 + tier_off * 0.6)), 1)
        kp_target = int(round(58 + max(0.0, tier_off * 5)))
        pink_target = 2
        errors = []
        if avg_d > death_cap + 0.4:
            errors.append(f"Demasiadas muertes en Jungla ({avg_d}/p vs meta ≤ {death_cap}): perder tempo antes de dragón/barón cuesta objetivos.")
        if avg_cs > 0 and avg_cs < cs_target:
            errors.append(f"Ritmo de campamentos bajo ({avg_cs} CS/m vs meta Jungla ≥ {cs_target}): limpia en secuencia entre ganks.")
        if avg_kp > 0 and avg_kp < kp_target:
            errors.append(f"Baja participación en mapa ({avg_kp}% KP vs meta ≥ {kp_target}%): coordina tus ganks con oleadas empujadas.")
        if avg_pinks < 1.5:
            errors.append(f"Poca visión en río/objetivos ({avg_pinks} Pinks/p vs meta ≥ {pink_target}): asegura control del foso antes de iniciar.")
        if avoid_picks:
            errors.append(f"Fuga de LP en picks de {role_es} en pausa ({', '.join(avoid_picks[:2])}).")
        if not errors:
            errors.append(f"Buen control de tempo en Jungla ({wr}% WR reciente): convierte ventajas tempranas en objetivos encadenados.")
        goals = [
            f"Muertes ≤ {round(max(3.6, min(death_cap, avg_d - 0.8 if avg_d > death_cap else death_cap)), 1)} por partida",
            f"Farmeo de Jungla ≥ {round(max(cs_target, min(6.5, avg_cs + 0.4)), 1)} CS/m y KP% ≥ {kp_target}%",
            f"Al menos {pink_target} Pinks comprados por partida para control de objetivos",
        ]
        summary_line = f"{rank_label} · {role_es} · {wr}% WR en {analysis.get('games_analyzed')}p ({avg_d} muertes, {avg_cs} CS/m, {avg_pinks} Pinks/p)."

    else:
        # Carrileros: TOP, MID, ADC
        base_cs = {"Top": 6.4, "Mid": 6.6, "ADC": 6.8}[role]
        cs_target = round(max(5.8, min(7.8, base_cs + tier_off * 0.7)), 1)
        death_cap = round(max(3.8, min(4.8, (4.5 if role == "ADC" else 4.8) - tier_off * 0.3)), 1)
        kp_target = 52 if role in ("ADC", "Mid") else 45
        pink_target = 2 if tier_off >= 0.4 else 1
        errors = []
        if avg_d > death_cap + 0.4:
            errors.append(f"Demasiadas muertes promedio ({avg_d}/p vs meta ≤ {death_cap}): te saca del mapa antes de objetivos clave.")
        if avg_cs > 0 and avg_cs < cs_target:
            errors.append(f"Farmeo mejorable para {role_es} ({avg_cs} CS/m vs meta ≥ {cs_target}): pierdes oro seguro en mid-game.")
        if avg_kp > 0 and avg_kp < kp_target:
            errors.append(f"Participación baja en peleas ({avg_kp}% KP vs meta ≥ {kp_target}%): rota tras empujar tu oleada.")
        if avg_pinks < 1.0:
            errors.append(f"Poca inversión en visión ({avg_pinks} Pinks/p): compra al menos {pink_target}–2 Centinelas de Control.")
        if avoid_picks:
            errors.append(f"Fuga de LP en picks de {role_es} en pausa ({', '.join(avoid_picks[:2])}).")
        if not errors:
            errors.append(f"Base sólida en {role_es} ({wr}% WR reciente): enfócate en consistencia y cerrar partidas con ventaja.")
        goals = [
            f"Muertes ≤ {round(max(3.5, min(death_cap, avg_d - 0.8 if avg_d > death_cap else death_cap)), 1)} por partida",
            f"Farmeo ≥ {round(max(cs_target, min(8.0, avg_cs + 0.4)), 1)} CS/m en {role_es}",
            f"KP% ≥ {kp_target}% y al menos {pink_target} Pink comprado en cada partida",
        ]
        summary_line = f"{rank_label} · {role_es} · {wr}% WR en {analysis.get('games_analyzed')}p ({avg_d} muertes, {avg_cs} CS/m, {avg_pinks} Pinks/p)."

    result = {
        "source": "local",
        "player_style": compute_player_style(analysis),
        "primary_role": role,
        "secondary_role": sec_role,
        "secondary_role_games": sec_games,
        "secondary_pool_plan": sec_pool_line,
        "summary": summary_line,
        "errors": errors[:3],
        "pool_plan": pool_line,
        "goals": goals,
    }

    if config.GEMINI_API_KEY:
        try:
            champs_src_prompt = role_champs if role_champs else champs
            champs_txt = ", ".join(
                (
                    f"{c['champ']}[{_role_display_es(_normalize_diag_role(c.get('role') or role))}]({c['wins']}V-{c['losses']}D, {c['wr_pct']}%, KDA {c.get('kda', 0)}, {c['avg_deaths']}D, {c.get('avg_vision', 0)}vis)"
                    if role == "Support"
                    else f"{c['champ']}[{_role_display_es(_normalize_diag_role(c.get('role') or role))}]({c['wins']}V-{c['losses']}D, {c['wr_pct']}%, KDA {c.get('kda', 0)}, {c['avg_deaths']}D, {c['avg_cs']}CS/m)"
                )
                for c in champs_src_prompt[:6]
            )
            p_style = result.get("player_style") or {}
            badges_txt = ", ".join(
                f"{b.get('label')}: {b.get('value')}"
                for b in (p_style.get("badges") or [])
                if b.get("label")
            )
            farm_is_good = any(
                "farm" in str(b.get("label", "")).lower()
                and any(ok in str(b.get("value", "")).lower() for ok in ("bueno", "alto", "sólido", "solido", "excelente"))
                for b in (p_style.get("badges") or [])
            )
            role_rule = (
                f"NUNCA menciones ni pongas metas de CS/m para SOPORTE (metas reales para {rank_label}: muertes ≤ {death_cap}, Visión ≥ {vis_target}/p, Pinks ≥ {pink_target}/p, KP ≥ {kp_target}%)."
                if role == "Support"
                else (
                    f"Para JUNGLA en {rank_label} usa metas realistas (CS/m ≥ {cs_target}, muertes ≤ {death_cap}, KP ≥ {kp_target}%, Pinks ≥ {pink_target}), nunca metas de carrilero."
                    if role == "Jungla"
                    else f"Usa exactamente las metas calibradas de {role_es} en {rank_label}: CS/m ≥ {cs_target}, muertes ≤ {death_cap}, KP ≥ {kp_target}%, Pinks ≥ {pink_target}. Prohibido pedir metas de Diamante (como 7.5+ CS/m) en ligas de Oro o inferiores."
                )
            )
            prompt = (
                f'Eres coach profesional de LoL en español Latinoamérica (LAS), tono constructivo y objetivo (jamás tóxico ni agresivo). '
                f'Devuelve SOLO JSON con claves exactas: '
                f'"summary" (1 frase directa), "errors" (lista de 3 errores estadísticos cortos), '
                f'"goals" (lista de 3 metas numéricas calibradas al rol {role_es} en {rank_label}). '
                f"REGLAS ESTRICTAS: {role_rule} "
                f"COHERENCIA OBLIGATORIA con los badges ya calculados ({badges_txt or 'N/A'}): "
                f"si un badge marca 'Bueno', 'Alto' o 'Sólido' (ej. Farmeo: Bueno), PROHIBIDO listarlo como error ni pedirle metas irrealistas. "
                f"Usa ÚNICAMENTE estos datos reales (prohibido inventar datos): "
                f"Jugador: {analysis.get('riot_id')}. Rango: {rank_label}. Record: {analysis.get('ranked_record')}. "
                f"Cola analizada: {analysis.get('queue_analyzed')} ({pm.get('basis_label')}, {wr}% WR en {role_games_n}p de {role_es}). "
                f"Rol principal: {role_es}. Promedios SOLO de {role_es}: {avg_k}/{avg_d}/{avg_a}, "
                f"{'' if role == 'Support' else f'{avg_cs} CS/m, '}{avg_vis} vis/p, {avg_pinks} Pinks/p, {avg_kp}% KP. Campeones de {role_es}: {champs_txt}."
            )
            url = (
                f"https://generativelanguage.googleapis.com/v1beta/models/"
                f"{GEMINI_MODEL}:generateContent?key={config.GEMINI_API_KEY}"
            )
            resp = requests.post(
                url,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.25,
                        "maxOutputTokens": 450,
                        "responseMimeType": "application/json",
                    },
                },
                timeout=12,
            )
            if resp.status_code == 200:
                raw = (
                    resp.json()
                    .get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                )
                parsed = _extract_json_object(raw)
                if parsed and parsed.get("summary") and isinstance(parsed.get("errors"), list):
                    g_errors = [str(e).strip() for e in parsed["errors"][:3] if str(e).strip()]
                    g_goals = [str(g).strip() for g in parsed.get("goals", goals)[:3] if str(g).strip()]
                    # Blindaje Support: jamás colar metas/errores de CS/m en Soporte
                    if role == "Support":
                        g_errors = [e for e in g_errors if "cs/m" not in e.lower() and "farmeo" not in e.lower()] or errors[:3]
                        g_goals = [g for g in g_goals if "cs/m" not in g.lower() and "farmeo" not in g.lower()] or goals
                    elif farm_is_good:
                        # Blindaje coherencia: si el badge determinista dice Farmeo: Bueno/Sólido, no contradecirlo
                        g_errors = [
                            e for e in g_errors
                            if not any(k in e.lower() for k in ("bajo farm", "farmeo bajo", "poco farm", "cs/m bajo"))
                        ]
                        for fb_e in errors:
                            if len(g_errors) >= 3:
                                break
                            if fb_e not in g_errors:
                                g_errors.append(fb_e)
                        if not g_errors:
                            g_errors = errors[:3]
                    result = {
                        "source": "gemini",
                        "player_style": result["player_style"],
                        "primary_role": role,
                        "secondary_role": sec_role,
                        "secondary_role_games": sec_games,
                        "secondary_pool_plan": sec_pool_line,
                        "summary": str(parsed["summary"]).strip(),
                        "errors": g_errors[:3],
                        # Mantener SIEMPRE pool_plan determinista 100% verificado por rol y WR/KDA
                        "pool_plan": pool_line,
                        "goals": g_goals[:3] if len(g_goals) >= 2 else goals,
                    }
        except Exception:
            pass

    return result
