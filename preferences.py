import json
import sys
from config import BASE_DIR

PREFERENCES_PATH = BASE_DIR / "coach_preferences.json"

DEFAULT_PREFERENCES: dict[str, bool | str] = {
    "micro_challenge": True,          # Micro-Reto de 1 sola misión en Fase 2
    "anti_tilt": True,                # Detector Anti-Tilt (muertes rápidas / racha derrotas)
    "auto_open_champ_select": True,   # Abrir navegador automáticamente al entrar a Champ Select (nunca en IN_GAME)
    "start_with_windows": False,      # Abrir EloForge al iniciar Windows (HKCU Run, solo cuando corre como .exe)
    "flash_key": "F",                 # Tecla preferida para Destello al aplicar Hechizos ("D" o "F")
}


def sync_windows_startup(enabled: bool) -> bool:
    """
    Gestiona HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run\\EloForge
    únicamente cuando corre como .exe empaquetado (frozen=True).
    """
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return False
    try:
        import winreg
        run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, "EloForge", 0, winreg.REG_SZ, f'"{sys.executable}"')
            else:
                try:
                    winreg.DeleteValue(key, "EloForge")
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def _coerce_pref(key: str, val):
    if key == "flash_key":
        v = str(val or "F").strip().upper()
        return "D" if v == "D" else "F"
    return bool(val)


def load_preferences() -> dict[str, bool | str]:
    """Carga preferencias locales ON/OFF del jugador (nunca se sobrescribe con GitHub)."""
    prefs = dict(DEFAULT_PREFERENCES)
    if PREFERENCES_PATH.exists():
        try:
            raw = json.loads(PREFERENCES_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in DEFAULT_PREFERENCES:
                    if k in raw:
                        prefs[k] = _coerce_pref(k, raw[k])
        except Exception:
            pass
    return prefs


def save_preferences(updates: dict) -> dict[str, bool | str]:
    """Actualiza y persiste las preferencias locales del jugador."""
    prefs = load_preferences()
    if isinstance(updates, dict):
        for k in DEFAULT_PREFERENCES:
            if k in updates:
                prefs[k] = _coerce_pref(k, updates[k])
    try:
        PREFERENCES_PATH.write_text(
            json.dumps(prefs, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass
    if isinstance(updates, dict) and "start_with_windows" in updates:
        sync_windows_startup(bool(prefs.get("start_with_windows", False)))
    return prefs
