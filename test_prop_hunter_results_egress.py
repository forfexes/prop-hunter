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


class TargetedSettlementBudget(unittest.TestCase):
    """Exercise the real settler retrieval, not a copy or any live transport."""

    def setUp(self):
        from prop_hunter_shared_utils import SupabaseQuotaError, SupabaseBudgetError
        import prop_hunter_shared_utils as U
        import prop_hunter_settler as S
        from types import SimpleNamespace
        self.U, self.S, self.Page = U, S, SimpleNamespace
        self.QuotaError, self.BudgetError = SupabaseQuotaError, SupabaseBudgetError
        self.pick = {"player_name":"Example Player","league":"NBA","date":"2020-01-01",
                     "market":"Points Over 10.5","status":"pending"}
        self.enterContext(patch.object(U, "_SUPABASE_QUOTA_BLOCKED", False))
        self.enterContext(patch.object(U, "_EGRESS_BYTES", 0))
        self.enterContext(patch.object(U, "_MAX_EGRESS_ROW_BYTES", {}))
        self.enterContext(patch.dict(os.environ, {"PH_SUPABASE_RUN_EGRESS_BYTES":"0"}))
        self.global_read = self.enterContext(patch.object(S, "select_rows"))

    def query(self, *outcomes):
        sb, query = Mock(), Mock()
        sb.table.return_value = query
        for method in ("select", "in_", "gte", "lte", "order", "range"):
            getattr(query, method).return_value = query
        query.execute.side_effect = outcomes
        return sb, query

    def test_empty_pick_list_skips_client_and_global_read(self):
        with patch.object(self.S, "supabase_client") as client:
            self.assertEqual(self.S._load_relevant_gamelogs([]), [])
            self.assertEqual(self.S._load_relevant_gamelogs([{"date":"2020-01-01"}]), [])
        client.assert_not_called()
        self.global_read.assert_not_called()

    def test_missing_client_fails_closed_no_global_read(self):
        with patch.object(self.S, "supabase_client", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "picks remain pending"):
                self.S._load_relevant_gamelogs([self.pick])
        self.global_read.assert_not_called()

    def test_targeted_paging_measures_and_reserves_each_page_once(self):
        first = [{"id":j} for j in range(1000,0,-1)]
        last = [{"id":0}]
        sb, q = self.query(self.Page(data=first), self.Page(data=last))
        with patch.object(self.S,"supabase_client",return_value=sb), \
             patch.object(self.U,"_reserve_read",wraps=self.U._reserve_read) as reserve, \
             patch.object(self.U,"_measure_read",wraps=self.U._measure_read) as measure:
            self.assertEqual(self.S._load_relevant_gamelogs([self.pick]), first+last)
        self.assertEqual(q.execute.call_count,2)
        self.assertEqual([x.args for x in q.range.call_args_list],[(0,999),(1000,1999)])
        self.assertEqual([x.args for x in sb.table.call_args_list],[("prop_hunter_player_gamelogs",)]*2)
        self.assertEqual([x.args for x in q.select.call_args_list],[("*",)]*2)
        self.assertEqual([(x.args,x.kwargs) for x in q.order.call_args_list],[(("id",),{"desc":True})]*2)
        self.assertEqual([x.args for x in q.in_.call_args_list],
                         [("normalized_name",["example player"])]*2)
        self.assertEqual([x.args for x in q.gte.call_args_list],[("game_date","2019-12-31")]*2)
        self.assertEqual([x.args for x in q.lte.call_args_list],[("game_date","2020-01-03")]*2)
        self.assertEqual([x.args for x in reserve.call_args_list],[("prop_hunter_player_gamelogs","*",1000)]*2)
        self.assertEqual([x.args for x in measure.call_args_list],
                         [("prop_hunter_player_gamelogs","*",first),("prop_hunter_player_gamelogs","*",last)])
        self.assertEqual(self.U._EGRESS_BYTES,self.U._row_bytes(first)+self.U._row_bytes(last))
        self.global_read.assert_not_called()

    def test_quota_latches_and_never_repeats_or_scans_global(self):
        class Quota(RuntimeError):
            code = "402"
        sb,q = self.query(Quota("exceed_egress_quota"))
        with patch.object(self.S,"supabase_client",return_value=sb) as client:
            with self.assertRaises(self.QuotaError):
                self.S._load_relevant_gamelogs([self.pick])
            with self.assertRaises(self.QuotaError):
                self.S._load_relevant_gamelogs([self.pick])
            self.assertEqual(client.call_count,1)
        self.assertEqual(q.execute.call_count,1)
        self.assertTrue(self.U._SUPABASE_QUOTA_BLOCKED)
        self.global_read.assert_not_called()

    def test_permanent_and_transient_page_errors_no_global_retry(self):
        for status in (401,403,429,500,503,None):
            with self.subTest(status=status):
                error = RuntimeError("synthetic failure") if status else TimeoutError("synthetic")
                if status:
                    error.status_code = status
                sb,q = self.query(error)
                with patch.object(self.S,"supabase_client",return_value=sb):
                    with self.assertRaisesRegex(RuntimeError,"picks remain pending"):
                        self.S._load_relevant_gamelogs([self.pick])
                self.assertEqual(q.execute.call_count,1)
        self.global_read.assert_not_called()

    def test_budget_pre_reserve_and_post_measure_abort(self):
        for cap, outcomes, calls in ((1, (), 0),
                                    (4096100, (self.Page(data=[{"raw":"x"*4096200}]),), 1)):
            with self.subTest(cap=cap), patch.dict(os.environ,{"PH_SUPABASE_RUN_EGRESS_BYTES":str(cap)}), \
                    patch.object(self.U,"_EGRESS_BYTES",0), patch.object(self.U,"_MAX_EGRESS_ROW_BYTES",{}):
                sb,q = self.query(*outcomes)
                with patch.object(self.S,"supabase_client",return_value=sb):
                    with self.assertRaises(self.BudgetError):
                        self.S._load_relevant_gamelogs([self.pick])
                self.assertEqual(q.execute.call_count,calls)
        self.global_read.assert_not_called()

    def test_local_budget_stops_before_second_page_without_settlement(self):
        first = [{"id":i} for i in range(1000)]
        cap = 4096000 + self.U._row_bytes(first) - 1
        sb,q = self.query(self.Page(data=first),self.Page(data=[]))
        with patch.dict(os.environ,{"PH_SUPABASE_RUN_EGRESS_BYTES":str(cap)}), \
             patch.object(self.S,"load_picks",return_value=[self.pick]), \
             patch.object(self.S,"supabase_client",return_value=sb), \
             patch.object(self.S,"safe_json_write") as save, \
             patch.object(self.S,"persist_settlements") as persist, \
             patch.object(self.S,"_espn_fallback_gamelog") as fallback:
            with self.assertRaises(self.BudgetError):
                self.S.main()
            for m in (save,persist,fallback):
                m.assert_not_called()
        self.assertEqual(q.execute.call_count,1)
        self.assertEqual(self.U._EGRESS_BYTES,self.U._row_bytes(first))
        self.global_read.assert_not_called()

    def test_malformed_page_is_not_empty(self):
        for malformed in (None, {}, [None], [{"id":i} for i in range(1001)]):
            with self.subTest(malformed=malformed):
                sb,q = self.query(self.Page(data=malformed))
                with patch.object(self.S,"supabase_client",return_value=sb):
                    with self.assertRaisesRegex(RuntimeError,"picks remain pending"):
                        self.S._load_relevant_gamelogs([self.pick])
                self.assertEqual(q.execute.call_count,1)
        self.global_read.assert_not_called()

    def test_duplicate_or_missing_page_ids_abort_instead_of_partial_results(self):
        first = [{"id":i} for i in range(1000)]
        for pages in ((self.Page(data=[{}]),),
                      (self.Page(data=[{"id":1},{"id":1}]),),
                      (self.Page(data=first),self.Page(data=[{"id":999}]))):
            with self.subTest(pages=len(pages)):
                sb,q = self.query(*pages)
                with patch.object(self.S,"supabase_client",return_value=sb):
                    with self.assertRaisesRegex(RuntimeError,"picks remain pending"):
                        self.S._load_relevant_gamelogs([self.pick])
                self.assertEqual(q.execute.call_count,len(pages))
        self.global_read.assert_not_called()

    def test_main_partial_page_failure_never_grades_or_writes(self):
        first = [{"id":i} for i in range(1000)]
        sb,q = self.query(self.Page(data=first), TimeoutError("second page failed"))
        with patch.object(self.S,"load_picks",return_value=[self.pick]), \
             patch.object(self.S,"supabase_client",return_value=sb), \
             patch.object(self.S,"safe_json_write") as save, \
             patch.object(self.S,"persist_settlements") as persist, \
             patch.object(self.S,"_espn_fallback_gamelog") as fallback, \
             patch.object(self.S,"learn_aliases") as aliases:
            with self.assertRaisesRegex(RuntimeError,"picks remain pending"):
                self.S.main()
            for mock in (save,persist,fallback,aliases):
                mock.assert_not_called()
        self.assertEqual(q.execute.call_count,2)
        self.global_read.assert_not_called()


class ShadowEgress(unittest.TestCase):
    def setUp(self):
        import prop_hunter_shared_utils as U
        self.U = U
        self.enterContext(patch.object(U, "_SUPABASE_QUOTA_BLOCKED", False))
        self.enterContext(patch.dict(os.environ, {"PH_SUPABASE_RUN_EGRESS_BYTES": "0"}))
        self.script = next(step["run"] for step in
                           workflow("prop_hunter_shadow_data.yml")["jobs"]["shadow-data"]["steps"]
                           if step.get("name") == "Collect shadow league data")
        self.code = self.script.split("python - <<'PY'\n", 1)[1].split("\nPY\n", 1)[0]
        self.snapshot = self.enterContext(patch.object(U, "snapshot_supabase_client"))
        self.primary = self.enterContext(patch.object(U, "supabase_client"))

    def query(self, client, outcome):
        sb, q = Mock(), Mock()
        client.return_value = sb
        sb.table.return_value = q
        q.select.return_value = q
        q.range.return_value = q
        q.execute.side_effect = [outcome]
        return sb, q

    def run_preflight(self):
        exec(compile(self.code, "<shadow preflight>", "exec"), {})

    def test_healthy_empty_tables_one_read_per_actual_destination(self):
        s, sq = self.query(self.snapshot, Mock(data=[]))
        p, pq = self.query(self.primary, Mock(data=[]))
        self.run_preflight()
        s.table.assert_called_once_with("prop_hunter_prop_snapshots")
        p.table.assert_called_once_with("prop_hunter_source_audit")
        sq.select.assert_called_once_with("snapshot_id")
        pq.select.assert_called_once_with("source_name")
        for q in (sq, pq):
            q.range.assert_called_once_with(0, 0)
            q.execute.assert_called_once_with()
            q.delete.assert_not_called()

    def test_quota_on_secondary_aborts_before_primary_without_retry(self):
        class Quota(RuntimeError):
            code = "402"
        _, q = self.query(self.snapshot, Quota("exceed_egress_quota"))
        with self.assertRaises(self.U.SupabaseQuotaError):
            self.run_preflight()
        q.execute.assert_called_once_with()
        self.primary.assert_not_called()
        self.assertTrue(self.U._SUPABASE_QUOTA_BLOCKED)

    def test_quota_on_primary_aborts_after_one_read_per_destination(self):
        class Quota(RuntimeError):
            code = "402"
        _, sq = self.query(self.snapshot, Mock(data=[]))
        _, pq = self.query(self.primary, Quota("exceed_egress_quota"))
        with self.assertRaises(self.U.SupabaseQuotaError):
            self.run_preflight()
        sq.execute.assert_called_once_with()
        pq.execute.assert_called_once_with()

    def test_missing_secondary_and_nonquota_errors_fail_closed(self):
        self.snapshot.return_value = None
        with self.assertRaisesRegex(RuntimeError, "Supabase missing"):
            self.run_preflight()
        self.primary.assert_not_called()
        _, q = self.query(self.snapshot, TimeoutError("synthetic"))
        with self.assertRaises(TimeoutError):
            self.run_preflight()
        q.execute.assert_called_once_with()
        self.primary.assert_not_called()

    def test_actual_shell_never_calls_retention_or_providers_after_preflight_failure(self):
        stub = 'python() { printf "%s\\n" "$*"; if [ "$1" = "-" ]; then cat >/dev/null; return "$STUB_RC"; fi; }\n'
        for rc in ("0", "1"):
            for gleague in ("0", "1"):
                with self.subTest(rc=rc, gleague=gleague):
                    proc = subprocess.run(["bash", "-c", stub + self.script],
                                          env={**os.environ, "STUB_RC": rc,
                                               "PH_GLEAGUE_DATA_ENABLED": gleague},
                                          capture_output=True, text=True)
                    expected = ["-"]
                    if rc == "0":
                        expected += ["prop_hunter_snapshot_retention.py --apply",
                                     "prop_hunter_shadow_leagues.py"]
                        if gleague == "1":
                            expected += ["prop_hunter_backfill_gleague.py"]
                    self.assertEqual(proc.returncode, int(rc))
                    self.assertEqual(proc.stdout.splitlines(), expected)

    def test_actual_shell_never_collects_after_retention_timeout(self):
        stub = ('python() { printf "%s\\n" "$*"; '
                'if [ "$1" = "-" ]; then cat >/dev/null; return 0; fi; '
                'if [ "$1" = "prop_hunter_snapshot_retention.py" ]; then return 1; fi; }\n')
        for gleague in ("0", "1"):
            with self.subTest(gleague=gleague):
                proc = subprocess.run(["bash", "-c", stub + self.script],
                                      env={**os.environ, "PH_GLEAGUE_DATA_ENABLED": gleague},
                                      capture_output=True, text=True)
                self.assertEqual(proc.returncode, 1)
                self.assertEqual(proc.stdout.splitlines(), ["-", "prop_hunter_snapshot_retention.py --apply"])


if __name__ == "__main__":
    unittest.main()
