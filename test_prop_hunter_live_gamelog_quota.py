"""Offline regressions through the actual live L15 enrichment entrypoint."""
import ast
import datetime as dt
import logging
import os
from pathlib import Path
import re
from types import SimpleNamespace
import unittest


def extract(core=None):
    core = core or Path("prophunter_core_1391.py").read_text(encoding="utf-8")
    wanted = {"enrich_gamelogs_fairprob", "_basket_binary_special", "_binary_history_identity"}
    nodes = [node for node in ast.parse(core).body
             if isinstance(node, ast.FunctionDef) and node.name in wanted]
    assert {node.name for node in nodes} == wanted
    return compile(ast.Module(body=nodes, type_ignores=[]), "live-gamelog", "exec")


class FakeQuery:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    @property
    def not_(self): return self
    def table(self, *_): return self
    def select(self, *_): return self
    def in_(self, *_): return self
    def eq(self, *_): return self
    def is_(self, *_): return self
    def order(self, *_, **kw): return self
    def limit(self, *_): return self
    def execute(self):
        self.calls += 1
        if not self.responses:
            raise AssertionError("Unexpected extra gamelog request")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return SimpleNamespace(data=response)


class SDK402(Exception):
    def __init__(self):
        self.code = "402"
        super().__init__("payment required")


class HTTP402(Exception):
    def __init__(self):
        self.response = SimpleNamespace(status_code=402)
        super().__init__("request denied")


def prop(name="Fixture", binary=False):
    return SimpleNamespace(player=name, sport="NBA",
                           market="double double" if binary else "points",
                           point=None if binary else 10.5, direction="over",
                           odds=2., commence_time="2026-12-24T21:00Z",
                           features={}, enrichment="")


class LiveQuotaTests(unittest.TestCase):
    def setup_call(self, responses, props):
        db = FakeQuery(responses)
        ns = dict(_sb_read=lambda: db, _GAMELOG_CACHE={},
                  norm_name=lambda name: name.lower(),
                  log=logging.getLogger("test-gamelog"), os=os, re=re,
                  datetime=dt.datetime, timezone=dt.timezone)
        exec(extract(), ns)
        return db, lambda: ns["enrich_gamelogs_fairprob"](props)

    def test_sdk_402_stops_batch_before_other_players(self):
        db, run = self.setup_call([SDK402()], [prop(str(i)) for i in range(70)])
        with self.assertRaisesRegex(RuntimeError, "quota exhausted"):
            run()
        self.assertEqual(db.calls, 1)

    def test_provider_marker_even_without_sdk_status(self):
        db, run = self.setup_call([RuntimeError("exceed_egress_quota")], [prop()])
        with self.assertRaisesRegex(RuntimeError, "quota exhausted"):
            run()
        self.assertEqual(db.calls, 1)

    def test_402_on_per_player_fallback_stops_rest(self):
        db, run = self.setup_call([RuntimeError("transient"), HTTP402()],
                                  [prop(), prop("Other")])
        with self.assertRaisesRegex(RuntimeError, "quota exhausted"):
            run()
        self.assertEqual(db.calls, 2)

    def test_402_on_binary_recheck_stops_rest(self):
        rows = [dict(normalized_name="fixture", league="NBA",
                     game_date="2026-12-23", game_id="123")]
        db, run = self.setup_call([rows, SDK402()], [prop(binary=True), prop("Other")])
        with self.assertRaisesRegex(RuntimeError, "quota exhausted"):
            run()
        self.assertEqual(db.calls, 2)

    def test_transient_error_still_uses_bounded_existing_fallback(self):
        p = prop()
        db, run = self.setup_call([RuntimeError("temporary"), []], [p])
        self.assertEqual(run(), [p])
        self.assertEqual(db.calls, 2)
        self.assertEqual(p.features["gamelog_l15_n"], 0)
        self.assertIs(p.features["gamelog_prob_rejected"], True)

    def test_empty_prefetch_and_no_player_history_remain_fail_closed(self):
        p = prop()
        db, run = self.setup_call([[], []], [p])
        self.assertEqual(run(), [p])
        self.assertEqual(db.calls, 2)
        self.assertIs(p.features["gamelog_prob_rejected"], True)


if __name__ == "__main__":
    unittest.main()
