"""Read-only structure check of the Ball Exclusives NBA season ZIP."""
import argparse
import collections
import csv
import datetime as dt
import hashlib
import io
import json
import re
import urllib.request
import zipfile
from pathlib import Path

ARCHIVE = ("https://ballexclusives.com/wp-content/uploads/btl-data/seasons/"
           "nba-2026-27/btl-nba-2026-27.zip")
SOURCE = "https://ballexclusives.com/data/"
GAME = "401937117"
FINISHED = re.compile(r"Final(?:/(?:[2-9])?OT)?")
MINUTES = re.compile(r"[0-9]+(?::[0-5][0-9])?")
FIELD_GOALS = re.compile(r"([0-9]+)-([0-9]+)")


def parse_player(row):
    # Fail closed if participation is missing or ambiguous. A real zero
    # points is valid, but zero minutes or a DNP flag is not an appearance.
    raw = row.get("MIN", "")
    fg = FIELD_GOALS.fullmatch(row.get("FG", ""))
    pts = row.get("PTS", "")
    if (row.get("did_not_play") != "false" or not MINUTES.fullmatch(raw)
            or not fg or not re.fullmatch(r"[0-9]+", pts)):
        return None
    mins, _, sec = raw.partition(":")
    seconds = 60 * int(mins) + int(sec or "0")
    made, attempts = map(int, fg.groups())
    return (seconds, int(pts), made, attempts) if seconds and made <= attempts else None


def read_rows(z, name):
    if z.getinfo(name).file_size > 12_000_000:
        raise ValueError(f"Oversized {name}")
    return list(csv.DictReader(io.TextIOWrapper(z.open(name), encoding="utf-8-sig", newline="")))


def inspect_archive(payload, season="2026-27"):
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        games = read_rows(z, "games.csv")
        players = read_rows(z, "players.csv")
    ids = [g["event_id"] for g in games]
    if not ids or len(ids) != len(set(ids)):
        raise ValueError("Missing or duplicate game IDs")
    eligible = {}
    for g in games:
        if g["league"] != "nba" or g["season"] != season:
            raise ValueError("Wrong league or season")
        if g["season_type"] != "regular" or not FINISHED.fullmatch(g["status"]):
            continue
        start = dt.datetime.fromisoformat(g["start_utc"].replace("Z", "+00:00"))
        if start.utcoffset() != dt.timedelta(0) or not g["home_abbr"] or not g["away_abbr"] or g["home_abbr"] == g["away_abbr"]:
            raise ValueError("Missing UTC kickoff or team pair")
        eligible[g["event_id"]] = g
    keys = collections.Counter((p["event_id"], p["team_abbr"], p["player"]) for p in players)
    counts = collections.Counter()
    control_stats = None
    for p in players:
        gid, team, name = p["event_id"], p["team_abbr"], p["player"]
        g = eligible.get(gid)
        if not g:
            counts["outside_completed_regular_games"] += 1
            continue
        if (keys[(gid, team, name)] != 1 or not name or p["league"] != "nba"
                or p["season"] != season or p["date"] != g["date"]
                or (team, p["opponent_abbr"]) not in {
                    (g["home_abbr"], g["away_abbr"]), (g["away_abbr"], g["home_abbr"])}):
            counts["ambiguous_rows"] += 1
            continue
        result = parse_player(p)
        if result is None:
            counts["dnp_rows" if p["did_not_play"] == "true" else "invalid_rows"] += 1
            continue
        counts["audited_stat_rows"] += 1
        if not result[1]:
            counts["valid_zero_point_rows"] += 1
        if (gid, team, name) == (GAME, "LAC", "Darius Garland"):
            start = dt.datetime.fromisoformat(g["start_utc"].replace("Z", "+00:00"))
            if (start, p["opponent_abbr"]) != (dt.datetime(2026, 12, 11, 3, 30, tzinfo=dt.timezone.utc), "HOU"):
                raise ValueError("Control fixture mismatch")
            control_stats = result
    if control_stats != (2040, 22, 9, 15):
        raise ValueError("Known control differs, is ambiguous, or is absent")
    return {"mode": "sandbox", "calendar_games": len(games),
            "completed_regular_games": len(eligible), "counts": dict(counts),
            "control_match": True, "source": SOURCE,
            "sha256": hashlib.sha256(payload).hexdigest(),
            "importable_rows": 0, "reason": "No independently verified player ID map or production rights in this job"}


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--archive", type=Path, help="Optional local copy of the official ZIP")
    args.add_argument("--report", type=Path, default=Path("ball_exclusives_sandbox_report.json"))
    opts = args.parse_args()
    limit = 12_000_000
    if opts.archive:
        with opts.archive.open("rb") as stream:
            payload = stream.read(limit + 1)
    else:
        with urllib.request.urlopen(ARCHIVE, timeout=30) as response:
            if not response.url.startswith("https://ballexclusives.com/"):
                raise ValueError("Unexpected archive download location")
            payload = response.read(limit + 1)
    if len(payload) > limit:
        raise ValueError("Archive exceeds download limit")
    report = inspect_archive(payload)
    opts.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
