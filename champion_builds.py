"""
Acceso desacoplado a builds expertas, orden de habilidades, runas y ventanas de castigo.
Los datos viven en `meta_patch.json` (versionado por parche, descargable desde URL remota
con caché local y fallback automático al archivo empaquetado).
"""

from meta_loader import get_meta_section

_DEFAULT_SKILL_AND_RUNES: dict[str, dict] = {
    "Tirador AD": {"max": "Q > W > E", "lvl13": ["Q", "W", "E"], "tree": "Precisión", "key": "Cadencia Letal"},
    "Luchador AD": {"max": "Q > E > W", "lvl13": ["Q", "E", "W"], "tree": "Precisión", "key": "Conquistador"},
    "Asesino AD": {"max": "Q > E > W", "lvl13": ["Q", "W", "E"], "tree": "Dominación", "key": "Electrocutar"},
    "Mago AP": {"max": "Q > E > W", "lvl13": ["Q", "E", "W"], "tree": "Brujería", "key": "Cometa Arcano"},
    "Tanque": {"max": "Q > W > E", "lvl13": ["Q", "W", "E"], "tree": "Valor", "key": "Aliento del Agónico"},
    "Soporte": {"max": "E > W > Q", "lvl13": ["E", "Q", "W"], "tree": "Brujería", "key": "Invocar a Aery"},
}


def get_expert_profile(champ_name: str) -> dict | None:
    profiles = get_meta_section("expert_profiles", {})
    return profiles.get(champ_name)


# Alias de compatibilidad para módulos que importan el diccionario directamente
EXPERT_CHAMPION_PROFILES: dict[str, dict] = get_meta_section("expert_profiles", {})


def get_skill_and_runes(champ_name: str, archetype: str = "Tirador AD") -> dict:
    profiles = get_meta_section("skill_and_runes", {})
    if champ_name in profiles:
        return profiles[champ_name]
    return _DEFAULT_SKILL_AND_RUNES.get(archetype, _DEFAULT_SKILL_AND_RUNES["Tirador AD"])


def get_opponent_punish_window(opp_name: str | None) -> tuple[str, str] | None:
    if not opp_name:
        return None
    windows = get_meta_section("opponent_punish_windows", {})
    pair = windows.get(opp_name)
    if isinstance(pair, (list, tuple)) and len(pair) >= 2:
        return (str(pair[0]), str(pair[1]))
    return None
