"""Read-only coverage audit of GetOdds public boards, not a quote adapter.

Provider: Data: getoddsapi.com (https://getoddsapi.com/player-props-today).
Public board is capped and uses display identities and a board timestamp.
It cannot establish native player/event IDs or per-book capture timestamps.
No rows, prices or inferred probabilities are emitted to production.
Usage: python prop_hunter_getodds_board_audit.py nba downloaded_nba.json
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path

SPORTS = frozenset({"nba", "nfl", "nhl"})
BOOKS = ("fanduel", "betrivers", "pinnacle", "novig", "prizepicks", "underdog")
SOURCE = "https://getoddsapi.com/player-props-today"
ATTRIBUTION = "Data: getoddsapi.com"
MAX_BYTES = 2_000_000


def _timestamp(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt.astimezone(timezone.utc) if dt.tzinfo else None
    except (ValueError, OverflowError):
        return None


def audit(payload, sport, now):
    if sport not in SPORTS or now.tzinfo is None:
        raise ValueError("supported sport and timezone-aware clock required")
    report = {"provider": ATTRIBUTION, "source": SOURCE, "sport": sport,
              "usage": "coverage_only", "production_eligible": 0}
    if not isinstance(payload, dict) or payload.get("attribution") != ATTRIBUTION or payload.get("source") != SOURCE:
        return dict(report, status="invalid_source")
    boards = payload.get("boards")
    matches = [b for b in boards if isinstance(b, dict) and b.get("sport") == sport] if isinstance(boards, list) else []
    if len(matches) != 1:
        return dict(report, status="ambiguous_or_missing_board")
    board = matches[0]
    rows = board.get("rows")
    if not isinstance(rows, list) or type(board.get("rows_shown")) is not int or len(rows) != board["rows_shown"]:
        return dict(report, status="invalid_row_count")
    total = board.get("rows_total")
    if type(total) is not int or total < len(rows):
        return dict(report, status="invalid_row_count")
    updated = _timestamp(board.get("updated_at"))
    age = (now - updated).total_seconds() if updated else None
    statuses = board.get("sources")
    if not isinstance(statuses, dict):
        statuses = {}
    counts = Counter()
    seen = set()
    for row in rows:
        if not isinstance(row, dict) or row.get("sport") != sport:
            counts["malformed_or_wrong_sport"] += 1
            continue
        identity = tuple(row.get(k) for k in ("player", "team", "event", "stat", "starts_at"))
        if not all(isinstance(v, str) and v.strip() for v in identity) or not _timestamp(identity[-1]):
            counts["incomplete_display_identity"] += 1
            continue
        key = tuple(v.strip().casefold() for v in identity)
        if key in seen:
            counts["duplicate_display_identity"] += 1
            continue
        seen.add(key)
        # Native IDs and actual book observation times are not in the board's
        # documented schema. Even a fresh display row remains audit-only.
        counts["display_identity_only"] += 1
    state = "unavailable" if board.get("state") != "available" else "fresh_display_only"
    if state == "fresh_display_only" and (age is None or age < 0 or age > 1200):
        state = "stale_or_unverifiable_board"
    return dict(report, status=state, rows_received=len(rows), rows_reported_total=total,
                capped=len(rows) < total, board_age_seconds=age,
                source_states={b: statuses.get(b) if statuses.get(b) in ("available", "empty") else "unknown" for b in BOOKS},
                reasons=dict(counts))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sport", choices=sorted(SPORTS))
    parser.add_argument("file", type=Path)
    args = parser.parse_args()
    with args.file.open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        parser.error("input exceeds size budget")
    print(json.dumps(audit(json.loads(raw), args.sport, datetime.now(timezone.utc)), sort_keys=True))


if __name__ == "__main__":
    main()
