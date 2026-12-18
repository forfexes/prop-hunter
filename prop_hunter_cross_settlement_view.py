"""Read-only historical formula evidence for the Cross image presentation."""
import re
from prop_hunter_combo_prices import (
    _explicit_formula_legs, _formula_datetime, features, value,
)

def historical_cross_quote(obj, caption):
    """Settlement-only: reuse the exact rendered cross quote when its old legs prove it."""
    f=features(obj)
    kind=str(value(obj,"type","") or "").strip().lower()
    scope=str(value(obj,"combo_scope") or f.get("combo_scope") or "").strip().lower()
    if kind not in {"cross","cross_mix"} and scope!="cross_game":
        return None
    terminal={"win","won","loss","lost","push","void","dnp"}
    if str(value(obj,"result") or "").strip().lower() not in terminal:
        return None
    if not str(value(obj,"settlement_summary") or "").strip():
        return None
    from datetime import datetime, timezone
    clocks=[_formula_datetime(value(leg,"commence_time")) for leg in (value(obj,"leg_details") or [])]
    if not clocks or any(clock is None or clock>=datetime.now(timezone.utc) for clock in clocks):
        return None
    report=_explicit_formula_legs(obj)
    if not report or report[1]!="cross_game":
        return None
    # Require one exact prior displayed formula label. Never read a publisher's
    # bookmaker total, parent price field, or mutable live quote as a fallback.
    labels=re.findall(r"(?im)(?:^| · )(?:FORMELQUOTE|BERECHNETE GESAMTQUOTE)\s*@?(\d+[.,]\d{2})(?=\s*(?:$|·))",str(caption or ""))
    quote=report[0]
    if len(labels)!=1 or labels[0].replace(",",".")!=f"{quote:.2f}":
        return None
    return quote

