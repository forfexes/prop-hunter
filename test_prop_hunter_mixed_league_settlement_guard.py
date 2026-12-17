"""Fail-closed offline checks for mixed-league card publication AND settlement.

No live data, Telegram, Supabase, photos or network calls are permitted.
"""
from types import SimpleNamespace
from unittest.mock import patch

from prop_hunter_image_cards import build_for_pick, settled_image


def test_mismatched_legs_cannot_use_nba_original():
    for bad_sport in ("NFL", "WNBA", "NHL", "basketball", "UNKNOWN"):
        details = [
            {"sport": "NBA", "player": "NBA TEST PLAYER", "odds": 1.80},
            {"sport": bad_sport, "player": "OTHER TEST PLAYER", "odds": 1.90},
        ]
        item = SimpleNamespace(type="builder", source_sport="NBA",
                               sport="NBA", game="Home vs Away",
                               leg_details=details, features={})
        snapshot = {"type": "builder", "source_sport": "NBA",
                    "sport": "NBA", "game": "Home vs Away",
                    "leg_details": details, "features": {}}
        with patch("prop_hunter_image_cards.player_photo",
                   side_effect=AssertionError("Unexpected photo request")), \
             patch("prop_hunter_image_cards.team_logo",
                   side_effect=AssertionError("Unexpected crest request")), \
             patch("prop_hunter_image_cards.requests.get",
                   side_effect=AssertionError("Unexpected network request")):
            assert build_for_pick(item) is None, bad_sport
            assert settled_image(snapshot, "🏁 Auswertung: 1✅ 1❌") is None, bad_sport


if __name__ == "__main__":
    test_mismatched_legs_cannot_use_nba_original()
    print("MIXED-LEAGUE ORIGINAL IMAGE AND SETTLEMENT BLOCK: PASS")


def test_exact_delayed_lyles_fixture_requires_unique_reviewed_espn_row():
    from prop_hunter_settler import build_log_index, find_gamelog, result_for_value
    base = {"league": "NBA", "player_name": "Trey Lyles",
            "game": "Los Angeles Lakers @ Minnesota Timberwolves",
            "date": "2026-12-17", "commence_time": "2026-12-17T02:30:00+00:00",
            "direction": "under"}
    log = {"league": "NBA", "player_name": "Trey Lyles", "team": "Minnesota Timberwolves",
           "source": "espn_summary", "game_id": "401910129", "game_date": "2026-12-16",
           "minutes": 26, "points": 21, "raw": {"start_time_utc": "2026-12-17T02:47Z"}}
    for line in (11.5, 10.5, 9.5):
        pick = dict(base, market=f"points under {line}", line=line)
        assert find_gamelog(pick, [log], log_index=build_log_index([log])) == log
        assert result_for_value(log["points"], line, "under") == "loss"
        assert find_gamelog(pick, [log, log]) is None
        assert find_gamelog(pick, [dict(log, game_id="401910130")]) is None
        assert find_gamelog(pick, [dict(log, source="unverified")]) is None
        assert find_gamelog(dict(pick, game="Another fixture"), [log]) is None
        assert find_gamelog(dict(pick, commence_time="2099-12-17T02:30:00Z"), [log]) is None
        assert find_gamelog(dict(pick, line=8.5), [log]) is None
    parent = dict(base, market="Points Ladder", line=11.5)
    assert find_gamelog(parent, [log]) == log
