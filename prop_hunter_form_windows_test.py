import ast,logging,os,re
from datetime import date,datetime,timedelta,timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from prop_hunter_form_windows import select_form_rows,form_context,season_floor

current=[dict(normalized_name='fixture',player_name='Fixture',league='NBA',sport='BASKETBALL',season='2026-27',game_id=f'n{i}',game_date=f'2026-10-{27-i:02}',rebounds=x) for i,x in enumerate([3,10,9,6,5,4,8])]
old=[dict(current[0],game_id=f'o{i}',game_date=f'2026-04-{20-i:02}',rebounds=19) for i in range(8)]
other=[dict(r,league='WNBA',rebounds=25) for r in current]
future=[dict(current[0],game_date='2026-11-01',rebounds=99)]
rows=current+old+other+future
assert select_form_rows(rows,'NBA','2026-10-30')==current
assert form_context(rows,'NBA','2026-10-30')['form_games_available']==7
assert season_floor('NBA','2027-01-01')==date(2026,10,20)
assert season_floor('NFL','2027-01-01')==date(2026,7,1)
assert season_floor('MLB','2026-10-30')==date(2026,1,1)
assert select_form_rows([dict(current[0],game_date=None)],'NBA','2026-10-30')==[]

verified=dict(current[0],raw={'start_time_utc':'2026-10-27T01:00Z'})
wrong=dict(current[0],game_id='conflict',rebounds=99)
assert select_form_rows([verified,wrong],'NBA','2026-10-30')==[verified]
assert select_form_rows([current[0],wrong],'NBA','2026-10-30')==[]
assert len(select_form_rows([current[0],dict(current[0],game_id='duplicate')],'NBA','2026-10-30'))==1

# Execute the production enrichment, including its fallback query and cache.
tree=ast.parse(Path('prophunter_core_1391.py').read_text())
names = {"enrich_gamelogs_fairprob", "_basket_binary_special", "_binary_history_identity"}
functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
assert {node.name for node in functions} == names
class Query:
    @property
    def not_(self):return self
    def table(self,*a):return self
    def select(self,*a):return self
    def in_(self,*a):
        if fallback:raise RuntimeError('batch unavailable')
        return self
    def eq(self,*a):return self
    def is_(self,*a):return self
    def order(self,*a,**kw):return self
    def limit(self,*a):return self
    def execute(self):return SimpleNamespace(data=active_rows)
ns=dict(_sb_read=lambda:Query(),_GAMELOG_CACHE={},norm_name=lambda x:'fixture',
        log=logging.getLogger('form'),os=os,re=re,datetime=datetime,timezone=timezone)
exec(compile(ast.Module(body=functions,type_ignores=[]),'production-form','exec'),ns)
def prop(sport='NBA',fair=None):
    return SimpleNamespace(player='Fixture',market='Rebounds',sport=sport,point=13.5,odds=12,
        direction='over',commence_time='2026-10-30T02:00Z',enrichment='src:fanduel',
        features={} if fair is None else {'fair_prob':fair})
for fallback in [False,True]:
    active_rows=rows;ns['_GAMELOG_CACHE'].clear()
    a,b=prop(),prop('WNBA')
    ns['enrich_gamelogs_fairprob']([a,b])
    assert a.features['gamelog_l15_n']==15 and a.features['form_current_games']==7 and a.features['form_prev_season_games']==8
    assert a.features['gamelog_l15_hits']==8, a.features
    assert b.features['gamelog_l15_n']==7 and b.features['gamelog_l15_hits']==7
    active_rows=current[:3]+old;ns['_GAMELOG_CACHE'].clear()
    a=prop()
    ns['enrich_gamelogs_fairprob']([a])
    assert a.features['gamelog_n']==11 and a.features['form_prev_season_games']==8 and 'fair_prob' in a.features
    # fewer than 3 current games: no padding, evidence rejected
    active_rows=current[:2]+old;ns['_GAMELOG_CACHE'].clear()
    a,b=prop(),prop(fair=.2)
    ns['enrich_gamelogs_fairprob']([a,b])
    assert a.features['gamelog_n']==2 and 'fair_prob' not in a.features
    assert b.features['fair_prob']==.2

# Equal-to-line outcomes are pushes, not successful Under observations.
fallback=False
active_rows=[dict(r,rebounds=10) for r in current];ns['_GAMELOG_CACHE'].clear()
push=prop();push.point=10;push.direction='under'
ns['enrich_gamelogs_fairprob']([push])
assert push.features['gamelog_l15_hits']==0
assert push.features['gamelog_l15_rate']==0, push.features
assert push.features['gamelog_l10_rate']==0

active_rows=[dict(current[0],game_id=f'l{i}',game_date=(date(2026,12,10)-timedelta(days=i)).isoformat(),rebounds=0 if i<10 else 20) for i in range(15)]
ns['_GAMELOG_CACHE'].clear()
long=prop();long.commence_time='2026-12-11T02:00Z'
ns['enrich_gamelogs_fairprob']([long])
assert long.features['gamelog_l10_n']==10 and long.features['gamelog_l10_hits']==0
assert long.features['gamelog_l15_n']==15 and long.features['gamelog_l15_hits']==5
assert long.features['gamelog_l10_rate']==0 and long.features['gamelog_l15_rate']==.333

# Feature rebuild preserves the older comparison but reports current count.
import prop_hunter_feature_builder as fb
import prop_hunter_form_windows as fw
class Clock(datetime):
    @classmethod
    def now(cls,tz=None):return datetime(2026,10,30,tzinfo=timezone.utc)
saved=[]
with patch.object(fw,'datetime',Clock),patch.object(fb,'load_feature_logs',return_value=current+old),patch.object(fb,'safe_json_write'),patch.object(fb,'upsert_rows',side_effect=lambda table,batch,key:saved.extend(batch)):
    fb.main()
assert saved[0]['games_total']==7
assert saved[0]['features']['retained_games_total']==15
assert saved[0]['features']['last_15']['rebounds_avg']==round(sum(x['rebounds'] for x in current)/7,4)
assert 'historical_last_15' in saved[0]['features']
assert saved[0]['features']['last_30_games_available'] == 7
assert 'last_30' not in saved[0]['features']
print('CURRENT SEASON FORM / NO FABRICATED EDGE REGRESSIONS PASSED')

saved=[]
with patch.object(fw,'datetime',Clock),patch.dict(os.environ,{'PH_FEATURE_LEAGUE':'NBA'}),patch.object(fb,'load_feature_logs',return_value=current+other) as read,patch.object(fb,'safe_json_write'),patch.object(fb,'upsert_rows',side_effect=lambda table,batch,key:saved.extend(batch)):
    fb.main()
read.assert_called_once_with('NBA')
assert len(saved)==1 and saved[0]['league']=='NBA'
print('LEAGUE-SCOPED FEATURE WRITE GUARD PASSED')

class DecemberClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 12, 11, tzinfo=timezone.utc)

saved = []
l30_rows = [dict(current[0], game_id=f'full{i}', game_date=(date(2026, 12, 10) - timedelta(days=i)).isoformat(), rebounds=i) for i in range(30)]
with patch.object(fw, 'datetime', DecemberClock), patch.object(fb, 'load_feature_logs', return_value=l30_rows), patch.object(fb, 'safe_json_write'), patch.object(fb, 'upsert_rows', side_effect=lambda table, batch, key: saved.extend(batch)):
    fb.main()
assert saved[0]['games_total'] == 15
assert saved[0]['features']['last_15']['rebounds_avg'] == 7
assert saved[0]['features']['last_30_games_available'] == 30
assert saved[0]['features']['last_30']['rebounds_avg'] == 14.5
print('L30 FULL CURRENT-SEASON WINDOW REGRESSION PASSED')

# A row deleted behind the reader must not shift the next page and lose id 3.
state={'rows':[{'id':i,'league':'NBA'} for i in range(1,6)],'calls':0}
class Page:
    def __init__(self):self.last=None;self.scope=None
    def table(self,*a):return self
    def select(self,*a):return self
    def order(self,*a):return self
    def limit(self,n):self.size=n;return self
    def eq(self,k,v):self.scope=v;return self
    def gt(self,k,v):self.last=v;return self
    def execute(self):
        batch=[r for r in state['rows'] if (self.last is None or r['id']>self.last) and (not self.scope or r['league']==self.scope)][:min(self.size, 2)]
        state['calls']+=1
        if state['calls']==1:state['rows']=state['rows'][1:]
        return SimpleNamespace(data=batch)
class Client:
    def table(self,*a):return Page()
with patch.object(fb,'supabase_client',return_value=Client()):
    got=fb.load_feature_logs('NBA',page_size=3)
assert [r['id'] for r in got]==[1,2,3,4,5],got
with patch.object(fb,'supabase_client',return_value=None):
    try:fb.load_feature_logs()
    except RuntimeError:pass
    else:raise AssertionError('missing DB silently accepted')
print('FEATURE KEYSET PAGINATION / CONCURRENT PRUNING REGRESSION PASSED')

# Optional role/volume values must be evidence-backed and keep sample counts.
vol=fb.volume_profile([{'minutes':28,'fga':14,'fta':5,'three_pa':6,'usage_pct':27},{'minutes':32,'fga':18,'fta':7,'three_pa':8,'usage_pct':31},{}])
assert vol['last_5']['minutes_avg']==30
assert vol['last_5']['fga_avg']==16
assert vol['last_5']['fga_n']==2
assert vol['last_10']['usage_pct_avg']==29
assert fb.volume_profile([{'points':30}])=={}
assert fb.volume_value({'minutes':float('nan')},'minutes') is None
assert fb.volume_value({'usage_pct':150},'usage_pct') is None
print('ROLE / SHOOTING VOLUME OPTIONAL L5-L10-L15 REGRESSIONS PASSED')

# Actual ESPN raw.stat_map format: made-attempted pairs.
espn={'raw':{'stat_map':{'FG':'5-10','FT':'2-2','3PT':'1-2'}}}
assert fb.volume_value(espn,'fga')==10
assert fb.volume_value(espn,'fta')==2
assert fb.volume_value(espn,'three_pa')==2
assert fb.volume_value(espn,'usage_pct') is None
assert fb.volume_value({'raw':{'stat_map':{'FG':'11-8'}}},'fga') is None
assert fb.volume_value({'raw':{'stat_map':{'FG':'unknown'}}},'fga') is None
print('ESPN NESTED SHOOTING ATTEMPTS REGRESSION PASSED')

# Exercise the production player-ML feature function without booting collectors.
core_tree=ast.parse(Path('prophunter_core_1391.py').read_text())
core_fn=next(x for x in core_tree.body if isinstance(x,ast.FunctionDef) and x.name=='compute_player_features')
core_ns={}
exec(compile(ast.Module(body=[core_fn],type_ignores=[]),'player-ml-feature-regression','exec'),core_ns)
player_feats=core_ns['compute_player_features']
ml_rows=[{'points':10} for _ in range(15)]+[{'points':100} for _ in range(5)]
assert player_feats(ml_rows,20,'points')['hit_rate_l15']==0
assert player_feats(ml_rows,20,'points')['hit_rate_l5']==0
assert player_feats([{'points':None}]*5,20,'points') is None
assert player_feats([{'points':float('nan')}]*5,20,'points') is None
assert player_feats([{'points':10}]*5,20,'points')['hit_rate_l15']==0
print('PRODUCTION PLAYER ML L15 / MISSING STATS REGRESSION PASSED')

# Missing away values must not dilute venue form or create fake under wins.
venue_rows=[{'points':20,'is_home':True} for _ in range(5)]+[{'points':None,'is_home':False} for _ in range(5)]+[{'points':10,'is_home':False} for _ in range(5)]
venue=player_feats(venue_rows,15,'points')
assert venue['home_hit_rate']==1.0
assert venue['away_hit_rate']==0.0
assert venue['location_adj']==1.0
assert player_feats([{'points':20,'is_home':True} for _ in range(5)],15,'points')['location_adj']==0.0
print('PLAYER ML VENUE MISSING-STAT / L15 GUARDS PASSED')

# Without both known venue splits, no home-away adjustment is justified.
assert player_feats([{'points':20,'is_home':True} for _ in range(5)],15,'points')['location_adj']==0.0
assert player_feats([{'points':20} for _ in range(5)],15,'points')['location_adj']==0.0
print('PLAYER ML VENUE FALLBACK REGRESSION PASSED')

# NBA 2026 preseason backfill must never count as regular-season L10/L15.
from prop_hunter_form_windows import select_form_rows as _season_rows, season_floor as _season_floor
assert _season_floor('NBA','2026-11-06').isoformat() == '2026-10-20'
_grimes = [{'league':'NBA','game_date':d,'points':p} for d,p in [('2026-10-06',16),('2026-10-09',12),('2026-10-17',11),('2026-10-22',10),('2026-10-28',23),('2026-11-02',7)]]
_valid = _season_rows(_grimes,'NBA','2026-11-06')
assert [x['points'] for x in _valid] == [7,23,10], _valid
print('NBA PRESEASON BACKFILL EXCLUSION PASSED')

# Incomplete regular-season windows must not inherit old L15 hit evidence.
_guard_source = Path('prophunter_core_1391.py').read_text(encoding='utf-8')
assert 'feats["gamelog_prob_rejected"] = True' in _guard_source
assert 'feats.pop(stale_key, None)' in _guard_source
assert '"gamelog_l15_hits", "gamelog_l15_line"' in _guard_source
print('INSUFFICIENT L15 EVIDENCE FAIL-CLOSED REGRESSION PASSED')

# early-season padding: previous regular season only, never preseason
from prop_hunter_form_windows import select_prev_season_rows
_b=dict(league='NBA',rebounds=5);_prev=[dict(_b,game_id='p1',game_date='2026-04-10'),dict(_b,game_id='p2',game_date='2025-10-10'),dict(_b,game_id='p3',game_date='2025-12-01')]
_got=[r['game_id'] for r in select_prev_season_rows(_prev,'NBA','2026-10-30')]
assert _got==['p1','p3'],_got
print('PREV SEASON PADDING TEST PASSED')


from datetime import date, timedelta

REFERENCE = date(2026, 12, 7)


def game(offset, season=94, player_id="8654", league="AHL", source="ahl_hockeytech_profile"):
    return {
        "game_id": str(1029467 - offset),
        "game_date": (REFERENCE - timedelta(days=offset)).isoformat(),
        "league": league,
        "source": source,
        "season": str(season),
        "shots_on_goal": offset % 2 + 1,
        "raw": {
            "hockeytech_season_id": season,
            "player_id": player_id,
            "game": "BAK @ HSK",
        },
    }


def test_ahl_alias_copies_do_not_turn_eight_games_into_l15():
    rows = [
        {**game(i, s), "id": i * 100 + s, "row_id": f"{i}-{s}", "updated_at": str(s)}
        for i in range(8) for s in (90, 94)
    ]
    assert [r["game_id"] for r in select_form_rows(rows, "AHL", REFERENCE)] == [
        game(i)["game_id"] for i in range(8)
    ]
    assert form_context(rows, "AHL", REFERENCE)["form_games_available"] == 8


def test_ahl_alias_duplicates_are_removed_before_limit():
    rows = [game(i) for i in range(15)] + [game(0, 90)]
    assert [r["game_id"] for r in select_form_rows(rows, "AHL", REFERENCE)] == [
        game(i)["game_id"] for i in range(15)
    ]


def test_ahl_conflicting_observations_do_not_yield_a_verified_window():
    other = {**game(0, 90), "shots_on_goal": 9}
    assert select_form_rows([game(0), other], "AHL", REFERENCE) == []


def test_deduplication_is_scoped_to_exact_provider_and_athlete():
    assert len(select_form_rows([game(0), game(0, 90, "9999")], "AHL", REFERENCE)) == 2
    assert len(select_form_rows([game(0), game(0, 90, source="other")], "AHL", REFERENCE)) == 2
    assert len(select_form_rows([game(0, league="NHL"), game(0, 90, league="NHL")], "NHL", REFERENCE)) == 2


# Keep the direct Python smoke-test entry point used in Actions.
test_ahl_alias_copies_do_not_turn_eight_games_into_l15()
test_ahl_alias_duplicates_are_removed_before_limit()
test_ahl_conflicting_observations_do_not_yield_a_verified_window()
test_deduplication_is_scoped_to_exact_provider_and_athlete()
