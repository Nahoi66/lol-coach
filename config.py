import json
import os
import sys
from pathlib import Path
from urllib.parse import quote
from dotenv import load_dotenv

APP_VERSION = "1.0.5"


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
load_dotenv(ENV_PATH)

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

ACCOUNT_NAME = os.getenv("ACCOUNT_NAME", "TuNombre#LAS").strip() or "TuNombre#LAS"
ACCOUNT_REGION = os.getenv("ACCOUNT_REGION", "LAS").strip().upper() or "LAS"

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
WORKER_URL = (os.getenv("WORKER_URL", "") or str(_BUILD_DEFAULTS.get("WORKER_URL", ""))).strip().rstrip("/")
WORKER_CLIENT_TOKEN = (os.getenv("WORKER_CLIENT_TOKEN", "") or str(_BUILD_DEFAULTS.get("WORKER_CLIENT_TOKEN", ""))).strip()

# Opcional: Clave oficial de Riot Games Developer API (solo para desarrollo local sin WORKER_URL)
RIOT_API_KEY = os.getenv("RIOT_API_KEY", "").strip()

# Auto-actualización por GitHub, Meta remoto por parche y Feedback instantáneo a Discord
GITHUB_REPO = (os.getenv("GITHUB_REPO", "") or str(_BUILD_DEFAULTS.get("GITHUB_REPO", ""))).strip()          # ej: tuusuario/lol-coach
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
        lines = ENV_PATH.read_text(encoding="utf-8").splitlines()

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
