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


def fetch_riot_api_profile_analysis(riot_id: str, region: str, api_key: str, queue_type: str = "solo") -> dict:
    """Consulta oficial a Riot API (Account-V1 + League-V4 + Match-V5) para Solo/Dúo o Flexible."""
    key = (api_key or "").strip()
    if not key:
        return {"ok": False, "error": "RIOT_API_KEY no configurada."}

    if "#" not in (riot_id or ""):
        return {"ok": False, "error": "El Riot ID debe incluir #TAG (ej: Nombre#LAS)."}

    game_name, tag_line = [p.strip() for p in riot_id.split("#", 1)]
    reg = (region or "LAS").strip().upper()
    plat_host = PLATFORM_HOSTS.get(reg, "la2.api.riotgames.com")
    reg_host = REGIONAL_HOSTS.get(reg, "americas.api.riotgames.com")

    # 1) Account-V1: Riot ID -> PUUID
    acc_url = (
        f"https://{reg_host}/riot/account/v1/accounts/by-riot-id/"
        f"{quote(game_name, safe='')}/{quote(tag_line, safe='')}"
    )
    st, acc_data = _riot_get(acc_url, key)
    if st == 401 or st == 403:
        return {"ok": False, "error": "Tu clave Riot API expiró o no es válida (las claves de desarrollo duran 24h)."}
    if st != 200 or not isinstance(acc_data, dict) or not acc_data.get("puuid"):
        return {"ok": False, "error": f"No se encontró la cuenta {riot_id} en la API de Riot (HTTP {st})."}

    puuid = acc_data["puuid"]
    canonical_id = f"{acc_data.get('gameName', game_name)}#{acc_data.get('tagLine', tag_line)}"

    # 2) Summoner-V4 (Foto de invocador + Nivel) + League-V4 (Solo/Dúo + Flexible)
    dd_ver = get_ddragon_version()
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

    # 3) Match-V5: IDs de las últimas 20 partidas de la cola elegida (420 = Solo/Dúo, 440 = Flexible)
    is_flex = (queue_type or "solo").strip().lower() == "flex"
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
    role_counts: dict[str, int] = {}
    role_stats: dict[str, dict] = {
        r: {"role": r, "games": 0, "wins": 0, "losses": 0}
        for r in ("Top", "Jungla", "Mid", "ADC", "Support")
    }
    teammate_map: dict[str, dict] = {}
    champ_map: dict[str, dict] = {}
    match_chron: list[dict] = []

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

        pos_raw = str(me.get("teamPosition", "") or me.get("individualPosition", "")).upper()
        role_lbl = POS_TO_ROLE.get(pos_raw) or infer_role_from_champ(cname, "")

        total_g += 1
        if win:
            wins += 1
        k_sum += k
        d_sum += d
        a_sum += a
        pinks_sum += pinks
        vis_sum += vis_score
        cs_min_sum += cs_m
        dmg_share_sum += (my_dmg / team_dmg) * 100.0
        gold_share_sum += (my_gold / team_gold) * 100.0
        dpm_sum += my_dmg / dur_min
        gpm_sum += my_gold / dur_min
        kp_sum += ((k + a) / team_kills) * 100.0
        role_counts[role_lbl] = role_counts.get(role_lbl, 0) + 1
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
            cname, {"champ": cname, "games": 0, "wins": 0, "losses": 0, "k": 0, "d": 0, "a": 0, "cs_m_sum": 0.0}
        )
        cm["games"] += 1
        if win:
            cm["wins"] += 1
        else:
            cm["losses"] += 1
        cm["k"] += k
        cm["d"] += d
        cm["a"] += a
        cm["cs_m_sum"] += cs_m
        match_chron.append(
            {
                "champ": cname,
                "win": win,
                "delta": 20 if win else -19,
                "kda": f"{k}/{d}/{a}",
            }
        )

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
        champions.append(
            {
                "champ": cm["champ"],
                "icon": get_champion_icon(cm["champ"]),
                "games": n,
                "wins": cm["wins"],
                "losses": cm["losses"],
                "wr_pct": wr,
                "est_lp": (cm["wins"] - cm["losses"]) * 20,
                "kda": kda,
                "avg_deaths": avg_d,
                "avg_cs": avg_cs,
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

    return {
        "ok": True,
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
        "queue_analyzed": queue_label,
        "games_analyzed": total_g,
        "recent_wr": round((wins / total_g) * 100.0, 1),
        "main_role": main_role,
        "avg_kills": round(k_sum / total_g, 1),
        "avg_deaths": round(d_sum / total_g, 1),
        "avg_assists": round(a_sum / total_g, 1),
        "avg_cs_min": round(cs_min_sum / total_g, 1),
        "avg_pinks": round(pinks_sum / total_g, 1),
        "avg_vision_score": round(vis_sum / total_g, 1),
        "avg_dmg_share": round(dmg_share_sum / total_g, 1),
        "avg_gold_share": round(gold_share_sum / total_g, 1),
        "avg_dpm": int(round(dpm_sum / total_g)),
        "avg_gpm": int(round(gpm_sum / total_g)),
        "avg_kp": round(kp_sum / total_g, 1),
        "hot_champs": hot_champs,
        "cold_champs": cold_champs,
        "champions": champions[:8],
    }


_scout_lock = threading.Lock()
_scout_cache: dict[str, dict[str, dict]] = {}
_scout_in_flight: set[str] = set()


def get_cached_scouting(match_sig: str) -> dict[str, dict]:
    with _scout_lock:
        return dict(_scout_cache.get(match_sig, {}))


def scout_enemies_async(enemies: list[dict], region: str, api_key: str, match_sig: str):
    """
    Consulta en segundo plano (1 sola vez por partida) el rango real y winrate de los 5 enemigos
    usando Account-V1 + League-V4 de Riot Games API. Cero lag y respetando rate limits.
    """
    key = (api_key or "").strip()
    if not key or not match_sig or not enemies:
        return
    with _scout_lock:
        if match_sig in _scout_cache or match_sig in _scout_in_flight:
            return
        _scout_in_flight.add(match_sig)

    reg = (region or "LAS").strip().upper()
    plat_host = PLATFORM_HOSTS.get(reg, "la2.api.riotgames.com")
    reg_host = REGIONAL_HOSTS.get(reg, "americas.api.riotgames.com")
    targets = [str(e.get("name", "")).strip() for e in enemies if "#" in str(e.get("name", ""))]

    def _worker():
        result_map: dict[str, dict] = {}
        try:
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
                        tag_lbl = "🎯 Explotar"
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
