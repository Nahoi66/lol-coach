import urllib3
import requests
import config
from config import LIVE_CLIENT_URL
from champion_data import infer_role_from_champ, normalize_champ_name

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

REPLAY_API_URL = "https://127.0.0.1:2999/replay/game"


def _is_replay_api_active() -> bool:
    """Capa 1: En Replays de LoL, https://127.0.0.1:2999/replay/game responde HTTP 200."""
    try:
        r = requests.get(REPLAY_API_URL, verify=False, timeout=0.6)
        return r.status_code == 200
    except Exception:
        return False


def _matches_active_account(active_riot_id: str, active_summoner: str) -> bool:
    """
    Capa 2: En Modo Espectador / Replay, activePlayer viene vacío o pertenece a otro jugador.
    Si hay ACCOUNT_NAME configurado, exige coincidencia normalizada (con o sin #TAG).
    """
    ar = str(active_riot_id or "").strip().lower()
    asum = str(active_summoner or "").strip().lower()
    if not ar and not asum:
        return False
    acc = str(getattr(config, "ACCOUNT_NAME", "") or "").strip().lower()
    if not acc or acc == "tunombre#las":
        return True
    acc_base = acc.split("#", 1)[0].strip()
    ar_base = ar.split("#", 1)[0].strip() if ar else ""
    asum_base = asum.split("#", 1)[0].strip() if asum else ""
    return (
        (ar and (ar == acc or ar_base == acc_base))
        or (asum and (asum == acc or asum_base == acc_base))
    )


def poll_live_game() -> dict | None:
    """
    Consulta en SOLO LECTURA la API oficial Live Client Data:
    https://127.0.0.1:2999/liveclientdata/allgamedata
    Retorna None si no hay partida activa o si el cliente está en Replay / Modo Espectador.
    """
    try:
        resp = requests.get(LIVE_CLIENT_URL, verify=False, timeout=2.0)
        if resp.status_code != 200:
            return None
        data = resp.json()
    except Exception:
        return None

    # Capa 1: Bloquear Replays (API /replay/game responde 200)
    if _is_replay_api_active():
        return None

    # Capa 3: Respaldo LCU (fase WatchInProgress / Spectating / Replay)
    try:
        from lcu_client import is_lcu_spectating_or_replay
        if is_lcu_spectating_or_replay():
            return None
    except Exception:
        pass

    active = data.get("activePlayer", {}) or {}
    all_players = data.get("allPlayers", [])
    game_data = data.get("gameData", {})

    if not all_players:
        return None

    # Capa 2: Validar activePlayer real perteneciente a la cuenta activa (jamás espectador/replay)
    active_riot_id = str(active.get("riotId", "") or "").strip().lower()
    active_summoner = str(active.get("summonerName", "") or "").strip().lower()
    if not _matches_active_account(active_riot_id, active_summoner):
        return None

    game_time = float(game_data.get("gameTime", 0.0))
    game_mode = str(game_data.get("gameMode", "CLASSIC")).upper()

    # Detectar resultado oficial de la partida desde events.Events
    game_result = ""
    for ev in (data.get("events", {}) or {}).get("Events", []) or []:
        if ev.get("EventName", "") == "GameEnd":
            res_str = str(ev.get("Result", "")).strip().lower()
            if res_str == "win":
                game_result = "V"
            elif res_str == "lose":
                game_result = "D"
    is_ranked_eligible = (game_mode == "CLASSIC") and (len(all_players) == 10)
    if game_mode == "ARAM":
        mode_label = "Modo Prueba/ARAM"
    elif game_mode != "CLASSIC" or len(all_players) < 10:
        mode_label = f"Modo Prueba/ARAM ({game_mode})"
    else:
        mode_label = "Grieta del Invocador"

    # Identificar al jugador local por riotId / summonerName (ya validado contra Replay/Espectador)
    my_player = None
    for p in all_players:
        p_riot = str(p.get("riotId", "") or "").strip().lower()
        p_name = str(p.get("summonerName", "") or "").strip().lower()
        if (active_riot_id and p_riot == active_riot_id) or (
            active_summoner and p_name == active_summoner
        ):
            my_player = p
            break

    if not my_player:
        return None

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
        slot_map: dict[int, str] = {}
        trinket_id = ""
        for it in raw_p_items:
            iid = str(it.get("itemID", "") or "").strip()
            sl = it.get("slot")
            if not iid:
                continue
            if sl == 6:
                trinket_id = iid
            elif isinstance(sl, int) and 0 <= sl < 6:
                slot_map[sl] = iid
        item_ids = [slot_map.get(i, "0") for i in range(6)]
        if all(x == "0" for x in item_ids):
            item_ids = [
                str(it.get("itemID", "")).strip()
                for it in raw_p_items
                if it.get("itemID") and it.get("slot") != 6
            ][:6]

        ss = p.get("summonerSpells") or {}
        sp1 = (ss.get("summonerSpellOne") or {}).get("displayName") or (ss.get("summonerSpellOne") or {}).get("rawDisplayName") or ""
        sp2 = (ss.get("summonerSpellTwo") or {}).get("displayName") or (ss.get("summonerSpellTwo") or {}).get("rawDisplayName") or ""
        runes_obj = p.get("runes") or {}
        ks_obj = runes_obj.get("keystone") or {}
        sub_obj = runes_obj.get("secondaryRuneTree") or {}
        ks_id = int(ks_obj.get("id", 0) or 0)
        sub_id = int(sub_obj.get("id", 0) or 0)
        ks_name = ks_obj.get("displayName") or ""
        sub_name = sub_obj.get("displayName") or ""

        champ = normalize_champ_name(p.get("championName", ""))
        raw_name = str(p.get("riotId") or p.get("summonerName") or "").strip()
        is_bot = bool(p.get("isBot", False))
        # Modo Streamer / anónimo: jugador humano sin Riot ID con #TAG visible
        is_streamer_mode = (not is_bot) and ("#" not in raw_name)
        lvl_val = int(p.get("level", 1) or 1)
        entry = {
            "name": raw_name,
            "champion": champ,
            "position": p.get("position", ""),
            "kills": kills,
            "deaths": deaths,
            "assists": assists,
            "cs": cs,
            "ward_score": ward_score,
            "level": lvl_val,
            "champ_level": lvl_val,
            "spell1_name": str(sp1),
            "spell2_name": str(sp2),
            "keystone_id": ks_id,
            "sub_style_id": sub_id,
            "keystone_name": str(ks_name),
            "sub_style_name": str(sub_name),
            "items": items,
            "item_ids": item_ids,
            "trinket_id": trinket_id,
            "is_me": p is my_player,
            "is_bot": is_bot,
            "is_streamer_mode": is_streamer_mode,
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
