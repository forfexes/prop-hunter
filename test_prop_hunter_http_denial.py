"""Offline exact-entrypoint tests: hard HTTP denials never change transport."""
import ast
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
        exec(compile(Path("prop_hunter_http.py").read_text(encoding="utf-8"),"prop_hunter_http.py","exec"), self.ph.__dict__)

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
        for path, name, cache_key in (
            ("prop_hunter_kambi.py", "_get", "_CACHE"),
            ("prop_hunter_1xbet.py", "_get_json", None),
            ("prop_hunter_keyless_books.py", "_get", "CACHE"),
        ):
            ns = {"requests": self.req, "Any": Any, "time": time, "TTL": 900,
                  "TIMEOUT": 4, "HEADERS": {"Accept": "application/json"}}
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
                    self.req.get.reset_mock()
                    self.req.get.side_effect = error
                    self.assertIsNone(fn("https://example.invalid"))
                    self.req.get.assert_called_once()
            for json_error in (None, ValueError("invalid JSON")):
                if cache:
                    ns[cache].clear()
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

if __name__ == "__main__": unittest.main()
