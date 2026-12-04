"""Prop Hunter cards on the clean arena master (no overpaint, no placeholders)."""
import io
import pytest
from PIL import Image, ImageChops, ImageDraw
import prop_hunter_master_cards as P
from prop_hunter_telegram_safe_zone import append_owner_margin


def crest(col=(20, 100, 50, 255)):
    im = Image.new("RGBA", (300, 300), (0, 0, 0, 0))
    ImageDraw.Draw(im).ellipse((10, 10, 290, 290), fill=col)
    return im


def person():
    im = Image.new("RGBA", (500, 700), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.ellipse((150, 40, 350, 260), fill=(190, 140, 110, 255))
    d.rounded_rectangle((60, 250, 440, 700), 60, fill=(230, 230, 240, 255))
    return im


TEAMS = [("Milwaukee Bucks", crest()), ("Detroit Pistons", crest((200, 30, 50, 255)))]


def row(**k):
    return dict(dict(name="Isaiah Joe", label="UNDER 15.5", odds="@2.05",
                     form="L5 5/5 · L10 10/10 · L15 14/14",
                     model=dict(prob="68.6", edge="+19.9", confidence="89/100"), photo=person()), **k)


def size(b):
    return Image.open(io.BytesIO(b)).size


def test_single_ladder_list_render_at_master_size():
    assert size(P.render_single("POINTS", "Sa 28.11.2026 · 01:30", TEAMS, row(), "Einsatz 1u")) == (1080, 1440)
    rows = [row(label=f"Rebounds Under {x}", odds=o) for x, o in ((12.5, "@1.74"), (11.5, "@2.10"))]
    assert size(P.render_ladder("L", "Sa 28.11.2026", TEAMS, rows, "Einsatz 1u")) == (1080, 1440)
    for n in (2, 4, 6):
        rs = [row(name=f"P{i}") for i in range(n)]
        assert size(P.render_list("builder", "B", "Sa 28.11.2026", TEAMS, rs)) == (1080, 1440)


def test_missing_values_are_omitted_never_dashed(monkeypatch):
    seen = []
    real = P._text
    monkeypatch.setattr(P, "_text", lambda d, xy, t, *a, **k: (seen.append(str(t)), real(d, xy, t, *a, **k))[1])
    P.render_single("POINTS", "Sa 28.11.2026", TEAMS, row(form="", model={}), "")
    assert "—" not in seen and "-" not in seen
    assert not any(t.startswith("L5") for t in seen) and "MODELL" not in seen and "EINSATZ" not in seen


@pytest.mark.parametrize("bad", [dict(odds=None), dict(odds="x"), dict(photo=None), dict(name=""), dict(label="")])
def test_fail_closed_on_missing_real_data(bad):
    with pytest.raises(ValueError):
        P.render_single("POINTS", "Sa 28.11.2026", TEAMS, row(**bad), "")


def test_opaque_or_missing_crest_rejected():
    tile = Image.new("RGBA", (200, 200), (250, 250, 250, 255))
    with pytest.raises(ValueError):
        P.render_single("P", "Sa 28.11.2026", [("A", tile), TEAMS[1]], row(), "")
    with pytest.raises(ValueError):
        P.render_single("P", "Sa 28.11.2026", [("A", None), TEAMS[1]], row(), "")


def test_ladder_needs_one_athlete():
    with pytest.raises(ValueError):
        P.render_ladder("L", "Sa 28.11.2026", TEAMS, [row(name="A"), row(name="B")])


def test_provenance_accepts_master_with_margin_and_rejects_altered():
    png = P.render_single("POINTS", "Sa 28.11.2026", TEAMS, row(), "")
    assert P.is_master_card(png)[0] is True
    assert P.is_master_card(append_owner_margin(png))[0] is True
    im = Image.open(io.BytesIO(png)).convert("RGB")
    ImageDraw.Draw(im).rectangle((10, 10, 120, 120), fill=(255, 0, 0))
    b = io.BytesIO(); im.save(b, "PNG")
    assert P.is_master_card(b.getvalue())[0] is False


def test_single_telegram_footer_is_below_result_and_outside_metadata():
    valid = P.render_single("Single", "", TEAMS, row())
    with Image.open(io.BytesIO(valid)) as source:
        im = source.convert("RGB")
    badge = P.TELEGRAM_BADGE_BOX
    assert 1290 + 84 < badge[1] < badge[3] < P.H
    # The proof image is generated independently from the bare master using the
    # footer draw entry point. A duplicate handle or overlap changes its region.
    expected = P._canvas()
    P.draw_telegram_footer(expected)
    # The rounded transparent corners may show the result plate's glow.
    # The opaque rectangle containing the icon and text must match exactly.
    inside = (badge[0]+16, badge[1]+3, badge[2]-16, badge[3]-3)
    assert ImageChops.difference(im.crop(inside), expected.convert("RGB").crop(inside)).getbbox() is None
    wrapped = append_owner_margin(valid)
    assert P.is_master_card(wrapped) == (True, "master_background_verified")
    # Removing a badge pixel cannot bypass the master/source verification.
    ImageDraw.Draw(im).point((badge[0]+15, badge[3]-1), (255, 0, 255))
    bad = io.BytesIO()
    im.save(bad, "PNG")
    assert P.is_master_card(bad.getvalue())[0] is False


@pytest.mark.parametrize("n", [2, 3, 4, 5, 6])
def test_master_ladder_large_portrait_and_separate_name(monkeypatch, n):
    photos = []
    panels = []
    real_cutout, real_panel = P._cutout, P._panel

    def capture_cutout(im, source, box, *args, **kwargs):
        photos.append(box)
        return real_cutout(im, source, box, *args, **kwargs)

    def capture_panel(im, box, *args, **kwargs):
        panels.append(box)
        return real_panel(im, box, *args, **kwargs)

    monkeypatch.setattr(P, "_cutout", capture_cutout)
    monkeypatch.setattr(P, "_panel", capture_panel)
    rows = [row(label=f"UNDER {15.5-i}", result="GEWONNEN") for i in range(n)]
    assert size(P.render_ladder("L", "Sa 28.11.2026", TEAMS, rows, "Einsatz 1u")) == (1080, 1440)
    assert len(photos) == 1
    x0, y0, x1, y1 = photos[0]
    assert x1 - x0 >= 500
    assert y1 - y0 >= 625
    # No left-side name panel may cover the visible player.
    assert all(x >= x1 or y >= y1 or xx <= x0 or yy <= y0
               for x, y, xx, yy in panels if y >= 550)

def test_master_ladder_wide_realistic_portrait_renders_larger_without_stretch():
    # An opaque visible colour patch inside transparent portrait padding exercises
    # the real cutout path and lets us measure its output pixels unambiguously.
    source = Image.new("RGBA", (650, 540), (0, 0, 0, 0))
    ImageDraw.Draw(source).rectangle((35, 40, 614, 499), fill=(249, 4, 192, 255))
    rows = [row(label=f"Assists Under {11.5-i}", result="GEWONNEN", photo=source)
            for i in range(4)]
    raw = P.render_ladder("L", "Sa 28.11.2026 · 01:30", TEAMS, rows, "Einsatz 1u")
    sent = append_owner_margin(raw)
    from prop_hunter_telegram_safe_zone import split_owner_margin
    body, padded = split_owner_margin(Image.open(io.BytesIO(sent)), (1440,))
    assert padded
    assert ImageChops.difference(Image.open(io.BytesIO(raw)).convert("RGB"), body).getbbox() is None
    region = body.crop((0, 580, 532, 1211))
    seen = Image.new("1", region.size)
    seen.putdata([c == (249, 4, 192) for c in region.getdata()])
    x0, y0, x1, y1 = seen.getbbox()
    assert x1 - x0 >= 500  # Old slot rendered no wider than 390px.
    assert abs((x1 - x0) / (y1 - y0) - 580 / 460) < .02


def test_nfl_single_wide_portrait_has_no_name_or_price_overlap(monkeypatch):
    from PIL import ImageChops

    portrait = Image.new("RGBA", (500, 400), (0, 0, 0, 0))
    ImageDraw.Draw(portrait).rectangle((1, 1, 498, 398), fill=(247, 23, 178, 255))
    snapshots = []
    real_cutout = P._cutout

    def capture_portrait(im, photo, box):
        real_cutout(im, photo, box)
        snapshots.append((box, im.crop(box).convert("RGB")))

    monkeypatch.setattr(P, "_cutout", capture_portrait)
    png = P.render_for_sport("nfl", P.render_single, "PASSING TOUCHDOWNS OVER 1.5",
                             "Fr 04.12.2026 · 02:15", TEAMS,
                             row(name="Matthew Stafford", photo=portrait), "Einsatz 1u")
    assert len(snapshots) == 1
    box, after_portrait = snapshots[0]
    assert after_portrait.getpixel((225, 180)) == (247, 23, 178)
    with Image.open(io.BytesIO(png)) as rendered:
        assert ImageChops.difference(after_portrait, rendered.crop(box).convert("RGB")).getbbox() is None
    assert P.is_master_card(png) == (True, "master_background_verified")
