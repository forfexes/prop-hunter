import contextlib
import io
import json
import unittest
from urllib.error import HTTPError

from prop_hunter_bdl_subscription_probe import URL, status_report


class TestBdlSubscriptionProbe(unittest.TestCase):
    def test_no_credential_does_not_call_network(self):
        def fail(*args, **kw):
            self.fail("unexpected network call")
        self.assertEqual(status_report(None, open_request=fail), {"result":"key_not_available"})

    def test_get_and_allowlist(self):
        def fake(req, timeout):
            self.assertEqual((req.full_url, req.get_method(), timeout), (URL,"GET",10))
            self.assertEqual(req.get_header("Authorization"), "Bearer fake")
            rows = [{"sport":"nba", "tier":"paid_plus", "status":"active", "id":"SENSITIVE"},
                    {"sport":"wnba", "tier":"free", "status":None},
                    {"sport":"mlb", "tier":"unrecognised-sensitive-tier", "status":"active"}]
            return contextlib.closing(io.BytesIO(json.dumps({"data":rows,"token":"SENSITIVE"}).encode()))
        info = status_report("fake",open_request=fake)
        self.assertEqual(info["result"],"ok")
        self.assertNotIn("SENSITIVE",json.dumps(info))
        self.assertNotIn("unrecognised",json.dumps(info))
        self.assertEqual(next(x for x in info["subscriptions"] if x["sport"]=="nba")["tier"],"paid_plus")

    def test_denied_entitlement_does_not_print_response(self):
        def fail(req, timeout):
            raise HTTPError(URL, 403, "SENSITIVE", None, io.BytesIO(b"SENSITIVE"))
        self.assertEqual(status_report("fake",open_request=fail), {"result":"http_error","code":403})

if __name__ == "__main__":
    unittest.main()
