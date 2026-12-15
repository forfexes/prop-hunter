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
from prop_hunter_settlement_backlog import plan

PAGE=5


def exact_refs(history, offset):
    cards=[(str(e.get("date") or "")[:10],e,c)
           for e in history for c in (e.get("cards") or [])]
    if not 0<=offset<len(cards):
        raise ValueError("invalid page")
    refs=set()
    for day,e,c in cards[offset:offset+PAGE]:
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


def build(raw, offset, get_rows, now):
    history=json.loads(raw)
    rows=[row for d,k in exact_refs(history,offset) for row in get_rows(d,k)]
    rows.sort(key=lambda row:json.dumps(row,sort_keys=True))
    db=json.dumps(rows,sort_keys=True).encode()
    report,targets=plan(history,rows,now,offset=offset,limit=PAGE)
    report.update(targets=targets,history_sha256=sha256(raw).hexdigest(),db_sha256=sha256(db).hexdigest())
    safe_counts={k:v for k,v in report.items() if k in {"counts","offset","next_offset","total"}}
    edits=[]
    for i in range(len(targets)):
        try:
            edits.extend(prepare(report,raw,db,start=i,limit=1,now=now))
        except ValueError:
            safe_counts["blocked_render"]=safe_counts.get("blocked_render",0)+1
    return safe_counts,edits,report["history_sha256"],report["db_sha256"]


def entrypoint():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--offset",required=True,type=int)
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
        counts,edits,h,d=build(Path("picks_history.json").read_bytes(),args.offset,
                             reader(os.environ["SUPABASE_URL"],os.environ["SUPABASE_KEY"]),
                             datetime.now(timezone.utc))
        digest=sha256(json.dumps([sha,args.offset,h,d,edits],sort_keys=True).encode()).hexdigest()
        print(json.dumps({**counts,"ready":len(edits),"approval_digest":digest},sort_keys=True),flush=True)
        if mode=="dry-run":
            return 0
        if not edits or os.environ.get("REPLAY_APPROVAL")!=digest:
            raise ValueError("approval does not match preview")
        with tempfile.TemporaryFile(mode="w+",encoding="utf-8") as receipts:
            result=apply(edits,os.environ["TELEGRAM_BOT_TOKEN"],receipts)
        print(json.dumps(result,sort_keys=True),flush=True)
        return int(bool(result.get("unconfirmed_stop")))
    except Exception:
        # Request URLs and tracebacks may disclose private data. Never print them.
        print("Replay stopped; reconcile any attempted edit before a new apply.")
        return 1


if __name__=="__main__":
    raise SystemExit(entrypoint())
