"""Read-only Prop Hunter provider intake proof. No network, credentials or writes.

Usage values are BALLDONTLIE ratios, returned as percent; NHL counts are
SportsDataIO PlayerGame values, never estimated. IDs remain provider-native.
The caller must supply a verified final game and confirmed production (not
trial/scrambled) exports. This is not a live importer.
"""
import argparse
import json
import re
from collections import Counter

NBA = "nba"
WNBA = "wnba"
NHL = "nhl"


def obj(value):
    return value if isinstance(value, dict) else {}


def integer(value, minimum=0):
    return type(value) is int and value >= minimum


def count(value):
    if type(value) in (int, float) and 0 <= value < float('inf') and int(value) == value:
        return int(value)
    return None


def played(clock):
    if not isinstance(clock, str) or not re.fullmatch(r"[0-9]{1,3}(?::[0-5][0-9])?", clock):
        return False
    return any(int(x) for x in clock.split(":"))


def key(row):
    out = tuple(obj(row.get(k)).get("id") for k in ("game", "player", "team"))
    return out if all(integer(x, 1) for x in out) else None


def accepted_rows(rows):
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError("invalid export rows")
    return rows


def preview(league, payload, *, approved=False):
    if approved is not True:
        raise ValueError("approved non-trial provider exports required")
    game = obj(payload.get("game"))
    game_id, team_ids = game.get("id"), game.get("team_ids")
    if (game.get("status_state") != "final" or not integer(game_id, 1)
            or not isinstance(team_ids, list) or len(team_ids) != 2
            or not all(integer(i, 1) for i in team_ids) or team_ids[0] == team_ids[1]):
        raise ValueError("verified final game and two exact team IDs required")
    if league in (NBA, WNBA):
        advanced = accepted_rows(payload.get("advanced"))
        traditional = accepted_rows(payload.get("standard"))
        if league == WNBA:
            advanced = [r for r in advanced if type(r.get("period")) is int and r["period"] == 0]
        base_keys = Counter(k[:2] for r in traditional if (k := key(r)))
        advanced_keys = Counter(k[:2] for r in advanced if (k := key(r)))
        valid_played = {key(r) for r in traditional if played(r.get("min"))
                        and not any(r.get(k) is True for k in ("dnp", "did_not_play", "didNotPlay"))}
        out = []
        for r in advanced:
            k = key(r)
            if (not k or k[0] != game_id or k[2] not in team_ids or k not in valid_played
                    or base_keys[k[:2]] != 1 or advanced_keys[k[:2]] != 1):
                continue
            value = (r.get("usage_percentage") if league == NBA
                     else obj(obj(r.get("stats")).get("advanced")).get("usage_percentage"))
            if type(value) in (int, float) and 0 <= value <= 1:
                out.append({"game_id": k[0], "player_id": k[1], "team_id": k[2],
                            "usage_pct": round(value * 100, 6),
                            "source": f"balldontlie_{league}_game"})
        return out
    if league != NHL:
        raise ValueError("unsupported league")
    rows = accepted_rows(payload.get("standard"))
    keys = Counter((r.get("GameID"), r.get("PlayerID"))
                   for r in rows if all(integer(r.get(k), 1) for k in ("GameID", "PlayerID", "TeamID")))
    out = []
    for r in rows:
        k = tuple(r.get(n) for n in ("GameID", "PlayerID", "TeamID"))
        if (not all(integer(x, 1) for x in k) or k[0] != game_id or k[2] not in team_ids
                or keys[k[:2]] != 1 or type(r.get("Games")) is not int or r["Games"] != 1
                or not any(integer(r.get(n), 1) for n in ("Minutes", "Seconds"))):
            continue
        blocks, goals, assists = (count(r.get(n)) for n in ("Blocks", "PowerPlayGoals", "PowerPlayAssists"))
        ppp = goals + assists if goals is not None and assists is not None else None
        if blocks is not None or ppp is not None:
            out.append({"game_id": k[0], "player_id": k[1], "team_id": k[2],
                        "blocked_shots": blocks, "power_play_points": ppp,
                        "source": "sportsdataio_nhl_player_game"})
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("league", choices=(NBA, WNBA, NHL))
    p.add_argument("input", type=argparse.FileType("r", encoding="utf-8"))
    p.add_argument("--approved-production-export", action="store_true")
    args = p.parse_args()
    rows = preview(args.league, json.load(args.input), approved=args.approved_production_export)
    print(json.dumps({"rows": len(rows),
                      "field_counts": {k: sum(r.get(k) is not None for r in rows)
                                       for k in ("usage_pct", "blocked_shots", "power_play_points")}}))


if __name__ == "__main__":
    main()
