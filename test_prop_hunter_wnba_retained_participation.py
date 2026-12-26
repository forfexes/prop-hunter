"""Offline proof for retained WNBA participation in actual settlement and form paths."""
import ast
import logging
import os
import re
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from prop_hunter_basketball_boxscore import wnba_measured_participation
from prop_hunter_form_windows import form_context
import prop_hunter_feature_builder as F
import prop_hunter_form_windows as FW
import prop_hunter_settler as S
import prophunter_results as R

_HTTP_GUARD = patch("requests.adapters.HTTPAdapter.send",
                    side_effect=AssertionError("offline WNBA retained-row test — HTTP forbidden"))

def setUpModule():
    _HTTP_GUARD.start()

def tearDownModule():
    _HTTP_GUARD.stop()


def game(i=0, minutes=23, raw_minutes=23, **kw):
    day=date(2026,8,20)-timedelta(days=i)
    gid=str(401910001-i)
    return dict(sport="BASKETBALL", league="WNBA", source="espn_summary_backfill",
                player_name="Observed Player", normalized_name="observed player",
                season="2026", game_id=gid, source_game_id=gid, game_date=day.isoformat(),
                minutes=minutes, points=0, rebounds=5, assists=2, steals=0, blocks=0,
                raw={"stat_map":{"MIN":raw_minutes,"PTS":0,"REB":5,"AST":2,"STL":0,"BLK":0},
                     "athlete_id":"123", "start_time_utc":day.isoformat()+"T22:00:00Z"}, **kw)


def pick(gl):
    return dict(league="WNBA", sport="WNBA", player="Observed Player", game_id=gl["game_id"],
                date=gl["game_date"], market="Points Under 0.5", side="under",
                line=.5, dedup_key="fixture", status="pending")


def load_core(rows, calls):
    names={"enrich_gamelogs_fairprob","_basket_binary_special","_binary_history_identity"}
    source=Path(__file__).with_name("prophunter_core_1391.py").read_text()
    nodes=[n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name in names]
    class Query:
        @property
        def not_(self):return self
        def table(self,*a):return self
        def select(self,*a):return self
        def in_(self,*a):return self
        def eq(self,*a):return self
        def is_(self,*a):return self
        def order(self,*a,**kw):return self
        def limit(self,*a):return self
        def execute(self):
            calls.append("read")
            return SimpleNamespace(data=rows)
    ns=dict(_sb_read=lambda:Query(),_GAMELOG_CACHE={},norm_name=lambda x:str(x).lower(),
            log=logging.getLogger("wnba-form"),os=os,re=re,datetime=datetime,timezone=timezone)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),"actual-core","exec"),ns)
    return ns["enrich_gamelogs_fairprob"]


class RetainedWNBA(unittest.TestCase):
    def test_participation_requires_finite_positive_normalized_and_observed_minutes(self):
        for bad in (None,0,"0",False,True,-1,"nan","inf","2%",float("nan"),float("inf")):
            with self.subTest(bad=bad):
                self.assertFalse(wnba_measured_participation(game(minutes=bad,raw_minutes=bad)))
                self.assertFalse(wnba_measured_participation(game(minutes=23,raw_minutes=bad)))
        self.assertTrue(wnba_measured_participation(game(minutes=23,raw_minutes="23")))
        self.assertFalse(wnba_measured_participation(game(minutes=23,raw_minutes=24)))
        self.assertFalse(wnba_measured_participation(game(didNotPlay=True)))
        g=game()
        g["raw"].pop("stat_map")
        self.assertFalse(wnba_measured_participation(g))
        g=game()
        g["raw"]["did_not_play"]=True
        self.assertFalse(wnba_measured_participation(g))

    def test_actual_settlement_exact_id_and_stats_refuse_unplayed_without_dnp(self):
        valid=game()
        for invalid in (game(minutes=0,raw_minutes=0),game(minutes=None,raw_minutes=None),
                        game(minutes=23,raw_minutes=22),game(didNotPlay=True)):
            self.assertIsNone(S.find_gamelog(pick(invalid),[invalid]))
            for stat in ("points","rebounds","double_double"):
                self.assertIsNone(S.stat_value(invalid,stat))
                self.assertEqual(S.result_for_value(S.stat_value(invalid,stat),.5,"under"),"no_result")
        self.assertEqual(S.find_gamelog(pick(valid),[valid]),valid)
        self.assertEqual(S.stat_value(valid,"points"),0)
        self.assertEqual(S.result_for_value(S.stat_value(valid,"points"),.5,"under"),"win")
        # Do not erase duplicate fixture ambiguity by silently discarding its bad row.
        self.assertIsNone(S.find_gamelog(pick(valid),[valid,game(minutes=0,raw_minutes=0)]))
        # NBA behavior is not affected by the WNBA-specific guard.
        self.assertEqual(S.stat_value(dict(valid,league="NBA",minutes=0),"points"),0)

    def test_reporter_rejects_stale_unplayed_result_without_rewriting_snapshot(self):
        for gl,expected in [(game(),True),(game(minutes=0,raw_minutes=0),False),
                            (game(minutes=None,raw_minutes=None),False)]:
            row=dict(result="win",actual_value=0,game_id=gl["game_id"],result_raw=gl,
                     pick_raw=pick(gl))
            snapshot=repr(row)
            self.assertEqual(R._wnba_result_participation_proven(row),expected)
            indexes=R._index_results([row])
            self.assertEqual(tuple(map(len,indexes)),(int(expected),int(expected)))
            self.assertEqual(repr(row),snapshot)
        self.assertTrue(R._wnba_result_participation_proven(
            dict(result="withdrawn",pick_raw=pick(game()))))

    def test_actual_form_keeps_invalid_slots_no_older_substitution_or_extra_read(self):
        rows=[game(i) for i in range(16)]
        rows[0]=game(0,minutes=0,raw_minutes=0)
        rows[1]=game(1,minutes=None,raw_minutes=None)
        rows[15]["rebounds"]=99
        p=SimpleNamespace(player="Observed Player",market="Rebounds",sport="WNBA",point=4.5,
            odds=2.0,direction="over",commence_time="2026-08-21T02:00:00Z",enrichment="",
            features={"gamelog_l15_hits":15,"gamelog_l10_n":10,"gamelog_l10_hits":10,"gamelog_l10_rate":1.0})
        calls=[]
        load_core(rows,calls)([p])
        self.assertEqual(calls,["read"])
        self.assertEqual(p.features["gamelog_l15_n"],13)
        self.assertEqual(p.features["form_current_games"],13)
        self.assertEqual(p.features["form_games_available"],13)
        self.assertTrue(p.features["gamelog_prob_rejected"])
        self.assertEqual(p.features["gamelog_skip_reason"],"wnba_unproven_participation")
        for key in ("gamelog_l15_hits","gamelog_l10_n","gamelog_l10_hits","gamelog_l10_rate","recent_form"):
            self.assertNotIn(key,p.features)
        # A valid exact 15-window remains valid without extra reads.
        clean=[game(i) for i in range(16)]
        calls=[]
        p.features={}
        load_core(clean,calls)([p])
        self.assertEqual(calls,["read"])
        self.assertEqual(p.features["gamelog_l15_n"],15)
        self.assertEqual(p.features["gamelog_l15_hits"],15)

    def test_legacy_direct_ml_wnba_never_calls_nba_sources_or_tracking_db(self):
        from unittest.mock import Mock
        source=Path(__file__).with_name("prophunter_core_1391.py").read_text()
        names={"player_ml_probability","compute_player_features"}
        nodes=[n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name in names]
        self.assertEqual({n.name for n in nodes},names)
        games=[{"pts": 10 if i%2 else 20} for i in range(15)]
        primary, fallback = Mock(return_value=games), Mock(return_value=games)
        tracking=Mock(return_value=None)
        ns=dict(fetch_nba_api_gamelogs=primary,fetch_nba_player_gamelogs=fallback,
                _get_sb=tracking,log=logging.getLogger("direct-ml"))
        exec(compile(ast.Module(body=nodes,type_ignores=[]),"actual-direct-ml","exec"),ns)
        predict=ns["player_ml_probability"]
        for league in ("WNBA","wnba"," WNBA "):
            self.assertIsNone(predict("Same Name",league,"Points",12.5))
        primary.assert_not_called()
        fallback.assert_not_called()
        tracking.assert_not_called()
        # NBA behavior remains reachable: exact existing source then fallback,
        # with the same model function and mocked tracking client.
        actual=predict("Same Name","NBA","Points",12.5)
        self.assertIsNotNone(actual)
        primary.assert_called_once_with("Same Name")
        fallback.assert_not_called()
        tracking.assert_called_once_with()
        primary.reset_mock()
        primary.return_value=[]
        tracking.reset_mock()
        self.assertEqual(predict("Same Name","NBA","Points",12.5), actual)
        primary.assert_called_once_with("Same Name")
        fallback.assert_called_once_with("Same Name")
        tracking.assert_called_once_with()

    def test_feature_values_and_volume_ignore_unknown_slots_without_data_writes(self):
        rows=[game(i) for i in range(16)]
        rows[0]=game(0,minutes=0,raw_minutes=0)
        rows[1]=game(1,minutes=None,raw_minutes=None)
        rows[0]["rebounds"]=99
        rows[1]["rebounds"]=99
        rows[15]["rebounds"]=99
        self.assertEqual(form_context(rows,"WNBA","2026-08-21")["form_games_available"],13)
        self.assertIsNone(F.val(rows[0],"rebounds"))
        self.assertIsNone(F.volume_value(rows[1],"minutes"))
        class Clock(datetime):
            @classmethod
            def now(cls,tz=None):return datetime(2026,8,21,tzinfo=timezone.utc)
        saved=[]
        with patch.object(FW,"datetime",Clock), \
             patch.object(F,"load_feature_logs",return_value=rows), \
             patch.object(F,"safe_json_write"), \
             patch.object(F,"upsert_rows",side_effect=lambda table,batch,key:saved.extend(batch)):
            F.main()
        self.assertEqual(len(saved),1)
        f=saved[0]["features"]
        self.assertEqual(f["games_total"],13)
        self.assertEqual(f["retained_games_total"],15)
        self.assertEqual(f["historical_last_15"]["rebounds_avg"],5)
        self.assertEqual(f["last_15"]["rebounds_avg"],5)
        self.assertEqual(f["role_volume"]["last_5"]["minutes_n"],3)


if __name__=="__main__":
    unittest.main()
