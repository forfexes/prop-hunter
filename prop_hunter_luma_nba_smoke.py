"""Bounded, read-only LUMA smoke test. Reads a single player's verified L15 JSON.
Reports counts, never individual game/player observations or writes to storage.
"""
import json
import re
import sys
from datetime import date
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener

from prop_hunter_luma_nba_fallback import identity, propose_missing

URL = "https://lumahoops.org/api/luma/q"
LIMIT = 262144


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def plan(apps, before):
    if not isinstance(apps, list) or len(apps) != 15:
        raise ValueError("exactly 15 verified appearances required")
    if not isinstance(before, str) or date.fromisoformat(before).isoformat() != before:
        raise ValueError("invalid cutoff")
    keys = []
    for ap in apps:
        if (not isinstance(ap, dict) or ap.get("league") != "NBA"
                or ap.get("played") is not True or ap.get("final") is not True):
            raise ValueError("appearances must be confirmed final NBA games")
        key = identity(ap, "player_id", "game_date")
        if key is None or key[2] >= before:
            raise ValueError("invalid appearance identity or date")
        keys.append(key)
    if len({k[0] for k in keys}) != 1 or len({k[1] for k in keys}) != 15:
        raise ValueError("one player and 15 distinct games required")
    pid = int(keys[0][0])
    games = ", ".join(str(int(k[1])) for k in keys)
    sql = ("select pid, game_id, date, team, opp, min, pts, reb, ast, stl, blk, "
           f"fg3m, fga, fta, tov from box_game where pid = {pid} "
           f"and game_id in ({games}) order by date desc, game_id desc limit 31")
    return sql, keys


def fetch(sql, *, opener=None):
    request = Request(URL, method="POST", headers={"Content-Type": "application/json",
                      "Accept": "application/json"}, data=json.dumps(
                      {"tool": "sql", "args": {"query": sql}}).encode("utf-8"))
    with (opener or build_opener(NoRedirect()).open)(request, timeout=10) as response:
        raw = response.read(LIMIT + 1)
    if len(raw) > LIMIT:
        raise ValueError("response too large")
    return json.loads(raw)


def rows_from(payload):
    if not isinstance(payload, dict):
        raise ValueError("unexpected provider envelope")
    if payload.get("ok") is not True or payload.get("tool") != "sql" or payload.get("truncated") is not False:
        raise ValueError("provider did not return a complete SQL result")
    result = payload
    rows = result.get("rows")
    if not isinstance(rows, list) or len(rows) >= 31:
        raise ValueError("unexpected provider row count")
    if not all(isinstance(row, dict) for row in rows):
        columns = result.get("columns")
        if (not isinstance(columns, list) or not all(isinstance(c, str) for c in columns)
                or len(set(columns)) != len(columns)
                or not all(isinstance(row, list) and len(row) == len(columns) for row in rows)):
            raise ValueError("unexpected provider row shape")
        rows = [dict(zip(columns, row)) for row in rows]
    return rows


def smoke(apps, before, *, opener=None):
    sql, keys = plan(apps, before)
    rows = rows_from(fetch(sql, opener=opener))
    wanted = set(keys)
    matched = {}
    for row in rows:
        key = identity(row, "pid", "date", luma=True)
        if key in wanted:
            matched.setdefault(key, []).append(row.get("min"))
    proposals = propose_missing(apps, rows)
    return dict(expected=15, returned=len(rows), exact_positive_matches=sum(
        len(values) == 1 and type(values[0]) is int and values[0] > 0
        for values in matched.values()), proposals=len(proposals),
        production_enabled=False)


def main():
    try:
        raw = sys.stdin.buffer.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise ValueError
        packet = json.loads(raw)
        if not isinstance(packet, dict):
            raise ValueError
        print(json.dumps(smoke(packet.get("appearances"), packet.get("before"))))
        return 0
    except (ValueError, URLError, OSError):
        # Do not print HTTP bodies, queries or raw input.
        print("Invalid input, unexpected response or source unavailable", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
