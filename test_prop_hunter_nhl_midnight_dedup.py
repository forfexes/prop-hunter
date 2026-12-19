import ast
import datetime
import logging
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parent


def load_functions(ns, filename, names):
    source = (ROOT / filename).read_text(encoding="utf-8")
    tree = ast.parse(source)
    body = [
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in names
    ]
    assert {node.name for node in body} == set(names)
    exec(compile(ast.Module(body=body, type_ignores=[]), filename, "exec"), ns)


def history_pick(player="Matthew Schaefer", sport="NHL"):
    return {
        "player": player, "market": "Points Under 1", "point": 1, "direction": "under",
        "sport": sport, "event_id": "1028410779", "source": "kambi",
        "raw": {"commence_time": "2026-12-17T02:00:00+00:00"},
    }


def new_pick(player="Matthew Schaefer", **adjustments):
    values = {
        "type": "single", "player": player, "market": "points under 1",
        "point": 1.0, "direction": "under", "source_sport": "NHL",
        "features": {"source": "kambi", "source_event_id": "1028410779"},
        "commence_time": "2026-12-17T03:00:00+01:00",
    }
    values.update(adjustments)
    return SimpleNamespace(**values)


class MidnightNhlDedupTest(unittest.TestCase):
    def setUp(self):
        self.history = [{
            "date": "2026-12-16",
            "picks": [history_pick(), history_pick("Gabriel Landeskog")],
        }]
        self.ns = dict(
            log=logging.getLogger(__name__),
            load_history=lambda: self.history,
            datetime=SimpleNamespace(
                now=lambda tz: datetime.datetime(2026, 12, 17, 1, 55, tzinfo=tz)
            ),
            timezone=datetime.timezone,
            timedelta=datetime.timedelta,
        )
        # Legacy date-skips these sends; the production 1392 entrypoint
        # overrides the global filter used by the 1391 run function.
        self.ns["datetime"].fromisoformat = datetime.datetime.fromisoformat
        load_functions(self.ns, "prophunter_core_1391.py",
                       {"dedup_key", "already_posted", "_combo_sig", "_ladder_fixture_sig", "_posted_combo_sigs", "filter_picks"})
        self.ns["_filter_picks_1391"] = self.ns["filter_picks"]
        load_functions(self.ns, "prophunter_core_1392.py",
                       {"_nhl_single_fixture_pick", "filter_picks"})
        self.filter = self.ns["filter_picks"]

    def test_two_actual_duplicate_signatures_cross_midnight(self):
        picks = [new_pick(), new_pick("Gabriel Landeskog")]
        self.assertEqual(self.ns["_filter_picks_1391"](picks), picks)
        self.assertEqual(self.filter(picks), [])

    def test_same_player_and_line_different_game_allowed(self):
        later = new_pick(features={"source": "kambi", "source_event_id": "1028410780"},
                         commence_time="2026-12-18T02:00:00Z")
        self.assertEqual(self.filter([later]), [later])

    def test_other_provider_and_missing_identity_are_not_guessed(self):
        picks = [
            new_pick(features={"source": "different", "source_event_id": "1028410779"}),
            new_pick(features={"source": "kambi"}),
            new_pick(commence_time="2026-12-17T02:00:00"),
            new_pick(commence_time="2026-12-17T02:05:00Z"),
        ]
        self.assertEqual(self.filter(picks), picks)

    def test_other_league_unchanged(self):
        pick = new_pick(source_sport="NBA")
        self.assertEqual(self.filter([pick, pick]), [pick, pick])

    def test_same_batch_duplicate_does_not_send_twice(self):
        first, second = new_pick("Player C"), new_pick("Player C", odds=1.9)
        self.assertEqual(self.filter([first, second]), [first])

    def test_same_fixture_different_line_is_not_a_duplicate(self):
        different = new_pick(market="Points Under 1.5", point=1.5)
        self.assertEqual(self.filter([different]), [different])

    def test_missing_line_direction_or_invalid_numbers_are_not_guessed(self):
        picks = [new_pick(point=None), new_pick(point=True), new_pick(point=float("nan")),
                 new_pick(point=float("inf")), new_pick(direction=None), new_pick(direction="other"),
                 new_pick(player=" "), new_pick(market=" ")]
        for pick in picks:
            with self.subTest(pick=pick):
                self.assertIsNone(self.ns["_nhl_single_fixture_pick"](pick))

    def test_production_entrypoint_uses_actual_presend_filter(self):
        import prophunter as runtime
        self.assertIs(runtime.run.__globals__["filter_picks"], runtime.filter_picks)
        candidates = [runtime.Pick(odds=1.8, stake=1, **vars(new_pick(player)))
                      for player in ("Matthew Schaefer", "Gabriel Landeskog")
                     ]
        with patch.object(runtime, "load_history", return_value=self.history), patch.object(
            runtime, "datetime", self.ns["datetime"]
        ):
            self.assertEqual(runtime._filter_picks_1391(candidates), candidates)
            self.assertEqual(runtime.filter_picks(candidates), [])

    def test_existing_same_day_single_guard_is_unchanged(self):
        self.history = [{"date": "2026-12-17", "picks": [history_pick(sport="NBA")]}]
        self.assertEqual(self.filter([new_pick(source_sport="NBA")]), [])


if __name__ == "__main__":
    unittest.main()
