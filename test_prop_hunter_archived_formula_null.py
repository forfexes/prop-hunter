"""Regression tests for NULL P/L on explicit historical formula metadata."""
from copy import deepcopy
from unittest import TestCase, mock

import prophunter_results as reporter


def historical_formula():
    # Reduced public issue-history shape: 91d453b33e82452b80b3650efbeeb1252041fa23.
    # Do not invent an observed accumulator receipt or live settlement here.
    return {
        "type": "kombi2", "result": "pending", "stake": 0.0, "odds": 3.7632,
        "combo_scope": "cross_game",
        "builder_odds_estimated_from_legs": True,
        "features": {"odds_observed": True, "price_type": "calculated_from_leg_odds",
                     "combined_odds_observed": False,
                     "builder_odds_estimated_from_legs": True,
                     "calculated_combined_odds": 3.7632,
                     "combo_scope": "cross_game"},
        "leg_details": [
            {"player": "First player", "game": "Team A @ Team B",
             "market": "Points Over 8.5", "point": 8.5, "direction": "over",
             "odds": 1.92},
            {"player": "Second player", "game": "Team C @ Team D",
             "market": "Points Over 17.5", "point": 17.5, "direction": "over",
             "odds": 1.96},
        ],
    }


class ArchivedFormulaNullTest(TestCase):
    def test_strict_provenance_guards(self):
        self.assertTrue(reporter._archived_formula_profit_is_null(historical_formula()))
        for layer, key, value in (
            ("top", "combined_quote_id", "receipt"),
            ("features", "combined_quote_id", "receipt"),
            ("top", "combined_quote_id", ""),
            ("features", "combined_quote_id", ""),
            ("top", "combined_odds_observed", True),
            ("top", "combined_odds_observed", 0),
            ("features", "combined_odds_observed", True),
            ("features", "combined_odds_observed", 0),
            ("top", "price_type", "bookmaker"),
            ("features", "price_type", "bookmaker"),
            ("top", "stake", 1),
            ("top", "stake", True),
            ("top", "stake", False),
            ("top", "stake", "0"),
            ("top", "stake", None),
            ("top", "profit", 0),
            ("top", "profit", 2),
            ("top", "profit_units", 0),
            ("top", "profit_units", 1),
            ("top", "type", "single"),
            ("top", "type", "ladder"),
            ("top", "type", ""),
            ("top", "type", {}),
            ("top", "features", None),
            ("top", "builder_odds_estimated_from_legs", False),
            ("features", "builder_odds_estimated_from_legs", False),
            ("features", "builder_odds_estimated_from_legs", 1),
        ):
            with self.subTest(layer=layer, key=key, value=value):
                row = historical_formula()
                (row if layer == "top" else row["features"])[key] = value
                self.assertFalse(reporter._archived_formula_profit_is_null(row))

    def settle(self, row, states):
        initial = deepcopy(row)
        actual = {"First player": 6, "Second player": 24}

        def observation(leg, *args, **kwargs):
            return ({"actual_value": actual[leg["player"]], "result_id": "fixture-test-result",
                     "game_id": "fixture-test-game"}, states[leg["player"]])

        # Test only the financial/reporting boundary; fixture/receipt evidence
        # itself is deliberately mocked and cannot authorize any real edit.
        with mock.patch.multiple(
            reporter,
            _leg_rows=lambda combo: deepcopy(combo["leg_details"]),
            _combo_leg_context=lambda c, leg, *a: deepcopy(leg),
            _settlement_ready_time=lambda leg: True,
            _combo_leg_result=observation,
            _record_combo_leg=lambda leg, result, status: leg.update(
                result=status, actual_value=result["actual_value"]),
            _result_context=lambda leg: [leg["game"]],
            _explicit_combo_side=lambda leg: leg["direction"],
            _line_of_pick=lambda leg: leg["point"],
            _decisive_matches=lambda *args: False,
        ):
            self.assertTrue(reporter._settle_combo(row, {}, {}))
        for key in ("stake", "odds", "features", "combo_scope"):
            self.assertEqual(initial[key], row[key])
        if "profit_units" in initial:
            self.assertEqual(initial["profit_units"], row["profit_units"])
        else:
            self.assertNotIn("profit_units", row)

    def test_profit_only_and_result_invariance(self):
        cases = [
            ("loss", "win", "loss", -1.0),
            ("win", "win", "win", 2.76),
            ("push", "push", "push", 0.0),
            ("win", "push", "win", 0.92),
        ]
        for first, second, expected, real_profit in cases:
            for kind in ("formula", "real-bookmaker", "zero-nonformula"):
                with self.subTest(first=first, second=second, kind=kind):
                    row = historical_formula()
                    if kind != "formula":
                        row.pop("builder_odds_estimated_from_legs")
                        row["features"] = ({"combined_odds_observed": True,
                                            "combined_quote_id": "test-receipt"}
                                           if kind == "real-bookmaker" else {})
                        row["stake"] = 1.0 if kind == "real-bookmaker" else 0.0
                    self.settle(row, {"First player": first, "Second player": second})
                    self.assertEqual(expected, row["result"])
                    if kind == "formula":
                        self.assertIsNone(row["profit"])
                    else:
                        self.assertEqual(real_profit if kind == "real-bookmaker" else 0.0,
                                         row["profit"])

    def test_preexisting_calculated_display_quote_path_unchanged(self):
        row = historical_formula()
        row["calculated_display_quote"] = 3.7632
        row["stake"] = 1
        row["features"] = {}
        self.settle(row, {"First player": "loss", "Second player": "win"})
        self.assertEqual("loss", row["result"])
        self.assertIsNone(row["profit"])

    def test_existing_closed_financial_fields_are_not_retroactively_nulled(self):
        row = historical_formula()
        row.update(result="loss", profit=-0.0, profit_units=0.0)
        self.settle(row, {"First player": "loss", "Second player": "win"})
        self.assertEqual("loss", row["result"])
        self.assertEqual(0.0, row["profit"])
        self.assertEqual(0.0, row["profit_units"])

    def test_same_game_void_still_requires_real_repricing(self):
        row = historical_formula()
        row["combo_scope"] = "same_game"
        row["features"]["combo_scope"] = "same_game"
        row["leg_details"][1]["game"] = row["leg_details"][0]["game"]
        initial = deepcopy(row)
        with mock.patch.multiple(
            reporter,
            _leg_rows=lambda combo: deepcopy(combo["leg_details"]),
            _combo_leg_context=lambda c, leg, *a: deepcopy(leg),
            _settlement_ready_time=lambda leg: True,
            _combo_leg_result=lambda leg, *a, **kw: ({"actual_value": 20, "result_id": "test", "game_id": "test"},
                "win" if leg["player"] == "First player" else "void"),
            _record_combo_leg=lambda leg, result, status: leg.update(result=status, actual_value=result["actual_value"]),
        ):
            self.assertFalse(reporter._settle_combo(row, {}, {}))
        self.assertEqual(initial, row)
