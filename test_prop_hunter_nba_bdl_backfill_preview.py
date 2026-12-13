import unittest
from copy import deepcopy
from prop_hunter_nba_bdl_backfill_preview import build_plan, seconds


class TestBackfillPreview(unittest.TestCase):
    def setUp(self):
        self.target = dict(game_key="canonical-game", player_key="canonical-player",
                           bdl_game_id=101, bdl_player_id=8, bdl_team_id=2,
                           bdl_opponent_id=12, game_date="2026-12-13", season=2026)
        self.row = dict(game=dict(id=101, date="2026-12-13", season=2026,
                                 status_state="final", postseason=False, postponed=False,
                                 home_team_id=2, visitor_team_id=12),
                        player={"id":8}, team={"id":2}, min="10:45", pts=0, fga=3, fgm=0)
        self.pages = [dict(meta={},data=[self.row])]

    def plan(self, occupied=()):
        return build_plan([self.target], self.pages, occupied)

    def test_exact_identity_and_zero_points(self):
        x = self.plan()
        self.assertFalse(x["write_enabled"])
        self.assertEqual((0,3,645),tuple(x["proposals"][0][k]
                                        for k in ("points","fga","minutes_seconds")))

    def test_dnp_and_bad_minutes(self):
        for value in ["0","0:00","12:60","DNP",None]:
            self.row["min"]=value
            self.assertEqual("invalid_played_stats",self.plan()["skipped"][0]["reason"])
        self.assertEqual(3, seconds("00:03"))

    def test_nonfinal_team_and_postseason_refused(self):
        for k,v in [("status_state","live"),("visitor_team_id",99),("postseason",True),("postponed",True)]:
            original=self.row["game"][k]
            self.row["game"][k]=v
            self.assertEqual(0,self.plan()["coverage"])
            self.row["game"][k]=original

    def test_occupied_or_duplicate_source_row_is_not_imported(self):
        self.assertEqual("already_present",self.plan([("canonical-game","canonical-player")])["skipped"][0]["reason"])
        self.pages[0]["data"].append(deepcopy(self.row))
        self.assertEqual("ambiguous_stats",self.plan()["skipped"][0]["reason"])

    def test_whole_minute_precision_is_preserved(self):
        self.row["min"]="10"
        self.assertEqual("whole_minutes",self.plan()["proposals"][0]["minutes_precision"])

    def test_wrong_player_is_never_matched(self):
        self.row["player"]["id"]=9
        self.assertEqual("no_stats",self.plan()["skipped"][0]["reason"])

    def test_pagination_must_be_complete(self):
        self.pages[0]["meta"]["next_cursor"]=400
        with self.assertRaises(ValueError): self.plan()
        self.pages.append(dict(request_cursor=401,meta={},data=[]))
        with self.assertRaises(ValueError): self.plan()
        self.pages[-1]["request_cursor"]=400
        self.assertEqual(1,self.plan()["coverage"])

    def test_crosswalk_is_one_to_one(self):
        with self.assertRaises(ValueError):
            build_plan([self.target,dict(self.target,player_key="other")],self.pages)


if __name__ == "__main__":
    unittest.main()
