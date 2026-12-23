import json
import threading
from datetime import datetime
from pathlib import Path
import requests
from config import BASE_DIR

CACHE_DIR = BASE_DIR / "cache"
META_PATH = CACHE_DIR / "meta.json"
CHAMPION_ES_MX_PATH = CACHE_DIR / "champion_es_MX.json"
ITEM_ES_MX_PATH = CACHE_DIR / "item_es_MX.json"
ITEM_EN_US_PATH = CACHE_DIR / "item_en_US.json"
RUNES_ES_MX_PATH = CACHE_DIR / "runesReforged_es_MX.json"
META_BUILDS_PATCH_PATH = CACHE_DIR / "meta_builds_patch.json"

_sync_lock = threading.Lock()
_synced_version: str | None = None


def _all_cache_files_exist() -> bool:
    return all(
        p.exists()
        for p in (
            META_PATH,
            CHAMPION_ES_MX_PATH,
            ITEM_ES_MX_PATH,
            ITEM_EN_US_PATH,
            RUNES_ES_MX_PATH,
        )
    )


def get_cached_version() -> str | None:
    if META_PATH.exists():
        try:
            meta = json.loads(META_PATH.read_text(encoding="utf-8"))
            v = str(meta.get("version", "")).strip()
            if v:
                return v
        except Exception:
            pass
    return None


def sync_ddragon(force: bool = False) -> str:
    """
    Detecta el parche oficial actual desde versions.json.
    Si cambió respecto a cache/meta.json (o falta caché), descarga automáticamente:
      - data/es_MX/champion.json
      - data/es_MX/item.json
      - data/en_US/item.json
      - data/es_MX/runesReforged.json
    """
    global _synced_version

    with _sync_lock:
        if _synced_version and not force and _all_cache_files_exist():
            return _synced_version

        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        cached_ver = get_cached_version()
        latest_ver = None

        try:
            versions = requests.get(
                "https://ddragon.leagueoflegends.com/api/versions.json", timeout=5
            ).json()
            if isinstance(versions, list) and versions:
                latest_ver = str(versions[0]).strip()
        except Exception:
            latest_ver = None

        # Si estamos offline y existe caché previa, usarla sin fallar
        if not latest_ver:
            _synced_version = cached_ver or "16.24.1"
            return _synced_version

        # Si ya coincide el parche y están todos los archivos, no re-descargar
        if not force and cached_ver == latest_ver and _all_cache_files_exist():
            _synced_version = latest_ver
            return _synced_version

        # Descargar los 4 archivos oficiales para el parche actual
        base = f"https://ddragon.leagueoflegends.com/cdn/{latest_ver}/data"
        targets = [
            (f"{base}/es_MX/champion.json", CHAMPION_ES_MX_PATH),
            (f"{base}/es_MX/item.json", ITEM_ES_MX_PATH),
            (f"{base}/en_US/item.json", ITEM_EN_US_PATH),
            (f"{base}/es_MX/runesReforged.json", RUNES_ES_MX_PATH),
        ]
        try:
            for url, dest in targets:
                resp = requests.get(url, timeout=10)
                resp.raise_for_status()
                dest.write_text(resp.text, encoding="utf-8")

            META_PATH.write_text(
                json.dumps(
                    {
                        "version": latest_ver,
                        "synced_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            # Al cambiar de parche, invalidar caché de meta builds del parche anterior para re-aprender el nuevo meta
            if cached_ver and cached_ver != latest_ver and META_BUILDS_PATCH_PATH.exists():
                try:
                    META_BUILDS_PATCH_PATH.unlink()
                except Exception:
                    pass
            _synced_version = latest_ver
        except Exception:
            _synced_version = cached_ver or latest_ver

        return _synced_version


def read_json_cache(path: Path) -> dict | list:
    if not path.exists():
        sync_ddragon()
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def format_patch_short(version: str | None = None) -> str:
    """Convierte la versión interna de Data Dragon (ej. 16.24.1) al formato público del cliente (26.24)."""
    v = version or _synced_version or get_cached_version() or "16.24.1"
    parts = v.split(".")
    if len(parts) >= 2 and parts[0].isdigit():
        major = int(parts[0])
        display_major = major + 10 if major >= 15 else major
        return f"{display_major}.{parts[1]}"
    return v
