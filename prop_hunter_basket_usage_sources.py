"""Offline-only Prop Hunter basketball Usage source adapters.

Input is an already obtained, permitted payload. No network or persistence.
IDs stay in their source namespace; never join different providers by names.
"""
from datetime import date
import math
import re


def obj(value):
    return value if isinstance(value, dict) else {}


def ids(value):
    if isinstance(value, bool):
        return None
    value = str(value)
    return value if re.fullmatch(r"[0-9]+", value) and int(value) > 0 else None


def number(value):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return n if math.isfinite(n) and n >= 0 else None


def minutes(value):
    m = re.fullmatch(r"(?:PT)?(\d+)[:M](\d{2}(?:\.\d+)?)S?", str(value))
    if m:
        sec = float(m[2])
        return int(m[1]) + sec / 60 if sec < 60 else None
    return number(value)


def count(value):
    n = number(value)
    return n if n is not None and n.is_integer() else None


def attempts(value):
    m = re.fullmatch(r"(\d+)[-/](\d+)", str(value))
    return count(m[2]) if m and int(m[1]) <= int(m[2]) else None


def played(dnp, min_played, duration):
    return (dnp is False and min_played is not None and duration is not None
            and 0 < min_played <= duration)


def duration(league, overtime):
    base = {"NBA": 48, "WNBA": 40}.get(league)
    return base + 5 * overtime if base and type(overtime) is int and overtime >= 0 else None


def emit(league, origin, kind, game, team, player, pct, min_played, game_date):
    try:
        canonical_day = date.fromisoformat(game_date)
    except (ValueError, TypeError):
        return None
    if canonical_day.isoformat() != game_date:
        return None
    identity = tuple(ids(k) for k in (game, team, player))
    if not all(identity) or pct is None or not (0 <= pct <= 100):
        return None
    return dict(league=league, source=origin, method=kind, game_id=identity[0], game_date=game_date,
                team_id=identity[1], player_id=identity[2], usage_pct=pct,
                minutes=min_played)


def box_usage(player, team, *, league, game_id, game_date, overtime, final=False,
              origin="sportsdataverse_espn"):
    """Normalise one paired ESPN/SportsDataverse row using provider-native IDs.

    Caller must supply independently verified final status/overtime, not infer
    from rounded minutes or the date. Team totals must be one full-team row.
    """
    if final is not True or origin not in {"sportsdataverse_espn", "espn"}:
        return None
    g, t = ids(game_id), ids(player.get("team_id"))
    if not g or not t or ids(player.get("game_id")) != g or ids(team.get("game_id")) != g or ids(team.get("team_id")) != t:
        return None
    d, mp = duration(league, overtime), minutes(player.get("minutes"))
    flag = player.get("did_not_play")
    if isinstance(flag, str):
        flag = {"true": True, "false": False}.get(flag.casefold())
    # Positive minutes demonstrate participation for release files lacking a DNP flag.
    if "did_not_play" not in player:
        flag = False
    if not played(flag, mp, d):
        return None
    fga, fta, tov = [count(player.get(k)) for k in
                     ("field_goals_attempted", "free_throws_attempted", "turnovers")]
    tfga, tfta, ttov = [count(team.get(k)) for k in
                        ("field_goals_attempted", "free_throws_attempted", "total_turnovers")]
    if None in (fga, fta, tov, tfga, tfta, ttov):
        return None
    if fga > tfga or fta > tfta or tov > ttov:
        return None
    denom = mp * (tfga + .44 * tfta + ttov)
    if denom <= 0:
        return None
    return emit(league, origin, "calculated", g, t, player.get("athlete_id"),
                100 * d * (fga + .44 * fta + tov) / denom, mp, game_date)


def unique(rows):
    """Keep exact duplicates once; never use either side of a conflicting pair."""
    found, bad = {}, set()
    for row in rows:
        if row is None:
            continue
        k = tuple(row[x] for x in ("league", "source", "game_id", "player_id"))
        if k in found and found[k] != row:
            bad.add(k)
        found[k] = row
    return [row for k, row in found.items() if k not in bad]


def official_v3(payload, *, league, game_id, game_date, overtime, final=False):
    """Native boxScoreUsage V3 JSON (not per-period or nba_api DataFrames)."""
    g, d = ids(game_id), duration(league, overtime)
    if final is not True or not d or not g or not re.fullmatch(r"(?:00|10)\d{8}", g):
        return []
    if (g[:2] == "00") != (league == "NBA"):
        return []
    box = obj(obj(payload).get("boxScoreUsage"))
    if ids(box.get("gameId")) != g:
        return []
    rows = []
    for side in ("homeTeam", "awayTeam"):
        team = obj(box.get(side))
        for p in team.get("players") or ():
            stats = obj(p.get("statistics"))
            mp, frac = minutes(stats.get("minutes")), number(stats.get("usagePercentage"))
            if played(p.get("didNotPlay", False), mp, d) and frac is not None and frac <= 1:
                rows.append(emit(league, "league_boxscore_usage_v3", "official", g,
                                 team.get("teamId"), p.get("personId"), 100 * frac, mp, game_date))
    return unique(rows)


def balldontlie_usage(row, *, league, game_id, team_id, player_id,
                     participant_minutes, game_date, overtime, final=False):
    """Use same-provider confirmed participation joined on game/team/player IDs."""
    g, t, p = (ids(k) for k in (game_id, team_id, player_id))
    if final is not True or not all((g, t, p)):
        return None
    if tuple(ids(obj(row.get(k)).get("id")) for k in ("game", "team", "player")) != (g,t,p):
        return None
    # NBA V1 is full-game and flat. NBA V2 / WNBA use explicit period=0.
    if league == "NBA" and "usage_percentage" in row and "period" not in row:
        frac = number(row.get("usage_percentage"))
    elif league in {"NBA", "WNBA"} and type(row.get("period")) is int and row["period"] == 0:
        advanced = obj(obj(row.get("stats")).get("advanced"))
        frac = number(row.get("usage_percentage") if league == "NBA" else advanced.get("usage_percentage"))
    else:
        return None
    mp = minutes(participant_minutes)
    if not played(False, mp, duration(league, overtime)) or frac is None or frac > 1:
        return None
    return emit(league, "balldontlie_game_advanced", "provider", g,t,p,100*frac,mp,game_date)


def espn_summary_usage(payload, *, league, game_id, game_date):
    """ESPN summary JSON: verify final and regulation+overtime from its header."""
    g = ids(game_id)
    comps = obj(obj(payload).get("header")).get("competitions") or ()
    if not g or len(comps) != 1 or ids(comps[0].get("id")) != g:
        return []
    status = obj(comps[0].get("status"))
    if obj(status.get("type")).get("completed") is not True:
        return []
    period = status.get("period")
    competitors = comps[0].get("competitors")
    # ESPN final summary responses can omit status.period. Both official
    # linescores must agree before falling back to their period count.
    if isinstance(competitors, list) and len(competitors) == 2:
        lines = [c.get("linescores") for c in competitors]
        if all(isinstance(line, list) and line for line in lines):
            ids_in_header = {ids(c.get("id")) for c in competitors}
            if len(ids_in_header) != 2 or None in ids_in_header or len(lines[0]) != len(lines[1]):
                return []
            if period is None:
                period = len(lines[0])
            elif period != len(lines[0]):
                return []
    if type(period) is not int or period < 4:
        return []
    boxscore = obj(payload.get("boxscore"))
    teams = {}
    duplicate_teams = set()
    for team in boxscore.get("teams") or ():
        t = ids(obj(team.get("team")).get("id"))
        if not t:
            continue
        if t in teams:
            duplicate_teams.add(t)
        stats = {s.get("name"): s.get("displayValue") for s in team.get("statistics") or ()}
        teams[t] = dict(game_id=g, team_id=t, field_goals_attempted=attempts(stats.get("fieldGoalsMade-fieldGoalsAttempted")),
                        free_throws_attempted=attempts(stats.get("freeThrowsMade-freeThrowsAttempted")),
                        total_turnovers=stats.get("totalTurnovers"))
    rows = []
    for group in boxscore.get("players") or ():
        t = ids(obj(group.get("team")).get("id"))
        if t not in teams or t in duplicate_teams:
            continue
        for category in group.get("statistics") or ():
            labels = category.get("labels") or ()
            if len(set(labels)) != len(labels) or not {"MIN", "FG", "FT", "TO"}.issubset(labels):
                continue
            for athlete in category.get("athletes") or ():
                entries = athlete.get("stats") or ()
                if len(entries) != len(labels) or athlete.get("didNotPlay") is not False:
                    continue
                st = dict(zip(labels, entries))
                item = dict(game_id=g, team_id=t, athlete_id=obj(athlete.get("athlete")).get("id"),
                            minutes=st["MIN"], did_not_play=False, field_goals_attempted=attempts(st["FG"]),
                            free_throws_attempted=attempts(st["FT"]), turnovers=st["TO"])
                rows.append(box_usage(item, teams[t], league=league, game_id=g, game_date=game_date, overtime=period-4,
                                      final=True, origin="espn"))
    return unique(rows)
