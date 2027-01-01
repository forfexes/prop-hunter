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
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener
from pathlib import Path

SPORTS = frozenset({"nba", "nfl", "nhl"})
BOOKS = ("fanduel", "betrivers", "pinnacle", "novig", "prizepicks", "underdog")
SOURCE = "https://getoddsapi.com/player-props-today"
ATTRIBUTION = "Data: getoddsapi.com"
MAX_BYTES = 2_000_000
TIMEOUT_SECONDS = 8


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


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _failure(sport, status):
    return {"provider": ATTRIBUTION, "source": SOURCE, "sport": sport,
            "usage": "coverage_only", "production_eligible": 0, "status": status}


def fetch_public_board(sport, now, opener=None):
    """One bounded, keyless GET of the documented public export."""
    if sport not in SPORTS or now.tzinfo is None:
        raise ValueError("supported sport and timezone-aware clock required")
    url = f"{SOURCE}/data/{sport}.json"
    opener = opener if opener is not None else build_opener(_NoRedirect())
    request = Request(url, headers={"Accept": "application/json",
                                    "User-Agent": "PROP-HUNTER-coverage-audit/1.0"})
    try:
        with opener.open(request, timeout=TIMEOUT_SECONDS) as response:
            if response.geturl() != url:
                return _failure(sport, "redirect_blocked")
            if response.status != 200:
                return _failure(sport, "rate_limited" if response.status == 429 else "http_error")
            if response.headers.get_content_type() != "application/json":
                return _failure(sport, "invalid_content_type")
            raw = response.read(MAX_BYTES + 1)
    except HTTPError as exc:
        status = "rate_limited" if exc.code == 429 else "redirect_blocked" if 300 <= exc.code < 400 else "http_error"
        exc.close()
        return _failure(sport, status)
    except (URLError, OSError, TimeoutError, ValueError):
        return _failure(sport, "transport_error")
    if len(raw) > MAX_BYTES:
        return _failure(sport, "size_limit")
    try:
        payload = json.loads(raw)
    except (ValueError, RecursionError):
        return _failure(sport, "invalid_json")
    return audit(payload, sport, now)


def audit_public_boards(now, opener=None):
    """At most one request per sport; stop all requests on provider throttling."""
    results = []
    throttled = False
    for sport in sorted(SPORTS):
        result = (_failure(sport, "skipped_rate_limit") if throttled
                  else fetch_public_board(sport, now, opener))
        results.append(result)
        throttled = throttled or result["status"] == "rate_limited"
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sport", choices=sorted(SPORTS), nargs="?")
    parser.add_argument("file", type=Path, nargs="?")
    parser.add_argument("--public", action="store_true", help="audit the three public exports without saving any raw data")
    args = parser.parse_args()
    if args.public:
        if args.sport or args.file:
            parser.error("--public cannot be combined with a local input")
        print(json.dumps(audit_public_boards(datetime.now(timezone.utc)), sort_keys=True))
        return
    if not args.sport or not args.file:
        parser.error("sport and file are required unless --public is used")
    with args.file.open("rb") as handle:
        raw = handle.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        parser.error("input exceeds size budget")
    print(json.dumps(audit(json.loads(raw), args.sport, datetime.now(timezone.utc)), sort_keys=True))


if __name__ == "__main__":
    main()
