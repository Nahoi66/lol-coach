import asyncio
import logging
import os
import threading
import time
from collections import OrderedDict
from datetime import datetime
import edge_tts
from flask import Flask, Response, jsonify, render_template, request

from advisor import (
    ROLE_QUESTS_2026,
    champ_covers_team_need,
    clear_live_tip_cache,
    generate_profile_diagnosis,
    get_ban_recommendation,
    get_champ_select_advice,
    get_draft_counterpick,
    get_live_build_advice,
    get_prepick_role_counters,
)
from champion_data import load_ddragon_champions
from ddragon_sync import format_patch_short, sync_ddragon
from item_data import count_completed_items, get_ddragon_version, load_ddragon_items, map_id_for_mode
import config
from config import (
    ACCOUNT_NAME,
    ACCOUNT_REGION,
    ALLOWED_POOL,
    FLASK_HOST,
    FLASK_PORT,
    GEMINI_API_KEY,
    LCU_POLL_SECONDS,
    LIVE_POLL_SECONDS,
    update_env_values,
)
from feedback import save_and_send_feedback
from history import (
    build_habit_cycle_summary,
    build_live_micro_challenge,
    resolve_live_mission_context,
    delete_history_match,
    compute_adaptive_level,
    ensure_history_file,
    get_block_summary,
    get_champ_memory_status,
    get_coach_memory,
    get_recent_loss_streak,
    get_saved_profile_analysis,
    has_pending_live_ranked,
    merge_lcu_analysis_into_memory,
    read_history,
    rebuild_coach_memory,
    save_game_snapshot,
    save_match_note,
)
from preferences import load_preferences, save_preferences
from updater import apply_release_update, check_release_update
from missions import renew_training_mission, sync_training_mission
import telemetry
from lcu_client import (
    apply_item_set_to_lcu,
    apply_rune_page_to_lcu,
    apply_summoner_spells_to_lcu,
    fetch_last_eog_result,
    fetch_lcu_profile_analysis,
    get_current_queue_label,
    get_current_ranked_lp,
    get_current_ranked_state,
    poll_champ_select,
)
from visual_icons import get_champion_icon, resolve_rune_page_ids
from live_client import poll_live_game
from riot_api import (
    fetch_riot_api_profile_analysis,
    get_cached_scouting,
    is_partial_or_degraded_profile,
    scout_allies_async,
    scout_enemies_async,
)
from voice import VoiceCoach

app = Flask(
    __name__,
    template_folder=str(config.get_resource_path("templates")),
    static_folder=str(config.get_resource_path("static")),
)

# Reducir ruido en consola por el polling de /api/state
logging.getLogger("werkzeug").setLevel(logging.WARNING)

voice_coach = VoiceCoach()
state_lock = threading.Lock()

app_state = {
    "phase": "IDLE",  # IDLE | CHAMP_SELECT | IN_GAME
    "demo_mode": None,  # None | champ_select | in_game
    "last_updated": "",
    "champ_select": None,
    "champ_select_advice": None,
    "last_champ_select": None,
    "last_champ_select_advice": None,
    "last_draft_counterpick": None,
    "last_ban_recommendation": None,
    "live_game": None,
    "live_build": None,
    "last_in_game": None,
    "last_saved_game": None,
    "premade_5": False,
    "auto_apply_toast": None,
}
_auto_applied_lock_key: str | None = None
_cs_lobby_seq: int = 0
_snapshot_loaded_for_slug: str | None = None
_last_snapshot_disk_save_ts: float = 0.0


def _persist_last_match_snapshot_to_disk(account_name: str | None = None) -> None:
    """Persiste last_champ_select y last_in_game en accounts/<slug>/cache/last_match_snapshot.json."""
    try:
        import json as _json
        acc = account_name if account_name is not None else config.ACCOUNT_NAME
        path = config.get_last_match_snapshot_path(acc)
        with state_lock:
            payload = {
                "account_slug": config.get_account_slug(acc),
                "saved_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "last_champ_select": app_state.get("last_champ_select"),
                "last_champ_select_advice": app_state.get("last_champ_select_advice"),
                "last_draft_counterpick": app_state.get("last_draft_counterpick"),
                "last_ban_recommendation": app_state.get("last_ban_recommendation"),
                "last_in_game": app_state.get("last_in_game"),
            }
        if not payload["last_champ_select"] and not payload["last_in_game"]:
            if path.exists():
                path.unlink(missing_ok=True)
            return
        path.write_text(_json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _ensure_last_match_snapshot_loaded(account_name: str | None = None) -> None:
    """Carga el snapshot guardado para la cuenta activa (aislamiento total al cambiar de cuenta)."""
    global _snapshot_loaded_for_slug
    acc = account_name if account_name is not None else config.ACCOUNT_NAME
    slug = config.get_account_slug(acc)
    if _snapshot_loaded_for_slug == slug:
        return
    _snapshot_loaded_for_slug = slug
    loaded = None
    try:
        import json as _json
        path = config.get_last_match_snapshot_path(acc)
        if path.exists():
            data = _json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("account_slug") in (None, slug):
                loaded = data
    except Exception:
        loaded = None
    with state_lock:
        app_state["last_champ_select"] = (loaded or {}).get("last_champ_select")
        app_state["last_champ_select_advice"] = (loaded or {}).get("last_champ_select_advice")
        app_state["last_draft_counterpick"] = (loaded or {}).get("last_draft_counterpick")
        app_state["last_ban_recommendation"] = (loaded or {}).get("last_ban_recommendation")
        app_state["last_in_game"] = (loaded or {}).get("last_in_game")

# Estado interno para detectar fin de partida, guardar snapshot, Core congelado y alertas defensivas
_active_game_snapshot: dict | None = None
_missed_live_polls = 0
_last_defensive_item: str | None = None
_last_defensive_alert_ts = 0.0
_locked_core_slots: list[dict] | None = None
_game_pink_bought = False
_seen_boots_id: str | None = None
_manual_boots_mission_slot = False
_last_ui_poll_ts: float = 0.0


def should_auto_open_browser(max_idle_sec: float = 65.0) -> bool:
    """Devuelve True solo si NO hay una pestaña de EloForge activa en los últimos max_idle_sec segundos."""
    if _last_ui_poll_ts <= 0.0:
        return True
    return (time.time() - _last_ui_poll_ts) >= max_idle_sec
_BOOTS_TIER_RANK: dict[str, int] = {
    "1001": 1,
    "3006": 2, "3008": 2, "3009": 2, "3020": 2, "3047": 2, "3111": 2, "3158": 2,
    "3168": 3, "3170": 3, "3171": 3, "3172": 3, "3173": 3, "3174": 3, "3175": 3,
}


def _track_seen_boots(item_ids: list) -> str | None:
    """Recuerda el mayor itemID de botas visto en slots 0-5 durante la partida activa (workaround Riot #1211)."""
    global _seen_boots_id
    cur_rank = _BOOTS_TIER_RANK.get(str(_seen_boots_id or ""), 0)
    for raw in item_ids or []:
        sid = str(raw).strip()
        rk = _BOOTS_TIER_RANK.get(sid, 0)
        if rk >= cur_rank and rk > 0:
            _seen_boots_id = sid
            cur_rank = rk
    return _seen_boots_id
_game_start_announced = False
_game_start_ts = 0.0
_game_start_lp: dict | None = None
_last_cs_role: str | None = None
_last_cs_direct_opponent: str | None = None
_last_cs_enemies_sig: str = ""
_last_cs_change_ts: float = 0.0


def _build_live_checklist(live_data: dict, pink_bought: bool) -> dict:
    me = live_data.get("me", {})
    allies_names = [a.get("champion", "") for a in live_data.get("allies", []) if not a.get("is_me")]
    lvl = compute_adaptive_level(read_history())
    memory = get_coach_memory()
    champ = me.get("champion", "")
    role = me.get("role", "ADC")
    deaths = int(me.get("deaths", 0))
    cs_min = float(me.get("cs_per_min", 0.0))
    kp = float(me.get("kp_pct", 0.0))

    # Modo ARAM: sin Pink ni CS/m de Grieta; evaluar únicamente Muertes y KP% acordes a ARAM
    game_mode = str(live_data.get("game_mode", "CLASSIC")).upper()
    queue_label = str(live_data.get("queue_label", "")).upper()
    is_aram = game_mode in ("ARAM", "KIWI") or "ARAM" in queue_label
    if is_aram:
        aram_max_deaths = 8
        aram_min_kp = 60
        deaths_ok = deaths <= aram_max_deaths
        kp_ok = kp >= aram_min_kp
        items = [
            {"key": "deaths", "label": "Muertes", "ok": deaths_ok, "status": "ok" if deaths_ok else "bad", "detail": f"{deaths} (≤{aram_max_deaths})"},
            {"key": "kp", "label": "KP%", "ok": kp_ok, "status": "ok" if kp_ok else "bad", "detail": f"{kp}% (≥{aram_min_kp}%)"},
        ]
        passed = sum(1 for it in items if it["status"] == "ok")
        return {
            "level_name": "ARAM",
            "is_aram": True,
            "passed": passed,
            "total": len(items),
            "summary": f"Cumplimiento ARAM: {passed}/{len(items)} ✅",
            "items": items,
        }

    # Ticket inteligente "Draft/Pick":
    # ✅ verde si es Pool Activo ("En forma") O cubre necesidad real del equipo
    # ⚠️ amarillo si es experimental (0-2p)
    # ❌ rojo solo si está clasificado como Pick frío (quema LP)
    mem_status = get_champ_memory_status(champ, memory)
    covers_need, need_reason = champ_covers_team_need(champ, allies_names)
    if mem_status["tier"] == "cold":
        draft_status = "bad"
        draft_detail = f"{champ} · {mem_status['label']}"
    elif mem_status["tier"] == "hot":
        draft_status = "ok"
        draft_detail = f"{champ} · {mem_status['label']}"
    elif covers_need:
        draft_status = "ok"
        draft_detail = f"{champ} · {need_reason}"
    else:
        draft_status = "warn"
        draft_detail = f"{champ} · {mem_status['label']}"

    deaths_ok = deaths <= lvl["max_deaths"]
    game_sec = float(live_data.get("game_time_sec", 0.0) or 0.0)
    is_early_neutral = game_sec < 120.0
    allies_list = live_data.get("allies") or []
    team_kills_tot = sum(int(a.get("kills", 0) or 0) for a in allies_list)
    kp_neutral = is_early_neutral or team_kills_tot == 0

    role_l = str(role or "ADC").strip().lower()
    role_min_kp = 58 if role_l in ("support", "sup") else (56 if role_l in ("jungla", "jungle") else (44 if role_l == "top" else 50))
    role_min_cs = 0.0 if role_l in ("support", "sup") else (max(5.5, round(lvl["min_cs"] - 0.8, 1)) if role_l in ("jungla", "jungle") else (max(6.0, round(lvl["min_cs"] - 0.4, 1)) if role_l == "top" else lvl["min_cs"]))

    cs_ok = True if role_min_cs <= 0 else (cs_min >= role_min_cs)
    kp_ok = kp >= role_min_kp

    # Visión real calibrada a minuto y rol
    ward_score = int(round(float(me.get("ward_score", 0.0) or 0.0)))
    mins = max(1.0, game_sec / 60.0)
    vis_per_min_target = 1.5 if role_l in ("support", "sup") else (0.9 if role_l in ("jungla", "jungle") else 0.7)
    expected_vis = max(2, int(round(mins * vis_per_min_target)))
    vis_ok = True if mins < 4.0 else (ward_score >= expected_vis)

    cs_status = "neutral" if (role_min_cs > 0 and is_early_neutral) else ("ok" if cs_ok else "bad")
    kp_status = "neutral" if kp_neutral else ("ok" if kp_ok else "bad")
    vis_status = "neutral" if is_early_neutral else ("ok" if vis_ok else "warn")

    items = [
        {"key": "draft", "label": "Draft/Pick", "ok": draft_status == "ok", "status": draft_status, "detail": draft_detail},
        {"key": "deaths", "label": "Muertes", "ok": deaths_ok, "status": "ok" if deaths_ok else "bad", "detail": f"{deaths} (≤{lvl['max_deaths']})"},
        {"key": "cs", "label": "CS/m", "ok": cs_ok, "status": cs_status, "detail": f"{cs_min} (≥{role_min_cs})" if role_min_cs > 0 else "N/A"},
        {"key": "kp", "label": "KP%", "ok": kp_ok, "status": kp_status, "detail": f"{kp}% (≥{role_min_kp}%)"},
        {"key": "vision", "label": "Visión", "ok": vis_ok, "status": vis_status, "detail": f"{ward_score} (meta ≥{expected_vis})"},
    ]
    passed = sum(1 for it in items if it["status"] == "ok")
    return {
        "level_name": lvl["name"],
        "passed": passed,
        "total": len(items),
        "summary": f"Cumplimiento: {passed}/{len(items)} ✅",
        "items": items,
    }

ALLOWED_TTS_VOICES = {
    "es-CL-LorenzoNeural",
    "es-CL-CatalinaNeural",
    "es-MX-JorgeNeural",
    "es-MX-DaliaNeural",
}
DEFAULT_TTS_VOICE = "es-CL-LorenzoNeural"
_tts_cache: OrderedDict[tuple[str, str], bytes] = OrderedDict()
_tts_cache_lock = threading.Lock()


async def _synthesize_edge_tts_mp3(text: str, voice: str) -> bytes:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate="+8%")
    chunks = bytearray()
    async for chunk in communicate.stream():
        if chunk.get("type") == "audio":
            chunks.extend(chunk["data"])
    return bytes(chunks)


def _build_demo_state(mode: str, demo_role: str = "bottom") -> dict:
    if mode == "champ_select":
        role_key = (demo_role or "bottom").strip().lower()
        presets = {
            "top": ("Top", "Malphite", "Aatrox"),
            "jungle": ("Jungla", "Amumu", "Viego"),
            "middle": ("Mid", "Vex", "Hwei"),
            "bottom": ("ADC", "Ashe", "Kai'Sa"),
            "utility": ("Support", "Braum", "Leona"),
        }
        role_label, demo_champ, demo_opp = presets.get(role_key, presets["bottom"])
        cs = {
            "in_champ_select": True,
            "is_ban_phase": True,
            "my_ban_completed": False,
            "my_champ": demo_champ,
            "my_champ_locked": False,
            "my_role": role_key,
            "my_role_label": role_label,
            "direct_opponent": demo_opp,
            "allies": ["Jarvan IV", "Vex", "Braum", "Ornn"],
            "ally_hovers": ["Jarvan IV", "Vex", "Braum", "Ornn"],
            "enemies": ["Aatrox", "Viego", "Hwei", "Kai'Sa", "Leona"],
            "banned_champs": [],
        }
        advice = get_champ_select_advice(
            cs["my_champ"], cs["my_role"], cs["enemies"], cs["allies"], direct_opponent=demo_opp, allow_gemini=False
        )
        counterpick = get_draft_counterpick(
            cs["my_role"],
            cs["enemies"],
            cs["allies"],
            my_champ=cs["my_champ"],
            banned_champs=cs["banned_champs"],
            direct_opponent=demo_opp,
            allow_gemini=False,
        )
        ban_rec = get_ban_recommendation(
            cs["my_role"], cs["my_champ"], cs["ally_hovers"], cs["banned_champs"]
        )
        return {
            "phase": "CHAMP_SELECT",
            "champ_select": cs,
            "champ_select_advice": advice,
            "draft_counterpick": counterpick,
            "ban_recommendation": ban_rec,
        }

    if mode == "in_game":
        enemies = [
            {"name": "RivalTop#LAS", "champion": "Aatrox", "position": "TOP", "kills": 5, "deaths": 1, "assists": 2, "cs": 132, "ward_score": 12.0, "level": 11, "items": ["Sundered Sky", "Plated Steelcaps"], "is_me": False, "scout": {"rank": "Platino IV", "tier": "platinum", "wr": 59, "games": 84, "tag": "🔥 Peligro", "tag_type": "bad", "premade_group": 1, "premade_size": 2, "premade_shared": 6}},
            {"name": "RivalJg#LAS", "champion": "Amumu", "position": "JUNGLE", "kills": 2, "deaths": 2, "assists": 7, "cs": 95, "ward_score": 18.0, "level": 10, "items": ["Sunfire Aegis", "Thornmail"], "is_me": False, "scout": {"rank": "Oro II", "tier": "gold", "wr": 51, "games": 62, "tag": None, "tag_type": None, "premade_group": 1, "premade_size": 2, "premade_shared": 6}},
            {"name": "RivalMid#LAS", "champion": "Hwei", "position": "MIDDLE", "kills": 6, "deaths": 1, "assists": 4, "cs": 148, "ward_score": 14.0, "level": 11, "items": ["Luden's Companion", "Sorcerer's Shoes"], "is_me": False, "scout": {"rank": "Esmeralda IV", "tier": "emerald", "wr": 61, "games": 53, "tag": "🔥 Peligro", "tag_type": "bad"}},
            {"name": "RivalBot#LAS", "champion": "Kai'Sa", "position": "BOTTOM", "kills": 3, "deaths": 3, "assists": 3, "cs": 128, "ward_score": 11.0, "level": 10, "items": ["Kraken Slayer", "Berserker's Greaves"], "is_me": False, "scout": {"rank": "Oro IV", "tier": "gold", "wr": 44, "games": 91, "tag": "🎯 Punto débil", "tag_type": "good"}},
            {"name": "RivalSup#LAS", "champion": "Leona", "position": "UTILITY", "kills": 0, "deaths": 4, "assists": 8, "cs": 22, "ward_score": 34.0, "level": 8, "items": ["Locket of the Iron Solari"], "is_me": False, "scout": {"rank": "Plata I", "tier": "silver", "wr": 45, "games": 47, "tag": "🎯 Punto débil", "tag_type": "good"}},
        ]
        allies = [
            {"name": "AliadoTop#LAS", "champion": "Ornn", "champion_icon": get_champion_icon("Ornn"), "position": "TOP", "kills": 2, "deaths": 2, "assists": 4, "cs": 120, "ward_score": 14.0, "level": 11, "items": ["Sunfire Aegis"], "is_me": False, "is_bot": False, "is_streamer_mode": False, "scout": {"rank": "Platino IV", "tier": "platinum", "wr": 52, "games": 64, "tag": None, "tag_type": None}},
            {"name": "AliadoJg#LAS", "champion": "Jarvan IV", "champion_icon": get_champion_icon("Jarvan IV"), "position": "JUNGLE", "kills": 4, "deaths": 3, "assists": 6, "cs": 102, "ward_score": 19.0, "level": 10, "items": ["Eclipse"], "is_me": False, "is_bot": False, "is_streamer_mode": False, "scout": {"rank": "Oro I", "tier": "gold", "wr": 54, "games": 48, "tag": None, "tag_type": None, "premade_group": 1, "premade_size": 2, "premade_shared": 7}},
            {"name": "AliadoMid#LAS", "champion": "Vex", "champion_icon": get_champion_icon("Vex"), "position": "MIDDLE", "kills": 3, "deaths": 4, "assists": 3, "cs": 135, "ward_score": 13.0, "level": 10, "items": ["Luden's Companion"], "is_me": False, "is_bot": False, "is_streamer_mode": False, "scout": {"rank": "Oro II", "tier": "gold", "wr": 51, "games": 72, "tag": None, "tag_type": None, "premade_group": 1, "premade_size": 2, "premade_shared": 7}},
            {"name": ACCOUNT_NAME, "champion": "Ashe", "champion_icon": get_champion_icon("Ashe"), "position": "BOTTOM", "kills": 4, "deaths": 2, "assists": 6, "cs": 118, "ward_score": 15.0, "level": 10, "items": ["Kraken Slayer", "Gluttonous Greaves"], "is_me": True, "is_bot": False, "is_streamer_mode": False},
            {"name": "AliadoSup", "champion": "Braum", "champion_icon": get_champion_icon("Braum"), "position": "UTILITY", "kills": 0, "deaths": 3, "assists": 9, "cs": 24, "ward_score": 36.0, "level": 9, "items": ["Locket of the Iron Solari"], "is_me": False, "is_bot": False, "is_streamer_mode": True},
        ]
        live = {
            "in_game": True,
            "game_mode": "CLASSIC",
            "is_ranked_eligible": True,
            "mode_label": "Grieta del Invocador",
            "game_time_sec": 920.0,
            "game_time_str": "15:20",
            "me": {
                "champion": "Ashe",
                "role": "ADC",
                "kills": 4,
                "deaths": 2,
                "assists": 6,
                "cs": 118,
                "cs_per_min": 7.7,
                "kp_pct": 76.9,
                "ward_score": 15.0,
                "gold": 1450,
                "items": ["Gluttonous Greaves", "Kraken Slayer", "Control Ward"],
                "item_ids": ["3008", "6672", "2055"],
                "has_pink_now": True,
                "pink_bought": True,
            },
            "allies": allies,
            "enemies": enemies,
        }
        build = get_live_build_advice(
            "Ashe",
            "ADC",
            enemies,
            920.0,
            "CLASSIC",
            my_items=live["me"]["items"],
            my_item_ids=live["me"]["item_ids"],
            current_gold=int(live["me"].get("gold", 0) or 0),
            is_demo=True,
            my_stats=live["me"],
        )
        live_checklist = _build_live_checklist(live, pink_bought=True)
        prefs = load_preferences()
        micro_ch = build_live_micro_challenge(live, pink_bought=True) if prefs.get("micro_challenge", True) else None
        return {
            "phase": "IN_GAME",
            "live_game": live,
            "live_build": build,
            "live_checklist": live_checklist,
            "micro_challenge": micro_ch,
            "pregame_plan": [
                "Castigar: pelea cerca de tus súbditos (para dividir los misiles de su Q) y castígala cuando gaste Q en farmear.",
                "Respetar: nunca te quedes aislado 1v1 contra su Q completa ni comas su W gratis en línea.",
            ],
            "pregame_opponent": "Kai'Sa",
        }

    return {"phase": "IDLE"}


def _background_poller():
    global _active_game_snapshot, _missed_live_polls, _last_defensive_item, _last_defensive_alert_ts
    global _locked_core_slots, _game_pink_bought, _game_start_announced, _game_start_ts, _game_start_lp
    global _seen_boots_id, _manual_boots_mission_slot
    global _last_cs_role, _last_cs_direct_opponent, _last_cs_enemies_sig, _last_cs_change_ts
    global _auto_applied_lock_key, _cs_lobby_seq
    sync_ddragon()
    load_ddragon_champions()
    load_ddragon_items()
    ensure_history_file()
    telemetry.start_ping_scheduler()
    rebuild_coach_memory()

    while True:
        with state_lock:
            in_demo = app_state["demo_mode"] is not None

        if in_demo:
            time.sleep(1.5)
            continue

        # 1) Verificar primero si estamos en partida en vivo (puerto 2999)
        live_data = poll_live_game()
        if live_data:
            _missed_live_polls = 0
            is_new_game = _active_game_snapshot is None
            if is_new_game:
                clear_live_tip_cache()
                voice_coach.reset_game_milestones()
                _last_defensive_item = None
                _last_defensive_alert_ts = 0.0
                _locked_core_slots = None
                _game_pink_bought = False
                _seen_boots_id = None
                _manual_boots_mission_slot = False
                _game_start_announced = False
                _game_start_ts = time.time()
                # Detectar cola exacta (Solo/Dúo, Flexible, Normal, ARAM, Práctica)
                q_lcu = get_current_queue_label()
                if q_lcu:
                    live_data["queue_label"] = q_lcu
                else:
                    gm = str(live_data.get("game_mode", "CLASSIC")).upper()
                    n_players = len(live_data.get("allies", [])) + len(live_data.get("enemies", []))
                    if n_players < 10 or "PRACTICE" in gm:
                        live_data["queue_label"] = "Práctica"
                    elif gm in ("ARAM", "KIWI"):
                        live_data["queue_label"] = "ARAM"
                    else:
                        live_data["queue_label"] = "Normal"
                _game_start_lp = (
                    get_current_ranked_state(live_data["queue_label"])
                    if live_data["queue_label"] in ("Solo/Dúo", "Flexible")
                    else None
                )
            else:
                live_data["queue_label"] = _active_game_snapshot.get("queue_label", "Solo/Dúo")
                # Si LCU aún no había reportado la cola/LP al segundo 0, reintentar durante los primeros 60s
                if _game_start_lp is None and (time.time() - _game_start_ts) <= 60.0:
                    q_retry = get_current_queue_label()
                    if q_retry in ("Solo/Dúo", "Flexible"):
                        live_data["queue_label"] = q_retry
                        _game_start_lp = get_current_ranked_state(q_retry)
                    elif live_data["queue_label"] in ("Solo/Dúo", "Flexible"):
                        _game_start_lp = get_current_ranked_state(live_data["queue_label"])
            _active_game_snapshot = live_data

            me = live_data["me"]
            if me.get("has_pink_now"):
                _game_pink_bought = True
            me["pink_bought"] = _game_pink_bought
            _track_seen_boots(me.get("item_ids", []))

            game_mode = live_data.get("game_mode", "CLASSIC")
            effective_role = _last_cs_role or me["role"]
            me["role"] = effective_role
            me["direct_opponent"] = _last_cs_direct_opponent
            build = get_live_build_advice(
                me["champion"],
                effective_role,
                live_data["enemies"],
                live_data["game_time_sec"],
                game_mode,
                my_items=me.get("items", []),
                my_item_ids=me.get("item_ids", []),
                locked_core=_locked_core_slots,
                direct_opponent=_last_cs_direct_opponent,
                current_gold=int(me.get("gold", 0) or 0),
                my_stats=me,
                seen_boots_id=_seen_boots_id,
                boots_in_mission_slot=_manual_boots_mission_slot,
            )
            live_checklist = _build_live_checklist(live_data, _game_pink_bought)

            # Retratos de los 4 aliados + Scouting escalonado anti-429 (solo rango + premade, cero etiquetas negativas)
            for a in (live_data.get("allies") or []):
                if not a.get("champion_icon"):
                    a["champion_icon"] = get_champion_icon(a.get("champion", ""))

            # Scouting en vivo de los 5 enemigos usando Worker o Riot API oficial (1 sola vez por partida, asíncrono)
            if (config.RIOT_API_KEY or config.WORKER_URL) and live_data.get("enemies"):
                match_sig = f"{me['champion']}:" + ",".join(sorted(str(e.get("name", "")) for e in live_data["enemies"]))
                scout_enemies_async(live_data["enemies"], config.ACCOUNT_REGION, config.RIOT_API_KEY, match_sig)
                scout_map = get_cached_scouting(match_sig)
                for e in live_data["enemies"]:
                    sc = scout_map.get(str(e.get("name", "")).strip())
                    if sc:
                        e["scout"] = sc
                # Scouting aliado escalonado (espera a que termine el scouting enemigo + 2.5s)
                if live_data.get("allies"):
                    ally_sig = f"allies:{match_sig}"
                    scout_allies_async(
                        live_data["allies"],
                        config.ACCOUNT_REGION,
                        config.RIOT_API_KEY,
                        ally_sig,
                        wait_for_sig=match_sig,
                    )
                    ally_scout_map = get_cached_scouting(ally_sig)
                    for a in live_data["allies"]:
                        if a.get("is_me"):
                            continue
                        asc = ally_scout_map.get(str(a.get("name", "")).strip())
                        if asc:
                            a["scout"] = asc

            # Aviso de voz al iniciar partida + congelar Core (Botas + 1º + 2º Núcleo) una sola vez
            waiting_gemini = bool(build.get("gemini_pending")) and (time.time() - _game_start_ts < 4.0)
            if not _game_start_announced and not waiting_gemini:
                # Congelar Core al inicio de la partida para que no cambie a mitad de juego
                if _locked_core_slots is None and build.get("boots_item") and len(build.get("core_items", [])) >= 2:
                    _locked_core_slots = [
                        dict(build["boots_item"]),
                        dict(build["core_items"][0]),
                        dict(build["core_items"][1]),
                    ]
                core1_name = (
                    build["core_items"][0]["name"]
                    if build.get("core_items")
                    else (build["core"][0] if build.get("core") else "tu núcleo")
                )
                voice_coach.trigger_once(
                    "game_start",
                    f"Partida iniciada con {me['champion']}. Prioriza {core1_name}.",
                )
                _game_start_announced = True

            # Aviso defensivo: máx. 1 vez cada 6 minutos, SOLO con >= 2 ítems completos y SOLO si el ítem existe en la build actual
            def_item = build["situational_items"][2]["name"] if len(build.get("situational_items", [])) >= 3 else None
            build_item_names_now = {
                str(x.get("name") or "").strip().lower()
                for x in ([build.get("boots_item")] + list(build.get("core_items") or []) + list(build.get("situational_items") or []))
                if isinstance(x, dict) and x.get("name")
            }
            completed_count = count_completed_items(me.get("item_ids", []), map_id=map_id_for_mode(game_mode))
            if def_item and def_item.strip().lower() in build_item_names_now and _game_start_announced:
                if (
                    _last_defensive_item is not None
                    and def_item != _last_defensive_item
                    and completed_count >= 2
                    and (time.time() - _last_defensive_alert_ts >= 360.0)
                ):
                    voice_coach.trigger_once(
                        f"def_change:{def_item}:{int(time.time() // 360)}",
                        f"Ajuste defensivo: prioriza {def_item}.",
                    )
                    _last_defensive_alert_ts = time.time()
                _last_defensive_item = def_item

            prefs = load_preferences()
            voice_coach.evaluate_live_milestones(live_data, build=build, prefs=prefs)
            micro_ch = (
                build_live_micro_challenge(live_data, pink_bought=_game_pink_bought)
                if prefs.get("micro_challenge", True)
                else None
            )

            with state_lock:
                # Conservar el último briefing de Champ Select mientras la partida siga activa y post-partida
                if app_state.get("champ_select") and app_state.get("champ_select_advice"):
                    app_state["last_champ_select"] = app_state["champ_select"]
                    app_state["last_champ_select_advice"] = app_state["champ_select_advice"]
                    app_state["last_draft_counterpick"] = app_state.get("draft_counterpick")
                    app_state["last_ban_recommendation"] = app_state.get("ban_recommendation")
                app_state["phase"] = "IN_GAME"
                app_state["live_game"] = live_data
                app_state["live_build"] = build
                app_state["live_checklist"] = live_checklist
                app_state["micro_challenge"] = micro_ch
                app_state["last_in_game"] = {
                    "live_game": live_data,
                    "live_build": build,
                    "live_checklist": live_checklist,
                    "micro_challenge": micro_ch,
                }
                app_state["champ_select"] = None
                app_state["champ_select_advice"] = None
                app_state["last_updated"] = datetime.now().strftime("%H:%M:%S")
            # Persistir a disco cada ~15 s durante IN_GAME para sobrevivir cierres bruscos
            global _last_snapshot_disk_save_ts
            if (time.time() - _last_snapshot_disk_save_ts) >= 15.0:
                _last_snapshot_disk_save_ts = time.time()
                _persist_last_match_snapshot_to_disk()

            time.sleep(1.0 if waiting_gemini else LIVE_POLL_SECONDS)
            continue

        # Si acabamos de salir de una partida activa, leer EOG de LCU para V/D exacto y guardar en su Cola
        if _active_game_snapshot is not None:
            _missed_live_polls += 1
            if _missed_live_polls >= 2:
                q_lbl = str(_active_game_snapshot.get("queue_label", "Normal"))
                if q_lbl != "Práctica" and float(_active_game_snapshot.get("game_time_sec", 0.0)) >= 180.0:
                    if not _active_game_snapshot.get("game_result"):
                        eog_res = fetch_last_eog_result()
                        if eog_res:
                            _active_game_snapshot["game_result"] = eog_res
                    lp_delta_str = ""
                    if q_lbl in ("Solo/Dúo", "Flexible") and isinstance(_game_start_lp, dict):
                        start_abs = int(_game_start_lp.get("abs_lp", 0))
                        end_state = None
                        for attempt in range(8):
                            cand = get_current_ranked_state(q_lbl)
                            if cand is not None:
                                end_state = cand
                                if int(cand.get("abs_lp", 0)) != start_abs:
                                    break
                            if attempt < 7:
                                time.sleep(3.0)
                        if end_state is not None:
                            diff_lp = int(end_state.get("abs_lp", 0)) - start_abs
                            if -60 <= diff_lp <= 60 and diff_lp != 0:
                                lp_delta_str = f"+{diff_lp}" if diff_lp > 0 else str(diff_lp)
                        try:
                            logging.info(
                                "[LP] cola=%s start_abs=%s end_abs=%s delta=%s",
                                q_lbl,
                                start_abs,
                                (end_state or {}).get("abs_lp"),
                                lp_delta_str or "0/none",
                            )
                        except Exception:
                            pass
                    saved = save_game_snapshot(_active_game_snapshot, queue_label=q_lbl, lp_delta=lp_delta_str)
                    with state_lock:
                        app_state["last_saved_game"] = saved
                    # Enriquecer automáticamente el snapshot de Live Client Data con Match-V5 (reintentos 30s -> 90s -> 180s con ?refresh=1)
                    if q_lbl in ("Solo/Dúo", "Flexible") and (config.RIOT_API_KEY or config.WORKER_URL):
                        def _post_game_enrich_bg(q_name: str):
                            qt = "flex" if q_name == "Flexible" else "solo"
                            for delay_s in (30.0, 60.0, 90.0):
                                time.sleep(delay_s)
                                try:
                                    res = fetch_riot_api_profile_analysis(
                                        config.ACCOUNT_NAME,
                                        config.ACCOUNT_REGION,
                                        config.RIOT_API_KEY,
                                        queue_type=qt,
                                        force_refresh=True,
                                    )
                                    if res and res.get("ok"):
                                        from visual_icons import get_champion_icon as _gci_bg
                                        for cr in res.get("champions", []) or []:
                                            cr["icon"] = _gci_bg(cr.get("champ"))
                                        diag = generate_profile_diagnosis(res)
                                        if qt == "flex":
                                            import json as _json
                                            fl_full = {**res, "diagnosis": diag, "analyzed_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
                                            fl_path = config.get_profile_analysis_path("flex")
                                            fl_path.parent.mkdir(parents=True, exist_ok=True)
                                            fl_path.write_text(_json.dumps(fl_full, ensure_ascii=False, indent=2), encoding="utf-8")
                                        else:
                                            merge_lcu_analysis_into_memory(res, diag)
                                    if not has_pending_live_ranked(q_name, min_age_seconds=0):
                                        break
                                except Exception:
                                    pass
                        threading.Thread(target=_post_game_enrich_bg, args=(q_lbl,), daemon=True).start()
                _persist_last_match_snapshot_to_disk()
                _active_game_snapshot = None
                _game_start_lp = None
                _missed_live_polls = 0
                _last_defensive_item = None
                _locked_core_slots = None
                _seen_boots_id = None
                _manual_boots_mission_slot = False
                voice_coach.reset_game_milestones()

        # 2) Verificar si estamos en Selección de Campeones (LCU API local)
        cs_data = poll_champ_select()
        if cs_data:
            # Debounce de 2 segundos cada vez que el equipo enemigo revela un nuevo pick
            enemies_sig = ",".join(sorted(cs_data.get("enemies", [])))
            if enemies_sig != _last_cs_enemies_sig:
                _last_cs_enemies_sig = enemies_sig
                _last_cs_change_ts = time.time()
            allow_gemini = (time.time() - _last_cs_change_ts) >= 2.0

            _last_cs_role = cs_data.get("my_role_label") or _last_cs_role
            _last_cs_direct_opponent = cs_data.get("direct_opponent")

            is_aram_cs = bool(cs_data.get("is_aram", False))
            cs_game_mode = "ARAM" if is_aram_cs else "CLASSIC"
            # Poblar retratos de enemigos, misión de rol y counters puros del rol incluso en "Sin elegir"
            from visual_icons import get_champion_icon as _gci_cs
            cs_data["enemy_icons"] = [
                {"name": en, "icon": _gci_cs(en)}
                for en in (cs_data.get("enemies") or [])
                if en
            ]
            cs_role_key = str(cs_data.get("my_role") or "").strip().lower()
            cs_role_norm_map = {"top": "Top", "jungle": "Jungla", "jungla": "Jungla", "middle": "Mid", "mid": "Mid", "bottom": "ADC", "adc": "ADC", "utility": "Support", "support": "Support", "sup": "Support"}
            cs_role_norm = cs_role_norm_map.get(cs_role_key, str(cs_data.get("my_role_label") or "ADC"))
            cs_data["role_quest"] = None if is_aram_cs else ROLE_QUESTS_2026.get(cs_role_norm)
            cs_data["prepick_counters"] = (
                None
                if is_aram_cs
                else get_prepick_role_counters(
                    cs_role_norm,
                    cs_data.get("enemies", []),
                    cs_data.get("banned_champs", []),
                )
            )
            advice = None
            with state_lock:
                _premade_5_flag = bool(app_state.get("premade_5", False))
            counterpick = None if is_aram_cs else get_draft_counterpick(
                cs_data.get("my_role", ""),
                cs_data.get("enemies", []),
                cs_data.get("allies", []),
                my_champ=cs_data.get("my_champ", ""),
                banned_champs=cs_data.get("banned_champs", []),
                direct_opponent=cs_data.get("direct_opponent"),
                allow_gemini=allow_gemini,
                queue_id=cs_data.get("queue_id"),
                premade_5=_premade_5_flag,
            )
            _personal_ban_cands: list[dict] = []
            try:
                _q_for_ban = "flex" if int(cs_data.get("queue_id") or 0) == 440 else "solo"
                _hc_ban = build_habit_cycle_summary(
                    queue_filter="Flexible" if _q_for_ban == "flex" else "Solo/Dúo",
                    primary_role=cs_role_norm,
                )
                _personal_ban_cands = list(((_hc_ban.get("matchups") or {}).get("ban_candidates")) or [])
            except Exception:
                _personal_ban_cands = []
            ban_rec = None if is_aram_cs else get_ban_recommendation(
                cs_data.get("my_role", ""),
                cs_data.get("my_champ", ""),
                cs_data.get("ally_hovers", []),
                cs_data.get("banned_champs", []),
                personal_matchups=_personal_ban_cands,
            )
            if ban_rec and cs_data.get("is_ban_phase") and not cs_data.get("my_ban_completed"):
                voice_coach.trigger_once(
                    f"cs:ban:{ban_rec['role']}:{ban_rec['primary']}",
                    ban_rec["voice_text"],
                )
            if cs_data.get("my_champ") and cs_data["my_champ"] != "Sin elegir":
                advice = get_champ_select_advice(
                    cs_data["my_champ"],
                    cs_data.get("my_role", ""),
                    cs_data.get("enemies", []),
                    cs_data.get("allies", []),
                    direct_opponent=cs_data.get("direct_opponent"),
                    allow_gemini=allow_gemini,
                    game_mode=cs_game_mode,
                )
                # Aviso breve al detectar tu campeón en Fase 1 (una vez terminada la fase de ban)
                if not cs_data.get("is_ban_phase") or cs_data.get("my_ban_completed"):
                    hechizo = advice["summoner"]["hechizo"].replace("+", "más")
                    plan_corto = advice["plan_lvl_1_3"][0] if advice.get("plan_lvl_1_3") else ""
                    voice_coach.trigger_once(
                        f"cs:{cs_data['my_champ']}:{hechizo}",
                        f"Selección con {cs_data['my_champ']}: lleva {hechizo}. {plan_corto}",
                    )
            with state_lock:
                was_new_cs = app_state.get("phase") != "CHAMP_SELECT"
                if was_new_cs:
                    clear_live_tip_cache()
                    _cs_lobby_seq += 1
                    _auto_applied_lock_key = None
                    app_state["auto_apply_toast"] = None
                app_state["phase"] = "CHAMP_SELECT"
                app_state["champ_select"] = cs_data
                app_state["champ_select_advice"] = advice
                app_state["draft_counterpick"] = counterpick
                app_state["ban_recommendation"] = ban_rec
                # Al iniciar un nuevo Champ Select: limpiar last_in_game viejo y actualizar last_champ_select
                app_state["last_in_game"] = None
                if cs_data and advice:
                    app_state["last_champ_select"] = cs_data
                    app_state["last_champ_select_advice"] = advice
                    app_state["last_draft_counterpick"] = counterpick
                    app_state["last_ban_recommendation"] = ban_rec
                elif was_new_cs:
                    app_state["last_champ_select"] = None
                    app_state["last_champ_select_advice"] = None
                    app_state["last_draft_counterpick"] = None
                    app_state["last_ban_recommendation"] = None
                app_state["live_game"] = None
                app_state["live_build"] = None
                app_state["last_updated"] = datetime.now().strftime("%H:%M:%S")

            # Opt-in: Auto al fijar campeón (1 sola vez por lobby/campeón; jamás pisa ediciones manuales después)
            if cs_data and advice and cs_data.get("my_champ_locked") and cs_data.get("my_champ"):
                prefs_cs = load_preferences()
                if prefs_cs.get("auto_apply_on_lock", False):
                    lock_key = f"{_cs_lobby_seq}:{cs_data.get('my_champ')}"
                    if _auto_applied_lock_key != lock_key:
                        _auto_applied_lock_key = lock_key
                        auto_res = _apply_all_to_lcu(
                            adv=advice,
                            cs_raw=cs_data,
                            variant_id="standard",
                            include_runes=bool(prefs_cs.get("auto_apply_runes", True)),
                            include_spells=bool(prefs_cs.get("auto_apply_spells", True)),
                            include_itemset=bool(prefs_cs.get("auto_apply_itemset", True)),
                            is_demo=False,
                        )
                        if auto_res.get("applied"):
                            toast_msg = f"✅ Aplicado al fijar: {' · '.join(auto_res['applied'])}"
                            with state_lock:
                                app_state["auto_apply_toast"] = {
                                    "id": lock_key,
                                    "ts": time.time(),
                                    "msg": toast_msg,
                                }
            if was_new_cs or (cs_data and advice):
                _persist_last_match_snapshot_to_disk()
            time.sleep(LCU_POLL_SECONDS)
            continue

        # 3) Sin partida ni champ select -> IDLE (conservar snapshots last_champ_select y last_in_game post-partida)
        voice_coach.reset_champ_select_milestones()
        _auto_applied_lock_key = None
        _ensure_last_match_snapshot_loaded()
        with state_lock:
            app_state["phase"] = "IDLE"
            app_state["champ_select"] = None
            app_state["champ_select_advice"] = None
            app_state["draft_counterpick"] = None
            app_state["ban_recommendation"] = None
            app_state["live_game"] = None
            app_state["live_build"] = None
            app_state["last_updated"] = datetime.now().strftime("%H:%M:%S")

        time.sleep(LCU_POLL_SECONDS)


@app.route("/")
def index():
    prefs = load_preferences()
    try:
        st_dir = config.get_resource_path("static")
        m_css = int((st_dir / "style.css").stat().st_mtime) if (st_dir / "style.css").exists() else 0
        m_js = int((st_dir / "app.js").stat().st_mtime) if (st_dir / "app.js").exists() else 0
        asset_v = f"{config.APP_VERSION}-{max(m_css, m_js)}"
    except Exception:
        asset_v = str(config.APP_VERSION)
    return render_template(
        "index.html",
        account_name=config.ACCOUNT_NAME,
        account_region=config.ACCOUNT_REGION,
        initial_theme=str(prefs.get("theme") or "classic"),
        asset_v=asset_v,
    )


@app.route("/api/tooltips-meta")
def api_tooltips_meta():
    from item_data import get_tooltips_meta
    return jsonify(get_tooltips_meta())


_last_auto_enrich_ts: dict[str, float] = {}
_auto_enrich_in_flight: set[str] = set()
_auto_enrich_lock = threading.Lock()


def _maybe_auto_enrich_pending_ranked(queue_name: str) -> None:
    """Si hay rankeds en snapshot live_client (>2 min), sincroniza en segundo plano con cooldown de 5 min."""
    if queue_name not in ("Solo/Dúo", "Flexible"):
        return
    if not (config.RIOT_API_KEY or config.WORKER_URL) or not config.ACCOUNT_NAME:
        return
    now = time.time()
    with _auto_enrich_lock:
        if queue_name in _auto_enrich_in_flight:
            return
        if (now - _last_auto_enrich_ts.get(queue_name, 0.0)) < 300.0:
            return
    if not has_pending_live_ranked(queue_name, min_age_seconds=120):
        return
    with _auto_enrich_lock:
        _last_auto_enrich_ts[queue_name] = time.time()
        _auto_enrich_in_flight.add(queue_name)

    def _run():
        try:
            qt = "flex" if queue_name == "Flexible" else "solo"
            res = fetch_riot_api_profile_analysis(
                config.ACCOUNT_NAME,
                config.ACCOUNT_REGION,
                config.RIOT_API_KEY,
                queue_type=qt,
                force_refresh=True,
            )
            if res and res.get("ok"):
                from visual_icons import get_champion_icon as _gci_bg
                for cr in res.get("champions", []) or []:
                    cr["icon"] = _gci_bg(cr.get("champ"))
                diag = generate_profile_diagnosis(res)
                if qt == "flex":
                    import json as _json
                    fl_full = {**res, "diagnosis": diag, "analyzed_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
                    fl_path = config.get_profile_analysis_path("flex")
                    fl_path.parent.mkdir(parents=True, exist_ok=True)
                    fl_path.write_text(_json.dumps(fl_full, ensure_ascii=False, indent=2), encoding="utf-8")
                else:
                    merge_lcu_analysis_into_memory(res, diag)
        except Exception:
            pass
        finally:
            with _auto_enrich_lock:
                _auto_enrich_in_flight.discard(queue_name)

    threading.Thread(target=_run, daemon=True).start()


@app.route("/api/mark-boots-mission", methods=["POST"])
def api_mark_boots_mission():
    """Respaldo manual para marcar Botas como completadas en slot 8 de Misión Bot 2026 (Riot #1211)."""
    global _manual_boots_mission_slot
    _manual_boots_mission_slot = True
    return jsonify({"ok": True, "boots_in_mission_slot": True})


@app.route("/api/clear-last-match", methods=["POST"])
def api_clear_last_match():
    """Limpia el snapshot congelado de la última partida (memoria + disco de la cuenta activa)."""
    with state_lock:
        app_state["last_champ_select"] = None
        app_state["last_champ_select_advice"] = None
        app_state["last_draft_counterpick"] = None
        app_state["last_ban_recommendation"] = None
        app_state["last_in_game"] = None
    _persist_last_match_snapshot_to_disk()
    return jsonify({"ok": True})


@app.route("/api/heartbeat", methods=["GET"])
def api_heartbeat():
    """Ping ligero para comprobar si ya hay una pestaña de EloForge abierta y activa."""
    idle = (time.time() - _last_ui_poll_ts) if _last_ui_poll_ts > 0 else 9999.0
    return jsonify({"ok": True, "ui_idle_sec": round(idle, 1), "ui_active": idle < 65.0})


def _get_queue_role_and_rank(queue_name: str) -> tuple[str, str]:
    q_norm = "Flexible" if "flex" in str(queue_name or "").lower() else "Solo/Dúo"
    q_key = "flex" if q_norm == "Flexible" else "solo"
    prof = {}
    p_path = config.get_profile_analysis_path(q_key)
    if p_path.exists():
        try:
            prof = json.loads(p_path.read_text(encoding="utf-8")) or {}
        except Exception:
            prof = {}
    # Nunca cruzar profile_analysis.json de Solo/Dúo hacia Flexible; si falta caché de esa cola,
    # derivar el rol principal estrictamente desde historial.csv de esa misma cola.
    pm = (prof.get("profile_metrics") or {}) if isinstance(prof, dict) else {}
    role = str(pm.get("role") or prof.get("main_role") or "").strip()
    if not role:
        q_rows = read_history(queue_filter=q_norm)
        role_cnt: dict[str, int] = {}
        for g in q_rows:
            rl = str(g.get("Rol") or "").strip()
            if rl:
                role_cnt[rl] = role_cnt.get(rl, 0) + 1
        role = max(role_cnt.items(), key=lambda x: x[1])[0] if role_cnt else "ADC"
    rk = str(prof.get("rank_label") or prof.get("tier") or "")
    return role, rk


@app.route("/api/delete-match", methods=["POST"])
def api_delete_match():
    """Elimina manualmente una partida del historial local de la cuenta activa y la ignora en auto-sync."""
    body = request.get_json(silent=True) or {}
    res = delete_history_match(
        match_key=str(body.get("match_key") or ""),
        fecha=str(body.get("fecha") or ""),
        champ=str(body.get("champ") or ""),
    )
    if res.get("ok"):
        for qn in ("Solo/Dúo", "Flexible"):
            try:
                rl, rk = _get_queue_role_and_rank(qn)
                sync_training_mission(qn, rl, rk)
            except Exception:
                pass
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/draft-premade", methods=["POST"])
def api_draft_premade():
    """Activa o desactiva el modo Premade 5 (en voz) para Flexible (440) en Champ Select."""
    body = request.get_json(silent=True) or {}
    val = bool(body.get("premade_5", False))
    with state_lock:
        app_state["premade_5"] = val
        cs = app_state.get("champ_select")
        if cs and app_state.get("phase") == "CHAMP_SELECT":
            is_aram_cs = str(cs.get("game_mode", "CLASSIC")).upper() in ("ARAM", "KIWI")
            if not is_aram_cs:
                app_state["draft_counterpick"] = get_draft_counterpick(
                    cs.get("my_role", ""),
                    cs.get("enemies", []),
                    cs.get("allies", []),
                    my_champ=cs.get("my_champ", ""),
                    banned_champs=cs.get("banned_champs", []),
                    direct_opponent=cs.get("direct_opponent"),
                    allow_gemini=False,
                    queue_id=cs.get("queue_id"),
                    premade_5=val,
                )
    return jsonify({"ok": True, "premade_5": val})


@app.route("/api/mission/renew", methods=["POST"])
def api_mission_renew():
    """Inicia una nueva Misión Prioritaria (5p) para la cuenta y cola indicadas conservando el historial."""
    body = request.get_json(silent=True) or {}
    q_raw = str(body.get("queue") or "Solo/Dúo").strip()
    q_name = "Flexible" if "flex" in q_raw.lower() else "Solo/Dúo"
    rl, rk = _get_queue_role_and_rank(q_name)
    target_role = str(body.get("target_role") or "").strip() or rl
    mission = renew_training_mission(q_name, target_role, rk)
    return jsonify({"ok": True, "mission": mission})


@app.route("/api/state")
def api_state():
    global _last_ui_poll_ts
    _last_ui_poll_ts = time.time()
    _ensure_last_match_snapshot_loaded()
    with state_lock:
        snapshot = dict(app_state)

    if snapshot["demo_mode"]:
        demo_payload = _build_demo_state(
            snapshot["demo_mode"], snapshot.get("demo_role", "bottom")
        )
        snapshot.update(demo_payload)
    else:
        cs_adv = snapshot.get("last_champ_select_advice") or snapshot.get("champ_select_advice")
        cs_raw = snapshot.get("last_champ_select") or snapshot.get("champ_select") or {}
        snapshot["pregame_plan"] = list((cs_adv or {}).get("plan_lvl_1_3") or [])[:2]
        snapshot["pregame_opponent"] = str(
            (cs_adv or {}).get("direct_opponent")
            or cs_raw.get("direct_opponent")
            or ""
        ).strip()

    snapshot["voice"] = {
        "muted": voice_coach.muted,
        "recent_alerts": voice_coach.get_recent_alerts(),
        "events": voice_coach.get_events(),
    }
    patch_ver = get_ddragon_version()
    snapshot["patch"] = {
        "version": patch_ver,
        "short": format_patch_short(patch_ver),
        "label": f"Parche {format_patch_short(patch_ver)} · LAS",
    }
    selected_queue = (request.args.get("queue") or "Solo/Dúo").strip()
    if not snapshot["demo_mode"] and selected_queue in ("Solo/Dúo", "Flexible"):
        _maybe_auto_enrich_pending_ranked(selected_queue)
    snapshot["block"] = get_block_summary(queue_filter=selected_queue)
    prefs = load_preferences()
    snapshot["preferences"] = prefs
    loss_streak = get_recent_loss_streak(queue_filter="Solo/Dúo") if prefs.get("anti_tilt", True) else 0
    snapshot["anti_tilt_banner"] = (
        f"🛡️ Detector Anti-Tilt: llevas {loss_streak} derrotas seguidas. Tómate 10 minutos de pausa o juega un ARAM antes de volver a Ranked."
        if loss_streak >= 3
        else None
    )
    dash_queue = (request.args.get("dash_queue") or "solo").strip().lower()
    if dash_queue == "flex":
        flex_path = config.get_profile_analysis_path("flex")
        saved_prof = None
        if flex_path.exists():
            try:
                import json as _json
                saved_prof = _json.loads(flex_path.read_text(encoding="utf-8"))
            except Exception:
                saved_prof = None
        if not saved_prof:
            saved_prof = get_saved_profile_analysis()
            dash_queue = "solo"
    else:
        saved_prof = get_saved_profile_analysis()
        dash_queue = "solo"
    if saved_prof and isinstance(saved_prof, dict):
        from riot_api import build_calibrated_gpi, get_primary_role_metrics, refresh_cached_micro_macro
        from advisor import compute_player_style
        refresh_cached_micro_macro(saved_prof)
        from visual_icons import get_champion_icon, get_champion_splash
        champs_out = []
        for c_row in (saved_prof.get("champions") or [])[:6]:
            cc = dict(c_row)
            if not cc.get("icon"):
                cc["icon"] = get_champion_icon(cc.get("champ"))
            champs_out.append(cc)
        top_champ = champs_out[0]["champ"] if champs_out else None

        # Fuente única de verdad filtrada al primary_role (si >= 3p; cero fuga de autofills)
        pm = get_primary_role_metrics(saved_prof)
        kda_val = float(pm.get("kda", 0) or 0)
        vis_v = float(pm.get("avg_vision_score", 0) or 0)
        dmg_sh = float(pm.get("avg_dmg_share", 0) or 0)
        gold_sh = float(pm.get("avg_gold_share", 0) or 0)
        kp_v = float(pm.get("avg_kp", 0) or 0)

        gpi, gpi_meta = build_calibrated_gpi(saved_prof, dash_queue=dash_queue)
        fresh_player_style = compute_player_style(saved_prof)

        snapshot["profile_dashboard"] = {
            "dash_queue": dash_queue,
            "riot_id": saved_prof.get("riot_id", config.ACCOUNT_NAME),
            "profile_icon": saved_prof.get("profile_icon"),
            "summoner_level": saved_prof.get("summoner_level"),
            "rank_label": (
                saved_prof.get("flex_rank_label") or saved_prof.get("rank_label", "Sin clasificar")
                if dash_queue == "flex"
                else saved_prof.get("rank_label", "Sin clasificar")
            ),
            "ranked_record": (
                saved_prof.get("flex_record") or saved_prof.get("ranked_record", "")
                if dash_queue == "flex"
                else saved_prof.get("ranked_record", "")
            ),
            "solo_rank_label": saved_prof.get("rank_label", "Sin clasificar"),
            "solo_record": saved_prof.get("ranked_record", ""),
            "flex_rank_label": saved_prof.get("flex_rank_label"),
            "flex_record": saved_prof.get("flex_record"),
            "lp_progress": saved_prof.get("lp_progress") or [],
            "roles_breakdown": saved_prof.get("roles_breakdown") or [],
            "played_with": saved_prof.get("played_with") or [],
            "micro_macro": saved_prof.get("micro_macro"),
            "main_champ": top_champ,
            "main_champ_splash": get_champion_splash(top_champ) if top_champ else None,
            "queue_analyzed": saved_prof.get("queue_analyzed", "Clasificatoria Solo/Dúo"),
            "games_analyzed": saved_prof.get("games_analyzed", 0),
            "role_filtered": bool(pm.get("filtered", False)),
            "role_games": int(pm.get("games", saved_prof.get("games_analyzed", 0)) or 0),
            "role_filter_label": pm.get("basis_label", ""),
            "recent_wr": pm.get("recent_wr", saved_prof.get("recent_wr", 0)),
            "main_role": pm.get("role", saved_prof.get("main_role", "ADC")),
            "secondary_role": saved_prof.get("secondary_role") or (saved_prof.get("diagnosis") or {}).get("secondary_role"),
            "secondary_role_games": saved_prof.get("secondary_role_games") or (saved_prof.get("diagnosis") or {}).get("secondary_role_games") or 0,
            "avg_kills": pm.get("avg_kills", 0),
            "avg_deaths": pm.get("avg_deaths", 0),
            "avg_assists": pm.get("avg_assists", 0),
            "avg_cs_min": pm.get("avg_cs_min", 0),
            "avg_pinks": pm.get("avg_pinks", 0),
            "avg_vision_score": vis_v,
            "kpis": {
                "dmg_share": dmg_sh,
                "gold_share": gold_sh,
                "dpm": int(pm.get("avg_dpm", 0) or 0),
                "gpm": int(pm.get("avg_gpm", 0) or 0),
                "kp": kp_v,
                "vision": vis_v,
                "kda": kda_val,
            },
            "gpi": gpi,
            "gpi_meta": gpi_meta,
            "analyzed_at": saved_prof.get("analyzed_at", ""),
            "player_style": fresh_player_style,
            "pool_plan": (saved_prof.get("diagnosis") or {}).get("pool_plan"),
            "hot_champs": saved_prof.get("hot_champs") or [],
            "cold_champs": saved_prof.get("cold_champs") or [],
            "goals": (saved_prof.get("diagnosis") or {}).get("goals") or [],
            "champions": champs_out,
            "loss_streak": loss_streak,
            "habit_cycle": build_habit_cycle_summary(
                queue_filter="Flexible" if dash_queue == "flex" else "Solo/Dúo",
                main_role=pm.get("role", saved_prof.get("main_role", "ADC")),
            ),
            "training_mission": sync_training_mission(
                "Flexible" if dash_queue == "flex" else "Solo/Dúo",
                pm.get("role", saved_prof.get("main_role", "ADC")),
                saved_prof.get("rank_label") or saved_prof.get("tier") or "",
            ),
        }
    else:
        snapshot["profile_dashboard"] = None
    # Exponer también la Misión Prioritaria de la cola seleccionada en 📊 Historial y etiquetar cada fila
    sel_q_norm = "Flexible" if "flex" in selected_queue.lower() else ("Solo/Dúo" if "solo" in selected_queue.lower() else selected_queue)
    if sel_q_norm in ("Solo/Dúo", "Flexible"):
        sel_role, sel_rk = _get_queue_role_and_rank(sel_q_norm)
        hist_mission = sync_training_mission(sel_q_norm, sel_role, sel_rk)
    else:
        hist_mission = None
    snapshot["training_mission"] = hist_mission
    # Misión en vivo: comparar rol y cola REALES de la partida contra la Misión Prioritaria (solo lectura)
    if snapshot.get("demo_mode") == "in_game":
        demo_m = {
            "status": "active",
            "queue": "Solo/Dúo",
            "paused": False,
            "matches_queue": True,
            "matches_role": True,
            "live_queue": "Solo/Dúo",
            "live_role": "ADC",
            "mission_queue": "Solo/Dúo",
            "mission_role": "ADC",
            "pause_label": "",
            "pause_detail": "",
            "active": {
                "id": "demo_adc_deaths",
                "queue": "Solo/Dúo",
                "role": "ADC",
                "role_es": "ADC",
                "metric_key": "deaths",
                "title": "≤ 5.5 muertes/p",
                "subtitle": "Mantén tus muertes bajo control en fase de líneas y peleas",
                "target_value": 5.5,
                "baseline_value": 6.4,
                "baseline_games": 15,
                "target_games": 5,
                "progress": 2,
                "current_games": 2,
                "progress_pct": 40,
                "direction": "lower",
                "rank_at_start": "Oro IV",
                "counted_matches": [],
            },
            "role_changed": False,
        }
        snapshot["training_mission"] = demo_m
        snapshot["live_mission"] = demo_m
    elif isinstance(snapshot.get("live_game"), dict):
        snapshot["live_mission"] = resolve_live_mission_context(
            snapshot["live_game"],
            fallback_queue=sel_q_norm if sel_q_norm in ("Solo/Dúo", "Flexible") else "Solo/Dúo",
        )
    else:
        snapshot["live_mission"] = None
    if isinstance(snapshot.get("block"), dict) and isinstance(hist_mission, dict):
        act_m = hist_mission.get("active")
        closed_m = hist_mission.get("last_closed") if hist_mission.get("status") == "completed_cycle" else None
        ref_m = act_m or closed_m
        counted_ids = {
            str(c.get("match_id") or "").strip()
            for c in ((ref_m or {}).get("counted_matches") or [])
            if c.get("match_id")
        }
        started_at = str((act_m or {}).get("started_at") or "")
        act_role = str((act_m or {}).get("role") or "")
        from history import _norm_habit_role as _nhr
        for bucket_k in ("all_games", "last_3"):
            for g in (snapshot["block"].get(bucket_k) or []):
                mid = str(g.get("Match_ID") or "").strip()
                if mid and mid in counted_ids:
                    g["mission_tag"] = "counted"
                elif (
                    act_m
                    and (not mid or "_" not in mid)
                    and float(g.get("Duracion_min") or 0) >= 10.0
                    and _nhr(g.get("Rol")) == _nhr(act_role)
                    and (not started_at or str(g.get("Fecha") or "") >= started_at)
                ):
                    g["mission_tag"] = "pending"
                else:
                    g["mission_tag"] = None
        snapshot["block"]["training_mission"] = hist_mission
    snapshot["gemini_enabled"] = bool(config.GEMINI_API_KEY)
    snapshot["discord_enabled"] = bool(config.DISCORD_WEBHOOK_URL)
    snapshot["github_repo"] = config.GITHUB_REPO
    snapshot["account"] = {
        "name": config.ACCOUNT_NAME,
        "region": config.ACCOUNT_REGION,
    }
    return jsonify(snapshot)


@app.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    if request.method == "GET":
        return jsonify(
            {
                "account_name": config.ACCOUNT_NAME,
                "account_region": config.ACCOUNT_REGION,
                "main_pool": config.MAIN_POOL_RAW,
                "github_repo": config.GITHUB_REPO,
                "gemini_configured": bool(config.GEMINI_API_KEY),
                "riot_api_configured": bool(config.RIOT_API_KEY),
                "discord_configured": bool(config.DISCORD_WEBHOOK_URL),
                "app_version": config.APP_VERSION,
                "is_frozen": config.is_frozen(),
                "preferences": load_preferences(),
            }
        )

    body = request.get_json(silent=True) or {}
    updates = {}
    if "account_name" in body:
        val = str(body["account_name"]).strip()
        if val.lower() == "tunombre#las":
            val = ""
        if val and val != config.ACCOUNT_NAME:
            config.ACCOUNT_NAME = val
            updates["ACCOUNT_NAME"] = val
    if "account_region" in body and str(body["account_region"]).strip():
        val = str(body["account_region"]).strip().upper()
        config.ACCOUNT_REGION = val
        updates["ACCOUNT_REGION"] = val
    if "main_pool" in body:
        val = str(body["main_pool"]).strip()
        config.MAIN_POOL_RAW = val
        config.ALLOWED_POOL = set(config.get_base_pool())
        updates["MAIN_POOL"] = val
    if "gemini_api_key" in body:
        val = str(body["gemini_api_key"]).strip()
        if val:
            config.GEMINI_API_KEY = val
            updates["GEMINI_API_KEY"] = val
    if "riot_api_key" in body:
        val = str(body["riot_api_key"]).strip()
        if val:
            config.RIOT_API_KEY = val
            updates["RIOT_API_KEY"] = val
    if "github_repo" in body:
        val = str(body["github_repo"]).strip()
        config.GITHUB_REPO = val
        updates["GITHUB_REPO"] = val
    if "discord_webhook_url" in body:
        val = str(body["discord_webhook_url"]).strip()
        if val or body.get("clear_webhook"):
            config.DISCORD_WEBHOOK_URL = val
            updates["DISCORD_WEBHOOK_URL"] = val

    if updates:
        update_env_values(updates)
        if "ACCOUNT_NAME" in updates:
            # Limpiar snapshots en memoria al cambiar de cuenta para no mostrar datos de la cuenta anterior
            with state_lock:
                app_state["last_champ_select"] = None
                app_state["last_in_game"] = None
                app_state["last_match_meta"] = None
            rebuild_coach_memory(write_disk=True)
        elif "MAIN_POOL" in updates:
            rebuild_coach_memory(write_disk=True)

    prefs = load_preferences()
    if isinstance(body.get("preferences"), dict):
        prefs = save_preferences(body["preferences"])

    return jsonify(
        {
            "ok": True,
            "account_name": config.ACCOUNT_NAME,
            "account_region": config.ACCOUNT_REGION,
            "main_pool": config.MAIN_POOL_RAW,
            "github_repo": config.GITHUB_REPO,
            "gemini_configured": bool(config.GEMINI_API_KEY),
            "riot_api_configured": bool(config.RIOT_API_KEY),
            "discord_configured": bool(config.DISCORD_WEBHOOK_URL),
            "preferences": prefs,
        }
    )


@app.route("/api/reset-account-data", methods=["POST"])
def api_reset_account_data():
    """
    Limpia únicamente los datos cacheados/historial de la cuenta activa (conservando preferences.json y match_notes.json)
    y re-descarga de cero desde el Worker/Riot API con ?refresh=1.
    """
    import shutil
    acc_dir = config.get_account_data_dir()
    removed = []
    for fname in (
        "historial.csv",
        "match_details.json",
        "coach_memory.json",
        "profile_analysis.json",
        "profile_analysis_flex.json",
    ):
        p = acc_dir / fname
        if p.exists():
            try:
                p.unlink()
                removed.append(fname)
            except Exception:
                pass
    cache_sub = acc_dir / "cache"
    if cache_sub.exists() and cache_sub.is_dir():
        try:
            shutil.rmtree(cache_sub, ignore_errors=True)
            removed.append("cache/")
        except Exception:
            pass

    with state_lock:
        app_state["last_champ_select"] = None
        app_state["last_in_game"] = None
        app_state["last_match_meta"] = None
        app_state["last_updated"] = datetime.now().strftime("%H:%M:%S")

    target_id = config.ACCOUNT_NAME
    if not target_id or target_id.lower() == "tunombre#las":
        return jsonify({
            "ok": True,
            "removed": removed,
            "reanalyzed": False,
            "message": "Datos locales limpiados. Configura tu Riot ID (Nombre#TAG) para descargar tu historial fresco.",
        })

    if not (config.RIOT_API_KEY or config.WORKER_URL):
        return jsonify({
            "ok": True,
            "removed": removed,
            "reanalyzed": False,
            "message": "Datos locales limpiados. Abre LoL o configura tu API para re-analizar.",
        })

    # Re-descargar Solo/Dúo con force_refresh=True (?refresh=1)
    solo_res = fetch_riot_api_profile_analysis(
        target_id, config.ACCOUNT_REGION, config.RIOT_API_KEY, queue_type="solo", force_refresh=True
    )
    reanalyzed_queues = []
    if solo_res.get("ok"):
        from visual_icons import get_champion_icon
        for c_row in solo_res.get("champions", []) or []:
            c_row["icon"] = get_champion_icon(c_row.get("champ"))
        diag = generate_profile_diagnosis(solo_res)
        save_profile_analysis(solo_res, diag)
        reanalyzed_queues.append("Solo/Dúo")

    # Re-descargar Flexible también si existe en la cuenta
    flex_res = fetch_riot_api_profile_analysis(
        target_id, config.ACCOUNT_REGION, config.RIOT_API_KEY, queue_type="flex", force_refresh=True
    )
    if flex_res.get("ok"):
        from visual_icons import get_champion_icon
        for c_row in flex_res.get("champions", []) or []:
            c_row["icon"] = get_champion_icon(c_row.get("champ"))
        f_diag = generate_profile_diagnosis(flex_res)
        f_full = {**flex_res, "diagnosis": f_diag, "analyzed_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
        try:
            import json as _json
            fp = config.get_profile_analysis_path("flex")
            fp.parent.mkdir(parents=True, exist_ok=True)
            fp.write_text(_json.dumps(f_full, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        reanalyzed_queues.append("Flexible")

    if not reanalyzed_queues:
        err = solo_res.get("error") or flex_res.get("error") or "No se pudo descargar el perfil tras limpiar."
        return jsonify({"ok": False, "removed": removed, "error": err}), 400

    return jsonify({
        "ok": True,
        "removed": removed,
        "reanalyzed": True,
        "queues": reanalyzed_queues,
        "message": f"Datos limpiados y re-sincronizados de cero ({', '.join(reanalyzed_queues)}).",
    })


@app.route("/api/analyze-profile", methods=["GET", "POST"])
def api_analyze_profile():
    if request.method == "GET":
        req_q = str(request.args.get("queue", "solo") or "solo").strip().lower()
        saved = None
        if req_q == "flex":
            flex_path = config.get_profile_analysis_path("flex")
            if flex_path.exists():
                try:
                    import json as _json
                    saved = _json.loads(flex_path.read_text(encoding="utf-8"))
                except Exception:
                    saved = None
        if not saved:
            saved = get_saved_profile_analysis()
        if saved and isinstance(saved.get("champions"), list):
            from visual_icons import get_champion_icon
            for c_row in saved["champions"]:
                if not c_row.get("icon"):
                    c_row["icon"] = get_champion_icon(c_row.get("champ"))
        return jsonify({"ok": bool(saved), "analysis": saved})

    body = request.get_json(silent=True) or {}
    req_queue = str(body.get("queue", "solo") or "solo").strip().lower()

    if req_queue == "flex":
        if not (config.RIOT_API_KEY or config.WORKER_URL):
            return jsonify({"ok": False, "error": "Configura tu Clave Riot API en ⚙️ Configuración (o WORKER_URL) para analizar Flexible."}), 400
        flex_path = config.get_profile_analysis_path("flex")
        prev_flex = None
        if flex_path.exists():
            try:
                import json as _json
                prev_flex = _json.loads(flex_path.read_text(encoding="utf-8"))
            except Exception:
                prev_flex = None
        analysis = fetch_riot_api_profile_analysis(config.ACCOUNT_NAME, config.ACCOUNT_REGION, config.RIOT_API_KEY, queue_type="flex")
        if not analysis.get("ok"):
            return jsonify(analysis), 400
        is_deg, deg_reason = is_partial_or_degraded_profile(analysis, prev_flex)
        if is_deg and isinstance(prev_flex, dict) and prev_flex.get("games_analyzed"):
            return jsonify({
                "ok": True,
                "analysis": prev_flex,
                "partial_preserved": True,
                "warning": deg_reason,
            })
        from visual_icons import get_champion_icon
        for c_row in analysis.get("champions", []) or []:
            c_row["icon"] = get_champion_icon(c_row.get("champ"))
        diagnosis = generate_profile_diagnosis(analysis)
        full = {**analysis, "diagnosis": diagnosis, "analyzed_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
        try:
            import json as _json
            flex_path.parent.mkdir(parents=True, exist_ok=True)
            flex_path.write_text(_json.dumps(full, ensure_ascii=False, indent=2), encoding="utf-8")
        except Exception:
            pass
        return jsonify({"ok": True, "analysis": full})

    # Detectar Riot ID desde LCU solo si ACCOUNT_NAME aún es placeholder
    lcu_analysis = None
    target_id = config.ACCOUNT_NAME
    if target_id in ("", "TuNombre#LAS"):
        lcu_analysis = fetch_lcu_profile_analysis()
        if lcu_analysis.get("ok"):
            detected_id = str(lcu_analysis.get("riot_id", "")).strip()
            if detected_id and "#" in detected_id:
                config.ACCOUNT_NAME = detected_id
                target_id = detected_id
                update_env_values({"ACCOUNT_NAME": detected_id})

    # Prioridad 1: API Oficial de Riot Games / Worker (filtra directo queue=420 Solo/Dúo hasta 20 partidas puras)
    analysis = {"ok": False}
    if config.RIOT_API_KEY or config.WORKER_URL:
        riot_analysis = fetch_riot_api_profile_analysis(target_id, config.ACCOUNT_REGION, config.RIOT_API_KEY)
        if riot_analysis.get("ok"):
            analysis = riot_analysis

    # Prioridad 2 (fallback si no hay API/Worker o falló): leer historial local del cliente LoL (LCU)
    if not analysis.get("ok"):
        lcu_res = lcu_analysis if lcu_analysis is not None else fetch_lcu_profile_analysis()
        if lcu_res.get("ok"):
            analysis = lcu_res

    if not analysis.get("ok"):
        return jsonify(
            {
                "ok": False,
                "error": "Abre League of Legends para leer tu perfil local, o configura tu Clave Riot Games API (gratis) en ⚙️ Perfil → Configuración avanzada.",
            }
        ), 400

    # Blindaje contra respuestas parciales de Riot API: no sobrescribir un análisis válido previo
    prev_solo = get_saved_profile_analysis()
    is_deg, deg_reason = is_partial_or_degraded_profile(analysis, prev_solo)
    if is_deg and isinstance(prev_solo, dict) and prev_solo.get("games_analyzed"):
        return jsonify({
            "ok": True,
            "analysis": prev_solo,
            "partial_preserved": True,
            "warning": deg_reason,
        })

    # Enriquecer tabla de campeones del análisis con retratos oficiales Data Dragon
    from visual_icons import get_champion_icon
    for c_row in analysis.get("champions", []) or []:
        c_row["icon"] = get_champion_icon(c_row.get("champ"))

    diagnosis = generate_profile_diagnosis(analysis)
    full = merge_lcu_analysis_into_memory(analysis, diagnosis)

    # Auto-sincronizar Flexible en segundo plano para que 📊 Historial tenga ambas colas pobladas desde el día 1
    if config.RIOT_API_KEY or config.WORKER_URL:
        def _sync_flex_bg(tid: str, reg: str, key: str):
            try:
                fl_path = config.get_profile_analysis_path("flex")
                prev_fl = None
                if fl_path.exists():
                    try:
                        import json as _json
                        prev_fl = _json.loads(fl_path.read_text(encoding="utf-8"))
                    except Exception:
                        prev_fl = None
                fl = fetch_riot_api_profile_analysis(tid, reg, key, queue_type="flex")
                if fl.get("ok"):
                    fl_deg, _ = is_partial_or_degraded_profile(fl, prev_fl)
                    if fl_deg and isinstance(prev_fl, dict) and prev_fl.get("games_analyzed"):
                        return
                    from visual_icons import get_champion_icon as _gci
                    for cr in fl.get("champions", []) or []:
                        cr["icon"] = _gci(cr.get("champ"))
                    fl_diag = generate_profile_diagnosis(fl)
                    fl_full = {**fl, "diagnosis": fl_diag, "analyzed_at": datetime.now().strftime("%Y-%m-%d %H:%M")}
                    import json as _json
                    fl_path.parent.mkdir(parents=True, exist_ok=True)
                    fl_path.write_text(_json.dumps(fl_full, ensure_ascii=False, indent=2), encoding="utf-8")
            except Exception:
                pass
        threading.Thread(
            target=_sync_flex_bg,
            args=(target_id, config.ACCOUNT_REGION, config.RIOT_API_KEY),
            daemon=True,
        ).start()

    return jsonify({"ok": True, "analysis": full})


@app.route("/api/feedback", methods=["POST"])
def api_feedback():
    import base64
    from feedback import MAX_IMAGE_BYTES, validate_feedback_image

    image_bytes = None
    image_mime = None
    content_type = (request.content_type or "").lower()

    if "multipart/form-data" in content_type:
        category = str(request.form.get("category", "bug")).strip()
        comment = str(request.form.get("comment", "")).strip()
        app_ver = str(request.form.get("app_version", "") or config.APP_VERSION).strip()
        up_file = request.files.get("screenshot") or request.files.get("file")
        if up_file and up_file.filename:
            raw = up_file.read(MAX_IMAGE_BYTES + 1)
            if len(raw) > MAX_IMAGE_BYTES:
                return jsonify({"error": "La imagen supera el límite máximo de 3 MB."}), 400
            image_bytes = raw
            image_mime = (up_file.mimetype or "").strip().lower()
    else:
        body = request.get_json(silent=True) or {}
        category = str(body.get("category", "bug")).strip()
        comment = str(body.get("comment", "")).strip()
        app_ver = str(body.get("app_version", "") or config.APP_VERSION).strip()
        b64_img = body.get("image_base64")
        if isinstance(b64_img, str) and b64_img.strip():
            raw_b64 = b64_img.strip()
            if raw_b64.startswith("data:") and "," in raw_b64:
                header_part, raw_b64 = raw_b64.split(",", 1)
                if ";" in header_part:
                    image_mime = header_part[5:].split(";", 1)[0].strip().lower()
            if not image_mime:
                image_mime = str(body.get("image_mime", "")).strip().lower()
            try:
                image_bytes = base64.b64decode(raw_b64, validate=True)
            except Exception:
                return jsonify({"error": "Imagen base64 inválida."}), 400

    if not comment:
        return jsonify({"error": "Escribe un comentario corto antes de enviar."}), 400

    img_ok, img_err, img_ext = validate_feedback_image(image_bytes, image_mime)
    if not img_ok:
        return jsonify({"error": img_err}), 400

    with state_lock:
        snapshot = dict(app_state)
    if snapshot.get("demo_mode"):
        snapshot.update(_build_demo_state(snapshot["demo_mode"], snapshot.get("demo_role", "bottom")))
    patch_ver = get_ddragon_version()
    snapshot["patch"] = {"version": patch_ver, "label": f"Parche {format_patch_short(patch_ver)} · {config.ACCOUNT_REGION}"}

    res = save_and_send_feedback(
        category=category,
        comment=comment,
        account_name=config.ACCOUNT_NAME,
        account_region=config.ACCOUNT_REGION,
        state_snapshot=snapshot,
        webhook_url=config.DISCORD_WEBHOOK_URL,
        app_version=app_ver,
        image_bytes=image_bytes,
        image_mime=image_mime,
    )
    if not res.get("discord_sent") and config.WORKER_URL:
        res["discord_configured"] = True
        try:
            import requests as _req
            headers = {}
            if config.WORKER_CLIENT_TOKEN:
                headers["X-EloForge-Client"] = config.WORKER_CLIENT_TOKEN
            fields = {
                "category": category,
                "comment": comment,
                "account": f"{config.ACCOUNT_NAME} ({config.ACCOUNT_REGION})",
                "patch": snapshot.get("patch", {}).get("label", "--"),
                "phase": snapshot.get("phase", "IDLE"),
                "app_version": f"v{app_ver.lstrip('v')}",
            }
            if image_bytes and img_ext:
                wr = _req.post(
                    f"{config.WORKER_URL}/v1/feedback",
                    data=fields,
                    files={"screenshot": (f"feedback.{img_ext}", image_bytes, image_mime)},
                    headers=headers,
                    timeout=15.0,
                )
            else:
                headers["Content-Type"] = "application/json"
                wr = _req.post(
                    f"{config.WORKER_URL}/v1/feedback",
                    json=fields,
                    headers=headers,
                    timeout=10.0,
                )
            if wr.status_code == 200 and wr.json().get("discord_sent"):
                res["discord_sent"] = True
                res["discord_error"] = None
            else:
                try:
                    res["discord_error"] = wr.json().get("error") or f"Servidor HTTP {wr.status_code}"
                except Exception:
                    res["discord_error"] = f"Servidor HTTP {wr.status_code}"
        except Exception as exc:
            res["discord_error"] = str(exc)
    return jsonify({"ok": True, **res})


@app.route("/api/client-error", methods=["POST"])
def api_client_error():
    """Recibe errores técnicos del frontend JS y los reenvía sanitizados si Diagnósticos anónimos está activo."""
    body = request.get_json(silent=True) or {}
    err_type = str(body.get("error_type") or "JSError")[:56]
    msg = str(body.get("message") or "")[:240]
    sent = telemetry.report_error_async("frontend_js", err_type, msg)
    return jsonify({"ok": True, "sent": sent})


@app.errorhandler(500)
def handle_500_error(exc):
    orig = getattr(exc, "original_exception", exc)
    telemetry.report_error_async("flask", type(orig).__name__, str(orig))
    return jsonify({"ok": False, "error": "Error interno del servidor."}), 500


@app.route("/api/mute", methods=["POST"])
def api_mute():
    muted = voice_coach.toggle_mute()
    return jsonify({"muted": muted})


@app.route("/api/match-note", methods=["POST"])
def api_match_note():
    """Guarda nota personal y tags rápidos en la bitácora post-partida (%APPDATA%\\EloForge\\match_notes.json)."""
    body = request.get_json(silent=True) or {}
    res = save_match_note(
        match_key=str(body.get("match_key", "")),
        tags=body.get("tags") if isinstance(body.get("tags"), list) else [],
        text=str(body.get("text", "")),
    )
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/apply-runes", methods=["POST"])
def api_apply_runes():
    """Aplica la página de runas recomendada (o variante Alternativa elegida) en 1 clic directo al cliente de LoL."""
    body = request.get_json(silent=True) or {}
    variant_id = str(body.get("variant") or "standard").strip().lower()
    with state_lock:
        snapshot = dict(app_state)
    if snapshot.get("demo_mode") == "champ_select":
        snapshot.update(_build_demo_state("champ_select", snapshot.get("demo_role", "bottom")))

    adv = snapshot.get("champ_select_advice")
    if not adv or not adv.get("runes"):
        return jsonify({"ok": False, "error": "Primero pre-selecciona un campeón en Selección de Campeones."}), 400

    chosen_runes = adv["runes"]
    suffix = ""
    if variant_id == "alt":
        alt_v = next((v for v in (adv.get("rune_variants") or []) if v.get("id") == "alt"), None)
        if alt_v and alt_v.get("runes"):
            chosen_runes = alt_v["runes"]
            suffix = " (Alt)"

    resolved = resolve_rune_page_ids(chosen_runes)
    if not resolved:
        return jsonify({"ok": False, "error": "No se pudieron resolver los IDs de runas."}), 400

    champ = adv.get("champ") or "LoL"
    res = apply_rune_page_to_lcu(
        page_name=f"EloForge: {champ}{suffix}",
        primary_style_id=resolved["primaryStyleId"],
        sub_style_id=resolved["subStyleId"],
        selected_perk_ids=resolved["selectedPerkIds"],
    )
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/apply-spells", methods=["POST"])
def api_apply_spells():
    """Aplica los hechizos recomendados en 1 clic al cliente de LoL respetando Destello en D o F."""
    with state_lock:
        snapshot = dict(app_state)
    if snapshot.get("demo_mode") == "champ_select":
        return jsonify({"ok": False, "error": "Estás en modo Demo: entra a una Selección de Campeones real en LoL para aplicar hechizos."}), 400

    adv = snapshot.get("champ_select_advice")
    hechizo = ((adv or {}).get("summoner") or {}).get("hechizo")
    if not hechizo:
        return jsonify({"ok": False, "error": "Primero pre-selecciona un campeón en Selección de Campeones."}), 400

    prefs = load_preferences()
    res = apply_summoner_spells_to_lcu(hechizo, flash_key=str(prefs.get("flash_key", "F")))
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/apply-item-set", methods=["POST"])
def api_apply_item_set():
    """Exporta la build actual (o variante Alternativa elegida en Fase 1) como único Item Set '[EloForge] Build actual'."""
    body = request.get_json(silent=True) or {}
    variant_id = str(body.get("variant") or "standard").strip().lower()
    with state_lock:
        snapshot = dict(app_state)
    demo_mode = snapshot.get("demo_mode")
    if demo_mode == "in_game":
        snapshot.update(_build_demo_state("in_game"))
    elif demo_mode == "champ_select":
        snapshot.update(_build_demo_state("champ_select", snapshot.get("demo_role", "bottom")))

    live = snapshot.get("live_game") or {}
    build = snapshot.get("live_build") or {}

    cs_adv = snapshot.get("champ_select_advice") or {}
    if variant_id == "alt" and cs_adv.get("rune_variants"):
        alt_v = next((v for v in cs_adv["rune_variants"] if v.get("id") == "alt"), None)
        alt_raw_items = (alt_v or {}).get("alt_items") or []
        if alt_raw_items:
            from item_data import resolve_item
            resolved_alt = [resolve_item(x, map_id="11") for x in alt_raw_items]
            boots_id = resolved_alt[0].get("id") if resolved_alt else None
            core_ids = [x.get("id") for x in resolved_alt[1:3] if x.get("id")]
            sit_ids = [x.get("id") for x in resolved_alt[3:] if x.get("id")]
            champ = cs_adv.get("champ") or "Campeón"
            res = apply_item_set_to_lcu(f"{champ} (Alt)", boots_id, core_ids, sit_ids)
            return jsonify(res), (200 if res.get("ok") else 400)

    # Soporte para exportar desde Fase 1 (Champ Select) antes de entrar a la pantalla de carga
    if not build or not build.get("core_items"):
        cs_adv = snapshot.get("champ_select_advice") or {}
        cs_raw = snapshot.get("champ_select") or {}
        cs_champ = cs_adv.get("champ") or cs_raw.get("my_champ")
        if cs_champ and cs_champ != "Sin elegir":
            cs_role = cs_adv.get("role") or cs_raw.get("my_role") or "ADC"
            cs_enemies = [
                {"name": "", "champion": e, "kills": 0, "deaths": 0, "assists": 0, "cs": 0, "items": [], "item_ids": []}
                for e in (cs_raw.get("enemies") or [])
                if e and e != "Sin elegir"
            ]
            cs_gm = "ARAM" if cs.get("is_aram") else "CLASSIC"
            build = get_live_build_advice(cs_champ, cs_role, cs_enemies, 0.0, my_items=[], my_item_ids=[], game_mode=cs_gm)
            live = {"me": {"champion": cs_champ, "role": cs_role}}

    if not build or not build.get("core_items"):
        return jsonify({"ok": False, "error": "Pre-selecciona un campeón en Fase 1 o inicia una partida para generar tu build."}), 400

    champ = (live.get("me") or {}).get("champion") or "Campeón"
    boots_id = (build.get("boots_item") or {}).get("id")
    core_ids = [x.get("id") for x in (build.get("core_items") or []) if isinstance(x, dict) and x.get("id")]
    sit_ids = [x.get("id") for x in (build.get("situational_items") or []) if isinstance(x, dict) and x.get("id")]
    if isinstance(build.get("quest_item_6"), dict) and build["quest_item_6"].get("id"):
        sit_ids.append(build["quest_item_6"]["id"])

    res = apply_item_set_to_lcu(champ, boots_id, core_ids, sit_ids)
    return jsonify(res), (200 if res.get("ok") else 400)


def _apply_all_to_lcu(
    adv: dict | None,
    cs_raw: dict | None,
    variant_id: str = "standard",
    include_runes: bool = True,
    include_spells: bool = True,
    include_itemset: bool = True,
    is_demo: bool = False,
) -> dict:
    """
    Aplica en 1 paso (100% Riot-safe) Runas, Hechizos (respetando tecla de Destello D/F)
    e Item Set ('[EloForge] Build actual' preservando sets previos).
    """
    if not adv:
        return {"ok": False, "applied": [], "errors": ["Primero pre-selecciona un campeón en Selección de Campeones."]}

    applied: list[str] = []
    errors: list[str] = []
    prefs = load_preferences()

    # 1) Runas
    if include_runes and adv.get("runes"):
        chosen_runes = adv["runes"]
        suffix = ""
        if variant_id == "alt":
            alt_v = next((v for v in (adv.get("rune_variants") or []) if v.get("id") == "alt"), None)
            if alt_v and alt_v.get("runes"):
                chosen_runes = alt_v["runes"]
                suffix = " (Alt)"
        resolved = resolve_rune_page_ids(chosen_runes)
        if resolved:
            champ = adv.get("champ") or "LoL"
            r_res = apply_rune_page_to_lcu(
                page_name=f"EloForge: {champ}{suffix}",
                primary_style_id=resolved["primaryStyleId"],
                sub_style_id=resolved["subStyleId"],
                selected_perk_ids=resolved["selectedPerkIds"],
            )
            if r_res.get("ok"):
                applied.append("Runas")
            else:
                errors.append(f"Runas: {r_res.get('error', 'error')}")
        else:
            errors.append("Runas: no se pudieron resolver los IDs.")

    # 2) Hechizos (solo en sala real de LoL, no en Demo)
    if include_spells:
        hechizo = ((adv or {}).get("summoner") or {}).get("hechizo")
        if is_demo:
            errors.append("Hechizos: entra a una sala real de LoL para aplicarlos.")
        elif hechizo:
            s_res = apply_summoner_spells_to_lcu(hechizo, flash_key=str(prefs.get("flash_key", "F")))
            if s_res.get("ok"):
                applied.append("Hechizos")
            else:
                errors.append(f"Hechizos: {s_res.get('error', 'error')}")

    # 3) Item Set
    if include_itemset:
        cs_champ = adv.get("champ") or (cs_raw or {}).get("my_champ")
        if cs_champ and cs_champ != "Sin elegir":
            boots_id, core_ids, sit_ids, label_champ = None, [], [], cs_champ
            if variant_id == "alt" and adv.get("rune_variants"):
                alt_v = next((v for v in adv["rune_variants"] if v.get("id") == "alt"), None)
                alt_raw = (alt_v or {}).get("alt_items") or []
                if alt_raw:
                    from item_data import resolve_item
                    res_alt = [resolve_item(x, map_id="11") for x in alt_raw]
                    boots_id = res_alt[0].get("id") if res_alt else None
                    core_ids = [x.get("id") for x in res_alt[1:3] if x.get("id")]
                    sit_ids = [x.get("id") for x in res_alt[3:] if x.get("id")]
                    label_champ = f"{cs_champ} (Alt)"
            if not core_ids:
                cs_role = adv.get("role") or (cs_raw or {}).get("my_role") or "ADC"
                cs_enemies = [
                    {"name": "", "champion": e, "kills": 0, "deaths": 0, "assists": 0, "cs": 0, "items": [], "item_ids": []}
                    for e in ((cs_raw or {}).get("enemies") or [])
                    if e and e != "Sin elegir"
                ]
                cs_gm = "ARAM" if (cs_raw or {}).get("is_aram") else "CLASSIC"
                b_adv = get_live_build_advice(cs_champ, cs_role, cs_enemies, 0.0, my_items=[], my_item_ids=[], game_mode=cs_gm)
                boots_id = (b_adv.get("boots_item") or {}).get("id")
                core_ids = [x.get("id") for x in (b_adv.get("core_items") or []) if isinstance(x, dict) and x.get("id")]
                sit_ids = [x.get("id") for x in (b_adv.get("situational_items") or []) if isinstance(x, dict) and x.get("id")]
                if isinstance(b_adv.get("quest_item_6"), dict) and b_adv["quest_item_6"].get("id"):
                    sit_ids.append(b_adv["quest_item_6"]["id"])
            if core_ids:
                i_res = apply_item_set_to_lcu(label_champ, boots_id, core_ids, sit_ids)
                if i_res.get("ok"):
                    applied.append("Item Set")
                else:
                    errors.append(f"Item Set: {i_res.get('error', 'error')}")

    ok = len(applied) > 0
    msg = (
        f"✅ Aplicado: {' · '.join(applied)}"
        if applied
        else (errors[0] if errors else "No se pudo aplicar en el cliente de LoL.")
    )
    return {"ok": ok, "applied": applied, "errors": errors, "message": msg}


@app.route("/api/apply-all", methods=["POST"])
def api_apply_all():
    """Aplica en 1 clic Runas + Hechizos + Item Set respetando las preferencias de checkboxes y tecla de Destello."""
    body = request.get_json(silent=True) or {}
    variant_id = str(body.get("variant") or "standard").strip().lower()
    with state_lock:
        snapshot = dict(app_state)
    is_demo = snapshot.get("demo_mode") == "champ_select"
    if is_demo:
        snapshot.update(_build_demo_state("champ_select", snapshot.get("demo_role", "bottom")))
    prefs = load_preferences()
    res = _apply_all_to_lcu(
        adv=snapshot.get("champ_select_advice"),
        cs_raw=snapshot.get("champ_select"),
        variant_id=variant_id,
        include_runes=bool(body.get("runes", prefs.get("auto_apply_runes", True))),
        include_spells=bool(body.get("spells", prefs.get("auto_apply_spells", True))),
        include_itemset=bool(body.get("itemset", prefs.get("auto_apply_itemset", True))),
        is_demo=is_demo,
    )
    return jsonify(res), (200 if res.get("ok") else 400)


@app.route("/api/preview-champ")
def api_preview_champ():
    """Previsualiza Runas, Habilidades, Hechizos y Matchups de una recomendación del Draft en Fase 1."""
    champ = str(request.args.get("champ") or "").strip()
    if not champ:
        return jsonify({"ok": False, "error": "Falta parámetro champ."}), 400
    with state_lock:
        snapshot = dict(app_state)
    if snapshot.get("demo_mode") == "champ_select":
        snapshot.update(_build_demo_state("champ_select", snapshot.get("demo_role", "bottom")))
    cs = snapshot.get("champ_select") or {}
    role = str(request.args.get("role") or cs.get("my_role") or "bottom").strip()
    enemies = cs.get("enemies") or []
    opp = cs.get("direct_opponent")
    adv = get_champ_select_advice(
        my_champ=champ,
        my_role=role,
        enemies=enemies,
        direct_opponent=opp,
        allow_gemini=False,
    )
    return jsonify({"ok": True, "champ": champ, "advice": adv})


@app.route("/api/meta-status")
def api_meta_status():
    """Devuelve el estado y origen actual de meta_patch.json (remoto vs caché vs fallback local)."""
    from meta_loader import get_meta_status, load_meta_patch
    force = request.args.get("refresh") == "1"
    data = load_meta_patch(force_refresh=force)
    st = get_meta_status()
    return jsonify({
        **st,
        "profiles_count": len(data.get("expert_profiles") or {}),
        "counters_count": len(data.get("champion_counters") or {}),
    })


def _detect_lan_ip() -> str:
    """Detecta la IP LAN real usando socket UDP saliente (8.8.8.8:80), evitando adaptadores virtuales WSL/VPN/Docker."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        if ip and not ip.startswith("127."):
            return ip
    except Exception:
        pass
    finally:
        try:
            s.close()
        except Exception:
            pass
    return "127.0.0.1"


@app.route("/api/mobile-qr")
def api_mobile_qr():
    """Genera un código QR 100% local (sin APIs externas) con la URL LAN real para segunda pantalla móvil."""
    import base64
    from io import BytesIO
    import qrcode

    ip = _detect_lan_ip()
    url = f"http://{ip}:{FLASK_PORT}"
    qr = qrcode.QRCode(version=1, box_size=7, border=2)
    qr.add_data(url)
    qr.make(fit=True)
    img = qr.make_image(fill_color="#11131a", back_color="#ffffff")
    buf = BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return jsonify({"ok": True, "ip": ip, "url": url, "qr_data_uri": f"data:image/png;base64,{b64}"})


@app.route("/api/update-check", methods=["GET"])
def api_update_check():
    force = request.args.get("force") == "1"
    res = check_release_update(force=force)
    return jsonify(res)


@app.route("/api/apply-update", methods=["POST"])
def api_apply_update():
    body = request.get_json(silent=True) or {}
    dl_url = str(body.get("download_url") or "").strip() or None
    res = apply_release_update(download_url=dl_url)
    if not res.get("ok"):
        return jsonify(res), 400

    def _delayed_exit():
        time.sleep(1.2)
        os._exit(0)

    threading.Thread(target=_delayed_exit, daemon=True).start()
    return jsonify(res)


@app.route("/api/shutdown", methods=["POST"])
def api_shutdown():
    def _stop():
        time.sleep(0.4)
        os._exit(0)

    threading.Thread(target=_stop, daemon=True).start()
    return jsonify({"ok": True, "message": "LoL Coach apagado correctamente."})


@app.route("/api/tts")
def api_tts():
    text = (request.args.get("text") or "").strip()[:360]
    voice = (request.args.get("voice") or DEFAULT_TTS_VOICE).strip()
    if voice not in ALLOWED_TTS_VOICES:
        voice = DEFAULT_TTS_VOICE
    if not text:
        return jsonify({"error": "Texto vacío"}), 400

    cache_key = (voice, text)
    with _tts_cache_lock:
        cached = _tts_cache.get(cache_key)
        if cached:
            _tts_cache.move_to_end(cache_key)
            return Response(cached, mimetype="audio/mpeg")

    try:
        audio_bytes = asyncio.run(_synthesize_edge_tts_mp3(text, voice))
        if not audio_bytes:
            return jsonify({"error": "Audio vacío"}), 503
        with _tts_cache_lock:
            _tts_cache[cache_key] = audio_bytes
            if len(_tts_cache) > 40:
                _tts_cache.popitem(last=False)
        return Response(audio_bytes, mimetype="audio/mpeg")
    except Exception as exc:
        return jsonify({"error": f"TTS no disponible: {exc}"}), 503


@app.route("/api/demo/<mode>", methods=["POST"])
def api_demo(mode: str):
    if mode not in ("champ_select", "in_game", "off"):
        return jsonify({"error": "Modo inválido"}), 400
    demo_role = (request.args.get("role") or "bottom").strip().lower()
    voice_coach.clear_session_alerts()
    with state_lock:
        app_state["demo_mode"] = None if mode == "off" else mode
        app_state["demo_role"] = demo_role
        app_state["last_updated"] = datetime.now().strftime("%H:%M:%S")

    if mode == "champ_select":
        demo = _build_demo_state("champ_select", demo_role)
        ban_rec = demo["ban_recommendation"]
        voice_coach.trigger_once(f"demo_ban:{time.time()}", ban_rec["voice_text"])
    elif mode == "in_game":
        demo = _build_demo_state("in_game")
        build = demo["live_build"]
        voice_coach.trigger_once(
            f"demo_live:{time.time()}",
            f"Partida iniciada con Ashe. Prioriza {build['core'][0]} y {build['situational'][0].split('(')[0].strip()}.",
        )

    return jsonify({"demo_mode": app_state["demo_mode"]})


def start_background_poller():
    t = threading.Thread(target=_background_poller, daemon=True)
    t.start()


if __name__ == "__main__":
    start_background_poller()
    print(f"LoL Coach activo en http://{FLASK_HOST}:{FLASK_PORT} ({ACCOUNT_NAME} - {ACCOUNT_REGION})")
    app.run(host=FLASK_HOST, port=FLASK_PORT, debug=False, use_reloader=False)
