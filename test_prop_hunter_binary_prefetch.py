"""Exercise production DD/TD enrichment and decision logic without a DB."""
import ast
from datetime import date, datetime, timedelta, timezone
import logging
import os
from pathlib import Path
from types import SimpleNamespace
import unittest


class Query:
    def __init__(self, db):
        self.db = db
        self.equals = {}
        self.not_ = self

    def select(self, *args): return self
    def in_(self, *args): return self
    def eq(self, k, v):
        self.equals[k] = v
        return self
    def is_(self, *args): return self
    def order(self, *args, **kwargs): return self
    def limit(self, *args): return self

    def execute(self):
        if "league" in self.equals:
            self.db.reads.append(self.equals)
            if self.db.error:
                raise OSError("unavailable")
            return SimpleNamespace(data=self.db.full)
        return SimpleNamespace(data=self.db.batch)


def fixture(market, **features):
    return SimpleNamespace(player="Test Player", sport="NBA", market=market,
        commence_time=datetime(2026, 12, 8, tzinfo=timezone.utc), direction="over",
        point=None, odds=4, features={"odds_observed": True,
        "bookmaker": "testbook", "source": "testsource", **features})


class BinaryPrefetchRegression(unittest.TestCase):
    def setUp(self):
        full = [dict(normalized_name="test player", league="NBA",
            game_date=(date(2026, 12, 7) - timedelta(days=i)).isoformat(),
            game_id=str(i+1), source="espn_summary_backfill", raw={"athlete_id": "831"},
            minutes=25, points=20 if i < 9 else 5, rebounds=12 if i < 9 else 2,
            assists=11 if i < 4 else 3, steals=0, blocks=0,
            double_double=float(i < 9), triple_double=float(i < 4))
            for i in range(16)]
        self.db = SimpleNamespace(full=full, batch=full[:7], reads=[], error=False)
        self.db.table = lambda table: Query(self.db)
        path = Path(__file__).with_name("prophunter_core_1391.py")
        source = path.read_text()
        compile(source, str(path), "exec")
        names = {"enrich_gamelogs_fairprob", "_basket_binary_special", "_binary_history_identity",
                 "_basket_binary_yes_metrics"}
        tree = ast.parse(source)
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef)
                     and node.name in names]
        self.ns = dict(_sb_read=lambda: self.db, norm_name=str.lower,
            datetime=datetime, timezone=timezone, os=os, re=__import__("re"),
            _GAMELOG_CACHE={}, log=logging.getLogger(__name__),
            edge_pct=lambda p, o: p-1/o)
        exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), "exec"), self.ns)

    def run_binary(self, *props):
        self.ns["enrich_gamelogs_fairprob"](list(props))
        return [self.ns["_basket_binary_yes_metrics"](p, self.ns["_basket_binary_special"](p))
                for p in props]

    def test_thin_batch_reads_exact_history_once_for_dd_and_td(self):
        dd, td = fixture("double_double"), fixture("Triple Double")
        td.odds = 12
        self.assertTrue(all(metrics for metrics, _ in self.run_binary(dd, td)))
        self.assertEqual(self.db.reads, [{"normalized_name": "test player", "league": "NBA"}])
        self.assertEqual((dd.features["gamelog_l15_n"], td.features["gamelog_l15_n"]), (15, 15))
        self.assertEqual((dd.features["gamelog_dd_rate"], td.features["gamelog_dd_rate"]), (.600, .267))

    def test_no_refill_from_older_games_after_latest_stat_missing(self):
        self.db.full[0].update(double_double=None, rebounds=None, assists=None, steals=None, blocks=None)
        dd = fixture("Double Double")
        self.run_binary(dd)
        self.assertEqual(dd.features["gamelog_l15_n"], 14)

    def test_unavailable_lookup_and_unobserved_price_still_reject(self):
        self.db.error = True
        self.assertEqual(self.run_binary(fixture("Double Double"))[0], (None, "ddtd_l15_sample"))
        self.db.error = False
        self.ns["_GAMELOG_CACHE"].clear()
        self.assertEqual(self.run_binary(fixture("Double Double", odds_observed=False))[0],
                         (None, "unverified_odds"))

    def test_same_league_namesakes_cannot_pad_sample(self):
        self.db.full[8]["raw"] = {"athlete_id": "471"}
        dd = fixture("Double Double")
        self.assertEqual(self.run_binary(dd)[0], (None, "ddtd_l15_sample"))
        self.assertEqual(dd.features["gamelog_l15_n"], 0)

    def test_unidentified_rows_do_not_expand_thin_history(self):
        self.db.full[8]["raw"] = {}
        dd = fixture("Double Double")
        self.assertEqual(self.run_binary(dd)[0], (None, "ddtd_l15_sample"))
        self.assertEqual(dd.features["gamelog_l15_n"], 7)

    def test_provider_identifiers_are_not_interchangeable(self):
        self.db.full[8].update(source="nba_api", raw={"Player_ID": 831})
        self.assertEqual(self.run_binary(fixture("Double Double"))[0],
                         (None, "ddtd_l15_sample"))

    def test_partial_cached_loss_cannot_supply_l15(self):
        self.db.full[0].update(points=5, rebounds=2, assists=3,
                               steals=None, blocks=None, double_double=False)
        dd = fixture("Double Double")
        self.run_binary(dd)
        self.assertEqual(dd.features["gamelog_l15_n"], 14)

    def test_partial_measured_win_still_counts_without_flag(self):
        self.db.full[0].update(assists=None, steals=None, blocks=None, double_double=None)
        dd = fixture("Double Double")
        self.run_binary(dd)
        self.assertEqual(dd.features["gamelog_l15_n"], 15)
        self.assertEqual(dd.features["gamelog_l15_hits"], 9)

    def test_flag_conflict_and_malformed_counts_stay_unknown(self):
        self.db.full[0]["double_double"] = False  # measured win conflicts
        self.db.full[1].update(points=1, rebounds=2, assists=3, steals=0, blocks=True,
                               double_double=False)
        self.db.full[2].update(points=1, rebounds=2, assists=3, steals=0, blocks=float("inf"),
                               double_double=False)
        dd = fixture("Double Double")
        self.run_binary(dd)
        self.assertEqual(dd.features["gamelog_l15_n"], 12)

    def test_minutes_and_duplicate_game_ids_cannot_create_appearances(self):
        self.db.full[0]["minutes"] = 0
        self.db.full[1]["game_id"] = self.db.full[2]["game_id"]
        dd = fixture("Double Double")
        self.run_binary(dd)
        self.assertEqual(dd.features["gamelog_l15_n"], 12)

    def test_wnba_triple_double_requires_measured_categories(self):
        for row in self.db.full:
            row["league"] = "WNBA"
        self.db.full[0].update(points=6, rebounds=2, assists=0, steals=None,
                               blocks=None, triple_double=False)
        # Actual ESPN retained WNBA shape includes measured MIN and original
        # category cells. Keep the intended missing-category regression isolated.
        for row in self.db.full:
            row["raw"]["stat_map"] = {
                "MIN": row["minutes"], "PTS": row["points"], "REB": row["rebounds"],
                "AST": row["assists"], "STL": row["steals"], "BLK": row["blocks"],
            }
        td = fixture("Triple Double")
        td.sport = "WNBA"
        self.run_binary(td)
        self.assertEqual(td.features["gamelog_l15_n"], 14)

    def test_retained_raw_missing_and_normalized_conflict_not_rescued(self):
        self.db.full[0]["raw"]["stat_map"] = {"PTS": 5, "REB": 2, "AST": 3, "STL": 0}
        dd = fixture("Double Double")
        self.run_binary(dd)
        self.assertEqual(dd.features["gamelog_l15_n"], 14)

    def test_same_reference_day_is_not_pregame_form(self):
        self.db.full[0]["game_date"] = "2026-12-08"
        dd = fixture("Double Double")
        self.run_binary(dd)
        self.assertEqual(dd.features["gamelog_l15_n"], 14)

    def test_complete_batch_does_not_use_extra_read(self):
        self.db.batch = self.db.full
        self.assertIsNotNone(self.run_binary(fixture("Double Double"))[0][0])
        self.assertEqual(self.db.reads, [])


if __name__ == "__main__":
    unittest.main()
