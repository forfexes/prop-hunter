"""Preflight all NBA owner-original Telegram cards without dropping other picks.

Only source-verified original PNG cards may be published. Unknown images remain
unpublished (not silently replaced by text), and the history writer receives
only the actual eligible subset. No network calls except through supplied
image-card renderer; no Telegram or Supabase access.
"""
from __future__ import annotations

from io import BytesIO
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from PIL import Image


_PNG_MAGIC=bytes((137,80,78,71,13,10,26,10))



def sport_card_enabled(league):
    return bool(league and league[1] in ("nfl", "nhl")
                and os.getenv(f"PH_{league[1].upper()}_PREMIUM_CARDS") == "1")


def formula_card_enabled(league):
    """Reuse only the already approved original designs; no fallback renderer."""
    return sport_card_enabled(league) or bool(
        league and league[1] == "nba"
        and os.getenv("PH_NBA_OWNER_ORIGINALS") == "1"
        and os.getenv("PH_ALLOW_VERIFIED_LAYERED_OWNER") == "1")


def owner_image_signature(pick):
    """Hash all ticket fields that can invalidate a pre-verified owner PNG.

    The fingerprint is intentionally strict: unknown changed state prevents
    reuse rather than risking stale bookmaker odds, lineups or players.
    """
    keys = (
        "type", "sport", "source_sport", "game", "commence_time", "date",
        "player", "team", "combo_scope", "market", "point", "direction", "odds", "stake",
        # A confirmed card may become stale even when its decimal odds do not.
        # The rendered probability, edge, identity and settlement all matter.
        "probability", "edge_pct", "confidence", "value", "model",
        "status", "result", "settlement", "settlement_status",
        "game_id", "event_id", "bookmaker", "odds_source",
        "combined_odds", "total_odds", "combined_quote_id",
        "combined_odds_observed", "home_team", "away_team",
        "leg_details", "ladder_legs", "legs", "picks", "features",
    )
    record = {}
    for key in keys:
        field = pick.get(key) if isinstance(pick,dict) else getattr(pick,key,None)
        if hasattr(field,"model_dump"):
            field=field.model_dump()
        record[key]=field
    record["approval_mode"]={
        "nba_owner":os.getenv("PH_NBA_OWNER_ORIGINALS","0"),
        # New 512px owner source must never reuse cached 691px Single pixels.
        "user_single_20261122":os.getenv("PH_NBA_USER_SINGLE_20261122","0"),
        "centered_release":os.getenv("PH_NBA_CENTERED_SINGLE_RELEASE","0"),
        "centered_preview":os.getenv("PH_NBA_SINGLE_CENTERED_PREVIEW","0"),
        "centered_snapshot":_pick_value(pick,"_owner_single_centered_20261125"),
        "no_silhouette_preview_approved":os.getenv("PH_NBA_NO_SILHOUETTE_VISUAL_APPROVED","0"),
        "no_overpaint":os.getenv("PH_BLOCK_OVERPAINTED_MASTERS","0"),
        "layered_owner_release":os.getenv("PH_ALLOW_VERIFIED_LAYERED_OWNER","0"),
        "all_sports":os.getenv("PH_OWNER_APPROVED_ALL_SPORTS","0"),
        "nfl_cards":os.getenv("PH_NFL_PREMIUM_CARDS","0"),
        "nhl_cards":os.getenv("PH_NHL_PREMIUM_CARDS","0"),
        "pixel_qa":os.getenv("PH_OWNER_PIXEL_QA","0"),
        "quote_qa":os.getenv("PH_OWNER_QUOTE_QA","0"),
        "premium_quality":os.getenv("PH_ENFORCE_OWNER_QUALITY","0"),
    }
    raw=json.dumps(record,sort_keys=True,default=str,ensure_ascii=True,
                   allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _pick_value(pick, key, default=None):
    return pick.get(key, default) if isinstance(pick, dict) else getattr(pick, key, default)


def _nba_binary_owner_quality(pick, odds, prob, edge):
    import re
    from prop_hunter_form_quality import publication_rejection
    sport = str(_pick_value(pick, "source_sport") or _pick_value(pick, "sport") or "").upper()
    if sport != "NBA":
        return None
    market = re.sub(r"[_‐‑–-]+", " ", str(_pick_value(pick, "market") or "").lower())
    match = re.fullmatch(r"\s*(double double|triple double)(?:[\s:]+(yes|no|over\s+0[.,]5|under\s+0[.,]5))?\s*", market)
    if not match:
        if re.search(r"\b(?:double double|triple double)\b", market):
            return False, "nba_binary_unverified_market"
        return None
    special, side = match.groups()
    f = _pick_value(pick, "features", {}) or {}
    direction = str(_pick_value(pick, "direction") or "").lower().strip()
    selection = str(f.get("selection") or _pick_value(pick, "selection") or "").lower().strip()
    if (direction not in {"yes", "over"} or (side or "").startswith(("no", "under"))
            or selection in {"no", "under"}):
        return False, "nba_binary_unverified_yes"
    point = _pick_value(pick, "point")
    if point is not None and str(point) not in {"0.5", ".5"}:
        return False, "nba_binary_wrong_line"
    if (f.get("odds_observed") is not True or not (f.get("bookmaker") or _pick_value(pick,"bookmaker"))
            or not f.get("source")):
        return False, "nba_binary_price_unverified"
    reason = publication_rejection(f, point, direction)
    games = f.get("nba_binary_l15_game_ids")
    if (reason or not isinstance(games, (list, tuple)) or len(games) != 15
            or not all(isinstance(k, str) and re.fullmatch(r"[0-9]+", k) for k in games)
            or len(set(games)) != 15 or f.get("nba_binary_l15_market") != special):
        return False, reason or "nba_binary_distinct_l15_missing"
    try:
        hits = float(f["gamelog_l15_hits"])
        rate = float(f["gamelog_dd_rate"])
    except (KeyError, ValueError, TypeError, OverflowError):
        return False, "nba_binary_invalid_model"
    if not math.isfinite(rate) or abs(rate - round(hits / 15, 3)) > 1e-6 or odds <= 1:
        return False, "nba_binary_invalid_model"
    expected = max(.01, min(.98, rate))
    expected_edge = 100 * (expected - 1 / odds)
    if abs(prob - expected) > .000051 or abs(edge - expected_edge) > .00501:
        return False, "nba_binary_model_mismatch"
    is_triple = special == "triple double"
    if expected < (.04 if is_triple else .28):
        return False, "ddtd_prob"
    if expected_edge < (4.0 if is_triple else 2.0):
        return False, "ddtd_edge"
    return True, "nba_binary_minimums_passed"


def single_price_policy(pick):
    """Apply the regular Single range; preserve dedicated NBA binary/MLB HR lanes."""
    import re
    try:
        odds = float(_pick_value(pick, "odds"))
    except (TypeError, ValueError, OverflowError):
        return False, "single_invalid_price"
    if not math.isfinite(odds):
        return False, "single_invalid_price"
    # A finite sentinel cannot pass the NBA binary probability/edge checks.
    def model_field(name):
        try:
            v = float(_pick_value(pick, name))
            return v if math.isfinite(v) else -1.0
        except (TypeError, ValueError, OverflowError):
            return -1.0

    special = _nba_binary_owner_quality(pick, odds, model_field("probability"),
                                       model_field("edge_pct"))
    if special is not None:
        return special
    # Owner-confirmed exception: the existing MLB HR selection rules remain in
    # charge. This exception is market- and sport-specific, not a longshot bypass.
    sport = str(_pick_value(pick, "source_sport") or _pick_value(pick, "sport") or "").strip().casefold()
    market = re.sub(r"[_-]+", " ", str(_pick_value(pick, "market") or "").strip().casefold())
    direction = str(_pick_value(pick, "direction") or "").strip().casefold()
    if (sport in {"mlb", "baseball_mlb"} and direction in {"over", "yes"}
            and re.fullmatch(r"(?:batter +)?(?:home runs?|hr)(?: +(?:yes|over +0[.,]5))?", market)):
        return (True, "mlb_hr_dedicated_price_policy") if odds > 1 else (False, "single_invalid_price")
    if 1.70 <= odds <= 3.00:
        return True, "regular_single_price_valid"
    return False, "single_odds_outside_1_70_to_3_00"


def owner_single_quality(pick):
    """Final NBA Single minimums; rescue and AI picks share the SAME gate.

    Odds must be an observed bookmaker price (separate quote-provenance gate).
    Probability is 0..1 and edge_pct is in percentage POINTS, not a fraction.
    No unknown or missing forecast may be filled with fabricated statistics.
    """
    if str(_pick_value(pick, "type", "") or "").strip().lower() != "single":
        return True, "other_owner_family"
    try:
        odds = float(_pick_value(pick, "odds"))
        prob = float(_pick_value(pick, "probability"))
        edge = float(_pick_value(pick, "edge_pct"))
    except (TypeError, ValueError, OverflowError):
        return False, "single_minimums_missing_observed_model"
    if not (math.isfinite(odds) and math.isfinite(prob) and math.isfinite(edge)):
        return False, "single_minimums_nonfinite"
    special = _nba_binary_owner_quality(pick, odds, prob, edge)
    if special is not None:
        return special
    if not 1.70 <= odds <= 3.00:
        return False, "single_odds_outside_1_70_to_3_00"
    if not 0.67 <= prob <= 1.0:
        return False, "single_probability_below_67_percent"
    if edge < 8.0:
        return False, "single_edge_below_8pp"
    return True, "premium_single_minimums_passed"


def pre_match_quote_provenance(pick, *, calculated_price=None, league_routed=False):
    """Block stale pre-match prices and unlabeled sportsbook odds in live sends.

    Settlement photo editing intentionally uses its own historical safeguards;
    this test runs only immediately before NEW Telegram publication.
    """
    kind=str(_pick_value(pick, "type", "") or "").strip().lower()
    f=_pick_value(pick, "features", {}) or {}
    if not isinstance(f, dict):
        return False, "no_quote_provenance"
    if f.get("verified_fixture_kickoff_conflict") is True:
        return False, "official_fixture_kickoff_conflict"
    # Single-leg prices have no combined ticket; demand a real bookmaker or
    # observed exchange source rather than treating a formula estimate as odds.
    if kind in ("single", "longshot"):
        observed=(f.get("odds_observed") is True or
                  (f.get("odds_observed") is None and
                   str(f.get("price_type") or "").lower()
                   in ("bookmaker", "observed", "exchange")))
        source=str(f.get("bookmaker") or f.get("source") or "").strip()
        if not observed or not source or source.lower() in (
            "synthetic", "model", "estimated", "calculated", "unknown"):
            return False, "single_missing_observed_bookmaker"
    try:
        price=float(calculated_price if calculated_price is not None else _pick_value(pick, "odds"))
        if kind not in ("ladder",) and (not math.isfinite(price) or price <= 1):
            return False, "invalid_bookmaker_decimal_price"
    except (ValueError, TypeError, OverflowError):
        if kind != "ladder":
            return False, "invalid_bookmaker_decimal_price"
    details=list(_pick_value(pick, "leg_details", None) or [])
    if kind == "ladder" and not details:
        return False, "ladder_rungs_missing"
    scope=str(_pick_value(pick, "combo_scope") or f.get("combo_scope") or "").lower()
    kickoff = _pick_value(pick, "commence_time") or f.get("commence_time")
    if calculated_price is not None:
        from prop_hunter_combo_prices import current_formula_quote
        if current_formula_quote(pick, datetime.now(timezone.utc)) != calculated_price:
            return False, "formula_legs_unverified_or_started"
        times = [_pick_value(leg, "commence_time") for leg in details]
    elif scope == "cross_game":
        if len(details)<2:
            return False, "cross_game_leg_timestamps_missing"
        times=[_pick_value(leg, "commence_time") for leg in details]
    elif league_routed and details and kind not in ("single", "longshot"):
        times = [_pick_value(leg, "commence_time") or kickoff for leg in details]
    else:
        times = [kickoff]
    now=datetime.now(timezone.utc)
    for value in times:
        if not value:
            return False, "kickoff_unverified"
        try:
            when=(value if isinstance(value,datetime) else
                  datetime.fromisoformat(str(value).replace("Z","+00:00")))
            if when.tzinfo is None or when.astimezone(timezone.utc) <= now:
                return False, "prematch_fixture_already_started"
        except (ValueError, TypeError, OverflowError):
            return False, "kickoff_invalid"
    return True, "calculated_prematch_quote" if calculated_price is not None else "observed_prematch_quote"


def _valid_owner_png(value):
    """Reject truncated images or mislabeled thumbnails before Telegram upload."""
    if not isinstance(value,(bytes,bytearray)) or not value.startswith(_PNG_MAGIC):
        return False
    try:
        with Image.open(BytesIO(value)) as source:
            if source.format!="PNG" or source.width<900 or source.height<1000:
                return False
            source.verify()
        return True
    except (ValueError,OSError,SyntaxError):
        return False


def filter_verified_nba_images(picks, cards):
    """Return (publishable_picks, blocked_count).

    Exact NBA recognition mirrors the production renderer. Missing/non-PNG
    originals are individually deferred, not turned into Telegram texts.
    Any unapproved non-NBA sport stays on its own existing route.
    """
    accepted=[]
    blocked=0
    strict_all=os.getenv("PH_OWNER_APPROVED_ALL_SPORTS","0").strip()=="1"
    for pick in picks:
        details=list(getattr(pick,"leg_details",None) or [])
        # Historical builder/lottery legs may be dictionaries or model
        # objects. A non-dict first leg must not abort the entire send batch.
        first_leg=details[0] if details else None
        first_sport=(first_leg.get("sport") if isinstance(first_leg,dict)
                     else getattr(first_leg,"sport",None))
        hint=(getattr(pick,"source_sport",None)
              or getattr(pick,"sport",None)
              or first_sport)
        league=cards.league_of(hint)
        # Never retain an old validated image after price, player, league or
        # approval state changed. This applies even to legacy non-NBA routes.
        for stale_attr in ("_verified_owner_png","_verified_owner_signature"):
            if hasattr(pick,stale_attr):
                try:
                    delattr(pick,stale_attr)
                except (AttributeError,TypeError):
                    blocked+=1
                    break
        else:
            pass
        if hasattr(pick,"_verified_owner_png") or hasattr(pick,"_verified_owner_signature"):
            continue
        from prop_hunter_combo_prices import calculated_combo_quote, publishable_extra
        enabled = sport_card_enabled(league)
        is_nba = bool(league and league[1] == "nba")
        calculated_price = calculated_combo_quote(pick)
        if calculated_price is not None and not formula_card_enabled(league):
            # NBA's owner-original route is photo-only even when the
            # all-sports rollout flag is disabled. A formula candidate
            # without an approved renderer must not escape as legacy text.
            blocked += 1
            print("FORMULA_IMAGE_BLOCKED reason=no_approved_formula_renderer", flush=True)
            continue
        if strict_all or enabled:
            leg_leagues = [cards.league_of(_pick_value(leg, "sport")) for leg in details]
            if (not (is_nba or enabled) or
                    any(not item or item != league for item in leg_leagues)):
                blocked += 1
                continue
        if calculated_price is None and not publishable_extra(pick):
            blocked += 1
            continue
        if not (is_nba or enabled):
            accepted.append(pick)
            continue
        if is_nba and os.getenv("PH_ENFORCE_OWNER_QUALITY", "0").strip() == "1":
            qualified, reason = owner_single_quality(pick)
            if not qualified:
                print("OWNER_PREMIUM_QUALITY_BLOCKED reason=" + reason, flush=True)
                blocked += 1
                continue
        if calculated_price is not None or enabled or os.getenv("PH_OWNER_QUOTE_QA", "0").strip() == "1":
            proven, reason=pre_match_quote_provenance(pick, calculated_price=calculated_price, league_routed=enabled)
            if not proven:
                print("OWNER_QUOTE_PREFLIGHT_BLOCKED reason="+reason, flush=True)
                blocked+=1
                continue
        # A pick may be rechecked after bookmaker odds, lineups, photos or
        # ticket provenance changed. Invalidate an old successful preflight
        # before every new check. Otherwise a previously cached image could
        # be uploaded even after the updated pick is rejected.
        # Publishing a combined NBA ticket requires an actual observed
        # bookmaker price AND its ticket identifier. Multiplying authentic
        # single-leg odds is useful for offline analysis, but is not a
        # bookable parlay price and must never reach Telegram as a pick.
        # A single malformed athlete photo, empty source asset or rejected
        # owner render must never abort neighbouring valid picks in the batch.
        # Catch only expected image/validation failures; programmer defects
        # remain visible to CI rather than being silently swallowed.
        try:
            result=cards.build_for_pick(pick)
        except (ValueError, TypeError, OSError) as exc:
            print("OWNER_CARD_RENDER_BLOCKED reason=" + type(exc).__name__,
                  flush=True)
            blocked += 1
            continue
        if _valid_owner_png(result):
            # A structurally valid image is NOT sufficient. In owner release
            # mode, compare the real NBA original masthead pixel-for-pixel
            # against both the approved AND the latest cleaned source plate.
            # This refuses a stale master, an altered crown, and sample-image
            # overlays before any Telegram transport is attempted.
            if is_nba and os.getenv("PH_OWNER_PIXEL_QA", "0").strip() == "1":
                from prop_hunter_owner_pixel_qa import owner_pixel_provenance
                passed, reason = owner_pixel_provenance(pick, result)
                if not passed:
                    print("OWNER_PIXEL_QA_BLOCKED reason=" + reason, flush=True)
                    blocked += 1
                    continue
            # Production will reuse the exact verified artwork bytes from
            # preflight. Never fetch photos or redraw a second time after the
            # decision, which could change the card or hit a transient API.
            try:
                signature=owner_image_signature(pick)
            except (TypeError,ValueError,OverflowError):
                blocked+=1
                continue
            setattr(pick,"_verified_owner_png",bytes(result))
            setattr(pick,"_verified_owner_signature",signature)
            accepted.append(pick)
        else:
            blocked+=1
    return accepted,blocked
