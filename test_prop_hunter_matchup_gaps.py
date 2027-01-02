"""Offline actual matchup-enrichment function with only provider responses mocked."""
import ast
from collections import defaultdict
from copy import deepcopy
import json
import logging
import os
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


def extract(core=None):
    source = core if core is not None else Path("prophunter_core_1391.py").read_text(encoding="utf-8")
    wanted = {"enrich_matchup", "_norm_team"}
    nodes = [node for node in ast.parse(source).body
             if isinstance(node, ast.FunctionDef) and node.name in wanted]
    assert {node.name for node in nodes} == wanted
    return compile(ast.Module(body=nodes, type_ignores=[]), "matchup-live", "exec")


def pick(team=None, home="Atlanta Hawks", away="Boston Celtics", market="points", sport="NBA"):
    features = {"fair_prob": 0.6}
    if team is not None:
        features["player_team"] = team
    return SimpleNamespace(player="NOT_LOGGED", sport=sport, market=market, direction="over",
                           home=home, away=away, features=features)


def run(props, rating=None, combined=None, source=None):
    warm = Mock(return_value={"ATL": {}, "BOS": {}})
    rating = rating or Mock(return_value=None)
    combined = combined or Mock(return_value=None)
    fake = SimpleNamespace(_ranked=warm, matchup_rating=rating, combo_matchup_rating=combined,
                           STAT_MATCH={"NBA": {"points": "points", "rebounds": "rebounds"}},
                           COMBO_STATS={"pr": ["points", "rebounds"]})
    logger = Mock(spec=logging.Logger)
    ns = dict(defaultdict=defaultdict, json=json, os=os, log=logger, _espn_abbr=lambda value: value)
    exec(extract(source), ns)
    with patch.dict(sys.modules, {"prop_hunter_matchup": fake}), patch.dict(
            os.environ, {"PH_MATCHUP_DEBUG": "", "PH_MATCHUP_PROB_WEIGHT": "0.06"}):
        output = ns["enrich_matchup"](props)
    return output, logger, warm, rating, combined


def gap_report(logger):
    matches = [c.args for c in logger.info.call_args_list
               if c.args[0] == "MATCHUP_ENRICHMENT_GAPS %s"]
    assert len(matches) == 1
    return json.loads(matches[0][1])


class MatchupGapTests(unittest.TestCase):
    def test_exclusive_reasons_and_unchanged_rating_calls(self):
        def rate(_sport, opponent, _stat, _direction):
            if opponent == "Boston Celtics":
                return dict(favourability=0.75, label="Test rating", rank=2, of=30)
            if opponent == "Throws":
                raise RuntimeError("PRIVATE ERROR TEXT")
            return None

        props = [pick(), pick("Boston Celtics", home=""),
                 pick("Unmatched Club"), pick("Atlanta Hawks", market="unmapped"),
                 pick("Boston Celtics"), pick("Atlanta Hawks", away="Throws"),
                 pick("Atlanta Hawks")]
        before = deepcopy(props)
        result, log, warm, rating, combined = run(props, rating=Mock(side_effect=rate))
        self.assertIs(result, props)
        self.assertEqual(gap_report(log), {
            "total": 7, "rated": 1, "rejected": {
                "missing_player_team": 1, "missing_fixture_side": 1,
                "team_mismatch": 1, "unknown_stat": 1, "no_rating": 1, "exception": 1}})
        self.assertEqual(props[:6], before[:6])
        self.assertEqual(props[-1].features["fair_prob"], 0.615)
        self.assertEqual(props[-1].features["matchup_rank"], 2)
        self.assertEqual([c.args[1] for c in rating.call_args_list],
                         ["Atlanta Hawks", "Throws", "Boston Celtics"])
        combined.assert_not_called()
        self.assertEqual(warm.call_count, 2)
        self.assertNotIn("NOT_LOGGED", repr(log.info.call_args_list))
        self.assertNotIn("PRIVATE ERROR TEXT", repr(log.info.call_args_list))

    def test_observed_roster_team_can_rate_without_player_team_field(self):
        p = pick()
        p.features["roster_team"] = "Atlanta Hawks"
        rating = Mock(return_value=dict(favourability=0.75, label="Measured", rank=3, of=30))
        result, log, warm, calls, combined = run([p], rating=rating)
        self.assertIs(result[0], p)
        self.assertEqual(gap_report(log), {"total": 1, "rated": 1, "rejected": {}})
        calls.assert_called_once_with("NBA", "Boston Celtics", "points", "over")
        self.assertEqual([c.args for c in warm.call_args_list], [("NBA",), ("NBA",)])
        self.assertEqual(p.features["matchup_rank"], 3)

    def test_multiple_source_claims_need_exact_consensus(self):
        good = pick("Atlanta Hawks")
        good.features["roster_team"] = "Atlanta Hawks"
        bad = pick("Atlanta Hawks")
        bad.features["roster_team"] = "Boston Celtics"
        no_fixture = pick()
        no_fixture.features.update(roster_team="Atlanta Hawks", actual_team="Atlanta Hawks")
        no_fixture.away = ""
        unmatched = pick()
        unmatched.features["roster_team"] = "Unmatched Club"
        rating = Mock(return_value=dict(favourability=0.7, label="Rated"))
        props, log, warm, calls, combined = run([good,bad,no_fixture,unmatched],
                                                 rating=rating)
        self.assertEqual(gap_report(log), {
            "total": 4, "rated": 1, "rejected": {
                "team_mismatch": 2, "missing_fixture_side": 1}})
        calls.assert_called_once_with("NBA", "Boston Celtics", "points", "over")
        self.assertNotIn("matchup_adj", bad.features)
        self.assertNotIn("matchup_adj", unmatched.features)

    def test_native_no_team_in_snapshot_shape_not_guessed(self):
        p = pick(market="unmapped")
        p.features.update({"source_event_id": "native-event", "home_team": p.home,
                           "away_team": p.away, "native_player_id": "999"})
        before = deepcopy(p)
        result, log, _, rating, combined = run([p])
        self.assertEqual(gap_report(log)["rejected"], {"missing_player_team": 1})
        self.assertEqual(result, [before])
        rating.assert_not_called()
        combined.assert_not_called()

    def test_all_snapshot_props_without_team_skip_every_defense_fetch(self):
        props = [pick(sport="NBA") for _ in range(42)]
        props += [pick(sport="NHL") for _ in range(48)]
        before = deepcopy(props)
        result, log, warm, rating, combo = run(props)
        self.assertEqual(result, before)
        self.assertEqual(gap_report(log), {"total": 90, "rated": 0,
                                           "rejected": {"missing_player_team": 90}})
        warm.assert_not_called()
        rating.assert_not_called()
        combo.assert_not_called()

    def test_warm_only_rateable_league_without_nba_diagnostic_fetch(self):
        # NBA was present but cannot rate a player without a verified team.
        # The WNBA prop has an exact opponent and a combo market.
        valid = pick("Atlanta Hawks", market="points+rebounds", sport="WNBA")
        combo = Mock(return_value=dict(favourability=0.75, label="Measured", components=2))
        props = [pick(sport="NBA"), pick("Atlanta Hawks", market="unmapped"),
                 valid, pick("Atlanta Hawks", market="points+rebounds", sport="WNBA")]
        result, log, warm, rating, combo = run(props, combined=combo)
        self.assertEqual(gap_report(log), {"total": 4, "rated": 2,
            "rejected": {"missing_player_team": 1, "unknown_stat": 1}})
        warm.assert_called_once_with("WNBA")
        rating.assert_not_called()
        self.assertEqual(combo.call_count, 2)
        self.assertEqual(result[2].features["fair_prob"], 0.615)

    def test_combo_path_counts_rating_and_preserves_adjustment_behavior(self):
        p = pick("Atlanta Hawks", market="points+rebounds")
        p.features["matchup_adj"] = 0.02
        combo = Mock(return_value=dict(favourability=0.8, label="Combination", components=2))
        result, log, _, rating, combined = run([p], combined=combo)
        self.assertEqual(gap_report(log), {"total": 1, "rated": 1, "rejected": {}})
        self.assertEqual(result[0].features["fair_prob"], 0.6)
        self.assertEqual(result[0].features["matchup_components"], 2)
        combined.assert_called_once_with("NBA", "Boston Celtics", ["points", "rebounds"], "over")
        rating.assert_not_called()

    def test_empty_batch_no_warm_or_log(self):
        result, log, warm, rating, combined = run([])
        self.assertEqual(result, [])
        warm.assert_not_called()
        rating.assert_not_called()
        combined.assert_not_called()
        log.info.assert_not_called()


if __name__ == "__main__":
    unittest.main()
