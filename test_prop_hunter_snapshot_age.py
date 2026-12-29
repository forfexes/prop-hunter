"""Offline exact source receipt age tests through actual snapshot and cache readers."""
import ast
import copy
import datetime as dt
import os
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

import prop_hunter_combo_prices as P

ROOT=Path(__file__).resolve().parent
class Clock(dt.datetime):
    @classmethod
    def now(cls,tz=None):
        v=cls(2026,1,10,12,tzinfo=dt.timezone.utc)
        return v.astimezone(tz) if tz else v.replace(tzinfo=None)
NOW=Clock.now(dt.timezone.utc)
START=(NOW+dt.timedelta(hours=1)).isoformat()
def observed(hours):
    return (NOW-dt.timedelta(hours=hours)).isoformat()
def direct(hours,price=1.9,player="Player One",side="over"):
    r=dict(source="fanduel_direct",bookmaker="fanduel",sport="NBA",league="NBA",
           source_event_id="native-fixture",home_team="Home Hawks",away_team="Away Wolves",
           player_name=player,market="points",market_key="points",direction=side,line=12.5,
           odds_decimal=price,commence_time=START,created_at=NOW.isoformat(),raw={})
    return P.mark_direct_snapshot_quote(r,observed(hours))
def linefeed(hours,price=1.9):
    return dict(direct(hours,price),source="22bet_linefeed",bookmaker="22bet",
                odds_observed=True,raw={"player_id":77},snapshot_ts=observed(hours))
def module_functions(name,wanted,ns):
    src=ast.parse((ROOT/name).read_text())
    functions=[x for x in src.body if isinstance(x,ast.FunctionDef) and x.name in wanted]
    annotations=ast.parse("from __future__ import annotations").body
    exec(compile(ast.Module(annotations+functions,[]),name,"exec"),ns)
    return ns

class Query:
    def __init__(self,rows):self.rows=rows
    def __getattr__(self,name):return lambda *a,**kw:self
    def execute(self):return types.SimpleNamespace(data=copy.deepcopy(self.rows))

def snapshot_reader(rows):
    runtime=types.ModuleType("prop_hunter_shared_utils")
    runtime.snapshot_supabase_client=lambda:Query(rows)
    ns=dict(datetime=Clock,timezone=dt.timezone,timedelta=dt.timedelta,os=os,
            Prop=types.SimpleNamespace,log=types.SimpleNamespace(info=lambda *a:None,warning=lambda *a:None))
    with patch.dict(sys.modules,{"prop_hunter_shared_utils":runtime}),patch.dict(os.environ,{"PH_SNAPSHOT_LOOKBACK_HOURS":"18"}):
        module_functions("prophunter.py",{"fetch_snapshot_props","_snapshot_market_key","_snapshot_event_key"},ns)
        return ns["fetch_snapshot_props"]("NBA")

class QuoteAge(unittest.TestCase):
    def test_receipt_age_not_db_or_saved_clock(self):
        for make in (direct,linefeed):
            for age in (0,11.9,12):
                r=make(age);r["cache_fallback"]=True
                self.assertEqual(P.verified_snapshot_observation(r,NOW),observed(age))
                r["created_at"]=NOW.isoformat()
                self.assertEqual(P.verified_snapshot_observation(r,NOW),observed(age))
            for age in (-0.1,12.0001,18):
                self.assertIsNone(P.verified_snapshot_observation(make(age),NOW))
        r=direct(1);r["raw"]={}
        self.assertIsNone(P.verified_snapshot_observation(r,NOW))
        r=direct(1);r["odds_decimal"]=2.9
        self.assertIsNone(P.verified_snapshot_observation(r,NOW))
        r=direct(1);r["odds_observed"]=False
        self.assertIsNone(P.verified_snapshot_observation(r,NOW))
    def test_snapshot_reader_discards_bad_prices_before_consensus_and_best(self):
        fresh=direct(1,1.88); fresh["raw"]["consensus"]={"fair_prob":0.01,"source_count":99}
        older=direct(12,1.72,player="Player Two");older["cache_fallback"]=True
        stale=direct(18,3.8)
        unknown=dict(direct(1,4.0),raw={},snapshot_ts=None)
        future=direct(-0.01,4.2)
        invalid=dict(direct(1,4.3),odds_observed=False)
        under=direct(1,1.9,side="under")
        props=snapshot_reader([stale,unknown,future,invalid,fresh,older,under])
        by={(p.player,p.direction):p for p in props}
        self.assertEqual(set(by),{("Player One","over"),("Player One","under"),("Player Two","over")})
        p=by["Player One","over"];self.assertEqual(p.odds,1.88)
        self.assertEqual(p.features["quote_observed_at"],observed(1))
        self.assertEqual(p.features["consensus_sources"],1)
        self.assertNotEqual(p.features.get("fair_prob"),0.01)
        p=by["Player Two","over"]
        self.assertEqual(p.features["quote_observed_at"],observed(12))
        self.assertTrue(p.features["cache_fallback"])
    def test_cached_source_original_age_and_no_mutation(self):
        stale=direct(18,3.0);good=direct(11.9);unknown=dict(direct(1),raw={})
        payload={"saved_at":NOW.isoformat(),"rows":[stale,good,unknown]}
        ns=dict(datetime=Clock,timezone=dt.timezone,safe_json_load=lambda *a:payload,_cache_path=lambda *a:None)
        module_functions("prop_hunter_source_orchestrator_core_1392.py",{"_read_cache"},ns)
        out=ns["_read_cache"]("mock",30)
        self.assertEqual(len(out),1)
        self.assertEqual(out[0]["snapshot_ts"],observed(11.9))
        self.assertEqual(out[0]["cache_age_hours"],11.9)
        self.assertTrue(out[0]["cache_fallback"])
        self.assertNotIn("cache_fallback",good)
        self.assertEqual(ns["_read_cache"]("mock",8),[])
        payload["saved_at"]=(NOW+dt.timedelta(minutes=5)).isoformat()
        self.assertEqual(ns["_read_cache"]("mock",30),[])
    def test_collector_partition_context_never_displaces_receipted_row(self):
        ns=dict(hash_key=lambda *a:repr(a))
        module_functions("prop_hunter_source_orchestrator.py",{"_snapshot_consensus_partition","_row_key"},ns)
        good=direct(1,1.9);good["snapshot_id"]="same";good["raw"]["consensus"]={"fair_prob":0.01}
        bad=dict(direct(18,1.9),snapshot_id="same")
        unknown=dict(direct(1,4.0),raw={"consensus":{"fair_prob":0.99}},snapshot_ts=None,snapshot_id="unknown")
        ranked,context=ns["_snapshot_consensus_partition"]([good,bad,unknown],NOW)
        self.assertEqual(len(ranked),1);self.assertEqual(ranked[0]["snapshot_ts"],observed(1))
        self.assertEqual(len(context),1);self.assertEqual(context[0]["snapshot_id"],"unknown")
        self.assertNotIn("consensus",ranked[0]["raw"]);self.assertNotIn("consensus",context[0]["raw"])
        self.assertIn("consensus",good["raw"]);self.assertIn("consensus",unknown["raw"])
    def test_forced_cache_envelope_cannot_extend_past_twelve_hours(self):
        payload={"timestamp":NOW.timestamp()-13*3600,"ttl":86400,"odds":{"event":{}}}
        ns=dict(os=types.SimpleNamespace(path=types.SimpleNamespace(exists=lambda *a:True)),
                json=types.SimpleNamespace(load=lambda *a:payload),
                time=types.SimpleNamespace(time=lambda:NOW.timestamp()),CACHE_FILE="fake",CACHE_TTL=21600,
                open=lambda *a:None,log=types.SimpleNamespace(info=lambda *a:None,warning=lambda *a:None))
        module_functions("prophunter_core_1391.py",{"load_cache"},ns)
        self.assertEqual(ns["load_cache"](force_stale=True),{})
        payload["timestamp"]=NOW.timestamp()-11*3600
        self.assertEqual(ns["load_cache"](force_stale=True),payload["odds"])
    def test_formula_still_rejects_cache_and_older_than_two_hours(self):
        def leg(name,h,cached=False):
            return dict(player=name,sport="NBA",market="points",direction="over",point=12.5,odds=1.9,
                        game="Away Wolves @ Home Hawks",bookmaker="fanduel",commence_time=START,event_id="native-fixture",
                        features={"odds_observed":True,"bookmaker":"fanduel","source":"fanduel_direct",
                                  "quote_observed_at":observed(h),"cache_fallback":cached})
        obj=dict(type="betbuilder",leg_details=[leg("Player One",1),leg("Player Two",1)])
        self.assertIsNotNone(P.current_formula_quote(obj,NOW))
        obj["leg_details"][0]=leg("Player One",1,True)
        self.assertIsNone(P.current_formula_quote(obj,NOW))
        obj["leg_details"][0]=leg("Player One",3)
        self.assertIsNone(P.current_formula_quote(obj,NOW))
    def test_cached_odds_api_payload_and_actual_extractor(self):
        mk=lambda h,p,**kw:dict(key="player_points",last_update=observed(h),outcomes=[
            {"description":"Player One","name":"Over","point":12.5,"price":p}],**kw)
        payload=dict(id="f",home_team="Home Hawks",away_team="Away Wolves",commence_time=START,
                     bookmakers=[dict(key="fanduel",markets=[mk(18,4.0),mk(12,1.9),mk(-.01,4.2),dict(mk(1,4.3),last_update=None)])])
        base=copy.deepcopy(payload)
        out=P.verified_cached_oddsapi_payload(payload,"f","Home Hawks","Away Wolves",START,NOW)
        self.assertEqual(len(out["bookmakers"][0]["markets"]),1)
        self.assertEqual(payload,base)
        self.assertIsNone(P.verified_cached_oddsapi_payload(payload,"different","Home Hawks","Away Wolves",START,NOW))
        self.assertIsNone(P.verified_cached_oddsapi_payload(payload,"f","Different","Away Wolves",START,NOW))
        ns=dict(datetime=Clock,timezone=dt.timezone,timedelta=dt.timedelta,SHARP_BOOK="pinnacle",no_vig=lambda *a:None,
                Prop=types.SimpleNamespace)
        module_functions("prophunter_core_1392.py",{"extract_props_from_data"},ns)
        props=ns["extract_props_from_data"](out,"player_points","Points",0,1.5,"NBA","x","Home Hawks","Away Wolves",START)
        self.assertEqual(len(props),1)
        self.assertEqual(props[0].odds,1.9)
        self.assertEqual(props[0].features["quote_observed_at"],observed(12))
        self.assertTrue(props[0].features["cache_fallback"])

    def test_market_clock_not_native_formula_receipt(self):
        payload=dict(id="f",home_team="Home Hawks",away_team="Away Wolves",commence_time=START,
                     bookmakers=[dict(key="fanduel",markets=[dict(key="player_points",
                         last_update=observed(1),outcomes=[dict(description="Player One",
                         name="Over",point=12.5,price=1.9),dict(description="Player Two",
                         name="Over",point=12.5,price=1.9)])])])
        ns=dict(datetime=Clock,timezone=dt.timezone,timedelta=dt.timedelta,SHARP_BOOK="pinnacle",
                no_vig=lambda *a:None,Prop=types.SimpleNamespace)
        module_functions("prophunter_core_1392.py",{"extract_props_from_data"},ns)
        props=ns["extract_props_from_data"](payload,"player_points","Points",0,1.5,
                                            "NBA","x","Home Hawks","Away Wolves",START)
        self.assertEqual(len(props),2)
        self.assertTrue(all(p.features["market_observed_at"]==observed(1)
                            and "quote_observed_at" not in p.features for p in props))
        legs=[]
        for prop in props:
            leg=dict(vars(prop),direction="over",bookmaker="fanduel",event_id="f")
            # Legacy rows with an accidentally populated market timestamp still fail.
            leg["features"]=dict(leg["features"],quote_observed_at=observed(1))
            legs.append(leg)
        self.assertIsNone(P.current_formula_quote(dict(type="betbuilder",leg_details=legs),NOW))

    def test_gather_does_not_save_cached_fallback(self):
        def execute(mixed):
            event=dict(id="f",home_team="Home Hawks",away_team="Away Wolves",commence_time=START)
            raw=dict(event,bookmakers=[dict(key="fanduel",markets=[dict(
                key="player_points",last_update=observed(1),outcomes=[])])])
            cached={"basketball_nba_f":raw}
            fresh=dict(raw,id="g")
            events=[event] + ([dict(event,id="g")] if mixed else [])
            saves=[]; calls=[]
            cfg=types.SimpleNamespace(name="NBA",emoji="x",markets=[])
            ns=dict(datetime=Clock,timezone=dt.timezone,os=os,SPORTS={"basketball_nba":cfg},
                ODDSPAPI_KEY="",SPORTSGAMEODDS_KEY="",BALLDONTLIE_KEY="",PLAYWRIGHT=False,
                MAX_EVENTS=9,load_cache=lambda *a,**kw:cached,_all_keys_dead=lambda:False,
                fetch_events=lambda *a:events,fetch_props=lambda *a:(calls.append(a) or fresh),
                extract_total=lambda *a:None,fetch_snapshot_props=lambda *a:[],
                save_cache=lambda *a:saves.append(a),
                log=types.SimpleNamespace(info=lambda *a:None,warning=lambda *a:None))
            for name in ("enrich_propsmadness","enrich_statz","enrich_propcruncher","enrich_injuries",
                         "enrich_matchup","enrich_commence","enrich_fpp_nhl","enrich_bdl_props",
                         "enrich_datastreak","enrich_oddspedia","apply_data_plus_visible",
                         "enrich_gamelogs_fairprob","_late_enrich"):
                ns[name]=lambda rows,*a:rows
            module_functions("prophunter_core_1391.py",{"gather","odds_api_event_entry_ok"},ns)
            original=copy.deepcopy(cached)
            ns["gather"]("NBA")
            self.assertEqual(cached,original)
            self.assertEqual(len(calls),int(mixed))
            self.assertEqual(len(saves),int(mixed))
            if mixed:
                self.assertEqual(saves[0][0]["basketball_nba_f"],original["basketball_nba_f"])
                self.assertNotIn("_ph_cache_fallback",saves[0][0]["basketball_nba_f"])
                self.assertEqual(saves[0][0]["basketball_nba_g"],fresh)
        execute(False)
        execute(True)

if __name__=="__main__":
    unittest.main()
