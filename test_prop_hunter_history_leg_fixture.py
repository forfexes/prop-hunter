"""Offline tests of the actual history-leg collector, without services."""
import unittest
from unittest.mock import patch

import prop_hunter_shared_utils as U


DAY = "2026-12-16"
TIP_A = "2026-12-16T23:00:00+00:00"
TIP_B = "2026-12-17T02:00:00+00:00"


def leg(player, **data):
    return {"player": player, "market": "points", "point": 15.5,
            "direction": "over", **data}


def collect(combo, context=()):
    history = [{"date": DAY, "kombis": [combo]}]
    with patch.object(U, "select_pick_rows", return_value=list(context)), patch.object(
        U, "safe_json_load", return_value=history
    ):
        return [row for row in U.select_settlement_picks()
                if row.get("_source_table") == "history_leg"]


class HistoryLegBinding(unittest.TestCase):
    def test_cross_fixtures_stay_distinct_and_sparse_late_leg_is_not_collected(self):
        combo = dict(type="betbuilder", features={"combo_scope": "cross_game"}, sport="NBA",
                     game="AAA @ BBB", event_id="game-a", commence_time=TIP_A,
                     leg_details=[leg("One", game="AAA @ BBB", event_id="game-a", commence_time=TIP_A),
                                  leg("Two", game="CCC @ DDD", event_id="game-b", commence_time=TIP_B),
                                  leg("Late")])
        rows = collect(combo, [leg("Late", date=DAY, game="AAA @ BBB",
                                   event_id="game-a", commence_time=TIP_A)])
        self.assertEqual([(r["player"], r["event_id"], r["commence_time"]) for r in rows],
                         [("One", "game-a", TIP_A), ("Two", "game-b", TIP_B)])
        self.assertNotIn("event_id", combo["leg_details"][2])

    def test_even_without_scope_different_event_ids_are_different_games(self):
        rows = collect(dict(type="kombi3", game="MULTI-GAME", event_id="game-a", commence_time=TIP_A,
                            legs=[leg("One", event_id="game-a"), leg("Two", event_id="game-b"), leg("Late")]))
        self.assertEqual([(r["player"], r["event_id"]) for r in rows], [("One", "game-a"), ("Two", "game-b")])
        self.assertTrue(all(not row.get("commence_time") for row in rows))

    def test_confirmed_same_game_builder_inherits_parent_fixture(self):
        rows = collect(dict(type="betbuilder", features={"combo_scope": "same_game"}, sport="NBA",
                            game="AAA @ BBB", event_id="game-a", commence_time=TIP_A,
                            legs=[leg("One", event_id="game-a"), leg("Two")]))
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["event_id"] == "game-a" and row["commence_time"] == TIP_A for row in rows))

    def test_same_game_label_cannot_override_conflicting_fixture(self):
        rows = collect(dict(type="betbuilder", combo_scope="same_game", event_id="game-a",
                            commence_time=TIP_A, legs=[leg("One", event_id="game-b"), leg("Two")]))
        self.assertEqual([r["event_id"] for r in rows], ["game-b"])
        self.assertFalse(rows[0].get("commence_time"))

    def test_two_events_with_same_matchup_do_not_make_a_same_game_ticket(self):
        rows = collect(dict(type="betbuilder", combo_scope="same_game", game="AAA @ BBB",
                            commence_time=TIP_A,
                            legs=[leg("One", game="AAA @ BBB", event_id="game-a"),
                                  leg("Two", game="AAA @ BBB", event_id="game-b"), leg("Late")]))
        self.assertEqual([r["event_id"] for r in rows], ["game-a", "game-b"])
        self.assertTrue(all(not row.get("commence_time") for row in rows))

    def test_only_exact_fixture_can_supply_missing_kickoff(self):
        combo = dict(type="betbuilder", combo_scope="cross_game", game="AAA @ BBB", event_id="game-a",
                     commence_time=TIP_A, legs=[leg("One", game="CCC @ DDD", event_id="game-b")])
        wrong = leg("One", date=DAY, game="AAA @ BBB", event_id="game-a", commence_time=TIP_A)
        exact = leg("Else", date=DAY, game="CCC @ DDD", event_id="game-b", commence_time=TIP_B)
        self.assertFalse(collect(combo, [wrong])[0].get("commence_time"))
        row = collect(combo, [wrong, exact])[0]
        self.assertEqual(row["commence_time"], TIP_B)
        self.assertEqual(row["event_id"], "game-b")

    def test_exact_raw_fixture_and_existing_dnp_are_preserved(self):
        data = dict(type="cross", game="AAA @ BBB", event_id="game-a",
                    legs=[leg("One", raw={"source_event_id": "game-b", "game": "CCC @ DDD",
                                         "commence_time": TIP_B}, result="void", void_reason="dnp")])
        row = collect(data)[0]
        self.assertEqual((row["event_id"], row["game"], row["commence_time"]), ("game-b", "CCC @ DDD", TIP_B))
        self.assertEqual((row["result"], row["void_reason"], row["_source_tables"]), ("void", "dnp", []))

    def test_legacy_ladder_keeps_same_player_fixture_and_separate_rungs(self):
        rows = collect(dict(type="ladder", player="One", sport="NBA", game="AAA @ BBB",
                            event_id="game-a", commence_time=TIP_A,
                            ladder_legs=[{"market": "points", "point": n, "direction": "under"}
                                         for n in (11.5, 10.5, 9.5)]))
        self.assertEqual([r["point"] for r in rows], [11.5, 10.5, 9.5])
        self.assertTrue(all(r["player"] == "One" and r["event_id"] == "game-a" for r in rows))
        self.assertEqual(len({U.pick_id(r) for r in rows}), 3)


if __name__ == "__main__":
    unittest.main()
