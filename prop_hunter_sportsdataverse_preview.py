"""Audit hoopR/wehoop ESPN release data without writing to Prop Hunter.

Data prepared and provided by SportsDataverse (CC BY 4.0 for its contribution).
Upstream rights still apply. These are ESPN box scores, not official Usage.
"""
import argparse
import csv
import json
import re
from collections import Counter
from datetime import datetime
from decimal import Decimal, InvalidOperation

FIELDS = ("points", "rebounds", "assists", "blocks", "steals",
          "field_goals_attempted", "free_throws_attempted", "turnovers")
CREDIT = "Data prepared and provided by SportsDataverse (ESPN source)."


def posid(value):
    return isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value) is not None


def instant(value):
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    return stamp if stamp.tzinfo is not None else None


def integer(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]+(?:[.]0+)?", value):
        return None
    return int(value.partition(".")[0])


def positive_minutes(value):
    if not isinstance(value, str):
        return False
    if re.fullmatch(r"[0-9]{1,3}:[0-5][0-9]", value):
        return any(int(s) for s in value.split(":"))
    try:
        return bool(re.fullmatch(r"[0-9]{1,3}(?:[.][0-9]+)?", value)) and Decimal(value) > 0
    except InvalidOperation:
        return False


def final_games(schedule, season):
    games = {}
    seen = Counter(g.get("game_id") for g in schedule)
    for g in schedule:
        gid, home, away = (g.get(k) for k in ("game_id", "home_id", "away_id"))
        kickoff = instant(g.get("game_date_time"))
        if (all(posid(x) for x in (gid, home, away)) and home != away
                and seen[gid] == 1 and kickoff and g.get("season") == season
                and g.get("season_type") in {"2", "3"}
                and g.get("status_type_completed") == "true" and g.get("status_type_state") == "post"
                and (g.get("status_type_name") or "").startswith("STATUS_FINAL")
                and integer(g.get("home_score")) is not None and integer(g.get("away_score")) is not None
                and integer(g.get("home_score")) != integer(g.get("away_score"))):
            games[gid] = (home, away, kickoff, g.get("season_type"))
    return games


def audit(schedule, boxes, season):
    games = final_games(schedule, season)
    counts = Counter()
    visits = Counter((r.get("game_id"), r.get("athlete_id")) for r in boxes)
    validated = {}
    for r in boxes:
        gid, aid, team, opp = (r.get(k) for k in ("game_id", "athlete_id", "team_id", "opponent_team_id"))
        k = (gid, aid)
        g = games.get(gid)
        if not g:
            counts["no_valid_final_game"] += 1
            continue
        home, away, kickoff, phase = g
        if (not posid(aid) or visits[k] != 1 or instant(r.get("game_date_time")) != kickoff
                or r.get("season") != season or r.get("season_type") != phase
                or (team, opp, r.get("home_away")) not in {(home, away, "home"), (away, home, "away")}):
            counts["identity_or_fixture_conflict"] += 1
            continue
        if r.get("did_not_play") == "true":
            counts["dnp"] += 1
            continue
        if r.get("did_not_play") != "false" or not positive_minutes(r.get("minutes")):
            counts["minutes_or_participation_unproven"] += 1
            continue
        validated[k] = {field: integer(r.get(field)) for field in FIELDS}
        counts["verified_appearances"] += 1
    report = {"source_credit": CREDIT, "season": season, "final_games": len(games),
              "final_games_with_verified_rows": len({gid for gid, _ in validated}),
              "counts": dict(counts), "verified_fields": {
                  f: sum(stats[f] is not None for stats in validated.values()) for f in FIELDS},
              "official_usage_rows": 0, "mode": "offline"}
    return validated, report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("season")
    p.add_argument("schedule_csv", type=argparse.FileType("r", encoding="utf-8-sig"))
    p.add_argument("player_csv", type=argparse.FileType("r", encoding="utf-8-sig"))
    args = p.parse_args()
    _, report = audit(list(csv.DictReader(args.schedule_csv)), list(csv.DictReader(args.player_csv)), args.season)
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
