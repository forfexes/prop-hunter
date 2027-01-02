#!/usr/bin/env python3
from pathlib import Path
from prop_hunter_settler import build_log_index, find_gamelog

logs=[]
for i in range(2000):
    logs.append({
        "id": i+1,
        "player_name": f"Noise Player {i}",
        "normalized_name": f"noise player {i}",
        "game_id": f"noise-{i}",
        "game_date": "2026-10-01",
    })
logs.append({
    "id": 3001,
    "player_name": "Exact Player",
    "normalized_name": "exact player",
    "game_id": "game-123",
    "game_date": "2026-10-02",
    "points": 21,
})
idx=build_log_index(logs)
pick={"player":"Exact Player","game_id":"game-123","date":"2026-10-02"}
gl=find_gamelog(pick,logs,aliases={},log_index=idx)
assert gl and gl["game_id"]=="game-123", gl
assert len(idx["exact player"])==1

source=Path("prop_hunter_settler.py").read_text(encoding="utf-8")
assert 'def _load_relevant_gamelogs' in source
assert '.in_("normalized_name", batch)' in source
assert '.gte("game_date", start.isoformat())' in source
assert '.lte("game_date", end.isoformat())' in source
assert 'logs = _load_relevant_gamelogs(picks)' in source
print("SETTLER FAST INDEX TEST PASSED")


# Future-date gamelogs must never settle a current pick.
future_logs=[{
    "id":4001,
    "player_name":"Exact Player",
    "normalized_name":"exact player",
    "game_id":"future-game",
    "game_date":"2026-10-04",
    "points":33,
}]
future_pick={
    "player":"Exact Player",
    "date":"2026-10-02",
    "commence_time":"2026-10-02T20:00:00+00:00",
}
assert find_gamelog(future_pick,future_logs,aliases={},log_index=build_log_index(future_logs)) is None

from prop_hunter_shared_utils import pick_id
a={"id":96,"date":"2026-10-21","dedup_key":"same|market|0.5|under","event_id":"event-a","bookmaker":"book"}
b={"id":96,"date":"2026-10-06","dedup_key":"same|market|0.5|under","event_id":"event-b","bookmaker":"book"}
assert pick_id(a) != pick_id(b), (pick_id(a), pick_id(b))
print("SETTLEMENT IDENTITY/DATE GUARDS PASSED")

from prop_hunter_settler import detect_stat
assert detect_stat("rushing_attempts Over 5.5") == "rushing_attempts"
assert detect_stat("Rushing Attempts Over 9.5") == "rushing_attempts"
# UTC Friday kickoff can be the previous official US gameday in nflverse.
nfl_logs=[{"player_name":"Cole Kmet","normalized_name":"cole kmet","game_id":"2026_08_NE_CHI","game_date":"2026-10-22","receptions":4}]
nfl_pick={"player":"Cole Kmet","league":"NFL","market":"receptions Over 1.5","commence_time":"2026-10-23T00:15:00Z"}
assert find_gamelog(nfl_pick,nfl_logs,aliases={},log_index=build_log_index(nfl_logs)) is None
assert find_gamelog(dict(nfl_pick, game_id="2026_08_NE_CHI"),nfl_logs,aliases={},log_index=build_log_index(nfl_logs)) is not None
print("NFL SETTLEMENT MARKET/LOCAL-DATE TEST PASSED")

# Official NHL goalie logs omit saves but retain exact shots/goals against.
from prop_hunter_results_nhl import goalie_saves, logs_for
from prop_hunter_settler import stat_value
from unittest.mock import patch
for raw, expected in [({'shotsAgainst':26,'goalsAgainst':1},25),
                      ({'shotsAgainst':0,'goalsAgainst':0},0),
                      ({'shotsAgainst':26},None),
                      ({'shotsAgainst':2,'goalsAgainst':3},None),
                      ({'shotsAgainst':2.5,'goalsAgainst':1},None),
                      ({'saves':0,'shotsAgainst':26,'goalsAgainst':1},None),
                      ({'saves':0,'shotsAgainst':0,'goalsAgainst':0},0),
                      ({'saves':25,'shotsAgainst':26,'goalsAgainst':1},25),
                      ({'saves':28,'shotsAgainst':30,'goalsAgainst':1},None),
                      ({'saves':1,'shotsAgainst':2,'goalsAgainst':3},None),
                      ({'saves':27,'shotsAgainst':float('nan'),'goalsAgainst':1},27),
                      ({'saves':27,'shotsAgainst':-2,'goalsAgainst':1},27),
                      ({'saves':27,'shotsAgainst':'malformed','goalsAgainst':1},27),
                      ({'saves':False,'shotsAgainst':26,'goalsAgainst':1},25),
                      ({'saves':31,'shotsAgainst':30},None),
                      ({'saves':31,'shotsAgainst':30,'goalsAgainst':None},None),
                      ({'saves':31,'shotsAgainst':30,'goalsAgainst':'bad'},None),
                      ({'saves':31,'shotsAgainst':30,'goalsAgainst':float('nan')},None),
                      ({'saves':31,'shotsAgainst':30,'goalsAgainst':-1},None),
                      ({'saves':31,'shotsAgainst':30,'goalsAgainst':False},None),
                      ({'saves':'31','shotsAgainst':'30'},None),
                      ({'saves':1,'shotsAgainst':0},None),
                      ({'saves':30,'shotsAgainst':30},30),
                      ({'saves':29,'shotsAgainst':30},29),
                      ({'saves':0,'shotsAgainst':0},0),
                      ({'saves':0,'shotsAgainst':30},0),
                      ({'saves':31,'shotsAgainst':None},31),
                      ({'saves':31,'shotsAgainst':'bad'},31),
                      ({'saves':31,'shotsAgainst':float('inf')},31),
                      ({'saves':31},31),
                      ({'nested':{'saves':31,'shotsAgainst':30}},None),
                      ({'nested':{'saves':0,'shotsAgainst':26,'goalsAgainst':1}},None),
                      (None,None),([],None)]:
    assert goalie_saves(raw) == expected
    assert stat_value({'league':'NHL','source':'nhl_official_api','raw':raw}, 'goalie_saves') == expected
assert stat_value({'league':'NBA','source':'nhl_official_api','raw':{'shotsAgainst':26,'goalsAgainst':1}},'goalie_saves') is None
with patch('prop_hunter_results_nhl.player_id', return_value=8476461), patch('prop_hunter_results_nhl.http_json', return_value={'gameLog':[{'gameId':2026020196,'gameDate':'2026-10-27','teamAbbrev':'VGK','opponentAbbrev':'LAK','toi':'60:00','shotsAgainst':26,'goalsAgainst':1}]}):
    assert logs_for('Adin Hill')[0]['goalie_saves'] == 25
# A quarantined raw observation cannot be resurrected by the settler fallback.
from datetime import date
from prop_hunter_results_nhl import _native_log_row
from prop_hunter_settler import result_for_value
raw = {'gameId':2026020196,'gameDate':'2026-10-27','teamAbbrev':'VGK',
       'opponentAbbrev':'LAK','toi':'60:00','gameState':'FINAL',
       'saves':28,'shotsAgainst':30,'goalsAgainst':1}
row = _native_log_row('Adin Hill','8476461',raw,date(2026,10,28))
assert row is not None and row['goalie_saves'] is None
assert find_gamelog({'player':'Adin Hill','game_id':row['game_id'],
                     'date':row['game_date'],'league':'NHL'},[row]) == row
assert stat_value(row,'goalie_saves') is None
assert result_for_value(stat_value(row,'goalie_saves'),28.5,'over') == 'no_result'
assert result_for_value(stat_value(row,'goalie_saves'),28.5,'under') == 'no_result'
# Existing populated columns are not part of this narrow raw-only fallback fix.
assert stat_value(dict(row,goalie_saves=28),'goalie_saves') == 28
assert stat_value(dict(row,saves=29),'goalie_saves') == 29
good = _native_log_row('Adin Hill','8476461',dict(raw,saves=29),date(2026,10,28))
assert good['goalie_saves'] == 29
assert stat_value(good,'goalie_saves') == 29
assert result_for_value(stat_value(good,'goalie_saves'),28.5,'over') == 'win'
assert stat_value(dict(row,source='other',goalie_saves=28),'goalie_saves') == 28
assert stat_value(dict(row,goalie_saves=28,raw={'nested':row['raw']}),'goalie_saves') == 28
for mutation in ({'gameId':2026020197},{'source_player_id':'8476462','playerId':'8476461'},
                 {'gameState':'LIVE'},{'toi':'00:00'},{'didNotPlay':True},
                 {'teamAbbrev':'COL'},{'gameDate':'2026-10-28'}):
    # A different/unverified raw record is not proof against the stored count.
    mutated = dict(row,goalie_saves=28,raw=dict(row['raw'],**mutation))
    assert stat_value(mutated,'goalie_saves') == 28, mutation
# A direct save total cannot exceed shots faced, even without goalsAgainst.
partial_raw = dict(raw,saves=31)
partial_raw.pop('goalsAgainst')
partial = _native_log_row('Adin Hill','8476461',partial_raw,date(2026,10,28))
assert partial is not None and partial['goalie_saves'] is None
assert find_gamelog({'player':'Adin Hill','game_id':partial['game_id'],
                     'date':partial['game_date'],'league':'NHL'},[partial]) == partial
assert stat_value(partial,'goalie_saves') is None
for direction in ('over','under'):
    assert result_for_value(stat_value(partial,'goalie_saves'),30.5,direction) == 'no_result'
# Stored normalized values and other sources are outside this raw-only guard.
assert stat_value(dict(partial,goalie_saves=31),'goalie_saves') == 31
assert stat_value(dict(partial,saves=31),'goalie_saves') == 31
assert stat_value(dict(partial,source='other'),'goalie_saves') is None
for valid_saves in (0,29,30):
    valid = _native_log_row('Adin Hill','8476461',dict(partial_raw,saves=valid_saves),date(2026,10,28))
    assert valid['goalie_saves'] == valid_saves
    assert stat_value(valid,'goalie_saves') == valid_saves
print('OFFICIAL NHL GOALIE SAVES TEST PASSED')

from prop_hunter_results_nfl import kicking_stats
assert kicking_stats({'position':'K','fg_made':2,'pat_made':1})['kicking_points'] == 7
assert kicking_stats({'position':'K','fg_made':0,'pat_made':0})['kicking_points'] == 0
assert kicking_stats({'position':'K','fg_made':2})['kicking_points'] is None
assert kicking_stats({'position':'WR','fg_made':2,'pat_made':1}) == {}
assert stat_value({'league':'NFL','raw':{'position':'K','fg_made':0,'pat_made':1}}, 'points') == 1
assert stat_value({'league':'NFL','raw':{'position':'WR','fg_made':0,'pat_made':1}}, 'points') is None
print('NFL OBSERVED KICKER SCORING TEST PASSED')

# Row budget applies to wanted output, never to the league-wide input frame.
import sys, types, os
from prop_hunter_results_nfl import nflreadpy_weekly
class WeeklyFixture:
    def iterrows(self):
        for i in range(6):
            yield i, {'player_display_name':'Unrequested Player','season':2026,'week':1,'team':'NO'}
        for week in (6,7,8):
            yield week + 10, {'player_display_name':'Joey Slye','player_id':'00-0123456','season':2026,
                'week':week,'team':'TEN','opponent_team':'IND','game_id':f'2026_{week:02}_TEN_IND',
                'season_type':'REG','position':'K','fg_made':2,'pat_made':1}
class ScheduleFixture:
    def iterrows(self):
        for w in (6,7,8):
            yield w, {'game_id':f'2026_{w:02}_TEN_IND','season':2026,'week':w,'gameday':f'2026-10-{w:02}',
                      'away_team':'TEN','home_team':'IND','away_score':10,'home_score':20,'game_type':'REG'}
fixture_nfl = types.SimpleNamespace(load_player_stats=lambda **kw:WeeklyFixture(),load_schedules=lambda **kw:ScheduleFixture())
with patch.dict(sys.modules, {'nflreadpy':fixture_nfl}), patch.dict(os.environ,{'NFL_RESULT_ROW_CAP':'2'}):
    late = nflreadpy_weekly([2026], ['Joey Slye'])
    assert [r['week'] for r in late] == ['8','7'], late
    assert all(r['kicking_points'] == 7 and r['game_date'] for r in late)
print('NFL LATE-WEEK ROW BUDGET TEST PASSED')

# Diagnose explicit non-player records without guessing from short real names.
from prop_hunter_pending_audit import classify, evidence_context
assert classify({'player':'ANA Ducks October Standings','market':'points Under 15.5'}, [], {}) == 'unsupported_season_or_fantasy_market'
for label in ('GAME','Total Goals','Total Goals by Colorado Avalanche'):
    assert classify({'player':label,'market':'goals Over 1.5'}, [], {}) == 'unsupported_team_or_game_market'
context_logs = [{'player_name':'Exact Player','normalized_name':'exact player','league':'WNBA','game_date':'2026-08-12'},
                {'player_name':'Exact Player','normalized_name':'exact player','league':'NBA','game_date':'2026-08-13'}]
context_pick = {'player':'Exact Player','league':'WNBA','date':'2026-08-15','market':'points Over 10.5'}
context = evidence_context(context_pick,build_log_index(context_logs))
assert context['loaded_game_dates'] == ['2026-08-12'] and context['loaded_player_rows'] == 1
assert classify(context_pick,context_logs,build_log_index(context_logs)) == 'no_unique_official_game'
assert evidence_context({'player':'Missing'},build_log_index(context_logs))['loaded_player_rows'] == 0
print('PENDING AUDIT SCOPE / EVIDENCE TEST PASSED')

# MLB search has two distinct real Max Muncy identities. Never pick the first.
import prop_hunter_results_mlb as mlb
with patch.object(mlb,'http_json',return_value={'people':[{'id':571970,'fullName':'Max Muncy'},{'id':691777,'fullName':'Max Muncy'}]}):
    assert mlb.find_player('Max Muncy') is None
with patch.object(mlb,'http_json',return_value={'people':[{'id':1,'fullName':'José Ramírez'},{'id':2,'fullName':'Other Player'}]}):
    assert mlb.find_player('Jose Ramirez')['id'] == 1
    assert mlb.find_player('Jose') is None
assert mlb._row_date({'commence_time':'2026-08-16T01:00:00Z','sent_date':'2026-08-14'}).isoformat() == '2026-08-16'
assert mlb._row_date({'raw':{'commence_time':'2026-08-16T01:00:00Z'},'date':'2026-08-14'}).isoformat() == '2026-08-16'
assert mlb._row_date({'commence_time':'bad','sent_date':'2026-08-14'}).isoformat() == '2026-08-14'
print('MLB UNIQUE IDENTITY / EVENT-DATE TEST PASSED')

# Withdrawn DNP/early settlements must not reappear in performance accounting.
from prophunter_results import _performance_rows
valid={'result':'win','stake':.1,'profit':.1,'sport':'NBA'}
invalid=dict(valid,settlement_invalidated=True)
h=[{'picks':[valid,invalid],'kombis':[
    {'type':'ladder','settlement_invalidated':True,'ladder_legs':[valid]},
    {'type':'ladder','result':'pending','settlement_legs':[valid,invalid]},
    {'type':'betbuilder',**invalid}]}]
performance=_performance_rows(h)
assert len(performance)==2 and [r['_bucket'] for r in performance] == ['Singles','Ladders']
print('WITHDRAWN PERFORMANCE ACCOUNTING TEST PASSED')

# Conflict scanner must reject real markers and allow literal grep protection.
from tempfile import TemporaryDirectory
from pathlib import Path
from prop_hunter_daily_control import inspect_workflow
with TemporaryDirectory() as tmp:
    fixture=Path(tmp)/'fixture.yml'
    base='name: fixture\n"on":\njobs:\n  x:\n    runs-on: ubuntu-latest\n    timeout-minutes: 1\n'
    fixture.write_text(base+'    # grep -Eq "^(<<<<<<<|=======|>>>>>>>)" history.json\n')
    assert 'merge-conflict marker' not in inspect_workflow(fixture,'fixture')
    for marker in ('<<<<<<< HEAD','=======','=======   ','>>>>>>> branch'):
        fixture.write_text(base+marker+'\n')
        assert 'merge-conflict marker' in inspect_workflow(fixture,'fixture'),marker
print('WORKFLOW CONFLICT MARKER TEST PASSED')

# The pending audit must never infer a bookmaker void from stale or missing data.
# The old optional writer was removed, so verify the stronger read-only invariant
# in the actual main function, not the presence of the removed grace-period sets.
import ast
audit_source = Path('prop_hunter_pending_audit.py').read_text(encoding='utf-8')
audit_tree = ast.parse(audit_source)
audit_main = next(n for n in audit_tree.body if isinstance(n, ast.FunctionDef) and n.name == 'main')
audit_calls = [n for n in ast.walk(audit_main) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)]
assert not any(n.func.id == 'persist_settlements' for n in audit_calls)
audit_writes = [n for n in audit_calls if n.func.id == 'safe_json_write']
assert len(audit_writes) == 1 and isinstance(audit_writes[0].args[0], ast.Constant)
assert audit_writes[0].args[0].value == 'prop_hunter_pending_audit.json'
assert 'PH_AUTO_VOID_STALE' in audit_source and 'PH_ALLOW_UNVERIFIED_COMBO_VOID' in audit_source
print('AUTO-VOID SAFETY GUARDS PASSED: read-only audit')
