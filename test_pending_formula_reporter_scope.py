"""Use the actual results reporter loop offline; no network, DB, or Telegram."""
import ast
import re
import os
from pathlib import Path
from datetime import datetime,timezone,timedelta
from typing import Any, Optional, List
from unittest.mock import patch
import sys

def run(path):
    tree=ast.parse(Path(path).read_text())
    funcs={"_card_visual_text","_decorate_card","_decorate_combo","_decorate_single",
           "_card_pick","_status_icon","_fmt_actual","_norm","_to_float","_profit_for",
           "_image_upgrade_due","_card_visual_with_history"}
    selected=[x for x in tree.body if isinstance(x,ast.FunctionDef) and x.name in funcs]
    loops=[x for x in ast.walk(tree) if isinstance(x,ast.For) and isinstance(x.target,ast.Name)
           and x.target.id=="card" and isinstance(x.iter,ast.BoolOp)
           and "entry.get('cards')" in ast.unparse(x.iter)]
    assert len(loops)==1
    code=compile(ast.Module(body=[loops[0]],type_ignores=[]),path,"exec")
    def trial(combo, migration="0", old=False, target=False):
        calls=[]
        card=dict(media_type="photo",image_pick=dict(type="betbuilder",leg_details=[]),
                  text="• Example @2.20\n@prophunter",combo_ids=["exact"],message_id=7,chat_id="-3")
        if old:card["settlement_text"]="🏁 Auswertung: 1✅ 0❌ · +1.00u"
        e=dict(os=os,re=re,Any=Any,Optional=Optional,List=List,datetime=datetime,timezone=timezone,timedelta=timedelta,
               CLOSED={"win","won","loss","lost","push","void"},
               entry={"cards":[card]},picks=[],combos=[combo],day="2026-12-20",
               cards_ready=0,cards_edited=0,migration_limit=99,image_migrations=0,
               caption_targets=set(),formula_image_targets={("-3","7")} if target else set(),verified_caption_keys=set(),
               by_dedup={},by_signature={},rows=[],_EDIT_STATE={"gone":False},
               _skip_unproven_historical_caption=lambda *a:False,
               _nfl_nhl_card_leagues=lambda *a:set(),_recent_owner_visual_window=lambda *a:False,
               _caption_target_pair=lambda c:(c["chat_id"],str(c["message_id"])),
               _edit_card_settlement=lambda *a:calls.append(a) or None)
        exec(compile(ast.Module(body=selected,type_ignores=[]),path,"exec"),e)
        with patch.dict(os.environ,{"PH_CARD_VISUAL_MIGRATIONS":migration,"PH_CARD_TEXT_UPGRADE":"0"}):
            exec(code,e)
        return calls
    pending=dict(type="betbuilder",combo_id="exact",result="pending",calculated_display_quote=2.2,leg_details=[])
    assert trial(pending)==[], "routine pending formula must not enter original render transport"
    assert len(trial(pending,migration="1"))==1, "explicit visual migration stays available"
    assert len(trial(dict(pending,result="win",profit=None)))==1, "settled formula untouched"
    assert len(trial(dict(pending,result="win",profit=None),target=True))==1, "verified terminal explicit target untouched"
    assert len(trial(dict(pending,quote_invalidated=True)))==1, "retraction untouched"
    assert len(trial(pending,old=True))==1, "reopened previous settlement remains visible"
    bookmaker=dict(pending);bookmaker.pop("calculated_display_quote")
    assert len(trial(bookmaker))==1, "ordinary legacy bookmaker handling unchanged"
    print("PASS: routine formula pending transport deferred, explicit migration and terminal/reopened/bookmaker paths preserved")

if __name__=="__main__":
    run(sys.argv[1] if len(sys.argv)>1 else "prophunter_results.py")
