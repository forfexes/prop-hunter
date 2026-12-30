import copy
import unittest
from unittest.mock import Mock, patch

import prop_hunter_propline as adapter


def payload():
    out = {"name": "Over", "description": "Synthetic Athlete", "point": 5.5,
           "price": -110, "player_id": "nba:123",
           "outcome_id": 456, "book_outcome_id": "native-selection",
           "last_seen_at": "2026-12-30T12:00:00Z",
           "last_change_at": "2026-12-30T11:45:00Z",
           "book_updated_at": None, "dfs_odds_type": None,
           "unrelated_secret": "never retain"}
    market = {"key": "player_points", "period": None, "suspended_at": None,
              "last_update": "2026-12-30T12:00:00Z", "outcomes": [out]}
    book = {"key": "draftkings", "book_event_id": "native-event", "markets": [market]}
    return [{"id": "prop-event", "sport_key": "basketball_nba",
             "commence_time": "2026-12-30T13:00:00Z",
             "home_team": "Home", "away_team": "Away", "home_team_id": "espn.nba:1",
             "away_team_id": "espn.nba:2", "live": False, "bookmakers": [book]}]


class UpstreamFieldsTest(unittest.TestCase):
    def test_exact_retained_fields_no_eligibility_promotion(self):
        row, = adapter.parse_payload(payload(), "NBA")
        source = row["raw"]["propline_upstream_v1"]
        self.assertEqual(source["event"]["id"], "prop-event")
        self.assertEqual(source["event"]["home_team_id"], "espn.nba:1")
        self.assertEqual(source["book"]["book_event_id"], "native-event")
        self.assertEqual(source["outcome"]["player_id"], "nba:123")
        self.assertEqual(source["outcome"]["outcome_id"], 456)
        self.assertEqual(source["outcome"]["book_outcome_id"], "native-selection")
        self.assertIsNone(source["outcome"]["book_updated_at"])
        self.assertEqual(source["outcome"]["last_seen_at"], "2026-12-30T12:00:00Z")
        self.assertIsNone(source["market"]["period"])
        self.assertIsNone(source["market"]["suspended_at"])
        self.assertNotIn("unrelated_secret", source["outcome"])
        for key in ("player_id", "quote_id", "snapshot_ts", "odds_observed",
                    "direct_response_receipt_v1", "card_eligible", "settlement_supported"):
            self.assertNotIn(key, row)
            self.assertNotIn(key, row["raw"])

    def test_missing_and_malformed_not_fabricated(self):
        rows = payload()
        out = rows[0]["bookmakers"][0]["markets"][0]["outcomes"][0]
        del out["last_seen_at"]
        out["player_id"] = None
        out["outcome_id"] = {"nested": "bad"}
        result, = adapter.parse_payload(rows, "NBA")
        nested = result["raw"]["propline_upstream_v1"]["outcome"]
        self.assertNotIn("last_seen_at", nested)
        self.assertNotIn("outcome_id", nested)
        self.assertIsNone(nested["player_id"])

    def test_native_team_keys_and_merged_ids_preserved_raw_only(self):
        data = payload()
        event = data[0]
        event.update(home_team_key="home-key", away_team_key="away-key",
                     merged_from_event_ids=["retired-1", "retired-2"], is_outright=False)
        row, = adapter.parse_payload(data, "NBA")
        source = row["raw"]["propline_upstream_v1"]["event"]
        self.assertEqual(source["home_team_key"], "home-key")
        self.assertEqual(source["away_team_key"], "away-key")
        self.assertEqual(source["merged_from_event_ids"], ["retired-1", "retired-2"])
        self.assertNotIn("home_team_key", row)
        self.assertNotIn("merged_from_event_ids", row)
        source["merged_from_event_ids"].append("test")
        self.assertEqual(event["merged_from_event_ids"], ["retired-1", "retired-2"])
        for malformed in ({"x":"secret"}, ["duplicate","duplicate"], [False], [""]*33):
            event["merged_from_event_ids"] = malformed
            parsed, = adapter.parse_payload(data,"NBA")
            self.assertNotIn("merged_from_event_ids", parsed["raw"]["propline_upstream_v1"]["event"])

    def test_normalized_price_and_scope_unchanged(self):
        row, = adapter.parse_payload(payload(), "NBA")
        self.assertEqual(row["line"], 5.5)
        self.assertEqual(row["odds_decimal"], 1.9091)
        self.assertEqual(row["direction"], "over")
        self.assertEqual(row["source_event_id"], "prop-event")
        self.assertEqual(row["bookmaker"], "draftkings")
        self.assertEqual(row["market_key"], "player_points")

    def test_one_request_only_and_no_key_means_no_request(self):
        response = Mock(status_code=200)
        response.json.return_value = payload()
        with patch.object(adapter, "API_KEY", ""), patch.object(adapter.requests, "get") as get:
            self.assertEqual(adapter.fetch_propline_props("NBA"), [])
            get.assert_not_called()
        with patch.object(adapter, "API_KEY", "synthetic-test-key"), patch.object(adapter.requests, "get", return_value=response) as get:
            self.assertEqual(len(adapter.fetch_propline_props("NBA")), 1)
            get.assert_called_once()
            self.assertEqual(get.call_args.kwargs["params"]["includeBookIds"], "true")

    def test_access_errors_unchanged(self):
        for status in (401, 402, 403, 429):
            response = Mock(status_code=status)
            with patch.object(adapter, "API_KEY", "synthetic-test-key"), patch.object(adapter.requests, "get", return_value=response):
                with self.assertRaises(adapter.ProviderAccessError):
                    adapter.fetch_propline_props("NBA")


if __name__ == "__main__":
    unittest.main()
