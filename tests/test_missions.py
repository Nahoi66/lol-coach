"""
Suite de pruebas simuladas para el motor aislado missions.py (Misión Prioritaria de 5 Partidas).
Ejecutar con: python tests/test_missions.py
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import missions  # noqa: E402


def _mk_row(
    idx: int,
    *,
    cola: str = "Solo/Dúo",
    rol: str = "ADC",
    champ: str = "Ashe",
    deaths: int = 5,
    cs_min: float = 6.5,
    kp: float = 55.0,
    dur: float = 28.0,
    vision: float = 22.0,
    pinks: int = 2,
    match_id: str | None = None,
    fecha: str | None = None,
) -> dict:
    return {
        "Fecha": fecha or f"2026-12-{10 + (idx // 10):02d} {10 + (idx % 10):02d}:00",
        "Cola": cola,
        "Champ": champ,
        "Rol": rol,
        "K": 5,
        "D": deaths,
        "A": 7,
        "CS_min": cs_min,
        "KP": kp,
        "Duracion_min": dur,
        "Resultado": "V" if idx % 2 == 0 else "D",
        "LP_delta": "",
        "Match_ID": f"LA2_{1600000000 + idx}" if match_id is None else match_id,
        "Vision": vision,
        "Pinks": pinks,
    }


class TestTrainingMissions(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp_dir = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def _store_path(self, name: str = "acc_a") -> Path:
        return self.tmp_dir / name / "training_mission.json"

    def test_1_insufficient_sample_returns_collecting_baseline(self):
        rows = [_mk_row(i, rol="Top", champ="Ornn", deaths=4) for i in range(3)]
        res = missions.sync_training_mission(
            "Solo/Dúo", "Top", "Oro IV",
            rows_override=rows, ignored_ids_override=set(), store_path_override=self._store_path(),
        )
        self.assertEqual(res["status"], "collecting_baseline")
        self.assertEqual(res["valid_games"], 3)
        self.assertEqual(res["min_games"], 5)
        self.assertIsNone(res["active"])

    def test_2_all_five_roles_and_zero_cs_for_support(self):
        # TOP con CS muy bajo -> elige cs_min
        top_rows = [_mk_row(i, rol="Top", champ="Ornn", deaths=3, cs_min=4.2, kp=50, vision=24, pinks=2) for i in range(6)]
        r_top = missions.sync_training_mission("Solo/Dúo", "Top", "Oro II", rows_override=top_rows, ignored_ids_override=set(), store_path_override=self._store_path("top"))
        self.assertEqual(r_top["status"], "active")
        self.assertEqual(r_top["active"]["metric_key"], "cs_min")

        # JUNGLA con KP% muy bajo -> elige kp
        jg_rows = [_mk_row(i, rol="Jungla", champ="Vi", deaths=3, cs_min=6.4, kp=32, vision=32, pinks=3) for i in range(6)]
        r_jg = missions.sync_training_mission("Solo/Dúo", "Jungla", "Oro II", rows_override=jg_rows, ignored_ids_override=set(), store_path_override=self._store_path("jg"))
        self.assertEqual(r_jg["active"]["metric_key"], "kp")

        # MID con muertes muy altas -> elige deaths
        mid_rows = [_mk_row(i, rol="Mid", champ="Syndra", deaths=9, cs_min=7.0, kp=58, vision=25, pinks=2) for i in range(6)]
        r_mid = missions.sync_training_mission("Solo/Dúo", "Mid", "Platino IV", rows_override=mid_rows, ignored_ids_override=set(), store_path_override=self._store_path("mid"))
        self.assertEqual(r_mid["active"]["metric_key"], "deaths")

        # ADC con pinks en 0 -> elige pinks
        adc_rows = [_mk_row(i, rol="ADC", champ="Ashe", deaths=4, cs_min=7.2, kp=58, vision=26, pinks=0) for i in range(6)]
        r_adc = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro I", rows_override=adc_rows, ignored_ids_override=set(), store_path_override=self._store_path("adc"))
        self.assertEqual(r_adc["active"]["metric_key"], "pinks")

        # SOPORTE con CS=0.5 (irrelevante) y visión baja -> JAMÁS elige cs_min
        sup_rows = [_mk_row(i, rol="Support", champ="Nautilus", deaths=4, cs_min=0.5, kp=62, vision=22, pinks=4, dur=30.0) for i in range(6)]
        r_sup = missions.sync_training_mission("Solo/Dúo", "Support", "Oro I", rows_override=sup_rows, ignored_ids_override=set(), store_path_override=self._store_path("sup"))
        self.assertNotEqual(r_sup["active"]["metric_key"], "cs_min")
        self.assertEqual(r_sup["active"]["metric_key"], "vspm")

    def test_3_strict_exclusions_and_deduplication(self):
        sp = self._store_path("excl")
        base_rows = [_mk_row(i, rol="ADC", deaths=8, cs_min=6.8, kp=56, vision=22, pinks=2) for i in range(5)]
        r0 = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base_rows, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r0["status"], "active")
        self.assertEqual(r0["active"]["progress"], 0)

        # Inyectar ruido que DEBE ser ignorado + 1 sola partida válida duplicada (live_client + Match-V5)
        noisy_post = [
            _mk_row(20, cola="ARAM", rol="ADC", deaths=2),                           # excluida: ARAM
            _mk_row(21, cola="Normal", rol="ADC", deaths=2),                         # excluida: Normal
            _mk_row(22, cola="Solo/Dúo", rol="ADC", deaths=0, dur=3.5),              # excluida: remake 3.5m
            _mk_row(23, cola="Solo/Dúo", rol="ADC", deaths=1, dur=8.0),              # excluida: corta 8.0m
            _mk_row(24, cola="Solo/Dúo", rol="Support", champ="Braum", deaths=2),    # excluida: autofill otro rol
            _mk_row(25, cola="Solo/Dúo", rol="ADC", deaths=3, match_id=""),          # excluida: live_client sin Match_ID
            _mk_row(26, cola="Solo/Dúo", rol="ADC", deaths=3, match_id="LA2_9991"),  # VÁLIDA #1
            _mk_row(26, cola="Solo/Dúo", rol="ADC", deaths=3, match_id="LA2_9991"),  # duplicado mismo Match_ID
            _mk_row(27, cola="Solo/Dúo", rol="ADC", deaths=3, match_id="LA2_9992"),  # excluida por ignored_ids
        ]
        r1 = missions.sync_training_mission(
            "Solo/Dúo", "ADC", "Oro IV",
            rows_override=base_rows + noisy_post,
            ignored_ids_override={"LA2_9992"},
            store_path_override=sp,
        )
        self.assertEqual(r1["active"]["progress"], 1)
        self.assertEqual([m["match_id"] for m in r1["active"]["counted_matches"]], ["LA2_9991"])

    def test_4_queue_separation_and_account_isolation(self):
        sp_a = self._store_path("account_a")
        sp_b = self._store_path("account_b")

        solo_rows_a = [_mk_row(i, cola="Solo/Dúo", rol="ADC", deaths=8) for i in range(5)]
        flex_rows_a = [_mk_row(100 + i, cola="Flexible", rol="Support", deaths=4, vision=20, dur=30.0, pinks=4, kp=62) for i in range(5)]
        all_a = solo_rows_a + flex_rows_a

        ra_solo = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro III", rows_override=all_a, ignored_ids_override=set(), store_path_override=sp_a)
        ra_flex = missions.sync_training_mission("Flexible", "Support", "Oro II", rows_override=all_a, ignored_ids_override=set(), store_path_override=sp_a)
        self.assertEqual(ra_solo["active"]["role"], "ADC")
        self.assertEqual(ra_flex["active"]["role"], "Support")
        self.assertNotEqual(ra_solo["active"]["id"], ra_flex["active"]["id"])

        # Cuenta B sin partidas -> collecting_baseline (aislamiento total respecto a Cuenta A)
        rb_solo = missions.sync_training_mission("Solo/Dúo", "ADC", "Plata I", rows_override=[], ignored_ids_override=set(), store_path_override=sp_b)
        self.assertEqual(rb_solo["status"], "collecting_baseline")
        self.assertEqual(rb_solo["valid_games"], 0)

    def test_5_freeze_rule_during_active_cycle(self):
        sp = self._store_path("freeze")
        base_rows = [_mk_row(i, rol="ADC", deaths=8, cs_min=7.0, kp=58, vision=22, pinks=2) for i in range(5)]
        r0 = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base_rows, ignored_ids_override=set(), store_path_override=sp)
        locked_id = r0["active"]["id"]
        locked_metric = r0["active"]["metric_key"]
        locked_target = r0["active"]["target_value"]

        # Aunque el jugador pase a jugar Support o lleguen filas live_client incompletas, la misión NO cambia
        post_incomplete = [_mk_row(30, rol="ADC", deaths=2, match_id="")]
        r1 = missions.sync_training_mission("Solo/Dúo", "Support", "Platino IV", rows_override=base_rows + post_incomplete, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r1["status"], "active")
        self.assertEqual(r1["active"]["id"], locked_id)
        self.assertEqual(r1["active"]["role"], "ADC")
        self.assertEqual(r1["active"]["metric_key"], locked_metric)
        self.assertEqual(r1["active"]["target_value"], locked_target)
        self.assertEqual(r1["active"]["progress"], 0)

    def test_6_close_5_of_5_completed_and_renew_preserves_history(self):
        sp = self._store_path("close_ok")
        base_rows = [_mk_row(i, rol="ADC", deaths=8, cs_min=7.0, kp=58, vision=24, pinks=2) for i in range(5)]
        r0 = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base_rows, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r0["active"]["metric_key"], "deaths")

        # 5 partidas válidas cumpliendo muertes SIN volverse pasivo (mismo CS y KP)
        post_good = [_mk_row(50 + i, rol="ADC", deaths=4, cs_min=7.1, kp=59, vision=25, pinks=2) for i in range(5)]
        r_done = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base_rows + post_good, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_done["status"], "completed_cycle")
        closed = r_done["last_closed"]
        self.assertEqual(closed["result"], "completed")
        self.assertEqual(closed["before_avg"], 8.0)
        self.assertEqual(closed["during_avg"], 4.0)
        self.assertEqual(closed["delta"], -4.0)
        self.assertIsNone(closed["anti_gaming_note"])
        self.assertEqual(len(r_done["history"]), 1)

        # Verificar que sin pulsar renovar sigue en completed_cycle (cierre manual 5/5)
        r_stay = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base_rows + post_good, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_stay["status"], "completed_cycle")
        self.assertIsNone(r_stay["active"])
        self.assertEqual(r_stay["last_closed"]["id"], closed["id"])

        # Renovar misión conserva intacto history
        r_new = missions.renew_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base_rows + post_good, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_new["status"], "active")
        self.assertEqual(len(r_new["history"]), 1)

    def test_7_anti_gaming_deaths_passive_warning(self):
        sp = self._store_path("ag_deaths")
        base_rows = [_mk_row(i, rol="ADC", deaths=8, cs_min=7.0, kp=58, vision=22, pinks=2) for i in range(5)]
        missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base_rows, ignored_ids_override=set(), store_path_override=sp)

        # Baja muertes a 2.0, pero KP cae 58% -> 35% (-23 pts) y CS/m cae 7.0 -> 5.2 (-1.8)
        passive_5 = [_mk_row(60 + i, rol="ADC", deaths=2, cs_min=5.2, kp=35, vision=22, pinks=2) for i in range(5)]
        r_done = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base_rows + passive_5, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_done["status"], "completed_cycle")
        self.assertEqual(r_done["last_closed"]["result"], "completed_passive_warning")
        self.assertIsNotNone(r_done["last_closed"]["anti_gaming_note"])

    def test_8_anti_gaming_pinks_with_collapsed_vspm(self):
        sp = self._store_path("ag_pinks")
        # Baseline: 0 pinks, VSPM sólido (24/30 = 0.80) -> elige pinks
        base_rows = [_mk_row(i, rol="ADC", deaths=4, cs_min=7.2, kp=58, vision=24, pinks=0, dur=30.0) for i in range(5)]
        r0 = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro I", rows_override=base_rows, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r0["active"]["metric_key"], "pinks")

        # Compra 3 pinks/p pero VSPM desplomado (9/30 = 0.30) -> NO puede marcar 'completed'
        fake_pinks_5 = [_mk_row(70 + i, rol="ADC", deaths=4, cs_min=7.2, kp=58, vision=9, pinks=3, dur=30.0) for i in range(5)]
        r_done = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro I", rows_override=base_rows + fake_pinks_5, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_done["status"], "completed_cycle")
        self.assertEqual(r_done["last_closed"]["result"], "completed_passive_warning")
        self.assertIn("Visión/min", r_done["last_closed"]["anti_gaming_note"])

    def test_9_deleting_counted_match_via_ignored_ids_reverts_progress(self):
        sp = self._store_path("del_match")
        base_rows = [_mk_row(i, rol="Mid", champ="Ahri", deaths=8, cs_min=7.0, kp=58, vision=22, pinks=2) for i in range(5)]
        missions.sync_training_mission("Solo/Dúo", "Mid", "Oro III", rows_override=base_rows, ignored_ids_override=set(), store_path_override=sp)

        post_3 = [_mk_row(80 + i, rol="Mid", champ="Ahri", deaths=4, match_id=f"LA2_770{i}") for i in range(3)]
        r_3 = missions.sync_training_mission("Solo/Dúo", "Mid", "Oro III", rows_override=base_rows + post_3, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_3["active"]["progress"], 3)

        # El jugador borra LA2_7701 con 🗑️ (entra en ignored_match_ids.json) -> baja limpio a 2/5
        r_2 = missions.sync_training_mission("Solo/Dúo", "Mid", "Oro III", rows_override=base_rows + post_3, ignored_ids_override={"LA2_7701"}, store_path_override=sp)
        self.assertEqual(r_2["active"]["progress"], 2)
        self.assertEqual([m["match_id"] for m in r_2["active"]["counted_matches"]], ["LA2_7700", "LA2_7702"])

    def test_10_deaths_prioritized_over_pinks_when_deaths_critical(self):
        sp = self._store_path("prio_deaths")
        # 0.0 pinks + 8.0 muertes/p en ADC Oro -> debe priorizar deaths sobre pinks
        rows = [_mk_row(i, rol="ADC", champ="Ashe", deaths=8, cs_min=6.5, kp=56, vision=22, pinks=0) for i in range(6)]
        res = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=rows, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(res["status"], "active")
        self.assertEqual(res["active"]["metric_key"], "deaths")

    def test_11_control1_persistence_across_restart_3of5_and_5of5(self):
        import json
        sp = self._store_path("persist_restart")
        solo_base = [_mk_row(i, cola="Solo/Dúo", rol="ADC", deaths=8) for i in range(5)]
        solo_post = [_mk_row(20 + i, cola="Solo/Dúo", rol="ADC", deaths=4) for i in range(3)]
        flex_base = [_mk_row(100 + i, cola="Flexible", rol="Support", deaths=8, vision=45, pinks=3, kp=60) for i in range(5)]
        flex_post = [_mk_row(120 + i, cola="Flexible", rol="Support", deaths=4, vision=48, pinks=3, kp=62) for i in range(5)]
        all_rows = solo_base + solo_post + flex_base + flex_post

        # Primera ejecución: Solo/Dúo 3/5 active, Flexible 5/5 awaiting_renewal
        missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=solo_base, ignored_ids_override=set(), store_path_override=sp)
        missions.sync_training_mission("Flexible", "Support", "Oro II", rows_override=flex_base, ignored_ids_override=set(), store_path_override=sp)
        missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=all_rows, ignored_ids_override=set(), store_path_override=sp)
        missions.sync_training_mission("Flexible", "Support", "Oro II", rows_override=all_rows, ignored_ids_override=set(), store_path_override=sp)

        # Simular cierre/reinicio releyendo JSON desde disco
        raw = json.loads(sp.read_text(encoding="utf-8"))
        self.assertEqual(raw["Solo/Dúo"]["active"]["progress"], 3)
        self.assertFalse(raw["Solo/Dúo"]["awaiting_renewal"])
        self.assertIsNone(raw["Flexible"]["active"])
        self.assertTrue(raw["Flexible"]["awaiting_renewal"])
        self.assertEqual(len(raw["Flexible"]["history"]), 1)

        r_solo_re = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=all_rows, ignored_ids_override=set(), store_path_override=sp)
        r_flex_re = missions.sync_training_mission("Flexible", "Support", "Oro II", rows_override=all_rows, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_solo_re["status"], "active")
        self.assertEqual(r_solo_re["active"]["progress"], 3)
        self.assertEqual(r_flex_re["status"], "completed_cycle")
        self.assertEqual(len(r_flex_re["history"]), 1)

    def test_12_control2_late_sync_unordered_and_missing_metrics_never_zero(self):
        sp = self._store_path("late_429")
        base = [_mk_row(i, rol="ADC", deaths=8) for i in range(5)]
        missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base, ignored_ids_override=set(), store_path_override=sp)

        # Partidas desordenadas + duplicado live_client + métricas ausentes ("" / None)
        incomplete_rows = [
            {**_mk_row(30, rol="ADC", match_id="LA2_8001"), "D": ""},          # D ausente -> NO contar como 0
            {**_mk_row(31, rol="ADC", match_id="LA2_8002"), "CS_min": None},   # CS_min ausente -> NO contar como 0
            {**_mk_row(32, rol="ADC", match_id="LA2_8003"), "KP": ""},         # KP ausente -> NO contar
            {**_mk_row(33, rol="ADC", match_id="LA2_8004"), "Vision": None},   # Vision ausente -> NO contar
            {**_mk_row(34, rol="ADC", match_id="LA2_8005"), "Pinks": ""},      # Pinks ausente -> NO contar
            _mk_row(36, rol="ADC", deaths=4, match_id="LA2_8010"),             # Válida (más nueva primero)
            _mk_row(35, rol="ADC", deaths=5, match_id=""),                     # live_client sin Match_ID
            _mk_row(35, rol="ADC", deaths=5, match_id="LA2_8009"),             # Válida (llega desordenada)
            _mk_row(35, rol="ADC", deaths=5, match_id="LA2_8009"),             # Duplicada
        ]
        r = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base + incomplete_rows, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r["active"]["progress"], 2)
        self.assertEqual([m["match_id"] for m in r["active"]["counted_matches"]], ["LA2_8009", "LA2_8010"])
        self.assertEqual(r["active"]["current_avg"], 4.5)

    def test_13_control3_rank_change_mid_mission_stays_frozen(self):
        sp = self._store_path("rank_freeze")
        base = [_mk_row(i, rol="ADC", deaths=8) for i in range(5)]
        r0 = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base, ignored_ids_override=set(), store_path_override=sp)
        orig_target = r0["active"]["target_value"]
        orig_base = r0["active"]["baseline_value"]
        orig_rank = r0["active"]["rank_at_start"]

        post_2 = [_mk_row(40 + i, rol="ADC", deaths=4) for i in range(2)]
        # Ascenso a Platino IV a mitad de misión (2/5)
        r_up = missions.sync_training_mission("Solo/Dúo", "ADC", "Platino IV", rows_override=base + post_2, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_up["active"]["target_value"], orig_target)
        self.assertEqual(r_up["active"]["baseline_value"], orig_base)
        self.assertEqual(r_up["active"]["rank_at_start"], orig_rank)

        # Descenso a Plata I a mitad de misión (2/5)
        r_down = missions.sync_training_mission("Solo/Dúo", "ADC", "Plata I", rows_override=base + post_2, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_down["active"]["target_value"], orig_target)
        self.assertEqual(r_down["active"]["baseline_value"], orig_base)
        self.assertEqual(r_down["active"]["rank_at_start"], orig_rank)

    def test_14_control4_concurrency_12_threads_zero_corruption(self):
        import json
        from concurrent.futures import ThreadPoolExecutor
        sp = self._store_path("concurrency")
        base = [_mk_row(i, rol="ADC", deaths=8) for i in range(5)]
        post_2 = [_mk_row(50 + i, rol="ADC", deaths=4) for i in range(2)]
        all_rows = base + post_2
        missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base, ignored_ids_override=set(), store_path_override=sp)

        def _worker(_):
            return missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=all_rows, ignored_ids_override=set(), store_path_override=sp)

        with ThreadPoolExecutor(max_workers=12) as ex:
            results = list(ex.map(_worker, range(24)))
        self.assertTrue(all(r["status"] == "active" and r["active"]["progress"] == 2 for r in results))
        # JSON en disco íntegro y sin archivos .tmp huérfanos
        parsed = json.loads(sp.read_text(encoding="utf-8"))
        self.assertEqual(parsed["Solo/Dúo"]["active"]["progress"], 2)
        self.assertEqual(list(sp.parent.glob("*.tmp")), [])

    def test_15_out_of_order_5th_and_6th_match_with_disk_restart(self):
        import json
        # Sub-caso A: En 4/5 llega primero la 6ª (más reciente) -> cierra en 5/5 inmutable;
        # luego tras reinicio/relectura de disco llega tardía la 5ª (más antigua) -> jamás cuenta 6 ni altera el cierre.
        sp_a = self._store_path("out_of_order_split")
        base = [_mk_row(i, rol="ADC", deaths=8) for i in range(5)]
        missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base, ignored_ids_override=set(), store_path_override=sp_a)

        m1_to_4 = [_mk_row(20 + i, rol="ADC", deaths=3, match_id=f"LA2_900{i+1}") for i in range(4)]
        m5_older = _mk_row(24, rol="ADC", deaths=4, match_id="LA2_9005")
        m6_newer = _mk_row(25, rol="ADC", deaths=2, match_id="LA2_9006")

        r4 = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base + m1_to_4, ignored_ids_override=set(), store_path_override=sp_a)
        self.assertEqual(r4["active"]["progress"], 4)

        # Llega primero la 6ª (más reciente) antes que la 5ª -> cierra exactamente en 5/5
        r_close = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base + m1_to_4 + [m6_newer], ignored_ids_override=set(), store_path_override=sp_a)
        self.assertEqual(r_close["status"], "completed_cycle")
        self.assertEqual(len(r_close["last_closed"]["counted_matches"]), 5)
        self.assertEqual([m["match_id"] for m in r_close["last_closed"]["counted_matches"]], ["LA2_9001", "LA2_9002", "LA2_9003", "LA2_9004", "LA2_9006"])

        # Simular reinicio / relectura directa de disco + llegada tardía de la 5ª
        disk_state = json.loads(sp_a.read_text(encoding="utf-8"))
        self.assertTrue(disk_state["Solo/Dúo"]["awaiting_renewal"])
        r_after_late = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base + m1_to_4 + [m6_newer, m5_older], ignored_ids_override=set(), store_path_override=sp_a)
        self.assertEqual(r_after_late["status"], "completed_cycle")
        self.assertEqual(len(r_after_late["last_closed"]["counted_matches"]), 5)
        self.assertEqual(len(r_after_late["history"]), 1)

        # Sub-caso B: En 4/5 llegan 6ª y 5ª en el mismo lote desordenadas (6ª primero en la lista)
        # -> orden cronológico ascendente elige exactamente las 5 cronológicas [M1..M5], nunca 6.
        sp_b = self._store_path("out_of_order_batch")
        missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base, ignored_ids_override=set(), store_path_override=sp_b)
        missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base + m1_to_4, ignored_ids_override=set(), store_path_override=sp_b)
        r_batch = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV", rows_override=base + m1_to_4 + [m6_newer, m5_older], ignored_ids_override=set(), store_path_override=sp_b)
        self.assertEqual(r_batch["status"], "completed_cycle")
        self.assertEqual([m["match_id"] for m in r_batch["last_closed"]["counted_matches"]], ["LA2_9001", "LA2_9002", "LA2_9003", "LA2_9004", "LA2_9005"])

    def test_16_champ_swap_within_same_role_stays_coherent(self):
        sp = self._store_path("champ_swap_top")
        # Baseline en TOP jugando Ornn (muertes altas para activar misión de muertes en TOP)
        base = [_mk_row(i, rol="TOP", champ="Ornn", deaths=8, cs_min=6.5, kp=55, vision=18, pinks=1) for i in range(5)]
        r0 = missions.sync_training_mission("Solo/Dúo", "TOP", "Oro IV", rows_override=base, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r0["status"], "active")
        self.assertEqual(r0["active"]["role"], "Top")
        self.assertEqual(r0["active"]["metric_key"], "deaths")
        orig_target = r0["active"]["target_value"]

        # Ciclo de 5 partidas en TOP mezclando 3p Ornn + 2p Camille (mismo rol TOP)
        cycle_rows = [
            _mk_row(20, rol="TOP", champ="Ornn", deaths=3, cs_min=6.6, kp=58, match_id="LA2_9501"),
            _mk_row(21, rol="TOP", champ="Ornn", deaths=4, cs_min=6.4, kp=54, match_id="LA2_9502"),
            _mk_row(22, rol="TOP", champ="Ornn", deaths=3, cs_min=6.8, kp=60, match_id="LA2_9503"),
            _mk_row(23, rol="TOP", champ="Camille", deaths=4, cs_min=7.1, kp=52, match_id="LA2_9504"),
            _mk_row(24, rol="TOP", champ="Camille", deaths=3, cs_min=7.3, kp=56, match_id="LA2_9505"),
        ]
        r_end = missions.sync_training_mission("Solo/Dúo", "TOP", "Oro IV", rows_override=base + cycle_rows, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r_end["status"], "completed_cycle")
        closed = r_end["last_closed"]
        self.assertEqual(closed["role"], "Top")
        self.assertEqual(closed["target_value"], orig_target)
        self.assertEqual(len(closed["counted_matches"]), 5)
        self.assertEqual([m["champ"] for m in closed["counted_matches"]], ["Ornn", "Ornn", "Ornn", "Camille", "Camille"])
        self.assertAlmostEqual(closed["during_avg"], 3.4, places=2)
        self.assertEqual(closed["result"], "completed")

    def test_17_active_mission_immutability_under_history_shrink_and_partial_sync(self):
        sp = self._store_path("immutability_shrink")
        base_20 = [_mk_row(i, rol="ADC", champ="Ashe", deaths=8, cs_min=6.2, kp=45, vision=14, pinks=0) for i in range(20)]
        r0 = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV (56 LP)", rows_override=base_20, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r0["status"], "active")
        # 1 partida contada (1/5)
        m1 = _mk_row(30, rol="ADC", champ="Lucian", deaths=4, cs_min=6.3, kp=40, vision=18, pinks=0, match_id="LA2_9701")
        r1 = missions.sync_training_mission("Solo/Dúo", "ADC", "Oro IV (56 LP)", rows_override=base_20 + [m1], ignored_ids_override=set(), store_path_override=sp)
        snap = dict(r1["active"])
        self.assertEqual(snap["progress"], 1)
        self.assertEqual(snap["baseline_games"], 20)

        # Simular reducción del historial (20 -> 15) + cambio de rol/rango reportado + sync parcial en 1/5
        shrunk_15 = base_20[5:] + [m1]
        r2 = missions.sync_training_mission("Solo/Dúo", "Support", "Platino IV (10 LP)", rows_override=shrunk_15, ignored_ids_override=set(), store_path_override=sp)
        self.assertEqual(r2["status"], "active")
        act = r2["active"]
        self.assertEqual(act["id"], snap["id"])
        self.assertEqual(act["target_value"], snap["target_value"])
        self.assertEqual(act["baseline_value"], snap["baseline_value"])
        self.assertEqual(act["baseline_games"], snap["baseline_games"])
        self.assertEqual(act["baseline_match_ids"], snap["baseline_match_ids"])
        self.assertEqual(act["rank_at_start"], snap["rank_at_start"])
        self.assertEqual(act["progress"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
