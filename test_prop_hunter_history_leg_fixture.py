"""Offline tests of the actual history-leg collector, without services."""
import unittest
from unittest.mock import Mock, patch
import sys
from types import SimpleNamespace

import prop_hunter_shared_utils as U
import prop_hunter_results_nba as NBA
import prop_hunter_settler as S
import os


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

    def test_old_single_player_ladder_without_fixture_retains_rung(self):
        rows = collect(dict(type="ladder", player="Only Ladder", sport="NBA",
                            leg_details=[{"market": "3+ Threes", "point": 2.5, "odds": 4}],
                            ladder_legs=[{"market": "3+ Threes", "point": 2.5, "stake": .15}]))
        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0]["player"], rows[0]["stake"], rows[0]["_source_tables"]),
                         ("Only Ladder", .15, []))
        self.assertFalse(rows[0].get("_require_exact_settlement_fixture"))
        self.assertEqual(collect(dict(type="ladder", player="One", sport="NBA",
                                      ladder_legs=[leg("Two")])), [])



class ProductionPathSmoke(unittest.TestCase):
    def test_nba_collector_then_settler_uses_the_two_right_games(self):
        combo = dict(type="betbuilder", combo_scope="cross_game", sport="NBA",
                     game="AAA @ BBB", event_id="book-a", commence_time=TIP_A,
                     legs=[leg("One", game="AAA @ BBB", event_id="book-a", commence_time=TIP_A),
                           leg("Two", game="CCC @ DDD", event_id="book-b", commence_time=TIP_B),
                           leg("Unknown")])
        history = [{"date": DAY, "kombis": [combo]}]
        def event(eid, *teams):
            return {"id": eid, "date":TIP_A if eid=="401910001" else TIP_B,
                    "status": {"type": {"completed": True}},
                    "competitions": [{"competitors": [{"homeAway":side,"team": {"abbreviation": n}} for side,n in zip(("away","home"),teams)]}]}
        events = [event("401910001", "AAA", "BBB"), event("401910002", "CCC", "DDD")]
        wanted = {"401910001": ("One", TIP_A, "20"), "401910002": ("Two", TIP_B, "11")}
        def payload(eid):
            name, start, points = wanted[eid]
            team_codes = ("AAA", "BBB") if eid == "401910001" else ("CCC", "DDD")
            return ({"header": {"id":eid,"competitions": [{"date": start,"status":{"type":{"completed":True}}, "competitors":
                        [{"homeAway":side,"team": {"abbreviation": team}} for side,team in zip(("away","home"),team_codes)]}]},
                     "boxscore": {"players": [{"team": {"abbreviation": team_codes[0]},
                                    "statistics": [{"labels": ["MIN", "PTS", "REB", "AST"],
                                       "athletes": [{"athlete": {"displayName": name,"id":"101" if name=="One" else "102"},
                                                     "stats": ["20", points, "3", "1"]}]}]}]}},
                    "espn_summary")

        with patch.object(U, "select_pick_rows", return_value=[]), patch.object(
            U, "safe_json_load", return_value=history
        ), patch.dict(os.environ, {"PH_NBA_API_RESULTS_ENABLED": "0", "PH_SETTLE_NAME_DATE_FALLBACK": "1"}):
            with patch.object(NBA, "espn_scoreboard", side_effect=lambda day:events if day=="20261216" else []), patch.object(
                NBA, "_espn_game_payload", side_effect=payload
            ), patch.object(NBA, "safe_json_write") as nba_out, patch.object(NBA, "upsert_rows"):
                NBA.main()
            logs = nba_out.call_args.args[1]
            self.assertEqual({r["game_id"] for r in logs}, set(wanted))
            with patch.object(S, "_load_relevant_gamelogs", return_value=logs), patch.object(
                S, "safe_json_write"
            ), patch.object(S, "persist_settlements") as persisted:
                S.main()
            settled = persisted.call_args.args[0]
        self.assertEqual({(r["player_name"], r["game_id"], r["result"]) for r in settled},
                         {("One", "401910001", "win"), ("Two", "401910002", "loss")})

    def test_known_wrong_start_cannot_reenter_through_either_fallback(self):
        p = collect(dict(type="betbuilder", combo_scope="cross_game", sport="NBA",
                         legs=[leg("One", game="AAA @ BBB", event_id="book-a", commence_time=TIP_A)]))[0]
        log = dict(player_name="One", normalized_name="one", league="NBA", game_id="official-b",
                   game_date=DAY, points=20, raw={"start_time_utc": TIP_B})
        by_date_only = Mock(return_value={"points": 20})
        fake_espn = SimpleNamespace(espn_player_statline=by_date_only)
        with patch.dict(os.environ, {"PH_SETTLE_NAME_DATE_FALLBACK": "1", "PH_ESPN_FALLBACK": "1"}), patch.object(
            S, "load_picks", return_value=[p]
        ), patch.object(S, "_load_relevant_gamelogs", return_value=[log]), patch.object(
            S, "safe_json_write"
        ), patch.object(S, "persist_settlements") as persisted, patch.dict(
            sys.modules, {"prop_hunter_espn_boxscore": fake_espn}
        ):
            self.assertIsNone(S.find_gamelog(p, [log]))
            self.assertIsNone(S._espn_fallback_gamelog(p, "points"))
            S.main()
        by_date_only.assert_not_called()
        persisted.assert_called_once_with([])

    def test_exact_game_id_can_bind_without_clock_but_not_with_conflicting_clock(self):
        p = collect(dict(type="betbuilder", combo_scope="cross_game", sport="NBA",
                         legs=[leg("One", event_id="official-a", commence_time=TIP_A)]))[0]
        log = dict(player_name="One", normalized_name="one", league="NBA",
                   game_id="official-a", game_date=DAY, points=20, source="espn_summary")
        self.assertIsNone(S.find_gamelog(p, [log]))  # outer event ID alone is unbound
        p["source"] = "espn_summary"
        self.assertEqual(S.find_gamelog(p, [log]), log)
        log["raw"] = {"start_time_utc": TIP_B}
        self.assertIsNone(S.find_gamelog(p, [log]))

    def test_same_start_in_other_matchup_is_not_proof(self):
        p = collect(dict(type="cross", sport="NBA", legs=[leg("One", game="AAA @ BBB",
                         event_id="book-a", commence_time=TIP_A)]))[0]
        log = dict(player_name="One", league="NBA", game_id="official-b", game_date=DAY,
                   points=20, raw={"start_time_utc": TIP_A, "fixture_teams": [["AAA"], ["DDD"]]})
        self.assertIsNone(S.find_gamelog(p, [log]))
        log["raw"]["fixture_teams"] = [["AAA"], ["BBB"]]
        self.assertEqual(S.find_gamelog(p, [log]), log)
        log["raw"].pop("fixture_teams")
        self.assertIsNone(S.find_gamelog(p, [log]))

    def test_exact_id_cannot_bind_wrong_date(self):
        p = collect(dict(type="cross", sport="NBA", legs=[leg("One", event_id="official-a",
                         commence_time=TIP_A)]))[0]
        log = dict(player_name="One", league="NBA", game_id="official-a", game_date="2026-12-14", points=20)
        self.assertIsNone(S.find_gamelog(p, [log]))

    def test_contradictory_raw_fixture_never_submitted(self):
        rows = collect(dict(type="cross", sport="NBA", legs=[leg("One", event_id="book-a",
                         game="AAA @ BBB", raw={"event_id": "book-b", "game": "CCC @ DDD"})]))
        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
