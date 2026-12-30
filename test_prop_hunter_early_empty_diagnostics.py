"""Offline regression contract against actual core.run AST (no startup/IO)."""
import ast
import copy
import os
from pathlib import Path
import sys
import socket
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from prop_hunter_early_empty_diagnostics import diagnose


def row(**override):
    features = {"odds_observed": True, "bookmaker": "dummy",
                "gamelog_model_rate": .65, "gamelog_l15_n": 15,
                "gamelog_l15_hits": 8, "gamelog_l15_line": 5.5,
                "gamelog_l15_direction": "over"}
    defaults = dict(player="PRIVATE_PLAYER_123", game="PRIVATE_FIXTURE_987",
                    direction="over", point=5.5, odds=1.9, features=features)
    defaults.update(override)
    return SimpleNamespace(**defaults)


class StructuralTests(unittest.TestCase):
    def test_pure_counts_and_input_unchanged(self):
        a = row()
        b = row(features={"odds_observed": None, "price_type": "bookmaker",
                         "bookmaker": "dummy", "fair_prob": .7})
        c = row(features={"odds_observed": "true", "bookmaker": "dummy"})
        props = [a,b,c,row(direction=None),row(features=None)]
        original = copy.deepcopy(props)
        with patch("builtins.open", side_effect=AssertionError("IO")), \
             patch.object(socket.socket, "connect", side_effect=AssertionError("network")), \
             patch("socket.create_connection", side_effect=AssertionError("network")):
            result = diagnose(props)
        self.assertEqual(props, original)
        self.assertEqual(result["input_rows"], 5)
        self.assertEqual(result["explicit_observed_price"], 2)
        self.assertEqual(result["fallback_price_label"], 1)
        self.assertEqual(result["missing_or_invalid_price_evidence"], 1)
        self.assertEqual(result["candidate_model_field_present"], 2)
        self.assertEqual(result["fair_probability_field_only"], 1)
        self.assertEqual(result["no_probability_field"], 1)
        self.assertEqual(result["form_policy_pass"], 1)
        self.assertEqual(result["form_rejections"], {"incomplete_l15":2})
        self.assertEqual(result["explicit_direction_missing"], 1)
        self.assertEqual(result["malformed_rows"], 1)
        self.assertNotIn("PRIVATE_", repr(result))

    def test_invalid_nonfinite_and_unknown_reason(self):
        a = row(odds=float("nan"))
        b = row(point=float("inf"))
        c = row()
        c.features["recent_form"] = {"l15": {"n": 15, "hits": "bad secret"}}
        result = diagnose([a,b,c])
        self.assertEqual(result["form_rejections"],
                         {"invalid_price":1,"unknown_or_malformed_form":2})
        self.assertNotIn("secret", repr(result))

    def test_unknown_policy_output_is_never_echoed(self):
        for reason in ("raw_private_value", ["private"], None):
            with patch("prop_hunter_early_empty_diagnostics.publication_rejection", return_value=reason):
                result = diagnose([row()])
            self.assertNotIn("private", repr(result))
            if reason is not None:
                self.assertEqual(result["form_rejections"], {"unknown_or_malformed_form":1})
            else:
                self.assertEqual(result["form_policy_pass"], 1)

    def test_bounds_and_unsupported_container(self):
        self.assertEqual(diagnose([None]*501), {"status":"row_cap_exceeded","input_rows":501})
        self.assertEqual(diagnose([None]*500)["rows_examined"], 500)
        def forbidden():
            raise AssertionError("iterated")
            yield None
        self.assertEqual(diagnose(forbidden()), {"status":"unsupported_container"})


def compiled_run(core_source):
    tree = ast.parse(core_source)
    run = next(x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == "run")
    namespace = {}
    exec(compile(ast.Module(body=[run], type_ignores=[]), "<actual core.run>", "exec"), namespace)
    return namespace["run"], namespace


class RunTests(unittest.TestCase):
    def check_path(self, model_count, *, enabled, dry=False, fail="1", gather=None, surviving=False, diagnostic_error=False):
        source = CORE_SOURCE
        run, ns = compiled_run(source)
        rows = [row()] if gather is None else gather
        log = Mock()
        def analyse(_props, diagnostics):
            diagnostics["model_candidates"] = model_count
            return [SimpleNamespace(type="betbuilder")] if surviving else []
        ns.update(os=os, log=log, PH_RUNTIME_VERSION="test",
                  _MLB_PREGAME_OBSERVATIONS=[], gather=Mock(return_value=rows),
                  _attach_pregame_outdoor_context=Mock(), analyse=analyse,
                  rescue_picks_from_props=Mock(return_value=[]), filter_picks=lambda x:x,
                  quality_filter_picks=lambda x:x,
                  merge_unique_picks=lambda main,*args,**kwargs: main,
                  RESCUE_MAX_PICKS=5, RESCUE_FILL_TARGET=2)
        diag = Mock(side_effect=RuntimeError("private") if diagnostic_error else None,
                    return_value={"status":"structural_only"})
        with patch.dict(os.environ, {"PH_INDEPENDENT_BUILDER_DIAG":"1" if enabled else "0",
                                     "PH_FAIL_ON_EMPTY_CARD":fail}), \
             patch("prop_hunter_early_empty_diagnostics.diagnose",diag), \
             patch("prop_hunter_form_quality.filter_singles",side_effect=StopIteration("normal pipeline reached")):
            if surviving:
                with self.assertRaises(StopIteration):
                    run(dry_run=dry)
            elif not rows or not model_count:
                if not dry and fail=="1":
                    with self.assertRaises(RuntimeError):
                        run(dry_run=dry)
                else:
                    self.assertIsNone(run(dry_run=dry))
            else:
                self.assertIsNone(run(dry_run=dry))
        self.assertEqual(diag.call_count,int(enabled and bool(rows) and not surviving))
        self.assertNotIn("private", repr(log.mock_calls))

    def test_positive_model_zero_picks(self):
        for enabled in (False,True):
            self.check_path(2,enabled=enabled)

    def test_zero_model_zero_picks(self):
        for enabled in (False,True):
            self.check_path(0,enabled=enabled)
            self.check_path(0,enabled=enabled,dry=True)
            self.check_path(0,enabled=enabled,fail="0")

    def test_surviving_non_single_and_empty_gather(self):
        self.check_path(2,enabled=True,surviving=True)
        self.check_path(0,enabled=True,gather=[])

    def test_diagnostic_failure_does_not_change_run(self):
        self.check_path(1,enabled=True,diagnostic_error=True)
        self.check_path(0,enabled=True,diagnostic_error=True)


CORE_SOURCE = Path(__file__).with_name("prophunter_core_1391.py").read_text(encoding="utf-8")
if __name__ == "__main__":
    unittest.main()
