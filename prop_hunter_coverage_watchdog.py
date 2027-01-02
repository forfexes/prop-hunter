#!/usr/bin/env python3
"""PROP HUNTER — coverage watchdog.

Detects silent loss of sports/markets/sources from recent stored snapshots.
No external calls; safe for a short card/result run.
"""
from __future__ import annotations
from collections import defaultdict
import re
from datetime import datetime, timezone, timedelta
from prop_hunter_market_audit_keys import SPECIAL, normalized_label, special_key
from prop_hunter_shared_utils import table_supabase_client, execute_budgeted_read, safe_json_write, now_iso, log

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
COLUMNS = "snapshot_id,created_at,sport,league,source,bookmaker,market_key,market"
SCAN_LIMIT = 15000
PAGE_SIZE = 1000


def read_recent(cutoff, upper):
    """Bounded keyset scan, newest first; not a repeatable-read transaction.

    Fixed time bounds and a unique tie breaker prevent offset shifts. A later
    concurrent update or deletion is not guaranteed to appear in this scan.
    Never report an incomplete/malformed/failed page as successful coverage.
    A short page ends the scan only after one limit(1) probe behind the cursor
    comes back empty; a positive probe means the server capped the page below the
    requested size and aborts. The probe is a request inside the 15-request /
    15000-row budget and its row is never read into the result. A short page that
    is already the 15th request cannot be probed and is reported as capped.
    """
    if (cutoff.tzinfo is None or cutoff.utcoffset() is None or
            upper.tzinfo is None or upper.utcoffset() is None or cutoff > upper):
        raise ValueError("coverage scan requires ordered aware bounds")
    cutoff, upper = cutoff.astimezone(timezone.utc), upper.astimezone(timezone.utc)
    client = table_supabase_client(TABLE)
    if client is None:
        raise RuntimeError("Supabase missing for coverage watchdog")
    rows, seen = [], set()
    cursor = None
    requests_made = 0
    max_requests = SCAN_LIMIT // PAGE_SIZE

    def build(limit, after):
        q = (client.table(TABLE).select(COLUMNS)
             .gte("created_at", cutoff.isoformat()).lte("created_at", upper.isoformat())
             .order("created_at", desc=True).order("snapshot_id", desc=False))
        if after:
            _stamp, sid, cursor_text = after
            # The exact validated timestamp literal preserves microseconds;
            # comparing timestamps in UTC above keeps offset variants exact.
            # The redundant cursor ceiling helps the optimizer use the date index.
            q = q.lte("created_at", cursor_text).or_(
                f"created_at.lt.{cursor_text},and(created_at.eq.{cursor_text},snapshot_id.gt.{sid})")
        return q.limit(limit)

    while len(rows) < SCAN_LIMIT:
        size = min(PAGE_SIZE, SCAN_LIMIT - len(rows))
        batch = execute_budgeted_read(build(size, cursor), TABLE, COLUMNS, size)
        requests_made += 1
        for row in batch:
            if not isinstance(row, dict):
                raise ValueError("invalid coverage row")
            sid = row.get("snapshot_id")
            stamp_raw = row.get("created_at")
            if not isinstance(sid, str) or not re.fullmatch(r"[a-f0-9]{32}", sid):
                raise ValueError("invalid coverage snapshot ID")
            if not isinstance(stamp_raw,str) or not re.fullmatch(
                    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-9]{2})",
                    stamp_raw):
                raise ValueError("invalid coverage timestamp")
            try:
                stamp = datetime.fromisoformat(stamp_raw.replace("Z","+00:00"))
            except (TypeError, ValueError):
                raise ValueError("invalid coverage timestamp") from None
            if (stamp.tzinfo is None or stamp.utcoffset() is None
                    or not cutoff <= stamp <= upper):
                raise ValueError("coverage timestamp outside fixed window")
            stamp = stamp.astimezone(timezone.utc)
            if (sid in seen or (cursor and (stamp > cursor[0]
                    or (stamp == cursor[0] and sid <= cursor[1])))):
                raise ValueError("coverage keyset did not advance")
            seen.add(sid)
            cursor = (stamp, sid, stamp_raw)
        rows.extend(batch)
        if not batch:
            return rows, False
        if len(batch) < size:
            if requests_made >= max_requests:
                return rows, True  # no request budget left to prove the end
            if execute_budgeted_read(build(1, cursor), TABLE, COLUMNS, 1):
                raise ValueError("server page cap is below the requested page size")
            return rows, False
    # Without a sixteenth request, exactly-at-cap cannot establish completeness.
    return rows, True


def main():
    upper = datetime.now(timezone.utc)
    cutoff = upper - timedelta(hours=36)
    rows, capped = read_recent(cutoff, upper)
    bysport=defaultdict(lambda:{"rows":0,"sources":set(),"markets":set(),"latest":None,"special":defaultdict(int),"special_sources":defaultdict(set)})
    for r in rows:
        d=_dt(r.get("created_at") or r.get("created_at_utc"))
        if d and d<cutoff: continue
        sport=str(r.get("sport") or r.get("league") or "UNKNOWN").upper()
        x=bysport[sport]; x["rows"]+=1
        s=str(r.get("source") or r.get("bookmaker") or "").lower().strip()
        if s: x["sources"].add(s)
        m=r.get("market_key") or r.get("market") or ""
        label=normalized_label(m)
        if label: x["markets"].add(label)
        special=special_key(sport,m)
        if special:
            x["special"][special]+=1
            if s: x["special_sources"][special].add(s)
        if d and (x["latest"] is None or d>x["latest"]): x["latest"]=d
    issues=[{"sport":"ALL","severity":"medium","issue":"coverage_scan_cap_reached"}] if capped else []
    summary={}
    for sport,expected in CORE.items():
        x=bysport.get(sport,{"rows":0,"sources":set(),"markets":set(),"latest":None,"special":{},"special_sources":{}})
        missing=[]
        for needle in expected:
            if sport=="NFL" and needle=="touchdown":
                present=bool(x["special"].get("anytime_td"))
            elif sport=="MLB" and needle=="home run":
                present=bool(x["special"].get("home_runs"))
            else:
                present=any(re.search(r"\b"+re.escape(needle)+r"\b", m) for m in x["markets"])
            if not present: missing.append(needle)
        if not capped:
            if x["rows"]==0: issues.append({"sport":sport,"severity":"high","issue":"no_recent_rows"})
            elif len(x["sources"])<2: issues.append({"sport":sport,"severity":"medium","issue":"single_source","sources":sorted(x["sources"])})
            if missing: issues.append({"sport":sport,"severity":"low","issue":"market_gaps","markets":missing})
        summary[sport]={"rows":x["rows"],"sources":sorted(x["sources"]),"market_count":len(x["markets"]),
                        "latest":x["latest"].isoformat() if x["latest"] else None,
                        "missing_core":None if capped else missing}
        if capped:
            summary[sport]["not_observed_in_sample"]=missing
        # Raw snapshot observation counts, not distinct offers or eligible picks.
        summary[sport]["special_market_snapshots"]={
            k: {"rows":x["special"].get(k,0), "sources":sorted(x["special_sources"].get(k,set())),
                "status":("observed" if x["special"].get(k) else
                          "not_observed_in_sample" if capped else "not_observed")}
            for k in SPECIAL.get(sport,())}
    safe_json_write("prop_hunter_coverage_report.json",{"updated_at":now_iso(),"window_hours":36,
                    "scan_until":upper.isoformat(),"scan_capped":capped,
                    "scan_scope":"best_effort_keyset","rows_scanned":len(rows),
                    "page_size":PAGE_SIZE,"page_cap_check":"limit1_probe_after_short_page",
                    "sports":summary,"issues":issues})
    log(f"coverage watchdog: recent_rows={sum(x['rows'] for x in bysport.values())} capped={capped} issues={len(issues)}")

if __name__ == "__main__": main()
