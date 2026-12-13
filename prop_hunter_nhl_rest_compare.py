"""Read-only consistency check: NHL official per-game values vs Stats REST."""
import argparse
import json
import sys

from prop_hunter_nhl_stat_preview import count, game, native, team


def compare(rows, reports):
    """Compare per-game, exact NHL IDs; never turn a missing value into zero.

    rows are canonical observations from a final boxscore or player game log.
    reports contains raw Stats REST realtime and powerplay response objects.
    Returns diagnostic status only, never replacement data.
    """
    fields = {"blocked_shots": ("realtime", "blockedShots"),
              "power_play_points": ("powerplay", "ppPoints")}
    index, duplicates = {}, set()
    for field, (report, col) in fields.items():
        data = reports.get(report, {}).get("data")
        if not isinstance(data, list):
            continue
        for row in data:
            if not isinstance(row, dict) or type(row.get("gamesPlayed")) is not int or row["gamesPlayed"] != 1:
                continue
            g = game(row.get("gameId"), row.get("gameDate"))
            t, p = team(row.get("teamAbbrev")), native(row.get("playerId"), 7)
            if not (g and t and p):
                continue
            key = (*g, t, p, field)
            if key in index:
                duplicates.add(key)
            else:
                index[key] = count(row.get(col))
    output = []
    for row in rows:
        if row.get("league") != "NHL" or row.get("final") is not True:
            continue
        g = game(row.get("game_id"), row.get("game_date"))
        t, p = team(row.get("team")), native(row.get("player_id"), 7)
        if not (g and t and p):
            continue
        status = {}
        for field in fields:
            ref = count(row.get(field))
            key = (*g, t, p, field)
            if ref is None:
                status[field] = "official_missing"
            elif key in duplicates:
                status[field] = "rest_ambiguous"
            elif index.get(key) is None:
                status[field] = "rest_missing"
            else:
                status[field] = "match" if index[key] == ref else "conflict"
        output.append({"game_id":g[0], "game_date":g[1], "team":t, "player_id":p, **status})
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--authorised-source", action="store_true")
    if not parser.parse_args().authorised_source:
        parser.error("verified source permission required")
    payload = json.load(sys.stdin)
    print(json.dumps(compare(payload["observations"], payload["reports"])))


if __name__ == "__main__":
    main()
