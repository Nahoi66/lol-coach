"""
Respaldo automático desde OP.GG (solo lectura) para analizar el perfil de CUALQUIER jugador
cuando el cliente de LoL está cerrado o cuando el historial del cliente aparece vacío/borrado.
"""

import json
import re
import requests
from champion_data import infer_role_from_champ, normalize_champ_name
from config import build_profile_urls


def _tier_es_opgg(tier_raw: str) -> str:
    t = (tier_raw or "").strip().lower()
    repl = {
        "iron": "Hierro",
        "bronze": "Bronce",
        "silver": "Plata",
        "gold": "Oro",
        "platinum": "Platino",
        "emerald": "Esmeralda",
        "diamond": "Diamante",
        "master": "Maestro",
        "grandmaster": "Gran Maestro",
        "challenger": "Retador",
    }
    for en, es in repl.items():
        if t.startswith(en):
            return es + t[len(en) :]
    return tier_raw.title() if tier_raw else "Sin clasificar"


def _extract_balanced_objects(text: str, marker: str, limit: int = 30) -> list[dict]:
    """Extrae objetos JSON balanceados que contienen un marcador exacto dentro del payload RSC de OP.GG."""
    out = []
    pos = 0
    while len(out) < limit:
        idx = text.find(marker, pos)
        if idx == -1:
            break
        # Retroceder hasta la llave de apertura '{' más cercana
        start = text.rfind("{", max(0, idx - 80), idx + 1)
        if start == -1:
            pos = idx + len(marker)
            continue
        depth = 0
        in_str = False
        esc = False
        end = -1
        for i in range(start, min(len(text), start + 2500)):
            ch = text[i]
            if esc:
                esc = False
                continue
            if ch == "\\":
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if not in_str:
                if ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        end = i + 1
                        break
        if end != -1:
            try:
                obj = json.loads(text[start:end])
                if isinstance(obj, dict):
                    out.append(obj)
            except Exception:
                pass
            pos = end
        else:
            pos = idx + len(marker)
    return out


def fetch_opgg_profile_analysis(account_name: str, region: str = "LAS") -> dict:
    """
    Descarga y analiza el perfil público de OP.GG para cualquier Riot ID + Región.
    Devuelve el mismo formato exacto que fetch_lcu_profile_analysis().
    """
    if not account_name or account_name.strip() in ("", "TuNombre#LAS"):
        return {
            "ok": False,
            "error": "Configura tu Riot ID (Nombre#TAG) en ⚙️ Perfil para analizar tu cuenta desde OP.GG.",
        }

    _, opgg_url = build_profile_urls(account_name, region)
    try:
        resp = requests.get(
            opgg_url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
                ),
                "Accept-Language": "es-419,es;q=0.9",
            },
            timeout=12,
        )
        if resp.status_code != 200:
            return {"ok": False, "error": f"OP.GG no respondió correctamente (HTTP {resp.status_code})."}
        unesc = resp.text.replace('\\"', '"')
    except Exception as exc:
        return {"ok": False, "error": f"No se pudo conectar con OP.GG ({exc})."}

    # 1) Rango y récord en Clasificatoria Solo/Dúo
    rank_label = "Sin clasificar"
    ranked_record = "Sin partidas Solo/Dúo"
    league_objs = _extract_balanced_objects(unesc, '"game_type":"SOLORANKED"', limit=12)
    for lo in league_objs:
        ti = lo.get("tier_info")
        if isinstance(ti, dict) and ti.get("tier"):
            tier_txt = _tier_es_opgg(str(ti.get("tier", "")))
            lp = int(ti.get("lp", 0) or 0)
            rank_label = f"{tier_txt} ({lp} LP)"
            w = int(lo.get("win", 0) or 0)
            l = int(lo.get("lose", 0) or 0)
            play = int(lo.get("play", w + l) or (w + l))
            wr = lo.get("win_rate")
            if w + l > 0:
                wr_calc = round((w / (w + l)) * 100.0, 1)
                ranked_record = f"{w}V {l}D ({wr_calc}%)"
            elif play > 0 and wr is not None:
                ranked_record = f"{play} partidas ({wr}% WR)"
            break

    # 2) Estadísticas por campeón de la temporada
    champ_objs = _extract_balanced_objects(unesc, '"is_all_champions":false', limit=30)
    seen_champs: dict[str, dict] = {}
    for co in champ_objs:
        raw_name = str(co.get("name") or "").strip()
        if not raw_name:
            continue
        cname = normalize_champ_name(raw_name)
        play = int(co.get("play", 0) or 0)
        if play <= 0:
            continue
        wins = int(co.get("win", 0) or 0)
        losses = int(co.get("lose", max(0, play - wins)) or 0)
        kda_obj = co.get("kda") if isinstance(co.get("kda"), dict) else {}
        avg_k = float(kda_obj.get("avg_kill", 0.0) or 0.0)
        avg_d = float(kda_obj.get("avg_death", 0.0) or 0.0)
        avg_a = float(kda_obj.get("avg_assist", 0.0) or 0.0)
        kda_val = round((avg_k + avg_a) / max(0.5, avg_d), 2)
        cs_m = float(co.get("cs_per_min", 0.0) or 0.0)
        wr_pct = round((wins / max(1, wins + losses)) * 100.0, 1)

        # Conservar el registro con más partidas si aparece en más de un bloque
        prev = seen_champs.get(cname)
        if not prev or play > prev["games"]:
            tier = "neutral"
            if play >= 3 and wr_pct >= 55.0:
                tier = "hot"
            elif play >= 4 and wr_pct <= 40.0:
                tier = "cold"
            seen_champs[cname] = {
                "champ": cname,
                "games": play,
                "wins": wins,
                "losses": losses,
                "wr_pct": wr_pct,
                "kda": kda_val,
                "avg_kills": round(avg_k, 1),
                "avg_deaths": round(avg_d, 1),
                "avg_assists": round(avg_a, 1),
                "avg_cs": round(cs_m, 1),
                "tier": tier,
            }

    champions = sorted(seen_champs.values(), key=lambda x: (-x["games"], -x["wr_pct"]))
    if not champions:
        return {
            "ok": False,
            "error": f"No se encontraron estadísticas recientes en OP.GG para {account_name} ({region}). Verifica el Riot ID y Región en ⚙️ Perfil.",
        }

    # Promedios ponderados reales desde sus campeones de la temporada
    tot_g = sum(c["games"] for c in champions)
    tot_w = sum(c["wins"] for c in champions)
    avg_k = round(sum(c["avg_kills"] * c["games"] for c in champions) / max(1, tot_g), 1)
    avg_d = round(sum(c["avg_deaths"] * c["games"] for c in champions) / max(1, tot_g), 1)
    avg_a = round(sum(c["avg_assists"] * c["games"] for c in champions) / max(1, tot_g), 1)
    avg_cs = round(sum(c["avg_cs"] * c["games"] for c in champions) / max(1, tot_g), 1)
    overall_wr = round((tot_w / max(1, tot_g)) * 100.0, 1)

    role_weights: dict[str, int] = {}
    for c in champions[:6]:
        r = infer_role_from_champ(c["champ"], "")
        role_weights[r] = role_weights.get(r, 0) + c["games"]
    main_role = max(role_weights.items(), key=lambda x: x[1])[0] if role_weights else "ADC"

    hot_champs = [c["champ"] for c in champions if c["tier"] == "hot"]
    cold_champs = [c["champ"] for c in champions if c["tier"] == "cold"]

    return {
        "ok": True,
        "source": "opgg",
        "riot_id": account_name,
        "rank_label": rank_label,
        "ranked_record": ranked_record,
        "queue_analyzed": "OP.GG (Temporada actual · Respaldo web)",
        "games_analyzed": tot_g,
        "recent_wr": overall_wr,
        "main_role": main_role,
        "avg_kills": avg_k,
        "avg_deaths": avg_d,
        "avg_assists": avg_a,
        "avg_cs_min": avg_cs,
        "avg_pinks": 0.0,
        "hot_champs": hot_champs,
        "cold_champs": cold_champs,
        "champions": champions[:8],
    }
