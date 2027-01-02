"""Render approved NHL F cards using the exact fixture teams and official assets."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from functools import lru_cache
import math
import re

from prop_hunter_asset_identity import normalized_team
from prop_hunter_nhl_offline_assets import (
    GROUPS, localized, name_key, resolve_legs, resolve_single, team_code,
)
from prop_hunter_nhl_offline_layout import render

API = "https://api-web.nhle.com/v1"

# Exact, league-scoped source labels seen in DraftKings/BetRivers.
# The code still has to exist in NHL standings and the ordered pair and kickoff
# must still match exactly one official schedule row.
_NHL_SOURCE_ALIASES = {
    "ny rangers": "NYR", "ny islanders": "NYI", "det red wings": "DET",
    "car hurricanes": "CAR", "phi flyers": "PHI", "cgy flames": "CGY",
    "sj sharks": "SJS", "la kings": "LAK",
}


@lru_cache(maxsize=32)
def _official_crest(code, league):
    import cairosvg
    import requests

    url = f"https://assets.nhle.com/logos/nhl/svg/{code}_light.svg"
    response = requests.get(url, timeout=8, allow_redirects=False)
    if response.status_code != 200 or len(response.content) > 256_000:
        raise ValueError("Official NHL crest unavailable")
    return cairosvg.svg2png(bytestring=response.content, output_width=192, output_height=192)


@lru_cache(maxsize=4)
def _teams(day, get_json):
    data = get_json(f"{API}/standings/now")
    if not data or not data.get("standings"):
        raise ValueError("Official NHL team list unavailable")
    return {team_code(localized(row["teamAbbrev"])): localized(row["teamName"])
            for row in data["standings"]}


@lru_cache(maxsize=96)
def _roster(code, day, get_json):
    data = get_json(f"{API}/roster/{code}/current")
    if not data or not any(data.get(group) for group in GROUPS):
        raise ValueError("Official NHL roster unavailable")
    return data


@lru_cache(maxsize=16)
def _schedule(day, get_json):
    data = get_json(f"{API}/schedule/{day}")
    if not data or not data.get("gameWeek"):
        raise ValueError("Official NHL schedule unavailable")
    return [game for item in data["gameWeek"] for game in item.get("games", [])]


def _official_game(away, home, value, get_json):
    when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if when.tzinfo is None:
        raise ValueError("NHL kickoff needs a timezone")
    # Games starting after midnight UTC are often on the preceding NHL slate.
    day = when.astimezone(ZoneInfo("America/New_York")).date()
    def matches(slate):
        return [
            game for game in _schedule(slate, get_json)
            if (game.get("awayTeam") or {}).get("abbrev") == away
            and (game.get("homeTeam") or {}).get("abbrev") == home
            and game.get("startTimeUTC")
            and datetime.fromisoformat(game["startTimeUTC"].replace("Z", "+00:00")) == when
        ]
    matching = matches(day)
    # Some date-scoped feeds include the game only in the preceding slate.
    # Never relax exact team or timestamp matching to recover it.
    if not matching:
        matching = matches(day - timedelta(days=1))
    if len(matching) != 1:
        raise ValueError("NHL kickoff differs from the official schedule")
    return when, localized(matching[0].get("venue"))


def _fixture_team_code(name, teams, aliases):
    raw = str(name or "").strip()
    # The source is already verified NHL. Exact official abbreviations
    # and full names take precedence over the cross-sport alias table.
    code = raw.upper() if raw.upper() in teams else aliases.get(name_key(raw))
    if code is None:
        exact = _NHL_SOURCE_ALIASES.get(" ".join(raw.casefold().split()))
        if exact in teams:
            code = exact
    if code is None:
        canonical, reason = normalized_team(raw, "nhl")
        key = str(canonical or "").upper()
        code = key if key in teams else aliases.get(name_key(canonical))
    if code is None:
        label = " ".join(raw.casefold().split())
        if not label or label in {"unknown", "n/a", "tbd", "home", "away", "team 1", "team 2"}:
            raise ValueError("NHL_TEAM_IDENTITY_BLOCKED reason=placeholder")
        if reason.startswith("team_league_conflict:"):
            raise ValueError("NHL_TEAM_IDENTITY_BLOCKED reason=wrong_league")
        raise ValueError("NHL_TEAM_IDENTITY_BLOCKED reason=noncanonical")
    return code


def verified_snapshot_fixtures(rows, get_json):
    """Keep exact NHL receipts before consensus or best-price selection.

    Leave other leagues untouched. Never correct an odds receipt's kickoff
    from a probable team match. Cache both decisions per fixture per batch.
    """
    out, rejected, decisions = [], 0, {}
    day = datetime.now(timezone.utc).date()
    teams = aliases = None
    for row in rows:
        if str(row.get("sport") or row.get("league") or "").strip().upper() != "NHL":
            out.append(row)
            continue
        away, home, kickoff = (str(row.get(k) or "").strip() for k in
                              ("away_team", "home_team", "commence_time"))
        key = away, home, kickoff
        if teams is None:
            try:
                teams = _teams(day, get_json)
            except (ValueError, KeyError, TypeError):
                teams = {}
            aliases = {name_key(name): code for code, name in teams.items()}
        if key not in decisions:
            decisions[key] = False
            if teams and kickoff:
                try:
                    a = _fixture_team_code(away, teams, aliases)
                    h = _fixture_team_code(home, teams, aliases)
                    if a != h:
                        _official_game(a, h, kickoff, get_json)
                        decisions[key] = True
                except (ValueError, TypeError, KeyError, OverflowError):
                    pass
        if decisions[key]:
            out.append(row)
        else:
            rejected += 1
    return out, rejected


def verified_live_fixtures(props, get_json):
    """Apply the same exact schedule gate to direct source props before merge.

    Preserve original objects and prices; use the ordered source matchup as
    the renderer does. No official-time substitution or inferred game ID.
    """
    rows = []
    for index, prop in enumerate(props):
        sport = str(getattr(prop, "sport", "") or "").upper()
        if sport != "NHL":
            rows.append({"sport": sport, "_index": index})
            continue
        game = str(getattr(prop, "game", "") or "")
        parts = game.split(" @ ")
        away, home = parts if len(parts) == 2 else ("", "")
        value = getattr(prop, "commence_time", None)
        rows.append({"sport": sport, "_index": index, "away_team": away,
                     "home_team": home, "commence_time": value})
    verified, rejected = verified_snapshot_fixtures(rows, get_json)
    return [props[row["_index"]] for row in verified], rejected


def _legacy_render_nhl_pick(pick, details, cards, *, formula_quote=None, draw=None):
    import cairosvg

    features = pick.features or {}
    scope = getattr(pick, "combo_scope", None) or features.get("combo_scope")
    kind = str(pick.type).lower()
    if kind in {"single", "longshot"}:
        kind = "single"
    elif kind in {"big", "super", "lottery"}:
        kind = "lottery"
    elif kind == "cross" or scope == "cross_game":
        kind = "cross"
    elif kind in {"betbuilder", "builder"}:
        kind = "builder"
    elif kind in {"kombi2", "kombi3", "combo", "kombi"}:
        kind = "kombi"
    elif kind != "ladder":
        raise ValueError("Unsupported NHL card type")
    day = datetime.now(timezone.utc).date()
    teams = _teams(day, cards._get_json)
    aliases = {name_key(name): code for code, name in teams.items()}

    def code_for(name):
        return _fixture_team_code(name, teams, aliases)

    if kind == "single":
        data = pick.model_dump() if callable(getattr(pick, "model_dump", None)) else vars(pick)
        details = [data]
    if not details:
        raise ValueError("Missing NHL card rows")
    if len(details) > (6 if kind == "ladder" else 12):
        raise ValueError("Unsupported NHL card row count")
    rosters, legs, rows = {}, [], []
    for detail in details:
        game = detail.get("game") or (pick.game if kind in {"single", "builder", "ladder"} else "")
        parts = re.split(r"\s+@\s+", str(game or "").strip(), maxsplit=1)
        if len(parts) != 2:
            raise ValueError("NHL fixture needs explicit away and home teams")
        away, home = map(code_for, parts)
        if away == home:
            raise ValueError("Duplicate NHL fixture team")
        same_fixture = kind in {"single", "ladder", "builder"}
        kickoff = detail.get("commence_time")
        if not kickoff and same_fixture:
            kickoff = getattr(pick, "commence_time", None) or features.get("commence_time")
        when, venue = _official_game(away, home, kickoff, cards._get_json)
        local = when.astimezone(ZoneInfo("Europe/Zurich"))
        event = " · ".join(filter(None, (local.strftime("%d.%m.%Y %H:%M CH"), venue)))
        player = detail.get("player") or (pick.player if kind == "ladder" else "")
        if not player:
            raise ValueError("Missing NHL athlete identity")
        for code in (away, home):
            if code not in rosters:
                rosters[code] = _roster(code, day, cards._get_json)
        matches = [
            code for code in (away, home)
            if any(name_key(f"{localized(row.get('firstName'))} {localized(row.get('lastName'))}") == name_key(player)
                   for group in GROUPS for row in rosters[code].get(group) or [])
        ]
        if len(matches) != 1:
            raise ValueError("Player is not unique across the two NHL rosters")
        detail_features = detail.get("features") or {}
        claim = detail.get("team") or detail_features.get("player_team")
        if not claim and kind == "ladder":
            claim = getattr(pick, "team", None)
        if claim and code_for(claim) != matches[0]:
            raise ValueError("Player team contradicts official NHL roster")
        legs.append(dict(player=player, home=home, away=away, player_team=matches[0]))
        result = cards._result_text(detail)
        form = " · ".join(filter(None, (cards._form_text(detail_features), result)))
        rows.append(dict(player=player, match=f"{teams[away]} @ {teams[home]}",
                         market=cards._label(detail), event=event, form=form, odds=detail.get("odds"),
                         odds_observed=(kind == "ladder" or detail.get("odds_observed") is True
                                        or detail_features.get("odds_observed") is True)))
    loaders = dict(rosters=rosters, load_photo=cards._get_image, load_logo=_official_crest)
    assets = resolve_single(**legs[0], **loaders) if kind == "single" else resolve_legs(kind, legs, **loaders)
    price = ""
    if kind != "ladder":
        quote = float(formula_quote if formula_quote is not None else pick.odds)
        if not math.isfinite(quote) or quote <= 1:
            raise ValueError("Invalid NHL quote")
        price = f"{quote:.2f}"
    result = getattr(pick, "settlement_summary", None) or cards._result_text(vars(pick)) or "OFFEN"
    form = features.get("recent_form") or {}
    def hits(window):
        row = form.get(window) or {}
        if window == "l5" and not (type(row.get("n")) is int and row["n"] == 5
                                     and type(row.get("hits")) is int and 0 <= row["hits"] <= 5):
            return ""
        return f"{row['hits']}/{row['n']}" if row.get("n") and row.get("hits") is not None else ""
    return cairosvg.svg2png(bytestring=(draw or render)(
        kind, rows, player=pick.player, price=price, assets=assets,
        l5=hits("l5"), l10=hits("l10"), l15=hits("l15"), result=result,
        production=True, calculated=formula_quote is not None,
    ).encode())


def render_nhl_pick(pick, details, cards, *, formula_quote=None):
    """Strict legacy validation/data path first; final drawing on the shared master."""
    import prop_hunter_master_sports as S
    if not S.enabled():
        return _legacy_render_nhl_pick(pick, details, cards, formula_quote=formula_quote)
    captured = {}

    def grab(kind, rows, **kw):
        captured.update(kind=kind, rows=rows, **kw)
        return "<svg xmlns='http://www.w3.org/2000/svg' width='1' height='1'/>"

    # Keep capture local to this render. Swapping the module renderer can
    # leak another player's data when several NHL cards render concurrently.
    _legacy_render_nhl_pick(pick, details, cards, formula_quote=formula_quote, draw=grab)
    kind, rows = captured["kind"], captured["rows"]
    first = re.split(r"\s+@\s+", rows[0]["match"], maxsplit=1)
    names = (first[0], first[1]) if len(first) == 2 else ("", "")
    mk = {"kombi": "kombi", "cross": "cross", "lottery": "lottery", "builder": "builder",
          "single": "single", "ladder": "ladder"}[kind]
    when = getattr(pick, "commence_time", None) or (pick.features or {}).get("commence_time")
    subtitle = S.subtitle_from(when)
    if not subtitle:
        m = re.search(r"(\d{2})\.(\d{2})\.(\d{4}) (\d{2}:\d{2})", rows[0].get("event", ""))
        if m:
            import datetime as _d
            dt = _d.date(int(m[3]), int(m[2]), int(m[1]))
            subtitle = f"{S._WD[dt.weekday()]} {m[1]}.{m[2]}.{m[3]} · {m[4]}"
    return S.nhl(mk, rows, captured["assets"], captured["price"], captured["calculated"],
                 captured["result"], captured["l10"], captured["l15"], names, subtitle,
                 stake=getattr(pick, "stake", None), l5=captured["l5"])
