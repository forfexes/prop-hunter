"""NFL / NHL Prop Hunter cards on the shared master design (see prop_hunter_master_cards).

Adapters only translate already-verified pick data into master rows; every
identity/crest/photo/quote check stays fail-closed in the renderers.
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import prop_hunter_master_cards as M

_WD = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")


def enabled():
    return os.getenv("PH_MASTER_CARDS", "1") != "0"


def subtitle_from(when):
    """'So 29.11.2026 · 02:00' from a datetime or ISO string; '' when unknown."""
    if not when:
        return ""
    try:
        if not isinstance(when, datetime):
            when = datetime.fromisoformat(str(when).replace("Z", "+00:00"))
        local = when.astimezone(ZoneInfo("Europe/Zurich"))
    except (ValueError, TypeError):
        return ""
    return f"{_WD[local.weekday()]} {local:%d.%m.%Y} · {local:%H:%M}"


def _form(*pairs):
    return " ".join(f"{k} {v}" for k, v in pairs if v)


def render(sport, kind, subtitle, teams, rows, footer="", settlement="OFFEN", title=""):
    """kind: single | ladder | list kinds (builder, kombi, cross, lottery)."""
    if kind == "single":
        return M.render_for_sport(sport, M.render_single, title, subtitle, teams, rows[0], footer, settlement)
    if kind == "ladder":
        return M.render_for_sport(sport, M.render_ladder, title, subtitle, teams, rows, footer, settlement)
    return M.render_for_sport(sport, M.render_list, kind, title, subtitle, teams, rows, footer, settlement)


def nfl(pick, details, cards, kind, teams, rows, subtitle, result, formula_quote):
    footer = (f"Berechnet {formula_quote:.2f}" if formula_quote is not None
              else ("" if kind in ("single", "ladder") else f"Quote {float(pick.odds):.2f}"))
    return render("nfl", kind, subtitle, teams, rows, footer, result or "OFFEN")


_BET = re.compile(r"^(over|under)\s+([\d.,]+)\s*(.*)$", re.I)


def _split_bet(text):
    """'Under 1.5 shots on goal' -> ('UNDER 1.5', 'SHOTS ON GOAL')."""
    m = _BET.match(str(text or "").strip())
    if not m:
        return str(text or ""), ""
    return f"{m[1].upper()} {m[2]}", m[3].upper()


def nhl(kind, rows_in, assets, price, calculated, result, l10, l15, away_home_names, subtitle, stake=None, *, l5=""):
    import io
    from PIL import Image

    def img(b):
        return Image.open(io.BytesIO(b)).convert("RGBA")

    away, home = away_home_names
    rows = []
    if kind in ("single", "ladder"):
        prefix = "" if kind == "single" else "leg_0_"
        teams = [(away, img(assets[prefix + "away"])), (home, img(assets[prefix + "home"]))]
        photo = img(assets[prefix + "player"])
        market = ""
        for r in rows_in:
            label, market = _split_bet(r["market"])
            rows.append(dict(name=r["player"], label=label if kind == "single" else r["market"], odds=r["odds"],
                             photo=photo, form=_form(("L5", l5), ("L10", l10), ("L15", l15)) if kind == "single" else r.get("form", "")))
        teams_arg = teams
    else:
        teams_arg = []
        if kind == "builder":
            teams_arg = [(away, img(assets["leg_0_away"])), (home, img(assets["leg_0_home"]))]
        for i, r in enumerate(rows_in):
            rows.append(dict(name=r["player"], label=r["market"], odds=r["odds"], form=r.get("form", ""),
                             photo=img(assets[f"leg_{i}_player"])))
    prefix = "≈ " if kind == "builder" else ""
    footer = "" if kind in ("single", "ladder") else (
        f"FORMELQUOTE {prefix}{price} · KEINE BUCHMACHERQUOTE" if calculated else f"Quote {price}")
    if calculated and kind != "cross":
        result = "NUR RICHTWERT" if kind == "builder" else "KEIN BUCHMACHER-TICKET"
    if kind in ("single", "ladder") and stake:
        footer = f"Einsatz {float(stake):g}u"
    return render("nhl", kind, subtitle, teams_arg, rows, footer, result or "OFFEN",
                  title=market if kind == "single" else "")

