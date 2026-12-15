"""Replay a private planner manifest against the same snapshots, in batches <=5.

Default is dry-run (no token needed). Apply needs explicit consent and the
Telegram bot token in TELEGRAM_BOT_TOKEN; never pass either IDs or token as
CLI arguments. No sends/deletes, no workflow or Supabase writes. Keep receipts
and manifests local; after an uncertain response reconcile before reapplying.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
import re
from time import sleep
from pathlib import Path
from urllib.request import Request, HTTPRedirectHandler, build_opener

from prop_hunter_settlement_backlog import pair, plan, verdict

MAX_BATCH = 5
LABELS = {"win":"Gewonnen","loss":"Verloren","push":"Push",
          "void":"Annulliert","dnp":"Nicht eingesetzt"}


def prepare(manifest, raw_history, raw_db, start=0, limit=MAX_BATCH, now=None):
    if start < 0 or not 1 <= limit <= MAX_BATCH:
        raise ValueError("invalid requested batch")
    if any(manifest.get(k)!=sha256(raw).hexdigest() for k,raw in
           (("history_sha256",raw_history),("db_sha256",raw_db))):
        raise ValueError("snapshot mismatch")
    history=json.loads(raw_history)
    _, current=plan(history,json.loads(raw_db),now or datetime.now(timezone.utc),
                    int(manifest["offset"]),sum(manifest["counts"].values()))
    allowed={pair(t):t for t in current}
    requested=manifest["targets"]
    keys=[pair(t) for t in requested]
    if None in keys or len(set(keys))!=len(keys) or len(keys)>200 or start>=len(keys):
        raise ValueError("unsafe manifest")
    lookup={pair(c):(e,c) for e in history for c in (e.get("cards") or [])
            if pair(c) in allowed}
    edits=[]
    for target in requested[start:start+limit]:
        key=pair(target)
        if allowed.get(key)!=target:
            raise ValueError("target no longer matches terminal evidence")
        e,c=lookup[key]
        if target.get("edit_only") is not True:
            raise ValueError("not edit-only")
        original=c.get("text")
        if not isinstance(original,str) or not original.strip():
            raise ValueError("unsafe original text")
        medium=c.get("media_type") or "text"
        if medium not in {"photo","text"}:
            raise ValueError("unsupported medium")
        outcome="🏁 Auswertung: "+LABELS[target["result"]]
        if "auswertung:" in original.casefold():
            pending=list(re.finditer(r"(?m)^🏁 Auswertung: ⏳ offen(?=\r?$)",original))
            if len(pending)!=1 or original.casefold().count("auswertung:")!=1:
                raise ValueError("unsafe original text")
            marker=pending[0]
            text=original[:marker.start()]+outcome+original[marker.end():]
        else:
            text=original+"\n\n"+outcome
        if c.get("combo_ids"):
            ids=set(map(str,c["combo_ids"]))
            ticket=next(t for t in e["kombis"] if str(t.get("combo_id")) in ids)
            legs=ticket["settlement_legs"]
            # Keep exact lines/players; do not infer any void or match a leg by order.
            for leg in legs:
                player=str(leg.get("player") or ticket.get("player") or "").strip()
                market=str(leg.get("market") or "").strip()
                if not market or any(ch in player+market for ch in "\r\n"):
                    raise ValueError("unsafe leg label")
                text+="\n• "+" ".join(x for x in (player,market) if x)+" · "+LABELS[verdict(leg)]
        field,method,maximum=("caption","editMessageCaption",1024) if medium=="photo" else ("text","editMessageText",4096)
        if len(text.encode("utf-16-le"))//2>maximum:
            raise ValueError("original plus outcome exceeds Telegram limit")
        edits.append((method,field,{"chat_id":key[0],"message_id":int(key[1]),field:text}))
    return edits


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def apply(edits, token, log, opener=None, pause_seconds=0):
    opener = opener or build_opener(NoRedirect()).open
    counts=Counter()
    for index,(method,field,payload) in enumerate(edits):
        if index and pause_seconds:
            sleep(pause_seconds)
        fingerprint=sha256(json.dumps([method,payload],sort_keys=True).encode()).hexdigest()
        log.write(json.dumps({"fingerprint":fingerprint,"status":"attempt_started"})+"\n")
        log.flush()
        os.fsync(log.fileno())
        state="unconfirmed_stop"
        try:
            req=Request("https://api.telegram.org/bot"+token+"/"+method,
                        data=json.dumps(payload).encode(),headers={"Content-Type":"application/json"})
            with opener(req,timeout=12) as response:
                result=json.load(response)
            message=result.get("result")
            if (result.get("ok") is True and isinstance(message,dict)
                    and str(message["chat"]["id"])==str(payload["chat_id"])
                    and str(message["message_id"])==str(payload["message_id"])
                    and message.get(field)==payload[field]):
                state="confirmed"
        except Exception:
            # Never log a transport exception: it may include the token or chat.
            pass
        log.write(json.dumps({"fingerprint":fingerprint,"status":state})+"\n")
        log.flush()
        os.fsync(log.fileno())
        counts[state]+=1
        if state!="confirmed":
            break
    return dict(counts)


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    for arg in ("manifest","history","db_export"):
        cli.add_argument(arg,type=Path)
    cli.add_argument("--start",type=int,default=0)
    cli.add_argument("--limit",type=int,default=MAX_BATCH)
    cli.add_argument("--apply-original-edits",action="store_true")
    cli.add_argument("--receipt",type=Path)
    a=cli.parse_args()
    try:
        if a.manifest.stat().st_mode & 0o077:
            cli.error("manifest permissions must be private (0600)")
        edits=prepare(json.loads(a.manifest.read_bytes()),a.history.read_bytes(),
                      a.db_export.read_bytes(),a.start,a.limit)
        if not a.apply_original_edits:
            print(json.dumps({"mode":"dry-run","ready":len(edits)}))
            return 0
        token=os.environ.get("TELEGRAM_BOT_TOKEN","")
        if not (token and a.receipt and os.name=="posix"):
            cli.error("apply requires token, private new receipt path and POSIX")
        fd=os.open(a.receipt,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,"w",encoding="utf-8") as f:
            counts=apply(edits, token, f)
        print(json.dumps(counts))
        return int(bool(counts.get("unconfirmed_stop")))
    except (ValueError, TypeError, AttributeError, KeyError, StopIteration, OSError):
        cli.error("unsafe or unreadable input; no automatic retry")


if __name__=="__main__":
    raise SystemExit(main())
