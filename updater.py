"""
Auto-actualizador seguro en 1 clic para EloForge vía GitHub Releases.
- Consulta https://api.github.com/repos/Nahoi66/lol-coach/releases/latest (cacheado 45 min).
- Valida estrictamente la URL oficial de descarga de GitHub Releases.
- Verifica integridad del ZIP y presencia de EloForge.exe antes de cerrar nada.
- Reemplaza solo la carpeta de instalación con robocopy /MIR sin tocar jamás %APPDATA%\\EloForge.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

import requests

import config

RELEASES_API_URL = "https://api.github.com/repos/Nahoi66/lol-coach/releases/latest"
ALLOWED_DOWNLOAD_PREFIX = "https://github.com/Nahoi66/lol-coach/releases/download/"
CACHE_TTL_SEC = 45 * 60

_cache_lock = threading.Lock()
_cached_result: dict | None = None
_cached_at_ts: float = 0.0


def parse_semver(tag: str | None) -> tuple[int, int, int]:
    """Convierte 'v1.0.3' o '1.2.10' en tupla numérica comparable (1, 0, 3)."""
    s = str(tag or "").strip().lstrip("vV")
    nums = [int(x) for x in re.findall(r"\d+", s)[:3]]
    while len(nums) < 3:
        nums.append(0)
    return (nums[0], nums[1], nums[2])


def is_newer_version(latest_tag: str | None, current_tag: str | None) -> bool:
    """Retorna True estrictamente si latest_tag > current_tag en semver."""
    if not latest_tag:
        return False
    return parse_semver(latest_tag) > parse_semver(current_tag)


def is_valid_download_url(url: str | None) -> bool:
    """Valida estrictamente que la descarga provenga del repositorio oficial en GitHub Releases."""
    u = str(url or "").strip()
    return u.startswith(ALLOWED_DOWNLOAD_PREFIX) and u.lower().endswith(".zip")


def _can_write_install_dir(install_dir: Path) -> bool:
    try:
        probe = install_dir / f".eloforge_write_probe_{os.getpid()}"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except Exception:
        return False


def get_install_dir() -> Path:
    if config.is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def check_release_update(force: bool = False) -> dict:
    """Consulta el último Release oficial en GitHub (timeout 4s, cacheado 45 min en memoria)."""
    global _cached_result, _cached_at_ts
    now = time.time()
    with _cache_lock:
        if (not force) and _cached_result is not None and (now - _cached_at_ts) < CACHE_TTL_SEC:
            return dict(_cached_result)

    current_ver = str(getattr(config, "APP_VERSION", "1.0.3")).strip().lstrip("vV")
    base = {
        "ok": True,
        "current_version": current_ver,
        "latest_version": current_ver,
        "update_available": False,
        "release_url": "https://github.com/Nahoi66/lol-coach/releases/latest",
        "download_url": None,
        "asset_name": None,
        "can_auto_update": False,
        "checked_at": datetime.now().strftime("%H:%M:%S"),
    }

    try:
        resp = requests.get(
            RELEASES_API_URL,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": f"EloForge/{current_ver}",
            },
            timeout=4.0,
        )
        if resp.status_code != 200:
            res = {**base, "ok": False, "error": f"GitHub respondió HTTP {resp.status_code}"}
            with _cache_lock:
                _cached_result = res
                _cached_at_ts = now
            return dict(res)

        data = resp.json() or {}
        tag = str(data.get("tag_name") or "").strip()
        latest_ver = tag.lstrip("vV") or current_ver
        release_url = str(data.get("html_url") or base["release_url"]).strip()

        dl_url = None
        asset_name = None
        for asset in data.get("assets") or []:
            aname = str(asset.get("name") or "").strip()
            burl = str(asset.get("browser_download_url") or "").strip()
            if aname.startswith("EloForge-") and aname.endswith("-Windows.zip") and is_valid_download_url(burl):
                dl_url = burl
                asset_name = aname
                break

        upd_avail = is_newer_version(latest_ver, current_ver)
        can_auto = bool(
            upd_avail
            and dl_url
            and config.is_frozen()
            and _can_write_install_dir(get_install_dir())
        )
        res = {
            "ok": True,
            "current_version": current_ver,
            "latest_version": latest_ver,
            "update_available": upd_avail,
            "release_url": release_url,
            "download_url": dl_url,
            "asset_name": asset_name,
            "can_auto_update": can_auto,
            "checked_at": datetime.now().strftime("%H:%M:%S"),
        }
        with _cache_lock:
            _cached_result = res
            _cached_at_ts = now
        return dict(res)
    except Exception as exc:
        res = {**base, "ok": False, "error": f"No se pudo comprobar actualizaciones ({exc})"}
        with _cache_lock:
            _cached_result = res
            _cached_at_ts = now
        return dict(res)


def validate_and_extract_update_zip(zip_path: Path, extract_dir: Path) -> Path:
    """
    Valida integridad CRC del ZIP, verifica que contenga EloForge.exe, previene ZipSlip
    y extrae de forma segura devolviendo el directorio raíz donde vive EloForge.exe.
    """
    if not zip_path.exists() or zip_path.stat().st_size < 1024:
        raise ValueError("El archivo ZIP descargado está vacío o incompleto.")

    with zipfile.ZipFile(zip_path, "r") as zf:
        bad_member = zf.testzip()
        if bad_member is not None:
            raise ValueError(f"ZIP corrupto (falló CRC en {bad_member}).")

        exe_member = None
        for info in zf.infolist():
            norm = info.filename.replace("\\", "/")
            if norm.startswith("/") or ".." in Path(norm).parts:
                raise ValueError(f"Ruta insegura detectada dentro del ZIP: {norm}")
            if norm.lower().endswith("eloforge.exe"):
                exe_member = norm

        if not exe_member:
            raise ValueError("El paquete ZIP no contiene EloForge.exe.")

        if extract_dir.exists():
            shutil.rmtree(extract_dir, ignore_errors=True)
        extract_dir.mkdir(parents=True, exist_ok=True)
        zf.extractall(extract_dir)

    exe_path = (extract_dir / exe_member).resolve()
    if not exe_path.exists():
        raise ValueError("No se pudo localizar EloForge.exe tras descomprimir.")
    return exe_path.parent


def build_apply_update_bat(
    pid: int,
    src_dir: Path,
    install_dir: Path,
    temp_root: Path,
    log_path: Path | None = None,
) -> str:
    """
    Genera el script batch silencioso que espera el cierre del PID (usando ping en vez de timeout
    porque timeout.exe falla sin consola bajo CREATE_NO_WINDOW), aplica robocopy /MIR evaluando
    ERRORLEVEL < 8, escribe log detallado en %APPDATA%\\EloForge\\updater.log y relanza EloForge.exe.
    """
    src_s = str(src_dir)
    dst_s = str(install_dir)
    tmp_s = str(temp_root)
    log_s = str(log_path or (config.get_user_data_dir() / "updater.log"))
    return (
        "@echo off\r\n"
        "chcp 65001 >NUL\r\n"
        "setlocal EnableDelayedExpansion\r\n"
        f"set \"TARGET_PID={int(pid)}\"\r\n"
        f"set \"SRC_DIR={src_s}\"\r\n"
        f"set \"DST_DIR={dst_s}\"\r\n"
        f"set \"TMP_ROOT={tmp_s}\"\r\n"
        f"set \"LOG_FILE={log_s}\"\r\n"
        "echo ========================================== >> \"%LOG_FILE%\"\r\n"
        "echo [%DATE% %TIME%] EloForge Updater iniciado >> \"%LOG_FILE%\"\r\n"
        "echo PID=%TARGET_PID% >> \"%LOG_FILE%\"\r\n"
        "echo SRC=%SRC_DIR% >> \"%LOG_FILE%\"\r\n"
        "echo DST=%DST_DIR% >> \"%LOG_FILE%\"\r\n"
        "set /a TRIES=0\r\n"
        ":WAIT_LOOP\r\n"
        "tasklist /FI \"PID eq %TARGET_PID%\" /NH 2>NUL | find \"%TARGET_PID%\" >NUL\r\n"
        "if errorlevel 1 (\r\n"
        "  echo [%DATE% %TIME%] Proceso %TARGET_PID% cerrado limpiamente tras !TRIES!s >> \"%LOG_FILE%\"\r\n"
        "  goto DO_COPY\r\n"
        ")\r\n"
        "set /a TRIES+=1\r\n"
        "if !TRIES! GEQ 8 (\r\n"
        "  echo [%DATE% %TIME%] Proceso %TARGET_PID% aun activo, aplicando taskkill /F >> \"%LOG_FILE%\"\r\n"
        "  taskkill /F /PID %TARGET_PID% >> \"%LOG_FILE%\" 2>&1\r\n"
        "  ping -n 3 127.0.0.1 >NUL\r\n"
        "  goto DO_COPY\r\n"
        ")\r\n"
        "ping -n 2 127.0.0.1 >NUL\r\n"
        "goto WAIT_LOOP\r\n"
        ":DO_COPY\r\n"
        "ping -n 2 127.0.0.1 >NUL\r\n"
        "echo [%DATE% %TIME%] Ejecutando robocopy /MIR... >> \"%LOG_FILE%\"\r\n"
        "robocopy \"%SRC_DIR%\" \"%DST_DIR%\" /MIR /R:5 /W:1 /NFL /NDL /NJH /NJS /NP >> \"%LOG_FILE%\" 2>&1\r\n"
        "set \"RC=!ERRORLEVEL!\"\r\n"
        "echo [%DATE% %TIME%] robocopy exit code=!RC! >> \"%LOG_FILE%\"\r\n"
        "if !RC! GEQ 8 (\r\n"
        "  echo [%DATE% %TIME%] ERROR: robocopy fallo con codigo !RC! >> \"%LOG_FILE%\"\r\n"
        "  endlocal\r\n"
        "  exit /b !RC!\r\n"
        ")\r\n"
        "echo [%DATE% %TIME%] Relanzando EloForge.exe... >> \"%LOG_FILE%\"\r\n"
        "start \"\" /D \"%DST_DIR%\" \"%DST_DIR%\\EloForge.exe\"\r\n"
        "echo [%DATE% %TIME%] Relanzamiento disparado correctamente. >> \"%LOG_FILE%\"\r\n"
        "ping -n 4 127.0.0.1 >NUL\r\n"
        "rmdir /s /q \"%TMP_ROOT%\" >NUL 2>&1\r\n"
        "endlocal\r\n"
        "exit /b 0\r\n"
    )


def apply_release_update(download_url: str | None = None) -> dict:
    """
    Descarga, verifica e instala la actualización en segundo plano (solo en modo .exe empaquetado).
    Jamás modifica %APPDATA%\\EloForge (salvo escribir updater.log).
    """
    if not config.is_frozen():
        return {"ok": False, "error": "La auto-actualización en 1 clic solo aplica al ejecutable EloForge.exe."}

    install_dir = get_install_dir()
    if not _can_write_install_dir(install_dir):
        return {
            "ok": False,
            "error": "Sin permisos de escritura en la carpeta de instalación. Descarga el ZIP desde GitHub Releases.",
        }

    url = str(download_url or "").strip()
    if not url:
        chk = check_release_update(force=True)
        url = str(chk.get("download_url") or "").strip()

    if not is_valid_download_url(url):
        return {"ok": False, "error": "URL de actualización rechazada por seguridad (solo GitHub Releases oficial)."}

    temp_root = Path(tempfile.gettempdir()) / "EloForge_update"
    log_path = config.get_user_data_dir() / "updater.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        if temp_root.exists():
            shutil.rmtree(temp_root, ignore_errors=True)
        temp_root.mkdir(parents=True, exist_ok=True)
        zip_path = temp_root / "EloForge-update.zip"
        extract_dir = temp_root / "extracted"

        with requests.get(
            url,
            headers={"User-Agent": f"EloForge/{getattr(config, 'APP_VERSION', '1.0.7')}"},
            stream=True,
            timeout=60.0,
        ) as r:
            if r.status_code != 200:
                return {"ok": False, "error": f"Error al descargar la actualización (HTTP {r.status_code})."}
            with open(zip_path, "wb") as f:
                for chunk in r.iter_content(chunk_size=131072):
                    if chunk:
                        f.write(chunk)

        src_dir = validate_and_extract_update_zip(zip_path, extract_dir)
        bat_path = temp_root / "apply_update.bat"
        bat_content = build_apply_update_bat(os.getpid(), src_dir, install_dir, temp_root, log_path=log_path)
        bat_path.write_text(bat_content, encoding="utf-8")

        creationflags = 0
        if sys.platform == "win32":
            creationflags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        subprocess.Popen(
            ["cmd.exe", "/d", "/c", str(bat_path)],
            cwd=str(Path(tempfile.gettempdir())),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
            close_fds=True,
        )
        return {"ok": True, "message": "Actualización descargada y verificada. Reiniciando EloForge..."}
    except Exception as exc:
        try:
            import telemetry
            telemetry.report_error_async("updater", type(exc).__name__, str(exc))
        except Exception:
            pass
        return {"ok": False, "error": f"No se pudo preparar la actualización ({exc})."}
