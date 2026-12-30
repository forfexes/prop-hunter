#!/usr/bin/env python3
"""PROP HUNTER — NFL RESULTS

Pending-pick-driven nflverse/nflreadpy weekly stats with schedule mapping so each
player row has the real game_id and game_date required by safe settlement.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date
from datetime import datetime, timezone
from typing import Any, Dict, List

from prop_hunter_td_parse import producer_fields, td_count
from prop_hunter_shared_utils import (
    log, norm_name, safe_json_write, select_settlement_picks as select_pick_rows, to_float, upsert_rows, warn,
    _json_clean
)

OUT = "prop_hunter_results_nfl_raw.json"

def current_nfl_season(now=None):
    now = now or datetime.now(timezone.utc)
    return now.year if now.month >= 8 else now.year - 1

def _pending(row):
    return str(row.get("status") or row.get("result") or "pending").strip().lower() in {
        "", "pending", "open", "none", "null", "unsettled"
    }

def pending_players(limit=5000, picks=None):
    seen = {}
    for r in (select_pick_rows(limit=limit) if picks is None else picks):
        sport = str(r.get("league") or r.get("sport") or "").upper()
        if sport != "NFL" or not _pending(r):
            continue
        n = str(r.get("player_name") or r.get("player") or "").strip()
        if n:
            seen.setdefault(norm_name(n), n)
    cap = max(1, int(os.getenv("NFL_RESULTS_PLAYER_CAP", "120")))
    return list(seen.values())[:cap]

def _to_pandas(obj):
    try:
        return obj.to_pandas()
    except Exception:
        return obj

def _native_text(value):
    """No NaN/None strings become source IDs."""
    return str(value or "").strip()


def _native_game(value):
    value = _native_text(value)
    return re.fullmatch(r"([0-9]{4})_([0-9]{2})_([A-Z]+)_([A-Z]+)", value)


def _native_player(value):
    value = _native_text(value)
    return value if re.fullmatch(r"[0-9]{2}-[0-9]{7}", value) else None


def _game_date(value):
    try:
        return date.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _season_week_matches(row, match):
    return (_native_text(row.get("season")) == match.group(1)
            and td_count(row.get("week")) == int(match.group(2)))


def _kickoff_utc(day, gametime):
    """Observed nflverse schedule kickoff (gameday + ET gametime) as UTC, else None.

    Only a strict HH:MM value is accepted; nothing is inferred or defaulted.
    """
    import re
    from zoneinfo import ZoneInfo
    text = str(gametime).strip() if gametime is not None else ""
    m = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)(?::00)?", text)
    if not m or day is None:
        return None
    local = datetime(day.year, day.month, day.day, int(m.group(1)), int(m.group(2)),
                     tzinfo=ZoneInfo("America/New_York"))
    return local.astimezone(timezone.utc).isoformat()


PROOF_VERSION = "nfl_v1"
PROOF_KEYS = ("start_time_utc", "fixture_final", "fixture_teams", "fixture_home_away",
              "fixture_athlete_name_unique", "fixture_proof_version")
TEAM_LOOKUP_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "prop_hunter_nfl_team_lookup.json")


def reviewed_team_lookup(path=None):
    """Versioned, reviewed (season, abbr -> full name) table, or (None, {}) (proof stays off).

    The file must name its source and reviewer and hold a complete table of
    distinct abbreviations and distinct full names. Nothing is fetched or guessed.
    """
    try:
        with open(path or TEAM_LOOKUP_FILE, encoding="utf-8") as fh:
            doc = json.load(fh)
        teams = doc["teams"]
        if (not isinstance(doc.get("source_url"), str) or not doc["source_url"].startswith("https://")
                or not re.fullmatch(r"[0-9a-f]{40}", str(doc.get("blob_sha") or ""))
                or not isinstance(doc.get("reviewed_by"), str) or not doc["reviewed_by"].strip()
                or not type(doc.get("season")) is int or not isinstance(teams, dict)
                or len(teams) != 32):
            return None, {}
        out = {}
        for abbr, name in teams.items():
            if (not isinstance(abbr, str) or not re.fullmatch(r"[A-Z]{2,3}", abbr)
                    or not isinstance(name, str) or not name.strip() or name != name.strip()):
                return None, {}
            out[abbr] = name
        return (doc["season"], out) if len(set(out.values())) == 32 else (None, {})
    except (OSError, ValueError, KeyError, TypeError):
        return None, {}


def reviewed_team_names(path=None):
    return reviewed_team_lookup(path)[1]


def fixture_proof(meta, team, team_names, season):
    """Native, final, ordered fixture evidence for one row, or {} (never guessed).

    The reviewed lookup is valid for one season only: any other season (historic
    relocations or renamed franchises) gets no proof.
    """
    if not isinstance(meta, dict) or not meta.get("start_time_utc") or not team_names:
        return {}
    if type(season) is not int or str(meta.get("game_id") or "")[:4] != str(season):
        return {}
    away, home = meta.get("away"), meta.get("home")
    if team not in (away, home) or away == home:
        return {}
    away_name, home_name = team_names.get(away), team_names.get(home)
    if not away_name or not home_name or away_name == home_name:
        return {}
    if any(type(meta.get(k)) is not int for k in ("home_score", "away_score")):
        return {}
    away_labels, home_labels = [away_name, away], [home_name, home]
    return {"start_time_utc": meta["start_time_utc"], "fixture_final": True,
            "fixture_teams": [away_labels, home_labels],
            "fixture_home_away": {"away": away_labels, "home": home_labels},
            "fixture_athlete_name_unique": True, "fixture_proof_version": PROOF_VERSION}


def _completed_schedule(g, today):
    """A scored, past native NFL schedule fixture, with no adverse status."""
    m = _native_game(g.get("game_id"))
    day = _game_date(g.get("gameday") or g.get("game_date"))
    away, home = _native_text(g.get("away_team")), _native_text(g.get("home_team"))
    if (not m or not day or day >= today or not _season_week_matches(g, m)
            or (away, home) != m.groups()[2:] or away == home):
        return None
    kind = _native_text(g.get("game_type")).upper()
    if kind not in {"REG", "WC", "DIV", "CON", "SB", "POST"}:
        return None
    if g.get("status") is not None and _native_text(g["status"]).upper() not in {"FINAL", "COMPLETED", "POST"}:
        return None
    if "completed" in g and g["completed"] is not True:
        return None
    if any(td_count(g.get(k)) is None for k in ("home_score", "away_score")):
        return None
    meta = {"game_id": m.group(0), "game_date": day.isoformat(), "away": away,
            "home": home, "game_type": kind,
            "home_score": td_count(g["home_score"]), "away_score": td_count(g["away_score"]),
            "status": g.get("status"), "completed": g.get("completed")}
    kickoff = _kickoff_utc(day, g.get("gametime"))
    if kickoff:
        meta["start_time_utc"] = kickoff
    return meta


def _schedule_map(nfl, seasons):
    out, conflicts, slots = {}, set(), {}
    today = datetime.now(timezone.utc).date()
    try:
        sdf = _to_pandas(nfl.load_schedules(seasons=seasons))
    except Exception as e:
        warn(f"nflreadpy load_schedules failed: {e}")
        return out
    for _, g in sdf.iterrows():
        g = _json_clean(dict(g))
        m = _native_game(g.get("game_id"))
        if not m:
            continue
        gid = m.group(0)
        meta = _completed_schedule(g, today)
        if not meta:
            conflicts.add(gid)
            continue
        if gid in out and out[gid] != meta:
            conflicts.add(gid)
        out.setdefault(gid, meta)
        for team in (meta["away"], meta["home"]):
            slot = (m.group(1), m.group(2), team)
            slots.setdefault(slot, set()).add(gid)
    for games in slots.values():
        if len(games) > 1:
            conflicts.update(games)
    return {gid: meta for gid, meta in out.items() if gid not in conflicts}


def _weekly_identity(r, schedules):
    match = _native_game(r.get("game_id"))
    pid = _native_player(r.get("player_id"))
    if not match or not pid or not _season_week_matches(r, match):
        return None
    gid = match.group(0)
    meta = schedules.get(gid)
    if not meta:
        return None
    teams = {_native_text(r.get(k)) for k in ("team", "recent_team") if r.get(k) is not None}
    opp = _native_text(r.get("opponent_team"))
    if len(teams) != 1:
        return None
    team = next(iter(teams))
    if {team, opp} != {meta["away"], meta["home"]} or team == opp:
        return None
    kind = _native_text(r.get("season_type")).upper()
    if kind != ("REG" if meta["game_type"] == "REG" else "POST"):
        return None
    if any(r.get(k) is not None and _game_date(r[k]) != _game_date(meta["game_date"])
           for k in ("gameday", "game_date")):
        return None
    return pid, gid, meta["game_date"], team, opp


def nflreadpy_weekly(seasons=None, players=None, *, adverse_veto=None) -> List[Dict[str, Any]]:
    try:
        import nflreadpy as nfl
    except Exception as e:
        warn(f"nflreadpy unavailable: {e}")
        return []
    seasons = seasons or [int(os.getenv("NFL_SEASON", str(current_nfl_season())))]
    wanted = {norm_name(x) for x in (players or []) if x}
    if not wanted:
        log("NFL results: no pending players -> skip nflverse download")
        return []
    try:
        df = _to_pandas(nfl.load_player_stats(seasons=seasons))
    except Exception as e:
        warn(f"nflreadpy load_player_stats failed: {e}")
        return []
    schedules = _schedule_map(nfl, seasons)
    lookup_season, team_names = reviewed_team_lookup()
    rows = []
    cap = max(1, int(os.getenv("NFL_RESULT_ROW_CAP", "5000")))
    # Limit matching output, not the league-wide input: late weeks and players
    # near the end of the nflverse frame must remain reachable.
    identities, adverse_participation = {}, set()
    for _, r in df.iterrows():
        r = _json_clean(dict(r))
        name = r.get("player_display_name") or r.get("player_name") or r.get("name")
        if not isinstance(name, str) or norm_name(name) not in wanted:
            continue
        identity = _weekly_identity(r, schedules)
        if not identity:
            continue
        pid, gid, game_date, team, opponent = identity
        season, week = gid[:4], str(int(gid[5:7]))
        key = (gid, norm_name(name))
        identities.setdefault(key, set()).add(pid)
        # An explicit non-participant must still count in the fixture/name
        # identity inventory and must veto conflicting active evidence.
        if r.get("did_not_play") is True or r.get("participated") is False:
            adverse_participation.add(key)
            if adverse_veto is not None:
                # Exact completed-schedule ET date; used only to withhold
                # conflicting fallback observations, never to join providers.
                adverse_veto.add((key[1], game_date))
            continue
        # Missing/NaN/invalid TD cells are unknown, never 0: only two valid parts give
        # an exact aggregate; partial evidence writes only a proven win flag.
        td = producer_fields(r.get("receiving_tds"), r.get("rushing_tds"))
        pass_td = td_count(r.get("passing_tds"))
        rows.append({
            "sport": "AMERICAN_FOOTBALL", "league": "NFL", "season": season, "week": week,
            "source": "nflreadpy", "source_game_id": gid, "game_id": gid, "game_date": game_date,
            "player_name": name, "normalized_name": norm_name(name), "team": team,
            "opponent": opponent,
            "receptions": to_float(r.get("receptions")),
            "receiving_yards": to_float(r.get("receiving_yards")),
            "rushing_yards": to_float(r.get("rushing_yards")),
            "rushing_attempts": to_float(r.get("carries")),
            "passing_yards": to_float(r.get("passing_yards")),
            "passing_touchdowns": pass_td,
            "interceptions": passing_interceptions(r),
            **td,
            "targets": to_float(r.get("targets")),
            **kicking_stats(r),
            # nflverse's documented aggregate only. The modern weekly feed can
            # expose three distinct component counts instead; do not reconstruct.
            "tackles": defensive_tackles(r),
            "raw": {**dict(r), "player_id": pid, "game_id": gid,
                    "game_date": game_date, "normalized_name": norm_name(name),
                    "team": team, "opponent_team": opponent,
                    "fixture_completed_schedule": {**schedules[gid]},
                    **fixture_proof(schedules[gid], team, team_names, lookup_season)},
        })
    # A later conflicting occurrence must not be hidden by the output cap.
    # Exact duplicate payloads can collapse, contradictory duplicate cells cannot.
    unique, conflicts = {}, set(adverse_participation)
    for row in rows:
        key = (row["game_id"], row["normalized_name"])
        clean = _json_clean(row)
        if len(identities[key]) != 1 or (key in unique and unique[key] != clean):
            conflicts.add(key)
        unique.setdefault(key, clean)
    # Prefer the newest actual appearances under the existing fixed row cap.
    eligible = [row for key,row in unique.items() if key not in conflicts]
    return sorted(eligible, key=lambda row: (row["game_date"], row["game_id"], row["normalized_name"]),
                  reverse=True)[:cap]

def passing_interceptions(row):
    """Passing-only observed count; unknown passing opportunity stays unknown."""
    value = td_count(row.get("passing_interceptions"))
    attempts = [td_count(row[k]) for k in ("attempts", "passing_attempts")
                if k in row and row[k] is not None]
    if (value is None or not attempts or None in attempts
            or any(n != attempts[0] for n in attempts)
            or attempts[0] <= 0 or value > attempts[0]):
        return None
    return value


def defensive_tackles(row):
    """Only a documented total; an explicit component cannot exceed that total."""
    total = td_count(row.get("def_tackles"))
    if total is None:
        return None
    components = (td_count(row.get(key)) for key in (
        "def_tackles_solo", "def_tackles_with_assist", "def_tackle_assists"))
    if any(component is not None and component > total for component in components):
        return None
    return total


def kicking_stats(row):
    """Only a verified kicker row can resolve generic NFL player points."""
    if str(row.get('position') or '').upper() != 'K':
        return {}
    def count(key):
        value = to_float(row.get(key))
        return value if value is not None and value >= 0 and value.is_integer() else None
    fg, pat = count('fg_made'), count('pat_made')
    return {'field_goals_made': fg,
            'kicking_points': 3 * fg + pat if fg is not None and pat is not None else None,
            'longest_field_goal': to_float(row.get('fg_long'))}

def main():
    picks = select_pick_rows(limit=int(os.getenv("NFL_PICK_SCAN_LIMIT", "5000")))
    players = pending_players(picks=picks)
    seasons = [
        int(x) for x in os.getenv("NFL_RESULT_SEASONS", os.getenv("NFL_SEASON", str(current_nfl_season()))).split(",")
        if x.strip().isdigit()
    ]
    adverse_veto = set()
    rows = nflreadpy_weekly(seasons, players, adverse_veto=adverse_veto)
    from prop_hunter_nfl_espn import collect
    rows.extend(collect(picks, rows,
        max_dates=max(1,int(os.getenv("NFL_ESPN_MAX_DATES","5"))),
        max_events=max(1,int(os.getenv("NFL_ESPN_MAX_EVENTS","8"))), adverse_veto=adverse_veto))
    dated = sum(1 for r in rows if r.get("game_date"))
    safe_json_write(OUT, rows)
    if rows:
        # New measured fixtures may be inserted; retain old raw evidence and
        # normalized values until a separately proven exact repair is available.
        upsert_rows("prop_hunter_player_gamelogs", rows,
                    "sport,league,season,game_id,normalized_name", insert_only=True)
    log(f"NFL results done: pending_players={len(players)} rows={len(rows)} dated={dated}")

if __name__ == "__main__":
    main()
