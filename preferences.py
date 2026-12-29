import json
import sys
import uuid
from config import BASE_DIR

PREFERENCES_PATH = BASE_DIR / "coach_preferences.json"

VALID_THEMES: tuple[str, ...] = ("classic", "obsidian")

DEFAULT_PREFERENCES: dict[str, bool | str] = {
    "micro_challenge": True,          # Micro-Reto de 1 sola misión en Fase 2
    "anti_tilt": True,                # Detector Anti-Tilt (muertes rápidas / racha derrotas)
    "auto_open_champ_select": True,   # Abrir navegador automáticamente al entrar a Champ Select (nunca en IN_GAME)
    "auto_apply_on_lock": False,      # Opt-in: aplicar Runas/Hechizos/Item Set 1 vez automáticamente al fijar campeón
    "auto_apply_runes": True,         # Incluir Runas en Aplicar todo / Auto al fijar
    "auto_apply_spells": True,        # Incluir Hechizos en Aplicar todo / Auto al fijar
    "auto_apply_itemset": True,       # Incluir Item Set en Aplicar todo / Auto al fijar
    "start_with_windows": False,      # Abrir EloForge al iniciar Windows (HKCU Run, solo cuando corre como .exe)
    "flash_key": "F",                 # Tecla preferida para Destello al aplicar Hechizos ("D" o "F")
    "anonymous_diagnostics": True,    # Diagnósticos anónimos (versión y errores técnicos, sin Riot ID ni datos de partida)
    "theme": "obsidian",              # Tema visual por defecto para instalaciones nuevas ("obsidian" | "classic")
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
    if key == "theme":
        v = str(val or "classic").strip().lower()
        return v if v in VALID_THEMES else "classic"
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


def _is_valid_uuid4(val: str | None) -> bool:
    try:
        parsed = uuid.UUID(str(val or "").strip(), version=4)
        return str(parsed) == str(val or "").strip().lower()
    except Exception:
        return False


def get_or_create_install_id() -> str:
    """Devuelve un install_id UUID v4 anónimo persistido localmente en coach_preferences.json."""
    raw: dict = {}
    if PREFERENCES_PATH.exists():
        try:
            loaded = json.loads(PREFERENCES_PATH.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                raw = loaded
        except Exception:
            raw = {}
    existing = str(raw.get("install_id") or "").strip().lower()
    if _is_valid_uuid4(existing):
        return existing
    new_id = str(uuid.uuid4())
    raw["install_id"] = new_id
    for k, v in DEFAULT_PREFERENCES.items():
        raw.setdefault(k, v)
    try:
        PREFERENCES_PATH.write_text(
            json.dumps(raw, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass
    return new_id


def save_preferences(updates: dict) -> dict[str, bool | str]:
    """Actualiza y persiste las preferencias locales del jugador (conservando install_id anónimo)."""
    prefs = load_preferences()
    install_id = get_or_create_install_id()
    if isinstance(updates, dict):
        for k in DEFAULT_PREFERENCES:
            if k in updates:
                prefs[k] = _coerce_pref(k, updates[k])
    to_write = dict(prefs)
    to_write["install_id"] = install_id
    try:
        PREFERENCES_PATH.write_text(
            json.dumps(to_write, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass
    if isinstance(updates, dict) and "start_with_windows" in updates:
        sync_windows_startup(bool(prefs.get("start_with_windows", False)))
    return prefs
