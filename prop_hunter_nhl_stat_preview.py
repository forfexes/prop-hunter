"""Offline NHL enrichment: authoritative final boxscore and player game log."""
import argparse
from datetime import date
import json
import re
import sys


def native(value, digits):
    value = str(value)
    return value if re.fullmatch(f"[1-9][0-9]{{{digits - 1}}}", value) else None


def game(game_id, day):
    game_id = native(game_id, 10)
    if not game_id or game_id[4:6] not in ("02", "03"):
        return None
    try:
        value = date.fromisoformat(day)
    except (ValueError, TypeError):
        return None
    if value.isoformat() == day and value.year in (int(game_id[:4]), int(game_id[:4]) + 1):
        return game_id, day
    return None


def team(value):
    return value if isinstance(value, str) and re.fullmatch("[A-Z]{2,3}", value) else None


def played(value):
    match = re.fullmatch(r"([0-9]{1,3}):([0-5][0-9])", str(value))
    return bool(match and (int(match[1]) * 60 + int(match[2])))


def put(index, key, value):
    index[key] = None if key in index else value


def count(value):
    return value if type(value) is int and value >= 0 else None


def preview(payload, *, authorised=False):
    """Return null-only proposed patches. Does not open network or database."""
    if authorised is not True:
        raise PermissionError("Verified source reuse permission required")
    blocks, ppp, targets, final = {}, {}, {}, {}
    for box in payload["boxscores"]:
        fixture = game(box.get("id"), box.get("gameDate"))
        sides = ("homeTeam", "awayTeam")
        teams = [team((box.get(side) or {}).get("abbrev")) for side in sides]
        if not fixture or box.get("gameState") not in ("FINAL", "OFF") or not all(teams) or teams[0] == teams[1]:
            continue
        put(final, fixture, frozenset(teams))
        for side, code in zip(sides, teams):
            roster = (box.get("playerByGameStats") or {}).get(side) or {}
            for role in ("forwards", "defense"):
                for player in roster.get(role) or []:
                    player_id = native(player.get("playerId"), 7)
                    if player_id and played(player.get("toi")):
                        put(blocks, (*fixture, code, player_id), count(player.get("blockedShots")))
    for player_id, log in payload["game_logs"]:
        player_id = native(player_id, 7)
        for row in log.get("gameLog") or []:
            fixture = game(row.get("gameId"), row.get("gameDate"))
            code = team(row.get("teamAbbrev"))
            if fixture and code in (final.get(fixture) or ()) and player_id and played(row.get("toi")):
                put(ppp, (*fixture, code, player_id), count(row.get("powerPlayPoints")))
    for row in payload["rows"]:
        if (row.get("league") or row.get("sport")) != "NHL":
            continue
        fixture = game(row.get("game_id"), row.get("game_date"))
        code = team(row.get("team"))
        raw = row.get("raw") or {}
        ids = {p for p in (native(row.get("player_id"), 7), native(raw.get("player_id"), 7), native(raw.get("playerId"), 7)) if p}
        if fixture and code in (final.get(fixture) or ()) and len(ids) == 1 and row.get("id") is not None:
            put(targets, (*fixture, code, ids.pop()), row)
    result = []
    for key, row in sorted(targets.items()):
        if row is None:
            continue
        received = {"blocked_shots": blocks.get(key), "power_play_points": ppp.get(key)}
        patch = {name: value for name, value in received.items() if row.get(name) is None and value is not None}
        if patch:
            result.append({"id": row["id"], **patch})
    return result


def main():
    cli = argparse.ArgumentParser(description="Preview NHL enrichment from authorised JSON")
    cli.add_argument("--authorised-source", action="store_true")
    if not cli.parse_args().authorised_source:
        cli.error("verified source permission required")
    print(json.dumps(preview(json.load(sys.stdin), authorised=True)))


if __name__ == "__main__":
    main()
