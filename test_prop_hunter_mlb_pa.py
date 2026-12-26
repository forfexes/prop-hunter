"""Offline actual MLB PA producer, settlement and L15 regression. No network/DB."""
import ast
import logging
import os
import re
import unittest
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import prop_hunter_results_mlb as R
import prop_hunter_settler as S
import prop_hunter_mlb_pa as P
import prophunter_results as PR

# All actual producer/settler entrypoints in this module are executed with canned data.
# Catch an omitted HTTP mock before it can touch a provider or database.
_HTTP_GUARD = patch("requests.adapters.HTTPAdapter.send", side_effect=AssertionError("offline MLB test — HTTP forbidden"))

def setUpModule():
    _HTTP_GUARD.start()

def tearDownModule():
    _HTTP_GUARD.stop()

def row(i=0, pa=4, hits=0):
    day = (date(2026,10,27)-timedelta(days=i)).isoformat()
    split = dict(date=day, game={"gamePk":849803-i}, player={"id":656775},
        team={"abbreviation":"TB"}, opponent={"abbreviation":"MIL"},
        stat=dict(plateAppearances=pa,hits=hits,homeRuns=0,totalBases=hits,rbi=0,
                  doubles=0,triples=0,strikeOuts=0,baseOnBalls=0,runs=1,stolenBases=1))
    return R.parse_hitting("Test Player",split,"2026")

class Query:
    def __init__(self, rows): self.rows=rows; self.not_=self
    def table(self,*args): return self
    def select(self,*args): return self
    def in_(self,*args): return self
    def eq(self,*args): return self
    def is_(self,*args): return self
    def order(self,*args,**kw): return self
    def limit(self,*args): return self
    def execute(self): return SimpleNamespace(data=self.rows)

def harness(rows):
    source=Path(__file__).with_name("prophunter_core_1391.py").read_text()
    names={"enrich_gamelogs_fairprob","_basket_binary_special","_binary_history_identity","_basket_binary_yes_metrics",
           "fetch_mlb_player_gamelogs","compute_player_features","player_ml_probability"}
    functions=[n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name in names]
    ns=dict(_sb_read=lambda:Query(rows),norm_name=str.lower,datetime=datetime,timezone=timezone,os=os,re=re,
            _GAMELOG_CACHE={},_PLAYER_STATS_CACHE={},log=logging.getLogger(__name__),edge_pct=lambda p,o:p-1/o)
    exec(compile(ast.Module(body=functions,type_ignores=[]),"core","exec"),ns)
    return ns

def l15(rows):
    p=SimpleNamespace(player="Test Player",sport="MLB",market="Hits",point=0.5,direction="over",odds=2.0,
                      commence_time=datetime(2026,10,28,tzinfo=timezone.utc),features={},enrichment="")
    harness(rows)["enrich_gamelogs_fairprob"]([p])
    return p.features

class MLBPA(unittest.TestCase):
    def test_producer_explicit_unknown_zero_positive(self):
        for pa in (0,4,None,"0%",True):
            r=row(pa=pa)
            self.assertEqual(r["pa"],P.count(pa))
        self.assertEqual(P.evidence(row(pa=0)),("656775","849803",0))
    def test_batting_results_positive_pa_and_true_zero_hits(self):
        self.assertEqual(S.stat_value(row(pa=4,hits=0),"hits"),0)
        self.assertEqual(S.result_for_value(S.stat_value(row(pa=4,hits=0),"hits"),.5,"over"),"loss")
        self.assertEqual(S.stat_value(row(pa=1,hits=1),"hits"),1)
        self.assertEqual(S.stat_value(row(pa=4,hits=0),"hits_runs_rbis"),1)
    def test_unknown_and_no_opportunity_not_graded_even_under(self):
        for pa in (0,None,"0%",True):
            r=row(pa=pa)
            for stat in P.PA_STATS:
                self.assertIsNone(S.stat_value(r,stat))
                self.assertEqual(S.result_for_value(S.stat_value(r,stat),.5,"under"),"no_result")
            self.assertEqual(S.stat_value(r,"runs"),1)
            self.assertEqual(S.stat_value(r,"stolen_bases"),1)
        self.assertEqual(S.stat_value({"league":"MLB","pitcher_strikeouts":4},"pitcher_strikeouts"),4)
    def test_conflicts_missing_ids_and_untrusted_sources(self):
        for update in ({"pa":0},{"game_id":"849804"},{"source":"unverified"},{"hits":2}):
            r=row();r.update(update)
            self.assertIsNone(S.stat_value(r,"hits"))
        r=row();r["raw"]["split"].pop("player");self.assertIsNone(P.evidence(r))
    def test_l15_proven_no_opportunity_skips_but_unknown_consumes(self):
        rows=[row(i,hits=i%2) for i in range(16)]
        self.assertEqual(l15(rows)["gamelog_l15_n"],15)
        self.assertEqual(l15(rows)["gamelog_l15_hits"],7)
        rows[0]=row(0,pa=0)
        self.assertEqual(l15(rows)["gamelog_l15_n"],15)
        self.assertEqual(l15(rows)["gamelog_l15_hits"],8)
        rows[0]=row(0,pa=None)
        f=l15(rows)
        self.assertEqual(f["gamelog_l15_n"],14)
        self.assertTrue(f["gamelog_prob_rejected"])
        self.assertNotIn("gamelog_l15_hits",f)
    def test_l15_same_game_and_conflicting_identity(self):
        rows=[row(i) for i in range(16)]
        self.assertEqual(l15([rows[0],*rows])["gamelog_l15_n"],15)
        conflict=row(0,pa=4,hits=1)
        self.assertEqual(l15([conflict,*rows])["gamelog_l15_n"],14)
        rows[0]["raw"]["split"]["player"]["id"]=999
        self.assertEqual(l15(rows)["gamelog_l15_n"],0)
    def test_backfill_actual_producer(self):
        source=Path(__file__).with_name("prop_hunter_backfill_365.py").read_text()
        func=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=="mlb")
        g={"gamePk":849803,"status":{"abstractGameState":"Final"}}
        player={"person":{"id":656775,"fullName":"Test Player"},"stats":{"batting":{"plateAppearances":0,"hits":0,"runs":1}}}
        schedule={"dates":[{"date":"2026-10-27","games":[g]}]}
        box={"teams":{"home":{"team":{"abbreviation":"TB"},"players":{"ID656775":player}}}}
        out=[]
        ns=dict(http_json=lambda url,**kw:box if "boxscore" in url else schedule,flush=lambda rows:out.extend(rows),
                CUTOFF=date(2026,1,1),datetime=datetime,timezone=timezone,BATCH=100,DAYS=365,log=lambda *a:None,
                norm_name=str.lower,to_float=lambda x:float(x) if x is not None else None)
        exec(compile(ast.Module(body=[func],type_ignores=[]),"backfill","exec"),ns)
        ns["mlb"]()
        self.assertEqual(out[0]["pa"],0)
        self.assertEqual(P.evidence(out[0]),("656775","849803",0))
        self.assertIsNone(S.stat_value(out[0],"hits"))
        self.assertEqual(S.stat_value(out[0],"runs"),1)
        player["stats"]["batting"]["plateAppearances"]=3
        out.clear();ns["mlb"]();self.assertEqual(S.stat_value(out[0],"hits"),0)
    def test_legacy_reporter_does_not_adopt_false_batting_outcomes(self):
        def rr(gl, status="loss", actual=0, market="Hits"):
            return dict(result=status, actual_value=actual, game_id="849803", result_raw=gl,
                        pick_raw={"player":"Test Player","league":"MLB","market":market,
                                  "line":0.5,"direction":"over","date":"2026-10-27",
                                  "game_id":"849803","dedup_key":"t"})
        good=rr(row())
        self.assertTrue(PR._mlb_pa_result_still_proven(good))
        self.assertEqual(tuple(map(len,PR._index_results([good]))),(1,1))
        for bad in (rr(row(pa=0)),rr(row(pa=None)),rr(row(pa="0%")),rr(row(hits=1)),
                    rr(row(),status="win"),rr(row(),actual=1)):
            snapshot=repr(bad)
            self.assertEqual(tuple(map(len,PR._index_results([bad]))),(0,0))
            self.assertEqual(repr(bad),snapshot)
        for market in ("Runs","Stolen Bases","Pitcher Strikeouts"):
            self.assertTrue(PR._mlb_pa_result_still_proven(rr(row(pa=0),market=market)))
    def test_direct_producer_keeps_explicit_pa_and_missing_stats(self):
        ns=harness([])
        split={"date":"2026-10-27","game":{"gamePk":849803},"stat":{"plateAppearances":0,"hits":0}}
        fake=SimpleNamespace(lookup_player=lambda name:[{"id":656775,"fullName":"Test Player"}],
                             player_stat_data=lambda *a,**kw:{"stats":[{"splits":[split]}]})
        with patch.dict(sys.modules,{"statsapi":fake}):
            out=ns["fetch_mlb_player_gamelogs"]("Test Player")
        self.assertEqual(out[0]["pa"],0)
        self.assertEqual(out[0]["hits"],0)
        self.assertIsNone(out[0]["hr"])
        self.assertEqual(out[0]["game_id"],"849803")
    def test_direct_fallback_no_unknown_or_zero_as_loss(self):
        ns=harness([])
        rows=[dict(date=(date(2026,10,27)-timedelta(days=i)).isoformat(),game_id=str(849803-i),pa=4,hits=1)
              for i in range(16)]
        ns["fetch_mlb_player_gamelogs"]=lambda *a:rows
        ns["_get_sb"]=lambda:None
        self.assertIsNotNone(ns["player_ml_probability"]("Test Player","MLB","hits",.5))
        rows[0]["pa"]=0
        self.assertIsNotNone(ns["player_ml_probability"]("Test Player","MLB","hits",.5))
        rows[0]["pa"]=None
        self.assertIsNone(ns["player_ml_probability"]("Test Player","MLB","hits",.5))


class MLBPitcherOuts(unittest.TestCase):
    @staticmethod
    def split(innings="5.2", **cells):
        return dict(date="2026-10-27", game={"gamePk":849803},
                    player={"id":656775}, team={"abbreviation":"TB"},
                    opponent={"abbreviation":"MIL"},
                    stat=dict(inningsPitched=innings, battersFaced=20, **cells))

    def test_actual_current_and_historical_producers_same_seventeen_outs(self):
        import hashlib
        import json
        split=self.split(outs=17)
        current=R.parse_pitching("Test Player",split,"2026")
        self.assertEqual(current["pitcher_innings"],5.2)
        source=Path(__file__).with_name("prop_hunter_history_scraper.py").read_text()
        funcs=[n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef)
               and n.name in {"parse_pitching","innings_to_float"}]
        ns=dict(hashlib=hashlib,json=json,norm_name=str.lower,to_num=lambda x:float(x) if x is not None else None)
        exec(compile(ast.Module(body=funcs,type_ignores=[]),"history","exec"),ns)
        legacy=ns["parse_pitching"]("Test Player",split,"2026")
        self.assertAlmostEqual(legacy["pitcher_innings"],5+2/3)
        for gl in (current,legacy):
            self.assertEqual(S.stat_value(gl,"pitcher_outs"),17)
            self.assertEqual(S.result_for_value(S.stat_value(gl,"pitcher_outs"),16.5,"over"),"win")

    def test_real_zero_and_invalid_or_conflicting_innings(self):
        for raw, expected in (("0.0",0),("3.0",9),("5.1",16),("5.2",17),("7",21)):
            with self.subTest(raw=raw):
                # Both known-source producer representations agree for a valid appearance.
                gl=R.parse_pitching("Test Player",self.split(raw),"2026")
                self.assertEqual(S.stat_value(gl,"pitcher_outs"),expected)
        for invalid in (None,True,"5.3","5.9","-1","5.22","nan","Infinity"):
            gl=R.parse_pitching("Test Player",self.split(invalid),"2026")
            self.assertIsNone(S.stat_value(gl,"pitcher_outs"))
        for updates in ({"pitcher_innings":5.1},{"pitcher_outs":16},{"game_id":"9999"},
                        {"source":"other"},{"game_date":"2026-10-28"},{"did_not_play":True}):
            gl=R.parse_pitching("Test Player",self.split(),"2026")
            gl.update(updates)
            self.assertIsNone(S.stat_value(gl,"pitcher_outs"))
        split=self.split("0.0")
        split["stat"].pop("battersFaced")
        self.assertIsNone(S.stat_value(R.parse_pitching("Test Player",split,"2026"),"pitcher_outs"))
        split=self.split("5.2",outs=16)
        self.assertIsNone(S.stat_value(R.parse_pitching("Test Player",split,"2026"),"pitcher_outs"))

    def test_two_way_raw_identity_and_duplicate_conflict(self):
        r=R.parse_pitching("Test Player",self.split(),"2026")
        hit=row()
        merged=R.merge_rows([hit,r])[0]
        self.assertEqual(S.stat_value(merged,"pitcher_outs"),17)
        merged["raw"]["pitching"]["official_player_id"]=999
        self.assertIsNone(S.stat_value(merged,"pitcher_outs"))
        # Contradictory duplicate pitching wrappers cannot override evidence.
        r=R.parse_pitching("Test Player",self.split(),"2026")
        r["raw"]["pitching"]=R.parse_pitching("Test Player",self.split("5.1"),"2026")["raw"]
        self.assertIsNone(S.stat_value(r,"pitcher_outs"))

    def test_native_id_required_and_all_raw_aliases_agree(self):
        r=R.parse_pitching("Test Player",self.split(),"2026")
        split=r["raw"]["split"]
        split.pop("player")
        self.assertIsNone(S.stat_value(r,"pitcher_outs"))
        r["raw"]["official_player_id"]=656775
        self.assertEqual(S.stat_value(r,"pitcher_outs"),17)
        r["player_id"]=123
        self.assertIsNone(S.stat_value(r,"pitcher_outs"))

        r=R.parse_pitching("Test Player",self.split(),"2026")
        other=R.parse_pitching("Test Player",self.split(),"2026")["raw"]
        other["split"]["player"]["id"]=123
        r["raw"]["pitching"]=other
        self.assertIsNone(S.stat_value(r,"pitcher_outs"))
        r["raw"].pop("pitching")
        r["raw"]["split"]["game"]["id"]=9999
        self.assertIsNone(S.stat_value(r,"pitcher_outs"))
        r["raw"]["split"]["game"]["id"]=849803
        self.assertEqual(S.stat_value(r,"pitcher_outs"),17)
        r["raw"]["split"]["date"]="2026-10-27invalid"
        self.assertIsNone(S.stat_value(r,"pitcher_outs"))
        r["raw"]["split"]["date"]="2026-10-27"
        r["game_date"]="2026-10-27invalid"
        self.assertIsNone(S.stat_value(r,"pitcher_outs"))

    def test_actual_boxscore_backfill_native_notation(self):
        source=Path(__file__).with_name("prop_hunter_backfill_365.py").read_text()
        func=next(n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name=="mlb")
        player={"person":{"id":656775,"fullName":"Test Player"},"stats":{"pitching":{"inningsPitched":"5.2"}}}
        schedule={"dates":[{"date":"2026-10-27","games":[{"gamePk":849803,"status":{"abstractGameState":"Final"}}]}]}
        box={"teams":{"home":{"team":{"abbreviation":"TB"},"players":{"ID656775":player}}}}
        out=[]
        ns=dict(http_json=lambda url,**kw:box if "boxscore" in url else schedule,flush=lambda rows:out.extend(rows),
                CUTOFF=date(2026,1,1),datetime=datetime,timezone=timezone,BATCH=100,DAYS=365,log=lambda *a:None,
                norm_name=str.lower,to_float=lambda x:float(x) if x is not None else None)
        exec(compile(ast.Module(body=[func],type_ignores=[]),"backfill","exec"),ns)
        ns["mlb"]()
        self.assertEqual(S.stat_value(out[0],"pitcher_outs"),17)
        for innings in (0,5.6667,5.9):
            out[0]["pitcher_innings"]=innings
            self.assertIsNone(S.stat_value(out[0],"pitcher_outs"))

    def test_stale_wrong_outs_not_adopted_by_actual_reporter(self):
        gl=R.parse_pitching("Test Player",self.split(),"2026")
        gl["pitcher_innings"]=5+2/3
        def result(actual,status):
            return dict(result=status,actual_value=actual,game_id="849803",result_raw=gl,
                pick_raw=dict(player="Test Player",league="MLB",market="Pitcher Outs Recorded",
                              line=16.5,direction="over",date="2026-10-27",
                              game_id="849803",dedup_key="t"))
        good=result(17,"win")
        self.assertTrue(PR._mlb_pa_result_still_proven(good))
        self.assertEqual(tuple(map(len,PR._index_results([good]))),(1,1))
        for stale in (result(15,"loss"),result(17,"loss")):
            self.assertFalse(PR._mlb_pa_result_still_proven(stale))
            self.assertEqual(tuple(map(len,PR._index_results([stale]))),(0,0))

if __name__=="__main__":
    unittest.main()
