import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from riot_api import is_partial_or_degraded_profile


class TestProfilePartialGuard(unittest.TestCase):
    def setUp(self):
        self.valid_prev = {
            "ok": True,
            "riot_id": "PLN YolaKeria#666",
            "games_analyzed": 15,
            "avg_dmg_share": 20.1,
            "avg_gold_share": 21.4,
            "avg_dpm": 759,
            "avg_gpm": 437,
        }

    def test_1_partial_flag_true_rejects_and_preserves_cache(self):
        partial_9 = {
            "ok": True,
            "riot_id": "PLN YolaKeria#666",
            "partial": True,
            "expected_matches": 20,
            "games_analyzed": 9,
            "avg_dmg_share": None,
            "avg_gold_share": None,
            "avg_dpm": None,
            "avg_gpm": None,
        }
        is_deg, msg = is_partial_or_degraded_profile(partial_9, self.valid_prev)
        self.assertTrue(is_deg)
        self.assertIn("Respuesta parcial", msg)

    def test_2_sharp_drop_15_to_8_same_account_rejects(self):
        drop_8 = {
            "ok": True,
            "riot_id": "PLN YolaKeria#666",
            "partial": False,
            "games_analyzed": 8,
            "avg_dmg_share": 18.0,
            "avg_gold_share": 19.0,
            "avg_dpm": 620,
            "avg_gpm": 400,
        }
        is_deg, _ = is_partial_or_degraded_profile(drop_8, self.valid_prev)
        self.assertTrue(is_deg)

    def test_3_empty_none_dash_kpis_rejects(self):
        empty_kpis = {
            "ok": True,
            "riot_id": "PLN YolaKeria#666",
            "partial": False,
            "games_analyzed": 15,
            "avg_dmg_share": "--",
            "avg_gold_share": None,
            "avg_dpm": 0,
            "avg_gpm": "",
        }
        is_deg, msg = is_partial_or_degraded_profile(empty_kpis, self.valid_prev)
        self.assertTrue(is_deg)
        self.assertIn("KPIs incompletos", msg)

    def test_4_valid_complete_update_accepts(self):
        good_16 = {
            "ok": True,
            "riot_id": "PLN YolaKeria#666",
            "partial": False,
            "expected_matches": 20,
            "games_analyzed": 16,
            "avg_dmg_share": 21.0,
            "avg_gold_share": 21.8,
            "avg_dpm": 780,
            "avg_gpm": 445,
        }
        is_deg, msg = is_partial_or_degraded_profile(good_16, self.valid_prev)
        self.assertFalse(is_deg)
        self.assertEqual(msg, "")

    def test_5_account_switch_with_smaller_sample_accepts(self):
        other_acc = {
            "ok": True,
            "riot_id": "OtraCuenta#LAS",
            "partial": False,
            "expected_matches": 8,
            "games_analyzed": 8,
            "avg_dmg_share": 19.5,
            "avg_gold_share": 20.1,
            "avg_dpm": 650,
            "avg_gpm": 410,
        }
        is_deg, msg = is_partial_or_degraded_profile(other_acc, self.valid_prev)
        self.assertFalse(is_deg)
        self.assertEqual(msg, "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
