"""
Auto-actualizador portátil de LoL Coach desde GitHub (NO requiere Git instalado).
Descarga los archivos de código nuevos respetando SIEMPRE los archivos personales:
  - .env
  - historial.csv
  - coach_memory.json
  - cache/
  - feedback/
"""

import io
import os
import subprocess
import sys
import zipfile
from pathlib import Path
import requests
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

PROTECTED_EXACT = {
    ".env",
    "historial.csv",
    "coach_memory.json",
    "ddragon_cache.json",
    "ddragon_items_cache.json",
}
PROTECTED_PREFIXES = ("cache/", "feedback/", ".git/", "__pycache__/")
COMMIT_FILE = BASE_DIR / "cache" / "last_commit.txt"


def _normalize_repo(raw: str) -> str:
    s = (raw or "").strip().rstrip("/")
    if not s:
        return ""
    if "github.com/" in s:
        s = s.split("github.com/", 1)[1]
    if s.endswith(".git"):
        s = s[:-4]
    return s


def _is_protected(rel_posix: str) -> bool:
    low = rel_posix.lower().lstrip("/")
    if low in PROTECTED_EXACT:
        return True
    return any(low.startswith(p) for p in PROTECTED_PREFIXES)


def check_and_update() -> bool:
    repo = _normalize_repo(os.getenv("GITHUB_REPO", ""))
    branch = (os.getenv("GITHUB_BRANCH", "main") or "main").strip()
    token = (os.getenv("GITHUB_TOKEN", "") or "").strip()

    if not repo:
        return False

    headers = {"Accept": "application/vnd.github+json", "User-Agent": "LoL-Coach-Updater"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        api_url = f"https://api.github.com/repos/{repo}/commits/{branch}"
        resp = requests.get(api_url, headers=headers, timeout=6)
        if resp.status_code != 200:
            return False
        latest_sha = str(resp.json().get("sha", "")).strip()
        if not latest_sha:
            return False

        local_sha = COMMIT_FILE.read_text(encoding="utf-8").strip() if COMMIT_FILE.exists() else ""
        if local_sha == latest_sha:
            print(f"[Updater] Ya estás en la última versión ({latest_sha[:7]}).")
            return False

        print(f"[Updater] Nueva versión detectada ({latest_sha[:7]}). Descargando actualización...")
        zip_url = f"https://api.github.com/repos/{repo}/zipball/{branch}"
        zresp = requests.get(zip_url, headers=headers, timeout=20)
        if zresp.status_code != 200:
            print(f"[Updater] No se pudo descargar (HTTP {zresp.status_code}). Continuando con versión local.")
            return False

        req_changed = False
        old_req = (BASE_DIR / "requirements.txt").read_text(encoding="utf-8") if (BASE_DIR / "requirements.txt").exists() else ""

        with zipfile.ZipFile(io.BytesIO(zresp.content)) as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                parts = member.filename.split("/", 1)
                if len(parts) < 2 or not parts[1]:
                    continue
                rel_path = parts[1].replace("\\", "/")
                if _is_protected(rel_path):
                    continue
                dest = BASE_DIR / rel_path
                dest.parent.mkdir(parents=True, exist_ok=True)
                data = zf.read(member)
                dest.write_bytes(data)
                if rel_path.lower() == "requirements.txt":
                    req_changed = data.decode("utf-8", errors="ignore") != old_req

        COMMIT_FILE.parent.mkdir(parents=True, exist_ok=True)
        COMMIT_FILE.write_text(latest_sha, encoding="utf-8")

        if req_changed:
            print("[Updater] Actualizando dependencias de Python...")
            subprocess.run(
                [sys.executable, "-m", "pip", "install", "-r", str(BASE_DIR / "requirements.txt"), "--quiet"],
                check=False,
            )

        print(f"[Updater] Actualizado correctamente a {latest_sha[:7]}!")
        return True
    except Exception as exc:
        print(f"[Updater] Sin conexión o error menor ({exc}). Iniciando versión local...")
        return False


if __name__ == "__main__":
    check_and_update()
