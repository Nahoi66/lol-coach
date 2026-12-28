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
_tree_norm_to_id: dict[str, int] = {}
_rune_norm_to_id: dict[str, int] = {}
_tree_default_perks: dict[int, list[int]] = {}
_trees_by_id: dict[int, dict] = {}

SHARD_MATRIX_ROWS = [
    [
        {"id": 5008, "name": "Fuerza Adaptable", "icon": "https://ddragon.leagueoflegends.com/cdn/img/perk-images/StatMods/StatModsAdaptiveForceIcon.png"},
        {"id": 5005, "name": "Velocidad de Ataque", "icon": "https://ddragon.leagueoflegends.com/cdn/img/perk-images/StatMods/StatModsAttackSpeedIcon.png"},
        {"id": 5007, "name": "Velocidad de Habilidad", "icon": "https://ddragon.leagueoflegends.com/cdn/img/perk-images/StatMods/StatModsCDRScalingIcon.png"},
    ],
    [
        {"id": 5008, "name": "Fuerza Adaptable", "icon": "https://ddragon.leagueoflegends.com/cdn/img/perk-images/StatMods/StatModsAdaptiveForceIcon.png"},
        {"id": 5010, "name": "Velocidad de Movimiento", "icon": "https://ddragon.leagueoflegends.com/cdn/img/perk-images/StatMods/StatModsMovementSpeedIcon.png"},
        {"id": 5001, "name": "Vida Progresiva", "icon": "https://ddragon.leagueoflegends.com/cdn/img/perk-images/StatMods/StatModsHealthScalingIcon.png"},
    ],
    [
        {"id": 5011, "name": "Vida Fija", "icon": "https://ddragon.leagueoflegends.com/cdn/img/perk-images/StatMods/StatModsHealthPlusIcon.png"},
        {"id": 5013, "name": "Tenacidad", "icon": "https://ddragon.leagueoflegends.com/cdn/img/perk-images/StatMods/StatModsTenacityIcon.png"},
        {"id": 5001, "name": "Vida Progresiva", "icon": "https://ddragon.leagueoflegends.com/cdn/img/perk-images/StatMods/StatModsHealthScalingIcon.png"},
    ],
]

STAT_SHARD_IDS = {
    "velocidad de ataque": 5005,
    "fuerza adaptable": 5008,
    "velocidad de habilidad": 5007,
    "vida progresiva": 5001,
    "vida fija": 5011,
    "vida": 5011,
    "velocidad de movimiento": 5010,
    "tenacidad": 5013,
}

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
    "lluvia de cuchillas": "lluvia de espadas",
    "cometa arcano": "cometa arcano",
    "invocar a aery": "invocacion aery",
    "aery": "invocacion aery",
    "arrebato del cabalgatormentas": "arrebato del cabalgatormentas",
    "toque de la muerte ignea": "toque de la muerte ignea",
    "arcanista axiomatico": "arcanista axiomatico",
    "arcanista del axioma": "arcanista axiomatico",
    "centinela profundo": "centinela profundo",
    "golpe de escudo": "golpe de escudo",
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

    # 2) Runas (árboles, claves y menores: íconos + IDs oficiales para importar al cliente LCU)
    r_raw = read_json_cache(RUNES_ES_MX_PATH)
    _rune_norm_to_icon.clear()
    _tree_norm_to_id.clear()
    _rune_norm_to_id.clear()
    _tree_default_perks.clear()
    _trees_by_id.clear()
    if isinstance(r_raw, list):
        for tree in r_raw:
            tid = int(tree.get("id", 0) or 0)
            if tid:
                _trees_by_id[tid] = tree
            t_icon = str(tree.get("icon", "")).strip()
            for tk in (tree.get("name", ""), tree.get("key", "")):
                nk = _norm(tk)
                if nk:
                    if t_icon:
                        _rune_norm_to_icon[nk] = t_icon
                    if tid:
                        _tree_norm_to_id[nk] = tid
            defaults = []
            for slot in tree.get("slots", []) or []:
                runes_in_slot = slot.get("runes", []) or []
                if runes_in_slot and runes_in_slot[0].get("id"):
                    defaults.append(int(runes_in_slot[0]["id"]))
                for rune in runes_in_slot:
                    rid = int(rune.get("id", 0) or 0)
                    r_icon = str(rune.get("icon", "")).strip()
                    for rk in (rune.get("name", ""), rune.get("key", "")):
                        nk = _norm(rk)
                        if nk:
                            if r_icon:
                                _rune_norm_to_icon[nk] = r_icon
                            if rid:
                                _rune_norm_to_id[nk] = rid
            if tid and defaults:
                _tree_default_perks[tid] = defaults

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


def get_champion_splash(champ_name: str | None) -> str | None:
    if not champ_name or champ_name == "Sin elegir":
        return None
    if not _loaded:
        load_visual_icons()
    nk = _norm(champ_name)
    dd_id = _champ_norm_to_dd_id.get(nk)
    if not dd_id:
        compact = nk.replace(" ", "")
        for k, v in _champ_norm_to_dd_id.items():
            if k.replace(" ", "") == compact:
                dd_id = v
                break
    if not dd_id:
        return None
    return f"https://ddragon.leagueoflegends.com/cdn/img/champion/splash/{dd_id}_0.jpg"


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


_SPELL_ID_TO_KEY: dict[int, str] = {
    1: "SummonerBoost",
    3: "SummonerExhaust",
    4: "SummonerFlash",
    6: "SummonerHaste",
    7: "SummonerHeal",
    11: "SummonerSmite",
    12: "SummonerTeleport",
    14: "SummonerDot",
    21: "SummonerBarrier",
    32: "SummonerSnowball",
}
_rune_id_to_icon_cache: dict[int, str] = {}


def get_spell_icon_by_id(spell_id: int | str | None) -> str | None:
    try:
        sid = int(spell_id or 0)
    except Exception:
        return None
    key = _SPELL_ID_TO_KEY.get(sid)
    if not key:
        return None
    from item_data import get_ddragon_version
    ver = get_ddragon_version()
    return f"https://ddragon.leagueoflegends.com/cdn/{ver}/img/spell/{key}.png"


def get_rune_icon_by_id(rune_id: int | str | None) -> str | None:
    try:
        rid = int(rune_id or 0)
    except Exception:
        return None
    if rid <= 0:
        return None
    if not _rune_id_to_icon_cache:
        if not _loaded:
            load_visual_icons()
        for tree in _trees_by_id.values():
            tid = int(tree.get("id", 0) or 0)
            t_ico = str(tree.get("icon", "") or "").strip()
            if tid and t_ico:
                _rune_id_to_icon_cache[tid] = f"https://ddragon.leagueoflegends.com/cdn/img/{t_ico}"
            for sl in tree.get("slots", []) or []:
                for rn in sl.get("runes", []) or []:
                    rn_id = int(rn.get("id", 0) or 0)
                    rn_ico = str(rn.get("icon", "") or "").strip()
                    if rn_id and rn_ico:
                        _rune_id_to_icon_cache[rn_id] = f"https://ddragon.leagueoflegends.com/cdn/img/{rn_ico}"
    return _rune_id_to_icon_cache.get(rid)


def _resolve_rune_id(name: str | None) -> int | None:
    if not name:
        return None
    if not _loaded:
        load_visual_icons()
    nk = _norm(name)
    if nk in _rune_norm_to_id:
        return _rune_norm_to_id[nk]
    alias = RUNE_ALIASES.get(nk)
    if alias:
        ak = _norm(alias)
        if ak in _rune_norm_to_id:
            return _rune_norm_to_id[ak]
    for k, rid in _rune_norm_to_id.items():
        if len(nk) >= 5 and (nk in k or k in nk):
            return rid
    return None


def _resolve_tree_id(name: str | None) -> int | None:
    if not name:
        return None
    if not _loaded:
        load_visual_icons()
    nk = _norm(name)
    return _tree_norm_to_id.get(nk)


def _resolve_shard_id(name: str | None, fallback: int = 5008) -> int:
    nk = _norm(name or "")
    for k, sid in STAT_SHARD_IDS.items():
        if k in nk:
            return sid
    return fallback


def resolve_rune_page_ids(runes: dict) -> dict | None:
    """Convierte una recomendación de runas de advisor.py a los IDs oficiales de Riot para LCU."""
    if not isinstance(runes, dict):
        return None
    if not _loaded:
        load_visual_icons()

    primary_id = _resolve_tree_id(runes.get("primaria")) or 8000  # Precisión
    sub_id = _resolve_tree_id(runes.get("secundaria")) or 8300    # Inspiración
    if sub_id == primary_id:
        sub_id = 8300 if primary_id != 8300 else 8400

    p_defaults = _tree_default_perks.get(primary_id, [8008, 8009, 9104, 8014])
    s_defaults = _tree_default_perks.get(sub_id, [8351, 8304, 8345, 8347])

    keystone_id = _resolve_rune_id(runes.get("clave")) or p_defaults[0]
    p_minors = []
    for idx, rn in enumerate((runes.get("menores_primarias") or [])[:3]):
        rid = _resolve_rune_id(rn)
        if rid:
            p_minors.append(rid)
        elif idx + 1 < len(p_defaults):
            p_minors.append(p_defaults[idx + 1])
    while len(p_minors) < 3 and len(p_defaults) > len(p_minors) + 1:
        p_minors.append(p_defaults[len(p_minors) + 1])

    s_minors = []
    for idx, rn in enumerate((runes.get("menores_secundarias") or [])[:2]):
        rid = _resolve_rune_id(rn)
        if rid:
            s_minors.append(rid)
        elif idx + 1 < len(s_defaults):
            s_minors.append(s_defaults[idx + 1])
    while len(s_minors) < 2 and len(s_defaults) > len(s_minors) + 1:
        s_minors.append(s_defaults[len(s_minors) + 1])

    shard_names = list(runes.get("fragmentos") or [])
    shard_fallbacks = [5005, 5008, 5001]
    shards = [
        _resolve_shard_id(shard_names[i] if i < len(shard_names) else "", shard_fallbacks[i])
        for i in range(3)
    ]

    selected = [keystone_id] + p_minors[:3] + s_minors[:2] + shards[:3]
    return {
        "primaryStyleId": primary_id,
        "subStyleId": sub_id,
        "selectedPerkIds": selected,
    }


def build_visual_rune_matrix(runes: dict) -> dict | None:
    """Construye la matriz visual completa de Runas (todas las opciones, iluminando solo las elegidas)."""
    ids = resolve_rune_page_ids(runes)
    if not ids:
        return None
    p_id = ids["primaryStyleId"]
    s_id = ids["subStyleId"]
    sel = ids["selectedPerkIds"]
    p_active = set(sel[:4])
    s_active = set(sel[4:6])
    shard_picks = sel[6:9]

    def _pack_tree(tid: int, active_set: set[int], skip_keystone: bool = False) -> dict:
        t = _trees_by_id.get(tid, {})
        slots = t.get("slots", []) or []
        if skip_keystone:
            slots = slots[1:]
        rows = []
        for sl in slots:
            row = []
            for r in sl.get("runes", []) or []:
                rid = int(r.get("id", 0) or 0)
                icon_p = str(r.get("icon", "")).strip()
                row.append(
                    {
                        "id": rid,
                        "name": str(r.get("name", "")),
                        "icon": f"https://ddragon.leagueoflegends.com/cdn/img/{icon_p}" if icon_p else None,
                        "active": rid in active_set,
                    }
                )
            rows.append(row)
        t_icon = str(t.get("icon", "")).strip()
        return {
            "id": tid,
            "name": str(t.get("name", "")),
            "icon": f"https://ddragon.leagueoflegends.com/cdn/img/{t_icon}" if t_icon else None,
            "rows": rows,
        }

    shard_rows = []
    for r_idx, row in enumerate(SHARD_MATRIX_ROWS):
        picked = shard_picks[r_idx] if r_idx < len(shard_picks) else row[0]["id"]
        shard_rows.append([{**cell, "active": cell["id"] == picked} for cell in row])

    return {
        "primary": _pack_tree(p_id, p_active, skip_keystone=False),
        "secondary": _pack_tree(s_id, s_active, skip_keystone=True),
        "shards": shard_rows,
    }
