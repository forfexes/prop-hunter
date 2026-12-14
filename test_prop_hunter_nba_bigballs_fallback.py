"""Read-only NBA Big Balls fallback contract."""
import copy
import unittest
from uuid import UUID

from prop_hunter_nba_bigballs_fallback import fetch_advanced, plan_usage


def uid(n):
    return str(UUID(int=n))


class BigBallsUsage(unittest.TestCase):
    def setUp(self):
        self.manifest = {"league":"NBA", "nba_player_id": 203999, "provider_player_id":uid(1), "appearances":[]}
        self.payload = {"data":[]}
        self.calls = []
        for i in range(1, 16):
            day = f"2026-12-{i:02d}"
            self.manifest["appearances"].append(dict(
                nba_game_id=f"002260{i:04d}", game_date=day, played_seconds=12,
                provider_match_id=uid(100+i), provider_team_id=uid(2),
                provider_season=2026, final=True, existing_usage_pct=None))
            self.payload["data"].append(dict(period=0, player_id=uid(1), season=2026,
                match_id=uid(100+i), team_id=uid(2), game_date=day,
                stats=dict(usage_percentage=0.31, estimated_usage_percentage=0.51)))

    def fetch(self, pid, season):
        self.assertEqual((pid, season), (uid(1), 2026))
        self.calls.append((pid, season))
        return self.payload

    def run_plan(self):
        return plan_usage(self.manifest, fetch=self.fetch)

    def test_all_15_matches_direct_provider_fraction(self):
        report = self.run_plan()
        self.assertTrue(report["l15_complete_after_proposed_import"])
        self.assertEqual(len(report["proposals"]), 15)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(report["proposals"][0]["usage_pct"], 31)
        self.assertEqual(report["proposals"][0]["method"], "provider")

    def test_preserve_existing_including_zero(self):
        self.manifest["appearances"][-1]["existing_usage_pct"] = 0
        report = self.run_plan()
        self.assertEqual(report["verified_before_import"], 1)
        self.assertEqual(len(report["proposals"]), 14)
        self.assertNotIn(self.manifest["appearances"][-1]["nba_game_id"],
                         [r["nba_game_id"] for r in report["proposals"]])

    def test_skip_request_when_primary_complete(self):
        for row in self.manifest["appearances"]:
            row["existing_usage_pct"] = 25
        self.assertTrue(self.run_plan()["l15_complete_after_proposed_import"])
        self.assertEqual(self.calls, [])

    def test_reject_duplicate_provider_match(self):
        self.payload["data"].append(copy.deepcopy(self.payload["data"][0]))
        with self.assertRaisesRegex(ValueError, "Duplicate provider match"):
            self.run_plan()

    def test_reject_duplicate_official_appearance(self):
        self.manifest["appearances"].append(copy.deepcopy(self.manifest["appearances"][0]))
        with self.assertRaisesRegex(ValueError, "Duplicate in verified"):
            self.run_plan()

    def test_do_not_fabricate_dnp_or_unfinalized(self):
        self.manifest["appearances"][0]["played_seconds"] = 0
        self.manifest["appearances"][1]["final"] = False
        report = self.run_plan()
        self.assertEqual(report["appearance_count"], 13)
        self.assertFalse(report["l15_complete_after_proposed_import"])

    def test_date_and_team_must_match_crosswalk(self):
        self.payload["data"][0]["game_date"] = "2026-12-31"
        self.payload["data"][1]["team_id"] = uid(987)
        report = self.run_plan()
        self.assertEqual(len(report["unresolved_game_ids"]), 2)
        self.assertFalse(report["l15_complete_after_proposed_import"])

    def test_never_substitute_estimated_usage(self):
        del self.payload["data"][0]["stats"]["usage_percentage"]
        report = self.run_plan()
        self.assertEqual(len(report["unresolved_game_ids"]), 1)
        self.assertFalse(report["l15_complete_after_proposed_import"])

    def test_fraction_missing_boolean_nan_or_percent_scale(self):
        for invalid in [30, True, float("nan"), -0.2, "0.3"]:
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.payload["data"][0]["stats"]["usage_percentage"] = invalid
                self.run_plan()

    def test_preserve_valid_provider_zero(self):
        self.payload["data"][0]["stats"]["usage_percentage"] = 0
        self.assertEqual(self.run_plan()["proposals"][-1]["usage_pct"], 0)

    def test_reject_non_full_game_or_wrong_player(self):
        self.payload["data"][0]["period"] = 2
        with self.assertRaisesRegex(ValueError, "full-game"):
            self.run_plan()
        self.payload["data"][0]["period"] = 0
        self.payload["data"][0]["player_id"] = uid(55)
        with self.assertRaisesRegex(ValueError, "player or season"):
            self.run_plan()

    def test_no_secret_bearing_fetch_of_unvalidated_identity(self):
        with self.assertRaises(ValueError):
            fetch_advanced("../other", 2026, api_key="mock")


if __name__ == "__main__":
    unittest.main()
