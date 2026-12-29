"""
Motor aislado de Misión Prioritaria de 5 Partidas para EloForge.
- 100% cumplimiento Riot: estrictamente post-partida (Match-V5 en historial.csv), cero Timeline, cero shotcalling.
- Universal para los 5 roles (TOP, JUNGLA, MID, ADC, SOPORTE) y cualquier rango vía _build_rank_benchmarks().
- Aislado por cuenta (accounts/<slug>/training_mission.json) y por cola (Solo/Dúo vs. Flexible).
- Congela métrica, meta y línea base durante todo el ciclo 0/5 -> 5/5 e incluye guardias anti-gaming Challenger.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from datetime import datetime
from pathlib import Path

import config
from history import _load_ignored_match_ids, _norm_habit_role, _normalize_queue_name, read_history
from riot_api import _build_rank_benchmarks

_MISSION_LOCK = threading.RLock()

RANKED_MISSION_QUEUES = ("Solo/Dúo", "Flexible")
MIN_BASELINE_GAMES = 5
MISSION_TARGET_GAMES = 5
MIN_VALID_DURATION_MIN = 10.0
MAX_MISSION_HISTORY = 10

ROLE_ALLOWED_METRICS: dict[str, tuple[str, ...]] = {
    "Top": ("deaths", "cs_min", "vspm", "pinks", "kp"),
    "Jungla": ("deaths", "kp", "cs_min", "vspm", "pinks"),
    "Mid": ("deaths", "cs_min", "kp", "vspm", "pinks"),
    "ADC": ("deaths", "cs_min", "kp", "vspm", "pinks"),
    "Support": ("deaths", "vspm", "pinks", "kp"),
}

ROLE_ES_MAP: dict[str, str] = {
    "Top": "TOP",
    "Jungla": "JUNGLA",
    "Mid": "MID",
    "ADC": "ADC",
    "Support": "SOPORTE",
}

METRIC_META: dict[str, dict] = {
    "deaths": {
        "label": "Muertes/p",
        "direction": "<=",
        "decimals": 1,
        "suffix": "",
        "title_tpl": "Mantener promedio ≤ {target} muertes/p en {role_es}",
    },
    "cs_min": {
        "label": "CS/m",
        "direction": ">=",
        "decimals": 1,
        "suffix": " CS/m",
        "title_tpl": "Alcanzar promedio ≥ {target} CS/m en {role_es}",
    },
    "vspm": {
        "label": "Visión/min",
        "direction": ">=",
        "decimals": 2,
        "suffix": " vis/m",
        "title_tpl": "Alcanzar promedio ≥ {target} visión/min en {role_es}",
    },
    "pinks": {
        "label": "Pinks/p",
        "direction": ">=",
        "decimals": 1,
        "suffix": " pinks/p",
        "title_tpl": "Comprar promedio ≥ {target} Pinks/p en {role_es}",
    },
    "kp": {
        "label": "KP%",
        "direction": ">=",
        "decimals": 0,
        "suffix": "%",
        "title_tpl": "Mantener promedio ≥ {target}% KP en {role_es}",
    },
}


def _is_official_match_v5_id(match_id: str | None) -> bool:
    """Solo acepta Match_ID oficial de Riot Match-V5 (ej. LA2_1647561055); rechaza filas live_client vacías."""
    mid = str(match_id or "").strip()
    if not mid or "_" not in mid:
        return False
    parts = mid.split("_", 1)
    return len(parts[0]) >= 2 and parts[1].isdigit()


def _safe_float(val, default: float = 0.0) -> float:
    if val is None or val == "":
        return default
    try:
        return float(val)
    except Exception:
        return default


def _parse_optional_float(val) -> float | None:
    if val is None or str(val).strip() == "":
        return None
    try:
        return float(val)
    except Exception:
        return None


def _has_required_metrics(row: dict, required_keys: tuple[str, ...] | list[str] | None = None) -> bool:
    """Verifica que las métricas requeridas estén realmente presentes (nunca convierte '' o None en 0)."""
    dur = _parse_optional_float(row.get("Duracion_min"))
    if dur is None or dur < MIN_VALID_DURATION_MIN:
        return False
    keys = required_keys or ("deaths", "cs_min", "vspm", "pinks", "kp")
    col_map = {
        "deaths": ("D",),
        "cs_min": ("CS_min",),
        "vspm": ("Vision",),
        "pinks": ("Pinks",),
        "kp": ("KP",),
    }
    for mk in keys:
        for col in col_map.get(mk, ()):
            if _parse_optional_float(row.get(col)) is None:
                return False
    return True


def _extract_row_metrics(row: dict) -> dict[str, float]:
    dur = max(1.0, _safe_float(row.get("Duracion_min"), 0.0))
    vis = _safe_float(row.get("Vision"), 0.0)
    return {
        "deaths": round(_safe_float(row.get("D"), 0.0), 2),
        "cs_min": round(_safe_float(row.get("CS_min"), 0.0), 2),
        "vspm": round(vis / dur, 3),
        "pinks": round(_safe_float(row.get("Pinks"), 0.0), 2),
        "kp": round(_safe_float(row.get("KP"), 0.0), 1),
    }


def filter_valid_mission_rows(
    rows: list[dict],
    queue_name: str,
    role_norm: str,
    ignored_ids: set[str] | None = None,
    required_metrics: tuple[str, ...] | list[str] | None = None,
) -> list[dict]:
    """
    Filtros idénticos tanto para línea base como para avanzar X/5:
    - Cola exacta en ("Solo/Dúo", "Flexible") — excluye ARAM, Normal, Práctica, Replays.
    - Match_ID oficial de Match-V5 (ignora snapshots live_client sin Match_ID).
    - Excluye Match_ID borrados en ignored_match_ids.json.
    - Sin remakes ni anomalías: Duracion_min >= 10.0 y métricas presentes (jamás ''/None -> 0).
    - Rol exacto: _norm_habit_role(row["Rol"]) == role_norm.
    - Deduplicado estrictamente por Match_ID, ordenado cronológicamente ascendente.
    """
    q_norm = _normalize_queue_name(queue_name)
    if q_norm not in RANKED_MISSION_QUEUES:
        return []
    r_target = _norm_habit_role(role_norm)
    ign = ignored_ids if ignored_ids is not None else set()
    req_m = required_metrics if required_metrics is not None else ROLE_ALLOWED_METRICS.get(r_target, ROLE_ALLOWED_METRICS["ADC"])

    seen_ids: set[str] = set()
    valid: list[dict] = []
    for r in rows or []:
        if not isinstance(r, dict):
            continue
        if _normalize_queue_name(r.get("Cola", "")) != q_norm:
            continue
        mid = str(r.get("Match_ID") or "").strip()
        if not _is_official_match_v5_id(mid):
            continue
        if mid in ign or mid in seen_ids:
            continue
        if _norm_habit_role(r.get("Rol")) != r_target:
            continue
        if not _has_required_metrics(r, req_m):
            continue
        seen_ids.add(mid)
        valid.append(r)

    valid.sort(key=lambda x: (str(x.get("Fecha") or ""), str(x.get("Match_ID") or "")))
    return valid


def _benchmark_targets_from_rank(rank_label: str | None, role_norm: str) -> dict:
    """Reutiliza _build_rank_benchmarks (fuente única de verdad) para obtener cur y nxt de las 5 métricas."""
    bm = _build_rank_benchmarks(rank_label, role_norm)

    def _convert(proj: dict) -> dict[str, float]:
        return {
            "deaths": round(float(proj["early_deaths"]) + float(proj["late_deaths"]), 2),
            "cs_min": round(float(proj["cs10"]) / 10.0, 2) if role_norm != "Support" else 0.0,
            "vspm": round(float(proj["vision"]) / 30.0, 2),
            "pinks": round(float(proj["pinks"]), 2),
            "kp": round(float(proj["kp"]), 1),
        }

    return {
        "cur_label": bm["cur_label"],
        "nxt_label": bm["nxt_label"],
        "tier_summary": bm["tier_summary"],
        "cur": _convert(bm["cur"]),
        "nxt": _convert(bm["nxt"]),
    }


def _empty_store() -> dict:
    return {
        "Solo/Dúo": {"active": None, "history": [], "awaiting_renewal": False},
        "Flexible": {"active": None, "history": [], "awaiting_renewal": False},
    }


def _load_mission_store(account_name: str | None = None, store_path: Path | None = None) -> dict:
    path = store_path or config.get_training_mission_path(account_name)
    store = _empty_store()
    if not path.exists():
        return store
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for q in RANKED_MISSION_QUEUES:
                q_obj = raw.get(q)
                if isinstance(q_obj, dict):
                    store[q] = {
                        "active": q_obj.get("active") if isinstance(q_obj.get("active"), dict) else None,
                        "history": list(q_obj.get("history") or [])[:MAX_MISSION_HISTORY],
                        "awaiting_renewal": bool(q_obj.get("awaiting_renewal", False)),
                    }
    except Exception:
        pass
    return store


def _save_mission_store(store: dict, account_name: str | None = None, store_path: Path | None = None) -> None:
    path = store_path or config.get_training_mission_path(account_name)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp_path.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp_path, path)
    except Exception:
        pass


def _round_target(metric_key: str, val: float) -> float:
    dec = int(METRIC_META[metric_key]["decimals"])
    if dec == 0:
        return float(round(val))
    if dec == 1:
        # Redondeo limpio a 0.1 (ej. 4.8, 6.4, 2.0)
        return round(val, 1)
    return round(val, 2)


def _format_val(metric_key: str, val: float) -> str:
    dec = int(METRIC_META[metric_key]["decimals"])
    return f"{val:.{dec}f}"


def _compute_achievable_target(metric_key: str, baseline_val: float, nxt_target: float) -> float:
    """Punto medio acotado entre baseline y meta de siguiente liga, siempre accionable en 5 partidas."""
    direction = METRIC_META[metric_key]["direction"]
    if direction == "<=":
        if baseline_val <= nxt_target:
            return _round_target(metric_key, nxt_target)
        # Punto medio acotado: al menos 0.3 menos que baseline, máximo 1.2 de salto por ciclo
        mid = (baseline_val + nxt_target) / 2.0
        bounded = max(nxt_target, baseline_val - 1.2, min(mid, baseline_val - 0.3))
        return _round_target(metric_key, bounded)
    else:
        if baseline_val >= nxt_target:
            return _round_target(metric_key, nxt_target)
        max_step = {"cs_min": 0.6, "vspm": 0.25, "pinks": 0.8, "kp": 6.0}.get(metric_key, 1.0)
        min_step = {"cs_min": 0.2, "vspm": 0.08, "pinks": 0.3, "kp": 2.0}.get(metric_key, 0.2)
        mid = (baseline_val + nxt_target) / 2.0
        bounded = min(nxt_target, baseline_val + max_step, max(mid, baseline_val + min_step))
        return _round_target(metric_key, bounded)


METRIC_PRIORITY_WEIGHTS: dict[str, float] = {
    "deaths": 1.35,
    "cs_min": 1.0,
    "kp": 1.0,
    "vspm": 1.0,
    "pinks": 0.65,
}


def _select_priority_metric(
    role_norm: str,
    baseline_avgs: dict[str, float],
    bm_targets: dict,
) -> tuple[str, float]:
    """Elige la 1 única métrica con mayor brecha ponderada por impacto real (deaths > cs/kp/vspm > pinks)."""
    allowed = ROLE_ALLOWED_METRICS.get(role_norm, ROLE_ALLOWED_METRICS["ADC"])
    nxt = bm_targets["nxt"]
    best_key = allowed[0]
    best_gap = -999.0

    for mk in allowed:
        b_val = float(baseline_avgs[mk])
        t_val = float(nxt[mk])
        if t_val <= 0:
            continue
        direction = METRIC_META[mk]["direction"]
        if direction == "<=":
            raw_gap = (b_val - t_val) / max(0.5, t_val)
        else:
            raw_gap = (t_val - b_val) / max(0.5, t_val)
        weight = METRIC_PRIORITY_WEIGHTS.get(mk, 1.0)
        weighted_gap = raw_gap * weight if raw_gap > 0 else raw_gap
        if weighted_gap > best_gap:
            best_gap = weighted_gap
            best_key = mk

    return best_key, round(best_gap, 4)


def _evaluate_and_close_mission(active: dict, counted: list[dict]) -> dict:
    """
    Cierra una misión al completar 5/5 partidas:
    - Éxito basado EXCLUSIVAMENTE en el promedio de las 5 partidas (during_avg vs target_value).
    - Aplica guardias anti-gaming Challenger para 'deaths' y 'pinks'.
    """
    mk = active["metric_key"]
    role_norm = active["role"]
    direction = active["direction"]
    target_val = float(active["target_value"])
    before_avg = float(active["baseline_value"])
    b_ctx = active.get("baseline_context") or {}

    vals = [float(m["value"]) for m in counted]
    during_avg = round(sum(vals) / len(vals), 2)
    during_kp = round(sum(float(m.get("kp", 0.0)) for m in counted) / len(counted), 1)
    during_cs = round(sum(float(m.get("cs_min", 0.0)) for m in counted) / len(counted), 2)
    during_vspm = round(sum(float(m.get("vspm", 0.0)) for m in counted) / len(counted), 3)

    if direction == "<=":
        met_target = during_avg <= target_val
        improved = during_avg < (before_avg - 0.05)
    else:
        met_target = during_avg >= target_val
        improved = during_avg > (before_avg + 0.05)

    anti_gaming_note = None
    if met_target:
        if mk == "deaths":
            base_kp = float(b_ctx.get("avg_kp", 0.0) or 0.0)
            base_cs = float(b_ctx.get("avg_cs_min", 0.0) or 0.0)
            base_vspm = float(b_ctx.get("avg_vspm", 0.0) or 0.0)
            reasons_ag = []
            if base_kp > 0 and (base_kp - during_kp) > 10.0:
                reasons_ag.append(f"KP% cayó de {base_kp:.0f}% a {during_kp:.0f}%")
            if role_norm != "Support" and base_cs > 0 and (base_cs - during_cs) > 0.8:
                reasons_ag.append(f"CS/m cayó de {base_cs:.1f} a {during_cs:.1f}")
            if role_norm == "Support" and base_vspm > 0 and (base_vspm - during_vspm) > 0.30:
                reasons_ag.append(f"Visión/min cayó de {base_vspm:.2f} a {during_vspm:.2f}")
            if reasons_ag:
                result = "completed_passive_warning"
                anti_gaming_note = (
                    "Cumpliste la meta de muertes, pero jugando demasiado pasivo ("
                    + "; ".join(reasons_ag)
                    + "). Busca sobrevivir sin ceder impacto."
                )
            else:
                result = "completed"
        elif mk == "pinks":
            base_vspm = float(b_ctx.get("avg_vspm", 0.0) or 0.0)
            rank_cur_vspm = float(b_ctx.get("rank_current_vspm", 0.0) or 0.0)
            floors = [x for x in (base_vspm * 0.90, rank_cur_vspm * 0.95) if x > 0]
            vspm_floor = min(floors) if floors else 0.0
            if vspm_floor > 0 and during_vspm < vspm_floor:
                result = "completed_passive_warning"
                anti_gaming_note = (
                    f"Cumpliste la meta de Pinks/p, pero tu Visión/min ({during_vspm:.2f}) cayó por debajo "
                    f"del mínimo esperado ({vspm_floor:.2f}). Colócalos en zonas útiles, no solo los compres."
                )
            else:
                result = "completed"
        else:
            result = "completed"
    elif improved:
        result = "improved"
    else:
        result = "retry"

    delta = round(during_avg - before_avg, 2)
    return {
        "id": active["id"],
        "queue": active["queue"],
        "role": role_norm,
        "role_es": ROLE_ES_MAP.get(role_norm, role_norm.upper()),
        "metric_key": mk,
        "metric_label": METRIC_META[mk]["label"],
        "title": active["title"],
        "direction": direction,
        "target_value": target_val,
        "before_avg": round(before_avg, 2),
        "during_avg": during_avg,
        "delta": delta,
        "result": result,
        "anti_gaming_note": anti_gaming_note,
        "rank_at_start": active.get("rank_at_start", ""),
        "started_at": active.get("started_at", ""),
        "closed_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "counted_matches": counted,
    }


def sync_training_mission(
    queue_name: str,
    primary_role: str,
    rank_label: str | None = None,
    *,
    account_name: str | None = None,
    rows_override: list[dict] | None = None,
    ignored_ids_override: set[str] | None = None,
    store_path_override: Path | None = None,
    auto_create: bool = True,
) -> dict:
    """
    Sincroniza el estado de la Misión Prioritaria (5 partidas) para la cuenta y cola indicadas.
    - Si existe una misión activa: NUNCA cambia su métrica/rol/meta; recalcula counted_matches
      respetando ignored_match_ids y cierra automáticamente al llegar a 5/5.
    - Si no existe misión activa y auto_create=True: requiere >= 5 partidas válidas en ese rol/cola;
      si hay < 5 devuelve status='collecting_baseline' sin inventar misión.
    """
    with _MISSION_LOCK:
        return _sync_training_mission_unlocked(
            queue_name,
            primary_role,
            rank_label,
            account_name=account_name,
            rows_override=rows_override,
            ignored_ids_override=ignored_ids_override,
            store_path_override=store_path_override,
            auto_create=auto_create,
        )


def _sync_training_mission_unlocked(
    queue_name: str,
    primary_role: str,
    rank_label: str | None = None,
    *,
    account_name: str | None = None,
    rows_override: list[dict] | None = None,
    ignored_ids_override: set[str] | None = None,
    store_path_override: Path | None = None,
    auto_create: bool = True,
) -> dict:
    q_norm = _normalize_queue_name(queue_name)
    if q_norm not in RANKED_MISSION_QUEUES:
        return {
            "status": "unsupported_queue",
            "queue": q_norm,
            "active": None,
            "last_closed": None,
            "history": [],
        }

    role_norm = _norm_habit_role(primary_role)
    role_es = ROLE_ES_MAP.get(role_norm, role_norm.upper())
    all_rows = list(rows_override) if rows_override is not None else read_history()
    ignored_ids = (
        set(ignored_ids_override)
        if ignored_ids_override is not None
        else _load_ignored_match_ids()
    )

    store = _load_mission_store(account_name=account_name, store_path=store_path_override)
    q_store = store[q_norm]
    active = q_store.get("active")
    history = list(q_store.get("history") or [])

    # 1) Si ya hay una misión activa congelada -> mantener su rol y métrica intactos, actualizar X/5
    if isinstance(active, dict):
        locked_role = _norm_habit_role(active.get("role"))
        locked_mk = str(active.get("metric_key") or "deaths")
        baseline_ids = set(active.get("baseline_match_ids") or [])
        started_at = str(active.get("started_at") or "")
        valid_for_locked = filter_valid_mission_rows(all_rows, q_norm, locked_role, ignored_ids)

        post_rows = [
            r for r in valid_for_locked
            if str(r.get("Match_ID") or "").strip() not in baseline_ids
            and (not started_at or str(r.get("Fecha") or "") >= started_at)
        ]

        # Contar snapshots live_client válidos esperando confirmación de Match-V5 (sin sumarlos aún al X/5)
        pending_live_count = 0
        for r in all_rows:
            if not isinstance(r, dict):
                continue
            if _normalize_queue_name(r.get("Cola", "")) != q_norm:
                continue
            mid = str(r.get("Match_ID") or "").strip()
            if _is_official_match_v5_id(mid):
                continue
            if _safe_float(r.get("Duracion_min"), 0.0) < MIN_VALID_DURATION_MIN:
                continue
            if _norm_habit_role(r.get("Rol")) != locked_role:
                continue
            if started_at and str(r.get("Fecha") or "") < started_at:
                continue
            pending_live_count += 1

        counted: list[dict] = []
        for r in post_rows[:MISSION_TARGET_GAMES]:
            m_vals = _extract_row_metrics(r)
            counted.append(
                {
                    "match_id": str(r.get("Match_ID") or "").strip(),
                    "date": str(r.get("Fecha") or ""),
                    "champ": str(r.get("Champ") or ""),
                    "value": m_vals[locked_mk],
                    "kp": m_vals["kp"],
                    "cs_min": m_vals["cs_min"],
                    "vspm": m_vals["vspm"],
                }
            )

        active["counted_matches"] = counted
        active["progress"] = len(counted)
        active["pending_live_count"] = pending_live_count
        active["current_avg"] = (
            round(sum(c["value"] for c in counted) / len(counted), 2) if counted else None
        )

        if len(counted) >= MISSION_TARGET_GAMES:
            closed = _evaluate_and_close_mission(active, counted)
            history.insert(0, closed)
            q_store["history"] = history[:MAX_MISSION_HISTORY]
            q_store["active"] = None
            q_store["awaiting_renewal"] = True
            _save_mission_store(store, account_name=account_name, store_path=store_path_override)
            return {
                "status": "completed_cycle",
                "queue": q_norm,
                "role": locked_role,
                "role_es": ROLE_ES_MAP.get(locked_role, locked_role.upper()),
                "current_primary_role": role_norm,
                "current_primary_role_es": role_es,
                "role_changed": False,
                "pending_live_count": 0,
                "active": None,
                "last_closed": closed,
                "history": q_store["history"],
            }

        q_store["active"] = active
        _save_mission_store(store, account_name=account_name, store_path=store_path_override)
        return {
            "status": "active",
            "queue": q_norm,
            "role": locked_role,
            "role_es": ROLE_ES_MAP.get(locked_role, locked_role.upper()),
            "current_primary_role": role_norm,
            "current_primary_role_es": role_es,
            "role_changed": (role_norm != locked_role),
            "pending_live_count": pending_live_count,
            "active": active,
            "last_closed": history[0] if history else None,
            "history": history,
        }

    # 1b) Cierre manual 5/5: mantener visible el resumen de cierre hasta que el jugador pulse 'Iniciar nueva misión'
    if q_store.get("awaiting_renewal") and history:
        return {
            "status": "completed_cycle",
            "queue": q_norm,
            "role": history[0].get("role", role_norm),
            "role_es": history[0].get("role_es", role_es),
            "current_primary_role": role_norm,
            "current_primary_role_es": role_es,
            "role_changed": False,
            "pending_live_count": 0,
            "active": None,
            "last_closed": history[0],
            "history": history,
        }

    # 2) Sin misión activa -> verificar muestra mínima obligatoria (>= 5 partidas válidas)
    valid_rows = filter_valid_mission_rows(all_rows, q_norm, role_norm, ignored_ids)
    if len(valid_rows) < MIN_BASELINE_GAMES:
        return {
            "status": "collecting_baseline",
            "queue": q_norm,
            "role": role_norm,
            "role_es": role_es,
            "valid_games": len(valid_rows),
            "min_games": MIN_BASELINE_GAMES,
            "message": (
                f"Recopilando línea base en {role_es} ({q_norm}): "
                f"llevas {len(valid_rows)}/{MIN_BASELINE_GAMES} partidas válidas."
            ),
            "active": None,
            "last_closed": history[0] if history else None,
            "history": history,
        }

    if not auto_create:
        return {
            "status": "ready_to_create",
            "queue": q_norm,
            "role": role_norm,
            "role_es": role_es,
            "valid_games": len(valid_rows),
            "active": None,
            "last_closed": history[0] if history else None,
            "history": history,
        }

    # Calcular línea base sobre las últimas min(20, N) partidas válidas del rol/cola
    base_slice = valid_rows[-20:]
    extracted = [_extract_row_metrics(r) for r in base_slice]
    n_base = len(extracted)
    baseline_avgs = {
        mk: round(sum(e[mk] for e in extracted) / n_base, 3)
        for mk in ("deaths", "cs_min", "vspm", "pinks", "kp")
    }
    bm_targets = _benchmark_targets_from_rank(rank_label, role_norm)
    chosen_mk, gap_score = _select_priority_metric(role_norm, baseline_avgs, bm_targets)
    meta = METRIC_META[chosen_mk]
    target_val = _compute_achievable_target(chosen_mk, baseline_avgs[chosen_mk], bm_targets["nxt"][chosen_mk])

    started_at = str(base_slice[-1].get("Fecha") or datetime.now().strftime("%Y-%m-%d %H:%M"))
    new_active = {
        "id": str(uuid.uuid4())[:12],
        "queue": q_norm,
        "role": role_norm,
        "role_es": role_es,
        "metric_key": chosen_mk,
        "metric_label": meta["label"],
        "direction": meta["direction"],
        "target_value": target_val,
        "title": meta["title_tpl"].format(target=_format_val(chosen_mk, target_val), role_es=role_es),
        "baseline_value": round(baseline_avgs[chosen_mk], 2),
        "baseline_games": n_base,
        "baseline_context": {
            "avg_kp": round(baseline_avgs["kp"], 1),
            "avg_cs_min": round(baseline_avgs["cs_min"], 2),
            "avg_vspm": round(baseline_avgs["vspm"], 3),
            "rank_current_vspm": bm_targets["cur"]["vspm"],
        },
        "baseline_match_ids": [str(r.get("Match_ID") or "").strip() for r in base_slice],
        "rank_at_start": str(rank_label or bm_targets["cur_label"]),
        "tier_summary": bm_targets["tier_summary"],
        "gap_score": gap_score,
        "started_at": started_at,
        "progress": 0,
        "target_games": MISSION_TARGET_GAMES,
        "current_avg": None,
        "counted_matches": [],
    }
    q_store["active"] = new_active
    q_store["awaiting_renewal"] = False
    _save_mission_store(store, account_name=account_name, store_path=store_path_override)
    return {
        "status": "active",
        "queue": q_norm,
        "role": role_norm,
        "role_es": role_es,
        "current_primary_role": role_norm,
        "current_primary_role_es": role_es,
        "role_changed": False,
        "pending_live_count": 0,
        "active": new_active,
        "last_closed": history[0] if history else None,
        "history": history,
    }


def renew_training_mission(
    queue_name: str,
    primary_role: str,
    rank_label: str | None = None,
    *,
    account_name: str | None = None,
    rows_override: list[dict] | None = None,
    ignored_ids_override: set[str] | None = None,
    store_path_override: Path | None = None,
) -> dict:
    """Renueva limpiamente la misión de una cola conservando intacto history (últimas 10)."""
    q_norm = _normalize_queue_name(queue_name)
    if q_norm not in RANKED_MISSION_QUEUES:
        return {"status": "unsupported_queue", "queue": q_norm, "active": None, "history": []}
    with _MISSION_LOCK:
        store = _load_mission_store(account_name=account_name, store_path=store_path_override)
        store[q_norm]["active"] = None
        store[q_norm]["awaiting_renewal"] = False
        _save_mission_store(store, account_name=account_name, store_path=store_path_override)
        return _sync_training_mission_unlocked(
            q_norm,
            primary_role,
            rank_label,
            account_name=account_name,
            rows_override=rows_override,
            ignored_ids_override=ignored_ids_override,
            store_path_override=store_path_override,
            auto_create=True,
        )
