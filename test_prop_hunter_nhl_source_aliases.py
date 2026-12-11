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
