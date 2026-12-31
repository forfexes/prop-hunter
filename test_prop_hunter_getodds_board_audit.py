import copy
from datetime import datetime, timezone
import unittest
from prop_hunter_getodds_board_audit import audit, ATTRIBUTION, SOURCE

NOW = datetime(2026, 12, 31, 18, 30, tzinfo=timezone.utc)

def fixture():
    row = {"sport":"nba", "player":"Test Player", "team":"ABC", "event":"ABC @ DEF",
           "stat":"points", "starts_at":"2026-12-31T20:00:00Z", "fanduel_line":10.5,
           "fanduel_over":-110, "prizepicks_line":10.5}
    return {"attribution":ATTRIBUTION,"source":SOURCE,"boards":[{"sport":"nba","state":"available",
        "updated_at":"2026-12-31T18:25:00Z","rows_shown":1,"rows_total":25,
        "sources":{"fanduel":"available","pinnacle":"empty"},"rows":[row]}]}

class AuditTest(unittest.TestCase):
    def test_fresh_not_production(self):
        r=audit(fixture(),"nba",NOW)
        self.assertEqual(r["status"],"fresh_display_only")
        self.assertEqual(r["production_eligible"],0)
        self.assertTrue(r["capped"])
        self.assertEqual(r["reasons"],{"display_identity_only":1})
        self.assertNotIn("rows",r)
    def test_stale(self):
        p=fixture();p["boards"][0]["updated_at"]="2026-12-31T17:00:00Z"
        self.assertEqual(audit(p,"nba",NOW)["status"],"stale_or_unverifiable_board")
    def test_future(self):
        p=fixture();p["boards"][0]["updated_at"]="2026-12-31T19:00:00Z"
        self.assertEqual(audit(p,"nba",NOW)["status"],"stale_or_unverifiable_board")
    def test_bad_rows(self):
        p=fixture();p["boards"][0]["rows_shown"]=2
        self.assertEqual(audit(p,"nba",NOW)["status"],"invalid_row_count")
    def test_duplicate(self):
        p=fixture();b=p["boards"][0];b["rows"].append(copy.deepcopy(b["rows"][0]));b["rows_shown"]=2
        self.assertEqual(audit(p,"nba",NOW)["reasons"]["duplicate_display_identity"],1)
    def test_bad_source(self):
        p=fixture();p["attribution"]=""
        self.assertEqual(audit(p,"nba",NOW)["status"],"invalid_source")
    def test_missing_identity(self):
        p=fixture();p["boards"][0]["rows"][0]["player"]=None
        self.assertEqual(audit(p,"nba",NOW)["reasons"]["incomplete_display_identity"],1)
    def test_ambiguous_board(self):
        p=fixture();p["boards"].append(copy.deepcopy(p["boards"][0]))
        self.assertEqual(audit(p,"nba",NOW)["status"],"ambiguous_or_missing_board")

if __name__=="__main__":
    unittest.main()
