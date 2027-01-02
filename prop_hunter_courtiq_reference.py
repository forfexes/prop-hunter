"""CourtIQ public finished-result reference parser (not a bookmaker or settlement feed).

Input: user-authorized, locally captured visible result rows, one per line.
No fetching, login, credentials, paywall bypass, or automatic database writes.
The source does not expose native game/player IDs or bookmaker prices. Output
must stay reference-only; never use it for official L5, settlement or EV.
"""
from datetime import datetime, timezone
from decimal import Decimal
import re
from zoneinfo import ZoneInfo

ROW = re.compile(
    r"(?P<player>.+?)\s+(?P<away>[A-Z]{2,4}) @ (?P<home>[A-Z]{2,4})\s*·\s*"
    r"(?P<start>\d{1,2} [A-Za-z]{3} \d{4}, \d{2}:\d{2})\s+"
    r"(?P<side>Over|Under) (?P<line>\d+(?:\.\d+)?) "
    r"(?P<market>PTS|REB|AST|3PM|PR|PA|RA|PRA)\s+Posted\s+"
    r"(?P<posted>\d{1,2} [A-Za-z]{3} \d{4}, \d{2}:\d{2})\s+"
    r"(?P<actual>\d+|—)\s+Final stat\s+(?P<status>Win|Loss|Push|Void)"
)
UK = ZoneInfo("Europe/London")


def _utc(value):
    naive = datetime.strptime(value, "%d %b %Y, %H:%M")
    candidate = naive.replace(tzinfo=UK)
    if candidate.utcoffset() != candidate.replace(fold=1).utcoffset():
        raise ValueError("ambiguous/nonexistent UK local time")
    instant = candidate.astimezone(timezone.utc)
    if instant.astimezone(UK).replace(tzinfo=None) != naive:
        raise ValueError("invalid UK local time")
    return instant.isoformat()


def parse_row(text):
    match = ROW.fullmatch(" ".join(text.split()))
    if not match:
        raise ValueError("not a complete displayed final result")
    row = match.groupdict()
    if row["away"] == row["home"]:
        raise ValueError("identical teams")
    start, posted = _utc(row["start"]), _utc(row["posted"])
    if posted > start:
        raise ValueError("published after start")
    line = Decimal(row["line"])
    actual = None if row["actual"] == "—" else int(row["actual"])
    status = row["status"].lower()
    if actual is None:
        if status != "void":
            raise ValueError("missing measured result")
    else:
        expected = ("push" if actual == line else
                    "win" if (actual > line) == (row["side"] == "Over") else "loss")
        if status != expected:
            raise ValueError("contradictory source grade")
    return {"source": "courtiq_public", "reference_only": True, "league": "NBA",
            "player_display": row["player"], "away_display": row["away"],
            "home_display": row["home"], "start_utc": start, "posted_utc": posted,
            "stat": row["market"], "side": row["side"].lower(),
            "line": str(line.normalize()), "actual": actual, "source_status": status,
            "native_game_id": None, "native_player_id": None, "bookmaker_odds": None}


def parse_rows(lines):
    """Deduplicate source display keys; quarantine conflicts, not official IDs."""
    results, rejected, conflicts = {}, [], set()
    for idx, text in enumerate(lines, 1):
        try:
            row = parse_row(text)
        except (ValueError, TypeError):
            rejected.append({"row": idx, "reason": "invalid_or_inconsistent"})
            continue
        key = tuple(row[k] for k in ("player_display", "away_display", "home_display",
                                      "start_utc", "stat", "side", "line"))
        if key in conflicts:
            continue
        previous = results.get(key)
        if previous:
            if (previous["actual"], previous["source_status"]) != (row["actual"], row["source_status"]):
                conflicts.add(key)
                del results[key]
                rejected.append({"row": idx, "reason": "conflicting_display_key"})
            elif row["posted_utc"] < previous["posted_utc"]:
                results[key] = row
        else:
            results[key] = row
    return list(results.values()), rejected
