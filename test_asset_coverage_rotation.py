"""Daily image QA scans every name over time without repeating one fixed sample."""
import unittest
from unittest.mock import patch
import json
import os
import requests
import asset_coverage_audit as audit
from asset_coverage_audit import select_batch


class CoverageRotation(unittest.TestCase):
    def test_fixed_priority_and_daily_progress(self):
        items = list(range(55))
        first, meta = select_batch(items, 10, rotate=True, anchor=2, ordinal=0)
        second, meta2 = select_batch(items, 10, rotate=True, anchor=2, ordinal=1)
        self.assertEqual(first[:2], [0, 1])
        self.assertEqual(second[:2], [0, 1])
        self.assertEqual(first[2:], list(range(2, 10)))
        self.assertEqual(second[2:], list(range(10, 18)))
        self.assertEqual(meta["mode"], "daily_rotation")
        self.assertEqual(meta["slices"], meta2["slices"])

    def test_all_names_eventually_scanned(self):
        items = list(range(55))
        covered = set()
        for day in range(12):
            selected, meta = select_batch(items, 10, rotate=True, anchor=2, ordinal=day)
            self.assertEqual(len(selected), len(set(selected)))
            covered.update(selected)
        self.assertEqual(covered, set(items))

    def test_priority_mode_backwards_compatible(self):
        selected, meta = select_batch(list(range(12)), 5)
        self.assertEqual(selected, [0, 1, 2, 3, 4])
        self.assertEqual(meta["mode"], "priority")

    def test_empty_and_small_rosters(self):
        self.assertEqual(select_batch([], 10, rotate=True)[0], [])
        self.assertEqual(select_batch([1, 2, 3], 10, rotate=True)[0], [1, 2, 3])



class AuditTransport(unittest.TestCase):
    @staticmethod
    def response(code, rows=None):
        res = requests.Response()
        res.status_code = code
        res.url = "https://example.invalid/rest/v1/test"
        res._content = json.dumps(rows if rows is not None else []).encode()
        return res

    def test_permanent_denial_stops_actual_audit_entrypoint(self):
        for code in (401, 402, 403):
            with self.subTest(code=code), patch.dict(os.environ, {
                "SUPABASE_URL": "https://example.invalid",
                "SUPABASE_SERVICE_ROLE_KEY": "synthetic",
            }), patch("sys.argv", ["asset_coverage_audit.py", "--bot", "prop"]), \
                 patch.object(audit.SESSION, "get", return_value=self.response(code)) as get, \
                 patch.object(audit.time, "sleep") as sleep:
                with self.assertRaises(requests.HTTPError) as err:
                    audit.main()
                self.assertEqual(err.exception.response.status_code, code)
                self.assertEqual(get.call_count, 1)
                sleep.assert_not_called()

    def test_later_page_denial_is_not_retried_or_accepted(self):
        for table, rows in (("prop_hunter_player_gamelogs", [{"player_name": "Synthetic"}] * audit.PAGE),
                            ("prop_hunter_prop_snapshots", [{"snapshot_id": str(i)} for i in range(audit.PAGE)])):
            with self.subTest(table=table), patch.object(audit.SESSION, "get", side_effect=[
                self.response(200, rows), self.response(402)
            ]) as get, patch.object(audit.time, "sleep") as sleep:
                with self.assertRaises(requests.HTTPError):
                    list(audit.endpoint("https://example.invalid", "synthetic", table, "player_name"))
                self.assertEqual(get.call_count, 2)
                sleep.assert_not_called()

    def test_transient_status_retries_unchanged(self):
        for code in (429, 500, 502, 503, 504):
            with self.subTest(code=code), patch.object(audit.SESSION, "get", side_effect=[
                self.response(code), self.response(200, [{"player_name": "Synthetic"}])
            ]) as get, patch.object(audit.time, "sleep") as sleep:
                self.assertEqual(list(audit.endpoint("https://example.invalid", "synthetic",
                                                    "prop_hunter_player_gamelogs", "player_name")),
                                 [{"player_name": "Synthetic"}])
                self.assertEqual(get.call_count, 2)
                sleep.assert_called_once_with(2)


if __name__ == "__main__":
    unittest.main()
