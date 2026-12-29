import re
import unicodedata
from ddragon_sync import (
    ITEM_EN_US_PATH,
    ITEM_ES_MX_PATH,
    read_json_cache,
    sync_ddragon,
)

_version: str = "16.24.1"
_loaded = False

# Índices estrictos por mapa ("11" = Grieta del Invocador, "12" = ARAM/KIWI)
_map_id_to_es_mx: dict[str, dict[str, str]] = {"11": {}, "12": {}}
_map_id_to_en_us: dict[str, dict[str, str]] = {"11": {}, "12": {}}
_map_name_to_id: dict[str, dict[str, str]] = {"11": {}, "12": {}}
_map_item_meta: dict[str, dict[str, dict]] = {"11": {}, "12": {}}

# Alias de nombres comunes (es_ES / coloquiales) -> nombre oficial en_US
COMMON_ALIASES_TO_EN = {
    "grebas glotonas": "gluttonous greaves",
    "botas de succion": "gluttonous greaves",
    "hexoptica c44": "hexoptics c44",
    "hexoptics c44": "hexoptics c44",
    "filo de la tormenta": "stormrazor",
    "stormrazor": "stormrazor",
    "grebas de berserker": "berserker's greaves",
    "grebas del berserker": "berserker's greaves",
    "botas de mercurio": "mercury's treads",
    "punteras de acero revestidas": "plated steelcaps",
    "botas blindadas": "plated steelcaps",
    "botas de hechicero": "sorcerer's shoes",
    "botas de rapidez": "boots of swiftness",
    "botas jonias de la lucidez": "ionian boots of lucidity",
    "verdugo de krakens": "kraken slayer",
    "matakrakens": "kraken slayer",
    "bailarin espectral": "phantom dancer",
    "huracan de runaan": "runaan's hurricane",
    "filo infinito": "infinity edge",
    "filo del infinito": "infinity edge",
    "la recaudadora": "the collector",
    "recaudador": "the collector",
    "el coleccionista": "the collector",
    "recordatorio letal": "mortal reminder",
    "recordatorio mortal": "mortal reminder",
    "recuerdos de lord dominik": "lord dominik's regards",
    "sanguinaria": "bloodthirster",
    "la sanguinaria": "bloodthirster",
    "cimitarra mercurial": "mercurial scimitar",
    "fauces de malmortius": "maw of malmortius",
    "angel guardian": "guardian angel",
    "espada del rey arruinado": "blade of the ruined king",
    "espadafuria de guinsoo": "guinsoo's rageblade",
    "final del ingenio": "wit's end",
    "terminus": "terminus",
    "arcoescudo inmortal": "immortal shieldbow",
    "arcoscudo inmortal": "immortal shieldbow",
    "baile de la muerte": "death's dance",
    "danza de la muerte": "death's dance",
    "cuchilla rauda de navori": "navori flickerblade",
    "flechas de yun tal": "yun tal wildarrows",
    "flechas salvajes de yun tal": "yun tal wildarrows",
    "cielo desgarrado": "sundered sky",
    "cuchilla oscura": "black cleaver",
    "lanza de shojin": "spear of shojin",
    "guantelete de sterak": "sterak's gage",
    "sierraespada quimopunk": "chempunk chainsword",
    "espada fantasma de youmuu": "youmuu's ghostblade",
    "oportunidad": "opportunity",
    "rencor de serylda": "serylda's grudge",
    "filo de la noche": "edge of night",
    "eclipse": "eclipse",
    "manamune": "manamune",
    "muramana": "manamune",
    "fuerza de la trinidad": "trinity force",
    "trinidad": "trinity force",
    "saqueador de esencias": "essence reaver",
    "cañon de fuego rapido": "rapid firecannon",
    "canon de fuego rapido": "rapid firecannon",
    "hidra voraz": "ravenous hydra",
    "hidra profana": "profane hydra",
    "arrogancia": "hubris",
    "companero de luden": "luden's echo",
    "luden's companion": "luden's echo",
    "eco de luden": "luden's echo",
    "llamasombria": "shadowflame",
    "reloj de arena de zhonya": "zhonya's hourglass",
    "zhonya": "zhonya's hourglass",
    "sombrero mortifero de rabadon": "rabadon's deathcap",
    "sombrero de rabadon": "rabadon's deathcap",
    "morellonomicon": "morellonomicon",
    "baculo del vacio": "void staff",
    "flor de la cripta": "cryptbloom",
    "velo de la banshee": "banshee's veil",
    "cinturon cohete hextech": "hextech rocketbelt",
    "antorcha de fuego negro": "blackfire torch",
    "maldad": "malignance",
    "tormento de liandry": "liandry's torment",
    "agrietador": "riftmaker",
    "diente de nashor": "nashor's tooth",
    "perdicion del liche": "lich bane",
    "oleada tormentosa": "stormsurge",
    "relicario de los solari de hierro": "locket of the iron solari",
    "relicario de los solari": "locket of the iron solari",
    "promesa del caballero": "knight's vow",
    "malla de espinas": "thornmail",
    "cota de espinas": "thornmail",
    "rookern kaenico": "kaenic rookern",
    "convergencia de zeke": "zeke's convergence",
    "presagio de randuin": "randuin's omen",
    "corazon de hielo": "frozen heart",
    "egida de fuego solar": "sunfire aegis",
    "jak'sho, el proteico": "jak'sho, the protean",
    "fuerza de la naturaleza": "force of nature",
    "armadura de warmog": "warmog's armor",
    "rostro espiritual": "spirit visage",
    "renovador de piedra lunar": "moonstone renewer",
    "redencion": "redemption",
    "baculo de agua fluyente": "staff of flowing water",
    "incensario ardiente": "ardent censer",
    "pebetero ardiente": "ardent censer",
    "bendicion de mikael": "mikael's blessing",
    "piedra de vision vigilante": "vigilant wardstone",
}

# Reemplazos garantizados por arquetipo si un ítem fue eliminado o no existe en ese mapa (ej. ARAM)
ARCHETYPE_SAFE_FALLBACKS = {
    "Tirador AD": ["Infinity Edge", "Bloodthirster", "Phantom Dancer", "Mortal Reminder", "Rapid Firecannon", "Runaan's Hurricane", "Blade of the Ruined King", "Wit's End", "Terminus", "Guardian Angel", "Maw of Malmortius"],
    "Luchador AD": ["Black Cleaver", "Sterak's Gage", "Death's Dance", "Sundered Sky", "Spear of Shojin", "Eclipse"],
    "Asesino AD": ["Youmuu's Ghostblade", "Edge of Night", "Serylda's Grudge", "Opportunity", "Hubris", "The Collector"],
    "Mago AP": ["Shadowflame", "Zhonya's Hourglass", "Rabadon's Deathcap", "Void Staff", "Morellonomicon", "Banshee's Veil"],
    "Tanque": ["Thornmail", "Frozen Heart", "Kaenic Rookern", "Jak'Sho, The Protean", "Force of Nature", "Randuin's Omen", "Warmog's Armor"],
    "Soporte": ["Redemption", "Moonstone Renewer", "Locket of the Iron Solari", "Knight's Vow", "Ardent Censer", "Staff of Flowing Water"],
}

# Reemplazos estrictamente DEFENSIVOS para el 5º slot (ej. cuando Ángel Guardián no existe en ARAM)
ARCHETYPE_DEFENSIVE_FALLBACKS = {
    "Tirador AD": ["Immortal Shieldbow", "Maw of Malmortius", "Mercurial Scimitar", "Bloodthirster", "Death's Dance", "Guardian Angel", "Wit's End", "Terminus"],
    "Luchador AD": ["Sterak's Gage", "Death's Dance", "Maw of Malmortius", "Spirit Visage", "Randuin's Omen", "Guardian Angel"],
    "Asesino AD": ["Edge of Night", "Maw of Malmortius", "Death's Dance", "Sterak's Gage", "Guardian Angel"],
    "Mago AP": ["Zhonya's Hourglass", "Banshee's Veil", "Cosmic Drive", "Rylai's Crystal Scepter", "Morellonomicon"],
    "Tanque": ["Jak'Sho, The Protean", "Kaenic Rookern", "Force of Nature", "Randuin's Omen", "Warmog's Armor", "Spirit Visage"],
    "Soporte": ["Mikael's Blessing", "Locket of the Iron Solari", "Redemption", "Knight's Vow", "Zhonya's Hourglass"],
}


def _norm(text: str) -> str:
    if not text:
        return ""
    s = unicodedata.normalize("NFKD", text.strip().lower())
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", s)


def _is_valid_store_item_for_map(item_id: str, item_obj: dict, map_id: str) -> bool:
    """Filtro estricto: solo ítems comprables, vigentes en tienda y válidos en ese mapa."""
    if not item_id.isdigit():
        return False
    iid = int(item_id)
    if iid >= 10000 or (7000 <= iid < 7100):
        return False
    if item_obj.get("requiredChampion") or item_obj.get("inStore") is False:
        return False
    gold = item_obj.get("gold", {})
    if not gold.get("purchasable", False):
        return False
    maps = item_obj.get("maps", {})
    return bool(maps.get(map_id, False))


def load_ddragon_items() -> str:
    """Carga es_MX/item.json y en_US/item.json desde la caché sincronizada del parche actual."""
    global _version, _loaded
    _version = sync_ddragon()
    es_raw = read_json_cache(ITEM_ES_MX_PATH)
    en_raw = read_json_cache(ITEM_EN_US_PATH)
    es_items = es_raw.get("data", {}) if isinstance(es_raw, dict) else {}
    en_items = en_raw.get("data", {}) if isinstance(en_raw, dict) else {}

    for map_id in ("11", "12"):
        _map_id_to_es_mx[map_id] = {}
        _map_id_to_en_us[map_id] = {}
        _map_name_to_id[map_id] = {}
        _map_item_meta[map_id] = {}

        valid_ids = [
            iid for iid, obj in es_items.items() if _is_valid_store_item_for_map(iid, obj, map_id)
        ]
        valid_ids.sort(key=lambda x: int(x))

        for iid in valid_ids:
            obj = es_items[iid]
            es_name = str(obj.get("name", "")).strip()
            en_name = str(en_items.get(iid, {}).get("name", "")).strip()
            if not es_name:
                continue
            _map_id_to_es_mx[map_id][iid] = es_name
            _map_id_to_en_us[map_id][iid] = en_name or es_name
            _map_item_meta[map_id][iid] = {
                "tags": list(obj.get("tags", [])),
                "total_gold": int(obj.get("gold", {}).get("total", 0)),
                "base_gold": int(obj.get("gold", {}).get("base", 0)),
                "en_name": en_name or es_name,
                "es_name": es_name,
                "into": list(obj.get("into", []) or []),
                "from": [str(x) for x in (obj.get("from", []) or [])],
                "crit_chance": float((obj.get("stats") or {}).get("FlatCritChanceMod", 0.0) or 0.0),
                "mana_pool": float((obj.get("stats") or {}).get("FlatMPPoolMod", 0.0) or 0.0),
            }
            for candidate in (es_name, en_name):
                nk = _norm(candidate)
                if nk and nk not in _map_name_to_id[map_id]:
                    _map_name_to_id[map_id][nk] = iid

    _loaded = True
    return _version


def get_ddragon_version() -> str:
    if not _loaded:
        load_ddragon_items()
    return _version


_FALLBACK_CRIT_ITEM_IDS: set[str] = {
    "2512", "2523", "3031", "3032", "3033", "3036",
    "3046", "3085", "3094", "3095", "3508", "6673", "6675", "6676",
}


def get_crit_item_ids(map_id: str = "11") -> set[str]:
    """
    Devuelve dinámicamente todos los ítems completos con probabilidad de golpe crítico
    (stats.FlatCritChanceMod > 0) desde el caché local de Data Dragon del parche vigente.
    """
    if not _loaded:
        load_ddragon_items()
    meta_map = _map_item_meta.get(map_id) or _map_item_meta.get("11") or {}
    dynamic_ids = {
        iid
        for iid, meta in meta_map.items()
        if float(meta.get("crit_chance") or 0.0) > 0.0 and not meta.get("into")
    }
    return dynamic_ids | _FALLBACK_CRIT_ITEM_IDS


def get_mana_item_ids(map_id: str = "11") -> set[str]:
    """
    Devuelve dinámicamente todos los ítems con Maná (stats.FlatMPPoolMod > 0)
    desde el caché local de Data Dragon del parche vigente.
    """
    if not _loaded:
        load_ddragon_items()
    meta_map = _map_item_meta.get(map_id) or _map_item_meta.get("11") or {}
    return {
        iid
        for iid, meta in meta_map.items()
        if float(meta.get("mana_pool") or 0.0) > 0.0
    } | {"3070", "3004", "3042", "3802", "6655", "3003", "3040", "6657", "2503", "3118", "3110", "3119", "3121"}


def map_id_for_mode(game_mode: str) -> str:
    return "11" if (game_mode or "CLASSIC").upper() == "CLASSIC" else "12"


def get_item_icon_url(item_id: str | None) -> str | None:
    if item_id is None:
        return None
    sid = str(item_id).strip()
    if not sid or not sid.isdigit() or int(sid) <= 0:
        return None
    return f"https://ddragon.leagueoflegends.com/cdn/{_version}/img/item/{sid}.png"


_tooltips_meta_cache: dict | None = None


def _strip_ddragon_html(raw: str, max_len: int = 210) -> str:
    if not raw:
        return ""
    # Convertir saltos de Data Dragon en separadores limpios
    txt = re.sub(r"<br\s*/?>", " · ", str(raw), flags=re.I)
    txt = re.sub(r"</?(stats|mainText|attention|passive|active|rarityMythic|rarityLegendary|status|rules|li|p)[^>]*>", " ", txt, flags=re.I)
    txt = re.sub(r"<[^>]+>", "", txt)
    txt = re.sub(r"\s*·\s*(·\s*)+", " · ", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" ·")
    if len(txt) > max_len:
        txt = txt[: max_len - 1].rstrip(" ·,;") + "…"
    return txt


def get_tooltips_meta() -> dict:
    """
    Construye un mapa ligero de tooltips (ítems, hechizos y runas en es_MX)
    leyendo 100% desde la caché local de Data Dragon (cero llamadas externas).
    """
    global _tooltips_meta_cache
    if _tooltips_meta_cache is not None:
        return _tooltips_meta_cache
    if not _loaded:
        load_ddragon_items()

    from ddragon_sync import RUNES_ES_MX_PATH

    items_out: dict[str, dict] = {}
    es_raw = read_json_cache(ITEM_ES_MX_PATH)
    es_items = es_raw.get("data", {}) if isinstance(es_raw, dict) else {}
    for iid, obj in es_items.items():
        if not str(iid).isdigit() or int(iid) <= 0:
            continue
        name = str(obj.get("name", "")).strip()
        if not name:
            continue
        gold = int((obj.get("gold") or {}).get("total", 0) or 0)
        plain = str(obj.get("plaintext", "") or "").strip()
        desc_clean = _strip_ddragon_html(obj.get("description", ""), max_len=200)
        summary = desc_clean or plain
        items_out[str(iid)] = {"n": name, "g": gold, "d": summary}

    spells_out: dict[str, dict] = {
        "SummonerFlash": {"n": "Destello", "d": "Teletransporta a tu campeón una corta distancia hacia el cursor."},
        "SummonerHeal": {"n": "Curación", "d": "Restaura vida a tu campeón y a un aliado cercano y otorga velocidad de movimiento breve."},
        "SummonerBarrier": {"n": "Barrera", "d": "Otorga un escudo temporal que absorbe daño explosivo durante 2.5 segundos."},
        "SummonerBoost": {"n": "Purificación", "d": "Elimina todos los efectos de inmovilización y desventajas de hechizos de invocador (excepto supresión)."},
        "SummonerExhaust": {"n": "Extenuación", "d": "Ralentiza a un campeón enemigo y reduce el daño que inflige durante 3 segundos."},
        "SummonerDot": {"n": "Ignición", "d": "Inflige daño verdadero prolongado a un enemigo y aplica Heridas Graves (40%)."},
        "SummonerHaste": {"n": "Fantasmal", "d": "Otorga velocidad de movimiento adicional y permite atravesar unidades durante 10 segundos."},
        "SummonerSmite": {"n": "Castigo", "d": "Inflige daño verdadero masivo a monstruos épicos, monstruos grandes y súbditos."},
        "SummonerTeleport": {"n": "Teletransportación", "d": "Canaliza y teletransporta a tu campeón a una torre, súbdito o centinela aliado."},
        "SummonerMana": {"n": "Claridad", "d": "Restaura maná a tu campeón y a los aliados cercanos (ARAM)."},
        "SummonerSnowball": {"n": "Marca (Bola de Nieve)", "d": "Lanza una bola de nieve en línea recta; si impacta, puedes reactivar para lanzarte al objetivo (ARAM)."},
    }

    runes_out: dict[str, dict] = {}
    rn_raw = read_json_cache(RUNES_ES_MX_PATH)
    if isinstance(rn_raw, list):
        for tree in rn_raw:
            t_name = str(tree.get("name", "")).strip()
            t_icon = str(tree.get("icon", "")).strip()
            if t_name:
                runes_out[t_name.lower()] = {"n": t_name, "d": f"Rama de runas {t_name}."}
                if t_icon:
                    runes_out[t_icon.lower()] = {"n": t_name, "d": f"Rama secundaria: {t_name}."}
            for slot in tree.get("slots", []) or []:
                for r in slot.get("runes", []) or []:
                    r_name = str(r.get("name", "")).strip()
                    r_desc = _strip_ddragon_html(r.get("shortDesc") or r.get("longDesc") or "", max_len=175)
                    r_icon = str(r.get("icon", "")).strip()
                    if r_name:
                        entry = {"n": r_name, "d": r_desc}
                        runes_out[r_name.lower()] = entry
                        if r_icon:
                            runes_out[r_icon.lower()] = entry

    _tooltips_meta_cache = {
        "version": _version,
        "items": items_out,
        "spells": spells_out,
        "runes": runes_out,
    }
    return _tooltips_meta_cache


def get_item_components(item_id: str | None, map_id: str = "11", owned_ids: list[str] | set[str] | None = None) -> dict | None:
    """Devuelve la receta oficial de Data Dragon (sub-orden por mayor costo de oro) y marca qué componentes ya posees."""
    if not item_id:
        return None
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    meta = _map_item_meta[m].get(str(item_id))
    if not meta:
        return None
    from_ids = meta.get("from") or []
    if not from_ids:
        return None

    owned_bag = [str(x).strip() for x in (owned_ids or []) if str(x).strip()]
    comps = []
    for cid in from_ids:
        cmeta = _map_item_meta[m].get(str(cid))
        if not cmeta:
            continue
        is_owned = False
        if str(cid) in owned_bag:
            is_owned = True
            owned_bag.remove(str(cid))
        comps.append(
            {
                "id": str(cid),
                "name": cmeta["es_name"],
                "icon": get_item_icon_url(str(cid)),
                "gold": int(cmeta.get("total_gold", 0) or 0),
                "owned": is_owned,
            }
        )
    if not comps:
        return None
    comps.sort(key=lambda x: (-x["gold"], x["name"]))
    return {
        "components": comps,
        "combine_gold": int(meta.get("base_gold", 0) or 0),
        "total_gold": int(meta.get("total_gold", 0) or 0),
    }


def compute_affordable_buy_plan(
    item_id: str | None,
    current_gold: int,
    map_id: str = "11",
    owned_ids: list[str] | set[str] | None = None,
) -> dict | None:
    """
    Calcula con la receta oficial de Data Dragon todos los componentes pendientes que alcanzan
    con el oro actual (respetando componentes ya en inventario) + el oro faltante para completar el ítem.
    """
    rec = get_item_components(item_id, map_id=map_id, owned_ids=owned_ids)
    if not rec:
        return None
    gold_now = max(0, int(current_gold or 0))
    pending = [c for c in rec["components"] if not c.get("owned")]
    combine_gold = int(rec.get("combine_gold", 0) or 0)
    remaining_total = sum(int(c.get("gold", 0) or 0) for c in pending) + combine_gold
    can_complete_full = remaining_total > 0 and gold_now >= remaining_total
    missing_gold = max(0, remaining_total - gold_now)

    affordable_now = []
    budget = gold_now
    if not can_complete_full:
        for c in pending:
            cg = int(c.get("gold", 0) or 0)
            if cg > 0 and cg <= budget:
                affordable_now.append(
                    {
                        "id": c["id"],
                        "name": c["name"],
                        "icon": c["icon"],
                        "gold": cg,
                    }
                )
                budget -= cg

    return {
        "can_complete_full": can_complete_full,
        "remaining_total": remaining_total,
        "missing_gold": missing_gold,
        "affordable_now": affordable_now,
        "spend_now": sum(x["gold"] for x in affordable_now),
    }


def get_item_total_gold(item_id: str | None, map_id: str = "11") -> int:
    """Devuelve el precio total en oro del ítem en Data Dragon para el mapa indicado."""
    if not item_id:
        return 0
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    meta = _map_item_meta.get(m, {}).get(str(item_id).strip(), {})
    return int(meta.get("total_gold", 0) or 0)


def _find_item_id_for_map(raw_name: str, map_id: str) -> str | None:
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    id_to_es = _map_id_to_es_mx[m]
    name_to_id = _map_name_to_id[m]

    cleaned = str(raw_name or "").strip()
    if not cleaned:
        return None

    if cleaned.isdigit() and cleaned in id_to_es:
        return cleaned

    primary = cleaned.split("/")[0].strip()
    nk = _norm(primary)

    if nk in name_to_id:
        return name_to_id[nk]

    if nk in COMMON_ALIASES_TO_EN:
        en_target = COMMON_ALIASES_TO_EN[nk]
        if en_target in name_to_id:
            return name_to_id[en_target]

    if len(nk) >= 5:
        for known_name, iid in name_to_id.items():
            if nk == known_name or (len(known_name) >= 5 and (nk in known_name or known_name in nk)):
                return iid

    return None


def resolve_item(
    raw_value: str,
    fallback_value: str | None = None,
    map_id: str = "11",
    archetype: str = "Tirador AD",
    is_boots: bool = False,
    is_defensive: bool = False,
    exclude_ids: set[str] | None = None,
) -> dict:
    """
    Valida y resuelve un ítem ESTRICTAMENTE contra la tienda vigente del parche y mapa actual.
    Evita duplicados (exclude_ids), rechaza botas básicas (1001) en el slot Botas,
    y usa reemplazos coherentes defensivos en el 5º slot (ej. ARAM sin Ángel Guardián).
    """
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    id_to_es = _map_id_to_es_mx[m]
    excluded = set(exclude_ids or set())

    raw_str = str(raw_value or "").strip()
    tag = ""
    base = raw_str
    match = re.match(r"^(.*?)\s*\(([^)]+)\)\s*$", raw_str)
    if match:
        base = match.group(1).strip()
        tag = match.group(2).strip()

    iid = _find_item_id_for_map(base, m)
    replaced = False

    def _is_basic_boots(item_id: str | None) -> bool:
        if not item_id:
            return False
        if item_id == "1001":
            return True
        meta = _map_item_meta[m].get(item_id)
        return bool(meta and "Boots" in meta.get("tags", []) and meta.get("total_gold", 0) < 900)

    def _is_rejected(item_id: str | None) -> bool:
        if not item_id or item_id in excluded:
            return True
        if is_boots and _is_basic_boots(item_id):
            return True
        return False

    if _is_rejected(iid):
        iid = None

    if not iid and fallback_value:
        fb_str = str(fallback_value).strip()
        fb_tag = ""
        fb_base = fb_str
        fb_m = re.match(r"^(.*?)\s*\(([^)]+)\)\s*$", fb_str)
        if fb_m:
            fb_base = fb_m.group(1).strip()
            fb_tag = fb_m.group(2).strip()
        cand_fb = _find_item_id_for_map(fb_base, m)
        if not _is_rejected(cand_fb):
            iid = cand_fb
            tag = fb_tag
            replaced = True

    if not iid:
        tag = ""
        if is_boots:
            candidates = [
                "Gluttonous Greaves",
                "Berserker's Greaves",
                "Mercury's Treads",
                "Plated Steelcaps",
                "Sorcerer's Shoes",
                "Ionian Boots of Lucidity",
                "Boots of Swiftness",
            ]
        elif is_defensive:
            candidates = ARCHETYPE_DEFENSIVE_FALLBACKS.get(
                archetype, ARCHETYPE_DEFENSIVE_FALLBACKS["Tirador AD"]
            )
        else:
            candidates = ARCHETYPE_SAFE_FALLBACKS.get(
                archetype, ARCHETYPE_SAFE_FALLBACKS["Tirador AD"]
            )
        for cand in candidates:
            cand_id = _find_item_id_for_map(cand, m)
            if not _is_rejected(cand_id):
                iid = cand_id
                replaced = True
                break

    if iid and iid in id_to_es:
        official_name = id_to_es[iid]
        return {
            "id": iid,
            "name": official_name,
            "tag": tag,
            "display": f"{official_name} ({tag})" if tag else official_name,
            "icon": get_item_icon_url(iid),
            "valid": True,
            "replaced": replaced,
        }

    return {
        "id": None,
        "name": base or raw_str,
        "tag": tag,
        "display": raw_str,
        "icon": None,
        "valid": False,
        "replaced": False,
    }


def get_valid_items_for_archetype(archetype: str, map_id: str = "11", limit: int = 38) -> list[str]:
    """
    Devuelve nombres oficiales (en_US) de ítems legendarios y botas VIGENTES del parche/mapa actual
    para esa clase, para pasarlos en el prompt de Gemini y evitar ítems eliminados.
    """
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    meta_map = _map_item_meta[m]

    wanted_tags_by_arch = {
        "Tirador AD": {"CriticalStrike", "AttackSpeed", "Damage", "LifeSteal", "ArmorPenetration"},
        "Luchador AD": {"Damage", "Health", "Armor", "SpellBlock", "AbilityHaste"},
        "Asesino AD": {"Damage", "ArmorPenetration", "AbilityHaste"},
        "Mago AP": {"SpellDamage", "MagicPenetration", "Mana", "AbilityHaste"},
        "Tanque": {"Health", "Armor", "SpellBlock"},
        "Soporte": {"ManaRegen", "HealthRegen", "AbilityHaste", "Aura"},
    }
    wanted = wanted_tags_by_arch.get(archetype, {"Damage", "Health"})

    boots_list = []
    legendary_list = []
    for iid, info in meta_map.items():
        tags = set(info["tags"])
        gold = info["total_gold"]
        name = info["en_name"]
        if "Boots" in tags and iid != "1001" and gold >= 900:
            boots_list.append(name)
        elif gold >= 2100 and (tags & wanted):
            legendary_list.append(name)

    # Quitar duplicados manteniendo orden
    combined = list(dict.fromkeys(boots_list[:6] + legendary_list[:limit]))
    return combined


def count_completed_items(item_ids: list[str] | set[str], map_id: str = "11") -> int:
    """Cuenta cuántos ítems completos (legendarios, sin contar botas) tiene el jugador."""
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    meta_map = _map_item_meta[m]
    count = 0
    for raw_id in (item_ids or []):
        iid = str(raw_id).strip()
        info = meta_map.get(iid)
        if not info:
            continue
        if "Boots" in info.get("tags", []):
            continue
        if info.get("total_gold", 0) >= 2100:
            count += 1
    return count


def get_owned_completed_item_ids(item_ids: list[str] | set[str], map_id: str = "11") -> list[str]:
    """Devuelve los itemIDs de ítems legendarios completos (>= 2100g, sin botas) que ya compró el jugador."""
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    meta_map = _map_item_meta[m]
    owned = []
    for raw_id in (item_ids or []):
        iid = str(raw_id).strip()
        info = meta_map.get(iid)
        if not info:
            continue
        if "Boots" in info.get("tags", []):
            continue
        if info.get("total_gold", 0) >= 2100 and iid not in owned:
            owned.append(iid)
    return owned


def get_owned_tier2_boot_id(item_ids: list[str] | set[str], map_id: str = "11") -> str | None:
    """Devuelve el itemID si el jugador ya compró unas Botas Tier 2."""
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    meta_map = _map_item_meta[m]
    for raw_id in (item_ids or []):
        iid = str(raw_id).strip()
        info = meta_map.get(iid)
        if info and "Boots" in info.get("tags", []) and iid != "1001" and info.get("total_gold", 0) >= 900:
            return iid
    return None


def translate_english_item_names_in_text(text: str, map_id: str = "11") -> str:
    """Reemplaza cualquier nombre de ítem en inglés dentro de un texto por su nombre oficial es_MX (LAS)."""
    if not text:
        return text
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    meta_map = _map_item_meta[m]

    # Ordenar por longitud descendente para evitar reemplazos parciales
    pairs = []
    for info in meta_map.values():
        en = info.get("en_name", "")
        es = info.get("es_name", "")
        if en and es and len(en) >= 6 and en.lower() != es.lower():
            pairs.append((en, es))
    pairs.sort(key=lambda x: len(x[0]), reverse=True)

    result = text
    for en_name, es_name in pairs:
        if en_name.lower() in result.lower():
            result = re.sub(re.escape(en_name), es_name, result, flags=re.IGNORECASE)
    return result


_TRINKET_IDS_KNOWN = {"3340", "3363", "3364", "3330", "3513"}


def is_trinket_item(item_id: str, map_id: str = "11") -> bool:
    """Devuelve True si el ítem es una baratija (3340/3363/3364 o tag 'Trinket' en Data Dragon)."""
    iid = str(item_id or "").strip()
    if not iid:
        return False
    if iid in _TRINKET_IDS_KNOWN:
        return True
    if not _loaded:
        load_ddragon_items()
    m = map_id if map_id in ("11", "12") else "11"
    info = _map_item_meta[m].get(iid) or _map_item_meta["11"].get(iid)
    return bool(info and "Trinket" in (info.get("tags") or []))
