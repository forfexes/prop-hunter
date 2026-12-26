#!/usr/bin/env python3
"""One-shot visual-only migration of existing Telegram PROP HUNTER cards.

Does not settle tickets, fetch results, create bets or modify odds. Only bot-owned
historical cards whose original message_id is stored can be updated. Photo edits
keep the original message id; recent text->photo uses a guarded replacement.
"""
import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path

from prophunter_results import (
    _load_history, _save_history, _card_visual_text, _card_pick, _edit_message,
    _replace_recent_text_with_photo, _EDIT_STATE,
)

MAX_UPDATES=max(1,min(180,int(os.getenv("PH_CARD_ONLY_MAX_UPDATES","30"))))
LOOKBACK_DAYS=max(1,min(30,int(os.getenv("PH_CARD_ONLY_LOOKBACK_DAYS","7"))))
VERSION=11
FAMILY_FILTER={x.strip().lower() for x in
               str(os.getenv("PH_CARD_ONLY_FAMILIES") or "").split(",") if x.strip()}
TARGET_DATE=str(os.getenv("PH_CARD_ONLY_TARGET_DATE","") or "").strip()[:10]
PHOTO_ONLY=str(os.getenv("PH_CARD_ONLY_PHOTOS_ONLY","0")).strip()=="1"


def migrate():
    explicit_days=str(os.getenv("PH_CARD_ONLY_TARGET_DATES") or "").strip()
    targets={d.strip()[:10] for d in explicit_days.split(",") if len(d.strip()) >= 10} if explicit_days else ({TARGET_DATE} if TARGET_DATE else set())
    if not targets and os.getenv("PH_CARD_ONLY_ALLOW_UNSCOPED") != "1":
        # A push to the workflow file must never accidentally repaint up to
        # 100 unrelated historical Telegram messages.
        print("CARD_REPAINT_SKIPPED: no explicit target date",flush=True)
        return {"target_date":None,"target_dates":[],"design_version":VERSION,
                "candidates":0,"photo_updated":0,"photo_unchanged":0,"text_replaced":0,
                "skipped":0,"skipped_current_version":0,
                "batch_limit_reached":False,
                "failed":0,"updated_message_ids":[],"failed_cards":[]}
    history=_load_history()
    now=datetime.now(timezone.utc)
    cutoff=(now-timedelta(days=LOOKBACK_DAYS)).date().isoformat()
    counts={"target_date":TARGET_DATE or None,"target_dates":sorted(targets),"design_version":VERSION,
            "candidates":0,"photo_updated":0,"photo_unchanged":0,"text_replaced":0,
            "skipped":0,"skipped_current_version":0,"failed":0,
            "batch_limit_reached":False,
            "updated_message_ids":[],"failed_cards":[]}
    for entry in sorted(history,key=lambda x:str(x.get("date") or ""),reverse=True):
        day=str(entry.get("date") or "")[:10]
        if day < cutoff or (targets and day not in targets):
            continue
        picks=entry.get("picks") or []
        combos=entry.get("kombis") or []
        for card in reversed(entry.get("cards") or []):
            # Bound attempted Telegram calls, including failures. Otherwise a
            # gateway outage could cause hundreds of unnecessary retries.
            if counts["candidates"] >= MAX_UPDATES:
                counts["batch_limit_reached"]=True
                return counts
            if card.get("tg_gone") or not card.get("message_id"):
                counts["skipped"]+=1
                continue
            if PHOTO_ONLY and card.get("media_type")!="photo":
                counts["skipped"]+=1
                continue
            if int(card.get("card_design_version") or 0)>=VERSION:
                counts["skipped_current_version"]+=1
                continue
            text=_card_visual_text(card,picks,combos)
            visual=card.get("image_pick") or _card_pick(card,picks,combos)
            if not text or not visual:
                counts["skipped"]+=1
                continue
            kind=str(visual.get("type") or card.get("card_kind") or "").lower()
            if FAMILY_FILTER and kind not in FAMILY_FILTER:
                counts["skipped"]+=1
                continue
            counts["candidates"]+=1
            visual=dict(visual)
            latest=_card_pick(card,picks,combos)
            if latest:
                for k in ("result","actual_value","profit","leg_details","ladder_legs"):
                    if k in latest:
                        visual[k]=latest[k]
                # Enrich only from the exact linked historical pick, never
                # estimate model values from odds or another player's card.
                for k in ("commence_time","game_date","date","probability",
                          "edge_pct","confidence_score","model_confidence"):
                    if visual.get(k) in (None,"") and latest.get(k) not in (None,""):
                        visual[k]=latest[k]
            if card.get("media_type")=="photo":
                ok=_edit_message(card["message_id"],text,card.get("chat_id"),image_pick=visual)
                receipt = _EDIT_STATE.get("typed_receipt") or {}
                if ok and _EDIT_STATE.get("unchanged"):
                    counts["photo_unchanged"]+=1
                    print(f"TELEGRAM_CARD_ALREADY_IDENTICAL date={day} message_id={card['message_id']} version={VERSION}",flush=True)
                elif ok and receipt.get("method") == "image":
                    card["card_design_version"]=VERSION
                    card["image_pick"]=visual
                    card["settlement_text"]=text
                    card["settlement_updated_at"]=now.isoformat()
                    card["settlement_transport_receipt_v1"]=dict(receipt)
                    counts["photo_updated"]+=1
                    counts["updated_message_ids"].append(int(card["message_id"]))
                    print(f"TELEGRAM_CARD_REPAINT_OK date={day} message_id={card['message_id']} kind={visual.get('type','?')} version={VERSION}",flush=True)
                    _save_history(history)
                else:
                    counts["failed"]+=1
                    counts["failed_cards"].append({"message_id":int(card["message_id"]),
                        "date":entry.get("date"),
                        "kind":str(card.get("card_kind") or visual.get("type") or "unknown")[:32],
                        "reason":str(_EDIT_STATE.get("reason") or ("caption_only_no_photo" if ok and receipt.get("method") == "caption" else "unverified_transport"))[:180]})
            elif card.get("media_type","text")=="text":
                ok=_replace_recent_text_with_photo(card,visual,text)
                if ok:
                    counts["text_replaced"]+=1
                    _save_history(history)
                else:
                    counts["skipped"]+=1
            else:
                counts["skipped"]+=1
    return counts


if __name__=="__main__":
    result=migrate()
    status={"checked_at":datetime.now(timezone.utc).isoformat(),**result}
    report=Path("diagnostics/prop_hunter_card_only_migration_status.json")
    report.parent.mkdir(parents=True,exist_ok=True)
    report.write_text(json.dumps(status,indent=2),encoding="utf-8")
    print(f"PROP HUNTER v{VERSION} CARD MIGRATION: "+json.dumps(status,sort_keys=True),flush=True)
