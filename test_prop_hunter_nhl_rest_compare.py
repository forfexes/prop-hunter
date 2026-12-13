import unittest
from prop_hunter_nhl_rest_compare import compare

class TestRestComparison(unittest.TestCase):
    def setUp(self):
        self.g = dict(gameId=2026020521, gameDate="2026-12-12", playerId=8479337, teamAbbrev="DET", gamesPlayed=1)
        self.o = dict(league="NHL", final=True, game_id=2026020521, game_date="2026-12-12",
                      player_id=8479337, team="DET", blocked_shots=1, power_play_points=0)
        self.r = {"realtime":{"data":[dict(self.g, blockedShots=1)]},
                  "powerplay":{"data":[dict(self.g, ppPoints=0)]}}

    def check(self): return compare([self.o], self.r)[0]
    def test_real_zero(self):
        self.assertEqual([self.check()[k] for k in ("blocked_shots","power_play_points")],["match","match"])
    def test_wrong_team_does_not_match(self):
        self.r["powerplay"]["data"][0]["teamAbbrev"]="FLA"
        self.assertEqual(self.check()["power_play_points"],"rest_missing")
    def test_season_rows_not_counted(self):
        self.r["realtime"]["data"][0]["gamesPlayed"]=15
        self.assertEqual(self.check()["blocked_shots"],"rest_missing")
    def test_duplicate_is_ambiguous(self):
        self.r["realtime"]["data"].append(dict(self.g,blockedShots=1))
        self.assertEqual(self.check()["blocked_shots"],"rest_ambiguous")
    def test_conflict(self):
        self.r["powerplay"]["data"][0]["ppPoints"]=1
        self.assertEqual(self.check()["power_play_points"],"conflict")
    def test_unfinal_ignored(self):
        self.o["final"]=False
        self.assertFalse(compare([self.o],self.r))

if __name__ == "__main__":
    unittest.main()
