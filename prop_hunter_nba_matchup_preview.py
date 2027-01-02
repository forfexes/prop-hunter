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


def shadow_matchup(*, player_id, fixture_id, player_team, opponent, as_of, tipoff,
                   role_rows=(), defender_rows=(), opponent_lineups=(), team_proxy=None):
    """Only verified fixture-scoped evidence. Lineups never imply a defender."""
    cutoff, start = stamp(as_of), stamp(tipoff)
    if (not cutoff or not start or cutoff >= start or not game_id(fixture_id)
            or type(player_id) is not int or player_id <= 0
            or not isinstance(player_team, str) or not isinstance(opponent, str)
            or not all(re.fullmatch(r"[A-Z]{3}", x) for x in (player_team, opponent))
            or player_team == opponent):
        return None

    def accepted(row, team):
        if not isinstance(row, dict) or row.get("verified") is not True:
            return False
        ts, source = stamp(row.get("observed_at")), row.get("source")
        return (row.get("game_id") == fixture_id and row.get("team") == team
                and isinstance(source, str) and bool(source.strip())
                and ts is not None and 0 <= (cutoff-ts).total_seconds() <= 86400)

    def single(rows):
        unique = []
        for item in rows:
            if item not in unique:
                unique.append(item)
        return unique[0] if len(unique) == 1 else None

    def provenance(row):
        return dict(source=row["source"], observed_at=row["observed_at"])

    roles, defenders, lineups = [], [], []
    for row in role_rows or ():
        if accepted(row, player_team) and type(row.get("player_id")) is int and row["player_id"] == player_id:
            info = provenance(row)
            if row.get("role") in ("starter", "bench"):
                info["role"] = row["role"]
            if row.get("position") in ("PG", "SG", "SF", "PF", "C", "G", "F"):
                info["position"] = row["position"]
            if row.get("minutes_kind") == "provider_projection" and number(row.get("minutes"), 0.001, 90):
                info["expected_minutes"] = row["minutes"]
                info["minutes_kind"] = "provider_projection"
            if len(info) > 2:
                roles.append(info)
    for row in opponent_lineups or ():
        if not accepted(row, opponent) or row.get("status") != "confirmed":
            continue
        ids = row.get("starter_ids")
        if (isinstance(ids, list) and len(ids) == 5
                and all(type(x) is int and x > 0 and x != player_id for x in ids)
                and len(set(ids)) == 5):
            lineups.append(dict(provenance(row), starter_ids=sorted(ids)))
    lineup = single(lineups)
    for row in defender_rows or ():
        if (accepted(row, opponent) and row.get("evidence_kind") == "documented_direct_assignment"
                and type(row.get("player_id")) is int and row["player_id"] == player_id
                and type(row.get("defender_id")) is int and row["defender_id"] > 0
                and row["defender_id"] != player_id):
            defenders.append(dict(provenance(row), defender_id=row["defender_id"]))
    direct = single(defenders)
    proxy = None
    if (isinstance(team_proxy, dict) and team_proxy.get("opponent") == opponent
            and team_proxy.get("evidence_only") is True and team_proxy.get("model_ready") is False
            and type(team_proxy.get("opponent_rank")) is int
            and 1 <= team_proxy["opponent_rank"] <= 30):
        proxy = dict(kind="team_level_proxy", opponent_rank=team_proxy["opponent_rank"],
                     category=team_proxy.get("category"), provider=team_proxy.get("provider"))
    role = single(roles)
    if not any((direct, proxy, role, lineup)):
        return None
    return dict(evidence_only=True, model_ready=False, opponent=opponent,
                matchup_kind="direct_documented" if direct else "team_level_proxy" if proxy else None,
                direct_defender=direct, team_proxy=proxy, role=role, opposing_lineup=lineup)


def shadow_card_line(evidence):
    """Short optional line for a private card preview, never a live renderer hook."""
    if not isinstance(evidence, dict) or evidence.get("evidence_only") is not True:
        return None
    opponent = evidence.get("opponent")
    if not isinstance(opponent, str) or not re.fullmatch(r"[A-Z]{3}", opponent):
        return None
    if evidence.get("matchup_kind") == "direct_documented" and evidence.get("direct_defender"):
        return f"Matchup: direkter Gegenspieler für {opponent} belegt"
    proxy = evidence.get("team_proxy") or {}
    rank = proxy.get("opponent_rank")
    if evidence.get("matchup_kind") == "team_level_proxy" and type(rank) is int and 1 <= rank <= 30:
        return f"Matchup: {opponent} Rang {rank}/30 (Team-Proxy)"
    return None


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
        f.pop("nba_opponent_matchup_shadow", None)
        f.pop("nba_opponent_card_preview_line", None)
        prop.features = f
        fixture = f.get("official_nba_game_id")
        player = f.get("official_nba_player_id")
        item = packets.get(fixture)
        if not isinstance(item, dict):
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
        shadow_packet = item.get("opponent_matchup_shadow") or {}
        if not isinstance(shadow_packet, dict):
            shadow_packet = {}
        context_packet = {k: item.get(k) for k in ("as_of", "category", "provider", "expected_minutes")}
        context_packet.update(games=item.get("games") or (), defenses=item.get("defenses") or ())
        result = preview(player_id=player, fixture_id=fixture, opponent=opponent,
                         offer_line=getattr(prop, "point", None),
                         direction=getattr(prop, "direction", None), **context_packet)
        if result:
            f["nba_points_matchup_preview"] = result
        shadow = shadow_matchup(player_id=player, fixture_id=fixture, player_team=own,
                                opponent=opponent, as_of=item.get("as_of"), tipoff=start.isoformat(),
                                role_rows=shadow_packet.get("role_rows"),
                                defender_rows=shadow_packet.get("defender_rows"),
                                opponent_lineups=shadow_packet.get("opponent_lineups"),
                                team_proxy=result)
        if shadow:
            f["nba_opponent_matchup_shadow"] = shadow
            line = shadow_card_line(shadow)
            if line:
                f["nba_opponent_card_preview_line"] = line
    return props
