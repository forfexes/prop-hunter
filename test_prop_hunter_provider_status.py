"""Offline adapter-to-orchestrator source health regression tests."""
import unittest
from unittest.mock import Mock, patch

import prop_hunter_opticodds as opticodds
import prop_hunter_parlayapi as parlayapi
import prop_hunter_propline as propline
import prop_hunter_source_orchestrator as orchestrator


def response(status, payload=None):
    r = Mock(status_code=status)
    r.json.return_value = payload
    return r


class ProviderStatusTest(unittest.TestCase):
    def run_provider(self, module, fn, replies, *, cached=True):
        with patch.object(module, "API_KEY", "test-secret"), \
             patch.object(opticodds, "BOOKS", ["test"]), \
             patch.object(module.requests, "get", side_effect=replies) as get, \
             patch.object(orchestrator, "_read_cache", return_value=[{"odds_decimal": 2}] if cached else []) as read, \
             patch.object(orchestrator, "_write_cache") as write:
            rows, health = orchestrator._call("test_nba", lambda: fn("NBA"), 3600)
            return rows, health, get.call_count, read.call_count, write.call_count

    def test_http_access_failures_never_use_cached_rows(self):
        for module, fn in ((opticodds, opticodds.fetch_opticodds_props),
                           (propline, propline.fetch_propline_props),
                           (parlayapi, parlayapi.fetch_parlayapi_props)):
            for code in (401, 402, 403, 429):
                with self.subTest(provider=module.__name__, status=code):
                    rows, h, gets, reads, writes = self.run_provider(module, fn, [response(code)])
                    self.assertEqual((rows, gets, reads, writes), ([], 1, 0, 0))
                    self.assertEqual(h["status"], "blocked")
                    self.assertEqual(h["payload"]["http_status"], code)
                    self.assertFalse(h["payload"]["cached"])
                    self.assertNotIn("test-secret", str(h))

    def test_opticodds_denied_odds_request_after_fixtures(self):
        rows, h, gets, reads, writes = self.run_provider(
            opticodds, opticodds.fetch_opticodds_props,
            [response(200, {"data": [{"id": 1}]}), response(429)])
        self.assertEqual((rows, gets, reads, writes), ([], 2, 0, 0))
        self.assertEqual(h["payload"]["block_reason"], "rate_limit")

    def test_success_empty_keeps_existing_cache_policy(self):
        for module, fn in ((opticodds, opticodds.fetch_opticodds_props),
                           (propline, propline.fetch_propline_props),
                           (parlayapi, parlayapi.fetch_parlayapi_props)):
            with self.subTest(provider=module.__name__):
                for cached in (True, False):
                    rows, h, gets, reads, writes = self.run_provider(module, fn, [response(200, [])], cached=cached)
                    self.assertEqual((gets, reads, writes), (1, 1, 0))
                    self.assertEqual(h["status"], "cached" if cached else "empty")
                    self.assertEqual(bool(rows), cached)
                    self.assertNotIn("http_status", h["payload"])

    def test_unrelated_active_source_and_legacy_cache_unchanged(self):
        row = {"player_name": "Test Player", "market": "points", "line": 2.5, "odds_decimal": 2}
        with patch.object(orchestrator, "_normalise", side_effect=lambda x, source: dict(x)), \
             patch.object(orchestrator, "_read_cache", return_value=[row]) as read, \
             patch.object(orchestrator, "_write_cache") as write:
            fresh, h = orchestrator._call("unrelated", lambda: [row], 3600)
            self.assertEqual((fresh, h["status"]), ([row], "active"))
            read.assert_not_called()
            write.assert_called_once()
            empty, h = orchestrator._call("unrelated", lambda: [], 3600)
            self.assertEqual((empty, h["status"]), ([row], "cached"))


if __name__ == "__main__":
    unittest.main()
