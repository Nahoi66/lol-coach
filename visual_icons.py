"""
Resolvedor de íconos oficiales de Riot Data Dragon (Campeones, Runas, Hechizos y Fragmentos)
usando la caché local sincronizada en cache/es_MX/.
"""
import re
import unicodedata
from ddragon_sync import (
    CHAMPION_ES_MX_PATH,
    RUNES_ES_MX_PATH,
    read_json_cache,
    sync_ddragon,
)

_loaded = False
_version = "16.24.1"
_champ_norm_to_dd_id: dict[str, str] = {}
_rune_norm_to_icon: dict[str, str] = {}

SUMMONER_SPELL_KEYS = {
    "destello": "SummonerFlash",
    "flash": "SummonerFlash",
    "purificacion": "SummonerBoost",
    "cleanse": "SummonerBoost",
    "barrera": "SummonerBarrier",
    "barrier": "SummonerBarrier",
    "fantasmal": "SummonerHaste",
    "ghost": "SummonerHaste",
    "teletransporte": "SummonerTeleport",
    "teleport": "SummonerTeleport",
    "ignicion": "SummonerDot",
    "prender": "SummonerDot",
    "ignite": "SummonerDot",
    "extenuacion": "SummonerExhaust",
    "exhaust": "SummonerExhaust",
    "curar": "SummonerHeal",
    "curacion": "SummonerHeal",
    "heal": "SummonerHeal",
    "castigo": "SummonerSmite",
    "smite": "SummonerSmite",
    "marca": "SummonerSnowball",
}

STAT_SHARD_ICONS = {
    "velocidad de ataque": "perk-images/StatMods/StatModsAttackSpeedIcon.png",
    "fuerza adaptable": "perk-images/StatMods/StatModsAdaptiveForceIcon.png",
    "velocidad de habilidad": "perk-images/StatMods/StatModsCDRScalingIcon.png",
    "vida progresiva": "perk-images/StatMods/StatModsHealthScalingIcon.png",
    "vida fija": "perk-images/StatMods/StatModsHealthPlusIcon.png",
    "vida": "perk-images/StatMods/StatModsHealthPlusIcon.png",
    "velocidad de movimiento": "perk-images/StatMods/StatModsMovementSpeedIcon.png",
    "tenacidad": "perk-images/StatMods/StatModsTenacityIcon.png",
}

# Alias en español (es_ES / coloquiales) -> nombre oficial en es_MX/runesReforged.json
RUNE_ALIASES = {
    "revestimiento de huesos": "coraza osea",
    "revestimiento oseo": "coraza osea",
    "coraza osea": "coraza osea",
    "sobrecrecimiento": "crecimiento excesivo",
    "crecimiento excesivo": "crecimiento excesivo",
    "demoler": "demolicion",
    "demolicion": "demolicion",
    "corte": "corte",
    "derribado": "corte",
    "recuerdo siniestro": "recuerdos macabros",
    "recuerdos macabros": "recuerdos macabros",
    "ultimo esfuerzo": "la ultima batalla",
    "golpe de gracia": "golpe de gracia",
    "segundo aire": "segundo aire",
    "entrega de galletas": "entrega de galletas",
    "calzado magico": "calzado magico",
    "perspicacia cosmica": "perspicacia cosmica",
    "velocidad de aproximacion": "velocidad de aproximacion",
    "banda de mana": "anillo de flujo de mana",
    "anillo de flujo de mana": "anillo de flujo de mana",
    "trascendencia": "trascendencia",
    "quemadura": "quemadura",
    "presencia de mente": "concentracion profunda",
    "concentracion profunda": "concentracion profunda",
    "leyenda celeridad": "leyenda celeridad",
    "leyenda linaje": "leyenda linaje",
    "leyenda presteza": "leyenda celeridad",
    "electrocutar": "electrocutar",
    "cadencia letal": "cadencia letal",
    "pies veloces": "sobre la marcha",
    "sobre la marcha": "sobre la marcha",
    "ataque intensificado": "estrategia ofensiva",
    "estrategia ofensiva": "estrategia ofensiva",
    "conquistador": "conquistador",
    "cosecha oscura": "cosecha oscura",
    "lluvia de espadas": "lluvia de espadas",
    "cometa arcano": "cometa arcano",
    "invocar a aery": "invocacion aery",
    "aery": "invocacion aery",
    "fase veloz": "arrebato del cabalgatormentas",
    "aliento del agonio": "agarre del perpetuo",
    "aliento del agonia": "agarre del perpetuo",
    "agarre del perpetuo": "agarre del perpetuo",
    "replica": "replica",
    "guardian": "guardian",
    "aumento glacial": "aumento glacial",
    "primer golpe": "primer golpe",
    "libro de hechizos": "libro de hechizos abierto",
}


def _norm(text: str) -> str:
    if not text:
        return ""
    s = unicodedata.normalize("NFKD", str(text).strip().lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    return s


def load_visual_icons() -> str:
    global _loaded, _version
    _version = sync_ddragon()

    # 1) Campeones
    c_raw = read_json_cache(CHAMPION_ES_MX_PATH)
    c_data = c_raw.get("data", {}) if isinstance(c_raw, dict) else {}
    _champ_norm_to_dd_id.clear()
    for dd_id, info in c_data.items():
        cname = str(info.get("name", dd_id))
        for k in (dd_id, cname):
            nk = _norm(k)
            if nk:
                _champ_norm_to_dd_id[nk] = dd_id

    # 2) Runas (árboles, claves y menores)
    r_raw = read_json_cache(RUNES_ES_MX_PATH)
    _rune_norm_to_icon.clear()
    if isinstance(r_raw, list):
        for tree in r_raw:
            t_icon = str(tree.get("icon", "")).strip()
            for tk in (tree.get("name", ""), tree.get("key", "")):
                nk = _norm(tk)
                if nk and t_icon:
                    _rune_norm_to_icon[nk] = t_icon
            for slot in tree.get("slots", []) or []:
                for rune in slot.get("runes", []) or []:
                    r_icon = str(rune.get("icon", "")).strip()
                    for rk in (rune.get("name", ""), rune.get("key", "")):
                        nk = _norm(rk)
                        if nk and r_icon:
                            _rune_norm_to_icon[nk] = r_icon

    _loaded = True
    return _version


def get_champion_icon(champ_name: str | None) -> str | None:
    if not champ_name or champ_name == "Sin elegir":
        return None
    if not _loaded:
        load_visual_icons()
    nk = _norm(champ_name)
    dd_id = _champ_norm_to_dd_id.get(nk)
    if not dd_id:
        # fallback quitando espacios
        compact = nk.replace(" ", "")
        for k, v in _champ_norm_to_dd_id.items():
            if k.replace(" ", "") == compact:
                dd_id = v
                break
    if not dd_id:
        return None
    return f"https://ddragon.leagueoflegends.com/cdn/{_version}/img/champion/{dd_id}.png"


def get_summoner_icons(hechizo_str: str | None) -> list[dict]:
    if not hechizo_str:
        return []
    if not _loaded:
        load_visual_icons()
    parts = [p.strip() for p in re.split(r"\+|/", str(hechizo_str)) if p.strip()]
    out = []
    for p in parts[:2]:
        nk = _norm(p)
        spell_key = SUMMONER_SPELL_KEYS.get(nk)
        if not spell_key:
            for k, sk in SUMMONER_SPELL_KEYS.items():
                if k in nk:
                    spell_key = sk
                    break
        icon = (
            f"https://ddragon.leagueoflegends.com/cdn/{_version}/img/spell/{spell_key}.png"
            if spell_key
            else None
        )
        out.append({"name": p, "icon": icon})
    return out


def get_rune_icon(rune_name: str | None) -> str | None:
    if not rune_name:
        return None
    if not _loaded:
        load_visual_icons()
    nk = _norm(rune_name)
    if nk in _rune_norm_to_icon:
        return f"https://ddragon.leagueoflegends.com/cdn/img/{_rune_norm_to_icon[nk]}"
    alias = RUNE_ALIASES.get(nk)
    if alias:
        ak = _norm(alias)
        if ak in _rune_norm_to_icon:
            return f"https://ddragon.leagueoflegends.com/cdn/img/{_rune_norm_to_icon[ak]}"
    # Coincidencia parcial segura
    for k, icon_path in _rune_norm_to_icon.items():
        if len(nk) >= 5 and (nk in k or k in nk):
            return f"https://ddragon.leagueoflegends.com/cdn/img/{icon_path}"
    return None


def get_shard_icon(shard_name: str | None) -> str | None:
    if not shard_name:
        return None
    nk = _norm(shard_name)
    for k, path in STAT_SHARD_ICONS.items():
        if k in nk:
            return f"https://ddragon.leagueoflegends.com/cdn/img/{path}"
    return None
