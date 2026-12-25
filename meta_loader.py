import json
import threading
import time
from pathlib import Path
import requests
import config

BUNDLED_META_PATH = config.get_resource_path("meta_patch.json")
CACHED_META_PATH = config.get_user_data_dir() / "cache" / "meta_patch.json"
CACHE_TTL_SECONDS = 6 * 3600  # 6 horas antes de re-verificar versión remota

_lock = threading.Lock()
_loaded_meta: dict | None = None
_meta_status: dict = {
    "source": "unloaded",
    "patch": "--",
    "url": None,
    "checked_at": 0.0,
    "error": None,
}


def get_remote_meta_url() -> str | None:
    """Resuelve la URL remota configurable (META_PATCH_URL explícito o GitHub Raw del repo)."""
    explicit = getattr(config, "META_PATCH_URL", "").strip()
    if explicit:
        return explicit
    repo = getattr(config, "GITHUB_REPO", "").strip()
    if repo and "/" in repo:
        branch = getattr(config, "GITHUB_BRANCH", "main").strip() or "main"
        return f"https://raw.githubusercontent.com/{repo}/{branch}/meta_patch.json"
    return None


def _is_valid_meta(obj: object) -> bool:
    return (
        isinstance(obj, dict)
        and isinstance(obj.get("expert_profiles"), dict)
        and len(obj.get("expert_profiles") or {}) >= 10
        and isinstance(obj.get("champion_counters"), dict)
    )


def _read_json_file(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return raw if _is_valid_meta(raw) else None
    except Exception:
        return None


def _try_download_remote(url: str, timeout: float = 4.0) -> tuple[dict | None, str | None]:
    try:
        resp = requests.get(url, timeout=timeout, headers={"Accept": "application/json"})
        if resp.status_code != 200:
            return None, f"HTTP {resp.status_code}"
        parsed = resp.json()
        if not _is_valid_meta(parsed):
            return None, "Esquema meta_patch.json inválido"
        CACHED_META_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHED_META_PATH.write_text(json.dumps(parsed, ensure_ascii=False, indent=2), encoding="utf-8")
        return parsed, None
    except Exception as exc:
        return None, str(exc)


def _meta_timestamp(obj: dict | None) -> str:
    if not isinstance(obj, dict):
        return ""
    return str(obj.get("updated_at") or "")


def _bundled_is_newer(bundled: dict | None, other: dict | None) -> bool:
    if not bundled:
        return False
    if not other:
        return True
    b_ts = _meta_timestamp(bundled)
    o_ts = _meta_timestamp(other)
    return bool(b_ts and (not o_ts or b_ts > o_ts))


def load_meta_patch(force_refresh: bool = False) -> dict:
    """
    Carga meta_patch.json con prioridad:
    1) Caché remota fresca (cache/meta_patch.json) si no expiró el TTL y no es más vieja que el bundled.
    2) Descarga ligera desde URL remota (con timeout corto de 4s), sin degradar un bundled más reciente.
    3) Fallback garantizado e inmediato al archivo empaquetado local (meta_patch.json).
    """
    global _loaded_meta, _meta_status
    with _lock:
        if _loaded_meta is not None and not force_refresh:
            return _loaded_meta

        url = get_remote_meta_url()
        now = time.time()
        bundled = _read_json_file(BUNDLED_META_PATH)

        # 1) Si ya hay caché remota válida, fresca y al menos tan nueva como el bundled, usarla directo
        cached = _read_json_file(CACHED_META_PATH)
        if cached and not force_refresh and not _bundled_is_newer(bundled, cached):
            age = now - CACHED_META_PATH.stat().st_mtime
            if age < CACHE_TTL_SECONDS:
                _loaded_meta = cached
                _meta_status = {
                    "source": "remote_cache",
                    "patch": str(cached.get("patch", "--")),
                    "url": url,
                    "checked_at": now,
                    "error": None,
                }
                return _loaded_meta

        # 2) Intentar actualizar desde URL remota si existe (sin degradar un bundled más reciente)
        remote_err = None
        if url:
            remote_data, remote_err = _try_download_remote(url, timeout=4.0)
            if remote_data and not _bundled_is_newer(bundled, remote_data):
                _loaded_meta = remote_data
                _meta_status = {
                    "source": "remote_fresh",
                    "patch": str(remote_data.get("patch", "--")),
                    "url": url,
                    "checked_at": now,
                    "error": None,
                }
                return _loaded_meta

        # 3) Si el bundled es más reciente que caché/remoto, usarlo inmediatamente
        if bundled and (_bundled_is_newer(bundled, cached) or not cached):
            _loaded_meta = bundled
            _meta_status = {
                "source": "bundled_local",
                "patch": str(bundled.get("patch", "--")),
                "url": url,
                "checked_at": now,
                "error": remote_err,
            }
            return _loaded_meta

        # 4) Fallback: caché remota previa aunque haya vencido
        if cached:
            _loaded_meta = cached
            _meta_status = {
                "source": "remote_cache_stale_fallback",
                "patch": str(cached.get("patch", "--")),
                "url": url,
                "checked_at": now,
                "error": remote_err,
            }
            return _loaded_meta

        _loaded_meta = {}
        _meta_status = {
            "source": "empty_error",
            "patch": "--",
            "url": url,
            "checked_at": now,
            "error": remote_err or "No se encontró meta_patch.json",
        }
        return _loaded_meta


def get_meta_section(key: str, default=None):
    data = load_meta_patch()
    val = data.get(key)
    return val if val is not None else (default if default is not None else {})


def get_meta_status() -> dict:
    load_meta_patch()
    with _lock:
        return dict(_meta_status)
