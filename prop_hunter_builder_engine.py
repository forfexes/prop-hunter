#!/usr/bin/env python3
"""Real-line autonomous ladder and builder engine.

Unlike the former fallback, this engine never invents alternate lines or odds.
Ladders are built only from independently observed source rows. Builders use the
learned empirical pair factors and require positive joint EV.
"""
from __future__ import annotations

import itertools
import math
import os
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

try:
    from prop_hunter_builder_learning import market_group, pair_key
except Exception:
    def market_group(market):
        s = re.sub(r"\s+(over|under)\s+[-+]?\d+(?:\.\d+)?", "", str(market or "").lower()).strip()
        aliases = {"3-pt made":"three_pointers_made","3pm":"three_pointers_made","home run":"home_runs"}
        return aliases.get(s, s.replace(" ", "_"))
    def pair_key(a, b):
        return "|".join(sorted((str(a), str(b))))
from prop_hunter_shared_utils import safe_json_load, to_float

CORR_FILE = "prop_hunter_builder_correlations.json"


def _prob(p: Any) -> float:
    value = to_float(getattr(p, "probability", None), 0.0) or 0.0
    return max(0.01, min(0.99, value))


def _odds(p: Any) -> float:
    return to_float(getattr(p, "odds", None), 0.0) or 0.0


def _features(obj: Any) -> Dict[str, Any]:
    value = getattr(obj, "features", None)
    return value if isinstance(value, dict) else {}


def _real_price(obj: Any) -> bool:
    feats = _features(obj)
    explicit = feats.get("odds_observed")
    if explicit is not None:
        return bool(explicit)
    return str(feats.get("price_type") or "").lower() in {"bookmaker", "observed", "exchange"}


def _book(obj: Any) -> str:
    feats = _features(obj)
    return str(
        feats.get("bookmaker") or feats.get("book") or
        getattr(obj, "bookmaker", None) or ""
    ).strip().lower()


def _point(obj: Any) -> Optional[float]:
    value = getattr(obj, "point", None)
    if value is None:
        value = getattr(obj, "line", None)
    parsed = to_float(value)
    if parsed is not None:
        return parsed

    # Some books expose TD ladders as separate yes/no markets instead of a numeric
    # handicap (Anytime TD, 2+ TD, 3+ TD). Convert only those explicit thresholds
    # to settlement-equivalent half-lines; no price or missing rung is invented.
    feats = _features(obj)
    text = " ".join(str(x or "") for x in (
        getattr(obj, "market", None), getattr(obj, "selection", None),
        feats.get("selection"), feats.get("market_original"),
    )).lower()
    if "td" in text or "touchdown" in text:
        if "anytime" in text:
            return 0.5
        m = re.search(r"\b(\d+)\s*(?:\+|plus\b|or\s+more\b)", text)
        if not m:
            m = re.search(r"\b(\d+)\s*(?:tds?|touchdowns?)\b", text)
        if m:
            return max(0.5, float(m.group(1)) - 0.5)
    return None


def _direction(obj: Any) -> str:
    explicit = getattr(obj, "direction", None)
    if explicit: return str(explicit).lower()
    return "under" if "under" in str(getattr(obj, "market", "")).lower() else "over"


def _base_market(text: Any) -> str:
    s = str(text or "").lower()
    s = s.replace("+", " plus ")
    s = re.sub(r"\b(over|under|more|less|yes|no)\b", " ", s)
    s = re.sub(r"\b\d+(?:\.\d+)?\b", " ", s)
    s = re.sub(r"[^a-z0-9]+", " ", s).strip()
    # Canonicalize touchdown ladders so Anytime TD / 1+ TD / 2+ TD / 3+ TD
    # can be grouped for the same player, while pass/rush/receiving TDs remain separate.
    if re.search(r"\b(pass|passing)\b", s) and re.search(r"\b(td|tds|touchdown|touchdowns)\b", s):
        return "passing touchdowns"
    if re.search(r"\b(receiv|receiving)\w*\b", s) and re.search(r"\b(td|tds|touchdown|touchdowns)\b", s):
        return "receiving touchdowns"
    if re.search(r"\b(rush|rushing)\w*\b", s) and re.search(r"\b(td|tds|touchdown|touchdowns)\b", s):
        return "rushing touchdowns"
    if "anytime td" in s or "anytime touchdown" in s or re.search(r"\b(td|tds|touchdown|touchdowns)\b", s):
        return "touchdowns"
    return s.replace(" plus ", " ").strip()


def _player(obj: Any) -> str:
    return str(getattr(obj, "player", None) or getattr(obj, "player_name", None) or "").strip()


def _game(obj: Any) -> str:
    return str(getattr(obj, "game", None) or getattr(obj, "game_id", None) or getattr(obj, "source_event_id", None) or "").strip()


def _sport(obj: Any) -> str:
    feats = _features(obj)
    return str(
        getattr(obj, "sport", None)
        or getattr(obj, "source_sport", None)
        or getattr(obj, "league", None)
        or feats.get("sport")
        or feats.get("source_sport")
        or feats.get("league")
        or "UNKNOWN"
    ).upper()


def _is_dd_yes(obj: Any) -> bool:
    return (_direction(obj) == "yes"
            and "double double" in _base_market(getattr(obj, "market", "")).replace("_", " "))


def _is_hr(obj: Any) -> bool:
    market = _base_market(getattr(obj, "market", ""))
    return "home run" in market or bool(re.search(r"\bhr\b", market))


def _plausible_ladder_line(obj: Any) -> bool:
    """Reject feed-misaligned alternate lines before ladder construction."""
    point = _point(obj)
    if point is None or point < 0:
        return False
    market = _base_market(getattr(obj, "market", ""))
    caps = (
        (("passing yards",), 450.5),
        (("rushing yards", "receiving yards"), 200.5),
        (("receptions",), 15.5),
        (("passing touchdowns",), 5.5),
        (("rushing touchdowns", "receiving touchdowns", "touchdowns"), 3.5),
        (("shots on goal",), 12.5),
        (("goalie saves",), 60.5),
        (("home run",), 2.5),
        (("hits",), 4.5),
        (("total bases",), 10.5),
        (("rbi",), 6.5),
        (("pitcher strikeouts",), 15.5),
        (("rebounds",), 30.5),
        (("assists",), 25.5),
        (("three pointers", "threes"), 15.5),
        (("points",), 65.5),
    )
    for needles, cap in caps:
        if any(n in market for n in needles):
            return point <= cap
    return point <= 500.5


def _candidate_probability(obj: Any) -> Optional[float]:
    """Return an independently evidenced probability; bookmaker price is not a model."""
    odds = _odds(obj)
    if odds <= 1.01 or not _real_price(obj):
        return None

    feats = _features(obj)
    raw_prob = None
    from prop_hunter_form_quality import rejection
    if feats.get("recent_form") and rejection(feats, _point(obj), _direction(obj)):
        return None
    if feats.get("gamelog_model_rate") is not None:
        if rejection(feats, _point(obj), _direction(obj)):
            return None
        raw_prob = to_float(feats["gamelog_model_rate"])
    # fair_prob is deliberately excluded: it may be derived from the same market
    # price and must not be blended back into that price to manufacture EV.
    for key in (() if raw_prob is not None else (
        "calibrated_prob", "model_prob", "hit_prob",
        "proj_prob", "gamelog_fair_prob",
    )):
        value = feats.get(key)
        if value is not None:
            raw_prob = to_float(value)
            if raw_prob is not None:
                break
    if raw_prob is None:
        raw_prob = to_float(getattr(obj, "probability", None))
    if raw_prob is None or not math.isfinite(raw_prob) or not (0.0 < raw_prob < 1.0):
        return None

    sample = int(to_float(feats.get("gamelog_n") or feats.get("sample_size"), 0) or 0)
    # Do not produce builder EV from a quote-only or tiny-sample estimate.
    if sample < 6:
        return None

    return round(min(0.40 if _is_hr(obj) else 0.86, raw_prob), 4)


def _candidate_key(obj: Any) -> Tuple[str, str, str, str, str]:
    point = _point(obj)
    return (
        _player(obj).lower(),
        _base_market(getattr(obj, "market", "")),
        _direction(obj),
        f"{point:g}" if point is not None else "",
        _book(obj),
    )


_MILESTONE_MARKETS = ("point", "rebound", "assist", "three", "3 point", "3pt", "triple")


def _milestone_over_proven(prop: Any) -> bool:
    """Over milestone leg whose exact line hit >=60% of >=10 recent games (Wilson-90 >=45%)."""
    if _direction(prop) != "over" or _is_hr(prop):
        return False
    if not any(m in _base_market(getattr(prop, "market", "")) for m in _MILESTONE_MARKETS):
        return False
    feats = _features(prop)
    if str(feats.get("gamelog_l15_direction") or "over").lower() != "over":
        return False
    point = _point(prop)
    line = to_float(feats.get("gamelog_l15_line"))
    if point is None or line is None or abs(float(point) - float(line)) > 1e-9:
        return False
    hits = to_float(feats.get("gamelog_l15_hits"))
    games = to_float(feats.get("gamelog_l15_n"))
    if hits is None or games is None or games < 10 or hits < 0 or hits > games:
        return False
    return hits / games >= 0.60 and _wilson_l15_lower_bound(int(hits), int(games)) >= 0.45


def _price_contradicts_l15(prop: Any, odds: float) -> bool:
    """A price far longer than the exact-line L15 hit rate allows is a market mismatch.

    Example: Doncic Over 5.5 Points hit 15/15 but priced 2.75 (implied 36%) means the
    feed row belongs to another market (period/alt line), not a real full-game price.
    """
    if _direction(prop) != "over" or _is_hr(prop) or odds <= 1.01:
        return False
    feats = _features(prop)
    point = _point(prop)
    line = to_float(feats.get("gamelog_l15_line"))
    hits = to_float(feats.get("gamelog_l15_hits"))
    games = to_float(feats.get("gamelog_l15_n"))
    if None in (point, line, hits, games) or not games or abs(float(point) - float(line)) > 1e-9:
        return False
    return hits / games - 1.0 / odds > float(os.getenv("PH_L15_PRICE_GAP", "0.35"))


def _candidate_from_prop(prop: Any, PickCls: Any) -> Optional[Any]:
    """Create a positive-EV candidate only from a verified bookmaker row."""
    probability = _candidate_probability(prop)
    odds = _odds(prop)
    if probability is None or odds <= 1.01:
        return None
    if _price_contradicts_l15(prop, odds):
        return None

    edge = probability * odds - 1.0
    minimum_edge = 0.04 if _is_hr(prop) else 0.018
    if edge < minimum_edge:
        return None

    # Over-Odds-Cap auch fuer Builder-Legs (konsistent zum Single-Filter im Core).
    # Over braucht ein ueberdurchschnittliches Spiel und trifft bei hoher Quote
    # strukturell schlecht; ohne diesen Cap landeten Over-Legs wie Maluach Over
    # 11.5 Reb @16.0 (L15 3/15) in Buildern/Big/Ladders. HR bleibt ausgenommen
    # (bewusste Longshot-Lane). Abschaltbar via PH_OVER_ODDS_FILTER=0.
    if (os.getenv("PH_OVER_ODDS_FILTER", "1").lower() in {"1", "true", "yes", "on"}
            and not _is_hr(prop)
            and _direction(prop) == "over"):
        _over_cap = float(os.getenv("PH_OVER_ODDS_CAP", "2.0"))
        if _milestone_over_proven(prop):
            # bet365-style "X+" milestone legs (rebounds / assists / threes): a
            # higher price is allowed ONLY with line-specific L15 evidence.
            _over_cap = max(_over_cap, float(os.getenv("PH_MILESTONE_OVER_CAP", "3.5")))
        if odds >= _over_cap:
            return None

    category = "hr_risk" if _is_hr(prop) else "verified_pool"
    fraction = 0.08 if _is_hr(prop) else 0.16
    cap = 0.18 if _is_hr(prop) else 0.35
    stake = _kelly(probability, odds, fraction, cap)
    if stake <= 0:
        stake = 0.05 if _is_hr(prop) else 0.10
    if _is_hr(prop):
        stake = max(0.05, stake)

    point = _point(prop)
    direction = _direction(prop)
    market = _base_market(getattr(prop, "market", "")).title()
    if _is_dd_yes(prop):
        market = "Double Double"
    elif point is not None and not _is_hr(prop):
        market = f"{market} {direction.title()} {point:g}"
    elif _is_hr(prop):
        if point is not None and float(point) > 0.5:
            frac = abs(float(point) - math.floor(float(point)))
            market = (
                f"{int(math.floor(float(point)) + 1)}+ Home Runs"
                if abs(frac - 0.5) < 1e-9
                else f"Home Runs {direction.title()} {float(point):g}"
            )
        else:
            market = "Home Run"

    features = dict(_features(prop))
    features["formula_origin_observed"] = features.get("odds_observed") is True
    features["odds_observed"] = True
    features["price_type"] = "bookmaker"

    pick = PickCls(
        type="single",
        category=category,
        tier=1,
        player=_player(prop),
        team=getattr(prop, "team", "") or "",
        emoji=getattr(prop, "emoji", "⚾" if _is_hr(prop) else "🎯") or "🎯",
        market=market,
        direction="over" if _is_hr(prop) else direction,
        odds=round(odds, 2),
        stake=round(stake, 2),
        probability=probability,
        edge_pct=round(edge * 100.0, 1),
        ev=round(edge, 4),
        game=_game(prop),
        analysis=(
            f"Verifizierte {_book(prop)} Quote · "
            f"kalibrierte Modellprob {probability*100:.1f}%"
        ),
    )
    pick.point = point
    pick.features = features
    pick.odds_observed = True
    pick.sport = _sport(prop)
    pick.commence_time = getattr(prop, "commence_time", None) or features.get("commence_time")
    return pick


def _leg_text(p: Any) -> str:
    line = _point(p)
    direction = _direction(p).title()
    market = _base_market(getattr(p, "market", "")).title()
    suffix = f" {direction} {line:g}" if line is not None else ""
    if _is_dd_yes(p):
        suffix = ""
    return f"{_player(p)} {market}{suffix} @{_odds(p):.2f}".strip()


def _kelly(prob: float, odds: float, fraction: float, cap: float) -> float:
    if odds <= 1: return 0.0
    full = (prob * odds - 1) / (odds - 1)
    return max(0.0, min(cap, full * fraction))


def _pair_factor(a: Any, b: Any, pairs: Dict[str, Any]) -> Tuple[float, int]:
    sport = _sport(a) if _sport(a) != "UNKNOWN" else _sport(b)
    ka = f"{sport}:{market_group(getattr(a, 'market', ''))}:{_direction(a)}"
    kb = f"{sport}:{market_group(getattr(b, 'market', ''))}:{_direction(b)}"
    info = pairs.get(pair_key(ka, kb)) or {}
    return float(info.get("factor", 1.0)), int(info.get("n", 0))


def _joint_probability(legs: Sequence[Any], pairs: Dict[str, Any]) -> Tuple[float, float, int]:
    independent = math.prod(_prob(x) for x in legs)
    factors, samples = [], []
    for a, b in itertools.combinations(legs, 2):
        factor, n = _pair_factor(a, b, pairs)
        factors.append(factor); samples.append(n)
    corr = math.prod(factors) ** (1 / len(factors)) if factors else 1.0
    # Conservative: learned positive correlation receives only half weight.
    adjusted = independent * (1.0 + (corr - 1.0) * 0.5)
    return max(0.002, min(0.97, adjusted)), corr, min(samples) if samples else 0


def _valid_combo(legs: Sequence[Any]) -> bool:
    # Temporary product rule: builders are OVER-only until explicitly re-enabled.
    # Singles/ladders keep their normal observed-side logic.
    # Missing variant: NBA/WNBA "Double Double Yes" is the binary Over equivalent.
    if any(not (_direction(x) == "over" or _is_dd_yes(x)) for x in legs):
        return False
    players = [_player(x).lower() for x in legs]
    if len(set(players)) != len(players):
        # bet365-style same-game builders stack several markets of ONE player
        # (e.g. Doncic 5+ Ast + 25+ Pts). Only inside one game, different
        # markets; cross-game combos stay one leg per player.
        _games_all = {_game(x) for x in legs}
        if (os.getenv("PH_SGB_SAME_PLAYER", "1").lower() not in {"1", "true", "yes", "on"}
                or len(_games_all) != 1 or "" in _games_all):
            return False
    keys = [(_player(x).lower(), _base_market(getattr(x, "market", "")), _direction(x)) for x in legs]
    if len(set(keys)) != len(keys):
        return False
    if not all(_odds(x) > 1 and _prob(x) > 0 and _real_price(x) for x in legs):
        return False
    # A displayed builder must be placeable at one bookmaker.
    books = {_book(x) for x in legs}
    if len(books) != 1 or "" in books:
        return False

    games = {_game(x) for x in legs if _game(x)}
    same_game = len(games) == 1
    book = next(iter(books))
    if same_game and book == "bet365":
        # Bet365 builders are strict observed-selection only. A generic/API bet365
        # quote is not proof that the same side is selectable in Bet Builder.
        # The public bet365 adapter marks an actually observed BB selection.
        if not all(
            bool(_features(x).get("bet_builder"))
            and str(_features(x).get("source") or "").lower() in {"bet365","browser_bet365","bet365_browser"}
            for x in legs
        ):
            return False
    return True


def _display_line(base: str, direction: str, point: float, original_market: str = "") -> str:
    """Human-friendly ladder label without changing settlement semantics."""
    low = str(original_market or "").lower()
    if direction == "over":
        # A half-point over is exactly equivalent to the next integer threshold,
        # e.g. O9.5 == 10+. Keep integer lines as O10 unless source itself says 10+.
        frac = abs(float(point) - int(float(point)))
        if abs(frac - 0.5) < 1e-9:
            return f"{int(math.floor(float(point)) + 1)}+ {base.title()}"
        if "+" in low:
            return f"{int(point) if float(point).is_integer() else point:g}+ {base.title()}"
    return f"{base.title()} {direction.title()} {point:g}"


def _wilson_l15_lower_bound(hits: int, games: int) -> float:
    """One-sided 90% Wilson lower bound on observed line-specific hit probability."""
    if games <= 0 or hits < 0 or hits > games:
        return 0.0
    z = 1.2815515655446004
    rate = hits / games
    z2 = z * z
    denominator = 1.0 + z2 / games
    center = rate + z2 / (2.0 * games)
    margin = z * math.sqrt(rate * (1.0 - rate) / games + z2 / (4.0 * games * games))
    return max(0.0, (center - margin) / denominator)


def _ladder_leg_candidate(prop: Any) -> Optional[Dict[str, Any]]:
    """Fail-closed ladder leg with independent exact-L15 evidence and conservative EV."""
    if not _real_price(prop) or not _plausible_ladder_line(prop):
        return None
    point, odds = _point(prop), _odds(prop)
    if point is None or odds <= 1.01 or _direction(prop) not in {"over", "under"}:
        return None
    feats = _features(prop)
    if feats.get("gamelog_prob_rejected"):
        return None

    # The old gamelog_l15_rate is smoothed/clipped, NOT a real hit count.
    # Never use bookmaker implied probability as a substitute for missing games.
    n_raw = to_float(feats.get("gamelog_l15_n"))
    hits_raw = to_float(feats.get("gamelog_l15_hits"))
    verified_line = to_float(feats.get("gamelog_l15_line"))
    verified_side = str(feats.get("gamelog_l15_direction") or "").lower()
    if any(x is None or not math.isfinite(x) for x in (n_raw, hits_raw, verified_line)):
        return None
    n, hits = int(n_raw), int(hits_raw)
    if (n_raw != n or hits_raw != hits or n < 10 or n > 15
            or hits < 2 or hits > n or abs(point - verified_line) > 1e-6
            or verified_side != _direction(prop)):
        return None

    model_probability = _candidate_probability(prop)
    if model_probability is None:
        return None
    # The model can mix bookmaker price and smoothed estimates. A price-independent
    # confidence lower bound caps the estimate used for EV/staking.
    conservative_probability = _wilson_l15_lower_bound(hits, n)
    probability = min(model_probability, conservative_probability)
    edge = probability * odds - 1.0
    if edge < 0.03:
        return None

    fraction = 0.15 if odds < 4 else 0.10 if odds < 8 else 0.06
    cap = 0.40 if odds < 3 else 0.25 if odds < 6 else 0.12
    # No forced minimum stake: a marginal or longshot estimate is never
    # upgraded into a large position just to make the Telegram ticket visible.
    stake = _kelly(probability, odds, fraction, cap)
    if stake < 0.005:
        return None
    return {
        "prop": prop, "point": point, "odds": odds,
        "probability": round(probability, 4),
        "edge": round(edge, 6),
        "stake": round(min(stake, 1.0), 2),
        "gamelog_l15_hits": hits, "gamelog_l15_n": n,
    }

def _real_ladders(props: Iterable[Any], PickCls: Any, LadderLegCls: Any, selected: Sequence[Any] = ()) -> List[Any]:
    """Build every verified same-player/same-book ladder with >=2 +EV rungs.

    Important: exact alternate lines remain distinct. We do not collapse 10+/15+/20+
    into one pick and we do not invent missing rungs or prices.
    """
    selected_keys = {
        (_player(p).lower(), _base_market(getattr(p, "market", "")), _direction(p))
        for p in (selected or [])
        if _player(p) and _base_market(getattr(p, "market", ""))
    }
    grouped: Dict[Tuple[str, str, str, str, str], List[Any]] = {}
    for p in props or []:
        if not _real_price(p):
            continue
        player = _player(p).lower()
        book = _book(p)
        base = _base_market(getattr(p, "market", ""))
        direction = _direction(p)
        game = _game(p)
        if not player or not book or not base or _point(p) is None:
            continue
        # NHL/NFL alternate lines are dedicated ladder lanes. A strong ladder
        # must not disappear merely because another market won the player's Single slot.
        sport = _sport(p)
        dedicated_ladder = (
            sport == "NHL" and any(x in base for x in ("shots on goal", "goalie saves", "points", "assists", "goals"))
        ) or (
            sport == "NFL" and any(x in base for x in (
                "passing yards", "rushing yards", "receiving yards", "receptions",
                "passing touchdowns", "rushing touchdowns", "receiving touchdowns", "touchdowns"
            ))
        ) or (
            # Basketball-Punkte/Rebounds/Assists sind klassische Ladder-Maerkte
            # (JK: Kia Nurse 10+/15+/20+). Ohne diese Lane entstanden Ladders NUR,
            # wenn der Spieler zufaellig auch einen Single im selben Markt hatte —
            # darum wurden aus 69 qualifizierten Stufen 0 Ladders. Mit der Lane
            # baut jede Alt-Linien-Treppe eine Ladder, unabhaengig vom Single-Slot.
            sport in {"NBA", "WNBA"} and any(x in base for x in (
                "points", "rebounds", "assists", "threes", "three", "steals", "blocks"
            ))
        ) or (
            # MLB Pitcher-Strikeouts: JKs Kern-Ladder (Kade Anderson 5+/6+/7+/8+).
            sport == "MLB" and any(x in base for x in ("strikeout", "strikeouts"))
        )
        if selected_keys and (player, base, direction) not in selected_keys and not dedicated_ladder:
            continue
        grouped.setdefault((player, base, direction, book, game), []).append(p)

    ladders: List[Any] = []
    for (_player_key, base, direction, book, game), rows in grouped.items():
        # Same line at same book: retain best observed price, but never merge different lines.
        unique: Dict[float, Any] = {}
        for row in rows:
            point = _point(row)
            if point is None:
                continue
            prev = unique.get(float(point))
            if prev is None or _odds(row) > _odds(prev):
                unique[float(point)] = row

        legs = []
        for point, row in unique.items():
            candidate = _ladder_leg_candidate(row)
            if candidate:
                legs.append(candidate)
        if len(legs) < 2:
            continue

        # Natural ladder order: safer threshold first for overs, reverse for unders.
        legs.sort(key=lambda x: x["point"], reverse=(direction == "under"))

        # A harder rung must not become materially shorter-priced than the easier rung.
        # Tiny feed/rounding noise is tolerated; obvious inversions are dropped.
        monotonic = []
        for item in legs:
            if monotonic and item["odds"] < monotonic[-1]["odds"] * 0.95:
                continue
            monotonic.append(item)
        legs = monotonic
        if len(legs) < 2:
            continue

        # JK-Style Stufenraster fuer Basketball-Punkte: JK staffelt grob
        # (5 / 10 / 15 / 20 / 25), nicht eng (6 / 7 / 8 / 9). Enge Punkt-Stufen
        # sind praktisch dieselbe Wette; 5er-Schritte sind klar getrennte Ideen.
        # Nur NBA/WNBA Punkte, und nur wenn genug Raster-Stufen uebrig bleiben —
        # sonst lieber die echten Stufen behalten als die Ladder wegwerfen.
        # Andere Maerkte (Strikeouts 5/6/7/8, SOG, Yards) behalten ihre
        # natuerlichen Stufen, denn dort sind enge Schritte korrekt (so spielt
        # JK selbst seine Pitcher-Strikeout-Ladders).
        _sp = _sport(legs[0]["prop"]) if legs else ""
        if (os.getenv("PH_JK_POINTS_GRID", "1").lower() in {"1", "true", "yes", "on"}
                and _sp in {"NBA", "WNBA"} and "points" in base):
            _step = int(os.getenv("PH_JK_POINTS_STEP", "5"))
            # Buchmacher bieten fast nie glatte 5er-Linien (5/10/15/20), sondern
            # .5-Linien drumherum (16.5, 19.5, 25.5). JK staffelt aber grob in 5er-
            # Schritten. Darum jede Linie ihrem NAECHSTEN 5er-Bucket zuordnen
            # (round(point/5)*5) und pro Bucket die beste Stufe behalten — so wird
            # aus 16.5/19.5/25.5 ein echtes 15/20/25-Raster statt eng benachbarter
            # Quasi-Duplikate. Toleranz: nur Linien <= _tol vom Bucket entfernt.
            _tol = float(os.getenv("PH_JK_POINTS_TOL", "2.5"))
            _buckets = {}
            for x in legs:
                try:
                    pt = float(x["point"])
                except (TypeError, ValueError, KeyError):
                    continue
                b = int(round(pt / _step) * _step)
                if b <= 0 or abs(pt - b) > _tol:
                    continue
                # pro Bucket die Linie am naechsten am 5er behalten (sauberste JK-Stufe)
                if b not in _buckets or abs(pt - b) < abs(float(_buckets[b]["point"]) - b):
                    _buckets[b] = x
            _grid = [_buckets[b] for b in sorted(_buckets)]
            if len(_grid) >= 2:
                legs = _grid

        # Keep ladders readable and actionable. Every rung is still a real observed
        # bookmaker line, but dozens of alt-lines for one player add noise rather
        # than a distinct betting idea. Preserve easy/hard endpoints plus the best
        # intermediate +EV rungs.
        max_rungs = max(2, min(6, int(os.getenv("PH_MAX_LADDER_RUNGS", "4"))))
        if len(legs) > max_rungs:
            endpoints = [legs[0], legs[-1]]
            middle = sorted(
                legs[1:-1],
                key=lambda x: (x["edge"], x["probability"]),
                reverse=True,
            )[:max_rungs-2]
            keep_ids = {id(x) for x in endpoints + middle}
            legs = [x for x in legs if id(x) in keep_ids]

        ladder_legs = []
        leg_details = []
        for item in legs:
            row = item["prop"]
            label = _display_line(base, direction, item["point"], getattr(row, "market", ""))
            ladder_legs.append(LadderLegCls(
                market=label, odds=item["odds"], stake=item["stake"],
                point=item["point"], direction=direction,
                probability=item["probability"], edge_pct=round(item["edge"] * 100, 1),
                bookmaker=book,
            ))
            leg_details.append({
                "player": _player(row), "sport": _sport(row), "market": label,
                "source_market": getattr(row, "market", ""), "direction": direction,
                "point": item["point"], "odds": item["odds"],
                "probability": item["probability"], "edge_pct": round(item["edge"] * 100, 1),
                "gamelog_l15_hits": item["gamelog_l15_hits"],
                "gamelog_l15_n": item["gamelog_l15_n"],
                "probability_method": "min(model,one_sided_90pct_wilson_l15)",
                "bookmaker": book, "game": game, "bet_url": _features(row).get("bet_url"),
                "features": __import__("prop_hunter_form_quality").evidence(_features(row)),
                "commence_time": getattr(row,"commence_time",None),
            })

        first = legs[0]
        total_stake = round(sum(x["stake"] for x in legs), 2)
        anchor = first["prop"]
        built = PickCls(
            type="ladder", category="ladder", player=_player(anchor),
            team=getattr(anchor, "team", "") or "", emoji=getattr(anchor, "emoji", "🎯") or "🎯",
            market=f"{base.title()} Ladder", direction=direction,
            odds=round(first["odds"], 2), stake=min(total_stake, 5.0),
            probability=first["probability"], edge_pct=round(first["edge"] * 100, 1),
            ev=round(first["edge"], 4), game=game,
            analysis=f"{len(legs)} echte +EV Alt-Linien bei {book}; jede Stufe separat geprueft.",
            picks=ladder_legs,
        )
        built.sport = _sport(anchor)
        built.point = first["point"]
        built.features = {"odds_observed": True, "price_type": "bookmaker", "bookmaker": book, "ladder_rungs": len(legs)}
        built.leg_details = leg_details

        # Qualitaets-Gate fuer NBA/WNBA-Ladders (datengetrieben): Basketball-Ladders
        # verlieren (39% HR, -3u), vor allem die 2-Stufen-Variante (35% HR, -1.3u),
        # waehrend 4-Stufer (+5.5u) und NFL/NHL/MLB-Ladders (54-56% HR) tragen.
        # Darum fuer NBA/WNBA: mindestens 3 Stufen ODER eine starke erste Stufe.
        # Andere Sportarten bleiben unberuehrt. Abschaltbar via PH_LADDER_NBA_GATE=0.
        _gate_on = os.getenv("PH_LADDER_NBA_GATE", "1").lower() in {"1", "true", "yes", "on"}
        _sp_built = _sport(anchor)
        if _gate_on and _sp_built in {"NBA", "WNBA"}:
            _min_rungs = int(os.getenv("PH_LADDER_NBA_MIN_RUNGS", "3"))
            _strong_first = float(os.getenv("PH_LADDER_NBA_STRONG_FIRST", "0.72"))
            _first_prob = float(first.get("probability") or 0)
            if len(legs) < _min_rungs and _first_prob < _strong_first:
                continue

        ladders.append(built)

    ladders.sort(key=lambda p: (
        max((getattr(x, "edge_pct", 0) or 0) for x in (getattr(p, "picks", None) or [])),
        len(getattr(p, "picks", None) or []),
    ), reverse=True)

    # Different feeds/books can expose the exact same ladder. Show it only once.
    deduped = []
    seen = set()
    for ladder in ladders:
        sig = (
            str(getattr(ladder, "player", "") or "").strip().lower(),
            str(getattr(ladder, "market", "") or "").strip().lower(),
            str(getattr(ladder, "direction", "") or "").strip().lower(),
            _game(ladder),
            tuple(
                (round(float(getattr(leg, "point", 0) or 0), 4), round(float(getattr(leg, "odds", 0) or 0), 4))
                for leg in (getattr(ladder, "picks", None) or [])
            ),
        )
        # NHL feed aliases (e.g. CGY @ EDM versus Calgary @ Edmonton)
        # must not create multiple exposure to the same player's ladder
        # across two sportsbooks during one card-generation window.
        # Never mix rung prices from different books within one ladder.
        if _sport(ladder) == "NHL":
            sig = ("nhl_player_ladder", sig[0], sig[1], sig[2])
        if sig in seen:
            continue
        seen.add(sig)
        deduped.append(ladder)
    max_ladders = max(0, min(12, int(os.getenv("PH_MAX_LADDERS", "6"))))
    return deduped[:max_ladders]

def _formula_source_key(p):
    return (_candidate_key(p), _sport(p), " ".join(_game(p).casefold().split()),
            round(_odds(p), 2))


def _enrich_formula_leg_clock(pick, proven_source):
    """Carry time from the matching observed selection, never from another leg."""
    from prop_hunter_combo_prices import _formula_datetime
    from copy import copy
    source = proven_source.get(_formula_source_key(pick), ())
    existing = _formula_datetime(getattr(pick,"commence_time",None) or
                                 _features(pick).get("commence_time"))
    times = {existing} if existing else set()
    for item in source:
        stamp = _formula_datetime(getattr(item,"commence_time",None) or
                                 _features(item).get("commence_time"))
        if stamp:
            times.add(stamp)
    if len(times) == 1 and source:
        selected_stamp = next(iter(times))
        receipts = {}
        for item in source:
            sf = _features(item)
            if _formula_datetime(getattr(item,"commence_time",None) or sf.get("commence_time")) != selected_stamp:
                continue
            receipt = _formula_datetime(sf.get("quote_observed_at"))
            if receipt and sf.get("source") and sf.get("cache_fallback") is not True:
                receipts[receipt] = sf.get("source")
        pick = copy(pick)
        pick.commence_time = selected_stamp.isoformat()
        if receipts:
            newest = max(receipts)
            pick.features = dict(_features(pick), quote_observed_at=newest.isoformat(),
                                 source=receipts[newest])
    elif len(times) > 1:
        pick = copy(pick)
        pick.features = dict(_features(pick), formula_origin_observed=False)
    return pick


def formula_leg_detail(p):
    """Carry source evidence into a prospective formula without upgrading weak prices."""
    from prop_hunter_form_quality import evidence
    f = _features(p)
    details = evidence(f)
    details.update({k:f[k] for k in (
        "odds_observed","price_type","bookmaker","source","bet_url","quote_observed_at","cache_fallback","estimated","synthetic",
        "_synthetic","_no_real_odds","estimated_odds","odds_calculated","price_calculated",
        "model_odds") if k in f})
    if f.get("formula_origin_observed") is False:
        details["odds_observed"] = False
    return {
        "player":_player(p), "team":getattr(p,"team",""), "sport":_sport(p),
        "market":getattr(p,"market",""), "direction":_direction(p),
        "point":_point(p), "odds":_odds(p), "probability":_prob(p),
        "bookmaker":_book(p), "game":_game(p), "features":details,
        "event_id":getattr(p,"event_id",None) or f.get("event_id") or f.get("source_event_id"),
        "commence_time":getattr(p,"commence_time",None) or f.get("commence_time"),
    }


def _make_builder(legs: Sequence[Any], label: str, PickCls: Any, pairs: Dict[str, Any]) -> Optional[Any]:
    if not _valid_combo(legs):
        return None

    odds = math.prod(_odds(x) for x in legs)
    # The historical lottery cards included four-digit derived prices with
    # unvalidated joint probabilities. Keep these out of production until
    # out-of-sample calibration supports that range.
    if not math.isfinite(odds) or (label == "LOTTERY" and odds > 300.0):
        return None
    prob, corr, corr_n = _joint_probability(legs, pairs)
    edge = prob * odds - 1.0

    thresholds = {"SAFE": 0.012, "VALUE": 0.025, "RISK": 0.045, "LOTTERY": 0.07}
    probability_floors = {"SAFE": 0.30, "VALUE": 0.16, "RISK": 0.055, "LOTTERY": 0.008}
    if edge < thresholds[label] or prob < probability_floors[label]:
        return None

    # Datengetriebenes Gate fuer 2-Bein-Cross-Game-Kombis (kombi2): verlieren
    # historisch (7% HR, -0.7u). Eine echte 2-Leg-Kombi braucht eine solide
    # gemeinsame Trefferwahrscheinlichkeit, sonst ist sie nur multiplizierte
    # Varianz. Same-Game-Builder und Single-/Ladder-Lanes sind nicht betroffen.
    # Abschaltbar via PH_KOMBI2_MIN_JOINT=0.
    _sg = bool(_game(legs[0])) and len({_game(x) for x in legs}) == 1
    if len(legs) == 2 and not _sg and label in {"SAFE", "VALUE"}:
        _k2_min = float(os.getenv("PH_KOMBI2_MIN_JOINT", "0.42"))
        if _k2_min > 0 and prob < _k2_min:
            return None

    caps = {"SAFE": 0.35, "VALUE": 0.26, "RISK": 0.14, "LOTTERY": 0.06}
    fractions = {"SAFE": 0.24, "VALUE": 0.18, "RISK": 0.10, "LOTTERY": 0.04}
    stake = _kelly(prob, odds, fractions[label], caps[label])
    if stake <= 0:
        return None
    # High-odds positive-EV tickets often have a tiny fractional-Kelly stake.
    # Preserve them at a small explicit unit floor instead of rounding to zero.
    stake = max({"SAFE":0.10,"VALUE":0.10,"RISK":0.05,"LOTTERY":0.05}[label], stake)

    same_game = bool(_game(legs[0])) and len({_game(x) for x in legs}) == 1
    all_hr = all(_is_hr(x) for x in legs)
    category = "hr_lottery" if all_hr and label in {"RISK", "LOTTERY"} else label.lower()
    # Typ-Zuordnung muss auf einen Typ fallen, den ALLE Downstream-Filter kennen
    # (Card-Formatter, Core-Combo-Listen, Pending-Audit, Retrosheet). Diese kennen
    # kombi2/kombi3/big/super/betbuilder/ladder/lottery — aber NICHT kombi4/kombi5.
    # Darum: 2->kombi2, 3->kombi3, 4+->super (der etablierte 4er/Mehr-Leg-Typ).
    if same_game and label in {"SAFE", "VALUE"}:
        ptype = "betbuilder"
    elif label in {"RISK", "LOTTERY"}:
        ptype = "big"
    elif len(legs) == 2:
        ptype = "kombi2"
    elif len(legs) == 3:
        ptype = "kombi3"
    else:
        ptype = "super"

    analysis = (
        f"{'HR LOTTERY' if all_hr else label} · gemeinsame Prob {prob*100:.1f}% "
        f"· Korrelation {corr:.2f} · {_book(legs[0])}"
    )
    if corr_n:
        analysis += f" ({corr_n}+ Settlements)"

    built = PickCls(
        type=ptype,
        category=category,
        player=" + ".join(_player(x) for x in legs),
        emoji="⚾" if all_hr else "🎯",
        team="",
        market=f"{len(legs)}-Leg {'HR Lottery' if all_hr else label}",
        direction="over",
        odds=round(odds, 2),
        stake=stake,
        probability=round(prob, 4),
        edge_pct=round(edge * 100, 1),
        ev=round(edge, 4),
        game=_game(legs[0]) if same_game else label,
        analysis=analysis,
        legs=[_leg_text(x) for x in legs],
    )
    built.leg_details = [formula_leg_detail(x) for x in legs]
    built.sport = _sport(legs[0])
    if same_game:
        built.commence_time = built.leg_details[0]["commence_time"]
    built.features = {"odds_observed": True, "price_type": "bookmaker", "bookmaker": _book(legs[0])}
    # Same-Game-Builder ohne bestaetigte Buchmacher-Kombiquote: die Gesamtquote
    # ist aus korrelierten Einzelquoten MULTIPLIZIERT, also nur eine Schaetzung —
    # beim Buchmacher weicht die echte SGP-Quote ab. Wir werfen sie nicht mehr
    # weg (opt-in), sondern markieren sie als geschaetzt: die Karte zeigt dann
    # "⚠️ finale Quote beim Book pruefen", und die P/L-Auswertung invalidiert sie,
    # damit die Statistik ehrlich bleibt. Cross-Game-Builder (unabhaengige Legs)
    # sind davon NICHT betroffen — dort ist das Produkt mathematisch korrekt.
    if same_game and len(legs) >= 2:
        built.features["builder_odds_estimated_from_legs"] = True
        built.features["combo_scope"] = "same_game"
    elif len(legs) >= 2:
        # Cross-Game explizit markieren: unabhaengige Spiele, Quotenprodukt korrekt.
        # Ohne dieses Feld stand combo_scope=None und die P/L-Auswertung konnte
        # Cross-Game nicht als solches erkennen (betraf z.B. 'big'-Lottery-Tickets).
        built.features["combo_scope"] = "cross_game"
    return built


def _first_publishable_ranked_formula(items, now):
    """Don't let a top-ranked, unpublishable estimate hide verified runners-up."""
    from prop_hunter_combo_prices import current_formula_quote, publishable_extra
    from prop_hunter_form_quality import filter_tickets
    from prop_hunter_image_publication_gate import formula_card_enabled
    from prop_hunter_image_cards import league_of

    if publishable_extra(items[0]):
        return items[0]
    for item in items:
        if current_formula_quote(item, now) is None:
            continue
        if formula_card_enabled(league_of(_sport(item))) and filter_tickets([item])[0]:
            return item
    return items[0]


def build_autonomous_extras(picks: Sequence[Any], props: Iterable[Any], PickCls: Any, LadderLegCls: Any) -> List[Any]:
    """Build HR singles and all risk buckets from the complete verified pool."""
    props=list(props or [])
    selected = [
        p for p in picks
        if getattr(p, "type", None) == "single"
        and _prob(p) >= 0.50 and _odds(p) > 1 and _real_price(p)
    ]

    source_index = {}
    for source in props:
        if _features(source).get("odds_observed") is True:
            source_index.setdefault(_formula_source_key(source), []).append(source)
    pool: List[Any] = [_enrich_formula_leg_clock(p, source_index) for p in selected]
    seen = {_candidate_key(p) for p in selected}

    for prop in props or []:
        candidate = _candidate_from_prop(prop, PickCls)
        if candidate is None:
            continue
        key = _candidate_key(candidate)
        if key in seen:
            continue
        seen.add(key)
        pool.append(candidate)

    # Independently verified ladders must also run when the builder pool is empty.
    # Pool-Zusammenstellung mit SPIELE-VIELFALT: gute Cross-Game-Parlays brauchen
    # Legs aus VIELEN verschiedenen Spielen (z.B. Curry + Jokic + Mobley + Towns
    # aus 4 Partien), nicht nur aus den 2-3 Primetime-Spielen. Darum zuerst die
    # besten N Legs PRO SPIEL garantieren, dann global nach Edge auffuellen.
    _pool_cap = int(os.getenv("PH_BUILDER_POOL", "40"))
    _per_game = int(os.getenv("PH_BUILDER_PER_GAME", "3"))
    _by_edge = sorted(pool, key=lambda x: ((_prob(x) * _odds(x) - 1.0), _prob(x)), reverse=True)
    _game_counts: Dict[str, int] = {}
    _diverse: List[Any] = []
    _rest: List[Any] = []
    for _p in _by_edge:
        _g = _game(_p) or "?"
        if _game_counts.get(_g, 0) < _per_game:
            _game_counts[_g] = _game_counts.get(_g, 0) + 1
            _diverse.append(_p)
        else:
            _rest.append(_p)
    pool = (_diverse + _rest)[:_pool_cap]

    corr = safe_json_load(CORR_FILE, {}) or {}
    pairs = corr.get("pairs", {}) if isinstance(corr, dict) else {}
    extras: List[Any] = []

    # Dedicated verified Home Run lane.
    selected_keys = {_candidate_key(p) for p in selected}
    hr_candidates = [
        p for p in pool
        if _is_hr(p) and _candidate_key(p) not in selected_keys
    ]
    hr_candidates.sort(
        key=lambda p: ((getattr(p, "ev", 0) or 0), _prob(p)),
        reverse=True,
    )
    extras.extend(hr_candidates[:3])

    # All genuine same-book ladders whose individual rungs are independently +EV.
    # Same player + same market at 10+/15+/20+ (or TD 1+/2+/3+) must survive.
    extras.extend(_real_ladders(props, PickCls, LadderLegCls, selected=selected))

    candidates: Dict[str, List[Any]] = {
        "SAFE": [], "VALUE": [], "RISK": [], "LOTTERY": []
    }
    same_game_candidates: Dict[Tuple[str, str], List[Any]] = {}

    by_book: Dict[str, List[Any]] = {}
    for candidate in pool:
        book = _book(candidate)
        if book:
            by_book.setdefault(book, []).append(candidate)

    _book_cap = int(os.getenv("PH_BUILDER_BOOK_POOL", "18"))
    for book_pool in by_book.values():
        book_pool = sorted(
            book_pool,
            key=lambda x: ((_prob(x) * _odds(x) - 1.0), _prob(x)),
            reverse=True,
        )[:_book_cap]

        # 2–5 Legs. 1-Leg ist kein Builder (das ist ein Single, laeuft ueber die
        # normale Single-Pipeline). Fuer 4er/5er nur die staerksten Legs
        # kombinieren, sonst sprengt die Kombinatorik (C(14,5)=2002) die
        # Actions-Minuten ohne Mehrwert — die schwachen Legs schaffen es ohnehin
        # nie ueber die EV/Prob-Schwellen in _make_builder.
        for size in (2, 3, 4, 5):
            # Grosser Pool: 2er/3er aus allen (C(18,3)=816 ok), 4er/5er nur aus
            # den staerksten 10, sonst explodiert C(18,5)=8568 die Actions-Minuten.
            combo_pool = book_pool if size <= 3 else book_pool[:10]
            for legs in itertools.combinations(combo_pool, size):
                odds = math.prod(_odds(x) for x in legs)
                min_prob = min(_prob(x) for x in legs)
                all_hr = all(_is_hr(x) for x in legs)

                if all_hr:
                    label = "RISK" if size == 2 and odds < 25 else "LOTTERY"
                elif size == 2:
                    if min_prob >= 0.60 and odds <= 4.5:
                        label = "SAFE"
                    elif odds <= 7.5:
                        label = "VALUE"
                    else:
                        label = "RISK"
                elif size == 3:
                    if min_prob >= 0.52 and odds <= 9.0:
                        label = "VALUE"
                    elif odds <= 22.0:
                        label = "RISK"
                    else:
                        label = "LOTTERY"
                elif size == 4:
                    # 4er nur als echter VALUE, wenn jede Leg solide ist und die
                    # Gesamtquote nicht ausufert; sonst RISK, ganz oben LOTTERY.
                    if min_prob >= 0.55 and odds <= 12.0:
                        label = "VALUE"
                    elif odds <= 30.0:
                        label = "RISK"
                    else:
                        label = "LOTTERY"
                else:
                    # 5-Leg: nur zulassen, wenn jede einzelne Leg stark ist
                    # (min_prob hoch), damit es kein Lotterielos mit Fantasiequote wird.
                    if min_prob >= 0.58 and odds <= 40.0:
                        label = "RISK"
                    else:
                        label = "LOTTERY"

                built = _make_builder(legs, label, PickCls, pairs)
                if built:
                    candidates[label].append(built)
                    if getattr(built, "type", None) == "betbuilder":
                        same_game_candidates.setdefault((_book(legs[0]), _game(legs[0])), []).append(built)

    # Guarantee a dedicated same-game builder lane. The general risk buckets may
    # otherwise select a cross-game combo with slightly higher EV and hide a valid SGB.
    from datetime import datetime, timezone
    formula_now = datetime.now(timezone.utc)
    for (_book_key, _game_key), items in same_game_candidates.items():
        items.sort(key=lambda p: (
            getattr(p, "ev", 0) or 0,
            getattr(p, "probability", 0) or 0,
            len(getattr(p, "legs", None) or []),
        ), reverse=True)
        best = _first_publishable_ranked_formula(items, formula_now)
        sig = tuple(getattr(best, "legs", []) or [])
        if not any(tuple(getattr(x, "legs", []) or []) == sig for x in extras):
            extras.append(best)

    for label in ("SAFE", "VALUE", "RISK", "LOTTERY"):
        if candidates[label]:
            candidates[label].sort(
                key=lambda p: (
                    getattr(p, "ev", 0) or 0,
                    getattr(p, "probability", 0) or 0,
                ),
                reverse=True,
            )
            # Nicht doppelt hinzufuegen: ein Same-Game-Builder steckt sowohl in
            # same_game_candidates (dedizierte Lane oben) als auch hier im
            # Label-Bucket. Ohne diesen Check landete er zweimal in extras und
            # damit doppelt auf Telegram.
            _best = _first_publishable_ranked_formula(candidates[label], formula_now)
            _sig = tuple(getattr(_best, "legs", []) or [])
            if not _sig or not any(tuple(getattr(x, "legs", []) or []) == _sig for x in extras):
                extras.append(_best)

    # Preserve one dedicated HR lottery in addition to the general buckets.
    hr_tickets = [
        item for item in candidates["RISK"] + candidates["LOTTERY"]
        if getattr(item, "category", "") == "hr_lottery"
    ]
    if hr_tickets:
        hr_tickets.sort(
            key=lambda p: (
                getattr(p, "ev", 0) or 0,
                getattr(p, "probability", 0) or 0,
            ),
            reverse=True,
        )
        best_hr = hr_tickets[0]
        signature = tuple(getattr(best_hr, "legs", []) or [])
        if not any(
            tuple(getattr(existing, "legs", []) or []) == signature
            for existing in extras
        ):
            extras.append(best_hr)

    qualified_rungs=sum(_ladder_leg_candidate(p) is not None for p in props)
    sufficient_history=sum((to_float(_features(p).get("gamelog_l15_n"),0) or 0)>=10 for p in props)
    print(f"Builder diagnostics: props={len(props)} pool={len(pool)} rows_ge10_games={sufficient_history} qualified_rungs={qualified_rungs} ladders={sum(getattr(p,'type',None)=='ladder' for p in extras)} raw_tickets={len(extras)}",flush=True)
    return extras


