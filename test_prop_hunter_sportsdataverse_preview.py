import unittest
from prop_hunter_sportsdataverse_preview import audit

DATE = "2026-05-08T23:30:00Z"

def fixture(**extra):
    return dict({"game_id": "1", "home_id": "2", "away_id": "3", "game_date_time": DATE,
                 "season": "2026", "season_type": "2", "status_type_completed": "true",
                 "status_type_state": "post", "status_type_name": "STATUS_FINAL",
                 "home_score": "80", "away_score": "74"}, **extra)

def player(**extra):
    return dict({"game_id": "1", "athlete_id": "4", "team_id": "2", "opponent_team_id": "3",
                 "game_date_time": DATE, "home_away": "home", "season": "2026",
                 "season_type": "2", "minutes": "00:17", "did_not_play": "false", "points": "0"}, **extra)

class TestReleasePreview(unittest.TestCase):
    def run_case(self, games, players):
        return audit(games, players, "2026")

    def test_zero_is_measured_missing_not_zero(self):
        p, r = self.run_case([fixture()], [player()])
        self.assertEqual(p[("1", "4")]["points"], 0)
        self.assertIsNone(p[("1", "4")]["rebounds"])
        self.assertEqual(r["official_usage_rows"], 0)

    def test_duplicate_player_across_teams_is_ambiguous(self):
        p, _ = self.run_case([fixture()], [player(), player(team_id="3", opponent_team_id="2", home_away="away")])
        self.assertFalse(p)

    def test_duplicate_schedule_rejected(self):
        self.assertFalse(self.run_case([fixture(), fixture()], [player()])[0])

    def test_exact_game_and_team_join(self):
        for r in (player(opponent_team_id="5"), player(game_date_time="2026-05-09T23:30:00Z"),
                  player(season_type="3"), player(home_away="away"), player(athlete_id="")):
            self.assertFalse(self.run_case([fixture()], [r])[0])

    def test_no_in_progress_dnp_or_rounded_zero(self):
        self.assertFalse(self.run_case([fixture(status_type_name="STATUS_IN_PROGRESS")], [player()])[0])
        for r in (player(did_not_play="true"), player(minutes="0.0"), player(did_not_play=""), player(minutes="--")):
            self.assertFalse(self.run_case([fixture()], [r])[0])

    def test_equal_instants_compare_with_offset(self):
        p, _ = self.run_case([fixture()], [player(game_date_time="2026-05-08T19:30:00-04:00")])
        self.assertTrue(p)


if __name__ == "__main__":
    unittest.main()
