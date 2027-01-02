"""Offline production audit regressions; no database or provider calls."""
import unittest
from unittest.mock import patch
import prop_hunter_coverage_watchdog as coverage
import prop_hunter_market_discovery as discovery
from prop_hunter_market_audit_keys import special_key

def rows(sport, keys):
    return [dict(sport=sport,market_key=k,source="synthetic_book") for k in keys]

class MarketDiagnostics(unittest.TestCase):
    def test_exact_special_keys_do_not_confuse_period_or_baseball_doubles(self):
        for sport,key in (("NBA","first_half_double_double"),("MLB","double_double"),
                          ("NFL","passing_touchdowns"),("NFL","first_touchdown"),
                          ("NFL","last_td_scorer"),("MLB","first_home_run")):
            self.assertIsNone(special_key(sport,key))
        for key in ("anytime_td","2_plus_td","3_plus_td"):
            self.assertEqual(special_key("NFL",key),key)
        self.assertEqual(special_key("NBA","player_triple_double"),"triple_double")
        self.assertEqual(special_key("MLB","batter_home_runs"),"home_runs")

    def test_watchdog_reports_special_markets_separately(self):
        data=rows("NBA",["double_double","triple_double","points","first_half_double_double"])
        data+=rows("NFL",["passing_touchdowns","2_plus_td","3_plus_td"])
        data+=rows("MLB",["first_home_run","batter_home_runs"])
        with patch.object(coverage,"read_recent",return_value=(data,False)),patch.object(coverage,"safe_json_write") as write:
            coverage.main()
        s=write.call_args.args[1]["sports"]
        self.assertEqual(s["NBA"]["special_market_snapshots"]["double_double"]["rows"],1)
        self.assertEqual(s["NBA"]["special_market_snapshots"]["triple_double"]["rows"],1)
        self.assertIn("touchdown",s["NFL"]["missing_core"])
        self.assertEqual(s["NFL"]["special_market_snapshots"]["2_plus_td"]["rows"],1)
        self.assertEqual(s["NFL"]["special_market_snapshots"]["3_plus_td"]["rows"],1)
        self.assertNotIn("home run",s["MLB"]["missing_core"])

    def test_capped_absence_is_not_confirmed_missing(self):
        with patch.object(coverage,"read_recent",return_value=([],True)),patch.object(coverage,"safe_json_write") as write:
            coverage.main()
        s=write.call_args.args[1]["sports"]["NBA"]
        self.assertIsNone(s["missing_core"])
        self.assertEqual(s["special_market_snapshots"]["double_double"]["status"],"not_observed_in_sample")

    def test_discovery_keeps_td_thresholds_and_binary_labels_distinct(self):
        data=rows("NBA",["double_double","triple_double"])+rows("NFL",["anytime_td","2_plus_td","2_plus_td","3_plus_td","passing_touchdowns"])
        with patch.object(discovery,"select_rows",return_value=data),patch.object(discovery,"safe_json_write") as write:
            discovery.main()
        result={m["market_base"]:m for m in write.call_args.args[1]["markets"]}
        for name,n in (("double double",1),("triple double",1),("anytime td",1),("2 plus td",2),("3 plus td",1)):
            self.assertEqual(result[name]["observations"],n)
            self.assertEqual(result[name]["status"],"known")
            self.assertFalse(result[name]["auto_enable"])
            self.assertTrue(result[name]["observation_only"])
        self.assertNotIn("td",result)
        self.assertFalse(result["passing touchdowns"].get("observation_only",False))

if __name__=="__main__": unittest.main()
