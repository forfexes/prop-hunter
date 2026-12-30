"""Offline exact producer and retained-result safety (no DB, provider, Telegram)."""
import sys
import types
import unittest
from unittest.mock import patch

import prop_hunter_results_nfl as producer
import prop_hunter_settler as settler
import prophunter_results as reporter

NAME = "Test Player"
GAME = "2024_08_MIA_BUF"

class Frame:
    def __init__(self, rows): self.rows = rows
    def iterrows(self): return enumerate(self.rows)

def weekly(**fields):
    row = dict(season=2024,week=8,game_id=GAME,team="BUF",opponent_team="MIA",
               player_display_name=NAME,player_id="00-0123456",season_type="REG",
               gameday="2024-10-27", **fields)
    nfl = types.ModuleType("nflreadpy")
    nfl.load_player_stats = lambda **kw: Frame([row])
    nfl.load_schedules = lambda **kw: Frame([dict(season=2024,week=8,away_team="MIA",home_team="BUF",
              game_id=GAME,gameday="2024-10-27",game_type="REG",away_score=20,home_score=21)])
    with patch.dict(sys.modules, {"nflreadpy":nfl}):
        return producer.nflreadpy_weekly([2024],[NAME])[0]

def result(market, **extra):
    pick = dict(league="NFL",player=NAME,market=market,line=0.5,side="over",
                date="2024-10-27",event_id="native-synthetic",dedup_key="synthetic-key",**extra)
    return {"pick_raw":pick,"market":market,"result":"win","actual_value":2,
            "game_id":GAME,"result_raw":{"league":"NFL","game_id":GAME,"interceptions":2,
                                      "raw":{"interceptions":2}}}

class InterceptionTests(unittest.TestCase):
    def test_explicit_passing_counts_only_with_opportunity(self):
        for value in (0,2,2.0,"2"):
            r=weekly(passing_interceptions=value,attempts=5,interceptions=99,def_interceptions=9)
            self.assertEqual(r["interceptions"],int(value))
            self.assertEqual(r["raw"]["interceptions"],99)
            self.assertEqual(r["raw"]["passing_interceptions"],value)
        self.assertEqual(weekly(passing_interceptions=0,passing_attempts=5)["interceptions"],0)

    def test_no_ambiguous_or_invalid_or_no_attempt_measurement(self):
        for fields in ({"interceptions":2,"attempts":5},{"def_interceptions":2,"attempts":5},
                       {"passing_interceptions":0},{"passing_interceptions":2},
                       {"passing_interceptions":0,"attempts":0},{"passing_interceptions":2,"attempts":1},
                       {"passing_interceptions":0,"attempts":4,"passing_attempts":5},
                       {"passing_interceptions":0,"attempts":True},
                       {"passing_interceptions":0,"attempts":"--"},
                       {"passing_interceptions":1.5,"attempts":5},
                       {"passing_interceptions":True,"attempts":5},
                       {"passing_interceptions":float("inf"),"attempts":5}):
            with self.subTest(fields=fields): self.assertIsNone(weekly(**fields)["interceptions"])

    def test_no_market_activation_or_direct_column_reuse(self):
        row={"league":"NFL","source":"nflreadpy","interceptions":2,
             "passing_interceptions":2,"points":8,"raw":{"passing_interceptions":2,"attempts":7}}
        for label in ("interceptions","defensive interceptions","passing_interceptions",
                      "Player Interceptions Thrown","interceptions and passing touchdowns",
                      "passing_interceptions and points"):
            with self.subTest(label=label):
                self.assertIsNone(settler.detect_stat(label))
                self.assertIsNone(settler.stat_value(row,label))
        self.assertEqual(settler.detect_stat("passing yards"),"passing_yards")
        self.assertEqual(settler.stat_value({"league":"NBA","points":8},"points"),8)

    def test_retained_interception_records_not_adopted_by_legacy_reporter(self):
        for label in ("interceptions","defensive interceptions","passing_interceptions",
                      "Interceptions Thrown","total interceptions thrown by the player including overtime"):
            with self.subTest(label=label):
                row=result(label)
                pick=row["pick_raw"]
                dedup,sigs=reporter._index_results([row])
                self.assertEqual((dedup,sigs),({},{}))
                # Manually supplied stale indexes cannot bypass the pick guard.
                stale_d={(pick["dedup_key"],pick["date"],pick["event_id"]):row}
                stale_s={(reporter._signature(pick),pick["date"],pick["event_id"]):row}
                self.assertIsNone(reporter._match_result(pick,stale_d,stale_s))
                self.assertIsNone(reporter._match_actual_stat(pick,stale_s))
                self.assertEqual(reporter._combo_leg_result(pick,stale_d,stale_s,strict_fixture=False),(None,""))

    def test_cached_decisive_interception_not_recertified(self):
        for market, expected in (("interceptions", None), ("passing yards", True)):
            leg=dict(league="NFL",player=NAME,market=market,line=0.5,side="over",
                     date="2024-10-27",event_id="native-synthetic",result="loss",actual_value=0)
            combo=dict(type="builder",result="loss",profit=None,stake=1,date=leg["date"],
                       settlement_decisive_leg={"player":NAME,"market":market,"actual_value":0,
                         "fixture":[leg["date"],leg["event_id"]],"result_id":"synthetic-result",
                         "official_game_id":GAME,"side":"over","line":0.5})
            self.assertIs(reporter._settle_proven_losing_accumulator(combo,[leg],{},{},None),expected)
            self.assertEqual(combo["profit"],None if expected is None else -1.0)

    def test_contradicting_original_alias_and_unrelated_unchanged(self):
        for row in (result("passing yards",source_market="interceptions"),
                    result("passing yards",raw={"original_market":"defensive interceptions"}),
                    {**result("passing yards"),"stat_key":"interceptions"}):
            self.assertEqual(reporter._index_results([row]),({},{}))
        ordinary=result("passing yards")
        dedup,sigs=reporter._index_results([ordinary])
        self.assertEqual(reporter._match_result(ordinary["pick_raw"],dedup,sigs),ordinary)

if __name__=="__main__":
    unittest.main()
