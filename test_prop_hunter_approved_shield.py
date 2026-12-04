"""Approved shield on all shared production sports, without Telegram/network."""
import hashlib
import io

import pytest
from PIL import Image, ImageChops, ImageDraw

import prop_hunter_master_cards as M
import prop_hunter_master_sports as sports
from prop_hunter_original_compositor import original_card
from test_prop_hunter_master_cards import TEAMS, row


@pytest.mark.parametrize("sport", M.SPORTS)
def test_exact_owner_shield_in_production_render(sport, monkeypatch):
    monkeypatch.setenv("PH_MASTER_CARDS", "1")
    assert hashlib.sha256(M.SHIELD_LOGO.read_bytes()).hexdigest() == M.SHIELD_SHA256
    rows = [row(label="Under 12.5"), row(label="Under 11.5")]
    if sport == "nba":
        png = original_card("ladder", "Rebounds", "Sa 28.11.2026 · 01:30", sport, TEAMS, rows)
    else:
        png = sports.render(sport, "ladder", "Sa 28.11.2026 · 01:30", TEAMS, rows)
    with Image.open(io.BytesIO(png)) as im:
        body = im.convert("RGB")
    # The middle of the real shield remains byte-identical to the resized
    # original art, preserving every pixel there independently of the arena.
    x, y = M._SHIELD_POS
    with Image.open(M.SHIELD_LOGO) as src:
        art = src.convert("RGB").resize(M._SHIELD_SIZE, Image.Resampling.LANCZOS)
    box = (13, 5, art.width - 13, art.height - 5)
    assert ImageChops.difference(art.crop(box), body.crop((x+box[0], y+box[1], x+box[2], y+box[3]))).getbbox() is None
    assert M.is_master_card(png)[0] is True
    ImageDraw.Draw(body).point((x + 40, y + 20), (255, 0, 255))
    bad = io.BytesIO()
    body.save(bad, "PNG")
    assert M.is_master_card(bad.getvalue()) == (False, "approved_shield_missing_or_modified")
