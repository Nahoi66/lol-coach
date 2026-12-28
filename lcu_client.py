import base64
import os
import re
import subprocess
import time
import urllib3
import requests
from config import COMMON_LOCKFILE_PATHS
from champion_data import get_champion_name, infer_role_from_champ

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_last_ps_fallback_ts = 0.0
_PS_FALLBACK_COOLDOWN_SEC = 15.0


def _find_lockfile_credentials() -> tuple[str, str] | None:
    """Busca el archivo lockfile oficial del cliente de LoL (100% solo lectura)."""
    for path in COMMON_LOCKFILE_PATHS:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    parts = f.read().strip().split(":")
                if len(parts) >= 4:
                    return parts[2], parts[3]  # port, password
            except Exception:
                continue

    # Respaldo: detectar ruta del cliente por proceso LeagueClientUx.exe si está en otro disco
    # Con CREATE_NO_WINDOW + cooldown de 15s para que JAMÁS parpadee una ventana CMD al jugar otros juegos
    global _last_ps_fallback_ts
    now = time.time()
    if now - _last_ps_fallback_ts < _PS_FALLBACK_COOLDOWN_SEC:
        return None
    _last_ps_fallback_ts = now
    try:
        cmd = [
            "powershell",
            "-NoProfile",
            "-WindowStyle",
            "Hidden",
            "-Command",
            "(Get-CimInstance Win32_Process -Filter \"name='LeagueClientUx.exe'\").CommandLine",
        ]
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        startupinfo = None
        if hasattr(subprocess, "STARTUPINFO"):
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = 0
        out = subprocess.check_output(
            cmd,
            text=True,
            timeout=3,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            startupinfo=startupinfo,
        )
        port_m = re.search(r"--app-port=(\d+)", out)
        tok_m = re.search(r"--remoting-auth-token=([\w-]+)", out)
        if port_m and tok_m:
            return port_m.group(1), tok_m.group(1)
    except Exception:
        pass

    return None


def _map_lcu_position(pos: str, champ_fallback: str = "") -> str:
    p = (pos or "").strip().lower()
    mapping = {
        "top": "Top",
        "jungle": "Jungla",
        "middle": "Mid",
        "bottom": "ADC",
        "utility": "Support",
    }
    if p in mapping:
        return mapping[p]
    if champ_fallback and champ_fallback != "Sin elegir":
        return infer_role_from_champ(champ_fallback, "")
    return "ADC"


def _find_direct_opponent(my_role_label: str, enemy_entries: list[dict]) -> str | None:
    """Identifica al probable rival directo de mi línea entre los picks enemigos revelados."""
    if not enemy_entries:
        return None
    # 1) Coincidencia exacta si LCU informa assignedPosition del enemigo
    for e in enemy_entries:
        if e.get("role") == my_role_label and e.get("champ") != "Sin elegir":
            return e["champ"]
    # 2) Inferencia por campeón enemigo
    for e in enemy_entries:
        c = e.get("champ", "")
        if c and c != "Sin elegir" and infer_role_from_champ(c, "") == my_role_label:
            return c
    return None


def poll_champ_select() -> dict | None:
    """
    Consulta en SOLO LECTURA /lol-champ-select/v1/session.
    Retorna None si el cliente no está abierto o no está en selección de campeones.
    """
    creds = _find_lockfile_credentials()
    if not creds:
        return None

    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}"}
    url = f"https://127.0.0.1:{port}/lol-champ-select/v1/session"

    try:
        resp = requests.get(url, headers=headers, verify=False, timeout=1.5)
        if resp.status_code != 200:
            return None
        session = resp.json()
    except Exception:
        return None

    local_cell = session.get("localPlayerCellId")
    my_team = session.get("myTeam", [])
    their_team = session.get("theirTeam", [])
    actions = session.get("actions", [])

    # Mapa auxiliar de picks/bans en progreso y detección de fase de BAN
    action_picks: dict[int, int] = {}
    my_champ_locked = False
    is_ban_phase = False
    my_ban_completed = False
    banned_ids: set[int] = set()

    bans_obj = session.get("bans", {}) or {}
    for cid in (bans_obj.get("myTeamBans", []) or []) + (bans_obj.get("theirTeamBans", []) or []):
        if cid and int(cid) > 0:
            banned_ids.add(int(cid))

    for group in actions:
        for act in group:
            atype = act.get("type")
            cid = int(act.get("championId", 0) or 0)
            if atype == "pick" and cid > 0:
                action_picks[act.get("actorCellId")] = cid
                if act.get("actorCellId") == local_cell and act.get("completed") is True:
                    my_champ_locked = True
            elif atype == "ban":
                if act.get("completed") is True and cid > 0:
                    banned_ids.add(cid)
                    if act.get("actorCellId") == local_cell:
                        my_ban_completed = True
                elif act.get("isInProgress") is True:
                    is_ban_phase = True

    my_champ = "Sin elegir"
    my_role = ""
    allies = []
    ally_hovers = []
    for p in my_team:
        cid = p.get("championId") or p.get("championPickIntent") or action_picks.get(p.get("cellId"), 0)
        cname = get_champion_name(cid)
        if p.get("cellId") == local_cell:
            my_champ = cname
            my_role = p.get("assignedPosition", "")
        elif cname != "Sin elegir":
            allies.append(cname)
            ally_hovers.append(cname)

    enemies = []
    enemy_entries = []
    for p in their_team:
        cid = p.get("championId") or action_picks.get(p.get("cellId"), 0)
        cname = get_champion_name(cid)
        if cname != "Sin elegir":
            enemies.append(cname)
            enemy_entries.append(
                {
                    "champ": cname,
                    "role": _map_lcu_position(p.get("assignedPosition", ""), cname),
                }
            )

    my_role_label = _map_lcu_position(my_role, my_champ)
    direct_opponent = _find_direct_opponent(my_role_label, enemy_entries)

    banned_champs = [
        get_champion_name(cid) for cid in banned_ids if get_champion_name(cid) != "Sin elegir"
    ]

    # Detectar si el lobby/cola actual es ARAM (banca de rerolls habilitada o cola ARAM) y queue_id real (420/440)
    queue_id = get_current_queue_id()
    is_aram = bool(session.get("benchEnabled", False)) or (queue_id in (450, 2400, 920))
    if not is_aram:
        try:
            qlabel = get_current_queue_label()
            if qlabel == "ARAM":
                is_aram = True
        except Exception:
            pass

    return {
        "in_champ_select": True,
        "is_aram": is_aram,
        "queue_id": queue_id,
        "game_mode": "ARAM" if is_aram else "CLASSIC",
        "is_ban_phase": is_ban_phase,
        "my_ban_completed": my_ban_completed,
        "my_champ": my_champ,
        "my_champ_locked": my_champ_locked,
        "my_role": my_role,
        "my_role_label": my_role_label,
        "direct_opponent": direct_opponent,
        "allies": allies,
        "ally_hovers": ally_hovers,
        "enemies": enemies,
        "banned_champs": banned_champs,
    }


def fetch_last_eog_result() -> str:
    """
    Lee en solo lectura /lol-end-of-game/v1/eog-stats-block al finalizar la partida
    para obtener Victoria ('V') o Derrota ('D') con 100% precisión.
    """
    creds = _find_lockfile_credentials()
    if not creds:
        return ""
    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}"}
    eog = _lcu_get(port, headers, "/lol-end-of-game/v1/eog-stats-block", timeout=2.0)
    if not isinstance(eog, dict):
        return ""
    local_player = eog.get("localPlayer") or {}
    stats = local_player.get("stats") or {}
    if stats.get("WIN") == 1 or local_player.get("win") is True:
        return "V"
    if stats.get("LOSE") == 1 or local_player.get("win") is False:
        return "D"
    return ""


def get_current_queue_id() -> int | None:
    """Lee en solo lectura /lol-gameflow/v1/session y devuelve el queueId numérico (420 Solo/Dúo, 440 Flexible, etc.)."""
    creds = _find_lockfile_credentials()
    if not creds:
        return None
    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}"}
    sess = _lcu_get(port, headers, "/lol-gameflow/v1/session", timeout=1.5)
    if not isinstance(sess, dict):
        return None
    q = (sess.get("gameData") or {}).get("queue") or {}
    qid = int(q.get("id", 0) or 0)
    return qid if qid > 0 else None


def get_current_queue_label() -> str | None:
    """
    Lee en solo lectura /lol-gameflow/v1/session para detectar la cola exacta:
      420 -> Solo/Dúo | 440 -> Flexible | 450/2400/920 -> ARAM | 400/430/490 -> Normal
    """
    creds = _find_lockfile_credentials()
    if not creds:
        return None
    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}"}
    sess = _lcu_get(port, headers, "/lol-gameflow/v1/session", timeout=1.5)
    if not isinstance(sess, dict):
        return None
    q = (sess.get("gameData") or {}).get("queue") or {}
    qid = int(q.get("id", 0) or 0)
    if qid == 420:
        return "Solo/Dúo"
    if qid == 440:
        return "Flexible"
    if qid in (450, 2400, 920):
        return "ARAM"
    if qid in (400, 430, 490):
        return "Normal"
    qtype = str(q.get("type", "") or "").upper()
    if "SOLO" in qtype:
        return "Solo/Dúo"
    if "FLEX" in qtype:
        return "Flexible"
    if "ARAM" in qtype or "KIWI" in qtype:
        return "ARAM"
    if "PRACTICE" in qtype or "CUSTOM" in qtype:
        return "Práctica"
    return None


def _lcu_get(port: str, headers: dict, path: str, timeout: float = 4.0) -> dict | list | None:
    try:
        resp = requests.get(f"https://127.0.0.1:{port}{path}", headers=headers, verify=False, timeout=timeout)
        if resp.status_code == 200:
            return resp.json()
    except Exception:
        pass
    return None


def _tier_es(tier: str) -> str:
    t = (tier or "").upper()
    mapping = {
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
    return mapping.get(t, "Sin clasificar")


def fetch_lcu_profile_analysis() -> dict:
    """
    Lee en SOLO LECTURA desde el cliente de LoL local (LCU API):
      - Riot ID del jugador conectado
      - Rango, LP y WR en Clasificatoria Solo/Dúo
      - Últimas 20 partidas (priorizando Solo/Dúo; respaldo Grieta si hay pocas)
    """
    creds = _find_lockfile_credentials()
    if not creds:
        return {"ok": False, "error": "Abre primero el cliente de League of Legends para analizar tu perfil."}

    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}"}

    summ = _lcu_get(port, headers, "/lol-summoner/v1/current-summoner") or {}
    game_name = str(summ.get("gameName") or summ.get("displayName") or "").strip()
    tag_line = str(summ.get("tagLine") or "").strip()
    puuid = str(summ.get("puuid") or "").strip()
    riot_id = f"{game_name}#{tag_line}" if (game_name and tag_line) else (game_name or "Jugador")

    ranked = _lcu_get(port, headers, "/lol-ranked/v1/current-ranked-stats") or {}
    qmap = ranked.get("queueMap", {}) if isinstance(ranked, dict) else {}
    solo = qmap.get("RANKED_SOLO_5x5", {}) if isinstance(qmap, dict) else {}
    tier_raw = str(solo.get("tier", "UNRANKED"))
    div_raw = str(solo.get("division", ""))
    lp = int(solo.get("leaguePoints", 0) or 0)
    r_wins = int(solo.get("wins", 0) or 0)
    r_losses = int(solo.get("losses", 0) or 0)
    r_total = r_wins + r_losses
    r_wr = round((r_wins / r_total) * 100.0, 1) if r_total > 0 else 0.0
    rank_label = (
        f"{_tier_es(tier_raw)} {div_raw} ({lp} LP)".strip()
        if tier_raw.upper() not in ("", "NONE", "UNRANKED")
        else "Sin clasificar"
    )

    mh = _lcu_get(port, headers, "/lol-match-history/v1/products/lol/current-summoner/matches?begIndex=0&endIndex=40", timeout=6.0) or {}
    raw_games = []
    if isinstance(mh, dict):
        games_obj = mh.get("games", {})
        if isinstance(games_obj, dict):
            raw_games = games_obj.get("games", []) or []
        elif isinstance(games_obj, list):
            raw_games = games_obj

    # Respaldo LCU por puuid directo si current-summoner/matches devolvió vacío
    if not raw_games and puuid:
        mh2 = _lcu_get(port, headers, f"/lol-match-history/v1/products/lol/{puuid}/matches?begIndex=0&endIndex=40", timeout=6.0) or {}
        if isinstance(mh2, dict):
            g2 = mh2.get("games", {})
            if isinstance(g2, dict):
                raw_games = g2.get("games", []) or []
            elif isinstance(g2, list):
                raw_games = g2

    # Priorizar Solo/Dúo (420); si hay menos de 5, incluir Grieta (Flex/Normal: 440, 400, 430, 490)
    solo_games = [g for g in raw_games if int(g.get("queueId", 0) or 0) == 420 and int(g.get("gameDuration", 0) or 0) >= 300]
    if len(solo_games) >= 5:
        selected = solo_games[:20]
        queue_label = "Clasificatoria Solo/Dúo"
    else:
        sr_games = [g for g in raw_games if int(g.get("queueId", 0) or 0) in (420, 440, 400, 430, 490) and int(g.get("gameDuration", 0) or 0) >= 300]
        selected = sr_games[:20] if sr_games else [g for g in raw_games if int(g.get("gameDuration", 0) or 0) >= 300][:20]
        queue_label = "Grieta del Invocador (Solo/Flex/Normal)" if sr_games else "Partidas recientes"

    if not selected:
        return {
            "ok": False,
            "error": "No se encontraron partidas recientes en el historial del cliente de LoL.",
        }

    total_g = 0
    wins = 0
    k_sum = d_sum = a_sum = pinks_sum = cs_min_sum = vis_sum = 0.0
    role_counts: dict[str, int] = {}
    role_cs_sums: dict[str, list[float]] = {}
    champ_map: dict[str, dict] = {}

    for g in selected:
        dur_sec = max(float(g.get("gameDuration", 0) or 0), 60.0)
        dur_min = dur_sec / 60.0
        parts = g.get("participants", []) or []
        if not parts:
            continue
        p = parts[0]
        st = p.get("stats", {}) or {}
        tl = p.get("timeline", {}) or {}

        cid = int(p.get("championId", 0) or 0)
        cname = get_champion_name(cid)
        if cname == "Sin elegir":
            continue

        win = bool(st.get("win", False))
        k = int(st.get("kills", 0) or 0)
        d = int(st.get("deaths", 0) or 0)
        a = int(st.get("assists", 0) or 0)
        cs = int(st.get("totalMinionsKilled", 0) or 0) + int(st.get("neutralMinionsKilled", 0) or 0)
        pinks = int(st.get("visionWardsBoughtInGame", 0) or 0)
        vis_score = float(st.get("visionScore", 0.0) or 0.0)
        cs_m = cs / dur_min

        lane_raw = str(tl.get("lane", "") or "").upper()
        role_raw = str(tl.get("role", "") or "").upper()
        if lane_raw == "BOTTOM":
            role_lbl = "Support" if "SUPPORT" in role_raw else "ADC"
        elif lane_raw == "MIDDLE":
            role_lbl = "Mid"
        elif lane_raw == "TOP":
            role_lbl = "Top"
        elif lane_raw == "JUNGLE":
            role_lbl = "Jungla"
        else:
            role_lbl = infer_role_from_champ(cname, "")

        total_g += 1
        if win:
            wins += 1
        k_sum += k
        d_sum += d
        a_sum += a
        pinks_sum += pinks
        vis_sum += vis_score
        cs_min_sum += cs_m
        role_counts[role_lbl] = role_counts.get(role_lbl, 0) + 1
        role_cs_sums.setdefault(role_lbl, []).append(cs_m)

        cm = champ_map.setdefault(
            cname,
            {"champ": cname, "games": 0, "wins": 0, "losses": 0, "k": 0, "d": 0, "a": 0, "cs_m_sum": 0.0, "pinks": 0, "roles": {}},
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
        cm["pinks"] += pinks

    if total_g == 0:
        return {"ok": False, "error": "No se pudieron leer estadísticas válidas de tus partidas recientes."}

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
                "games": n,
                "wins": cm["wins"],
                "losses": cm["losses"],
                "wr_pct": wr,
                "kda": kda,
                "avg_deaths": avg_d,
                "avg_cs": avg_cs,
                "tier": tier,
            }
        )

    champions.sort(key=lambda x: (-x["games"], -x["wr_pct"]))
    sorted_roles = sorted(role_counts.items(), key=lambda x: (-x[1], x[0]))
    main_role = sorted_roles[0][0] if sorted_roles else "ADC"
    secondary_role = sorted_roles[1][0] if (len(sorted_roles) >= 2 and sorted_roles[1][1] >= 2) else None
    secondary_role_games = int(sorted_roles[1][1]) if secondary_role else 0
    # Evitar que partidas aisladas de Support (0.8 CS/m) distorsionen el CS/m del rol principal
    main_role_cs_list = role_cs_sums.get(main_role, [])
    filtered_avg_cs = round(sum(main_role_cs_list) / len(main_role_cs_list), 1) if (main_role in ("ADC", "Mid", "Top") and main_role_cs_list) else round(cs_min_sum / total_g, 1)

    return {
        "ok": True,
        "riot_id": riot_id,
        "rank_label": rank_label,
        "ranked_record": f"{r_wins}V {r_losses}D ({r_wr}%)" if r_total > 0 else "Sin partidas Solo/Dúo",
        "queue_analyzed": queue_label,
        "games_analyzed": total_g,
        "recent_wr": round((wins / total_g) * 100.0, 1),
        "main_role": main_role,
        "primary_role": main_role,
        "secondary_role": secondary_role,
        "secondary_role_games": secondary_role_games,
        "role_counts": role_counts,
        "avg_kills": round(k_sum / total_g, 1),
        "avg_deaths": round(d_sum / total_g, 1),
        "avg_assists": round(a_sum / total_g, 1),
        "avg_cs_min": filtered_avg_cs,
        "avg_pinks": round(pinks_sum / total_g, 1),
        "avg_vision_score": round(vis_sum / total_g, 1),
        "hot_champs": hot_champs,
        "cold_champs": cold_champs,
        "champions": champions[:8],
    }


_TIER_ORDER = {
    "IRON": 0, "BRONZE": 1, "SILVER": 2, "GOLD": 3,
    "PLATINUM": 4, "EMERALD": 5, "DIAMOND": 6,
    "MASTER": 7, "GRANDMASTER": 7, "CHALLENGER": 7,
}
_DIV_ORDER = {"IV": 0, "III": 1, "II": 2, "I": 3}


def get_current_ranked_state(queue_label: str = "Solo/Dúo") -> dict | None:
    """
    Lee tier, división y LP exactos en Solo/Dúo o Flexible desde LCU.
    Calcula `abs_lp` lineal para que el delta de PL sea exacto incluso al subir/bajar de división.
    """
    creds = _find_lockfile_credentials()
    if not creds:
        return None
    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}"}
    ranked = _lcu_get(port, headers, "/lol-ranked/v1/current-ranked-stats", timeout=3.0) or {}
    qmap = ranked.get("queueMap", {}) if isinstance(ranked, dict) else {}
    q_key = "RANKED_FLEX_SR" if "flex" in (queue_label or "").lower() else "RANKED_SOLO_5x5"
    entry = qmap.get(q_key, {}) if isinstance(qmap, dict) else {}
    lp = entry.get("leaguePoints")
    if lp is None:
        return None
    tier = str(entry.get("tier", "") or "").upper()
    div = str(entry.get("division", "") or "").upper()
    lp_int = int(lp)
    if tier in ("MASTER", "GRANDMASTER", "CHALLENGER"):
        abs_lp = 7 * 400 + lp_int
    elif tier in _TIER_ORDER:
        abs_lp = _TIER_ORDER[tier] * 400 + _DIV_ORDER.get(div, 0) * 100 + lp_int
    else:
        abs_lp = lp_int
    return {"lp": lp_int, "tier": tier, "division": div, "abs_lp": abs_lp}


def get_current_ranked_lp(queue_label: str = "Solo/Dúo") -> int | None:
    """Lee los PL actuales en Solo/Dúo o Flexible desde LCU para calcular PL ganados/perdidos."""
    st = get_current_ranked_state(queue_label)
    return st["lp"] if st else None


def apply_rune_page_to_lcu(
    page_name: str,
    primary_style_id: int,
    sub_style_id: int,
    selected_perk_ids: list[int],
) -> dict:
    """
    Importa 1 página de runas en 1 clic al cliente oficial de LoL usando /lol-perks/v1/pages
    (mismo endpoint oficial usado por Blitz / Porofessor / U.GG).
    """
    creds = _find_lockfile_credentials()
    if not creds:
        return {"ok": False, "error": "Abre el cliente de League of Legends para aplicar runas."}

    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}
    base_url = f"https://127.0.0.1:{port}"

    try:
        pages_resp = requests.get(f"{base_url}/lol-perks/v1/pages", headers=headers, verify=False, timeout=3.0)
        pages = pages_resp.json() if pages_resp.status_code == 200 else []
        if not isinstance(pages, list):
            pages = []

        # Borrar página previa creada por EloForge (o la última editable si ya está lleno el cupo)
        editable = [p for p in pages if p.get("isDeletable") and p.get("isEditable")]
        target_del = next(
            (p for p in editable if str(p.get("name", "")).startswith("EloForge")),
            None,
        )
        if not target_del and editable:
            target_del = editable[-1]
        if target_del and target_del.get("id"):
            requests.delete(
                f"{base_url}/lol-perks/v1/pages/{target_del['id']}",
                headers=headers,
                verify=False,
                timeout=3.0,
            )

        payload = {
            "name": page_name[:32],
            "primaryStyleId": int(primary_style_id),
            "subStyleId": int(sub_style_id),
            "selectedPerkIds": [int(x) for x in selected_perk_ids],
            "current": True,
        }
        create_resp = requests.post(
            f"{base_url}/lol-perks/v1/pages",
            headers=headers,
            json=payload,
            verify=False,
            timeout=4.0,
        )
        if create_resp.status_code in (200, 201):
            return {"ok": True, "message": f"Página '{payload['name']}' aplicada en tu cliente de LoL."}
        return {"ok": False, "error": f"El cliente de LoL rechazó la página (HTTP {create_resp.status_code})."}
    except Exception as exc:
        return {"ok": False, "error": f"No se pudo comunicar con el cliente de LoL ({exc})."}


_SUMMONER_SPELL_IDS: dict[str, int] = {
    "destello": 4,
    "flash": 4,
    "curacion": 7,
    "curación": 7,
    "heal": 7,
    "barrera": 21,
    "barrier": 21,
    "extenuacion": 3,
    "extenuación": 3,
    "exhaust": 3,
    "limpiar": 1,
    "cleanse": 1,
    "prender": 14,
    "ignicion": 14,
    "ignición": 14,
    "ignite": 14,
    "teletransporte": 12,
    "teleport": 12,
    "tp": 12,
    "fantasmal": 6,
    "ghost": 6,
    "aplastar": 11,
    "smite": 11,
}


def resolve_summoner_spell_ids(hechizo_str: str, flash_key: str = "F") -> tuple[int, int] | None:
    """Convierte 'Destello + Barrera' en (spell1Id_D, spell2Id_F) respetando la tecla de Destello."""
    if not hechizo_str:
        return None
    parts = [p.strip().lower() for p in re.split(r"\+|/", str(hechizo_str)) if p.strip()]
    ids: list[int] = []
    for p in parts:
        sid = _SUMMONER_SPELL_IDS.get(p)
        if not sid:
            for k, v in _SUMMONER_SPELL_IDS.items():
                if k in p:
                    sid = v
                    break
        if sid and sid not in ids:
            ids.append(sid)
    if len(ids) < 2:
        return None
    fk = str(flash_key or "F").strip().upper()
    if 4 in ids[:2]:
        other = ids[1] if ids[0] == 4 else ids[0]
        return (4, other) if fk == "D" else (other, 4)
    return (ids[0], ids[1])


def apply_summoner_spells_to_lcu(hechizo_str: str, flash_key: str = "F") -> dict:
    """Aplica los 2 hechizos de invocador en 1 clic durante Champ Select respetando Destello en D o F."""
    resolved = resolve_summoner_spell_ids(hechizo_str, flash_key=flash_key)
    if not resolved:
        return {"ok": False, "error": f"No se pudieron resolver los hechizos '{hechizo_str}'."}

    creds = _find_lockfile_credentials()
    if not creds:
        return {"ok": False, "error": "Abre League of Legends y entra a Selección de Campeones para aplicar hechizos."}

    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}
    base_url = f"https://127.0.0.1:{port}"

    try:
        s1, s2 = resolved
        resp = requests.patch(
            f"{base_url}/lol-champ-select/v1/session/my-selection",
            headers=headers,
            json={"spell1Id": int(s1), "spell2Id": int(s2)},
            verify=False,
            timeout=3.0,
        )
        if resp.status_code in (200, 204):
            fk = "D" if str(flash_key).upper() == "D" else "F"
            return {"ok": True, "message": f"Hechizos aplicados ({hechizo_str} · Destello en {fk})."}
        if resp.status_code == 404:
            return {"ok": False, "error": "Solo se pueden aplicar hechizos cuando estás en Selección de Campeones."}
        return {"ok": False, "error": f"El cliente de LoL rechazó los hechizos (HTTP {resp.status_code})."}
    except Exception as exc:
        return {"ok": False, "error": f"No se pudo comunicar con el cliente de LoL ({exc})."}


ELOFORGE_ITEM_SET_UID = "eloforge-build-actual"
ELOFORGE_ITEM_SET_TITLE = "[EloForge] Build actual"


def apply_item_set_to_lcu(
    champ_name: str,
    boots_id: str | None,
    core_ids: list[str],
    sit_ids: list[str],
) -> dict:
    """
    Exporta la build actual a la tienda de LoL en 1 clic:
    1) Hace GET de los Item Sets existentes para preservar 100% los sets del jugador.
    2) Sobrescribe un único set fijo '[EloForge] Build actual' sin duplicar ni borrar nada ajeno.
    """
    creds = _find_lockfile_credentials()
    if not creds:
        return {"ok": False, "error": "Abre el cliente de League of Legends para exportar el Item Set."}

    port, password = creds
    token = base64.b64encode(f"riot:{password}".encode("utf-8")).decode("utf-8")
    headers = {"Authorization": f"Basic {token}", "Content-Type": "application/json"}
    base_url = f"https://127.0.0.1:{port}"

    try:
        me = _lcu_get(port, headers, "/lol-summoner/v1/current-summoner")
        if not isinstance(me, dict) or not me.get("summonerId"):
            return {"ok": False, "error": "Inicia sesión en League of Legends para exportar el Item Set."}
        summoner_id = me["summonerId"]

        # 1) GET previo obligatorio para preservar todos los sets existentes del jugador
        existing_resp = requests.get(
            f"{base_url}/lol-item-sets/v1/item-sets/{summoner_id}/sets",
            headers=headers,
            verify=False,
            timeout=4.0,
        )
        if existing_resp.status_code != 200:
            return {"ok": False, "error": f"No se pudieron leer tus Item Sets actuales (HTTP {existing_resp.status_code})."}
        payload = existing_resp.json()
        if not isinstance(payload, dict):
            payload = {"itemSets": []}
        current_sets = payload.get("itemSets")
        if not isinstance(current_sets, list):
            current_sets = []

        # Preservar todos los sets del jugador y reemplazar únicamente el set fijo de EloForge
        preserved = [
            s for s in current_sets
            if str(s.get("uid", "")) != ELOFORGE_ITEM_SET_UID
            and str(s.get("title", "")).strip() != ELOFORGE_ITEM_SET_TITLE
        ]

        blocks = []
        if boots_id:
            blocks.append({"type": "Botas recomendadas", "items": [{"id": str(boots_id), "count": 1}]})
        clean_core = [str(i) for i in (core_ids or []) if i]
        if clean_core:
            blocks.append({"type": f"Núcleo ({champ_name})", "items": [{"id": i, "count": 1} for i in clean_core]})
        clean_sit = [str(i) for i in (sit_ids or []) if i]
        if clean_sit:
            blocks.append({"type": "Situacionales y Defensivos", "items": [{"id": i, "count": 1} for i in clean_sit]})

        if not blocks:
            return {"ok": False, "error": "No hay ítems válidos para exportar en este momento."}

        new_set = {
            "uid": ELOFORGE_ITEM_SET_UID,
            "title": ELOFORGE_ITEM_SET_TITLE,
            "type": "custom",
            "map": "any",
            "mode": "any",
            "associatedChampions": [],
            "associatedMaps": [11, 12],
            "blocks": blocks,
            "sortrank": 0,
            "startedFrom": "blank",
            "isGlobalForChampions": True,
            "isGlobalForMaps": True,
        }
        payload["itemSets"] = preserved + [new_set]

        put_resp = requests.put(
            f"{base_url}/lol-item-sets/v1/item-sets/{summoner_id}/sets",
            headers=headers,
            json=payload,
            verify=False,
            timeout=4.0,
        )
        if put_resp.status_code in (200, 201, 204):
            return {
                "ok": True,
                "message": f"Item Set '{ELOFORGE_ITEM_SET_TITLE}' actualizado en LoL ({len(preserved)} sets propios preservados).",
            }
        return {"ok": False, "error": f"El cliente de LoL rechazó el Item Set (HTTP {put_resp.status_code})."}
    except Exception as exc:
        return {"ok": False, "error": f"No se pudo comunicar con el cliente de LoL ({exc})."}


def is_lcu_spectating_or_replay() -> bool:
    """Capa 3: Respaldo LCU para detectar Modo Espectador o Repetición activa."""
    creds = find_lockfile()
    if not creds:
        return False
    port, password = creds
    headers = _auth_headers(password)
    try:
        phase = _lcu_get(port, headers, "/lol-gameflow/v1/gameflow-phase", timeout=0.6)
        if isinstance(phase, str) and phase.strip().lower() in ("watchinprogress", "spectating", "replay", "endofgame"):
            return True
        sess = _lcu_get(port, headers, "/lol-gameflow/v1/session", timeout=0.6)
        if isinstance(sess, dict):
            ph2 = str(sess.get("phase") or "").strip().lower()
            if ph2 in ("watchinprogress", "spectating", "replay"):
                return True
            gd = sess.get("gameData") or {}
            if bool(gd.get("spectators")) and not gd.get("playerChampionSelections"):
                return True
    except Exception:
        pass
    return False
