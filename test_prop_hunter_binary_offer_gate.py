"""Offline regression through production selection functions, with only remote/runtime stubs."""
import ast
import logging
import os
import re
import sys
from collections import defaultdict
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Optional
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
