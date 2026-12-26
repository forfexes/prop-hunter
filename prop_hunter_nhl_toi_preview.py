"""Offline preview for missing numeric NHL minutes using retained MM:SS evidence.

No API/DB calls or writes. Reuse the exact live parser; never infer zero,
repair other fields, or authorize source reuse. Caller must supply the complete
same-source/date cohort and an independently verified row count.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date
import json
import sys

from prop_hunter_nhl_stat_preview import native, player_identity
from prop_hunter_results_nhl import _native_log_row, _NHL_OBSERVED_STATS, observed_count, toi_minutes


def _date(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("exact ISO date required")
    return parsed


def _keys(row):
    """All valid supplied aliases veto another row, even on a bad record."""
    raw = row.get("raw")
    if not isinstance(raw, dict):
        return set()
    games = {native(obj[k],10) for obj, keys in ((row,("game_id","source_game_id")),
             (raw,("gameId","game_id","source_game_id"))) for k in keys if k in obj}
    players = {native(obj[k],7) for obj, keys in ((row,("player_id",)),
               (raw,("source_player_id","player_id","playerId"))) for k in keys if k in obj}
    return {(game,player) for game in games - {None} for player in players - {None}}


def preview_retained_minutes(rows, *, expected_rows, start_day, end_day, as_of, authorised=False):
    if authorised is not True:
        raise PermissionError("Verified retained source reuse required")
    start, end, today = map(_date,(start_day,end_day,as_of))
    if (type(expected_rows) is not int or expected_rows < 0 or not isinstance(rows,list)
            or len(rows) != expected_rows or not start <= end < today):
        raise ValueError("incomplete or invalid retained scope")
    ids, identity_counts, name_counts = set(), Counter(), Counter()
    for row in rows:
        if (not isinstance(row,dict) or type(row.get("id")) is not int or row["id"] <= 0
                or row["id"] > 9223372036854775807 or row["id"] in ids or row.get("league") != "NHL" or row.get("sport") != "NHL"
                or row.get("source") != "nhl_official_api" or "minutes" not in row
                or not start <= _date(row["game_date"]) <= end):
            raise ValueError("unexpected, duplicate or out-of-scope retained row")
        ids.add(row["id"])
        identity_counts.update(_keys(row))
        name_counts[(row.get("game_id"),row.get("normalized_name"))] += 1

    proposals, reasons = [], Counter()
    for row in rows:
        if row["minutes"] is not None:
            reasons["existing_minutes"] += 1
            continue
        raw = row.get("raw")
        pid = player_identity(row)
        if not pid or not isinstance(raw,dict):
            reasons["unproven_native_player"] += 1
            continue
        gid = row.get("game_id")
        if identity_counts[(gid,pid)] != 1 or name_counts[(gid,row.get("normalized_name"))] != 1:
            reasons["ambiguous_retained_identity"] += 1
            continue
        name = row.get("player_name")
        if not isinstance(name,str) or not name.strip():
            reasons["unproven_identity_or_toi"] += 1
            continue
        parsed = _native_log_row(name,pid,raw,today)
        minutes = toi_minutes(row.get("toi"))
        if (not parsed or minutes is None or raw.get("toi") != row.get("toi")
                or parsed.get("minutes") != minutes or any(parsed.get(k) != row.get(k)
                for k in ("season","game_id","source_game_id","game_date","team","opponent","normalized_name"))):
            reasons["unproven_identity_or_toi"] += 1
            continue
        compared = [k for k in _NHL_OBSERVED_STATS if row.get(k) is not None and parsed.get(k) is not None]
        direct_fields = {"goals":"goals","assists_hockey":"assists","shots_on_goal":"shots",
                         "goalie_saves":"saves","blocked_shots":"blockedShots","power_play_points":"powerPlayPoints"}
        direct = [k for k in compared if k in direct_fields and observed_count(raw,direct_fields[k]) is not None]
        if (len(direct) < 2 or any(type(row[k]) not in (int,float) or row[k] != parsed[k] for k in compared)):
            reasons["insufficient_or_conflicting_measured_stats"] += 1
            continue
        # A proposal, not an UPDATE payload. The target is unchanged and would
        # need fresh null-only, same-source identity revalidation before writing.
        proposals.append({"id":row["id"],"game_id":gid,"player_id":pid,
                          "game_date":row["game_date"],"team":row["team"],"opponent":row["opponent"],
                          "expected_toi":row["toi"],"minutes":minutes,"measured_agreements":len(compared),"direct_agreements":len(direct)})
        reasons["exact_proposal"] += 1
    return {"source":"nhl_official_api_retained", "rows":len(rows),
            "reasons":dict(reasons), "proposals":proposals}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--authorised-source", action="store_true")
    parser.add_argument("--expected-rows", type=int, required=True)
    parser.add_argument("--start-day", required=True)
    parser.add_argument("--end-day", required=True)
    parser.add_argument("--as-of", required=True)
    args = parser.parse_args()
    if not args.authorised_source:
        parser.error("verified retained source reuse required")
    print(json.dumps(preview_retained_minutes(json.load(sys.stdin),expected_rows=args.expected_rows,
        start_day=args.start_day,end_day=args.end_day,as_of=args.as_of,authorised=True)))


if __name__ == "__main__":
    main()
