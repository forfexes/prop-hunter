"""NBA binary lanes share final owner validation without lowering other singles."""
import unittest
from prop_hunter_image_publication_gate import owner_single_quality

class BinaryOwner(unittest.TestCase):
    def pick(self, market="Triple Double", odds=7.5, hits=3):
        p=round(hits/15,3)
        return dict(type="single",sport="NBA",market=market,direction="yes",odds=odds,
                    probability=p,edge_pct=round(100*(p-1/odds),2),
                    features=dict(nba_binary_l15_market=market.lower(),
                    nba_binary_l15_game_ids=[str(i) for i in range(1,16)],
                    gamelog_l15_hits=hits,gamelog_l15_n=15,gamelog_l15_line=.5,
                    gamelog_l15_direction="over",gamelog_dd_rate=p,
                    bookmaker="test",source="test",odds_observed=True))
    def test_owner_real_thresholds(self):
        self.assertTrue(owner_single_quality(self.pick())[0])
        self.assertTrue(owner_single_quality(self.pick("Double Double",2.4,9))[0])
        q=self.pick()
        self.assertEqual(owner_single_quality({**q,"market":"Points"}),
                         (False,"single_odds_outside_1_70_to_3_00"))
        self.assertFalse(owner_single_quality(self.pick(hits=1))[0])
    def test_fail_closed(self):
        q=self.pick()
        for patch in (dict(direction="under"),dict(point=1.5),dict(probability=.9),
                      dict(market="Triple Double Under 1.5", odds=2.0, probability=.8, edge_pct=30.)):
            self.assertFalse(owner_single_quality({**q,**patch})[0])
        for patch in (dict(gamelog_l15_n=14),dict(nba_binary_l15_game_ids=["1"]*15),
                      dict(odds_observed=False),dict(nba_binary_l15_market="double double")):
            self.assertFalse(owner_single_quality({**q,"features":{**q["features"],**patch}})[0])

if __name__ == "__main__":
    unittest.main()
