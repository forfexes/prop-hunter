"""Disconnected coverage of the pre-Telegram evidence gate."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as N
import ast
from pathlib import Path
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
        ticket = N(type="ladder", player="QA-A", features={}, leg_details=[a, b])
        self.assertEqual(audit_publishable_tips([ticket])[0], [ticket])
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
