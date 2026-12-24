"""
EloForge Desktop Launcher (System Tray + Instancia Única + Cierre Limpio)
Pensado para ejecutarse empaquetado con PyInstaller (console=False) sin ventanas negras.
"""

import logging
from logging.handlers import RotatingFileHandler
import os
import socket
import sys
import threading
import time
import webbrowser

from PIL import Image
import pystray
from werkzeug.serving import make_server

import config


def _setup_logging() -> logging.Logger:
    log_path = config.get_user_data_dir() / "eloforge.log"
    logger = logging.getLogger("eloforge.tray")
    logger.setLevel(logging.INFO)
    if not logger.handlers:
        handler = RotatingFileHandler(
            str(log_path), maxBytes=1_000_000, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        )
        logger.addHandler(handler)
    return logger


def _is_port_open(host: str, port: int, timeout: float = 0.35) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((host, port)) == 0
    except Exception:
        return False
    finally:
        try:
            s.close()
        except Exception:
            pass


def _load_tray_icon() -> Image.Image:
    ico_path = config.get_resource_path("coach.ico")
    if ico_path.exists():
        try:
            return Image.open(ico_path)
        except Exception:
            pass
    return Image.new("RGB", (64, 64), color=(83, 131, 232))


def main():
    logger = _setup_logging()
    local_url = f"http://127.0.0.1:{config.FLASK_PORT}"

    # 1) Control de instancia única: si el puerto 5000 ya responde, abrir navegador y salir
    if _is_port_open("127.0.0.1", config.FLASK_PORT):
        logger.info("Instancia existente detectada en puerto %s; abriendo navegador.", config.FLASK_PORT)
        webbrowser.open(local_url)
        sys.exit(0)

    logger.info("Iniciando EloForge (frozen=%s, data_dir=%s)", config.is_frozen(), config.get_user_data_dir())

    import app as app_mod

    app_mod.start_background_poller()
    server = make_server(config.FLASK_HOST, config.FLASK_PORT, app_mod.app, threaded=True)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()

    # Esperar brevemente a que escuche y abrir el navegador automáticamente
    for _ in range(20):
        if _is_port_open("127.0.0.1", config.FLASK_PORT, timeout=0.2):
            break
        time.sleep(0.15)
    webbrowser.open(local_url)
    logger.info("Servidor EloForge activo en %s (LAN %s:%s)", local_url, config.FLASK_HOST, config.FLASK_PORT)

    # Watcher opcional: abrir EloForge automáticamente al entrar a Champ Select (nunca en IN_GAME)
    def _watch_champ_select():
        from preferences import load_preferences
        last_phase = "IDLE"
        while True:
            time.sleep(2.0)
            try:
                with app_mod.state_lock:
                    cur_phase = str(app_mod.app_state.get("phase") or "IDLE")
                if cur_phase == "CHAMP_SELECT" and last_phase != "CHAMP_SELECT":
                    prefs = load_preferences()
                    if prefs.get("auto_open_champ_select", True):
                        logger.info("Champ Select detectado: abriendo EloForge automáticamente.")
                        webbrowser.open(local_url)
                last_phase = cur_phase
            except Exception:
                pass

    threading.Thread(target=_watch_champ_select, daemon=True).start()

    def _on_open(icon, item):
        webbrowser.open(local_url)

    def _on_qr(icon, item):
        webbrowser.open(f"{local_url}/?qr=1")

    def _on_open_data(icon, item):
        data_dir = config.get_user_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.startfile(str(data_dir))
        except Exception as exc:
            logger.warning("No se pudo abrir carpeta de datos: %s", exc)

    def _on_quit(icon, item):
        logger.info("Cerrando EloForge limpiamente desde System Tray...")
        try:
            icon.visible = False
            icon.stop()
        except Exception:
            pass
        try:
            server.shutdown()
        except Exception:
            pass
        os._exit(0)

    menu = pystray.Menu(
        pystray.MenuItem("Abrir EloForge", _on_open, default=True),
        pystray.MenuItem("Ver QR Celular (Wi-Fi)", _on_qr),
        pystray.MenuItem("Abrir carpeta de datos", _on_open_data),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Salir", _on_quit),
    )

    tray_icon = pystray.Icon(
        "EloForge",
        _load_tray_icon(),
        "EloForge — Coach de League of Legends",
        menu,
    )
    tray_icon.run()


if __name__ == "__main__":
    main()
