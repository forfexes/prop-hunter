"""Offline regression for the production pre-send ladder filter."""
import ast
import logging
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace


class FrozenClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 12, 19, 0, 20, tzinfo=timezone.utc)


def load_filter(history):
    source = Path(__file__).with_name("prophunter_core_1391.py").read_text(encoding="utf-8")
    keep = {"_combo_sig", "_ladder_fixture_sig", "_posted_combo_sigs", "filter_picks"}
    nodes = [node for node in ast.parse(source).body
             if isinstance(node, ast.FunctionDef) and node.name in keep]
    env = {"datetime": FrozenClock, "timezone": timezone, "timedelta": timedelta,
           "load_history": lambda: history, "already_posted": lambda: (set(), set()),
           "log": logging.getLogger(__name__)}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "<production filter>", "exec"), env)
    return env["filter_picks"]


def ladder(name, game, start, points):
    return {"type": "ladder", "combo_id": "original", "leg_details": [
        {"sport": "NBA", "player": name, "game": game, "commence_time": start,
         "source_market": "points", "point": point, "direction": "under"}
        for point in points
    ]}


class LadderRolloverTest(unittest.TestCase):
    def test_exact_repeats_and_negative_controls(self):
        for original in (
            ladder("Kobe Sanders", "LA Clippers @ MIA Heat",
                   "2026-12-19 01:10:00+00:00", (9.5, 8.5)),
            ladder("Zach Edey", "Houston Rockets @ Memphis Grizzlies",
                   "2026-12-19 01:00:00+00:00", (12.5, 10.5, 9.5, 8.5)),
        ):
            with self.subTest(player=original["leg_details"][0]["player"]):
                card = {"message_id": 123, "combo_ids": ["original"]}
                archive = {"date": "2026-12-18", "kombis": [original], "cards": [card]}
                apply = load_filter([archive])

                def candidate(**changes):
                    return SimpleNamespace(**{**original, "leg_details": [
                        dict(leg, **changes) for leg in reversed(original["leg_details"])
                    ]})

                self.assertEqual(apply([candidate(odds=2.3)]), [])
                self.assertEqual(len(apply([candidate(game="Different matchup")])), 1)
                self.assertEqual(len(apply([candidate(commence_time="2026-12-20T01:10:00Z")])), 1)
                self.assertEqual(len(apply([candidate(point=7.5)])), 1)
                self.assertEqual(len(apply([candidate(sport="NHL")])), 1)
                self.assertEqual(len(apply([candidate(commence_time="bad timestamp")])), 1)
                archive["cards"] = []
                self.assertEqual(len(apply([candidate()])), 1)
                archive["cards"] = [dict(card, withdrawn=True)]
                self.assertEqual(len(apply([candidate()])), 1)


if __name__ == "__main__":
    unittest.main()
