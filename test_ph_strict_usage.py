from datetime import date, timedelta
import unittest
from ph_strict_usage import usage_windows

class TestStrictUsage(unittest.TestCase):
    def setUp(self):
        self.games = [
            dict(league="NBA", player_id="7", game_id=str(i), team_id="21", final=True,
                 game_type="regular", did_not_play=False, minutes=20,
                 game_date=(date(2026, 11, 1)+timedelta(days=i)).isoformat())
            for i in range(16)]
        self.rows = [dict(g, method="official", usage_pct=20) for g in self.games]

    def run_window(self):
        return usage_windows(self.games, self.rows, league="NBA", player_id="7",
                             as_of="2026-12-13", method="official")

    def test_zero_is_data(self):
        self.rows[-1]["usage_pct"] = 0
        self.assertEqual(self.run_window()["usage_l15"], 18.6667)

    def test_missing_latest_cannot_pad(self):
        del self.rows[-1]
        out = self.run_window()
        self.assertIsNone(out["usage_l15"])
        self.assertEqual(out["usage_l15_observed"], 14)

    def test_cannot_mix_methods(self):
        self.rows[-1]["method"] = "calculated"
        self.assertIsNone(self.run_window()["usage_l15"])

    def test_conflicting_usage_rejected(self):
        self.rows.append(dict(self.rows[-1], usage_pct=10))
        self.assertIsNone(self.run_window()["usage_l15"])

    def test_real_dnp_not_counted(self):
        self.games[-1].update(minutes=0, did_not_play=True)
        del self.rows[-1]
        self.assertEqual(self.run_window()["usage_l15"], 20)

    def test_conflicting_spine_rejected(self):
        self.games.append(dict(self.games[-1], minutes=15))
        self.assertTrue(self.run_window()["appearance_conflict"])
        self.assertIsNone(self.run_window()["usage_l15"])

if __name__ == "__main__":
    unittest.main()
