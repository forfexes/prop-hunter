#!/usr/bin/env python3
"""
PROP HUNTER FINAL COVERAGE — SHARED UTILS
=========================================
Kleine gemeinsame Helper für Odds, Results, Settlement und Learning.
"""

from __future__ import annotations

import os
import re
import json
import time
import hashlib
import math
import copy
from pathlib import Path
from datetime import datetime, timezone, date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import requests

try:
    from supabase import create_client
except Exception:
    create_client = None

TIMEOUT = int(os.getenv("HTTP_TIMEOUT", "25"))

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def today_utc() -> str:
    return datetime.now(timezone.utc).date().isoformat()

def log(msg: str) -> None:
    print(msg, flush=True)

def warn(msg: str) -> None:
    print(f"WARNING: {msg}", flush=True)

def norm_name(s: Any) -> str:
    s = str(s or "").strip().lower()
    s = re.sub(r"[^a-z0-9\s\.\-']", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def norm_market(s: Any) -> str:
    s = str(s or "").strip().lower()
    s = s.replace("+", " plus ")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def to_float(x: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if x is None or x == "":
            return default
        return float(str(x).replace("%", "").strip())
    except Exception:
        return default

def to_int(x: Any, default: Optional[int] = None) -> Optional[int]:
    try:
        if x is None or x == "":
            return default
        return int(float(str(x).strip()))
    except Exception:
        return default

def safe_json_load(path: str | Path, default=None):
    p = Path(path)
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default

def safe_json_write(path: str | Path, data: Any):
    Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

def hash_key(*parts: Any) -> str:
    raw = "|".join(str(p or "") for p in parts)
    return hashlib.md5(raw.encode("utf-8")).hexdigest()

def http_get(url: str, params=None, headers=None, retries: int = 2, sleep: float = 1.0):
    h = {
        "User-Agent": "PropHunterFinalCoverage/13.6",
        "Accept": "application/json,text/html,*/*",
    }
    if headers:
        h.update(headers)
    for attempt in range(retries + 1):
        try:
            from prop_hunter_http import get as browser_aware_get
            r = browser_aware_get(url, params=params or {}, headers=h, timeout=TIMEOUT, allow_curl_fallback=True)
            # Never try to disguise/retry a server-side quota response.
            if r.status_code in (401, 403, 404, 429):
                return r
            if r.status_code >= 500 and attempt < retries:
                time.sleep(sleep * (attempt + 1))
                continue
            return r
        except Exception as e:
            if attempt >= retries:
                warn(f"HTTP failed {url}: {e}")
                return None
            time.sleep(sleep * (attempt + 1))
    return None

def http_json(url: str, params=None, headers=None, retries: int = 2):
    r = http_get(url, params=params, headers=headers, retries=retries)
    if not r:
        return None
    if getattr(r, "status_code", 0) >= 400:
        warn(f"HTTP {r.status_code}: {url}")
        return None
    try:
        return r.json()
    except Exception as e:
        warn(f"JSON failed {url}: {e}")
        return None

def supabase_client():
    if create_client is None:
        return None
    url = os.getenv("SUPABASE_URL", "").strip()
    key = os.getenv("SUPABASE_KEY", "").strip()
    if not url or not key:
        return None
    try:
        return create_client(url, key)
    except Exception as e:
        warn(f"Supabase client failed: {e}")
        return None

def snapshot_supabase_client():
    """Dedicated snapshots project; never fall back to an over-limit primary.

    Other tables continue to use the original primary client.
    """
    url=os.getenv("SUPABASE_SECONDARY_URL","").strip()
    key=os.getenv("SUPABASE_SECONDARY_SERVICE_ROLE_KEY","").strip()
    if not url or not key:
        warn("secondary Supabase snapshot credentials missing; snapshots disabled")
        return None
    if create_client is None:
        return None
    try:
        return create_client(url,key)
    except Exception as exc:
        warn(f"secondary snapshot client unavailable: {type(exc).__name__}")
        return None


def table_supabase_client(table: str):
    if table == "prop_hunter_prop_snapshots":
        return snapshot_supabase_client()
    return supabase_client()

def _json_clean(value: Any) -> Any:
    """Convert pandas/numpy NA + non-finite floats into JSON-safe values."""
    if value is None:
        return None
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    # numpy scalar -> native Python scalar (without importing numpy).
    item = getattr(value, "item", None)
    if callable(item) and value.__class__.__module__.startswith("numpy"):
        try:
            return _json_clean(item())
        except Exception:
            return None
    # pandas.NA / NaT: bool()/comparison may raise, so identify conservatively.
    mod = value.__class__.__module__
    name = value.__class__.__name__
    if mod.startswith("pandas") and name in {"NAType", "NaTType"}:
        return None
    if isinstance(value, dict):
        return {str(k): _json_clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [_json_clean(v) for v in value]
    return value

def _snapshot_temporal_fields(row: Dict[str, Any]) -> Dict[str, Any]:
    """Convert observed Unix seconds/milliseconds to Postgres date/timestamptz.

    Some keyless bookmakers send event times as 10-digit strings; passing
    them directly to PostgREST raises SQLSTATE 22008 and loses the whole batch.
    """
    out = dict(row)
    for field in ("commence_time", "created_at", "updated_at", "snapshot_ts", "game_date", "date"):
        val = out.get(field)
        if val is None or isinstance(val, bool):
            continue
        numeric = isinstance(val, (int, float)) or (
            isinstance(val, str) and re.fullmatch(r"\d{9,13}(?:\.\d+)?", val.strip()) is not None
        )
        if not numeric:
            continue
        try:
            seconds = float(val)
            if seconds > 100_000_000_000:
                seconds /= 1000.0
            if not (946684800 <= seconds <= 4102444800):
                raise ValueError("out-of-range timestamp")
            dt = datetime.fromtimestamp(seconds, tz=timezone.utc)
            out[field] = dt.date().isoformat() if field in ("game_date", "date") else dt.isoformat()
        except (ValueError, OverflowError, OSError):
            out.pop(field, None)
    return out


class SupabaseQuotaError(RuntimeError):
    """Stop current job rather than treating a quota failure as missing data."""


_SUPABASE_QUOTA_BLOCKED = False
# Process-local only; these counters estimate serialized response rows, not billing.
_EGRESS_BYTES = 0
_MAX_EGRESS_ROW_BYTES = {}
_DIAGNOSTIC_CACHE = {}


class SupabaseBudgetError(RuntimeError):
    """Configured local response-byte budget is exhausted."""


def _egress_budget():
    value = os.getenv("PH_SUPABASE_RUN_EGRESS_BYTES", "0").strip() or "0"
    try:
        budget = int(value)
    except ValueError as exc:
        raise SupabaseBudgetError("PH_SUPABASE_RUN_EGRESS_BYTES must be a nonnegative integer") from exc
    if budget < 0:
        raise SupabaseBudgetError("PH_SUPABASE_RUN_EGRESS_BYTES must be nonnegative")
    return budget


def _row_bytes(rows):
    return len(json.dumps(rows, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8"))


def _reserve_read(table, columns, size):
    budget = _egress_budget()
    # Conservative initial allowance; previously measured larger pages raise it.
    estimate = max(4096 if columns == "*" else 512,
                   _MAX_EGRESS_ROW_BYTES.get((table, columns), 0)) * size
    if budget and _EGRESS_BYTES + estimate > budget:
        raise SupabaseBudgetError(
            f"{table}: local estimated payload budget would be exceeded "
            f"(used={_EGRESS_BYTES}, next_estimate={estimate}, cap={budget}); skipping read")


def _measure_read(table, columns, rows):
    global _EGRESS_BYTES
    amount = _row_bytes(rows)
    _EGRESS_BYTES += amount
    if rows:
        key = (table, columns)
        _MAX_EGRESS_ROW_BYTES[key] = max(_MAX_EGRESS_ROW_BYTES.get(key, 0),
                                         (amount + len(rows) - 1) // len(rows))
    budget = _egress_budget()
    if budget and _EGRESS_BYTES > budget:
        raise SupabaseBudgetError(
            f"{table}: local serialized payload budget exceeded "
            f"(used={_EGRESS_BYTES}, cap={budget}); aborting without partial results")


def _diagnostic_cache_key(table, columns, filters, minimums, wanted, order_by, desc, ttl):
    # Never cache picks, results, gamelogs or full snapshot rows.
    if not ttl or table != "prop_hunter_prop_snapshots" or columns == "*" or wanted is None:
        return None
    return (os.getenv("SUPABASE_SECONDARY_URL", ""), columns, wanted, order_by, desc,
            json.dumps(filters or {}, sort_keys=True, default=str),
            json.dumps(minimums or {}, sort_keys=True, default=str))


def _cache_get(key, ttl):
    if key is not None and key in _DIAGNOSTIC_CACHE:
        added, rows = _DIAGNOSTIC_CACHE[key]
        if time.monotonic() - added <= ttl:
            log("Supabase: reused in-process diagnostic read")
            return copy.deepcopy(rows)
        _DIAGNOSTIC_CACHE.pop(key, None)
    return None


def _cache_put(key, rows):
    if key is None or _row_bytes(rows) > 1024 * 1024:
        return
    if len(_DIAGNOSTIC_CACHE) >= 4:
        _DIAGNOSTIC_CACHE.pop(next(iter(_DIAGNOSTIC_CACHE)))
    _DIAGNOSTIC_CACHE[key] = (time.monotonic(), copy.deepcopy(rows))


def _check_quota():
    if _SUPABASE_QUOTA_BLOCKED:
        raise SupabaseQuotaError("Supabase quota exceeded; no more requests in this process")


def _raise_on_quota(exc):
    global _SUPABASE_QUOTA_BLOCKED
    msg = str(exc).lower()
    code = str(getattr(exc, "code", ""))
    statuses = (getattr(exc, "status_code", None), getattr(exc, "status", None),
                getattr(getattr(exc, "response", None), "status_code", None))
    if ("exceed_egress_quota" in msg or "exceed_cached_egress_quota" in msg
            or code in {"402", "exceed_egress_quota", "exceed_cached_egress_quota"}
            or any(str(status) == "402" for status in statuses) or "payment required" in msg):
        _SUPABASE_QUOTA_BLOCKED = True
        raise SupabaseQuotaError("Supabase quota exhausted; aborting current job") from exc


def log_local_payload_budget(scope):
    """Log observed local serialization, including when policy cap is disabled."""
    log(f"Supabase local serialized payload estimate ({scope}): "
        f"used={_EGRESS_BYTES}, cap={_egress_budget()} (0=disabled; not billed egress)")


def execute_budgeted_read(query, table, columns, limit):
    """Meter an existing bounded SDK query without replacing its filters.

    The shared counter is a local serialized payload estimate, not billed
    egress. Permanent quota denial is sticky for the entire process.
    """
    _check_quota()
    size = int(limit)
    if not 1 <= size <= 1000:
        raise ValueError("bounded SDK read must request 1..1000 rows")
    _reserve_read(table, columns, size)
    try:
        response = query.execute()
        rows = response.data
        if not isinstance(rows, list) or len(rows) > size:
            raise RuntimeError("invalid bounded SDK read response")
        _measure_read(table, columns, rows)
        return rows
    except SupabaseBudgetError:
        raise
    except Exception as exc:
        _raise_on_quota(exc)
        raise


def upsert_rows(
    table: str,
    rows: List[Dict[str, Any]],
    conflict: Optional[str] = None,
    *,
    strict: bool = False,
    insert_only: bool = False,
):
    """Write rows; insert_only preserves existing conflicting rows (no updates)."""
    insert_keys = [k.strip() for k in str(conflict or '').split(',') if k.strip()] if insert_only else []
    if insert_only:
        if not insert_keys:
            raise ValueError('insert_only requires a conflict key')
        strict = True  # never strip a missing field or retry a degraded payload
    if not rows:
        return
    clean_rows = [_json_clean(dict(r)) for r in rows if isinstance(r, dict)]
    if table == "prop_hunter_prop_snapshots":
        clean_rows = [_snapshot_temporal_fields(r) for r in clean_rows]
    if table == "prop_hunter_player_gamelogs":
        # This table is player-granular and normalized_name is NOT NULL. Scoreboard
        # event rows belong in raw files, not in player_gamelogs.
        before = len(clean_rows)
        clean_rows = [r for r in clean_rows if r.get("normalized_name") and (r.get("game_id") or r.get("source_game_id"))]
        if before != len(clean_rows):
            log(f"{table}: dropped {before-len(clean_rows)} non-player/event-only rows")
    if not clean_rows:
        return

    if insert_only:
        # Validate the entire batch before chunking so a conflicting duplicate
        # cannot be inserted in the first request and hidden in the second.
        distinct = {}
        for row in clean_rows:
            key = tuple(row.get(k) for k in insert_keys)
            if any(v is None or v == "" for v in key):
                raise ValueError('insert_only requires all conflict key values')
            if key in distinct and distinct[key] != row:
                raise ValueError('insert_only conflicting duplicate rows')
            distinct[key] = row
        clean_rows = list(distinct.values())

    # Keep PostgREST writes small enough to avoid statement timeouts on the
    # larger gamelog/snapshot tables. This is a transport batch only; conflict
    # handling and row semantics stay unchanged.
    write_batch = max(50, min(500, int(os.getenv("PH_SUPABASE_WRITE_BATCH", "200"))))
    if len(clean_rows) > write_batch:
        for start in range(0, len(clean_rows), write_batch):
            if insert_only:
                upsert_rows(table, clean_rows[start:start + write_batch], conflict, strict=strict, insert_only=True)
            else:
                upsert_rows(table, clean_rows[start:start + write_batch], conflict, strict=strict)
        return

    # PostgreSQL rejects one UPSERT statement when the same conflict key occurs
    # twice in that statement. Keep the last observation for each key locally.
    if conflict:
        keys = [x.strip() for x in conflict.split(",") if x.strip()]
        if keys:
            deduped = {}
            for row in clean_rows:
                key = tuple(row.get(k) for k in keys)
                deduped[key] = row
            if len(deduped) != len(clean_rows):
                log(f"{table}: deduped {len(clean_rows)} -> {len(deduped)} rows before upsert")
            clean_rows = list(deduped.values())

    _check_quota()
    sb = table_supabase_client(table)
    if sb is None:
        if strict:
            raise RuntimeError(f"Supabase missing for {table}")
        warn(f"Supabase missing; skip {table}: {len(clean_rows)} rows")
        return

    def _write(payload):
        _DIAGNOSTIC_CACHE.clear()
        if insert_only:
            q = sb.table(table).upsert(payload, on_conflict=conflict, ignore_duplicates=True, returning="minimal")
        else:
            q = sb.table(table).upsert(payload, on_conflict=conflict, returning="minimal") if conflict else sb.table(table).insert(payload, returning="minimal")
        return q.execute()

    payload = clean_rows
    stripped = []
    # A deployed Supabase schema can lag code by more than one optional stat field.
    # Retry a few times, removing only the exact PGRST204 field named by PostgREST.
    for attempt in range(8):
        try:
            _write(payload)
            suffix = f" (without {','.join(stripped)})" if stripped else ""
            if insert_only:
                log(f"{table}: insert-only submitted {len(payload)} rows; existing conflicts preserved")
            else:
                log(f"{table}: saved {len(payload)} rows{suffix}")
            return
        except Exception as e:
            _raise_on_quota(e)
            msg = str(e)
            m = re.search(r"Could not find the '([^']+)' column", msg)
            if strict:
                raise
            if m:
                missing = m.group(1)
                if missing in stripped:
                    warn(f"{table} retry loop stopped on repeated missing column '{missing}'")
                    return
                stripped.append(missing)
                payload = [{k: v for k, v in row.items() if k != missing} for row in payload]
                warn(f"{table}: schema missing '{missing}', retrying without that field")
                continue
            warn(f"{table} save failed: {e}")
            return
    warn(f"{table}: too many schema mismatches; skipped batch")

def select_rows(
    table: str,
    limit: Optional[int] = 1000,
    filters: Optional[Dict[str, Any]] = None,
    order_by: Optional[str] = None,
    desc: bool = False,
    *,
    columns: str = "*",
    minimums: Optional[Dict[str, Any]] = None,
    strict: bool = False,
    cache_ttl_seconds: float = 0,
) -> List[Dict[str, Any]]:
    """Read rows with stable paging around PostgREST per-request row caps.

    limit=None reads until the final short page. For multi-page reads, pass a
    deterministic order_by column (normally a unique id) so inserts/updates
    cannot reshuffle pages and create duplicate/missing rows.
    """
    _check_quota()
    wanted = None if limit is None else max(0, int(limit))
    if wanted == 0:
        return []
    ttl = min(60.0, max(0.0, float(cache_ttl_seconds)))
    key = _diagnostic_cache_key(table, columns, filters, minimums, wanted, order_by, desc, ttl)
    cached = _cache_get(key, ttl)
    if cached is not None:
        return cached
    sb = table_supabase_client(table)
    if sb is None:
        if strict:
            raise RuntimeError(f"Supabase missing for {table}")
        return []
    page_size = 1000 if wanted is None else min(1000, wanted)
    rows: List[Dict[str, Any]] = []
    start = 0
    try:
        while wanted is None or len(rows) < wanted:
            size = page_size if wanted is None else min(page_size, wanted - len(rows))
            end = start + size - 1
            q = sb.table(table).select(columns)
            for k, v in (filters or {}).items():
                q = q.eq(k, v)
            for k, v in (minimums or {}).items():
                q = q.gte(k, v)
            if order_by:
                q = q.order(order_by, desc=desc)
            _reserve_read(table, columns, size)
            res = q.range(start, end).execute()
            batch = res.data or []
            _measure_read(table, columns, batch)
            rows.extend(batch)
            if len(batch) < size:
                break
            start = end + 1
        result = rows if wanted is None else rows[:wanted]
        _cache_put(key, result)
        if _egress_budget():
            log(f"Supabase local payload estimate: used={_EGRESS_BYTES}, cap={_egress_budget()}")
        return result
    except SupabaseBudgetError:
        raise
    except Exception as e:
        _raise_on_quota(e)
        if strict:
            raise
        warn(f"{table} select failed after {len(rows)} rows: {e}")
        return rows

def _normalise_pick_row(row: Dict[str, Any], source_table: str) -> Dict[str, Any]:
    """Return one schema-neutral pick row from either Supabase picks table."""
    out = dict(row or {})
    out["_source_table"] = source_table

    sent_date = out.get("sent_date") or out.get("date")
    if not sent_date and out.get("created_at"):
        sent_date = str(out.get("created_at"))[:10]
    if sent_date:
        out.setdefault("sent_date", sent_date)
        out.setdefault("date", sent_date)

    side = out.get("side") or out.get("direction")
    if side:
        out.setdefault("side", side)
        out.setdefault("direction", side)

    prob = out.get("prob") if out.get("prob") is not None else out.get("probability")
    if prob is not None:
        out.setdefault("prob", prob)
        out.setdefault("probability", prob)

    closed = {"win", "won", "loss", "lost", "push", "void"}
    states = [str(out.get(k) or "").strip().lower() for k in ("result", "status")]
    status = next((v for v in states if v in closed), states[1] or states[0] or "pending")
    out["status"] = status
    out["result"] = status

    profit = out.get("profit_units") if out.get("profit_units") is not None else out.get("profit")
    if profit is not None:
        out.setdefault("profit_units", profit)
        out.setdefault("profit", profit)

    if not out.get("dedup_key"):
        out["dedup_key"] = hash_key(
            out.get("player") or out.get("player_name") or out.get("selection"),
            out.get("market") or out.get("prop_type"),
            out.get("line") or out.get("point"),
            side,
        )
    return out


def _single_pick_scope_required(row: dict) -> bool:
    """Only a consistent, explicit existing combination type uses its legacy key."""
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    values = (row.get("pick_type"), row.get("type"), raw.get("type"))
    if any(value is not None and not isinstance(value, str) for value in values):
        return True
    kinds = [v.strip().casefold() for v in values if isinstance(v, str) and v.strip()]
    combo_kinds = {"betbuilder", "builder", "ladder", "acca", "lottery", "big",
                   "super", "kombi2", "kombi3", "combo", "cross_mix", "cross",
                   "cross_game"}
    return not kinds or any(kind not in combo_kinds for kind in kinds)


def _single_pick_scope(row: dict) -> Optional[Tuple[str, str]]:
    """Bind a single to corroborating native event and bookmaker scalars.

    Missing aliases do not supply evidence; malformed or contradictory aliases
    fail closed. Neither result-provider IDs nor selection signatures alone
    may establish this source ticket scope.
    """
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    features = row.get("features") if isinstance(row.get("features"), dict) else {}

    def one(values, *, event=False):
        present = set()
        for value in values:
            if value is None or value == "":
                continue
            if type(value) is int and event:
                if value <= 0 or value.bit_length() > 425:
                    return None
                value = str(value)
            if not isinstance(value, str) or len(value) > 128:
                return None
            if not value.strip():
                continue
            if value != value.strip() or value.casefold() in {"none", "null", "unknown", "nan", "n/a", "0", "false", "true", "-"}:
                return None
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,127}" if event else r"[A-Za-z0-9][A-Za-z0-9_ .:/-]{0,127}", value):
                return None
            present.add(value)
        return next(iter(present)) if len(present) == 1 else None

    event = one([row.get(k) for k in ("event_id", "game_id", "source_game_id", "source_event_id")] +
                [raw.get(k) for k in ("source_event_id", "event_id", "game_id", "source_game_id")] +
                [features.get(k) for k in ("source_event_id", "event_id", "game_id", "source_game_id")], event=True)
    book = one([row.get(k) for k in ("bookmaker", "book")] +
               [raw.get(k) for k in ("bookmaker", "book")] +
               [features.get(k) for k in ("bookmaker", "book")])
    dates = {str(row[k])[:10] for k in ("sent_date", "date") if row.get(k)}
    if len(dates) > 1:
        return None
    return (event, book) if event and book else None


def select_pick_rows(limit: int = 5000) -> List[Dict[str, Any]]:
    """Read and merge legacy ``prop_picks`` and modern ``prop_hunter_picks``.

    The project has used both schemas over time.  Reading only the first non-empty
    table silently hid historical picks, settlement and learning rows.  This helper
    normalises both tables; a single must additionally match native event and book.
    """
    merged: Dict[tuple, Dict[str, Any]] = {}
    for table in ("prop_hunter_picks", "prop_picks"):
        for raw in select_rows(table, limit=limit, order_by="id", desc=True):
            row = _normalise_pick_row(raw, table)
            date_key = str(row.get("sent_date") or row.get("date") or "")
            base = (date_key, row.get("dedup_key"))
            if _single_pick_scope_required(row):
                scope = _single_pick_scope(row)
                key = ("single", *base, *scope) if scope else ("unscoped", table, len(merged))
            else:
                key = ("combo", *base)
            current = merged.get(key)
            if current is None:
                row["_source_tables"] = [table]
                merged[key] = row
                continue

            # Preserve the richest representation while preferring a settled status.
            for field, value in row.items():
                if field.startswith("_"):
                    continue
                if current.get(field) in (None, "", [], {}) and value not in (None, "", [], {}):
                    current[field] = value
            incoming_status = str(row.get("status") or row.get("result") or "pending").lower()
            current_status = str(current.get("status") or current.get("result") or "pending").lower()
            if current_status in ("", "pending", "open", "unsettled") and incoming_status not in ("", "pending", "open", "unsettled"):
                current["status"] = incoming_status
                current["result"] = incoming_status
                if row.get("profit_units") is not None or row.get("profit") is not None:
                    profit = row.get("profit_units") if row.get("profit_units") is not None else row.get("profit")
                    current["profit_units"] = profit
                    current["profit"] = profit
            tables = current.setdefault("_source_tables", [])
            if table not in tables:
                tables.append(table)

    return sorted(
        merged.values(),
        key=lambda row: str(row.get("sent_date") or row.get("date") or row.get("created_at") or ""),
        reverse=True,
    )[:limit]


def inherit_leg_context(leg: Dict[str, Any], context_rows) -> Dict[str, Any]:
    """Copy only a uniquely determined kickoff from matching retained quotes."""
    out = dict(leg)
    own_raw = out.get("raw") if isinstance(out.get("raw"), dict) else {}
    if out.get("commence_time") or own_raw.get("commence_time"):
        out.setdefault("commence_time", own_raw.get("commence_time"))
        return out
    day = str(out.get("sent_date") or out.get("date") or out.get("created_at") or "")[:10]
    name = norm_name(out.get("player") or out.get("player_name"))
    game = norm_name(out.get("game"))
    candidates = []
    for p in context_rows or []:
        if str(p.get("sent_date") or p.get("date") or p.get("created_at") or "")[:10] != day:
            continue
        raw = p.get("raw") if isinstance(p.get("raw"), dict) else {}
        same_player = name and norm_name(p.get("player") or p.get("player_name")) == name
        same_game = game and norm_name(p.get("game") or raw.get("game")) == game
        if same_player or same_game:
            candidates.append((p, raw, bool(same_game), bool(same_player)))
    if any(exact and same_player for _, _, exact, same_player in candidates):
        candidates = [c for c in candidates if c[2] and c[3]]
    elif any(exact for _, _, exact, _ in candidates):
        candidates = [c for c in candidates if c[2]]
    else:
        candidates = [c for c in candidates if c[3]]
    starts = {str(p.get("commence_time") or raw.get("commence_time")) for p, raw, _, _ in candidates
              if p.get("commence_time") or raw.get("commence_time")}
    if len(starts) != 1:
        return out
    out["commence_time"] = starts.pop()
    for key in ("event_id", "game_id"):
        values = {str(p.get(key) or raw.get(key)) for p, raw, _, _ in candidates if p.get(key) or raw.get(key)}
        if not out.get(key) and len(values) == 1:
            out[key] = values.pop()
    return out


_HISTORY_FIXTURE_KEYS = ("game", "event_id", "game_id", "source_game_id")


def _history_fixture_conflict(row: dict) -> bool:
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    for key in _HISTORY_FIXTURE_KEYS + ("source_event_id",):
        if row.get(key) and raw.get(key):
            left, right = str(row[key]).strip(), str(raw[key]).strip()
            if (norm_name(left) != norm_name(right) if key == "game" else left != right):
                return True
    if row.get("commence_time") and raw.get("commence_time"):
        try:
            left, right = (datetime.fromisoformat(str(v).replace("Z", "+00:00"))
                           for v in (row["commence_time"], raw["commence_time"]))
            if left != right:
                return True
        except (TypeError, ValueError):
            return True
    return False


def _history_fixture_fields(row: dict) -> dict:
    """Extract a real fixture, not routing titles like SAFE or MULTI-GAME."""
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    fields = {key: row.get(key) or raw.get(key) for key in _HISTORY_FIXTURE_KEYS}
    fields["event_id"] = fields["event_id"] or row.get("source_event_id") or raw.get("source_event_id")
    game = str(fields["game"] or "").strip()
    fields["game"] = game if re.search(r"\s(?:@|vs\.?|v)\s", game, flags=re.I) else None
    return {key: value for key, value in fields.items() if str(value or "").strip()}


def _history_fixture_overlap(a: dict, b: dict) -> tuple:
    common = a.keys() & b.keys()
    mismatch = any(
        (norm_name(a[key]) != norm_name(b[key]) if key == "game"
         else str(a[key]).strip() != str(b[key]).strip())
        for key in common
    )
    return bool(common), mismatch


def _history_parent_fixture_allowed(combo: dict, legs: list, parent: dict) -> bool:
    """Parent fixture is evidence only for a proven single-game ticket."""
    if not parent or _history_fixture_conflict(combo) or any(_history_fixture_conflict(leg) for leg in legs):
        return False
    features = combo.get("features") if isinstance(combo.get("features"), dict) else {}
    scope = str(combo.get("combo_scope") or features.get("combo_scope") or "").strip().lower()
    kind = str(combo.get("type") or "").strip().lower()
    if scope in {"cross", "cross_game", "multi_game"} or kind in {"cross", "cross_game"}:
        return False
    identities = [_history_fixture_fields(leg) for leg in legs]
    matches = [_history_fixture_overlap(parent, identity) for identity in identities]
    if any(conflict for _, conflict in matches) or any(
        _history_fixture_overlap(a, b)[1]
        for i, a in enumerate(identities) for b in identities[i + 1:]
    ):
        return False
    if scope in {"same_game", "sgp"} or kind == "ladder":
        return True
    return bool(matches) and all(common for common, _ in matches)


def _history_leg_clock(leg: dict, context_rows: list) -> None:
    """Use only a same-date, same-fixture quote; never a same-player fallback."""
    if leg.get("commence_time"):
        return
    fixture = _history_fixture_fields(leg)
    day = str(leg.get("sent_date") or leg.get("date") or "")[:10]
    if not fixture or not day:
        return
    starts = set()
    for candidate in context_rows:
        if str(candidate.get("sent_date") or candidate.get("date") or candidate.get("created_at") or "")[:10] != day:
            continue
        if _history_fixture_conflict(candidate):
            continue
        matches, conflict = _history_fixture_overlap(fixture, _history_fixture_fields(candidate))
        if matches and not conflict:
            raw = candidate.get("raw") if isinstance(candidate.get("raw"), dict) else {}
            kickoff = candidate.get("commence_time") or raw.get("commence_time")
            if kickoff:
                starts.add(str(kickoff))
    if len(starts) == 1:
        leg["commence_time"] = starts.pop()


def select_settlement_picks(limit: int = 5000) -> List[Dict[str, Any]]:
    """Include retained combo legs only when bound to their own fixture."""
    rows = select_pick_rows(limit=limit)
    context_rows = list(rows)
    history = safe_json_load("picks_history.json", [])
    for entry in history if isinstance(history, list) else []:
        for combo in entry.get("kombis") or []:
            if combo.get("quote_invalidated") or str(combo.get("result") or "pending").lower() in {"win", "loss", "push", "void", "withdrawn"}:
                continue
            details = combo.get("leg_details") or combo.get("ladder_legs") or combo.get("legs") or []
            rungs = combo.get("ladder_legs") or []
            parent = _history_fixture_fields(combo)
            features = combo.get("features") if isinstance(combo.get("features"), dict) else {}
            scope = str(combo.get("combo_scope") or features.get("combo_scope") or "").strip().lower()
            ladder_player = norm_name(combo.get("player") or combo.get("player_name"))
            # Preserve old, single-player ladders without stored matchup IDs.
            # They are not Cross legs and use the existing player/day settlement.
            legacy_ladder = bool(combo.get("type") == "ladder" and ladder_player
                                 and scope not in {"cross", "cross_game", "multi_game"}
                                 and not parent and not _history_fixture_conflict(combo)
                                 and all(not _history_fixture_fields(x) and not _history_fixture_conflict(x)
                                         and norm_name(x.get("player") or x.get("player_name") or ladder_player) == ladder_player
                                         for x in [*details, *rungs] if isinstance(x, dict)))
            allow_parent = _history_parent_fixture_allowed(
                combo, [leg for leg in details if isinstance(leg, dict)]
                + [rung for rung in rungs if isinstance(rung, dict)], parent)
            for i, detail in enumerate(details):
                if not isinstance(detail, dict):
                    continue
                leg = dict(detail)
                if _history_fixture_conflict(leg):
                    continue
                if combo.get("type") == "ladder" and i < len(rungs) and isinstance(rungs[i], dict):
                    rung = rungs[i]
                    if _history_fixture_conflict(rung):
                        continue
                    _, conflict = _history_fixture_overlap(
                        _history_fixture_fields(leg), _history_fixture_fields(rung))
                    if conflict:
                        continue
                    leg.update({k: v for k, v in rung.items() if v is not None and v != ""})
                raw = leg.get("raw") if isinstance(leg.get("raw"), dict) else {}
                fixture = _history_fixture_fields(leg)
                for field in _HISTORY_FIXTURE_KEYS:
                    leg.pop(field, None)
                leg.update(fixture)
                if not leg.get("commence_time") and raw.get("commence_time"):
                    leg["commence_time"] = raw["commence_time"]
                if allow_parent:
                    linked, conflict = _history_fixture_overlap(fixture, parent)
                    if not conflict and (linked or not fixture):
                        for field, value in parent.items():
                            leg.setdefault(field, value)
                        if not leg.get("commence_time") and combo.get("commence_time"):
                            leg["commence_time"] = combo["commence_time"]
                if not _history_fixture_fields(leg) and not legacy_ladder:
                    continue  # Never submit a sparse Cross leg under another game's ID.
                for key in ("sport", "league", "created_at"):
                    if not leg.get(key) and combo.get(key):
                        leg[key] = combo[key]
                if combo.get("type") == "ladder" and not leg.get("player") and combo.get("player"):
                    leg["player"] = combo["player"]
                leg.setdefault("date", entry.get("date"))
                leg.setdefault("league", leg.get("sport"))
                _history_leg_clock(leg, context_rows)
                if not allow_parent and not legacy_ladder and str(leg.get("league") or leg.get("sport") or "").upper() == "NBA":
                    # A Cross leg must never settle from a player + day guess downstream.
                    leg["_require_exact_settlement_fixture"] = True
                # Virtual legs must never mirror their status onto a parent row.
                leg = _normalise_pick_row(leg, "history_leg")
                leg["_source_tables"] = []
                rows.append(leg)
    unique = {}
    for row in rows:
        unique.setdefault(pick_id(row), row)
    return list(unique.values())[:limit]


def pick_id(row: Dict[str, Any]) -> str:
    """Stable cross-table pick identity.

    Never use a bare numeric database id as the primary identity because the
    legacy and canonical pick tables can contain the same numeric id.
    """
    explicit = row.get("pick_id") or row.get("row_hash") or row.get("selection_id")
    if explicit:
        return str(explicit)
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    date_key = str(row.get("sent_date") or row.get("date") or row.get("created_at") or "")[:10]
    dedup = str(row.get("dedup_key") or row.get("pick_key") or "").strip()
    event = str(
        row.get("event_id") or row.get("game_id") or row.get("source_game_id")
        or raw.get("source_event_id") or raw.get("event_id") or ""
    ).strip()
    book = str(row.get("bookmaker") or row.get("book") or raw.get("bookmaker") or "").strip().lower()
    if dedup:
        return hash_key("pick", date_key, dedup, event, book)
    return hash_key(
        "pick", date_key,
        row.get("player") or row.get("player_name") or row.get("selection"),
        row.get("market") or row.get("prop_type"),
        row.get("line") or row.get("point"),
        row.get("side") or row.get("direction"),
        event, book,
    )

def implied_prob(decimal_odds: Any) -> Optional[float]:
    odds = to_float(decimal_odds)
    if not odds or odds <= 1:
        return None
    return 1.0 / odds

def american_to_decimal(x: Any) -> Optional[float]:
    v = to_float(x)
    if v is None:
        return None
    if v > 0:
        return 1 + v / 100.0
    if v < 0:
        return 1 + 100.0 / abs(v)
    return None
