"""Offline NFL tackle totals from existing producer entrypoints; no provider/DB calls."""
import sys
import types
import unittest
from copy import deepcopy
from unittest.mock import patch

import prop_hunter_results_nfl as R
from prop_hunter_nfl_espn import summary_rows

NAME = 'Test Defender'
GAME = '2024_08_MIA_BUF'
EVENT={'id':'123','date':'2024-10-28T00:15:00Z','status':{'type':{'completed':True,'state':'post'}}}

class Frame:
    def __init__(self, rows): self.rows=rows
    def iterrows(self): return enumerate(self.rows)

def weekly(**fields):
    row=dict(season=2024,week=8,game_id=GAME,team='BUF',opponent_team='MIA',
             player_display_name=NAME,player_id='00-0123456',season_type='REG',gameday='2024-10-27',**fields)
    nfl=types.ModuleType('nflreadpy')
    nfl.load_player_stats=lambda **kw: Frame([row])
    nfl.load_schedules=lambda **kw: Frame([dict(season=2024,week=8,away_team='MIA',home_team='BUF',
            game_id=GAME,gameday='2024-10-27',game_type='REG',away_score=20,home_score=21)])
    with patch.dict(sys.modules, {'nflreadpy':nfl}):
        return R.nflreadpy_weekly([2024],[NAME])

def summary(total='7', labels=None, names=None, component='3'):
    labels=['TOT','SOLO'] if labels is None else labels
    group={'name':'defensive','labels':labels,
           'athletes':[{'athlete':{'id':'17','displayName':NAME},'stats':[total,component]}]}
    if names is not None: group['names']=names
    return {'header':{'id':'123','competitions':[deepcopy(EVENT)]},
            'boxscore':{'players':[{'team':{'abbreviation':'BUF'},'statistics':[group]}]}}

def rows(s):
    return summary_rows(s,EVENT,{'test defender'})

class TackleTests(unittest.TestCase):
    def test_weekly_explicit_total_and_zero(self):
        for val in (0,7,7.0,'7'):
            with self.subTest(val=val):
                row=weekly(def_tackles=val)[0]
                self.assertEqual(row['tackles'],int(val))
                self.assertEqual(row['raw']['def_tackles'],val)
                self.assertEqual(row['game_id'],GAME)

    def test_weekly_missing_components_are_not_total(self):
        row=weekly(def_tackles_solo=3,def_tackles_with_assist=2,def_tackle_assists=4)[0]
        self.assertIsNone(row['tackles'])
        self.assertEqual(row['raw']['def_tackle_assists'],4)

    def test_weekly_invalid_totals_unknown(self):
        for bad in (None, True, -1, 1.5, float('nan'), '1,0', '--', '0%', ' 7 '):
            with self.subTest(bad=bad): self.assertIsNone(weekly(def_tackles=bad)[0]['tackles'])

    def test_weekly_component_cannot_exceed_explicit_total(self):
        for key in ('def_tackles_solo','def_tackles_with_assist','def_tackle_assists'):
            with self.subTest(key=key):
                self.assertIsNone(weekly(def_tackles=2,**{key:3})[0]['tackles'])
                self.assertEqual(weekly(def_tackles=0,**{key:0})[0]['tackles'],0)
                self.assertEqual(weekly(def_tackles=2,**{key:None})[0]['tackles'],2)
                self.assertEqual(weekly(def_tackles=2,**{key:'--'})[0]['tackles'],2)

    def test_weekly_dnp_keeps_existing_guard(self):
        self.assertEqual(weekly(def_tackles=0,did_not_play=True),[])

    def test_espn_defensive_only_and_zero(self):
        for val in ('0','7'):
            row=rows(summary(val,names=['totalTackles','soloTackles'],component='0'))[0]
            self.assertEqual(row['tackles'],int(val))
            self.assertEqual(row['raw']['categories']['defensive']['TOT'],val)
            self.assertEqual(row['source'],'espn_nfl_summary')

    def test_espn_missing_ambiguous_and_bad_values(self):
        for val in ('--','1,0','1.5',True,-1,'0%'):
            with self.subTest(val=val):self.assertEqual(rows(summary(val)),[])
        self.assertEqual(rows(summary(labels=['SOLO','AST'])),[])
        self.assertEqual(rows(summary(labels=['TOT','TOT'])),[])
        self.assertEqual(rows(summary(names=['soloTackles','totalTackles'])),[])

    def test_espn_explicit_component_cannot_exceed_total(self):
        for label in ('SOLO','AST'):
            with self.subTest(label=label):
                self.assertEqual(rows(summary('2',labels=['TOT',label],component='3')),[])
                self.assertEqual(rows(summary('0',labels=['TOT',label],component='0'))[0]['tackles'],0)
                self.assertEqual(rows(summary('2',labels=['TOT',label],component='--'))[0]['tackles'],2)
                self.assertEqual(rows(summary('2',labels=['TOT','SACK'],component='9'))[0]['tackles'],2)
        bare=summary('2',labels=['TOT']);bare['boxscore']['players'][0]['statistics'][0]['athletes'][0]['stats']=['2']
        self.assertEqual(rows(bare)[0]['tackles'],2)
        # A contradictory duplicate must not be silently ignored when another row is valid.
        s=summary('2',component='1')
        bad=deepcopy(s['boxscore']['players'][0]['statistics'][0])
        bad['athletes'][0]['stats'][1]='3'
        s['boxscore']['players'][0]['statistics'].append(bad)
        self.assertEqual(rows(s),[])

    def test_espn_unrelated_tot_not_mapped(self):
        s=summary()
        s['boxscore']['players'][0]['statistics'][0]['name']='receiving'
        self.assertEqual(rows(s),[])

    def test_espn_duplicate_disagreement_and_dnp(self):
        s=summary(); g=s['boxscore']['players'][0]['statistics'][0]
        other=deepcopy(g);other['athletes'][0]['stats'][0]='8'
        s['boxscore']['players'][0]['statistics'].append(other)
        self.assertEqual(rows(s),[])
        s=summary();s['boxscore']['players'][0]['statistics'][0]['athletes'][0]['didNotPlay']=True
        self.assertEqual(rows(s),[])

    def test_espn_conflicting_team_and_id(self):
        s=summary()
        other=deepcopy(s['boxscore']['players'][0]); other['team']['abbreviation']='MIA'
        s['boxscore']['players'].append(other)
        self.assertEqual(rows(s),[])
        s=summary(); g=s['boxscore']['players'][0]['statistics'][0]
        other=deepcopy(g['athletes'][0]);other['athlete']['id']='18'
        g['athletes'].append(other)
        self.assertEqual(rows(s),[])

    def test_espn_nonfinal_rejected(self):
        s=summary()
        s['header']['competitions'][0]['status']['type']['completed']=False
        self.assertEqual(rows(s),[])

if __name__=='__main__':unittest.main()
