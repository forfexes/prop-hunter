"""Offline behavioral tests for real Odds API collector function bodies.

Use isolated AST extraction of the actual entry points to avoid optional provider
imports or network. Expected values are frozen from the verified base 93ef430f.
No git history, secrets, production API calls or skip-on-baseline checks.
"""
import ast,copy,contextvars,logging,os,sys,time,types
from datetime import datetime,timedelta,timezone
from pathlib import Path
class Response:
    def __init__(self,status,body=None,headers=None): self.status_code=status;self.body=body;self.headers=headers or {}
    def json(self): return self.body
class FixedDatetime(datetime):
    @classmethod
    def now(cls,tz=None):return cls(2026,12,29,12,0,0,tzinfo=timezone.utc)
class ReqErr(Exception): pass
class NopLog:
    def __getattr__(self,n):return lambda *a,**k:None


from unittest import TestCase,main
SOURCE=Path(__file__).with_name("prophunter_core_1391.py").read_text()
names={'_key','_next_key','_all_keys_dead','_req','fetch_events','fetch_props','extract_props_from_data'}
def defs(s):return {n.name:n for n in ast.parse(s).body if isinstance(n,ast.FunctionDef)}
def make(source, keys, script):
    calls=[];it=iter(copy.deepcopy(script))
    def get(url,params,headers,timeout):
        calls.append((url,dict(params),dict(headers),timeout))
        return next(it,Response(500))
    g=dict(ODDS_API_KEYS=list(keys),_kid=0,_dead_keys=set(),_events_cache={},_odds_api_given_up=False,
           requests=types.SimpleNamespace(get=get,RequestException=ReqErr),
           os=types.SimpleNamespace(getenv=lambda k,default=None:default),TIMEOUT=10,HTTP_H={},
           time=types.SimpleNamespace(time=lambda:123.0,sleep=lambda x:None),
           datetime=FixedDatetime,timedelta=timedelta,timezone=timezone,LOOKAHEAD_H=18,
           ODDS_BASE="https://synthetic.invalid",log=NopLog(),_contextvars=contextvars)
    tr=ast.parse(source)
    for node in tr.body:
        if isinstance(node,ast.FunctionDef) and node.name in names|{'_note_event_outcome','classify_odds_api_payload','odds_api_coverage_line','odds_api_event_entry_ok'}:
            exec(compile(ast.Module(body=[node],type_ignores=[]),'<test>','exec'),g)
        if isinstance(node,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='_EVENT_OBS_SINK' for t in node.targets):
            exec(compile(ast.Module(body=[node],type_ignores=[]),'<test>','exec'),g)
    return g,calls

import contextlib
from unittest.mock import patch
import re
class Capture:
    def __init__(self):self.lines=[]
    def info(self,fmt,*args):self.lines.append(fmt%args if args else fmt)
    warning=debug=error=info
def go(src, payload, *, sport='NBA', cached=False, events=True, injured=False, generator=False, events_fail=False):
    g,_=make(src,['a'],[])
    log=Capture();calls=[];saves=[]
    sk={'NBA':'basketball_nba','NFL':'americanfootball_nfl'}[sport]
    ev=dict(id='synthetic',home_team='Home',away_team='Away',commence_time='2099-01-01T00:00:00Z')
    cfg=types.SimpleNamespace(name=sport,emoji='X',markets=[types.SimpleNamespace(key='player_points',label='Points',min_point=1,min_odds=1.5)])
    srcmod=types.ModuleType('prop_hunter_combo_prices')
    srcmod.verified_cached_oddsapi_payload=lambda *a,**k:copy.deepcopy(payload) if cached else None
    def extract(data,*a):
        books=data.get('bookmakers',[])
        if not books:return []
        if not isinstance(books,list):raise AttributeError('malformed baseline')
        if not books[0].get('markets'):return []
        result=[types.SimpleNamespace(player='Synthetic',market='Points 10.5',sport=sport,direction='over',probability=70,enrichment='')]
        return iter(result) if generator else result
    def listed(_):
        if events_fail:raise RuntimeError('mocked event failure')
        return [ev] if events else []
    g.update(log=log,SPORTS={sk:cfg},_all_keys_dead=lambda:False,MAX_EVENTS=8,PLAYWRIGHT=False,
             ODDSPAPI_KEY='',SPORTSGAMEODDS_KEY='',BALLDONTLIE_KEY='',
             load_cache=lambda **kw: {'cache':payload} if cached else {},
             save_cache=lambda *a:saves.append(copy.deepcopy(a)),
             fetch_events=listed,
             fetch_props=lambda *a:(calls.append(a) or copy.deepcopy(payload)),
             extract_props_from_data=extract,extract_total=lambda _:None,
             fetch_nfl_injuries=lambda:{'synthetic':'Out'} if injured else {},
             fetch_nfl_stats=lambda *a:{},player_ml_probability=lambda *a,**k:None,
             enrich_nba_batch=lambda *a:{},fetch_snapshot_props=lambda *a:[])
    for nm in ('enrich_propsmadness','enrich_propcruncher','enrich_injuries','enrich_matchup','enrich_commence','enrich_fpp_nhl','enrich_bdl_props','enrich_gamelogs_fairprob','apply_data_plus_visible'):
        g[nm]=lambda a,*args,**kw:a
    node=defs(src)['gather'];exec(compile(ast.Module(body=[node],type_ignores=[]),'<test>','exec'),g)
    with patch.dict(sys.modules,{'prop_hunter_combo_prices':srcmod}):
        try: result=[vars(x) for x in g['gather'](sport)]
        except Exception as exc: result=type(exc).__name__
    return (result,calls,saves),log.lines,g.get('_EVENT_OBS_SINK')

class CoverageTest(TestCase):
    def test_event_call_state_and_outcome(self):
        cases=[
          ([],[], "skipped_no_key",0,0,[],False,[],[]),
          (["a"],[Response(200,[])],"request_ok_empty",1,0,[],False,[],[]),
          (["a"],[Response(200,[{"id":"synthetic"}])],"request_ok_nonempty",1,0,[],False,[{"id":"synthetic"}],[{"id":"synthetic"}]),
          (["a"],[Response(200,None)],"request_returned_none",1,0,[],False,[],[]),
          (["a"],[Response(200,{})],"request_malformed_non_list",1,0,[],False,[],[]),
          (["a"],[Response(200,{"x":1})],"request_malformed_non_list",1,0,[],False,{"x":1},{"x":1}),
          (["a"],[Response(200,"x")],"request_malformed_non_list",1,0,[],False,"x","x"),
          (["a","b"],[Response(401,{"error_code":"OUT_OF_USAGE_CREDITS"}),Response(200,[])],"request_ok_empty",2,1,[0],False,[],[]),
          (["a","b"],[Response(401,{"error_code":"INVALID_KEY"})],"request_returned_none",1,0,[0,1],True,[],[]),
          (["a"],[Response(429),Response(429)],"request_returned_none",1,1,[0],True,[],[]),
          (["a"],[Response(404)],"request_returned_none",1,0,[],False,[],[]),
          (["a"],[Response(200,[{"id":"synthetic"}],{"x-requests-remaining":"0"})],"request_ok_nonempty",1,1,[0],True,[{"id":"synthetic"}],[]),
        ]
        for keys,script,label,n,kid,dead,given,one,two in cases:
            with self.subTest(label=label,keys=keys,n=n):
                env,calls=make(SOURCE,keys,script)
                sink={};tok=env["_EVENT_OBS_SINK"].set(sink)
                try: first=env["fetch_events"]("basketball_nba")
                finally: env["_EVENT_OBS_SINK"].reset(tok)
                self.assertEqual(first,one);self.assertEqual(sink["events_outcome"],label)
                self.assertIsNone(env["_EVENT_OBS_SINK"].get())
                self.assertEqual(env["fetch_events"]("basketball_nba"),two)
                self.assertEqual((len(calls),env["_kid"],sorted(env["_dead_keys"]),env["_odds_api_given_up"]),(n,kid,dead,given))
                for url,args,headers,timeout in calls:
                    self.assertEqual(url,"https://synthetic.invalid/sports/basketball_nba/events")
                    self.assertEqual(args["dateFormat"],"iso")
                    self.assertEqual(args["commenceTimeFrom"],"2026-12-29T12:00:00Z")
                    self.assertEqual(args["commenceTimeTo"],"2026-12-30T06:00:00Z")
                    self.assertEqual(timeout,5)
    def test_cache_hit_labels_do_not_infer_empty_source(self):
        for cached,expected in [([],"cache_hit_empty_ambiguous"),([{"id":"synthetic"}],"cache_hit_nonempty"),({"bad":1},"cache_hit_malformed_non_list")]:
            with self.subTest(cached=cached):
                e,calls=make(SOURCE,["a"],[])
                e["_events_cache"]["basketball_nba"]=(123.0,cached)
                sink={};tok=e["_EVENT_OBS_SINK"].set(sink)
                try:
                    self.assertEqual(e["fetch_events"]("basketball_nba"),cached)
                finally:e["_EVENT_OBS_SINK"].reset(tok)
                self.assertEqual(sink["events_outcome"],expected)
                self.assertFalse(calls)
                self.assertIsNone(e["_EVENT_OBS_SINK"].get())

    def test_malformed_payloads_distinguish_absence(self):
        env,_=make(SOURCE,["a"],[])
        classify=env["classify_odds_api_payload"]
        for value,expected in [(None,"none"),({},"empty"),([],"malformed_non_dict"),
                ({"id":"x"},"missing_bookmakers"),({"bookmakers":None},"malformed_shape"),
                ({"bookmakers":[]},"no_bookmakers"),({"bookmakers":"x"},"malformed_shape"),
                ({"bookmakers":[None]},"malformed_shape"),({"bookmakers":[{"markets":[] }]},"no_requested_markets"),
                ({"bookmakers":[{"markets":[{"key":"player_points","outcomes":[]}]}]},"requested_markets_without_outcomes"),
                ({"bookmakers":[{"markets":[{"key":"player_points","outcomes":[{"price":2}]}]}]},"markets_present")]:
            with self.subTest(value=value):self.assertEqual(classify(value,["player_points"]),expected)
    def test_actual_gather_entrypoint_with_offline_dependencies(self):
        valid={"bookmakers":[{"markets":[{"key":"player_points","outcomes":[{"price":2}]}]}]}
        for payload,kw,n,fetch,txt in [
            (valid,{},1,1,"fetched_markets_present=1"),(None,{},0,1,"fetched_none=1"),
            ({}, {},0,1,"fetched_empty=1"),({"bookmakers":[]},{},0,1,"fetched_no_bookmakers=1"),
            (valid,{"cached":True},1,0,"cached_markets_present=1"),
            (valid,{"events":False},0,0,"events_listed=0"),
            (valid,{"sport":"NFL","injured":True},0,1,"kept_after_enrichment_filters=0"),
            (valid,{"generator":True},1,1,"extracted=1")]:
            with self.subTest(kw=kw,payload=payload):
                (out,calls,saves),lines,sink=go(SOURCE,payload,**kw)
                self.assertEqual(len(out),n);self.assertEqual(len(calls),fetch)
                self.assertIsNone(sink.get())
                got=[l for l in lines if l.startswith("odds_api coverage ")]
                self.assertEqual(len(got),1);self.assertIn(txt,got[0])
                self.assertNotIn("Synthetic",got[0])
                if kw.get("injured"):self.assertIn("extracted=1",got[0])
                if kw.get("cached"):self.assertFalse(saves)
        (out,calls,saves),lines,sink=go(SOURCE,{"bookmakers":"x"})
        self.assertEqual((out,len(calls),saves),([],1,[]));self.assertIsNone(sink.get())
        self.assertTrue(any("sport_stopped=malformed_payload" in l for l in lines))
        (out,_,_),_,sink=go(SOURCE,None,events_fail=True)
        self.assertEqual(out,"RuntimeError");self.assertIsNone(sink.get())

if __name__=="__main__":
    main()
