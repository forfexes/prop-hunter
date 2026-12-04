"""Offline geometry/provenance checks for the three approved owner masters."""
from io import BytesIO

import pytest
from PIL import Image, ImageChops

import prop_hunter_master_cards as M
import prop_hunter_master_sports as S
from test_prop_hunter_master_cards import TEAMS, row
from prop_hunter_telegram_safe_zone import append_owner_margin, split_owner_margin


@pytest.mark.parametrize("sport", M.SPORTS)
def test_all_shared_master_card_families(sport):
    cases = (
        ("single", TEAMS, [row()]),
        ("ladder", TEAMS, [row(label=f"OVER {i}.5") for i in range(6)]),
        ("builder", TEAMS, [row(name=f"Player {i}") for i in range(12)]),
        ("cross", [], [row(name=f"Player {i}") for i in range(12)]),
        ("lottery", [], [row(name=f"Player {i}") for i in range(12)]),
    )
    for kind, teams, rows in cases:
        png = S.render(sport, kind, "Fr 04.12.2026 · 02:15", teams, rows,
                       "Einsatz 1u" if kind in {"single", "ladder"} else "Berechnet 20.25")
        wrapped = append_owner_margin(png)
        assert M.is_master_card(wrapped) == (True, "master_background_verified")
        with Image.open(BytesIO(wrapped)) as outer, Image.open(BytesIO(png)) as source:
            clean, padded = split_owner_margin(outer, (1440,))
            assert padded
            assert ImageChops.difference(source, clean).getbbox() is None


def test_nhl_uses_official_first_leg_assets_for_ladder(monkeypatch):
    photo = row()["photo"]
    out = BytesIO()
    photo.save(out, "PNG")
    pic = out.getvalue()
    assets = {f"leg_0_{x}": pic for x in ("away", "home", "player")}
    seen = []
    def capture(*args, **kwargs):
        seen.append(args)
        return b"rendered"
    monkeypatch.setattr(S, "render", capture)
    data = [dict(player="Verified athlete", market="Over 2.5 shots", odds=1.84,
                 form="L15 10/15")] * 2
    assert S.nhl("ladder", data, assets, "", False, "OFFEN", "", "",
                 ("Away", "Home"), "") == b"rendered"
    assert seen[0][4][0]["photo"].size == photo.size
    assert seen[0][4][0]["form"] == "L15 10/15"
