"""Compare final WNBA team FGA/FTA and optional player-credited TOV with LUMA.

Offline QA only. No turnover total, Usage estimate or import payload.
Input metadata must be independently verified (WNBA game ID/date, regulation
or OT, home/away score, and the source-under-test's team FGA and FTA).
Reference: https://github.com/lumahoops/WNBA/tree/main (CC BY 4.0, A. Awoyemi).
No downloads or database calls are made by this comparator.
"""
import argparse
from datetime import date
import json
import math
import re

ATTRIBUTION = "LUMA WNBA Stint and Lineup Data, A. Awoyemi, CC BY 4.0"
FIELDS = ("fga", "fta")
CREDITED_TOV = "player_credited_tov"
ATT_GLOSSARY = "https://wnba.acrossthetimeline.com/glossary/"


def _integer(value, field):
    if type(value) is not int or value < 0:
        raise ValueError("Invalid " + field)
    return value


def compare_shooting(games, expected):
    """Return field match flags, not the reference data or an import payload."""
    if not isinstance(games, dict):
        raise ValueError("Invalid reference games")
    game_id = expected["wnba_game_id"]
    if not isinstance(game_id, str) or not re.fullmatch(r"[0-9]{10}", game_id):
        raise ValueError("Exact WNBA game ID required")
    day = expected["game_date"]
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("ISO game date required")
    if expected.get("final") is not True:
        raise ValueError("Only final fixtures may be compared")
    expected_seconds = 2400 + 300 * _integer(expected["ots"], "OT count")
    game = games.get(game_id)
    if not isinstance(game, dict) or game.get("date") != day:
        raise ValueError("Reference game/date not matched")
    stints = game.get("stints")
    if not isinstance(stints, list) or not stints:
        raise ValueError("Missing reference stints")
    check_tov = any(CREDITED_TOV in expected[side] for side in ("home", "away"))
    if check_tov and not all(CREDITED_TOV in expected[side] for side in ("home", "away")):
        raise ValueError("Player-credited turnovers required for both teams")
    fields = FIELDS + ((CREDITED_TOV,) if check_tov else ())
    duration = 0.0
    reference_totals = {"home": {}, "away": {}}
    for side in reference_totals:
        reference_totals[side] = {key: 0 for key in ("score", *fields)}
    for stint in stints:
        if not isinstance(stint, list) or len(stint) != 7:
            raise ValueError("Invalid stint size")
        for lineup in stint[:2]:
            if not isinstance(lineup, list) or len(lineup) != 5 or len(set(lineup)) != 5:
                raise ValueError("Incomplete lineup")
        if set(stint[0]) & set(stint[1]):
            raise ValueError("Player attributed to both sides")
        seconds = stint[2]
        if type(seconds) not in (int, float) or not math.isfinite(seconds) or seconds < 0:
            raise ValueError("Reference has an invalid clock adjustment")
        duration += seconds
        for side, score_idx, tally_idx in (("home", 3, 5), ("away", 4, 6)):
            tally = stint[tally_idx]
            if not isinstance(tally, list) or len(tally) != 16:
                raise ValueError("Invalid tally size")
            for index in (0, 1, 2, 3, 4, 5, 6, 7):
                _integer(tally[index], "shooting tally")
            reference_totals[side]["score"] += _integer(stint[score_idx], "stint points")
            reference_totals[side]["fga"] += sum(tally[i] for i in (0, 2, 4))
            reference_totals[side]["fta"] += tally[6]
            if check_tov:
                # LUMA index 8 agrees with WNBA gamebook player sums; the
                # system subtype at index 15 is not an adjustment to add/subtract.
                reference_totals[side][CREDITED_TOV] += _integer(tally[8], CREDITED_TOV)
    if not math.isclose(duration, expected_seconds, abs_tol=0.01, rel_tol=0):
        raise ValueError("Reference elapsed time does not match regulation/overtime metadata")
    compared = {}
    for side, actual in reference_totals.items():
        if actual["score"] != _integer(expected[side]["score"], "final score"):
            raise ValueError("Reference final score does not match fixture metadata")
        compared[side] = {
            key: actual[key] == _integer(expected[side][key], key)
            for key in fields
        }
    report = {
        "wnba_game_id": game_id, "game_date": day,
        "reference": ATTRIBUTION, "compared": compared,
        "all_matched": all(all(flags.values()) for flags in compared.values()),
    }
    if "att_benchmark" in expected:
        if not check_tov:
            raise ValueError("Across the Timeline needs separately credited player turnovers")
        report["att_benchmark"] = {
            "glossary": ATT_GLOSSARY,
            "player_credited_tov_matches": {
                side: reference_totals[side][CREDITED_TOV] == _att_credited(expected["att_benchmark"][side])
                for side in ("home", "away")
            },
        }
    return report


def _att_credited(box):
    """Compare a manually supplied ATT box; its TOV includes team-only TTOV."""
    total = _integer(box["total_tov"], "ATT total turnovers")
    team_only = _integer(box["team_only_tov"], "ATT team-only turnovers")
    if team_only > total:
        raise ValueError("ATT team-only turnovers exceed total")
    return total - team_only


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=argparse.FileType("r"))
    parser.add_argument("expected", type=argparse.FileType("r"))
    args = parser.parse_args()
    try:
        report = compare_shooting(json.load(args.reference), json.load(args.expected))
    except (ValueError, TypeError, KeyError) as exc:
        parser.exit(1, f"WNBA QA comparison rejected: {type(exc).__name__}: {exc}\n")
    print(json.dumps(report, sort_keys=True))
    return 0 if report["all_matched"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
