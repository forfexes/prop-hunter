import json
import unittest
from prop_hunter_22bet_multileague_probe import discover, groups_summary, league_match

class InventoryTest(unittest.TestCase):
    def test_nba_excludes_wnba_and_teams_are_not_league_names(self):
        self.assertFalse(league_match({"LE":"USA. WNBA","O1":"NBA Team"}, ("nba",)))
        self.assertTrue(league_match({"LE":"USA. NBA"}, ("nba",)))

    def test_empty_missing_and_booleans_do_not_become_h2h(self):
        def list_events(_, sport):
            return [{"I":1,"LE":"USA. NBA"},{"I":2,"LE":"USA. WNBA"}] if sport==3 else []
        def event(_, eid):
            return {"Value":{"HHTHS":True,"HSI":True,"SG":[]}} if eid==1 else None
        r = discover(list_events, event)
        self.assertEqual(r["NHL"]["status"],"catalog_empty_or_unavailable")
        self.assertEqual(r["NBA"]["matching_events"],1)
        self.assertEqual(r["NBA"]["details"][0]["stats_fields_shape"],{"HHTHS":"bool","HSI":"bool"})
        self.assertEqual(r["NBA"]["status"],"inspected_without_player_market_data")
        self.assertEqual(r["WNBA"]["status"],"event_data_unavailable")

    def test_pair_requires_same_group_player_line_and_never_exports_prices(self):
        def o(typ, grp, person, line):
            return {"T":typ, "G":grp, "PL":{"I":person,"N":"Example Player"}, "P":line,"C":2.12345}
        d = groups_summary({"GE":[{"GN":"Explicit title","E":[[
            o(11,40,1,4.5),o(12,40,1,4.5),o(13,40,2,4.5),
            o(14,40,1,5.5),o(20,None,5,7.5),o(21,None,5,7.5)]]}]})
        self.assertEqual(d["type_pairs"],{"11+12":1})
        self.assertNotIn("2.12345",json.dumps(d))
        self.assertNotIn("Example Player",json.dumps(d))

if __name__=="__main__":
    unittest.main()
