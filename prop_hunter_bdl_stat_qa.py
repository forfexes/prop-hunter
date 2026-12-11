"""Offline BALLDONTLIE data mapping QA; not imported by production.

Sources and eligibility: see prop_hunter_source_reference_review.md.
This module does not retrieve, write, or publish anything.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal


@dataclass(frozen=True)
class VerifiedAppearance:
    """Exact provider/game-side crosswalk to a completed internal game.

    MLB dates must come from a separately matched fixture ID; stats has no date.
    Neither a player's current team nor a date-only match is sufficient.
    """
    league: Literal["NBA", "MLB"]
    provider_game_id: int
    provider_player_id: int
    provider_team_id: int
    game_date: date
    internal_game_id: str
    internal_player_id: str
    completed: bool
    appeared: bool
    played_seconds: int | None = None


def candidate(row, match, *, entitlement_verified=False):
    """Return a dry-run candidate or None. No price, L15, or write is produced."""
    if entitlement_verified is not True or match.completed is not True or match.appeared is not True:
        return None
    if not match.internal_game_id or not match.internal_player_id:
        return None
    try:
        nba = match.league == "NBA"
        if not nba and match.league != "MLB":
            return None
        ids = (row["game"]["id"] if nba else row["game_id"],
               row["player"]["id"], row["team"]["id"])
        if any(type(x) is not int or x < 1 for x in ids):
            return None
        if ids != (match.provider_game_id, match.provider_player_id, match.provider_team_id):
            return None
        if nba:
            if (type(row["period"]) is not int or row["period"] != 0
                    or row["game"]["date"] != match.game_date.isoformat()
                    or row["game"]["status_state"] != "final"
                    or type(match.played_seconds) is not int or match.played_seconds <= 0):
                return None
            raw = row["usage_percentage"]
            if type(raw) not in (int, float, Decimal):
                return None
            fraction = Decimal(str(raw))
            if not fraction.is_finite() or not Decimal(0) <= fraction <= Decimal(1):
                return None
            return ("usage_fraction", fraction)
        pa = row["plate_appearances"]
        ab = row.get("at_bats")
        if type(pa) is not int or pa <= 0:
            return None  # do not count mere fielding, pitching or bench rows
        if ab is not None and (type(ab) is not int or ab < 0 or ab > pa):
            return None
        return ("plate_appearances", pa)
    except (KeyError, TypeError, InvalidOperation):
        return None
