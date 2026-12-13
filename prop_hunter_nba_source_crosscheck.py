"""Compare Ball Exclusives with SportsDataverse NBA box scores locally.

Data prepared and provided by SportsDataverse (ESPN source).
Ball Exclusives: https://ballexclusives.com/data/
Agreement is not independent sourcing, official Usage or import permission.
"""
import argparse
import csv
import json
import zipfile
from collections import Counter, defaultdict
from pathlib import Path

from prop_hunter_ball_exclusives_sandbox import FINISHED, parse_player, read_rows
from prop_hunter_sportsdataverse_preview import audit, final_games, instant, integer


def clock_seconds(clock):
    if not isinstance(clock, str):
        return None
    parts = clock.split(":")
    if len(parts) == 1:
        mins = integer(clock)
        return 60 * mins if mins is not None else None
    if len(parts) == 2 and all(p.isascii() and p.isdigit() for p in parts):
        m, s = map(int, parts)
        if s < 60:
            return 60 * m + s
    return None


def compare(slate, players, schedule, boxes, season, ball_season):
    accepted, _ = audit(schedule, boxes, season)
    valid_games = final_games(schedule, season)
    games = {g.get("game_id"): g for g in schedule}
    repeats = Counter(g.get("event_id") for g in slate)
    by_line = defaultdict(list)
    for r in boxes:
        g, a = r.get("game_id"), r.get("athlete_id")
        if (g, a) in accepted and r.get("season_type") == "2":
            by_line[(g, r.get("team_abbreviation"), r.get("athlete_display_name"))].append(r)
    finals = {}
    counts = Counter()
    for b in slate:
        gid = b.get("event_id")
        g = games.get(gid, {})
        if (b.get("league"), b.get("season"), b.get("season_type")) != ("nba", ball_season, "regular"):
            continue
        if not FINISHED.fullmatch(b.get("status") or ""):
            continue
        stamp = instant(b.get("start_utc"))
        if (repeats[gid] == 1 and stamp and stamp == instant(g.get("game_date_time"))
                and gid in valid_games and g.get("season_type") == "2"
                and b.get("home_abbr") != b.get("away_abbr")
                and all(b.get(side + "_abbr") and b.get(side + "_abbr") == g.get(side + "_abbreviation")
                        and integer(b.get(side + "_score")) is not None
                        and integer(b.get(side + "_score")) == integer(g.get(side + "_score"))
                        for side in ("home", "away"))):
            finals[gid] = b
        else:
            counts["fixture_unconfirmed"] += 1
    repeat_rows = Counter((p.get("event_id"), p.get("team_abbr"), p.get("player")) for p in players)
    matches = defaultdict(list)
    for p in players:
        gid, team, name = key = (p.get("event_id"), p.get("team_abbr"), p.get("player"))
        g = finals.get(gid)
        if not g:
            continue
        if (p.get("league"), p.get("season"), p.get("date")) != ("nba", ball_season, g.get("date")):
            counts["player_fixture_conflict"] += 1
            continue
        if repeat_rows[key] != 1 or not name or (team, p.get("opponent_abbr")) not in {
                (g["home_abbr"], g["away_abbr"]), (g["away_abbr"], g["home_abbr"])}:
            counts["ambiguous_ball_line"] += 1
            continue
        line = parse_player(p)
        if line is None:
            counts["dnp_or_no_verified_appearance"] += 1
            continue
        candidates = by_line[key]
        if len(candidates) != 1 or p.get("opponent_abbr") != candidates[0].get("opponent_team_abbreviation"):
            counts["no_unique_exact_identity"] += 1
            continue
        r = candidates[0]
        side = r["home_away"]
        if team != g[side + "_abbr"]:
            counts["player_fixture_conflict"] += 1
            continue
        espn_line = (clock_seconds(r.get("minutes")), integer(r.get("points")),
                     integer(r.get("field_goals_made")), integer(r.get("field_goals_attempted")))
        if line != espn_line:
            counts["minutes_or_stat_disagreement"] += 1
            continue
        matches[(gid, r["athlete_id"])].append(key)
    counts["matched_appearances"] = sum(len(v) == 1 for v in matches.values())
    counts["duplicate_espn_keys"] = sum(len(v) != 1 for v in matches.values())
    return {"mode": "offline", "verified_fixtures": len(finals), "counts": dict(counts),
            "official_usage_rows": 0, "importable_rows": 0,
            "source_credit": "Data prepared and provided by SportsDataverse (ESPN source); Ball Exclusives."}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ball_zip", type=Path)
    parser.add_argument("schedule_csv", type=argparse.FileType("r", encoding="utf-8-sig"))
    parser.add_argument("player_csv", type=argparse.FileType("r", encoding="utf-8-sig"))
    parser.add_argument("--season", default="2027")
    parser.add_argument("--ball-season", default="2026-27")
    args = parser.parse_args()
    with zipfile.ZipFile(args.ball_zip) as archive:
        games, players = (read_rows(archive, file) for file in ("games.csv", "players.csv"))
    print(json.dumps(compare(games, players, list(csv.DictReader(args.schedule_csv)),
                             list(csv.DictReader(args.player_csv)), args.season, args.ball_season),
                     sort_keys=True))


if __name__ == "__main__":
    main()
