import json
from config import BASE_DIR

PREFERENCES_PATH = BASE_DIR / "coach_preferences.json"

DEFAULT_PREFERENCES: dict[str, bool] = {
    "power_spike_alerts": True,   # Alerta de Power Spike / Recall por oro real
    "level6_alerts": True,        # Alerta cuando una amenaza rival sube a nivel 6
    "macro_alerts": True,         # Alertas de Torre de Bot y Dragón 45s
    "micro_challenge": True,      # Micro-Reto de 1 sola misión en Fase 2
    "anti_tilt": True,            # Detector Anti-Tilt (muertes rápidas / racha derrotas)
}


def load_preferences() -> dict[str, bool]:
    """Carga preferencias locales ON/OFF del jugador (nunca se sobrescribe con GitHub)."""
    prefs = dict(DEFAULT_PREFERENCES)
    if PREFERENCES_PATH.exists():
        try:
            raw = json.loads(PREFERENCES_PATH.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                for k in DEFAULT_PREFERENCES:
                    if k in raw:
                        prefs[k] = bool(raw[k])
        except Exception:
            pass
    return prefs


def save_preferences(updates: dict) -> dict[str, bool]:
    """Actualiza y persiste las preferencias locales ON/OFF del jugador."""
    prefs = load_preferences()
    if isinstance(updates, dict):
        for k in DEFAULT_PREFERENCES:
            if k in updates:
                prefs[k] = bool(updates[k])
    try:
        PREFERENCES_PATH.write_text(
            json.dumps(prefs, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
    except Exception:
        pass
    return prefs
