import os
os.environ["PH_MASTER_CARDS"] = "0"  # legacy-layout/identity regression; master design: test_prop_hunter_master_sports.py
"""Production image routes with deterministic official-source fixtures and no sends."""
import ast
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image, ImageDraw

import prop_hunter_image_cards as cards
import prop_hunter_nhl_cards as nhl
from prop_hunter_image_publication_gate import filter_verified_nba_images


def test_nhl_and_nfl_strict_production_preflight(monkeypatch):
    when = (datetime.now(timezone.utc) + timedelta(days=1)).replace(microsecond=0).isoformat()
    match = "Seattle Kraken @ Edmonton Oilers"
    teams = {"SEA": "Seattle Kraken", "EDM": "Edmonton Oilers",
             "TOR": "Toronto Maple Leafs", "BOS": "Boston Bruins"}
    names = {"EDM": ("Connor", "McDavid"), "BOS": ("David", "Pastrnak")}
    games = [{"awayTeam": {"abbrev": a}, "homeTeam": {"abbrev": h},
              "startTimeUTC": when, "venue": {"default": "QA Arena"}}
             for a, h in (("SEA", "EDM"), ("TOR", "BOS"))]

    def get_json(url):
        if "/football/nfl/" in url:
            code = url.split("/")[-2]
            row = {"id": 3918298, "fullName": "Josh Allen"} if code == "buf" else {"id": 1, "fullName": "Other QB"}
            return {"team": {"name": "Bills" if code == "buf" else "Jets"},
                    "athletes": [{"items": [row]}]}
        if url.endswith("/standings/now"):
            return {"standings": [{"teamAbbrev": {"default": code}, "teamName": {"default": name}}
                                  for code, name in teams.items()]}
        if "/schedule/" in url:
            return {"gameWeek": [{"games": games}]}
        code = url.split("/")[-2]
        first, last = names.get(code, ("Other", "Athlete"))
        return {"forwards": [{"id": 123, "firstName": {"default": first},
                              "lastName": {"default": last},
                              "headshot": f"https://assets.nhle.com/mugs/nhl/20262027/{code}/123.png"}]}

    art = Image.new("RGBA", (128, 128))
    ImageDraw.Draw(art).rectangle((16, 16, 112, 112), fill=(159, 58, 49, 255))
    monkeypatch.setattr(cards, "_get_json", get_json)
    monkeypatch.setattr(cards, "_get_image", lambda _: art)
    monkeypatch.setattr(nhl, "_official_crest", lambda *_: art)
    monkeypatch.setattr(cards, "ON", True)
    monkeypatch.setenv("PH_OWNER_APPROVED_ALL_SPORTS", "1")
    monkeypatch.setenv("PH_OWNER_PIXEL_QA", "1")
    monkeypatch.setenv("PH_ALLOW_VERIFIED_LAYERED_OWNER", "1")
    monkeypatch.setenv("PH_BLOCK_OVERPAINTED_MASTERS", "1")
    monkeypatch.setenv("PH_NHL_PREMIUM_CARDS", "1")
    monkeypatch.setenv("PH_NFL_PREMIUM_CARDS", "1")

    source = ast.parse(Path("prophunter_core_1391.py").read_text())
    methods = [node for node in source.body if isinstance(node, ast.FunctionDef)
               and node.name == "_payload_card_image"]
    import os
    ns = {"os": os, "log": Mock(), "datetime": datetime, "timezone": timezone}
    exec(compile(ast.Module(body=methods, type_ignores=[]), "<card-payload>", "exec"), ns)

    first = dict(player="Connor McDavid", sport="NHL", game=match, commence_time=when,
                 market="Torschüsse", point=2.5, direction="over", odds=1.85, odds_observed=True)
    second = dict(first, player="David Pastrnak", game="Toronto Maple Leafs @ Boston Bruins")
    for kind in ("single", "ladder", "betbuilder", "kombi2", "cross", "lottery"):
        features = {"odds_observed": True, "bookmaker": "QA BOOK"}
        rows = [first, dict(first, point=3.5)]
        if kind == "single":
            rows = []
        if kind == "betbuilder":
            features.update(combined_odds_observed=True, combined_quote_id="QA TICKET")
        if kind in ("kombi2", "cross", "lottery"):
            rows = [first, second]
            # Exercise the confirmed bookmaker-ticket route, not an
            # unpriced combo. Use synthetic receipt evidence only in QA.
            features.update(combined_odds_observed=True, combined_quote_id="QA TICKET " + kind)
            if kind == "cross":
                features["combo_scope"] = "cross_game"
        pick = SimpleNamespace(**first, type="kombi2" if kind == "cross" else kind, source_sport="NHL",
                               features=features, leg_details=rows)
        if kind != "single":
            del pick.commence_time
        assert filter_verified_nba_images([pick], cards) == ([pick], 0)
        payload = {"kind": "single" if kind == "single" else "combo",
                   "single_indices": [0], "combo_indices": [0]}
        png = ns["_payload_card_image"](payload, [pick])
        assert png == pick._verified_owner_png
        assert payload["media_type"] == "photo"
        with Image.open(BytesIO(png)) as image:
            assert image.size == (900, 1350)
            image.verify()

    ticket_id = pick.features.pop("combined_quote_id")
    assert filter_verified_nba_images([pick], cards) == ([], 1)
    pick.features["combined_quote_id"] = ticket_id
    pick.leg_details = [first, dict(second, commence_time="2099-01-01T00:00:00Z")]
    assert filter_verified_nba_images([pick], cards) == ([], 1)
    pick.leg_details = [first, dict(second, player="Wrong Player")]
    assert filter_verified_nba_images([pick], cards) == ([], 1)
    nfl = SimpleNamespace(**dict(first, player="Josh Allen", sport="NFL", game="Bills @ Jets"),
                          source_sport="NFL", type="single", leg_details=[],
                          features={"odds_observed": True, "bookmaker": "QA BOOK"})
    monkeypatch.setattr(cards, "_get_image", lambda _: None)
    assert filter_verified_nba_images([nfl], cards) == ([], 1)
    monkeypatch.setattr(cards, "_get_image", lambda _: art)
    assert filter_verified_nba_images([nfl], cards) == ([nfl], 0)
    assert ns["_payload_card_image"]({"kind": "single", "single_indices": [0]}, [nfl]) == nfl._verified_owner_png

    # Formula path: real legacy layout + preflight + exact photo payload, with
    # synthetic source fixtures and no Telegram/Supabase calls.
    from prop_hunter_combo_prices import current_formula_quote, publishable_extra
    from unittest.mock import patch
    names["SEA"] = ("Test", "Skater")
    nhl._roster.cache_clear()
    receipt = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
    source_quote = dict(bookmaker="QA BOOK", source="qa_provider", quote_observed_at=receipt)
    a = dict(first, **source_quote)
    related = dict(a, player="Test Skater", odds=2.15)
    away = dict(second, **source_quote)
    for pick_type, scope, rows in (("betbuilder", "same_game", [a,related]),
                                   ("kombi2", "cross_game", [a,away])):
        formula = SimpleNamespace(type=pick_type, sport="NHL", game=match,
                                  player="Formula pair", odds=99.0, stake=17,
                                  features={"combo_scope":scope}, leg_details=rows)
        assert not publishable_extra(formula)
        assert current_formula_quote(formula, datetime.now(timezone.utc)) == round(rows[0]["odds"]*rows[1]["odds"], 4)
        with patch.object(nhl, "render", wraps=nhl.render) as render_mock:
            assert filter_verified_nba_images([formula], cards) == ([formula], 0)
            assert render_mock.call_args.kwargs["calculated"] is True
            svg = nhl.render(*render_mock.call_args.args, **render_mock.call_args.kwargs)
            assert "KEINE BUCHMACHERQUOTE" in svg and "FORMELQUOTE" in svg and "99.00" not in svg
        payload = {"kind":"combo", "combo_indices":[0]}
        assert ns["_payload_card_image"](payload, [formula]) == formula._verified_owner_png
        assert payload["media_type"] == "photo"
        formula.leg_details[0] = dict(formula.leg_details[0], quote_observed_at=None)
        assert filter_verified_nba_images([formula], cards) == ([], 1)

    with monkeypatch.context() as mp:
        mp.setenv("PH_OWNER_APPROVED_ALL_SPORTS", "0")
        unsupported = SimpleNamespace(type="betbuilder", sport="WNBA", game=match,
            player="Formula pair", odds=99, features={"combo_scope": "same_game"},
            leg_details=[dict(a, sport="WNBA"),dict(related, sport="WNBA")])
        assert current_formula_quote(unsupported, datetime.now(timezone.utc)) is not None
        assert filter_verified_nba_images([unsupported], cards) == ([], 1)


def test_nhl_official_slate_exact_utc_identity():
    import pytest
    when = "2026-12-02T01:00:00Z"
    game = {"awayTeam": {"abbrev": "SEA"}, "homeTeam": {"abbrev": "EDM"},
            "startTimeUTC": when, "venue": {"default": "Official Arena"}}
    calls = []
    def fetch(url):
        calls.append(url)
        return {"gameWeek": [{"games": [game] if url.endswith("2026-12-01") else []}]}
    assert nhl._official_game("SEA", "EDM", when, fetch)[1] == "Official Arena"
    assert calls == [nhl.API + "/schedule/2026-12-01"]
    with pytest.raises(ValueError):
        nhl._official_game("SEA", "EDM", "2026-12-02T01:30:00Z", fetch)
    with pytest.raises(ValueError):
        nhl._official_game("EDM", "SEA", when, fetch)


def test_nhl_single_renders_complete_l5(monkeypatch):
    when = "2026-12-07T19:00:00+00:00"
    first = dict(player="Test Skater", sport="NHL", game="COL @ NYI", commence_time=when,
                 market="Torschüsse", point=2.5, direction="over", odds=1.96, odds_observed=True)
    art = Image.new("RGBA", (256, 256))
    ImageDraw.Draw(art).ellipse((15, 15, 240, 240), fill=(159, 58, 49, 255))
    buf = BytesIO()
    art.save(buf, "PNG")
    assets = {key: buf.getvalue() for key in ("away", "home", "player")}
    monkeypatch.setattr(nhl, "_teams", lambda *_: {"COL": "Colorado Avalanche", "NYI": "New York Islanders"})
    monkeypatch.setattr(nhl, "_official_game", lambda *_: (datetime.fromisoformat(when), "QA Arena"))
    monkeypatch.setattr(nhl, "_roster", lambda code, *_: {
        "forwards": [{"firstName": "Test", "lastName": "Skater"}] if code == "COL" else []})
    monkeypatch.setattr(nhl, "resolve_single", lambda **_: assets)
    # Exercise the exact production NHL single path and real shared renderer.
    import prop_hunter_master_cards as master
    observed = []
    get_windows = master._windows

    def record_windows(form):
        windows = get_windows(form)
        observed.append(windows)
        return windows

    single = SimpleNamespace(**first, type="single", source_sport="NHL", stake=1,
                             features={"odds_observed": True, "bookmaker": "QA BOOK",
                                       "recent_form": {"l5": {"hits": 4, "n": 5},
                                                       "l10": {"hits": 6, "n": 10},
                                                       "l15": {"hits": 9, "n": 15}}},
                             leg_details=[])
    with monkeypatch.context() as mp:
        mp.setenv("PH_MASTER_CARDS", "0")
        svg = []
        real = nhl.render

        def record_svg(*args, **kwargs):
            svg.append(real(*args, **kwargs))
            return svg[-1]

        mp.setattr(nhl, "render", record_svg)
        nhl.render_nhl_pick(single, [first], cards)
        assert "L5  4/5" in svg[-1] and "L10  6/10" in svg[-1] and "L15  9/15" in svg[-1]
    with monkeypatch.context() as mp:
        mp.setenv("PH_MASTER_CARDS", "1")
        mp.setattr(master, "_windows", record_windows)
        png = nhl.render_nhl_pick(single, [first], cards)
        with Image.open(BytesIO(png)) as image:
            assert image.size == (1080, 1440)
            image.verify()
        assert observed[-1] == [("L5", "4/5"), ("L10", "6/10"), ("L15", "9/15")]
        single.features["recent_form"]["l5"] = {"hits": 0, "n": 5}
        nhl.render_nhl_pick(single, [first], cards)
        assert observed[-1][0] == ("L5", "0/5")
        for invalid in ({"hits": 3, "n": 4}, {"hits": 6, "n": 5}, None):
            single.features["recent_form"]["l5"] = invalid
            nhl.render_nhl_pick(single, [first], cards)
            assert observed[-1] == [("L10", "6/10"), ("L15", "9/15")]
