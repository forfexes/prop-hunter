"""Regression for live builder threshold labels in the final quote gate."""
import unittest

from prop_hunter_combo_prices import analyse_formula_candidates, publishable_extra


def ladder(a="10+ Points", b="12+ Points", second=None):
    """Same shape and independently observed labels as _real_ladders."""
    common = {"player": "Test Athlete", "direction": "over", "game": "Home @ Away",
              "bookmaker": "observed_book", "sport": "NBA"}
    return {"type": "ladder", **common, "market": "Points Ladder",
            "features": {"odds_observed": True, "price_type": "bookmaker"},
            "leg_details": [
                {**common, "market": a, "odds": 1.85, "point": 9.5},
                {**common, "market": b, "odds": 2.10, "point": 11.5, **(second or {})},
            ]}


class LadderLabels(unittest.TestCase):
    def test_supported_builder_labels_pass_actual_formula_partition(self):
        for b in ("12+ Points", "Points Over 11.5"):
            with self.subTest(label=b):
                ticket = ladder(b=b)
                accepted, deferred, diagnostics = analyse_formula_candidates([ticket])
                self.assertEqual(accepted, [ticket])
                self.assertFalse(deferred)
                self.assertEqual(diagnostics["accepted"], 1)
                self.assertEqual([leg["odds"] for leg in ticket["leg_details"]], [1.85, 2.10])

    def test_mixed_stat_or_direction_still_needs_its_own_ticket(self):
        self.assertFalse(publishable_extra(ladder(b="12+ Rebounds")))
        self.assertFalse(publishable_extra(ladder(b="12+ Points + Assists")))
        self.assertFalse(publishable_extra(ladder(second={"direction": "under"})))
        self.assertFalse(publishable_extra(ladder(b="12+ Points Under 11.5")))

    def test_mixed_identity_and_invalid_odds_remain_rejected(self):
        for wrong in ({"game": "Other @ Away"}, {"player": "Other athlete"}, {"odds": 0},
                      {"odds": float("nan")}):
            with self.subTest(wrong=wrong):
                self.assertFalse(publishable_extra(ladder(second=wrong)))

    def test_ordinary_under_labels_remain_valid(self):
        t = ladder("Points Under 9.5", "Points Under 11.5", {"direction": "under"})
        t["direction"] = "under"
        t["leg_details"][0]["direction"] = "under"
        self.assertTrue(publishable_extra(t))


if __name__ == "__main__":
    unittest.main()
