import urllib3
import requests
from config import LIVE_CLIENT_URL
from champion_data import infer_role_from_champ, normalize_champ_name

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def poll_live_game() -> dict | None:
    """
    Consulta en SOLO LECTURA la API oficial Live Client Data:
    https://127.0.0.1:2999/liveclientdata/allgamedata
    Retorna None si no hay partida activa.
    """
    try:
        resp = requests.get(LIVE_CLIENT_URL, verify=False, timeout=2.0)
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        return None

    active = data.get("activePlayer", {})
    all_players = data.get("allPlayers", [])
    game_data = data.get("gameData", {})

    if not all_players:
        return None

    game_time = float(game_data.get("gameTime", 0.0))
    game_mode = str(game_data.get("gameMode", "CLASSIC")).upper()

    # Detectar resultado oficial y eventos de macro (Torre de Bot, Dragones) desde events.Events
    game_result = ""
    bot_tower_down = False
    dragon_kills = 0
    last_dragon_time = None
    for ev in (data.get("events", {}) or {}).get("Events", []) or []:
        ename = ev.get("EventName", "")
        etime = float(ev.get("EventTime", 0.0) or 0.0)
        if ename == "GameEnd":
            res_str = str(ev.get("Result", "")).strip().lower()
            if res_str == "win":
                game_result = "V"
            elif res_str == "lose":
                game_result = "D"
        elif ename == "TurretKilled":
            tname = str(ev.get("TurretKilled", "") or "")
            # R_03 corresponde a la torre exterior de Bot en Grieta del Invocador
            if "R_03" in tname:
                bot_tower_down = True
        elif ename == "DragonKill":
            dragon_kills += 1
            last_dragon_time = etime

    # Calcular segundos hasta el próximo Dragón (solo Grieta 5v5)
    next_dragon_in_sec = None
    if game_mode == "CLASSIC":
        if dragon_kills == 0:
            next_dragon_time = 300.0  # Primer dragón 5:00
        elif dragon_kills < 4 and last_dragon_time is not None:
            next_dragon_time = last_dragon_time + 300.0
        elif last_dragon_time is not None:
            next_dragon_time = last_dragon_time + 360.0  # Dragón Ancestral 6:00
        else:
            next_dragon_time = None
        if next_dragon_time is not None and next_dragon_time >= game_time:
            next_dragon_in_sec = round(next_dragon_time - game_time, 1)
    is_ranked_eligible = (game_mode == "CLASSIC") and (len(all_players) == 10)
    if game_mode == "ARAM":
        mode_label = "Modo Prueba/ARAM"
    elif game_mode != "CLASSIC" or len(all_players) < 10:
        mode_label = f"Modo Prueba/ARAM ({game_mode})"
    else:
        mode_label = "Grieta del Invocador"

    # Identificar al jugador local por riotId / summonerName
    active_riot_id = str(active.get("riotId", "")).lower()
    active_summoner = str(active.get("summonerName", "")).lower()

    my_player = None
    for p in all_players:
        p_riot = str(p.get("riotId", "")).lower()
        p_name = str(p.get("summonerName", "")).lower()
        if (active_riot_id and p_riot == active_riot_id) or (
            active_summoner and p_name == active_summoner
        ):
            my_player = p
            break

    if not my_player:
        my_player = all_players[0]

    my_team_id = my_player.get("team", "ORDER")
    allies = []
    enemies = []
    team_kills = 0

    for p in all_players:
        scores = p.get("scores", {})
        kills = int(scores.get("kills", 0))
        deaths = int(scores.get("deaths", 0))
        assists = int(scores.get("assists", 0))
        cs = int(scores.get("creepScore", 0))
        ward_score = round(float(scores.get("wardScore", 0.0)), 1)
        raw_p_items = p.get("items", []) or []
        items = [it.get("displayName", "") for it in raw_p_items if it.get("displayName")]
        item_ids = [
            str(it.get("itemID", "")).strip()
            for it in raw_p_items
            if it.get("itemID") and it.get("slot") != 6
        ]
        champ = normalize_champ_name(p.get("championName", ""))
        entry = {
            "name": p.get("riotId") or p.get("summonerName", ""),
            "champion": champ,
            "position": p.get("position", ""),
            "kills": kills,
            "deaths": deaths,
            "assists": assists,
            "cs": cs,
            "ward_score": ward_score,
            "level": int(p.get("level", 1)),
            "items": items,
            "item_ids": item_ids,
            "is_me": p is my_player,
        }
        if p.get("team") == my_team_id:
            allies.append(entry)
            team_kills += kills
        else:
            enemies.append(entry)

    my_scores = my_player.get("scores", {})
    my_k = int(my_scores.get("kills", 0))
    my_d = int(my_scores.get("deaths", 0))
    my_a = int(my_scores.get("assists", 0))
    my_cs = int(my_scores.get("creepScore", 0))
    my_ward = round(float(my_scores.get("wardScore", 0.0)), 1)
    my_champ = normalize_champ_name(my_player.get("championName", ""))
    my_role = infer_role_from_champ(my_champ, my_player.get("position", ""))
    my_raw_items = my_player.get("items", []) or []
    # Detectar Pink (ID 2055) ANTES de filtrar consumibles/baratijas
    has_pink_now = any(
        str(it.get("itemID", "")) == "2055"
        or "control ward" in str(it.get("displayName", "")).lower()
        or "centinela de control" in str(it.get("displayName", "")).lower()
        for it in my_raw_items
    )

    # Ignorar consumibles y baratijas (slot 6, Galleta de Poro 2052, pociones, wards)
    ignored_ids = {"2003", "2010", "2031", "2052", "2055", "2138", "2139", "2140", "3340", "3363", "3364"}
    my_items = []
    my_item_ids = []
    for it in my_raw_items:
        iid = str(it.get("itemID", "")).strip()
        slot = it.get("slot")
        if slot == 6 or it.get("consumable") is True or iid in ignored_ids:
            continue
        if iid:
            my_item_ids.append(iid)
        dname = str(it.get("displayName", "")).strip()
        if dname:
            my_items.append(dname)

    minutes = max(game_time / 60.0, 1.0 / 60.0)
    cs_per_min = round(my_cs / minutes, 2) if game_time >= 30 else 0.0
    kp_pct = round(((my_k + my_a) / max(1, team_kills)) * 100.0, 1) if team_kills > 0 else 0.0

    return {
        "in_game": True,
        "game_mode": game_mode,
        "game_result": game_result,
        "is_ranked_eligible": is_ranked_eligible,
        "mode_label": mode_label,
        "macro_events": {
            "bot_tower_down": bot_tower_down,
            "dragon_kills": dragon_kills,
            "next_dragon_in_sec": next_dragon_in_sec,
        },
        "game_time_sec": round(game_time, 1),
        "game_time_str": f"{int(game_time // 60):02d}:{int(game_time % 60):02d}",
        "me": {
            "champion": my_champ,
            "role": my_role,
            "kills": my_k,
            "deaths": my_d,
            "assists": my_a,
            "cs": my_cs,
            "cs_per_min": cs_per_min,
            "kp_pct": kp_pct,
            "ward_score": my_ward,
            "gold": int(active.get("currentGold", 0)),
            "items": my_items,
            "item_ids": my_item_ids,
            "has_pink_now": has_pink_now,
        },
        "allies": allies,
        "enemies": enemies,
    }
