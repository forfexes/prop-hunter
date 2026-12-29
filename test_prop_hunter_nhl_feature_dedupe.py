"""Offline exact native NHL copy tests; no network or DB writes."""
from copy import deepcopy
from datetime import date,timedelta
from unittest import TestCase,main
from unittest.mock import patch
import prop_hunter_form_windows as win
import prop_hunter_feature_builder as fb
from prop_hunter_shared_utils import norm_name

def row(i,name='Example Player',pid='8471234'):
    day=date(2026,12,1)+timedelta(days=i);gid=f'202602{100+i:04d}'
    return dict(id=i+1,row_id=str(i+1),created_at='old',updated_at='old',sport='HOCKEY',league='NHL',
       player_name=name,normalized_name=norm_name(name),source='nhl_official_api',season='20262027',
       game_id=gid,source_game_id=gid,game_date=day.isoformat(),team='NYR',opponent='CHI',toi='12:00',minutes=12.,
       goals=i%2,assists_hockey=0,hockey_points=i%2,shots_on_goal=i+1,power_play_points=i%2,blocked_shots=1,
       raw=dict(source_player_id=pid,gameId=int(gid),gameDate=day.isoformat(),teamAbbrev='NYR',opponentAbbrev='CHI',
                gameState='OFF',toi='12:00',goals=i%2,assists=0,points=i%2,shots=i+1,powerPlayPoints=i%2,blockedShots=1))
def duplicate(r):
    return {**deepcopy(r),'id':999,'row_id':'alias','created_at':'new','updated_at':'new','season':'20272028'}

class NativeNHLFeatureTests(TestCase):
    def test_exact_native_duplicate_deterministic_no_mutation(self):
        r=row(0);d=duplicate(r);original=deepcopy([r,d])
        for rows in ([r,d],[d,r]):
            selected,counts=win.nhl_unique_feature_rows(rows)
            self.assertEqual(selected,[r]);self.assertEqual(counts['collapsed_rows'],1)
        self.assertEqual([r,d],original)
    def test_verified_exact_group_contradictions_block(self):
        r=row(0)
        for k,v in [('minutes',None),('goals',2),('power_play_points',True),('minutes',12),('shots_on_goal',None),
                    ('raw',{**r['raw'],'minutes':13}),('raw',{**r['raw'],'unrelated_field':True})]:
            with self.subTest(k=k,v=v):
                d={**duplicate(r),k:v}
                out,c=win.nhl_unique_feature_rows([r,d])
                self.assertIsNone(out);self.assertEqual(c['exact_native_conflict_groups'],1)
        d=duplicate(r);del d['blocked_shots']
        self.assertIsNone(win.nhl_unique_feature_rows([r,d])[0])
    def test_unproven_and_cross_source_duplicates_untouched(self):
        r=row(0)
        for k,v in [('source','nhl_official_boxscore_backfill'),('game_date','2026-12-02'),('game_date','2026-12-01T00:00:00Z'),
                    ('source_game_id','2026029999'),('raw',{**r['raw'],'gameId':2026029999}),
                    ('raw',{**r['raw'],'gameDate':'2026-12-02'}),('team','BOS'),('opponent','LAK'),
                    ('raw',{**r['raw'],'playerId':8479999}),('raw',{})]:
            with self.subTest(k=k,v=v):
                d={**duplicate(r),k:v}
                out,c=win.nhl_unique_feature_rows([r,d])
                self.assertEqual(out,[r,d]);self.assertEqual(c['collapsed_rows'],0)
        bad={**r,'game_id':'2026010100','source_game_id':'2026010100','raw':{**r['raw'],'gameId':2026010100}}
        self.assertEqual(win.nhl_unique_feature_rows([bad,duplicate(bad)])[0],[bad,duplicate(bad)])
    def test_broader_ambiguity_is_only_diagnostic(self):
        r=row(0);other=row(1,pid='8471235')
        out,c=win.nhl_unique_feature_rows([r,other])
        self.assertEqual(out,[r,other]);self.assertEqual(c['multi_id_profiles'],1)
        same={**row(1),'game_date':r['game_date']}
        out,c=win.nhl_unique_feature_rows([r,same])
        self.assertEqual(out,[r,same]);self.assertEqual(c['same_day_multi_game_profiles'],1)
        unknown={**r,'raw':{}}
        self.assertEqual(win.nhl_unique_feature_rows([unknown])[0],[unknown])
    def test_equal_but_unmeasured_duplicate_not_collapsed(self):
        r=row(0);r['minutes']=None
        self.assertEqual(win.nhl_unique_feature_rows([r,duplicate(r)])[0],[r,duplicate(r)])
    def test_actual_feature_builder(self):
        base=[row(i) for i in range(16)]
        mlb=dict(sport='BASEBALL',league='MLB',player_name='Other Player',normalized_name='other player',game_id='1',game_date='2026-11-01',hits=1)
        def run(rows):
            output=[];logs=[]
            with patch.dict(__import__('os').environ,{'PH_FEATURE_LEAGUE':''},clear=False):
                with patch.object(fb,'select_form_rows',lambda rows,league:win.select_form_rows(rows,league,'2026-12-29')),patch.object(fb,'form_context',lambda rows,league:win.form_context(rows,league,'2026-12-29')),patch.object(fb,'now_iso',lambda:'fixed'),patch.object(fb,'load_feature_logs',lambda scope:deepcopy(rows)),patch.object(fb,'safe_json_write',lambda path,obj:output.extend(obj)),patch.object(fb,'upsert_rows',lambda *a,**k:None),patch.object(fb,'log',lambda s:logs.append(s)):
                    fb.main()
            return {x['normalized_name']:x for x in output},logs
        clean,_=run(base+[mlb])
        d=duplicate(base[-1])
        actual,logs=run(base+[d,mlb])
        self.assertEqual(actual,clean)
        self.assertTrue(any('collapsed_rows=1' in s for s in logs))
        bad={**d,'minutes':None}
        actual,logs=run(base+[bad,mlb])
        conflict=actual['example player']
        self.assertEqual(conflict['games_total'],0);self.assertEqual(conflict['features']['historical_last_15'],{})
        self.assertEqual(conflict['features']['retained_games_total'],0)
        self.assertTrue(conflict['features']['nhl_native_history_rejected'])
        self.assertEqual(actual['other player'],clean['other player'])
        past=[]
        for i in range(10):
            p=row(i);p['season']='20252026';p['game_date']=p['game_date'].replace('2026','2025',1)
            p['game_id']=p['game_id'].replace('2026','2025',1);p['source_game_id']=p['game_id']
            p['raw'].update(gameId=int(p['game_id']),gameDate=p['game_date'])
            past.append(p)
        hist,_=run(past+[duplicate(p) for p in past])
        self.assertEqual(hist['example player']['games_total'],0)
        self.assertEqual(hist['example player']['features']['retained_games_total'],10)
        distinct,_=run(base+[row(0,name='E. Player')])
        self.assertEqual(distinct['e. player']['games_total'],1)
        self.assertEqual(distinct['example player']['games_total'],15)

if __name__=='__main__':main()
