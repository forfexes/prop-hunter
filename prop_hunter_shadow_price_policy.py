"""Offline-only candidate rule to evaluate price >2.00 on frozen source records.

No transport, scheduler, database, or production imports. Passing this function
does not authorize posting: a locked, chronological held-out cohort comes first.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from math import isfinite, sqrt


@dataclass(frozen=True)
class Offer:
    fixture: str
    league: str
    subject: str
    market: str
    selection: str
    line: str
    price: float
    observed: bool
    bookmaker: str
    source: str
    quote_id: str
    quoted_at: datetime
    kickoff: datetime
    evaluated_at: datetime
    fixture_verified: bool
    push_possible: bool


@dataclass(frozen=True)
class HistoricalEvent:
    fixture: str
    subject: str
    market: str
    selection: str
    line: str
    finished_at: datetime
    won: bool
    independently_verified: bool


@dataclass(frozen=True)
class Forecast:
    probability: float
    as_of: datetime
    model_version: str
    independent_of_quote: bool
    history_complete: bool
    history: tuple[HistoricalEvent, ...]


def _zoned(t):
    return isinstance(t, datetime) and t.utcoffset() is not None


def _identified(*parts):
    return all(isinstance(s, str) and s.strip() and s.strip().lower() not in
               {"unknown", "none", "null", "unverified"} for s in parts)


def _wilson_lower(hits, n):
    p = hits / n
    z = 1.2815515655446004  # 90% one-sided
    denominator = 1 + z*z/n
    return max(0.0, (p + z*z/(2*n) - z*sqrt(p*(1-p)/n + z*z/(4*n*n))) / denominator)


def qualify_shadow(offer, forecast):
    """Return (decision, details); positive decisions are shadow-only."""
    # Deliberately test a narrow extra bracket, not every longshot. Exactly 2.00
    # is included because the incumbent numeric Over filter rejects it.
    if not isinstance(offer.price, (float, int)) or not isfinite(offer.price) or not 2 <= offer.price < 2.5:
        return "outside_pilot_bracket", None
    if (offer.observed is not True or offer.fixture_verified is not True or
            offer.push_possible is not False or
            not _identified(offer.fixture, offer.league, offer.subject, offer.market,
                            offer.selection, offer.line, offer.bookmaker, offer.source, offer.quote_id)):
        return "unverified_offer", None
    if not all(_zoned(t) for t in (offer.quoted_at, offer.kickoff, offer.evaluated_at, forecast.as_of)):
        return "unverified_time", None
    if (not offer.quoted_at <= offer.evaluated_at < offer.kickoff or
            offer.evaluated_at - offer.quoted_at > timedelta(hours=6) or
            not forecast.as_of <= offer.evaluated_at):
        return "stale_or_future_evidence", None
    if (forecast.independent_of_quote is not True or not _identified(forecast.model_version)
            or not isinstance(forecast.probability, (float, int)) or
            not isfinite(forecast.probability) or not 0 < forecast.probability < 1):
        return "unverified_forecast", None
    hist = forecast.history
    # The candidate consumes the pre-frozen exact last 15 appearances, not the
    # last 15 populated wins/losses and not observations chosen after kickoff.
    if forecast.history_complete is not True or not 10 <= len(hist) <= 15:
        return "insufficient_form", None
    if any(not _zoned(x.finished_at) or x.finished_at > forecast.as_of or
           x.independently_verified is not True or type(x.won) is not bool or
           not _identified(x.fixture) or x.fixture == offer.fixture or
           (x.subject, x.market, x.selection, x.line) !=
           (offer.subject, offer.market, offer.selection, offer.line) for x in hist):
        return "unverified_form", None
    if len({x.fixture for x in hist}) != len(hist):
        return "duplicate_form_fixture", None
    hits = sum(x.won for x in hist)
    p = min(forecast.probability, _wilson_lower(hits, len(hist)))
    conservative_roi = p * offer.price - 1
    # Common minimum expected net return of 3% at an observed price, not a
    # probability-percentage-point threshold. Equality passes.
    metrics = {"probability_lower": p, "expected_roi_lower": conservative_roi,
               "form_games": len(hist), "form_hits": hits}
    return ("shadow_candidate" if conservative_roi >= .03 else "insufficient_edge"), metrics
