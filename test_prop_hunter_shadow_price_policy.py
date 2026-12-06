from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest import TestCase, main

from prop_hunter_shadow_price_policy import Forecast, HistoricalEvent, Offer, qualify_shadow


class FrozenOfferShadow(TestCase):
    def setUp(self):
        now = datetime(2026, 12, 6, 19, tzinfo=timezone.utc)
        self.offer = Offer("fixture-current", "example", "subject-1", "total", "over", "2.5",
                           2.30, True, "verified book", "recorded feed", "quote-1",
                           now - timedelta(minutes=4), now + timedelta(hours=1), now, True, False)
        history = tuple(HistoricalEvent(str(i), "subject-1", "total", "over", "2.5",
                                         now - timedelta(days=i+1), i < 12, True)
                        for i in range(15))
        self.forecast = Forecast(.65, now - timedelta(minutes=3), "v1", True, True, history)

    def test_price_alone_does_not_reject(self):
        decision, metrics = qualify_shadow(self.offer, self.forecast)
        self.assertEqual(decision, "shadow_candidate")
        self.assertGreater(metrics["expected_roi_lower"], .03)
        self.assertEqual(qualify_shadow(replace(self.offer, price=2.5), self.forecast)[0],
                         "outside_pilot_bracket")

    def test_conservative_lower_bound_blocks_optimism(self):
        history = tuple(replace(x, won=i < 7) for i,x in enumerate(self.forecast.history))
        decision, metrics = qualify_shadow(self.offer, replace(self.forecast, probability=.92, history=history))
        self.assertEqual(decision, "insufficient_edge")
        self.assertLess(metrics["probability_lower"], .45)

    def test_source_kickoff_and_quote_integrity(self):
        for kwargs in ({"observed": "true"}, {"fixture_verified": False}, {"quote_id": ""}, {"push_possible": True}):
            self.assertEqual(qualify_shadow(replace(self.offer, **kwargs), self.forecast)[0], "unverified_offer")
        bad_time = replace(self.offer, quoted_at=self.offer.kickoff)
        self.assertEqual(qualify_shadow(bad_time, self.forecast)[0], "stale_or_future_evidence")
        self.assertEqual(qualify_shadow(self.offer, replace(self.forecast, independent_of_quote=False))[0],
                         "unverified_forecast")

    def test_duplicate_wrong_line_and_future_form(self):
        self.assertEqual(qualify_shadow(self.offer, replace(self.forecast, history_complete=False))[0],
                         "insufficient_form")
        first, *others = self.forecast.history
        for change in ({"line": "1.5"}, {"fixture": self.offer.fixture},
                       {"finished_at": self.offer.kickoff}, {"won": None}):
            self.assertEqual(qualify_shadow(self.offer, replace(self.forecast, history=(replace(first, **change), *others)))[0],
                             "unverified_form")
        self.assertEqual(qualify_shadow(self.offer, replace(self.forecast, history=(others[0], *others)))[0],
                         "duplicate_form_fixture")


if __name__ == "__main__":
    main()
