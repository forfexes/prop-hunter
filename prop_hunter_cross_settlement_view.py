"""Read-only historical formula evidence for the Cross image presentation."""
import re
import math
from prop_hunter_combo_prices import (
    _explicit_formula_legs, _formula_datetime, features, value,
)

def _measured_terminal_cross(obj):
    """Fail closed for archived decisive-only legs or unsupported DNP/void."""
    aliases={"win":"win","won":"win","loss":"loss","lost":"loss","push":"push"}
    normalize=lambda x: aliases.get(str(x or "").strip().lower())
    if value(obj,"settlement_invalidated") or value(obj,"quote_invalidated"):
        return False
    grades=[]
    for leg in value(obj,"leg_details") or ():
        if value(leg,"settlement_invalidated") or value(leg,"quote_invalidated"):
            return False
        result=normalize(value(leg,"result"))
        side=str(value(leg,"direction") or "").strip().lower()
        actual=value(leg,"actual_value")
        point=value(leg,"point")
        if result is None or side not in {"over","under"} or isinstance(actual,bool) or isinstance(point,bool):
            return False
        try:
            actual, point=float(actual),float(point)
        except (TypeError,ValueError,OverflowError):
            return False
        if not (math.isfinite(actual) and math.isfinite(point)):
            return False
        expected="push" if actual==point else "win" if (actual>point)==(side=="over") else "loss"
        if result!=expected:
            return False
        grades.append(result)
    parent="loss" if "loss" in grades else "win" if "win" in grades else "push"
    return bool(grades and normalize(value(obj,"result"))==parent)


def cross_terminal_label(result):
    return {"win":"Gewonnen","won":"Gewonnen","loss":"Verloren","lost":"Verloren","push":"Push"}.get(
        str(result or "").strip().lower())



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
    if not _measured_terminal_cross(obj):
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


