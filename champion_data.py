from ddragon_sync import CHAMPION_ES_MX_PATH, read_json_cache, sync_ddragon

# Respaldo local de campeones clave y comunes si no hay internet al iniciar
FALLBACK_CHAMPION_ID_TO_NAME = {
    1: "Annie", 2: "Olaf", 3: "Galio", 4: "Twisted Fate", 5: "Xin Zhao",
    6: "Urgot", 7: "LeBlanc", 8: "Vladimir", 9: "Fiddlesticks", 10: "Kayle",
    11: "Master Yi", 12: "Alistar", 13: "Ryze", 14: "Sion", 15: "Sivir",
    16: "Soraka", 17: "Teemo", 18: "Tristana", 19: "Warwick", 20: "Nunu & Willump",
    21: "Miss Fortune", 22: "Ashe", 23: "Tryndamere", 24: "Jax", 25: "Morgana",
    26: "Zilean", 27: "Singed", 28: "Evelynn", 29: "Twitch", 30: "Karthus",
    31: "Cho'Gath", 32: "Amumu", 33: "Rammus", 34: "Anivia", 35: "Shaco",
    36: "Dr. Mundo", 37: "Sona", 38: "Kassadin", 39: "Irelia", 40: "Janna",
    41: "Gangplank", 42: "Corki", 43: "Karma", 44: "Taric", 45: "Veigar",
    48: "Trundle", 50: "Swain", 51: "Caitlyn", 53: "Blitzcrank", 54: "Malphite",
    55: "Katarina", 56: "Nocturne", 57: "Maokai", 58: "Renekton", 59: "Jarvan IV",
    60: "Elise", 61: "Orianna", 62: "Wukong", 63: "Brand", 64: "Lee Sin",
    67: "Vayne", 68: "Rumble", 69: "Cassiopeia", 72: "Skarner", 74: "Heimerdinger",
    75: "Nasus", 76: "Nidalee", 77: "Udyr", 78: "Poppy", 79: "Gragas",
    80: "Pantheon", 81: "Ezreal", 82: "Mordekaiser", 83: "Yorick", 84: "Akali",
    85: "Kennen", 86: "Garen", 89: "Leona", 90: "Malzahar", 91: "Talon",
    92: "Riven", 96: "Kog'Maw", 98: "Shen", 99: "Lux", 101: "Xerath",
    102: "Shyvana", 103: "Ahri", 104: "Graves", 105: "Fizz", 106: "Volibear",
    107: "Rengar", 110: "Varus", 111: "Nautilus", 112: "Viktor", 113: "Sejuani",
    114: "Fiora", 115: "Ziggs", 117: "Lulu", 119: "Draven", 120: "Hecarim",
    121: "Kha'Zix", 122: "Darius", 126: "Jayce", 127: "Lissandra", 131: "Diana",
    133: "Quinn", 134: "Syndra", 136: "Aurelion Sol", 141: "Kayn", 142: "Zoe",
    143: "Zyra", 145: "Kai'Sa", 147: "Seraphine", 150: "Gnar", 154: "Zac",
    157: "Yasuo", 161: "Vel'Koz", 163: "Taliyah", 164: "Camille", 166: "Akshan",
    200: "Bel'Veth", 201: "Braum", 202: "Jhin", 203: "Kindred", 221: "Zeri",
    222: "Jinx", 223: "Tahm Kench", 233: "Briar", 234: "Viego", 235: "Senna",
    236: "Lucian", 238: "Zed", 240: "Kled", 245: "Ekko", 246: "Qiyana",
    254: "Vi", 266: "Aatrox", 267: "Nami", 268: "Azir", 350: "Yuumi",
    360: "Samira", 412: "Thresh", 420: "Illaoi", 421: "Rek'Sai", 427: "Ivern",
    429: "Kalista", 432: "Bard", 497: "Rakan", 498: "Xayah", 516: "Ornn",
    517: "Sylas", 518: "Neeko", 523: "Aphelios", 526: "Rell", 555: "Pyke",
    711: "Vex", 777: "Yone", 799: "Ambessa", 800: "Mel", 875: "Sett",
    876: "Lillia", 887: "Gwen", 888: "Renata Glasc", 893: "Aurora", 895: "Nilah",
    897: "K'Sante", 901: "Smolder", 902: "Milio", 910: "Hwei", 950: "Naafiri",
}

HEAVY_CC_CHAMPS = {
    "Leona", "Nautilus", "Morgana", "Lux", "Ashe", "Amumu", "Sejuani", "Lissandra",
    "Malzahar", "Twisted Fate", "Annie", "Veigar", "Varus", "Thresh", "Rell",
    "Maokai", "Skarner", "Vi", "Renata Glasc", "Neeko", "Seraphine", "Alistar",
    "Blitzcrank", "Pyke", "Rakan", "Galio", "Pantheon", "Fiddlesticks", "Zoe",
    "Ahri", "Syndra", "Hwei", "Cassiopeia", "Zyra", "Braum", "Tahm Kench",
}

HEALING_CHAMPS = {
    "Aatrox", "Soraka", "Warwick", "Briar", "Vladimir", "Dr. Mundo", "Sylas",
    "Swain", "Yuumi", "Sona", "Nami", "Seraphine", "Kayn", "Fiora", "Irelia",
    "Zac", "Bel'Veth", "Samira", "Nilah", "Volibear", "Darius", "Illaoi",
    "Trundle", "Olaf", "Renekton", "Maokai", "Gwen", "Senna", "Milio",
}

TANK_CHAMPS = {
    "Ornn", "Malphite", "Sion", "Dr. Mundo", "Cho'Gath", "Maokai", "Sejuani",
    "Amumu", "Rammus", "Zac", "Shen", "Poppy", "K'Sante", "Tahm Kench",
    "Leona", "Nautilus", "Braum", "Alistar", "Rell", "Galio", "Skarner",
    "Taric", "Blitzcrank", "Thresh", "Udyr", "Volibear", "Mordekaiser", "Nasus",
}

AP_THREAT_CHAMPS = {
    "Ahri", "Akali", "Amumu", "Anivia", "Annie", "Aurelion Sol", "Aurora", "Azir",
    "Bard", "Brand", "Cassiopeia", "Cho'Gath", "Diana", "Ekko", "Elise", "Evelynn",
    "Fiddlesticks", "Fizz", "Galio", "Gragas", "Gwen", "Heimerdinger", "Hwei",
    "Ivern", "Janna", "Karma", "Karthus", "Kassadin", "Katarina", "Kennen",
    "LeBlanc", "Lillia", "Lissandra", "Lulu", "Lux", "Malphite", "Malzahar",
    "Maokai", "Mel", "Milio", "Mordekaiser", "Morgana", "Nami", "Neeko", "Nidalee",
    "Nunu & Willump", "Orianna", "Renata Glasc", "Rumble", "Ryze", "Seraphine",
    "Singed", "Sona", "Soraka", "Swain", "Sylas", "Syndra", "Taliyah", "Taric",
    "Teemo", "Twisted Fate", "Veigar", "Vel'Koz", "Vex", "Viktor", "Vladimir",
    "Xerath", "Yuumi", "Zac", "Ziggs", "Zilean", "Zoe", "Zyra", "Locke", "Mel", "Aurora",
}

# Tanques y soportes cuyo kit inflige daño mágico principal (evita clasificarlos como AD cuando no compran AP)
AP_TANK_SUPPORT_CHAMPS = {
    "Nautilus", "Amumu", "Leona", "Zac", "Sejuani", "Maokai", "Ornn",
    "Alistar", "Blitzcrank", "Braum", "Rell", "Tahm Kench", "Cho'Gath",
    "Malphite", "Shen", "Galio", "Rammus", "Thresh", "Rakan", "Taric",
    "Nunu & Willump", "Gragas", "Singed", "Mordekaiser", "Skarner",
}

AD_ASSASSIN_DIVE_CHAMPS = {
    "Zed", "Talon", "Qiyana", "Rengar", "Kha'Zix", "Shaco", "Nocturne", "Kayn",
    "Naafiri", "Pyke", "Yasuo", "Yone", "Irelia", "Camille", "Vi", "Jarvan IV",
    "Hecarim", "Master Yi", "Riven", "Fiora", "Jax", "Viego", "Tryndamere",
    "Bel'Veth", "Briar", "Pantheon", "Lee Sin", "Xin Zhao", "Wukong", "Ambessa",
}

POKE_CHAMPS = {
    "Caitlyn", "Ezreal", "Varus", "Jhin", "Lux", "Xerath", "Brand", "Vel'Koz",
    "Zyra", "Karma", "Hwei", "Ziggs", "Jayce", "Senna", "Ashe", "Seraphine",
    "Mel", "Kog'Maw", "Corki", "Smolder",
}

ADC_CHAMPS = {
    "Ashe", "Varus", "Jinx", "Kai'Sa", "Caitlyn", "Ezreal", "Jhin", "Xayah",
    "Lucian", "Draven", "Miss Fortune", "Vayne", "Sivir", "Tristana", "Twitch",
    "Kog'Maw", "Kalista", "Aphelios", "Samira", "Zeri", "Nilah", "Smolder", "Corki",
    "Yunara",
}

MAGE_CHAMPS = AP_THREAT_CHAMPS

SUPPORT_TANK_CHAMPS = {
    "Braum", "Leona", "Nautilus", "Thresh", "Alistar", "Blitzcrank", "Rell",
    "Rakan", "Tahm Kench", "Taric", "Poppy", "Maokai",
}

# Separación real de roles de vanguardia: tanque resistente (frontline soak) vs iniciador/engage
PURE_FRONTLINE_TANK_CHAMPS = {
    "Ornn", "Malphite", "Sion", "Dr. Mundo", "Cho'Gath", "Maokai", "Sejuani",
    "Amumu", "Rammus", "Zac", "Shen", "Poppy", "K'Sante", "Tahm Kench",
    "Leona", "Nautilus", "Braum", "Alistar", "Rell", "Galio", "Skarner",
    "Taric", "Udyr", "Volibear", "Mordekaiser", "Nasus", "Garen", "Darius",
    "Sett", "Urgot", "Illaoi", "Swain", "Gnar", "Kled", "Gragas",
}

ENGAGE_INITIATOR_CHAMPS = {
    # Soportes iniciadores / catchers (incluye iniciadores móviles no-tanque como Rakan/Pyke/Thresh)
    "Rakan", "Leona", "Nautilus", "Rell", "Alistar", "Blitzcrank", "Thresh",
    "Pyke", "Bard", "Maokai", "Amumu", "Galio", "Neeko", "Poppy", "Taric",
    # Tanques / luchadores / magos con iniciación primaria
    "Ornn", "Malphite", "Sion", "Sejuani", "Zac", "Rammus", "Skarner",
    "Jarvan IV", "Vi", "Wukong", "Hecarim", "Nocturne", "Lissandra",
    "Kennen", "Kled", "Gnar", "Gragas", "Volibear", "Sett", "Annie",
    "Ashe", "Varus", "Renata Glasc", "Seraphine", "Swain",
}

# Sub-arquetipos de Soporte basados en kit real (no solo en daño AP/AD ni rango de 1 habilidad)
SUPPORT_TANK_WARDEN_CHAMPS = {
    "Leona", "Nautilus", "Rell", "Alistar", "Braum", "Tahm Kench", "Taric",
    "Poppy", "Maokai", "Amumu", "Galio", "Blitzcrank",
}
SUPPORT_ENGAGE_PLAYMAKER_CHAMPS = {
    "Rakan", "Thresh", "Pyke",
}
SUPPORT_ENCHANTER_CHAMPS = {
    "Lulu", "Nami", "Soraka", "Janna", "Sona", "Milio", "Yuumi",
    "Renata Glasc", "Seraphine", "Karma", "Ivern", "Zilean",
}
SUPPORT_POKE_MAGE_CHAMPS = {
    "Lux", "Neeko", "Brand", "Zyra", "Xerath", "Vel'Koz", "Morgana",
    "Swain", "Hwei", "Mel", "Heimerdinger",
}
SUPPORT_HYBRID_UTILITY_CHAMPS = {
    "Bard", "Senna", "Ashe", "Pantheon", "Camille",
}

# Asesinos / escaramuzadores AP que no son magos de poke (evita Cometa Arcano en Nidalee/Elise/etc.)
AP_ASSASSIN_SKIRMISHER_CHAMPS = {
    "Nidalee", "Elise", "Evelynn", "Ekko", "Diana", "Fizz", "Katarina",
    "Akali", "LeBlanc", "Sylas", "Gwen", "Lillia", "Shyvana", "Aurora",
}

SUPPORT_MAGE_ENCHANTER_CHAMPS = SUPPORT_ENCHANTER_CHAMPS | SUPPORT_POKE_MAGE_CHAMPS | {"Senna", "Bard"}

# Palabras clave de ítems defensivos/armadura/curación (ES e EN por compatibilidad del cliente)
ARMOR_ITEM_KEYWORDS = (
    "thornmail", "malla de espinas", "randuin", "frozen heart", "corazón de hielo",
    "sunfire", "égida de fuego solar", "dead man", "placa del hombre muerto",
    "jak'sho", "steelcaps", "punteras de acero", "iceborn", "guantelete",
    "unending despair", "desesperación eterna", "warden", "cota de malla",
    "chain vest", "bramble", "chaleco de zarzas", "death's dance", "baile de la muerte",
    "zhonya",
)

MR_ITEM_KEYWORDS = (
    "spirit visage", "rostro espiritual", "force of nature", "fuerza de la naturaleza",
    "kaenic", "rookern", "abyssal", "máscara abisal", "maw of malmortius",
    "fauces de malmortius", "wit's end", "final del ingenio", "mercury", "mercurio",
    "banshee", "hollow radiance", "resplandor vacío", "jak'sho",
)

HEALING_ITEM_KEYWORDS = (
    "bloodthirster", "sanguinaria", "ravenous hydra", "hidra voraz",
    "blade of the ruined king", "espada del rey arruinado", "sundered sky",
    "cielo desgarrado", "riftmaker", "agrietador", "moonstone", "piedra lunar",
    "redemption", "redención", "spirit visage", "rostro espiritual",
    "eclipse", "immortal shieldbow", "arcoscudo",
)

# Palabras clave para detectar si un campeón construye daño AP o AD real por ítems
AP_ITEM_KEYWORDS = (
    "malignance", "maldad", "blackfire torch", "antorcha de fuego negro",
    "sorcerer", "hechicero", "luden", "liandry", "shadowflame", "llamasombría", "llamasombria", "lumbría", "lumbria",
    "rabadon", "zhonya", "morellonomicon", "morellonomicón", "void staff",
    "báculo del vacío", "baculo del vacio", "cryptbloom", "flor de la cripta", "nashor",
    "lich bane", "perdición del liche", "maldición del liche", "maldicion del liche", "liche",
    "rocketbelt", "cinturón cohete", "cinturon cohete",
    "rod of ages", "vara de las edades", "cosmic drive", "impulso cósmico", "impulso cosmico",
    "banshee", "riftmaker", "agrietador", "creagrietas", "seraph", "serafín", "serafin", "archangel",
    "arcángel", "arcangel", "stormsurge", "oleada tormentosa", "descarga tormentosa", "tormentosa",
    "horizon focus", "enfoque al horizonte", "rylai", "imperial mandate", "mandato imperial",
    "mejai", "lost chapter", "capítulo perdido", "needlessly large rod",
    "vara innecesariamente grande", "blasting wand", "varita explosiva",
    "códice diabólico", "codice diabolico", "alternador hextech", "tomo amplificador",
)

AD_ITEM_KEYWORDS = (
    "kraken", "matakrakens", "infinity edge", "filo infinito", "filo del infinito",
    "bloodthirster", "sanguinaria", "collector", "coleccionista", "recaudadora", "eclipse",
    "blade of the ruined king", "espada del rey arruinado", "trinity force", "fuerza de la trinidad",
    "black cleaver", "cuchilla oscura", "hydra", "hidra", "youmuu",
    "edge of night", "filo de la noche", "hubris", "arrogancia", "opportunity",
    "oportunidad", "profane", "profana", "lord dominik", "mortal reminder",
    "recordatorio letal", "recordatorio mortal", "essence reaver", "segador de esencia", "saqueador de esencias",
    "yun tal", "sundered sky", "cielo desgarrado", "spear of shojin", "lanza de shojin",
    "sterak", "death's dance", "baile de la muerte", "danza de la muerte", "guardian angel",
    "ángel guardián", "angel guardian", "b. f. sword", "espadón", "serrated dirk", "puñal serrado",
    "hexóptica", "hexoptics", "c44",
)

_id_to_name_cache: dict[int, str] = dict(FALLBACK_CHAMPION_ID_TO_NAME)
_champ_meta_cache: dict[str, dict] = {}


def load_ddragon_champions() -> dict[int, str]:
    """
    Carga el champion.json oficial (es_MX) sincronizado por ddragon_sync para el parche actual.
    """
    global _id_to_name_cache, _champ_meta_cache

    sync_ddragon()
    data = read_json_cache(CHAMPION_ES_MX_PATH)
    if not isinstance(data, dict):
        return _id_to_name_cache

    id_to_name = {}
    champ_meta = {}
    for champ_key, champ_info in data.get("data", {}).items():
        cid = int(champ_info["key"])
        cname = str(champ_info["name"])
        info = champ_info.get("info", {})
        stats = champ_info.get("stats", {}) or {}
        atk_range = float(stats.get("attackrange", 175) or 175)
        meta = {
            "tags": list(champ_info.get("tags", [])),
            "attack": int(info.get("attack", 5)),
            "magic": int(info.get("magic", 5)),
            "defense": int(info.get("defense", 5)),
            "attackrange": atk_range,
            "is_melee": atk_range <= 325.0,
            "partype": str(champ_info.get("partype", "") or ""),
            "id": champ_key,
        }
        id_to_name[cid] = cname
        champ_meta[cname] = meta
        champ_meta[champ_key] = meta
        champ_meta[normalize_champ_name(cname)] = meta

    if id_to_name:
        _id_to_name_cache.update(id_to_name)
        _champ_meta_cache.update(champ_meta)

    return _id_to_name_cache


def get_champion_meta(champ_name: str) -> dict | None:
    if not champ_name:
        return None
    norm = normalize_champ_name(champ_name)
    if norm in _champ_meta_cache:
        return _champ_meta_cache[norm]
    if champ_name in _champ_meta_cache:
        return _champ_meta_cache[champ_name]
    low = norm.lower()
    for k, v in _champ_meta_cache.items():
        if k.lower() == low:
            return v
    return None


def is_champion_melee(champ_name: str) -> bool:
    """Usa el attackrange oficial de Data Dragon (<= 325 incluye melees extendidos como Rakan 300 / Lillia 325)."""
    c = normalize_champ_name(champ_name)
    meta = get_champion_meta(c)
    if meta and "attackrange" in meta:
        return bool(meta.get("is_melee"))
    return c in (TANK_CHAMPS | SUPPORT_TANK_WARDEN_CHAMPS | {"Rakan", "Pyke"})


def get_support_subarchetype(champ_name: str) -> str:
    """
    Diferencia con precisión los 5 perfiles reales de Soporte usando kit, tags y attackrange de Data Dragon:
    - 'tank_warden'     : Tanque resistente / frontline (Nautilus, Leona, Rell, Alistar, Braum, Taric, etc.)
    - 'engage_catcher'  : Iniciador / playmaker móvil (Rakan, Thresh, Pyke)
    - 'enchanter'       : Encantador de escudos/curaciones (Lulu, Nami, Soraka, Janna, Milio, Sona, etc.)
    - 'poke_mage'       : Mago de poke / control AP (Lux, Neeko, Brand, Zyra, Xerath, Vel'Koz, Swain, Morgana)
    - 'hybrid_utility'  : Utilidad híbrida / roam / tirador soporte (Bard, Senna, Ashe, Pantheon)
    """
    c = normalize_champ_name(champ_name)
    if c in SUPPORT_ENGAGE_PLAYMAKER_CHAMPS:
        return "engage_catcher"
    if c in SUPPORT_TANK_WARDEN_CHAMPS:
        return "tank_warden"
    if c in SUPPORT_HYBRID_UTILITY_CHAMPS:
        return "hybrid_utility"
    if c in SUPPORT_POKE_MAGE_CHAMPS:
        return "poke_mage"
    if c in SUPPORT_ENCHANTER_CHAMPS:
        return "enchanter"

    # Regla general automática para cualquier campeón nuevo o fuera de lista usando Data Dragon
    meta = get_champion_meta(c)
    if meta:
        tags = meta.get("tags", [])
        is_melee = bool(meta.get("is_melee"))
        defn = int(meta.get("defense", 5))
        if "Tank" in tags or (is_melee and defn >= 6):
            return "tank_warden"
        if "Assassin" in tags or is_melee:
            return "engage_catcher"
        if "Marksman" in tags:
            return "hybrid_utility"
        if tags and tags[0] == "Mage":
            return "poke_mage"
    return "enchanter"


def get_champion_archetype(champ_name: str, role: str = "") -> str:
    """
    Devuelve el arquetipo real de CUALQUIER campeón:
    'Tirador AD' | 'Luchador AD' | 'Asesino AD' | 'Mago AP' | 'Tanque' | 'Soporte'
    Usa tags, stats (attackrange/melee) y kit real en lugar de inferir solo por AP/AD.
    """
    c = normalize_champ_name(champ_name)
    r = (role or "").upper()

    if c in ("Ashe", "Varus"):
        return "Tirador AD"
    if c in ("Vex", "Neeko"):
        return "Mago AP"
    if c == "Braum":
        return "Tanque"

    # Soportes con identidad de kit clara (evita clasificar melees/asesinos/magos de poke como Enchanter)
    if c == "Pyke":
        return "Asesino AD"
    if c == "Senna":
        return "Tirador AD"
    if c in SUPPORT_TANK_WARDEN_CHAMPS:
        return "Tanque"
    if c in SUPPORT_POKE_MAGE_CHAMPS and c not in SUPPORT_ENCHANTER_CHAMPS:
        return "Mago AP"

    meta = get_champion_meta(c)
    if meta:
        tags = meta.get("tags", [])
        atk = int(meta.get("attack", 5))
        mag = int(meta.get("magic", 5))
        defn = int(meta.get("defense", 5))
        is_melee = bool(meta.get("is_melee"))
        primary = tags[0] if tags else ""

        if primary == "Marksman":
            return "Mago AP" if (mag >= 7 and atk <= 4) else "Tirador AD"
        if primary == "Support":
            if "Assassin" in tags:
                return "Asesino AD"
            if "Marksman" in tags:
                return "Tirador AD"
            if "Tank" in tags and (defn >= 6 or is_melee):
                return "Tanque"
            return "Soporte"
        if primary == "Tank":
            return "Tanque"
        if primary == "Assassin":
            return "Mago AP" if (mag > atk or "Mage" in tags or c in AP_THREAT_CHAMPS) else "Asesino AD"
        if primary == "Fighter":
            if "Tank" in tags and defn >= 8 and atk <= 6:
                return "Tanque"
            return "Mago AP" if ((mag > atk and c in AP_THREAT_CHAMPS) or (mag >= atk + 2 and "Mage" in tags)) else "Luchador AD"
        if primary == "Mage":
            if "Support" in tags and r in ("SUPPORT", "UTILITY") and c in SUPPORT_ENCHANTER_CHAMPS:
                return "Soporte"
            return "Mago AP"

    # Respaldo si Data Dragon no cargó todavía
    if c in ADC_CHAMPS or r in ("ADC", "BOTTOM", "BOT"):
        return "Tirador AD"
    if c in TANK_CHAMPS or c in SUPPORT_TANK_CHAMPS:
        return "Tanque"
    if c in SUPPORT_MAGE_ENCHANTER_CHAMPS or r in ("SUPPORT", "UTILITY"):
        return "Soporte"
    if c in AD_ASSASSIN_DIVE_CHAMPS:
        return "Asesino AD" if c in ("Zed", "Talon", "Qiyana", "Rengar", "Kha'Zix", "Shaco", "Naafiri", "Pyke") else "Luchador AD"
    if c in AP_THREAT_CHAMPS:
        return "Mago AP"
    return "Luchador AD"


def get_champion_name(champ_id: int) -> str:
    if not champ_id or champ_id <= 0:
        return "Sin elegir"
    return _id_to_name_cache.get(int(champ_id), f"Campeón #{champ_id}")


def normalize_champ_name(name: str) -> str:
    if not name:
        return ""
    cleaned = name.strip()
    low = cleaned.lower()
    aliases = {
        "wukong": "Wukong",
        "monkeyking": "Wukong",
        "kaisa": "Kai'Sa",
        "kai'sa": "Kai'Sa",
        "khazix": "Kha'Zix",
        "kha'zix": "Kha'Zix",
        "chogath": "Cho'Gath",
        "cho'gath": "Cho'Gath",
        "velkoz": "Vel'Koz",
        "vel'koz": "Vel'Koz",
        "belveth": "Bel'Veth",
        "bel'veth": "Bel'Veth",
        "kogmaw": "Kog'Maw",
        "kog'maw": "Kog'Maw",
        "ksante": "K'Sante",
        "k'sante": "K'Sante",
        "reksai": "Rek'Sai",
        "rek'sai": "Rek'Sai",
        "drmundo": "Dr. Mundo",
        "dr. mundo": "Dr. Mundo",
        "dr mundo": "Dr. Mundo",
        "masteryi": "Master Yi",
        "master yi": "Master Yi",
        "maestro yi": "Master Yi",
        "missfortune": "Miss Fortune",
        "miss fortune": "Miss Fortune",
        "tahmkench": "Tahm Kench",
        "tahm kench": "Tahm Kench",
        "twistedfate": "Twisted Fate",
        "twisted fate": "Twisted Fate",
        "xinzhao": "Xin Zhao",
        "xin zhao": "Xin Zhao",
        "jarvaniv": "Jarvan IV",
        "jarvan iv": "Jarvan IV",
        "leesin": "Lee Sin",
        "lee sin": "Lee Sin",
        "aurelionsol": "Aurelion Sol",
        "aurelion sol": "Aurelion Sol",
        "renata": "Renata Glasc",
        "renata glasc": "Renata Glasc",
        "nunu": "Nunu & Willump",
        "nunu & willump": "Nunu & Willump",
        "nunu y willump": "Nunu & Willump",
        "bardo": "Bard",
        "leblanc": "LeBlanc",
    }
    if low in aliases:
        return aliases[low]
    # Coincidencia case-insensitive contra Data Dragon oficial (ej. "sivir" -> "Sivir", "xayah" -> "Xayah")
    for official in _id_to_name_cache.values():
        if official.lower() == low:
            return official
    for k in _champ_meta_cache.keys():
        if k.lower() == low:
            return k
    return cleaned.title() if cleaned.islower() else cleaned


def infer_role_from_champ(champ: str, assigned_pos: str = "") -> str:
    pos = (assigned_pos or "").strip().upper()
    if pos in ("BOTTOM", "BOT", "ADC"):
        return "ADC"
    if pos in ("UTILITY", "SUPPORT", "SUP"):
        return "Support"
    if pos in ("MIDDLE", "MID"):
        return "Mid"
    if pos in ("TOP",):
        return "Top"
    if pos in ("JUNGLE", "JUNGLA", "JG"):
        return "Jungla"

    c = normalize_champ_name(champ)
    if not c or c == "Sin elegir":
        return "ADC"
    if c in ("Neeko", "Braum"):
        return "Support"
    if c == "Vex":
        return "Mid"
    if c in ("Amumu", "Nocturne", "Viego", "Briar", "Kayn", "Shaco", "Lee Sin", "Vi", "Jarvan IV", "Kha'Zix", "Rengar", "Evelynn", "Hecarim", "Master Yi", "Warwick", "Sejuani", "Zac", "Lillia", "Kindred", "Nidalee", "Elise", "Graves", "Ivern", "Bel'Veth", "Rek'Sai", "Xin Zhao", "Wukong", "Skarner", "Nunu & Willump", "Diana", "Fiddlesticks", "Karthus"):
        return "Jungla"
    if c in ("Garen", "Malphite", "Dr. Mundo", "Darius", "Illaoi", "Jax", "Aatrox", "Ambessa", "Ornn", "Sion", "Sett", "Mordekaiser", "Renekton", "Camille", "Fiora", "Riven", "Nasus", "Yorick", "Urgot", "K'Sante", "Gnar", "Shen", "Volibear", "Trundle", "Olaf", "Kled", "Gwen", "Gangplank", "Tryndamere", "Cho'Gath", "Singed", "Teemo", "Quinn", "Jayce", "Rumble", "Kennen"):
        return "Top"
    arch = get_champion_archetype(c)
    if arch == "Tirador AD":
        return "ADC"
    if arch == "Soporte":
        return "Support"
    if arch == "Mago AP":
        return "Mid"
    if arch == "Tanque":
        return "Support" if c in SUPPORT_TANK_CHAMPS else "Top"
    if arch == "Asesino AD":
        return "Mid"
    return "Top"
