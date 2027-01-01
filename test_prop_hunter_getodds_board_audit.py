import copy
import io
import json
from email.message import Message
from urllib.error import HTTPError, URLError
from unittest.mock import Mock
from datetime import datetime, timezone
import unittest
from prop_hunter_getodds_board_audit import audit, ATTRIBUTION, SOURCE, MAX_BYTES, fetch_public_board, audit_public_boards, _NoRedirect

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


class Response(io.BytesIO):
    def __init__(self, data, url=SOURCE + "/data/nba.json", status=200, mime="application/json"):
        super().__init__(data)
        self.url = url
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = mime
    def geturl(self):
        return self.url


class TransportTest(unittest.TestCase):
    def fetch(self, response):
        opener = Mock()
        opener.open.return_value = response
        result = fetch_public_board("nba", NOW, opener)
        opener.open.assert_called_once()
        req = opener.open.call_args.args[0]
        self.assertEqual(req.full_url, SOURCE + "/data/nba.json")
        self.assertEqual(req.get_method(), "GET")
        self.assertEqual(opener.open.call_args.kwargs["timeout"], 8)
        return result
    def test_valid_only_aggregate(self):
        result = self.fetch(Response(json.dumps(fixture()).encode()))
        self.assertEqual(result["status"], "fresh_display_only")
        self.assertEqual(result["production_eligible"], 0)
        self.assertNotIn("Test Player", json.dumps(result))
        self.assertNotIn("fanduel_over", json.dumps(result))
    def test_large_response(self):
        self.assertEqual(self.fetch(Response(b"x" * (MAX_BYTES + 1)))["status"], "size_limit")
    def test_invalid_json(self):
        self.assertEqual(self.fetch(Response(b"{"))["status"], "invalid_json")
    def test_non_json(self):
        self.assertEqual(self.fetch(Response(b"<html>", mime="text/html"))["status"], "invalid_content_type")
    def test_redirect(self):
        self.assertEqual(self.fetch(Response(b"{}", url="https://other.invalid/"))["status"], "redirect_blocked")
        self.assertIsNone(_NoRedirect().redirect_request(None, None, 302, "", {}, "https://other.invalid/"))
    def test_rate_limit_stops_other_sports(self):
        opener = Mock()
        opener.open.side_effect = HTTPError(SOURCE, 429, "rate limited", {}, None)
        reports = audit_public_boards(NOW, opener)
        self.assertEqual([x["status"] for x in reports], ["rate_limited","skipped_rate_limit","skipped_rate_limit"])
        self.assertEqual(opener.open.call_count, 1)
    def test_timeout(self):
        opener = Mock()
        opener.open.side_effect = URLError("unavailable")
        self.assertEqual(fetch_public_board("nba", NOW, opener)["status"], "transport_error")
    def test_invalid_sport_no_http(self):
        opener = Mock()
        with self.assertRaises(ValueError):
            fetch_public_board("../invalid", NOW, opener)
        opener.open.assert_not_called()
    def test_all_three_fixed_urls(self):
        opener = Mock()
        def response(req, timeout):
            sport = req.full_url.rsplit("/", 1)[-1].split(".")[0]
            p = fixture()
            p["boards"][0]["sport"] = sport
            p["boards"][0]["rows"][0]["sport"] = sport
            return Response(json.dumps(p).encode(), url=req.full_url)
        opener.open.side_effect = response
        reports = audit_public_boards(NOW, opener)
        self.assertEqual([x["sport"] for x in reports], ["nba", "nfl", "nhl"])
        self.assertEqual(opener.open.call_count, 3)
        self.assertTrue(all(x["production_eligible"] == 0 for x in reports))


if __name__=="__main__":
    unittest.main()
