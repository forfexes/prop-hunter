"""Offline original Telegram card audit. No networking. Output manifest is sensitive/local only.

Supply trusted read-only prop_hunter_picks export (date/sent_date, dedup_key, result)
and the exact immutable picks_history.json used for the page. Include status and
invalidation fields where available. A match only identifies records for independent
official evidence and receipt review. It never authorizes an edit. Resume with next_offset
only on the same snapshot (check --history-sha256). No output file is overwritten.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
import re
from pathlib import Path

TERMINAL = {"win":"win","won":"win","loss":"loss","lost":"loss",
            "void":"void","push":"push","dnp":"dnp"}


def verdict(obj):
    return TERMINAL.get(str(obj.get("result") or "").strip().lower())


def consistent_result(record):
    result = verdict(record)
    if not result or any(record.get(flag) for flag in
                         ("quality_invalidated", "quote_invalidated", "settlement_invalidated")):
        return False
    status = str(record.get("status") or "").strip().lower()
    return not status or TERMINAL.get(status) == result


def norm(value):
    return " ".join(str(value or "").casefold().split())


def number(value):
    try:
        v = Decimal(str(value))
        return v if v.is_finite() else None
    except InvalidOperation:
        return None


def pair(card):
    a, b = str(card.get("chat_id") or ""), str(card.get("message_id") or "")
    return (a,b) if re.fullmatch(r"-?[1-9][0-9]*", a) and re.fullmatch(r"[1-9][0-9]*", b) else None


def leg_key(x, parent, ladder):
    ident = (norm(x.get("player") or x.get("player_name") or (parent.get("player") if ladder else None)),
             norm(x.get("game") or x.get("match") or (parent.get("game") if ladder else None)),
             norm(x.get("market")), norm(x.get("direction") or x.get("side")),
             number(x.get("point", x.get("line"))), number(x.get("odds")))
    return ident if all(v not in (None, "") for v in ident) else None


def compound_proven(ticket, ladder):
    original = ticket.get("ladder_legs") if ladder else ticket.get("leg_details")
    settled = ticket.get("settlement_legs")
    if not isinstance(original,list) or not isinstance(settled,list) or not len(original)==len(settled)>=2:
        return False
    if any(not isinstance(x,dict) for x in original+settled):
        return False
    first=[leg_key(x,ticket,ladder) for x in original]
    second=[leg_key(x,ticket,ladder) for x in settled]
    return (None not in first+second and len(set(first))==len(first)
            and Counter(first)==Counter(second) and all(
                consistent_result(x) and verdict(x) not in {"void","dnp"} for x in settled))


def kickoff(card,ticket):
    # Require an explicit timezone and no future leg. Do not infer from the card date.
    items = ticket.get("settlement_legs") or [ticket]
    starts = []
    for item in items:
        if not isinstance(item,dict):
            return None
        raw = item.get("commence_time") or ticket.get("commence_time")
        if not raw:
            return None
        try:
            t = datetime.fromisoformat(raw.replace("Z","+00:00"))
            if t.tzinfo is None or t.utcoffset() is None:
                return None
            starts.append(t)
        except (AttributeError, ValueError):
            return None
    return max(starts)


def plan(history, db, now, offset=0, limit=100):
    if not 1 <= limit <= 200 or offset < 0 or now.utcoffset() is None:
        raise ValueError("invalid page or timestamp")
    evidence=defaultdict(list)
    for p in db:
        d=str(p.get("sent_date") or p.get("date") or "")[:10]
        evidence[d,str(p.get("dedup_key") or "")].append(p)
    rows=[(str(e.get("date") or "")[:10],e,c)
          for e in history for c in (e.get("cards") or [])]
    frequency=Counter(pair(c) for _,_,c in rows)
    status=Counter()
    targets=[]
    for day,e,card in rows[offset:offset+limit]:
        target=pair(card)
        if not target or frequency[target]!=1 or card.get("tg_gone"):
            status["unsafe_original"]+=1
            continue
        prior_edit = bool(card.get("settlement_updated_at") and card.get("settlement_text"))
        pk, ck=card.get("pick_keys") or [],card.get("combo_ids") or []
        if len(pk)+len(ck)!=1:
            status["ambiguous_ticket"]+=1
            continue
        is_combo=bool(ck)
        records=e.get("kombis" if is_combo else "picks") or []
        field="combo_id" if is_combo else "dedup_key"
        selected=(ck or pk)[0]
        found=[p for p in records if selected and str(p.get(field))==str(selected)]
        if len(found)!=1:
            status["ambiguous_ticket"]+=1
            continue
        t=found[0]
        if prior_edit:
            # A design refresh can carry the same markers as a result edit.
            # Neither group may be scheduled for another edit by this audit.
            pending = norm(t.get("result")) in {"pending","open","unsettled"}
            status["pending_after_prior_edit" if pending else "prior_edit_needs_receipt_review"]+=1
            continue
        start=kickoff(card,t)
        if not start or start>=now:
            status["missing_or_future_kickoff"]+=1
            continue
        source_key=t.get("dedup_key")
        matches=evidence[day,str(source_key or "")]
        if (not source_key or len(matches)!=1 or not consistent_result(t)
                or not consistent_result(matches[0]) or verdict(t)!=verdict(matches[0])):
            status["unresolved_or_conflicting_result"]+=1
            continue
        # A matching label alone cannot prove a void or a nonparticipation.
        if verdict(t) in {"void","dnp"}:
            status["nonparticipation_or_void_review"]+=1
            continue
        ladder=norm(t.get("type"))=="ladder" or norm(card.get("card_kind")) in {"ladder","ladders"}
        if ((is_combo or ladder) and not compound_proven(t,ladder)):
            status["missing_exact_leg_evidence"]+=1
            continue
        targets.append({"chat_id":target[0],"message_id":target[1],"date":day,
                        "result":verdict(t),"edit_only":True})
        status["eligible_offline"]+=1
    return {"counts":dict(status),"offset":offset,"total":len(rows),
            "next_offset":offset+limit if offset+limit<len(rows) else None}, targets


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("history",type=Path)
    cli.add_argument("db_export",type=Path)
    cli.add_argument("--offset",type=int,default=0)
    cli.add_argument("--limit",type=int,default=100)
    cli.add_argument("--history-sha256")
    cli.add_argument("--db-sha256")
    cli.add_argument("--local-manifest",type=Path)
    a=cli.parse_args()
    try:
        raw, db_raw=a.history.read_bytes(), a.db_export.read_bytes()
        sha, db_sha=hashlib.sha256(raw).hexdigest(), hashlib.sha256(db_raw).hexdigest()
        for supplied, actual in ((a.history_sha256,sha),(a.db_sha256,db_sha)):
            if (a.offset or supplied) and supplied!=actual:
                cli.error("resume requires matching history and evidence SHA256 values")
        report, targets=plan(json.loads(raw), json.loads(db_raw),datetime.now(timezone.utc),a.offset,a.limit)
        report.update(history_sha256=sha, db_sha256=db_sha)
        if a.local_manifest:
            if os.name!="posix":
                cli.error("private manifest requires a POSIX filesystem")
            fd=os.open(a.local_manifest,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            with os.fdopen(fd,"w",encoding="utf-8") as f:
                json.dump({**report,"targets":targets},f)
        print(json.dumps(report,sort_keys=True))
    except (ValueError,TypeError,KeyError,AttributeError,OSError):
        cli.error("invalid input or unsafe manifest destination")


if __name__=="__main__":
    main()
