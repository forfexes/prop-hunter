import unittest
from copy import deepcopy
from prop_hunter_nba_dunk_backfill_preview import preview


class TestDunkPreview(unittest.TestCase):
    def setUp(self):
        self.fixture=dict(game_id="400000001",tipoff="2026-12-12T21:30:00-05:00",home_id="13",away_id="91")
        self.row=dict(player_id="115",team_id="91",did_not_play=False,minutes=14,pts=0,fga=3,fgm=0)
        self.packet=dict(game=dict(game_id="400000001",season_type="regular",status="final",
                                  starts_at="2026-12-13T02:30:00Z",home={"team_id":"13"},
                                  away={"team_id":"91"}),players=[self.row])

    def plan(self,*args):
        return preview(self.packet,self.fixture,{"115":"91"},*args)

    def test_zero_point_positive_minutes(self):
        x=self.plan()
        self.assertFalse(x["write_enabled"])
        row=x["proposals"][0]
        self.assertEqual((0,3,"13"),(row["points"],row["fga"],row["opponent_id"]))

    def test_wrong_tipoff_despite_same_id(self):
        self.fixture["tipoff"]="2026-12-12T21:35:00-05:00"
        self.assertEqual("unverified_final_fixture",self.plan()["skipped"]["115"])

    def test_non_final_or_preseason(self):
        self.packet["game"]["season_type"]="preseason"
        self.assertEqual([],self.plan()["proposals"])
        self.packet["game"].update(season_type="regular",status="in_progress")
        self.assertEqual([],self.plan()["proposals"])

    def test_dnp_never_counts_as_zero_point_appearance(self):
        self.row["did_not_play"]=True
        self.assertEqual([],self.plan()["proposals"])

    def test_duplicate_identity(self):
        self.packet["players"].append(deepcopy(self.row))
        self.assertEqual("ambiguous_player",self.plan()["skipped"]["115"])

    def test_no_existing_row_overwritten(self):
        self.assertEqual("already_present",self.plan([("400000001","115")])["skipped"]["115"])

    def test_wrong_team(self):
        self.row["team_id"]="13"
        self.assertEqual([],self.plan()["proposals"])


if __name__=="__main__":
    unittest.main()
