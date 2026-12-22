"""Pure, strict NFL touchdown-count parsing shared by producers and settlers.

No I/O, no network, no DB. A touchdown component is evidence only when it is a
non-negative whole number <= 99 given as an int, a finite whole float, or plain
ASCII decimal text ("2", "2.0"). Percent signs, commas, signs, exponents,
whitespace, NaN/inf, bools and everything else are unknown (None) - never 0.
"""
from __future__ import annotations

import math
import numbers
import re
from typing import Any, Dict, Optional, Tuple

TD_MAX = 99
THRESHOLDS = {"anytime_td": 1, "two_plus_td": 2, "three_plus_td": 3}
COMPONENTS = ("receiving_touchdowns", "rushing_touchdowns")
_TEXT = re.compile(r"[0-9]{1,2}(?:\.0+)?", re.ASCII)


def td_count(value: Any) -> Optional[int]:
    if isinstance(value, (bool, bytes, bytearray)):
        return None
    if isinstance(value, numbers.Integral):
        number = int(value)
    elif isinstance(value, numbers.Real):
        number = float(value)
        if not math.isfinite(number) or number != int(number):
            return None
        number = int(number)
    elif isinstance(value, str) and _TEXT.fullmatch(value):
        number = int(float(value))
    else:
        return None
    return number if 0 <= number <= TD_MAX else None


def decide(receiving: Optional[int], rushing: Optional[int], stat: str) -> Optional[bool]:
    """True = proven win, False = proven loss (both parts observed), None = open."""
    parts = (receiving, rushing)
    if sum(p for p in parts if p is not None) >= THRESHOLDS[stat]:
        return True
    return False if all(p is not None for p in parts) else None


def producer_fields(receiving: Any, rushing: Any) -> Dict[str, Any]:
    """Fields a collector may write: exact aggregates only from two valid parts.

    Partial evidence writes the valid part, a threshold flag only when that part
    alone already proves it (1.0), otherwise None. Nothing is ever defaulted to 0.
    """
    rec, rush = td_count(receiving), td_count(rushing)
    out: Dict[str, Any] = {"receiving_touchdowns": rec, "rushing_touchdowns": rush, "touchdowns": None}
    if rec is not None and rush is not None:
        out["touchdowns"] = rec + rush
    for stat in THRESHOLDS:
        verdict = decide(rec, rush, stat)
        out[stat] = None if verdict is None else float(verdict)
    return out


def _resolve(evidence: Tuple[Optional[int], Optional[int]],
             normalized: Tuple[Optional[int], Optional[int]]) -> Tuple[Optional[int], Optional[int]]:
    """Original evidence wins. A missing/invalid original is never rescued by a
    normalized value, and a valid normalized value that contradicts it is unknown."""
    out = []
    for original, norm in zip(evidence, normalized):
        out.append(None if original is None or (norm is not None and norm != original) else original)
    return out[0], out[1]


def components(gl: Dict[str, Any]) -> Tuple[Optional[int], Optional[int]]:
    """(receiving, rushing) TD counts from the gamelog row's own evidence."""
    normalized = tuple(td_count(gl.get(name)) for name in COMPONENTS)
    raw = gl.get("raw") if isinstance(gl.get("raw"), dict) else {}
    source = str(gl.get("source") or "")
    if source == "nflreadpy":
        return _resolve((td_count(raw.get("receiving_tds")), td_count(raw.get("rushing_tds"))), normalized)
    if source == "espn_nfl_summary":
        cats = raw.get("categories") if isinstance(raw.get("categories"), dict) else {}
        def cell(group):
            entry = cats.get(group)
            return td_count(entry.get("TD")) if isinstance(entry, dict) else None
        return _resolve((cell("receiving"), cell("rushing")), normalized)
    return normalized
