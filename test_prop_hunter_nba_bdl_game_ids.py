import copy
import unittest
from prop_hunter_nba_bdl_game_ids import match_games


class TestMapping(unittest.TestCase):
    def setUp(self):
        self.schedule=dict(game_key="official-id",season=2026,season_type="regular",
                           tipoff="2026-12-12T21:30:00-05:00",home="UTA",away="DEN")
        self.game=dict(id=33,season=2026,datetime="2026-12-13T02:30:00.000Z",date="2026-12-12",
                       postseason=False,postponed=False,status_state="final",
                       home_team={"id":1,"abbreviation":"UTA"},visitor_team={"id":2,"abbreviation":"DEN"})

    def test_exact_across_midnight(self):
        x=match_games([self.schedule],[self.game])
        self.assertEqual(33,x["matched"][0]["bdl_game_id"])
        self.assertEqual("2026-12-12",x["matched"][0]["game_date"])

    def test_swapped_home_and_away_rejected(self):
        self.schedule.update(home="DEN",away="UTA")
        self.assertEqual([],match_games([self.schedule],[self.game])["matched"])

    def test_date_only_and_preseason_rejected(self):
        self.schedule.update(tipoff="2026-12-12")
        self.assertEqual([],match_games([self.schedule],[self.game])["matched"])
        self.schedule.update(tipoff="2026-12-13T02:30:00Z",season_type="preseason")
        self.assertEqual([],match_games([self.schedule],[self.game])["matched"])

    def test_same_fixture_two_provider_ids(self):
        self.assertEqual([],match_games([self.schedule],[self.game,dict(self.game,id=34)])["matched"])

    def test_one_provider_id_cannot_map_two_canonical_games(self):
        self.assertEqual([],match_games([self.schedule,dict(self.schedule,game_key="other")],[self.game])["matched"])

    def test_duplicate_identical_not_a_conflict(self):
        self.assertEqual(1,len(match_games([self.schedule],[self.game,copy.deepcopy(self.game)])["matched"]))

    def test_nonfinal_and_postponed_rejected(self):
        a=dict(self.game,status_state="scheduled")
        b=dict(self.game,postponed=True)
        self.assertEqual([],match_games([self.schedule],[a,b])["matched"])


if __name__=="__main__":
    unittest.main()
