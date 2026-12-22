import threading
from item_data import get_item_total_gold, map_id_for_mode, count_completed_items

# Campeones enemigos con pico de poder / definitiva muy peligrosa al nivel 6
LEVEL6_THREAT_CHAMPS = {
    "Malphite", "Nocturne", "Zed", "Talon", "Rengar", "Evelynn",
    "Leona", "Nautilus", "Blitzcrank", "Ashe", "Vi", "Jarvan IV",
    "Lissandra", "Fizz", "Karthus", "Kayn", "Shen", "Twisted Fate",
    "Mordekaiser", "Amumu", "Diana", "Briar", "Yone", "Yasuo",
    "Pyke", "Qiyana", "Kassadin", "Annie", "Syndra", "Warwick",
    "Zac", "Hecarim", "Skarner", "Pantheon", "Akali", "Katarina",
    "Sejuani", "Wukong", "Camille", "Riven", "Tryndamere",
}


class VoiceCoach:
    """
    Gestor de avisos de voz sincronizado con el navegador (Edge TTS + Web Speech fallback).
    Emite eventos con ID incremental para que el frontend los lea en español sin bloqueos.
    """

    def __init__(self):
        self._muted = False
        self._next_id = 1
        self._triggered_milestones: set[str] = set()
        self._events: list[dict] = []
        self._lock = threading.Lock()
        self._last_deaths = 0
        self._death_timestamps: list[float] = []
        self._lvl6_alerts_count = 0

    @property
    def muted(self) -> bool:
        with self._lock:
            return self._muted

    def set_muted(self, value: bool) -> bool:
        with self._lock:
            self._muted = bool(value)
            return self._muted

    def toggle_mute(self) -> bool:
        with self._lock:
            self._muted = not self._muted
            return self._muted

    def reset_game_milestones(self):
        with self._lock:
            self._triggered_milestones = {
                k for k in self._triggered_milestones if k.startswith("cs:")
            }
            self._events.clear()
            self._last_deaths = 0
            self._death_timestamps.clear()
            self._lvl6_alerts_count = 0

    def clear_session_alerts(self):
        """Vacía completamente la lista de avisos visibles al cambiar de Demo/Auto o iniciar partida."""
        with self._lock:
            self._triggered_milestones.clear()
            self._events.clear()
            self._last_deaths = 0
            self._death_timestamps.clear()
            self._lvl6_alerts_count = 0

    def reset_champ_select_milestones(self):
        with self._lock:
            self._triggered_milestones = {
                k for k in self._triggered_milestones if not k.startswith("cs:")
            }

    def get_recent_alerts(self) -> list[str]:
        with self._lock:
            return [e["text"] for e in self._events[-8:]]

    def get_events(self) -> list[dict]:
        with self._lock:
            return list(self._events[-15:])

    def trigger_once(self, milestone_key: str, text: str) -> bool:
        """Encola un aviso de voz máximo 1 vez para ese hito."""
        with self._lock:
            if milestone_key in self._triggered_milestones:
                return False
            self._triggered_milestones.add(milestone_key)
            evt = {"id": self._next_id, "key": milestone_key, "text": text}
            self._next_id += 1
            self._events.append(evt)
            if len(self._events) > 30:
                self._events = self._events[-30:]
            return True

    def evaluate_live_milestones(
        self,
        live_data: dict,
        build: dict | None = None,
        prefs: dict | None = None,
    ):
        """
        Evalúa hitos de partida y módulos opcionales de Pack 2/3:
        - Macro (Torre de Bot / Dragón 45s)
        - Power Spike / Recall por oro real
        - Nivel 6 de amenazas rivales
        - Anti-Tilt (2 muertes en menos de 3 minutos)
        """
        p = prefs if isinstance(prefs, dict) else {}
        macro_on = bool(p.get("macro_alerts", True))
        gold_on = bool(p.get("power_spike_alerts", True))
        lvl6_on = bool(p.get("level6_alerts", True))
        antitilt_on = bool(p.get("anti_tilt", True))

        me = live_data.get("me", {})
        role = me.get("role", "")
        game_mode = str(live_data.get("game_mode", "CLASSIC")).upper()
        game_sec = float(live_data.get("game_time_sec", 0.0))
        deaths = int(me.get("deaths", 0))
        cs_min = float(me.get("cs_per_min", 0.0))
        gold = int(me.get("gold", 0) or 0)
        macro = live_data.get("macro_events") or {}

        # 1) Macro: Rotación inteligente Torre de Bot / Min 14 + Dragón 45s
        if macro_on:
            if role == "ADC" and macro.get("bot_tower_down") and game_sec >= 480:
                self.trigger_once(
                    "adc_mid_rotate",
                    "Torre de Bot destruida: rota a Mid ahora, compra un Pink y libera a tu soporte.",
                )
            elif role == "ADC" and game_sec >= 14 * 60:
                self.trigger_once(
                    "adc_mid_rotate",
                    "Minuto 14: rota a Mid, compra un Pink y no farmees sidelane solo.",
                )

            next_drake = macro.get("next_dragon_in_sec")
            drake_num = int(macro.get("dragon_kills", 0) or 0) + 1
            if (
                game_mode == "CLASSIC"
                and next_drake is not None
                and 25.0 <= float(next_drake) <= 50.0
                and game_sec >= 240.0
            ):
                self.trigger_once(
                    f"dragon_prep:{drake_num}",
                    "Dragón en 45 segundos: vuelve a base ahora para llegar con ítems y visión.",
                )

        # 2) Power Spike / Ventana de Recall por Oro real (opcional)
        if gold_on and game_mode == "CLASSIC" and game_sec >= 180.0:
            map_id = map_id_for_mode(game_mode)
            completed = count_completed_items(me.get("item_ids", []), map_id=map_id)
            next_item = None
            if isinstance(build, dict):
                all_slots = []
                if build.get("boots_item"):
                    all_slots.append(build["boots_item"])
                all_slots.extend(build.get("core_items") or [])
                all_slots.extend(build.get("situational_items") or [])
                if build.get("quest_item_6"):
                    all_slots.append(build["quest_item_6"])
                for sl in all_slots:
                    if isinstance(sl, dict) and sl.get("status") == "next":
                        next_item = sl
                        break

            if next_item and next_item.get("id"):
                price = get_item_total_gold(next_item["id"], map_id=map_id)
                if price >= 900 and gold >= price:
                    self.trigger_once(
                        f"gold_spike:item:{next_item['id']}",
                        f"Tienes {gold} de oro para cerrar {next_item['name']}: pushea y busca un back seguro.",
                    )
            if completed == 0 and game_sec <= 720.0 and gold >= 1300:
                self.trigger_once(
                    "gold_spike:early_1300",
                    f"Tienes {gold} de oro: pushea la siguiente oleada y vuelve a base por tu primer pico de poder.",
                )

        # 3) Alerta de Nivel 6 de Amenazas Rivales (opcional, máx. 2 alertas por partida)
        if lvl6_on and 180.0 <= game_sec <= 840.0 and self._lvl6_alerts_count < 2:
            for e in live_data.get("enemies", []) or []:
                champ = str(e.get("champion", "")).strip()
                lvl = int(e.get("level", 1) or 1)
                if champ in LEVEL6_THREAT_CHAMPS and lvl >= 6:
                    if self.trigger_once(
                        f"lvl6:{champ}",
                        f"{champ} acaba de subir a nivel 6: respeta su definitiva y cuida tu posicionamiento.",
                    ):
                        self._lvl6_alerts_count += 1
                        if self._lvl6_alerts_count >= 2:
                            break

        # 4) Detector Anti-Tilt en partida (2 muertes en <= 3 minutos)
        if deaths > self._last_deaths:
            diff = deaths - self._last_deaths
            for _ in range(diff):
                self._death_timestamps.append(game_sec)
            self._last_deaths = deaths
            if (
                antitilt_on
                and len(self._death_timestamps) >= 2
                and (self._death_timestamps[-1] - self._death_timestamps[-2]) <= 180.0
            ):
                self.trigger_once(
                    "anti_tilt:fast_deaths",
                    "Dos muertes seguidas rápido: respira, farmea seguro bajo torre y no fuerces peleas dos minutos.",
                )
        elif deaths < self._last_deaths:
            self._last_deaths = deaths

        # 5) Hitos base: 4 muertes y Min 15 CS bajo (ADC)
        if deaths >= 4:
            self.trigger_once(
                "deaths_4",
                "Cuatro muertes: juega detrás de tu frontline.",
            )

        if role == "ADC" and game_sec >= 15 * 60 and cs_min < 6.8:
            self.trigger_once(
                "min15_low_cs",
                "Farm bajo: prioriza oleadas seguras en Mid.",
            )
