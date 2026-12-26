"""Offline serialization of already-attached NBA usage evidence."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from prop_hunter_form_quality import evidence
from prop_hunter_nba_usage_features import (
    OFFICIAL_SOURCE, MIRROR_SOURCE, attach_nba_usage_form,
)
from prop_hunter_builder_engine import formula_leg_detail, _real_ladders


def synthetic_usage(base):
    official = attach_nba_usage_form(base, 123, {123: {
        "l5_observed": 5, "usage_l5": 28.3,
        "l15_observed": 15, "usage_l15": 26.1,
    }})
    return attach_nba_usage_form(official, 123, {123: {
        "l5_observed": 5, "usage_l5": 11.0,
        "l10_observed": 10, "usage_l10": 29.0,
    }}, source=MIRROR_SOURCE)


def prop(line, odds):
    # Synthetic model probabilities remain plausible against each distinct price.
    # This also survives the real runtime probability_sane wrapper installed
    # when other regression files import prophunter first.
    probability = {9.5: .57, 14.5: .53, 19.5: .49}[line]
    features = synthetic_usage({
        "gamelog_n": 15, "gamelog_l15_n": 15, "gamelog_l15_hits": 15,
        "gamelog_l15_line": line, "gamelog_l15_direction": "over",
        "model_prob": probability, "odds_observed": True,
        "bookmaker": "synthetic", "price_type": "bookmaker",
        "quote_observed_at": "2026-12-01T00:00:00Z", "source": "synthetic",
    })
    return SimpleNamespace(player="Fixture Player", market="Points", point=line,
                           direction="over", odds=odds, probability=probability,
                           sport="NBA", game="Fixture A @ Fixture B",
                           features=features, event_id="synthetic-event")


class UsageEvidenceTests(unittest.TestCase):
    def assert_usage(self, f):
        self.assertEqual(
            {k:v for k,v in f.items() if k.startswith("nba_usage_")},
            {"nba_usage_l5": 28.3, "nba_usage_l5_source": OFFICIAL_SOURCE,
             "nba_usage_l10": 29.0, "nba_usage_l10_source": MIRROR_SOURCE,
             "nba_usage_l15": 26.1, "nba_usage_l15_source": OFFICIAL_SOURCE})

    def test_single_projection_retains_exact_pairs(self):
        base = {"gamelog_l15_n": 15, "recent_form": {"line": 12.5},
                "venue": "home", "unrelated": "omit"}
        prior = dict(base)
        enriched = synthetic_usage(base)
        projected = evidence(enriched)
        self.assert_usage(projected)
        self.assertEqual({k:v for k,v in projected.items() if not k.startswith("nba_usage_")},
                         {"gamelog_l15_n":15, "recent_form":{"line":12.5}, "venue":"home"})
        self.assertEqual(base, prior)
        self.assertEqual(enriched["nba_usage_l5"], 28.3)
        self.assertEqual(evidence(None), {})

    def test_malformed_and_unpaired_usage_is_absent(self):
        for value in (None, True, False, "22", float("nan"), float("inf"), -1, 101, 10**500):
            with self.subTest(value=str(value)[:20]):
                self.assertEqual(evidence({"nba_usage_l5":value,
                                           "nba_usage_l5_source":OFFICIAL_SOURCE}), {})
        for source in (None, "", [], {}, "nba_season_usage", "official"):
            with self.subTest(source=source):
                self.assertEqual(evidence({"nba_usage_l5":20, "nba_usage_l5_source":source}), {})
        for f in ({"nba_usage_l5":20}, {"nba_usage_l5_source":MIRROR_SOURCE},
                  {"nba_usage_l20":20, "nba_usage_l20_source":OFFICIAL_SOURCE}):
            self.assertEqual(evidence(f), {})
        self.assertEqual(evidence({"nba_usage_l5":0, "nba_usage_l5_source":MIRROR_SOURCE,
                                   "nba_usage_l15":100, "nba_usage_l15_source":OFFICIAL_SOURCE}),
                         {"nba_usage_l5":0, "nba_usage_l5_source":MIRROR_SOURCE,
                          "nba_usage_l15":100, "nba_usage_l15_source":OFFICIAL_SOURCE})

    def test_formula_leg_projection_preserves_prices_and_usage(self):
        original = prop(9.5, 2.0)
        before = dict(original.features)
        detail = formula_leg_detail(original)
        self.assert_usage(detail["features"])
        self.assertEqual(detail["odds"], 2.0)
        self.assertEqual(detail["point"], 9.5)
        self.assertTrue(detail["features"]["odds_observed"])
        self.assertEqual(detail["features"]["source"], "synthetic")
        self.assertEqual(detail["event_id"], "synthetic-event")
        self.assertEqual(original.features, before)

    def test_actual_ladder_legs_preserve_exact_pairs(self):
        props = [prop(line, price) for line, price in ((9.5, 2.0), (14.5, 2.2), (19.5, 2.4))]
        with patch.dict("os.environ", {"PH_JK_POINTS_GRID":"1", "PH_JK_POINTS_STEP":"5",
                                      "PH_MAX_LADDER_RUNGS":"4", "PH_LADDER_NBA_GATE":"1",
                                      "PH_LADDER_NBA_MIN_RUNGS":"3"}):
            ladders = _real_ladders(props, SimpleNamespace, SimpleNamespace)
        self.assertEqual(len(ladders),1)
        self.assertEqual([l["point"] for l in ladders[0].leg_details], [9.5,14.5,19.5])
        self.assertEqual([l["odds"] for l in ladders[0].leg_details], [2.0,2.2,2.4])
        for leg in ladders[0].leg_details:
            self.assert_usage(leg["features"])


if __name__ == "__main__":
    unittest.main()
