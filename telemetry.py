"""
Telemetría técnica 100% anónima y reportes de fallos para EloForge.
- Cero trackers externos, cero envío de datos de LCU o Live Client Data.
- Respeta estrictamente el toggle local 'anonymous_diagnostics' en coach_preferences.json.
- Sanitiza rutas personales (C:\\Users\\...), claves RGAPI-*, tokens y Riot IDs ANTES de salir del cliente.
- Fallo 100% silencioso, timeout corto (3s) y deduplicación en memoria con cooldown de 10 min.
"""

from __future__ import annotations

import hashlib
import re
import threading
import time

import requests

import config
from preferences import get_or_create_install_id, load_preferences

PING_INTERVAL_SEC = 24 * 3600
ERROR_COOLDOWN_SEC = 10 * 60
REQUEST_TIMEOUT_SEC = 3.0

_lock = threading.Lock()
_last_ping_ts: float = 0.0
_scheduler_started: bool = False
_error_cooldowns: dict[str, float] = {}


def sanitize_error_message(raw: str | None, max_len: int = 240) -> str:
    """Elimina cualquier dato sensible (rutas de usuario, API keys, webhooks, tokens, Riot IDs)."""
    s = re.sub(r"[\r\n\t]+", " ", str(raw or "")).strip()
    if not s:
        return ""
    s = re.sub(r"[A-Za-z]:\\Users\\[^\\/\s\"']+(?:\\[^\s\"']*)?", "[USER_PATH]", s, flags=re.IGNORECASE)
    s = re.sub(r"/Users/[^/\s\"']+(?:/[^\s\"']*)?", "[USER_PATH]", s, flags=re.IGNORECASE)
    s = re.sub(r"RGAPI-[A-Za-z0-9\-_]+", "[REDACTED_KEY]", s, flags=re.IGNORECASE)
    s = re.sub(r"AIza[A-Za-z0-9\-_]{15,}", "[REDACTED_KEY]", s)
    s = re.sub(r"https?://(?:discord\.com|discordapp\.com)/api/webhooks/[^\s\"']+", "[REDACTED_WEBHOOK]", s, flags=re.IGNORECASE)
    s = re.sub(r"(?:Bearer|Basic)\s+[A-Za-z0-9\-_.=+/]+", "[REDACTED_TOKEN]", s, flags=re.IGNORECASE)
    s = re.sub(r"\b[A-Za-z0-9 _.-]{2,20}#[A-Za-z0-9]{2,6}\b", "[RIOT_ID]", s)
    return s[:max_len].strip()


def is_diagnostics_enabled() -> bool:
    try:
        return bool(load_preferences().get("anonymous_diagnostics", True))
    except Exception:
        return False


def _worker_headers() -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    tok = str(getattr(config, "WORKER_CLIENT_TOKEN", "") or "").strip()
    if tok:
        headers["X-EloForge-Client"] = tok
    return headers


def _get_worker_url() -> str:
    return str(getattr(config, "WORKER_URL", "") or "").strip().rstrip("/")


def _compute_fingerprint(component: str, error_type: str, clean_msg: str) -> str:
    norm = re.sub(r"\b\d+\b", "#", clean_msg.lower())[:100]
    raw = f"{component}:{error_type}:{norm}"
    digest = hashlib.sha1(raw.encode("utf-8", errors="ignore")).hexdigest()[:16]
    return f"{component[:24]}:{error_type[:28]}:{digest}"


def send_ping_async(force: bool = False, worker_url_override: str | None = None) -> bool:
    """
    Envía 1 ping anónimo máximo al iniciar (y luego 1 cada 24h).
    Solo envía si anonymous_diagnostics == True y hay WORKER_URL (en producción .exe o si force=True).
    """
    global _last_ping_ts
    if not is_diagnostics_enabled():
        return False
    w_url = (worker_url_override or _get_worker_url()).strip().rstrip("/")
    if not w_url:
        return False
    if (not force) and (not config.is_frozen()):
        return False

    now = time.time()
    with _lock:
        if (not force) and _last_ping_ts > 0 and (now - _last_ping_ts) < PING_INTERVAL_SEC:
            return False
        _last_ping_ts = now

    payload = {
        "install_id": get_or_create_install_id(),
        "app_version": str(getattr(config, "APP_VERSION", "unknown") or "unknown").strip(),
        "region": str(getattr(config, "ACCOUNT_REGION", "LAS") or "LAS").strip().upper(),
        "is_frozen": bool(config.is_frozen()),
    }

    def _run():
        try:
            requests.post(
                f"{w_url}/v1/ping",
                json=payload,
                headers=_worker_headers(),
                timeout=REQUEST_TIMEOUT_SEC,
            )
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()
    return True


def report_error_async(
    component: str,
    error_type: str,
    message: str,
    force: bool = False,
    worker_url_override: str | None = None,
) -> bool:
    """
    Envía un reporte técnico sanitizado a /v1/error-report con deduplicación (cooldown 10 min por fingerprint).
    """
    if not is_diagnostics_enabled():
        return False
    w_url = (worker_url_override or _get_worker_url()).strip().rstrip("/")
    if not w_url:
        return False
    if (not force) and (not config.is_frozen()):
        return False

    clean_comp = sanitize_error_message(component or "app", max_len=40) or "app"
    clean_type = sanitize_error_message(error_type or "Error", max_len=56) or "Error"
    clean_msg = sanitize_error_message(message, max_len=240)
    if not clean_msg:
        return False

    fp = _compute_fingerprint(clean_comp, clean_type, clean_msg)
    now = time.time()
    with _lock:
        last_sent = _error_cooldowns.get(fp, 0.0)
        if (not force) and (now - last_sent) < ERROR_COOLDOWN_SEC:
            return False
        _error_cooldowns[fp] = now
        if len(_error_cooldowns) > 120:
            cutoff = now - ERROR_COOLDOWN_SEC
            for k in [k for k, ts in _error_cooldowns.items() if ts < cutoff]:
                _error_cooldowns.pop(k, None)

    payload = {
        "fingerprint": fp,
        "app_version": str(getattr(config, "APP_VERSION", "unknown") or "unknown").strip(),
        "component": clean_comp,
        "error_type": clean_type,
        "message": clean_msg,
    }

    def _run():
        try:
            requests.post(
                f"{w_url}/v1/error-report",
                json=payload,
                headers=_worker_headers(),
                timeout=REQUEST_TIMEOUT_SEC,
            )
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()
    return True


def start_ping_scheduler():
    """Inicia 1 ping al arrancar (en segundo plano) y repite cada 24h si la app queda abierta."""
    global _scheduler_started
    with _lock:
        if _scheduler_started:
            return
        _scheduler_started = True

    def _loop():
        time.sleep(4.0)
        while True:
            try:
                send_ping_async(force=False)
            except Exception:
                pass
            time.sleep(PING_INTERVAL_SEC)

    threading.Thread(target=_loop, daemon=True).start()
