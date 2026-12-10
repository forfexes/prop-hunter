"""The real gather adapter must not strip the exact time of a provider offer."""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from prop_hunter_builder_engine import formula_leg_detail
from prop_hunter_combo_prices import current_formula_quote
from prop_hunter_oddspapi import parse_odds_payload


def gather_oddspapi(rows):
    # Extract the exact nested adapter called by production gather(), avoiding
    # other providers, paid HTTP, Supabase, renderer and Telegram.
    path = Path(__file__).with_name("prophunter_core_1391.py")
    tree = ast.parse(path.read_text())
    gather = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "gather")
    adapter = next(n for n in gather.body if isinstance(n, ast.FunctionDef) and n.name == "_try_oddspapi")
    sports = {k: SimpleNamespace(emoji="x") for k in ("baseball_mlb", "basketball_nba")}
    ns = dict(ODDSPAPI_KEY="offline", SPORTS=sports, log=Mock(), sport_filter=None,
              active=[], all_props=[], fetch_oddspapi_props=lambda k: rows if k == "basketball_nba" else [],
              Prop=SimpleNamespace)
    exec(compile(ast.Module(body=[adapter], type_ignores=[]), str(path), "exec"), ns)
    assert ns["_try_oddspapi"]() is True
    return ns["all_props"]


def rows(now, timestamps, *, payload_fixture="event-q", cache=False):
    starts = (now + timedelta(hours=1)).isoformat()
    f = {"fixtureId":"event-q", "startTime":starts, "participant1Name":"Boston Celtics",
         "participant2Name":"New York Knicks"}
    players = {
        str(i): {"playerName":f"Player {i}", "active":True, "price":1.8,
                 "changedAt": ts.isoformat() if isinstance(ts, datetime) else ts}
        for i,ts in enumerate(timestamps,1)}
    market = {"marketActive":True,"outcomes":{"50":{"outcomeName":"Over","players":players}}}
    data = {"fixtureId":payload_fixture, "startTime":starts, "updatedAt": now.isoformat(), "bookmakerOdds":
            {"pinnacle":{"suspended":False,"markets":{"12":market}}}}
    result = parse_odds_payload("basketball_nba", f, data, {12:{"marketName":"Points","handicap":20.5}})
    if cache:
        result[0]["cache_fallback"] = True
    return result


def formula_from(props):
    return SimpleNamespace(type="betbuilder", features={"combo_scope":"same_game"},
                           leg_details=[formula_leg_detail(p) for p in props])


def test_provider_receipt_survives_real_gather_and_formula_validation():
    now = datetime(2026,12,10,19,0,tzinfo=timezone.utc)
    ts = now-timedelta(minutes=12)
    result = gather_oddspapi(rows(now, [ts, ts]))
    assert len(result)==2
    assert all(p.features.get("quote_observed_at")==ts.isoformat() for p in result)
    assert all(p.features.get("source_event_id")=="event-q" for p in result)
    assert current_formula_quote(formula_from(result), now)==3.24


def test_missing_conflicting_unzoned_post_start_and_stale_receipts_do_not_publish():
    now = datetime(2026,12,10,19,0,tzinfo=timezone.utc)
    ts = now-timedelta(minutes=12)
    for bad in [None, "invalid", "2026-12-10T18:48:00", now+timedelta(hours=1), now-timedelta(hours=3)]:
        props=gather_oddspapi(rows(now, [ts, bad]))
        assert current_formula_quote(formula_from(props), now) is None
    assert current_formula_quote(formula_from(gather_oddspapi(rows(now, [ts,ts],payload_fixture="wrong"))), now) is None
    assert current_formula_quote(formula_from(gather_oddspapi(rows(now, [ts,ts],cache=True))), now) is None


def test_production_gather_routes_provider_receipts_without_external_side_effects(monkeypatch):
    import prophunter as prod
    import requests

    now = datetime(2026,12,10,19,0,tzinfo=timezone.utc)
    seen = now - timedelta(minutes=12)
    result = rows(now, [seen, seen])

    def unexpected_http(*a, **k):
        raise AssertionError("offline test made an HTTP request")

    monkeypatch.setattr(requests.sessions.Session, "request", unexpected_http)
    monkeypatch.setattr(prod, "ODDSPAPI_KEY", "offline")
    monkeypatch.setattr(prod, "SPORTSGAMEODDS_KEY", "")
    monkeypatch.setattr(prod, "BALLDONTLIE_KEY", "")
    monkeypatch.setattr(prod, "load_cache", lambda **_kw: {})
    monkeypatch.setattr(prod, "_all_keys_dead", lambda: False)
    monkeypatch.setattr(prod, "fetch_events", lambda _: [])
    monkeypatch.setattr(prod, "fetch_oddspapi_props", lambda k: result if k == "basketball_nba" else [])
    monkeypatch.setattr(prod, "fetch_snapshot_props", lambda _: [])
    monkeypatch.setattr(prod, "enrich_nba_batch", lambda _: {})
    for name in (
        "apply_data_plus_visible", "enrich_propsmadness", "enrich_statz",
        "enrich_propcruncher", "enrich_injuries", "enrich_matchup",
        "enrich_commence", "enrich_fpp_nhl", "enrich_bdl_props",
        "enrich_datastreak", "enrich_oddspedia", "enrich_gamelogs_fairprob",
    ):
        monkeypatch.setattr(prod, name, lambda x: x)

    gathered = prod.gather("NBA")
    assert len(gathered) == 2
    assert current_formula_quote(formula_from(gathered), now) == 3.24
