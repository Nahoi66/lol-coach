"""
Integración 100% oficial con Riot Games Developer API:
  - Account-V1 (Riot ID -> PUUID)
  - League-V4 (Rango, LP, Victorias/Derrotas reales)
  - Match-V5 (Últimas 20 partidas Solo/Dúo completas con KDA, CS/m, Pinks y campeones)
Solo se activa cuando RIOT_API_KEY está configurada en .env (o Configuración avanzada).
"""
from concurrent.futures import ThreadPoolExecutor
import threading
import time
from urllib.parse import quote
import requests
from champion_data import infer_role_from_champ, normalize_champ_name
from item_data import get_ddragon_version
from visual_icons import get_champion_icon

PLATFORM_HOSTS = {
    "LAS": "la2.api.riotgames.com",
    "LAN": "la1.api.riotgames.com",
    "NA": "na1.api.riotgames.com",
    "BR": "br1.api.riotgames.com",
    "EUW": "euw1.api.riotgames.com",
    "EUNE": "eun1.api.riotgames.com",
    "KR": "kr.api.riotgames.com",
}

REGIONAL_HOSTS = {
    "LAS": "americas.api.riotgames.com",
    "LAN": "americas.api.riotgames.com",
    "NA": "americas.api.riotgames.com",
    "BR": "americas.api.riotgames.com",
    "EUW": "europe.api.riotgames.com",
    "EUNE": "europe.api.riotgames.com",
    "KR": "asia.api.riotgames.com",
}

TIER_ES = {
    "IRON": "Hierro",
    "BRONZE": "Bronce",
    "SILVER": "Plata",
    "GOLD": "Oro",
    "PLATINUM": "Platino",
    "EMERALD": "Esmeralda",
    "DIAMOND": "Diamante",
    "MASTER": "Maestro",
    "GRANDMASTER": "Gran Maestro",
    "CHALLENGER": "Retador",
}

POS_TO_ROLE = {
    "TOP": "Top",
    "JUNGLE": "Jungla",
    "MIDDLE": "Mid",
    "BOTTOM": "ADC",
    "UTILITY": "Support",
}


def _riot_get(url: str, api_key: str, timeout: float = 8.0) -> tuple[int, dict | list | None]:
    try:
        r = requests.get(
            url,
            headers={"X-Riot-Token": api_key, "Accept": "application/json"},
            timeout=timeout,
        )
        if r.status_code == 200:
            return 200, r.json()
        return r.status_code, None
    except Exception:
        return 0, None


_TIER_ORDER = ["Hierro", "Bronce", "Plata", "Oro", "Platino", "Esmeralda", "Diamante", "Maestro+"]

_TIER_BENCHMARKS_BASE: dict[str, dict] = {
    "Hierro":        {"cs10_l": 46, "cs10_j": 42, "assists_s": 9.5,  "gd15": 0,   "early_deaths": 3.0, "solo_deaths": 1.7, "late_deaths": 4.5, "dmg_gold_ratio": 0.86, "kp": 50, "turret_l": 2100, "turret_j": 1500, "turret_s": 850,  "vis_l": 15, "vis_j": 20, "vis_s": 36},
    "Bronce":        {"cs10_l": 51, "cs10_j": 47, "assists_s": 10.0, "gd15": 0,   "early_deaths": 2.7, "solo_deaths": 1.5, "late_deaths": 4.1, "dmg_gold_ratio": 0.90, "kp": 53, "turret_l": 2400, "turret_j": 1750, "turret_s": 950,  "vis_l": 17, "vis_j": 22, "vis_s": 40},
    "Plata":         {"cs10_l": 55, "cs10_j": 52, "assists_s": 10.5, "gd15": 0,   "early_deaths": 2.4, "solo_deaths": 1.3, "late_deaths": 3.7, "dmg_gold_ratio": 0.94, "kp": 56, "turret_l": 2700, "turret_j": 2000, "turret_s": 1100, "vis_l": 19, "vis_j": 25, "vis_s": 44},
    "Oro":           {"cs10_l": 60, "cs10_j": 56, "assists_s": 11.0, "gd15": 0,   "early_deaths": 2.2, "solo_deaths": 1.1, "late_deaths": 3.4, "dmg_gold_ratio": 0.98, "kp": 58, "turret_l": 3000, "turret_j": 2250, "turret_s": 1250, "vis_l": 21, "vis_j": 27, "vis_s": 48},
    "Platino":       {"cs10_l": 66, "cs10_j": 61, "assists_s": 12.5, "gd15": 150, "early_deaths": 1.9, "solo_deaths": 0.9, "late_deaths": 3.0, "dmg_gold_ratio": 1.02, "kp": 61, "turret_l": 3400, "turret_j": 2550, "turret_s": 1400, "vis_l": 23, "vis_j": 30, "vis_s": 52},
    "Esmeralda":     {"cs10_l": 71, "cs10_j": 65, "assists_s": 13.5, "gd15": 200, "early_deaths": 1.7, "solo_deaths": 0.8, "late_deaths": 2.7, "dmg_gold_ratio": 1.05, "kp": 63, "turret_l": 3800, "turret_j": 2850, "turret_s": 1550, "vis_l": 25, "vis_j": 32, "vis_s": 56},
    "Diamante":      {"cs10_l": 75, "cs10_j": 69, "assists_s": 14.5, "gd15": 220, "early_deaths": 1.5, "solo_deaths": 0.7, "late_deaths": 2.4, "dmg_gold_ratio": 1.08, "kp": 65, "turret_l": 4200, "turret_j": 3100, "turret_s": 1700, "vis_l": 27, "vis_j": 35, "vis_s": 60},
    "Maestro+":      {"cs10_l": 80, "cs10_j": 73, "assists_s": 15.5, "gd15": 250, "early_deaths": 1.3, "solo_deaths": 0.6, "late_deaths": 2.1, "dmg_gold_ratio": 1.11, "kp": 67, "turret_l": 4500, "turret_j": 3350, "turret_s": 1850, "vis_l": 29, "vis_j": 37, "vis_s": 64},
    "Consolidación": {"cs10_l": 84, "cs10_j": 76, "assists_s": 16.5, "gd15": 300, "early_deaths": 1.1, "solo_deaths": 0.5, "late_deaths": 1.9, "dmg_gold_ratio": 1.14, "kp": 69, "turret_l": 4800, "turret_j": 3600, "turret_s": 2000, "vis_l": 31, "vis_j": 40, "vis_s": 68},
}


def _build_rank_benchmarks(rank_label: str | None, main_role: str) -> dict:
    """Devuelve benchmarks calibrados por rol (Carrilero / Jungla / Support) para el rango actual y el siguiente."""
    rl = str(rank_label or "").strip().lower()
    detected = None
    if any(k in rl for k in ("retador", "challenger", "gran maestro", "grandmaster", "maestro", "master")):
        detected = "Maestro+"
    elif "diamante" in rl or "diamond" in rl:
        detected = "Diamante"
    elif "esmeralda" in rl or "emerald" in rl:
        detected = "Esmeralda"
    elif "platino" in rl or "platinum" in rl:
        detected = "Platino"
    elif "oro" in rl or "gold" in rl:
        detected = "Oro"
    elif "plata" in rl or "silver" in rl:
        detected = "Plata"
    elif "bronce" in rl or "bronze" in rl:
        detected = "Bronce"
    elif "hierro" in rl or "iron" in rl:
        detected = "Hierro"

    if detected is None:
        cur_key = "Oro"
        nxt_key = "Platino"
        cur_label = "Ref. Oro"
        nxt_label = "Platino"
        tier_summary = "Sin clasificar (Ref. Oro → Platino)"
    elif detected == "Maestro+":
        cur_key = "Maestro+"
        nxt_key = "Consolidación"
        cur_label = "Maestro+"
        nxt_label = "Consolidación"
        tier_summary = "Maestro+ → Consolidación"
    else:
        idx = _TIER_ORDER.index(detected)
        cur_key = detected
        nxt_key = _TIER_ORDER[idx + 1]
        cur_label = cur_key
        nxt_label = nxt_key
        tier_summary = f"{cur_label} → {nxt_label}"

    # Unificar KP% con el Radar GPI calibrado por rol + liga
    _KP_ROLE_DELTA = {"Support": 0, "Jungla": -1, "Top": -7, "Mid": -7, "ADC": -7}
    def _project(tier_key: str) -> dict:
        b = _TIER_BENCHMARKS_BASE[tier_key]
        kp_base = max(42, b["kp"] - 5 + _KP_ROLE_DELTA.get(main_role, -7))
        if main_role == "Support":
            return {
                "cs10": 0,
                "assists": b["assists_s"],
                "gd15": b["gd15"],
                "early_deaths": b["early_deaths"],
                "solo_deaths": b["solo_deaths"],
                "late_deaths": b["late_deaths"],
                "dmg_gold_ratio": b["dmg_gold_ratio"],
                "kp": kp_base,
                "turret_dmg": b["turret_s"],
                "vision": b["vis_s"],
                "pinks": round(2.4 + 0.35 * _TIER_ORDER.index(tier_key), 1) if tier_key in _TIER_ORDER else 4.0,
            }
        if main_role == "Jungla":
            return {
                "cs10": b["cs10_j"],
                "assists": b["assists_s"],
                "gd15": b["gd15"],
                "early_deaths": b["early_deaths"],
                "solo_deaths": b["solo_deaths"],
                "late_deaths": b["late_deaths"],
                "dmg_gold_ratio": b["dmg_gold_ratio"],
                "kp": kp_base,
                "turret_dmg": b["turret_j"],
                "vision": b["vis_j"],
                "pinks": round(1.3 + 0.25 * _TIER_ORDER.index(tier_key), 1) if tier_key in _TIER_ORDER else 2.5,
            }
        return {
            "cs10": b["cs10_l"],
            "assists": b["assists_s"],
            "gd15": b["gd15"],
            "early_deaths": b["early_deaths"],
            "solo_deaths": b["solo_deaths"],
            "late_deaths": b["late_deaths"],
            "dmg_gold_ratio": b["dmg_gold_ratio"],
            "kp": kp_base,
            "turret_dmg": b["turret_l"],
            "vision": b["vis_l"],
            "pinks": round(0.9 + 0.22 * _TIER_ORDER.index(tier_key), 1) if tier_key in _TIER_ORDER else 2.0,
        }

    return {
        "cur_label": cur_label,
        "nxt_label": nxt_label,
        "tier_summary": tier_summary,
        "cur": _project(cur_key),
        "nxt": _project(nxt_key),
    }


def build_stage_improvement_plan(
    main_role: str,
    bm: dict,
    cs10: float,
    gd15: int,
    early_deaths: float,
    solo_deaths: float,
    mid_deaths: float | None,
    late25_deaths: float | None,
    late_deaths: float,
    role_assists: float,
    turret_dmg: int,
    dmg_gold_ratio: float,
    role_vision: float,
    role_kp: float,
    avg_pinks: float,
    late25_games: int = 0,
) -> list[dict]:
    """
    Genera 3 tarjetas accionables de mejora por etapa (Early 0–14m, Mid 14–25m, Late 25m+)
    100% calibradas al rol principal (Top, Jungla, Mid, ADC, Support) y al rango actual/siguiente.
    """
    cur = bm.get("cur") or {}
    nxt = bm.get("nxt") or {}
    nxt_lbl = bm.get("nxt_label") or "Meta"
    role = main_role or "ADC"
    is_sup = role == "Support"
    is_jg = role == "Jungla"

    def _status(gap: float) -> tuple[str, str]:
        if gap >= 0.16:
            return "priority", "🔴 Prioridad"
        if gap >= 0.04:
            return "improve", "🟡 Mejorable"
        return "solid", "🟢 Sólido"

    # ── 1) EARLY GAME (0–14 min) ────────────────────────────────────────────────
    is_top = main_role == "Top"
    is_mid = main_role == "Mid"
    is_adc = main_role == "ADC"

    ed_target = float(nxt.get("early_deaths", 1.9))
    ed_cur = float(cur.get("early_deaths", ed_target + 0.3))
    ed_gap = max(0.0, (early_deaths - ed_target) / max(1.0, ed_target))
    sd_target = float(nxt.get("solo_deaths", 0.9))
    sd_gap = max(0.0, (solo_deaths - sd_target) / max(0.8, sd_target))
    gd_target = float(nxt.get("gd15", 150))
    gd_cur = float(cur.get("gd15", 0))
    gd_gap = max(0.0, (gd_target - gd15) / 650.0)

    if is_sup:
        early_death_actions = [
            "No fuerces engages sin visión del jungla rival ni oleada favorable; rota solo con tu ADC seguro.",
            "Guarda tu habilidad de peel/CC para responder al engage enemigo y aprovecha Pinks (40g) en el río.",
        ]
    elif is_jg:
        early_death_actions = [
            "No contestes Cangrejo ni invasiones sin prioridad de tus carriles cercanos.",
            "Completa tu secuencia limpia de campamentos y apoya tu lado fuerte (strongside) antes de forzar ganks.",
        ]
    elif is_top:
        early_death_actions = [
            "Tras morir, evita la 'jugada de venganza' 1v1 en desventaja de nivel o ítems; usa TP solo para no regalar oleadas ni niveles.",
            "Gestiona la oleada (slow push de 3ª oleada para back limpio o freeze con ventaja) y trackea al jungla en min 3:15.",
        ]
    elif is_mid:
        early_death_actions = [
            "Empuja la oleada antes de rotar para no perder 2 oleadas y respeta el gank de min 3:15 jugando hacia tu lado con visión.",
            "Aprovecha el Recall potenciado de 4 s de Misión Mid para sincronizar backs limpios sin regalar vida ni placas.",
        ]
    else:
        early_death_actions = [
            "Pelea la prioridad de nivel 2 (3 primeros melees de la 2ª oleada) y respeta picos de nivel 3 y 6 sin sobreextenderte.",
            "Estampa la oleada antes de volver a base para no regalar placas ni quedar expuesto con poca vida.",
        ]

    early_death_cand = {
        "theme": "deaths",
        "gap": ed_gap,
        "below_cur": early_deaths > ed_cur,
        "title": (
            "Reducir muertes en línea"
            if is_sup
            else ("Evitar muertes en escaramuzas tempranas" if is_jg else "Reducir muertes en fase de líneas")
        ),
        "metric": f"{early_deaths} muertes 0–14m · Meta {nxt_lbl}: ≤ {ed_target}",
        "actions": early_death_actions,
    }

    early_other_cands: list[dict] = []
    if is_sup:
        as_target = float(nxt.get("assists", 12.5))
        as_cur = float(cur.get("assists", max(8.0, as_target - 1.5)))
        as_gap = max(0.0, (as_target - role_assists) / max(8.0, as_target))
        if as_gap >= 0.06:
            early_other_cands.append({
                "theme": "other",
                "gap": as_gap,
                "below_cur": role_assists < as_cur,
                "title": "Más agresividad y presencia temprana",
                "metric": f"{role_assists} asist./p · Meta {nxt_lbl}: ≥ {as_target}",
                "actions": [
                    "Pelea el nivel 2 en bot (3 primeros melees de la 2ª oleada) para castigar.",
                    "Acompaña los timings de cangrejo y roams cortos a Mid tras backear.",
                ],
            })
        pink_target = 3.5
        pink_cur = 2.5
        if avg_pinks >= 0 and avg_pinks < pink_target:
            pink_gap = max(0.0, (pink_target - avg_pinks) / pink_target)
            if pink_gap >= 0.08:
                early_other_cands.append({
                    "theme": "other",
                    "gap": pink_gap,
                    "below_cur": avg_pinks < pink_cur,
                    "title": "Aumentar control de visión temprana (Pinks 40g)",
                    "metric": f"{avg_pinks} Pinks/p · Meta {nxt_lbl}: ≥ {pink_target}",
                    "actions": [
                        "Aprovecha Pinks a 40g y puntos de visión potenciados (Faelights) desde tu primer back para dominar el río.",
                        "Rota solo con tu ADC seguro y la oleada estampada para limpiar visión antes de Dragón o Larvas.",
                    ],
                })
        early_solid = {
            "theme": "solid",
            "gap": max(ed_gap, gd_gap) * 0.5,
            "below_cur": False,
            "title": "Early Game sólido en Soporte",
            "metric": f"{early_deaths} muertes 0–14m · {role_assists} asist./p",
            "actions": [
                "Mantén el control de arbustos y castiga cada último golpe del ADC rival.",
                "Convierte tu ventaja de línea en visión profunda antes del min 10.",
            ],
        }
    else:
        cs_target = float(nxt.get("cs10", 61 if is_jg else 66))
        cs_cur = float(cur.get("cs10", cs_target - 5))
        cs_gap = max(0.0, (cs_target - cs10) / max(40.0, cs_target))
        if cs_gap >= 0.05:
            if is_jg:
                cs_actions = [
                    "Secuencia tus campamentos en línea recta para evolucionar rápido tu mascota (Misión Jungla).",
                    "Castiga cross-map robando campamentos si el jungla rival aparece lejos, sin esperar >8 s en arbustos.",
                ]
            elif is_top:
                cs_actions = [
                    "Aplica slow push en la 3ª oleada para conseguir un back limpio y congela (freeze) cuando tengas ventaja.",
                    "Usa Teletransporte sin regalar oleadas ni niveles en tu carril para progresar más rápido hacia Nivel 20.",
                ]
            elif is_mid:
                cs_actions = [
                    "Empuja siempre la oleada antes de rotar para no perder 2 oleadas y usa el Recall de 4 s para tempo de backs.",
                    "Asegura súbditos de cañón y evita intercambios que te obliguen a volver a base con la oleada en contra.",
                ]
            else:
                cs_actions = [
                    "Busca prioridad de nivel 2 y estampa la oleada antes de volver a base para no regalar placas ni súbditos.",
                    "Evita perder oleadas por trades innecesarios; asegura cada cañón para acelerar tu 1º núcleo.",
                ]
            early_other_cands.append({
                "theme": "other",
                "gap": cs_gap,
                "below_cur": cs10 < cs_cur,
                "title": "Optimizar ruta y farm en Jungla" if is_jg else "Mejorar farm y gestión de oleadas",
                "metric": f"{cs10} CS@10 · Meta {nxt_lbl}: {int(cs_target)}",
                "actions": cs_actions,
            })
        if gd_gap >= 0.08:
            if is_jg:
                if gd15 < -150 and early_deaths > 1.8:
                    gd_title = "Acelerar tempo y limpieza de campamentos"
                    gd_actions = [
                        "Completa tu ruta de campamentos con buen ritmo antes de forzar invasiones o ganks 50/50.",
                        "Prioriza ganks sobre carriles con ventaja o CC aliado y disputa el Cangrejo del Río con prioridad de tus líneas.",
                    ]
                else:
                    gd_title = "Más impacto en rutas y objetivos tempranos"
                    gd_actions = [
                        "Encadena limpieza de campamentos con ganks de alto porcentaje y presión sobre el primer objetivo.",
                        "Rastrea la ruta del jungla rival para responder con countergank o robar el lado opuesto.",
                    ]
            elif gd15 < -150 and early_deaths > 1.8:
                gd_title = "Frenar pérdida de oro en línea"
                gd_actions = [
                    "Evita intercambios 50/50 sin ventaja de oleada o jungla; prioriza asegurar oleadas sin morir antes del min 14.",
                    "Vuelve a base tras estampar oleada en torre en vez de quedarte con poca vida regalando kills y súbditos.",
                ]
            else:
                gd_title = "Más iniciativa en intercambios"
                gd_actions = [
                    "Castiga al rival cada vez que gaste su habilidad clave en la oleada.",
                    "Convierte cada back enemigo en placas de torre o ventaja de oleada.",
                ]
            early_other_cands.append({
                "theme": "other",
                "gap": gd_gap,
                "below_cur": gd15 < gd_cur,
                "title": gd_title,
                "metric": f"GD@15 {'+' if gd15 >= 0 else ''}{gd15}g · Meta {nxt_lbl}: {'+' if gd_target >= 0 else ''}{int(gd_target)}g",
                "actions": gd_actions,
            })
        early_solid = {
            "theme": "solid",
            "gap": max(ed_gap, cs_gap, gd_gap) * 0.5,
            "below_cur": False,
            "title": "Early Game sólido",
            "metric": f"{cs10} CS@10 · {early_deaths} muertes 0–14m · GD@15 {'+' if gd15 >= 0 else ''}{gd15}g",
            "actions": (
                [
                    "Sigue limpiando con buen tempo y trasladando tu ventaja al primer objetivo.",
                    "Busca castigar errores de posicionamiento del rival sin arriesgar tu ventaja.",
                ]
                if is_jg
                else [
                    "Sigue asegurando el nivel 2 y trasladando tu ventaja al primer objetivo.",
                    "Busca castigar errores de posicionamiento del rival sin arriesgar tu ventaja.",
                ]
            ),
        }

    # ── 2) MID GAME (14–25 min) ─────────────────────────────────────────────────
    vis_target = float(nxt.get("vision", 52 if is_sup else (30 if is_jg else 23)))
    vis_cur = float(cur.get("vision", vis_target - (8 if is_sup else 4)))
    vis_gap = max(0.0, (vis_target - role_vision) / max(15.0, vis_target))
    kp_target = float(nxt.get("kp", 61))
    kp_cur = float(cur.get("kp", kp_target - 5))
    kp_gap = max(0.0, (kp_target - role_kp) / max(45.0, kp_target))
    tur_target = float(nxt.get("turret_dmg", 1400 if is_sup else (2550 if is_jg else 3400)))
    tur_cur = float(cur.get("turret_dmg", tur_target * 0.85))
    tur_gap = 0.0 if is_sup else max(0.0, (tur_target - turret_dmg) / max(1800.0, tur_target))
    mid_d_target = round(float(nxt.get("late_deaths", 3.0)) * 0.55, 1)
    mid_d_cur = round(float(cur.get("late_deaths", 3.5)) * 0.55, 1)
    mid_d_gap = max(0.0, (mid_deaths - mid_d_target) / max(1.0, mid_d_target)) if mid_deaths is not None else 0.0

    mid_death_cand = (
        {
            "theme": "deaths",
            "gap": mid_d_gap,
            "below_cur": mid_deaths > mid_d_cur,
            "title": "Controlar muertes en Mid Game",
            "metric": f"{mid_deaths} muertes 14–25m · Meta {nxt_lbl}: ≤ {mid_d_target}",
            "actions": [
                "No avances más allá del río sin visión de los asesinos o iniciadores rivales.",
                "Juega cerca de tu equipo alrededor de oleadas centrales y objetivos.",
            ],
        }
        if mid_deaths is not None
        else None
    )

    mid_other_cands: list[dict] = []
    if vis_gap >= 0.06:
        pink_hint = f" · {avg_pinks} Pinks/p" if avg_pinks >= 0 else ""
        mid_other_cands.append({
            "theme": "other",
            "gap": vis_gap,
            "below_cur": role_vision < vis_cur,
            "title": "Wardear más en Mid Game",
            "metric": f"{role_vision} vis/p{pink_hint} · Meta {nxt_lbl}: {int(vis_target)}+",
            "actions": [
                "Coloca visión y 1 Pink 45 s antes de Dragón o Heraldo/Barón.",
                "Limpia visión enemiga en río junto a tu jungla o soporte antes de rotar.",
            ],
        })
    if kp_gap >= 0.06:
        if is_sup:
            kp_actions = [
                "Prepara visión con Pinks (40g) y Faelights junto a tu jungla o carry 30–45 s antes de Dragón, Heraldo o Barón.",
                "Rota solo con tu ADC seguro y la oleada estampada; jamás entres solo a jungla oscura.",
            ]
        elif is_jg:
            kp_actions = [
                "Juega alrededor de tu lado fuerte (strongside) y asegura prioridad de líneas antes de empezar Cangrejo, Larvas o Dragón.",
                "Si el jungla rival aparece lejos, castiga cross-map tomando el objetivo o campamentos del lado opuesto.",
            ]
        elif is_mid:
            kp_actions = [
                "Empuja la oleada antes de rotar (sin perder 2 oleadas) y aprovecha el Recall de 4 s de Misión Mid para llegar primero.",
                "Pasa a línea lateral cuando tu ADC rote a Mid tras min 14, manteniendo presión y ángulo hacia objetivos.",
            ]
        elif is_top:
            kp_actions = [
                "Empuja la línea lateral opuesta al objetivo aprovechando el tope Nivel 20 y guarda TP para unirte a la pelea decisiva.",
                "Evita la 'jugada de venganza' en línea lateral; presiona solo con visión de los rivales y sin regalar niveles.",
            ]
        else:
            kp_actions = [
                "Rota a Mid tras el min 14 junto a tu Soporte para limpiar rápido y llegar primero a Dragón, Heraldo y Barón.",
                "Estampa la oleada antes de rotar o volver a base para no regalar placas mientras tu equipo se agrupa.",
            ]
        mid_other_cands.append({
            "theme": "other",
            "gap": kp_gap,
            "below_cur": role_kp < kp_cur,
            "title": "Mejorar presencia y visión en objetivos (KP%)" if is_sup else "Mejorar rotaciones y macrojuego (KP%)",
            "metric": f"{role_kp}% KP · Meta {nxt_lbl}: ≥ {int(kp_target)}%",
            "actions": kp_actions,
        })
    if not is_sup and avg_pinks < 0.5:
        mid_other_cands.append({
            "theme": "other",
            "gap": 0.14,
            "below_cur": True,
            "title": "Invertir en visión defensiva (Pinks)",
            "metric": f"{avg_pinks} Pinks/p · Meta {nxt_lbl}: ≥ 1.5",
            "actions": [
                "Compra al menos 1 Pink defensivo en cada partida para cubrir tu flanco en línea o río.",
                "Coloca tu Centinela de Control 45 s antes de cada Dragón o Barón para evitar emboscadas.",
            ],
        })
    if not is_sup and tur_gap >= 0.08:
        mid_other_cands.append({
            "theme": "other",
            "gap": tur_gap,
            "below_cur": turret_dmg < tur_cur,
            "title": "Convertir peleas en torres",
            "metric": f"{turret_dmg:,} daño a torres · Meta {nxt_lbl}: {int(tur_target):,}",
            "actions": [
                "Tras ganar una escaramuza en Mid Game, golpea la torre más cercana antes de backear.",
                "Usa la presión de oleada en Mid para abrir torre tier 1 y ganar mapa.",
            ],
        })

    mid_solid = {
        "theme": "solid",
        "gap": max(vis_gap, kp_gap, tur_gap) * 0.5,
        "below_cur": False,
        "title": "Mid Game sólido",
        "metric": f"{role_kp}% KP · {role_vision} vis/p" + (f" · {turret_dmg:,} torres" if not is_sup else ""),
        "actions": [
            "Sigue conectando empuje de oleadas con visión previa en objetivos.",
            "Acelera el ritmo cerrando torres exteriores mientras tengas ventaja.",
        ],
    }

    # ── 3) LATE GAME (25m+) ─────────────────────────────────────────────────────
    use_late25 = late25_deaths is not None and late25_games >= 2
    if use_late25:
        ld_val = float(late25_deaths)
        ld_target = round(float(nxt.get("late_deaths", 3.0)) * 0.45, 1)
        ld_cur = round(float(cur.get("late_deaths", 3.5)) * 0.45, 1)
        ld_label = f"{ld_val} muertes 25m+ · Meta {nxt_lbl}: ≤ {ld_target}"
        late_note = f"Basado en {late25_games} partidas de 25m+"
    else:
        ld_val = float(late_deaths)
        ld_target = float(nxt.get("late_deaths", 3.0))
        ld_cur = float(cur.get("late_deaths", 3.5))
        ld_label = f"{ld_val} muertes 14m+ · Meta {nxt_lbl}: ≤ {ld_target}"
        late_note = "Basado en fase media/tardía (14m+)"

    ld_gap = max(0.0, (ld_val - ld_target) / max(1.0, ld_target))
    dg_target = float(nxt.get("dmg_gold_ratio", 1.02))
    dg_cur = float(cur.get("dmg_gold_ratio", max(0.85, dg_target - 0.10)))
    dg_gap = 0.0 if is_sup else max(0.0, (dg_target - dmg_gold_ratio) / max(0.8, dg_target))

    late_death_cand = {
        "theme": "deaths",
        "gap": ld_gap,
        "below_cur": ld_val > ld_cur,
        "title": "Supervivencia en peleas tardías",
        "metric": ld_label,
        "actions": (
            [
                "Jamás entres solo a jungla oscura tras el min 25; coloca Pinks (40g) y Faelights siempre acompañado.",
                "Guarda tus habilidades defensivas/peel para proteger al carry en la pelea decisiva.",
            ]
            if is_sup
            else (
                [
                    "Haz splitpush en el lado opuesto al objetivo aprovechando el límite Nivel 20 y guarda TP para la pelea.",
                    "No te dejes atrapar sin visión antes de Barón o Dragón Anciano; respeta el respawn enemigo.",
                ]
                if is_top
                else [
                    "Espera a ver los CC/ultimates clave enemigos antes de comprometerte en la pelea.",
                    "Evita ser atrapado en línea lateral antes de Barón o Dragón Anciano.",
                ]
            )
        ),
    }

    late_other_cands: list[dict] = []
    if not is_sup and dg_gap >= 0.06:
        late_other_cands.append({
            "theme": "other",
            "gap": dg_gap,
            "below_cur": dmg_gold_ratio < dg_cur,
            "title": "Mayor impacto de daño en Late Game",
            "metric": f"{dmg_gold_ratio}x Daño/Oro · Meta {nxt_lbl}: ≥ {dg_target}x",
            "actions": [
                "Mantén DPS constante sobre el objetivo seguro más cercano sin exponerte al burst.",
                "Completa penetración o defensa a tiempo para seguir pegando en teamfights largas.",
            ],
        })
    if vis_gap >= 0.08:
        if is_sup or is_jg:
            vis_late_title = "Visión profunda antes de objetivos tardíos"
            vis_late_actions = [
                "Asegura visión en los accesos a Barón y Dragón Anciano 1 minuto antes de que salgan.",
                "Limpia centinelas enemigos en grupo sin facecheckear arbustos oscuros.",
            ]
        elif main_role == "Top":
            vis_late_title = "Visión de flanco en línea lateral"
            vis_late_actions = [
                "Coloca visión en las entradas de jungla antes de empujar línea lateral o hacer splitpush.",
                "Guarda un ángulo seguro de Teletransporte o flanco hacia Barón y Dragón.",
            ]
        else:
            vis_late_title = "Visión segura con Talismán Azul"
            vis_late_actions = [
                "Usa Alteración Visión Lejana (Talismán Azul) en enfriamiento para revelar arbustos y fosos sin hacer facecheck.",
                "Compra 1 Pink defensivo de flanco para cubrir tu espalda; nunca te adelantes solo a wardear.",
            ]
        late_other_cands.append({
            "theme": "other",
            "gap": vis_gap,
            "below_cur": role_vision < vis_cur,
            "title": vis_late_title,
            "metric": f"{role_vision} vis/p · Meta {nxt_lbl}: {int(vis_target)}+",
            "actions": vis_late_actions,
        })
    if is_sup and kp_gap >= 0.06:
        late_other_cands.append({
            "theme": "other",
            "gap": kp_gap,
            "below_cur": role_kp < kp_cur,
            "title": "Presencia decisiva en peleas tardías (KP%)",
            "metric": f"{role_kp}% KP · Meta {nxt_lbl}: ≥ {int(kp_target)}%",
            "actions": [
                "Mantente pegado a tu win-condition principal para habilitar o proteger en cada pelea.",
                "Sincroniza tus recalls con tu equipo para llegar primero al setup de objetivos.",
            ],
        })

    late_solid = {
        "theme": "solid",
        "gap": max(ld_gap, dg_gap) * 0.5,
        "below_cur": False,
        "title": "Cierre de partidas sólido",
        "metric": ld_label if is_sup else f"{dmg_gold_ratio}x Daño/Oro · {ld_label.split('·')[0].strip()}",
        "actions": [
            "Mantén disciplina de posicionamiento alrededor de Barón y Alma de Dragón.",
            "Acompaña el cierre de inhibidores sin regalar bounties innecesarios.",
        ],
    }

    # ── Selección inteligente y diversificada entre las 3 etapas ────────────────
    # 1) Identificar la etapa donde la brecha de muertes es más crítica
    death_gaps = {
        "early": early_death_cand["gap"] if early_death_cand["gap"] >= (0.05 if is_sup else 0.08) else 0.0,
        "mid": (mid_death_cand["gap"] if (mid_death_cand and mid_death_cand["gap"] >= 0.08) else 0.0),
        "late": late_death_cand["gap"] if late_death_cand["gap"] >= 0.08 else 0.0,
    }
    primary_death_stage = max(death_gaps, key=lambda k: death_gaps[k])
    if death_gaps[primary_death_stage] <= 0.0:
        primary_death_stage = ""

    def _pick_stage_card(
        stage_key: str,
        death_cand: dict | None,
        other_cands: list[dict],
        solid_cand: dict,
        death_min_gap: float,
    ) -> dict:
        all_active: list[dict] = []
        if death_cand and death_cand["gap"] >= death_min_gap:
            all_active.append(death_cand)
        all_active.extend(other_cands)
        if not all_active:
            return solid_cand

        best = max(all_active, key=lambda c: c["gap"])
        # Si esta NO es la etapa de muertes más crítica y ganaría "deaths",
        # diversificar hacia una brecha real (< rango actual) de otra métrica del rol si existe.
        if best["theme"] == "deaths" and primary_death_stage and stage_key != primary_death_stage:
            real_others = [c for c in other_cands if c.get("below_cur") and c["gap"] >= 0.06]
            if real_others:
                return max(real_others, key=lambda c: c["gap"])
        return best

    e_pick = _pick_stage_card("early", early_death_cand, early_other_cands, early_solid, 0.05 if is_sup else 0.08)
    m_pick = _pick_stage_card("mid", mid_death_cand, mid_other_cands, mid_solid, 0.08)
    l_pick = _pick_stage_card("late", late_death_cand, late_other_cands, late_solid, 0.08)

    e_st, e_badge = ("solid", "🟢 Sólido") if e_pick["theme"] == "solid" else _status(e_pick["gap"])
    m_st, m_badge = ("solid", "🟢 Sólido") if m_pick["theme"] == "solid" else _status(m_pick["gap"])
    l_st, l_badge = ("solid", "🟢 Sólido") if l_pick["theme"] == "solid" else _status(l_pick["gap"])

    cards = [
        {
            "key": "early",
            "stage": "Early Game (0–14 min)",
            "status": e_st,
            "badge": e_badge,
            "title": e_pick["title"],
            "metric_line": e_pick["metric"],
            "note": None,
            "actions": e_pick["actions"],
            "_gap": e_pick["gap"],
            "is_top_focus": False,
        },
        {
            "key": "mid",
            "stage": "Mid Game (14–25 min)",
            "status": m_st,
            "badge": m_badge,
            "title": m_pick["title"],
            "metric_line": m_pick["metric"],
            "note": None,
            "actions": m_pick["actions"],
            "_gap": m_pick["gap"],
            "is_top_focus": False,
        },
        {
            "key": "late",
            "stage": "Late Game (25m+)",
            "status": l_st,
            "badge": l_badge,
            "title": l_pick["title"],
            "metric_line": l_pick["metric"],
            "note": late_note,
            "actions": l_pick["actions"],
            "_gap": l_pick["gap"],
            "is_top_focus": False,
        },
    ]

    # Resaltar sutilmente la tarjeta con mayor prioridad/brecha (priorizando 🔴 Prioridad)
    priority_cards = [c for c in cards if c["status"] == "priority"]
    if priority_cards:
        worst = max(priority_cards, key=lambda c: c["_gap"])
        worst["is_top_focus"] = True
    else:
        worst = max(cards, key=lambda c: c["_gap"])
        if worst["status"] == "improve":
            worst["is_top_focus"] = True
    for c in cards:
        c.pop("_gap", None)
    return cards


def classify_sr_zone(x: float, y: float, team_id: int = 100) -> str:
    """
    Clasifica una coordenada (x, y) de la Grieta del Invocador (14870 x 14980, origen abajo-izquierda)
    en su zona táctica real. team_id=100 (Azul, abajo-izq), team_id=200 (Rojo, arriba-der).
    """
    is_blue = int(team_id or 100) == 100
    if x < 3500 and y < 3500:
        return "Base Aliada" if is_blue else "Base Rival"
    if x > 11350 and y > 11450:
        return "Base Rival" if is_blue else "Base Aliada"
    if (x < 2700 and y >= 3500) or (y > 12200 and x <= 11350):
        return "Línea Top"
    if (y < 2700 and x >= 3500) or (x > 12150 and y <= 11450):
        return "Línea Bot"
    if abs((x + y) - 14900) <= 1950 and x < 6800 and y > 7400:
        return "Río Superior"
    if abs((x + y) - 14900) <= 1950 and x > 7400 and y < 6800:
        return "Río Inferior"
    if abs(x - y) <= 1550:
        return "Línea Mid"
    if (x + y) < 14900:
        return "Jungla Aliada" if is_blue else "Jungla Rival"
    return "Jungla Rival" if is_blue else "Jungla Aliada"


def _fmt_mmss(sec: int) -> str:
    sec = max(0, int(sec or 0))
    return f"{sec // 60}:{sec % 60:02d}"


def build_death_heatmap_summary(tl_items: list[dict], main_role: str, dd_ver: str) -> dict | None:
    """Construye el resumen acumulado de ubicaciones de muertes (solo Grieta del Invocador)."""
    deaths: list[dict] = []
    games_with_map = 0
    for it in tl_items or []:
        ev_d = it.get("deaths")
        if isinstance(ev_d, list):
            games_with_map += 1
            deaths.extend(ev_d)
    if games_with_map == 0:
        return None

    counts = {"all": len(deaths), "early": 0, "mid": 0, "late": 0}
    zone_counts: dict[str, int] = {}
    zone_phase_counts: dict[tuple[str, str], int] = {}
    for ev in deaths:
        ph = ev.get("phase") or "mid"
        if ph in counts:
            counts[ph] += 1
        zn = ev.get("zone") or "Línea Mid"
        zone_counts[zn] = zone_counts.get(zn, 0) + 1
        zone_phase_counts[(zn, ph)] = zone_phase_counts.get((zn, ph), 0) + 1

    phase_labels = {"early": "Early Game (0–14m)", "mid": "Mid Game (14–25m)", "late": "Late Game (25m+)"}
    top_zones = []
    hot_zone = None
    if deaths:
        sorted_z = sorted(zone_counts.items(), key=lambda x: (-x[1], x[0]))
        for zn, cnt in sorted_z[:3]:
            top_zones.append({"zone": zn, "count": cnt, "pct": int(round((cnt / len(deaths)) * 100.0))})
        top_zn, top_cnt = sorted_z[0]
        top_pct = int(round((top_cnt / len(deaths)) * 100.0))
        best_ph = max(
            ("early", "mid", "late"),
            key=lambda p: zone_phase_counts.get((top_zn, p), 0),
        )
        hot_zone = {
            "zone": top_zn,
            "count": top_cnt,
            "pct": top_pct,
            "phase": best_ph,
            "phase_label": phase_labels[best_ph],
            "insight": f"Tu zona de mayor riesgo ({top_pct}% de muertes): {top_zn} en {phase_labels[best_ph]}.",
        }

    return {
        "map_url": f"https://ddragon.leagueoflegends.com/cdn/{dd_ver}/img/map/map11.png",
        "role": main_role,
        "games": games_with_map,
        "deaths": deaths,
        "counts": counts,
        "top_zones": top_zones,
        "hot_zone": hot_zone,
    }


def get_primary_role_metrics(saved_prof: dict | None) -> dict:
    """
    Fuente única de verdad por rol principal (TOP, JUNGLA, MID, ADC, SOPORTE).
    Si el primary_role tiene >= 3 partidas en la cola analizada, devuelve las métricas
    estrictamente aisladas a ese rol (cero fuga de autofills). Si tiene < 3p, cae con
    transparencia a 'Muestra mixta (pocas partidas por rol)'.
    """
    if not isinstance(saved_prof, dict):
        return {"filtered": False, "role": "ADC", "role_es": "ADC", "games": 0, "total_games": 0, "basis_label": "Sin datos"}

    role_norm_map = {
        "top": "Top", "jungla": "Jungla", "jungle": "Jungla", "jg": "Jungla",
        "mid": "Mid", "middle": "Mid", "adc": "ADC", "bottom": "ADC", "bot": "ADC",
        "support": "Support", "sup": "Support", "soporte": "Support", "utility": "Support",
    }
    role_es_map = {"Top": "TOP", "Jungla": "JUNGLA", "Mid": "MID", "ADC": "ADC", "Support": "SOPORTE"}
    main_role = role_norm_map.get(str(saved_prof.get("main_role") or "ADC").strip().lower(), "ADC")
    role_es = role_es_map.get(main_role, main_role.upper())
    total_games = int(saved_prof.get("games_analyzed", 0) or 0)

    rgm = saved_prof.get("role_gpi_metrics") if isinstance(saved_prof.get("role_gpi_metrics"), dict) else None
    mm = saved_prof.get("micro_macro") if isinstance(saved_prof.get("micro_macro"), dict) else {}

    if rgm and int(rgm.get("games", 0) or 0) >= 3 and role_norm_map.get(str(rgm.get("role") or main_role).lower(), main_role) == main_role:
        g = int(rgm["games"])
        avg_d = float(rgm.get("avg_deaths", 0) or 0)
        avg_a = float(rgm.get("avg_assists", 0) or 0)
        kda = float(rgm.get("kda", 0) or 0)
        avg_k = float(rgm.get("avg_kills", 0) or 0)
        if avg_k <= 0 and kda > 0:
            avg_k = max(0.0, kda * max(1.0, avg_d) - avg_a)
        if kda <= 0:
            kda = (avg_k + avg_a) / max(1.0, avg_d)
        return {
            "filtered": True,
            "role": main_role,
            "role_es": role_es,
            "games": g,
            "total_games": total_games,
            "basis_label": f"Solo partidas de {role_es} ({g}p)",
            "avg_kills": round(avg_k, 1),
            "avg_deaths": round(avg_d, 1),
            "avg_assists": round(avg_a, 1),
            "kda": round(kda, 2),
            "avg_cs_min": round(float(rgm.get("avg_cs_min", 0) or 0), 1),
            "avg_vision_score": round(float(rgm.get("avg_vision", 0) or 0), 1),
            "vspm": round(float(rgm.get("vspm", 0) or 0), 2),
            "avg_pinks": round(float(rgm.get("avg_pinks", 0) or 0), 1),
            "avg_kp": round(float(rgm.get("avg_kp", 0) or 0), 1),
            "avg_dmg_share": round(float(rgm.get("avg_dmg_share", 0) or 0), 1),
            "avg_gold_share": round(float(rgm.get("avg_gold_share", 0) or 0), 1),
            "avg_dpm": int(round(float(rgm.get("avg_dpm", saved_prof.get("avg_dpm", 0)) or 0))),
            "avg_gpm": int(round(float(rgm.get("avg_gpm", saved_prof.get("avg_gpm", 0)) or 0))),
            "recent_wr": round(float(rgm.get("wr_pct", saved_prof.get("recent_wr", 50.0)) or 50.0), 1),
            "avg_dur_min": max(15.0, float(rgm.get("avg_dur_min", 30.0) or 30.0)),
        }

    # Reconstrucción fiel por rol desde champions[] (para perfiles cacheados previos / LCU)
    champs = saved_prof.get("champions") or []
    role_champs = [
        c for c in champs
        if role_norm_map.get(str(c.get("role") or "").strip().lower(), "") == main_role
        and int(c.get("games", 0) or 0) > 0
    ]
    rc_games = sum(int(c.get("games", 0) or 0) for c in role_champs)
    if rc_games >= 3:
        w_wins = sum(int(c.get("wins", 0) or 0) for c in role_champs)
        kda_v = round(sum(float(c.get("kda", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 2)
        d_v = round(sum(float(c.get("avg_deaths", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
        cs_v = round(sum(float(c.get("avg_cs", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
        vis_v = round(sum(float(c.get("avg_vision", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
        pk_v = round(sum(float(c.get("avg_pinks", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
        kp_v = round(sum(float(c.get("avg_kp", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
        dmg_v = round(sum(float(c.get("avg_dmg_share", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
        dpm_v = int(round(sum(float(c.get("avg_dpm", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games))
        gpm_v = int(round(sum(float(c.get("avg_gpm", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games))
        wr_v = round((w_wins / rc_games) * 100.0, 1)
        if mm.get("role_vision") is not None and float(mm.get("role_vision") or 0) > 0:
            vis_v = float(mm["role_vision"])
        if mm.get("role_kp") is not None and float(mm.get("role_kp") or 0) > 0:
            kp_v = float(mm["role_kp"])
        a_v = float(mm.get("role_assists", 0) or 0)
        if a_v <= 0:
            a_v = round(float(saved_prof.get("avg_assists", 0) or 0), 1)
        k_v = round(max(0.0, kda_v * max(1.0, d_v) - a_v), 1)
        gold_sh = float(saved_prof.get("avg_gold_share", 0) or 0)
        if mm.get("dmg_gold_ratio") and float(mm["dmg_gold_ratio"]) > 0 and dmg_v > 0:
            gold_sh = round(dmg_v / float(mm["dmg_gold_ratio"]), 1)
        return {
            "filtered": True,
            "role": main_role,
            "role_es": role_es,
            "games": rc_games,
            "total_games": total_games,
            "basis_label": f"Solo partidas de {role_es} ({rc_games}p)",
            "avg_kills": k_v,
            "avg_deaths": d_v,
            "avg_assists": round(a_v, 1),
            "kda": kda_v,
            "avg_cs_min": cs_v,
            "avg_vision_score": round(vis_v, 1),
            "vspm": round(vis_v / 30.0, 2),
            "avg_pinks": pk_v,
            "avg_kp": round(kp_v, 1),
            "avg_dmg_share": dmg_v,
            "avg_gold_share": gold_sh,
            "avg_dpm": dpm_v,
            "avg_gpm": gpm_v,
            "recent_wr": wr_v,
            "avg_dur_min": 30.0,
        }

    ak = float(saved_prof.get("avg_kills", 0) or 0)
    ad = float(saved_prof.get("avg_deaths", 0) or 0)
    aa = float(saved_prof.get("avg_assists", 0) or 0)
    vis_v = float(saved_prof.get("avg_vision_score", 0) or 0)
    return {
        "filtered": False,
        "role": main_role,
        "role_es": role_es,
        "games": total_games,
        "total_games": total_games,
        "basis_label": "Muestra mixta (pocas partidas por rol)",
        "avg_kills": round(ak, 1),
        "avg_deaths": round(ad, 1),
        "avg_assists": round(aa, 1),
        "kda": round((ak + aa) / max(1.0, ad), 2),
        "avg_cs_min": round(float(saved_prof.get("avg_cs_min", 0) or 0), 1),
        "avg_vision_score": round(vis_v, 1),
        "vspm": round(vis_v / 30.0, 2),
        "avg_pinks": round(float(saved_prof.get("avg_pinks", 0) or 0), 1),
        "avg_kp": round(float(saved_prof.get("avg_kp", 0) or 0), 1),
        "avg_dmg_share": round(float(saved_prof.get("avg_dmg_share", 0) or 0), 1),
        "avg_gold_share": round(float(saved_prof.get("avg_gold_share", 0) or 0), 1),
        "avg_dpm": int(round(float(saved_prof.get("avg_dpm", 0) or 0))),
        "avg_gpm": int(round(float(saved_prof.get("avg_gpm", 0) or 0))),
        "avg_dur_min": 30.0,
        "recent_wr": round(float(saved_prof.get("recent_wr", 50.0) or 50.0), 1),
    }


def _gpi_piecewise_score(
    val: float,
    cur_avg: float,
    nxt_target: float,
    elite_cap: float,
    lower_is_better: bool = False,
) -> int:
    """
    Escala calibrada y suave 10–100:
      - cur_avg    = 50/100 (promedio de tu liga actual en tu rol)
      - nxt_target = 73/100 (meta de la siguiente liga)
      - elite_cap  = 100/100 (2+ ligas por encima / élite en ese rol)
      - Debajo de cur_avg cae de forma progresiva (2.6x el paso hasta 10/100)
        para no castigar de golpe pequeñas variaciones.
    """
    if lower_is_better:
        if val <= elite_cap:
            return 100
        if val <= nxt_target:
            span = max(0.05, nxt_target - elite_cap)
            return int(round(73.0 + 27.0 * (nxt_target - val) / span))
        if val <= cur_avg:
            span = max(0.05, cur_avg - nxt_target)
            return int(round(50.0 + 23.0 * (cur_avg - val) / span))
        span = max(0.15, (cur_avg - nxt_target) * 2.6)
        raw = 50.0 - 40.0 * (val - cur_avg) / span
        return int(max(10, min(100, round(raw))))

    if val >= elite_cap:
        return 100
    if val >= nxt_target:
        span = max(0.01, elite_cap - nxt_target)
        return int(round(73.0 + 27.0 * (val - nxt_target) / span))
    if val >= cur_avg:
        span = max(0.01, nxt_target - cur_avg)
        return int(round(50.0 + 23.0 * (val - cur_avg) / span))
    span = max(0.08, (nxt_target - cur_avg) * 2.6)
    raw = 50.0 - 40.0 * (cur_avg - val) / span
    return int(max(10, min(100, round(raw))))


def build_calibrated_gpi(saved_prof: dict | None, dash_queue: str = "solo") -> tuple[list[dict], dict]:
    """
    Calcula las 6 barras del Radar GPI calibradas al rol principal (si tiene >= 3 partidas)
    y a la liga actual del jugador (50 = promedio liga, 75 = meta siguiente liga, 90-100 = élite).
    100% universal para TOP, JUNGLA, MID, ADC y SOPORTE.
    """
    if not isinstance(saved_prof, dict):
        return [], {}

    main_role_raw = str(saved_prof.get("main_role") or "ADC").strip()
    role_norm_map = {
        "top": "Top",
        "jungla": "Jungla",
        "jungle": "Jungla",
        "mid": "Mid",
        "middle": "Mid",
        "adc": "ADC",
        "bottom": "ADC",
        "bot": "ADC",
        "support": "Support",
        "sup": "Support",
        "soporte": "Support",
        "utility": "Support",
    }
    main_role = role_norm_map.get(main_role_raw.lower(), "ADC")
    is_sup = main_role == "Support"
    is_jg = main_role == "Jungla"

    rank_lbl = (
        saved_prof.get("flex_rank_label") or saved_prof.get("rank_label", "Sin clasificar")
        if dash_queue == "flex"
        else saved_prof.get("rank_label", "Sin clasificar")
    )
    bm = _build_rank_benchmarks(str(rank_lbl or ""), main_role)
    cur_label = bm.get("cur_label") or "Oro"
    nxt_label = bm.get("nxt_label") or "Platino"
    detected_tier = cur_label.replace("Ref. ", "").strip()
    tier_idx = _TIER_ORDER.index(detected_tier) if detected_tier in _TIER_ORDER else 3

    # 1) Extraer métricas estrictamente aisladas al rol principal (cuando tiene >= 3 partidas)
    rgm = saved_prof.get("role_gpi_metrics") if isinstance(saved_prof.get("role_gpi_metrics"), dict) else None
    mm = saved_prof.get("micro_macro") if isinstance(saved_prof.get("micro_macro"), dict) else {}
    total_games = int(saved_prof.get("games_analyzed", 0) or 0)

    filtered = False
    used_games = total_games
    avg_dur = 30.0
    kda_val = 0.0
    deaths_val = float(saved_prof.get("avg_deaths", 0) or 0)
    cs_val = float(saved_prof.get("avg_cs_min", 0) or 0)
    vis_val = float(saved_prof.get("avg_vision_score", 0) or 0)
    vspm_val = 0.0
    pinks_val = float(saved_prof.get("avg_pinks", 0) or 0)
    kp_val = float(saved_prof.get("avg_kp", 0) or 0)
    dmg_sh = float(saved_prof.get("avg_dmg_share", 0) or 0)
    gold_sh = float(saved_prof.get("avg_gold_share", 0) or 0)
    gpm_val = float(saved_prof.get("avg_gpm", 0) or 0)
    assists_val = float(saved_prof.get("avg_assists", 0) or 0)
    wr_val = float(saved_prof.get("recent_wr", 50.0) or 50.0)

    if rgm and int(rgm.get("games", 0) or 0) >= 3:
        filtered = True
        used_games = int(rgm.get("games", 0))
        avg_dur = max(15.0, float(rgm.get("avg_dur_min", 30.0) or 30.0))
        kda_val = float(rgm.get("kda", 0) or 0)
        deaths_val = float(rgm.get("avg_deaths", deaths_val) or 0)
        cs_val = float(rgm.get("avg_cs_min", cs_val) or 0)
        vis_val = float(rgm.get("avg_vision", vis_val) or 0)
        vspm_val = float(rgm.get("vspm", 0) or 0) or (vis_val / avg_dur)
        pinks_val = float(rgm.get("avg_pinks", pinks_val) or 0)
        kp_val = float(rgm.get("avg_kp", kp_val) or 0)
        dmg_sh = float(rgm.get("avg_dmg_share", dmg_sh) or 0)
        gold_sh = float(rgm.get("avg_gold_share", gold_sh) or 0)
        gpm_val = float(rgm.get("avg_gpm", gpm_val) or 0)
        assists_val = float(rgm.get("avg_assists", assists_val) or 0)
        wr_val = float(rgm.get("wr_pct", wr_val) or wr_val)
    else:
        # Reconstrucción fiel por rol desde champions[] (para perfiles cacheados previos / LCU)
        champs = saved_prof.get("champions") or []
        role_champs = [
            c for c in champs
            if role_norm_map.get(str(c.get("role") or "").strip().lower(), "") == main_role
            and int(c.get("games", 0) or 0) > 0
        ]
        rc_games = sum(int(c.get("games", 0) or 0) for c in role_champs)
        if rc_games >= 3:
            filtered = True
            used_games = rc_games
            w_wins = sum(int(c.get("wins", 0) or 0) for c in role_champs)
            kda_val = round(sum(float(c.get("kda", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 2)
            deaths_val = round(sum(float(c.get("avg_deaths", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
            cs_val = round(sum(float(c.get("avg_cs", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
            vis_val = round(sum(float(c.get("avg_vision", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
            pinks_val = round(sum(float(c.get("avg_pinks", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
            kp_val = round(sum(float(c.get("avg_kp", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
            dmg_sh = round(sum(float(c.get("avg_dmg_share", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 1)
            gpm_val = round(sum(float(c.get("avg_gpm", 0) or 0) * int(c["games"]) for c in role_champs) / rc_games, 0)
            wr_val = round((w_wins / rc_games) * 100.0, 1)
            # Usar role_vision / role_kp / role_assists exactos de micro_macro si están presentes
            if mm.get("role_vision") is not None and float(mm.get("role_vision") or 0) > 0:
                vis_val = float(mm["role_vision"])
            if mm.get("role_kp") is not None and float(mm.get("role_kp") or 0) > 0:
                kp_val = float(mm["role_kp"])
            if mm.get("role_assists") is not None and float(mm.get("role_assists") or 0) > 0:
                assists_val = float(mm["role_assists"])
            vspm_val = round(vis_val / avg_dur, 2)
        else:
            ak = float(saved_prof.get("avg_kills", 0) or 0)
            aa = float(saved_prof.get("avg_assists", 0) or 0)
            kda_val = round((ak + aa) / max(1.0, deaths_val), 2)
            vspm_val = round(vis_val / avg_dur, 2)

    # 2) Benchmarks realistas por rol + liga (anclados en Oro = tier_idx 3; 50 = liga actual, 73 = siguiente liga)
    off = tier_idx - 3
    if is_sup:
        kda_c, kda_n, kda_e = 2.65 + 0.12 * off, 3.15 + 0.12 * off, 4.35 + 0.12 * off
        kp_c, kp_n, kp_e = 53.0 + 1.2 * off, 58.0 + 1.2 * off, 70.0 + 1.2 * off
        vspm_c, vspm_n, vspm_e = 1.75 + 0.08 * off, 2.05 + 0.08 * off, 2.55 + 0.08 * off
        pk_c, pk_n, pk_e = 3.0 + 0.22 * off, 4.1 + 0.22 * off, 5.8 + 0.22 * off
    elif is_jg:
        kda_c, kda_n, kda_e = 2.55 + 0.12 * off, 3.00 + 0.12 * off, 4.15 + 0.12 * off
        kp_c, kp_n, kp_e = 52.0 + 1.2 * off, 57.0 + 1.2 * off, 69.0 + 1.2 * off
        vspm_c, vspm_n, vspm_e = 0.98 + 0.05 * off, 1.18 + 0.05 * off, 1.50 + 0.05 * off
        pk_c, pk_n, pk_e = 1.7 + 0.18 * off, 2.5 + 0.18 * off, 3.8 + 0.18 * off
    else:
        kda_c, kda_n, kda_e = 2.40 + 0.12 * off, 2.85 + 0.12 * off, 3.95 + 0.12 * off
        kp_c, kp_n, kp_e = 46.0 + 1.0 * off, 51.0 + 1.0 * off, 63.0 + 1.0 * off
        vspm_c, vspm_n, vspm_e = 0.72 + 0.04 * off, 0.88 + 0.04 * off, 1.22 + 0.04 * off
        pk_c, pk_n, pk_e = 1.1 + 0.15 * off, 1.85 + 0.15 * off, 3.0 + 0.15 * off

    # Combate (KDA · KP%)
    s_kda = _gpi_piecewise_score(kda_val, kda_c, kda_n, kda_e)
    s_kp = _gpi_piecewise_score(kp_val, kp_c, kp_n, kp_e) if kp_val > 0 else s_kda
    combat_score = int(round(0.60 * s_kda + 0.40 * s_kp))
    combat_tip = (
        f"Tu KDA: {kda_val:.2f} (meta {nxt_label}: {kda_n:.2f}+)\n"
        f"Tu KP%: {kp_val:.1f}% (meta {nxt_label}: {kp_n:.0f}%+)"
        if kp_val > 0
        else f"Tu KDA en {main_role}: {kda_val:.2f} (meta {nxt_label}: {kda_n:.2f}+)"
    )

    # Farmeo (CS/m) o Utilidad (KP% · Oro) en Soporte
    if is_sup:
        gpm_c, gpm_n, gpm_e = 270.0 + 8.0 * off, 300.0 + 8.0 * off, 355.0 + 8.0 * off
        if gpm_val > 0:
            s_econ = _gpi_piecewise_score(gpm_val, gpm_c, gpm_n, gpm_e)
            farm_score = int(round(0.60 * s_kp + 0.40 * s_econ))
            farm_tip = (
                f"KP% en Soporte: {kp_val:.1f}% (meta {nxt_label}: {kp_n:.0f}%+)\n"
                f"Oro/min misión y peleas: {int(round(gpm_val))} GPM (meta {nxt_label}: {int(round(gpm_n))}+)"
            )
        else:
            as_c, as_n, as_e = 10.5 + 0.4 * off, 12.5 + 0.4 * off, 16.5 + 0.4 * off
            s_as = _gpi_piecewise_score(assists_val, as_c, as_n, as_e)
            farm_score = int(round(0.55 * s_kp + 0.45 * s_as))
            farm_tip = (
                f"KP% en Soporte: {kp_val:.1f}% (meta {nxt_label}: {kp_n:.0f}%+)\n"
                f"Asistencias/p: {assists_val:.1f} (meta {nxt_label}: {as_n:.1f}+)"
            )
        farm_label = "Utilidad"
        farm_full = "Utilidad"
        farm_sub = "KP% · Oro"
    else:
        if is_jg:
            cs_c, cs_n, cs_e = 5.7 + 0.25 * off, 6.25 + 0.25 * off, 7.35 + 0.25 * off
        elif main_role == "Top":
            cs_c, cs_n, cs_e = 6.2 + 0.30 * off, 6.85 + 0.30 * off, 8.1 + 0.30 * off
        else:  # ADC / Mid
            cs_c, cs_n, cs_e = 6.5 + 0.32 * off, 7.15 + 0.32 * off, 8.4 + 0.32 * off
        farm_score = _gpi_piecewise_score(cs_val, cs_c, cs_n, cs_e)
        farm_label = "Farmeo"
        farm_full = "Farmeo"
        farm_sub = "CS/m"
        farm_tip = f"Tu farm en {main_role}: {cs_val:.1f} CS/m\nPromedio {cur_label}: {cs_c:.1f} · Meta {nxt_label}: {cs_n:.1f}+ CS/m"

    # Supervivencia (Muertes) — pendiente suave (~22-30/100 si estás +1.5-2 muertes sobre tu liga; 10-15 solo en >=9-10)
    d_c = max(4.3, 5.6 - 0.25 * off)
    d_n = max(3.5, d_c - 0.9)
    d_e = max(2.2, d_c - 2.4)
    surv_score = _gpi_piecewise_score(deaths_val, d_c, d_n, d_e, lower_is_better=True)
    surv_tip = f"Tus muertes en {main_role}: {deaths_val:.1f}/p\nPromedio {cur_label}: ≤ {d_c:.1f} · Meta {nxt_label}: ≤ {d_n:.1f}"

    # Visión (VSPM · Pinks)
    s_vspm = _gpi_piecewise_score(vspm_val, vspm_c, vspm_n, vspm_e) if vis_val > 0 else 20
    s_pk = _gpi_piecewise_score(pinks_val, pk_c, pk_n, pk_e)
    vis_score_gpi = int(round(0.65 * s_vspm + 0.35 * s_pk)) if vis_val > 0 else s_pk
    vis_tip = (
        f"Visión/min (VSPM): {vspm_val:.2f} ({vis_val:.1f} vis/p) · Meta {nxt_label}: {vspm_n:.2f}+\n"
        f"Pinks/p: {pinks_val:.1f} · Meta {nxt_label}: {pk_n:.1f}+"
    )

    # Impacto (Daño · Oro en carry/luchador; KP% · Asist. en Soporte)
    if is_sup:
        as_c, as_n, as_e = 10.5 + 0.4 * off, 12.5 + 0.4 * off, 16.5 + 0.4 * off
        s_as = _gpi_piecewise_score(assists_val, as_c, as_n, as_e)
        impact_score = int(round(0.55 * s_kp + 0.45 * s_as))
        impact_sub = "KP% · Asist."
        impact_tip = (
            f"KP% en {main_role}: {kp_val:.1f}% (meta {nxt_label}: {kp_n:.0f}%+)\n"
            f"Asistencias/p: {assists_val:.1f} (meta {nxt_label}: {as_n:.1f}+)"
        )
    else:
        if main_role == "ADC":
            dm_c, dm_n, dm_e = 21.5 + 0.35 * off, 23.5 + 0.35 * off, 28.5 + 0.35 * off
            gs_c, gs_n, gs_e = 21.5 + 0.2 * off, 22.5 + 0.2 * off, 25.5 + 0.2 * off
        elif main_role == "Mid":
            dm_c, dm_n, dm_e = 21.5 + 0.35 * off, 23.5 + 0.35 * off, 28.5 + 0.35 * off
            gs_c, gs_n, gs_e = 20.5 + 0.2 * off, 21.8 + 0.2 * off, 24.8 + 0.2 * off
        elif main_role == "Top":
            dm_c, dm_n, dm_e = 19.5 + 0.35 * off, 21.5 + 0.35 * off, 26.5 + 0.35 * off
            gs_c, gs_n, gs_e = 20.5 + 0.2 * off, 21.8 + 0.2 * off, 24.8 + 0.2 * off
        else:  # Jungla
            dm_c, dm_n, dm_e = 17.5 + 0.35 * off, 19.5 + 0.35 * off, 24.5 + 0.35 * off
            gs_c, gs_n, gs_e = 19.0 + 0.2 * off, 20.3 + 0.2 * off, 23.5 + 0.2 * off
        if dmg_sh > 0 and gold_sh > 0:
            s_dm = _gpi_piecewise_score(dmg_sh, dm_c, dm_n, dm_e)
            s_gs = _gpi_piecewise_score(gold_sh, gs_c, gs_n, gs_e)
            impact_score = int(round(0.65 * s_dm + 0.35 * s_gs))
            impact_tip = (
                f"% Daño equipo: {dmg_sh:.1f}% (meta {nxt_label}: {dm_n:.1f}%+)\n"
                f"% Oro equipo: {gold_sh:.1f}% (meta {nxt_label}: {gs_n:.1f}%+)"
            )
        elif dmg_sh > 0:
            impact_score = _gpi_piecewise_score(dmg_sh, dm_c, dm_n, dm_e)
            impact_tip = f"% Daño equipo en {main_role}: {dmg_sh:.1f}% (meta {nxt_label}: {dm_n:.1f}%+)"
        else:
            impact_score = s_kp
            impact_tip = f"Participación en peleas (KP%): {kp_val:.1f}% (meta {nxt_label}: {kp_n:.0f}%+)"
        impact_sub = "Daño · Oro"

    # Winrate (WR%) — justo en muestra corta: 42.9% -> ~33, 50% -> 50, 55% -> ~68, 60% -> ~85
    wr_score = _gpi_piecewise_score(wr_val, 50.0, 56.5, 65.5)
    wr_tip = f"Winrate en {main_role}: {wr_val:.1f}% ({used_games}p)\n50% = promedio · 55%+ = subida consistente"

    gpi = [
        {"label": "Combate", "full": "Combate", "sub": "KDA · KP%", "val": combat_score, "tip": combat_tip},
        {"label": farm_label, "full": farm_full, "sub": farm_sub, "val": farm_score, "tip": farm_tip},
        {"label": "Superv.", "full": "Supervivencia", "sub": "Muertes", "val": surv_score, "tip": surv_tip},
        {"label": "Visión", "full": "Visión", "sub": "VSPM · Pinks", "val": vis_score_gpi, "tip": vis_tip},
        {"label": "Impacto", "full": "Impacto", "sub": impact_sub, "val": impact_score, "tip": impact_tip},
        {"label": "Winrate", "full": "Winrate", "sub": "WR%", "val": wr_score, "tip": wr_tip},
    ]
    gpi_meta = {
        "role": main_role,
        "games": used_games,
        "total_games": total_games,
        "filtered": filtered,
        "cur_label": cur_label,
        "nxt_label": nxt_label,
        "subtitle": (
            f"Calibrado a {main_role} ({used_games}p) y liga {cur_label} "
            f"(50 = promedio de tu elo, 75 = meta {nxt_label}). Solo partidas de esta cola."
        ),
    }
    return gpi, gpi_meta


def refresh_cached_micro_macro(saved_prof: dict | None) -> dict | None:
    """
    Recalcula en memoria el Plan por Etapa y el Veredicto del Coach en perfiles cacheados
    antiguos (sin esperar a que el jugador presione Analizar perfil), garantizando
    cero contradicción con la regla v1.0.13.
    """
    if not isinstance(saved_prof, dict):
        return saved_prof
    mm = saved_prof.get("micro_macro")
    if not isinstance(mm, dict) or mm.get("_verdict_v") == 2:
        return saved_prof
    bm = mm.get("benchmarks")
    if not isinstance(bm, dict) or not bm.get("nxt"):
        return saved_prof
    try:
        main_role = str(mm.get("main_role") or saved_prof.get("main_role") or "ADC")
        is_sup_main = bool(mm.get("is_sup", main_role == "Support"))
        micro_score = int(mm.get("micro_score", 60) or 60)
        macro_score = int(mm.get("macro_score", 60) or 60)
        avg_cs10 = float(mm.get("cs10", 0) or 0)
        avg_gd15 = int(mm.get("gd15", 0) or 0)
        avg_early_d = float(mm.get("early_deaths", 0) or 0)
        avg_solo_d = float(mm.get("solo_deaths", 0) or 0)
        avg_mid_d = mm.get("mid_deaths")
        avg_late25_d = mm.get("late25_deaths")
        avg_late_d = float(mm.get("late_deaths", 0) or 0)
        avg_assists_role = float(mm.get("role_assists", 0) or 0)
        avg_turret_dmg = int(mm.get("turret_dmg", 0) or 0)
        dmg_gold_ratio = float(mm.get("dmg_gold_ratio", 0) or 0)
        role_vision = float(mm.get("role_vision", saved_prof.get("avg_vision_score", 0)) or 0)
        role_kp = float(mm.get("role_kp", saved_prof.get("avg_kp", 0)) or 0)
        avg_pinks = float(saved_prof.get("avg_pinks", 0) or 0)
        late25_games = int(mm.get("late25_games", 0) or 0)

        stage_plan = build_stage_improvement_plan(
            main_role=main_role,
            bm=bm,
            cs10=avg_cs10,
            gd15=avg_gd15,
            early_deaths=avg_early_d,
            solo_deaths=avg_solo_d,
            mid_deaths=avg_mid_d,
            late25_deaths=avg_late25_d,
            late_deaths=avg_late_d,
            role_assists=avg_assists_role,
            turret_dmg=avg_turret_dmg,
            dmg_gold_ratio=dmg_gold_ratio,
            role_vision=role_vision,
            role_kp=role_kp,
            avg_pinks=avg_pinks,
            late25_games=late25_games,
        )
        priority_stages = [c for c in stage_plan if c.get("status") == "priority"]
        top_focus_card = next((c for c in stage_plan if c.get("is_top_focus")), None)
        b_nxt = bm["nxt"]

        if priority_stages:
            fc = top_focus_card if (top_focus_card and top_focus_card.get("status") == "priority") else priority_stages[0]
            raw_st = str(fc.get("stage", "")).lstrip("🌅☀️🌙 ").strip()
            stage_clean = raw_st.split("(", 1)[0].strip() or "la partida"
            focus_tag = f"Foco #1: {stage_clean} · {fc['title']}"
            first_action = (fc.get("actions") or [""])[0]
            verdict = (
                f"Tu foco #1 en {main_role} ({bm.get('tier_summary', '')}) está en {stage_clean}: "
                f"{fc['title']} ({fc['metric_line']}). {first_action}"
            ).strip()
        elif micro_score + 7 < macro_score:
            focus_tag = "Prioridad: Micro / Fase de Líneas (0–14m)"
            verdict = (
                f"En {main_role} ({bm.get('tier_summary', '')}), tu punto más débil está en el Early Game ({micro_score}/100 vs {macro_score}/100 en Macro). "
                f"Llevas {avg_early_d} muertes antes del min 14 (meta {bm.get('nxt_label', 'Meta')}: ≤{b_nxt.get('early_deaths', 1.9)}) y GD@15 de {'+' if avg_gd15 >= 0 else ''}{avg_gd15}g"
                + (f" ({avg_cs10} CS@10 vs meta {b_nxt.get('cs10', 65)})." if not is_sup_main else ".")
            )
        elif macro_score + 7 < micro_score:
            focus_tag = "Prioridad: Macro / Mid-Late Game (14m+)"
            verdict = (
                f"En {main_role} ({bm.get('tier_summary', '')}), sales mejor de línea ({micro_score}/100) pero pierdes ventaja en Mid/Late ({macro_score}/100). "
                f"Promedio de {avg_late_d} muertes tras el min 14 (meta {bm.get('nxt_label', 'Meta')}: ≤{b_nxt.get('late_deaths', 3.0)}); cuida tu posicionamiento antes de objetivos."
            )
        elif micro_score < 60 and macro_score < 60:
            focus_tag = "Prioridad: Supervivencia en Ambas Fases"
            verdict = (
                f"Ambas fases están por debajo de 60 ({micro_score} Micro · {macro_score} Macro) frente a la meta de {bm.get('nxt_label', 'Meta')}. "
                f"Reducir muertes ({avg_early_d} Early · {avg_late_d} Mid/Late) te dará el salto más rápido de PL."
            )
        else:
            focus_tag = "Perfil Equilibrado · Micro & Macro Sólidos"
            verdict = (
                f"Buen balance en {main_role} ({micro_score}/100 Micro · {macro_score}/100 Macro). "
                f"Para consolidar en {bm.get('nxt_label', 'Meta')}, empuja tu GD@15 ({'+' if avg_gd15 >= 0 else ''}{avg_gd15}g) y convierte peleas en torres."
            )

        mm["stage_plan"] = stage_plan
        mm["focus_tag"] = focus_tag
        mm["verdict"] = verdict
        mm["_verdict_v"] = 2
    except Exception:
        pass
    return saved_prof


def _worker_headers() -> dict[str, str]:
    import config
    h = {"Accept": "application/json"}
    tok = getattr(config, "WORKER_CLIENT_TOKEN", "").strip()
    if tok:
        h["X-EloForge-Client"] = tok
    return h


def fetch_riot_api_profile_analysis(
    riot_id: str,
    region: str,
    api_key: str,
    queue_type: str = "solo",
    force_refresh: bool = False,
) -> dict:
    """Consulta oficial a Riot API (directa o vía Cloudflare Worker en Modo Dual) para Solo/Dúo o Flexible."""
    import config
    worker_url = getattr(config, "WORKER_URL", "").strip().rstrip("/")
    key = (api_key or "").strip()
    if not worker_url and not key:
        return {"ok": False, "error": "RIOT_API_KEY no configurada (ni WORKER_URL activo)."}

    if "#" not in (riot_id or ""):
        return {"ok": False, "error": "El Riot ID debe incluir #TAG (ej: Nombre#LAS)."}

    game_name, tag_line = [p.strip() for p in riot_id.split("#", 1)]
    reg = (region or "LAS").strip().upper()
    plat_host = PLATFORM_HOSTS.get(reg, "la2.api.riotgames.com")
    reg_host = REGIONAL_HOSTS.get(reg, "americas.api.riotgames.com")
    is_flex = (queue_type or "solo").strip().lower() == "flex"
    dd_ver = get_ddragon_version()
    worker_timelines: dict[str, dict] | None = None
    is_partial_response = False
    expected_matches_count = 0

    if worker_url:
        # Modo Dual (Producción): consultar Worker seguro con caché D1 (sin RIOT_API_KEY local)
        try:
            q_param = "flex" if is_flex else "solo"
            w_params = {"riot_id": riot_id, "region": reg, "queue": q_param}
            if force_refresh:
                w_params["refresh"] = "1"
            w_resp = requests.get(
                f"{worker_url}/v1/profile",
                params=w_params,
                headers=_worker_headers(),
                timeout=18.0,
            )
            w_data = w_resp.json() if w_resp.content else {}
            if w_resp.status_code == 429:
                return {
                    "ok": False,
                    "status": 429,
                    "error": w_data.get("error") or "⏳ Límite temporal de Riot API alcanzado; espera unos segundos y vuelve a intentar.",
                }
            if w_resp.status_code != 200 or not w_data.get("ok"):
                return {
                    "ok": False,
                    "status": w_resp.status_code,
                    "error": w_data.get("error") or f"Error del servidor remoto (HTTP {w_resp.status_code}).",
                }
            puuid = str(w_data["puuid"])
            canonical_id = str(w_data.get("riot_id") or riot_id)
            icon_id = w_data.get("profile_icon_id")
            profile_icon_url = (
                f"https://ddragon.leagueoflegends.com/cdn/{dd_ver}/img/profileicon/{icon_id}.png"
                if icon_id is not None
                else None
            )
            summoner_level = int(w_data["summoner_level"]) if w_data.get("summoner_level") is not None else None
            rank_label = str(w_data.get("rank_label") or "Sin clasificar")
            ranked_record = str(w_data.get("ranked_record") or "Sin partidas Solo/Dúo")
            flex_rank_label = w_data.get("flex_rank_label")
            flex_record = w_data.get("flex_record")
            queue_label = str(w_data.get("queue_analyzed") or ("Clasificatoria Flexible" if is_flex else "Clasificatoria Solo/Dúo"))
            matches = [m for m in (w_data.get("matches") or []) if isinstance(m, dict)]
            worker_timelines = w_data.get("timelines") if isinstance(w_data.get("timelines"), dict) else {}
            is_partial_response = bool(w_data.get("partial"))
            expected_matches_count = int(w_data.get("expected_matches") or len(matches))
        except Exception as exc:
            return {"ok": False, "error": f"No se pudo conectar al servidor EloForge ({exc})."}
    else:
        # Modo Local (Desarrollo): consulta directa a Riot API usando RIOT_API_KEY local
        acc_url = (
            f"https://{reg_host}/riot/account/v1/accounts/by-riot-id/"
            f"{quote(game_name, safe='')}/{quote(tag_line, safe='')}"
        )
        st, acc_data = _riot_get(acc_url, key)
        if st == 401 or st == 403:
            return {"ok": False, "status": st, "error": "Tu clave Riot API expiró o no es válida (las claves de desarrollo duran 24h)."}
        if st == 429:
            return {"ok": False, "status": 429, "error": "⏳ Límite temporal de Riot API alcanzado; espera unos segundos y vuelve a intentar."}
        if st == 404:
            return {"ok": False, "status": 404, "error": f"No se encontró la cuenta {riot_id} en la API de Riot (HTTP 404)."}
        if st != 200 or not isinstance(acc_data, dict) or not acc_data.get("puuid"):
            return {"ok": False, "status": st, "error": f"Error temporal al consultar la API de Riot (HTTP {st}); intenta en unos segundos."}

        puuid = acc_data["puuid"]
        canonical_id = f"{acc_data.get('gameName', game_name)}#{acc_data.get('tagLine', tag_line)}"

        profile_icon_url = None
        summoner_level = None
        st_sum, sum_data = _riot_get(f"https://{plat_host}/lol/summoner/v4/summoners/by-puuid/{puuid}", key)
        if st_sum == 200 and isinstance(sum_data, dict):
            icon_id = sum_data.get("profileIconId")
            if icon_id is not None:
                profile_icon_url = f"https://ddragon.leagueoflegends.com/cdn/{dd_ver}/img/profileicon/{icon_id}.png"
            if sum_data.get("summonerLevel") is not None:
                summoner_level = int(sum_data["summonerLevel"])

        rank_label = "Sin clasificar"
        ranked_record = "Sin partidas Solo/Dúo"
        flex_rank_label = None
        flex_record = None
        st_lg, entries = _riot_get(f"https://{plat_host}/lol/league/v4/entries/by-puuid/{puuid}", key)
        if (st_lg != 200 or not isinstance(entries, list)) and isinstance(sum_data, dict) and sum_data.get("id"):
            st_lg, entries = _riot_get(
                f"https://{plat_host}/lol/league/v4/entries/by-summoner/{sum_data['id']}", key
            )

        def _fmt_entry(ent: dict) -> tuple[str, str]:
            tier_es = TIER_ES.get(str(ent.get("tier", "")).upper(), str(ent.get("tier", "")))
            div = str(ent.get("rank", "")).strip()
            lp = int(ent.get("leaguePoints", 0) or 0)
            rw = int(ent.get("wins", 0) or 0)
            rl = int(ent.get("losses", 0) or 0)
            rt = rw + rl
            rwr = round((rw / rt) * 100.0, 1) if rt > 0 else 0.0
            return f"{tier_es} {div} ({lp} LP)".strip(), f"{rw}V {rl}D ({rwr}%)"

        if isinstance(entries, list):
            solo_e = next((e for e in entries if e.get("queueType") == "RANKED_SOLO_5x5"), None)
            flex_e = next((e for e in entries if e.get("queueType") == "RANKED_FLEX_SR"), None)
            if solo_e:
                rank_label, ranked_record = _fmt_entry(solo_e)
            elif entries:
                rank_label, ranked_record = _fmt_entry(entries[0])
            if flex_e:
                flex_rank_label, flex_record = _fmt_entry(flex_e)

        q_id = 440 if is_flex else 420
        queue_label = "Clasificatoria Flexible" if is_flex else "Clasificatoria Solo/Dúo"
        st_ids, match_ids = _riot_get(
            f"https://{reg_host}/lol/match/v5/matches/by-puuid/{puuid}/ids?queue={q_id}&start=0&count=20",
            key,
        )
        if (not is_flex) and (st_ids != 200 or not isinstance(match_ids, list) or len(match_ids) < 5):
            st_ids2, match_ids2 = _riot_get(
                f"https://{reg_host}/lol/match/v5/matches/by-puuid/{puuid}/ids?start=0&count=20",
                key,
            )
            if st_ids2 == 200 and isinstance(match_ids2, list) and len(match_ids2) > len(match_ids or []):
                match_ids = match_ids2
                queue_label = "Partidas recientes"

        if not match_ids:
            return {"ok": False, "error": "No se encontraron partidas recientes en Riot API."}

        def _fetch_one(mid: str) -> dict | None:
            code, mdata = _riot_get(f"https://{reg_host}/lol/match/v5/matches/{mid}", key, timeout=8.0)
            return mdata if code == 200 and isinstance(mdata, dict) else None

        with ThreadPoolExecutor(max_workers=4) as pool:
            matches = [m for m in pool.map(_fetch_one, match_ids[:20]) if m]

    total_g = 0
    wins = 0
    k_sum = d_sum = a_sum = pinks_sum = cs_min_sum = vis_sum = 0.0
    dmg_share_sum = gold_share_sum = dpm_sum = gpm_sum = kp_sum = 0.0
    cs10_sum = plates_sum = turret_dmg_sum = solo_kills_sum = 0.0
    cs10_cnt = 0
    tl_targets: list[tuple[str, int, int | None]] = []
    role_counts: dict[str, int] = {}
    role_stats: dict[str, dict] = {
        r: {"role": r, "games": 0, "wins": 0, "losses": 0}
        for r in ("Top", "Jungla", "Mid", "ADC", "Support")
    }
    role_metrics: dict[str, dict] = {}
    teammate_map: dict[str, dict] = {}
    champ_map: dict[str, dict] = {}
    match_chron: list[dict] = []
    history_import_rows: list[dict] = []

    for m in matches:
        info = m.get("info", {}) or {}
        dur_sec = float(info.get("gameDuration", 0) or 0)
        if dur_sec < 300:
            continue
        dur_min = dur_sec / 60.0
        parts = info.get("participants", []) or []
        me = next((p for p in parts if p.get("puuid") == puuid), None)
        if not me:
            continue

        cname = normalize_champ_name(me.get("championName", ""))
        if not cname or cname == "Sin elegir":
            continue

        my_team_id = me.get("teamId")
        teammates = [p for p in parts if p.get("teamId") == my_team_id]
        team_kills = max(1, sum(int(p.get("kills", 0) or 0) for p in teammates))
        team_dmg = max(1, sum(int(p.get("totalDamageDealtToChampions", 0) or 0) for p in teammates))
        team_gold = max(1, sum(int(p.get("goldEarned", 0) or 0) for p in teammates))

        win = bool(me.get("win", False))
        k = int(me.get("kills", 0) or 0)
        d = int(me.get("deaths", 0) or 0)
        a = int(me.get("assists", 0) or 0)
        cs = int(me.get("totalMinionsKilled", 0) or 0) + int(me.get("neutralMinionsKilled", 0) or 0)
        pinks = int(me.get("visionWardsBoughtInGame", 0) or 0)
        vis_score = float(me.get("visionScore", 0.0) or 0.0)
        my_dmg = float(me.get("totalDamageDealtToChampions", 0) or 0)
        my_gold = float(me.get("goldEarned", 0) or 0)
        cs_m = cs / dur_min

        ch = me.get("challenges") or {}
        c10 = ch.get("laneMinionsFirst10Minutes")
        j10 = ch.get("jungleCsBefore10Minutes")
        cs10_val = (float(c10 or 0) + float(j10 or 0)) if (c10 is not None or j10 is not None) else None
        if cs10_val is not None:
            cs10_sum += cs10_val
            cs10_cnt += 1
        plates_val = float(ch.get("turretPlatesTaken", 0) or 0)
        plates_sum += plates_val
        solo_kills_sum += float(ch.get("soloKills", 0) or 0)
        turret_dmg_val = float(me.get("damageDealtToTurrets", 0) or 0)
        turret_dmg_sum += turret_dmg_val

        pos_raw = str(me.get("teamPosition", "") or me.get("individualPosition", "")).upper()
        role_lbl = POS_TO_ROLE.get(pos_raw) or infer_role_from_champ(cname, "")

        mid_str = (m.get("metadata") or {}).get("matchId")
        me_pid = me.get("participantId")
        if mid_str and me_pid is not None and len(tl_targets) < 10:
            me_pos = str(me.get("teamPosition") or "").upper()
            opp = next(
                (
                    p for p in parts
                    if p.get("teamId") != my_team_id and me_pos and str(p.get("teamPosition") or "").upper() == me_pos
                ),
                None,
            )
            pid_map = {
                int(p.get("participantId")): normalize_champ_name(p.get("championName", ""))
                for p in parts
                if p.get("participantId") is not None
            }
            tl_targets.append((
                str(mid_str),
                int(me_pid),
                int(opp["participantId"]) if opp and opp.get("participantId") else None,
                role_lbl,
                int(my_team_id or 100),
                pid_map,
            ))

        dmg_sh_val = (my_dmg / team_dmg) * 100.0
        gold_sh_val = (my_gold / team_gold) * 100.0
        kp_val = ((k + a) / team_kills) * 100.0

        total_g += 1
        if win:
            wins += 1
        k_sum += k
        d_sum += d
        a_sum += a
        pinks_sum += pinks
        vis_sum += vis_score
        cs_min_sum += cs_m
        dmg_share_sum += dmg_sh_val
        gold_share_sum += gold_sh_val
        dpm_sum += my_dmg / dur_min
        gpm_sum += my_gold / dur_min
        kp_sum += kp_val
        role_counts[role_lbl] = role_counts.get(role_lbl, 0) + 1
        rm = role_metrics.setdefault(
            role_lbl,
            {
                "games": 0, "wins": 0, "cs10_sum": 0.0, "cs10_cnt": 0, "plates_sum": 0.0,
                "turret_dmg_sum": 0.0, "dmg_share_sum": 0.0, "gold_share_sum": 0.0,
                "vis_sum": 0.0, "vspm_sum": 0.0, "pinks_sum": 0.0, "dpm_sum": 0.0, "gpm_sum": 0.0,
                "dur_sum": 0.0, "kp_sum": 0.0, "k_sum": 0.0, "d_sum": 0.0, "a_sum": 0.0, "cs_min_sum": 0.0,
            },
        )
        rm["games"] += 1
        if win:
            rm["wins"] += 1
        if cs10_val is not None:
            rm["cs10_sum"] += cs10_val
            rm["cs10_cnt"] += 1
        rm["plates_sum"] += plates_val
        rm["turret_dmg_sum"] += turret_dmg_val
        rm["dmg_share_sum"] += dmg_sh_val
        rm["gold_share_sum"] += gold_sh_val
        rm["vis_sum"] += vis_score
        rm["vspm_sum"] += (vis_score / dur_min)
        rm["pinks_sum"] += pinks
        rm["dpm_sum"] += (my_dmg / dur_min)
        rm["gpm_sum"] += (my_gold / dur_min)
        rm["dur_sum"] += dur_min
        rm["kp_sum"] += kp_val
        rm["k_sum"] += k
        rm["d_sum"] += d
        rm["a_sum"] += a
        rm["cs_min_sum"] += cs_m
        if role_lbl in role_stats:
            rs = role_stats[role_lbl]
            rs["games"] += 1
            if win:
                rs["wins"] += 1
            else:
                rs["losses"] += 1

        for tm in teammates:
            tm_puuid = tm.get("puuid")
            if not tm_puuid or tm_puuid == puuid:
                continue
            tm_name = str(tm.get("riotIdGameName") or tm.get("summonerName") or "").strip()
            tm_tag = str(tm.get("riotIdTagline") or "").strip()
            if not tm_name:
                continue
            tm_icon_id = tm.get("profileIcon")
            tm_entry = teammate_map.setdefault(
                tm_puuid,
                {
                    "name": tm_name,
                    "tag": tm_tag,
                    "icon": (
                        f"https://ddragon.leagueoflegends.com/cdn/{dd_ver}/img/profileicon/{tm_icon_id}.png"
                        if tm_icon_id is not None
                        else None
                    ),
                    "games": 0,
                    "wins": 0,
                    "losses": 0,
                },
            )
            tm_entry["games"] += 1
            if win:
                tm_entry["wins"] += 1
            else:
                tm_entry["losses"] += 1

        cm = champ_map.setdefault(
            cname,
            {
                "champ": cname, "games": 0, "wins": 0, "losses": 0,
                "k": 0, "d": 0, "a": 0, "cs_m_sum": 0.0,
                "dpm_sum": 0.0, "gpm_sum": 0.0, "dmg_sh_sum": 0.0,
                "kp_sum": 0.0, "pinks_sum": 0.0, "vis_sum": 0.0,
                "roles": {},
            },
        )
        cm["games"] += 1
        cm["roles"][role_lbl] = cm["roles"].get(role_lbl, 0) + 1
        if win:
            cm["wins"] += 1
        else:
            cm["losses"] += 1
        cm["k"] += k
        cm["d"] += d
        cm["a"] += a
        cm["cs_m_sum"] += cs_m
        cm["dpm_sum"] += my_dmg / dur_min
        cm["gpm_sum"] += my_gold / dur_min
        cm["dmg_sh_sum"] += dmg_sh_val
        cm["kp_sum"] += kp_val
        cm["pinks_sum"] += pinks
        cm["vis_sum"] += vis_score
        match_chron.append(
            {
                "champ": cname,
                "win": win,
                "delta": 20 if win else -19,
                "kda": f"{k}/{d}/{a}",
            }
        )
        # Preparar entrada completa para importar automáticamente a historial.csv (sin duplicados por Match_ID)
        try:
            from datetime import datetime as _dt
            end_ms = info.get("gameEndTimestamp") or (
                (int(info.get("gameCreation") or 0) + int(dur_sec * 1000))
                if info.get("gameCreation")
                else 0
            )
            fecha_str = (
                _dt.fromtimestamp(float(end_ms) / 1000.0).strftime("%Y-%m-%d %H:%M")
                if end_ms
                else _dt.now().strftime("%Y-%m-%d %H:%M")
            )
            allies_snap = []
            enemies_snap = []
            ally_kills_tot = 0
            enemy_kills_tot = 0
            ally_gold_tot = 0
            enemy_gold_tot = 0
            max_dmg_match = 1
            for p_item in parts:
                p_dmg = int(p_item.get("totalDamageDealtToChampions", 0) or 0)
                if p_dmg > max_dmg_match:
                    max_dmg_match = p_dmg
                p_gold = int(p_item.get("goldEarned", 0) or 0)
                p_k = int(p_item.get("kills", 0) or 0)
                p_cs = int(p_item.get("totalMinionsKilled", 0) or 0) + int(p_item.get("neutralMinionsKilled", 0) or 0)
                p_iids = [str(int(p_item.get(f"item{idx}", 0) or 0)) for idx in range(6)]
                p_trinket = str(int(p_item.get("item6", 0) or 0))
                p_role_bound = str(int(p_item.get("roleBoundItem", 0) or 0))
                if p_role_bound and p_role_bound != "0" and p_role_bound not in p_iids and "0" in p_iids:
                    p_iids[p_iids.index("0")] = p_role_bound
                p_keystone = int(
                    p_item.get("keystoneId")
                    or (((p_item.get("perks") or {}).get("styles") or [{}])[0].get("selections") or [{}])[0].get("perk", 0)
                    or 0
                )
                p_substyle = int(
                    p_item.get("subStyleId")
                    or (
                        ((p_item.get("perks") or {}).get("styles") or [{}, {}])[1].get("style", 0)
                        if len((p_item.get("perks") or {}).get("styles") or []) > 1
                        else 0
                    )
                    or 0
                )
                p_entry = {
                    "name": str(p_item.get("riotIdGameName") or p_item.get("summonerName") or "")[:24],
                    "champion": normalize_champ_name(p_item.get("championName", "")),
                    "champ_level": int(p_item.get("champLevel", 1) or 1),
                    "spell1_id": int(p_item.get("summoner1Id", 0) or 0),
                    "spell2_id": int(p_item.get("summoner2Id", 0) or 0),
                    "keystone_id": p_keystone,
                    "sub_style_id": p_substyle,
                    "kills": p_k,
                    "deaths": int(p_item.get("deaths", 0) or 0),
                    "assists": int(p_item.get("assists", 0) or 0),
                    "cs": p_cs,
                    "cs_per_min": round(p_cs / dur_min, 1),
                    "damage": p_dmg,
                    "gold": p_gold,
                    "pinks": int(p_item.get("visionWardsBoughtInGame", 0) or 0),
                    "ward_score": round(float(p_item.get("visionScore", 0.0) or 0.0), 1),
                    "item_ids": p_iids,
                    "trinket_id": p_trinket,
                    "role_bound_item_id": p_role_bound,
                    "win": bool(p_item.get("win", False)),
                    "is_me": p_item.get("puuid") == puuid,
                }
                if p_item.get("teamId") == my_team_id:
                    allies_snap.append(p_entry)
                    ally_kills_tot += p_k
                    ally_gold_tot += p_gold
                else:
                    enemies_snap.append(p_entry)
                    enemy_kills_tot += p_k
                    enemy_gold_tot += p_gold

            # Objetivos de equipo (Torres, Dragones, Barón, Larvas) desde info.teams
            raw_teams = info.get("teams") or []
            def _extract_team_obj(tid_match: bool, fallback_win: bool, kills_tot: int, gold_tot: int) -> dict:
                t_obj = next((t for t in raw_teams if (t.get("teamId") == my_team_id) == tid_match), None) or {}
                objs = t_obj.get("objectives") or {}
                return {
                    "win": bool(t_obj.get("win", fallback_win)),
                    "kills": kills_tot,
                    "gold": gold_tot,
                    "towers": int(t_obj.get("tower") if "tower" in t_obj else (objs.get("tower") or {}).get("kills", 0) or 0),
                    "dragons": int(t_obj.get("dragon") if "dragon" in t_obj else (objs.get("dragon") or {}).get("kills", 0) or 0),
                    "barons": int(t_obj.get("baron") if "baron" in t_obj else (objs.get("baron") or {}).get("kills", 0) or 0),
                    "hordes": int(t_obj.get("horde") if "horde" in t_obj else (objs.get("horde") or {}).get("kills", 0) or 0),
                }

            teams_summary = {
                "ally": _extract_team_obj(True, win, ally_kills_tot, ally_gold_tot),
                "enemy": _extract_team_obj(False, not win, enemy_kills_tot, enemy_gold_tot),
                "max_damage": max_dmg_match,
                "duration_min": round(dur_min, 1),
            }
            history_import_rows.append(
                {
                    "Fecha": fecha_str,
                    "Cola": "Flexible" if is_flex else "Solo/Dúo",
                    "Champ": cname,
                    "Rol": role_lbl,
                    "K": k,
                    "D": d,
                    "A": a,
                    "CS_min": round(cs_m, 2),
                    "KP": round(kp_val, 1),
                    "Duracion_min": round(dur_min, 1),
                    "Resultado": "V" if win else "D",
                    "LP_delta": "",
                    "Match_ID": str(mid_str or ""),
                    "Vision": int(round(vis_score)),
                    "Pinks": int(pinks),
                    "detail_snapshot": {
                        "allies": allies_snap,
                        "enemies": enemies_snap,
                        "teams_summary": teams_summary,
                    },
                }
            )
        except Exception:
            pass

    if total_g == 0:
        return {"ok": False, "error": "No se pudieron procesar partidas válidas desde Riot API."}

    champions = []
    hot_champs = []
    cold_champs = []
    for cm in champ_map.values():
        n = cm["games"]
        wr = round((cm["wins"] / n) * 100.0, 1)
        avg_d = round(cm["d"] / n, 1)
        avg_cs = round(cm["cs_m_sum"] / n, 1)
        kda = round((cm["k"] + cm["a"]) / max(1, cm["d"]), 2)
        tier = "neutral"
        if n >= 2 and wr >= 55.0:
            tier = "hot"
            hot_champs.append(cm["champ"])
        elif n >= 3 and wr <= 40.0:
            tier = "cold"
            cold_champs.append(cm["champ"])
        c_role = max(cm["roles"].items(), key=lambda x: x[1])[0] if cm.get("roles") else infer_role_from_champ(cm["champ"], "")
        champions.append(
            {
                "champ": cm["champ"],
                "role": c_role,
                "icon": get_champion_icon(cm["champ"]),
                "games": n,
                "wins": cm["wins"],
                "losses": cm["losses"],
                "wr_pct": wr,
                "est_lp": (cm["wins"] - cm["losses"]) * 20,
                "kda": kda,
                "avg_deaths": avg_d,
                "avg_cs": avg_cs,
                "avg_dpm": int(round(cm.get("dpm_sum", 0.0) / n)),
                "avg_gpm": int(round(cm.get("gpm_sum", 0.0) / n)),
                "avg_dmg_share": round(cm.get("dmg_sh_sum", 0.0) / n, 1),
                "avg_kp": round(cm.get("kp_sum", 0.0) / n, 1),
                "avg_pinks": round(cm.get("pinks_sum", 0.0) / n, 1),
                "avg_vision": round(cm.get("vis_sum", 0.0) / n, 1),
                "tier": tier,
            }
        )

    # Curva cronológica de progreso de PL (de la partida más vieja a la más reciente)
    lp_progress = []
    cum = 0
    for mc in reversed(match_chron):
        cum += mc["delta"]
        lp_progress.append({**mc, "cum_lp": cum})

    champions.sort(key=lambda x: (-x["games"], -x["wr_pct"]))
    main_role = max(role_counts.items(), key=lambda x: x[1])[0] if role_counts else "ADC"

    roles_breakdown = []
    for r in ("Top", "Jungla", "Mid", "ADC", "Support"):
        rs = role_stats[r]
        g = rs["games"]
        wr = round((rs["wins"] / g) * 100.0, 1) if g > 0 else 0.0
        roles_breakdown.append({**rs, "wr_pct": wr})

    played_with = []
    for tm in teammate_map.values():
        if tm["games"] >= 2:
            wr = round((tm["wins"] / tm["games"]) * 100.0, 1)
            played_with.append({**tm, "wr_pct": wr})
    played_with.sort(key=lambda x: (-x["games"], -x["wr_pct"]))

    # 4) Match-V5 Timeline (priorizando partidas del rol principal para no mezclar CS/Visión de otros roles)
    def _fetch_tl(target: tuple) -> dict | None:
        mid_s, m_pid, o_pid, r_lbl, m_tid, pid_map = target
        code, tdata = _riot_get(f"https://{reg_host}/lol/match/v5/matches/{mid_s}/timeline", key, timeout=7.0)
        if code != 200 or not isinstance(tdata, dict):
            return None
        frames = (tdata.get("info") or {}).get("frames") or []
        gd15 = None
        if len(frames) > 15 and o_pid is not None:
            pfs = frames[15].get("participantFrames") or {}
            my_f = pfs.get(str(m_pid)) or {}
            op_f = pfs.get(str(o_pid)) or {}
            if "totalGold" in my_f and "totalGold" in op_f:
                gd15 = int(my_f["totalGold"]) - int(op_f["totalGold"])
        e_d = m_d = l25_d = l_d = s_d = 0
        death_pts: list[dict] = []
        kill_pts: list[dict] = []
        for fr in frames:
            for ev in fr.get("events") or []:
                if ev.get("type") != "CHAMPION_KILL":
                    continue
                vic = ev.get("victimId")
                kil = ev.get("killerId")
                ts = int(ev.get("timestamp", 0) or 0)
                phase = "early" if ts < 840000 else ("mid" if ts < 1500000 else "late")
                pos = ev.get("position") or {}
                px = pos.get("x")
                py = pos.get("y")
                sec = max(0, int(round(ts / 1000.0)))
                if vic == m_pid:
                    if ts < 840000:
                        e_d += 1
                    else:
                        l_d += 1
                        if ts < 1500000:
                            m_d += 1
                        else:
                            l25_d += 1
                    assists = ev.get("assistingParticipantIds") or []
                    if len(assists) == 0:
                        s_d += 1
                    if isinstance(px, (int, float)) and isinstance(py, (int, float)):
                        death_pts.append({
                            "x": int(round(px)),
                            "y": int(round(py)),
                            "min": _fmt_mmss(sec),
                            "phase": phase,
                            "opp": pid_map.get(int(kil or 0), "Torre/Súbdito" if not kil else "Rival"),
                            "zone": classify_sr_zone(px, py, m_tid),
                        })
                elif kil == m_pid and isinstance(px, (int, float)) and isinstance(py, (int, float)):
                    kill_pts.append({
                        "x": int(round(px)),
                        "y": int(round(py)),
                        "min": _fmt_mmss(sec),
                        "phase": phase,
                        "opp": pid_map.get(int(vic or 0), "Rival"),
                        "zone": classify_sr_zone(px, py, m_tid),
                    })
        dur_min = max(0, len(frames) - 1)
        return {
            "match_id": mid_s,
            "gd15": gd15,
            "early_deaths": e_d,
            "mid_deaths": m_d,
            "late25_deaths": l25_d,
            "late_deaths": l_d,
            "solo_deaths": s_d,
            "deaths": death_pts,
            "kills": kill_pts,
            "has_split": True,
            "reached_25": dur_min >= 25,
            "role": r_lbl,
        }

    # Seleccionar hasta 8 timelines priorizando el rol principal
    main_tl_targets = [t for t in tl_targets if t[3] == main_role]
    chosen_tl_targets = (main_tl_targets + [t for t in tl_targets if t[3] != main_role])[:8]

    tl_results = []
    if worker_timelines is not None:
        # En Modo Worker, el Worker ya nos entregó los resúmenes de Timeline cacheados en D1
        for mid_s, m_pid, o_pid, r_lbl, m_tid, pid_map in chosen_tl_targets:
            tsum = worker_timelines.get(mid_s)
            if not isinstance(tsum, dict):
                continue
            g15 = tsum.get("gold15") or {}
            gd15 = None
            if o_pid is not None and str(m_pid) in g15 and str(o_pid) in g15:
                gd15 = int(g15[str(m_pid)]) - int(g15[str(o_pid)])
            d_info = (tsum.get("deathsByPid") or {}).get(str(m_pid)) or {}
            has_split = "mid" in d_info or "late25" in d_info or "durationMin" in tsum
            dur_min = int(tsum.get("durationMin", 0) or 0)
            ev_pid = (tsum.get("eventsByPid") or {}).get(str(m_pid))
            death_pts = None
            kill_pts = None
            if isinstance(ev_pid, dict):
                death_pts = [
                    {
                        "x": int(e.get("x", 0)),
                        "y": int(e.get("y", 0)),
                        "min": _fmt_mmss(int(e.get("s", 0) or 0)),
                        "phase": str(e.get("p") or "mid"),
                        "opp": pid_map.get(int(e.get("o") or 0), "Torre/Súbdito" if not e.get("o") else "Rival"),
                        "zone": classify_sr_zone(float(e.get("x", 0)), float(e.get("y", 0)), m_tid),
                    }
                    for e in (ev_pid.get("d") or [])
                ]
                kill_pts = [
                    {
                        "x": int(e.get("x", 0)),
                        "y": int(e.get("y", 0)),
                        "min": _fmt_mmss(int(e.get("s", 0) or 0)),
                        "phase": str(e.get("p") or "mid"),
                        "opp": pid_map.get(int(e.get("o") or 0), "Rival"),
                        "zone": classify_sr_zone(float(e.get("x", 0)), float(e.get("y", 0)), m_tid),
                    }
                    for e in (ev_pid.get("k") or [])
                ]
            tl_results.append({
                "match_id": mid_s,
                "gd15": gd15,
                "early_deaths": int(d_info.get("early", 0) or 0),
                "mid_deaths": int(d_info.get("mid", 0) or 0),
                "late25_deaths": int(d_info.get("late25", 0) or 0),
                "late_deaths": int(d_info.get("late", 0) or 0),
                "solo_deaths": int(d_info.get("solo", 0) or 0),
                "deaths": death_pts,
                "kills": kill_pts,
                "has_split": bool(has_split),
                "reached_25": dur_min >= 25 if has_split else False,
                "role": r_lbl,
            })
    elif chosen_tl_targets:
        with ThreadPoolExecutor(max_workers=4) as pool:
            tl_results = [r for r in pool.map(_fetch_tl, chosen_tl_targets) if r]

    # Adjuntar mapa por partida (muertes + kills) al detail_snapshot de cada partida antes de importar a historial
    tl_by_mid = {str(r.get("match_id") or ""): r for r in tl_results if r.get("match_id")}
    sr_map_url = f"https://ddragon.leagueoflegends.com/cdn/{dd_ver}/img/map/map11.png"
    for h_ent in history_import_rows:
        h_mid = str(h_ent.get("Match_ID") or "")
        tl_m = tl_by_mid.get(h_mid)
        if tl_m and isinstance(tl_m.get("deaths"), list) and isinstance(h_ent.get("detail_snapshot"), dict):
            h_ent["detail_snapshot"]["match_map"] = {
                "map_url": sr_map_url,
                "deaths": tl_m["deaths"],
                "kills": tl_m.get("kills") or [],
            }

    # Filtrar métricas por rol principal si tiene >= 3 partidas (evita que Support distorsione CS@10 de ADC)
    rm_main = role_metrics.get(main_role)
    use_role_filter = bool(rm_main and rm_main["games"] >= 3)
    if use_role_filter:
        rg = rm_main["games"]
        avg_cs10 = round(rm_main["cs10_sum"] / rm_main["cs10_cnt"], 1) if rm_main["cs10_cnt"] > 0 else round((rm_main["cs_min_sum"] / rg) * 9.2, 1)
        avg_plates = round(rm_main["plates_sum"] / rg, 1)
        avg_turret_dmg = int(round(rm_main["turret_dmg_sum"] / rg))
        avg_dmg_sh = rm_main["dmg_share_sum"] / rg
        avg_gold_sh = max(1.0, rm_main["gold_share_sum"] / rg)
        avg_vis_v = rm_main["vis_sum"] / rg
        avg_kp_v = rm_main["kp_sum"] / rg
        avg_assists_role = round(rm_main["a_sum"] / rg, 1)
        d_fallback = rm_main["d_sum"] / rg
        role_basis = f"{rg}p en {main_role}"
    else:
        avg_cs10 = round(cs10_sum / cs10_cnt, 1) if cs10_cnt > 0 else round((cs_min_sum / total_g) * 9.2, 1)
        avg_plates = round(plates_sum / total_g, 1)
        avg_turret_dmg = int(round(turret_dmg_sum / total_g))
        avg_dmg_sh = dmg_share_sum / total_g
        avg_gold_sh = max(1.0, gold_share_sum / total_g)
        avg_vis_v = vis_sum / total_g
        avg_kp_v = kp_sum / total_g
        avg_assists_role = round(a_sum / total_g, 1)
        d_fallback = d_sum / total_g
        role_basis = f"{total_g}p totales"

    tl_role = [r for r in tl_results if r.get("role") == main_role]
    tl_use = tl_role if len(tl_role) >= 3 else tl_results
    tl_n = len(tl_use)
    gd15_vals = [r["gd15"] for r in tl_use if r.get("gd15") is not None]
    avg_gd15 = int(round(sum(gd15_vals) / len(gd15_vals))) if gd15_vals else 0
    avg_early_d = round(sum(r["early_deaths"] for r in tl_use) / tl_n, 1) if tl_n > 0 else round(d_fallback * 0.42, 1)
    avg_late_d = round(sum(r["late_deaths"] for r in tl_use) / tl_n, 1) if tl_n > 0 else round(d_fallback * 0.58, 1)
    avg_solo_d = round(sum(r["solo_deaths"] for r in tl_use) / tl_n, 1) if tl_n > 0 else 0.0
    tl_split = [r for r in tl_use if r.get("has_split")]
    tl_25 = [r for r in tl_split if r.get("reached_25")]
    avg_mid_d = round(sum(r.get("mid_deaths", 0) for r in tl_split) / len(tl_split), 1) if len(tl_split) >= 2 else None
    avg_late25_d = round(sum(r.get("late25_deaths", 0) for r in tl_25) / len(tl_25), 1) if len(tl_25) >= 2 else None
    dmg_gold_ratio = round(avg_dmg_sh / avg_gold_sh, 2)

    # 5) Benchmarks por rango actual vs siguiente rango (calibrado por rol: Carrilero / Jungla / Support)
    active_rank_str = (flex_rank_label or rank_label) if is_flex else rank_label
    bm = _build_rank_benchmarks(active_rank_str, main_role)
    b_nxt = bm["nxt"]

    def _cl100(v: float) -> int:
        return max(12, min(99, int(round(v))))

    is_sup_main = main_role == "Support"
    # Micro Score (0-100) calibrado contra la meta del siguiente rango
    gd_pts = 62.0 + ((avg_gd15 - b_nxt["gd15"]) / 28.0)
    ed_pts = 86.0 - max(0.0, avg_early_d - b_nxt["early_deaths"]) * 24.0 + max(0.0, b_nxt["early_deaths"] - avg_early_d) * 10.0
    sd_pts = 86.0 - max(0.0, avg_solo_d - b_nxt["solo_deaths"]) * 26.0 + max(0.0, b_nxt["solo_deaths"] - avg_solo_d) * 10.0
    if is_sup_main:
        as_pts = min(100.0, (avg_assists_role / max(8.0, b_nxt["assists"])) * 84.0)
        micro_score = _cl100(gd_pts * 0.25 + ed_pts * 0.35 + sd_pts * 0.18 + as_pts * 0.22)
    else:
        cs10_pts = min(100.0, (avg_cs10 / max(40.0, b_nxt["cs10"])) * 85.0)
        micro_score = _cl100(cs10_pts * 0.38 + gd_pts * 0.26 + ed_pts * 0.24 + sd_pts * 0.12)

    # Macro Score (0-100) calibrado contra la meta del siguiente rango
    ld_pts = 86.0 - max(0.0, avg_late_d - b_nxt["late_deaths"]) * 18.0 + max(0.0, b_nxt["late_deaths"] - avg_late_d) * 8.0
    vis_pts = min(100.0, (avg_vis_v / max(15.0, b_nxt["vision"])) * 84.0)
    if is_sup_main:
        kp_pts = min(100.0, (avg_kp_v / max(45.0, b_nxt["kp"])) * 85.0)
        macro_score = _cl100(ld_pts * 0.36 + vis_pts * 0.34 + kp_pts * 0.30)
    else:
        conv_pts = min(100.0, (dmg_gold_ratio / max(0.8, b_nxt["dmg_gold_ratio"])) * 84.0)
        tur_pts = min(100.0, (avg_turret_dmg / max(1500.0, b_nxt["turret_dmg"])) * 82.0)
        macro_score = _cl100(ld_pts * 0.38 + conv_pts * 0.30 + tur_pts * 0.17 + vis_pts * 0.15)

    stage_plan = build_stage_improvement_plan(
        main_role=main_role,
        bm=bm,
        cs10=avg_cs10,
        gd15=avg_gd15,
        early_deaths=avg_early_d,
        solo_deaths=avg_solo_d,
        mid_deaths=avg_mid_d,
        late25_deaths=avg_late25_d,
        late_deaths=avg_late_d,
        role_assists=avg_assists_role,
        turret_dmg=avg_turret_dmg,
        dmg_gold_ratio=dmg_gold_ratio,
        role_vision=round(avg_vis_v, 1),
        role_kp=round(avg_kp_v, 1),
        avg_pinks=round(pinks_sum / total_g, 1),
        late25_games=len(tl_25),
    )

    # Alinear el Veredicto del Coach estrictamente con el Plan de Mejora por Etapa (cero contradicción)
    priority_stages = [c for c in stage_plan if c.get("status") == "priority"]
    top_focus_card = next((c for c in stage_plan if c.get("is_top_focus")), None)

    if priority_stages:
        fc = top_focus_card if (top_focus_card and top_focus_card.get("status") == "priority") else priority_stages[0]
        raw_st = str(fc.get("stage", "")).lstrip("🌅☀️🌙 ").strip()
        stage_clean = raw_st.split("(", 1)[0].strip() or "la partida"
        focus_tag = f"Foco #1: {stage_clean} · {fc['title']}"
        first_action = (fc.get("actions") or [""])[0]
        verdict = (
            f"Tu foco #1 en {main_role} ({bm['tier_summary']}) está en {stage_clean}: "
            f"{fc['title']} ({fc['metric_line']}). {first_action}"
        ).strip()
    elif micro_score + 7 < macro_score:
        focus_tag = "Prioridad: Micro / Fase de Líneas (0–14m)"
        verdict = (
            f"En {main_role} ({bm['tier_summary']}), tu punto más débil está en el Early Game ({micro_score}/100 vs {macro_score}/100 en Macro). "
            f"Llevas {avg_early_d} muertes antes del min 14 (meta {bm['nxt_label']}: ≤{b_nxt['early_deaths']}) y GD@15 de {'+' if avg_gd15 >= 0 else ''}{avg_gd15}g"
            + (f" ({avg_cs10} CS@10 vs meta {b_nxt['cs10']})." if not is_sup_main else ".")
        )
    elif macro_score + 7 < micro_score:
        focus_tag = "Prioridad: Macro / Mid-Late Game (14m+)"
        verdict = (
            f"En {main_role} ({bm['tier_summary']}), sales mejor de línea ({micro_score}/100) pero pierdes ventaja en Mid/Late ({macro_score}/100). "
            f"Promedio de {avg_late_d} muertes tras el min 14 (meta {bm['nxt_label']}: ≤{b_nxt['late_deaths']}); cuida tu posicionamiento antes de objetivos."
        )
    elif micro_score < 60 and macro_score < 60:
        focus_tag = "Prioridad: Supervivencia en Ambas Fases"
        verdict = (
            f"Ambas fases están por debajo de 60 ({micro_score} Micro · {macro_score} Macro) frente a la meta de {bm['nxt_label']}. "
            f"Reducir muertes ({avg_early_d} Early · {avg_late_d} Mid/Late) te dará el salto más rápido de PL."
        )
    else:
        focus_tag = "Perfil Equilibrado · Micro & Macro Sólidos"
        verdict = (
            f"Buen balance en {main_role} ({micro_score}/100 Micro · {macro_score}/100 Macro). "
            f"Para consolidar en {bm['nxt_label']}, empuja tu GD@15 ({'+' if avg_gd15 >= 0 else ''}{avg_gd15}g) y convierte peleas en torres."
        )

    death_heatmap = build_death_heatmap_summary(tl_use, main_role, dd_ver)

    micro_macro = {
        "micro_score": micro_score,
        "macro_score": macro_score,
        "cs10": avg_cs10,
        "gd15": avg_gd15,
        "early_deaths": avg_early_d,
        "mid_deaths": avg_mid_d,
        "late25_deaths": avg_late25_d,
        "late_deaths": avg_late_d,
        "solo_deaths": avg_solo_d,
        "plates": avg_plates,
        "role_assists": avg_assists_role,
        "turret_dmg": avg_turret_dmg,
        "dmg_gold_ratio": dmg_gold_ratio,
        "role_vision": round(avg_vis_v, 1),
        "role_kp": round(avg_kp_v, 1),
        "role_basis": role_basis,
        "main_role": main_role,
        "benchmarks": bm,
        "focus_tag": focus_tag,
        "verdict": verdict,
        "stage_plan": stage_plan,
        "death_heatmap": death_heatmap,
        "tl_games": tl_n,
        "late25_games": len(tl_25),
        "is_sup": is_sup_main,
    }

    # Importar automáticamente las partidas reales a historial.csv (por Match_ID, sin duplicar)
    try:
        from history import import_matches_to_history
        import_matches_to_history(history_import_rows, queue_label=("Flexible" if is_flex else "Solo/Dúo"))
    except Exception:
        pass

    sorted_roles = sorted(role_counts.items(), key=lambda x: (-x[1], x[0]))
    secondary_role = sorted_roles[1][0] if (len(sorted_roles) >= 2 and sorted_roles[1][1] >= 2) else None
    secondary_role_games = int(sorted_roles[1][1]) if secondary_role else 0

    rm_main = role_metrics.get(main_role) or {}
    rm_g = int(rm_main.get("games", 0) or 0)
    role_gpi_metrics = None
    if rm_g >= 3:
        rm_d = float(rm_main.get("d_sum", 0.0))
        role_gpi_metrics = {
            "role": main_role,
            "games": rm_g,
            "wr_pct": round((int(rm_main.get("wins", 0)) / rm_g) * 100.0, 1),
            "kda": round((float(rm_main.get("k_sum", 0.0)) + float(rm_main.get("a_sum", 0.0))) / max(1.0, rm_d), 2),
            "avg_kills": round(float(rm_main.get("k_sum", 0.0)) / rm_g, 1),
            "avg_deaths": round(rm_d / rm_g, 1),
            "avg_assists": round(float(rm_main.get("a_sum", 0.0)) / rm_g, 1),
            "avg_cs_min": round(float(rm_main.get("cs_min_sum", 0.0)) / rm_g, 1),
            "avg_vision": round(float(rm_main.get("vis_sum", 0.0)) / rm_g, 1),
            "vspm": round(float(rm_main.get("vspm_sum", 0.0)) / rm_g, 2),
            "avg_pinks": round(float(rm_main.get("pinks_sum", 0.0)) / rm_g, 1),
            "avg_kp": round(float(rm_main.get("kp_sum", 0.0)) / rm_g, 1),
            "avg_dmg_share": round(float(rm_main.get("dmg_share_sum", 0.0)) / rm_g, 1),
            "avg_gold_share": round(float(rm_main.get("gold_share_sum", 0.0)) / rm_g, 1),
            "avg_dpm": int(round(float(rm_main.get("dpm_sum", 0.0)) / rm_g)),
            "avg_gpm": int(round(float(rm_main.get("gpm_sum", 0.0)) / rm_g)),
            "avg_dur_min": round(float(rm_main.get("dur_sum", 0.0)) / rm_g, 1),
        }

    _role_es_map = {"Top": "TOP", "Jungla": "JUNGLA", "Mid": "MID", "ADC": "ADC", "Support": "SOPORTE"}
    use_rgm = role_gpi_metrics is not None
    return {
        "ok": True,
        "role_gpi_metrics": role_gpi_metrics,
        "role_filtered": use_rgm,
        "role_games": rm_g if use_rgm else total_g,
        "role_filter_label": (
            f"Solo partidas de {_role_es_map.get(main_role, main_role.upper())} ({rm_g}p)"
            if use_rgm
            else "Muestra mixta (pocas partidas por rol)"
        ),
        "source": "riot_api",
        "riot_id": canonical_id,
        "profile_icon": profile_icon_url,
        "summoner_level": summoner_level,
        "rank_label": rank_label,
        "ranked_record": ranked_record,
        "flex_rank_label": flex_rank_label,
        "flex_record": flex_record,
        "lp_progress": lp_progress,
        "roles_breakdown": roles_breakdown,
        "played_with": played_with[:5],
        "micro_macro": micro_macro,
        "queue_analyzed": queue_label,
        "games_analyzed": total_g,
        "partial": bool(is_partial_response),
        "expected_matches": int(expected_matches_count or total_g),
        "recent_wr": role_gpi_metrics["wr_pct"] if use_rgm else round((wins / total_g) * 100.0, 1),
        "main_role": main_role,
        "primary_role": main_role,
        "secondary_role": secondary_role,
        "secondary_role_games": secondary_role_games,
        "role_counts": role_counts,
        "avg_kills": role_gpi_metrics["avg_kills"] if use_rgm else round(k_sum / total_g, 1),
        "avg_deaths": role_gpi_metrics["avg_deaths"] if use_rgm else round(d_sum / total_g, 1),
        "avg_assists": role_gpi_metrics["avg_assists"] if use_rgm else round(a_sum / total_g, 1),
        "avg_cs_min": role_gpi_metrics["avg_cs_min"] if use_rgm else round(cs_min_sum / total_g, 1),
        "avg_pinks": role_gpi_metrics["avg_pinks"] if use_rgm else round(pinks_sum / total_g, 1),
        "avg_vision_score": role_gpi_metrics["avg_vision"] if use_rgm else round(vis_sum / total_g, 1),
        "avg_dmg_share": role_gpi_metrics["avg_dmg_share"] if use_rgm else round(dmg_share_sum / total_g, 1),
        "avg_gold_share": role_gpi_metrics["avg_gold_share"] if use_rgm else round(gold_share_sum / total_g, 1),
        "avg_dpm": role_gpi_metrics["avg_dpm"] if use_rgm else int(round(dpm_sum / total_g)),
        "avg_gpm": role_gpi_metrics["avg_gpm"] if use_rgm else int(round(gpm_sum / total_g)),
        "avg_kp": role_gpi_metrics["avg_kp"] if use_rgm else round(kp_sum / total_g, 1),
        "hot_champs": hot_champs,
        "cold_champs": cold_champs,
        "champions": champions[:8],
    }


def _has_valid_core_kpis(prof: dict | None) -> bool:
    """Devuelve True si al menos uno de los 4 KPIs core (daño%, oro%, DPM, GPM) tiene valor numérico real > 0."""
    if not isinstance(prof, dict):
        return False
    kpis = prof.get("kpis") if isinstance(prof.get("kpis"), dict) else {}
    vals = [
        prof.get("avg_dmg_share"),
        prof.get("avg_gold_share"),
        prof.get("avg_dpm"),
        prof.get("avg_gpm"),
        kpis.get("damage_share"),
        kpis.get("dmg_share"),
        kpis.get("gold_share"),
        kpis.get("dpm"),
        kpis.get("gpm"),
    ]
    for v in vals:
        if v is None or v == "" or v == "--":
            continue
        try:
            if float(v) > 0:
                return True
        except Exception:
            continue
    return False


def is_partial_or_degraded_profile(new_analysis: dict | None, prev_analysis: dict | None) -> tuple[bool, str]:
    """
    Detecta si un análisis de perfil recién recibido está incompleto/degradado (por HTTP 429/timeout de Riot)
    para evitar sobrescribir un profile_analysis*.json válido previo de la misma cuenta.
    """
    if not isinstance(new_analysis, dict) or not new_analysis.get("ok"):
        return True, "Respuesta inválida de Riot API."

    if bool(new_analysis.get("partial")):
        return True, "Respuesta parcial de Riot API — conservando tu último análisis completo."

    new_games = int(new_analysis.get("games_analyzed") or 0)
    expected = int(new_analysis.get("expected_matches") or 0)
    if expected >= 12 and new_games < 12:
        return True, "Respuesta parcial de Riot API — conservando tu último análisis completo."

    if not _has_valid_core_kpis(new_analysis):
        return True, "Respuesta parcial de Riot API (KPIs incompletos) — conservando tu último análisis completo."

    # Comparar contra el análisis previo SOLO si pertenece exactamente a la misma cuenta
    if isinstance(prev_analysis, dict) and prev_analysis.get("ok", True):
        prev_id = str(prev_analysis.get("riot_id") or "").strip().lower()
        new_id = str(new_analysis.get("riot_id") or "").strip().lower()
        same_account = bool(prev_id and new_id and prev_id == new_id)
        prev_games = int(prev_analysis.get("games_analyzed") or 0)
        if same_account and prev_games >= 12 and _has_valid_core_kpis(prev_analysis):
            if new_games < max(12, int(prev_games * 0.65)):
                return True, "Respuesta parcial de Riot API — conservando tu último análisis completo."

    return False, ""


_scout_lock = threading.Lock()
_scout_cache: dict[str, dict[str, dict]] = {}
_scout_in_flight: set[str] = set()


def get_cached_scouting(match_sig: str) -> dict[str, dict]:
    with _scout_lock:
        return dict(_scout_cache.get(match_sig, {}))


def detect_premade_groups(recent_ids_by_player: dict[str, list[str]], min_shared: int = 2) -> dict[str, dict]:
    """
    Agrupa jugadores que comparten >= min_shared matchIds idénticos en sus últimas 10 partidas.
    Devuelve {player_name: {"premade_group": 1..N, "premade_size": k, "premade_shared": m}}.
    """
    names = list(recent_ids_by_player.keys())
    adj: dict[str, set[str]] = {n: set() for n in names}
    shared_max: dict[str, int] = {}
    for i in range(len(names)):
        a = names[i]
        set_a = {str(x).strip() for x in (recent_ids_by_player.get(a) or []) if x}
        if len(set_a) < min_shared:
            continue
        for j in range(i + 1, len(names)):
            b = names[j]
            set_b = {str(x).strip() for x in (recent_ids_by_player.get(b) or []) if x}
            common = len(set_a & set_b)
            if common >= min_shared:
                adj[a].add(b)
                adj[b].add(a)
                shared_max[a] = max(shared_max.get(a, 0), common)
                shared_max[b] = max(shared_max.get(b, 0), common)
    visited: set[str] = set()
    out: dict[str, dict] = {}
    gid = 0
    for n in names:
        if n in visited or not adj[n]:
            continue
        gid += 1
        stack = [n]
        comp: list[str] = []
        while stack:
            cur = stack.pop()
            if cur in visited:
                continue
            visited.add(cur)
            comp.append(cur)
            for nb in adj[cur]:
                if nb not in visited:
                    stack.append(nb)
        if len(comp) >= 2:
            for m in comp:
                out[m] = {
                    "premade_group": gid,
                    "premade_size": len(comp),
                    "premade_shared": shared_max.get(m, min_shared),
                }
    return out


def scout_enemies_async(enemies: list[dict], region: str, api_key: str, match_sig: str):
    """
    Consulta en segundo plano (1 sola vez por partida) el rango real y winrate de los 5 enemigos
    usando el Cloudflare Worker (si WORKER_URL está configurado) o Riot API directa.
    """
    import config
    worker_url = getattr(config, "WORKER_URL", "").strip().rstrip("/")
    key = (api_key or "").strip()
    if (not worker_url and not key) or not match_sig or not enemies:
        return
    with _scout_lock:
        if match_sig in _scout_cache or match_sig in _scout_in_flight:
            return
        _scout_in_flight.add(match_sig)

    reg = (region or "LAS").strip().upper()
    plat_host = PLATFORM_HOSTS.get(reg, "la2.api.riotgames.com")
    reg_host = REGIONAL_HOSTS.get(reg, "americas.api.riotgames.com")
    # Respetar privacidad de Modo Streamer e ignorar Bots sin llamar a Account-V1
    targets = [
        str(e.get("name", "")).strip()
        for e in enemies
        if not e.get("is_bot")
        and not e.get("is_streamer_mode")
        and "#" in str(e.get("name", ""))
    ]

    def _worker():
        result_map: dict[str, dict] = {}
        try:
            if worker_url and targets:
                resp = requests.post(
                    f"{worker_url}/v1/scout",
                    json={"region": reg, "riot_ids": targets[:5]},
                    headers=_worker_headers(),
                    timeout=18.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data.get("results"), dict):
                        result_map = data["results"]
                return
            recent_matches_by_id: dict[str, list[str]] = {}
            for riot_id in targets[:5]:
                gname, tag = [p.strip() for p in riot_id.split("#", 1)]
                if not gname or not tag:
                    continue
                acc_url = (
                    f"https://{reg_host}/riot/account/v1/accounts/by-riot-id/"
                    f"{quote(gname, safe='')}/{quote(tag, safe='')}"
                )
                st, acc = _riot_get(acc_url, key, timeout=6.0)
                if st in (401, 403):
                    break  # Clave expirada -> detener sin spamear
                if st != 200 or not isinstance(acc, dict) or not acc.get("puuid"):
                    continue
                puuid = acc["puuid"]
                time.sleep(0.12)

                st_lg, entries = _riot_get(
                    f"https://{plat_host}/lol/league/v4/entries/by-puuid/{puuid}", key, timeout=6.0
                )
                if st_lg != 200 or not isinstance(entries, list):
                    continue

                solo = next((e for e in entries if e.get("queueType") == "RANKED_SOLO_5x5"), None)
                if not solo and entries:
                    solo = entries[0]
                if solo:
                    tier_raw = str(solo.get("tier", "")).upper()
                    tier_es = TIER_ES.get(tier_raw, tier_raw.title())
                    div = str(solo.get("rank", "")).strip()
                    w = int(solo.get("wins", 0) or 0)
                    l = int(solo.get("losses", 0) or 0)
                    tot = w + l
                    wr = round((w / tot) * 100.0) if tot > 0 else 0
                    tag_lbl = None
                    tag_type = None
                    if tot >= 15 and wr >= 56:
                        tag_lbl = "🔥 Peligro"
                        tag_type = "bad"
                    elif tot >= 15 and wr <= 46:
                        tag_lbl = "🎯 Punto débil"
                        tag_type = "good"
                    result_map[riot_id] = {
                        "rank": f"{tier_es} {div}".strip(),
                        "tier": tier_raw.lower(),
                        "wr": wr,
                        "games": tot,
                        "tag": tag_lbl,
                        "tag_type": tag_type,
                    }
                else:
                    result_map[riot_id] = {
                        "rank": "Sin rango",
                        "tier": "unranked",
                        "wr": None,
                        "games": 0,
                        "tag": None,
                        "tag_type": None,
                    }
                time.sleep(0.12)
                st_ids, m_ids = _riot_get(
                    f"https://{reg_host}/lol/match/v5/matches/by-puuid/{puuid}/ids?count=10",
                    key,
                    timeout=5.0,
                )
                if st_ids == 200 and isinstance(m_ids, list):
                    recent_matches_by_id[riot_id] = [str(x) for x in m_ids[:10]]
                time.sleep(0.12)
            if len(recent_matches_by_id) >= 2:
                pm_map = detect_premade_groups(recent_matches_by_id, min_shared=2)
                for rid, pm_info in pm_map.items():
                    if rid in result_map:
                        result_map[rid].update(pm_info)
        except Exception:
            pass
        finally:
            with _scout_lock:
                _scout_cache[match_sig] = result_map
                if len(_scout_cache) > 10:
                    for old_k in list(_scout_cache.keys())[:-10]:
                        _scout_cache.pop(old_k, None)
                _scout_in_flight.discard(match_sig)

    threading.Thread(target=_worker, daemon=True).start()


def _sanitize_ally_scout_entry(raw: dict) -> dict:
    """Regla anti-tilt para aliados: solo rango, premade y WR neutral (para tooltip); JAMÁS Peligro ni Punto débil."""
    return {
        "rank": raw.get("rank") or "Sin rango",
        "tier": raw.get("tier") or "unranked",
        "wr": raw.get("wr"),
        "games": int(raw.get("games", 0) or 0),
        "tag": None,
        "tag_type": None,
        **(
            {
                "premade_group": raw["premade_group"],
                "premade_size": raw.get("premade_size", 2),
                "premade_shared": raw.get("premade_shared", 2),
            }
            if raw.get("premade_group")
            else {}
        ),
    }


def scout_allies_async(
    allies: list[dict],
    region: str,
    api_key: str,
    ally_sig: str,
    wait_for_sig: str | None = None,
):
    """
    Scouting escalonado anti-429 de los 4 aliados (excluye 'me', bots y Modo Streamer):
    espera a que termine el scouting enemigo + 2.5s de pausa antes de consultar /v1/scout o Riot API.
    """
    import config
    worker_url = getattr(config, "WORKER_URL", "").strip().rstrip("/")
    key = (api_key or "").strip()
    if (not worker_url and not key) or not ally_sig or not allies:
        return
    with _scout_lock:
        if ally_sig in _scout_cache or ally_sig in _scout_in_flight:
            return
        _scout_in_flight.add(ally_sig)

    reg = (region or "LAS").strip().upper()
    plat_host = PLATFORM_HOSTS.get(reg, "la2.api.riotgames.com")
    reg_host = REGIONAL_HOSTS.get(reg, "americas.api.riotgames.com")
    # Respetar privacidad de Modo Streamer, excluir 'me' e ignorar Bots (0 llamadas Account-V1)
    targets = [
        str(a.get("name", "")).strip()
        for a in allies
        if not a.get("is_me")
        and not a.get("is_bot")
        and not a.get("is_streamer_mode")
        and "#" in str(a.get("name", ""))
    ]

    def _worker():
        result_map: dict[str, dict] = {}
        try:
            if not targets:
                return
            # Escalonado anti-429: esperar a que termine el scouting de los 5 rivales + 2.5s
            if wait_for_sig:
                for _ in range(30):
                    with _scout_lock:
                        still_running = wait_for_sig in _scout_in_flight
                    if not still_running:
                        break
                    time.sleep(0.5)
                time.sleep(2.5)

            if worker_url:
                resp = requests.post(
                    f"{worker_url}/v1/scout",
                    json={"region": reg, "riot_ids": targets[:4]},
                    headers=_worker_headers(),
                    timeout=18.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    raw_res = data.get("results")
                    if isinstance(raw_res, dict):
                        for rid, info in raw_res.items():
                            if isinstance(info, dict):
                                result_map[rid] = _sanitize_ally_scout_entry(info)
                return

            recent_matches_by_id: dict[str, list[str]] = {}
            for riot_id in targets[:4]:
                gname, tag = [p.strip() for p in riot_id.split("#", 1)]
                if not gname or not tag:
                    continue
                acc_url = (
                    f"https://{reg_host}/riot/account/v1/accounts/by-riot-id/"
                    f"{quote(gname, safe='')}/{quote(tag, safe='')}"
                )
                st, acc = _riot_get(acc_url, key, timeout=6.0)
                if st in (401, 403):
                    break
                if st != 200 or not isinstance(acc, dict) or not acc.get("puuid"):
                    continue
                puuid = acc["puuid"]
                time.sleep(0.20)

                st_lg, entries = _riot_get(
                    f"https://{plat_host}/lol/league/v4/entries/by-puuid/{puuid}", key, timeout=6.0
                )
                if st_lg != 200 or not isinstance(entries, list):
                    continue
                solo = next((e for e in entries if e.get("queueType") == "RANKED_SOLO_5x5"), None)
                if not solo and entries:
                    solo = entries[0]
                if solo:
                    tier_raw = str(solo.get("tier", "")).upper()
                    tier_es = TIER_ES.get(tier_raw, tier_raw.title())
                    div = str(solo.get("rank", "")).strip()
                    w = int(solo.get("wins", 0) or 0)
                    l = int(solo.get("losses", 0) or 0)
                    tot = w + l
                    wr = round((w / tot) * 100.0) if tot > 0 else 0
                    result_map[riot_id] = _sanitize_ally_scout_entry({
                        "rank": f"{tier_es} {div}".strip(),
                        "tier": tier_raw.lower(),
                        "wr": wr,
                        "games": tot,
                    })
                else:
                    result_map[riot_id] = _sanitize_ally_scout_entry({
                        "rank": "Sin rango",
                        "tier": "unranked",
                        "wr": None,
                        "games": 0,
                    })
                time.sleep(0.20)
                st_ids, m_ids = _riot_get(
                    f"https://{reg_host}/lol/match/v5/matches/by-puuid/{puuid}/ids?count=10",
                    key,
                    timeout=5.0,
                )
                if st_ids == 200 and isinstance(m_ids, list):
                    recent_matches_by_id[riot_id] = [str(x) for x in m_ids[:10]]
                time.sleep(0.20)
            if len(recent_matches_by_id) >= 2:
                pm_map = detect_premade_groups(recent_matches_by_id, min_shared=2)
                for rid, pm_info in pm_map.items():
                    if rid in result_map:
                        result_map[rid].update(pm_info)
        except Exception:
            pass
        finally:
            with _scout_lock:
                _scout_cache[ally_sig] = result_map
                if len(_scout_cache) > 16:
                    for old_k in list(_scout_cache.keys())[:-16]:
                        _scout_cache.pop(old_k, None)
                _scout_in_flight.discard(ally_sig)

    threading.Thread(target=_worker, daemon=True).start()
