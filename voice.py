import threading


class VoiceCoach:
    """
    Gestor de avisos de voz sincronizado con el navegador (Web Speech API).
    Emite eventos con ID incremental para que el frontend los lea en español
    con window.speechSynthesis sin bloqueos de hilos en Windows.
    """

    def __init__(self):
        self._muted = False
        self._next_id = 1
        self._triggered_milestones: set[str] = set()
        self._events: list[dict] = []
        self._lock = threading.Lock()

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
            # Limpia hitos y avisos visibles de partida conservando el contador incremental de IDs
            self._triggered_milestones = {
                k for k in self._triggered_milestones if k.startswith("cs:")
            }
            self._events.clear()

    def clear_session_alerts(self):
        """Vacía completamente la lista de avisos visibles al cambiar de Demo/Auto o iniciar partida."""
        with self._lock:
            self._triggered_milestones.clear()
            self._events.clear()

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

    def evaluate_live_milestones(self, live_data: dict):
        """Evalúa los 3 hitos exactos configurados por el usuario."""
        me = live_data.get("me", {})
        role = me.get("role", "")
        game_sec = float(live_data.get("game_time_sec", 0.0))
        deaths = int(me.get("deaths", 0))
        cs_min = float(me.get("cs_per_min", 0.0))

        # 1) Min 14:00 (si juega ADC)
        if role == "ADC" and game_sec >= 14 * 60:
            self.trigger_once(
                "min14_adc",
                "Minuto 14: rota a Mid, compra un Pink y no farmees sidelane solo.",
            )

        # 2) Al llegar a 4 muertes
        if deaths >= 4:
            self.trigger_once(
                "deaths_4",
                "Cuatro muertes: juega detrás de tu frontline.",
            )

        # 3) Min 15:00 si CS/min < 6.8 (como ADC)
        if role == "ADC" and game_sec >= 15 * 60 and cs_min < 6.8:
            self.trigger_once(
                "min15_low_cs",
                "Farm bajo: prioriza oleadas seguras en Mid.",
            )
