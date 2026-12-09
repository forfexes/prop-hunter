"""Verify Over support counts through the real production builder."""
import ast
from contextlib import redirect_stdout
from io import StringIO
from types import SimpleNamespace
from unittest import TestCase
from prop_hunter_builder_engine import build_autonomous_extras
from prop_hunter_ladder_l15_test import DummyPick, prop


class TestLadderSupport(TestCase):
    def test_same_fixture_and_book_support_counts_and_ascending_output(self):
        def rung(name, point, odds, book="book", game="A @ B", **kwargs):
            hits = 12 if point == 2.5 else 10
            return prop(name, "shots on goal", point, odds, 12, hits, .8,
                        book=book, game=game, **kwargs)
        rows = [rung("valid", 2.5, 1.60), rung("valid", 3.5, 2.20),
                rung("split books", 2.5, 1.60), rung("split books", 3.5, 2.20, book="other"),
                rung("split games", 2.5, 1.60), rung("split games", 3.5, 2.20, game="C @ D"),
                rung("inverse", 2.5, 2.80), rung("inverse", 3.5, 2.20),
                rung("no evidence", 2.5, 2.10, with_history=False)]
        output = StringIO()
        with redirect_stdout(output):
            picks = build_autonomous_extras([], rows, DummyPick, SimpleNamespace)
        ladders = [item for item in picks if item.type == "ladder"]
        self.assertEqual([p.player for p in ladders], ["valid"])
        self.assertEqual([(r.point, r.odds) for r in ladders[0].picks], [(2.5, 1.60), (3.5, 2.20)])
        lines = [row for row in output.getvalue().splitlines() if row.startswith("Over ladder support: ")]
        self.assertEqual(len(lines), 1)
        self.assertEqual(ast.literal_eval(lines[0].split(": ", 1)[1]), {
            "groups": 7, "no_qualified_line": 1, "one_qualified_line": 4,
            "two_plus_qualified_lines": 2, "inverted_prices": 1, "constructed": 1, "selected": 1})
