"""Offline regressions for source priority, snapshot projection and shadow health."""
import copy
import os
import unittest
from unittest.mock import Mock, patch

import prop_hunter_source_orchestrator as orchestrator
import prop_hunter_shadow_leagues as shadow
import prop_hunter_sgo as sgo
import prop_hunter_oddspapi as oddspapi


class OperationalSources(unittest.TestCase):
    def sample(self, league="AHL", **kwargs):
        row = dict(
            source="sportsgameodds", bookmaker="fixture_book",
            sport=league, league=league, source_event_id="fixture-event",
            player_name="Fixture Player", market="shots_on_goal",
            market_key="shots_on_goal", direction="over", line=2.5,
            odds_decimal=1.91, raw={"score": 4},
        )
        row.update(kwargs)
        return row

    def test_publish_priority_is_stable_and_exact(self):
        jobs = [(name, lambda: []) for name in (
            "draftkings_nba", "22betfake_nba", "1xbet_nhl", "22bet_all_nba",
            "bovada_nfl", "megapari_all", "betandyou_all",
        )]
        prioritized = orchestrator._prioritize_publish_jobs(
            jobs, {"22bet", "1xbet", "megapari", "betandyou"}
        )
        self.assertEqual([j[0] for j in prioritized], [
            "1xbet_nhl", "22bet_all_nba", "megapari_all", "betandyou_all",
            "draftkings_nba", "22betfake_nba", "bovada_nfl",
        ])
        self.assertEqual(orchestrator._prioritize_publish_jobs(jobs, set()), jobs)

    def test_1xbet_recovery_rotates_before_other_publish_books_without_dropping_jobs(self):
        names = ("draftkings_nba", "1xbet_nba", "1xbet_nfl", "1xbet_nhl",
                 "1xbet_ncaab", "1xbet_ncaaf", "1xbet_euroleague",
                 "22bet_all_nfl", "megapari_all", "betandyou_all", "1xbetfake_nba")
        jobs = [(name, lambda: []) for name in names]
        allowed = {"1xbet", "22bet", "megapari", "betandyou"}
        first_probes = []
        for run in range(6):
            with patch.dict(os.environ, {"GITHUB_RUN_NUMBER": str(run)}):
                ordered = orchestrator._prioritize_publish_jobs(jobs, allowed)
            result = [j[0] for j in ordered]
            first_probes.append(result[0])
            self.assertEqual(result[1:4], ["22bet_all_nfl", "megapari_all", "betandyou_all"])
            self.assertEqual(result[-2:], ["draftkings_nba", "1xbetfake_nba"])
            self.assertCountEqual(result, names)
        self.assertEqual(first_probes, list(names[1:7]))
        with patch.dict(os.environ, {"GITHUB_RUN_NUMBER": "not-a-run"}):
            ordered = orchestrator._prioritize_publish_jobs(jobs, allowed)
        self.assertEqual(ordered[0][0], "1xbet_nba")
        only_1xbet = orchestrator._prioritize_publish_jobs(jobs, {"1xbet"})
        self.assertEqual([j[0] for j in only_1xbet][:6], list(names[1:7]))

    def test_budget_reaches_other_publish_book_after_one_empty_1xbet_probe(self):
        clock = [0]
        calls = []
        def call(source, fetch, age):
            calls.append(source)
            clock[0] += 10 if source.startswith("1xbet_") else 156
            return [], orchestrator._audit(source, "empty", [], 0)
        jobs = [(name, lambda: []) for name in (
            "1xbet_nba", "1xbet_nfl", "1xbet_nhl", "22bet_nba", "draftkings_nba")]
        with patch.dict(os.environ, {"PH_PUBLISH_BOOKS": "22bet,1xbet",
                                     "PH_SOURCE_BUDGET_SEC": "165",
                                     "GITHUB_RUN_NUMBER": "1",
                                     "PH_BROWSER_ENABLED": "0"}), \
             patch.object(orchestrator, "_direct_jobs", return_value=jobs), \
             patch.object(orchestrator, "_call", side_effect=call), \
             patch.object(orchestrator.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(orchestrator, "safe_json_write") as write, \
             patch.object(orchestrator, "_upsert_chunks"), \
             patch.object(orchestrator, "persist_registry"):
            self.assertEqual(orchestrator.collect("NBA"), [])
        self.assertEqual(calls, ["1xbet_nfl", "22bet_nba"])
        self.assertEqual(write.call_args_list[1].args[1][-1]["status"], "budget_exhausted")
        budget = write.call_args_list[1].args[1][-1]["payload"]
        self.assertEqual(budget["deferred_sources"], ["1xbet_nba", "1xbet_nhl", "draftkings_nba"])
        self.assertEqual(len(write.call_args_list[1].args[1]), 3)

    def test_budget_runs_allowed_book_before_context(self):
        clock = [0]
        calls = []
        def call(source, fetch, age):
            calls.append(source)
            clock[0] += 166
            return [], orchestrator._audit(source, "empty", [], 166)
        jobs = [("draftkings_nba", lambda: []), ("22bet_nba", lambda: [])]
        with patch.dict(os.environ, {"PH_PUBLISH_BOOKS": "22bet",
                                     "PH_SOURCE_BUDGET_SEC": "165",
                                     "PH_BROWSER_ENABLED": "0"}), \
             patch.object(orchestrator, "_direct_jobs", return_value=jobs), \
             patch.object(orchestrator, "_call", side_effect=call), \
             patch.object(orchestrator.time, "monotonic", side_effect=lambda: clock[0]), \
             patch.object(orchestrator, "safe_json_write") as write, \
             patch.object(orchestrator, "_upsert_chunks"), \
             patch.object(orchestrator, "persist_registry"):
            self.assertEqual(orchestrator.collect("NBA"), [])
        self.assertEqual(calls, ["22bet_nba"])
        audits = write.call_args_list[1].args[1]
        self.assertEqual(audits[-1]["status"], "budget_exhausted")
        self.assertEqual(audits[-1]["payload"]["deferred_sources"], ["draftkings_nba"])
        self.assertEqual(len(audits), 2)

    def test_snapshot_projection_preserves_label_without_mutation(self):
        row = self.sample(market_label="Player shots", observed_at="fixture")
        original = copy.deepcopy(row)
        projected, = orchestrator._snapshot_rows_for_db([row])
        self.assertNotIn("market_label", projected)
        self.assertNotIn("observed_at", projected)
        self.assertEqual(projected["raw"]["market_label"], "Player shots")
        self.assertEqual(row, original)

    def test_shadow_rejects_other_league_and_invalid_prices(self):
        for row in (self.sample("NHL"), self.sample(sport="NHL"),
                    self.sample(odds_decimal=float("nan")),
                    self.sample(odds_decimal=float("inf")), None):
            self.assertIsNone(shadow._shadow_row(row, "AHL", "sportsgameodds"))

    def test_shadow_fallback_after_invalid_rows(self):
        with patch.object(shadow, "_fetch_sgo", return_value=([self.sample("NHL")], "ok")), \
             patch.object(shadow, "_fetch_oddspapi", return_value=([self.sample()], "ok")):
            rows, provider, attempts = shadow._collect_league("AHL", shadow.SHADOW_LEAGUES["AHL"])
        self.assertEqual(provider, "oddspapi")
        self.assertEqual([a["status"] for a in attempts], ["invalid_rows", "ok"])
        self.assertEqual(len(rows), 1)
        self.assertFalse(rows[0]["card_eligible"])
        self.assertFalse(rows[0]["settlement_supported"])
        self.assertEqual(rows[0]["risk_class"], "shadow")

    def test_shadow_degraded_vs_empty_audit(self):
        plans = {k: shadow.SHADOW_LEAGUES[k] for k in ("AHL", "SWISS_NL")}
        with patch.object(shadow, "SHADOW_LEAGUES", plans), \
             patch.object(shadow, "_fetch_sgo", return_value=([], "not_configured")), \
             patch.object(shadow, "_fetch_oddspapi", side_effect=[([], "http_429"), ([], "ok")]), \
             patch.object(shadow, "upsert_rows") as write:
            shadow.main()
        write.assert_called_once()
        table, rows, conflict = write.call_args.args
        self.assertEqual(table, "prop_hunter_source_audit")
        self.assertEqual([r["status"] for r in rows], ["degraded", "empty"])
        self.assertEqual(rows[0]["raw"]["attempts"][1]["status"], "http_429")
        self.assertFalse(rows[0]["raw"]["card_eligible"])

    def test_sgo_http_status_is_sanitized(self):
        response = Mock(status_code=429)
        with patch.object(sgo, "API_KEY", "fixture-key"), \
             patch.object(sgo.requests, "get", return_value=response):
            self.assertEqual(sgo._request_events({}), [])
            self.assertEqual(sgo.last_status(), "http_429")
        with patch.object(sgo, "API_KEY", ""):
            self.assertEqual(sgo._request_events({}), [])
            self.assertEqual(sgo.last_status(), "not_configured")
        response.status_code = 200
        response.json.return_value = {"data": []}
        with patch.object(sgo, "API_KEY", "fixture-key"), \
             patch.object(sgo.requests, "get", return_value=response):
            self.assertEqual(sgo._request_events({}), [])
            self.assertEqual(sgo.last_status(), "ok")

    def test_oddspapi_reports_quota_not_no_games(self):
        with patch.object(oddspapi, "configured", return_value=True), \
             patch.object(oddspapi, "fetch_oddspapi_props", return_value=[]), \
             patch.object(oddspapi, "last_http", side_effect=[
                 {}, {"sports": {"status": 429, "all_keys_exhausted": True}}
             ]):
            self.assertEqual(shadow._fetch_oddspapi("icehockey_ahl"), ([], "http_429"))

    def test_shadow_defers_exhausted_oddspapi_without_another_fetch(self):
        for status in (401, 429):
            with patch.object(oddspapi, "configured", return_value=True), \
                 patch.object(oddspapi, "last_http", return_value={
                     "sports": {"status": status, "all_keys_exhausted": True}}), \
                 patch.object(oddspapi, "fetch_oddspapi_props") as fetch:
                self.assertEqual(shadow._fetch_oddspapi("icehockey_ahl"), ([], f"deferred_http_{status}"))
                fetch.assert_not_called()

    def test_shadow_reports_first_refusal_then_deferred_and_preserves_other_sources(self):
        diag = {}
        def refused(*args, **kwargs):
            diag["sports"] = {"status": 429, "all_keys_exhausted": True}
            return []
        plans = {k: shadow.SHADOW_LEAGUES[k] for k in ("SWISS_NL", "AHL", "CFL")}
        with patch.object(shadow, "SHADOW_LEAGUES", plans), \
             patch.object(oddspapi, "configured", return_value=True), \
             patch.object(oddspapi, "fetch_oddspapi_props", side_effect=refused) as fetch, \
             patch.object(oddspapi, "last_http", side_effect=lambda: dict(diag)), \
             patch.object(shadow, "_fetch_sgo", return_value=([], "not_configured")) as sgo_fetch, \
             patch.object(shadow, "upsert_rows") as write:
            shadow.main()
        self.assertEqual(fetch.call_count, 1)
        self.assertEqual(sgo_fetch.call_count, 2)
        audits = write.call_args.args[1]
        self.assertEqual([r["status"] for r in audits], ["degraded"] * 3)
        self.assertEqual([r["raw"]["attempts"][-1]["status"] for r in audits],
                         ["http_429", "deferred_http_429", "deferred_http_429"])

    def test_g_league_has_supported_sgo_fallback(self):
        key = shadow.SHADOW_LEAGUES["NBA_G_LEAGUE"]["sgo"]
        self.assertEqual(sgo.LEAGUE_BY_SPORT[key], "NBA_G_LEAGUE")


if __name__ == "__main__":
    unittest.main()
