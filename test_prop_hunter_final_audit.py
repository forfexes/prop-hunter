"""Disconnected coverage of the pre-Telegram evidence gate."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as N
import ast
from pathlib import Path
from unittest.mock import patch
import unittest
from prop_hunter_final_audit import audit_publishable_tips


def leg(player, game, event, *, point=20.5):
    now = datetime.now(timezone.utc)
    return dict(player=player, game=game, event_id=event, sport="NBA",
                market="Points Over " + str(point), direction="over", point=point,
                odds=1.9, bookmaker="qa_book", commence_time=(now+timedelta(hours=1)).isoformat(),
                features=dict(odds_observed=True, price_type="bookmaker", source="qa_feed",
                              bookmaker="qa_book", quote_observed_at=now.isoformat(),
                              gamelog_l15_n=15, gamelog_l15_hits=9, gamelog_l15_line=point,
                              gamelog_l15_direction="over"))


def single():
    row = leg("QA Athlete", "Boston Celtics @ New York Knicks", "fixture")
    return N(type="single", **row)


class GateTests(unittest.TestCase):
    def test_nfl_td_and_nba_single_use_established_provenance(self):
        nba, td = single(), single()
        td.sport, td.game, td.market, td.direction, td.point = (
            "NFL", "Philadelphia Eagles @ Dallas Cowboys", "Anytime TD", "yes", 0.5)
        td.features["gamelog_l15_line"] = 0.5
        kept, reasons, _ = audit_publishable_tips([nba, td])
        self.assertEqual(kept, [nba, td])
        self.assertFalse(reasons)
        td.features["odds_observed"] = False
        self.assertEqual(audit_publishable_tips([td])[1], {"single_missing_observed_bookmaker": 1})

    def test_normal_single_bounds(self):
        for sport in ("NBA", "WNBA", "NHL", "NFL", "MLB"):
            for quote in (1.24, 1.699, 3.001, 7.5):
                pick = single()
                pick.sport, pick.odds = sport, quote
                self.assertEqual(audit_publishable_tips([pick])[1],
                                 {"single_odds_outside_1_70_to_3_00": 1})
            for quote in (1.70, 3.00):
                pick = single()
                pick.sport, pick.odds = sport, quote
                self.assertEqual(audit_publishable_tips([pick])[0], [pick])

    def test_nba_triple_double_uses_its_separate_evidence_rule(self):
        pick = single()
        pick.market, pick.direction, pick.point, pick.odds = "Triple Double", "yes", .5, 7.5
        pick.features.update(gamelog_l15_line=.5, gamelog_l15_hits=3,
                             gamelog_dd_rate=.2, nba_binary_l15_market="triple double",
                             nba_binary_l15_game_ids=[str(i) for i in range(15)])
        pick.probability, pick.edge_pct = .2, round(100 * (.2 - 1 / 7.5), 2)
        self.assertEqual(audit_publishable_tips([pick])[1], {})
        pick.features["nba_binary_l15_game_ids"][0] = "1"
        self.assertEqual(audit_publishable_tips([pick])[1], {"nba_binary_distinct_l15_missing": 1})

    def test_redacted_conflict_and_form_errors(self):
        wrong, partial = single(), single()
        wrong.team = "Philadelphia 76ers"
        partial.features["gamelog_l15_n"] = 14
        kept, reasons, rows = audit_publishable_tips([wrong, partial, N(type="private")])
        self.assertFalse(kept)
        self.assertEqual(reasons, {"player_team_fixture_mismatch": 1, "incomplete_l15": 1,
                                   "unsupported_ticket_type": 1})
        self.assertNotIn("Philadelphia", repr(rows))
        self.assertNotIn("private", repr(rows))

    def test_missing_single_identity_field_diagnostics(self):
        first, second, third = single(), single(), single()
        first.game = None
        second.market, second.direction = " ", 0
        third.player = ""
        with patch("prop_hunter_final_audit.calculated_combo_quote",
                   side_effect=AssertionError("invalid identity reached price gate")):
            kept, reasons, rows = audit_publishable_tips([first, second, third])
        self.assertEqual(kept, [])
        self.assertEqual(reasons, {"missing_single_identity": 3})
        self.assertEqual([r["missing_fields"] for r in rows],
                         [["game"], ["market", "direction"], ["player"]])
        self.assertNotIn("QA Athlete", repr(rows))
        self.assertNotIn("Boston Celtics", repr(rows))

    def test_identity_diagnostics_preserve_complete_and_other_reasons(self):
        complete = single()
        kept, reasons, rows = audit_publishable_tips([complete, N(type="unsupported")])
        self.assertIs(kept[0], complete)
        self.assertEqual(reasons, {"unsupported_ticket_type": 1})
        self.assertEqual(rows, [
            {"position": 1, "kind": "single", "eligible": True, "reason": "accepted"},
            {"position": 2, "kind": "unknown", "eligible": False,
             "reason": "unsupported_ticket_type"},
        ])

    def test_formula_cross_does_not_need_a_bookmaker_total(self):
        a = leg("QA-A", "Boston Celtics @ New York Knicks", "east")
        b = leg("QA-B", "Chicago Bulls @ Miami Heat", "central")
        ticket = N(type="kombi2", features={"combo_scope": "cross_game"},
                   leg_details=[a, b], odds=1.01)
        self.assertEqual(audit_publishable_tips([ticket])[0], [ticket])
        b["features"].pop("quote_observed_at")
        self.assertEqual(audit_publishable_tips([ticket])[1], {"quote_receipt_missing_or_invalid": 1})

    def test_ladder_requires_its_own_rungs_not_bookmaker_total(self):
        a = leg("QA-A", "Boston Celtics @ New York Knicks", "east")
        b = leg("QA-A", a["game"], "east", point=25.5)
        ticket = N(type="ladder", player="QA-A", features={}, leg_details=[a, b],
                   picks=[N(point=x["point"], odds=x["odds"], market=x["market"], direction=x["direction"], stake=.5) for x in (a,b)])
        self.assertEqual(audit_publishable_tips([ticket])[0], [ticket])
        self.assertEqual(ticket.stake, 2.0)
        self.assertEqual([r.stake for r in ticket.picks], [1.0, 1.0])
        self.assertEqual([r["stake"] for r in ticket.leg_details], [1.0, 1.0])
        b["market"] = "Rebounds Over 25.5"
        self.assertFalse(audit_publishable_tips([ticket])[0])

    def test_run_invokes_audit_before_render_send_and_persist(self):
        tree = ast.parse(Path(__file__).with_name("prophunter_core_1391.py").read_text())
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            calls = {child.func.id: child.lineno for child in ast.walk(node)
                     if isinstance(child, ast.Call) and isinstance(child.func, ast.Name)}
            if {"audit_publishable_tips", "build_post", "send_telegram", "persist"} <= calls.keys():
                self.assertLess(calls["audit_publishable_tips"], calls["build_post"])
                self.assertLess(calls["audit_publishable_tips"], calls["send_telegram"])
                self.assertLess(calls["audit_publishable_tips"], calls["persist"])
                break
        else:
            self.fail("No production pre-send audit call")


if __name__ == "__main__":
    unittest.main()
