import threading


class VoiceCoach:
    """
    Gestor de avisos de voz sincronizado con el navegador (Edge TTS + Web Speech fallback).
    Inicia desactivado por defecto (opt-in) y solo emite recordatorios personales pasivos
    en cumplimiento estricto con las políticas de Riot Games (sin alertas de nivel enemigo
    ni órdenes tácticas de macro en vivo).
    """

    def __init__(self):
        self._muted = True
        self._next_id = 1
        self._triggered_milestones: set[str] = set()
        self._events: list[dict] = []
        self._lock = threading.Lock()
        self._last_deaths = 0
        self._death_timestamps: list[float] = []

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

    def clear_session_alerts(self):
        """Vacía completamente la lista de avisos visibles al cambiar de Demo/Auto o iniciar partida."""
        with self._lock:
            self._triggered_milestones.clear()
            self._events.clear()
            self._last_deaths = 0
            self._death_timestamps.clear()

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
        Evalúa únicamente recordatorios personales pasivos del propio jugador
        (Anti-Tilt por muertes seguidas y metas personales de disciplina).
        """
        p = prefs if isinstance(prefs, dict) else {}
        antitilt_on = bool(p.get("anti_tilt", True))

        # En ARAM las muertes son constantes y el CS de Grieta no aplica: desactivar avisos de muertes/CS
        game_mode = str(live_data.get("game_mode", "CLASSIC")).upper()
        queue_label = str(live_data.get("queue_label", "")).upper()
        if game_mode in ("ARAM", "KIWI") or "ARAM" in queue_label:
            return

        me = live_data.get("me", {})
        role = me.get("role", "")
        game_sec = float(live_data.get("game_time_sec", 0.0))
        deaths = int(me.get("deaths", 0))
        cs_min = float(me.get("cs_per_min", 0.0))

        # 1) Detector Anti-Tilt personal (2 muertes en <= 3 minutos)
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
                    "Dos muertes seguidas rápido: respira y juega más seguro unos minutos.",
                )
        elif deaths < self._last_deaths:
            self._last_deaths = deaths

        # 2) Recordatorios pasivos de metas personales (4 muertes / CS bajo al min 15)
        if deaths >= 4:
            self.trigger_once(
                "deaths_4",
                "Llevas cuatro muertes: cuida tu posicionamiento.",
            )

        if role == "ADC" and game_sec >= 15 * 60 and cs_min < 6.8:
            self.trigger_once(
                "min15_low_cs",
                "Tu promedio de farmeo está debajo de tu meta personal.",
            )
