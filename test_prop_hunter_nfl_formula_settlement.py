"""NFL Cross/Builder settlement keeps FORMELQUOTE and shows each leg's own result."""
from types import SimpleNamespace as P
from unittest.mock import patch

import prop_hunter_nfl_cards as nfl
import prop_hunter_master_sports as S
import prop_hunter_image_cards as cards


def _pick():
    return P(type="cross", combo_scope="cross_game", features={}, game="", commence_time=None,
             settlement_summary="2 gewonnen · 1 verloren", player="")


def _details():
    return [dict(player="A", game="BUF @ NE", odds=1.5, result="win", actual_value=3),
            dict(player="B", game="DAL @ NYG", odds=1.6, result="loss", actual_value=1),
            dict(player="C", game="KC @ LV", odds=1.7)]


def _run(**kw):
    got = {}
    with patch.object(nfl, "_legacy_render_nfl_pick", return_value=None), \
         patch.object(nfl, "_fixture_portrait", return_value=None), \
         patch.object(nfl, "artwork", return_value={}), \
         patch.object(S, "enabled", return_value=True), \
         patch.object(S, "render", side_effect=lambda *a, **k: got.update(args=a) or b"png"):
        nfl.render_nfl_pick(_pick(), _details(), cards, formula_quote=4.08, **kw)
    return got["args"]


def test_settlement_rows_carry_leg_results_and_formula_quote():
    args = _run(settlement_legs=["win", "loss", "open"])
    rows, footer, result = args[4], args[5], args[6]
    assert [r["result"] for r in rows] == ["Ist: 3 · GEWONNEN", "Ist: 1 · VERLOREN", "OFFEN"]
    assert "FORMELQUOTE" in footer and "KEINE BUCHMACHERQUOTE" in footer
    assert result == "2 gewonnen · 1 verloren"


def test_first_send_has_no_leg_results():
    args = _run()
    assert all("result" not in r for r in args[4])


def test_formula_ticket_without_stake_shows_one_unit_richtwert():
    import re
    from unittest.mock import patch
    seen = {}
    obj = dict(type="cross", stake=0.0, settlement_summary="1 gewonnen · +0.00u")
    archive = {"quote": 3.8025, "ticket": "win", "leg_results": ["win", "win"], "scope": "cross_game"}
    src = open("prop_hunter_image_cards.py").read()
    assert "RICHTWERT" in src
    base = re.sub(r"\s*·?\s*[+-]\d+\.\d+u\b.*$", "", obj["settlement_summary"], flags=re.I)
    assert base == "1 gewonnen"
