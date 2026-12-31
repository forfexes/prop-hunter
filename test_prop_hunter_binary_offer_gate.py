"""Offline regression through production selection functions, with only remote/runtime stubs."""
import ast
import logging
import os
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Dict, List, NamedTuple, Optional
from unittest import TestCase, main
from unittest.mock import patch

NAMES = ["_has_observed_price","_basket_binary_special","_basket_binary_yes_metrics","quality_filter_picks","_is_basket_pick","_is_mlb_pick","_source_prop_probability","_source_prop_team","_source_prop_game","_source_prop_direction","rescue_picks_from_props","_market_with_line","implied_prob","edge_pct","ev"]
try:
    SOURCE
except NameError:
    SOURCE = Path(__file__).with_name("prophunter_core_1391.py").read_text(encoding="utf-8")
try:
    FORM
except NameError:
    FORM = Path(__file__).with_name("prop_hunter_form_quality.py").read_text(encoding="utf-8")


class BinaryOffers(TestCase):
    def setUp(self):
        module = ast.parse(SOURCE)
        bodies = [n for n in module.body if isinstance(n, ast.FunctionDef) and n.name in NAMES]
        constants = dict(MAX_SINGLES_TOTAL=20, MIN_STAKE=.05, MAX_STAKE=1.0, RESCUE_MAX_PICKS=5)
        self.ns = dict(globals(), **constants, Pick=SimpleNamespace, load_learning_weights=lambda: {},
                       log=logging.getLogger(__name__), stake_for=lambda *args: 1.0,
                       _rescue_select_diverse=lambda rows, *_a, **_kw: rows)
        exec(compile(ast.Module(body=bodies, type_ignores=[]), "<production selection>", "exec"), self.ns)
        weights = ModuleType("prop_hunter_source_manager")
        weights.source_weight = lambda *args: 1.0
        weights.source_is_blocked = lambda *args: False
        owner = ModuleType("prop_hunter_owner_rescue_select")
        owner.select_publishable_owner_rescue = lambda picks: (picks, {"mode": "offline"})
        mocks = patch.dict(sys.modules, {weights.__name__: weights, owner.__name__: owner})
        mocks.start()
        self.addCleanup(mocks.stop)
        flags = patch.dict(os.environ, {"PH_OVER_ODDS_FILTER": "1", "PH_OVER_ODDS_CAP": "2.0"})
        flags.start()
        self.addCleanup(flags.stop)

    def quote(self, market="Triple Double", *, price=7.5, rate=.2, n=15, point=.5, direction="over", **features):
        return SimpleNamespace(type="single", emoji="🏀", sport="NBA", source_sport="NBA",
                               market=market, direction=direction, point=point, odds=price,
                               player="Test Player", game="Away @ Home", probability=.8, edge_pct=30,
                               stake=1.0, features={**dict(gamelog_n=n, gamelog_l15_n=n,
                               gamelog_dd_rate=rate, odds_observed=True, price_type="bookmaker",
                               bookmaker="test", source="official_test"), **features})

    def both(self, pick):
        return [self.ns["quality_filter_picks"]([pick]), self.ns["rescue_picks_from_props"]([pick])]

    def test_nba_triple_double_source_floor_and_observed_yes_price(self):
        # Exercise the real configured source floor and the runtime override,
        # with synthetic offers only; no network calls or real player claims.
        config = [node for node in ast.parse(SOURCE).body
                  if (isinstance(node, ast.ClassDef) and node.name in {"Market", "SportCfg"})
                  or (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
                      and node.target.id == "SPORTS")]
        namespace = dict(globals(), Prop=SimpleNamespace, SHARP_BOOK="pinnacle",
                         no_vig=lambda *_: None)
        exec(compile(ast.Module(body=config, type_ignores=[]), "<source markets>", "exec"), namespace)
        runtime = Path(__file__).with_name("prophunter_core_1392.py").read_text(encoding="utf-8")
        extractor = [node for node in ast.parse(runtime).body
                     if isinstance(node, ast.FunctionDef) and node.name == "extract_props_from_data"]
        self.assertEqual(len(extractor), 1)
        exec(compile(ast.Module(body=extractor, type_ignores=[]), "<runtime extractor>", "exec"), namespace)

        def offers(sport, price, side="Yes", book="test_book"):
            cfg = namespace["SPORTS"][sport]
            market = next(m for m in cfg.markets if m.key == "player_triple_double")
            payload = {"id": "test-event", "bookmakers": [{"key": book, "markets": [{
                "key": market.key, "last_update": "2026-01-01T12:00:00Z",
                "outcomes": [{"name": side, "description": "Test Player", "price": price}]
            }]}]}
            return namespace["extract_props_from_data"](
                payload, market.key, market.label, market.min_point, market.min_odds,
                cfg.name, cfg.emoji, "Home", "Away", "2026-01-01T20:00:00Z")

        for price in (4.50, 8.25):
            rows = offers("basketball_nba", price)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].odds, price)
            self.assertIs(rows[0].features["odds_observed"], True)
            self.assertEqual(rows[0].features["bookmaker"], "test_book")
            self.assertEqual(rows[0].features["source_event_id"], "test-event")
        self.assertEqual(offers("basketball_nba", 4.49), [])
        self.assertEqual(offers("basketball_nba", 8.25, side="No"), [])
        self.assertEqual(offers("basketball_nba", 8.25, book=""), [])
        self.assertEqual(offers("basketball_wnba", 4.50), [])
        self.assertEqual(len(offers("basketball_wnba", 6.00)), 1)

    def test_lower_source_floor_does_not_relax_selection(self):
        for price, rate in ((4.50, 4 / 15), (8.25, 3 / 15)):
            for rows in self.both(self.quote(price=price, rate=rate, point=None)):
                self.assertEqual(len(rows), 1)
                self.assertAlmostEqual(rows[0].probability, rate, places=4)
        for quote in (self.quote(price=4.50, rate=3 / 15),
                      self.quote(price=8.25, n=9),
                      self.quote(price=4.50, odds_observed=False)):
            self.assertEqual(self.both(quote), [[], []])

    def test_binary_yes_uses_its_own_thresholds(self):
        for market, odds, rate, point in (("Triple Double", 7.5, .20, None),
                                          ("Double Double", 2.4, .60, .5)):
            for rows in self.both(self.quote(market, price=odds, rate=rate, point=point)):
                self.assertEqual(len(rows), 1)
                self.assertAlmostEqual(rows[0].probability, rate)
                self.assertEqual(rows[0].odds, odds)

    def test_composes_with_existing_final_form_gate(self):
        form = {}
        exec(FORM, form)
        # Three successes in fifteen measured binary games produce the same
        # 0.20 rate and exact hit evidence as production enrichment.
        profile = form["profile"]([1., 0., 0., 0., 0.] * 3, .5, "over")
        evidence = dict(gamelog_l15_line=.5, gamelog_l15_direction="over",
                        gamelog_l15_hits=profile["l15"]["hits"], recent_form=profile)
        self.assertEqual(profile["l15"]["hits"] / profile["l15"]["n"], .20)
        for candidate in self.both(self.quote(point=None, **evidence)):
            self.assertEqual(form["filter_tickets"](candidate), (candidate, {}))
        for candidate in self.both(self.quote(point=None, **dict(evidence, gamelog_l15_line=1.5))):
            self.assertEqual(form["filter_tickets"](candidate), ([], {"mismatched_form_line": 1}))
        for invalid in (None, True, -1, 3.5, 16, float("nan")):
            for candidate in self.both(self.quote(point=None, **dict(evidence, gamelog_l15_hits=invalid))):
                self.assertEqual(form["filter_tickets"](candidate), ([], {"invalid_l15_hits": 1}))
        for candidate in self.both(self.quote(point=None, **dict(evidence, gamelog_l15_hits=4))):
            self.assertEqual(form["filter_tickets"](candidate), ([], {"mismatched_l15_profile": 1}))
        for candidate in self.both(self.quote(point=None, **evidence)):
            candidate[0].features.pop("gamelog_l15_hits", None)
            self.assertEqual(form["filter_tickets"](candidate), ([], {"invalid_l15_hits": 1}))

    def test_numeric_over_still_blocked(self):
        self.assertEqual(self.both(self.quote("Points", price=2.4, point=10.5)), [[], []])

    def test_no_unproved_side_or_observation(self):
        for quote in (self.quote(direction="under"), self.quote("Triple Double No"),
                      self.quote("Triple Double Under  0.5"), self.quote(selection="No"),
                      self.quote(odds_observed="false"), self.quote(odds_observed=None),
                      self.quote(bookmaker=None), self.quote(source=None)):
            self.assertEqual(self.both(quote), [[], []])

    def test_real_form_still_required(self):
        for quote in (self.quote(n=9), self.quote(gamelog_l15_n=14), self.quote(rate=.05),
                      self.quote(rate=float("nan")), self.quote(point=1.5)):
            self.assertEqual(self.both(quote), [[], []])


if __name__ == "__main__":
    main()
