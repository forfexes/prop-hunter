"""Strict per-game Usage windows on an independently verified appearance list."""
from datetime import date
import math


def usage_windows(appearances, usage_rows, *, league, player_id, as_of, method):
    """Require all latest N real appearances; never fill a hole with an older game.

    Inputs must use one reconciled identity namespace. Each appearance is a
    final, non-exhibition game with verified participation. as_of is exclusive.
    A contradiction in the appearance spine fails closed instead of shrinking it.
    """
    if league not in {"NBA", "WNBA"} or method not in {"official", "provider", "calculated"}:
        raise ValueError("unsupported league or method")
    ref = date.fromisoformat(as_of)
    pid = str(player_id)
    spine = {}
    conflict = False
    for row in appearances:
        if row.get("league") != league or str(row.get("player_id")) != pid:
            continue
        if row.get("final") is not True or row.get("game_type") not in {"regular", "playoffs"}:
            continue
        try:
            day = date.fromisoformat(row["game_date"])
            if day >= ref:
                continue
            game = str(row.get("game_id") or "")
            team = str(row.get("team_id") or "")
            minutes = row.get("minutes")
            if not game or not team or isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or not math.isfinite(minutes) or minutes < 0:
                conflict = True
                continue
            state = (day, team, minutes, row.get("did_not_play") is True)
            if game in spine and spine[game] != state:
                conflict = True
            spine[game] = state
        except (KeyError, TypeError, ValueError):
            conflict = True
    evidence = {}
    for row in usage_rows:
        if row.get("league") != league or str(row.get("player_id")) != pid or row.get("method") != method:
            continue
        game = str(row.get("game_id") or "")
        if game not in spine:
            continue
        day, team, _, _ = spine[game]
        value = row.get("usage_pct")
        if str(row.get("team_id") or "") != team or row.get("game_date") != day.isoformat():
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 100:
            continue
        evidence.setdefault(game, set()).add(value)
    played = sorted((state[0], game) for game, state in spine.items() if state[2] > 0 and not state[3])
    out = {"method": method, "appearance_conflict": conflict}
    for size in (5, 10, 15):
        latest = played[-size:]
        valid = [next(iter(evidence[game])) for _, game in latest if len(evidence.get(game, ())) == 1]
        out[f"usage_l{size}"] = round(sum(valid) / size, 4) if len(valid) == size and not conflict else None
        out[f"usage_l{size}_observed"] = len(valid)
    return out
