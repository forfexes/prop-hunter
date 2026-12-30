"""Offline-only plan for narrowly identified formula-photo withdrawal regressions.
No network, database, Telegram, or apply path. A reviewed manifest describes
private originals already authenticated by a human; hashes bind that review,
not an independent Telegram identity attestation. Inputs must be complete
history and canonical-row snapshots for the reviewed cohort.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import math
import os
import sys
import re
from datetime import datetime, timezone
from pathlib import Path

from prop_hunter_combo_prices import (
    calculated_combo_quote, confirmed_ticket, current_formula_quote,
    invalidate_unpriced_combo, quote_withdrawal_reason,
)

class PlanError(ValueError):
    pass

def require(ok, why):
    if not ok:
        raise PlanError(why)

def sha(data):
    return hashlib.sha256(data).hexdigest()

def canonical(obj):
    # Compare the actual JSON representation, not Python's bool/int equality.
    def visit(value):
        if type(value) is dict:
            require(all(type(k) is str for k in value), "nonstring_key")
            for v in value.values(): visit(v)
        elif type(value) is list:
            for v in value: visit(v)
        elif type(value) is float:
            require(math.isfinite(value), "nonfinite_value")
        else:
            require(value is None or type(value) in (str,int,bool), "non_json_value")
    visit(obj)
    return json.dumps(obj,sort_keys=True,separators=(",",":"),allow_nan=False).encode()

def digest(obj):
    return sha(canonical(obj))

def same(a,b):
    return canonical(a)==canonical(b)

def unique(values,why):
    require(len(values)==1,why)
    return values[0]

def number(value):
    return type(value) in (int,float) and math.isfinite(value)

def utc(raw):
    require(type(raw) is str,"invalid_timestamp")
    try: dt=datetime.fromisoformat(raw.replace("Z","+00:00"))
    except ValueError as exc: raise PlanError("invalid_timestamp") from exc
    require(dt.utcoffset() is not None,"timestamp_without_zone")
    return dt.astimezone(timezone.utc)

def sha1_runtime(obj):
    # Existing production core1392 persist() identities, not a new identifier.
    return hashlib.sha1(json.dumps(obj,sort_keys=True,default=str).encode("utf-8")).hexdigest()

def ids(date,raw):
    legs=raw.get("ladder_legs") or raw.get("leg_details") or raw.get("legs") or []
    dedup=sha1_runtime(dict(date=date,type=raw.get("type"),player=raw.get("player"),
                           market=raw.get("market"),legs=legs))
    cid=sha1_runtime(dict(type=raw.get("type"),legs=raw.get("legs"),
                         leg_details=raw.get("leg_details"),odds=raw.get("odds"),
                         stake=raw.get("stake"),created_at=raw.get("created_at")))[:16]
    return dedup,cid

def open_ungraded(obj):
    require(type(obj) is dict and obj.get("result") in (None,"pending","open")
            and obj.get("status") in (None,"pending","open"),"not_original_pending")
    for key in ("profit","profit_units","actual_value","result_id","official_game_id","settled_at",
                "settlement_result_id","settlement_official_game_id","settlement_decisive_leg",
                "settlement_legs","void_reason","settlement_td_receipt_v1"):
        require(obj.get(key) is None,"existing_outcome:"+key)
    require(not any(obj.get(k) for k in ("quote_invalidated","settlement_invalidated","quality_invalidated",
                "quality_invalidation_reason","quote_invalidation_reason","settlement_invalidation_reason")),
                "existing_invalidation")

def photo_binding(raw,card,review,photo):
    require(review.get("reviewed_original_open_photo") is True,"original_review_absent")
    require(type(photo) is bytes and len(photo)>8 and
            (photo.startswith(b"\xff\xd8\xff") or photo.startswith(b"\x89PNG\r\n\x1a\n")),"photo_bytes_invalid")
    require(sha(photo)==review.get("photo_sha256"),"original_photo_sha_mismatch")
    # Hash authenticates reviewer-selected bytes; verify raster integrity too.
    from PIL import Image
    try:
        with Image.open(io.BytesIO(photo)) as im:
            require(im.format in {"PNG","JPEG"} and im.width>0 and im.height>0,"invalid_photo_format")
            im.verify()
    except (OSError,ValueError,Image.DecompressionBombError) as exc:
        raise PlanError("invalid_photo_raster") from exc
    require(card.get("media_type")=="photo" and card.get("card_kind")==raw.get("type")
            and card.get("pick_keys")==[] and card.get("combo_ids")==[review["combo_id"]],
            "not_one_original_combo_photo")
    snap=card.get("image_pick")
    open_ungraded(snap)
    require(digest(snap)==review.get("image_pick_sha256"),"original_snapshot_sha_mismatch")
    for key in ("type","player","market","sport","game","odds","stake","features","leg_details","probability","commence_time"):
        require(key in snap and key in raw and same(snap[key],raw[key]),"snapshot_mismatch:"+key)
    f=raw.get("features")
    require(type(f) is dict and f.get("price_type")=="calculated_from_leg_odds"
            and f.get("builder_odds_estimated_from_legs") is True
            and f.get("combined_odds_observed") is False
            and not f.get("combined_quote_id") and not raw.get("combined_quote_id")
            and not raw.get("combined_odds_observed") and not confirmed_ticket(raw),"not_explicit_formula")
    quote=calculated_combo_quote(raw)
    require(number(quote) and quote>1 and number(raw["odds"]) and same(raw["odds"],quote)
            and number(raw["stake"]) and raw["stake"]==0
            and calculated_combo_quote(snap)==quote,"formula_price_or_stake_mismatch")
    for key in ("calculated_combined_odds","formula_indicative_leg_product"):
        if key in f: require(number(f[key]) and f[key]==quote,"contradictory_formula:"+key)
    sent_at=utc(card.get("created_at"))
    require(current_formula_quote(raw,sent_at)==quote and current_formula_quote(snap,sent_at)==quote,
            "receipt_not_valid_at_original_send")
    require(utc(raw.get("created_at"))<=sent_at,"ticket_after_photo")
    lines=card.get("text","").splitlines() if type(card.get("text")) is str else []
    label=raw.get("market") or f"{len(raw.get('legs') or [])}-Leg"
    require(lines and lines[-1]=="@prophunter"
            and lines.count("Einzelquoten multipliziert · keine Buchmacherquote")==1
            and lines.count(f"• {label} · Berechnete Gesamtquote @{quote:.2f}")==1
            and sum("Berechnete Gesamtquote" in x for x in lines)==1,"original_formula_caption_mismatch")
    return quote

def plan_one(history,rows,review,photo):
    require(type(review) is dict,"invalid_review_entry")
    date,cid,dk=review.get("date"),review.get("combo_id"),review.get("dedup_key")
    chat,mid,rid=review.get("chat_id"),review.get("message_id"),review.get("row_id")
    require(type(date) is str and re.fullmatch(r"\d{4}-\d{2}-\d{2}",date)
            and type(cid) is str and re.fullmatch(r"[0-9a-f]{16}",cid)
            and type(dk) is str and re.fullmatch(r"[0-9a-f]{40}",dk)
            and type(chat) is str and chat and type(mid) is int and mid>0
            and ((type(rid) is int and rid>0) or (type(rid) is str and rid)),"invalid_review_identity")
    tickets=[(e.get("date"),t) for e in history for t in e.get("kombis",[]) if
             t.get("combo_id")==cid or t.get("dedup_key")==dk]
    tdate,ticket=unique(tickets,"ambiguous_history_identity")
    require(tdate==date and ticket.get("combo_id")==cid and ticket.get("dedup_key")==dk,"history_identity_conflict")
    cards=[(e.get("date"),c) for e in history for c in e.get("cards",[]) if
           (str(c.get("chat_id"))==chat and c.get("message_id")==mid) or cid in (c.get("combo_ids") or [])]
    cdate,card=unique(cards,"ambiguous_original_card")
    require(cdate==date and type(card.get("chat_id")) is str and card["chat_id"]==chat
            and type(card.get("message_id")) is int and card["message_id"]==mid,"card_identity_conflict")
    row=unique([r for r in rows if r.get("dedup_key")==dk or same(r.get("id"),rid)],"ambiguous_canonical_row")
    require(same(row.get("id"),rid) and row.get("dedup_key")==dk and row.get("date")==date,"canonical_identity_conflict")
    for obj,key in ((ticket,"ticket_sha256"),(card,"card_sha256"),(row,"canonical_row_sha256")):
        require(digest(obj)==review.get(key),"review_snapshot_changed:"+key)
    raw=row.get("raw")
    require(type(raw) is dict and raw.get("dedup_key")==dk and raw.get("combo_id") in (None,cid),"canonical_raw_identity")
    require(ids(date,raw)==(dk,cid),"runtime_identity_reconstruction_failed")
    require(ticket.get("result")==ticket.get("status")=="withdrawn"
            and ticket.get("quote_invalidated") is True and ticket.get("settlement_invalidated") is True
            and ticket.get("quote_original_result")=="pending"
            and "quote_original_profit" in ticket and ticket["quote_original_profit"] is None
            and ticket.get("quote_invalidation_reason")==quote_withdrawal_reason(raw)
            and ticket["quote_invalidation_reason"]=="Same-Game-Gesamtquote nur aus Einzelquoten berechnet; keine bestätigte Buchmacherquote"
            and ticket.get("calculated_display_quote") is None,"not_exact_withdrawal_incident")
    require(row.get("result")==row.get("status")=="withdrawn" and row.get("profit") is None
            and row.get("profit_units") is None and row.get("actual_value") is None
            and row.get("settled_at") is None and row.get("result_id") is None
            and row.get("official_game_id") is None and not row.get("quote_invalidated")
            and not row.get("settlement_invalidated") and not row.get("quality_invalidated"),
            "canonical_already_evaluated_or_other_incident")
    require(raw.get("result")=="pending" and raw.get("calculated_display_quote") is None,"raw_not_prewithdrawal")
    open_ungraded(raw)
    for leg in raw.get("leg_details") or []:
        open_ungraded(leg)
        event=leg.get("event_id") or leg.get("source_event_id")
        require((type(event) is str and bool(event.strip())) or (type(event) is int and event>0),
                "native_leg_event_missing")
    require(same(row.get("odds"),raw.get("odds")) and same(row.get("stake"),raw.get("stake")),"canonical_price_stake_mismatch")
    require(row.get("pick_key")==dk and row.get("sent_date")==date and
            utc(row.get("created_at"))==utc(raw.get("created_at")) and
            row.get("pick_type")==raw.get("type"),"canonical_binding_mismatch")
    for key in ("sport","player","market","category","features","legs","leg_details","probability"):
        require(key in raw and key in row and same(row[key],raw[key]),"canonical_metadata_mismatch:"+key)
    # Canonical raw is the untouched pre-invalidation image of history. The
    # sole permitted extra field is the actual combo_id bound after DB insert.
    replay=copy.deepcopy(raw)
    replay["combo_id"]=cid
    require(invalidate_unpriced_combo(replay) and same(replay,ticket),"withdrawal_replay_not_exact")
    quote=photo_binding(raw,card,review,photo)
    history_after=copy.deepcopy(raw)
    history_after.update(combo_id=cid,calculated_display_quote=quote,profit=None)
    row_after=copy.deepcopy(row)
    row_after.update(result="pending",status="pending",raw=copy.deepcopy(raw))
    row_after["raw"].update(calculated_display_quote=quote,profit=None)
    require(not invalidate_unpriced_combo(copy.deepcopy(history_after)),"restored_marker_did_not_protect")
    return {"binding":{k:review[k] for k in ("date","chat_id","message_id","combo_id","dedup_key","row_id","photo_sha256","card_sha256","image_pick_sha256")},
            "history_before_sha256":digest(ticket),"history_after_sha256":digest(history_after),
            "canonical_before_sha256":digest(row),"canonical_after_sha256":digest(row_after),
            "history_before":copy.deepcopy(ticket),"history_after":history_after,
            "canonical_before":copy.deepcopy(row),"canonical_after":row_after,
            "card_preserved_sha256":digest(card),"sports_result":"pending","financial_result":None}

def strict_json(data):
    def pairs(items):
        out={}
        for key,value in items:
            require(key not in out,"duplicate_json_key")
            out[key]=value
        return out
    obj=json.loads(data,object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(PlanError("nonfinite_json")))
    canonical(obj)
    return obj

def plan(history_bytes,canonical_bytes,results_bytes,manifest_bytes,photo_loader):
    manifest=strict_json(manifest_bytes)
    require(type(manifest) is dict and manifest.get("version")==1 and
            manifest.get("history_sha256")==sha(history_bytes) and
            manifest.get("canonical_sha256")==sha(canonical_bytes) and
            manifest.get("results_sha256")==sha(results_bytes),"reviewed_input_sha_mismatch")
    history,rows=strict_json(history_bytes),strict_json(canonical_bytes)
    require(type(history) is list and type(rows) is list,"input_snapshots_must_be_arrays")
    # Reviewer must obtain the complete result-receipt and legacy pick slice by canonical pick
    # identity AND dedup key for this exact cohort. Never assume empty from an
    # omitted/failed query. Any result row prevents this narrow incident plan.
    require(manifest.get("reviewed_complete_no_legacy_or_results_slice") is True and
            strict_json(results_bytes)=={"prop_hunter_results":[],"prop_picks":[]},
            "existing_or_unverified_result_receipts")
    reviews=manifest.get("tickets")
    require(type(reviews) is list and bool(reviews),"empty_review_manifest")
    require(all(type(x) is dict for x in reviews),"invalid_review_item")
    require(len({(r.get("chat_id"),r.get("message_id")) for r in reviews})==len(reviews)
            and len({r.get("combo_id") for r in reviews})==len(reviews)
            and len({r.get("dedup_key") for r in reviews})==len(reviews),"duplicate_review_identity")
    results=[plan_one(history,rows,r,photo_loader(r)) for r in reviews]
    return {"version":1,"mode":"plan_only","apply_allowed":False,"history_input_sha256":sha(history_bytes),
            "canonical_input_sha256":sha(canonical_bytes),"result_input_sha256":sha(results_bytes),
            "review_manifest_sha256":sha(manifest_bytes),
            "classification":"restore_original_pending_formula_analysis_only",
            "tickets":results}

# CLI limits are deliberately local/offline, not provider budgets.
MAX_SNAPSHOT_BYTES=64*1024*1024
MAX_RESULT_BYTES=8*1024*1024
MAX_MANIFEST_BYTES=2*1024*1024
MAX_PHOTO_BYTES=20*1024*1024

def read_bounded(path,limit):
    with path.open("rb") as f:
        data=f.read(limit+1)
    require(len(data)<=limit,"input_size_limit")
    return data

def write_plan_exclusive(out,result,input_paths):
    # Never put private review artifacts inside the public code checkout.
    # Resolve the parent, not an existing leaf symlink.
    require(not out.is_symlink(),"unsafe_output_symlink")
    path=out.parent.resolve(strict=True)/out.name
    require(not path.is_relative_to(Path(__file__).resolve().parent),"output_inside_code_checkout")
    require(path not in input_paths,"output_matches_input")
    body=(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False)+"\n").encode("utf-8")
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    inode=os.fstat(fd)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(body)
    except BaseException:
        # Only remove our own failed exclusive output, never an input or a
        # replacement created by another process.
        try:
            now=path.lstat()
            if (inode.st_dev,inode.st_ino)==(now.st_dev,now.st_ino):
                path.unlink()
        except OSError:
            pass
        raise

class _PrivateParser(argparse.ArgumentParser):
    def error(self,message):
        # argparse ordinarily echoes bad arguments, potentially private paths.
        raise PlanError("invalid_cli_arguments")

def run_cli(argv=None):
    # Refuse accidental invocation with private inputs in public Actions.
    require(os.getenv("GITHUB_ACTIONS","").lower()!="true","not_for_ci")
    parser=_PrivateParser(description=__doc__)
    parser.add_argument("--history",required=True,type=Path)
    parser.add_argument("--canonical",required=True,type=Path)
    parser.add_argument("--results",required=True,type=Path)
    parser.add_argument("--manifest",required=True,type=Path)
    parser.add_argument("--out",required=True,type=Path,help="exclusive new private local plan outside code checkout")
    args=parser.parse_args(argv)
    inputs={p.resolve(strict=True) for p in (args.history,args.canonical,args.results,args.manifest)}
    base=args.manifest.resolve(strict=True).parent
    def photo(review):
        raw=review.get("photo_file")
        require(type(raw) is str and raw,"photo_file_missing")
        path=(base/raw).resolve(strict=True)
        require(path.is_relative_to(base) and path.is_file(),"photo_outside_review_directory")
        inputs.add(path)
        return read_bounded(path,MAX_PHOTO_BYTES)
    result=plan(read_bounded(args.history,MAX_SNAPSHOT_BYTES),
                read_bounded(args.canonical,MAX_SNAPSHOT_BYTES),
                read_bounded(args.results,MAX_RESULT_BYTES),
                read_bounded(args.manifest,MAX_MANIFEST_BYTES),photo)
    write_plan_exclusive(args.out,result,inputs)
    # No paths, row IDs, snapshots, captions or plan JSON in logs.
    print(f"RESTORATION_PLAN_ONLY count={len(result['tickets'])} apply_allowed=false")
    return 0

def main(argv=None):
    try:
        return run_cli(argv)
    except (Exception,KeyboardInterrupt):
        # Do not include exception text or traceback; decoder and file errors
        # may contain a private identifier, row fragment, or path.
        print("RESTORATION_PLAN_REJECTED",file=sys.stderr)
        return 1

if __name__=="__main__":
    raise SystemExit(main())
