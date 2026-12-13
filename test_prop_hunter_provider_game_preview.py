import unittest
from copy import deepcopy
from prop_hunter_provider_game_preview import preview


def game():
    return {"status_state": "final", "id": 24, "team_ids": [5, 9]}


def player():
    return {"game": {"id": 24}, "team": {"id": 5}, "player": {"id": 31}}


def nhl(**changes):
    return dict({"GameID": 24, "TeamID": 5, "PlayerID": 31, "Games": 1,
                 "Minutes": 0, "Seconds": 14, "Blocks": 0.0,
                 "PowerPlayGoals": 1, "PowerPlayAssists": 2}, **changes)


class ProviderGameTest(unittest.TestCase):
    def nba(self, usage=.34, **extra):
        return {"game": game(), "advanced": [dict(player(), usage_percentage=usage)],
                "standard": [dict(player(), min="00:19", **extra)]}

    def test_nba_short_appearance(self):
        self.assertEqual(preview("nba", self.nba(), approved=True)[0]["usage_pct"], 34)

    def test_zero_usage_is_observed(self):
        self.assertEqual(preview("nba", self.nba(0), approved=True)[0]["usage_pct"], 0)

    def test_nba_skip_dnp(self):
        self.assertEqual(preview("nba", self.nba(didNotPlay=True), approved=True), [])

    def test_nba_no_key_guess(self):
        payload = self.nba()
        payload["standard"][0]["team"]["id"] = 9
        self.assertEqual(preview("nba", payload, approved=True), [])

    def test_duplicate_rows_not_silently_used(self):
        payload = self.nba()
        payload["standard"].append(deepcopy(payload["standard"][0]))
        self.assertEqual(preview("nba", payload, approved=True), [])

    def test_conflicting_team_is_not_a_second_appearance(self):
        payload = self.nba()
        payload["advanced"].append(dict(player(), team={"id": 9}, usage_percentage=.35))
        self.assertEqual(preview("nba", payload, approved=True), [])
        rows = [nhl(), nhl(TeamID=9)]
        self.assertEqual(preview("nhl", {"game": game(), "standard": rows}, approved=True), [])

    def test_nba_invalid_usage(self):
        for val in (None, 34, True, "-0.2", float("nan"), float("inf")):
            self.assertEqual(preview("nba", self.nba(val), approved=True), [])

    def test_wnba_full_game_only(self):
        payload = self.nba()
        row = dict(player(), period=0, stats={"advanced": {"usage_percentage": .153}})
        payload["advanced"] = [row, dict(row, period=1), dict(row, period=False)]
        self.assertEqual([r["usage_pct"] for r in preview("wnba", payload, approved=True)], [15.3])

    def test_nhl_exact_blocks_and_ppp(self):
        row = preview("nhl", {"game": game(), "standard": [nhl()]}, approved=True)[0]
        self.assertEqual((row["blocked_shots"], row["power_play_points"]), (0, 3))

    def test_nhl_missing_and_scrambled(self):
        row = preview("nhl", {"game": game(), "standard": [nhl(Blocks=1.4, PowerPlayAssists=0)]}, approved=True)[0]
        self.assertEqual((row["blocked_shots"], row["power_play_points"]), (None, 1))
        row = preview("nhl", {"game": game(), "standard": [nhl(PowerPlayAssists=None)]}, approved=True)[0]
        self.assertIsNone(row["power_play_points"])

    def test_nhl_excludes_benched_and_conflicts(self):
        for rows in ([nhl(Games=0)], [nhl(Seconds=0)], [nhl(), nhl(Blocks=4)]):
            self.assertEqual(preview("nhl", {"game": game(), "standard": rows}, approved=True), [])

    def test_provenance_and_final_required(self):
        with self.assertRaises(ValueError):
            preview("nba", self.nba())
        payload = self.nba()
        payload["game"]["status_state"] = "in_progress"
        with self.assertRaises(ValueError):
            preview("nba", payload, approved=True)


if __name__ == "__main__":
    unittest.main()
