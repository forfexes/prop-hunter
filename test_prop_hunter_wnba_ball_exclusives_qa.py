import unittest
from prop_hunter_wnba_ball_exclusives_qa import compare_boxscore


class BallExclusivesQA(unittest.TestCase):
    def setUp(self):
        self.expected = {
            "espn_event_id": "401918311", "wnba_game_id": "1042600307",
            "game_date": "2026-10-31", "final": True,
            "home": dict(abbr="GS", score=68, fga=64, fta=16, player_credited_tov=9,
                         team_only_tov=2, total_tov=11),
            "away": dict(abbr="ATL", score=63, fga=69, fta=15, player_credited_tov=10,
                         team_only_tov=2, total_tov=12),
        }
        def summary(abbr, fields):
            keys = ("FG", "FT", "Turnovers", "Team Turnovers", "Total Turnovers")
            return dict(abbr=abbr, stats=[dict(label=k, value=v) for k, v in zip(keys, fields)])
        self.payload = dict(source="BTL_DATA_PRIV", league="wnba", event="401918311", box_score={
            "game": dict(id="401918311", date="2026-11-01T00:00Z", state="post",
                         home=dict(abbr="GS", score="68"), away=dict(abbr="ATL", score="63")),
            "teams": [summary("ATL", ["23-69", "11-15", "10", "2", "12"]),
                      summary("GS", ["24-64", "15-16", "9", "2", "11"])],
            "players": [{"columns": ["MIN"], "totals": ["200"]}],
        })

    def test_documented_shape_and_eastern_rollover(self):
        self.assertTrue(compare_boxscore(self.payload, self.expected)["all_matched"])
        self.expected["game_date"] = "2026-11-01"
        with self.assertRaisesRegex(ValueError, "Eastern"):
            compare_boxscore(self.payload, self.expected)

    def test_swapped_team_identity_rejected(self):
        self.expected["home"]["abbr"] = "ATL"
        with self.assertRaisesRegex(ValueError, "team or final score"):
            compare_boxscore(self.payload, self.expected)

    def test_credited_vs_total_cannot_be_interchanged(self):
        self.expected["home"]["player_credited_tov"] = 11
        flags = compare_boxscore(self.payload, self.expected)["compared"]["home"]
        self.assertFalse(flags["player_credited_tov"])
        self.assertTrue(flags["total_tov"])

    def test_optional_turnovers_remain_missing_not_zero(self):
        self.payload["box_score"]["teams"][1]["stats"] = self.payload["box_score"]["teams"][1]["stats"][:2]
        self.expected["home"]["team_only_tov"] = 0
        self.assertFalse(compare_boxscore(self.payload, self.expected)["compared"]["home"]["team_only_tov"])
        for key in ("player_credited_tov", "team_only_tov", "total_tov"):
            del self.expected["home"][key]
        self.assertTrue(compare_boxscore(self.payload, self.expected)["all_matched"])

    def test_inconsistent_provider_stats_rejected(self):
        self.payload["box_score"]["teams"][1]["stats"][-1]["value"] = "9"
        with self.assertRaisesRegex(ValueError, "subtotals"):
            compare_boxscore(self.payload, self.expected)

    def test_wrong_provider_id_or_live_rejected(self):
        game = self.payload["box_score"]["game"]
        game["id"] = "401918310"
        with self.assertRaisesRegex(ValueError, "identity"):
            compare_boxscore(self.payload, self.expected)
        game["id"], game["state"] = "401918311", "in"
        with self.assertRaisesRegex(ValueError, "final"):
            compare_boxscore(self.payload, self.expected)
