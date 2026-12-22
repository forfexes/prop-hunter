#!/usr/bin/env python3
"""Read-only report for the legacy newest-N retention ranking.

L5/L10/L15 are feature windows, not deletion policies. Do not delete historical
gamelogs without a separate, explicitly approved archive/restore workflow.
"""
from __future__ import annotations

import argparse
import os
from collections import defaultdict
from typing import Dict, List, Tuple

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



def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true", help="legacy compatibility; deletions are disabled")
    args = parser.parse_args()

    if args.apply:
        log("gamelog retention skipped: automatic history deletion disabled; no database access")
        return

    rows = fetch_meta()
    ids = rank_delete_ids(rows)
    log(f"gamelog retention keep_per_player={KEEP} scanned={len(rows)} delete={len(ids)}")
    from prop_hunter_retention_guard import capacity_status, deletion_verdict
    cap = capacity_status(len(rows))
    log("gamelog capacity: " + cap["message"])
    if cap["level"] in {"exceeded", "invalid"}:
        print("::warning::gamelog table over capacity limit; validated archive required, nothing deleted")
    verdict = deletion_verdict(ids, None)  # no archive proof is wired in: always blocked
    log(f"gamelog deletion verdict allowed={verdict['allowed']} reasons={verdict['reasons']}")
    log("gamelog retention report only; no rows deleted")


if __name__ == "__main__":
    main()
