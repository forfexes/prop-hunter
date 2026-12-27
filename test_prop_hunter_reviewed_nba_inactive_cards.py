"""Offline retained-original fixture and strict reporter regression.
Fixture values from public retained history at Main 8a4be6093a482ca25717160c28066f840339f42a,
lines603473+603609, original messages3397/3399 at608132+608384.
No DB, Telegram or provider calls."""
import ast
import copy
import re
import sys
import typing
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
import pytest
from test_prop_hunter_reviewed_nba_inactive import run

TREE = ast.parse(Path(__file__).with_name("prophunter_results.py").read_text())
NAMES = {"_norm","_to_float","_result_status","_profit_for","_reviewed_nba_inactive_target",
         "_reviewed_nba_history_identity","_reviewed_nba_inactive_card","_reviewed_george_card_proof",
         "_merge_single","_status_icon","_decorate_card","_card_visual_text","_edit_card_settlement",
         "_card_visual_with_history","_card_pick","_sync_pick_table"}

def reporter(monkeypatch, original, result):
    calls=[]
    source=result["result_raw"]
    monkeypatch.setitem(sys.modules,"prop_hunter_settler",SimpleNamespace(
        _reviewed_george_dnd=lambda value:source if value==result["pick_raw"] else None))
    ctx=dict(vars(typing),re=re,datetime=datetime,timezone=timezone,timedelta=timedelta,
             CLOSED={"void"},_settlement_ready_time=lambda _:True,
             _decorate_single=lambda *a:False,_decorate_combo=lambda *a:False,
             _skip_unproven_historical_caption=lambda *a:False,_nfl_nhl_card_leagues=lambda _:False,_original_photo_caption_only=lambda _:False,
             _edit_message=lambda *a,**k:calls.append((a,k)) or True,
             SUPABASE_URL="mock",SUPABASE_KEY="mock")
    exec(compile(ast.Module(body=[n for n in TREE.body if isinstance(n,ast.FunctionDef)
                                  and n.name in NAMES],type_ignores=[]),"reporter-entry","exec"),ctx)
    return ctx,calls

@pytest.fixture(params=[
   (2437,3397,"Tyler Herro","points",17.5,"34976406","Milwaukee Bucks @ San Antonio Spurs",
     "2026-12-22T01:00:00+00:00","2026-12-21T15:04:48.943979+00:00"),
   (2439,3399,"Darius Garland","assists",6.5,"34975441","Denver Nuggets @ Los Angeles Clippers",
     "2026-12-22T03:30:00+00:00","2026-12-21T15:04:48.943994+00:00"),
])
def original(request):
    i,msg,name,stat,line,event,game,start,created=request.param; market=f"{stat} Over {line}"
    raw=dict(source_event_id=event,game=game,commence_time=start)
    history=dict(date="2026-12-21",player=name,market=market,line=line,point=line,sport="NBA",
                 odds=1.77,stake=1.0,direction="over",game=game,event_id=event,game_id=event,
                 commence_time=start,raw=raw,dedup_key=f"{name.lower()}|{market.lower()}|{line}|over",
                 result="pending",profit=None)
    db=history|dict(id=i,player_name=name,pick_type="single",source_game_id=event,sent_date="2026-12-21",
                    _source_table="prop_hunter_picks",_source_tables=["prop_hunter_picks"],status="pending")
    image=dict(type="single",player=name,market=market,direction="over",point=line,odds=1.77,
               stake=1.0,game=game,source_sport="NBA",sport="NBA",date="2026-12-21",commence_time=start,
               features=dict(source_event_id=event,commence_time=start),result="pending",actual_value=None,
               profit=None,leg_details=None,picks=[],_owner_layered_original_v1=True,
               _owner_single_master_20261122=True,_owner_single_centered_20261125=True)
    card=dict(message_id=msg,chat_id="-1003861013124",created_at=created,card_kind="single",
              media_type="photo",pick_keys=[history["dedup_key"]],combo_ids=[],image_pick=image,
              text=f"{name}\n{game}\n{market} @1.77 → 1.0u\n🏁 Auswertung: ⏳ offen\n@prophunter")
    return history,db,card

def test_reviewed_original_card(original,monkeypatch):
    hist,db,card=copy.deepcopy(original)
    out,_=run(db,monkeypatch); assert len(out)==1
    row=out[0]; ctx,calls=reporter(monkeypatch,hist,row)
    assert ctx["_merge_single"](hist,row)
    assert hist["actual_value"] is None and hist["result"]=="void" and hist["profit"]==0.0
    visual=ctx["_card_visual_text"](card,[hist],[])
    assert visual.endswith("🏁 Auswertung: Nicht eingesetzt · Void · 0.00u")
    # Main reporter overlays only result fields after immutable snapshot validation.
    linked=ctx["_card_pick"](card,[hist],[])
    card["image_pick"]=ctx["_card_visual_with_history"](card["image_pick"],linked)
    assert ctx["_edit_card_settlement"](card,visual,linked,set())
    assert calls==[((card["message_id"],visual,card["chat_id"]),{"image_pick":card["image_pick"]})]
    assert card["image_pick"]["actual_value"] is None and card["image_pick"]["void_reason"]=="dnp"
    ctx["_sync_pick_table"](hist) # no broad second mirror; no requests object set
    assert len(calls)==1

def test_no_wrong_card_or_bad_receipt(original,monkeypatch):
    hist,db,card=copy.deepcopy(original); out,_=run(db,monkeypatch);row=out[0]
    ctx,calls=reporter(monkeypatch,hist,row)
    for mutation in [dict(odds=1.78),dict(stake=2),dict(game="Other @ Game"),dict(event_id="wrong"),
                     dict(raw=dict(hist["raw"],source_event_id="wrong")),dict(point=2),dict(direction="under")]:
        p=hist|mutation;assert not ctx["_merge_single"](p,row);assert p["result"]=="pending"
    assert ctx["_merge_single"](hist,row)
    visual=ctx["_card_visual_text"](card,[hist],[])
    assert visual
    assert ctx["_card_visual_text"](card,[hist,copy.deepcopy(hist)],[]) is None
    assert ctx["_edit_card_settlement"](card,visual,None,set()) is None
    for changes in [dict(message_id=3399 if card["message_id"]==3397 else 3397),dict(chat_id="-999"),
                    dict(created_at="2026-12-21T15:04:49+00:00"),dict(card_kind="combo"),
                    dict(media_type="text"),dict(image_pick=None),dict(image_pick={}),dict(combo_ids=["bad"]),
                    dict(pick_keys=[hist["dedup_key"],"unknown"])]:
        wrong=card|changes;assert ctx["_card_visual_text"](wrong,[hist],[]) is None
        assert ctx["_edit_card_settlement"](wrong,visual,hist,set()) is None
    for changes in [dict(player="Other Player"),dict(market="points over 0.5"),dict(point=99),
                    dict(direction="under"),dict(odds=1.78),dict(stake=2),dict(game="Wrong @ Game"),
                    dict(commence_time="2026-12-22T04:30:00+00:00"),dict(features={}),dict(date="2026-12-20"),
                    dict(_owner_layered_original_v1=False),dict(_owner_single_master_20261122=False),
                    dict(_owner_single_centered_20261125=False),dict(leg_details=[1])]:
        wrong=card|dict(image_pick=card["image_pick"]|changes)
        assert ctx["_card_visual_text"](wrong,[hist],[]) is None
        assert ctx["_edit_card_settlement"](wrong,visual,hist,set()) is None
    assert not calls
    ctx["_original_photo_caption_only"]=lambda _:True
    assert ctx["_edit_card_settlement"](card,visual,hist,set()) is None
    assert ctx["_edit_card_settlement"](card,"forged result",hist,set()) is None
    assert not calls

def test_image_transport_caption_stays_prophunter(original,monkeypatch):
    """Actual image-entry and Telegram method/ack logic; render bytes and HTTP mocked."""
    import json
    from types import SimpleNamespace
    hist,db,card=copy.deepcopy(original)
    out,_=run(db,monkeypatch); row=out[0]
    ctx,_=reporter(monkeypatch,hist,row)
    assert ctx["_merge_single"](hist,row)
    text=ctx["_card_visual_text"](card,[hist],[])
    linked=ctx["_card_pick"](card,[hist],[])
    card["image_pick"]=ctx["_card_visual_with_history"](card["image_pick"],linked)
    calls=[]; rendered=[]; qa=[]; acknowledgements=[]
    ack={"ok":True,"result":{"chat":{"id":int(card["chat_id"])},"message_id":card["message_id"],
                              "caption":"@prophunter","photo":[{"file_id":"mock"}]}}
    def post(url,**kwargs):
        calls.append((url,kwargs))
        return SimpleNamespace(status_code=200,json=lambda:copy.deepcopy(ack))
    def build(obj):
        rendered.append(obj)
        assert image_env["_result_text"](vars(obj))=="NICHT EINGESETZT"
        assert obj.actual_value is None
        assert "Nicht eingesetzt" in obj.settlement_summary
        return b"mock-image-not-a-real-render"
    image_tree=ast.parse(Path(__file__).with_name("prop_hunter_image_cards.py").read_text())
    image_env=dict(re=re,build_for_pick=build)
    exec(compile(ast.Module(body=[n for n in image_tree.body if isinstance(n,ast.FunctionDef)
                                  and n.name in {"_result_text","settled_image"}],type_ignores=[]),
                 "image-entry","exec"),image_env)
    monkeypatch.setitem(sys.modules,"prop_hunter_image_cards",SimpleNamespace(settled_image=image_env["settled_image"]))
    def owner_check(obj,png):
        qa.append((obj,png))
        return True,"ok"
    monkeypatch.setitem(sys.modules,"prop_hunter_owner_pixel_qa",SimpleNamespace(owner_pixel_provenance=owner_check))
    ctx.update(os=SimpleNamespace(getenv=lambda k,default=None:
               {"PH_OWNER_PIXEL_QA":"1","PH_MASTER_CARDS":"1","PH_MASTER_SETTLE_IMAGE":"1",
                "PH_TELEGRAM_EDIT_DELAY":"0"}.get(k,default)),
               requests=SimpleNamespace(post=post),TG_TOKEN="mock",TG_CHAT=None,
               TIMEOUT=1,time=SimpleNamespace(sleep=lambda _:None),_EDIT_STATE={})
    exec(compile(ast.Module(body=[n for n in TREE.body if isinstance(n,ast.FunctionDef)
                                  and n.name in {"_edit_message","_bet_markup_data","_original_photo_caption_only"}],
                            type_ignores=[]),"transport-entry","exec"),ctx)
    assert ctx["_edit_card_settlement"](card,text,linked,set()),ctx["_EDIT_STATE"]
    assert len(calls)==len(rendered)==len(qa)==1
    url,args=calls[0]
    assert url.endswith("/editMessageMedia") and args["data"]["chat_id"]==card["chat_id"]
    assert args["data"]["message_id"]==card["message_id"]
    assert json.loads(args["data"]["media"])=={"type":"photo","media":"attach://card","caption":"@prophunter"}
    assert ctx["_EDIT_STATE"]["typed_receipt"]["method"]=="image"
    for change in ({"message_id":999},{"caption":"wrong"},{"chat":{"id":-999}},{"photo":[]}):
        old=copy.deepcopy(ack); ack["result"].update(change)
        assert not ctx["_edit_card_settlement"](card,text,linked,set())
        assert "typed_receipt" not in ctx["_EDIT_STATE"]
        ack.clear(); ack.update(old)
    assert len(calls)==5 # one exact success; four wrong acknowledgements denied
    assert all(url.endswith("/editMessageMedia") for url,_ in calls)
