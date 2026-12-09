"""Validated runtime context for MLB and NFL; never modifies pricing/scoring."""
import json
import re
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from prop_hunter_outdoor_context import _NFL_WIND_MARKETS, _timestamp, shadow_context

_MAX_FILE_SIZE = 1024 * 1024
_MAX_FRESHNESS = timedelta(hours=6)
_MARKETS = {
    "home run": "home_runs", "home runs": "home_runs", "batter home runs": "home_runs",
    "batter home runs alternate": "home_runs", "hr": "home_runs",
    "passing yards": "passing_yards", "pass yards": "passing_yards",
    "player pass yds": "passing_yards", "player passing yards": "passing_yards",
    "passing yards alternate": "passing_yards", "passing touchdowns": "passing_touchdowns",
    "pass touchdowns": "passing_touchdowns", "pass tds": "passing_touchdowns",
    "pass attempts": "pass_attempts", "pass completions": "pass_completions",
    "field goals": "field_goals_made", "fg made": "field_goals_made",
    "field goals made": "field_goals_made", "field goals attempted": "field_goals_attempted",
    "longest field goal": "longest_field_goal", "extra points made": "extra_points_made",
    "kicker points": "kicker_points",
}


def _ident(value):
    if type(value) is int and value > 0:
        return str(value)
    if isinstance(value, str) and re.fullmatch(r"[1-9][0-9]*", value):
        return value
    return None


def _name(value):
    if not isinstance(value, str):
        return ""
    return " ".join(value.casefold().split())


def _market(raw):
    raw = _name(raw).replace("_", " ")
    raw = re.sub(r"\s+(?:over|under)\s+\d+(?:\.\d+)?$", "", raw)
    return _MARKETS.get(raw, raw.replace(" ", "_"))


def mlb_target_keys(props, now):
    """Lead bounded context-only reads by real HR candidates, not the full slate."""
    keys = set()
    for p in props:
        if (str(getattr(p, "sport", "")).upper() != "MLB"
                or _market(getattr(p, "market", "")) != "home_runs"):
            continue
        t = _timestamp(getattr(p, "commence_time", None))
        home, away = _name(getattr(p, "home", "")), _name(getattr(p, "away", ""))
        if t is not None and now < t <= now + timedelta(hours=36) and home and away and home != away:
            keys.add(("MLB", home, away, t))
    return keys


def select_mlb_fixture_rows(rows, targets, now, cap=6):
    """Do not fetch a boxscore until exact pair/time and one official game agree."""
    by_key = defaultdict(dict)
    for row in rows:
        key = _fixture_identity(row, now)
        if key in targets:
            by_key[key][row["game_id"]] = row
    eligible = [next(iter(games.values())) for games in by_key.values() if len(games) == 1]
    return sorted(eligible, key=lambda r: (_timestamp(r["fixture"]["kickoff"]), r["game_id"]))[:cap]


def mlb_schedule_rows(payload, observed_at):
    """Flatten a single Stats API schedule response used by existing lineup collection."""
    if _timestamp(observed_at) is None or not isinstance(payload, dict):
        return []
    out = []
    for day in payload.get("dates") or []:
        for game in day.get("games") or []:
            teams = game.get("teams") or {}
            home_side, away_side = teams.get("home") or {}, teams.get("away") or {}
            home, away = home_side.get("team") or {}, away_side.get("team") or {}
            venue = game.get("venue") or {}
            game_id, venue_id = _ident(game.get("gamePk")), _ident(venue.get("id"))
            hid, aid = _ident(home.get("id")), _ident(away.get("id"))
            if not all((game_id, venue_id, hid, aid, _name(home.get("name")), _name(away.get("name")))):
                continue
            kickoff = _timestamp(game.get("gameDate"))
            if kickoff is None or kickoff <= _timestamp(observed_at):
                continue
            if (game.get("status") or {}).get("abstractGameState") != "Preview":
                continue
            fixture = dict(sport="MLB", fixture_key=f"mlb:{game_id}", venue_key=f"mlb:{venue_id}",
                           home_id=hid, away_id=aid, kickoff=game["gameDate"],
                           home_name=home["name"], away_name=away["name"], venue_name=venue.get("name"),
                           observed_at=observed_at, source="mlb_statsapi_schedule")
            pitchers = []
            for team, side in ((hid, home_side), (aid, away_side)):
                p = side.get("probablePitcher") or {}
                if (pid := _ident(p.get("id"))):
                    pitchers.append({**fixture, "team_id": team, "player_id": pid, "status": "probable"})
            out.append({
                "fixture": fixture, "starters": pitchers, "game_id": int(game_id),
                "home_name": home["name"], "away_name": away["name"],
                "home_probable_pitcher": (home_side.get("probablePitcher") or {}).get("fullName", ""),
                "away_probable_pitcher": (away_side.get("probablePitcher") or {}).get("fullName", ""),
            })
    return out


def load_verified_context(path):
    """Optional owner-provisioned file from a rights-cleared observation collector.

    Deliberately not read from bookmaker snapshots: data identity and rights
    must be established where the collector obtains the observations.
    """
    if not path:
        return []
    try:
        with Path(path).open("rb") as f:
            data = f.read(_MAX_FILE_SIZE + 1)
        if len(data) > _MAX_FILE_SIZE:
            return []
        payload = json.loads(data)
    except (OSError, ValueError, UnicodeError):
        return []
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        return []
    records = payload.get("records")
    return records if isinstance(records, list) else []


def _items(value):
    return value if isinstance(value, list) else []


def _fixture_identity(row, now):
    f = row.get("fixture") if isinstance(row, dict) else None
    if not isinstance(f, dict) or f.get("sport") not in ("MLB", "NFL"):
        return None
    sport = f["sport"]
    prefix = "mlb" if sport == "MLB" else "espn"
    if any(not re.fullmatch(prefix + r":[1-9][0-9]*", str(f.get(k, "")))
           for k in ("fixture_key", "venue_key")):
        return None
    if (not all(isinstance(f.get(k), str) and _ident(f.get(k)) for k in ("home_id", "away_id"))
            or f["home_id"] == f["away_id"]):
        return None
    if f.get("source") != ("mlb_statsapi_schedule" if sport == "MLB" else "espn_nfl_scoreboard"):
        return None
    t, observed = _timestamp(f.get("kickoff")), _timestamp(f.get("observed_at"))
    home, away = _name(f.get("home_name")), _name(f.get("away_name"))
    if not home or not away or home == away or t is None or observed is None:
        return None
    if not now - _MAX_FRESHNESS <= observed <= now < t:
        return None
    return (sport, home, away, t)


def _observation(rows, now, fingerprint):
    """Pick the latest verified pregame evidence; conflicting simultaneous rows fail closed."""
    candidates = []
    for obs in rows:
        if not isinstance(obs, dict):
            continue
        t = _timestamp(obs.get("observed_at"))
        if t is not None and now - _MAX_FRESHNESS <= t <= now:
            candidates.append((t, obs))
    if not candidates:
        return None
    latest = max(x[0] for x in candidates)
    same = [obs for t, obs in candidates if t == latest]
    return same[0] if all(fingerprint(obs) == fingerprint(same[0]) for obs in same) else None


def attach_context(props, records, now=None):
    """Attach evidence fields only after matching both oriented names and kickoff.

    Evidence-only: leave odds, probability, tags/prompts, and selection gates
    unchanged. Recognize MLB HRs and NFL passing/kicking; no DNP inference.
    """
    now = _timestamp(now) if now is not None else datetime.now(timezone.utc)
    if now is None:
        return 0
    lookup = defaultdict(list)
    for row in records:
        key = _fixture_identity(row, now)
        if key is not None:
            lookup[key].append(row)
    count = 0
    for p in props:
        sport = str(getattr(p, "sport", "")).upper()
        market = _market(getattr(p, "market", ""))
        if not ((sport == "MLB" and market == "home_runs") or
                (sport == "NFL" and market in _NFL_WIND_MARKETS)):
            continue
        key = (sport, _name(getattr(p, "home", "")), _name(getattr(p, "away", "")),
               _timestamp(getattr(p, "commence_time", None)))
        rows = lookup.get(key, [])
        if not rows:
            continue
        fixture = rows[0]["fixture"]
        if not all(all(r["fixture"][k] == fixture[k] for k in ("fixture_key", "venue_key", "home_id", "away_id"))
                   for r in rows):
            continue
        # MLB starter requires exact matchup lineup identity, never a fuzzy
        # roster/team inferred from a player name or a book's prose.
        player = _name(getattr(p, "player", ""))
        identity = {(r["team_id"], r["player_id"]) for rec in rows
                    for r in _items(rec.get("known_lineup"))
                    if isinstance(r, dict) and player and _name(r.get("name")) == player
                    and _ident(r.get("player_id")) and _ident(r.get("team_id"))
                    and r["team_id"] in (fixture["home_id"],fixture["away_id"])}
        hitter_team_id = next(iter(identity))[0] if len(identity) == 1 else None
        opp = (fixture["away_id"] if hitter_team_id == fixture["home_id"] else fixture["home_id"]) if hitter_team_id else None
        def matches(obs):
            return (isinstance(obs, dict) and obs.get("fixture_key") == fixture["fixture_key"] and
                    obs.get("venue_key") == fixture["venue_key"] and
                    _timestamp(obs.get("kickoff")) == key[3] and isinstance(obs.get("source"), str) and
                    bool(obs["source"].strip()))

        roof = _observation((r.get("roof") for r in rows if matches(r.get("roof"))), now,
                            lambda o: o.get("status"))
        weather = _observation((r.get("weather") for r in rows if matches(r.get("weather"))), now,
                               lambda o: tuple(o.get(k) for k in ("valid_at", "wind_mps", "wind_from_deg", "temp_c")))
        starter = _observation((o for r in rows for o in _items(r.get("starters"))
                                if matches(o) and opp and o.get("team_id") == opp and
                                _ident(o.get("player_id"))), now,
                               lambda o: (o.get("player_id"), o.get("status")))
        context = shadow_context(fixture, market=market, as_of=now, hitter_team_id=hitter_team_id,
                                 roof=roof, weather=weather, starter=starter)
        if context["venue_key"] is None:
            continue
        context["fixture_key"] = fixture["fixture_key"]
        context["venue_name"] = fixture.get("venue_name")
        context["fixture_source"] = fixture["source"]
        context["fixture_observed_at"] = fixture["observed_at"]
        p.features = {**(getattr(p, "features", None) or {}), "pregame_outdoor_context": context}
        count += 1
    return count
