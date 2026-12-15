"""Offline WNBA team box comparison for locally supplied Ball Exclusives JSON.

Provide an independent ESPN→WNBA fixture crosswalk as expected JSON:
espn_event_id, wnba_game_id, game_date (US Eastern), final=true,
home/away objects each with abbr, score, fga, fta, and optional
player_credited_tov, team_only_tov or total_tov. Abbreviations must match
the provider exactly. This script downloads nothing and never uses minutes.
Data credit: https://ballexclusives.com/data/
"""
import argparse
from datetime import datetime
import json
import re
from zoneinfo import ZoneInfo

REFERENCE = "https://ballexclusives.com/data/"
TURNOVERS = {
    "Turnovers": "player_credited_tov",
    "Team Turnovers": "team_only_tov",
    "Total Turnovers": "total_tov",
}


def _count(value):
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+", value):
        return int(value)
    raise ValueError("Invalid count")


def _attempts(raw):
    if not isinstance(raw, str) or not re.fullmatch(r"[0-9]+-[0-9]+", raw):
        raise ValueError("Invalid made-attempted pair")
    made, attempts = map(int, raw.split("-"))
    if made > attempts:
        raise ValueError("Makes exceed attempts")
    return attempts


def compare_boxscore(payload, expected):
    espn_id = expected["espn_event_id"]
    wnba_id = expected["wnba_game_id"]
    if not isinstance(espn_id, str) or not re.fullmatch(r"401[0-9]{6}", espn_id):
        raise ValueError("Exact verified ESPN event ID required")
    if not isinstance(wnba_id, str) or not re.fullmatch(r"[0-9]{10}", wnba_id):
        raise ValueError("Exact verified WNBA game ID required")
    box = payload["box_score"]
    game = box["game"]
    if (payload.get("source"), payload.get("league"), payload.get("event"), game.get("id")) != (
            "BTL_DATA_PRIV", "wnba", espn_id, espn_id):
        raise ValueError("Ball Exclusives WNBA event identity mismatch")
    if expected.get("final") is not True or game.get("state") != "post":
        raise ValueError("Only verified final fixtures may be compared")
    raw_start = datetime.fromisoformat(game["date"].replace("Z", "+00:00"))
    if raw_start.tzinfo is None:
        raise ValueError("Offset required for game timestamp")
    game_day = raw_start.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    if game_day != expected["game_date"]:
        raise ValueError("Eastern game date mismatch")
    teams = box["teams"]
    if not isinstance(teams, list) or len(teams) != 2:
        raise ValueError("Exactly two team stat lines required")
    by_abbr = {team["abbr"]: team for team in teams}
    sides = {game[side]["abbr"] for side in ("home", "away")}
    if len(sides) != 2 or set(by_abbr) != sides:
        raise ValueError("Team stat lines not uniquely matched to sides")
    compared = {}
    for side in ("home", "away"):
        observed, verified = game[side], expected[side]
        if observed["abbr"] != verified["abbr"] or _count(observed["score"]) != _count(verified["score"]):
            raise ValueError("Verified team or final score mismatch")
        stats = {}
        for entry in by_abbr[verified["abbr"]]["stats"]:
            key = entry["label"]
            if key not in {"FG", "FT", *TURNOVERS}:
                continue
            if key in stats:
                raise ValueError("Duplicate recognized team stat label")
            stats[key] = entry["value"]
        actual = {"fga": _attempts(stats["FG"]), "fta": _attempts(stats["FT"])}
        actual.update({key: _count(stats[label]) for label, key in TURNOVERS.items() if label in stats})
        if set(TURNOVERS.values()) <= actual.keys():
            if actual["player_credited_tov"] + actual["team_only_tov"] != actual["total_tov"]:
                raise ValueError("Inconsistent provider turnover subtotals")
        compared[side] = {
            key: (actual.get(key) == _count(verified[key]) if key in actual else False)
            for key in ("fga", "fta", *(k for k in TURNOVERS.values() if k in verified))
        }
    return {"reference": REFERENCE, "wnba_game_id": wnba_id, "espn_event_id": espn_id,
            "game_date": game_day, "compared": compared,
            "all_matched": all(all(flags.values()) for flags in compared.values())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("boxscore", type=argparse.FileType("r"))
    parser.add_argument("expected", type=argparse.FileType("r"))
    args = parser.parse_args()
    try:
        report = compare_boxscore(json.load(args.boxscore), json.load(args.expected))
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        parser.exit(1, f"WNBA QA comparison rejected: {exc}\n")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["all_matched"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
