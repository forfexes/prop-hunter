"""Replay the exact NHL bookmaker labels without hitting a provider or Telegram."""
from types import SimpleNamespace
from unittest.mock import patch
import sys

import prop_hunter_nhl_cards as nhl


TEAMS = {
    "NYR": "New York Rangers", "NYI": "New York Islanders", "DET": "Detroit Red Wings",
    "CAR": "Carolina Hurricanes", "PHI": "Philadelphia Flyers", "CGY": "Calgary Flames",
    "SJS": "San Jose Sharks", "LAK": "Los Angeles Kings",
}
CASES = [
    ("NY Islanders @ CAR Hurricanes", "NYI", "CAR", "2026-12-12T00:00:00Z"),
    ("NY Rangers @ DET Red Wings", "NYR", "DET", "2026-12-12T00:00:00Z"),
    ("CGY Flames @ PHI Flyers", "CGY", "PHI", "2026-12-12T00:00:00Z"),
    ("LA Kings @ SJ Sharks", "LAK", "SJS", "2026-12-12T03:00:00Z"),
]


def test_exact_bookmaker_labels_still_require_exact_nhl_fixture():
    fixtures = [{"awayTeam":{"abbrev":a}, "homeTeam":{"abbrev":h},
                 "startTimeUTC":t, "venue":{"default":"QA Arena"}}
                for _,a,h,t in CASES]
    names = {h: (f"Athlete{h}", "Example") for _,_,h,_ in CASES}

    def get_json(url):
        if url.endswith("/standings/now"):
            return {"standings":[{"teamAbbrev":{"default":code}, "teamName":{"default":name}}
                                 for code,name in TEAMS.items()]}
        if "/schedule/" in url:
            return {"gameWeek":[{"games":fixtures}]}
        code = url.split("/")[-2]
        first, last = names.get(code, ("Other", f"Athlete{code}"))
        return {"forwards":[{"id":42, "firstName":{"default":first}, "lastName":{"default":last}}]}

    cards = SimpleNamespace(_get_json=get_json, _get_image=lambda *a: None, _result_text=lambda *a: None,
                            _form_text=lambda *a: None, _label=lambda *a: "Verified line")
    def pick(text, h, time):
        first,last=names[h]
        return SimpleNamespace(type="single", sport="NHL", player=f"{first} {last}", game=text,
                               commence_time=time, odds=1.8, team=h, features={"odds_observed":True})

    # Real renderer, standings parser, schedule and roster validator;
    # image bytes and formatting are mocked separately.
    with patch.dict(sys.modules, {"cairosvg": SimpleNamespace(svg2png=lambda **kw:b"qa")}), \
         patch.object(nhl, "resolve_single", return_value={}) as assets, \
         patch.object(nhl, "render", return_value="<svg/>") as render:
        for text,a,h,time in CASES:
            assert nhl._legacy_render_nhl_pick(pick(text,h,time), [], cards) == b"qa"
            assert assets.call_args.kwargs["away"] == a and assets.call_args.kwargs["home"] == h
            assert render.call_args.args[1][0]["match"] == f"{TEAMS[a]} @ {TEAMS[h]}"
        assert render.call_count == 4
        for text, h, time, expected in [
            ("NY Rangers @ DET Red Wings", "DET", "2026-12-12T00:10:00Z", "NHL kickoff differs"),
            ("DET Red Wings @ NY Rangers", "DET", CASES[1][3], "NHL kickoff differs"),
            ("Home @ CAR Hurricanes", "CAR", CASES[0][3], "reason=placeholder"),
            ("Boston Celtics @ CAR Hurricanes", "CAR", CASES[0][3], "reason=wrong_league"),
            ("NY @ CAR Hurricanes", "CAR", CASES[0][3], "reason=noncanonical"),
        ]:
            try:
                nhl._legacy_render_nhl_pick(pick(text,h,time), [], cards)
            except ValueError as exc:
                assert expected in str(exc), str(exc)
            else:
                raise AssertionError("unsafe fixture reached rendering")
        assert render.call_count == 4


def test_snapshot_gate_preserves_exact_lower_quote_without_retiming():
    calls = []
    _, away, home, when = CASES[0]

    def get_json(url):
        calls.append(url)
        if url.endswith('/standings/now'):
            return {"standings": [{"teamAbbrev": {"default": c}, "teamName": {"default": TEAMS[c]}}
                                  for c in (away, home)]}
        return {"gameWeek": [{"games": [{"awayTeam": {"abbrev": away}, "homeTeam": {"abbrev": home},
                                         "startTimeUTC": when}]}]}

    exact = dict(sport="NHL", away_team="NY Islanders", home_team="CAR Hurricanes",
                 commence_time=when, odds_decimal=1.90)
    high = dict(exact, commence_time="2026-12-12T00:10:00Z", odds_decimal=2.45)
    reversed_teams = dict(exact, home_team=exact['away_team'], away_team=exact['home_team'])
    missing_time = dict(exact, commence_time=None)
    no_zone = dict(exact, commence_time=when.removesuffix('Z'))
    equivalent_offset = dict(exact, commence_time="2026-12-11T19:00:00-05:00")
    nfl = dict(high, sport="NFL")
    rows, rejected = nhl.verified_snapshot_fixtures(
        [high, reversed_teams, exact, missing_time, nfl, equivalent_offset, no_zone], get_json
    )
    assert rows == [exact, nfl, equivalent_offset] and rejected == 4
    assert max(row['odds_decimal'] for row in rows if row['sport'] == 'NHL') == 1.90
    assert high['commence_time'].endswith('00:10:00Z')
    assert len(calls) == 3  # standings and two date slates, not one lookup per quote


def test_snapshot_schedule_outage_keeps_other_sports():
    exact = dict(league="NHL", away_team="NY Islanders", home_team="CAR Hurricanes", commence_time=CASES[0][3])
    nba = dict(exact, league="NBA")
    assert nhl.verified_snapshot_fixtures([exact, nba], lambda _: None) == ([nba], 1)


def test_production_snapshot_reader_selects_verified_price(monkeypatch):
    # Execute the real production function, isolating only its dependencies.
    import ast
    from datetime import datetime, timedelta, timezone
    import logging
    import os
    from pathlib import Path
    import prop_hunter_image_cards as cards
    from prop_hunter_combo_prices import mark_direct_snapshot_quote, verified_snapshot_observation

    now = datetime.now(timezone.utc)
    when = now + timedelta(hours=2)
    source = Path("prophunter.py").read_text()
    fn = next(n for n in ast.parse(source).body
              if isinstance(n, ast.FunctionDef) and n.name == "fetch_snapshot_props")
    ns = dict(datetime=datetime, timezone=timezone, timedelta=timedelta, os=os, Prop=SimpleNamespace,
              log=logging.getLogger("nhl-snapshot-qa"), _snapshot_event_key=lambda row: row["source_event_id"],
              _snapshot_market_key=lambda row: row["market_key"])
    exec(compile(ast.Module(body=[fn], type_ignores=[]), "prophunter.py", "exec"), ns)
    exact = dict(sport="NHL", league="NHL", away_team="NY Islanders", home_team="CAR Hurricanes",
                 commence_time=when.isoformat(), odds_decimal=1.90, source_event_id="e1",
                 player_name="Sebastian Aho", market="shots_on_goal", market_key="shots_on_goal",
                 line=2.5, direction="over", created_at=now.isoformat(), source="betrivers_direct",
                 bookmaker="betrivers", raw={})
    high = dict(exact, commence_time=(when + timedelta(minutes=10)).isoformat(), odds_decimal=2.45,
                source="draftkings_direct", bookmaker="draftkings")
    # Bind each exact source selection to its own captured response clock.
    # The higher price must reach the NHL fixture gate with valid receipt evidence,
    # not be accidentally rejected simply because its receipt was missing.
    exact = mark_direct_snapshot_quote(exact, now)
    high = mark_direct_snapshot_quote(high, now)
    unverified = dict(exact, source="fanduel_direct", bookmaker="fanduel",
                      odds_decimal=3.10, raw={})
    assert verified_snapshot_observation(exact, now) == now.isoformat()
    assert verified_snapshot_observation(high, now) == now.isoformat()
    assert verified_snapshot_observation(unverified, now) is None

    class Query:
        def __getattr__(self, name):
            return lambda *a, **kw: self

        def execute(self):
            return SimpleNamespace(data=[unverified, high, exact])

    def get_json(url):
        if url.endswith('/standings/now'):
            return {"standings": [{"teamAbbrev": {"default": c}, "teamName": {"default": TEAMS[c]}}
                                  for c in ("NYI", "CAR")]}
        return {"gameWeek": [{"games": [{"awayTeam": {"abbrev": "NYI"}, "homeTeam": {"abbrev": "CAR"},
                                         "startTimeUTC": when.isoformat()}]}]}

    monkeypatch.setitem(sys.modules, "prop_hunter_shared_utils",
                        SimpleNamespace(snapshot_supabase_client=lambda: Query()))
    monkeypatch.setattr(cards, "_get_json", get_json)
    props = ns["fetch_snapshot_props"]("NHL")
    assert len(props) == 1
    assert props[0].odds == 1.90
    assert props[0].commence_time == when
    assert props[0].features["bookmaker"] == "betrivers"
    assert props[0].features["quote_observed_at"] == now.isoformat()


def test_live_gate_keeps_exact_source_offer_and_other_leagues():
    _, away, home, when = CASES[0]
    def get_json(url):
        if url.endswith("/standings/now"):
            return {"standings": [{"teamAbbrev": {"default": c}, "teamName": {"default": TEAMS[c]}}
                                  for c in (away, home)]}
        return {"gameWeek": [{"games": [{"awayTeam": {"abbrev": away},
                 "homeTeam": {"abbrev": home}, "startTimeUTC": when}]}]}
    exact = SimpleNamespace(sport="NHL", game="NY Islanders @ CAR Hurricanes",
                            commence_time=when, odds=1.90)
    high = SimpleNamespace(**{**vars(exact), "commence_time": "2026-12-12T00:10:00Z", "odds": 2.45})
    missing = SimpleNamespace(**{**vars(exact), "commence_time": None})
    reverse = SimpleNamespace(**{**vars(exact), "game": "CAR Hurricanes @ NY Islanders"})
    nba = SimpleNamespace(sport="NBA")
    result, rejected = nhl.verified_live_fixtures([high, nba, missing, exact, reverse], get_json)
    assert result == [nba, exact] and result[1] is exact and rejected == 3
    assert high.odds == 2.45 and high.commence_time.endswith("00:10:00Z")
    assert nhl.verified_live_fixtures([nba], lambda _: (_ for _ in ()).throw(AssertionError("unexpected call"))) == ([nba], 0)
    assert nhl.verified_live_fixtures([exact, nba], lambda _: None) == ([nba], 1)


def test_live_gate_runs_before_snapshot_merge():
    import ast
    from pathlib import Path
    tree = ast.parse(Path("prophunter_core_1391.py").read_text())
    gather = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "gather")
    calls = {name: [n.lineno for n in ast.walk(gather) if isinstance(n, ast.Call)
                   and isinstance(n.func, ast.Name) and n.func.id == name]
             for name in ("verified_live_fixtures", "enrich_commence", "fetch_snapshot_props")}
    assert len(calls["verified_live_fixtures"]) == 1
    assert calls["verified_live_fixtures"][0] < min(calls["enrich_commence"] + calls["fetch_snapshot_props"])
