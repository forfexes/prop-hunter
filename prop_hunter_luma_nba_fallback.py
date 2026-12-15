"""Offline NBA LUMA boxscore fallback, no fetch, persistence or Usage feature.

Only call with exact LUMA/native NBA IDs already matched to independently verified
appearances. LUMA release model licensing isn't confirmation for raw betting use.
"""
import argparse
import json
import re
import sys
from datetime import date

ATTRIBUTION = "LUMA Basketball Research, NBA box scores (https://lumahoops.org/developers)"
FIELDS = {"points": "pts", "rebounds": "reb", "assists": "ast", "steals": "stl",
          "blocks": "blk", "threes_made": "fg3m", "field_goals_attempted": "fga",
          "free_throws_attempted": "fta", "turnovers": "tov"}


def identity(row, pid_key, day_key, *, luma=False):
    pid, gid, day = (row.get(k) for k in (pid_key, "game_id", day_key))
    if not re.fullmatch(r"[1-9][0-9]{0,9}", str(pid)):
        return None
    if luma and type(gid) is int and re.fullmatch(r"[24][0-9]{7}", str(gid)):
        gid = f"{gid:010d}"
    if not isinstance(gid, str) or not re.fullmatch(r"00[24][0-9]{7}", gid):
        return None
    try:
        if date.fromisoformat(day).isoformat() != day:
            return None
    except (TypeError, ValueError):
        return None
    pair = (row.get("team"), row.get("opp"))
    if pair[0] == pair[1] or not all(re.fullmatch(r"[A-Z]{3}", str(x)) for x in pair):
        return None
    return str(pid), gid, day, *pair


def propose_missing(appearances, luma_rows, *, raw_use_authorized=False):
    """Return sparse L15 basic-stat proposals; never change inputs.

    appearances must be the authoritative appearance timeline, including missing
    market values, not just rows with complete stats. The latest 15 completed,
    played games are selected before matching LUMA. All IDs and dates must
    already be in the NBA provider namespace and calendar convention.
    """
    if raw_use_authorized is not True:
        return []
    candidates, duplicate = {}, set()
    for row in luma_rows:
        if not isinstance(row, dict):
            continue
        key = identity(row, "pid", "date", luma=True)
        if key is None:
            continue
        if key in candidates:
            duplicate.add(key)
        candidates[key] = row

    by_player, seen, bad = {}, set(), set()
    for ap in appearances:
        if not isinstance(ap, dict) or ap.get("league") != "NBA":
            continue
        if ap.get("final") is not True or ap.get("played") is not True:
            continue
        key = identity(ap, "player_id", "game_date")
        pid = str(ap.get("player_id"))
        if key is None:
            bad.add(pid)
            continue
        if key[:2] in seen:
            bad.add(pid)
        seen.add(key[:2])
        by_player.setdefault(pid, []).append((key, ap))
    out = []
    for pid, rows in sorted(by_player.items()):
        if pid in bad:
            continue
        for key, ap in sorted(rows, key=lambda x: (x[0][2], x[0][1]), reverse=True)[:15]:
            row = candidates.get(key)
            if row is None or key in duplicate or type(row.get("min")) is not int or row["min"] <= 0:
                continue
            values = {k: row[src] for k, src in FIELDS.items() if ap.get(k) is None
                      and type(row.get(src)) is int and row[src] >= 0}
            if values:
                out.append(dict(league="NBA", player_id=pid, game_id=key[1], game_date=key[2],
                                team=key[3], opp=key[4], source="luma_nba_box_game",
                                attribution=ATTRIBUTION, values=values))
    return out


def main(argv=None):
    """Read a JSON packet on stdin and print an offline report to stdout."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-use-authorized", action="store_true",
                        help="Use only with separately confirmed rights to these raw data")
    opts = parser.parse_args(argv)
    try:
        raw = sys.stdin.buffer.read(8_000_001)
        if len(raw) > 8_000_000:
            raise ValueError
        packet = json.loads(raw)
        if not isinstance(packet, dict):
            raise ValueError
        apps, rows = packet.get("appearances"), packet.get("luma_rows")
        if not isinstance(apps, list) or not isinstance(rows, list):
            raise ValueError
    except (ValueError, UnicodeError):
        print("Expected an input JSON object with appearances and luma_rows lists", file=sys.stderr)
        return 2
    proposals = propose_missing(apps, rows, raw_use_authorized=opts.raw_use_authorized)
    print(json.dumps(dict(authorized=opts.raw_use_authorized, count=len(proposals), proposals=proposals)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
