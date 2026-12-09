import ast
import os
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import Mock, patch

from prop_hunter_outdoor_runtime import attach_context, mlb_schedule_rows

KICK = "2026-07-01T20:00:00Z"
BEFORE = "2026-07-01T19:00:00Z"
NOW = datetime(2026, 7, 1, 19, 30, tzinfo=timezone.utc)


def make_prop(sport="MLB", market="Home Runs", **kw):
    return SimpleNamespace(**({
        "sport": sport, "market": market, "home": "Toronto Blue Jays", "away": "Boston Red Sox",
        "commence_time": KICK, "player": "Exact Batter", "features": {"fair_prob": .25},
        "odds": 3.7, "probability": 26, "enrichment": "original data",
    } | kw))


def record(sport="MLB"):
    prefix = "mlb" if sport == "MLB" else "espn"
    f = dict(sport=sport, fixture_key=prefix+":994", venue_key=prefix+":73", home_id="2", away_id="3",
             kickoff=KICK, observed_at=BEFORE, home_name="Toronto Blue Jays", away_name="Boston Red Sox",
             venue_name="Rogers Centre", source="mlb_statsapi_schedule" if sport=="MLB" else "espn_nfl_scoreboard")
    return dict(fixture=f, roof=f | {"status":"open", "source":"official_venue_pregame"},
                weather=f | {"valid_at":KICK,"wind_mps":5,"wind_from_deg":270,"source":"approved_forecast"},
                starters=[f | {"team_id":"3","player_id":"110","status":"probable"}],
                known_lineup=[{"team_id":"2","player_id":"620","name":"Exact Batter"}])


def fixture_game(**kw):
    return dict(gamePk=994, gameDate=KICK, venue={"id":73,"name":"Rogers Centre"},
                status={"abstractGameState":"Preview"},
                teams={"home":{"team":{"id":2,"name":"Toronto Blue Jays"}},
                       "away":{"team":{"id":3,"name":"Boston Red Sox"},
                               "probablePitcher":{"id":110,"fullName":"Exact Starter"}}}) | kw


class OutdoorRuntime(TestCase):
    def test_active_path_evidence_only(self):
        p = make_prop()
        self.assertEqual(attach_context([p], [record()], NOW), 1)
        c = p.features["pregame_outdoor_context"]
        self.assertEqual((c["venue_key"], c["opposing_starter"]["player_id"], c["wind"]["from_deg"]),
                         ("mlb:73","110",270))
        self.assertFalse(c["model_ready"])
        self.assertEqual((p.odds,p.probability,p.features["fair_prob"],p.enrichment), (3.7,26,.25,"original data"))

    def test_nfl_markets_only(self):
        p, q = make_prop("NFL", "player_pass_yds"), make_prop("NFL", "anytime_td")
        self.assertEqual(attach_context([p,q],[record("NFL")],NOW), 1)
        self.assertEqual(p.features["pregame_outdoor_context"]["wind"]["mps"], 5)
        self.assertNotIn("pregame_outdoor_context", q.features)

    def test_other_game_pair_or_time_not_matched(self):
        p = make_prop(away="New York Yankees")
        q = make_prop(commence_time="2026-07-01T20:01:00Z")
        self.assertEqual(attach_context([p,q],[record()],NOW),0)

    def test_postgame_fixture_and_wrong_namespace_not_matched(self):
        p = make_prop()
        r = record(); r["fixture"]["venue_key"] = "book:73"
        self.assertEqual(attach_context([p], [r], NOW), 0)
        self.assertEqual(attach_context([p], [record()], datetime.fromisoformat(KICK)), 0)

    def test_dome_not_assumed_open_and_starter_requires_unique_lineup(self):
        p = make_prop()
        r = record(); r["roof"]["status"] = "retractable"
        r["known_lineup"].append({"team_id":"3","player_id":"200","name":"Exact Batter"})
        attach_context([p],[r],NOW)
        c = p.features["pregame_outdoor_context"]
        self.assertIsNone(c["opposing_starter"])
        self.assertIsNone(c["wind"])

    def test_freshness_and_source_conflicts(self):
        p = make_prop()
        a, b = record(), record()
        b["roof"]["status"] = "closed"
        a["weather"]["observed_at"] = "2026-07-01T11:00:00Z"
        attach_context([p], [a,b], NOW)
        c = p.features["pregame_outdoor_context"]
        self.assertIsNone(c["roof"])
        self.assertIsNone(c["wind"])

    def test_existing_mlb_schedule_accepts_only_pregame_native_identity(self):
        rows = mlb_schedule_rows({"dates":[{"games":[fixture_game(), fixture_game(gamePk=991, status={"abstractGameState":"Live"}),
                    fixture_game(gamePk=992, gameDate="2026-07-01T19:00:00Z")]}]}, BEFORE)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["fixture"]["venue_key"], "mlb:73")
        self.assertEqual(rows[0]["starters"][0]["status"], "probable")
        self.assertNotIn("roof", rows[0])

    def test_core_run_wires_early_attachment_and_isolates_network(self):
        # Execute the real core entrypoint only as far as selection, using mocks.
        code = ast.parse(Path(__file__).with_name("prophunter_core_1391.py").read_text())
        hook, run = [next(n for n in code.body if isinstance(n,ast.FunctionDef) and n.name==name)
                     for name in ("_attach_pregame_outdoor_context", "run")]
        p = make_prop()
        seen = []
        def stop_after_evidence(props, diagnostics):
            seen.append(props[0].features["pregame_outdoor_context"]["opposing_starter"]["player_id"])
            raise RuntimeError("stop before send / no data writes")
        def gather(_):
            env["_MLB_PREGAME_OBSERVATIONS"].append(record())
            return [p]
        env = {"os":os,"log":Mock(),"_MLB_PREGAME_OBSERVATIONS":[], "gather":gather, "analyse":stop_after_evidence,
               "PH_RUNTIME_VERSION":"test"}
        exec(compile(ast.fix_missing_locations(ast.Module(body=[hook,run],type_ignores=[])), "<entrypoint>", "exec"),env)
        with patch("prop_hunter_outdoor_runtime._timestamp", wraps=__import__("prop_hunter_outdoor_runtime")._timestamp), patch(
                "prop_hunter_outdoor_runtime.datetime", wraps=datetime) as fake:
            fake.now.return_value = NOW
            with self.assertRaisesRegex(RuntimeError, "stop before send"):
                env["run"](dry_run=True)
        self.assertEqual(seen, ["110"])


    def test_snapshot_hr_reuses_existing_mlb_source_once_and_dedupes_games(self):
        full = ast.parse(Path(__file__).with_name("prophunter_core_1391.py").read_text())
        funcs = [next(n for n in full.body if isinstance(n, ast.FunctionDef) and n.name == name)
                 for name in ("fetch_mlb_lineups", "_attach_pregame_outdoor_context")]
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return NOW
        feed = Mock()
        feed.get.return_value = {"dates":[{"games":[fixture_game(),fixture_game(),
            fixture_game(gamePk=124, gameDate="2026-07-01T22:00:00Z")]}]}
        feed.boxscore_data.return_value = {"home":{"batters":[620],
            "players":{"ID620":{"person":{"id":620,"fullName":"Exact Batter"}}}}, "away": {}}
        from datetime import timedelta
        env = {"os":os,"log":Mock(),"MLB_STATS":True,"statsapi":feed,"datetime":Clock,"timezone":timezone,
               "timedelta":timedelta,"_MLB_PREGAME_OBSERVATIONS":[],"_MLB_PREGAME_SCHEDULE_ATTEMPTED":False}
        exec(compile(ast.fix_missing_locations(ast.Module(body=funcs,type_ignores=[])), "<collector>", "exec"),env)
        p,q = make_prop(),make_prop(market="Batter Home Runs Alternate")
        with patch("prop_hunter_outdoor_runtime.datetime", wraps=datetime) as fake:
            fake.now.return_value = NOW
            env["_attach_pregame_outdoor_context"]([p,q])
            env["_attach_pregame_outdoor_context"]([p,q])
        self.assertEqual(feed.get.call_count,1)
        feed.boxscore_data.assert_called_once_with(994)
        self.assertEqual(p.features["pregame_outdoor_context"]["opposing_starter"]["player_id"],"110")
        self.assertEqual(q.features["pregame_outdoor_context"]["opposing_starter"]["player_id"],"110")
        self.assertIsNone(p.features["pregame_outdoor_context"]["wind"])


if __name__ == "__main__":
    main()
