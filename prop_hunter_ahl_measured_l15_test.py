"""Actual AHL form enrichment and feature value regression, no I/O."""
import ast
from datetime import date, datetime, timedelta, timezone
import logging
import os
from pathlib import Path
import re
from types import SimpleNamespace
from unittest.mock import patch

import prop_hunter_form_windows as fw
import prop_hunter_feature_builder as fb

REFERENCE = "2026-12-26T22:00:00Z"


def row(i=0, **overrides):
    day = (date(2026,12,25)-timedelta(days=i)).isoformat()
    gid = str(10000+i)
    return dict(league="AHL",sport="ICE_HOCKEY",source="ahl_hockeytech_profile",
                player_name="Fixture",normalized_name="fixture",season="92",game_id=gid,
                source_game_id=gid,game_date=day,goals=1,assists_hockey=0,hockey_points=1,
                shots_on_goal=2,raw=dict(player_id="17",game_id=gid,game_date=day,game="AAA @ BBB",
                                         hockeytech_season_id=92,
                                         source_stat_cells=dict(goals="1",assists="0",points="1",shots="2")),
                **{}) | overrides


def legacy(i=0):
    r=row(i)
    for key in ("game_id","game_date","source_stat_cells"):
        r["raw"].pop(key)
    return r


def source_functions():
    names={"enrich_gamelogs_fairprob","_basket_binary_special","_binary_history_identity"}
    tree=ast.parse(Path("prophunter_core_1391.py").read_text())
    functions=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in names]
    assert {node.name for node in functions} == names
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
        def execute(self):return SimpleNamespace(data=source["rows"])
    source={"rows":[]}
    ns=dict(_sb_read=lambda:Query(),_GAMELOG_CACHE={},norm_name=lambda x:"fixture",
            log=logging.getLogger("ahl-form"),os=os,re=re,datetime=datetime,timezone=timezone)
    exec(compile(ast.Module(body=functions,type_ignores=[]),"production-ahl-form","exec"),ns)
    return ns,source


def prop(market,features=None):
    return SimpleNamespace(player="Fixture",market=market,sport="AHL",point=.5,odds=2.,
        direction="over",commence_time=REFERENCE,enrichment="",features=features or {})


def test_cells_and_native_identity():
    assert fw.ahl_measured_value(row(), "goals")==1
    assert fw.ahl_measured_value(row(), "assists_hockey")==0
    assert fw.ahl_measured_value(row(), "hockey_points")==1
    assert fw.ahl_measured_value(legacy(), "goals") is None
    assert fw.ahl_measured_value(legacy(), "assists_hockey") is None
    assert fw.ahl_measured_value(legacy(), "hockey_points") is None
    assert fw.ahl_measured_value(legacy(), "shots_on_goal")==2
    assert fw.ahl_measured_value(legacy()|{"shots_on_goal":True}, "shots_on_goal") is None
    assert fw.ahl_measured_value(legacy()|{"shots_on_goal":2.5}, "shots_on_goal") is None
    assert fw.ahl_measured_value(row(source_game_id="12"), "goals") is None
    r=row();r["raw"]["game_id"]="123"
    assert fw.ahl_measured_value(r,"goals") is None
    r=row();r["raw"]["source_stat_cells"]["goals"]="2"
    assert fw.ahl_measured_value(r,"goals") is None
    assert fw.ahl_measured_value(r,"hockey_points") is None
    assert fw.ahl_measured_value(r,"shots_on_goal")==2
    r=row();r["raw"]["source_stat_cells"]["shots"]=None
    assert fw.ahl_measured_value(r,"shots_on_goal") is None


def test_windows():
    rows=[row(i) for i in range(15)]
    alias=row(0,season="90");alias["raw"]["hockeytech_season_id"]=90
    assert len(fw.ahl_native_window(rows+[alias],REFERENCE))==15
    conflict=row(0,season="90",goals=5);conflict["raw"]["hockeytech_season_id"]=90
    assert fw.ahl_native_window(rows+[conflict],REFERENCE)==[]
    other=row(0,game_id="30000",source_game_id="30000");other["raw"]["game_id"]="30000"
    assert fw.ahl_native_window(rows+[other],REFERENCE)==[]
    wrong=row(14);wrong["raw"]["player_id"]="777"
    assert fw.ahl_native_window(rows[:14]+[wrong],REFERENCE)==[]
    assert fw.ahl_native_window(rows[:8],REFERENCE,limit=15)==rows[:8]


def test_production_enrichment():
    ns,source=source_functions()
    source["rows"]=[row(i) for i in range(15)]
    for market,hits in (("Points",15),("Assists",0),("Goals",15),("Shots on Goal",15)):
        p=prop(market)
        ns["enrich_gamelogs_fairprob"]([p])
        assert p.features["gamelog_l15_n"]==15,p.features
        assert p.features["gamelog_l15_hits"]==hits,p.features
    # Previously cached proof cannot hide a new unknown latest game;
    # the sixteenth game is not substituted for it.
    source["rows"]=[legacy(0)]+[row(i) for i in range(1,16)]
    p=prop("Goals",{"gamelog_l15_n":15,"gamelog_l15_hits":15,"gamelog_l10_hits":10})
    ns["enrich_gamelogs_fairprob"]([p])
    assert p.features["gamelog_l15_n"]==14 and p.features["gamelog_prob_rejected"],p.features
    assert "gamelog_l15_hits" not in p.features and "gamelog_l10_hits" not in p.features
    source["rows"]=[legacy(i) for i in range(15)]
    p,q=prop("Points"),prop("Shots on Goal")
    ns["enrich_gamelogs_fairprob"]([p,q])
    assert p.features["gamelog_l15_n"]==0 and p.features["gamelog_prob_rejected"],p.features
    assert q.features["gamelog_l15_n"]==15 and q.features["gamelog_l15_hits"]==15,q.features


def test_feature_builder():
    assert fb.val(legacy(),"goals") is None
    assert fb.val(legacy(),"shots_on_goal")==2
    assert fb.avg([row(),legacy(1)],"goals") is None
    assert fb.hit([row(),legacy(1)],"hockey_points",.5) is None
    assert fb.avg([row(),row(1)],"goals")==1
    saved=[]
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return datetime(2026,12,26,22,tzinfo=timezone.utc)
    alias=row(0,season="90");alias["raw"]["hockeytech_season_id"]=90
    logs=[row(i) for i in range(1,15)]+[row(),alias]
    with patch.object(fw,"datetime",Clock),patch.object(fb,"load_feature_logs",return_value=logs),patch.object(fb,"safe_json_write"),patch.object(fb,"upsert_rows",side_effect=lambda table,batch,key:saved.extend(batch)):
        fb.main()
    assert len(saved)==1 and saved[0]["games_total"]==15,saved
    assert saved[0]["features"]["retained_games_total"]==15
    assert saved[0]["features"]["last_15"]["goals_avg"]==1


if __name__=="__main__":
    test_cells_and_native_identity()
    test_windows()
    test_production_enrichment()
    test_feature_builder()
    print("AHL MEASURED NATIVE L15: 4 regression groups passed")
