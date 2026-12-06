"""Explicit MLB PA mapping and shape-safe batched game-log writes."""
from collections import defaultdict


def observed_pa(stat):
    value = stat.get("plateAppearances")
    # Official game totals are integers. Preserve an explicit zero, not a default.
    if type(value) is int and value >= 0:
        return {"pa": value}
    if isinstance(value, str) and value.isascii() and value.isdigit():
        return {"pa": int(value)}
    return {}


def write_mlb_gamelogs(rows, upsert):
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(sorted(row))].append(row)
    for batch in groups.values():
        upsert("prop_hunter_player_gamelogs", batch,
               "sport,league,season,game_id,normalized_name")
