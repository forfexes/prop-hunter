"""Offline NBA points matchup context, not a probability or an odds model."""
from collections import defaultdict
from datetime import datetime
from math import isfinite
import re
from statistics import mean


def stamp(value):
    try:
        value = datetime.fromisoformat(value)
        return value if value.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def number(value, low, high):
    return (type(value) in (int, float) and low <= value <= high
            and isfinite(value))


def game_id(value):
    return isinstance(value, str) and re.fullmatch(r"002\d{7}", value)


def preview(*, player_id, fixture_id, opponent, as_of, offer_line, direction,
            games, defenses, category, provider, expected_minutes=None):
    """Use a complete appearance spine and point-in-time defensive snapshots.

    Inputs must be normalized from approved, identity-verified sources upstream.
    Only regular-season games are supported. A missing recent boxscore field
    blocks this preview rather than substituting the 16th appearance.
    """
    cutoff = stamp(as_of)
    if (not cutoff or type(player_id) is not int or player_id <= 0
            or not game_id(fixture_id) or not isinstance(opponent, str)
            or not re.fullmatch(r"[A-Z]{3}", opponent)
            or not category or not provider or not number(offer_line, 0, 150)
            or direction not in ("over", "under")):
        return None

    ranks = defaultdict(set)
    for row in defenses:
        if row.get("provider") != provider or row.get("category") != category:
            continue
        observed = stamp(row.get("observed_at"))
        rank = row.get("rank")
        team = row.get("team")
        if (isinstance(team, str) and re.fullmatch(r"[A-Z]{3}", team)
                and observed and observed <= cutoff and type(rank) is int and 1 <= rank <= 30):
            ranks[team, observed].add(rank)

    def lookup(team, when):
        hits = [(observed, values) for (code, observed), values in ranks.items()
                if code == team and 0 <= (when - observed).total_seconds() < 8 * 86400]
        if not hits:
            return None
        values = max(hits, key=lambda item: item[0])[1]
        return next(iter(values)) if len(values) == 1 else None

    target_rank = lookup(opponent, cutoff)
    if target_rank is None:
        return None
    by_game = defaultdict(set)
    for row in games:
        if type(row.get("player_id")) is not int or row["player_id"] != player_id or row.get("final") is not True:
            continue
        event = row.get("game_id")
        tipoff, available = stamp(row.get("tipoff")), stamp(row.get("available_at"))
        if (not game_id(event) or event == fixture_id or not tipoff or not available
                or not tipoff < available <= cutoff or event[:5] != fixture_id[:5]):
            continue
        played = row.get("played")
        if played is False:
            minutes = points = fga = None
        else:
            minutes, points, fga = (row.get(k) for k in ("minutes", "points", "fga"))
        if not all(isinstance(x, (str, int, float, bool, type(None))) for x in
                   (played, minutes, points, fga, row.get("opponent"))):
            return None
        by_game[event].add((tipoff, row.get("opponent"), played, minutes, points, fga))

    # Reject conflicting duplicates rather than choosing a convenient version.
    if any(len(rows) != 1 for rows in by_game.values()):
        return None
    spine = sorted((next(iter(rows)) for rows in by_game.values()), key=lambda row: row[0],
                   reverse=True)
    recent = [r for r in spine if r[2] is not False][:15]
    if len(recent) != 15 or any(
        played is not True or not number(minutes, 0.001, 90)
        or type(points) is not int or not number(points, 0, 150)
        or type(fga) is not int or not number(fga, 0, 100)
        for _, _, played, minutes, points, fga in recent
    ):
        return None

    low = ((target_rank - 1) // 10) * 10 + 1
    bucket = (low, low + 9)
    comparable = []
    known = 0
    for row in recent:
        rank = lookup(row[1], row[0])
        if rank is not None:
            known += 1
            if bucket[0] <= rank <= bucket[1]:
                comparable.append(row)

    def describe(rows):
        values = [row[4] for row in rows]
        return {"n": len(rows),
                "hits": sum(v > offer_line if direction == "over" else v < offer_line
                            for v in values),
                "pushes": sum(v == offer_line for v in values),
                "avg_points": round(mean(values), 1) if values else None,
                "avg_minutes": round(mean(row[3] for row in rows), 1) if rows else None,
                "avg_fga": round(mean(row[5] for row in rows), 1) if rows else None}

    expected = None
    if isinstance(expected_minutes, dict) and expected_minutes.get("game_id") == fixture_id:
        observed = stamp(expected_minutes.get("observed_at"))
        value = expected_minutes.get("minutes")
        if (expected_minutes.get("source") and observed
                and 0 <= (cutoff - observed).total_seconds() <= 86400 and number(value, 0.001, 90)):
            expected = value
    return dict(evidence_only=True, model_ready=False, line=offer_line, direction=direction,
                category=category, provider=provider, opponent=opponent,
                opponent_rank=target_rank, rank_bucket=list(bucket), known_ranks=known,
                l15=describe(recent), filtered=describe(comparable),
                expected_minutes=expected)


def sandbox_enrich(props, packets, *, now=None, cache_path="/dev/null"):
    """Run existing NBA context enrichment followed by a sandbox-only preview."""
    from prop_hunter_matchup import team_abbr
    from prop_hunter_nba_live_context import attach_verified_nba_context

    props = attach_verified_nba_context(props, now=now, cache_path=cache_path)
    for prop in props:
        if getattr(prop, "sport", None) != "NBA" or getattr(prop, "market", None) not in (
            "points", "player_points"
        ):
            continue
        f = dict(prop.features)
        f.pop("nba_points_matchup_preview", None)
        prop.features = f
        fixture = f.get("official_nba_game_id")
        player = f.get("official_nba_player_id")
        item = packets.get(fixture)
        if not item:
            continue
        as_of = stamp(item.get("as_of"))
        start = getattr(prop, "commence_time", None)
        if not as_of or not isinstance(start, datetime) or start.utcoffset() is None or as_of >= start:
            continue
        own, home, away = (team_abbr(v) for v in
                           (f.get("player_team"), getattr(prop, "home", ""), getattr(prop, "away", "")))
        opponent = (away if own == home else home if own == away else None) if home != away else None
        if not opponent:
            continue
        result = preview(player_id=player, fixture_id=fixture, opponent=opponent,
                         offer_line=getattr(prop, "point", None),
                         direction=getattr(prop, "direction", None), **item)
        if result:
            f["nba_points_matchup_preview"] = result
    return props
