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


TD_STATS = frozenset({"touchdowns", "receiving_touchdowns", "rushing_touchdowns", "passing_touchdowns"})


def espn_athlete_id(value: Any) -> Optional[str]:
    """Stable ESPN numeric athlete identity, not name or arbitrary placeholder."""
    if isinstance(value, bool) or not isinstance(value, (str, numbers.Integral)):
        return None
    token = str(value)
    return token if re.fullmatch(r"[1-9][0-9]{0,14}", token, re.ASCII) else None


def part(gl: Dict[str, Any], which: str) -> Optional[int]:
    """One source-aware component ("receiving" | "rushing" | "passing") of a gamelog row."""
    name = f"{which}_touchdowns"
    normalized = td_count(gl.get(name))
    raw = gl.get("raw") if isinstance(gl.get("raw"), dict) else {}
    source = str(gl.get("source") or "")
    if source == "nflreadpy_backfill":
        # Earlier 365-day backfills retained only metadata and permissively
        # normalized TDs (including "0%" -> 0). Never trust those counts alone.
        # New rows carry the original cells and the producer's verified native
        # player/game crosswalk; the live L15 projection includes these fields.
        gid = str(raw.get("game_id") or "")
        pid = str(raw.get("player_id") or "")
        if (not re.fullmatch(r"[0-9]{4}_[0-9]{2}_[A-Z]+_[A-Z]+", gid)
                or not re.fullmatch(r"[0-9]{2}-[0-9]+", pid)
                or str(gl.get("game_id") or "") != gid
                or (gl.get("source_game_id") and str(gl["source_game_id"]) != gid)
                or (gl.get("player_id") and str(gl["player_id"]) != pid)
                or not raw.get("normalized_name") or raw["normalized_name"] != gl.get("normalized_name")
                or not raw.get("game_date") or raw["game_date"] != gl.get("game_date")
                or any(gl.get(k) and gl[k] != raw.get(k) for k in ("team", "opponent"))):
            return None
        original = td_count(raw.get(f"{which}_tds"))
    elif source == "nflreadpy":
        original = td_count(raw.get(f"{which}_tds"))
    elif source == "espn_summary" and str(gl.get("league") or "").upper() == "NCAAF":
        cats = raw.get("categories") if isinstance(raw.get("categories"), dict) else {}
        pid = espn_athlete_id(raw.get("athlete_id"))
        category_ids = raw.get("category_athlete_ids")
        if (not pid or not isinstance(category_ids, dict) or category_ids.keys() != cats.keys()
                or any(espn_athlete_id(value) != pid for value in category_ids.values())
                or (gl.get("player_id") is not None and espn_athlete_id(gl["player_id"]) != pid)
                or raw.get("didNotPlay") is True):
            return None
        entries = [entry for key, entry in cats.items()
                   if str(key).lower() == which and isinstance(entry, dict)]
        if len(entries) != 1:
            return None
        entry = entries[0]
        cells = [td_count(entry[k]) for k in ("td","tds","TD","TDS") if k in entry]
        original = cells[0] if cells and all(v is not None and v == cells[0] for v in cells) else None
    elif source == "espn_nfl_summary":
        cats = raw.get("categories") if isinstance(raw.get("categories"), dict) else {}
        entry = cats.get(which)
        original = td_count(entry.get("TD")) if isinstance(entry, dict) else None
    else:
        if which == "passing":
            # Legacy column alias kept by the settler: passing_tds; both present must agree.
            alias = td_count(gl.get("passing_tds"))
            if normalized is None:
                return alias
            return normalized if alias is None or alias == normalized else None
        return normalized
    return None if original is None or (normalized is not None and normalized != original) else original


def components(gl: Dict[str, Any]) -> Tuple[Optional[int], Optional[int]]:
    """(receiving, rushing) TD counts from the gamelog row's own evidence."""
    return part(gl, "receiving"), part(gl, "rushing")


def row_value(gl: Dict[str, Any], stat: str) -> Optional[float]:
    """Exact count for a numeric TD stat, or None when not fully evidenced.

    Never reads a stored aggregate (`touchdowns`) or a bare normalized column for
    legacy sources; `touchdowns` needs both receiving and rushing evidence.
    """
    if stat == "touchdowns":
        rec, rush = components(gl)
        return None if rec is None or rush is None else float(rec + rush)
    if stat in ("receiving_touchdowns", "rushing_touchdowns", "passing_touchdowns"):
        value = part(gl, stat.split("_", 1)[0])
        return None if value is None else float(value)
    raise KeyError(stat)


_TD_MARKET = None


def td_market(leg: Dict[str, Any]) -> bool:
    """True when a ticket leg is a touchdown market (conservative text check, any sport)."""
    import re
    global _TD_MARKET
    if _TD_MARKET is None:
        _TD_MARKET = re.compile(r"touch\s*down|\btds?\b|anytime\s+td", re.I)
    if not isinstance(leg, dict):
        return False
    return any(isinstance(leg.get(k), str) and _TD_MARKET.search(leg[k])
               for k in ("market", "source_market", "prop_type", "selection", "stat_key"))


# ---- leg-bound read-time receipt (formula archive) -----------------------------------------------
import hashlib
import json
import math

RECEIPT_VERSION = 1


def _txt(v) -> str:
    return " ".join(str(v or "").lower().split())


def _first_market(leg: Dict[str, Any]) -> str:
    for key in ("source_market", "market", "prop_type", "selection"):
        if isinstance(leg.get(key), str) and leg[key].strip():
            return leg[key]
    return ""


def _line(leg: Dict[str, Any], binary_ok: bool):
    for key in ("line", "point"):
        v = leg.get(key)
        if isinstance(v, (int, float, str)) and not isinstance(v, bool):
            try:
                f = float(v)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(f):
                return f
    return 0.5 if binary_ok else None


def leg_identity(leg: Dict[str, Any]) -> Dict[str, Any]:
    """The part of a ticket leg that a touchdown result must be bound to."""
    market = _first_market(leg)
    side_values = {_txt(leg[k]) for k in ("direction", "side", "over_under", "pick_side") if leg.get(k)}
    side = next(iter(side_values)) if len(side_values) == 1 else ""
    binary = bool(re.search(r"anytime|^\s*(\d\+?\s*)?(td|touchdown)s?\s*(scorer)?\s*$", market, re.I))
    ids = [_txt(leg.get(k)) for k in ("event_id", "game_id", "source_game_id")]
    return {"player": _txt(leg.get("player") or leg.get("player_name")), "market": _txt(market),
            "line": _line(leg, binary), "side": side,
            "event": next((i for i in ids if i), ""),
            "day": str(leg.get("sent_date") or leg.get("date") or "")[:10]}


def _digest(body: Dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def make_receipt(leg: Dict[str, Any], *, result_id, official_game_id, stat: str, actual) -> Optional[Dict[str, Any]]:
    try:
        actual = float(actual)
    except (TypeError, ValueError, OverflowError):
        return None
    ident = leg_identity(leg)
    if not (math.isfinite(actual) and result_id and official_game_id and ident["player"] and ident["market"]
            and ident["line"] is not None and ident["side"] in ("over", "under", "yes", "no") and ident["event"]):
        return None
    body = {"v": RECEIPT_VERSION, "result_id": str(result_id), "official_game_id": str(official_game_id),
            "stat": stat, "actual": actual, "identity": ident}
    return dict(body, digest=_digest(body))


def _grade(actual: float, line: float, side: str):
    if side in ("yes", "no"):
        hit = actual >= 1 if line <= 0.5 else actual > line
        return "win" if hit == (side == "yes") else "loss"
    if actual == line:
        return "push"
    return "win" if (actual > line) == (side == "over") else "loss"


def receipt_problem(leg: Dict[str, Any], receipt: Any) -> Optional[str]:
    """None when the receipt belongs to exactly this leg (identity, result, game, value, grade)."""
    if not isinstance(receipt, dict) or receipt.get("v") != RECEIPT_VERSION:
        return "no_receipt"
    body = {k: receipt.get(k) for k in ("v", "result_id", "official_game_id", "stat", "actual", "identity")}
    if receipt.get("digest") != _digest(body):
        return "digest"
    stat = receipt.get("stat")
    if not isinstance(stat, str) or (stat not in TD_STATS and stat not in ("anytime_td", "two_plus_td", "three_plus_td")):
        return "stat"
    if receipt["identity"] != leg_identity(leg):
        return "identity_differs_from_leg"
    if not receipt["result_id"] or str(leg.get("settlement_result_id") or "") != receipt["result_id"]:
        return "result_id_not_bound"
    if not receipt["official_game_id"] or str(leg.get("settlement_official_game_id") or "") != receipt["official_game_id"]:
        return "game_not_bound"
    try:
        shown = float(leg.get("actual_value"))
        actual = float(receipt.get("actual"))
    except (TypeError, ValueError, OverflowError):
        return "actual_missing"
    if (isinstance(leg.get("actual_value"), bool) or not isinstance(receipt.get("actual"), (int, float))
            or isinstance(receipt.get("actual"), bool) or not (math.isfinite(shown) and math.isfinite(actual))
            or shown != actual):
        return "actual_differs"
    ident = receipt["identity"]
    if ident["line"] is None or ident["side"] not in ("over", "under", "yes", "no"):
        return "invalid_identity"
    graded = _grade(actual, ident["line"], ident["side"])
    state = {"won": "win", "lost": "loss"}.get(_txt(leg.get("result")), _txt(leg.get("result")))
    return None if graded == state else "grade_differs"
