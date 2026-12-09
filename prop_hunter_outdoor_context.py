"""Offline-only MLB/NFL context contract; no source fetching or model effects.

Inputs are normalized, provider-proven observations from a trusted upstream
collector. Nonempty source labels preserve provenance but do not verify it.
The same namespace-qualified fixture and venue IDs and official kickoff must
appear on each observation; use an explicit event roof state, never a park/team
name or generic stadium guess. Wind direction is the meteorological FROM angle,
not "out to center field"; that needs separate verified stadium geometry.
"""
from datetime import datetime, timedelta
from math import isfinite

_NFL_WIND_MARKETS = frozenset({
    "passing_yards", "passing_touchdowns", "pass_attempts", "pass_completions",
    "field_goals_made", "field_goals_attempted", "longest_field_goal",
    "extra_points_made", "kicker_points",
})
_HALF_HOUR = timedelta(minutes=30)

def _timestamp(value):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value

def _present(value):
    return isinstance(value, str) and bool(value.strip())

def _number(value, low, high):
    return type(value) in (int, float) and low <= value <= high and isfinite(value)

def shadow_context(fixture, *, market, as_of, hitter_team_id=None, roof=None, weather=None, starter=None):
    """Return shadow-only raw context as of the decision; absent/invalid is None."""
    out = dict(venue_key=None, roof=None, wind=None, opposing_starter=None, model_ready=False)
    if not isinstance(fixture, dict):
        return out
    sport = fixture.get("sport")
    if sport not in ("MLB", "NFL") or not all(_present(fixture.get(key))
                                               for key in ("fixture_key", "venue_key", "home_id", "away_id")):
        return out
    home, away = fixture["home_id"], fixture["away_id"]
    kickoff, cutoff = _timestamp(fixture.get("kickoff")), _timestamp(as_of)
    if home == away or kickoff is None or cutoff is None or cutoff >= kickoff:
        return out
    out["venue_key"] = fixture["venue_key"]

    def matched(obs):
        if not isinstance(obs, dict) or not _present(obs.get("source")):
            return False
        observed_at = _timestamp(obs.get("observed_at"))
        return (observed_at is not None and observed_at <= cutoff and
                obs.get("fixture_key") == fixture["fixture_key"] and
                obs.get("venue_key") == fixture["venue_key"] and
                _timestamp(obs.get("kickoff")) == kickoff)

    if matched(roof) and roof.get("status") in ("outdoor", "open", "closed"):
        out["roof"] = {key: roof[key] for key in ("status", "source", "observed_at")}
    if sport == "MLB" and hitter_team_id in (home, away):
        opponent = away if hitter_team_id == home else home
        if (matched(starter) and starter.get("team_id") == opponent and _present(starter.get("player_id"))
                and starter.get("status") in ("probable", "confirmed")):
            out["opposing_starter"] = {key: starter[key] for key in
                                       ("player_id", "team_id", "status", "source", "observed_at")}

    if ((sport == "NFL" and market not in _NFL_WIND_MARKETS) or
            out["roof"] is None or out["roof"]["status"] == "closed" or not matched(weather)):
        return out
    valid_at = _timestamp(weather.get("valid_at"))
    speed, direction = weather.get("wind_mps"), weather.get("wind_from_deg")
    if (valid_at is None or abs(valid_at - kickoff) > _HALF_HOUR or not _number(speed, 0, 100)
            or (speed > 0 and not _number(direction, 0, 359.999999))):
        return out
    temp = weather.get("temp_c")
    out["wind"] = dict(mps=speed, from_deg=direction if speed > 0 else None,
                       temp_c=temp if _number(temp, -70, 65) else None,
                       source=weather["source"], observed_at=weather["observed_at"], valid_at=weather["valid_at"])
    return out
