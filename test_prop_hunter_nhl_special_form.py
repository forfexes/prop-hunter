"""Offline real NHL specialized form wrapper/core and snapshot sanitizer regression."""
import os
import re
import math
import logging
from pathlib import Path
from datetime import datetime, timezone
from typing import Any, Optional
from unittest.mock import patch

import prop_hunter_shared_utils as shared

ROOT = Path(__file__).parent

def source(name):
    return (ROOT / name).read_text()

def definition(text, name):
    start=text.index("def " + name + "(")
    end=text.find("\ndef ",start+1)
    return text[start:end if end >= 0 else len(text)]

def actual_scopes():
    # Load the real functions, not a simplified copy of their market or form
    # logic. Avoid running unrelated import-time builder/workflow wrappers.
    quote=source("prop_hunter_quote_guard.py")
    qns=dict(os=os,re=re,math=math,Any=Any,Optional=Optional)
    exec(compile(quote[:quote.index("# Install the expanded")],"<actual quote guard>","exec"),qns)
    core=source("prophunter_core_1391.py")
    ns=dict(os=os,re=re,math=math,datetime=datetime,timezone=timezone,
            log=logging.getLogger("offline NHL form test"),_GAMELOG_CACHE={},
            norm_name=shared.norm_name,_canonical_market=qns["canonical_market"],
            _prob_sane=qns["probability_sane"])
    exec(compile(definition(core,"_basket_binary_special") + "\n" +
                 definition(core,"enrich_gamelogs_fairprob"),"<actual core>","exec"),ns)
    ns["_enrich_gamelogs_fairprob_base"]=ns["enrich_gamelogs_fairprob"]
    runtime_src=source("prophunter.py")
    start=runtime_src.index("    def enrich_gamelogs_fairprob(")
    end=runtime_src.index("\nexcept Exception:pass",start)
    wrapper="\n".join(line[4:] if line.startswith("    ") else line
                      for line in runtime_src[start:end].splitlines())
    exec(compile(wrapper,"<actual runtime wrapper>","exec"),ns)
    return ns,qns

from types import SimpleNamespace
from datetime import date,timedelta
import unittest
def fixture(i):
    day=(date(2026,12,25)-timedelta(days=i)).isoformat()
    gid=f"202602{i+100:04d}"
    raw={"source_player_id":"8471234","gameId":int(gid),"gameDate":day,
         "teamAbbrev":"NYR","opponentAbbrev":"PHI","toi":"12:00","powerPlayPoints":0,
         "nhl_boxscore_blocks":{"source":f"https://api-web.nhle.com/v1/gamecenter/{gid}/boxscore",
             "game_id":gid,"game_date":day,"player_id":"8471234","team":"NYR","opponent":"PHI",
             "toi":"12:00","blocked_shots":3}}
    return dict(normalized_name="fixture player",player_name="Fixture Player",league="NHL",
                season="20262027",game_id=gid,source_game_id=gid,game_date=day,
                team="NYR",opponent="PHI",raw=raw,source="nhl_official_api",
                minutes=12.0,toi="12:00",blocked_shots=3.0,power_play_points=0.0,
                hockey_points=2 if i%2==0 else 0,blocks=None)
def pick(market, sport="NHL"):
    return SimpleNamespace(player="Fixture Player",market=market,sport=sport,point=.5,odds=2.0,
           direction="over",commence_time="2026-12-26T23:00:00+00:00",
           features={"fair_prob":.5,"official_nhl_player_id":"8471234"},enrichment="")
class Query:
    def __init__(self, rows, calls): self.rows=rows;self.calls=calls
    def select(self, cols):self.cols=cols;self.calls.append(cols);return self
    def in_(self,*a):return self
    def eq(self,*a):return self
    @property
    def not_(self):return self
    def is_(self,*a):return self
    def order(self,*a,**k):return self
    def limit(self,*a):return self
    def data(self):return [{k:r.get(k) for k in self.cols.split(",")} for r in self.rows]
class DB:
    def __init__(self,rows):self.rows=rows;self.calls=[]
    def table(self,name):assert name=="prop_hunter_player_gamelogs";return Query(self.rows,self.calls)
def run(rows, picks):
    db=DB(rows)
    runtime["_sb_read"]=lambda:db
    with patch.object(shared,"execute_budgeted_read",side_effect=lambda query,*args:query.data()), patch.object(shared,"log_local_payload_budget"):
        out=runtime["enrich_gamelogs_fairprob"](picks)
    assert len(db.calls)==1,db.calls
    return out,db.calls[0]
class Tests(unittest.TestCase):
    def setUp(self):
        global runtime,qns
        runtime,qns=actual_scopes()
    def test_actual_wrapper_core_blocks_and_ppp(self):
        out,cols=run([fixture(i) for i in range(16)],[pick("Power Play Points"),pick("Blocked Shots")])
        p,b=out
        self.assertEqual((p.market,b.market),("Power Play Points","Blocked Shots"))
        self.assertEqual((p.features["gamelog_l15_n"],p.features["gamelog_l15_hits"]),(15,0))
        self.assertEqual((b.features["gamelog_l15_n"],b.features["gamelog_l15_hits"]),(15,15))
        self.assertIn("power_play_points",cols.split(","))
        self.assertIn("blocked_shots",cols.split(","))
        self.assertEqual(p.features["recent_form"]["l15"]["avg"],0)
        self.assertEqual(b.features["recent_form"]["l15"]["avg"],3)
        self.assertEqual((p.odds,b.odds,p.point,b.point),(2.0,2.0,.5,.5))
    def test_missing_latest_game_cannot_use_16th_or_legacy(self):
        rows=[fixture(i) for i in range(16)]
        rows[0]["power_play_points"]=None
        p=pick("player_power_play_points")
        p.features.update(gamelog_l15_n=15,gamelog_l15_hits=14,gamelog_model_rate=.8,
                          monte_carlo_prob=.9,recent_form={"fake":1})
        out,_=run(rows,[p]);f=out[0].features
        self.assertEqual(f["gamelog_l15_n"],14)
        self.assertTrue(f["gamelog_prob_rejected"])
        self.assertNotIn("gamelog_l15_hits",f)
        self.assertNotIn("recent_form",f)
        self.assertNotIn("monte_carlo_prob",f)
    def test_native_identity_and_duplicate_fail_closed(self):
        for mutation in ("missing_id","different_id","duplicate_game","receipt_conflict","wrong_source","wrong_toi"):
            rows=[fixture(i) for i in range(16)]
            if mutation=="missing_id": rows[0]["raw"].pop("source_player_id")
            elif mutation=="different_id": rows[0]["raw"]["source_player_id"]="8471235"
            elif mutation=="duplicate_game": rows[1]=dict(rows[0])
            elif mutation=="receipt_conflict": rows[0]["raw"]["nhl_boxscore_blocks"]["blocked_shots"]=4
            elif mutation=="wrong_source": rows[0]["source"]="legacy"
            elif mutation=="wrong_toi": rows[0]["raw"]["nhl_boxscore_blocks"]["toi"]="12:01"
            with self.subTest(mutation=mutation):
                out,_=run(rows,[pick("blocked_shots")])
                self.assertTrue(out[0].features["gamelog_prob_rejected"])
                self.assertLess(out[0].features["gamelog_l15_n"],15)
    def test_unavailable_read_client_drops_stale_special_form(self):
        p=pick("Power Play Points")
        p.features.update(gamelog_l15_n=15,gamelog_l15_hits=14,gamelog_model_rate=.8,
                          monte_carlo_prob=.9,recent_form={"stale":1})
        runtime["_sb_read"]=lambda:None
        out=runtime["enrich_gamelogs_fairprob"]([p])[0]
        self.assertTrue(out.features["gamelog_prob_rejected"])
        for key in ("gamelog_l15_n","gamelog_l15_hits","monte_carlo_prob","recent_form","fair_prob"):
            self.assertNotIn(key,out.features)
    def test_quote_identity_required(self):
        p=pick("Blocked Shots")
        p.features.pop("official_nhl_player_id")
        out,_=run([fixture(i) for i in range(16)],[p])
        self.assertEqual(out[0].features["gamelog_l15_n"],0)
        self.assertTrue(out[0].features["gamelog_prob_rejected"])
        self.assertNotIn("gamelog_l15_hits",out[0].features)
    def test_non_target_and_period_unchanged(self):
        ordinary,cols=run([fixture(i) for i in range(16)],[pick("Points","NHL")])
        self.assertEqual(ordinary[0].features["gamelog_l15_hits"],8)
        self.assertEqual(ordinary[0].features["gamelog_l15_n"],15)
        nba=[dict(fixture(i),league="NBA",blocks=2.0) for i in range(16)]
        nba_out,nba_cols=run(nba,[pick("Blocks","NBA")])
        self.assertEqual(nba_out[0].features["gamelog_l15_hits"],15)
        self.assertEqual(nba_out[0].features["gamelog_l15_n"],15)
        self.assertNotIn("blocked_shots",nba_cols.split(","))
        self.assertNotIn("blocked_shots",cols.split(","))
        self.assertNotIn("power_play_points",cols.split(","))
        self.assertEqual(qns["canonical_market"]("Power Play Points"),"points")
        self.assertEqual(qns["canonical_market"]("Power Play Points 1st period"),"unsupported_period")
        from prop_hunter_nhl_stat_preview import nhl_exact_form_market
        self.assertEqual(nhl_exact_form_market("Blocked Shots Over 0.5"),"blocked_shots")
        self.assertIsNone(nhl_exact_form_market("Power Play Points 1st period"))
        self.assertEqual(qns["canonical_market"]("Points"),"points")
    def test_actual_sanitizer_does_not_rekey_snapshot(self):
        def row(market, original=None,sport="NHL"):
            return {"sport":sport,"player_name":"Fixture Player","market_key":market,
                    "market":market,"direction":"over","line":1.5,"odds_decimal":2.1,
                    "bookmaker":"synthetic","source":"synthetic","source_event_id":"native-event",
                    "raw":{"market_name":original or market},"home_team":"Fixture A","away_team":"Fixture B"}
        sanitize=qns["sanitize_row"]
        self.assertIsNone(sanitize(row("power_play_points","Power Play Points")))
        self.assertIsNone(sanitize(row("points","Power Play Points")))
        self.assertIsNone(sanitize(row("blocks","Blocked Shots")))
        self.assertIsNone(sanitize(row("blocked_shots","Power Play Points")))
        self.assertIsNone(sanitize(row("power_play_points","Blocked Shots")))
        self.assertIsNone(sanitize(row("Power Play Points 1st period")))
        for entry in (row("blocked_shots","Blocked Shots"),
                      row("player_blocked_shots","Blocked Shots"),
                      row("player_blocked_shots_alternate","Blocked Shots"),
                      row("player_blocked_shots_alternate","player_blocked_shots_alternate"),
                      row("points","Points"),row("blocks","Blocks","NBA")):
            result=sanitize(entry)
            self.assertIsNotNone(result)
            self.assertEqual(result,entry)
            for k in ("market_key","source","source_event_id","odds_decimal","bookmaker","raw","direction","line"):
                self.assertEqual(result[k],entry[k])


if __name__=="__main__":
    unittest.main()
