"""Offline-style structural counts for the early-empty path; never select or send."""
import math

from prop_hunter_form_quality import price_sample_rejection, publication_rejection

MAX_ROWS = 500
MODEL_FIELDS = ("gamelog_model_rate", "calibrated_prob", "model_prob",
                "hit_prob", "proj_prob", "gamelog_fair_prob")
FORM_REASONS = frozenset({
    "invalid_price", "longshot_insufficient_form", "incomplete_l15",
    "rejected_model_probability", "insufficient_current_games",
    "missing_exact_line", "mismatched_form_line", "mismatched_form_side",
    "mismatched_recent_form", "recent_form_deterioration",
    "invalid_l15_hits", "mismatched_l15_profile",
})
FORM_FIELDS = ("gamelog_prob_rejected", "gamelog_l15_n", "gamelog_n",
               "gamelog_dd_rate", "gamelog_l15_line",
               "gamelog_l15_direction", "gamelog_l15_hits")
FORM_PROFILE_FIELDS = ("line", "direction")
FORM_PROFILE_WINDOWS = ("l5", "previous", "l15")


def _number(value):
    # Avoid booleans, arbitrary coercion and overflow from giant integers.
    if type(value) not in (int, float) or not -1e12 <= value <= 1e12:
        return None
    return float(value) if math.isfinite(value) else None


def _text_present(value):
    return type(value) is str and 0 < len(value) <= 256 and bool(value.strip())


def _form_fields(features):
    """Only fixed, small scalar fields; do not traverse arbitrary raw receipts."""
    limited = {}
    for key in FORM_FIELDS:
        if key not in features:
            continue
        value = features[key]
        if value is None or type(value) is bool or _text_present(value) or _number(value) is not None:
            limited[key] = value
        else:
            return None
    recent = features.get("recent_form")
    if recent is None:
        return limited
    if type(recent) is not dict:
        return None
    if not recent:
        return limited
    profile = {}
    for key in FORM_PROFILE_FIELDS:
        value = recent.get(key)
        if value is not None and not (_text_present(value) or _number(value) is not None):
            return None
        profile[key] = value
    for window in FORM_PROFILE_WINDOWS:
        if window not in recent:
            continue
        part = recent[window]
        if type(part) is not dict:
            return None
        out = {}
        for key in ("n", "hits"):
            if key not in part:
                continue
            value = part[key]
            if type(value) is bool or _number(value) is None:
                return None
            out[key] = value
        profile[window] = out
    limited["recent_form"] = profile
    return limited


def diagnose(props):
    if type(props) not in (list, tuple):
        return {"status": "unsupported_container"}
    if len(props) > MAX_ROWS:
        return {"status": "row_cap_exceeded", "input_rows": len(props)}
    out = {"status": "structural_only", "input_rows": len(props),
           "rows_examined": 0, "malformed_rows": 0,
           "explicit_observed_price": 0, "fallback_price_label": 0,
           "missing_or_invalid_price_evidence": 0,
           "candidate_model_field_present": 0,
           "fair_probability_field_only": 0, "no_probability_field": 0,
           "explicit_direction_missing": 0, "form_policy_pass": 0,
           "form_rejections": {}}
    def rejected(reason):
        if type(reason) is not str or reason not in FORM_REASONS:
            reason = "unknown_or_malformed_form"
        reasons = out["form_rejections"]
        reasons[reason] = reasons.get(reason, 0) + 1

    for prop in props:
        out["rows_examined"] += 1
        f = getattr(prop, "features", None)
        if type(f) is not dict:
            out["malformed_rows"] += 1
            continue
        odds = _number(getattr(prop, "odds", None))
        bookmaker = f.get("bookmaker") or f.get("book") or getattr(prop, "bookmaker", None)
        valid_price_shape = odds is not None and odds > 1.01 and _text_present(bookmaker)
        observed = f.get("odds_observed")
        if valid_price_shape and observed is True:
            out["explicit_observed_price"] += 1
        elif (valid_price_shape and observed is None
              and type(f.get("price_type")) is str
              and f["price_type"] in {"bookmaker", "observed", "exchange"}):
            out["fallback_price_label"] += 1
        else:
            out["missing_or_invalid_price_evidence"] += 1
        # Field presence is not source verification or model/market eligibility.
        values = [_number(f.get(key)) for key in MODEL_FIELDS]
        fair = _number(f.get("fair_prob"))
        if any(value is not None and 0 < value < 1 for value in values):
            out["candidate_model_field_present"] += 1
        elif fair is not None and 0 < fair < 1:
            out["fair_probability_field_only"] += 1
        else:
            out["no_probability_field"] += 1

        direction = getattr(prop, "direction", None)
        if type(direction) is not str or direction not in {"over", "under", "yes", "no"}:
            out["explicit_direction_missing"] += 1
            continue
        raw_line = getattr(prop, "point", None)
        line = _number(raw_line)
        form = _form_fields(f)
        if form is None or (line is None and raw_line is not None):
            rejected("unknown_or_malformed_form")
            continue
        try:
            reason = price_sample_rejection(form, odds) or publication_rejection(form, line, direction)
        except (TypeError, ValueError, AttributeError, OverflowError):
            reason = "unknown_or_malformed_form"
        if reason is None:
            out["form_policy_pass"] += 1
        else:
            rejected(reason)
    return out
