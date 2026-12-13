"""Build read-only NFL team context from FTN and nflverse play-by-play CSVs.

Example: python prop_hunter_nfl_ftn_context.py chart.csv pbp.csv.gz --season 2026 --through-week 13
Only use completed weeks ending before the forecast. Never writes to production.
"""
import argparse
from collections import Counter, defaultdict
import csv
import gzip
import json
import re
from pathlib import Path

CREDIT = "FTN Data via nflverse (CC BY-SA 4.0): https://nflreadr.nflverse.com/reference/load_ftn_charting.html"
METRICS = {"motion": "is_motion", "play_action": "is_play_action", "rpo": "is_rpo"}
CHART = {"season", "week", "nflverse_game_id", "nflverse_play_id", "qb_location", *METRICS.values()}
PBP = {"game_id", "play_id", "posteam", "play_type", "season", "week", "season_type"}
TEAM = re.compile(r"[A-Z]{2,3}")
IDENT = re.compile(r"([0-9]+)(?:\.0+)?$")


def play_key(game, play):
    m = IDENT.fullmatch(str(play or "").strip())
    return (game, int(m.group(1))) if game and m and int(m.group(1)) > 0 else None


def rows(path, required):
    opener = gzip.open if str(path).endswith(".gz") else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError("Missing columns: " + ", ".join(sorted(required - set(reader.fieldnames or ()))))
        yield from reader


def tally(chart, pbp, season, through_week):
    if not 1 <= through_week <= 18:
        raise ValueError("through_week must be in 1..18")
    valid_weeks = {str(w) for w in range(1, through_week + 1)}
    season = str(season)
    by_key = {}
    dup = set()
    for r in pbp:
        if r["season"] != season or r["week"] not in valid_weeks or r["season_type"] != "REG":
            continue
        key = play_key(r["game_id"], r["play_id"])
        if key is None:
            continue
        if key in by_key:
            dup.add(key)
        by_key[key] = {k: r[k] for k in ("week", "posteam", "play_type")}

    eligible = Counter((int(r["week"]), key[0], r["posteam"])
                       for key, r in by_key.items() if key not in dup
                       and r["play_type"] in {"pass", "run"} and TEAM.fullmatch(r["posteam"] or ""))
    chart_by_key = defaultdict(list)
    for r in chart:
        if r["season"] == season and r["week"] in valid_weeks:
            key = play_key(r["nflverse_game_id"], r["nflverse_play_id"])
            if key:
                chart_by_key[key].append(r)
    totals = defaultdict(Counter)
    audit = Counter()
    for key, candidates in chart_by_key.items():
        if key in dup or len(candidates) != 1:
            audit["ambiguous_play"] += 1
            continue
        r = by_key.get(key)
        c = candidates[0]
        if not r or r["week"] != c["week"]:
            audit["unmatched_play"] += 1
            continue
        team = r["posteam"]
        if r["play_type"] not in {"pass", "run"} or not TEAM.fullmatch(team or ""):
            audit["excluded_play"] += 1
            continue
        v = totals[(int(r["week"]), key[0], team)]
        v["charted_plays"] += 1
        for label, field in METRICS.items():
            bit = (c[field] or "").strip().lower()
            if bit in {"true", "false"}:
                v[label + "_known"] += 1
                v[label + "_count"] += int(bit == "true")
        pos = (c["qb_location"] or "").strip().lower()
        if pos in {"u", "s", "p"}:
            v["qb_known"] += 1
            v["qb_" + pos] += 1
        audit["accepted_play"] += 1
    games = []
    for (week, game_id, team), v in sorted(totals.items()):
        features = {k: {"count": v[k+"_count"], "known": v[k+"_known"],
                        "rate": v[k+"_count"]/v[k+"_known"] if v[k+"_known"] else None}
                    for k in METRICS}
        games.append({"week": week, "game_id": game_id, "team": team,
                      "charted_plays": v["charted_plays"], "pbp_plays": eligible[(week, game_id, team)],
                      "features": features,
                      "qb_alignment": {"known": v["qb_known"], "under_center": v["qb_u"],
                                       "shotgun": v["qb_s"], "pistol": v["qb_p"]}})
    return {"source": "ftn_via_nflverse", "credit": CREDIT, "season": int(season),
            "through_week": through_week, "audit": dict(audit), "games": games,
            "write_enabled": False}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("chart", type=Path)
    p.add_argument("pbp", type=Path)
    p.add_argument("--season", type=int, required=True)
    p.add_argument("--through-week", type=int, required=True)
    args = p.parse_args()
    print(json.dumps(tally(rows(args.chart, CHART), rows(args.pbp, PBP),
                           args.season, args.through_week), indent=2))


if __name__ == "__main__":
    main()
