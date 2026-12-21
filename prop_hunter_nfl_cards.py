"""NFL card renderer using the stadium and team artwork in the offline master."""
import base64
import json
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

TEAMS = dict(zip(
    "ari atl bal buf car chi cin cle dal den det gb hou ind jax kc lac lar lv mia min ne no nyg nyj phi pit sea sf tb ten wsh".split(),
    "Cardinals Falcons Ravens Bills Panthers Bears Bengals Browns Cowboys Broncos Lions Packers Texans Colts Jaguars Chiefs Chargers Rams Raiders Dolphins Vikings Patriots Saints Giants Jets Eagles Steelers Seahawks 49ers Buccaneers Titans Commanders".split(),
))
MASTER = Path(__file__).parent / "card_templates/nfl/PROP_HUNTER_NFL_Vorlagen.html"


@lru_cache(maxsize=1)
def artwork():
    data = json.loads(re.search(r"const assets=(.*);", MASTER.read_text(encoding="utf-8"))[1])
    return {
        key: Image.open(BytesIO(base64.b64decode(data[key].split(",", 1)[1]))).convert("RGBA")
        for key in (*TEAMS, "stadium", "shield")
    }


def fixture(value):
    parts = re.split(r"\s+(?:vs\.?|@|at)\s+", str(value or "").strip(), flags=re.I)
    if len(parts) != 2:
        raise ValueError("NFL fixture requires two teams")
    codes = []
    for part in parts:
        name = part.lower()
        code = next((code for code, nick in TEAMS.items()
                     if name == code or name.split()[-1:] == [nick.lower()]), None)
        if not code or code in codes:
            raise ValueError("Unknown or duplicate NFL team")
        codes.append(code)
    return tuple(codes)


@lru_cache(maxsize=64)
def _roster(code, day, get_json):
    url = f"https://site.api.espn.com/apis/site/v2/sports/football/nfl/teams/{code}/roster"
    data = get_json(url)
    team = (data or {}).get("team") or {}
    if str(team.get("name") or "").casefold() != TEAMS[code].casefold() or not data.get("athletes"):
        raise ValueError("Official NFL roster unavailable")
    return [row for group in data["athletes"] for row in group.get("items", [])]


def _fixture_portrait(player, teams, cards):
    day = datetime.now(timezone.utc).date()
    name = cards._norm(player)
    matches = {
        (code, str(row.get("id") or ""))
        for code in teams for row in _roster(code, day, cards._get_json)
        if name in {cards._norm(row.get("fullName")), cards._norm(row.get("displayName"))}
    }
    if len(matches) != 1:
        raise ValueError("NFL athlete is not unique across the two fixture rosters")
    (_, player_id), = matches
    if not player_id.isdigit():
        raise ValueError("NFL athlete is not unique across the two fixture rosters")
    portrait = cards._get_image(f"https://a.espncdn.com/i/headshots/nfl/players/full/{player_id}.png")
    if portrait is None:
        raise ValueError("Verified NFL cutout unavailable")
    min_alpha, max_alpha = portrait.convert("RGBA").getchannel("A").getextrema()
    if min_alpha != 0 or max_alpha == 0:
        raise ValueError("Invalid NFL cutout transparency")
    return portrait


def _legacy_render_nfl_pick(pick, details, cards, *, formula_quote=None):
    kind = str(pick.type).lower()
    features = pick.features or {}
    title = {
        "single": "SINGLE", "longshot": "SINGLE", "ladder": "LADDER",
        "big": "LOTTERY", "super": "LOTTERY", "lottery": "LOTTERY",
    }.get(kind, "CROSS" if kind == "cross" or (getattr(pick, "combo_scope", None) or features.get("combo_scope")) == "cross_game" else "BUILDER")
    player = str(getattr(pick, "player", "") or "").strip()
    assets = artwork()
    image = Image.new("RGBA", (900, 1125), "#041021")
    stadium = assets["stadium"].crop((0, 445, 900, 875))
    image.paste(stadium.resize((900, 475), Image.Resampling.LANCZOS), (0, 145))
    draw = ImageDraw.Draw(image)
    white, ice, violet, navy = "#f6f9ff", "#9eeaff", "#b45bff", "#041021"

    def text(value, position, size, width=810, color=white, anchor="mm"):
        while size > 10:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", size)
            if font.getlength(value) <= width:
                break
            size -= 1
        draw.text(position, value, font=font, fill=color, anchor=anchor)

    def paste(key, center, limit):
        asset = assets[key].copy()
        asset.thumbnail(limit, Image.Resampling.LANCZOS)
        image.alpha_composite(asset, (center[0] - asset.width // 2, center[1] - asset.height // 2))

    def logos(teams, x, y, gap, size):
        paste(teams[0], (x-gap, y), (size, size))
        paste(teams[1], (x+gap, y), (size, size))
        if size >= 100:
            for code, center in zip(teams, (x-gap, x+gap)):
                text(TEAMS[code].upper(), (center, y+size//2+13), 21, 165, color=ice)

    def rule(y):
        draw.line((45, y, 855, y), fill=violet, width=2)

    def model(obj):
        values = cards._display_model_evidence(obj)
        edge = values["edge"]
        conf = values["confidence"]
        return "   ·   ".join(filter(None, (
            f"EDGE {edge.rstrip('%')}%" if edge else "",
            f"CONF {conf}" if conf else "",
        )))

    draw.rectangle((0, 0, 900, 145), fill=navy)
    wordmark_font = ImageFont.truetype("DejaVuSansCondensed-BoldOblique.ttf", 62)
    first_width = wordmark_font.getlength("PROP")
    gap = wordmark_font.getlength(" ")
    total_width = first_width + gap + wordmark_font.getlength("HUNTER")
    start = (900 - total_width) / 2
    draw.text((start, 43), "PROP", font=wordmark_font, fill=white, anchor="lm")
    draw.text((start + first_width + gap, 43), "HUNTER",
              font=wordmark_font, fill=ice, anchor="lm")
    paste("shield", (450, 109), (54, 66))
    text(title, (450, 173), 32)
    if title in {"SINGLE", "LADDER"}:
        teams = fixture(pick.game)
        if not player or any(d.get("player") and cards._norm(d["player"]) != cards._norm(player) for d in details):
            raise ValueError("NFL player identity missing or inconsistent")
        if os.getenv("PH_OWNER_APPROVED_ALL_SPORTS") == "1":
            portrait = _fixture_portrait(player, teams, cards)
        else:
            portrait = cards.player_photo(player, ("football", "nfl"))
        if portrait is not None:
            portrait = portrait.convert("RGBA")
            portrait.thumbnail((525, 425), Image.Resampling.LANCZOS)
            image.alpha_composite(portrait, ((900-portrait.width)//2, 620-portrait.height))
        logos(teams, 450, 407, 325, 135)
        draw.rectangle((0, 620, 900, 1125), fill=navy)
        text(player.upper(), (450, 665), 67)
        rule(708)
        market = str(getattr(pick, "market", "") or (details[0].get("market") if details else ""))
        if title == "SINGLE":
            text(f"PROP · {market.replace('_', ' ').upper()}", (450, 748), 35)
            draw.rectangle((200, 789, 700, 866), fill="#512198")
            label = f"{getattr(pick, 'direction', '')} {getattr(pick, 'point', '')}"
            text(label.strip().upper(), (450, 827), 46, width=470)
            text(f"QUOTE {float(pick.odds):.2f}", (450, 907), 36)
            text(model(pick), (450, 960), 27, color=ice)
            text(cards._form_text(features), (450, 1010), 27, color=ice)
            text(cards._result_text(vars(pick)), (450, 1060), 24)
        else:
            if not 2 <= len(details) <= 6:
                raise ValueError("NFL ladder requires two to six rungs")
            pitch = min(96, 352 // len(details))
            for i, leg in enumerate(details):
                y = 728 + i*pitch
                text(cards._label(leg).upper(), (52, y+16), 27, 575, anchor="lm")
                text(f"{float(leg['odds']):.2f}", (840, y+16), 29, color=ice, anchor="rm")
                stats = "   ·   ".join(filter(None, (cards._ladder_exact_form(leg), model(leg), cards._result_text(leg))))
                text(stats, (52, y+round(.60*pitch)), min(24, pitch//3), 790, color=ice, anchor="lm")
                rule(y+round(.83*pitch))
    else:
        if not 2 <= len(details) <= 12 or not all(str(d.get("player") or "").strip() for d in details):
            raise ValueError("NFL combo requires two to twelve named legs")
        games = [fixture(d.get("game") or d.get("match") or (pick.game if title == "BUILDER" else "")) for d in details]
        distinct = {frozenset(game) for game in games}
        if (title == "BUILDER" and (len(distinct) != 1 or frozenset(fixture(pick.game)) not in distinct)) or (title == "CROSS" and len(distinct) < 2):
            raise ValueError("NFL combo scope conflicts with its fixtures")
        if title == "BUILDER":
            logos(games[0], 450, 243, 113, 100)
            text("VS", (450, 243), 30)
        draw.rectangle((0, 323, 900, 1125), fill=navy)
        row_height = min(135, 600 // len(details))
        for i, (leg, game) in enumerate(zip(details, games)):
            y = 333+i*row_height
            rule(y)
            if title != "BUILDER":
                logos(game, 90, y+round(.32*row_height), min(26, row_height//3), 45)
                text(" vs ".join(TEAMS[code].upper() for code in game),
                     (90, y+round(.76*row_height)), 15, 120, color=ice)
            x = 55 if title == "BUILDER" else 151
            text(str(leg.get("player") or "").upper(), (x, y+round(.20*row_height)), min(30, row_height//3), 840-x, anchor="lm")
            text(cards._label(leg), (x, y+round(.50*row_height)), min(24, row_height//3), 840-x, anchor="lm")
            evidence = "   ·   ".join(filter(None, (cards._form_text(leg.get("features") or {}), cards._result_text(leg))))
            text(evidence, (x, y+round(.81*row_height)), min(21, row_height//3), 840-x, color=ice, anchor="lm")
        rule(333+row_height*len(details))
        if formula_quote is None:
            text(f"GESAMTQUOTE {float(pick.odds):.2f}", (450, 980), 49)
            text(model(pick), (450, 1040), 28, color=ice)
        else:
            prefix = "≈ " if title == "BUILDER" else ""
            text(f"FORMELQUOTE {prefix}{formula_quote:.2f}", (450, 980), 41)
            text("KEINE BUCHMACHERQUOTE", (450, 1040), 25, color=ice)
    text("@prophunter", (450, 1103), 20, color=ice)
    output = BytesIO()
    image.convert("RGB").save(output, format="PNG")
    return output.getvalue()


def render_nfl_pick(pick, details, cards, *, formula_quote=None, settlement_legs=None):
    """Validate with the strict legacy path, then draw on the shared master design."""
    legacy = _legacy_render_nfl_pick(pick, details, cards, formula_quote=formula_quote)
    import prop_hunter_master_sports as S
    if not S.enabled():
        return legacy
    kind = str(pick.type).lower()
    features = pick.features or {}
    scope = getattr(pick, "combo_scope", None) or features.get("combo_scope")
    mk = ("single" if kind in {"single", "longshot"} else "ladder" if kind == "ladder"
          else "lottery" if kind in {"big", "super", "lottery"}
          else "cross" if kind == "cross" or scope == "cross_game" else "builder")
    art = artwork()
    when = (getattr(pick, "commence_time", None) or features.get("commence_time"))
    subtitle = S.subtitle_from(when)
    result = getattr(pick, "settlement_summary", None) or cards._result_text(vars(pick)) or "OFFEN"
    player = str(getattr(pick, "player", "") or "").strip()

    def team_pair(game):
        a, b = fixture(game)
        return [(TEAMS[a], art[a]), (TEAMS[b], art[b])]

    def model(obj):
        v = cards._display_model_evidence(obj)
        out = {}
        if v.get("edge"):
            out["edge"] = str(v["edge"]).rstrip("%")
        if v.get("confidence"):
            out["confidence"] = str(v["confidence"])
        return out

    if mk in ("single", "ladder"):
        teams = fixture(pick.game)
        if os.getenv("PH_OWNER_APPROVED_ALL_SPORTS") == "1":
            portrait = _fixture_portrait(player, teams, cards)
        else:
            portrait = cards.player_photo(player, ("football", "nfl"))
        if portrait is None:
            raise ValueError("NFL real player photo required")
        market = str(getattr(pick, "market", "") or (details[0].get("market") if details else "")).replace("_", " ")
        if mk == "single":
            rows = [dict(name=player, label=f"{getattr(pick, 'direction', '')} {getattr(pick, 'point', '')}".strip().upper(),
                         odds=pick.odds, photo=portrait, form=cards._form_text(features), model=model(pick))]
        else:
            rows = [dict(name=player, label=cards._label(d), odds=d["odds"], photo=portrait,
                         form=cards._ladder_exact_form(d), result=cards._result_text(d)) for d in details]
        stake = getattr(pick, "stake", None)
        footer = f"Einsatz {float(stake):g}u" if stake else ""
        return S.render("nfl", mk, subtitle, team_pair(pick.game), rows, footer, result, title=market)
    rows = []
    portraits = {}
    for d in details:
        name = str(d.get("player") or "").strip()
        teams_for_leg = fixture(d.get("game") or d.get("match") or (pick.game if mk == "builder" else ""))
        key = (name, teams_for_leg)
        if key not in portraits:
            portraits[key] = _fixture_portrait(name, teams_for_leg, cards)
        row = dict(name=name, label=cards._label(d), odds=d["odds"],
                   photo=portraits[key], form=cards._form_text(d.get("features") or {}))
        if settlement_legs is not None:
            # Archived formula settlement: each leg shows its own verified result.
            row["result"] = cards._result_text(d) or "OFFEN"
        rows.append(row)
    teams = team_pair(pick.game) if mk == "builder" else []
    prefix = "≈ " if mk == "builder" else ""
    footer = (f"FORMELQUOTE {prefix}{formula_quote:.2f} · KEINE BUCHMACHERQUOTE"
              if formula_quote is not None else f"Quote {float(pick.odds):.2f}")
    if settlement_legs is not None:
        return S.render("nfl", mk, subtitle, teams, rows, footer, result)
    return S.render("nfl", mk, subtitle, teams, rows, footer,
                    "NUR RICHTWERT" if formula_quote is not None and mk == "builder" else
                    "KEIN BUCHMACHER-TICKET" if formula_quote is not None and mk != "cross" else result)

