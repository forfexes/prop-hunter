#!/usr/bin/env python3
"""Offline regression of the actual results-workflow entrypoints."""

import io
import os
from pathlib import Path
import subprocess
import time
import unittest
from unittest.mock import Mock, patch
import urllib.error
import urllib.request

import yaml


WORKFLOWS = Path(".github/workflows")


def workflow(name):
    return yaml.load((WORKFLOWS / name).read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


def results_step(name):
    return next(step["run"] for step in workflow("prophunter_results.yml")["jobs"]["results"]["steps"]
                if step.get("name") == name)


def http_error(code):
    return urllib.error.HTTPError("https://synthetic.invalid", code, "synthetic", {},
                                  io.BytesIO(b'{"code":"synthetic"}'))


def success(status=200):
    response = Mock(status=status)
    response.__enter__ = Mock(return_value=response)
    response.__exit__ = Mock(return_value=False)
    return response


# Prove behavior of the exact YAML-embedded Python, not a copy of the logic.
def run_preflight(*outcomes, url="https://synthetic.invalid", key="test-key"):
    code = results_step("Supabase preflight").split("python - <<'PY'\n", 1)[1].rsplit("\nPY", 1)[0]
    with patch.dict(os.environ, {"SUPABASE_URL": url, "SUPABASE_KEY": key}, clear=True), \
            patch.object(urllib.request, "urlopen", side_effect=outcomes) as fetch, \
            patch.object(time, "sleep") as sleep, patch("builtins.print"):
        try:
            exec(compile(code, "<results preflight>", "exec"), {})
            error = None
        except SystemExit as exc:
            error = str(exc)
        return error, fetch.call_args_list, [c.args[0] for c in sleep.call_args_list]


class ResultsEgress(unittest.TestCase):
    def test_success_is_one_indexed_results_query(self):
        error, calls, sleeps = run_preflight(success())
        self.assertIsNone(error)
        self.assertEqual(len(calls), 1)
        request = calls[0].args[0]
        self.assertEqual(request.full_url,
                         "https://synthetic.invalid/rest/v1/prop_hunter_results?select=result_id&limit=1")
        self.assertEqual(request.get_header("Apikey"), "test-key")
        self.assertEqual(calls[0].kwargs, {"timeout": 15})
        self.assertEqual(sleeps, [])

    def test_permanent_response_has_no_retry_or_sleep(self):
        for code in (400, 401, 402, 403, 404, 409, 410, 422):
            with self.subTest(code=code):
                error, calls, sleeps = run_preflight(*(http_error(code) for _ in range(3)))
                self.assertIn(f"HTTP {code}", error)
                self.assertEqual(len(calls), 1)
                self.assertEqual(sleeps, [])

    def test_returned_non_200_is_also_fail_closed(self):
        error, calls, sleeps = run_preflight(success(402), success(402), success(402))
        self.assertIn("HTTP 402", error)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sleeps, [])

    def test_transient_http_retries_then_success(self):
        for code in (429, 500, 502, 503, 504):
            with self.subTest(code=code):
                error, calls, sleeps = run_preflight(http_error(code), success())
                self.assertIsNone(error)
                self.assertEqual(len(calls), 2)
                self.assertEqual(sleeps, [3])

    def test_transient_network_error_uses_two_bounded_retries(self):
        error, calls, sleeps = run_preflight(TimeoutError("synthetic"), urllib.error.URLError("synthetic"), success())
        self.assertIsNone(error)
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [3, 6])

    def test_transient_exhaustion_stops_at_three_attempts(self):
        error, calls, sleeps = run_preflight(http_error(503), http_error(503), http_error(503))
        self.assertIn("HTTP 503", error)
        self.assertEqual(len(calls), 3)
        self.assertEqual(sleeps, [3, 6])

    def test_402_after_transient_is_not_retried(self):
        error, calls, sleeps = run_preflight(http_error(503), http_error(402), http_error(402))
        self.assertIn("HTTP 402", error)
        self.assertEqual(len(calls), 2)
        self.assertEqual(sleeps, [3])

    def test_missing_config_does_not_touch_network(self):
        for params in ({"url": ""}, {"key": ""}):
            with self.subTest(params=params):
                error, calls, sleeps = run_preflight(**params)
                self.assertIn("missing", error)
                self.assertEqual(calls, [])
                self.assertEqual(sleeps, [])

    def test_results_shell_entrypoint_settlement_order_without_full_rebuild(self):
        # Only the shell control flow runs: all Python invocations are recorded and
        # stubbed, so no database, network, files or Telegram are involved.
        workflow_steps = workflow("prophunter_results.yml")["jobs"]["results"]["steps"]
        script = next(step["run"] for step in workflow_steps
                      if "python -u prophunter_results.py" in step.get("run", ""))
        expected = ["prop_hunter_result_date_test.py", "prop_hunter_quote_incidents.py",
                    "prop_hunter_settler.py", "prop_hunter_settler_extras.py", "prop_hunter_team_settler.py"]
        for replay, refresh, retention in (("0", "0", True), ("1", "0", False), ("1", "1", True)):
            with self.subTest(replay=replay, refresh=refresh):
                commands = subprocess.run(["bash", "-eu", "-c",
                                           'python() { printf "%s\\n" "$*"; }\n' + script],
                                          env={**os.environ, "PH_SETTLEMENT_REPLAY": replay,
                                               "PH_WNBA_REFRESH": refresh},
                                          capture_output=True, text=True, check=True).stdout.splitlines()
                sequence = expected + (["prop_hunter_gamelog_retention.py --apply"] if retention else [])
                sequence += ["-u prophunter_results.py", "prop_hunter_pending_audit.py"]
                self.assertEqual(commands, sequence)

    def test_learning_retained_and_feature_rebuild_still_available(self):
        learning = results_step("Learn from settled picks")
        for name in ("prop_hunter_learning_update.py", "prop_hunter_model_registry.py",
                     "prop_hunter_coverage_watchdog.py", "prop_hunter_market_discovery.py",
                     "prop_hunter_retrainer.py"):
            self.assertIn("python " + name, learning)
        for name in ("prop_hunter_maintenance.yml", "prop_hunter_feature_rebuild.yml"):
            with self.subTest(workflow=name):
                steps = [step.get("run", "") for job in workflow(name)["jobs"].values()
                         for step in job["steps"]]
                self.assertTrue(any("python prop_hunter_feature_builder.py" in step for step in steps))

    def test_no_live_push_or_pr_activation(self):
        self.assertEqual(set(workflow("prophunter_results.yml")["on"]), {"workflow_dispatch", "schedule"})
        self.assertEqual(set(workflow("prop_hunter_egress_qa.yml")["on"]), {"pull_request"})


if __name__ == "__main__":
    unittest.main()
