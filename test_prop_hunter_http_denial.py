"""Offline exact-entrypoint tests: hard HTTP denials never change transport."""
import ast
import atexit
import io
import json
import os
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

DENIALS = (401, 402, 403, 406, 429)
class Conn(Exception): pass
class Timed(Exception): pass
class SSL(Conn): pass
class Proxy(Conn): pass

def load_func(path, name, ns):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), path, "exec"), ns)
    return ns[name]

class GuardTests(unittest.TestCase):
    def setUp(self):
        self.req = types.ModuleType("requests")
        self.req.get = Mock()
        self.req.exceptions = types.SimpleNamespace(ConnectionError=Conn, Timeout=Timed, SSLError=SSL, ProxyError=Proxy)
        self.curl = types.ModuleType("curl_cffi")
        self.curl.requests = types.SimpleNamespace(get=Mock())
        self.cloud = types.ModuleType("cloudscraper")
        self.cloud.create_scraper = Mock(return_value=types.SimpleNamespace(get=Mock()))
        self.ph = types.ModuleType("prop_hunter_http")
        self.modpatch = patch.dict(sys.modules, {"requests":self.req, "curl_cffi":self.curl, "cloudscraper":self.cloud, "prop_hunter_http":self.ph, "playwright.async_api":None})
        self.modpatch.start()
        self.addCleanup(self.modpatch.stop)
        # Each test loads an isolated copy; do not leave fake exit handlers.
        with patch.object(atexit, "register") as register:
            exec(compile(Path("prop_hunter_http.py").read_text(encoding="utf-8"),"prop_hunter_http.py","exec"), self.ph.__dict__)
            register.assert_called_once_with(self.ph._emit_transport_summary)

    def test_all_denials_return_original(self):
        for code in DENIALS:
            with self.subTest(code=code):
                resp = Mock(status_code=code)
                self.req.get.return_value = resp
                self.assertIs(self.ph.get("https://example.invalid"), resp)
                self.assertIsNone(self.ph.get_json("https://example.invalid"))
        self.curl.requests.get.assert_not_called()

    def test_transport_fallback_only(self):
        self.req.get.side_effect = Conn("offline")
        self.curl.requests.get.return_value = Mock(status_code=200)
        self.assertEqual(self.ph.get("https://example.invalid").status_code, 200)
        self.curl.requests.get.assert_called_once()
        for error in (SSL(), Proxy(), ValueError()):
            self.req.get.side_effect = error
            with self.assertRaises(type(error)):
                self.ph.get("https://example.invalid")
        self.assertEqual(self.curl.requests.get.call_count, 1)
        self.req.get.side_effect = Timed()
        with self.assertRaises(Timed): self.ph.get("https://example.invalid", allow_curl_fallback=False)

    def test_exception_with_response_stops(self):
        exc = Conn()
        exc.response = Mock(status_code=403)
        self.req.get.side_effect = exc
        self.assertIs(self.ph.get("https://example.invalid"), exc.response)
        self.curl.requests.get.assert_not_called()

    def test_transport_summary_counts_outcomes_without_parse_claim(self):
        for code in (200, 204, 403, 429, 404, 500, None):
            self.req.get.return_value = Mock(status_code=code)
            self.ph.get("https://example.invalid")
        counts=self.ph._transport_summary()
        self.assertEqual(counts["scope"], "shared_http_helper_only")
        self.assertEqual(counts["parsed_rows"], "unknown")
        self.assertEqual(counts["transports"]["requests"], {
            "attempts":7, "http_2xx":2, "http_refused":2, "http_other":2,
            "unknown_status":1, "exceptions":0, "exceptions_without_response":0})
        self.assertEqual(counts["transports"]["curl_cffi"]["attempts"],0)
        self.curl.requests.get.assert_not_called()

    def test_transport_summary_fallback_and_exception_with_refusal(self):
        error=Conn("private query omitted")
        self.req.get.side_effect=error
        self.curl.requests.get.return_value=Mock(status_code=200)
        self.ph.get("https://example.invalid")
        self.curl.requests.get.assert_called_once()
        denial=Conn()
        denial.response=Mock(status_code=403)
        self.req.get.side_effect=denial
        self.assertIs(self.ph.get("https://example.invalid"),denial.response)
        counts=self.ph._transport_summary()["transports"]
        self.assertEqual(counts["requests"], {
            "attempts":2, "http_2xx":0, "http_refused":1, "http_other":0,
            "unknown_status":0, "exceptions":2, "exceptions_without_response":1})
        self.assertEqual(counts["curl_cffi"], {
            "attempts":1, "http_2xx":1, "http_refused":0, "http_other":0,
            "unknown_status":0, "exceptions":0, "exceptions_without_response":0})
        self.curl.requests.get.assert_called_once()

    def test_transport_failed_or_unavailable_curl_does_not_invent_attempts(self):
        original=Timed("original")
        self.req.get.side_effect=original
        self.curl.requests.get.side_effect=Conn("curl timeout")
        with self.assertRaises(Timed) as raised:
            self.ph.get("https://example.invalid")
        self.assertIs(raised.exception,original)
        with patch.dict(sys.modules, {"curl_cffi": None}):
            with self.assertRaises(Timed) as raised:
                self.ph.get("https://example.invalid")
            self.assertIs(raised.exception,original)
        counts=self.ph._transport_summary()["transports"]
        self.assertEqual(counts["requests"]["attempts"],2)
        self.assertEqual(counts["requests"]["exceptions_without_response"],2)
        self.assertEqual(counts["curl_cffi"]["attempts"],1)
        self.assertEqual(counts["curl_cffi"]["exceptions_without_response"],1)
        self.curl.requests.get.assert_called_once()

    def test_transport_exit_summary_contains_no_request_or_response_data(self):
        with patch("sys.stdout",new_callable=io.StringIO) as output:
            self.ph._emit_transport_summary()
        self.assertEqual(output.getvalue(),"")
        resp=Mock(status_code=200)
        resp.json.return_value={"private_response":"do-not-log-me"}
        self.req.get.return_value=resp
        self.assertEqual(self.ph.get_json("https://private.invalid/path?token=private-token",
            headers={"Authorization":"private-header"},params={"q":"private-query"}),
            {"private_response":"do-not-log-me"})
        with patch("sys.stdout",new_callable=io.StringIO) as output:
            self.ph._emit_transport_summary()
        line=output.getvalue()
        self.assertTrue(line.startswith("PH_HTTP_TRANSPORT_SUMMARY "))
        payload=json.loads(line.split(" ",1)[1])
        self.assertEqual(payload,self.ph._transport_summary())
        for private in ("private.invalid","private-token","private-header","private-query","do-not-log-me"):
            self.assertNotIn(private,line)
        self.assertEqual(len(line.splitlines()),1)
        self.req.get.assert_called_once()
        self.curl.requests.get.assert_not_called()

    def test_prizepicks_denial_short_circuits_both_layers(self):
        ns = {"os":os, "warn":Mock()}
        func = load_func("prop_hunter_odds_pp_ud.py", "_pp_json", ns)
        for code in DENIALS:
            for first in (True, False):
                cloud_get = self.cloud.create_scraper.return_value.get
                cloud_get.return_value = Mock(status_code=code if first else 500)
                self.req.get.reset_mock()
                self.req.get.return_value = Mock(status_code=code)
                with patch.dict(os.environ, {"PH_BROWSER_ENABLED":"1"}):
                    self.assertIsNone(func("https://example.invalid"))
                self.assertEqual(self.req.get.call_count, 0 if first else 1)
                self.curl.requests.get.assert_not_called()
                self.assertFalse(any("playwright" in str(x).lower() for x in ns["warn"].call_args_list))

    def test_prizepicks_exception_response_stops(self):
        ns = {"os":os, "warn":Mock()}
        func = load_func("prop_hunter_odds_pp_ud.py", "_pp_json", ns)
        exc = Conn()
        exc.response = Mock(status_code=403)
        self.cloud.create_scraper.return_value.get.side_effect = exc
        self.assertIsNone(func("https://example.invalid"))
        self.req.get.assert_not_called()
        self.curl.requests.get.assert_not_called()

    def test_core_denial_short_circuits_both_layers(self):
        ns = {"HAS_CLOUDSCRAPER": True, "cloudscraper":self.cloud, "HTTP_H":{}, "requests":self.req, "log":Mock()}
        func = load_func("prophunter_core_1391.py", "_cs_get", ns)
        for code in DENIALS:
            for first in (True, False):
                cloud_get = self.cloud.create_scraper.return_value.get
                cloud_get.return_value = Mock(status_code=code if first else 500)
                self.req.get.reset_mock()
                self.req.get.return_value = Mock(status_code=code)
                self.assertIsNone(func("https://example.invalid"))
                self.assertEqual(self.req.get.call_count, 0 if first else 1)
                self.curl.requests.get.assert_not_called()

    def _legacy_direct_entrypoints(self):
        from typing import Any
        import time
        from urllib.parse import urlsplit
        for path, name, cache_key in (
            ("prop_hunter_kambi.py", "_get", "_CACHE"),
            ("prop_hunter_1xbet.py", "_get_json", None),
            ("prop_hunter_keyless_books.py", "_get", "CACHE"),
        ):
            ns = {"requests": self.req, "Any": Any, "time": time, "TTL": 900,
                  "TIMEOUT": 4, "HEADERS": {"Accept": "application/json"},
                  "_SOURCE_DENIED": False, "_DENIED_HOSTS": set(),
                  "_DENIAL_STATUSES": frozenset(DENIALS), "urlsplit": urlsplit}
            if cache_key:
                ns[cache_key] = {}
            fn = load_func(path, name, ns)
            yield path, fn, ns, cache_key

    def test_legacy_direct_denial_has_one_plain_request_no_fingerprint(self):
        for path, fn, ns, cache in self._legacy_direct_entrypoints():
            for code in DENIALS + (404, 500):
                with self.subTest(path=path, code=code):
                    if cache:
                        ns[cache].clear()
                    ns["_SOURCE_DENIED"] = False
                    ns["_DENIED_HOSTS"].clear()
                    self.req.get.reset_mock()
                    self.req.get.side_effect = None
                    resp = Mock(status_code=code)
                    self.req.get.return_value = resp
                    self.assertIsNone(fn("https://example.invalid"))
                    self.req.get.assert_called_once()
                    resp.json.assert_not_called()
                    if cache:
                        self.assertIsNone(fn("https://example.invalid"))
                        self.req.get.assert_called_once()
        self.curl.requests.get.assert_not_called()

    def test_legacy_direct_errors_and_null_json_have_no_second_transport(self):
        for path, fn, ns, cache in self._legacy_direct_entrypoints():
            denial = Conn()
            denial.response = Mock(status_code=403)
            for error in (Conn(), Timed(), SSL(), Proxy(), denial, ValueError()):
                with self.subTest(path=path, error=type(error).__name__):
                    if cache:
                        ns[cache].clear()
                    ns["_SOURCE_DENIED"] = False
                    ns["_DENIED_HOSTS"].clear()
                    self.req.get.reset_mock()
                    self.req.get.side_effect = error
                    self.assertIsNone(fn("https://example.invalid"))
                    self.req.get.assert_called_once()
            for json_error in (None, ValueError("invalid JSON")):
                if cache:
                    ns[cache].clear()
                ns["_SOURCE_DENIED"] = False
                ns["_DENIED_HOSTS"].clear()
                self.req.get.reset_mock()
                self.req.get.side_effect = None
                self.req.get.return_value = Mock(status_code=200)
                self.req.get.return_value.json.side_effect = json_error
                self.req.get.return_value.json.return_value = None
                self.assertIsNone(fn("https://example.invalid"))
                self.req.get.assert_called_once()
        self.curl.requests.get.assert_not_called()

    def test_legacy_direct_plain_success_keeps_payload_and_observation(self):
        for path, fn, ns, cache in self._legacy_direct_entrypoints():
            with self.subTest(path=path):
                payload = {"events": [{"id": "fixture"}]}
                self.req.get.reset_mock()
                self.req.get.side_effect = None
                self.req.get.return_value = Mock(status_code=200)
                self.req.get.return_value.json.return_value = payload
                url = "https://example.invalid"
                self.assertIs(fn(url), payload)
                self.req.get.assert_called_once()
                if cache:
                    self.assertIs(fn(url), payload)
                    self.req.get.assert_called_once()
                if path == "prop_hunter_keyless_books.py":
                    from datetime import datetime, timezone
                    ns.update(datetime=datetime, timezone=timezone)
                    observed = load_func(path, "_get_observed", ns)
                    cached_payload, stamp = observed(url)
                    self.assertIs(cached_payload, payload)
                    self.assertAlmostEqual(stamp.timestamp(), ns[cache][f"{url}|[]"][0], delta=0.000001)
                    self.req.get.assert_called_once()
        self.curl.requests.get.assert_not_called()

    def test_legacy_direct_denials_stay_sticky_across_paths_and_same_source(self):
        for path, fn, ns, cache in self._legacy_direct_entrypoints():
            for status in DENIALS:
                for via_exception in (False, True):
                    with self.subTest(path=path, status=status, via_exception=via_exception):
                        ns["_SOURCE_DENIED"] = False
                        ns["_DENIED_HOSTS"].clear()
                        if cache:
                            ns[cache].clear()
                        self.req.get.reset_mock()
                        response = Mock(status_code=status)
                        exc = Conn()
                        exc.response = response
                        self.req.get.side_effect = exc if via_exception else None
                        self.req.get.return_value = response
                        self.assertIsNone(fn("https://example.invalid/first"))
                        self.assertIsNone(fn("https://example.invalid/second"))
                        if path != "prop_hunter_keyless_books.py":
                            self.assertIsNone(fn("https://other.invalid/variant"))
                        self.req.get.assert_called_once()
        self.curl.requests.get.assert_not_called()

    def test_legacy_collectors_do_not_retry_other_paths_after_refusal(self):
        from typing import Any, Dict, List
        for path, fn, ns, cache in self._legacy_direct_entrypoints():
            if path == "prop_hunter_keyless_books.py":
                continue
            ns.update(Any=Any, Dict=Dict, List=List, ENABLED=True,
                      HOSTS=["https://example.invalid", "https://other.invalid"])
            if path == "prop_hunter_kambi.py":
                ns.update(SPORT_PATHS={"NBA": ("first", "second")}, BRANDS=["one", "two"],
                          MAX_BRANDS=2, BUDGET=60, parse_offer=Mock(return_value=[]))
                collect=load_func(path, "fetch_kambi_props", ns)
            else:
                ns.update(SPORT_IDS={"NBA": 3}, MAX_EVENTS=2, parse_game=Mock(return_value=[]))
                load_func(path, "_list_events", ns)
                load_func(path, "_game", ns)
                collect=load_func(path, "fetch_1xbet_props", ns)
            self.req.get.reset_mock()
            self.req.get.side_effect = None
            self.req.get.return_value = Mock(status_code=403)
            self.assertEqual(collect("NBA"), [])
            self.req.get.assert_called_once()
        self.curl.requests.get.assert_not_called()

    def test_legacy_ordinary_missing_does_not_poison_next_request(self):
        for path, fn, ns, cache in self._legacy_direct_entrypoints():
            self.req.get.reset_mock()
            missing = Mock(status_code=404)
            good = Mock(status_code=200)
            good.json.return_value = {"events": []}
            self.req.get.side_effect = [missing, good]
            self.assertIsNone(fn("https://example.invalid/first"))
            self.assertEqual(fn("https://example.invalid/second"), {"events": []})
            self.assertEqual(self.req.get.call_count, 2)
        self.curl.requests.get.assert_not_called()

    def test_keyless_refusal_does_not_stop_other_independent_host(self):
        path, fn, ns, cache = list(self._legacy_direct_entrypoints())[-1]
        bad = Mock(status_code=403)
        good = Mock(status_code=200)
        good.json.return_value = {"events": []}
        self.req.get.side_effect = [bad, good]
        self.assertIsNone(fn("https://example.invalid/list"))
        self.assertIsNone(fn("https://example.invalid/details"))
        self.assertEqual(fn("https://independent.invalid/list"), {"events": []})
        self.assertEqual(self.req.get.call_count, 2)
        self.curl.requests.get.assert_not_called()

if __name__ == "__main__": unittest.main()
