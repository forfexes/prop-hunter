"""Offline NBA points replay against separately supplied fixture evidence.

The adapter deliberately accepts only nba_api rows as produced by
prop_hunter_results_nba.nba_api_player_logs. The fixture slice is a caller-
provided, independently obtained complete NBA official schedule/boxscore
slice of this athlete's games, including DNPs. It must not be reconstructed
from the archive. No provider calls, writes, production integration or
previous-season padding.
"""
import re
from datetime import date, datetime
from math import isfinite

from prop_hunter_history_sqlite import StatEvidence, player_stat_l15


def _digits(value):
    if type(value) not in (int, str):
        return None
    s = str(value)
    return s if re.fullmatch(r"[1-9][0-9]*", s) else None


def _official_game(value):
    # The observed producer uses NBA regular-season game IDs.
    return type(value) is str and re.fullmatch(r"002[0-9]{7}", value) is not None


def _day(value):
    try:
        return type(value) is str and date.fromisoformat(value).isoformat() == value
    except (TypeError, ValueError):
        return False


def _raw_day(value):
    if type(value) is not str:
        return None
    for fmt in ("%b %d, %Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def _points(value):
    # Raw pandas/NBA producer can serialize exact integer values as floats.
    return ((type(value) is int and value >= 0) or
            (type(value) is float and isfinite(value) and value >= 0 and value.is_integer()))


def _alias(raw, keys, normalize):
    values = [normalize(raw[k]) for k in keys if k in raw]
    return values[0] if values and values[0] is not None and all(
        v == values[0] for v in values) else None


def nba_points_l15_replay(db, source, season, normalized_name, *, before,
                          athlete_id, complete_from, schedule, fixtures, scan_limit=1000):
    """Return exact ordered 15 (game ID, points) only on independent parity.

    schedule: independently obtained list of the athlete's applicable official
    game IDs, dates, season, and final status, including DNPs, not derived from
    fixture boxscores or the archive. Each schedule row has provider
    'nba_official_schedule', athlete_id, season, game_id, game_date and status.
    fixtures: normalized evidence for the specified athlete, supplied from a
    verified complete official fixture/boxscore slice [complete_from, before).
    Fields: provider='nba_official_boxscore', season, athlete_id, game_id,
    game_date, status='final', seconds (actual integer court seconds),
    participation='played'/'dnp', points (measured int or None for DNP).
    Completeness/licensing and actual source retrieval are external obligations;
    this offline adapter cannot establish them. A short/ambiguous/inconsistent
    slice or archive mismatch returns []. The current NBA producer omits DNPs;
    an archival DNP row is therefore not accepted as positive evidence.
    """
    if not isinstance(schedule, (list, tuple)) or not isinstance(fixtures, (list, tuple)):
        return []
    athlete_id = _digits(athlete_id)
    if not athlete_id or not _day(before) or not _day(complete_from) or complete_from >= before:
        return []
    seen_days = set()
    by_game = {}
    for f in fixtures:
        if not isinstance(f, dict):
            return []
        gid, day = f.get("game_id"), f.get("game_date")
        sec, pts = f.get("seconds"), f.get("points")
        if (f.get("provider") != "nba_official_boxscore" or f.get("season") != season
                or _digits(f.get("athlete_id")) != athlete_id or not _official_game(gid)
                or not _day(day) or not complete_from <= day < before
                or day in seen_days or gid in by_game or f.get("status") != "final"
                or type(sec) is not int or not 0 <= sec < 86400):
            return []
        state = f.get("participation")
        if not ((state == "played" and sec > 0 and type(pts) is int and _points(pts))
                or (state == "dnp" and sec == 0 and "points" in f and pts is None)):
            return []
        seen_days.add(day)
        by_game[gid] = dict(f)

    scheduled = {}
    for g in schedule:
        if not isinstance(g, dict):
            return []
        gid, day = g.get("game_id"), g.get("game_date")
        if (g.get("provider") != "nba_official_schedule" or g.get("season") != season
                or _digits(g.get("athlete_id")) != athlete_id or not _official_game(gid)
                or not _day(day) or not complete_from <= day < before
                or gid in scheduled or g.get("status") != "final"):
            return []
        scheduled[gid] = day
    if scheduled != {gid: f["game_date"] for gid, f in by_game.items()}:
        return []

    expected = [(f["game_id"], f["points"]) for f in
                sorted(by_game.values(), key=lambda f: f["game_date"], reverse=True)
                if f["participation"] == "played"][:15]
    if len(expected) != 15:
        return []

    def measure(row):
        gid = row.get("game_id")
        raw = row.get("raw")
        evidence = by_game.get(gid)
        if (row.get("source") != "nba_api" or row.get("source_game_id") != gid
                or not isinstance(raw, dict) or evidence is None
                or evidence["participation"] != "played"
                or row.get("game_date") != evidence["game_date"]
                or _raw_day(raw.get("GAME_DATE")) != evidence["game_date"]
                or _alias(raw, ("Player_ID", "PLAYER_ID"), _digits) != athlete_id
                or _alias(raw, ("Game_ID", "GAME_ID"), lambda v: v if _official_game(v) else None) != gid
                or not _points(raw.get("PTS")) or not _points(row.get("points"))
                or raw["PTS"] != row["points"] or row["points"] != evidence["points"]):
            return None
        # The producer's MIN is rounded. Do not infer DNP from zero MIN;
        # official actual seconds prove participation, including brief play.
        mins = raw.get("MIN")
        normalized = row.get("minutes")
        if (type(mins) not in (int, float) or type(normalized) not in (int, float)
                or not 0 <= mins < 1440 or normalized != mins
                or abs(mins * 60 - evidence["seconds"]) >= 60):
            return None
        return StatEvidence("nba_api", gid, athlete_id, "played", row["points"])

    actual = player_stat_l15(
        db, source, "BASKETBALL", "NBA", season, normalized_name,
        before=before, provider="nba_api", athlete_id=athlete_id,
        measure=measure, scan_limit=scan_limit,
    )
    return actual if actual == expected else []

