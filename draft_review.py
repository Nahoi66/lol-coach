"""
Motor 100% determinista de Revisión de Draft & Composiciones Post-Partida (Bloque B).
Cero llamadas extra a Riot API y cero gasto de Gemini. Universal para los 5 roles + ARAM.
"""
import re
from champion_data import get_champion_archetype, normalize_champ_name
from visual_icons import get_champion_icon

ENCHANTER_PEEL_CHAMPS = {
    "Lulu", "Janna", "Milio", "Nami", "Soraka", "Sona", "Karma", "Yuumi", "Seraphine",
    "Renata Glasc", "Taric", "Braum", "Ivern", "Shen", "Zilean",
}
DPS_SCALING_CHAMPS = {
    "Jinx", "Kog'Maw", "Vayne", "Kai'Sa", "Twitch", "Aphelios", "Zeri", "Sivir", "Xayah",
    "Ashe", "Varus", "Caitlyn", "Tristana", "Smolder", "Kayle", "Azir", "Cassiopeia",
    "Aurelion Sol", "Viktor", "Ryze", "Gwen", "Master Yi", "Kindred", "Bel'Veth",
}
IMMOBILE_CARRY_CHAMPS = {
    "Ashe", "Varus", "Jinx", "Kog'Maw", "Aphelios", "Jhin", "Miss Fortune", "Twitch",
    "Syndra", "Viktor", "Orianna", "Lux", "Xerath", "Vel'Koz", "Veigar", "Hwei", "Brand",
}
PICK_ENGAGE_CHAMPS = {
    "Nocturne", "Ahri", "Vi", "Jarvan IV", "Hecarim", "Zed", "Kha'Zix", "Evelynn",
    "Locke", "LeBlanc", "Rengar", "Pyke", "Fizz", "Talon", "Qiyana", "Akali", "Naafiri",
    "Camille", "Pantheon", "Wukong", "Lee Sin", "Briar", "Kayn",
}

# IDs de ítems reales (Parche 26.24) para diagnóstico basado en item0..item6
DEFENSIVE_ANTI_BURST_IDS = {
    "3157",  # Zhonya
    "3139",  # Cimitarra Mercurial
    "3156",  # Fauces de Malmortius
    "3026",  # Ángel Guardián
    "3102",  # Velo de la Banshee
    "6673",  # Arcoescudo Inmortal
    "3008",  # Grebas Glotonas (sustain)
    "3072",  # La Sanguinaria
    "3190",  # Solari
    "3109",  # Promesa del Caballero
    "3222",  # Mikael
    "3107",  # Redención
    "3053",  # Sterak
    "6333",  # Baile de la Muerte
    "3814",  # Filo de la Noche
}
PCT_PEN_IDS = {
    "3036",  # Recuerdos de Lord Dominik
    "3033",  # Recordatorio Mortal
    "3135",  # Báculo del Vacío
    "3137",  # Flor de la Cripta
    "6694",  # Rencor de Serylda
    "3302",  # Terminus
    "3071",  # Cuchilla Oscura
}
ANTIHEAL_IDS = {
    "3033",  # Recordatorio Mortal
    "3165",  # Morellonomicón
    "3075",  # Cota de Espinas
    "6609",  # Sierraespada Quimopunk
    "3123",  # Llamado del Verdugo
    "3916",  # Orbe del Olvido
    "3076",  # Chaleco de Zarzas
}

_ITEM_URL_RE = re.compile(r"/item/(\d+)\.png")


def _extract_item_ids_from_player(p: dict) -> set[str]:
    ids: set[str] = set()
    for raw_id in (p.get("item_ids") or []):
        s = str(raw_id or "").strip()
        if s and s != "0":
            ids.add(s)
    for slot in (p.get("item_slots") or []):
        if isinstance(slot, str):
            m = _ITEM_URL_RE.search(slot)
            if m:
                ids.add(m.group(1))
    return ids


def classify_team_comp(champs: list[str]) -> dict:
    """Clasifica los 5 campeones de un equipo en un arquetipo dominante con métricas reales."""
    import advisor

    clean = [normalize_champ_name(c) for c in (champs or []) if c and c != "Sin elegir"]
    frontline = [c for c in clean if c in advisor.TANK_CHAMPS or c in advisor.SUPPORT_TANK_CHAMPS]
    cc = [c for c in clean if c in advisor.HEAVY_CC_CHAMPS]
    burst = [c for c in clean if c in advisor.AD_ASSASSIN_DIVE_CHAMPS]
    pick_engage = [c for c in clean if c in PICK_ENGAGE_CHAMPS]
    poke = [c for c in clean if c in advisor.POKE_CHAMPS]
    ap = [c for c in clean if c in advisor.AP_THREAT_CHAMPS]
    healers = [c for c in clean if c in advisor.HEALING_CHAMPS]
    peel = [c for c in clean if c in ENCHANTER_PEEL_CHAMPS]
    scaling = [c for c in clean if c in DPS_SCALING_CHAMPS]
    ad_cnt = max(0, len(clean) - len(ap))

    # Pesos realistas: evitar clasificar comps con Nocturne + Ahri + Darius como "Poke / Asedio"
    if len(burst) >= 2 and len(frontline) <= 1:
        comp_id, label = "burst", "Burst / Pick"
    elif len(frontline) >= 2 and len(cc) >= 3:
        comp_id, label = "engage", "Hard Engage / Teamfight"
    elif len(pick_engage) >= 2 and (len(frontline) >= 1 or len(scaling) >= 2):
        comp_id, label = "engage_pick", "Hard Engage / Pick"
    elif len(poke) >= 3 or (len(poke) >= 2 and len(pick_engage) == 0 and len(burst) == 0 and len(frontline) == 0):
        comp_id, label = "poke", "Poke / Asedio"
    elif len(frontline) >= 2 and len(scaling) >= 1:
        comp_id, label = "front_to_back", "Front-to-Back"
    elif len(peel) >= 2 or (len(scaling) >= 2 and len(frontline) >= 1):
        comp_id, label = "extended", "Peleas Largas / Escalado"
    elif len(pick_engage) >= 2:
        comp_id, label = "burst", "Burst / Pick"
    else:
        comp_id, label = "balanced", "Balanceada"

    return {
        "id": comp_id,
        "label": label,
        "frontline": len(frontline),
        "frontline_names": frontline[:2],
        "frontline_names_all": frontline,
        "cc": len(cc),
        "burst": len(burst),
        "burst_names": burst[:2],
        "pick_engage": len(pick_engage),
        "poke": len(poke),
        "ap": len(ap),
        "ad": ad_cnt,
        "healers": len(healers),
        "healer_names": healers[:2],
        "peel": len(peel),
        "scaling": len(scaling),
    }


def _normalize_role_for_draft(raw_role: str | None) -> str:
    r = str(raw_role or "").strip().upper()
    if r in ("TOP",):
        return "top"
    if r in ("JG", "JUNGLE", "JUNGLA"):
        return "jungle"
    if r in ("MID", "MIDDLE"):
        return "middle"
    if r in ("SUP", "SUPPORT", "SOPORTE", "UTILITY"):
        return "utility"
    return "bottom"


def _build_stage_plan_lines(
    my_champ: str,
    my_role_key: str,
    my_archetype: str,
    ally_comp: dict,
    enemy_comp: dict,
    direct_opp: str | None,
    gold_diff: int = 0,
) -> dict:
    """
    Genera 3 líneas cortas y concretas (Early / Mid / Late) estrictamente calibradas al
    rol y arquetipo real del jugador (cero consejos de ADC en tanques/soportes, cero auto-referencia).
    """
    import advisor

    opp_txt = f" contra {direct_opp}" if direct_opp else ""
    other_frontline = [c for c in (ally_comp.get("frontline_names_all") or []) if c.lower() != my_champ.lower()]
    is_tank_engage = (
        my_archetype == "Tanque"
        or my_champ in advisor.SUPPORT_TANK_CHAMPS
        or (my_role_key == "utility" and my_champ in advisor.TANK_CHAMPS)
    )
    is_enchanter = (my_role_key == "utility") and not is_tank_engage
    is_adc = my_archetype == "Tirador AD"
    is_behind = gold_diff < -1500

    # ── Perfil 1: Tanques / Soportes de Engage / Peel (ej. Poppy, Leona, Braum, Ornn, Amumu) ──
    if is_tank_engage:
        if enemy_comp["id"] in ("burst", "engage_pick"):
            early = f"Controla arbustos y pelea el nivel 2{opp_txt}; guarda tu CC para cortar entradas/dashes sobre tu carry."
        elif enemy_comp["id"] == "poke":
            early = f"Cuida tu barra de vida al nivel 1{opp_txt} y busca ventana de all-in en nivel 2–3 tras esquivar su poke."
        else:
            early = f"Asegura prioridad de nivel 2{opp_txt} y prepara ganks/escaramuzas limpias sin sobreextender."

        mid = (
            "Abre visión con Pinks 45 s antes de objetivos y decide cada pelea: iniciar sobre su carry o hacer peel al tuyo."
            if my_role_key == "utility"
            else "Lidera la primera línea en objetivos controlando flancos y absorbiendo presión para tus carries."
        )

        if is_behind:
            late = "Yendo por detrás en oro, prioriza contra-engage y peel a tu carry más fuerte en vez de forzar entradas largas."
        elif enemy_comp["id"] in ("burst", "engage_pick"):
            late = "En peleas decisivas, prioriza bloquear su dive/pick sobre tus carries antes de perseguir kills."
        else:
            late = "Busca ángulos de flanco o iniciación limpia sobre objetivos sin movilidad para cerrar en Barón/Alma."
        return {"early": early, "mid": mid, "late": late}

    # ── Perfil 2: Soportes Enchanter / Mago de Utilidad ──
    if is_enchanter:
        early = f"Castiga con desgaste seguro y asegura nivel 2{opp_txt} sin regalar tu posición al engage enemigo."
        mid = "Coloca visión y Pinks 45 s antes de Dragón/Heraldo moviéndote siempre escoltado por tu jungla o carry."
        late = (
            "Guarda tus escudos, curas y CC para neutralizar la ventana de burst rival sobre tu carry principal."
            if enemy_comp["id"] in ("burst", "engage_pick")
            else "Juega desde retaguardia potenciando a tu carry en peleas 5v5 alrededor de objetivos mayores."
        )
        return {"early": early, "mid": mid, "late": late}

    # ── Perfil 3: Carries (ADC / Mid / Top-JG de daño) ──
    if enemy_comp["id"] in ("burst", "engage_pick"):
        early = f"Sobrevive picos nivel 3–6{opp_txt}; prioriza oleada limpia y evita regalar kills al burst rival."
    elif enemy_comp["id"] == "poke":
        sustain_hint = " y sostiene con Grebas Glotonas" if is_adc else " usando tu sustain/oleada"
        early = f"Mantén vida alta{opp_txt} esquivando desgaste{sustain_hint}; castiga cuando fallen su habilidad clave."
    elif enemy_comp["id"] == "engage":
        early = f"Respeta el engage nivel 2–3{opp_txt}; congela cerca de torre y castiga cuando gasten su iniciación."
    else:
        early = f"Asegura prioridad de nivel 2 y farmeo consistente{opp_txt} para llegar fuerte al primer objetivo."

    if other_frontline:
        fl = "/".join(other_frontline[:2])
        mid = f"Agrupa en objetivos jugando detrás de tu frontline ({fl}) y convierte cada pelea ganada en torre."
    elif enemy_comp["id"] in ("burst", "engage_pick"):
        mid = "Evita rotar solo por jungla oscura; limpia visión antes de objetivos y juega junto a tu soporte/CC."
    else:
        mid = "Sin frontline pesada, busca escaramuzas cortas con ventaja numérica y controla visión 45 s antes de Dragón."

    if is_behind:
        late = "Yendo por detrás en oro, prioriza farm seguro y espera errores del rival en objetivos en vez de forzar peleas."
    elif ally_comp["id"] in ("extended", "front_to_back"):
        late = f"Tu equipo ({ally_comp['label']}) escala mejor en peleas largas: evita picks arriesgados y pelea 5v5 por Alma/Barón."
    elif enemy_comp["id"] in ("extended", "front_to_back"):
        late = f"El rival ({enemy_comp['label']}) escala fuerte: busca cerrar ventaja antes del min 30 con pickoffs sobre su carry."
    elif enemy_comp["id"] in ("burst", "engage_pick"):
        late = "Espera a ver sus ultimates de burst antes de exponerte; 1 ítem defensivo de tu clase decide la pelea final."
    else:
        late = "Mantén posicionamiento disciplinado en peleas de Barón/Anciano para maximizar tu impacto."

    return {"early": early, "mid": mid, "late": late}


def analyze_post_game_draft(match_row: dict, detail: dict | None) -> dict | None:
    """
    Construye el bloque 🧩 Análisis de Draft & Composiciones para el detalle 5v5 del Historial.
    Retorna None si no hay suficientes datos de equipos.
    """
    if not isinstance(detail, dict):
        return None
    allies = [p for p in (detail.get("allies") or []) if isinstance(p, dict)]
    enemies = [p for p in (detail.get("enemies") or []) if isinstance(p, dict)]
    if len(allies) < 2 or len(enemies) < 2:
        return None

    import advisor

    is_aram = str(match_row.get("Cola") or "").strip().upper() == "ARAM"
    is_live_snapshot = detail.get("source") == "live_client"
    result = str(match_row.get("Resultado") or "").strip().upper()
    is_win = result == "V"

    me_idx = next((i for i, p in enumerate(allies) if p.get("is_me")), 0)
    me_p = allies[me_idx] if me_idx < len(allies) else allies[0]
    my_champ = normalize_champ_name(match_row.get("Champ") or me_p.get("champion") or "")
    my_role_raw = str(match_row.get("Rol") or "ADC")
    role_key = _normalize_role_for_draft(my_role_raw)
    my_archetype = get_champion_archetype(my_champ, my_role_raw)
    direct_opp = (
        normalize_champ_name(enemies[me_idx].get("champion", ""))
        if (not is_aram and me_idx < len(enemies) and enemies[me_idx].get("champion"))
        else None
    )

    ally_champs = [normalize_champ_name(p.get("champion", "")) for p in allies if p.get("champion")]
    enemy_champs = [normalize_champ_name(p.get("champion", "")) for p in enemies if p.get("champion")]
    ally_others = [c for c in ally_champs if c.lower() != my_champ.lower()]

    ally_comp = classify_team_comp(ally_champs)
    enemy_comp = classify_team_comp(enemy_champs)

    ts = detail.get("teams_summary") or {}
    ally_ts = ts.get("ally") or {}
    enemy_ts = ts.get("enemy") or {}
    gold_diff = int(ally_ts.get("gold", 0) or 0) - int(enemy_ts.get("gold", 0) or 0) if (ally_ts and enemy_ts) else 0

    # 1) Evaluación de Pick Personal vs. Alternativa Ideal (solo Grieta, oculto en ARAM)
    pick_verdict = None
    pick_verdict_cls = "mid"
    ideal_picks: list[dict] = []
    stage_lines = None

    if not is_aram and my_champ:
        draft_rec = advisor.get_draft_counterpick(
            my_role=role_key,
            enemies=enemy_champs,
            allies=ally_others,
            my_champ=my_champ,
            direct_opponent=direct_opp,
            allow_gemini=False,
        )
        main_recs = [
            draft_rec.get("counter_option") or {},
            draft_rec.get("flex_option") or {},
            draft_rec.get("safe_option") or {},
        ]
        extra_recs = list(draft_rec.get("extra_options") or [])
        all_rec_names = {normalize_champ_name(r.get("pick", "")).lower() for r in main_recs if r.get("pick")}

        opp_matchup = advisor._lookup_champ_matchups(direct_opp, draft_rec.get("role", "ADC")) if direct_opp else {}
        is_direct_counter = bool(direct_opp and my_champ.lower() in {c.lower() for c in opp_matchup.get("weak", [])})
        is_countered = bool(direct_opp and my_champ.lower() in {c.lower() for c in opp_matchup.get("strong", [])})
        fragile_vs_burst = (my_champ in IMMOBILE_CARRY_CHAMPS) and enemy_comp["id"] in ("burst", "engage_pick") and ally_comp["frontline"] == 0

        if my_champ.lower() in all_rec_names or is_direct_counter:
            pick_verdict = "✅ Óptimo"
            pick_verdict_cls = "good"
        elif is_countered or fragile_vs_burst:
            pick_verdict = "⚠️ Difícil en este draft"
            pick_verdict_cls = "warn"
        else:
            pick_verdict = "⚖️ Situacional"
            pick_verdict_cls = "mid"

        # Excluir estrictamente los 10 campeones presentes en la partida (tu pick + 4 aliados + 5 enemigos)
        seen_ideals = {
            normalize_champ_name(x).lower()
            for x in ([my_champ] + list(ally_others or []) + list(enemy_champs or []))
            if x
        }
        for cand in main_recs + extra_recs:
            cname = normalize_champ_name(cand.get("pick", ""))
            if not cname or cname.lower() in seen_ideals:
                continue
            seen_ideals.add(cname.lower())
            ideal_picks.append({
                "name": cname,
                "icon": get_champion_icon(cname),
                "reason": str(cand.get("reason") or ""),
            })
            if len(ideal_picks) >= 2:
                break

        stage_lines = _build_stage_plan_lines(
            my_champ, role_key, my_archetype, ally_comp, enemy_comp, direct_opp, gold_diff=gold_diff
        )

    # 2) Diagnóstico real de Victoria / Derrota basado en ítems reales, muertes, pinks y objetivos
    my_items = _extract_item_ids_from_player(me_p)
    ally_items: set[str] = set()
    for p in allies:
        ally_items |= _extract_item_ids_from_player(p)

    findings: list[str] = []
    if is_live_snapshot:
        findings.append("Snapshot temporal en vivo: el diagnóstico de oro/daño se completará al sincronizar Match-V5.")
    else:
        my_deaths = int(match_row.get("D", me_p.get("deaths", 0)) or 0)
        my_pinks = int(me_p.get("pinks", 0) or 0)
        ally_pinks_total = sum(int(p.get("pinks", 0) or 0) for p in allies)
        enemy_pinks_total = sum(int(p.get("pinks", 0) or 0) for p in enemies)
        zero_pink_allies = sum(1 for p in allies if int(p.get("pinks", 0) or 0) == 0)

        # A) Brecha fuerte de Pinks / Visión en Grieta (ej. 7 vs 22 pinks)
        if not is_aram and enemy_pinks_total >= 8 and ally_pinks_total <= enemy_pinks_total * 0.55:
            findings.append(
                f"Brecha fuerte de visión: tu equipo compró {ally_pinks_total} pinks vs {enemy_pinks_total} del rival "
                f"({zero_pink_allies} {'aliado' if zero_pink_allies == 1 else 'aliados'} con 0 pinks)."
            )

        # B) Composición rival de Burst / Pick -> ítems defensivos acordes a la clase real
        if enemy_comp["id"] in ("burst", "engage_pick"):
            has_def = bool(my_items & DEFENSIVE_ANTI_BURST_IDS)
            if not has_def and my_deaths >= 6:
                if my_archetype == "Tirador AD":
                    def_hint = "Cimitarra / Ángel Guardián / Grebas Glotonas"
                elif my_archetype == "Mago AP":
                    def_hint = "Zhonya / Velo de la Banshee"
                elif my_archetype == "Tanque" or role_key == "utility":
                    def_hint = "Solari / Promesa del Caballero / resistencias"
                else:
                    def_hint = "Sterak / Baile de la Muerte / Malmortius"
                findings.append(
                    f"Contra su {enemy_comp['label']} faltó defensa/sustain personal ({my_deaths} muertes sin ítem clave como {def_hint})."
                )
            elif ally_comp["peel"] == 0 and ally_comp["frontline"] == 0 and not is_win:
                findings.append(
                    f"Su {enemy_comp['label']} castigó la falta de frontline/peel aliado; en estos drafts conviene priorizar supervivencia."
                )
            elif has_def and is_win:
                findings.append(f"Buena respuesta defensiva ante el {enemy_comp['label']} rival para neutralizar su ventana de burst.")

        # C) Composición rival con Tanques/Frontline -> verificar % Penetración
        if enemy_comp["frontline"] >= 2:
            team_has_pen = bool(ally_items & PCT_PEN_IDS)
            if not team_has_pen and not is_win:
                findings.append(
                    f"El rival tenía {enemy_comp['frontline']} tanques ({', '.join(enemy_comp['frontline_names'])}) "
                    "y el equipo no cerró % Penetración (Lord Dominik / Recordatorio / Báculo / Terminus)."
                )
            elif team_has_pen and is_win:
                findings.append(
                    f"El equipo respondió con % Penetración contra su frontline ({', '.join(enemy_comp['frontline_names'])})."
                )

        # D) Composición rival con Curación fuerte -> verificar anti-curación
        if enemy_comp["healers"] >= 2:
            team_has_ah = bool(ally_items & ANTIHEAL_IDS)
            if not team_has_ah and not is_win:
                findings.append(
                    f"Faltó anti-curación en el equipo contra {', '.join(enemy_comp['healer_names'])} (Recordatorio Mortal / Morello / Cota de Espinas)."
                )
            elif team_has_ah and is_win:
                findings.append(f"El equipo cortó bien la curación de {', '.join(enemy_comp['healer_names'])} con anti-curación.")

        # E) Objetivos / Oro / Muertes reales del 5v5
        if len(findings) < 2 and ally_ts and enemy_ts:
            ag, eg = int(ally_ts.get("gold", 0) or 0), int(enemy_ts.get("gold", 0) or 0)
            adr, edr = int(ally_ts.get("dragons", 0) or 0), int(enemy_ts.get("dragons", 0) or 0)
            atw, etw = int(ally_ts.get("towers", 0) or 0), int(enemy_ts.get("towers", 0) or 0)
            if is_win:
                if ag > eg + 2500 or adr > edr or atw > etw:
                    findings.append(
                        f"Ventaja real de mapa ({atw}-{etw} torres, {adr}-{edr} dragones) ejecutando mejor la identidad de {ally_comp['label']}."
                    )
            else:
                if my_deaths >= 7:
                    findings.append(f"Tus {my_deaths} muertes cedieron ritmo al rival en ventanas clave de objetivos.")
                elif edr >= adr + 2 or etw >= atw + 3:
                    findings.append(
                        f"El rival impuso su {enemy_comp['label']} en mapa ({etw}-{atw} torres, {edr}-{adr} dragones)."
                    )
                elif not is_aram and my_pinks == 0:
                    findings.append("0 Pinks comprados: faltó control de visión para frenar rotaciones y objetivos rivales.")

        if not findings:
            findings.append(
                f"Victoria sólida imponiendo tu comp ({ally_comp['label']}) sobre {enemy_comp['label']}."
                if is_win
                else f"Derrota en choque {ally_comp['label']} vs. {enemy_comp['label']}; revisa timings de objetivos y visión."
            )

    return {
        "is_aram": is_aram,
        "ally_comp": ally_comp["label"],
        "enemy_comp": enemy_comp["label"],
        "my_champ": my_champ,
        "my_champ_icon": get_champion_icon(my_champ),
        "direct_opp": direct_opp,
        "pick_verdict": pick_verdict,
        "pick_verdict_cls": pick_verdict_cls,
        "ideal_picks": ideal_picks,
        "stage_lines": stage_lines,
        "diagnosis": findings[:2],
    }
