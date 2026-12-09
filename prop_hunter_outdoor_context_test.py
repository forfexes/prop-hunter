from datetime import datetime, timezone
import unittest

from prop_hunter_outdoor_context import shadow_context

KICK = "2026-12-09T20:00:00Z"
BEFORE = "2026-12-09T19:00:00Z"
CUTOFF = datetime(2026, 12, 9, 19, 30, tzinfo=timezone.utc)

def fixture(sport):
    return dict(sport=sport, fixture_key="official:994", venue_key="official:park9",
                home_id="h", away_id="a", kickoff=KICK)

def observed(**items):
    return dict(fixture_key="official:994", venue_key="official:park9",
                kickoff=KICK, observed_at=BEFORE, source="existing-feed", **items)

class ShadowTests(unittest.TestCase):
    def run_shadow(self, sport="MLB", market="home_runs", **kw):
        return shadow_context(fixture(sport), market=market, as_of=CUTOFF, **kw)

    def test_missing_input_stays_unknown(self):
        x = self.run_shadow()
        self.assertIsNone(x["roof"])
        self.assertIsNone(x["wind"])
        self.assertIsNone(x["opposing_starter"])
        self.assertFalse(x["model_ready"])

    def test_mlb_observes_exact_starter_and_kickoff_wind(self):
        x = self.run_shadow(hitter_team_id="h", roof=observed(status="open"),
                            weather=observed(valid_at=KICK, wind_mps=5, wind_from_deg=270, temp_c=26),
                            starter=observed(team_id="a", player_id="852", status="probable"))
        self.assertEqual(x["opposing_starter"]["player_id"], "852")
        self.assertEqual(x["opposing_starter"]["status"], "probable")
        self.assertEqual(x["wind"]["from_deg"], 270)
        self.assertNotIn("adjustment", x)
        self.assertFalse(x["model_ready"])

    def test_mlb_ambiguous_wrong_or_late_starter_does_not_pass(self):
        for override in ({"team_id": "h"}, {"fixture_key": "official:995"},
                         {"observed_at": KICK}, {"status": "projected"}, {"venue_key": "x"},
                         {"kickoff": "2026-12-09T20:30:00Z"}):
            obs = observed(team_id="a", player_id="852", status="confirmed") | override
            with self.subTest(override=override):
                self.assertIsNone(self.run_shadow(hitter_team_id="h", starter=obs)["opposing_starter"])

    def test_no_wind_for_closed_or_unknown_roof_even_when_hot(self):
        for roof in (None, observed(status="closed")):
            x = self.run_shadow(roof=roof, weather=observed(valid_at=KICK, wind_mps=16, wind_from_deg=15, temp_c=37))
            self.assertIsNone(x["wind"])
            self.assertNotIn("adjustment", x)

    def test_weather_must_have_direction_venue_forecast_time_and_pregame_timestamp(self):
        good = observed(valid_at=KICK, wind_mps=6, wind_from_deg=90)
        for override in ({"wind_from_deg": None}, {"wind_mps": True},
                         {"venue_key": "wrong"}, {"observed_at": KICK},
                         {"valid_at": "2026-12-09T21:01:00Z"}, {"source": ""}):
            with self.subTest(override=override):
                self.assertIsNone(self.run_shadow(roof=observed(status="outdoor"), weather=good | override)["wind"])

    def test_nfl_only_documented_passing_and_kicking_context(self):
        roof = observed(status="outdoor")
        weather = observed(valid_at=KICK, wind_mps=9, wind_from_deg=45)
        for m in ("passing_yards", "passing_touchdowns", "field_goals_made"):
            self.assertEqual(self.run_shadow("NFL", m, weather=weather, roof=roof)["wind"]["mps"], 9)
        for m in ("rushing_yards", "receiving_yards", "anytime_td", "market-not-known"):
            self.assertIsNone(self.run_shadow("NFL", m, weather=weather, roof=roof)["wind"])

    def test_postkickoff_naive_or_future_roof_ignored(self):
        for cutoff in (datetime(2026,12,9,20,0,tzinfo=timezone.utc), datetime(2026,12,9,19,30)):
            x = shadow_context(fixture("NFL"), market="passing_yards", as_of=cutoff, roof=observed(status="open"))
            self.assertIsNone(x["roof"])
        self.assertIsNone(self.run_shadow(roof=observed(status="open") | {"observed_at": KICK})["roof"])

    def test_calm_is_known_zero_without_direction(self):
        x = self.run_shadow(roof=observed(status="outdoor"), weather=observed(valid_at=KICK, wind_mps=0))
        self.assertEqual(x["wind"]["mps"], 0)
        self.assertIsNone(x["wind"]["from_deg"])

if __name__ == "__main__":
    unittest.main()
