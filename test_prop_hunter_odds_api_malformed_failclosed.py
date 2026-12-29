"""Actual source function bodies, offline provider and cache parity."""
import ast,copy,contextvars,math,sys,types
from pathlib import Path
from datetime import datetime,timedelta,timezone
from unittest import TestCase,main
from unittest.mock import patch
from test_prop_hunter_odds_api_local_coverage import make,defs,Capture
SOURCE=Path(__file__).with_name('prophunter_core_1391.py').read_text()
CT1,CT2,CT3='2099-01-03T00:00:00Z','2099-01-02T00:00:00Z','2099-01-04T00:00:00Z'
def ev(eid,ct):
    return {'id':eid,'home_team':'Home','away_team':'Away','commence_time':ct}
EVENTS=[ev('e1',CT1),ev('e2',CT2),ev('e3',CT3)]
def payload(eid):
    def outcomes(point):
        return [{'name':'Over','description':'Synthetic Athlete','point':point,'price':2.1},
                {'name':'Under','description':'Synthetic Athlete','point':point,'price':1.91}]
    def book(k,price):
        return {'key':k,'markets':[{'key':'player_points','last_update':'2098-12-31T12:00:00Z','outcomes':outcomes(5.5)},
                {'key':'player_assists','outcomes':outcomes(3.5)},{'key':'totals','outcomes':[{'name':'Over','point':220.5,'price':price}]}]}
    return {'id':eid,'bookmakers':[book('sharp',2.1),book('other',1.9)]}
GOOD={'e1':payload('e1'),'e2':payload('e2'),'e3':payload('e3')}
def run_actual(src,events=EVENTS,payloads=GOOD,*,cache=None,dead=False,downstream=False):
    g,_=make(src,['a'],[])
    log=Capture(); calls=[]; saves=[]; side=[]
    state={'dead':False}
    sk='basketball_nba'
    cfg=types.SimpleNamespace(name='NBA',emoji='X',markets=[
        types.SimpleNamespace(key='player_points',label='Points',min_point=1,min_odds=1.5,sport='NBA'),
        types.SimpleNamespace(key='player_assists',label='Assists',min_point=1,min_odds=1.5,sport='NBA')])
    def counted(name):
        def f(*a,**kw):side.append((name,a));return []
        return f
    def fetch(k,eid,markets):
        calls.append((k,eid,tuple(markets)))
        if dead:state['dead']=True;g['_dead_keys'].add(0)
        return copy.deepcopy(payloads.get(eid))
    shim=types.ModuleType('prop_hunter_combo_prices')
    shim.verified_cached_oddsapi_payload=lambda old,*a,**k:copy.deepcopy(old)
    g.update(log=log,SPORTS={sk:cfg},_all_keys_dead=lambda:state['dead'],MAX_EVENTS=8,PLAYWRIGHT=True,
        ODDSPAPI_KEY='fake' if downstream else '',SPORTSGAMEODDS_KEY='',BALLDONTLIE_KEY='fake' if downstream else '',
        SHARP_BOOK='sharp',no_vig=lambda a,b:(1/a)/(1/a+1/b),
        Prop=lambda **kw:types.SimpleNamespace(probability=None,enrichment='',**kw),
        load_cache=lambda **kw:copy.deepcopy(cache or {}),save_cache=lambda *a:saves.append(copy.deepcopy(a)),
        fetch_events=lambda _:copy.deepcopy(events),fetch_props=fetch,fetch_oddspapi_props=counted('oddspapi'),
        fetch_bdl_live_props=counted('bdl'),fetch_propcruncher_as_props=counted('direct_pc'),
        gather_propcruncher_fallback=counted('fallback_pc'),fetch_prizepicks_props=counted('pp'),
        fetch_underdog_props=counted('ud'),fetch_snapshot_props=counted('snapshot'),
        fetch_wnba_stats=lambda *a:None,enrich_nba_batch=lambda *a:{},player_ml_probability=lambda *a,**k:None)
    for nm in ('enrich_propsmadness','enrich_propcruncher','enrich_injuries','enrich_matchup','enrich_commence','enrich_fpp_nhl','enrich_bdl_props','enrich_gamelogs_fairprob','apply_data_plus_visible','_late_enrich'):
        g[nm]=lambda a,*args,**kw:a
    tree=defs(src)
    for name in ('gather','extract_total','extract_props_from_data'):
        exec(compile(ast.Module(body=[tree[name]],type_ignores=[]),'<test>','exec'),g)
    with patch.dict(sys.modules,{'prop_hunter_combo_prices':shim}):
        try: out=[vars(p) for p in g['gather']()]
        except Exception as e: out=type(e).__name__
    return out,calls,saves,side,log.lines
def coverage(r): return [x for x in r[-1] if x.startswith('odds_api coverage ')]
class FailClosedTests(TestCase):
    def test_valid_full_prop_values(self):
        out,calls,saves,side,logs=run_actual(SOURCE,EVENTS[:2],GOOD)
        self.assertEqual(len(out),8)
        self.assertEqual([x[1] for x in calls],['e1','e2'])
        self.assertEqual(sorted(saves[0][0]),['basketball_nba_e1','basketball_nba_e2'])
        self.assertEqual(saves[0][1],CT2)
        self.assertEqual(out[0]['game_total'],220.5)
        self.assertEqual(out[0]['odds'],2.1)
        self.assertEqual(out[0]['features']['quote_observed_at'],'2098-12-31T12:00:00Z')
        self.assertNotIn('sport_stopped',coverage((out,calls,saves,side,logs))[0])
    def test_malformed_payload_stops_before_next(self):
        shapes=[['bad'],'bad',{'bookmakers':None},{'bookmakers':'bad'},{'bookmakers':[None]},
                {'bookmakers':[{'markets':None}]},{'bookmakers':[{'markets':[None]}]},
                {'bookmakers':[{'key':'sharp','markets':[{'key':'player_points','outcomes':[None]}]}]},
                {'bookmakers':[{'key':'sharp','markets':[{'key':'player_points','outcomes':None}]}]},
                {'bookmakers':[{'key':'sharp','markets':[{'key':'totals','outcomes':[{'name':'Over','point':'x'}]}]}]}]
        for bad in shapes:
            with self.subTest(bad=bad):
                r=run_actual(SOURCE,EVENTS,{**GOOD,'e2':bad})
                self.assertEqual([x[1] for x in r[1]],['e1','e2'])
                self.assertEqual({p['event_id'] for p in r[0]},{'e1'})
                self.assertEqual(sorted(r[2][0][0]),['basketball_nba_e1'])
                self.assertEqual(r[2][0][1],CT1)
                self.assertIn('sport_stopped=malformed_payload',coverage(r)[0])
    def test_malformed_events_are_not_empty_fallback(self):
        for e in ({'x':1},'bad',[None],[{'id':True}],[{'id':'e1','commence_time':5}]):
            with self.subTest(e=e):
                r=run_actual(SOURCE,e)
                self.assertEqual((r[0],r[1],r[2]),([],[],[]))
                self.assertNotIn('direct_pc',[x[0] for x in r[3]])
                self.assertIn('sport_stopped=malformed_events',coverage(r)[0])
    def test_key_dead_bad_payload_does_not_unlock_extra_chain(self):
        clean=run_actual(SOURCE,EVENTS,GOOD,dead=True,downstream=True)
        broken=run_actual(SOURCE,EVENTS,{'e1':{'bookmakers':'bad'}},dead=True,downstream=True)
        empty=run_actual(SOURCE,EVENTS,{},dead=True,downstream=True)
        self.assertEqual([x[0] for x in clean[3]],[x[0] for x in broken[3]])
        self.assertEqual([x[0] for x in broken[3]],['oddspapi','bdl','snapshot'])
        self.assertIn('fallback_pc',[x[0] for x in empty[3]])
        self.assertTrue(any('Key-dead fallback chain suppressed' in x for x in broken[-1]))
    def test_existing_malformed_cache_not_added_or_erased(self):
        old={'basketball_nba_e0':payload('e0'),'basketball_nba_e2':{'bookmakers':'bad'}}
        r=run_actual(SOURCE,EVENTS,GOOD,cache=old)
        self.assertEqual([x[1] for x in r[1]],['e1'])
        saved=r[2][0][0]
        self.assertEqual(saved['basketball_nba_e0'],old['basketball_nba_e0'])
        self.assertEqual(saved['basketball_nba_e2'],old['basketball_nba_e2'])
        self.assertEqual(set(saved)-set(old),{'basketball_nba_e1'})
    def test_empty_is_not_malformed(self):
        for value in (None,{},[], '',{'bookmakers':[]}):
            r=run_actual(SOURCE,EVENTS,{**GOOD,'e2':value})
            self.assertEqual([x[1] for x in r[1]],['e1','e2','e3'])
            self.assertNotIn('sport_stopped',coverage(r)[0])
if __name__=='__main__':main()
