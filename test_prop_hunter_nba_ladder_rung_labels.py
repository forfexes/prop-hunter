"""NBA Ladder keeps exact source rung labels in both render paths."""
import unittest

from prop_hunter_image_cards import _ladder_rung_label
from prop_hunter_nba_premium_adapter import (
    PremiumDataMissing,
    _assert_selection_matches_ticket,
)


class NBALadderRungLabels(unittest.TestCase):
    def test_structured_sources_can_render_without_changing_selection(self):
        for line in ({"point":14.5}, {"line":"10,5"}):
            with self.subTest(line=line):
                rung = dict(market="Rebounds", direction="under", **line)
                shown = _ladder_rung_label(rung)
                self.assertIn("Rebounds Under ", shown)
                _assert_selection_matches_ticket(shown,rung,"NBA Ladder")

    def test_embedded_selection_keeps_fail_closed_conflict_behavior(self):
        rung = dict(market="Rebounds Under 10.5", direction="under", point=14.5)
        self.assertEqual(_ladder_rung_label(rung),"Rebounds Under 10.5")
        with self.assertRaises(PremiumDataMissing):
            _assert_selection_matches_ticket(_ladder_rung_label(rung),rung,"NBA Ladder")

    def test_no_guessed_direction_or_line(self):
        self.assertEqual(_ladder_rung_label(dict(market="Rebounds", point=14.5)),"Rebounds")
        self.assertEqual(_ladder_rung_label(dict(market="Rebounds", direction="under")),"Rebounds")
        self.assertEqual(_ladder_rung_label(dict(market="Rebounds", direction="under", line=True)),"Rebounds")
