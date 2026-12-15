import unittest

from prop_hunter_wnba_shooting_qa import compare_shooting


class ShootingQA(unittest.TestCase):
    def setUp(self):
        self.id = "1022600001"
        self.day = "2026-05-08"
        self.fixture = dict(wnba_game_id=self.id, game_date=self.day, final=True, ots=0,
                            home=dict(score=3, fga=1, fta=2), away=dict(score=2, fga=1, fta=0))
        home = [0] * 16
        home[4], home[5], home[6], home[8] = 1, 3, 2, 4
        away = [0] * 16
        away[0], away[1], away[8] = 1, 2, 6
        self.stint = [list("abcde"), list("fghij"), 2400, 3, 2, home, away]
        self.data = {self.id: dict(date=self.day, stints=[self.stint])}

    def test_matches_only_fga_and_fta(self):
        report = compare_shooting(self.data, self.fixture)
        self.assertTrue(report["all_matched"])
        self.assertEqual(report["compared"]["home"], dict(fga=True, fta=True))
        self.assertNotIn("turnover", str(report))

    def test_mismatch_is_flagged(self):
        self.fixture["home"]["fta"] = 3
        report = compare_shooting(self.data, self.fixture)
        self.assertFalse(report["all_matched"])
        self.assertFalse(report["compared"]["home"]["fta"])

    def test_player_credited_turnovers_neither_total_nor_system_adjusted(self):
        self.fixture["home"].update(player_credited_tov=4, total_tov=6)
        self.fixture["away"].update(player_credited_tov=6, total_tov=7)
        self.stint[5][15], self.stint[6][15] = 2, 1
        report = compare_shooting(self.data, self.fixture)
        self.assertTrue(report["all_matched"])
        self.assertTrue(report["compared"]["home"]["player_credited_tov"])
        self.assertNotIn("total_tov", str(report))
        self.fixture["home"]["player_credited_tov"] = 6
        self.assertFalse(compare_shooting(self.data, self.fixture)["all_matched"])

    def test_turnover_input_must_be_explicit_on_both_sides(self):
        self.fixture["home"]["player_credited_tov"] = 4
        with self.assertRaisesRegex(ValueError, "both teams"):
            compare_shooting(self.data, self.fixture)

    def test_manual_att_benchmark_subtracts_team_only_and_never_drives_qa(self):
        self.fixture["home"]["player_credited_tov"] = 4
        self.fixture["away"]["player_credited_tov"] = 6
        self.fixture["att_benchmark"] = {
            "home": {"total_tov": 6, "team_only_tov": 2},
            "away": {"total_tov": 9, "team_only_tov": 1},
        }
        report = compare_shooting(self.data, self.fixture)
        self.assertTrue(report["all_matched"])
        self.assertEqual(report["att_benchmark"]["player_credited_tov_matches"], {"home": True, "away": False})
        self.fixture["att_benchmark"]["home"]["team_only_tov"] = 7
        with self.assertRaisesRegex(ValueError, "exceed total"):
            compare_shooting(self.data, self.fixture)

    def test_overtime(self):
        self.stint[2] += 300
        with self.assertRaisesRegex(ValueError, "elapsed"):
            compare_shooting(self.data, self.fixture)
        self.fixture["ots"] = 1
        self.assertTrue(compare_shooting(self.data, self.fixture)["all_matched"])

    def test_time_adjustment_excluded(self):
        self.stint[2] = -1
        with self.assertRaisesRegex(ValueError, "clock"):
            compare_shooting(self.data, self.fixture)

    def test_game_date_mismatch(self):
        self.fixture["game_date"] = "2026-05-09"
        with self.assertRaisesRegex(ValueError, "game/date"):
            compare_shooting(self.data, self.fixture)

    def test_wrong_side_does_not_match(self):
        self.fixture["home"], self.fixture["away"] = self.fixture["away"], self.fixture["home"]
        with self.assertRaisesRegex(ValueError, "final score"):
            compare_shooting(self.data, self.fixture)

    def test_no_live_fixture(self):
        self.fixture["final"] = False
        with self.assertRaisesRegex(ValueError, "final fixtures"):
            compare_shooting(self.data, self.fixture)


if __name__ == "__main__":
    unittest.main()
