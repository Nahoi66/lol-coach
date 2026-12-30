import json
import os
import sys
from pathlib import Path
from urllib.parse import quote
from dotenv import load_dotenv

APP_VERSION = "1.8.3"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def get_resource_path(*parts: str) -> Path:
    """Ruta a recursos de solo lectura (templates/, static/, meta_patch.json, coach.ico) compatible con PyInstaller."""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        base = Path(sys._MEIPASS)
    else:
        base = Path(__file__).resolve().parent
    return base.joinpath(*parts) if parts else base


def get_user_data_dir() -> Path:
    """Ruta escribible de datos del usuario: %APPDATA%\\EloForge en .exe empaquetado, carpeta del repo en desarrollo."""
    if is_frozen():
        root = Path(os.getenv("APPDATA") or Path.home()) / "EloForge"
        root.mkdir(parents=True, exist_ok=True)
        return root
    return Path(__file__).resolve().parent


RESOURCE_DIR = get_resource_path()
USER_DATA_DIR = get_user_data_dir()
BASE_DIR = USER_DATA_DIR  # Alias retrocompatible para datos escribibles (cache/, historial, feedback)
ENV_PATH = USER_DATA_DIR / ".env"
load_dotenv(ENV_PATH, encoding="utf-8-sig")

# Endpoints públicos por defecto para builds empaquetados (.exe) — NO son secretos
DEFAULT_PUBLIC_WORKER_URL = "https://eloforge-api.lol-coach.workers.dev"
DEFAULT_PUBLIC_GITHUB_REPO = "Nahoi66/lol-coach"

# Configuración pública opcional inyectada al compilar .exe (sin secretos; ej. WORKER_URL, GITHUB_REPO)
_BUILD_DEFAULTS: dict = {}
_build_cfg_path = get_resource_path("build_config.json")
if _build_cfg_path.exists():
    try:
        _parsed_bc = json.loads(_build_cfg_path.read_text(encoding="utf-8"))
        if isinstance(_parsed_bc, dict):
            _BUILD_DEFAULTS = _parsed_bc
    except Exception:
        pass

_raw_acc = os.getenv("ACCOUNT_NAME", "").strip()
ACCOUNT_NAME = "" if _raw_acc.lower() in ("", "tunombre#las") else _raw_acc
ACCOUNT_REGION = os.getenv("ACCOUNT_REGION", "LAS").strip().upper() or "LAS"

_MIGRATED_ACCOUNTS: set[str] = set()


def get_account_slug(account_name: str | None = None) -> str:
    """Normaliza un Riot ID (Nombre#TAG) a un slug seguro de carpeta (aislamiento por cuenta)."""
    import re
    raw = str(account_name if account_name is not None else ACCOUNT_NAME or "").strip().lower()
    if not raw or raw == "tunombre#las":
        return "_default"
    slug = re.sub(r"[^a-z0-9]+", "_", raw).strip("_")
    return slug[:64] or "_default"


def _maybe_migrate_legacy_account_data(acc_dir: Path, slug: str, acc_name: str) -> None:
    """
    Migra una sola vez los archivos legados de la raíz (%APPDATA%\\EloForge\\) a accounts/<slug>/
    SOLO si pertenecen verificadamente a esta misma cuenta (evita mezclar cuentas distintas).
    Nunca copia coach_memory.json legado (se reconstruye limpio desde partidas verificadas).
    """
    if slug == "_default" or slug in _MIGRATED_ACCOUNTS:
        return
    _MIGRATED_ACCOUNTS.add(slug)
    if (acc_dir / "historial.csv").exists() or (acc_dir / "profile_analysis.json").exists():
        return
    legacy_prof = USER_DATA_DIR / "cache" / "profile_analysis.json"
    legacy_csv = USER_DATA_DIR / "historial.csv"
    if not legacy_prof.exists():
        # Sin profile_analysis.json legado que acredite pertenencia de cuenta, jamás migrar archivos sueltos
        return
    try:
        pdata = json.loads(legacy_prof.read_text(encoding="utf-8"))
        legacy_rid = str(pdata.get("riot_id") or "").strip().lower()
        if not legacy_rid or legacy_rid != acc_name.strip().lower():
            return  # Pertenece a otra cuenta -> jamás migrar aquí
    except Exception:
        return
    import shutil
    acc_l = acc_name.strip().lower()
    acc_base = acc_l.split("#", 1)[0].strip()

    # Filtrar match_details.json legado estrictamente a partidas donde aparece acc_name
    legacy_det = USER_DATA_DIR / "cache" / "match_details.json"
    verified_match_ids: set[str] = set()
    if legacy_det.exists() and not (acc_dir / "match_details.json").exists():
        try:
            raw_dets = json.loads(legacy_det.read_text(encoding="utf-8"))
            if isinstance(raw_dets, dict):
                clean_dets = {}
                for k, det in raw_dets.items():
                    if not isinstance(det, dict):
                        continue
                    det_acc = str(det.get("account_name") or "").strip().lower()
                    all_p = list(det.get("allies") or []) + list(det.get("enemies") or [])
                    has_me = any(
                        str(p.get("name") or "").strip().lower() in (acc_l, acc_base)
                        for p in all_p
                        if isinstance(p, dict)
                    )
                    if has_me or (det_acc and det_acc == acc_l):
                        clean_dets[k] = det
                        verified_match_ids.add(str(k))
                if clean_dets:
                    (acc_dir / "match_details.json").write_text(
                        json.dumps(clean_dets, ensure_ascii=False), encoding="utf-8"
                    )
        except Exception:
            pass

    # Filtrar historial.csv legado conservando solo filas con Match_ID verificado (si hubo detalles)
    if legacy_csv.exists() and not (acc_dir / "historial.csv").exists():
        try:
            import csv
            with open(legacy_csv, "r", newline="", encoding="utf-8") as f:
                reader = csv.DictReader(f)
                fieldnames = reader.fieldnames or []
                kept = []
                for row in reader:
                    mid = str(row.get("Match_ID") or "").strip()
                    lkey = f"{row.get('Fecha', '')}|{row.get('Champ', '')}"
                    if not verified_match_ids or (mid and mid in verified_match_ids) or (lkey in verified_match_ids):
                        kept.append(row)
            if kept and fieldnames:
                with open(acc_dir / "historial.csv", "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=fieldnames)
                    w.writeheader()
                    w.writerows(kept)
        except Exception:
            pass

    pairs = [
        (USER_DATA_DIR / "match_notes.json", acc_dir / "match_notes.json"),
        (legacy_prof, acc_dir / "profile_analysis.json"),
        (USER_DATA_DIR / "cache" / "profile_analysis_flex.json", acc_dir / "profile_analysis_flex.json"),
    ]
    for src, dst in pairs:
        if src.exists() and not dst.exists():
            try:
                shutil.copy2(src, dst)
            except Exception:
                pass


def get_account_data_dir(account_name: str | None = None) -> Path:
    """Carpeta aislada por cuenta: %APPDATA%\\EloForge\\accounts\\<slug>\\ (evita mezclar historiales)."""
    eff_name = str(account_name if account_name is not None else ACCOUNT_NAME or "").strip()
    slug = get_account_slug(eff_name)
    acc_dir = USER_DATA_DIR / "accounts" / slug
    acc_dir.mkdir(parents=True, exist_ok=True)
    _maybe_migrate_legacy_account_data(acc_dir, slug, eff_name)
    return acc_dir


def get_history_csv_path(account_name: str | None = None) -> Path:
    return get_account_data_dir(account_name) / "historial.csv"


def get_match_details_path(account_name: str | None = None) -> Path:
    return get_account_data_dir(account_name) / "match_details.json"


def get_match_notes_path(account_name: str | None = None) -> Path:
    return get_account_data_dir(account_name) / "match_notes.json"


def get_coach_memory_path(account_name: str | None = None) -> Path:
    return get_account_data_dir(account_name) / "coach_memory.json"


def get_ignored_match_ids_path(account_name: str | None = None) -> Path:
    return get_account_data_dir(account_name) / "ignored_match_ids.json"


def get_training_mission_path(account_name: str | None = None) -> Path:
    return get_account_data_dir(account_name) / "training_mission.json"


def get_profile_analysis_path(queue: str = "solo", account_name: str | None = None) -> Path:
    fname = "profile_analysis_flex.json" if str(queue).lower() == "flex" else "profile_analysis.json"
    return get_account_data_dir(account_name) / fname


def get_last_match_snapshot_path(account_name: str | None = None) -> Path:
    """Ruta aislada por cuenta para conservar el último Champ Select y En Partida post-partida."""
    cache_dir = get_account_data_dir(account_name) / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / "last_match_snapshot.json"

# Pool base inicial del jugador (opcional en .env; si está vacío el coach aprende solo de historial.csv)
MAIN_POOL_RAW = os.getenv("MAIN_POOL", "").strip()


def get_base_pool() -> list[str]:
    if not MAIN_POOL_RAW:
        return []
    return [c.strip() for c in MAIN_POOL_RAW.split(",") if c.strip()]


ALLOWED_POOL = set(get_base_pool())

# Metas base del bloque de 3 partidas (Nivel 1 · Oro)
TARGET_MAX_DEATHS = 4.5
TARGET_MIN_CS_PER_MIN = 6.8
TARGET_MIN_KP = 52.0

# Rutas comunes donde Riot guarda el lockfile en Windows
COMMON_LOCKFILE_PATHS = [
    r"C:\Riot Games\League of Legends\lockfile",
    r"D:\Riot Games\League of Legends\lockfile",
    r"E:\Riot Games\League of Legends\lockfile",
    r"C:\Program Files\Riot Games\League of Legends\lockfile",
]

LIVE_CLIENT_URL = "https://127.0.0.1:2999/liveclientdata/allgamedata"
LCU_POLL_SECONDS = 2.0
LIVE_POLL_SECONDS = 5.0

HISTORY_CSV_PATH = BASE_DIR / "historial.csv"
DDRAGON_CACHE_PATH = BASE_DIR / "ddragon_cache.json"
FEEDBACK_DIR = BASE_DIR / "feedback"

# Opcional: si se configura en .env, enriquece el análisis de draft/build con Gemini
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"

# Opcional: Cloudflare Worker backend seguro (si está definido, no se requieren claves locales)
WORKER_URL = (
    os.getenv("WORKER_URL", "")
    or str(_BUILD_DEFAULTS.get("WORKER_URL", ""))
    or (DEFAULT_PUBLIC_WORKER_URL if is_frozen() else "")
).strip().rstrip("/")
WORKER_CLIENT_TOKEN = (os.getenv("WORKER_CLIENT_TOKEN", "") or str(_BUILD_DEFAULTS.get("WORKER_CLIENT_TOKEN", ""))).strip()

# Opcional: Clave oficial de Riot Games Developer API (solo para desarrollo local sin WORKER_URL)
RIOT_API_KEY = os.getenv("RIOT_API_KEY", "").strip()

# Auto-actualización por GitHub, Meta remoto por parche y Feedback instantáneo a Discord
GITHUB_REPO = (
    os.getenv("GITHUB_REPO", "")
    or str(_BUILD_DEFAULTS.get("GITHUB_REPO", ""))
    or (DEFAULT_PUBLIC_GITHUB_REPO if is_frozen() else "")
).strip()          # ej: tuusuario/lol-coach
GITHUB_BRANCH = (os.getenv("GITHUB_BRANCH", "") or str(_BUILD_DEFAULTS.get("GITHUB_BRANCH", "main"))).strip() or "main"
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()        # solo si el repo es privado
META_PATCH_URL = (os.getenv("META_PATCH_URL", "") or str(_BUILD_DEFAULTS.get("META_PATCH_URL", ""))).strip()    # opcional: URL directa a meta_patch.json
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip()

FLASK_HOST = os.getenv("FLASK_HOST", "0.0.0.0").strip() or "0.0.0.0"
FLASK_PORT = 5000


def update_env_values(updates: dict[str, str]):
    """Actualiza claves específicas en .env conservando las demás intactas."""
    lines = []
    if ENV_PATH.exists():
        lines = ENV_PATH.read_text(encoding="utf-8-sig").splitlines()

    remaining = dict(updates)
    new_lines = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        k = line.split("=", 1)[0].strip()
        if k in remaining:
            new_lines.append(f"{k}={remaining.pop(k)}")
        else:
            new_lines.append(line)

    for k, v in remaining.items():
        new_lines.append(f"{k}={v}")

    ENV_PATH.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
