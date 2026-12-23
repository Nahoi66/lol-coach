import os
from pathlib import Path
from urllib.parse import quote
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
ENV_PATH = BASE_DIR / ".env"
load_dotenv(ENV_PATH)

ACCOUNT_NAME = os.getenv("ACCOUNT_NAME", "TuNombre#LAS").strip() or "TuNombre#LAS"
ACCOUNT_REGION = os.getenv("ACCOUNT_REGION", "LAS").strip().upper() or "LAS"


def build_profile_urls(account_name: str, region: str) -> tuple[str, str]:
    """Construye las URLs oficiales de Porofessor Live y OP.GG para cualquier Riot ID y región."""
    reg = (region or "LAS").strip().lower()
    slug_raw = (account_name or "TuNombre#LAS").strip().replace("#", "-")
    slug = quote(slug_raw, safe="-")
    poro = f"https://porofessor.gg/es/live/{reg}/{slug}"
    opgg = f"https://op.gg/es-419/lol/summoners/{reg}/{slug}"
    return poro, opgg


POROFESSOR_URL, OPGG_URL = build_profile_urls(ACCOUNT_NAME, ACCOUNT_REGION)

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

# Opcional: Clave oficial de Riot Games Developer API (https://developer.riotgames.com/)
RIOT_API_KEY = os.getenv("RIOT_API_KEY", "").strip()

# Auto-actualización por GitHub y Feedback instantáneo a Discord
GITHUB_REPO = os.getenv("GITHUB_REPO", "").strip()          # ej: tuusuario/lol-coach
GITHUB_BRANCH = os.getenv("GITHUB_BRANCH", "main").strip() or "main"
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN", "").strip()        # solo si el repo es privado
DISCORD_WEBHOOK_URL = os.getenv("DISCORD_WEBHOOK_URL", "").strip()

FLASK_HOST = "127.0.0.1"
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
