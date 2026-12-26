"""Credential-free regression for the actual WNBA summary and importer entrypoints."""
import copy
import unittest
from unittest.mock import patch

import prop_hunter_results_wnba as W


GAME = "401910001"
OTHER = "401910002"
NAME = "Observed Player"
START = "2026-08-12T02:00:00Z"
LABELS = ["MIN", "PTS", "REB", "AST", "3PT", "STL", "BLK", "TO"]
VALUES = ["27", "11", "7", "2", "2-4", "3", "3", 0]

_HTTP_GUARD = patch("requests.adapters.HTTPAdapter.send",
                    side_effect=AssertionError("offline WNBA test — HTTP forbidden"))

def setUpModule():
    _HTTP_GUARD.start()

def tearDownModule():
    _HTTP_GUARD.stop()


def athlete(aid="123", name=NAME, values=None, **flags):
    return dict(athlete={"id": aid, "displayName": name},
                stats=copy.deepcopy(VALUES if values is None else values), **flags)


def fixture(game=GAME, start=START, rows=None, labels=None):
    a = {"id": "20", "displayName": "Phoenix Mercury", "abbreviation": "PHX"}
    h = {"id": "30", "displayName": "Los Angeles Sparks", "abbreviation": "LAS"}
    comp = {"id": game, "date": start, "status": {"type": {"completed": True, "state": "post"}},
            "competitors": [{"homeAway": "away", "team": a}, {"homeAway": "home", "team": h}]}
    return {"header": {"id": game, "competitions": [comp]},
            "boxscore": {"players": [{"team": copy.deepcopy(a),
                                     "statistics": [{"labels": copy.deepcopy(LABELS if labels is None else labels),
                                                     "athletes": rows if rows is not None else [athlete()]}]}]}}


def rows(payload, game=GAME, wanted=(NAME,)):
    with patch.object(W, "http_json", return_value=payload) as fetch:
        result = W.espn_summary_players(game, wanted)
    fetch.assert_called_once_with(
        "https://site.api.espn.com/apis/site/v2/sports/basketball/wnba/summary",
        params={"event": game}, retries=1,
    )
    return result


class WNBAFinalBoxscore(unittest.TestCase):
    def test_valid_final_aware_game_and_measured_zero_preserved(self):
        result = rows(fixture())
        self.assertEqual(len(result), 1)
        r = result[0]
        self.assertEqual((r["game_id"], r["game_date"], r["minutes"], r["pra"]),
                         (GAME, "2026-08-11", 27, 20))
        self.assertEqual((r["threes_made"], r["turnovers"]), (2, 0))
        self.assertEqual(r["raw"]["fixture_event_id"], GAME)
        self.assertTrue(r["raw"]["fixture_final"])
        self.assertEqual(r["raw"]["boxscore_team_role"], "away")
        self.assertTrue(r["raw"]["fixture_athlete_name_unique"])

    def test_unfinal_wrong_native_identity_or_naive_time_fail_closed(self):
        for status in ({"completed": False, "state": "post"},
                       {"state": "post"}, {"completed": True, "state": "in"},
                       {"completed": True, "state": "post", "name": "STATUS_CANCELED"}):
            p = fixture()
            p["header"]["competitions"][0]["status"]["type"] = status
            self.assertEqual(rows(p), [])
            self.assertFalse(W._event_final({"status": {"type": status}}))
        p = fixture()
        p["header"]["status"] = {"type": {"completed": False, "state": "pre"}}
        self.assertEqual(rows(p), [])
        p = fixture()
        p["header"]["id"] = OTHER
        self.assertEqual(rows(p), [])
        p = fixture()
        p["header"]["competitions"][0]["id"] = OTHER
        self.assertEqual(rows(p), [])
        p["header"].pop("id")
        p["header"]["competitions"][0].pop("id")
        self.assertEqual(rows(p), [])
        self.assertEqual(rows(fixture(start="2026-08-11")), [])
        self.assertEqual(rows(fixture(start="2026-08-12T02:00:00")), [])

    def test_zero_missing_or_invalid_minutes_and_dnp_never_write(self):
        for minute in (0, "0", -1, None, "nan", "inf", True, "--"):
            v = list(VALUES)
            v[0] = minute
            with self.subTest(minute=minute):
                self.assertEqual(rows(fixture(rows=[athlete(values=v)])), [])
        self.assertEqual(rows(fixture(rows=[athlete(didNotPlay=True)])), [])
        self.assertEqual(rows(fixture(rows=[athlete(values=[])])), [])

    def test_impossible_optional_counts_are_unknown_not_zero(self):
        for threes in ("7-3", "2.5-6", "2-1", "2", 2, -1, 1.5, True, "nan"):
            v = list(VALUES)
            v[4], v[7] = threes, -4
            r = rows(fixture(rows=[athlete(values=v)]))[0]
            self.assertIsNone(r["threes_made"])
            self.assertIsNone(r["turnovers"])
            self.assertEqual(r["points"], 11)
        for turnover in (1.5, True, "1e2", "nan", "inf", -1):
            v = list(VALUES)
            v[-1] = turnover
            self.assertIsNone(rows(fixture(rows=[athlete(values=v)]))[0]["turnovers"])
        v = list(VALUES)
        v[4], v[7] = "0-0", 0
        r = rows(fixture(rows=[athlete(values=v)]))[0]
        self.assertEqual((r["threes_made"], r["turnovers"]), (0, 0))
        r = rows(fixture(rows=[athlete(values=VALUES[:4])], labels=LABELS[:4]))[0]
        self.assertEqual(r["pra"], 20)
        self.assertIsNone(r["threes_made"])
        self.assertIsNone(r["turnovers"])
        r = rows(fixture(rows=[athlete(values=VALUES + [5, 1])],
                         labels=LABELS + ["3PM", "TOV"]))[0]
        self.assertIsNone(r["threes_made"])
        self.assertIsNone(r["turnovers"])
        labels = LABELS[:]
        labels[4] = "3PM"
        v = list(VALUES)
        v[4] = 2
        self.assertEqual(rows(fixture(rows=[athlete(values=v)], labels=labels))[0]["threes_made"], 2)

    def test_native_athlete_and_team_conflict_survives_filtering(self):
        for aid in (None, "0", "fake", True):
            self.assertEqual(rows(fixture(rows=[athlete(aid=aid)])), [])
        # Same-name IDs must conflict even when the second has DNP/missing stats.
        self.assertEqual(rows(fixture(rows=[athlete(), athlete(aid="456", didNotPlay=True, values=[])])), [])
        self.assertEqual(rows(fixture(rows=[athlete(), athlete(aid=None, values=[])])), [])
        self.assertEqual(rows(fixture(rows=[athlete(), athlete(name="Unknown Alias", values=[])])), [])
        self.assertEqual(rows(fixture(rows=[athlete(), athlete(didNotPlay=True, values=[])])), [])
        conflicting = list(VALUES)
        conflicting[1] = "12"
        self.assertEqual(rows(fixture(rows=[athlete(), athlete(values=conflicting)])), [])
        self.assertEqual(len(rows(fixture(rows=[athlete(), athlete()]))), 1)
        p = fixture()
        p["boxscore"]["players"][0]["team"]["id"] = "30"
        self.assertEqual(rows(p), [])
        p = fixture()
        p["header"]["competitions"][0]["competitors"][1]["homeAway"] = "away"
        self.assertEqual(rows(p), [])
        p = fixture()
        p["boxscore"]["players"][0]["team"]["displayName"] = "Wrong Team"
        self.assertEqual(rows(p), [])
        p = fixture()
        p["header"]["competitions"][0]["competitors"][0]["team"].pop("id")
        self.assertEqual(rows(p), [])
        p = fixture()
        p["boxscore"]["players"][0]["team"].pop("id")
        self.assertEqual(rows(p), [])
        p = fixture()
        p["header"]["competitions"][0]["competitors"][1]["team"]["id"] = "20"
        self.assertEqual(rows(p), [])
        # Same native athlete across opposing teams remains contradictory,
        # even when the second line has no measurements or is marked DNP.
        for extra in (athlete(values=[]), athlete(values=[], didNotPlay=True)):
            p = fixture()
            home = p["header"]["competitions"][0]["competitors"][1]["team"]
            p["boxscore"]["players"].append(
                {"team": home, "statistics": [{"labels": LABELS, "athletes": [extra]}]}
            )
            self.assertEqual(rows(p), [])
        self.assertEqual(rows(fixture(rows=[athlete(values=VALUES[:-1])])), [])
        self.assertEqual(rows(fixture(rows=[athlete(values=VALUES + ["22"])], labels=LABELS + ["MINUTES"])), [])

    def test_actual_main_dedup_conflict_and_unchanged_call_budget(self):
        # Distinct final events with the same player name/date must not overwrite.
        first, second = fixture(), fixture(game=OTHER, rows=[athlete(aid="456")])
        def scoreboard(ymd):
            if ymd != "20260811":
                return []
            return [
                {"id": game, "status": {"type": {"state": "post", "completed": True}}}
                for game in (GAME, OTHER)
            ]
        lookup = {GAME: first, OTHER: second}
        def fetch(url, params, retries):
            self.assertIn("/wnba/summary", url)
            self.assertEqual(retries, 1)
            return lookup[params["event"]]
        pick = {"player": NAME, "date": "2026-08-11", "league": "WNBA"}
        with patch.object(W, "pending_picks", return_value=[pick]), \
                patch.object(W, "espn_scoreboard", side_effect=scoreboard) as events, \
                patch.object(W, "http_json", side_effect=fetch) as network, \
                patch.object(W, "safe_json_write") as output, \
                patch.object(W, "upsert_rows") as save:
            W.main()
            self.assertEqual(events.call_count, 3)
            self.assertEqual(network.call_count, 2)
            output.assert_called_once_with(W.OUT, [])
            save.assert_not_called()
        valid = rows(first)
        self.assertEqual(W.dedupe_player_date(valid + valid), valid)
        self.assertEqual(W.dedupe_player_date(valid + rows(second, game=OTHER)), [])
        same_athlete_another_day = rows(fixture(game=OTHER, start="2026-08-13T02:00:00Z"), game=OTHER)
        self.assertEqual(len(W.dedupe_player_date(valid + same_athlete_another_day)), 2)
        different_athlete_another_day = rows(
            fixture(game=OTHER, start="2026-08-13T02:00:00Z", rows=[athlete(aid="456")]), game=OTHER)
        self.assertEqual(W.dedupe_player_date(valid + different_athlete_another_day), [])


if __name__ == "__main__":
    unittest.main()
