"""Offline adapter-to-orchestrator source health regression tests."""
import unittest
import os
from unittest.mock import Mock, patch

import prop_hunter_1xbet as linefeed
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

    def test_linefeed_denial_blocks_cache_and_other_shared_adapters(self):
        for code in (401, 402, 403, 406, 429):
            with self.subTest(status=code), \
                 patch.object(linefeed, "_SOURCE_DENIED", False), \
                 patch.object(linefeed, "ENABLED", True), \
                 patch.object(linefeed, "HOSTS", ["https://fixture.invalid"]), \
                 patch.object(linefeed.requests, "get", return_value=response(code)) as get, \
                 patch.object(orchestrator, "_read_cache", return_value=[{"odds_decimal": 2}]) as read, \
                 patch.object(orchestrator, "_write_cache") as write:
                rows, health = orchestrator._call("1xbet_nba", lambda: linefeed.fetch_1xbet_props("NBA"), 8)
                self.assertEqual(rows, [])
                self.assertEqual(health["status"], "blocked")
                self.assertEqual(health["payload"]["block_reason"], "shared_linefeed_denial")
                self.assertNotIn("http_status", health["payload"])
                self.assertFalse(health["payload"]["cached"])
                for source in ("22bet_nfl", "22bet_all_nfl", "megapari_all", "betandyou_all"):
                    never = Mock(return_value=[])
                    rows, health = orchestrator._call(source, never, 8)
                    self.assertEqual((rows, health["status"]), ([], "blocked"))
                    never.assert_not_called()
                with patch.dict(os.environ, {"PH_XBET_GROUP": "fixturebook=https://fixture.invalid"}):
                    never = Mock(return_value=[])
                    rows, health = orchestrator._call("fixturebook_all", never, 8)
                    self.assertEqual((rows, health["status"]), ([], "blocked"))
                    never.assert_not_called()
                get.assert_called_once()
                read.assert_not_called()
                write.assert_not_called()

    def test_linefeed_existing_denial_does_not_block_unrelated_source(self):
        current = {"player_name": "Test Player", "market": "points",
                   "line": 2.5, "odds_decimal": 2}
        with patch.object(linefeed, "_SOURCE_DENIED", True), \
             patch.object(orchestrator, "_read_cache", return_value=[current]) as read, \
             patch.object(orchestrator, "_write_cache") as write:
            rows, health = orchestrator._call("draftkings_direct_nba", lambda: [], 8)
            self.assertEqual((rows, health["status"]), ([current], "cached"))
            read.assert_called_once()
            write.assert_not_called()

    def test_linefeed_successful_empty_keeps_cache_policy(self):
        row = {"odds_decimal": 2}
        with patch.object(linefeed, "_SOURCE_DENIED", False), \
             patch.object(orchestrator, "_read_cache", return_value=[row]) as read, \
             patch.object(orchestrator, "_write_cache") as write:
            rows, health = orchestrator._call("22bet_nba", lambda: [], 8)
            self.assertEqual((rows, health["status"]), ([row], "cached"))
            read.assert_called_once()
            write.assert_not_called()

    def test_linefeed_partial_result_after_denial_is_withheld(self):
        row = {"player_name": "Test Player", "market": "points",
               "line": 2.5, "odds_decimal": 1.9}
        def partial():
            linefeed._SOURCE_DENIED = True
            return [row]
        with patch.object(linefeed, "_SOURCE_DENIED", False), \
             patch.object(orchestrator, "_normalise", side_effect=lambda r, source: r), \
             patch.object(orchestrator, "_read_cache") as read, \
             patch.object(orchestrator, "_write_cache") as write:
            rows, health = orchestrator._call("1xbet_nba", partial, 8)
            self.assertEqual((rows, health["status"]), ([], "blocked"))
            read.assert_not_called()
            write.assert_not_called()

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

def load_tests(loader, tests, pattern):
    # Existing provider-status Offline QA is the integration gate; don't
    # create a separate workflow or change the concurrent egress draft.
    import test_prop_hunter_propline_upstream
    import test_prop_hunter_propline_defensive
    tests.addTests(loader.loadTestsFromModule(test_prop_hunter_propline_upstream))
    tests.addTests(loader.loadTestsFromModule(test_prop_hunter_propline_defensive))
    return tests


if __name__ == "__main__":
    unittest.main()
