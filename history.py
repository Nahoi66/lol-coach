import csv
import json
from datetime import datetime
import config
from config import get_base_pool
from champion_data import normalize_champ_name
from visual_icons import get_champion_icon

CSV_HEADERS = ["Fecha", "Cola", "Champ", "Rol", "K", "D", "A", "CS_min", "KP", "Duracion_min", "Resultado", "LP_delta", "Match_ID", "Vision", "Pinks"]
VALID_QUEUES = ("Solo/Dúo", "Flexible", "Normal", "ARAM")


def load_match_notes() -> dict[str, dict]:
    """Lee la bitácora personal de notas post-partida (aislada por cuenta en accounts/<slug>/)."""
    notes_path = config.get_match_notes_path()
    if not notes_path.exists():
        return {}
    try:
        raw = json.loads(notes_path.read_text(encoding="utf-8"))
        return raw if isinstance(raw, dict) else {}
    except Exception:
        return {}


def save_match_note(match_key: str, tags: list[str] | None, text: str) -> dict:
    """Guarda o actualiza la nota personal y tags rápidos para una partida específica."""
    mk = str(match_key or "").strip()
    if not mk:
        return {"ok": False, "error": "Identificador de partida inválido."}
    clean_tags = [str(t).strip()[:32] for t in (tags or []) if str(t).strip()][:8]
    clean_text = str(text or "").strip()[:400]
    notes = load_match_notes()
    if not clean_tags and not clean_text:
        notes.pop(mk, None)
        saved_entry = None
    else:
        saved_entry = {
            "tags": clean_tags,
            "text": clean_text,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
        notes[mk] = saved_entry
    try:
        notes_path = config.get_match_notes_path()
        notes_path.parent.mkdir(parents=True, exist_ok=True)
        notes_path.write_text(json.dumps(notes, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception as exc:
        return {"ok": False, "error": f"No se pudo guardar la nota ({exc})."}
    return {"ok": True, "match_key": mk, "note": saved_entry}

# 4 niveles adaptativos de metas (arranca según el rango real del perfil y sube al cumplir 2 bloques seguidos)
ADAPTIVE_LEVELS = [
    {"level": 1, "name": "Nivel 1 · Oro", "max_deaths": 4.5, "min_cs": 6.8, "min_kp": 52.0},
    {"level": 2, "name": "Nivel 2 · Platino", "max_deaths": 3.8, "min_cs": 7.2, "min_kp": 56.0},
    {"level": 3, "name": "Nivel 3 · Esmeralda", "max_deaths": 3.2, "min_cs": 7.6, "min_kp": 60.0},
    {"level": 4, "name": "Nivel 4 · Diamante+", "max_deaths": 2.8, "min_cs": 8.0, "min_kp": 62.0},
]


def _starting_level_index_from_profile() -> int:
    """Ajusta el nivel base de metas al rango real detectado en el análisis de perfil (LCU / Riot API)."""
    prof_path = config.get_profile_analysis_path("solo")
    if not prof_path.exists():
        return 0
    try:
        prof = json.loads(prof_path.read_text(encoding="utf-8"))
        rk = f"{prof.get('rank_label', '')} {prof.get('tier', '')}".lower()
        if any(w in rk for w in ("diamante", "diamond", "maestro", "master", "retador", "challenger")):
            return 3
        if any(w in rk for w in ("esmeralda", "emerald")):
            return 2
        if any(w in rk for w in ("platino", "platinum")):
            return 1
    except Exception:
        pass
    return 0


def ensure_history_file():
    csv_path = config.get_history_csv_path()
    if not csv_path.exists():
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow(CSV_HEADERS)


def _normalize_queue_name(raw: str) -> str:
    s = (raw or "").strip().lower()
    if "flex" in s:
        return "Flexible"
    if "aram" in s or "kiwi" in s:
        return "ARAM"
    if "norm" in s:
        return "Normal"
    return "Solo/Dúo"


def _load_match_details() -> dict:
    det_path = config.get_match_details_path()
    if not det_path.exists():
        return {}
    try:
        data = json.loads(det_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_match_detail(match_key: str, live_snapshot: dict, source: str = "live_client"):
    """Guarda el desglose 5v5 enriquecido (hechizos, runas, daño, oro, pinks, 6 ítems+trinket, FORJA/PILAR y objetivos)."""
    from item_data import get_ddragon_version
    from visual_icons import get_spell_icon_by_id, get_rune_icon_by_id, get_summoner_icons, get_rune_icon

    ver = get_ddragon_version()
    details = _load_match_details()
    ts = live_snapshot.get("teams_summary") if isinstance(live_snapshot.get("teams_summary"), dict) else None
    max_dmg = max(1, int((ts or {}).get("max_damage", 1) or 1))
    dur_min = max(1.0, float((ts or {}).get("duration_min", 0) or (float(live_snapshot.get("game_time_sec", 0) or 0) / 60.0) or 25.0))

    def _resolve_spell_ico(sid, sname: str) -> str | None:
        ico = get_spell_icon_by_id(sid)
        if ico:
            return ico
        if sname:
            arr = get_summoner_icons(sname)
            if arr and arr[0].get("icon"):
                return arr[0]["icon"]
        return None

    def _resolve_rune_ico(rid, rname: str) -> str | None:
        ico = get_rune_icon_by_id(rid)
        if ico:
            return ico
        if rname:
            return get_rune_icon(rname)
        return None

    def _pack_team(players: list[dict], team_win: bool | None) -> list[dict]:
        t_kills = max(1, sum(int(p.get("kills", 0) or 0) for p in (players or [])))
        out = []
        for p in players or []:
            cname = normalize_champ_name(p.get("champion", ""))
            raw_iids = list(p.get("item_ids") or [])
            # 6 casillas fijas de ítems ("" si vacío) + lista compacta compatible
            item_slots = []
            icons = []
            for idx in range(6):
                sid = str(raw_iids[idx]).strip() if idx < len(raw_iids) else ""
                if sid and sid != "0":
                    u = f"https://ddragon.leagueoflegends.com/cdn/{ver}/img/item/{sid}.png"
                    item_slots.append(u)
                    icons.append(u)
                else:
                    item_slots.append("")
            tr_id = str(p.get("trinket_id", "") or "").strip()
            trinket_icon = (
                f"https://ddragon.leagueoflegends.com/cdn/{ver}/img/item/{tr_id}.png"
                if (tr_id and tr_id != "0")
                else ""
            )
            rb_id = str(p.get("role_bound_item_id", "") or "").strip()
            role_bound_icon = (
                f"https://ddragon.leagueoflegends.com/cdn/{ver}/img/item/{rb_id}.png"
                if (rb_id and rb_id != "0" and rb_id not in [str(x).strip() for x in raw_iids])
                else ""
            )
            k = int(p.get("kills", 0) or 0)
            d = int(p.get("deaths", 0) or 0)
            a = int(p.get("assists", 0) or 0)
            cs = int(p.get("cs", 0) or 0)
            dmg = int(p.get("damage", 0) or 0)
            gold = int(p.get("gold", 0) or 0)
            pinks = int(p.get("pinks", 0) or 0)
            vis = round(float(p.get("ward_score", 0.0) or 0.0), 1)
            kp = int(round(((k + a) / t_kills) * 100.0))
            kda_val = round((k + a) / max(1, d), 2)
            cs_m = round(float(p.get("cs_per_min", cs / dur_min) or 0.0), 1)
            lvl_val = int(p.get("champ_level") or p.get("level") or 1)
            # Escala EloForge (0 a 100) + Nota (S+, S, A, B, C) para asignar ⚒️ FORJA (ganador) y 🛡️ PILAR (perdedor)
            dmg_term = min(13, (dmg / max_dmg) * 14.0) if dmg > 0 else min(8, (k + a * 0.5) * 0.55)
            sc_100 = int(
                round(
                    max(
                        18,
                        min(
                            99,
                            35
                            + min(24, kda_val * 3.8)
                            + min(16, (kp / 100.0) * 18.0)
                            + dmg_term
                            + min(7, vis / 7.5)
                            + (4 if team_win else 0)
                            - min(20, max(0, d - 4) * 2.8),
                        ),
                    )
                )
            )
            f_grade = "S+" if sc_100 >= 92 else ("S" if sc_100 >= 85 else ("A" if sc_100 >= 72 else ("B" if sc_100 >= 55 else "C")))
            out.append(
                {
                    "name": str(p.get("name", "") or "")[:24],
                    "champion": cname,
                    "champion_icon": get_champion_icon(cname),
                    "champ_level": lvl_val,
                    "spell1_icon": _resolve_spell_ico(p.get("spell1_id"), str(p.get("spell1_name", "") or "")),
                    "spell2_icon": _resolve_spell_ico(p.get("spell2_id"), str(p.get("spell2_name", "") or "")),
                    "keystone_icon": _resolve_rune_ico(p.get("keystone_id"), str(p.get("keystone_name", "") or "")),
                    "sub_style_icon": _resolve_rune_ico(p.get("sub_style_id"), str(p.get("sub_style_name", "") or "")),
                    "kills": k,
                    "deaths": d,
                    "assists": a,
                    "kda": kda_val,
                    "kp_pct": kp,
                    "cs": cs,
                    "cs_per_min": cs_m,
                    "damage": dmg,
                    "gold": gold,
                    "pinks": pinks,
                    "ward_score": vis,
                    "item_icons": icons,
                    "item_slots": item_slots,
                    "trinket_icon": trinket_icon,
                    "role_bound_icon": role_bound_icon,
                    "score": sc_100,
                    "forge_grade": f_grade,
                    "badge": "",
                    "is_me": bool(p.get("is_me", False)),
                }
            )
        if out and team_win is not None:
            best = max(out, key=lambda x: (x["score"], x["kda"], x["damage"]))
            best["badge"] = "FORJA" if team_win else "PILAR"
        return out

    res_flag = str(live_snapshot.get("game_result", "") or "").strip().upper()
    ally_win = (ts or {}).get("ally", {}).get("win") if ts else (True if res_flag == "V" else (False if res_flag == "D" else None))
    enemy_win = (ts or {}).get("enemy", {}).get("win") if ts else (None if ally_win is None else (not ally_win))
    details[match_key] = {
        "source": source,
        "account_name": config.ACCOUNT_NAME,
        "allies": _pack_team(live_snapshot.get("allies", []), ally_win),
        "enemies": _pack_team(live_snapshot.get("enemies", []), enemy_win),
        "teams_summary": ts,
        "match_map": live_snapshot.get("match_map") if isinstance(live_snapshot.get("match_map"), dict) else None,
    }
    # Conservar las últimas 200 partidas detalladas 5v5 para no inflar el archivo
    if len(details) > 200:
        for old_k in list(details.keys())[:-200]:
            details.pop(old_k, None)
    try:
        det_path = config.get_match_details_path()
        det_path.parent.mkdir(parents=True, exist_ok=True)
        det_path.write_text(json.dumps(details, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def save_game_snapshot(live_snapshot: dict, queue_label: str = "Solo/Dúo", lp_delta: str = "") -> dict:
    """Guarda el último snapshot válido en historial.csv (aislado por cuenta) y actualiza coach_memory.json."""
    ensure_history_file()
    me = live_snapshot.get("me", {})
    dur_min = round(float(live_snapshot.get("game_time_sec", 0.0)) / 60.0, 1)
    lp_clean = str(lp_delta or "").strip()
    result = str(live_snapshot.get("game_result", "")).strip().upper()
    if result not in ("V", "D"):
        if lp_clean.startswith("-"):
            result = "D"
        elif lp_clean.startswith("+"):
            result = "V"
        else:
            result = ""
    cola = _normalize_queue_name(queue_label)
    fecha_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    champ_str = normalize_champ_name(me.get("champion", "Desconocido"))
    row = {
        "Fecha": fecha_str,
        "Cola": cola,
        "Champ": champ_str,
        "Rol": me.get("role", "ADC"),
        "K": int(me.get("kills", 0)),
        "D": int(me.get("deaths", 0)),
        "A": int(me.get("assists", 0)),
        "CS_min": round(float(me.get("cs_per_min", 0.0)), 2),
        "KP": round(float(me.get("kp_pct", 0.0)), 1),
        "Duracion_min": dur_min,
        "Resultado": result,
        "LP_delta": lp_clean,
        "Match_ID": str(live_snapshot.get("match_id", "") or "").strip(),
        "Vision": "" if cola == "ARAM" else int(round(float(me.get("ward_score", 0.0) or 0.0))),
        "Pinks": "" if cola == "ARAM" else int(me.get("pinks", 0) or 0),
    }
    existing = read_history()
    csv_path = config.get_history_csv_path()
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
        writer.writeheader()
        for old_r in existing:
            writer.writerow({k: old_r.get(k, "") for k in CSV_HEADERS})
        writer.writerow(row)
    _save_match_detail(f"{fecha_str}|{champ_str}", live_snapshot)
    if cola == "Solo/Dúo":
        rebuild_coach_memory()
    return row


def read_history(queue_filter: str | None = None) -> list[dict]:
    ensure_history_file()
    rows = []
    csv_path = config.get_history_csv_path()
    try:
        with open(csv_path, "r", newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for r in reader:
                try:
                    cola = _normalize_queue_name(r.get("Cola", "Solo/Dúo"))
                    if queue_filter and cola != _normalize_queue_name(queue_filter):
                        continue
                    lp_val = str(r.get("LP_delta", "") or "").strip()
                    res_val = str(r.get("Resultado", "") or "").strip().upper()
                    if res_val not in ("V", "D"):
                        if lp_val.startswith("-"):
                            res_val = "D"
                        elif lp_val.startswith("+"):
                            res_val = "V"
                        else:
                            res_val = ""
                    def _opt_int(val):
                        s = str(val if val is not None else "").strip()
                        if not s:
                            return ""
                        try:
                            return int(round(float(s)))
                        except Exception:
                            return ""

                    rows.append(
                        {
                            "Fecha": r.get("Fecha", ""),
                            "Cola": cola,
                            "Champ": normalize_champ_name(r.get("Champ", "")),
                            "Rol": r.get("Rol", "ADC"),
                            "K": int(float(r.get("K", 0))),
                            "D": int(float(r.get("D", 0))),
                            "A": int(float(r.get("A", 0))),
                            "CS_min": float(r.get("CS_min", 0.0)),
                            "KP": float(r.get("KP", 0.0)),
                            "Duracion_min": float(r.get("Duracion_min", 0.0)),
                            "Resultado": res_val,
                            "LP_delta": lp_val,
                            "Match_ID": str(r.get("Match_ID", "") or "").strip(),
                            "Vision": _opt_int(r.get("Vision", "")),
                            "Pinks": _opt_int(r.get("Pinks", "")),
                        }
                    )
                except Exception:
                    continue
    except Exception:
        return []
    return _dedup_history_rows(rows)


def import_matches_to_history(entries: list[dict], queue_label: str = "Solo/Dúo") -> int:
    """
    Importa automáticamente partidas traídas desde Riot API / Cloudflare Worker a historial.csv,
    deduplicando por Match_ID y por firma (Cola, Champ, K/D/A, duración aproximada) para
    conservar intactas las partidas ya guardadas en vivo y no duplicar nunca.
    """
    if not entries:
        return 0
    ensure_history_file()
    existing = read_history()
    existing_ids = {r.get("Match_ID", "") for r in existing if r.get("Match_ID")}
    ignored_ids = _load_ignored_match_ids()
    existing_by_sig: dict[tuple, dict] = {}
    for r in existing:
        s_key = (
            r.get("Cola", ""),
            r.get("Champ", ""),
            int(r.get("K", 0)),
            int(r.get("D", 0)),
            int(r.get("A", 0)),
            int(round(float(r.get("Duracion_min", 0.0)))),
        )
        existing_by_sig[s_key] = r

    cola_norm = _normalize_queue_name(queue_label)
    existing_details = _load_match_details()
    added = 0
    updated_ids = False
    for ent in entries:
        mid = str(ent.get("Match_ID", "") or "").strip()
        if mid and mid in ignored_ids:
            continue
        champ = normalize_champ_name(ent.get("Champ", ""))
        if not champ or champ == "Sin elegir":
            continue
        cola = _normalize_queue_name(ent.get("Cola") or cola_norm)
        k = int(ent.get("K", 0) or 0)
        d = int(ent.get("D", 0) or 0)
        a = int(ent.get("A", 0) or 0)
        dur = round(float(ent.get("Duracion_min", 0.0) or 0.0), 1)
        fecha_str = str(ent.get("Fecha") or datetime.now().strftime("%Y-%m-%d %H:%M")).strip()
        sig = (cola, champ, k, d, a, int(round(dur)))
        detail_key = mid if mid else f"{fecha_str}|{champ}"
        # Siempre reemplazar un snapshot temporal de live_client por el detalle completo de Match-V5
        if isinstance(ent.get("detail_snapshot"), dict):
            prev_det = existing_details.get(detail_key)
            has_new_map = isinstance(ent["detail_snapshot"].get("match_map"), dict)
            needs_upgrade = (
                not isinstance(prev_det, dict)
                or prev_det.get("source") != "match_v5"
                or not prev_det.get("teams_summary")
                or (has_new_map and not prev_det.get("match_map"))
            )
            if needs_upgrade:
                _save_match_detail(detail_key, ent["detail_snapshot"], source="match_v5")
                existing_details[detail_key] = {
                    "source": "match_v5",
                    "teams_summary": True,
                    "match_map": has_new_map or bool((prev_det or {}).get("match_map")),
                }
        if mid and mid in existing_ids:
            # Rellenar Resultado / Vision / Pinks si la fila existente los tenía vacíos (sin duplicar)
            for ex_r in existing:
                if str(ex_r.get("Match_ID", "")).strip() == mid:
                    if not ex_r.get("Resultado") and ent.get("Resultado"):
                        ex_r["Resultado"] = str(ent.get("Resultado")).strip().upper()
                        updated_ids = True
                    if ex_r.get("Vision", "") == "" and ent.get("Vision", "") != "":
                        ex_r["Vision"] = int(round(float(ent.get("Vision", 0) or 0)))
                        updated_ids = True
                    if ex_r.get("Pinks", "") == "" and ent.get("Pinks", "") != "":
                        ex_r["Pinks"] = int(ent.get("Pinks", 0) or 0)
                        updated_ids = True
                    break
            continue
        # Buscar coincidencia exacta o tolerante (±2 min) con una partida recién grabada en vivo sin Match_ID
        matched_row = existing_by_sig.get(sig)
        if matched_row is None:
            for cand_r in existing:
                if (
                    not cand_r.get("Match_ID")
                    and cand_r.get("Cola") == cola
                    and cand_r.get("Champ") == champ
                    and abs(int(cand_r.get("K", 0)) - k) <= 1
                    and abs(int(cand_r.get("D", 0)) - d) <= 1
                    and abs(int(cand_r.get("A", 0)) - a) <= 1
                    and abs(float(cand_r.get("Duracion_min", 0.0)) - dur) <= 2.5
                ):
                    matched_row = cand_r
                    break
        if matched_row is not None:
            # Conservar el LP_delta exacto capturado en vivo, pero enlazar Match_ID y actualizar CS/KP/Duración exactos de Match-V5
            if mid and not matched_row.get("Match_ID"):
                matched_row["Match_ID"] = mid
                matched_row["CS_min"] = round(float(ent.get("CS_min", matched_row.get("CS_min", 0.0)) or 0.0), 2)
                matched_row["KP"] = round(float(ent.get("KP", matched_row.get("KP", 0.0)) or 0.0), 1)
                matched_row["Duracion_min"] = dur
                if ent.get("Resultado"):
                    matched_row["Resultado"] = str(ent.get("Resultado")).strip().upper()
                if ent.get("Vision", "") != "":
                    matched_row["Vision"] = int(round(float(ent.get("Vision", 0) or 0)))
                if ent.get("Pinks", "") != "":
                    matched_row["Pinks"] = int(ent.get("Pinks", 0) or 0)
                existing_ids.add(mid)
                updated_ids = True
            else:
                if not matched_row.get("Resultado") and ent.get("Resultado"):
                    matched_row["Resultado"] = str(ent.get("Resultado")).strip().upper()
                    updated_ids = True
                if matched_row.get("Vision", "") == "" and ent.get("Vision", "") != "":
                    matched_row["Vision"] = int(round(float(ent.get("Vision", 0) or 0)))
                    updated_ids = True
                if matched_row.get("Pinks", "") == "" and ent.get("Pinks", "") != "":
                    matched_row["Pinks"] = int(ent.get("Pinks", 0) or 0)
                    updated_ids = True
            continue

        row = {
            "Fecha": fecha_str,
            "Cola": cola,
            "Champ": champ,
            "Rol": str(ent.get("Rol") or "ADC"),
            "K": k,
            "D": d,
            "A": a,
            "CS_min": round(float(ent.get("CS_min", 0.0) or 0.0), 2),
            "KP": round(float(ent.get("KP", 0.0) or 0.0), 1),
            "Duracion_min": dur,
            "Resultado": str(ent.get("Resultado", "") or "").strip().upper(),
            "LP_delta": str(ent.get("LP_delta", "") or "").strip(),
            "Match_ID": mid,
            "Vision": "" if cola == "ARAM" else (int(round(float(ent.get("Vision", 0) or 0))) if ent.get("Vision", "") != "" else ""),
            "Pinks": "" if cola == "ARAM" else (int(ent.get("Pinks", 0) or 0) if ent.get("Pinks", "") != "" else ""),
        }
        existing.append(row)
        if mid:
            existing_ids.add(mid)
        existing_by_sig[sig] = row
        added += 1

    if added > 0 or updated_ids:
        existing.sort(key=lambda r: str(r.get("Fecha", "")))
        csv_path = config.get_history_csv_path()
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
            writer.writeheader()
            for r in existing:
                writer.writerow({col: r.get(col, "") for col in CSV_HEADERS})
        if cola_norm == "Solo/Dúo":
            rebuild_coach_memory()
    return added


def _block_meets_level(games: list[dict], lvl: dict) -> bool:
    if not games:
        return False
    n = len(games)
    avg_d = sum(g["D"] for g in games) / n
    avg_kp = sum(g["KP"] for g in games) / n
    farm_games = [g for g in games if g.get("Rol") not in ("Support", "SUP")]
    avg_cs = (sum(g["CS_min"] for g in farm_games) / len(farm_games)) if farm_games else None

    if avg_d > lvl["max_deaths"]:
        return False
    if avg_kp < lvl["min_kp"]:
        return False
    if avg_cs is not None and avg_cs < lvl["min_cs"]:
        return False
    return True


def compute_adaptive_level(all_rows: list[dict]) -> dict:
    """
    Calcula el nivel activo (Oro -> Platino -> Esmeralda -> Diamante+) y el promedio móvil de las últimas 9 partidas.
    Parte desde el rango real detectado en el perfil y sube si cumple 2 bloques seguidos (6 partidas).
    """
    idx = _starting_level_index_from_profile()
    if len(all_rows) >= 6:
        b1 = all_rows[-6:-3]
        b2 = all_rows[-3:]
        while idx < len(ADAPTIVE_LEVELS) - 1:
            if _block_meets_level(b1, ADAPTIVE_LEVELS[idx]) and _block_meets_level(b2, ADAPTIVE_LEVELS[idx]):
                idx += 1
            else:
                break
    active = ADAPTIVE_LEVELS[idx]

    last_9 = all_rows[-9:]
    if last_9:
        n9 = len(last_9)
        avg_d9 = round(sum(g["D"] for g in last_9) / n9, 2)
        avg_kp9 = round(sum(g["KP"] for g in last_9) / n9, 1)
        farm9 = [g for g in last_9 if g.get("Rol") not in ("Support", "SUP")]
        avg_cs9 = round(sum(g["CS_min"] for g in farm9) / len(farm9), 2) if farm9 else None
    else:
        n9, avg_d9, avg_kp9, avg_cs9 = 0, None, None, None

    return {
        **active,
        "rolling_9": {
            "count": n9,
            "avg_deaths": avg_d9,
            "avg_cs_adc": avg_cs9,
            "avg_kp": avg_kp9,
        },
    }


def rebuild_coach_memory(rows: list[dict] | None = None, write_disk: bool = True) -> dict:
    """
    Construye y guarda coach_memory.json leyendo SOLO partidas de Solo/Dúo de historial.csv:
      - 🔥 En forma / Pool Activo: >= 55% WR (en >= 3 partidas) o base inicial sin caer en frío.
      - ⚠️ Pick frío (quema LP): <= 40% WR en >= 4 partidas.
      - Tendencias reales de muertes, CS/m, KP% y mejor rol.
    """
    all_rows = rows if rows is not None else read_history(queue_filter="Solo/Dúo")
    lvl = compute_adaptive_level(all_rows)
    base_pool = sorted({normalize_champ_name(c) for c in get_base_pool() if c})
    base_set = set(base_pool)

    champ_stats: dict[str, dict] = {}
    role_counts: dict[str, int] = {}

    for g in all_rows:
        c = normalize_champ_name(g.get("Champ", ""))
        if not c:
            continue
        role = g.get("Rol", "ADC")
        role_counts[role] = role_counts.get(role, 0) + 1
        st = champ_stats.setdefault(
            c,
            {"champ": c, "games": 0, "wins": 0, "losses": 0, "known_results": 0, "d_sum": 0.0, "cs_sum": 0.0, "kp_sum": 0.0, "roles": {}},
        )
        st["games"] += 1
        st["d_sum"] += float(g.get("D", 0))
        st["cs_sum"] += float(g.get("CS_min", 0.0))
        st["kp_sum"] += float(g.get("KP", 0.0))
        st["roles"][role] = st["roles"].get(role, 0) + 1
        res = str(g.get("Resultado", "")).upper()
        if res == "V":
            st["wins"] += 1
            st["known_results"] += 1
        elif res == "D":
            st["losses"] += 1
            st["known_results"] += 1

    hot_pool: list[str] = []
    cold_picks: list[str] = []
    experimental_picks: list[str] = []
    champ_summary: dict[str, dict] = {}

    for c, st in champ_stats.items():
        n = st["games"]
        known = st["known_results"]
        wr = round((st["wins"] / known) * 100.0, 1) if known > 0 else None
        avg_d = round(st["d_sum"] / n, 2)
        avg_cs = round(st["cs_sum"] / n, 2)
        avg_kp = round(st["kp_sum"] / n, 1)
        main_role = max(st["roles"].items(), key=lambda x: x[1])[0] if st["roles"] else "ADC"

        # Clasificación dinámica
        is_cold = (known >= 4 and wr is not None and wr <= 40.0) or (
            known == 0 and n >= 4 and avg_d >= 7.0 and avg_kp < 42.0
        )
        is_hot = (known >= 3 and wr is not None and wr >= 55.0) or (
            known == 0 and n >= 3 and avg_d <= lvl["max_deaths"] and avg_kp >= lvl["min_kp"]
        )

        if is_cold:
            tier = "cold"
            cold_picks.append(c)
        elif is_hot:
            tier = "hot"
            hot_pool.append(c)
        elif c in base_set:
            tier = "hot"
            hot_pool.append(c)
        else:
            tier = "experimental"
            experimental_picks.append(c)

        champ_summary[c] = {
            "champ": c,
            "tier": tier,
            "games": n,
            "wins": st["wins"],
            "losses": st["losses"],
            "wr_pct": wr,
            "avg_deaths": avg_d,
            "avg_cs": avg_cs,
            "avg_kp": avg_kp,
            "main_role": main_role,
        }

    # Garantizar que los campeones base que aún no se han jugado estén en hot_pool (salvo si cayeron a cold)
    for base_c in base_pool:
        if base_c not in hot_pool and base_c not in cold_picks:
            hot_pool.append(base_c)

    # Ordenar hot_pool priorizando los promovidos con mejor WR y luego base
    hot_pool.sort(
        key=lambda c: (
            -(champ_summary.get(c, {}).get("wr_pct") or 54.0),
            -(champ_summary.get(c, {}).get("games") or 0),
            c,
        )
    )
    cold_picks.sort()

    best_role = max(role_counts.items(), key=lambda x: x[1])[0] if role_counts else "ADC"
    r9 = lvl["rolling_9"]
    if r9["count"] > 0:
        cs9_txt = f"{r9['avg_cs_adc']} CS/m" if r9["avg_cs_adc"] is not None else "N/A"
        learning_summary = (
            f"Rol principal: {best_role} · Últimas {r9['count']} rankeds: "
            f"{r9['avg_deaths']} muertes, {cs9_txt}, {r9['avg_kp']}% KP ({lvl['name']})."
        )
    elif base_pool:
        learning_summary = (
            f"Pool inicial configurado ({', '.join(base_pool)}). Al terminar tus rankeds el coach promoverá tus picks con ≥55% WR y marcará fríos ≤40% WR."
        )
    else:
        learning_summary = (
            "Modo adaptativo activo: juega tus primeras partidas (o agrega tus mains en ⚙️ Perfil) y el coach aprenderá tu pool automáticamente."
        )

    hot_txt = ", ".join(hot_pool[:6]) if hot_pool else "aprendiendo de tus partidas"
    cold_txt = ", ".join(cold_picks) if cold_picks else "ninguno"
    gemini_memory_prompt = (
        f"Memoria evolutiva del jugador ({lvl['name']}): "
        f"Pool en forma: {hot_txt}. "
        f"Picks fríos a evitar: {cold_txt}. {learning_summary}"
    )

    memory = {
        "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "total_ranked_games": len(all_rows),
        "active_level": lvl["name"],
        "best_role": best_role,
        "hot_pool": hot_pool,
        "cold_picks": cold_picks,
        "experimental_picks": experimental_picks,
        "champions": champ_summary,
        "learning_summary": learning_summary,
        "gemini_memory_prompt": gemini_memory_prompt,
    }

    if write_disk:
        try:
            mem_path = config.get_coach_memory_path()
            mem_path.parent.mkdir(parents=True, exist_ok=True)
            mem_path.write_text(
                json.dumps(memory, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    return memory


def get_saved_profile_analysis() -> dict | None:
    prof_path = config.get_profile_analysis_path("solo")
    if not prof_path.exists():
        return None
    try:
        data = json.loads(prof_path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) and data.get("ok") else None
    except Exception:
        return None


def merge_lcu_analysis_into_memory(analysis: dict, diagnosis: dict) -> dict:
    """
    Guarda el diagnóstico del perfil en accounts/<slug>/profile_analysis.json y alimenta
    coach_memory.json con los campeones reales en forma / fríos del jugador.
    """
    full_payload = {
        **analysis,
        "diagnosis": diagnosis,
        "analyzed_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    try:
        prof_path = config.get_profile_analysis_path("solo")
        prof_path.parent.mkdir(parents=True, exist_ok=True)
        prof_path.write_text(
            json.dumps(full_payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass

    mem = rebuild_coach_memory(write_disk=False)
    hot_set = list(mem.get("hot_pool", []))
    cold_set = list(mem.get("cold_picks", []))

    for c in analysis.get("cold_champs", []):
        nc = normalize_champ_name(c)
        if nc and nc not in cold_set:
            cold_set.append(nc)
        if nc in hot_set:
            hot_set.remove(nc)

    for c in analysis.get("hot_champs", []):
        nc = normalize_champ_name(c)
        if nc and nc not in hot_set and nc not in cold_set:
            hot_set.append(nc)

    mem["hot_pool"] = hot_set
    mem["cold_picks"] = sorted(cold_set)
    mem["best_role"] = analysis.get("main_role") or mem.get("best_role", "ADC")
    pm_role = analysis.get("profile_metrics") or {}
    role_g_cnt = int(pm_role.get("games") or analysis.get("games_analyzed", 0) or 0)
    role_lbl_m = mem["best_role"]
    is_sup_m = str(role_lbl_m).strip().lower() in ("support", "soporte", "sup", "utility")
    cs_seg = "" if is_sup_m else f" · {analysis.get('avg_cs_min', 0)} CS/m"
    mem["learning_summary"] = (
        f"Perfil ({analysis.get('rank_label', 'Sin clasificar')}): {role_g_cnt}p en {role_lbl_m} · "
        f"{analysis.get('recent_wr', 0)}% WR · "
        f"{analysis.get('avg_deaths', 0)} muertes{cs_seg} · {analysis.get('avg_pinks', 0)} Pinks/p."
    )
    hot_txt = ", ".join(hot_set[:6]) if hot_set else "aprendiendo"
    cold_txt = ", ".join(cold_set) if cold_set else "ninguno"
    rank_lbl = analysis.get("rank_label", "Sin clasificar")
    lvl_now = compute_adaptive_level(read_history(queue_filter="Solo/Dúo"))
    mem["active_level"] = lvl_now["name"]
    mem["gemini_memory_prompt"] = (
        f"Memoria evolutiva del jugador (Rango real: {rank_lbl} · {mem['active_level']}): "
        f"Calibra la profundidad táctica a su elo real ({rank_lbl}); evita consejos básicos si es Platino+. "
        f"Pool en forma: {hot_txt}. Picks fríos a evitar: {cold_txt}. {mem['learning_summary']}"
    )
    mem["updated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    try:
        mem_path = config.get_coach_memory_path()
        mem_path.parent.mkdir(parents=True, exist_ok=True)
        mem_path.write_text(
            json.dumps(mem, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    except Exception:
        pass

    return full_payload


def get_coach_memory(rows: list[dict] | None = None) -> dict:
    if rows is not None:
        return rebuild_coach_memory(rows=rows, write_disk=False)
    mem_path = config.get_coach_memory_path()
    if not mem_path.exists():
        return rebuild_coach_memory(write_disk=True)
    try:
        data = json.loads(mem_path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and "hot_pool" in data:
            return data
    except Exception:
        pass
    return rebuild_coach_memory(write_disk=True)


def get_champ_memory_status(champ: str, memory: dict | None = None) -> dict:
    """Clasifica un campeón en 'hot' (En forma / Confort), 'cold' (Pick frío) o 'experimental' (<5p)."""
    mem = memory or get_coach_memory()
    c = normalize_champ_name(champ)
    st = dict(mem.get("champions", {}).get(c, {}) or {})
    games = int(st.get("games", 0) or 0)
    wr = st.get("wr_pct")

    # Enriquecer con el volumen del perfil guardado si tiene más partidas del mismo campeón
    prof = get_saved_profile_analysis()
    is_top_role_champ = False
    if isinstance(prof, dict) and isinstance(prof.get("champions"), list):
        p_champs = prof["champions"]
        p_row = next((x for x in p_champs if normalize_champ_name(x.get("champ", "")) == c), None)
        if p_row:
            pg = int(p_row.get("games", 0) or 0)
            if pg > games:
                games = pg
                wr = p_row.get("wr_pct")
            p_role = str(p_row.get("role") or "").strip().lower()
            same_role_max = max(
                (int(x.get("games", 0) or 0) for x in p_champs if str(x.get("role") or "").strip().lower() == p_role),
                default=0,
            )
            if pg >= 6 and pg >= same_role_max:
                is_top_role_champ = True

    if c in mem.get("cold_picks", []) or (games >= 3 and wr is not None and float(wr) < 42.0):
        wr_txt = f"{wr}% WR en {games}p" if wr is not None else f"{games}p"
        return {"tier": "cold", "label": f"Pick frío ({wr_txt})", "games": games}

    # Confort: alto volumen y WR positivo (>=8p con >=50% WR, o pick más jugado del rol con >=6p y >=50% WR)
    if wr is not None and float(wr) >= 50.0 and (games >= 8 or (is_top_role_champ and games >= 6)):
        return {"tier": "hot", "label": f"Confort ({games}p)", "games": games}

    if c in mem.get("hot_pool", []):
        detail = f"{wr}% WR" if wr is not None else "En forma"
        return {"tier": "hot", "label": f"En forma ({detail})", "games": games}

    if games >= 5:
        wr_s = f" · {wr}% WR" if wr is not None else ""
        return {"tier": "experimental", "label": f"En rotación ({games}p{wr_s})", "games": games}

    return {"tier": "experimental", "label": f"Experimental ({games}p)", "games": games}


def get_recent_5_profile(rows: list[dict] | None = None) -> dict:
    """Promedio real de las últimas 5 partidas + punto débil + memoria evolutiva para Gemini."""
    all_rows = rows if rows is not None else read_history()
    lvl = compute_adaptive_level(all_rows)
    mem = get_coach_memory(rows if rows is not None else None)
    last_5 = all_rows[-5:]
    if not last_5:
        return {
            "count": 0,
            "level": lvl,
            "weakness": "Sin historial aún: enfocar en morir ≤ 4.5, farm ≥ 6.8 CS/m y KP ≥ 52%.",
            "prompt_line": mem.get("gemini_memory_prompt", ""),
        }

    n = len(last_5)
    avg_d = round(sum(g["D"] for g in last_5) / n, 2)
    avg_kp = round(sum(g["KP"] for g in last_5) / n, 1)
    adc5 = [g for g in last_5 if g.get("Rol") == "ADC"]
    avg_cs = round(sum(g["CS_min"] for g in adc5) / len(adc5), 2) if adc5 else None

    weaknesses = []
    if avg_d > lvl["max_deaths"]:
        weaknesses.append(f"muertes altas ({avg_d} vs meta ≤ {lvl['max_deaths']})")
    if avg_kp < lvl["min_kp"]:
        weaknesses.append(f"KP bajo ({avg_kp}% vs meta ≥ {int(lvl['min_kp'])}%)")
    if avg_cs is not None and avg_cs < lvl["min_cs"]:
        weaknesses.append(f"CS bajo ({avg_cs}/m vs meta ≥ {lvl['min_cs']}/m)")

    weakness_txt = "; ".join(weaknesses) if weaknesses else "cumpliendo metas (mantener consistencia)"
    cs_str = f"{avg_cs} CS/m" if avg_cs is not None else "N/A"
    prompt_line = (
        f"{mem.get('gemini_memory_prompt', '')} "
        f"Últimas {n} rankeds: {avg_d} muertes/p, {cs_str}, {avg_kp}% KP. Punto débil actual: {weakness_txt}."
    )
    return {
        "count": n,
        "avg_deaths": avg_d,
        "avg_cs_adc": avg_cs,
        "avg_kp": avg_kp,
        "level": lvl,
        "weakness": weakness_txt,
        "prompt_line": prompt_line,
    }


def _build_queue_memory_view(queue_rows: list[dict], queue_name: str) -> dict:
    """Construye el resumen de Memoria del Coach aislado estrictamente a la cola seleccionada."""
    if not queue_rows:
        return {
            "hot_pool": [],
            "cold_picks": [],
            "learning_summary": f"Sin partidas registradas en {queue_name} todavía.",
        }
    if queue_name == "Solo/Dúo":
        mem_sd = dict(get_coach_memory())
        role_cnt_sd: dict[str, int] = {}
        for g in queue_rows:
            rl = _norm_habit_role(g.get("Rol"))
            role_cnt_sd[rl] = role_cnt_sd.get(rl, 0) + 1
        top_r_sd = max(role_cnt_sd.items(), key=lambda x: x[1])[0] if role_cnt_sd else _norm_habit_role(mem_sd.get("best_role"))
        r_games_sd = role_cnt_sd.get(top_r_sd, len(queue_rows))
        role_es_sd = {"Top": "TOP", "Jungla": "JUNGLA", "Mid": "MID", "ADC": "ADC", "Support": "SOPORTE"}.get(top_r_sd, top_r_sd.upper())
        ls = str(mem_sd.get("learning_summary") or "")
        if "en últimas " in ls:
            import re as _re_mem
            mem_sd["learning_summary"] = _re_mem.sub(r"en últimas \d+p", f"({r_games_sd}p en {role_es_sd})", ls)
        return mem_sd

    role_cnt: dict[str, int] = {}
    champ_stats: dict[str, dict] = {}
    for g in queue_rows:
        rl = str(g.get("Rol") or "ADC")
        role_cnt[rl] = role_cnt.get(rl, 0) + 1
        c = normalize_champ_name(g.get("Champ", ""))
        if not c or c == "Sin elegir":
            continue
        st = champ_stats.setdefault(c, {"g": 0, "w": 0, "d": 0})
        st["g"] += 1
        if str(g.get("Resultado", "")).upper() == "V":
            st["w"] += 1
        st["d"] += int(g.get("D", 0) or 0)

    top_role = max(role_cnt.items(), key=lambda x: x[1])[0] if role_cnt else "ADC"
    hot_p = sorted(
        [c for c, s in champ_stats.items() if s["g"] >= 2 and (s["w"] / s["g"]) >= 0.5],
        key=lambda c: (-(champ_stats[c]["w"] / champ_stats[c]["g"]), -champ_stats[c]["g"]),
    )[:4]
    cold_p = sorted(
        [c for c, s in champ_stats.items() if s["g"] >= 2 and (s["w"] / s["g"]) < 0.45],
        key=lambda c: ((champ_stats[c]["w"] / champ_stats[c]["g"]), -champ_stats[c]["g"]),
    )[:4]
    return {
        "hot_pool": hot_p,
        "cold_picks": cold_p,
        "learning_summary": f"Cola {queue_name} · Rol principal: {top_role} · {len(queue_rows)} partidas registradas.",
    }


def has_pending_live_ranked(queue_filter: str = "Solo/Dúo", min_age_seconds: int = 120) -> bool:
    """Devuelve True si existe alguna partida de Solo/Dúo o Flexible aún en snapshot live_client (>2 min)."""
    if queue_filter not in ("Solo/Dúo", "Flexible"):
        return False
    rows = read_history()
    if not rows:
        return False
    details = _load_match_details()
    now = datetime.now()
    for r in reversed(rows[-40:]):
        if str(r.get("Cola", "")).strip() != queue_filter:
            continue
        mid = str(r.get("Match_ID", "")).strip()
        legacy_key = f"{r.get('Fecha', '')}_{r.get('Champ', '')}"
        det = (details.get(mid) if mid else None) or details.get(legacy_key)
        is_pending = (not mid) or (isinstance(det, dict) and det.get("source") == "live_client")
        if not is_pending:
            continue
        fecha_str = str(r.get("Fecha", "")).strip()
        try:
            dt = datetime.strptime(fecha_str, "%Y-%m-%d %H:%M")
            if (now - dt).total_seconds() >= min_age_seconds:
                return True
        except Exception:
            return True
    return False


def get_block_summary(rows: list[dict] | None = None, queue_filter: str = "Solo/Dúo") -> dict:
    """Calcula el progreso del bloque (1/3, 2/3, 3/3) separado estrictamente por Cola (Solo/Dúo, Flexible, Normal, ARAM)."""
    q_norm = _normalize_queue_name(queue_filter)
    all_unfiltered = rows if rows is not None else read_history()
    queue_counts = {q: 0 for q in VALID_QUEUES}
    for r in all_unfiltered:
        qc = _normalize_queue_name(r.get("Cola", "Solo/Dúo"))
        queue_counts[qc] = queue_counts.get(qc, 0) + 1

    all_rows = [r for r in all_unfiltered if _normalize_queue_name(r.get("Cola", "Solo/Dúo")) == q_norm]
    adaptive = compute_adaptive_level(all_rows)
    memory = _build_queue_memory_view(all_rows, q_norm)
    hot_set = set(memory.get("hot_pool", []))
    cold_set = set(memory.get("cold_picks", []))
    total = len(all_rows)

    if total == 0:
        return {
            "queue": q_norm,
            "queue_counts": queue_counts,
            "total_games": 0,
            "block_number": 1,
            "block_progress": 0,
            "block_label": "0/3",
            "block_complete": False,
            "adaptive": adaptive,
            "memory": memory,
            "adherence_label": None,
            "last_3": [],
            "checklist": None,
            "error_1": f"Aún no hay partidas de {q_norm} guardadas en historial.csv.",
            "next_rule": f"Al terminar tu próxima partida de {q_norm} se guardará aquí sin mezclarse con otras colas.",
        }

    rem = total % 3
    block_progress = 3 if rem == 0 else rem
    block_number = (total - 1) // 3 + 1
    last_3 = all_rows[-3:]

    n = len(last_3)
    good_pick_count = sum(1 for g in last_3 if normalize_champ_name(g["Champ"]) not in cold_set)
    in_hot_count = sum(1 for g in last_3 if normalize_champ_name(g["Champ"]) in hot_set)
    avg_deaths = round(sum(g["D"] for g in last_3) / n, 2)
    avg_kp = round(sum(g["KP"] for g in last_3) / n, 1)

    farm_games = [g for g in last_3 if g.get("Rol") not in ("Support", "SUP")]
    avg_cs_adc = (
        round(sum(g["CS_min"] for g in farm_games) / len(farm_games), 2)
        if farm_games
        else None
    )

    is_aram = q_norm == "ARAM"
    max_d = 9.0 if is_aram else adaptive["max_deaths"]
    min_cs = 0.0 if is_aram else adaptive["min_cs"]
    min_kp = 65.0 if is_aram else adaptive["min_kp"]

    def _role_targets_for_game(raw_rol: str) -> tuple[float, float, float]:
        """Metas (max_deaths, min_cs, min_kp) calibradas al rol real de cada partida en Grieta."""
        if is_aram:
            return 9.0, 0.0, 65.0
        rl = str(raw_rol or "").strip().lower()
        if rl in ("support", "sup", "soporte", "utility"):
            return max_d + 0.5, 0.0, min(62.0, min_kp + 4.0)
        if rl in ("jungla", "jungle", "jg"):
            return max_d, max(5.4, round(min_cs - 0.8, 1)), min(60.0, min_kp + 3.0)
        if rl in ("top",):
            return max_d, max(6.0, round(min_cs - 0.4, 1)), max(42.0, min_kp - 6.0)
        return max_d, min_cs, min_kp

    pool_ok = True if is_aram else (good_pick_count == n)
    deaths_ok = avg_deaths <= max_d
    # Evaluar CS del bloque respetando el rol real de cada partida (no castigar Jungla ni Soporte con 6.8 de ADC)
    if is_aram:
        cs_ok = True
    elif farm_games:
        cs_passed_games = sum(
            1 for g in farm_games if float(g.get("CS_min", 0.0) or 0.0) >= _role_targets_for_game(g.get("Rol", ""))[1]
        )
        cs_ok = (cs_passed_games == len(farm_games)) or (avg_cs_adc is not None and avg_cs_adc >= min_cs)
    else:
        cs_ok = True
    kp_ok = avg_kp >= min_kp

    if is_aram:
        if not kp_ok:
            error_1 = f"Baja participación en peleas de ARAM ({avg_kp}% KP vs meta ≥ {int(min_kp)}%)."
            next_rule = "Acompaña cada pelea en equipo y resetea solo cuando tengas suficiente oro para ítem."
        elif not deaths_ok:
            error_1 = f"Demasiadas muertes en ARAM ({avg_deaths} vs meta ≤ {int(max_d)})."
            next_rule = "Evita morir antes de tener definitivo o cuando tu equipo no pueda seguir la pelea."
        else:
            error_1 = "Buen rendimiento en ARAM: buena participación en peleas y muertes controladas."
            next_rule = "Usa ARAM para practicar teamfights, posicionamiento y esquivar skillshots."
    elif not pool_ok:
        cold_used = [g["Champ"] for g in last_3 if normalize_champ_name(g["Champ"]) in cold_set]
        error_1 = f"Jugaste picks fríos que queman LP ({', '.join(cold_used)})."
        next_rule = f"Evita {', '.join(cold_used)} y prioriza tu Pool Activo ({', '.join(memory['hot_pool'][:4])})."
    elif not deaths_ok:
        error_1 = f"Demasiadas muertes promedio ({avg_deaths} vs meta ≤ {max_d})."
        next_rule = "Juega detrás de tu frontline y corta la sesión si llegas a 7+ muertes en una partida."
    elif not kp_ok:
        error_1 = f"Baja participación en peleas ({avg_kp}% KP vs meta ≥ {int(min_kp)}%)."
        next_rule = "Rota a Mid al minuto 14 con 1 Pink y llega 20 segundos antes a cada dragón."
    elif not cs_ok and avg_cs_adc is not None:
        error_1 = f"Farmeo bajo ({avg_cs_adc} CS/m vs meta ≥ {min_cs})."
        next_rule = "Prioriza oleadas/campamentos seguros y no regales CS por peleas sin objetivo."
    else:
        error_1 = f"Sin errores críticos: cumpliste todas las metas de {adaptive['name']}."
        next_rule = "Mantén este nivel en 2 bloques seguidos para subir al siguiente rango de metas."

    def _grade_match(g: dict, g_deaths: bool, g_cs: bool, g_kp: bool) -> tuple[str, str]:
        k, d, a = int(g["K"]), int(g["D"]), int(g["A"])
        kda = (k + a) / max(1, d)
        score = 50
        if g_deaths:
            score += 18
        elif d >= 9:
            score -= 18
        if g_cs:
            score += 14
        if g_kp:
            score += 12
        if kda >= 4.0:
            score += 14
        elif kda >= 2.5:
            score += 6
        elif kda < 1.3:
            score -= 12
        if g.get("Resultado") == "V":
            score += 6
        if score >= 94:
            grade = "S+"
        elif score >= 84:
            grade = "S"
        elif score >= 70:
            grade = "A"
        elif score >= 52:
            grade = "B"
        else:
            grade = "C"

        # Diagnóstico breve de 1 línea para revisión post-partida (calibrado para ARAM vs Grieta)
        if is_aram:
            if d >= 10 or not g_deaths:
                verdict = f"Demasiadas muertes en ARAM ({d}): gestiona mejor tus resets en base y no regales kills antes de pelear 5v5."
            elif not g_kp:
                verdict = f"Participación baja en ARAM ({g['KP']}% KP): acompaña los engages y mantén presencia en cada teamfight."
            elif grade in ("S+", "S"):
                verdict = f"Partidaza en ARAM ({k}/{d}/{a}, {kda:.1f} KDA): excelente ritmo de peleas en equipo e impacto."
            else:
                verdict = f"Partida sólida en ARAM ({k}/{d}/{a}, {g['KP']}% KP): buen equilibrio entre daño, resets y peleas 5v5."
        else:
            rol_n = _norm_habit_role(g.get("Rol"))
            if d >= 8:
                v_score = float(g.get("Vision", 0) or 0)
                dur_m = max(1.0, float(g.get("Duracion_min", 25) or 25))
                vspm_g = v_score / dur_m
                pinks_g = int(g.get("Pinks", 0) or 0)
                is_sup_g = rol_n == "Support"
                good_vision = (
                    (is_sup_g and (vspm_g >= 1.5 or v_score >= 35 or pinks_g >= 3))
                    or (not is_sup_g and (v_score >= 60 or vspm_g >= 1.0))
                )
                if rol_n == "Top":
                    verdict = f"Demasiadas muertes ({d}): evita la 'jugada de venganza' tras morir y gestiona la oleada antes de tradear o usar TP."
                elif rol_n == "Jungla":
                    verdict = f"Demasiadas muertes ({d}): no fuerces objetivos ni invasiones sin prioridad de líneas; prioriza secuencia limpia de campamentos."
                elif rol_n == "Mid":
                    verdict = f"Demasiadas muertes ({d}): empuja antes de rotar y usa tu Recall de 4 s para volver a base sin exponerte."
                elif rol_n == "Support":
                    verdict = (
                        f"Demasiadas muertes ({d}): rota solo con tu ADC seguro y evita sobreextenderte sin tu equipo."
                        if good_vision
                        else f"Demasiadas muertes ({d}): aprovecha Pinks (40g) y Faelights y jamás entres solo a jungla oscura."
                    )
                else:
                    verdict = (
                        f"Demasiadas muertes ({d}): prioriza posicionamiento seguro y rota a Mid con tu Soporte tras min 14."
                        if good_vision
                        else f"Demasiadas muertes ({d}): estampa oleada antes de backear y evita peleas sin visión."
                    )
            elif not g_kp:
                if rol_n == "Top":
                    verdict = f"Participación baja ({g['KP']}% KP): presiona el lado opuesto al objetivo y guarda tu TP potenciado para la pelea clave."
                elif rol_n == "Jungla":
                    verdict = f"Participación baja ({g['KP']}% KP): apoya tu lado fuerte (strongside) y castiga cross-map cuando el jungla rival aparezca lejos."
                elif rol_n == "Mid":
                    verdict = f"Participación baja ({g['KP']}% KP): empuja oleada antes de rotar y aprovecha el Recall de 4 s para llegar primero a objetivos."
                elif rol_n == "Support":
                    verdict = f"Participación baja ({g['KP']}% KP): rota con oleada estampada y prepara Pinks (40g) + Faelights antes de cada objetivo."
                else:
                    verdict = f"Participación baja ({g['KP']}% KP): rota a Mid tras min 14 junto a tu Soporte para llegar primero a objetivos."
            elif not g_cs and rol_n != "Support":
                if rol_n == "Top":
                    verdict = f"Farmeo bajo ({g['CS_min']} CS/m): aplica slow push de 3ª oleada para back limpio y freeze con ventaja sin regalar niveles."
                elif rol_n == "Jungla":
                    verdict = f"Farmeo bajo ({g['CS_min']} CS/m): secuencia tus campamentos en línea recta para evolucionar rápido tu mascota."
                elif rol_n == "Mid":
                    verdict = f"Farmeo bajo ({g['CS_min']} CS/m): empuja siempre antes de rotar (sin perder 2 oleadas) y pasa a línea lateral tras min 14."
                else:
                    verdict = f"Farmeo bajo ({g['CS_min']} CS/m): pelea prioridad nivel 2 y estampa la oleada antes de volver a base."
            elif grade in ("S+", "S"):
                verdict = f"Partidaza ({k}/{d}/{a}, {kda:.1f} KDA): excelente control de muertes e impacto."
            else:
                verdict = f"Partida sólida ({k}/{d}/{a}, {g['KP']}% KP): mantén consistencia para subir."
        return grade, verdict

    all_details = _load_match_details()

    all_notes = load_match_notes()

    def _enrich_rows(row_list: list[dict]) -> list[dict]:
        out = []
        for g in reversed(row_list):
            c = normalize_champ_name(g["Champ"])
            g_max_d, g_min_cs, g_min_kp = _role_targets_for_game(g.get("Rol", ""))
            g_pool = True if is_aram else (c not in cold_set)
            g_deaths = g["D"] <= g_max_d
            g_cs = True if (is_aram or g_min_cs <= 0.0) else (g["CS_min"] >= g_min_cs)
            g_kp = g["KP"] >= g_min_kp
            if is_aram:
                passed = sum([g_deaths, g_kp])
                total_tk = 2
                tk_icons = "".join("✅" if ok else "❌" for ok in (g_deaths, g_kp))
                tk_details = [
                    {
                        "ok": g_deaths,
                        "label": "Muertes (ARAM)",
                        "tip": f"{g['D']} muertes (meta ARAM: ≤ {int(g_max_d)})",
                    },
                    {
                        "ok": g_kp,
                        "label": "Participación (KP%)",
                        "tip": f"{g['KP']}% KP (meta ARAM: ≥ {int(g_min_kp)}%)",
                    },
                ]
            else:
                passed = sum([g_pool, g_deaths, g_cs, g_kp])
                total_tk = 4
                tk_icons = "".join("✅" if ok else "❌" for ok in (g_pool, g_deaths, g_cs, g_kp))
                cs_tip = (
                    "Rol Soporte: no se exige CS/m"
                    if g_min_cs <= 0.0
                    else f"{g['CS_min']} CS/m (meta {g.get('Rol', 'Carril')}: ≥ {g_min_cs} CS/m)"
                )
                tk_details = [
                    {
                        "ok": g_pool,
                        "label": "Pool de Campeones",
                        "tip": f"{c} está dentro de tu pool saludable" if g_pool else f"{c} está marcado como pick frío (≤40% WR)",
                    },
                    {
                        "ok": g_deaths,
                        "label": "Control de Muertes",
                        "tip": f"{g['D']} muertes (meta {g.get('Rol', 'Carril')}: ≤ {g_max_d:g})",
                    },
                    {
                        "ok": g_cs,
                        "label": "Farmeo (CS/m)" if g_min_cs > 0.0 else "Rol Soporte",
                        "tip": cs_tip,
                    },
                    {
                        "ok": g_kp,
                        "label": "Participación (KP%)",
                        "tip": f"{g['KP']}% KP (meta {g.get('Rol', 'Carril')}: ≥ {int(g_min_kp)}%)",
                    },
                ]
            grade, verdict = _grade_match(g, g_deaths, g_cs, g_kp)
            legacy_key = f"{g.get('Fecha', '')}|{c}"
            mkey = str(g.get("Match_ID") or "").strip() or legacy_key
            raw_det = all_details.get(mkey) or all_details.get(legacy_key)
            if isinstance(raw_det, dict):
                if config.ACCOUNT_NAME:
                    acc_l = config.ACCOUNT_NAME.strip().lower()
                    acc_base = acc_l.split("#", 1)[0].strip()
                    all_p = list(raw_det.get("allies") or []) + list(raw_det.get("enemies") or [])
                    matched_active = any(
                        str(p.get("name") or "").strip().lower() in (acc_l, acc_base)
                        for p in all_p
                        if isinstance(p, dict)
                    )
                    if matched_active:
                        raw_det = {
                            **raw_det,
                            "allies": [
                                {**p, "is_me": str(p.get("name") or "").strip().lower() in (acc_l, acc_base)}
                                for p in (raw_det.get("allies") or [])
                            ],
                            "enemies": [
                                {**p, "is_me": str(p.get("name") or "").strip().lower() in (acc_l, acc_base)}
                                for p in (raw_det.get("enemies") or [])
                            ],
                        }
            vis_val = g.get("Vision", "")
            pinks_val = g.get("Pinks", "")
            res_filled = str(g.get("Resultado", "") or "").strip().upper()
            if isinstance(raw_det, dict):
                # Rellenar Resultado y Visión/Pinks desde match_details.json si faltaban en filas antiguas del CSV
                if res_filled not in ("V", "D"):
                    aw = raw_det.get("ally_win")
                    if aw is None:
                        aw = ((raw_det.get("teams_summary") or {}).get("ally") or {}).get("win")
                    if aw is True:
                        res_filled = "V"
                    elif aw is False:
                        res_filled = "D"
                if not is_aram and (vis_val == "" or pinks_val == ""):
                    me_p = next((p for p in (raw_det.get("allies") or []) if isinstance(p, dict) and p.get("is_me")), None)
                    if me_p:
                        if vis_val == "":
                            wv = me_p.get("ward_score", me_p.get("vision", ""))
                            if wv != "" and wv is not None:
                                vis_val = int(round(float(wv)))
                        if pinks_val == "":
                            pv = me_p.get("pinks", "")
                            if pv != "" and pv is not None:
                                pinks_val = int(pv)
                # Unificar NOTA del Historial con FORGE del 5v5 (fuente única de verdad para la fila TÚ)
                me_p_grade = next(
                    (
                        p
                        for p in (list(raw_det.get("allies") or []) + list(raw_det.get("enemies") or []))
                        if isinstance(p, dict) and p.get("is_me")
                    ),
                    None,
                )
                if me_p_grade:
                    fg = str(me_p_grade.get("forge_grade") or "").strip()
                    if not fg and me_p_grade.get("score") is not None:
                        sc_v = int(round(float(me_p_grade["score"]) * (10 if float(me_p_grade["score"]) <= 10 else 1)))
                        fg = "S+" if sc_v >= 92 else ("S" if sc_v >= 85 else ("A" if sc_v >= 72 else ("B" if sc_v >= 55 else "C")))
                    if fg in ("S+", "S", "A", "B", "C"):
                        grade = fg
                try:
                    from draft_review import analyze_post_game_draft
                    d_rev = analyze_post_game_draft({**g, "Resultado": res_filled}, raw_det)
                    if d_rev:
                        raw_det = {**raw_det, "draft_review": d_rev}
                except Exception:
                    pass
            out.append(
                {
                    **g,
                    "Resultado": res_filled,
                    "Vision": "" if is_aram else vis_val,
                    "Pinks": "" if is_aram else pinks_val,
                    "match_key": mkey,
                    "champion_icon": get_champion_icon(c),
                    "detail": raw_det,
                    "note": all_notes.get(mkey) or all_notes.get(legacy_key),
                    "grade": grade,
                    "verdict": verdict,
                    "tickets": {
                        "pool": g_pool,
                        "deaths": g_deaths,
                        "cs": g_cs,
                        "kp": g_kp,
                        "passed": passed,
                        "total": total_tk,
                        "icons": tk_icons,
                        "details": tk_details,
                    },
                }
            )
        return out

    enriched_last_3 = _enrich_rows(last_3)
    enriched_all = _enrich_rows(all_rows[-50:])
    trend_points = [
        {
            "champ": g["Champ"],
            "deaths": g["D"],
            "cs_min": g["CS_min"],
            "kp": g["KP"],
            "res": g.get("Resultado", ""),
        }
        for g in all_rows[-12:]
    ]

    if is_aram:
        block_passed = sum([deaths_ok, kp_ok])
        adherence_label = f"Cumplimiento: {block_passed}/2 ✅"
    else:
        block_passed = sum([pool_ok, deaths_ok, cs_ok, kp_ok])
        adherence_label = f"Cumplimiento: {block_passed}/4 ✅"

    return {
        "queue": q_norm,
        "queue_counts": queue_counts,
        "total_games": total,
        "block_number": block_number,
        "block_progress": block_progress,
        "block_label": f"{block_progress}/3",
        "block_complete": block_progress == 3 and total >= 3,
        "adaptive": adaptive,
        "memory": memory,
        "adherence_label": adherence_label,
        "last_3": enriched_last_3,
        "all_games": enriched_all,
        "trend_points": trend_points,
        "checklist": {
            "pool": {
                "ok": pool_ok,
                "value": (
                    f"{in_hot_count}/{n} mains · 0 fríos"
                    if pool_ok
                    else f"{n - good_pick_count} pick frío (evitar)"
                ),
            },
            "deaths": {"ok": deaths_ok, "value": f"{avg_deaths} (≤ {max_d})"},
            "cs_adc": {
                "ok": cs_ok,
                "value": f"{avg_cs_adc} (≥ {min_cs})" if avg_cs_adc is not None else "N/A (Soporte)",
            },
            "kp": {"ok": kp_ok, "value": f"{avg_kp}% (≥ {int(min_kp)}%)"},
        },
        "error_1": error_1,
        "next_rule": next_rule,
    }


def _dedup_history_rows(rows: list[dict]) -> list[dict]:
    """
    Elimina filas fantasma sin Match_ID cuando ya existe su par enriquecido con Match_ID,
    heredando SIEMPRE el LP_delta capturado en vivo si la fila enriquecida venía sin LP_delta.
    """
    enriched = [dict(r) for r in rows if str(r.get("Match_ID") or "").strip()]
    enriched_by_id: dict[str, dict] = {}
    ordered_enriched: list[dict] = []
    for r in enriched:
        mid = str(r.get("Match_ID") or "").strip()
        if mid in enriched_by_id:
            if not enriched_by_id[mid].get("LP_delta") and r.get("LP_delta"):
                enriched_by_id[mid]["LP_delta"] = r["LP_delta"]
            continue
        enriched_by_id[mid] = r
        ordered_enriched.append(r)

    def _same_match(live_r: dict, enr_r: dict) -> bool:
        if str(enr_r.get("Cola") or "") != str(live_r.get("Cola") or ""):
            return False
        if str(enr_r.get("Champ") or "") != str(live_r.get("Champ") or ""):
            return False
        if abs(int(enr_r.get("K", 0) or 0) - int(live_r.get("K", 0) or 0)) > 1:
            return False
        if abs(int(enr_r.get("D", 0) or 0) - int(live_r.get("D", 0) or 0)) > 1:
            return False
        if abs(int(enr_r.get("A", 0) or 0) - int(live_r.get("A", 0) or 0)) > 1:
            return False
        if abs(float(enr_r.get("Duracion_min", 0.0) or 0.0) - float(live_r.get("Duracion_min", 0.0) or 0.0)) > 2.5:
            return False
        # Tolerar cruce de medianoche (ej. 23:55 vs 00:01 -> hasta 120 min de diferencia)
        try:
            d1 = datetime.strptime(str(live_r.get("Fecha") or "")[:16], "%Y-%m-%d %H:%M")
            d2 = datetime.strptime(str(enr_r.get("Fecha") or "")[:16], "%Y-%m-%d %H:%M")
            return abs((d1 - d2).total_seconds()) <= 7200.0
        except Exception:
            return str(enr_r.get("Fecha") or "")[:10] == str(live_r.get("Fecha") or "")[:10]

    # Primero heredar LP_delta desde cualquier fila live_client hacia su par enriquecido
    ghost_indices: set[int] = set()
    for idx, r in enumerate(rows):
        if str(r.get("Match_ID") or "").strip():
            continue
        for e in ordered_enriched:
            if _same_match(r, e):
                if not str(e.get("LP_delta") or "").strip() and str(r.get("LP_delta") or "").strip():
                    e["LP_delta"] = str(r.get("LP_delta")).strip()
                ghost_indices.add(idx)
                break

    out: list[dict] = []
    seen_ids: set[str] = set()
    for idx, r in enumerate(rows):
        if idx in ghost_indices:
            continue
        mid = str(r.get("Match_ID") or "").strip()
        if mid:
            if mid in seen_ids:
                continue
            seen_ids.add(mid)
            out.append(enriched_by_id[mid])
        else:
            out.append(r)
    return out


def compute_loss_streak(items: list) -> int:
    """
    Calcula la racha ACTUAL de derrotas consecutivas ordenando de más reciente a más antigua.
    Soporta listas de dicts (historial / Match-V5) o strings ('V'/'D').
    Corta inmediatamente en la primera Victoria y devuelve 0 si la partida más reciente fue Victoria.
    """
    if not items:
        return 0
    if isinstance(items[0], dict):
        cleaned = _dedup_history_rows(list(items))
        # Si traen timestamp o Fecha, ordenar estrictamente de más reciente a más antigua
        has_ts = any(
            (x.get("gameEndTimestamp") or x.get("gameCreation") or x.get("Fecha"))
            for x in cleaned
        )
        if has_ts:
            def _sort_key(x: dict):
                ts = int(x.get("gameEndTimestamp") or x.get("gameCreation") or 0)
                f_str = str(x.get("Fecha") or "").strip()
                return (ts, f_str)
            cleaned.sort(key=_sort_key, reverse=True)
        ordered = cleaned
    else:
        ordered = list(items)

    streak = 0
    for g in ordered:
        if isinstance(g, dict):
            if "Resultado" in g and str(g.get("Resultado") or "").strip():
                res = str(g.get("Resultado")).strip().upper()
            elif "win" in g:
                res = "V" if bool(g.get("win")) else "D"
            else:
                res = ""
        else:
            res = str(g or "").strip().upper()

        if res in ("D", "LOSS", "L", "FALSE", "0"):
            streak += 1
        elif res in ("V", "WIN", "W", "TRUE", "1"):
            break
        else:
            break
    return streak


def get_recent_loss_streak(queue_filter: str | None = None) -> int:
    """Cuenta cuántas derrotas seguidas ('D') lleva el jugador en sus últimas partidas reales de la cola activa."""
    rows = read_history(queue_filter=queue_filter)
    return compute_loss_streak(rows)


def resolve_live_mission_context(live_data: dict | None, fallback_queue: str = "Solo/Dúo") -> dict | None:
    """
    Compara estrictamente el rol y la cola REALES de la partida en vivo contra la Misión Prioritaria activa.
    100% solo lectura sobre training_mission.json: jamás cuenta la partida ni muta el objetivo congelado.
    Si difiere el rol o la cola, devuelve paused=True con 'Misión pausada · rol/cola diferente'.
    """
    if not isinstance(live_data, dict):
        return None
    game_mode = str(live_data.get("game_mode", "CLASSIC")).upper()
    if game_mode in ("ARAM", "KIWI"):
        return None
    try:
        import missions as _missions
        store = _missions._load_mission_store()
    except Exception:
        return None

    me = live_data.get("me", {}) or {}
    role_now = _norm_habit_role(str(me.get("role") or ""))
    raw_q = str(live_data.get("queue_label") or "").strip()
    q_now = _normalize_queue_name(raw_q) if raw_q else ""

    fb_q = _normalize_queue_name(fallback_queue) if fallback_queue else "Solo/Dúo"
    if fb_q not in ("Solo/Dúo", "Flexible"):
        fb_q = "Solo/Dúo"
    other_q = "Flexible" if fb_q == "Solo/Dúo" else "Solo/Dúo"

    # Prioridad de búsqueda solo lectura: 1) cola real si es ranked, 2) cola seleccionada, 3) la otra cola ranked
    search_order: list[str] = []
    if q_now in ("Solo/Dúo", "Flexible"):
        search_order.append(q_now)
    for cand_q in (fb_q, other_q):
        if cand_q not in search_order:
            search_order.append(cand_q)

    act = None
    act_q = ""
    for cand_q in search_order:
        q_bucket = store.get(cand_q) if isinstance(store, dict) else None
        cand_act = q_bucket.get("active") if isinstance(q_bucket, dict) else None
        if isinstance(cand_act, dict):
            act = dict(cand_act)
            act_q = cand_q
            break

    if not act:
        return None

    act_role = _norm_habit_role(act.get("role"))
    act_role_es = str(act.get("role_es") or act_role)
    prog = int(act.get("progress", 0) or 0)
    tg = int(act.get("target_games", 5) or 5)

    matches_queue = bool(q_now and q_now == act_q)
    matches_role = bool(role_now and role_now == act_role)
    paused = not (matches_queue and matches_role)

    pause_label = "Misión pausada · rol/cola diferente" if paused else ""
    if paused:
        q_disp = q_now or "otra cola"
        r_disp = role_now or "otro rol"
        pause_detail = (
            f"Partida actual: {q_disp} ({r_disp}). "
            f"Tu misión activa es en {act_q} ({act_role_es}) y sigue intacta ({prog}/{tg})."
        )
    else:
        pause_detail = ""

    return {
        "status": "paused" if paused else "active",
        "paused": paused,
        "matches_queue": matches_queue,
        "matches_role": matches_role,
        "live_queue": q_now,
        "live_role": role_now,
        "mission_queue": act_q,
        "mission_role": act_role,
        "pause_label": pause_label,
        "pause_detail": pause_detail,
        "active": act,
    }


def build_live_micro_challenge(live_data: dict, pink_bought: bool = False) -> dict:
    """
    Genera 1 solo Micro-Reto personalizado para esta partida basado en el punto débil real
    del jugador (análisis de perfil / promedio móvil) y su estado en vivo.
    """
    me = live_data.get("me", {}) or {}
    role = str(me.get("role", "ADC"))
    game_mode = str(live_data.get("game_mode", "CLASSIC")).upper()
    game_sec = float(live_data.get("game_time_sec", 0.0) or 0.0)
    deaths = int(me.get("deaths", 0) or 0)
    cs_min = float(me.get("cs_per_min", 0.0) or 0.0)
    kp_pct = float(me.get("kp_pct", 0.0) or 0.0)

    # En ARAM usar una meta propia de teamfights (jamás "Máx. 2 muertes antes del min 15")
    if game_mode in ("ARAM", "KIWI"):
        ok_aram = (kp_pct >= 60.0) or (game_sec < 180.0)
        return {
            "title": "❄️ Misión ARAM: Participación ≥ 60% KP en teamfights",
            "detail": f"Actual: {kp_pct:.0f}% KP · Acompaña los engages y aprovecha cada pelea en equipo.",
            "status": "ok" if ok_aram else "warn",
            "badge": "✅ En ritmo" if ok_aram else "🔥 Súmate a peleas",
        }

    # Unificación con 🎯 Misión Prioritaria (5 Partidas): comparar estrictamente rol y cola reales
    lm = resolve_live_mission_context(live_data)
    if isinstance(lm, dict) and isinstance(lm.get("active"), dict):
        act = lm["active"]
        prog = int(act.get("progress", 0) or 0)
        tg = int(act.get("target_games", 5) or 5)
        mk = str(act.get("metric_key") or "deaths")
        t_val = float(act.get("target_value", 0.0) or 0.0)
        if lm.get("paused"):
            return {
                "title": "⏸ Misión pausada · rol/cola diferente",
                "detail": lm.get("pause_detail") or f"Esta partida no cuenta para tu misión {prog}/{tg}.",
                "status": "warn",
                "badge": "⏸ Pausada",
                "paused": True,
            }
        role_es = str(act.get("role_es") or lm.get("mission_role") or role)
        if mk == "deaths":
            ok = deaths <= t_val
            return {
                "title": f"🎯 Misión {prog}/{tg}: ≤ {t_val:.1f} muertes",
                "detail": f"Llevas {deaths} muertes ({live_data.get('game_time_str', '00:00')}) · Misión 5p en {role_es}.",
                "status": "ok" if ok else "bad",
                "badge": "✅ En meta" if ok else "❌ Superado",
            }
        if mk == "cs_min":
            ok = (cs_min >= t_val) or (game_sec < 180.0)
            return {
                "title": f"🎯 Misión {prog}/{tg}: ≥ {t_val:.1f} CS/m",
                "detail": f"Actual: {cs_min:.1f} CS/m · Misión 5p en {role_es}.",
                "status": "ok" if ok else "warn",
                "badge": "✅ En meta" if ok else "⏳ Sube farm",
            }
        if mk == "vspm":
            vspm_now = round(float(me.get("ward_score", 0.0) or 0.0) / max(1.0, game_sec / 60.0), 2)
            ok = (vspm_now >= t_val) or (game_sec < 240.0)
            return {
                "title": f"🎯 Misión {prog}/{tg}: ≥ {t_val:.2f} vis/m",
                "detail": f"Actual: {vspm_now:.2f} vis/m · Misión 5p en {role_es}.",
                "status": "ok" if ok else "warn",
                "badge": "✅ En meta" if ok else "⏳ Más visión",
            }
        if mk == "pinks":
            return {
                "title": f"🎯 Misión {prog}/{tg}: ≥ {t_val:.1f} Pinks/p",
                "detail": f"Misión 5p en {role_es} · Coloca Pinks en accesos útiles (se confirma al terminar vía Match-V5).",
                "status": "ok" if pink_bought else "warn",
                "badge": "✅ Pink listo" if pink_bought else "⏳ Pendiente",
            }
        if mk == "kp":
            ok = (kp_pct >= t_val) or (game_sec < 300.0)
            return {
                "title": f"🎯 Misión {prog}/{tg}: ≥ {int(round(t_val))}% KP",
                "detail": f"Actual: {kp_pct:.0f}% KP · Misión 5p en {role_es}.",
                "status": "ok" if ok else "warn",
                "badge": "✅ En meta" if ok else "⏳ Rota más",
            }

    profile = get_saved_profile_analysis() or {}
    adaptive = compute_adaptive_level(read_history(queue_filter="Solo/Dúo"))
    prof_deaths = float(profile.get("avg_deaths", 0.0) or 0.0)
    prof_pinks = float(profile.get("avg_pinks", 0.0) or 0.0)
    prof_cs = float(profile.get("avg_cs_min", 0.0) or 0.0)

    # Prioridad 1: Demasiadas muertes -> Reto de supervivencia temprana
    if prof_deaths >= 4.8 or (prof_deaths == 0.0 and role in ("ADC", "Mid")):
        ok = deaths <= 2 if game_sec < 900 else deaths <= int(adaptive["max_deaths"])
        if game_sec < 900:
            return {
                "title": "🎯 Misión de la partida: Máx. 2 muertes antes del min 15",
                "detail": f"Llevas {deaths}/2 muertes ({live_data.get('game_time_str', '00:00')}). Prioriza posicionamiento seguro.",
                "status": "ok" if ok else "bad",
                "badge": "✅ En camino" if ok else "❌ Superado",
            }
        return {
            "title": f"🎯 Misión de la partida: Terminar con ≤ {int(adaptive['max_deaths'])} muertes",
            "detail": f"Llevas {deaths} muertes. Juega detrás de tu frontline.",
            "status": "ok" if ok else "bad",
            "badge": "✅ Cumpliendo" if ok else "❌ Superado",
        }

    # Prioridad 2: Pocos Pinks en Grieta -> Reto de visión
    if game_mode == "CLASSIC" and prof_pinks < 1.0:
        return {
            "title": "🎯 Misión de la partida: Comprar al menos 1 Pink (Centinela de Control)",
            "detail": "Colócalo en el río o arbusto de Dragón antes de rotar.",
            "status": "ok" if pink_bought else "warn",
            "badge": "✅ Completada" if pink_bought else "⏳ Pendiente",
        }

    # Prioridad 3: CS/min bajo en ADC
    if role == "ADC" and prof_cs > 0 and prof_cs < adaptive["min_cs"]:
        ok = (cs_min >= adaptive["min_cs"]) or (game_sec < 180)
        return {
            "title": f"🎯 Misión de la partida: Mantener ≥ {adaptive['min_cs']} CS/min",
            "detail": f"Actual: {cs_min} CS/min. No regales oleadas por peleas sin objetivo.",
            "status": "ok" if ok else "warn",
            "badge": "✅ En meta" if ok else "⏳ Sube farm",
        }

    # Prioridad 4: Participación en peleas (KP%)
    ok = (kp_pct >= adaptive["min_kp"]) or (game_sec < 300)
    return {
        "title": f"🎯 Misión de la partida: Mantener ≥ {int(adaptive['min_kp'])}% participación (KP%)",
        "detail": f"Actual: {kp_pct}% KP. Rota a objetivos 30s antes con tu equipo.",
        "status": "ok" if ok else "warn",
        "badge": "✅ En meta" if ok else "⏳ Rota más",
    }


def _load_ignored_match_ids() -> set[str]:
    p = config.get_ignored_match_ids_path()
    if not p.exists():
        return set()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return {str(x).strip() for x in data if str(x).strip()}
    except Exception:
        pass
    return set()


def _save_ignored_match_ids(ids: set[str]) -> None:
    try:
        p = config.get_ignored_match_ids_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(sorted(ids), ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def delete_history_match(match_key: str = "", fecha: str = "", champ: str = "") -> dict:
    """
    Elimina manualmente 1 partida de historial.csv (aislado a la cuenta activa),
    limpia su entrada en match_details.json y match_notes.json, agrega su Match_ID
    a ignored_match_ids.json para evitar re-importación automática y recalcula coach_memory.json.
    """
    ensure_history_file()
    mk = str(match_key or "").strip()
    f_tgt = str(fecha or "").strip()
    c_tgt = normalize_champ_name(champ) if champ else ""
    existing = read_history()
    kept: list[dict] = []
    removed_row: dict | None = None

    for r in existing:
        r_mid = str(r.get("Match_ID") or "").strip()
        r_fecha = str(r.get("Fecha") or "").strip()
        r_champ = normalize_champ_name(r.get("Champ", ""))
        r_lkey = f"{r_fecha}|{r_champ}"
        hit = False
        if removed_row is None:
            if mk and (r_mid == mk or r_lkey == mk):
                hit = True
            elif f_tgt and c_tgt and r_fecha == f_tgt and r_champ == c_tgt:
                hit = True
        if hit:
            removed_row = r
        else:
            kept.append(r)

    if removed_row is None:
        return {"ok": False, "error": "No se encontró esa partida en el historial local."}

    csv_path = config.get_history_csv_path()
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=CSV_HEADERS)
        writer.writeheader()
        for r in kept:
            writer.writerow({k: r.get(k, "") for k in CSV_HEADERS})

    rm_mid = str(removed_row.get("Match_ID") or "").strip()
    rm_lkey = f"{removed_row.get('Fecha', '')}|{normalize_champ_name(removed_row.get('Champ', ''))}"
    keys_to_drop = {k for k in (mk, rm_mid, rm_lkey) if k}

    dets = _load_match_details()
    det_changed = False
    for dk in keys_to_drop:
        if dk in dets:
            dets.pop(dk, None)
            det_changed = True
    if det_changed:
        try:
            dp = config.get_match_details_path()
            dp.parent.mkdir(parents=True, exist_ok=True)
            dp.write_text(json.dumps(dets, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    notes = load_match_notes()
    note_changed = False
    for nk in keys_to_drop:
        if nk in notes:
            notes.pop(nk, None)
            note_changed = True
    if note_changed:
        try:
            np = config.get_match_notes_path()
            np.parent.mkdir(parents=True, exist_ok=True)
            np.write_text(json.dumps(notes, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass

    if rm_mid:
        ign = _load_ignored_match_ids()
        ign.add(rm_mid)
        _save_ignored_match_ids(ign)

    rebuild_coach_memory(write_disk=True)
    return {
        "ok": True,
        "deleted": {
            "Fecha": removed_row.get("Fecha"),
            "Champ": removed_row.get("Champ"),
            "Match_ID": rm_mid,
        },
    }


def _norm_habit_role(raw: str | None) -> str:
    s = str(raw or "").strip().lower()
    if s in ("top",):
        return "Top"
    if s in ("jungla", "jungle", "jg"):
        return "Jungla"
    if s in ("mid", "middle"):
        return "Mid"
    if s in ("support", "sup", "soporte", "utility"):
        return "Support"
    return "ADC"


def build_habit_cycle_summary(
    queue_filter: str = "Solo/Dúo",
    main_role: str = "ADC",
    rows_override: list[dict] | None = None,
    details_override: dict | None = None,
    now_dt: datetime | None = None,
) -> dict:
    """
    Feature Estrella v1.3.0: 🎯 Ciclo de Hábito & Progreso Real (100% datos locales, 0 llamadas a Riot API).
    Universal para los 5 roles (TOP, JUNGLA, MID, ADC, SOPORTE), aislado por cuenta, cola y rol principal.
    """
    q_norm = _normalize_queue_name(queue_filter)
    role_norm = _norm_habit_role(main_role)
    role_es_map = {"Top": "TOP", "Jungla": "JUNGLA", "Mid": "MID", "ADC": "ADC", "Support": "SOPORTE"}
    role_es = role_es_map.get(role_norm, role_norm.upper())
    is_sup = role_norm == "Support"

    all_q_rows = list(rows_override) if rows_override is not None else read_history(queue_filter=q_norm)
    # Orden cronológico ascendente (más antigua -> más reciente)
    all_q_rows.sort(key=lambda r: str(r.get("Fecha") or ""))
    details = details_override if details_override is not None else _load_match_details()
    now_ref = now_dt or datetime.now()

    role_rows = [r for r in all_q_rows if _norm_habit_role(r.get("Rol")) == role_norm]

    # ── 1) 📈 Evolución Real (Recientes vs. Anteriores en tu rol principal) ─────
    if len(role_rows) >= 6:
        half = min(10, len(role_rows) // 2)
        subset = role_rows[-(half * 2) :]
        prev_grp = subset[:half]
        rec_grp = subset[half:]

        def _avg(grp: list[dict], key: str, default_val: float = 0.0) -> float:
            vals = []
            for g in grp:
                v = g.get(key)
                if v == "" or v is None:
                    continue
                try:
                    vals.append(float(v))
                except Exception:
                    pass
            return (sum(vals) / len(vals)) if vals else default_val

        def _wr(grp: list[dict]) -> float:
            known = [g for g in grp if str(g.get("Resultado", "")).strip().upper() in ("V", "D")]
            if not known:
                return 0.0
            wins = sum(1 for g in known if str(g.get("Resultado", "")).strip().upper() == "V")
            return (wins / len(known)) * 100.0

        def _mk_delta(label: str, cur_v: float, prev_v: float, fmt: str, suffix: str, lower_better: bool = False) -> dict:
            diff = cur_v - prev_v
            if abs(diff) < (0.05 if "1f" in fmt else 0.5):
                state = "flat"
                sign = ""
            else:
                improved = (diff < 0) if lower_better else (diff > 0)
                state = "good" if improved else "bad"
                sign = "+" if diff > 0 else ""
            return {
                "label": label,
                "recent": f"{cur_v:{fmt}}{suffix}",
                "previous": f"{prev_v:{fmt}}{suffix}",
                "delta": f"{sign}{diff:{fmt}}{suffix}",
                "state": state,
                "lower_better": lower_better,
            }

        if is_sup:
            metrics_evo = [
                _mk_delta("Visión/p", _avg(rec_grp, "Vision"), _avg(prev_grp, "Vision"), ".1f", "", False),
                _mk_delta("Pinks/p", _avg(rec_grp, "Pinks"), _avg(prev_grp, "Pinks"), ".1f", "", False),
                _mk_delta("KP%", _avg(rec_grp, "KP"), _avg(prev_grp, "KP"), ".0f", "%", False),
                _mk_delta("Muertes/p", _avg(rec_grp, "D"), _avg(prev_grp, "D"), ".1f", "", True),
            ]
        else:
            metrics_evo = [
                _mk_delta("CS/m", _avg(rec_grp, "CS_min"), _avg(prev_grp, "CS_min"), ".1f", "", False),
                _mk_delta("Muertes/p", _avg(rec_grp, "D"), _avg(prev_grp, "D"), ".1f", "", True),
                _mk_delta("Visión/p", _avg(rec_grp, "Vision"), _avg(prev_grp, "Vision"), ".1f", "", False),
                _mk_delta("WR%", _wr(rec_grp), _wr(prev_grp), ".0f", "%", False),
            ]
        evolution = {
            "available": True,
            "role_es": role_es,
            "half": half,
            "subtitle": f"Últimas {half}p vs. {half}p anteriores en {role_es} · historial acumulado ({half * 2}p)",
            "metrics": metrics_evo,
        }
    else:
        evolution = {
            "available": False,
            "role_es": role_es,
            "half": 0,
            "subtitle": f"Necesitas al menos 6 partidas en {role_es} ({q_norm}) para medir tu evolución (llevas {len(role_rows)}).",
            "metrics": [],
        }

    # ── 2) ⚔️ Tus Matchups Personales (Candidatos a Ban vs. Mejores Rivales) ────
    opp_stats: dict[str, dict] = {}
    for g in role_rows:
        res = str(g.get("Resultado", "") or "").strip().upper()
        if res not in ("V", "D"):
            continue
        c_mine = normalize_champ_name(g.get("Champ", ""))
        mid = str(g.get("Match_ID", "") or "").strip()
        legacy_key = f"{g.get('Fecha', '')}|{c_mine}"
        det = (details.get(mid) if mid else None) or details.get(legacy_key)
        if not isinstance(det, dict):
            continue
        allies_list = det.get("allies") or []
        enemies_list = det.get("enemies") or []
        me_idx = next((i for i, p in enumerate(allies_list) if isinstance(p, dict) and p.get("is_me")), -1)
        if me_idx < 0 or me_idx >= len(enemies_list):
            continue
        opp_p = enemies_list[me_idx]
        opp_name = normalize_champ_name((opp_p or {}).get("champion", ""))
        if not opp_name or opp_name == "Sin elegir":
            continue
        st = opp_stats.setdefault(opp_name, {"champ": opp_name, "wins": 0, "losses": 0, "games": 0})
        st["games"] += 1
        if res == "V":
            st["wins"] += 1
        else:
            st["losses"] += 1

    repeated = [
        {
            **st,
            "wr_pct": int(round((st["wins"] / st["games"]) * 100.0)),
            "icon": get_champion_icon(st["champ"]),
        }
        for st in opp_stats.values()
        if st["games"] >= 2
    ]
    ban_candidates = sorted(
        [x for x in repeated if x["wr_pct"] < 50],
        key=lambda x: (x["wr_pct"], -x["losses"], -x["games"], x["champ"]),
    )[:3]
    ban_names = {x["champ"] for x in ban_candidates}
    dominated = sorted(
        [x for x in repeated if x["wr_pct"] >= 50 and x["champ"] not in ban_names],
        key=lambda x: (-x["wr_pct"], -x["wins"], -x["games"], x["champ"]),
    )[:3]

    matchups = {
        "has_data": bool(ban_candidates or dominated),
        "role_es": role_es,
        "ban_candidates": ban_candidates,
        "dominated": dominated,
        "empty_note": f"Se desbloquea al repetir rivales directos (≥ 2p) en {role_es} ({q_norm}).",
    }

    # ── 3) 🔋 Salud de Sesión (últimas 4 horas en la cola activa) ───────────────
    sess_rows: list[dict] = []
    for g in all_q_rows:
        f_str = str(g.get("Fecha") or "").strip()
        try:
            dt = datetime.strptime(f_str, "%Y-%m-%d %H:%M")
            diff_min = (now_ref - dt).total_seconds() / 60.0
            if 0 <= diff_min <= 240.0:
                sess_rows.append(g)
        except Exception:
            continue

    base_pool = role_rows if len(role_rows) >= 3 else all_q_rows
    base_avg_d = (
        sum(float(g.get("D", 0) or 0) for g in base_pool) / len(base_pool)
        if base_pool
        else 5.0
    )

    if not sess_rows:
        session_health = {
            "status": "idle",
            "badge": "⚪ Sesión sin iniciar hoy",
            "stats_line": f"0 partidas en {q_norm} en las últimas 4h",
            "advice": "Arranca enfocado en tu objetivo #1 del Plan por Etapa y cierra el bloque de 3 con cabeza fría.",
            "games": 0,
        }
    else:
        sn = len(sess_rows)
        sw = sum(1 for g in sess_rows if str(g.get("Resultado", "")).strip().upper() == "V")
        sl = sum(1 for g in sess_rows if str(g.get("Resultado", "")).strip().upper() == "D")
        s_avg_d = round(sum(float(g.get("D", 0) or 0) for g in sess_rows) / sn, 1)
        s_streak = compute_loss_streak(sess_rows)

        if s_streak >= 3 or (s_streak >= 2 and s_avg_d >= base_avg_d + 1.5) or (sn >= 5 and sl > sw and s_avg_d > base_avg_d + 1.0):
            s_status = "bad"
            s_badge = "🔴 Riesgo de fatiga / Tilt"
            s_advice = (
                f"Llevas {s_streak} derrotas seguidas con {s_avg_d} muertes/p (tu promedio: {base_avg_d:.1f}). "
                "Haz una pausa de 10–15 minutos o cierra sesión para proteger tu PL."
                if s_streak >= 2
                else f"Sesión larga ({sn}p) con muertes por encima de tu promedio ({s_avg_d} vs {base_avg_d:.1f}). Descansa antes de volver a encolar."
            )
        elif sw >= sl and s_streak <= 1 and s_avg_d <= base_avg_d + 0.8:
            s_status = "good"
            s_badge = "🟢 En forma"
            s_advice = f"Buen ritmo hoy ({sw}V-{sl}D · {s_avg_d} muertes/p). Mantén disciplina de visión y tu pool de confort."
        else:
            s_status = "warn"
            s_badge = "🟡 Ritmo regular"
            s_advice = f"Sesión pareja ({sw}V-{sl}D · {s_avg_d} muertes/p). Evita autopiloto en la próxima partida y revisa tus muertes clave."

        session_health = {
            "status": s_status,
            "badge": s_badge,
            "stats_line": f"{sw}V {sl}D en últimas 4h · {s_avg_d} muertes/p",
            "advice": s_advice,
            "games": sn,
        }

    return {
        "queue": q_norm,
        "role": role_norm,
        "role_es": role_es,
        "evolution": evolution,
        "matchups": matchups,
        "session_health": session_health,
    }


def get_player_role_champion_stats(role: str, valid_role_champs: set[str] | None = None) -> dict[str, dict]:
    """
    Reúne estadísticas reales del jugador estrictamente aisladas al rol actual (TOP, JUNGLA, MID, ADC, SOPORTE)
    usando únicamente datos ya cacheados en disco (historial.csv, match_details.json, profile_analysis*.json y
    MAIN_POOL), sin ninguna llamada extra a Riot API.
    """
    role_norm = _norm_habit_role(role)
    valid_low = {str(c).strip().lower() for c in (valid_role_champs or set()) if c}
    stats: dict[str, dict] = {}

    def _ensure(cname: str) -> dict:
        key = normalize_champ_name(cname)
        if key not in stats:
            stats[key] = {
                "champ": key,
                "games": 0,
                "wins": 0,
                "deaths_sum": 0.0,
                "cs_min_sum": 0.0,
                "vis_sum": 0.0,
                "vis_cnt": 0,
                "gd15_sum": 0.0,
                "gd15_cnt": 0,
                "is_manual_main": False,
                "tier": "neutral",
            }
        return stats[key]

    # 1) Historial local (Solo/Dúo, Flexible y Normal — excluyendo ARAM y remakes < 10 min)
    try:
        rows = read_all_rows()
    except Exception:
        rows = []
    try:
        all_details = _load_match_details()
    except Exception:
        all_details = {}

    seen_mids: set[str] = set()
    for r in rows:
        cola = str(r.get("Cola") or "").strip().upper()
        if cola == "ARAM":
            continue
        try:
            dur = float(r.get("Duracion_min") or 0.0)
        except Exception:
            dur = 0.0
        if dur < 10.0:
            continue
        if _norm_habit_role(r.get("Rol")) != role_norm:
            continue
        cname = normalize_champ_name(r.get("Champ") or "")
        if not cname or cname == "Sin elegir":
            continue
        mid = str(r.get("Match_ID") or "").strip()
        if mid:
            if mid in seen_mids:
                continue
            seen_mids.add(mid)

        entry = _ensure(cname)
        entry["games"] += 1
        res_v = str(r.get("Resultado") or "").strip().upper()
        if res_v == "V":
            entry["wins"] += 1
        try:
            entry["deaths_sum"] += float(r.get("D") or 0.0)
        except Exception:
            pass
        try:
            entry["cs_min_sum"] += float(r.get("CS_min") or 0.0)
        except Exception:
            pass
        vis_raw = r.get("Vision", "")
        if vis_raw not in ("", None):
            try:
                v_num = float(vis_raw)
                if v_num > 0:
                    entry["vis_sum"] += v_num
                    entry["vis_cnt"] += 1
            except Exception:
                pass
        # Leer GD@15 o visión adicional desde match_details.json si existe
        det = all_details.get(mid) if mid else None
        if isinstance(det, dict):
            tl = det.get("timeline_summary") or det.get("timeline") or {}
            if isinstance(tl, dict) and tl.get("gd15") is not None:
                try:
                    entry["gd15_sum"] += float(tl["gd15"])
                    entry["gd15_cnt"] += 1
                except Exception:
                    pass
            if entry["vis_cnt"] == 0:
                me_p = next((p for p in (det.get("allies") or []) if isinstance(p, dict) and p.get("is_me")), None)
                if me_p and me_p.get("ward_score") is not None:
                    try:
                        v_num = float(me_p["ward_score"])
                        if v_num > 0:
                            entry["vis_sum"] += v_num
                            entry["vis_cnt"] += 1
                    except Exception:
                        pass

    # 2) Enriquecer con profile_analysis.json y profile_analysis_flex.json (estrictamente mismo rol)
    for q_key in ("solo", "flex"):
        try:
            p_path = config.get_profile_analysis_path(q_key)
            if not p_path.exists():
                continue
            prof = json.loads(p_path.read_text(encoding="utf-8"))
            if not isinstance(prof, dict):
                continue
            for crow in (prof.get("champions") or []):
                if not isinstance(crow, dict):
                    continue
                c_role = crow.get("role") or prof.get("main_role")
                if _norm_habit_role(c_role) != role_norm:
                    continue
                cname = normalize_champ_name(crow.get("champ") or "")
                if not cname:
                    continue
                cg = int(crow.get("games") or 0)
                if cg <= 0:
                    continue
                entry = _ensure(cname)
                if entry["games"] < cg:
                    entry["games"] = cg
                    entry["wins"] = int(crow.get("wins") or round((float(crow.get("wr_pct") or 50.0) / 100.0) * cg))
                    if crow.get("avg_cs_min") is not None:
                        entry["cs_min_sum"] = float(crow.get("avg_cs_min") or 0.0) * cg
                    if crow.get("avg_vision") is not None and float(crow.get("avg_vision") or 0.0) > 0:
                        entry["vis_sum"] = float(crow["avg_vision"]) * cg
                        entry["vis_cnt"] = cg
                if crow.get("gd15") is not None and entry["gd15_cnt"] == 0:
                    try:
                        entry["gd15_sum"] = float(crow["gd15"])
                        entry["gd15_cnt"] = 1
                    except Exception:
                        pass
                if crow.get("tier") in ("hot", "cold"):
                    entry["tier"] = crow["tier"]
        except Exception:
            continue

    # 3) Mains manuales configurados en MAIN_POOL (solo si pertenecen al rol actual)
    for m_raw in (config.get_base_pool() or []):
        m_name = normalize_champ_name(m_raw)
        if not m_name:
            continue
        if valid_low and m_name.lower() not in valid_low:
            continue
        entry = _ensure(m_name)
        entry["is_manual_main"] = True

    # 4) Formatear resumen limpio para tarjetas de Draft
    out: dict[str, dict] = {}
    for cname, e in stats.items():
        if valid_low and cname.lower() not in valid_low and e["games"] < 2:
            continue
        g = int(e["games"])
        w = int(e["wins"])
        wr = round((w / g) * 100.0, 1) if g > 0 else None
        avg_cs = round(e["cs_min_sum"] / g, 1) if g > 0 else None
        avg_vis = int(round(e["vis_sum"] / e["vis_cnt"])) if e["vis_cnt"] > 0 else None
        avg_gd15 = int(round(e["gd15_sum"] / e["gd15_cnt"])) if e["gd15_cnt"] > 0 else None

        stat_line = ""
        if g >= 2 and wr is not None:
            wr_int = int(round(wr))
            if role_norm == "Support":
                vis_part = f" · {avg_vis} vis/p" if avg_vis is not None else ""
                stat_line = f"{wr_int}% WR ({g}p){vis_part}"
            elif avg_gd15 is not None:
                sign = "+" if avg_gd15 >= 0 else ""
                stat_line = f"{wr_int}% WR ({g}p) · {sign}{avg_gd15}g @15"
            elif avg_cs is not None and avg_cs > 0:
                stat_line = f"{wr_int}% WR ({g}p) · {avg_cs} CS/m"
            else:
                stat_line = f"{wr_int}% WR ({g}p)"
        elif e["is_manual_main"]:
            stat_line = "En tu pool manual"
        elif g == 1 and wr is not None:
            stat_line = "1 partida reciente"

        out[cname] = {
            "champ": cname,
            "games": g,
            "wins": w,
            "wr_pct": wr,
            "avg_cs_min": avg_cs,
            "avg_vis": avg_vis,
            "avg_gd15": avg_gd15,
            "is_manual_main": bool(e["is_manual_main"]),
            "tier": e["tier"],
            "stat_line": stat_line,
        }
    return out
