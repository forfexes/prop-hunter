"""Consistent one-unit settlement and visible stakes for PROP HUNTER.

A Ladder is one ticket with several individually recorded positions: the
displayed rung stakes MUST sum to its total stake. Never invent betting prices.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP


def apply_flat_ticket_stake(ticket, amount: float, *, lottery_amount: float | None = None):
    """Mutate a validated Pick before image preflight, text and DB persistence.

    Standard tickets retain the configured stake; each Ladder rung uses 1u.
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
        return apply_ladder_stakes(ticket)
    set_(ticket, "stake", total_cents / 100)
    return ticket

def apply_ladder_stakes(ticket, *, require_details=False):
    def get(obj, key, default=None):
        return obj.get(key, default) if isinstance(obj, dict) else getattr(obj, key, default)

    rungs = list(get(ticket, "picks", []) or [])
    details = list(get(ticket, "leg_details", []) or [])
    if not 2 <= len(rungs) <= 6:
        raise ValueError("Ladder requires 2-6 priced rungs")
    if (details or require_details) and (len(details) != len(rungs) or
            not all(isinstance(row, dict) for row in details)):
        raise ValueError("Ladder rung/detail mismatch")
    if details or require_details:
        # Validate *all* pairs before mutating anything. The production builder
        # emits the same label, direction, exact line and observed decimal price.
        def number(row, field):
            try:
                result = Decimal(str(get(row, field)))
            except (InvalidOperation, ValueError, TypeError) as exc:
                raise ValueError("Ladder line or price missing") from exc
            if not result.is_finite():
                raise ValueError("Nonfinite ladder line or price")
            return result

        def text(row, field):
            return " ".join(str(get(row, field) or "").casefold().split())

        seen = set()
        for rung, detail in zip(rungs, details):
            point, odds = number(rung, "point"), number(rung, "odds")
            if odds <= 1 or point != number(detail, "point") or odds != number(detail, "odds"):
                raise ValueError("Ladder line/price disagreement")
            market, direction = text(rung, "market"), text(rung, "direction")
            if (not market or direction not in {"over", "under", "yes", "no"}
                    or market != text(detail, "market") or direction != text(detail, "direction")):
                raise ValueError("Ladder market/direction disagreement")
            if text(rung, "bookmaker") and text(detail, "bookmaker") and text(rung, "bookmaker") != text(detail, "bookmaker"):
                raise ValueError("Ladder bookmaker disagreement")
            # The upstream audit already requires one player, game and market.
            # Distinct objects or differently priced copies of one line are not
            # distinct stages of that market.
            if point in seen:
                raise ValueError("Duplicate ladder line")
            seen.add(point)
    if len({id(row) for row in rungs}) != len(rungs):
        raise ValueError("Duplicate ladder rung")
    for row in rungs + details:
        if isinstance(row, dict):
            row["stake"] = 1.0
        else:
            row.stake = 1.0
    if isinstance(ticket, dict):
        ticket["stake"] = float(len(rungs))
    else:
        ticket.stake = float(len(rungs))
    return ticket
