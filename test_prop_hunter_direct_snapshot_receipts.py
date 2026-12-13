"""Offline direct-response receipt replay through the actual card snapshot reader."""
import ast
import copy
import datetime as dt
import os
import sys
import types
from pathlib import Path

from prop_hunter_combo_prices import captured_direct_snapshot_quote, current_formula_quote

ROOT = Path(__file__).resolve().parent


def run(source_dir=ROOT):
    """No provider, Supabase, or Telegram I/O."""
    import prop_hunter_keyless_books as books
    from prop_hunter_quote_guard import sanitize_row
    from unittest.mock import patch

    class FixedNBAClock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            value = cls(2026, 1, 10, 12, tzinfo=dt.timezone.utc)
            return value.astimezone(tz) if tz else value.replace(tzinfo=None)

    now = FixedNBAClock.now(dt.timezone.utc)
    start = (now + dt.timedelta(hours=1)).isoformat()
    listing = {"attachments":{"events":{"fixture":{"name":"Away Wolves @ Home Hawks","openDate":start}}}}
    page = {"attachments":{"markets":{"1":{"eventId":"fixture","marketName":"Player Points",
        "runners":[{"runnerName":f"{name} Over 12.5","isPlayerSelection":True,"handicap":12.5,
                    "winRunnerOdds":{"americanDisplayOdds":{"americanOdds":-110}}}
                   for name in ("Player One", "Player Two")]}}}}

    def get(url, params=None, **kwargs):
        return types.SimpleNamespace(status_code=200, json=lambda: listing if url == books.FD_BASE else page)

    with patch.dict(books.CACHE, {}, clear=True), patch.object(books.requests, "get", side_effect=get) as mocked, \
         patch.object(books.time, "time", return_value=now.timestamp()), \
         patch.object(books, "ENABLED", True), patch.object(books, "BOOKS", {"fanduel"}):
        rows = books.fetch_fanduel_props("NBA")
        assert len(rows) == 2
        original = [captured_direct_snapshot_quote(x) for x in rows]
        assert all(original)
        repeat = books.fetch_fanduel_props("NBA")
        assert [captured_direct_snapshot_quote(x) for x in repeat] == original
        assert mocked.call_count == 2, "cache hit must reuse the response timestamp"

    # Reproduce persistence types/canonicalization without any database writes.
    rows = [sanitize_row(dict(row, created_at=now.isoformat())) for row in rows]
    for field, altered in (("odds_decimal", 2.15), ("source_event_id", "another"),
                           ("player_name", "Other"), ("line", 14.5),
                           ("direction", "under"), ("cache_fallback", True),
                           ("snapshot_ts", (now + dt.timedelta(minutes=5)).isoformat())):
        assert captured_direct_snapshot_quote(dict(rows[0], **{field: altered})) is None, field
    old = dict(rows[0], raw={}, snapshot_ts=None)
    assert captured_direct_snapshot_quote(old) is None, "ingestion clock cannot be a receipt"

    class Query:
        def __getattr__(self, name):
            return lambda *a, **k: self
        def execute(self):
            return types.SimpleNamespace(data=copy.deepcopy(rows))

    runtime = types.ModuleType("prop_hunter_shared_utils")
    runtime.snapshot_supabase_client = Query
    ns = dict(datetime=FixedNBAClock, timezone=dt.timezone, timedelta=dt.timedelta,
              os=os, Prop=types.SimpleNamespace, log=types.SimpleNamespace(info=lambda *a: None, warning=lambda *a: None))
    wanted = {"fetch_snapshot_props","_snapshot_market_key","_snapshot_event_key"}
    source = ast.parse((source_dir / "prophunter.py").read_text())
    with patch.dict(sys.modules, {"prop_hunter_shared_utils": runtime}):
        exec(compile(ast.Module([x for x in source.body if isinstance(x, ast.FunctionDef) and x.name in wanted], []),
                     "<production snapshot reader>", "exec"), ns)
        props = ns["fetch_snapshot_props"]("NBA")
    assert len(props) == 2 and all(p.features.get("quote_observed_at") for p in props), props
    legs = [dict(player=p.player,sport=p.sport,market=p.market,direction=p.direction,point=p.point,
                 odds=p.odds,game=p.game,bookmaker=p.features["bookmaker"],features=p.features,
                 commence_time=p.commence_time,event_id=p.features["source_event_id"]) for p in props]
    candidate = dict(type="betbuilder", leg_details=legs)
    assert current_formula_quote(candidate, now) is not None
    assert current_formula_quote(candidate, now + dt.timedelta(hours=3)) is None


def test_fresh_direct_receipt_end_to_end():
    run()


if __name__ == "__main__":
    run()
    print("PASS: real FanDuel parser → response cache → snapshot reader → Builder; tamper and staleness checks")
