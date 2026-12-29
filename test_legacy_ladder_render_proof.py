"""Legacy ladder proof transport regression, synthetic offline source rows."""
import ast
import json
import re
import os
import sys
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Tuple
from types import SimpleNamespace

def extract(path, names, env):
    tree=ast.parse(Path(path).read_text())
    funcs=[node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in names]
    exec(compile(ast.Module(body=funcs,type_ignores=[]),path,"exec"),env)

def never(*args,**kwargs):
    raise AssertionError("unexpected Telegram request")

def run(path="prophunter_results.py"):
    env={"Any":Any,"Optional":Optional,"Tuple":Tuple,"json":json,"re":re,"os":os,
         "datetime":datetime,"timezone":timezone,"CLOSED":{"win","won","loss","lost","push","void"},
         "_combo_leg_context":lambda combo,source,all_legs,context_picks:dict(source),
         "_settlement_ready_time":lambda leg:True,
         "_combo_leg_result":lambda leg,*args,**kwargs:({"actual_value":21}, "loss" if leg["point"]<21 else "win"),
         "_EDIT_STATE":{},"TG_TOKEN":"mock","TG_CHAT":"","TIMEOUT":1,"_original_photo_caption_only":lambda *a:False,
         "requests":SimpleNamespace(post=never)}
    extract(path,{"_settle_combo","_leg_rows","_record_combo_leg","_settle_proven_losing_accumulator","_archived_formula_profit_is_null","_profit_for","_to_float","_combo_snapshot","_result_pick","_card_visual_with_history","_legacy_ladder_settled_rungs","_result_context","_line_of_pick","_norm","_explicit_combo_side","_commence_dt","_edit_message"},env)
    extract("prop_hunter_image_cards.py",{"_result_text"},env)
    fixture=dict(game="A @ B",event_id="evt",date="2026-12-01",commence_time="2026-12-01T00:00:00Z",player="Example Player",sport="NBA",nba_player_id=112233,event_source="sports_feed")
    rungs=[dict(fixture,market="Points",point=p,direction="under",odds=1.9,stake=1.0) for p in (19.5,21.5,23.5)]
    ladder=dict(fixture,type="ladder",ladder_legs=deepcopy(rungs),leg_details=[],result="pending")
    image=dict(fixture,type="ladder",leg_details=[],picks=deepcopy(rungs))
    assert env["_settle_combo"](ladder,{},{}),ladder
    assert [leg["result"] for leg in ladder["settlement_legs"]]==["loss","win","win"],ladder
    assert ladder["leg_details"]==[] and not any(leg.get("result") for leg in ladder["ladder_legs"])
    visual=env["_card_visual_with_history"](image,ladder)
    assert [leg["point"] for leg in visual["leg_details"]]==[19.5,21.5,23.5]
    assert all(leg["odds"]==1.9 for leg in visual["leg_details"])
    assert [env["_result_text"](leg) for leg in visual["leg_details"]]==[
        "Ist: 21 · VERLOREN","Ist: 21 · GEWONNEN","Ist: 21 · GEWONNEN"],visual
    assert image["leg_details"]==[] and not any(leg.get("result") for leg in rungs)
    normal=dict(ladder,leg_details=ladder["settlement_legs"])
    assert env["_card_visual_with_history"](image,normal)["leg_details"]==normal["leg_details"]
    open_ladder=dict(type="ladder",ladder_legs=rungs,leg_details=[])
    assert env["_card_visual_with_history"](image,open_ladder)["leg_details"]==rungs

    def blocked(bad, img=image):
        v=env["_card_visual_with_history"](img,bad)
        assert v.get("_legacy_ladder_proof_unverified") is True,v
        assert env["_edit_message"](2,"summary","-3",image_pick=v) is False
        assert env["_EDIT_STATE"]["reason"]=="legacy_ladder_proof_unverified"
    for field,value in (("event_id","other"),("point",10.5),("direction","over"),("player","Other Player"),("market","Rebounds"),("odds",2.1),("actual_value",17),("result","pending")):
        bad=deepcopy(ladder);bad["settlement_legs"][0][field]=value
        blocked(bad)
    bad=deepcopy(ladder);bad["settlement_legs"].pop()
    blocked(bad)
    bad=deepcopy(ladder);img=deepcopy(image)
    for lane in (bad["settlement_legs"],bad["ladder_legs"],img["picks"]): lane[1]=deepcopy(lane[0]);lane[1]["odds"]=2.1
    blocked(bad,img)
    bad=deepcopy(ladder);bad["result"]="loss";blocked(bad)
    for field,value in (
        ("nba_player_id", 999999), ("game_id","competing-event"), ("source_game_id","competing-native-fixture"),
        ("event_source","different_feed"), ("event_provider","different_feed"), ("raw",{"nba_player_id":99999}), ("features",{"source_game_id":"other"}), ("nba_player_id",-3), ("player_id",True), ("point",float("nan")),
        ("point",True), ("line",72.0), ("actual_value",float("nan")), ("actual_value",False),
        ("actual_value",-1), ("odds",True), ("stake",float("nan"))):
        bad=deepcopy(ladder);bad["settlement_legs"][0][field]=value
        blocked(bad)
    # The quote source and the parent source are not fixture namespaces.
    img=deepcopy(image);good=deepcopy(ladder)
    img["source"]="bookmaker";img["picks"][0]["provider"]="quote_provider"
    good["source"]="prophunter";good["settlement_legs"][0]["provider"]="settlement_provider"
    assert not env["_card_visual_with_history"](img,good).get("_legacy_ladder_proof_unverified")
    # Closed legacy history can lack the leg_details key entirely. Original
    # image rungs must not escape overlay merely because they were nonempty.
    good.pop("leg_details")
    img["leg_details"]=deepcopy(rungs)
    assert env["_card_visual_with_history"](img,good)["leg_details"][0]["result"]=="loss"
    img["leg_details"][0].update(result="loss",actual_value=21)
    assert env["_card_visual_with_history"](img,good)["leg_details"][1]["result"]=="win"
    img["leg_details"][0].update(result="win")
    blocked(good,img)
    # Generic event aliases require independently coherent dedicated namespace.
    img=deepcopy(image);bad=deepcopy(ladder)
    for parent in (img,bad): parent.pop("event_source")
    for lane in (img["picks"],bad["ladder_legs"],bad["settlement_legs"]):
        for row in lane: row.pop("event_source")
    blocked(bad,img)
    # A name-only archive is not sufficient for legacy result transport.
    img=deepcopy(image);bad=deepcopy(ladder)
    for lane in (bad["settlement_legs"],bad["ladder_legs"],img["picks"]):
        for r in lane: r.pop("nba_player_id")
    blocked(bad,img)
    # Invalid legacy proof blocks BOTH media and caption before any HTTP request.
    env["_original_photo_caption_only"]=lambda *a:True
    bad=deepcopy(ladder);bad["settlement_legs"][0]["nba_player_id"]=999
    blocked(bad)
    print("PASS: 1 production legacy ladder regression, normal/open unchanged; 32 invalid variants blocked before transport.")



def run_real_integration():
    import requests
    import tempfile
    from contextlib import chdir
    from unittest.mock import patch
    # No cache files in the checkout: this real integration runs isolated.
    with tempfile.TemporaryDirectory() as temp, chdir(temp), \
         patch.object(requests.sessions.Session, "request", side_effect=AssertionError("network forbidden")):
        import prophunter_results as r
        fixture=dict(game="A @ B", event_id="evt", event_source="observed_fixture_feed",
                     date="2026-12-01", commence_time="2026-12-01T00:00:00Z",
                     player="Example Player", sport="NBA", nba_player_id=112233)
        legs=[dict(fixture,market="Points",point=p,direction="under",odds=1.9,stake=1.0)
              for p in (19.5,21.5,23.5)]
        original=dict(fixture,type="ladder",leg_details=deepcopy(legs),picks=deepcopy(legs))
        formatter={}
        extract(str(Path(r.__file__).with_name("prop_hunter_image_cards.py")),{"_result_text"},formatter)
        def row(leg, status, value, raw):
            return dict(result_id="synthetic-"+str(leg["point"]), game_id="evt",
                        pick_raw=deepcopy(leg), result=status, actual_value=value,
                        result_raw=raw)
        def settle(rows):
            ladder=dict(fixture,type="ladder",ladder_legs=deepcopy(legs),result="pending")
            # Only time is mocked; context, index, exact matching, grade and overlay are real.
            with patch.object(r,"_settlement_ready_time",return_value=True):
                assert r._settle_combo(ladder,*r._index_results(rows,preserve_explicit_dnp=True),[]),ladder
            visual=r._card_visual_with_history(original,ladder)
            assert not visual.get("_legacy_ladder_proof_unverified"),visual
            return [formatter["_result_text"](leg) for leg in visual["leg_details"]]
        # One retained stat result is enough for the exact matching other rungs.
        observed=dict(source="nba_api",game_id="evt",points=21,minutes=30)
        assert settle([row(legs[1],"win",21,observed)]) == [
            "Ist: 21 · VERLOREN","Ist: 21 · GEWONNEN","Ist: 21 · GEWONNEN"]
        # Independently retained explicit DNP on every exact rink/rung; never zero actuals.
        dnp=dict(source="espn_summary",game_id="evt",did_not_play=True,void_reason="dnp")
        assert settle([row(leg,"void",None,dnp) for leg in legs]) == ["NICHT EINGESETZT"]*3
        print("PASS real retained-source matching and explicit DNP through actual settlement and original label paths")


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv)>1 else "prophunter_results.py")
    if len(sys.argv)==1:
        run_real_integration()
