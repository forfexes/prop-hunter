"""Offline NHL enrichment: authoritative final boxscore and player game log."""
import argparse
from datetime import date
import json
import re
import sys


def native(value, digits):
    if type(value) not in (str, int):
        return None
    value = str(value)
    return value if re.fullmatch(f"[1-9][0-9]{{{digits - 1}}}", value) else None


def player_identity(row):
    """All supplied native aliases must be valid and agree; absent is not an alias."""
    raw = row.get("raw")
    if not isinstance(raw, dict):
        return None
    supplied = [value for obj, keys in ((row, ("player_id",)), (raw, ("source_player_id", "player_id", "playerId")))
                for key in keys if key in obj for value in (native(obj[key], 7),)]
    return supplied[0] if supplied and all(value is not None and value == supplied[0] for value in supplied) else None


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
    match = re.fullmatch(r"([0-9]{1,3}):([0-5][0-9])", value) if isinstance(value, str) else None
    return bool(match and (int(match[1]) * 60 + int(match[2])))


def put(index, key, value):
    index[key] = None if key in index else value


def count(value):
    return value if type(value) is int and value >= 0 else None


def retained_field_agrees(raw, metric, observed, key, final_teams):
    """Absent observations are not conflicts; persisted contradictory proof is."""
    direct, receipt_key = {
        "blocked_shots": (("blockedShots","blocked_shots","blocks"), "nhl_boxscore_blocks"),
        "power_play_points": (("powerPlayPoints","power_play_points","ppp"), "nhl_boxscore_ppp"),
    }[metric]
    for alias in direct:
        value = raw.get(alias)
        if value is not None and count(value) != observed:
            return False
    if receipt_key not in raw:
        return True
    receipt = raw[receipt_key]
    if not isinstance(receipt, dict):
        return False
    gid, day, code, pid = key
    opponent = team(receipt.get("opponent"))
    return (count(receipt.get(metric)) == observed
            and native(receipt.get("game_id"), 10) == gid
            and receipt.get("game_date") == day
            and native(receipt.get("player_id"), 7) == pid
            and team(receipt.get("team")) == code
            and opponent is not None and opponent != code and opponent in final_teams
            and played(receipt.get("toi"))
            and receipt.get("source") == f"https://api-web.nhle.com/v1/gamecenter/{gid}/boxscore")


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
        if "playerId" in log and native(log["playerId"], 7) != player_id:
            continue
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
        raw = row.get("raw")
        player_id = player_identity(row)
        if not fixture or not player_id or not isinstance(raw, dict):
            continue
        # An available second receipt must also identify the same game and team.
        if ("source_game_id" in row and native(row["source_game_id"], 10) != fixture[0]
                or "gameId" in raw and native(raw["gameId"], 10) != fixture[0]
                or "gameDate" in raw and raw["gameDate"] != fixture[1]
                or "teamAbbrev" in raw and team(raw["teamAbbrev"]) != code):
            continue
        # Where stored TOI is supplied it cannot contradict played source evidence.
        if (any(not played(obj["toi"]) for obj in (row, raw)
                if "toi" in obj and obj["toi"] is not None)):
            continue
        if code in (final.get(fixture) or ()) and row.get("id") is not None:
            put(targets, (*fixture, code, player_id), row)
    result = []
    for key, row in sorted(targets.items()):
        if row is None:
            continue
        received = {"blocked_shots": blocks.get(key), "power_play_points": ppp.get(key)}
        patch = {name: value for name, value in received.items()
                 if row.get(name) is None and value is not None
                 and retained_field_agrees(row["raw"], name, value, key, final[key[:2]])}
        if patch:
            result.append({"id": row["id"], **patch})
    return result


def nhl_exact_form_market(market):
    """Exact full-game NHL-specific names; don't infer from generic points/blocks."""
    if not isinstance(market, str):
        return None
    label = " ".join(re.sub(r"[_-]+", " ", market.lower()).split())
    # The production market registry supplies both display names and native
    # player_* keys. Only exact known full-game aliases are admitted.
    aliases = {
        "blocked shots": "blocked_shots", "player blocked shots": "blocked_shots",
        "player blocked shots alternate": "blocked_shots",
        "power play points": "power_play_points", "powerplay points": "power_play_points",
        "player power play points": "power_play_points",
        "player power play points alternate": "power_play_points",
    }
    exact = aliases.get(label)
    if exact is not None:
        return exact
    suffix = re.fullmatch(r"(.+) (?:over|under)(?: [0-9]+(?:[.,][0-9]+)?)?", label)
    return aliases.get(suffix.group(1)) if suffix else None


def _toi_seconds(value):
    if not played(value):
        return None
    mm, ss = map(int, value.split(":"))
    return mm * 60 + ss


def _normalized_count(value):
    if type(value) is int:
        return value if value >= 0 else None
    if type(value) is float and value >= 0 and value.is_integer():
        return int(value)
    return None


def nhl_measured_form_values(rows, stat, reference, expected_id=None):
    """Strict current window only; observed zero counts, missing evidence does not."""
    if stat not in {"blocked_shots","power_play_points"} or not rows:
        return []
    try:
        before = date.fromisoformat(str(reference)[:10])
    except (TypeError, ValueError):
        return []
    if len(rows) > 15:
        return []
    identities = {player_identity(row) for row in rows}
    if (len(identities) != 1 or None in identities
            or (expected_id is not None and native(expected_id, 7) not in identities)):
        return []
    pid = next(iter(identities))
    fixtures = [game(row.get("game_id"), row.get("game_date")) for row in rows]
    if (None in fixtures or len({f[0] for f in fixtures}) != len(rows)
            or len({f[1] for f in fixtures}) != len(rows)
            or any(date.fromisoformat(f[1]) >= before for f in fixtures)):
        return []
    output = []
    raw_key, receipt_key = (
        ("blockedShots", "nhl_boxscore_blocks") if stat == "blocked_shots"
        else ("powerPlayPoints", "nhl_boxscore_ppp")
    )
    for row, (gid, day) in zip(rows, fixtures):
        raw = row.get("raw")
        code, opponent = team(row.get("team")), team(row.get("opponent"))
        if (row.get("league") != "NHL" or row.get("source") != "nhl_official_api"
                or not code or not opponent or code == opponent
                or native(row.get("source_game_id"),10) != gid
                or native(raw.get("source_player_id"),7) != pid
                or native(raw.get("gameId"),10) != gid or raw.get("gameDate") != day
                or raw.get("teamAbbrev") != code or raw.get("opponentAbbrev") != opponent):
            continue
        seconds = _toi_seconds(raw.get("toi"))
        if (seconds is None or _toi_seconds(row.get("toi")) != seconds
                or type(row.get("minutes")) not in (int,float)
                or row["minutes"] != seconds / 60):
            continue
        value = _normalized_count(row.get(stat))
        if value is None:
            continue
        receipt = raw.get(receipt_key)
        if raw.get(raw_key) is None and receipt is None:
            continue
        if not retained_field_agrees(raw, stat, value, (gid,day,code,pid), {code,opponent}):
            continue
        if receipt is not None and (receipt.get("opponent") != opponent
                or _toi_seconds(receipt.get("toi")) != seconds):
            continue
        if stat == "power_play_points" and row.get("hockey_points") is not None:
            total = _normalized_count(row["hockey_points"])
            if total is None or value > total:
                continue
        output.append(value)
    return output


def main():
    cli = argparse.ArgumentParser(description="Preview NHL enrichment from authorised JSON")
    cli.add_argument("--authorised-source", action="store_true")
    if not cli.parse_args().authorised_source:
        cli.error("verified source permission required")
    print(json.dumps(preview(json.load(sys.stdin), authorised=True)))


if __name__ == "__main__":
    main()
