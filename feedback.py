import json
import re
from datetime import datetime
import requests
from config import APP_VERSION, DISCORD_WEBHOOK_URL, FEEDBACK_DIR

ALLOWED_IMAGE_MIMES = {
    "image/png": "png",
    "image/jpeg": "jpg",
    "image/webp": "webp",
}
MAX_IMAGE_BYTES = 3 * 1024 * 1024  # 3 MB


def validate_feedback_image(image_bytes: bytes | None, mime: str | None) -> tuple[bool, str, str]:
    """
    Valida estrictamente MIME, tamaño (<= 3 MB) y magic bytes reales de una imagen.
    Devuelve (ok, error_msg, ext).
    """
    if not image_bytes:
        return True, "", ""
    m = str(mime or "").strip().lower()
    if m not in ALLOWED_IMAGE_MIMES:
        return False, "Formato no permitido. Solo PNG, JPEG o WebP.", ""
    if len(image_bytes) > MAX_IMAGE_BYTES:
        return False, "La imagen supera el límite máximo de 3 MB.", ""
    # Verificar magic bytes reales
    is_png = image_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    is_jpg = image_bytes.startswith(b"\xff\xd8\xff")
    is_webp = len(image_bytes) >= 12 and image_bytes[:4] == b"RIFF" and image_bytes[8:12] == b"WEBP"
    if (m == "image/png" and not is_png) or (m == "image/jpeg" and not is_jpg) or (m == "image/webp" and not is_webp):
        return False, "El archivo no coincide con una imagen válida (PNG/JPEG/WebP).", ""
    return True, "", ALLOWED_IMAGE_MIMES[m]


def save_and_send_feedback(
    category: str,
    comment: str,
    account_name: str,
    account_region: str,
    state_snapshot: dict,
    webhook_url: str | None = None,
    app_version: str | None = None,
    image_bytes: bytes | None = None,
    image_mime: str | None = None,
) -> dict:
    """
    Guarda el comentario + snapshot exacto de la partida/draft en feedback/
    y, si hay DISCORD_WEBHOOK_URL configurado, envía un Embed limpio a Discord
    (con captura adjunta vía multipart/form-data si se incluyó imagen).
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
    ver_clean = str(app_version or APP_VERSION or "1.0.3").strip().lstrip("v")
    ver_label = f"v{ver_clean}"

    # Sanitizar menciones masivas de Discord
    safe_comment = re.sub(r"@(everyone|here)", "[mencion]", comment or "", flags=re.IGNORECASE)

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

    img_ok, _, img_ext = validate_feedback_image(image_bytes, image_mime)
    has_image = bool(image_bytes and img_ok and img_ext)
    saved_img_name = None
    if has_image:
        saved_img_name = f"reporte_{ts}.{img_ext}"
        try:
            (FEEDBACK_DIR / saved_img_name).write_bytes(image_bytes)
        except Exception:
            saved_img_name = None

    payload_record = {
        "timestamp": ts_human,
        "app_version": ver_label,
        "account": f"{account_name} ({account_region})",
        "category": label,
        "comment": comment,
        "phase": phase,
        "patch": patch,
        "screenshot_file": saved_img_name,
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
            "title": f"{label} · EloForge",
            "description": safe_comment or "(Sin texto adicional)",
            "color": color,
            "fields": [
                {"name": "Jugador", "value": f"{account_name} ({account_region})", "inline": True},
                {"name": "Versión", "value": ver_label, "inline": True},
                {"name": "Hora", "value": ts_human, "inline": True},
                {"name": "Contexto en vivo", "value": "\n".join(context_lines)[:1024], "inline": False},
            ],
        }
        try:
            if has_image:
                attach_name = f"feedback.{img_ext}"
                embed["image"] = {"url": f"attachment://{attach_name}"}
                discord_json = json.dumps({"username": "EloForge Feedback", "embeds": [embed]}, ensure_ascii=False)
                resp = requests.post(
                    url,
                    data={"payload_json": discord_json},
                    files={"files[0]": (attach_name, image_bytes, str(image_mime).lower())},
                    timeout=15,
                )
            else:
                resp = requests.post(
                    url,
                    json={"username": "EloForge Feedback", "embeds": [embed]},
                    timeout=8,
                )
            if 200 <= resp.status_code < 300:
                discord_sent = True
            else:
                discord_error = f"HTTP {resp.status_code}"
        except Exception as exc:
            discord_error = str(exc)

    return {
        "saved_file": str(out_file.name),
        "screenshot_saved": saved_img_name,
        "discord_sent": discord_sent,
        "discord_configured": bool(url),
        "discord_error": discord_error,
    }
