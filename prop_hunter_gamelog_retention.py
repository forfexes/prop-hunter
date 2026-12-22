#!/usr/bin/env python3
"""Read-only report for the legacy newest-N retention ranking.

L5/L10/L15 are feature windows, not deletion policies. Do not delete historical
gamelogs without a separate, explicitly approved archive/restore workflow.
"""
from __future__ import annotations

import argparse
import os
from collections import defaultdict
from typing import Dict, List, Optional, Tuple

from prop_hunter_shared_utils import log, supabase_client

TABLE = "prop_hunter_player_gamelogs"
KEEP = max(15, int(os.getenv("PH_GAMELOG_KEEP_PER_PLAYER", "15")))
PAGE = 1000


def fetch_meta() -> List[Dict]:
    sb = supabase_client()
    if sb is None:
        raise RuntimeError("Supabase missing")
    rows: List[Dict] = []
    last_id = None
    while True:
        query = (
            sb.table(TABLE)
            .select("id,sport,league,normalized_name,game_date,created_at")
            .order("id", desc=False)
            .limit(PAGE)
        )
        if last_id is not None:
            query = query.gt("id", last_id)
        batch = query.execute().data or []
        if not batch:
            break
        rows.extend(batch)
        last_id = batch[-1]["id"]
    return rows


def rank_delete_ids(rows: List[Dict]) -> List[int]:
    groups: Dict[Tuple[str, str, str], List[Dict]] = defaultdict(list)
    for row in rows:
        name = str(row.get("normalized_name") or "").strip()
        if not name:
            continue
        key = (
            str(row.get("sport") or "").upper(),
            str(row.get("league") or "").upper(),
            name,
        )
        groups[key].append(row)

    delete_ids: List[int] = []
    for items in groups.values():
        items.sort(
            key=lambda r: (
                str(r.get("game_date") or ""),
                str(r.get("created_at") or ""),
                int(r.get("id") or 0),
            ),
            reverse=True,
        )
        delete_ids.extend(int(r["id"]) for r in items[KEEP:] if r.get("id") is not None)
    return delete_ids



def count_rows() -> Optional[int]:
    """Budget-aware size check: ONE request, no rows transferred (count=exact, limit 1, id only).

    Returns None on any failure (including quota); callers must treat None as unsafe.
    """
    try:
        sb = supabase_client()
        if sb is None:
            return None
        res = sb.table(TABLE).select("id", count="exact").limit(1).execute()
        total = getattr(res, "count", None)
        return total if type(total) is int and total >= 0 else None
    except Exception as exc:  # noqa: BLE001 - any failure is "unknown", never "ok"
        log(f"gamelog capacity count failed: {type(exc).__name__}")
        return None


def capacity_check() -> dict:
    from prop_hunter_retention_guard import capacity_status
    status = capacity_status(count_rows())
    log("gamelog capacity: " + status["message"])
    if status["level"] in {"exceeded", "invalid", "unknown"}:
        print(f"::error::gamelog capacity {status['level']}: no deletion is enabled; "
              "archive validation and a capacity decision are required")
    elif status["level"] == "warn":
        print("::warning::gamelog table above 80% of capacity limit")
    return status


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="legacy compatibility; deletions are disabled")
    args = parser.parse_args()

    # Always runs, also for --apply: a single count-only request. Never deletes.
    status = capacity_check()
    if os.getenv("PH_CAPACITY_STRICT") == "1" and status["level"] in {"exceeded", "invalid", "unknown"}:
        raise SystemExit(2)

    if args.apply:
        log("gamelog retention skipped: automatic history deletion disabled; no full scan, no delete")
        return

    rows = fetch_meta()
    ids = rank_delete_ids(rows)
    log(f"gamelog retention keep_per_player={KEEP} scanned={len(rows)} delete={len(ids)}")
    log("gamelog retention report only; no rows deleted")


if __name__ == "__main__":
    main()
