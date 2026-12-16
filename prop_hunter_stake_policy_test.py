"""No network or database: exercise final price and per-rung stake policies."""
from types import SimpleNamespace as P
from prop_hunter_stake_policy import apply_flat_ticket_stake as flat

for n in (2, 3, 4, 5, 6):
    ticket = P(type="ladder",stake=.1,market="points",picks=[
        P(market=f"over {i}",odds=1.8+i*.1,stake=.05) for i in range(n)
    ])
    assert flat(ticket,1.0) is ticket
    assert ticket.stake == n
    assert sum(leg.stake for leg in ticket.picks) == n
    assert all(leg.stake == 1.0 for leg in ticket.picks)
    print("ONE_UNIT_LADDER",n,[leg.stake for leg in ticket.picks])

for kind in ("single","betbuilder","combo","kombi2"):
    p=P(type=kind,stake=.2,market="points",picks=None)
    flat(p,1.0)
    assert p.stake == 1.0,kind
for kind in ("big","lottery"):
    p=P(type=kind,stake=1.0,market="lottery",picks=None)
    flat(p,1.0)
    assert p.stake == 1.0,kind
    # A lower Lottery stake is permitted only by explicit opt-in, never as
    # the production default or an unnoticed ledger/image discrepancy.
    flat(p,1.0,lottery_amount=.1)
    assert p.stake == 0.1,kind
for wrong in (0, -1, float("nan"), "bad", 6):
    try:flat(P(type="single",market="points",stake=.2),wrong)
    except ValueError:pass
    else:raise AssertionError("Invalid stake accepted: "+str(wrong))
try:flat(P(type="ladder",stake=1.0,market="points",picks=[]),1.0)
except ValueError:pass
else:raise AssertionError("Missing ladder legs accepted")
print("PROP_HUNTER_ALL_TICKETS_ONE_UNIT_LEDGER_TEST_PASS")

from prop_hunter_stake_policy import regular_single_quote_allowed
for quote in (1.24, 1.62, 1.699, 3.01, None, float("nan"), float("inf")):
    assert not regular_single_quote_allowed(P(type="single", odds=quote))
for quote in (1.70, 2.3, 3.00):
    assert regular_single_quote_allowed(P(type="single", odds=quote))
for kind in ("ladder", "betbuilder", "lottery"):
    assert regular_single_quote_allowed(P(type=kind, odds=1.24))
details = [{"stake": .5}, {"stake": .5}]
p = P(type="ladder", picks=[P(stake=.5), P(stake=.5)], leg_details=details)
flat(p, .5)
assert p.stake == 2.0 and [d["stake"] for d in details] == [1.0, 1.0]
