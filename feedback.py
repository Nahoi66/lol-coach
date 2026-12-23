import json
from datetime import datetime
import requests
from config import DISCORD_WEBHOOK_URL, FEEDBACK_DIR


def save_and_send_feedback(
    category: str,
    comment: str,
    account_name: str,
    account_region: str,
    state_snapshot: dict,
    webhook_url: str | None = None,
) -> dict:
    """
    Guarda el comentario + snapshot exacto de la partida/draft en feedback/
    y, si hay DISCORD_WEBHOOK_URL configurado, envía un Embed limpio a Discord.
    """
    FEEDBACK_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    ts_human = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cat = (category or "bug").strip().lower()
    cat_labels = {
        "bug": ("🐛 Error técnico", 0xE84057),
        "recomendacion": ("⚔️ Mala recomendación", 0xF59E0B),
        "idea": ("💡 Idea o mejora", 0x5383E8),
        "general": ("⭐ Comentario general", 0x2ECC71),
        "ok": ("⭐ Comentario general", 0x2ECC71),
    }
    label, color = cat_labels.get(cat, ("💬 Comentario", 0xEAB308))

    phase = state_snapshot.get("phase", "IDLE")
    patch = (state_snapshot.get("patch") or {}).get("label", "Parche --")

    # Resumir contexto útil del estado actual
    context_lines = [f"**Fase:** {phase} · {patch}"]
    if phase == "CHAMP_SELECT" and state_snapshot.get("champ_select"):
        cs = state_snapshot["champ_select"]
        context_lines.append(
            f"**Rol:** {cs.get('my_role_label', '--')} | **Champ:** {cs.get('my_champ', '--')} | **Rival:** {cs.get('direct_opponent', '--')}"
        )
        if state_snapshot.get("ban_recommendation"):
            context_lines.append(f"**Ban rec:** {state_snapshot['ban_recommendation'].get('primary', '--')}")
    elif phase == "IN_GAME" and state_snapshot.get("live_game"):
        me = state_snapshot["live_game"].get("me", {})
        b = state_snapshot.get("live_build") or {}
        context_lines.append(
            f"**Champ:** {me.get('champion')} ({me.get('role')}) | **KDA:** {me.get('kills')}/{me.get('deaths')}/{me.get('assists')} | **CS/m:** {me.get('cs_per_min')}"
        )
        items_list = [b.get("boots", "")] + list(b.get("core", [])) + list(b.get("situational", []))
        context_lines.append(f"**Build ({b.get('build_style', '')}):** " + " → ".join(x for x in items_list if x))

    payload_record = {
        "timestamp": ts_human,
        "account": f"{account_name} ({account_region})",
        "category": label,
        "comment": comment,
        "phase": phase,
        "patch": patch,
        "context": context_lines,
        "snapshot": {
            "champ_select": state_snapshot.get("champ_select"),
            "ban_recommendation": state_snapshot.get("ban_recommendation"),
            "draft_counterpick": state_snapshot.get("draft_counterpick"),
            "live_game": state_snapshot.get("live_game"),
            "live_build": state_snapshot.get("live_build"),
        },
    }

    out_file = FEEDBACK_DIR / f"reporte_{ts}.json"
    out_file.write_text(json.dumps(payload_record, ensure_ascii=False, indent=2), encoding="utf-8")

    url = (webhook_url if webhook_url is not None else DISCORD_WEBHOOK_URL).strip()
    discord_sent = False
    discord_error = None

    if url:
        embed = {
            "title": f"{label} · LoL Coach",
            "description": comment or "(Sin texto adicional)",
            "color": color,
            "fields": [
                {"name": "Jugador", "value": f"{account_name} ({account_region})", "inline": True},
                {"name": "Hora", "value": ts_human, "inline": True},
                {"name": "Contexto en vivo", "value": "\n".join(context_lines)[:1024], "inline": False},
            ],
        }
        try:
            resp = requests.post(url, json={"embeds": [embed]}, timeout=8)
            if 200 <= resp.status_code < 300:
                discord_sent = True
            else:
                discord_error = f"HTTP {resp.status_code}"
        except Exception as exc:
            discord_error = str(exc)

    return {
        "saved_file": str(out_file.name),
        "discord_sent": discord_sent,
        "discord_configured": bool(url),
        "discord_error": discord_error,
    }
