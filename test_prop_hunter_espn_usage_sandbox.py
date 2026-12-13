import unittest
from prop_hunter_espn_usage_sandbox import espn_summary_usage


def payload(league="NBA", periods=4):
    teams, players, competitors = [], [], []
    for i in (1, 2):
        team = {"id": str(i)}
        competitors.append({"id": str(i), "linescores": [{}] * periods})
        stats = [dict(name=k, displayValue=v) for k, v in
                 [("fieldGoalsMade-fieldGoalsAttempted", "35-90"),
                  ("freeThrowsMade-freeThrowsAttempted", "15-20"),
                  ("totalTurnovers", "12")]]
        teams.append(dict(team=team, statistics=stats))
        athletes = [dict(athlete={"id": str(i+10)}, didNotPlay=False, stats=["24", "2-10", "1-2", "1"]),
                    dict(athlete={"id": str(i+20)}, didNotPlay=False, stats=["6", "0-0", "0-0", "0"]),
                    dict(athlete={"id": str(i+30)}, didNotPlay=True, stats=["0", "0-0", "0-0", "0"])]
        players.append(dict(team=team, statistics=[dict(labels=["MIN", "FG", "FT", "TO"], athletes=athletes)]))
    return {"header": {"league": {"slug": league.lower()}, "competitions": [
        {"id": "100", "date": "2026-12-11T02:00Z", "status": {"type": {"completed": True}},
         "competitors": competitors}]}, "boxscore": {"teams": teams, "players": players}}


class ESPNUsage(unittest.TestCase):
    def estimate(self, p, league="NBA", day="2026-12-11", game="100"):
        return espn_summary_usage(p, league=league, game_id=game, game_date=day)

    def test_formula_uses_team_totals_and_provider_ids(self):
        out = self.estimate(payload())
        self.assertEqual(len(out), 4)
        self.assertAlmostEqual(out[0]["usage_pct"], 100*48*(10+.44*2+1)/(24*(90+.44*20+12)))
        self.assertEqual((out[0]["source"], out[0]["method"], out[0]["player_id"]), ("espn", "calculated", "11"))
        self.assertEqual(out[1]["usage_pct"], 0)

    def test_wnba_overtime(self):
        out = self.estimate(payload("WNBA", 5), "WNBA")
        self.assertAlmostEqual(out[0]["usage_pct"], 100*45*(10+.44*2+1)/(24*(90+.44*20+12)))

    def test_wrong_date_league_game_or_nonfinal_rejected(self):
        p = payload()
        self.assertFalse(self.estimate(p, day="2026-12-10"))
        self.assertFalse(self.estimate(p, league="WNBA"))
        self.assertFalse(self.estimate(p, game="999"))
        p["header"]["competitions"][0]["status"]["type"]["completed"] = False
        self.assertFalse(self.estimate(p))

    def test_wrong_team_and_conflicting_period_rejected(self):
        p = payload()
        p["header"]["competitions"][0]["competitors"][0]["id"] = "99"
        self.assertFalse(self.estimate(p))
        p = payload()
        p["header"]["competitions"][0]["status"]["period"] = 5
        self.assertFalse(self.estimate(p))

    def test_missing_team_denominator_and_conflicting_player(self):
        p = payload()
        p["boxscore"]["teams"][0]["statistics"].pop()
        self.assertEqual(len(self.estimate(p)), 2)
        p = payload()
        a = p["boxscore"]["players"][0]["statistics"][0]["athletes"]
        a.append(dict(a[0], stats=["24", "1-10", "0-0", "1"]))
        self.assertNotIn("11", {r["player_id"] for r in self.estimate(p)})
