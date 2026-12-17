"""Offline-only third-period hockey replay. No network, Telegram, or orders.

Input: JSONL objects {"kind":"history"|"live", "game_id":..., "league":...,
"period":3, "remaining":seconds, "home":goals, "away":goals, "at":ISO-8601}.
History also requires "final_at", "regulation_home", "regulation_away".
Live can carry "quote": {"at":ISO-8601, "decimal":..., "line":...,
"scope":"regulation_total", "home":goals, "away":goals}.
Replay: python prop_hunter_hockey_shadow.py history.jsonl snapshots.jsonl
Use only data authorised for this purpose. Persist outputs, not wagers.
"""
import argparse
import json
import math
from datetime import datetime, timezone

MIN_HISTORY = 30  # provisional, unique past games required in matching buckets
MAX_AGE = 20
MIN_EV = 0.05
MODEL = "poisson_regulation_shadow_v1"


def dt(s):
    value = datetime.fromisoformat(s.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("timestamp needs a timezone")
    return value.astimezone(timezone.utc)


def goals(h, a):
    if type(h) is not int or type(a) is not int or min(h, a) < 0:
        raise ValueError("scores must be nonnegative integers")
    return h + a


def bucket(row):
    t = row["remaining"]
    if type(t) is not int or not 1 <= t <= 1200:
        raise ValueError("invalid third-period clock")
    return (row["league"], (t - 1) // 60, row["home"], row["away"])


def probability(lam):
    # Stable near zero, including when no goals were observed.
    return -math.expm1(-lam) - lam * math.exp(-lam)


def evaluate(live, history, now):
    out = {"game_id":live["game_id"], "at":live["at"], "model":MODEL,
           "mode":"shadow", "signal":False}
    def skip(reason):
        return dict(out, reason=reason)
    if live["period"] != 3:
        return skip("not_third_period")
    score = goals(live["home"], live["away"])
    group = bucket(live)
    at = dt(live["at"])
    out["line"] = score + 1.5
    out["remaining"] = live["remaining"]
    if not 0 <= (now-at).total_seconds() <= MAX_AGE:
        return skip("stale_snapshot")
    selected = {}
    for h in history:
        if h["period"] != 3 or h["game_id"] == live["game_id"] or bucket(h) != group:
            continue
        seen, end = dt(h["at"]), dt(h["final_at"])
        if not seen < end < at:
            continue
        final = goals(h["regulation_home"], h["regulation_away"])
        if h["regulation_home"] < live["home"] or h["regulation_away"] < live["away"]:
            continue
        distance = (abs(h["remaining"]-live["remaining"]), seen)
        old = selected.get(h["game_id"])
        if old is None or distance < old[0]:
            selected[h["game_id"]] = (distance, final-score)
    n = len(selected)
    out["n_history"] = n
    if n < MIN_HISTORY:
        return skip("insufficient_history")
    lam = sum(v[1] for v in selected.values()) / n
    out.update(expected_goals=lam, p_two_plus=probability(lam),
               empirical_two_plus=sum(v[1]>=2 for v in selected.values())/n)
    q = live.get("quote")
    if not isinstance(q, dict):
        return skip("no_quote")
    if (q.get("scope"), q.get("line"), q.get("home"), q.get("away")) != (
        "regulation_total", out["line"], live["home"], live["away"]):
        return skip("wrong_market_or_score")
    quote_at = dt(q["at"])
    if not (0 <= (now-quote_at).total_seconds() <= MAX_AGE
            and abs((at-quote_at).total_seconds()) <= MAX_AGE):
        return skip("stale_quote")
    price = q.get("decimal")
    if type(price) not in (float,int) or not math.isfinite(price) or price <= 1:
        return skip("invalid_quote")
    out.update(decimal=price, expected_value=out["p_two_plus"]*price-1)
    return dict(out, signal=out["expected_value"] >= MIN_EV,
                reason="shadow_signal" if out["expected_value"] >= MIN_EV else "below_threshold")


def load(filename, kind):
    with open(filename, encoding="utf8") as file:
        for line_no, line in enumerate(file, 1):
            if line.strip():
                record = json.loads(line)
                if not isinstance(record, dict) or record.get("kind") != kind:
                    raise ValueError(f"{filename}:{line_no}: expected {kind} object")
                yield record


def replay(live, history):
    seen = set()
    for row in sorted(live, key=lambda r: dt(r["at"])):
        info = evaluate(row, history, dt(row.get("received_at", row["at"])))
        key = row["league"], info["game_id"], info.get("line")
        if info["signal"]:
            if key in seen:
                info.update(signal=False, reason="duplicate")
            else:
                seen.add(key)
        yield info


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("history")
    args.add_argument("snapshots")
    a = args.parse_args()
    for row in replay(load(a.snapshots, "live"), list(load(a.history, "history"))):
        print(json.dumps(row, ensure_ascii=False, allow_nan=False))


if __name__ == "__main__":
    main()
