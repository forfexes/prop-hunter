"""Consistent one-unit settlement and visible stakes for PROP HUNTER.

A Ladder is one ticket with several individually recorded positions: the
displayed rung stakes MUST sum to its total stake. Never invent betting prices.
"""
import math
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def regular_single_quote_allowed(ticket):
    """Enforce the published Single price range, not a rung or combo leg rule."""
    if getattr(ticket, "type", "") != "single":
        return True
    try:
        quote = float(ticket.odds)
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(quote) and 1.70 <= quote <= 3.00


def apply_flat_ticket_stake(ticket, amount: float, *, lottery_amount: float | None = None):
    """Mutate a validated Pick before image preflight, text and DB persistence.

    Standard tickets use the configured stake. Ladders are separate
    positions: every rung is exactly 1u, and the ticket shows their total.
    """
    def cents(value):
        try:
            v = Decimal(str(value))
            if not v.is_finite() or not Decimal("0") < v <= Decimal("5"):
                raise ValueError("Invalid flat ticket stake")
            return int((v * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        except (InvalidOperation, ValueError, TypeError) as exc:
            raise ValueError("Invalid flat ticket stake") from exc

    get = lambda key, default=None: (
        ticket.get(key, default) if isinstance(ticket, dict)
        else getattr(ticket, key, default)
    )
    set_ = lambda obj, key, value: (
        obj.__setitem__(key, value) if isinstance(obj, dict)
        else setattr(obj, key, value)
    )
    kind = str(get("type", "") or "").lower()
    market = str(get("market", "") or "").lower()
    profile = str(get("profile", "") or "").lower()
    lottery = kind == "big" or any(
        "lottery" in part for part in (kind, market, profile)
    )
    total_cents = cents(lottery_amount if lottery and lottery_amount is not None else amount)
    if kind == "ladder":
        rungs = list(get("picks", []) or [])
        if not 2 <= len(rungs) <= 6:
            raise ValueError("Ladder requires 2-6 independently priced stakes")
        details = get("leg_details", []) or []
        if details and len(details) != len(rungs):
            raise ValueError("Ladder detail/rung count mismatch")
        for rung in rungs:
            set_(rung, "stake", 1.0)
        for detail in details:
            set_(detail, "stake", 1.0)
        total_cents = 100 * len(rungs)
    set_(ticket, "stake", total_cents / 100)
    return ticket
