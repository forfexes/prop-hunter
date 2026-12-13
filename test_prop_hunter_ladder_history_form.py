"""Telegram results rendering must not replace verified ladder form with quote-only rows."""
import copy
import unittest
from unittest.mock import patch

from prop_hunter_image_cards import _ladder_exact_form
from prophunter_results import _card_pick, _card_visual_with_history, _edit_card_settlement


def details(line, hits):
    return {
        "market": "Points", "point": line, "direction": "over", "odds": 1.8,
        "features": {"gamelog_l15_line": line, "gamelog_l15_direction": "over",
                     "recent_form": {
            "line": line, "direction": "over",
            **{f"l{window}": {"n": window, "hits": hit}
               for window, hit in zip((5, 10, 15), hits)},
        }},
    }


class HistoricalLadder(unittest.TestCase):
    def setUp(self):
        self.full = [details(5.5, (5, 10, 15)), details(7.5, (5, 9, 13))]
        self.quotes = [{k: v for k, v in leg.items() if k != "features"} for leg in self.full]
        self.linked = {"type": "ladder", "combo_id": "exact", "result": "pending",
                       "ladder_legs": self.quotes, "leg_details": self.full}
        self.card = {"message_id": 150, "chat_id": "-10042", "media_type": "photo",
                     "combo_ids": ["exact"],
                     "image_pick": {"type": "ladder", "sport": "NBA",
                                    "_owner_layered_original_v1": True,
                                    "leg_details": self.quotes}}

    def test_pending_exact_card_keeps_full_form_in_the_edit(self):
        original = copy.deepcopy(self.card)
        linked = _card_pick(self.card, [], [self.linked])
        visual = _card_visual_with_history(self.card["image_pick"], linked)
        self.assertEqual(self.card, original)
        self.card["image_pick"] = visual
        with patch("prophunter_results._edit_message", return_value=True) as edit:
            self.assertTrue(_edit_card_settlement(self.card, "open", linked, set()))
        self.assertEqual(edit.call_args.args, (150, "open", "-10042"))
        rendered = edit.call_args.kwargs["image_pick"]["leg_details"]
        self.assertEqual([_ladder_exact_form(x) for x in rendered],
                         ["L5 5/5 · L10 10/10 · L15 15/15",
                          "L5 5/5 · L10 9/10 · L15 13/15"])

    def test_graded_form_and_results_both_survive(self):
        self.linked["leg_details"][1].update(result="loss", actual_value=7)
        visual = _card_visual_with_history(self.card["image_pick"], self.linked)
        self.assertEqual(visual["leg_details"][1]["actual_value"], 7)
        self.assertEqual(_ladder_exact_form(visual["leg_details"][1]),
                         "L5 5/5 · L10 9/10 · L15 13/15")

    def test_legacy_quote_fallback_never_invents_form(self):
        self.linked["leg_details"] = []
        visual = _card_visual_with_history(self.card["image_pick"], self.linked)
        self.assertEqual(visual["leg_details"], self.quotes)
        self.assertNotIn("features", visual["leg_details"][0])


if __name__ == "__main__":
    unittest.main()
