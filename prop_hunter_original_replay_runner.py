"""Private runner adapter for the bounded original-message replay.

No files or IDs are exported. A second, explicitly authorized dispatch must
provide the preview digest for exactly the same commit, five-card page and DB
evidence. A changed archive, result or rendered caption invalidates that digest.
"""
import argparse
from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tempfile
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from prop_hunter_original_replay import NoRedirect, apply, prepare
from prop_hunter_settlement_backlog import pair, plan

PAGE=5
MAX_EXACT=20


def exact_positions(value):
    if not re.fullmatch(r'\d+(,\d+){0,19}',value or ''):
        raise ValueError('expected 1–20 explicit archive card positions')
    positions=[int(part) for part in value.split(',')]
    if len(positions)>MAX_EXACT or positions!=sorted(set(positions)):
        raise ValueError('positions must be unique and ascending')
    return positions


def exact_refs(history, offset, limit=PAGE):
    cards=[(str(e.get("date") or "")[:10],e,c)
           for e in history for c in (e.get("cards") or [])]
    if not 0<=offset<len(cards):
        raise ValueError("invalid page")
    refs=set()
    for day,e,c in cards[offset:offset+limit]:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",day):
            continue
        singles,combos=c.get("pick_keys") or [],c.get("combo_ids") or []
        if len(singles)+len(combos)!=1:
            continue
        data=e.get("picks" if singles else "kombis") or []
        field="dedup_key" if singles else "combo_id"
        found=[x for x in data if str(x.get(field) or "")==str((singles or combos)[0])]
        if len(found)==1 and found[0].get("dedup_key"):
            refs.add((day,str(found[0]["dedup_key"])))
    return sorted(refs)


def reader(url, secret):
    parsed=urlsplit(url)
    if (parsed.scheme!="https" or not re.fullmatch(r"[a-z0-9]+\.supabase\.co",parsed.netloc)
            or parsed.path not in ("","/") or parsed.query or parsed.fragment or not secret):
        raise ValueError("invalid DB connection")
    open_request=build_opener(NoRedirect()).open

    def query(day,key):
        q=urlencode({"select":"date,sent_date,dedup_key,result",
                     "dedup_key":"eq."+key,
                     "or":"(sent_date.eq."+day+",and(sent_date.is.null,date.eq."+day+"))",
                     "limit":"2"})
        req=Request(url.rstrip("/")+"/rest/v1/prop_hunter_picks?"+q,
                    headers={"apikey":secret,"Authorization":"Bearer "+secret})
        with open_request(req,timeout=10) as response:
            rows=json.loads(response.read(65537))
        if not isinstance(rows,list) or len(rows)>2 or any(
                row.get("dedup_key")!=key or (row.get("sent_date") or row.get("date"))!=day
                for row in rows):
            raise ValueError("unexpected evidence")
        return rows

    return query


def build(raw, offset, get_rows, now, limit=PAGE):
    history=json.loads(raw)
    rows=[row for d,k in exact_refs(history,offset,limit) for row in get_rows(d,k)]
    rows.sort(key=lambda row:json.dumps(row,sort_keys=True))
    db=json.dumps(rows,sort_keys=True).encode()
    report,targets=plan(history,rows,now,offset=offset,limit=limit)
    report.update(targets=targets,history_sha256=sha256(raw).hexdigest(),db_sha256=sha256(db).hexdigest())
    safe_counts={k:v for k,v in report.items() if k in {"counts","offset","next_offset","total"}}
    positions={pair(c):i for i,c in enumerate(c for e in history for c in (e.get("cards") or []))}
    edits=[]
    offsets=[]
    for i in range(len(targets)):
        try:
            edits.extend(prepare(report,raw,db,start=i,limit=1,now=now))
            offsets.append(positions[pair(targets[i])])
        except ValueError:
            safe_counts["blocked_render"]=safe_counts.get("blocked_render",0)+1
    return safe_counts,edits,report["history_sha256"],report["db_sha256"],offsets


def build_exact(raw, selected, get_rows, now):
    edits, ready, blocked, evidence=[],[],[],[]
    for position in selected:
        counts,batch,h,d,positions=build(raw,position,get_rows,now,limit=1)
        evidence.append([position,d])
        if positions==[position] and len(batch)==1:
            edits.extend(batch)
            ready.append(position)
        else:
            blocked.append(position)
    return {"selected_positions":selected,"ready_positions":ready,"blocked_positions":blocked,
            "next_offset":None},edits,h,sha256(json.dumps(evidence).encode()).hexdigest(),ready


class ReceiptSink:
    """Emit only digests and archive positions; Actions logs retain the evidence."""
    def __init__(self, local, digest, offsets):
        self.local, self.digest, self.offsets = local, digest, offsets
        self.index = 0

    def write(self, value):
        row=json.loads(value)
        if (set(row)!={"fingerprint","status"} or
                not re.fullmatch(r"[0-9a-f]{64}",row["fingerprint"]) or
                row["status"] not in {"attempt_started","confirmed","unconfirmed_stop"}):
            raise ValueError("unsafe receipt")
        self.local.write(value)
        print(json.dumps({"receipt_digest":self.digest,"position":self.offsets[self.index],
                          **row},sort_keys=True),flush=True)
        if row["status"]=="confirmed":
            self.index+=1

    def flush(self):
        self.local.flush()

    def fileno(self):
        return self.local.fileno()


def entrypoint():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--offset",required=True,type=int)
    p.add_argument("--positions",default="")
    args=p.parse_args()
    try:
        mode=os.environ.get("REPLAY_MODE","dry-run")
        if (os.environ.get("GITHUB_REF")!="refs/heads/main" or
                os.environ.get("GITHUB_EVENT_NAME")!="workflow_dispatch" or
                mode not in {"dry-run","apply"}):
            raise ValueError("unsafe event")
        sha=os.environ["GITHUB_SHA"]
        if mode=="apply" and not os.environ.get("TELEGRAM_BOT_TOKEN"):
            raise ValueError("missing credential")
        raw=Path("picks_history.json").read_bytes()
        read=reader(os.environ["SUPABASE_URL"],os.environ["SUPABASE_KEY"])
        now=datetime.now(timezone.utc)
        if args.positions:
            selected=exact_positions(args.positions)
            if args.offset != 0:
                raise ValueError("explicit positions must not be combined with offset")
            counts,edits,h,d,positions=build_exact(raw,selected,read,now)
            digest_input=["exact-positions-v1",sha,selected,h,d,edits]
        else:
            counts,edits,h,d,positions=build(raw,args.offset,read,now)
            digest_input=[sha,args.offset,h,d,edits]
        digest=sha256(json.dumps(digest_input,sort_keys=True).encode()).hexdigest()
        print(json.dumps({**counts,"ready":len(edits),"approval_digest":digest,"history_sha256":h,"snapshot_commit":sha},sort_keys=True),flush=True)
        if mode=="dry-run":
            return 0
        if args.positions and (counts["blocked_positions"] or
                os.environ.get("REPLAY_REVIEWED_POSITIONS")!=args.positions):
            raise ValueError("all requested positions must be ready and reconciled against prior receipts")
        if not edits or os.environ.get("REPLAY_APPROVAL")!=digest:
            raise ValueError("approval does not match preview")
        with tempfile.TemporaryFile(mode="w+",encoding="utf-8") as receipts:
            sink=ReceiptSink(receipts,digest,positions)
            result=apply(edits,os.environ["TELEGRAM_BOT_TOKEN"],sink,pause_seconds=1 if args.positions else 0)
        print(json.dumps({**result,"resume_review_at":positions[sink.index]
                          if sink.index<len(positions) else None,
                          "next_offset":counts["next_offset"] if sink.index==len(positions) else None},
                         sort_keys=True),flush=True)
        return int(bool(result.get("unconfirmed_stop")))
    except Exception:
        # Request URLs and tracebacks may disclose private data. Never print them.
        print("Replay stopped; reconcile any attempted edit before a new apply.")
        return 1


if __name__=="__main__":
    raise SystemExit(entrypoint())
