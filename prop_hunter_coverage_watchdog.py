#!/usr/bin/env python3
"""PROP HUNTER — coverage watchdog.

Detects silent loss of sports/markets/sources from recent stored snapshots.
No external calls; safe for a short card/result run.
"""
from __future__ import annotations
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from prop_hunter_shared_utils import table_supabase_client, safe_json_write, now_iso, log

CORE={
 "MLB":("home run","hits","total bases","rbi","pitcher strikeouts"),
 "NBA":("points","rebounds","assists","threes"),
 "WNBA":("points","rebounds","assists","threes"),
 "NFL":("touchdown","receiving","rushing","passing","receptions"),
 "NHL":("shots","goals","points","assists","saves"),
}

def _dt(v):
    try:
        d=datetime.fromisoformat(str(v).replace("Z","+00:00"));
        if d.tzinfo is None: d=d.replace(tzinfo=timezone.utc)
        return d.astimezone(timezone.utc)
    except Exception: return None

TABLE = "prop_hunter_prop_snapshots"
COLUMNS = "snapshot_id,snapshot_ts,created_at,sport,league,source,bookmaker,market_key,market"

def recent_snapshots(client, cutoff, end, page_size=1000):
    """Read every recent observation, using creation time only for legacy rows."""
    if client is None:
        raise RuntimeError("Snapshot database unavailable")
    for field in ("snapshot_ts", "created_at"):
        cursor = None
        while True:
            q = (client.table(TABLE).select(COLUMNS)
                 .gte(field, cutoff.isoformat()).lte(field, end.isoformat()))
            if field == "created_at":
                q = q.is_("snapshot_ts", "null")
            if cursor is not None:
                q = q.gt("snapshot_id", cursor)
            batch = q.order("snapshot_id").limit(page_size).execute().data or []
            if not batch:
                break
            for row in batch:
                key = row.get("snapshot_id")
                if not isinstance(key, str) or not key or key == cursor:
                    raise ValueError("Invalid or repeated snapshot cursor")
                cursor = key
                yield row

def main():
    end=datetime.now(timezone.utc)
    cutoff=end-timedelta(hours=36)
    try:
        rows=list(recent_snapshots(table_supabase_client(TABLE),cutoff,end))
    except Exception as exc:
        safe_json_write("prop_hunter_coverage_report.json", {
            "updated_at":now_iso(),"window_hours":36,"status":"unavailable",
            "sports":{},"issues":[{"severity":"high","issue":"snapshot_read_failed"}]})
        log(f"coverage watchdog: read failed ({type(exc).__name__})")
        return
    bysport=defaultdict(lambda:{"rows":0,"sources":set(),"markets":set(),"latest":None})
    for r in rows:
        d=_dt(r.get("snapshot_ts") or r.get("created_at"))
        if d is None or not cutoff<=d<=end: continue
        sport=str(r.get("sport") or r.get("league") or "UNKNOWN").upper()
        x=bysport[sport]; x["rows"]+=1
        s=str(r.get("source") or r.get("bookmaker") or "").lower().strip()
        if s: x["sources"].add(s)
        m=str(r.get("market_key") or r.get("market") or "").lower()
        if m: x["markets"].add(m)
        if d and (x["latest"] is None or d>x["latest"]): x["latest"]=d
    issues=[]; summary={}
    for sport,expected in CORE.items():
        x=bysport.get(sport,{"rows":0,"sources":set(),"markets":set(),"latest":None})
        missing=[]
        for needle in expected:
            if not any(needle in m for m in x["markets"]): missing.append(needle)
        if x["rows"]==0: issues.append({"sport":sport,"severity":"high","issue":"no_recent_rows"})
        elif len(x["sources"])<2: issues.append({"sport":sport,"severity":"medium","issue":"single_source","sources":sorted(x["sources"])})
        if missing: issues.append({"sport":sport,"severity":"low","issue":"market_gaps","markets":missing})
        summary[sport]={"rows":x["rows"],"sources":sorted(x["sources"]),"market_count":len(x["markets"]),
                        "latest":x["latest"].isoformat() if x["latest"] else None,"missing_core":missing}
    safe_json_write("prop_hunter_coverage_report.json",{"updated_at":now_iso(),"window_hours":36,"status":"complete","sports":summary,"issues":issues})
    log(f"coverage watchdog: recent_rows={sum(x['rows'] for x in bysport.values())} issues={len(issues)}")

if __name__ == "__main__": main()
