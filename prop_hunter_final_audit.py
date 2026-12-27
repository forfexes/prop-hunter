"""Pre-publication eligibility and stake gate for all routed Prop Hunter tickets."""
from collections import Counter
from prop_hunter_combo_prices import (
    calculated_combo_quote, formula_reentry_rejection, publishable_extra,
    publishable_extra_reason,
)
from prop_hunter_form_quality import filter_tickets
from prop_hunter_image_publication_gate import pre_match_quote_provenance, single_price_policy
from prop_hunter_stake_policy import apply_ladder_stakes
from prop_hunter_player_fixture_guard import definite_team_fixture_conflict

SINGLE_IDENTITY_FIELDS = ("player", "game", "market", "direction")

KINDS = {"single", "ladder", "betbuilder", "kombi2", "kombi3", "big", "super", "lottery"}


def _text(obj, name):
    value = obj.get(name) if isinstance(obj, dict) else getattr(obj, name, None)
    return value.strip() if isinstance(value, str) else ""


def _nba_team_conflict(obj, fallback_sport=""):
    sport = _text(obj, "source_sport") or _text(obj, "sport") or fallback_sport
    return sport.lower() in {"nba", "basketball_nba"} and definite_team_fixture_conflict(
        _text(obj, "team") or _text(obj, "player_team"), _text(obj, "game"))


def _inspect(pick, kind):
    if kind not in KINDS:
        return "unsupported_ticket_type"
    legs = list(getattr(pick, "leg_details", None) or [])
    if kind == "single":
        if not all(_text(pick, field) for field in SINGLE_IDENTITY_FIELDS):
            return "missing_single_identity"
        if _nba_team_conflict(pick):
            return "player_team_fixture_mismatch"
    else:
        if len(legs) < 2:
            return "missing_leg_identity"
        for leg in legs:
            if not isinstance(leg, dict) or not _text(leg, "market") or not _text(leg, "game"):
                return "missing_leg_identity"
            if _text(leg, "kind") != "team" and not _text(leg, "player"):
                return "missing_leg_player"
            if _nba_team_conflict(leg, _text(pick, "source_sport") or _text(pick, "sport")):
                return "player_team_fixture_mismatch"
    price = calculated_combo_quote(pick)
    if price is None and not publishable_extra(pick):
        return formula_reentry_rejection(pick) or publishable_extra_reason(pick)
    ok, reason = pre_match_quote_provenance(pick, calculated_price=price, league_routed=True)
    if not ok:
        return reason
    if kind == "single":
        ok, reason = single_price_policy(pick)
        if not ok:
            return reason
    valid, rejected = filter_tickets([pick])
    return None if valid else next(iter(rejected), "unverified_form")


def audit_publishable_tips(picks):
    """Return original eligible tickets, reason counts and redacted per-tip audit rows."""
    kept, reasons, rows = [], Counter(), []
    for position, pick in enumerate(picks, start=1):
        kind = _text(pick, "type")
        try:
            reason = _inspect(pick, kind)
            if reason is None and kind == "ladder":
                try:
                    apply_ladder_stakes(pick, require_details=True)
                except (ValueError, TypeError, AttributeError):
                    reason = "ladder_stake_data_mismatch"
        except (ValueError, TypeError, AttributeError, KeyError, OverflowError):
            reason = "malformed_evidence"
        if reason is None:
            kept.append(pick)
        else:
            reasons[reason] += 1
        row = {"position": position, "kind": kind if kind in KINDS else "unknown",
               "eligible": reason is None, "reason": reason or "accepted"}
        if reason == "missing_single_identity":
            row["missing_fields"] = [field for field in SINGLE_IDENTITY_FIELDS
                                     if not _text(pick, field)]
        rows.append(row)
    return kept, dict(reasons), rows
