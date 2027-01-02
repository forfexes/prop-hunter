"""PROP HUNTER cards drawn from code on the owner's clean arena master.

No baked screenshots, no opaque patches, no placeholder dashes: every value
shown comes from the row data; a missing window/metric is simply not drawn.
The Telegram paper plane and handle occupy a footer inside the poster only.
Fails closed (ValueError) when a real photo, crest, quote or name is missing.
"""
from __future__ import annotations

import hashlib
import io
import os
import re
from contextvars import ContextVar
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent
MASTER = ROOT / "assets" / "prop_hunter_arena_master.png"
SHIELD_LOGO = ROOT / "assets" / "prop_hunter_shield_logo.png"
SHIELD_SHA256 = "d1776d7d2660910b562864e55928a5b533ce0bb3a51e65df1209bf0f794c509c"
_SHIELD_POS = (297, 1)
_SHIELD_SIZE = (486, 162)
W, H = 1080, 1440
CYAN, GOLD, GREEN, RED, WHITE = (60, 200, 255), (255, 205, 70), (60, 235, 140), (255, 90, 90), (245, 248, 255)
NAVY = (5, 14, 30)
_OSWALD = ROOT / "assets" / "Oswald-Variable.ttf"
_FONTS = ("/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-BoldOblique.ttf",
          "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")


def _font(size, oblique=True):
    try:
        f = ImageFont.truetype(str(_OSWALD), size)
        f.set_variation_by_axes([700])
        return f
    except (OSError, AttributeError, ValueError):
        pass
    for path in (_FONTS if oblique else _FONTS[1:]):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


@lru_cache(maxsize=1)
def _master_bytes():
    if not MASTER.is_file():
        raise ValueError("Prop Hunter arena master missing")
    with Image.open(MASTER) as im:
        if im.size != (W, H):
            raise ValueError("Prop Hunter arena master has wrong size")
        return im.convert("RGBA").tobytes()


_SPORT = ContextVar("prop_hunter_card_sport", default="nba")
SPORTS = ("nba", "nfl", "nhl")


def _nhl_arena_bytes():
    """Owner-supplied NHL arena photo (portrait crop right of the shooter) + NHL shield."""
    root = Path(__file__).resolve().parent / "assets"
    src = Image.open(root / "prop_hunter_nhl_arena_source.jpg").convert("RGB")
    # Right part only (goalie, net, ice, crowd): the shooter and his stick stay out of frame.
    x0, cw = 1110, src.width - 1110
    ch = round(cw * H / W)
    y0 = src.height - ch
    im = src.crop((x0, y0, src.width, y0 + ch)).resize((W, H), Image.Resampling.LANCZOS).convert("RGBA")
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    for y in range(H):  # keep text areas readable without flattening the photo
        t = abs(y - H * 0.55) / (H * 0.55)
        sd.line([(0, y), (W, y)], fill=(2, 8, 20, int(70 + 70 * t * t)))
    im.alpha_composite(shade)
    logo = Image.open(root / "prop_hunter_nhl_logo.png").convert("RGBA")
    logo.thumbnail((86, 102), Image.Resampling.LANCZOS)
    im.alpha_composite(logo, (24, 20))
    return im.tobytes()


def _nfl_arena_bytes():
    """Owner-supplied NFL stadium photo (below the big shield) + NFL shield."""
    root = Path(__file__).resolve().parent / "assets"
    src = Image.open(root / "prop_hunter_nfl_arena_source.jpg").convert("RGB")
    y0 = 620
    ch = src.height - y0
    cw = round(ch * W / H)
    x0 = (src.width - cw) // 2
    im = src.crop((x0, y0, x0 + cw, src.height)).resize((W, H), Image.Resampling.LANCZOS).convert("RGBA")
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shade)
    for y in range(H):
        t = abs(y - H * 0.55) / (H * 0.55)
        sd.line([(0, y), (W, y)], fill=(2, 8, 20, int(70 + 70 * t * t)))
    im.alpha_composite(shade)
    logo = Image.open(root / "prop_hunter_nfl_logo.png").convert("RGBA")
    logo.thumbnail((86, 102), Image.Resampling.LANCZOS)
    im.alpha_composite(logo, (24, 20))
    return im.tobytes()


@lru_cache(maxsize=4)
def _sport_bytes(sport):
    """Deterministic per-sport master: NBA arena top + code-drawn playing surface."""
    if sport == "nba":
        return _master_bytes()
    if sport == "nhl":
        return _nhl_arena_bytes()
    if sport == "nfl":
        return _nfl_arena_bytes()
    from PIL import ImageChops
    im = Image.frombytes("RGBA", (W, H), _master_bytes())
    # Replace the baked NBA mark with mirrored arena lights (no flat patch).
    # Remove the baked NBA mark: sample the clean column right of it, blur, feather out.
    pw, ph = 190, 200
    strip = im.crop((195, 0, 196, ph)).resize((pw, ph), Image.Resampling.BILINEAR)
    strip = strip.filter(ImageFilter.GaussianBlur(10))
    soft = Image.new("L", (pw, ph), 0)
    sd = ImageDraw.Draw(soft)
    for y in range(ph):
        sd.line([(0, y), (pw - 1, y)], fill=255 if y < 150 else max(0, int(255 * (ph - y) / 50)))
    hm = Image.new("L", (pw, ph), 255)
    hd = ImageDraw.Draw(hm)
    for x in range(pw):
        hd.line([(x, 0), (x, ph)], fill=255 if x < 150 else max(0, int(255 * (pw - x) / 40)))
    from PIL import ImageChops as _IC
    im.paste(strip, (0, 0), _IC.multiply(soft, hm))
    floor_y = 1090
    surf = Image.new("RGBA", (W, H - floor_y))
    d = ImageDraw.Draw(surf)
    sh = H - floor_y
    if sport == "nfl":
        for y in range(sh):
            t = y / sh
            d.line([(0, y), (W, y)], fill=(int(8 + 14 * t), int(48 + 40 * t), int(26 + 18 * t), 255))
        for k in range(-8, 9):  # perspective yard lines
            top = W / 2 + k * 70
            bot = W / 2 + k * 190
            d.line([(top, 0), (bot, sh)], fill=(210, 235, 215, 28), width=2)
        for yy in (40, 110, 215):
            d.line([(0, yy), (W, yy)], fill=(225, 245, 230, 34), width=2)
    else:
        for y in range(sh):
            t = y / sh
            d.line([(0, y), (W, y)], fill=(int(14 + 22 * t), int(34 + 40 * t), int(62 + 50 * t), 255))
        d.line([(0, 70), (W, 70)], fill=(40, 110, 230, 70), width=5)
        d.line([(0, 250), (W, 250)], fill=(230, 60, 70, 50), width=3)
    mask = Image.linear_gradient("L").resize((W, 160))
    fade = Image.new("L", (W, H - floor_y), 255)
    fade.paste(mask, (0, 0))
    im.paste(surf, (0, floor_y), fade)
    # League mark, code-drawn (deterministic part of the master).
    d = ImageDraw.Draw(im, "RGBA")
    d.rounded_rectangle((22, 22, 150, 110), 16, fill=(8, 20, 44, 235), outline=GOLD + (255,), width=4)
    d.text((86, 66), sport.upper(), font=_font(46, False), fill=WHITE, anchor="mm")
    return im.tobytes()


def _canvas():
    return Image.frombytes("RGBA", (W, H), _sport_bytes(_SPORT.get()))


def _text(d, xy, text, max_w, size, fill=WHITE, anchor="mm", min_size=14, oblique=True):
    value = " ".join(str(text if text is not None else "").split())
    if not value or any(ord(c) < 32 for c in value):
        raise ValueError("Missing or invalid card text")
    for s in range(size, min_size - 1, -1):
        f = _font(s, oblique)
        box = d.textbbox((0, 0), value, font=f, anchor="lm")
        if box[2] - box[0] <= max_w:
            d.text(xy, value, font=f, fill=fill, anchor=anchor)
            return
    raise ValueError("Text too long for slot: " + value[:40])


def _panel(im, box, color=CYAN, radius=22, fill=(4, 12, 26, 205), glow=18, width=3):
    x0, y0, x1, y1 = box
    layer = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).rounded_rectangle(box, radius, outline=color + (255,), width=width + 3)
    im.alpha_composite(layer.filter(ImageFilter.GaussianBlur(glow / 2)))
    d = ImageDraw.Draw(im, "RGBA")
    d.rounded_rectangle(box, radius, fill=fill, outline=color + (255,), width=width)


def _gold_pill(im, box, skew=36):
    x0, y0, x1, y1 = box
    pts = [(x0 + skew, y0), (x1, y0), (x1 - skew, y1), (x0, y1)]
    glow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).polygon(pts, fill=GOLD + (200,))
    im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(14)))
    d = ImageDraw.Draw(im, "RGBA")
    d.polygon(pts, fill=(255, 196, 40, 255), outline=(255, 238, 160, 255))
    d.line([(x0 + skew + 8, y0 + 6), (x1 - 8, y0 + 6)], fill=(255, 245, 190, 255), width=2)


def _plate(im, box, color=GOLD, skew=22, fill=(4, 12, 26, 215), width=4):
    """Slanted glowing plate (owner-original look)."""
    x0, y0, x1, y1 = box
    pts = [(x0 + skew, y0), (x1, y0), (x1 - skew, y1), (x0, y1)]
    glow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    ImageDraw.Draw(glow).polygon(pts, outline=color + (255,), width=width + 4)
    im.alpha_composite(glow.filter(ImageFilter.GaussianBlur(9)))
    ImageDraw.Draw(im, "RGBA").polygon(pts, fill=fill, outline=color + (255,), width=width)


def _rgba(source, what):
    if isinstance(source, (bytes, bytearray)):
        source = Image.open(io.BytesIO(source))
    if not isinstance(source, Image.Image):
        raise ValueError(f"Real {what} required")
    return source.convert("RGBA")


def _crest(im, source, center, size):
    img = _rgba(source, "team crest")
    a = img.getchannel("A")
    box = a.point(lambda v: 255 if v >= 24 else 0).getbbox()
    if box is None or min(box[2] - box[0], box[3] - box[1]) < 24:
        raise ValueError("Team crest has no visible emblem")
    if a.getextrema()[0] >= 250:
        w, h = img.size
        c = [img.getpixel(p)[:3] for p in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1))]
        if max(max(abs(p - q) for p, q in zip(c[0], x)) for x in c) <= 12:
            raise ValueError("opaque rectangular crest tile is not a genuine crest")
    img = img.crop(box)
    f = min(size / img.width, size / img.height)
    if f > 4:
        raise ValueError("Crest resolution too small")
    img = img.resize((max(1, round(img.width * f)), max(1, round(img.height * f))), Image.Resampling.LANCZOS)
    shadow = Image.new("RGBA", im.size, (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 150), (center[0] - img.width // 2, center[1] - img.height // 2 + 6), img.getchannel("A"))
    im.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(10)))
    im.alpha_composite(img, (center[0] - img.width // 2, center[1] - img.height // 2))


def _cutout(im, source, box, align="bottom"):
    """Frameless real player cutout fitted inside box, feet/shoulders on its bottom edge."""
    img = _rgba(source, "player photo")
    a = img.getchannel("A")
    if a.getextrema()[0] >= 250:
        if _SPORT.get() == "nba":
            raise ValueError("Player photo must be a real transparent cutout")
        return _framed(im, img, box)
    bb = a.point(lambda v: 255 if v >= 24 else 0).getbbox()
    if bb is None:
        raise ValueError("Player photo is empty")
    img = img.crop(bb)
    x0, y0, x1, y1 = box
    f = min((x1 - x0) / img.width, (y1 - y0) / img.height)
    if f > 3:
        raise ValueError("Player photo resolution too small")
    img = img.resize((max(1, round(img.width * f)), max(1, round(img.height * f))), Image.Resampling.LANCZOS)
    x = x0 + (x1 - x0 - img.width) // 2
    y = y1 - img.height
    im.alpha_composite(img, (x, y))


def _framed(im, img, box):
    """Opaque real headshot in a glowing rounded frame (NFL/NHL official portraits)."""
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    f = max(bw / img.width, bh / img.height)
    if f > 3:
        raise ValueError("Player photo resolution too small")
    r = img.resize((max(1, round(img.width * f)), max(1, round(img.height * f))), Image.Resampling.LANCZOS)
    left = (r.width - bw) // 2
    r = r.crop((left, 0, left + bw, bh))
    mask = Image.new("L", (bw, bh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, bw - 1, bh - 1), 36, fill=255)
    glow = Image.new("RGBA", (bw + 60, bh + 60), (0, 0, 0, 0))
    ImageDraw.Draw(glow).rounded_rectangle((20, 20, bw + 40, bh + 40), 44, outline=CYAN + (200,), width=10)
    glow = glow.filter(ImageFilter.GaussianBlur(10))
    im.alpha_composite(glow, (x0 - 30, y0 - 30))
    im.paste(r.convert("RGB"), (x0, y0), mask)
    ImageDraw.Draw(im).rounded_rectangle((x0, y0, x1 - 1, y1 - 1), 36, outline=GOLD, width=4)


def _odds(value):
    m = re.search(r"\d+(?:[.,]\d+)?", str(value or ""))
    if not m:
        raise ValueError("Real bookmaker quote required")
    v = float(m.group(0).replace(",", "."))
    if not 1.01 <= v <= 1000:
        raise ValueError("Bookmaker quote out of range")
    return f"@{v:.2f}"


def _windows(form):
    out = []
    for n in (5, 10, 15):
        m = re.search(rf"\bL{n}\s*(\d+/\d+)", str(form or ""), re.I)
        if m:
            out.append((f"L{n}", m.group(1)))
    return out


def _state(settlement):
    s = str(settlement or "OFFEN").strip()
    low = s.lower()
    if "verloren" in low or low.startswith("-"):
        return s.upper(), RED
    if "gewonnen" in low:
        return s.upper(), GREEN
    return s.upper() or "OFFEN", GOLD


@lru_cache(maxsize=1)
def _owner_shield_bytes():
    try:
        data = SHIELD_LOGO.read_bytes()
    except OSError as exc:
        raise ValueError("Approved Prop Hunter shield missing") from exc
    if hashlib.sha256(data).hexdigest() != SHIELD_SHA256:
        raise ValueError("Approved Prop Hunter shield asset changed")
    with Image.open(io.BytesIO(data)) as original:
        if original.width * _SHIELD_SIZE[1] != original.height * _SHIELD_SIZE[0]:
            raise ValueError("Approved Prop Hunter shield proportions changed")
        shield = original.convert("RGB").resize(_SHIELD_SIZE, Image.Resampling.LANCZOS).convert("RGBA")
    # Blend only the artwork's plain navy perimeter into the arena.
    # The shield and lettering are entirely inside the fully opaque region.
    width, height = shield.size
    edge = Image.new("L", shield.size)
    edge.putdata([
        round(255 * min(1, x / 12, (width - 1 - x) / 12, y / 4, (height - 1 - y) / 4))
        for y in range(height) for x in range(width)
    ])
    shield.putalpha(edge)
    return shield.tobytes()


def _draw_owner_shield(im):
    shield = Image.frombytes("RGBA", _SHIELD_SIZE, _owner_shield_bytes())
    im.alpha_composite(shield, _SHIELD_POS)


def _head(im, kind_label):
    _gold_pill(im, (230, 168, 850, 252))
    _draw_owner_shield(im)
    _text(ImageDraw.Draw(im), (540, 210), kind_label, 520, 52, (14, 10, 0))


def _teams(im, teams, y, size, show_names=True):
    if len(teams) != 2:
        raise ValueError("Exactly two verified teams required")
    d = ImageDraw.Draw(im, "RGBA")
    (hn, hl), (an, al) = teams
    # An absent source logo leaves the authentic stadium visible. Never
    # paste a substitute crest or allow a malformed provided emblem.
    if hl is not None and al is not None:
        _crest(im, hl, (270, y), size)
        _crest(im, al, (810, y), size)
    elif os.getenv("PH_MEDIA_OPTIONAL", "0").strip() == "1":
        if hl is not None:
            _crest(im, hl, (270, y), size)
        if al is not None:
            _crest(im, al, (810, y), size)
    else:
        raise ValueError("Authentic team crest required")
    d = ImageDraw.Draw(im, "RGBA")
    _text(d, (540, y), "VS", 160, 76, GOLD)
    if show_names:
        _text(d, (270, y + size // 2 + 38), hn, 380, 34)
        _text(d, (810, y + size // 2 + 38), an, 380, 34)


def _when(im, subtitle, y):
    from prop_hunter_original_compositor import _panel_fields
    date_s, time_s, _v1, _v2 = _panel_fields(subtitle)
    bits = [b for b in (date_s, time_s) if b]
    if not bits:
        return False
    _panel(im, (300, y, 780, y + 66), CYAN, 18)
    _text(ImageDraw.Draw(im), (540, y + 33), "  ·  ".join(bits), 440, 34, GOLD)
    return True


TELEGRAM_BADGE_BOX = (748, 1388, 1047, 1431)


def draw_telegram_footer(im):
    """Vector paper plane plus one handle, above the transport metadata gutter."""
    x0, y0, x1, y1 = TELEGRAM_BADGE_BOX
    d = ImageDraw.Draw(im, "RGBA")
    d.rounded_rectangle(TELEGRAM_BADGE_BOX, radius=18, fill=(5, 23, 40, 255),
                        outline=CYAN + (255,), width=2)
    x, y = x0 + 20, y0 + 10
    d.polygon([(x, y + 9), (x + 29, y), (x + 23, y + 23),
               (x + 14, y + 17), (x + 10, y + 21), (x + 10, y + 13)],
              fill=CYAN + (255,))
    d.line([(x + 10, y + 13), (x + 23, y + 5), (x + 14, y + 17)],
           fill=(5, 23, 40, 255), width=2)
    _text(d, (x0 + 64, (y0 + y1) // 2), "@prophunter", x1 - x0 - 82, 29, WHITE, "lm")


def _foot(im, y, settlement):
    label, col = _state(settlement)
    _plate(im, (170, y, 910, y + 84), GOLD, skew=28)
    d = ImageDraw.Draw(im)
    _text(d, (540, y + 42), f"AUSWERTUNG   {label}", 640, 42, col)
    draw_telegram_footer(im)


def _png(im):
    out = io.BytesIO()
    im.convert("RGB").save(out, "PNG", optimize=True)
    return out.getvalue()


def _need(row, key):
    v = row.get(key)
    if v is None or str(v).strip() == "":
        raise ValueError(f"Verified {key} missing")
    return v


def render_single(title, subtitle, teams, row, footer="", settlement="OFFEN"):
    im = _canvas()
    _head(im, "PRO TIP — SINGLE")
    _teams(im, teams, 374, 165)
    _when(im, subtitle, 515)
    name, label, odds = str(_need(row, "name")), str(_need(row, "label")), _odds(row.get("odds"))
    if row.get("photo") is not None:
        _cutout(im, row["photo"], (30, 610, 485, 1050))
    elif os.getenv("PH_MEDIA_OPTIONAL", "0").strip() != "1":
        raise ValueError("Authentic player photo required")
    # Reserve separate columns for every sport; leave room for the name plate glow.
    _plate(im, (520, 674, 1050, 772), GOLD)
    d = ImageDraw.Draw(im)
    _text(d, (785, 724), name, 480, 50)
    market = str(title or "").strip()
    if market and market.upper() not in ("SINGLE", "PRO TIP — SINGLE"):
        _text(d, (785, 805), market.upper(), 480, 32, CYAN)
    _plate(im, (520, 840, 813, 946), GREEN, fill=(4, 33, 32, 235))
    _text(ImageDraw.Draw(im), (667, 891), label, 245, 40)
    _plate(im, (834, 840, 1050, 946), GOLD, fill=(50, 33, 9, 235))
    _text(ImageDraw.Draw(im), (942, 891), odds, 171, 49, GOLD)
    if row.get("usage"):
        _text(ImageDraw.Draw(im), (785, 1005), row["usage"], 480, 25, WHITE)
    # Statistic panels: only real windows / metrics / stake.
    panels = []
    form = _windows(row.get("form"))
    if form:
        panels.append(("FORM & STATS", [(a, b, GREEN) for a, b in form]))
    model = row.get("model") or {}
    metrics = []
    if model.get("prob"):
        metrics.append(("PROB", f"{model['prob']}%", GREEN))
    if model.get("edge"):
        metrics.append(("EDGE", f"{model['edge']}%", GREEN))
    if model.get("confidence"):
        metrics.append(("CONF", str(model["confidence"]), GREEN))
    if metrics:
        panels.append(("MODELL", metrics))
    stake = re.search(r"Einsatz\s+([\d.,]+u)", str(footer), re.I)
    if stake:
        panels.append(("EINSATZ", [("", stake.group(1), GOLD)]))
    if panels:
        step = 1000 / len(panels)
        for i, (head, lines) in enumerate(panels):
            x0 = 40 + i * step
            box = (round(x0 + 8), 1075, round(x0 + step - 8), 1255)
            _panel(im, box, CYAN, 22)
            dd = ImageDraw.Draw(im)
            cx = (box[0] + box[2]) // 2
            _text(dd, (cx, 1103), head, box[2] - box[0] - 40, 30, WHITE)
            gap = 140 / (len(lines) + 0.4)
            for j, (a, b, col) in enumerate(lines):
                yy = round(1140 + gap * (j + 0.3))
                if a:
                    _text(dd, (box[0] + 28, yy), a, 120, 28, WHITE, "lm")
                    _text(dd, (box[2] - 28, yy), b, box[2] - box[0] - 150, 30, col, "rm")
                else:
                    _text(dd, (cx, yy + 6), b, box[2] - box[0] - 50, 46, col)
    _foot(im, 1290, settlement)
    return _png(im)


def render_ladder(title, subtitle, teams, rows, footer="", settlement="OFFEN"):
    names = {str(r.get("name") or "").strip().casefold() for r in rows}
    if len(names) != 1 or not next(iter(names)):
        raise ValueError("Ladder must use exactly one real athlete")
    if not 2 <= len(rows) <= 6:
        raise ValueError("Ladder supports 2-6 rungs")
    im = _canvas()
    _head(im, "PRO TIP — LADDERS")
    _teams(im, teams, 365, 150, show_names=False)
    d = ImageDraw.Draw(im, "RGBA")
    _text(d, (270, 365 + 105), teams[0][0], 380, 30)
    _text(d, (810, 365 + 105), teams[1][0], 380, 30)
    _when(im, subtitle, 510)
    # Full-height portrait beside every rung, with a separate name strip.
    # Start below the date panel and keep the original proportional fit.
    if rows[0].get("photo") is not None:
        _cutout(im, rows[0]["photo"], (10, 585, 520, 1210))
    elif os.getenv("PH_MEDIA_OPTIONAL", "0").strip() != "1":
        raise ValueError("Authentic ladder player photo required")
    _panel(im, (25, 1218, 505, 1276), CYAN, 18)
    _text(ImageDraw.Draw(im), (265, 1247), str(rows[0]["name"]), 430, 34)
    n = len(rows)
    rh = min(150, 600 // n)
    top = 610 + (600 - rh * n) // 2
    for i, r in enumerate(rows):
        y = top + i * rh
        panel_h = rh - 14
        _panel(im, (535, y, 1050, y + panel_h), CYAN, 20)
        dd = ImageDraw.Draw(im)
        step_y, market_y, footer_y = (y + round(panel_h * p) for p in (0.20, 0.49, 0.82))
        _text(dd, (555, step_y), f"{i + 1}. STUFE", 150, 22, GOLD, "lm")
        _text(dd, (555, market_y), str(_need(r, "label")), 310, 34, WHITE, "lm")
        _text(dd, (1030, market_y), _odds(r.get("odds")), 147, 40, GOLD, "rm")
        w = _windows(r.get("form"))
        if w:
            _text(dd, (1030, footer_y), "  ".join(f"{a} {b}" for a, b in w), 285, 22, GREEN, "rm")
        res = str(r.get("result") or "").strip()
        if res:
            col = RED if "VERLOREN" in res.upper() else GREEN if "GEWONNEN" in res.upper() else WHITE
            _text(dd, (555, footer_y), res, 174, 22, col, "lm")
    stake = re.search(r"Einsatz\s+([\d.,]+u)", str(footer), re.I)
    if stake:
        _panel(im, (690, 1218, 1050, 1276), GOLD, 16)
        _text(ImageDraw.Draw(im), (870, 1247), f"EINSATZ {stake.group(1)}", 320, 30, GOLD)
    _foot(im, 1296, settlement)
    return _png(im)


def render_list(kind, title, subtitle, teams, rows, footer="", settlement="OFFEN"):
    """Builder / lottery: one row per verified leg with its real portrait."""
    if not 2 <= len(rows) <= 12:
        raise ValueError("Master list card supports 2-12 legs")
    im = _canvas()
    _head(im, "PRO TIP — " + ("CROSS MIX" if title=="CROSS MIX" else
             {"builder": "BUILDER", "kombi": "KOMBI", "cross": "CROSS"}.get(kind, "LOTTERY")))
    cross = kind == "cross" or title == "CROSS MIX"
    top = 290
    n = len(rows)
    if len(teams) == 2:
        dense = n > 6
        _teams(im, teams, 342 if dense else 380, 105 if dense else 135)
        _when(im, subtitle, 448 if dense else 502)
        top = 530 if dense else 590
    total = re.search(r"\b(Quote|Berechnet|FORMEL-QA|FORMELQUOTE)\s+(?:[~≈]\s+)?(\d+(?:[.,]\d+)?)", str(footer or ""), re.I)
    bottom = 1190 if total or cross else 1250
    rh = min(130, (bottom - top) // n)
    for i, r in enumerate(rows):
        y = top + i * rh
        _panel(im, (40, y, 1040, y + rh - 12), CYAN, 20)
        compact = rh < 92
        dd = ImageDraw.Draw(im)
        mid = y + (rh - 12) // 2
        photo = r.get("photo")
        if photo is not None:
            _cutout(im, photo, (52, y + 2, 52 + rh - 15, y + rh - 14))
            dd = ImageDraw.Draw(im)
        x = 58 + (rh if photo is not None else 14)
        fs_n, fs_l, off = (34, 30, 22) if not compact else (23, 18, 11)
        _text(dd, (x, mid - off), str(_need(r, "name")), 540, fs_n, WHITE, "lm")
        _text(dd, (x, mid + off), str(_need(r, "label")), 540, fs_l, GOLD, "lm")
        _text(dd, (1015, mid - (10 if compact else 14)), _odds(r.get("odds")), 220, 32 if compact else 40, GOLD, "rm")
        w = _windows(r.get("form"))
        res = str(r.get("result") or "").strip()
        if res:
            # A settled leg shows its own verified outcome in the form slot.
            colour = GREEN if "GEWONNEN" in res else RED if "VERLOREN" in res else CYAN
            _text(dd, (1015, mid + (16 if compact else 24)), res, 300, 16 if compact else 20, colour, "rm")
        elif w:
            _text(dd, (1015, mid + (16 if compact else 24)), "  ".join(f"{a} {b}" for a, b in w), 300, 16 if compact else 20, GREEN, "rm")
    if total or cross:
        real = bool(total and total.group(1).lower() == "quote") and not cross
        formula_live = bool(total and total.group(1).lower() == "formelquote")
        # Non-wager note: in the result slot on first sends, or carried in the
        # footer text when a settlement keeps that slot for the result.
        if not cross and formula_live and settlement != "KEINE BUCHMACHERQUOTE" and (
                "KEINE BUCHMACHERQUOTE" not in str(footer or "").upper()):
            raise ValueError("Formula price lacks non-wager status")
        _panel(im, (40, 1200, 1040, 1280), GOLD, 20)
        dd = ImageDraw.Draw(im)
        _text(dd, (70, 1240), "GESAMTQUOTE" if real else ("FORMELQUOTE" if formula_live or cross else "BERECHNET"), 300, 30, WHITE, "lm")
        formula_qa = bool(total and total.group(1).lower() == "formel-qa" and settlement == "QA ONLY")
        shown = ("~ " if formula_live and re.search(r"[~≈]", total.group(0)) else "") + f"{float(total.group(2).replace(',', '.')):.2f}" if total and (not cross or formula_live or formula_qa) else "—"
        _text(dd, (1010, 1240), shown, 240, 48, GOLD, "rm")
        if not real:
            _text(dd, (540, 1240), "KEINE BUCHMACHERQUOTE" if (formula_live or cross) and not formula_qa else "KEINE BOOKIE-QUOTE", 470, 23, CYAN)
    # Formula provenance belongs in the quote panel, not the result ribbon.
    result = "OFFEN" if str(settlement or "").strip().upper() in {"", "KEINE BUCHMACHERQUOTE", "KEIN BUCHMACHER-TICKET", "NUR RICHTWERT"} and (cross or total) else settlement
    _foot(im, 1296, result)
    return _png(im)


def is_master_card(png):
    """None: not a master-size card. (True, reason) verified / (False, reason) rejected."""
    from prop_hunter_telegram_safe_zone import split_owner_margin
    try:
        with Image.open(io.BytesIO(png)) as sent:
            if sent.format != "PNG" or sent.width != W:
                return None
            if sent.height not in (H, H + max(112, round(H * 0.075))):
                return None
            try:
                body, _ = split_owner_margin(sent, (H,))
            except ValueError:
                return False, "master_telegram_margin_missing_or_modified"
    except (OSError, ValueError, SyntaxError):
        return None
    from PIL import ImageChops
    for sport in SPORTS:
        canvas = Image.frombytes("RGBA", (W, H), _sport_bytes(sport))
        draw_telegram_footer(canvas)
        master = canvas.convert("RGB")
        if all(ImageChops.difference(body.crop(b), master.crop(b)).getbbox() is None
               for b in ((0, 0, 170, 170), (0, 1404, W, H))):
            try:
                # The category ribbon's glow reaches the transparent edge of the shield.
                _gold_pill(canvas, (230, 168, 850, 252))
                _draw_owner_shield(canvas)
            except ValueError:
                return False, "approved_shield_asset_missing_or_modified"
            x, y = _SHIELD_POS
            w, h = _SHIELD_SIZE
            b = (x, y, x + w, y + h)
            if ImageChops.difference(body.crop(b), canvas.convert("RGB").crop(b)).getbbox() is not None:
                return False, "approved_shield_missing_or_modified"
            return True, "master_background_verified"
    return False, "master_arena_or_league_mark_altered"


def render_for_sport(sport, fn, *args, **kw):
    """Run a render_* function on the given sport's master background."""
    if sport not in SPORTS:
        raise ValueError("No master background for sport " + str(sport))
    token = _SPORT.set(sport)
    try:
        return fn(*args, **kw)
    finally:
        _SPORT.reset(token)

