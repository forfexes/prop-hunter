#!/usr/bin/env python3
"""PROP HUNTER — in-place Telegram settlement reporter.

Source of truth: ``prop_hunter_results`` produced by ``prop_hunter_settler.py``.
The reporter does NOT re-grade games on its own.  It merges settled rows back into
``picks_history.json`` and edits the original Telegram card so ✅/❌/↔️ and the
realised stat/profit appear directly inside the original tip.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import requests
from prop_hunter_basketball_boxscore import unobserved_log
import time

HISTORY = Path("picks_history.json")
TG_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID", "").strip()
SUPABASE_URL = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "").strip()
TIMEOUT = int(os.getenv("PH_RESULTS_HTTP_TIMEOUT", "8"))
LOOKBACK_DAYS = max(1, int(os.getenv("PH_RESULTS_LOOKBACK_DAYS", "4")))
FALLBACK_SUMMARY = os.getenv("PH_RESULTS_FALLBACK_SUMMARY", "0").strip() == "1"

CLOSED = {"win", "won", "loss", "lost", "push", "void"}


def _headers(extra: Optional[dict] = None) -> dict:
    h = {"apikey": SUPABASE_KEY}
    if SUPABASE_KEY and not SUPABASE_KEY.startswith(("sb_secret_", "sb_publishable_")):
        h["Authorization"] = f"Bearer {SUPABASE_KEY}"
    if extra:
        h.update(extra)
    return h


def _norm(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()


def _to_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except Exception:
        return default


def _load_history() -> list:
    if not HISTORY.exists():
        return []
    try:
        data = json.loads(HISTORY.read_text(encoding="utf-8"))
    except Exception as exc:
        # Never interpret a broken history file as an empty history and then
        # overwrite the Telegram IDs from a successful earlier delivery.
        raise RuntimeError("PROP HUNTER history is unreadable; refusing to overwrite it") from exc
    if not isinstance(data, list):
        raise RuntimeError("PROP HUNTER history must be a JSON list; refusing to overwrite it")
    return data


def _save_history(history: list) -> None:
    """Commit a complete valid JSON snapshot atomically in the same directory."""
    import tempfile
    if not isinstance(history, list):
        raise TypeError("PROP HUNTER history must be a list")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(HISTORY.parent),
            prefix=f".{HISTORY.name}.", suffix=".tmp", delete=False,
        ) as handle:
            temporary = handle.name
            json.dump(history, handle, ensure_ascii=False, indent=2, default=str)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, HISTORY)
    except Exception:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass
        raise


def _fetch_results() -> list:
    """Fetch recent settled rows, newest first, without scanning old history forever."""
    if not SUPABASE_URL or not SUPABASE_KEY:
        print("Supabase missing; cannot publish settlement")
        return []
    since = (datetime.now(timezone.utc) - timedelta(days=LOOKBACK_DAYS + 2)).isoformat()
    rows = []
    offset = 0
    page_size = 1000
    while True:
        r = requests.get(
            f"{SUPABASE_URL}/rest/v1/prop_hunter_results",
            headers=_headers(),
            params={
                "select": "*", "settled_at": f"gte.{since}",
                "order": "settled_at.desc,result_id.desc",
                "limit": str(page_size), "offset": str(offset),
            },
            timeout=TIMEOUT,
        )
        if r.status_code != 200:
            raise RuntimeError(f"results fetch HTTP {r.status_code}: {r.text[:250]}")
        page = r.json()
        if not isinstance(page, list):
            raise RuntimeError("results fetch returned a non-list payload")
        rows.extend(page)
        if len(page) < page_size:
            return rows
        offset += page_size


def _result_status(row: dict) -> str:
    return str(row.get("result") or row.get("status") or "").lower().strip()


def _result_pick(row: dict) -> dict:
    raw = row.get("pick_raw")
    return raw if isinstance(raw, dict) else {}


def _commence_dt(p: dict):
    raw = p.get("raw") if isinstance(p.get("raw"), dict) else {}
    value = p.get("commence_time") or raw.get("commence_time")
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _settlement_ready_time(p: dict) -> bool:
    start = _commence_dt(p)
    if start is None:
        day, _event = _result_context(p)
        return bool(day and day < datetime.now(timezone.utc).date().isoformat())
    sport = str(p.get("sport") or p.get("league") or "").upper()
    hours = {
        "MLB": 4.0, "BASEBALL": 4.0, "NFL": 5.0, "NCAAF": 5.0,
        "NBA": 3.5, "WNBA": 3.5, "NCAAB": 3.5, "EUROLEAGUE": 3.5,
        "NHL": 4.0,
    }.get(sport, 4.0)
    return datetime.now(timezone.utc) >= start + timedelta(hours=hours)


def _reset_premature_result(p: dict) -> bool:
    if str(p.get("result") or p.get("status") or "").lower() not in CLOSED:
        return False
    if _settlement_ready_time(p):
        return False
    p["result"] = "pending"
    p["status"] = "pending"
    for key in ("profit", "profit_units", "actual_value", "settled_at", "settlement_note"):
        if key in p:
            p[key] = None
    return True


def _date_of_pick(p: dict) -> str:
    raw = p.get("sent_date") or p.get("date") or p.get("created_at") or ""
    return str(raw)[:10]


def _line_of_pick(p: dict) -> Optional[float]:
    for key in ("line", "point", "prop_line", "threshold"):
        val = _to_float(p.get(key))
        if val is not None:
            return val
    # Last-resort: line embedded in market text.
    nums = re.findall(r"(?<![a-z])(\d+(?:\.\d+)?)", str(p.get("market") or p.get("selection") or "").lower())
    return float(nums[-1]) if nums else None


def _side_of_pick(p: dict) -> str:
    raw = str(p.get("side") or p.get("direction") or p.get("over_under") or "").lower()
    if "under" in raw:
        return "under"
    return "over"


def _signature(p: dict) -> Tuple[str, str, Optional[float], str]:
    from prop_hunter_settler import detect_stat
    market = p.get("source_market") or p.get("market") or p.get("prop_type") or p.get("selection")
    return (
        _norm(p.get("player") or p.get("player_name") or p.get("selection")),
        detect_stat(market) or _norm(market),
        _line_of_pick(p),
        _side_of_pick(p),
    )


def _result_context(p: dict) -> Tuple[str, str]:
    raw = p.get("raw") if isinstance(p.get("raw"), dict) else {}
    event = str(
        p.get("event_id") or p.get("game_id") or p.get("source_game_id")
        or raw.get("source_event_id") or raw.get("event_id") or ""
    ).strip()
    commence = p.get("commence_time") or raw.get("commence_time")
    # Match settlements by the original ticket's publication date, NOT by
    # UTC kickoff date. US evening events often begin after midnight UTC.
    # Results and history preserve sent_date/date (e.g. 16 Nov), while
    # commence_time may be 17 Nov; prioritising kickoff strands combos.
    d = str(p.get("sent_date") or p.get("date") or raw.get("sent_date")
            or raw.get("date") or p.get("created_at") or "")[:10]
    if not d and commence:
        try:
            d = datetime.fromisoformat(str(commence).replace("Z", "+00:00")).date().isoformat()
        except Exception:
            d = str(commence)[:10]
    return d, event


_TD_RESULT_STATS = frozenset({"anytime_td", "two_plus_td", "three_plus_td",
                              "receiving_touchdowns", "rushing_touchdowns", "passing_touchdowns"})


def _td_stat_of_row(row: dict):
    from prop_hunter_settler import detect_stat
    pick = _result_pick(row) or {}
    market = pick.get("source_market") or pick.get("market") or pick.get("prop_type") or pick.get("selection")
    stat = detect_stat(market) if market else None
    return stat if stat in _TD_RESULT_STATS else None


def _td_result_still_proven(row: dict) -> bool:
    """Read-only re-check of an old closed NFL touchdown result.

    A stored result is adopted only if its own stored gamelog snapshot (result_raw) still
    proves the same outcome under today's strict touchdown rules. Synthetic zeros, missing
    or contradicting evidence leave the old record out of the index, so no ticket is
    re-graded or reopened from it. Other markets are untouched; fixture identity is not
    re-judged here (it was bound when the result was written).
    """
    from prop_hunter_settler import detect_stat, line_of_pick, result_for_value, side_of_pick, stat_value
    pick = _result_pick(row) or {}
    market = pick.get("source_market") or pick.get("market") or pick.get("prop_type") or pick.get("selection")
    stat = detect_stat(market) if market else None
    if stat not in _TD_RESULT_STATS:
        return True
    status = _result_status(row)
    if status == "withdrawn" or (status == "void" and _explicit_dnp(row)):
        return True
    gl = row.get("result_raw")
    if not isinstance(gl, dict):
        return False
    value = stat_value(gl, stat)
    if value is None:
        return False
    proven = result_for_value(value, line_of_pick(pick), side_of_pick(pick))
    if not (_status_icon(proven) == _status_icon(status) and proven != "no_result"):
        return False
    # The shown number must be the proven one too (a wrong stored count with the same win/loss, or a
    # raw game/player identity that contradicts the row, is not re-used for any new image or ticket).
    return _td_row_certifiable(row, pick)


def _mlb_pa_result_still_proven(row: dict) -> bool:
    """Do not adopt an old MLB outcome without its required PA or pitcher-outs proof."""
    from prop_hunter_mlb_pa import PA_STATS, count, evidence, batter_k_scope
    from prop_hunter_settler import detect_stat, line_of_pick, result_for_value, side_of_pick, stat_value
    pick = _result_pick(row) or {}
    raw_log = row.get("result_raw") if isinstance(row.get("result_raw"), dict) else {}
    league = str(pick.get("league") or pick.get("sport") or row.get("league") or row.get("sport") or raw_log.get("league") or "").upper()
    if batter_k_scope(pick) == "blocked":
        return False
    stat = detect_stat(pick.get("source_market") or pick.get("market") or pick.get("prop_type") or pick.get("selection"))
    if league not in {"MLB", "BASEBALL"} or (stat not in PA_STATS and stat != "pitcher_outs"):
        return True
    status = _result_status(row)
    if status == "withdrawn" or (status == "void" and _explicit_dnp(row)):
        return True
    gl = row.get("result_raw")
    if not isinstance(gl, dict):
        return False
    if stat == "pitcher_outs":
        if str(row.get("game_id") or "") != str(gl.get("game_id") or ""):
            return False
    else:
        ev = evidence(gl)
        if ev is None or ev[2] == 0 or str(row.get("game_id") or "") != ev[1]:
            return False
    names = {_norm(gl.get(k)) for k in ("player_name", "normalized_name") if gl.get(k)}
    if not names or names != {_norm(pick.get("player") or pick.get("player_name"))}:
        return False
    value = stat_value(gl, stat)
    if value is None or count(row.get("actual_value")) != value:
        return False
    proved = result_for_value(value, line_of_pick(pick), side_of_pick(pick))
    return proved != "no_result" and _status_icon(proved) == _status_icon(status)


def _wnba_result_participation_proven(row: dict) -> bool:
    """Do not re-adopt a WNBA outcome from a retained unplayed/unknown box."""
    from prop_hunter_basketball_boxscore import wnba_measured_participation
    pick = _result_pick(row) or {}
    gl = row.get("result_raw") if isinstance(row.get("result_raw"), dict) else {}
    if not any(str(value or "").upper() == "WNBA" for value in
               (pick.get("league"), pick.get("sport"), row.get("league"), row.get("sport"),
                gl.get("league"), gl.get("sport"))):
        return True
    status = _result_status(row)
    if status == "withdrawn" or (status == "void" and _explicit_dnp(row)):
        return True
    if str(gl.get("league") or gl.get("sport") or "WNBA").upper() != "WNBA":
        return False
    return wnba_measured_participation(gl)


def _unsupported_interception_pick(pick):
    from prop_hunter_settler import unsupported_interception_market
    if not isinstance(pick, dict):
        return False
    raw = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    fields = ("market", "market_key", "source_market", "original_market", "prop_type", "selection", "stat_key")
    return any(unsupported_interception_market(obj.get(key)) for obj in (pick, raw) for key in fields)


def _index_results(rows: Iterable[dict], *, preserve_explicit_dnp=False):
    by_dedup: Dict[Tuple[str, str, str], dict] = {}
    by_signature: Dict[Tuple[Tuple[str, str, Optional[float], str], str, str], dict] = {}
    for row in rows:
        if _unsupported_interception_pick(row) or _unsupported_interception_pick(_result_pick(row)):
            continue
        if (unobserved_log(row.get("result_raw") or {})
                and not (preserve_explicit_dnp and _result_status(row) == "void" and _explicit_dnp(row))):
            row = dict(row, result="withdrawn", actual_value=None, profit=None)
        if _result_status(row) not in CLOSED | {"withdrawn"}:
            continue
        if (not _td_result_still_proven(row) or not _mlb_pa_result_still_proven(row)
                or not _wnba_result_participation_proven(row)):
            continue
        raw = _result_pick(row)
        if not _settlement_ready_time(raw or row):
            continue
        d, event = _result_context(raw or row)
        dedup = str(raw.get("dedup_key") or "").strip()
        dkey = (dedup, d, event)
        if dedup and d and dkey not in by_dedup:
            by_dedup[dkey] = row
        sig = _signature(raw or row)
        skey = (sig, d, event)
        if sig[0] and sig[1] and d and skey not in by_signature:
            by_signature[skey] = row
    return by_dedup, by_signature


def _safe_combo_only_rows(rows):
    groups = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        pick = _result_pick(row)
        if pick.get("_reporter_only") is not True:
            continue
        day,event = _result_context(pick)
        actual = _to_float(row.get("actual_value"))
        if not (day and event and row.get("game_id") and actual is not None):
            continue
        key = (_signature(pick), day, event)
        fingerprint = (str(row["game_id"]), actual, _result_status(row))
        groups.setdefault(key, {}).setdefault(fingerprint, row)
    return [next(iter(candidates.values())) for candidates in groups.values() if len(candidates)==1]


def _fixture_compatible(pick: dict, result_row: dict) -> bool:
    """Match only the original dated fixture, not another same-day appearance."""
    raw = _result_pick(result_row)
    pd, pe = _result_context(pick)
    rd, re = _result_context(raw or result_row)
    if pd and rd and pd != rd:
        return False
    pg, rg = _norm(pick.get("game")), _norm(raw.get("game"))
    if pg and rg and pg != rg:
        return False
    def kickoff(x):
        nested = x.get("raw") if isinstance(x.get("raw"), dict) else {}
        value = x.get("commence_time") or nested.get("commence_time")
        if not value:
            return None
        try:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return dt.astimezone(timezone.utc) if dt.tzinfo else None
        except (TypeError, ValueError, OverflowError):
            return None
    pt, rt = kickoff(pick), kickoff(raw)
    if pt is not None and rt is not None and abs((pt - rt).total_seconds()) > 1800:
        return False
    if pe and re and pe != re:
        # Different provider IDs require independent verification of game
        # AND kickoff. Otherwise same-day fallback could settle a wrong event.
        return bool(pg and rg and pg == rg and pt is not None and rt is not None)
    return True


def _match_result(pick: dict, by_dedup: dict, by_signature: dict) -> Optional[dict]:
    if _unsupported_interception_pick(pick):
        return None
    from prop_hunter_mlb_pa import batter_k_scope
    if batter_k_scope(pick) == "blocked":
        return None
    d, event = _result_context(pick)
    if not d:
        return None
    dedup = str(pick.get("dedup_key") or "").strip()
    if dedup:
        exact = by_dedup.get((dedup, d, event))
        if exact and _fixture_compatible(pick, exact):
            return exact
        # Event ids can differ between a sportsbook and an official stats feed,
        # but the stored result's pick_raw preserves the sportsbook event id.
        # Only allow a date-only fallback when exactly one matching row exists.
        same_day = [row for (dk, rd, _ev), row in by_dedup.items() if dk == dedup and rd == d]
        if len(same_day) == 1 and _fixture_compatible(pick, same_day[0]):
            return same_day[0]

    sig = _signature(pick)
    exact = by_signature.get((sig, d, event))
    if exact and _fixture_compatible(pick, exact):
        return exact
    same_day = [
        row for (rsig, rd, _ev), row in by_signature.items()
        if rd == d and sig[0] and rsig[0] == sig[0] and rsig[1] == sig[1] and rsig[3] == sig[3]
        and (sig[2] is None or rsig[2] is None or abs(float(sig[2]) - float(rsig[2])) < 1e-9)
    ]
    return same_day[0] if len(same_day) == 1 and _fixture_compatible(pick, same_day[0]) else None


def _match_actual_stat(pick: dict, by_signature: dict) -> Optional[dict]:
    """Reuse an official settled actual for another observed line of the same stat.

    Ladder rungs are not always persisted as standalone picks.  A settled row for
    the same player/stat/day still provides the official actual_value needed to
    grade every independently observed ladder threshold.
    """
    from prop_hunter_mlb_pa import batter_k_scope
    if _unsupported_interception_pick(pick) or batter_k_scope(pick) == "blocked":
        return None
    d, _event = _result_context(pick)
    sig = _signature(pick)
    if not d or not sig[0] or not sig[1]:
        return None
    candidates = []
    for (rsig, rd, _ev), row in by_signature.items():
        if rd != d or rsig[0] != sig[0] or rsig[1] != sig[1]:
            continue
        if _result_status(row) not in CLOSED or row.get("actual_value") is None:
            continue
        if not _fixture_compatible(pick, row):
            continue
        candidates.append(row)
    actuals = {_to_float(row.get("actual_value")) for row in candidates}
    actuals.discard(None)
    if len(actuals) != 1:
        return None
    return candidates[0] if candidates else None


def _grade_from_actual(pick: dict, row: dict) -> Optional[str]:
    actual = _to_float(row.get("actual_value"))
    line = _line_of_pick(pick)
    if actual is None or line is None:
        return None
    side = _side_of_pick(pick)
    if abs(actual - line) < 1e-9:
        return "push"
    if side == "under":
        return "win" if actual < line else "loss"
    return "win" if actual > line else "loss"


def _profit_for(pick: dict, status: str) -> float:
    stake = _to_float(pick.get("stake"), 1.0) or 0.0
    odds = _to_float(pick.get("odds"), 0.0) or 0.0
    if status in {"win", "won"}:
        return round(max(0.0, odds - 1.0) * stake, 2)
    if status in {"loss", "lost"}:
        return round(-stake, 2)
    return 0.0


def _reopen_unobserved(pick: dict) -> bool:
    changed = str(pick.get("result") or "pending") != "pending" or pick.get("profit") is not None or pick.get("actual_value") is not None or not pick.get("settlement_invalidated")
    pick.update(result="pending", status="pending", profit=None, actual_value=None, settlement_invalidated=True)
    pick.pop("settlement_legs", None)
    pick.pop("settlement_decisive_leg", None)
    pick.pop("settled_at", None)
    return changed


def _reviewed_nba_inactive_target(pick):
    """Only the two independently reviewed original singles from run #978."""
    return {
        "tyler herro|points over 17.5|17.5|over": (
            "2437", "3397", "tyler herro", "points over 17.5", 17.5, "34976406",
            "milwaukee bucks @ san antonio spurs", "2026-12-22T01:00:00+00:00", "0022600417"),
        "darius garland|assists over 6.5|6.5|over": (
            "2439", "3399", "darius garland", "assists over 6.5", 6.5, "34975441",
            "denver nuggets @ los angeles clippers", "2026-12-22T03:30:00+00:00", "0022600419"),
    }.get(str(pick.get("dedup_key") or ""))


def _reviewed_nba_history_identity(pick, target, *, image=False):
    """Verify the retained history or immutable original photo snapshot itself."""
    if not isinstance(pick, dict) or not target:
        return False
    _id, _message, name, market, line, event, game, start, _nba = target
    if (any(pick.get(k) for k in ("quote_invalidated", "settlement_invalidated", "quality_invalidated",
                                 "legs", "leg_details", "ladder_legs", "picks"))
            or (image and pick.get("type") != "single")
            or any(str(pick[k]).lower() != "single" for k in ("type", "pick_type") if pick.get(k))
            or str(pick.get("market") or "").strip().casefold() != market
            or any(str(pick[k]).strip().casefold() != market for k in ("prop_type", "selection", "market_key") if pick.get(k))
            or isinstance(pick.get("odds"), bool) or isinstance(pick.get("stake"), bool)
            or _to_float(pick.get("odds")) != 1.77 or _to_float(pick.get("stake")) != 1.0):
        return False
    if (str(pick.get("date") or pick.get("sent_date") or "") != "2026-12-21"
            or any(str(pick[k]) != "2026-12-21" for k in ("date", "sent_date") if pick.get(k))
            or (not image and pick.get("id") is not None and str(pick["id"]) != _id)):
        return False
    if image and not all(pick.get(k) is True for k in ("_owner_layered_original_v1",
                    "_owner_single_master_20261122", "_owner_single_centered_20261125")):
        return False
    raw = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    features = pick.get("features") if isinstance(pick.get("features"), dict) else {}
    layers = (pick, raw, features)
    if any(layer.get(k) for layer in layers for k in
           ("quote_invalidated", "settlement_invalidated", "quality_invalidated")):
        return False
    names = {_norm(pick[k]) for k in ("player", "player_name") if pick.get(k)}
    leagues = {str(pick[k]).upper() for k in ("league", "sport", "source_sport") if pick.get(k)}
    fixture = {str(layer["game"]).strip().casefold() for layer in layers if layer.get("game")}
    ids = {str(layer[k]) for layer in layers for k in ("event_id", "game_id", "source_event_id", "source_game_id")
           if layer.get(k) is not None and layer.get(k) != ""}
    sides = {str(pick[k]).strip().lower() for k in ("direction", "side", "over_under", "pick_side") if pick.get(k)}
    points = {_to_float(pick[k]) if not isinstance(pick[k], bool) else None
              for k in ("point", "line", "prop_line", "threshold") if pick.get(k) is not None}
    starts = set()
    for layer in layers:
        value = layer.get("commence_time")
        if value:
            try:
                dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                if dt.tzinfo is None or dt.utcoffset() is None:
                    return False
                starts.add(dt.astimezone(timezone.utc))
            except (TypeError, ValueError, OverflowError):
                return False
    return (names == {name} and leagues == {"NBA"} and fixture == {game} and ids == {event}
            and sides == {"over"} and points == {line}
            and starts == {datetime.fromisoformat(start)})


def _reviewed_nba_inactive_card(card, pick):
    """Exact original chat/message, single pick and immutable visual receipt."""
    target = _reviewed_nba_inactive_target(pick)
    if not target:
        return False
    _id, message, *_tail, nba = target
    return bool(pick.get("reviewed_nba_inactive") == nba
                and pick.get("result") == "void" and pick.get("actual_value") is None
                and _to_float(pick.get("profit")) == 0.0
                and str(card.get("chat_id")) == "-1003861013124"
                and str(card.get("message_id")) == message
                and card.get("media_type") == "photo" and card.get("card_kind") == "single"
                and str(card.get("created_at")) == {
                    "3397": "2026-12-21T15:04:48.943979+00:00",
                    "3399": "2026-12-21T15:04:48.943994+00:00",
                }[message]
                and list(map(str, card.get("pick_keys") or [])) == [pick.get("dedup_key")]
                and not card.get("combo_ids")
                and _reviewed_nba_history_identity(pick, target)
                and _reviewed_nba_history_identity(card.get("image_pick"), target, image=True))


def _reviewed_george_card_proof(pick, result):
    from prop_hunter_settler import _reviewed_george_dnd
    result_pick = result.get("pick_raw") or {}
    source = result.get("result_raw") or {}
    if not isinstance(result_pick, dict) or not isinstance(source, dict):
        return False
    expected = _reviewed_george_dnd(result_pick)
    if str(result_pick.get("id")) in {"2437", "2439"}:
        target = _reviewed_nba_inactive_target(pick)
        return bool(target and target[0] == str(result_pick.get("id"))
                    and expected and source == expected and result.get("actual_value") is None
                    and str(result.get("game_id")) == target[-1] == expected["game_id"]
                    and pick.get("dedup_key") == result_pick.get("dedup_key")
                    and _reviewed_nba_history_identity(pick, target)
                    and _reviewed_nba_history_identity(result_pick, target))
    return bool(expected and source == expected and result.get("actual_value") is None
                and str(result.get("game_id")) == expected["game_id"]
                and str(pick.get("dedup_key")) == result_pick.get("dedup_key")
                and str(pick.get("sent_date") or pick.get("date"))[:10] == "2026-12-16"
                and _norm(pick.get("player") or pick.get("player_name")) == "paul george"
                and _norm(pick.get("market")) == _norm("blocks Under 1.5"))


def _merge_single(pick: dict, result_row: dict) -> bool:
    status = _result_status(result_row)
    if status == "withdrawn":
        return _reopen_unobserved(pick)
    if status not in CLOSED or not _settlement_ready_time(pick):
        return False
    actual = result_row.get("actual_value")
    reviewed = status == "void" and _reviewed_george_card_proof(pick, result_row)
    # Numeric ids may collide across tables. Only the exact reviewed historical
    # single keys need this additional proof path; leave unrelated voids alone.
    new_subject = str(pick.get("dedup_key") or "") in {
        "tyler herro|points over 17.5|17.5|over",
        "darius garland|assists over 6.5|6.5|over",
    } and str(pick.get("date") or pick.get("sent_date") or "") == "2026-12-21"
    if status == "void" and new_subject and not reviewed:
        return False
    new_proof = str(result_row.get("game_id")) if reviewed and new_subject else None
    george_proof = reviewed and not new_subject
    proof_changed = (bool(pick.get("reviewed_george_dnd")) != george_proof
                     or pick.get("reviewed_nba_inactive") != new_proof)
    pick.pop("reviewed_george_dnd", None)
    pick.pop("reviewed_nba_inactive", None)
    if george_proof:
        pick["reviewed_george_dnd"] = True
    if new_proof:
        pick["reviewed_nba_inactive"] = new_proof
    profit = _profit_for(pick, status)
    changed = (
        str(pick.get("result") or "pending").lower() != status
        or pick.get("actual_value") != actual
        or _to_float(pick.get("profit"), 0.0) != profit
    )
    pick.pop("settlement_invalidated", None)
    pick["result"] = "win" if status == "won" else "loss" if status == "lost" else status
    pick["actual_value"] = actual
    pick["profit"] = profit
    pick["settled_at"] = result_row.get("settled_at")
    pick["settlement_source"] = "prop_hunter_results"
    return changed or proof_changed


def _leg_rows(combo: dict) -> list:
    rows = combo.get("leg_details") or combo.get("ladder_legs") or combo.get("legs") or []
    details = [dict(x) for x in rows if isinstance(x, dict)]
    if combo.get("type") == "ladder":
        rungs = combo.get("ladder_legs") or []
        for i, leg in enumerate(details):
            if i < len(rungs) and isinstance(rungs[i], dict):
                leg.update(rungs[i])
            for key in ("player", "player_name", "sport", "league"):
                if not leg.get(key) and combo.get(key):
                    leg[key] = combo[key]
    return details


def _combo_leg_context(combo, source, all_legs, context_picks):
    """Keep Cross fixtures independent, using the same guard as the collector."""
    from prop_hunter_shared_utils import (
        inherit_leg_context, _history_fixture_fields, _history_fixture_conflict,
        _history_parent_fixture_allowed, _history_leg_clock,
    )
    leg = dict(source)
    for key in ("date", "sent_date", "created_at"):
        if not leg.get(key) and combo.get(key):
            leg[key] = combo[key]
    if not leg.get("date") and leg.get("created_at"):
        leg["date"] = str(leg["created_at"])[:10]
    if not (leg.get("sport") or leg.get("league")):
        for key in ("sport", "league"):
            if combo.get(key):
                leg[key] = combo[key]
    if combo.get("type") == "ladder":
        for key in ("commence_time", "event_id", "game_id", "source_game_id", "game"):
            if not leg.get(key) and combo.get(key):
                leg[key] = combo[key]
        return inherit_leg_context(leg, context_picks)
    if _history_fixture_conflict(leg):
        return None
    raw = leg.get("raw") if isinstance(leg.get("raw"), dict) else {}
    fixture = _history_fixture_fields(leg)
    parent = _history_fixture_fields(combo)
    if _history_parent_fixture_allowed(combo, all_legs, parent):
        for key, val in parent.items():
            fixture.setdefault(key, val)
        if not leg.get("commence_time") and not raw.get("commence_time") and combo.get("commence_time"):
            leg["commence_time"] = combo["commence_time"]
    if not fixture:
        return None
    leg.update(fixture)
    if not leg.get("commence_time") and raw.get("commence_time"):
        leg["commence_time"] = raw["commence_time"]
    _history_leg_clock(leg, context_picks or [])
    return leg


def _late_leg_fixture_verified(leg, row):
    """Do not reuse another player's same-day or another game's actual."""
    from prop_hunter_shared_utils import _history_fixture_fields, _history_fixture_conflict, _history_fixture_overlap
    quoted = _result_pick(row)
    if not quoted or _history_fixture_conflict(quoted) or not _fixture_compatible(leg, row):
        return False
    first, second = _history_fixture_fields(leg), _history_fixture_fields(quoted)
    common, conflict = _history_fixture_overlap(first, second)
    if not common or conflict:
        return False
    day, _ = _result_context(leg)
    other_day, _ = _result_context(quoted)
    if not day or day != other_day:
        return False
    if any(first.get(k) and first[k] == second.get(k) for k in ("event_id", "game_id", "source_game_id")):
        return True
    return bool(first.get("game") and second.get("game") and _commence_dt(leg) is not None
                and _commence_dt(leg) == _commence_dt(quoted))


_OFFICIAL_FIXTURE_TEAMS_CACHE = {}


def _official_fixture_teams(game_id, expected_start):
    """Official ESPN matchup for a stored espn_summary row that predates fixture_teams.

    The game id is the one already stored with the observed boxscore; the fetched
    header must carry the same start time. Any failure returns None (never a guess).
    """
    key = str(game_id)
    if key not in _OFFICIAL_FIXTURE_TEAMS_CACHE:
        teams = None
        try:
            from prop_hunter_results_nba import _espn_game_payload  # noqa
            from prop_hunter_settler import _settlement_starts_match
            data, _source = _espn_game_payload(key)
            competition = (((data or {}).get("header") or {}).get("competitions") or [{}])[0]
            names = []
            for competitor in competition.get("competitors") or []:
                info = competitor.get("team") or {}
                row = [str(info[k]) for k in ("displayName", "shortDisplayName", "name", "abbreviation") if info.get(k)]
                if row:
                    names.append(row)
            start = competition.get("date")
            if len(names) == 2 and start:
                teams = (names, start)
        except Exception as exc:
            print("OFFICIAL_FIXTURE_TEAMS_FETCH_FAILED game=%s %s" % (key, type(exc).__name__), flush=True)
            teams = None
        _OFFICIAL_FIXTURE_TEAMS_CACHE[key] = teams
        print("OFFICIAL_FIXTURE_TEAMS game=%s teams=%s start=%s" % (
            key, "n/a" if not teams else "|".join("/".join(t) for t in teams[0]), teams[1] if teams else None), flush=True)
    cached = _OFFICIAL_FIXTURE_TEAMS_CACHE[key]
    if not cached:
        return None
    from prop_hunter_settler import _settlement_starts_match
    try:
        start = datetime.fromisoformat(str(cached[1]).replace("Z", "+00:00"))
    except ValueError:
        return None
    return cached[0] if expected_start and _settlement_starts_match(start, expected_start) else None


def _late_official_fixture_verified(leg, row):
    """NBA rows from different ID namespaces need their own official matchup."""
    quoted = _result_pick(row)
    leg_sport = str(leg.get("sport") or leg.get("league") or "").strip().lower()
    row_sport = str(quoted.get("sport") or quoted.get("league") or row.get("sport") or row.get("league") or "").strip().lower()
    def canonical(sport):
        return {"basketball_nba": "nba"}.get(sport, sport)
    if leg_sport and row_sport and canonical(leg_sport) != canonical(row_sport):
        return False
    if canonical(leg_sport or row_sport) != "nba":
        return True
    from prop_hunter_settler import _strict_fixture_matchup, _strict_fixture_date, _settlement_starts_match
    evidence = row.get("result_raw")
    gid = str(row.get("game_id") or "")
    if not gid or not row.get("result_id"):
        return False
    official_id = ""
    if isinstance(evidence, dict):
        official_id = str(evidence.get("game_id") or evidence.get("source_game_id") or "")
        if official_id and official_id != gid:
            return False
    else:
        evidence = {}
    # Confirmed mixed Builders can contain team markets. Re-run their exact
    # final-score proof rather than treating team data as a player boxscore.
    if evidence.get("source") == "espn_final_team_score":
        from prop_hunter_team_settler import match_final_score
        event = evidence.get("event")
        matched = match_final_score(leg, event) if isinstance(event, dict) else None
        return bool(matched and str(matched.get("game_id")) == gid
                    and _to_float(matched.get("actual_value")) == _to_float(row.get("actual_value")))
    start = _commence_dt(leg)
    raw = evidence.get("raw") if isinstance(evidence.get("raw"), dict) else {}
    official_start = raw.get("start_time_utc") or evidence.get("start_time_utc")
    if official_start and start and not _settlement_starts_match(start, official_start):
        return False
    if evidence.get("game_date") and not _strict_fixture_date(leg, evidence, start):
        return False
    # Reporter-only evidence uses the narrow, official ESPN alias contract
    # already deployed on main. Never extend that exception to ordinary rows.
    fixture_leg = leg
    if quoted.get("_reporter_only") is True:
        from prop_hunter_settler import detect_stat, stat_value
        from prop_hunter_shared_utils import norm_name
        actual = _to_float(row.get("actual_value"))
        stat = detect_stat(quoted.get("market") or quoted.get("prop_type"))
        if (evidence.get("source") != "espn_summary" or not official_id
                or norm_name(leg.get("player") or leg.get("player_name")) != norm_name(evidence.get("player_name"))
                or not (_to_float(evidence.get("minutes"), 0) > 0) or not stat
                or actual is None or _to_float(stat_value(evidence, stat)) != actual):
            return False
        fixture_leg = dict(leg, _reporter_only=True)
        return bool(start and official_start and _settlement_starts_match(start, official_start)
                    and _strict_fixture_date(fixture_leg, evidence, start)
                    and _strict_fixture_matchup(fixture_leg, raw))
    if (not raw.get("fixture_teams") and evidence.get("source") == "espn_summary" and official_start
            and gid != _result_context(leg)[1]):
        official_teams = _official_fixture_teams(gid, official_start)
        if official_teams:
            raw = dict(raw, fixture_teams=official_teams)
            # Official ESPN [name, nickname, abbreviation] triples: books quote
            # "GS Warriors"; allow abbreviation+nickname exactly like the
            # reporter-only contract, still requiring both separate teams.
            fixture_leg = dict(leg, _reporter_only=True)
    if raw.get("fixture_teams") and not _strict_fixture_matchup(fixture_leg, raw):
        return False
    if gid == _result_context(leg)[1]:
        return True
    return bool(start and official_start and _settlement_starts_match(start, official_start)
                and _strict_fixture_matchup(fixture_leg, raw)
                and evidence.get("source") in {"nba_api", "espn_summary", "espn_cdn_boxscore"})



def _explicit_dnp(row):
    """A void is valid only when the result itself documents nonparticipation."""
    raw = row.get("result_raw") if isinstance(row.get("result_raw"), dict) else {}
    inner = raw.get("raw") if isinstance(raw.get("raw"), dict) else {}
    reason = str(row.get("void_reason") or raw.get("void_reason") or "").lower().strip()
    return (reason in {"dnp", "did_not_play"} and row.get("actual_value") is None
            and (raw.get("did_not_play") is True or inner.get("didNotPlay") is True)
            and bool(row.get("game_id") or raw.get("game_id")))


def _explicit_combo_side(leg):
    values = {str(leg[key]).strip().lower() for key in ("direction", "side", "over_under", "pick_side")
              if leg.get(key)}
    text = str(leg.get("market") or leg.get("selection") or "")
    values.update(re.findall(r"\b(over|under)\b", text.lower()))
    binary = re.search(r"\b(yes|no)\s*$", text.lower())
    if binary:
        values.add(binary.group(1))
    return next(iter(values)) if len(values) == 1 and values <= {"over", "under", "yes", "no"} else None


def _combo_grade(leg, row):
    import math
    side = _explicit_combo_side(leg)
    actual, line = _to_float(row.get("actual_value")), _line_of_pick(leg)
    if actual is None or not math.isfinite(actual):
        return None
    if side in {"over", "under"} and line is not None and math.isfinite(line):
        if abs(actual - line) < 1e-9:
            return "push"
        return "win" if (actual > line if side == "over" else actual < line) else "loss"
    if side in {"yes", "no"} and actual in {0, 1}:
        return "win" if (actual == 1) == (side == "yes") else "loss"
    return None


def _fixture_guard_reason(leg, row):
    """Log-only mirror of _late_official_fixture_verified naming the first failing guard."""
    try:
        quoted = _result_pick(row)
        evidence = row.get("result_raw")
        gid = str(row.get("game_id") or "")
        if not gid or not row.get("result_id"):
            raw_evidence = evidence if isinstance(evidence, dict) else {}
            raw = raw_evidence.get("raw") if isinstance(raw_evidence.get("raw"), dict) else {}
            source = raw_evidence.get("source")
            # Fixed retained-result producer labels, not arbitrary source text.
            # The NBA injury-report label also occurs in natural Results #744.
            known_sources = {
                "nba_api", "nba_official_injury_report", "official_nba_final_book",
                "espn_summary", "espn_cdn_boxscore", "espn_summary_backfill",
                "espn_final_team_score", "espn_nfl_summary",
                "nhl_official_api", "nhl_official_boxscore_backfill",
                "nflreadpy", "nflreadpy_backfill",
                "mlb_statsapi", "mlb_statsapi_boxscore_backfill",
                "euroleague_v2_game_stats", "nba_stats_gleague", "espn_gleague_summary",
                "ahl_hockeytech_profile", "shl_statnet_playerreport",
                "sihf_game_player_csv", "sihf_game_goalie_csv",
            }
            source_category = (source if isinstance(source, str) and source in known_sources
                               else "unknown")
            return ("no_game_id_or_result_id gid=%s rid=%s raw_game_id=%s "
                    "raw_source_game_id=%s inner_game_id=%s inner_source_game_id=%s "
                    "source_game_id=%s source=%s") % (
                        bool(gid), bool(row.get("result_id")), bool(raw_evidence.get("game_id")),
                        bool(raw_evidence.get("source_game_id")), bool(raw.get("game_id")),
                        bool(raw.get("source_game_id")), bool(row.get("source_game_id")), source_category)
        if not isinstance(evidence, dict):
            return "no_result_raw"
        official_id = str(evidence.get("game_id") or evidence.get("source_game_id") or "")
        if official_id and official_id != gid:
            return "official_id_differs"
        from prop_hunter_settler import _strict_fixture_matchup, _strict_fixture_date, _settlement_starts_match
        start = _commence_dt(leg)
        raw = evidence.get("raw") if isinstance(evidence.get("raw"), dict) else {}
        official_start = raw.get("start_time_utc") or evidence.get("start_time_utc")
        if official_start and start and not _settlement_starts_match(start, official_start):
            return "start_mismatch leg=%s official=%s" % (start, official_start)
        if evidence.get("game_date") and not _strict_fixture_date(leg, evidence, start):
            return "date_mismatch leg_start=%s game_date=%s" % (start, evidence.get("game_date"))
        if quoted.get("_reporter_only") is True:
            return "reporter_only_contract source=%s" % evidence.get("source")
        if raw.get("fixture_teams") and not _strict_fixture_matchup(leg, raw):
            return "matchup_mismatch teams=%s leg_teams=%s/%s" % (raw.get("fixture_teams"), leg.get("home_team"), leg.get("away_team"))
        if not raw.get("fixture_teams") and official_start:
            _t = _official_fixture_teams(gid, official_start)
            if _t:
                return "backfilled_teams_but_matchup_mismatch game=%s teams=%s" % (leg.get("game"), _t)
            return "backfill_unavailable"
        return "final_clause source=%s start=%s official_start=%s teams=%s" % (
            evidence.get("source"), bool(start), bool(official_start), bool(raw.get("fixture_teams")))
    except Exception as exc:
        return "reason_failed_%s" % type(exc).__name__


def _conflict_reason(leg, row, strict_fixture):
    """Log-only: which exact guard turned a matched official row into a conflict."""
    import math
    if not row:
        return "no_row"
    status = _result_status(row)
    if strict_fixture and not _late_official_fixture_verified(leg, row):
        return "official_fixture_not_verified %s" % _fixture_guard_reason(leg, row)
    if status == "void" and not _explicit_dnp(row):
        return "void_without_explicit_dnp"
    actual = _to_float(row.get("actual_value"))
    if status in CLOSED and (actual is None or not math.isfinite(actual)):
        return "actual_missing"
    try:
        if strict_fixture and status in CLOSED and (
                {"won": "win", "lost": "loss"}.get(status, status) != _combo_grade(leg, row)):
            return "grade_mismatch row=%s actual=%s line=%s side=%s" % (status, actual, _line_of_pick(leg), _explicit_combo_side(leg))
    except Exception:
        return "grade_check_failed"
    return "other"


def _combo_leg_result(leg, by_dedup, by_signature, *, strict_fixture):
    """Distinguish no new observation from a contradictory exact observation."""
    import math
    row = _match_result(leg, by_dedup, by_signature)
    status = _result_status(row) if row else ""
    if row and strict_fixture:
        quoted = _result_pick(row)
        if (not _late_leg_fixture_verified(leg, row)
                or _signature(leg) != _signature(quoted)
                or not _explicit_combo_side(leg)
                or _explicit_combo_side(leg) != _explicit_combo_side(quoted)):
            row, status = None, ""
    if status == "withdrawn":
        return row, status
    if row and strict_fixture and not _late_official_fixture_verified(leg, row):
        return row, "conflict"
    if status == "void":
        return (row, status) if _explicit_dnp(row) else (row, "conflict")
    actual = _to_float(row.get("actual_value")) if row else None
    if status in CLOSED:
        if actual is None or not math.isfinite(actual):
            return row, "conflict"
        if strict_fixture and ({"won": "win", "lost": "loss"}.get(status, status)
                               != _combo_grade(leg, row)):
            return row, "conflict"
        return row, status
    row = _match_actual_stat(leg, by_signature)
    if not row or (strict_fixture and (not _late_leg_fixture_verified(leg, row)
                                      or not _late_official_fixture_verified(leg, row))):
        return None, ""
    actual, line = _to_float(row.get("actual_value")), _line_of_pick(leg)
    if actual is None or line is None or not math.isfinite(actual) or not math.isfinite(line):
        return None, ""
    if strict_fixture:
        if _explicit_combo_side(leg) not in {"over", "under"}:
            return None, ""
        # A conflicting alternate line cannot be a new independent observation.
        if {"won": "win", "lost": "loss"}.get(_result_status(row), _result_status(row)) != _combo_grade(_result_pick(row), row):
            return None, ""
        status = _combo_grade(leg, row)
    else:
        status = _grade_from_actual(leg, row)
    return (row, status) if status in CLOSED else (None, "")


def _td_row_certifiable(row, leg) -> bool:
    """The stored number and identity of a result row must equal what its own result_raw proves.

    * actual_value == stat_value(result_raw) exactly (bool flags -> 1.0/0.0, counts as counts): a wrong
      stored count that happens to grade the same (1 vs. a real 2 or 3) is not certified.
    * result_raw game / player identity, where present, must not contradict the row or the leg.
    Nothing is inferred for absent fields; a wrong or unverifiable number is simply not certified."""
    import math
    from prop_hunter_settler import stat_value
    gl = row.get("result_raw")
    stat = _td_stat_of_row(row)
    if not stat or not isinstance(gl, dict):
        return False
    value = stat_value(gl, stat)
    if value is None:
        return False
    expected = 1.0 if value is True else 0.0 if value is False else value
    try:
        stored, expected = float(row.get("actual_value")), float(expected)
    except (TypeError, ValueError, OverflowError):
        return False
    if isinstance(row.get("actual_value"), bool) or not (math.isfinite(stored) and math.isfinite(expected)):
        return False
    if stored != expected:
        return False
    raw_game = str(gl.get("game_id") or "").strip()
    if raw_game and raw_game != str(row.get("game_id") or "").strip():
        return False
    names = {_norm(gl.get(k)) for k in ("player_name", "normalized_name") if gl.get(k)}
    # Every supplied name must agree; a matching alias cannot conceal a conflicting one.
    if names and names != {_norm(leg.get("player") or leg.get("player_name"))}:
        return False
    return True


def _td_leg_receipt(leg, row, status):
    """Leg-bound proof for a touchdown leg, written only for the exact row this leg was matched to.

    Re-verifies, on the very pair (leg, row): same fixture (_late_leg_fixture_verified and the official
    fixture check used by _combo_leg_result), identical signature (player, stat, line, side), explicit
    equal side, and that the stored gamelog still proves the result under today's strict TD rules.
    Anything less leaves the leg without a receipt (the archive then refuses it)."""
    if status not in CLOSED or status == "void":
        return None
    stat = _td_stat_of_row(row)
    quoted = _result_pick(row)
    if not stat or not quoted or not _td_result_still_proven(row) or not _td_row_certifiable(row, leg):
        return None
    if (not _late_leg_fixture_verified(leg, row) or not _late_official_fixture_verified(leg, row)
            or _signature(leg) != _signature(quoted)
            or not _explicit_combo_side(leg) or _explicit_combo_side(leg) != _explicit_combo_side(quoted)):
        return None
    from prop_hunter_td_parse import make_receipt
    return make_receipt(leg, result_id=row.get("result_id"), official_game_id=row.get("game_id"), stat=stat,
                        actual=row.get("actual_value"))


def _record_combo_leg(leg, row, status):
    if status in {"withdrawn", "conflict"}:
        # A rejected first observation supplies no evidence. Only clear a
        # previously settled leg; untouched, unresolved legs remain sparse.
        if leg.get("result") in CLOSED or leg.get("actual_value") is not None:
            leg.update(result="pending", actual_value=None)
        for key in ("void_reason", "settlement_official_game_id", "settlement_result_id", "settlement_td_proof_v1", "settlement_td_receipt_v1"):
            leg.pop(key, None)
        return
    leg.update(result=status, actual_value=row.get("actual_value"))
    if status == "void":
        leg["void_reason"] = "dnp"
    else:
        leg.pop("void_reason", None)
    # Touchdown legs carry an explicit read-time proof; legs recorded without it (old synthetic
    # zeros) are refused by the formula archive. Never copied from an older leg.
    leg.pop("settlement_td_proof_v1", None)
    leg.pop("settlement_td_receipt_v1", None)
    if _result_pick(row).get("_reporter_only") is True:
        leg["settlement_official_game_id"] = row.get("game_id")
        leg["settlement_result_id"] = row.get("result_id")
    else:
        # Keep a matching old receipt, but never attach a stale one to a correction.
        if leg.get("settlement_result_id") != row.get("result_id") or leg.get("settlement_official_game_id") != row.get("game_id"):
            leg.pop("settlement_result_id", None)
            leg.pop("settlement_official_game_id", None)
    # A receipt is written only when the leg's final settlement ids are exactly this row's ids
    # (ordinary rows without matching ids get none instead of an orphaned receipt).
    if (row.get("result_id") not in (None, "") and row.get("game_id") not in (None, "")
            and leg.get("settlement_result_id") == row.get("result_id")
            and leg.get("settlement_official_game_id") == row.get("game_id")):
        receipt = _td_leg_receipt(leg, row, status)
        if receipt:
            leg["settlement_td_receipt_v1"] = receipt


def _decisive_matches(leg, receipt):
    return (leg.get("player") == receipt.get("player") and leg.get("market") == receipt.get("market")
            and (receipt.get("fixture") == list(_result_context(leg))
                 or (receipt.get("fixture") is None
                     and leg.get("settlement_result_id") == receipt.get("result_id")
                     and leg.get("settlement_official_game_id") == receipt.get("official_game_id")))
            and (receipt.get("line") is None or receipt.get("line") == _line_of_pick(leg))
            and (receipt.get("side") is None or receipt.get("side") == _explicit_combo_side(leg)))


def _combo_snapshot(combo):
    return json.dumps({k: combo.get(k) for k in (
        "result", "profit", "settlement_legs", "leg_details", "ladder_legs",
        "settlement_decisive_leg", "settlement_invalidated", "status")}, sort_keys=True, default=str)


def _archived_formula_profit_is_null(combo):
    """Preserve unknown P/L on explicitly archived, zero-stake formula cards."""
    from prop_hunter_combo_prices import confirmed_ticket

    f = combo.get("features")
    if not isinstance(f, dict):
        return False
    kind = combo.get("type")
    if kind not in ("kombi", "kombi2", "kombi3", "combo", "cross", "cross_mix",
                    "big", "super", "lottery", "builder", "betbuilder"):
        return False
    stake = combo.get("stake")
    return (
        type(stake) in (int, float) and stake == 0
        and combo.get("profit") is None and combo.get("profit_units") is None
        and f.get("price_type") == "calculated_from_leg_odds"
        and combo.get("price_type") in (None, "calculated_from_leg_odds")
        and f.get("combined_odds_observed") is False
        and (combo.get("combined_odds_observed") is None or combo.get("combined_odds_observed") is False)
        and f.get("builder_odds_estimated_from_legs") is True
        and (combo.get("builder_odds_estimated_from_legs") is None or combo.get("builder_odds_estimated_from_legs") is True)
        and f.get("combined_quote_id") is None and combo.get("combined_quote_id") is None
        and not confirmed_ticket(combo)
    )




def _settle_proven_losing_accumulator(combo, legs, by_dedup, by_signature, context_picks):
    """Retain a proven loss only while the decisive observation is still valid."""
    if combo.get("type") == "ladder" or combo.get("quote_invalidated") or combo.get("quality_invalidated"):
        return None
    old = _combo_snapshot(combo)
    prepared, receipts = [], []
    old_decisive = combo.get("settlement_decisive_leg")
    old_decisive = old_decisive if isinstance(old_decisive, dict) else {}
    corrected_decisive = False
    fresh = False
    all_fresh = True
    for source in legs:
        leg = _combo_leg_context(combo, source, legs, context_picks)
        if leg is None:
            prepared.append(dict(source))
            all_fresh = False
            continue
        row, status = (_combo_leg_result(leg, by_dedup, by_signature, strict_fixture=True)
                       if _settlement_ready_time(leg) else (None, ""))
        was_decisive = bool(old_decisive and (
            _decisive_matches(leg, old_decisive)
            or (old_decisive.get("fixture") is None
                and leg.get("player") == old_decisive.get("player")
                and leg.get("market") == old_decisive.get("market")
                and leg.get("actual_value") == old_decisive.get("actual_value"))))
        if row and (status in CLOSED or status in {"withdrawn", "conflict"}):
            _record_combo_leg(leg, row, status)
            fresh = True
            if status in {"loss", "lost"}:
                receipts.append({"player": leg.get("player"), "market": leg.get("market"),
                                 "actual_value": row["actual_value"], "result_id": row.get("result_id"),
                                 "official_game_id": row.get("game_id"), "fixture": list(_result_context(leg)),
                                 "side": _explicit_combo_side(leg), "line": _line_of_pick(leg)})
            elif was_decisive or (source.get("result") in {"loss", "lost"} and not old_decisive):
                corrected_decisive = True
        if status not in CLOSED:
            all_fresh = False
        prepared.append(leg)
    # A missing retrieval-window row is different from an explicit correction.
    decisive = receipts[0] if receipts else None
    if (decisive is None and str(combo.get("result") or "") in {"loss", "lost"}
            and not combo.get("settlement_invalidated") and old_decisive.get("result_id")
            and old_decisive.get("official_game_id") and not corrected_decisive):
        matching = [leg for leg in prepared if _decisive_matches(leg, old_decisive)
                    and not _unsupported_interception_pick(leg)
                    and leg.get("result") in {"loss", "lost"}
                    and leg.get("actual_value") == old_decisive.get("actual_value")
                    and _settlement_ready_time(leg)]
        if len(matching) == 1:
            decisive = dict(old_decisive, fixture=list(_result_context(matching[0])))
    if decisive is None:
        # Fully observed corrections can be regraded by the normal path; an
        # incomplete corrected ticket must not keep an obsolete loss/profit.
        if corrected_decisive and not all_fresh:
            _reopen_unobserved(combo)
            combo.pop("settlement_decisive_leg", None)
            combo["settlement_legs"] = prepared
            if combo.get("leg_details"):
                combo["leg_details"] = prepared
            return old != _combo_snapshot(combo)
        return None
    profit = None if (combo.get("calculated_display_quote") is not None or _archived_formula_profit_is_null(combo)) else round(-(_to_float(combo.get("stake"), 0.0) or 0.0), 2)
    combo.update(result="loss", profit=profit, settlement_decisive_leg=decisive)
    if "status" in combo:
        combo["status"] = "loss"
    combo.pop("settlement_invalidated", None)
    if fresh:
        combo["settlement_legs"] = prepared
        if combo.get("leg_details"):
            combo["leg_details"] = prepared
    return old != _combo_snapshot(combo)


def _settle_combo(combo: dict, by_dedup: dict, by_signature: dict, context_picks=None) -> bool:
    legs = _leg_rows(combo)
    if not legs or combo.get("quote_invalidated") or combo.get("quality_invalidated"):
        return False
    decided=_settle_proven_losing_accumulator(combo,legs,by_dedup,by_signature,context_picks)
    if decided is not None:
        if combo.get("calculated_display_quote") is not None:
            combo["profit"] = None
        return decided
    states = []
    profit = 0.0
    for i, leg in enumerate(legs):
        leg = _combo_leg_context(combo, leg, legs, context_picks)
        if leg is None:
            return False
        legs[i] = leg
        if not _settlement_ready_time(leg):
            if str(combo.get("result") or "pending") in CLOSED:
                return _reopen_unobserved(combo)
            return False
        row, status = _combo_leg_result(leg, by_dedup, by_signature,
                                        strict_fixture=combo.get("type") != "ladder")
        if not row or status not in CLOSED:
            return _reopen_unobserved(combo) if status in {"withdrawn", "conflict"} and str(combo.get("result") or "") in CLOSED else False
        _record_combo_leg(leg, row, status)
        states.append(status)
        if combo.get("type") == "ladder":
            profit += _profit_for(leg, status)
    if combo.get("calculated_display_quote") is not None:
        final = ("loss" if any(s in {"loss", "lost"} for s in states) else
                 "win" if any(s in {"win", "won"} for s in states) else "push")
        profit = None
    elif combo.get("type") == "ladder":
        # Rung profits are 2-decimal amounts; grade the rounded total so binary
        # float noise cannot misclassify an exactly break-even ladder.
        profit = round(profit, 2) + 0.0
        final = "win" if profit > 0 else "loss" if profit < 0 else "push"
    elif any(s in {"loss", "lost"} for s in states):
        final = "loss"
        profit = -(_to_float(combo.get("stake"), 0.0) or 0.0)
    elif all(s in {"win", "won"} for s in states):
        final = "win"
        stake = _to_float(combo.get("stake"), 0.0) or 0.0
        odds = _to_float(combo.get("odds"), 0.0) or 0.0
        profit = (odds - 1.0) * stake
    else:
        # Push/void legs are removed from an accumulator; surviving wins pay.
        winners = [leg for leg in legs if leg["result"] in {"win", "won"}]
        if winners:
            features = combo.get("features") or {}
            scope = combo.get("combo_scope") or features.get("combo_scope")
            if scope != "cross_game":
                # Same-game void-leg repricing requires the bookmaker's price.
                if str(combo.get("result") or "") in CLOSED:
                    changed = _reopen_unobserved(combo)
                    combo.pop("settlement_decisive_leg", None)
                    combo["settlement_legs"] = legs
                    if combo.get("leg_details"):
                        combo["leg_details"] = legs
                    return changed
                return False
            odds = 1.0
            for leg in winners:
                price = _to_float(leg.get("odds"))
                if price is None or price <= 1:
                    if str(combo.get("result") or "") in CLOSED:
                        changed = _reopen_unobserved(combo)
                        combo.pop("settlement_decisive_leg", None)
                        combo["settlement_legs"] = legs
                        if combo.get("leg_details"):
                            combo["leg_details"] = legs
                        return changed
                    return False
                odds *= price
            final = "win"
            profit = (odds - 1.0) * (_to_float(combo.get("stake"), 0.0) or 0.0)
        else:
            final = "push"
            profit = 0.0
    old = _combo_snapshot(combo)
    combo.pop("settlement_invalidated", None)
    combo["result"] = final
    if "status" in combo:
        combo["status"] = final
    if final != "loss":
        combo.pop("settlement_decisive_leg", None)
    combo["profit"] = None if _archived_formula_profit_is_null(combo) else round(profit, 2) if profit is not None else None
    combo["leg_details"] = legs if combo.get("leg_details") else combo.get("leg_details", [])
    combo["settlement_legs"] = legs
    return old != _combo_snapshot(combo)


def _status_icon(status: Any) -> str:
    return {"win": "✅", "won": "✅", "loss": "❌", "lost": "❌", "push": "↔️"}.get(str(status or "").lower(), "")


def _fmt_actual(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Ja" if value else "Nein"
    try:
        f = float(value)
        return f"{f:g}"
    except Exception:
        return str(value)


def _decorate_single(lines: List[str], pick: dict, used: set) -> bool:
    icon = _status_icon(pick.get("result"))
    if not icon:
        return False
    player = _norm(pick.get("player") or pick.get("player_name"))
    if not player:
        return False
    market = _norm(pick.get("market"))
    words = [w for w in market.split() if w not in {"over", "under"}]
    for i, line in enumerate(lines):
        if i in used or player not in _norm(line):
            continue
        # In PROP HUNTER cards the market line immediately follows the player line.
        for j in range(i + 1, min(i + 4, len(lines))):
            nline = _norm(lines[j])
            if words and not all(w in nline for w in words[: min(2, len(words))]):
                continue
            base = lines[j]
            base = re.sub(r"^\s*[✅❌↔️]\s*", "   ", base)
            if "└" in base:
                base = base.replace("└", icon, 1)
            else:
                base = "   " + icon + " " + base.strip()
            # Idempotent: remove previous settlement suffix before writing the fresh one.
            base = re.sub(r"\s+·\s+Ergebnis\s+[^·]+(?:\s+·\s+[+-]?\d+(?:\.\d+)?u)?\s*$", "", base)
            suffix = []
            actual = _fmt_actual(pick.get("actual_value"))
            if actual:
                suffix.append(f"Ergebnis {actual}")
            profit = _to_float(pick.get("profit"), 0.0) or 0.0
            suffix.append(f"{profit:+.2f}u")
            lines[j] = base + " · " + " · ".join(suffix)
            used.update({i, j})
            return True
    return False


def _decorate_combo(lines: List[str], combo: dict, used: set) -> bool:
    icon = _status_icon(combo.get("result"))
    if not icon:
        return False

    if combo.get("type") == "ladder":
        legs = combo.get("settlement_legs") or combo.get("ladder_legs") or []
        changed = False
        for leg in legs:
            leg_icon = _status_icon(leg.get("result"))
            if not leg_icon:
                continue
            market = _norm(leg.get("market") or leg.get("selection") or "")
            odds = _to_float(leg.get("odds"))
            for i, line in enumerate(lines):
                if i in used or not line.lstrip().startswith(("•", "✅", "❌", "↔️")):
                    continue
                nline = _norm(line)
                market_words = [w for w in market.split() if w not in {"over","under"}]
                if market_words and not all(w in nline for w in market_words[:min(3,len(market_words))]):
                    continue
                if odds is not None and f"@{odds:.2f}" not in line and f"@{odds:.1f}" not in line:
                    continue
                clean = re.sub(r"^[•✅❌↔️]\s*", "", line.lstrip())
                clean = re.sub(r"\s+·\s+Ergebnis\s+[^·]+(?:\s+·\s+[+-]?\d+(?:\.\d+)?u)?\s*$", "", clean)
                actual = _fmt_actual(leg.get("actual_value"))
                profit = _profit_for(leg, str(leg.get("result") or ""))
                suffix = f" · Ergebnis {actual}" if actual else ""
                suffix += f" · {profit:+.2f}u"
                prefix = line[:len(line)-len(line.lstrip())]
                lines[i] = f"{prefix}{leg_icon} {clean}{suffix}"
                used.add(i)
                changed = True
                break
        return changed

    odds = _to_float(combo.get("odds"))
    # Locate by odds first; combo text can contain several player names.
    tokens = []
    if odds is not None:
        tokens = [f"@{odds:.2f}", f"@{odds:.1f}"]
    for i, line in enumerate(lines):
        if i in used:
            continue
        stripped = line.lstrip()
        if not stripped.startswith(("•", "🚀", "✅", "❌", "↔️")):
            continue
        if tokens and not any(t in line for t in tokens):
            continue
        clean = re.sub(r"^[•🚀✅❌↔️]\s*", "", stripped)
        profit = _to_float(combo.get("profit"), 0.0) or 0.0
        prefix = line[: len(line) - len(stripped)]
        lines[i] = f"{prefix}{icon} {clean} · {profit:+.2f}u"
        used.add(i)
        return True
    return False


def _decorate_card(card: dict, picks: list, combos: list) -> Optional[str]:
    original = str(card.get("text") or "")
    if not original:
        return None
    lines = original.splitlines()
    used = set()
    pick_by_key = {str(p.get("dedup_key")): p for p in picks if p.get("dedup_key")}
    combo_by_id = {str(c.get("combo_id")): c for c in combos if c.get("combo_id")}
    selected_picks = [pick_by_key[k] for k in map(str, card.get("pick_keys") or []) if k in pick_by_key]
    selected_combos = [combo_by_id[k] for k in map(str, card.get("combo_ids") or []) if k in combo_by_id]

    invalid = [x for x in selected_picks + selected_combos if x.get("quote_invalidated") or x.get("quality_invalidated")]
    if invalid:
        # Preserve the original quote as evidence, but retract its recommendation
        # and all associated EV/probability claims. No sporting loss or void.
        names = "; ".join(str(x.get("player") or "") for x in invalid)
        clean = [ln for ln in lines if not ln.strip().startswith("🏁 Auswertung:")
                 and not ("EV" in ln or "Prob " in ln)]
        reasons = "; ".join(dict.fromkeys(str(x.get("quality_invalidation_reason") or x.get("quote_invalidation_reason") or "Quote/EV ungültig") for x in invalid))
        warning = "⚠️ TIPP ZURÜCKGEZOGEN\n" + reasons + "\n" + names
        text = warning + "\n\n" + "\n".join(clean) + "\n🏁 Auswertung: zurückgezogen · von der Tippstatistik ausgeschlossen"
        return text if len(text) <= 4096 else None

    if any(p.get("reviewed_nba_inactive") for p in selected_picks):
        if (len(selected_picks) != 1 or selected_combos
                or sum(p.get("dedup_key") == selected_picks[0].get("dedup_key") for p in picks) != 1
                or not _reviewed_nba_inactive_card(card, selected_picks[0])):
            return None
        clean = [line for line in lines if not line.strip().startswith("🏁 Auswertung:")]
        text = "\n".join(clean) + "\n🏁 Auswertung: Nicht eingesetzt · Void · 0.00u"
        return text if len(text) <= 1024 else None

    if (str(card.get("message_id")) == "3244" and len(selected_picks) == 1
            and str(card.get("chat_id")) == "-1003861013124"
            and not selected_combos and not card.get("combo_ids")
            and card.get("media_type") == "photo" and card.get("image_pick")
            and selected_picks[0].get("result") == "void"
            and selected_picks[0].get("reviewed_george_dnd") is True):
        clean = [line for line in lines if not line.strip().startswith("🏁 Auswertung:")]
        text = "\n".join(clean) + "\n🏁 Auswertung: Nicht eingesetzt · Void · 0.00u"
        return text if len(text) <= 1024 else None

    edited = 0
    for p in selected_picks:
        edited += int(_decorate_single(lines, p, used))
    for c in selected_combos:
        edited += int(_decorate_combo(lines, c, used))
    # Some legacy cards use a different line layout. Still edit the ORIGINAL
    # Telegram message with a verified per-selection settlement appendix.
    # Never infer a result from the card text or from an unmatched selection.
    if not edited:
        if not any(_status_icon(x.get("result")) for x in selected_picks + selected_combos):
            # Preserve a previously graded card's pending count when a result
            # was reopened; never resurrect a premature win.
            if not (card.get("settlement_text") and (selected_picks or selected_combos)):
                return None
        details = []
        for pick in selected_picks:
            icon = _status_icon(pick.get("result"))
            if icon:
                name = str(pick.get("player") or pick.get("player_name") or "Spieler")
                market = str(pick.get("market") or "")
                actual = _fmt_actual(pick.get("actual_value"))
                units = _to_float(pick.get("profit"), 0.0) or 0.0
                details.append(f"{icon} {name} {market}" + (f" · Ergebnis {actual}" if actual else "") + f" · {units:+.2f}u")
        for combo in selected_combos:
            icon = _status_icon(combo.get("result"))
            if icon:
                label = str(combo.get("type") or "Builder").title()
                units = _to_float(combo.get("profit"), 0.0) or 0.0
                details.append(f"{icon} {label} · {units:+.2f}u")
        if details:
            lines = [ln for ln in lines if not ln.strip().startswith("🏁 Auswertung:") and not ln.strip().startswith("🏁 Details:")]
            insert_at = next((i for i, ln in enumerate(lines) if ln.strip() == "@prophunter"), len(lines))
            lines[insert_at:insert_at] = ["🏁 Details:"] + details

    closed = [p for p in selected_picks if _status_icon(p.get("result"))]
    closed += [c for c in selected_combos if _status_icon(c.get("result"))]
    wins = sum(str(x.get("result")).lower() in {"win", "won"} for x in closed)
    losses = sum(str(x.get("result")).lower() in {"loss", "lost"} for x in closed)
    pushes = sum(str(x.get("result")).lower() == "push" for x in closed)
    total_expected = len(selected_picks) + len(selected_combos)
    pending = max(0, total_expected - len(closed))
    profit = sum(_to_float(x.get("profit"), 0.0) or 0.0 for x in closed)
    summary = f"🏁 Auswertung: {wins}✅ {losses}❌"
    if pushes:
        summary += f" {pushes}↔️"
    if pending:
        summary += f" {pending}⏳"
    summary += f" · {profit:+.2f}u"

    # Remove an older summary if the card is being updated a second time.
    lines = [ln for ln in lines if not ln.strip().startswith("🏁 Auswertung:")]
    insert_at = next((i for i, ln in enumerate(lines) if ln.strip() == "@prophunter"), len(lines))
    lines.insert(insert_at, summary)
    text = "\n".join(lines)
    return text if len(text) <= 4096 else None


def _card_visual_text(card: dict, picks: list, combos: list, *, allow_pending_design=True) -> Optional[str]:
    """Allow pending PHOTO-only design edits without inventing a settlement.

    The settlement formatter intentionally returns None for still-open tickets;
    visual redesigns nevertheless need the original safe card text. Never use
    this fallback for closed, withdrawn, invalidated, or partly graded tickets.
    """
    decorated=_decorate_card(card,picks,combos)
    if decorated:
        return decorated
    if card.get("media_type")!="photo" or not card.get("image_pick"):
        return None
    linked=_card_pick(card,picks,combos)
    if not linked or linked.get("quality_invalidated") or linked.get("quote_invalidated"):
        return None
    if str(linked.get("result") or "pending").lower() != "pending":
        return None
    # A pending formula cannot enter archived-result rendering: the original
    # quote is historical, and there is no terminal outcome to render. Keep
    # explicit visual migrations, and leave settlement/retraction paths intact.
    if (not allow_pending_design and linked.get("calculated_display_quote") is not None
            and str(linked.get("type") or "").lower() not in {"single", "longshot", "ladder"}):
        return None
    for leg in (linked.get("settlement_legs") or linked.get("leg_details") or []):
        if isinstance(leg,dict) and str(leg.get("result") or "pending").lower()!="pending":
            return None
    # A pending original photo may be edited in-place; this is not a result.
    original=str(card.get("settlement_text") or card.get("text") or "")
    return original if original and len(original)<=4096 else None


def _image_upgrade_due(card, day):
    if card.get("image_settlement_version")==1:return False
    if card.get("media_type")=="photo" or card.get("image_pick"):return True
    # Photo delivery was introduced on 2026-11-04. Older unmarked cards
    # are text messages; don't probe hundreds of already settled messages.
    return str(day)>=os.getenv("PH_LEGACY_PHOTO_SINCE","2026-11-04")


def _card_pick(card,picks,combos):
    """Recover presentation only from the exact scoped history object."""
    sources=[dict(p,type="single") for p in picks if str(p.get("dedup_key")) in set(map(str,card.get("pick_keys") or []))]
    sources += [c for c in combos if str(c.get("combo_id")) in set(map(str,card.get("combo_ids") or []))]
    if len(sources)!=1:return None
    obj=dict(sources[0])
    obj["point"]=obj.get("point",obj.get("line"))
    obj["direction"]=obj.get("direction") or obj.get("side") or "over"
    obj["sport"]=obj.get("sport") or obj.get("league")
    if obj.get("type")=="ladder":obj["picks"]=obj.get("ladder_legs") or []
    return obj


def _legacy_ladder_settled_rungs(image_pick, linked):
    """Overlay grades only when original, history and verified rungs bind exactly."""
    import math
    old = image_pick.get("leg_details") or image_pick.get("picks") or image_pick.get("ladder_legs")
    archived = linked.get("ladder_legs")
    settled = linked.get("settlement_legs")
    if (any(linked.get(k) for k in ("settlement_invalidated", "quote_invalidated", "quality_invalidated"))
            or not all(isinstance(v, list) for v in (old, archived, settled))
            or not 2 <= len(old) == len(archived) == len(settled) <= 12):
        return None

    def native_identity(leg, parent):
        # Compare explicit IDs, not a name-derived athlete identity. Native
        # namespace fields distinguish independently assigned provider IDs.
        def layers(obj):
            return [obj] + [obj[k] for k in ("raw", "features") if isinstance(obj.get(k), dict)]

        def clean(value):
            if isinstance(value, bool) or not isinstance(value, (str, int)):
                raise ValueError("invalid native ID")
            value = str(value).strip()
            if not value or value.lower() in ("none", "null", "nan", "inf", "unknown", "0", "-1") or any(c.isspace() for c in value):
                raise ValueError("invalid native ID")
            return value

        all_layers = layers(leg) + layers(parent)
        athlete = {}
        events = set()
        event_sources = set()
        try:
            for data in all_layers:
                for name, namespace in (
                    ("nba_player_id", "nba"), ("nhl_player_id", "nhl"),
                    ("mlbam_player_id", "mlbam"), ("mlb_player_id", "mlbam"),
                    ("espn_player_id", "espn"), ("espn_athlete_id", "espn"),
                    ("nflverse_player_id", "nflverse"),
                ):
                    if data.get(name) is not None:
                        value = clean(data[name])
                        if namespace in {"nba", "nhl", "mlbam", "espn"} and (not value.isascii() or not value.isdigit() or int(value) <= 0):
                            return None
                        athlete.setdefault(namespace, set()).add(value)
                generic = [clean(data[k]) for k in ("player_id", "athlete_id", "source_player_id", "person_id")
                           if data.get(k) is not None]
                if generic:
                    sources = {clean(data[k]).lower() for k in ("player_id_source", "athlete_id_source", "player_provider", "player_id_provider")
                               if data.get(k) is not None}
                    # Generic aliases without a namespace are not independent proof.
                    if len(sources) != 1:
                        return None
                    namespace = next(iter(sources))
                    athlete.setdefault(namespace, set()).update(generic)
                for field in ("event_id", "game_id", "source_game_id", "source_event_id"):
                    if data.get(field) is not None:
                        events.add(clean(data[field]))
                for field in ("event_source", "fixture_source", "event_provider", "source_event_provider", "fixture_provider", "fixture_namespace", "event_namespace"):
                    if data.get(field) is not None:
                        event_sources.add(clean(data[field]).lower())
        except ValueError:
            return None
        if (not athlete or any(len(values) != 1 for values in athlete.values())
                or len(events) != 1 or len(event_sources) != 1):
            return None
        # At least one athlete ID must have been independently persisted
        # on this leg; don't synthesize leg identity from the parent name/ID.
        if not any(k in layer and layer[k] is not None for layer in layers(leg)
                   for k in ("nba_player_id", "nhl_player_id", "mlbam_player_id", "mlb_player_id",
                             "espn_player_id", "espn_athlete_id", "nflverse_player_id",
                             "player_id", "athlete_id", "source_player_id", "person_id")):
            return None
        return (tuple(sorted((ns, next(iter(ids))) for ns, ids in athlete.items())),
                next(iter(events)), tuple(sorted(event_sources)))

    def key(leg, parent):
        if not isinstance(leg, dict):
            return None
        native = native_identity(leg, parent)
        if native is None:
            return None
        row = dict(leg)
        # One-player ladder may inherit its own archived fixture, never another.
        for field in ("game", "event_id", "game_id", "source_game_id",
                      "date", "sent_date", "created_at", "commence_time",
                      "player", "sport"):
            if not row.get(field) and parent.get(field):
                row[field] = parent[field]
        day, event = _result_context(row)
        parent_day, parent_event = _result_context(parent)
        if ((parent_day and day != parent_day) or (parent_event and event != parent_event)
                or any(parent.get(f) and row.get(f) and _norm(parent[f]) != _norm(row[f])
                       for f in ("player", "game", "sport"))
                or (_commence_dt(parent) is not None and _commence_dt(row) != _commence_dt(parent))):
            return None
        numeric = [row[k] for k in ("line", "point", "prop_line", "threshold", "odds", "stake") if k in row and row[k] is not None]
        if any(isinstance(v, bool) or _to_float(v) is None or not math.isfinite(_to_float(v)) for v in numeric):
            return None
        lines = {_to_float(row[k]) for k in ("line", "point", "prop_line", "threshold") if row.get(k) is not None}
        if len(lines) != 1:
            return None
        line, odds = next(iter(lines)), _to_float(row.get("odds"))
        side = _explicit_combo_side(row)
        stake = _to_float(row.get("stake"))
        player = " ".join(str(row.get("player") or "").casefold().split())
        market = " ".join(str(row.get("market") or "").casefold().split())
        game = _norm(row.get("game"))
        sport = _norm(row.get("sport"))
        start = _commence_dt(row)
        if (not all((day, event, side, player, market, game, sport, start))
                or line is None or odds is None or odds <= 1 or stake is None or stake <= 0
                or not math.isfinite(line) or not math.isfinite(odds) or not math.isfinite(stake)):
            return None
        return day, event, game, start, sport, player, market, line, side, native, odds, stake

    result, seen = [], set()
    for o, a, s in zip(old, archived, settled):
        identity = key(o, image_pick)
        if (identity is None or identity != key(a, linked) or identity != key(s, linked)
                or identity[:-2] in seen):
            return None
        seen.add(identity[:-2])
        status = str(s.get("result") or "").lower()
        actual = s.get("actual_value")
        if status == "void":
            if actual is not None or s.get("void_reason") not in ("dnp", "did_not_play"):
                return None
        elif status in ("win", "won", "loss", "lost", "push"):
            if isinstance(actual, bool) or not isinstance(actual, (int, float)) or not math.isfinite(actual):
                return None
            side, line = identity[8], identity[7]
            if side not in ("over", "under"):
                return None
            if (identity[4] in {"nba", "wnba", "basketball nba", "basketball wnba"}
                    and (actual < 0 or line < 0)):
                return None
            if s.get("void_reason"):
                return None
            expected = ("push" if actual == line else "win"
                        if (actual > line if side == "over" else actual < line) else "loss")
            if expected != {"won": "win", "lost": "loss"}.get(status, status):
                return None
        else:
            return None
        if any(o.get(field) not in (None, "", s.get(field))
               for field in ("result", "actual_value", "void_reason")
               if not (field == "result" and o.get(field) == "pending")):
            return None
        # Keep archived pick presentation and prices; attach only verified grade.
        rung = dict(o)
        for field in ("result", "actual_value", "void_reason"):
            if field in s:
                rung[field] = s[field]
        result.append(rung)
    profit = round(sum(_profit_for(rung, rung["result"]) for rung in result), 2)
    expected_parent = "win" if profit > 0 else "loss" if profit < 0 else "push"
    if (str(linked.get("result") or "").lower() != expected_parent
            or _to_float(linked.get("profit")) != profit):
        return None
    return result


def _card_visual_with_history(image_pick: dict, linked: dict) -> dict:
    """Keep the original layout and use the linked, evidence-bearing legs."""
    visual = dict(image_pick)
    visual.pop("_legacy_ladder_proof_unverified", None)
    for key in ("result", "actual_value", "profit", "leg_details", "ladder_legs", "settlement_decisive_leg"):
        if key in linked:
            visual[key] = linked[key]
    for key in ("commence_time", "game_date", "date"):
        if not visual.get(key) and linked.get(key):
            visual[key] = linked[key]
    if linked.get("reviewed_nba_inactive") and linked.get("result") == "void" and linked.get("actual_value") is None:
        target = _reviewed_nba_inactive_target(linked)
        if (target and linked["reviewed_nba_inactive"] == target[-1]
                and _reviewed_nba_history_identity(linked, target)
                and _reviewed_nba_history_identity(image_pick, target, image=True)):
            # An explicit inactive report is nonparticipation, not a measured zero.
            visual["void_reason"] = "dnp"
    if visual.get("type") == "ladder":
        if str(linked.get("result") or "").lower() in CLOSED and not linked.get("leg_details"):
            verified = _legacy_ladder_settled_rungs(image_pick, linked)
            if verified is None:
                visual["_legacy_ladder_proof_unverified"] = True
            else:
                visual["leg_details"] = verified
        elif not visual.get("leg_details") and linked.get("ladder_legs"):
            visual["leg_details"] = linked["ladder_legs"]
    return visual


_EDIT_STATE = {"gone": False, "reason": "", "gateway_unavailable": False, "unchanged": False}


def _strict_owner_approval() -> bool:
    """Keep the photo-immutability rule on even in older scheduled workflows.

    Older results runs already set PH_NBA_OWNER_ORIGINALS=1 but may predate
    the separate all-sport env flag. The safe default MUST be strict when the
    user's owner originals are required.
    """
    flag=os.getenv("PH_OWNER_APPROVED_ALL_SPORTS")
    if flag is not None:
        return flag.strip()=="1"
    return os.getenv("PH_NBA_OWNER_ORIGINALS","0").strip()=="1"


def _recent_owner_visual_window(card, slate_date, *, now_utc=None) -> bool:
    """Today's Telegram photo may belong to YESTERDAY's US sports slate.

    Only photo messages genuinely published within 36 hours are eligible for
    today's owner-original visual refresh. History timestamp is UTC, while
    betting slate date may be the previous day in Switzerland.
    """
    from zoneinfo import ZoneInfo
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("UTC-aware current time required")
    now = now.astimezone(timezone.utc)
    value = str(card.get("created_at") or "").strip() if isinstance(card, dict) else ""
    if value:
        try:
            published = datetime.fromisoformat(value.replace("Z", "+00:00"))
            if published.tzinfo is None or published.utcoffset() is None:
                return False
            age = (now - published.astimezone(timezone.utc)).total_seconds()
            return 0 <= age <= 36 * 3600
        except (TypeError, ValueError, OverflowError):
            return False
    # Older records with no authenticated message creation timestamp are only
    # eligible when their OWN slate date is the current Swiss date.
    return str(slate_date or "")[:10] == now.astimezone(
        ZoneInfo("Europe/Zurich")
    ).date().isoformat()


def _verified_owner_rung_refresh_due(card, source, slate_day, version=3, *, now_utc=None) -> bool:
    """Permit in-place stage-result refresh ONLY for recent owner-origin photos.

    Keeps all historic screenshot images unchanged.  Results must be verified
    for at least one saved Ladder leg; a proposed tip is not a settlement.
    """
    if not isinstance(card,dict) or not isinstance(source,dict):
        return False
    if card.get("media_type") != "photo":
        return False
    image_pick=card.get("image_pick")
    if (not isinstance(image_pick,dict)
            or image_pick.get("_owner_layered_original_v1") is not True):
        return False
    if source.get("type") != "ladder":
        return False
    if str(source.get("result") or "pending").lower() not in CLOSED:
        return False
    if not any(isinstance(l,dict) and l.get("result") is not None
               for l in (source.get("leg_details") or [])):
        return False
    try:
        if int(card.get("ladder_rung_version") or 0) >= version:
            return False
    except (TypeError,ValueError,OverflowError):
        return False
    return _recent_owner_visual_window(card, slate_day, now_utc=now_utc)


def _nfl_nhl_card_leagues(image_pick):
    from prop_hunter_image_cards import league_of
    if not isinstance(image_pick, dict):
        return set()
    leagues = [league_of(image_pick.get(key)) for key in ("source_sport", "sport", "league")]
    return {league for league in leagues if league and league[1] in ("nfl", "nhl")}


def _original_photo_caption_only(image_pick) -> bool:
    """Preserve the SAME Telegram photo: results update its caption only."""
    if isinstance(image_pick, dict):
        # Historic NFL/NHL photos cannot prove that a current-renderer PNG
        # was sent. Keep the same media and publish only the result caption.
        # A design version or inferred date is not a send-time provenance stamp.
        routed = _nfl_nhl_card_leagues(image_pick)
        if routed:
            from prop_hunter_image_publication_gate import sport_card_enabled
            if (len(routed) != 1
                    or image_pick.get("_verified_nfl_nhl_master_photo_v1") is not True
                    or not sport_card_enabled(next(iter(routed)))):
                return True
        # New verified master photos can show the result in the same photo.
        if (os.getenv("PH_MASTER_CARDS", "1") != "0"
                and os.getenv("PH_MASTER_SETTLE_IMAGE", "1") != "0"):
            return False
    # The old overlay/screenshot compositor must NEVER modify Telegram
    # media. Only NEW photos explicitly tagged after a pixel-verified
    # layered source render can receive a result inside the SAME photo.
    # Historic screenshots (even if card_design_version=5) stay caption-only.
    if os.getenv("PH_BLOCK_OVERPAINTED_MASTERS", "0").strip() == "1":
        if (not isinstance(image_pick,dict)
                or image_pick.get("_owner_layered_original_v1") is not True
                or os.getenv("PH_ALLOW_VERIFIED_LAYERED_OWNER", "0").strip() != "1"
                or os.getenv("PH_OWNER_PIXEL_QA", "0").strip() != "1"):
            return True
        from prop_hunter_nba_owner_bridge import _layered_owner_release_ready
        if not _layered_owner_release_ready():
            return True
    if not _strict_owner_approval():
        return False
    if not isinstance(image_pick,dict):
        return True
    # Historical NBA composites without a real, identified bookmaker ticket
    # must preserve the ORIGINAL Telegram photo. Edit the same message's
    # caption only, never repaint its old estimated total.
    from prop_hunter_combo_prices import publishable_extra
    if not publishable_extra(image_pick):
        return True
    from prop_hunter_image_cards import league_of
    hint=(image_pick.get("source_sport") or image_pick.get("sport")
          or image_pick.get("league"))
    league=league_of(hint)
    if not league or league[1] != "nba":
        return True
    for leg in image_pick.get("leg_details") or []:
        sport=leg.get("sport") if isinstance(leg,dict) else getattr(leg,"sport",None)
        if sport is None:
            continue
        linked=league_of(sport)
        if not linked or linked[1] != "nba":
            return True
    return False


def _settlement_text_signature(text):
    """Compare settled meaning alone, not formatting or visual upgrades."""
    summary, outcomes = None, []
    for line in str(text or "").splitlines():
        line = line.strip()
        if line.startswith("🏁 Auswertung:") and re.search(r"\d+[✅❌↔]", line):
            counts = tuple(int(match.group(1)) if (match := re.search(r"(\d+)" + icon, line)) else 0
                           for icon in ("✅", "❌", "↔", "⏳"))
            units = re.search(r"[+-]\d+(?:\.\d+)?u\s*$", line)
            summary = counts, float(units.group()[:-1]) if units else None
        elif line.startswith(("✅", "❌", "↔")):
            actual = re.search(r"·\s*Ergebnis\s+([^·]+)", line)
            outcomes.append((line[0], " ".join(actual.group(1).split()) if actual else None))
    return summary, tuple(outcomes)


def _historical_caption_has_new_result(card, text, linked, verified_keys):
    """Require a newly visible outcome backed by the present run's scoped result lookup."""
    if not linked or not _status_icon(linked.get("result")):
        return False
    if linked.get("quality_invalidated") or linked.get("quote_invalidated") or linked.get("settlement_invalidated"):
        return False
    key = (("pick", str(linked.get("dedup_key") or "")) if linked.get("type") == "single"
           else ("combo", str(linked.get("combo_id") or "")))
    if not key[1] or key not in verified_keys:
        return False
    current, current_details = _settlement_text_signature(text)
    previous, previous_details = _settlement_text_signature(card.get("settlement_text") or card.get("text"))
    # Old captions without per-selection details must not be 'upgraded' just
    # because the same verified outcome now has a different display format.
    return bool(current and (current != previous or
                (any(actual is not None for _, actual in previous_details) and current_details
                 and current_details != previous_details)))


def _caption_skip_reason(card, text, linked, verified_keys):
    if not linked:
        return "no_linked_history_object"
    if not _status_icon(linked.get("result")):
        return "linked_result_not_closed"
    if linked.get("quality_invalidated") or linked.get("quote_invalidated") or linked.get("settlement_invalidated"):
        return "invalidated"
    key = (("pick", str(linked.get("dedup_key") or "")) if linked.get("type") == "single"
           else ("combo", str(linked.get("combo_id") or "")))
    if not key[1] or key not in verified_keys:
        return "not_verified_in_this_run_no_result_row_or_actual"
    return "caption_text_unchanged_or_no_new_outcome"


def _skip_unproven_historical_caption(card, text, linked, verified_keys):
    image = card.get("image_pick") if card.get("media_type") == "photo" else None
    return bool(_nfl_nhl_card_leagues(image) and _original_photo_caption_only(image)
                and not _historical_caption_has_new_result(card, text, linked, verified_keys))


def _approved_caption_targets():
    """Exact Telegram chat/message pairs, enabled only with a bounded manual input."""
    tokens = [token.strip() for token in os.getenv("PH_NFL_NHL_CAPTION_TARGETS", "").split(",") if token.strip()]
    if not 1 <= len(tokens) <= 20 or any(not re.fullmatch(r"-?\d+:[1-9]\d*", token) for token in tokens):
        return set()
    return {tuple(token.split(":", 1)) for token in tokens}


def _approved_formula_image_targets():
    """Exact chat:message pairs (max 5) whose settled Cross/Builder photo is re-rendered once."""
    tokens = [t.strip() for t in os.getenv("PH_FORMULA_IMAGE_TARGETS", "").split(",") if t.strip()]
    if not 1 <= len(tokens) <= 5 or any(not re.fullmatch(r"-?\d+:[1-9]\d*", t) for t in tokens):
        return set()
    return {tuple(t.split(":", 1)) for t in tokens}


def _caption_target_pair(card):
    return str(card.get("chat_id") or TG_CHAT or ""), str(card.get("message_id") or "")


def _bet_markup_data(image_pick, card=None):
    """Clear a previous bookmaker keyboard in the existing scheduled photo edit."""
    return {"reply_markup": '{"inline_keyboard":[]}'}



def _edit_card_settlement(card, text, linked, verified_keys, caption_targets=None):
    reviewed_target = str(card.get("message_id")) in {"3397", "3399"} and (
        str(card.get("chat_id")) == "-1003861013124" or "Nicht eingesetzt · Void" in text)
    if (reviewed_target or (linked and linked.get("reviewed_nba_inactive"))) and (
            not linked or not _reviewed_nba_inactive_card(card, linked)
            or _original_photo_caption_only(card["image_pick"])
            or not text.endswith("🏁 Auswertung: Nicht eingesetzt · Void · 0.00u")):
        return None
    if linked and linked.get("reviewed_george_dnd") and (
            str(card.get("message_id")) != "3244" or card.get("media_type") != "photo"
            or str(card.get("chat_id")) != "-1003861013124"
            or not card.get("image_pick") or "Nicht eingesetzt · Void" not in text):
        return None
    kwargs = ({"image_pick":card["image_pick"]} if card.get("media_type")=="photo" and card.get("image_pick")
              else {"fallback_pick":linked} if linked else {})
    if _skip_unproven_historical_caption(card, text, linked, verified_keys):
        if _caption_target_pair(card) in _approved_caption_targets():
            print("CAPTION_TARGET_SKIPPED id=%s reason=%s" % (
                card.get("message_id"), _caption_skip_reason(card, text, linked, verified_keys)), flush=True)
        return None
    image = kwargs.get("image_pick")
    if _nfl_nhl_card_leagues(image) and _original_photo_caption_only(image):
        target = _caption_target_pair(card)
        if caption_targets is None or target not in caption_targets:
            return None
        # Deduct before the call, including negative or ambiguous acknowledgments.
        # Duplicate historical entries cannot exceed the selected scope.
        caption_targets.remove(target)
    edited = _edit_message(card.get("message_id"), text, card.get("chat_id"), **kwargs)
    if edited is False and _EDIT_STATE.get("reason") == "image_render_failed":
        _log_image_render_failure(card, linked)
    return edited


def _log_image_render_failure(card, linked):
    """Bounded diagnostic only: original message pointer and opaque ticket reference."""
    from hashlib import sha256

    raw_message = card.get("message_id")
    message = str(raw_message) if type(raw_message) is int and 0 < raw_message <= 2147483647 else (
        raw_message if type(raw_message) is str else "")
    message = (message if re.fullmatch(r"[1-9][0-9]{0,9}", message)
               and int(message) <= 2147483647 else "unknown")
    data = linked if isinstance(linked, dict) else {}
    identifier = data.get("combo_id") or data.get("dedup_key")
    ticket_ref = "unknown"
    if isinstance(identifier, str) and 1 <= len(identifier) <= 512:
        # Match existing OPEN_COMBO's prefix only for actual hex identifiers.
        # Other identifiers (including dedup keys) must never be printed.
        ticket_ref = (identifier[:10].lower() if re.fullmatch(r"[a-fA-F0-9]{10,64}", identifier)
                      else sha256(identifier.encode("utf-8", errors="surrogatepass")).hexdigest()[:10])
    result = data.get("result")
    result = result.lower() if isinstance(result, str) else ""
    if result not in {"pending", "open", "win", "won", "loss", "lost", "push", "void", "withdrawn", "conflict"}:
        result = "unknown"
    print("SETTLEMENT_IMAGE_RENDER_FAILED message_id=%s ticket_ref=%s result=%s" %
          (message, ticket_ref, result), flush=True)


def _record_settlement_transport(card, text, receipt, *, rung_version=None,
                                 time_version=None, design_version=None):
    """An exact Telegram ACK proves transport, not an independently read-back image."""
    if not receipt or receipt.get("method") not in {"image", "caption", "text"}:
        return False
    card["settlement_transport_receipt_v1"] = dict(receipt)
    if receipt["method"] == "image":
        card["image_settlement_version"] = 1
        for field, version in (("ladder_rung_version", rung_version),
                               ("card_time_version", time_version),
                               ("card_design_version", design_version)):
            if version is not None:
                card[field] = version
    card["settlement_text"] = text
    card["settlement_updated_at"] = datetime.now(timezone.utc).isoformat()
    return True


def _edit_message(message_id: Any, text: str, chat_id: Any = None, image_pick=None, fallback_pick=None) -> bool:
    _EDIT_STATE["reason"] = ""
    _EDIT_STATE["unchanged"] = False
    _EDIT_STATE.pop("typed_receipt", None)
    if _EDIT_STATE.get("gateway_unavailable"):
        _EDIT_STATE["reason"] = "telegram_gateway_unavailable_5xx"
        return False
    if not TG_TOKEN or not message_id:
        _EDIT_STATE["reason"] = "missing_telegram_token_or_message_id"
        return False
    if isinstance(image_pick, dict) and image_pick.get("_legacy_ladder_proof_unverified"):
        _EDIT_STATE["reason"] = "legacy_ladder_proof_unverified"
        return False
    target = str(chat_id or TG_CHAT or "").strip()
    if not target:
        _EDIT_STATE["reason"] = "missing_target_chat"
        return False
    retries=max(1,min(6,int(os.getenv("PH_TELEGRAM_EDIT_429_RETRIES","4"))))
    base_delay=max(0.0,min(5.0,float(os.getenv("PH_TELEGRAM_EDIT_DELAY","1.0"))))
    media_payload = None
    for attempt in range(retries+1):
        try:
            caption_only=bool(image_pick and _original_photo_caption_only(image_pick))
            if caption_only:
                # Existing non-NBA legacy photo is still the user's original
                # Telegram message. Do not re-render old example artwork or
                # silently truncate their tip just to force the result.
                if len(str(text)) > 1024:
                    _EDIT_STATE["reason"]="original_photo_caption_exceeds_1024_no_truncation"
                    return False
                r=requests.post(
                    f"https://api.telegram.org/bot{TG_TOKEN}/editMessageCaption",
                    json={"chat_id":target,"message_id":int(message_id),
                          "caption":str(text),"reply_markup":{"inline_keyboard":[]}},
                    timeout=TIMEOUT)
            elif image_pick:
                import json
                if media_payload is None:
                    from prop_hunter_image_cards import settled_image
                    png=settled_image(image_pick,text)
                    if not png:
                        _EDIT_STATE["reason"] = "image_render_failed"
                        print("Telegram image settlement render failed; retry next run")
                        return False
                    # Replacements require the same immutable owner-original
                    # masthead and approved clean-plate identity as new tips.
                    # Never use a previous QA preview or a synthetic SVG.
                    if os.getenv("PH_OWNER_PIXEL_QA", "0").strip() == "1":
                        from prop_hunter_owner_pixel_qa import owner_pixel_provenance
                        passed, reason = owner_pixel_provenance(image_pick, png)
                        if not passed:
                            _EDIT_STATE["reason"] = "owner_pixel_qa_blocked:" + reason
                            print("Telegram photo replacement blocked: "+reason)
                            return False
                    # For Telegram PHOTO media the original RGBA PNG can be
                    # needlessly large, leading to gateway timeouts. Encode it
                    # once as a high-quality JPEG, preserve all poster content,
                    # and reuse identical bytes on retries.
                    if png.startswith(b"\x89PNG"):
                        import io
                        from PIL import Image
                        out=io.BytesIO()
                        with Image.open(io.BytesIO(png)) as im:
                            im.convert("RGB").save(out,"JPEG",quality=92,
                                                   subsampling=0,optimize=True)
                        media_payload=("card.jpg",out.getvalue(),"image/jpeg")
                    else:
                        media_payload=("card.png",png,"image/png")
                    if len(media_payload[1])>10_000_000:
                        _EDIT_STATE["reason"]="telegram_photo_exceeds_10mb"
                        return False
                    print(f"Telegram photo upload payload: {len(media_payload[1])} bytes ({media_payload[2]})",flush=True)
                r=requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/editMessageMedia",
                    data=dict({"chat_id":target,"message_id":int(message_id),"media":json.dumps({"type":"photo","media":"attach://card","caption":"@prophunter"})},
                              **_bet_markup_data(image_pick, fallback_pick)),
                    files={"card":media_payload},timeout=max(TIMEOUT,30))
            else:
                r = requests.post(
                    f"https://api.telegram.org/bot{TG_TOKEN}/editMessageText",
                    json={"chat_id": target, "message_id": int(message_id), "text": text, "disable_web_page_preview": True,
                          "reply_markup": {"inline_keyboard": []}},
                    timeout=TIMEOUT,
                )
            if r.status_code == 200:
                # A successful request is not sufficient: confirm Telegram's
                # API result identifies the exact ORIGINAL message and photo.
                try:
                    reply = r.json()
                except (ValueError, AttributeError):
                    reply = {}
                if not isinstance(reply, dict):
                    reply = {}
                result = reply.get("result")
                method = "caption" if caption_only else "image" if image_pick else "text"
                expected_text = "@prophunter" if method == "image" else str(text)
                content_key = "text" if method == "text" else "caption"
                exact = (isinstance(result, dict)
                         and isinstance(result.get("chat"), dict)
                         and str(result["chat"].get("id")) == target
                         and str(result.get("message_id")) == str(message_id)
                         and result.get(content_key) == expected_text
                         and (method == "text" or (
                             isinstance(result.get("photo"), list)
                             and any(isinstance(p, dict) and isinstance(p.get("file_id"), str)
                                     and bool(p["file_id"]) for p in result["photo"]))))
                if reply.get("ok") is not True or not exact:
                    _EDIT_STATE["reason"] = f"telegram_ack_invalid:method={method}"
                    print(f"Telegram edit unverified: message_id={message_id} method={method}", flush=True)
                    return False
                receipt = {"method": method, "chat_id": target, "message_id": str(message_id)}
                if method == "image":
                    from hashlib import sha256
                    receipt["upload_sha256"] = sha256(media_payload[1]).hexdigest()
                print(f"Telegram transport ACK: message_id={message_id} method={method}", flush=True)
                if base_delay:
                    time.sleep(base_delay)
                _EDIT_STATE["typed_receipt"] = receipt
                return True
            if r.status_code == 400 and "message is not modified" in r.text.lower():
                # The request was accepted, but NO Telegram image was changed.
                # Do not count a no-op as a confirmed replacement.
                _EDIT_STATE["unchanged"] = True
                _EDIT_STATE["reason"] = "telegram_media_already_identical"
                print(f"Telegram photo unchanged: message_id={message_id}", flush=True)
                return True
            if r.status_code == 400 and "no text in the message" in r.text.lower() and fallback_pick:
                # Legacy photo cards have no media metadata. Upgrade only after
                # Telegram confirms this original message has media, not text.
                image_pick=fallback_pick
                continue
            if r.status_code == 429:
                retry_after=1
                try:
                    retry_after=int(((r.json().get("parameters") or {}).get("retry_after")) or 1)
                except Exception:
                    pass
                if attempt>=retries:
                    _EDIT_STATE["reason"] = f"telegram_429_retry_exhausted:{retry_after}"
                    print(f"Telegram edit 429 exhausted: retry_after={retry_after}")
                    return False
                wait_s=max(1,min(90,retry_after+1))
                print(f"Telegram edit 429: retrying after {wait_s}s ({attempt+1}/{retries})")
                time.sleep(wait_s)
                continue
            if 500 <= r.status_code < 600:
                _EDIT_STATE["reason"] = f"telegram_http_{r.status_code}_gateway"
                if attempt < min(retries, 2):
                    delay = (5, 12)[attempt]
                    print(f"Telegram gateway HTTP {r.status_code}; retry {attempt+1}/2 after {delay}s", flush=True)
                    time.sleep(delay)
                    continue
                # 5xx across retries is an external outage, NOT a card error.
                # Stop trying the remaining cards so the job cannot hammer the
                # gateway or accidentally declare all images delivered.
                _EDIT_STATE["gateway_unavailable"] = True
                print(f"Telegram gateway unavailable HTTP {r.status_code}; halting photo edits safely", flush=True)
                return False
            error_detail = str(r.text or "")[:150]
            _EDIT_STATE["reason"] = f"telegram_http_{r.status_code}:{error_detail}"
            print(f"Telegram edit {r.status_code}: {error_detail}")
            _EDIT_STATE["gone"] = bool(r.status_code == 400 and "message to edit not found" in r.text.lower())
            return False
        except Exception as exc:
            if attempt>=retries:
                _EDIT_STATE["reason"] = f"edit_exception:{type(exc).__name__}:{str(exc)[:120]}"
                print(f"Telegram edit failed: {type(exc).__name__}")
                return False
            time.sleep(min(3,attempt+1))
    return False


def _replace_recent_text_with_photo(card: dict, visual: dict, text: str) -> bool:
    """Safely replace a bot-owned TEXT tip with a PHOTO card in Telegram.

    editMessageMedia cannot convert text to photo. Send the photo first,
    delete the old text only after success, and roll back the new photo if
    deleting the old one fails. Never touch messages >=40 hours old.
    """
    if _strict_owner_approval():
        # In strict premium mode an existing text message is NEVER deleted
        # and re-posted as a different Telegram ID, even if approved artwork
        # exists. Same-message settlement is the user's hard requirement.
        return False
    if not TG_TOKEN or not visual or str(card.get("media_type") or "text") != "text":
        return False
    created=card.get("created_at")
    try:
        stamp=datetime.fromisoformat(str(created).replace("Z","+00:00"))
        if stamp.tzinfo is None: stamp=stamp.replace(tzinfo=timezone.utc)
        age=(datetime.now(timezone.utc)-stamp.astimezone(timezone.utc)).total_seconds()
        if not 0 <= age < 40*3600:
            return False
    except (ValueError,TypeError):
        return False
    chat=str(card.get("chat_id") or TG_CHAT or "").strip()
    old_id=card.get("message_id")
    if not chat or not old_id:
        return False
    from prop_hunter_image_cards import settled_image
    png=settled_image(visual,text)
    if not png:
        return False
    try:
        sent=requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto",
            data={"chat_id":chat,"caption":"@prophunter"},files={"photo":("card-v3.png",png,"image/png")},
            timeout=max(TIMEOUT,30))
        if sent.status_code!=200:
            print(f"Photo upgrade send rejected HTTP {sent.status_code}")
            return False
        new_id=(sent.json().get("result") or {}).get("message_id")
        if not new_id:
            return False
        deleted=requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/deleteMessage",
            json={"chat_id":chat,"message_id":int(old_id)},timeout=TIMEOUT)
        if deleted.status_code!=200:
            # Prevent duplicates if old text cannot be removed.
            rollback=requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/deleteMessage",
                json={"chat_id":chat,"message_id":int(new_id)},timeout=TIMEOUT)
            if rollback.status_code!=200:
                print(f"ALERT: photo upgrade rollback failed for old={old_id} new={new_id}")
            return False
        card["message_id"]=int(new_id)
        card["media_type"]="photo"
        card["image_pick"]=visual
        card["card_design_version"]=5 if os.getenv("PH_USE_USER_ORIGINALS","1")!="0" else 3
        card["image_settlement_version"]=1
        card["settlement_text"]=text
        card["settlement_updated_at"]=datetime.now(timezone.utc).isoformat()
        return True
    except (requests.RequestException,ValueError,TypeError) as exc:
        print(f"Text/photo upgrade unavailable: {type(exc).__name__}")
        return False


def _performance_rows(history: list) -> list:
    """Flatten settled selections for performance accounting.

    Singles and combo tickets count once. Ladder rungs count individually because
    each rung carries its own stake/price and therefore its own realised P/L.
    """
    from prop_hunter_combo_prices import unpriced_sgp, confirmed_ticket
    rows=[]
    for entry in history or []:
        for p in entry.get("picks") or []:
            if p.get("settlement_invalidated"):
                continue
            if str(p.get("result") or "").lower() in CLOSED:
                row=dict(p); row["_bucket"]="HR/Longshots" if "hr" in str(p.get("category") or "").lower() or "home run" in str(p.get("market") or "").lower() else "Singles"
                rows.append(row)
        for c in entry.get("kombis") or []:
            if (c.get("settlement_invalidated") or unpriced_sgp(c) or
                    (c.get("type")!="ladder" and not confirmed_ticket(c))):
                # Unquoted combo outcomes can be displayed, but estimated
                # multiples are never a basis for realised financial ROI.
                continue
            if c.get("type")=="ladder":
                for leg in c.get("settlement_legs") or c.get("ladder_legs") or []:
                    if not leg.get("settlement_invalidated") and str(leg.get("result") or "").lower() in CLOSED:
                        row=dict(leg)
                        # Older settled rungs retain stake/price but not their P/L.
                        # Derive each rung once; never add the ladder ticket again.
                        if row.get("profit") is None:
                            stake = _to_float(row.get("stake"))
                            odds = _to_float(row.get("odds"))
                            status = str(row.get("result") or "").lower()
                            if stake is not None and (status not in {"win", "won"} or odds is not None and odds > 1):
                                row["profit"] = _profit_for(row, status)
                        for field in ("sport", "league", "source_sport"):
                            if not row.get(field) and c.get(field):
                                row[field] = c[field]
                        row["_bucket"]="Ladders"; rows.append(row)
                continue
            if str(c.get("result") or "").lower() not in CLOSED: continue
            row=dict(c)
            scope=str(c.get("combo_scope") or (c.get("features") or {}).get("combo_scope") or "").lower()
            row["_bucket"]="Cross Game" if scope=="cross_game" else "Builder"
            rows.append(row)
    return rows

def _performance_line(label: str, rows: list) -> str:
    wins=sum(str(r.get("result") or "").lower() in {"win","won"} for r in rows)
    losses=sum(str(r.get("result") or "").lower() in {"loss","lost"} for r in rows)
    pushes=sum(str(r.get("result") or "").lower() in {"push","void"} for r in rows)
    decided=wins+losses
    hit=(wins/decided*100.0) if decided else 0.0
    profit=sum(_to_float(r.get("profit"),0.0) or 0.0 for r in rows)
    staked=sum((_to_float(r.get("stake"),0.0) or 0.0) for r in rows if str(r.get("result") or "").lower() not in {"void"})
    roi=(profit/staked*100.0) if staked>0 else 0.0
    tail=f"{wins}-{losses}"
    if pushes: tail+=f"-{pushes}P"
    return f"{label:<12} {tail:<10} {hit:5.1f}% {profit:+7.2f}u ROI {roi:+6.1f}%"

def build_performance_summary(history: list) -> str:
    rows=_performance_rows(history)
    if not rows: return ""
    lines=["📊 PROP HUNTER PERFORMANCE",""]
    for bucket in ("Singles","Ladders","Builder","Cross Game","HR/Longshots"):
        part=[r for r in rows if r.get("_bucket")==bucket]
        if part: lines.append(_performance_line(bucket,part))
    sports=sorted({str(r.get("sport") or r.get("league") or r.get("source_sport") or "").upper() for r in rows if r.get("sport") or r.get("league") or r.get("source_sport")})
    if sports:
        lines.append("")
        for sport in sports:
            part=[r for r in rows if str(r.get("sport") or r.get("league") or r.get("source_sport") or "").upper()==sport]
            lines.append(_performance_line(sport,part))
    sides=[]
    for side in ("over","under"):
        part=[r for r in rows if str(r.get("direction") or r.get("side") or "").lower()==side]
        if part: sides.append(_performance_line(side.title(),part))
    if sides:
        lines+=[""]+sides
    lines+=["",_performance_line("GESAMT",rows)]
    return "\n".join(lines)

def _send_summary(text: str) -> bool:
    """Confirm Telegram accepted a report; never report success on HTTP failure."""
    if not TG_TOKEN or not TG_CHAT:
        print("Telegram report not sent: token or chat id missing")
        return False
    try:
        response = requests.post(
            f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
            json={"chat_id": TG_CHAT, "text": text, "disable_web_page_preview": True},
            timeout=TIMEOUT,
        )
        try:
            payload = response.json()
        except ValueError:
            payload = {}
        if response.status_code != 200 or payload.get("ok") is not True:
            print(f"Telegram report rejected: HTTP {response.status_code}; "
                  f"error_code={payload.get('error_code')}; "
                  f"description={str(payload.get('description', 'unknown'))[:160]}")
            return False
        message_id = (payload.get("result") or {}).get("message_id")
        print(f"Telegram report sent: message_id={message_id}")
        return True
    except Exception as exc:
        print(f"Telegram send failed: {exc}")
        return False


def _combo_source_key(combo: dict, day: str) -> Optional[str]:
    """Reproduce the exact SHA-1 used by prophunter_core_1392.persist.

    Compute BEFORE adding settlement statuses/actuals to leg_details. Only
    source-derived, exact keys may be used for database updates.
    """
    if not day or not combo.get("type") or not combo.get("player") or not combo.get("market"):
        return None
    legs = combo.get("ladder_legs") or combo.get("leg_details") or combo.get("legs") or []
    payload = {
        "date": str(day)[:10], "type": combo.get("type"),
        "player": combo.get("player"), "market": combo.get("market"),
        "legs": legs,
    }
    return hashlib.sha1(json.dumps(payload, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def _ticket_fingerprint(ticket: dict, day: str):
    """Immutable quoted identity shared by source raw and enriched history."""
    raw = ticket.get('raw') if isinstance(ticket.get('raw'), dict) else {}
    quote = dict(raw) if raw.get('type') else dict(ticket)
    date = str(day or _date_of_pick(ticket))[:10]
    if not date or not quote.get('created_at'):
        return None
    def text(value): return str(value or '').strip().casefold()
    def number(value):
        n = _to_float(value)
        return n if n is not None and n == n and abs(n) != float('inf') else None
    stake, odds = number(quote.get('stake')), number(quote.get('odds'))
    if stake is None or odds is None:
        return None
    rows = _leg_rows(quote)
    if len(rows) < 2:
        return None
    legs=[]
    for leg in rows:
        fields=tuple(text(leg.get(k)) for k in ('player','sport','market','direction','bookmaker','game'))
        point, price = number(leg.get('point') if leg.get('point') is not None else leg.get('line')), number(leg.get('odds'))
        if not all(fields) or point is None or price is None:
            return None
        rung_stake = number(leg.get('stake')) if quote.get('type') == 'ladder' else 0.0
        if rung_stake is None:
            return None
        legs.append(fields+(point,price,rung_stake))
    return (date,text(quote.get('created_at')),text(quote.get('type')),text(quote.get('sport')),
            text(quote.get('player')),text(quote.get('market')),stake,odds,tuple(sorted(legs)))


def _combo_source_repairs(history: list, sources: list) -> list:
    candidates={}
    for entry in history:
        day=str(entry.get('date') or '')[:10]
        for combo in entry.get('kombis') or []:
            evidence=combo.get('settlement_legs') or []
            if combo.get('settlement_invalidated') or _to_float(combo.get('profit')) is None or str(combo.get('result') or '').lower() not in CLOSED:
                continue
            if not evidence or len(evidence)!=len(_leg_rows(combo)) or any(str(x.get('result') or '').lower() not in CLOSED for x in evidence):
                continue
            key=_ticket_fingerprint(combo,day)
            if key: candidates.setdefault(key,[]).append(combo)
    repairs=[]
    for source in sources:
        if str(source.get('status') or source.get('result') or 'pending').lower() in CLOSED or not source.get('dedup_key'):
            continue
        matches=candidates.get(_ticket_fingerprint(source,_date_of_pick(source)),[])
        if len(matches)==1:
            repairs.append((matches[0],source))
    return repairs

def _sync_pick_table(pick: dict) -> None:
    """Best-effort mirror status/profit to both historical pick tables."""
    if not SUPABASE_URL or not SUPABASE_KEY or not pick.get("dedup_key"):
        return
    status = str(pick.get("result") or "pending").lower()
    # These two reviewed voids are mirrored by the settler's exact verified
    # row identity after the auditable result write, never broad date/key here.
    if status == "void" and pick.get("reviewed_nba_inactive"):
        return
    profit = _to_float(pick.get("profit")) if status in CLOSED else None
    d = _date_of_pick(pick)
    if not d:
        return  # Never update the same key across multiple dates.
    headers = _headers({"Content-Type": "application/json", "Prefer": "return=minimal"})
    targets = [
        ("prop_picks", {"dedup_key": f"eq.{pick['dedup_key']}"}, {"result": status, "status": status, "profit": profit}),
        ("prop_hunter_picks", {"dedup_key": f"eq.{pick['dedup_key']}"}, {"status": status, "result": status, "profit": profit, "profit_units": profit}),
    ]
    if d:
        targets[0][1]["date"] = f"eq.{d}"
        targets[1][1]["sent_date"] = f"eq.{d}"
    from prop_hunter_shared_utils import _single_pick_scope_required, _single_pick_scope
    single = _single_pick_scope_required(pick)
    if single:
        scope = _single_pick_scope(pick)
        if scope is None:
            # 1391-era history has no retained native event/book. Never copy
            # a status or profit across a same-day signature without that proof.
            print("Source pick mirror held: unscoped historical single")
            return
        for _table, params, _payload in targets:
            params.update(event_id=f"eq.{scope[0]}", bookmaker=f"eq.{scope[1]}")
    for table, params, payload in targets:
        try:
            requests.patch(
                f"{SUPABASE_URL}/rest/v1/{table}", headers=headers, params=params, json=payload, timeout=TIMEOUT
            )
        except Exception:
            pass


def main() -> int:
    history = _load_history()
    from prop_hunter_quote_incidents import invalidate
    from prop_hunter_combo_prices import invalidate_unpriced_combo
    quote_repairs = 0
    for entry in history:
        for ticket in (entry.get("picks") or []) + (entry.get("kombis") or []):
            if invalidate(ticket, entry.get("date")) or invalidate_unpriced_combo(ticket):
                _sync_pick_table(dict(ticket, date=entry.get("date")))
                quote_repairs += 1
    if quote_repairs:
        _save_history(history)
    print(f"Verified quote withdrawals={quote_repairs}")
    rows = _fetch_results()
    print(f"Settlement reporter: history_days={len(history)} results={len(rows)} lookback={LOOKBACK_DAYS}d")
    if not history:
        print("No saved Telegram cards to update")
        return 0
    # Photo design migrations do not depend on a game being settled today.
    if not rows:
        print("No new settlement rows; checking existing Telegram card design")
    by_dedup, by_signature = _index_results(rows)
    combo_rows = list(rows)
    try:
        # Only the preceding, exact official stats collector writes this file.
        if not os.getenv("RUNNER_TEMP"):
            raise FileNotFoundError
        with open(os.path.join(os.environ["RUNNER_TEMP"], "prop_hunter_combo_leg_evidence.json"), encoding="utf-8") as evidence:
            leg_rows = json.load(evidence)
        if isinstance(leg_rows,list):
            combo_rows.extend(_safe_combo_only_rows(leg_rows))
    except (OSError,ValueError):
        pass
    combo_dedup, combo_signature = _index_results(combo_rows, preserve_explicit_dnp=True)
    cutoff = (datetime.now(timezone.utc).date() - timedelta(days=LOOKBACK_DAYS)).isoformat()
    merged = 0
    cards_edited = 0
    image_migrations = 0
    migration_limit = max(0,min(100,int(os.getenv("PH_IMAGE_MIGRATION_LIMIT","0"))))
    cards_ready = 0
    changed = False
    fallback_lines = []

    # Refresh latest cards first; the migration limit must not be exhausted
    # by historical cards before this week's user-visible tips.
    caption_targets = _approved_caption_targets()
    formula_image_targets = _approved_formula_image_targets()
    for entry in sorted(history, key=lambda e: str(e.get("date") or ""), reverse=True):
        day = str(entry.get("date") or "")[:10]
        # Retained history can still contain unresolved ladders older than the
        # notification lookback. Merge them using newly verified results too.
        picks = entry.get("picks") or []
        combos = entry.get("kombis") or []
        verified_caption_keys = set()
        for p in picks:
            if p.get("quote_invalidated") or p.get("quality_invalidated"):
                continue
            if _reset_premature_result(p):
                changed = True
                _sync_pick_table(p)
            row = _match_result(p, by_dedup, by_signature)
            if not row:
                continue
            if _merge_single(p, row):
                changed = True
                merged += 1
                _sync_pick_table(p)
            if (_result_status(row) in CLOSED and row.get("actual_value") is not None
                    and _status_icon(p.get("result"))
                    and _settlement_ready_time(p) and p.get("dedup_key")):
                verified_caption_keys.add(("pick", str(p["dedup_key"])))
        for combo in combos:
            if combo.get("quote_invalidated"):
                continue
            # Preserve a stable canonical key BEFORE leg_details gets enriched
            # with settlement results. Historical pending combos predate this key.
            if str(combo.get("result") or "pending").lower() not in CLOSED:
                if not combo.get("date"):
                    combo["date"] = day
                    changed = True
                if not combo.get("dedup_key"):
                    key = _combo_source_key(combo, day)
                    if key:
                        combo["dedup_key"] = key
                        changed = True
            prior_legs = combo.get("settlement_legs")
            if (str(combo.get("result") or "pending").lower() not in CLOSED and day
                    and day < (datetime.now(timezone.utc).date() - timedelta(days=1)).isoformat()):
                try:
                    _diag = []
                    for _l in _leg_rows(combo):
                        _c = _combo_leg_context(combo, dict(_l), _leg_rows(combo), picks)
                        if _c is None:
                            _diag.append("ctx_none"); continue
                        _r, _st = _combo_leg_result(_c, combo_dedup, combo_signature,
                                                    strict_fixture=combo.get("type") != "ladder")
                        _diag.append("row=%s/%s%s" % ("y" if _r else "n", _st,
                            ("[" + _conflict_reason(_c, _r, combo.get("type") != "ladder") + "]") if _st == "conflict" else ""))
                    print("OPEN_COMBO day=%s id=%s type=%s legs=%s" % (day, str(combo.get("combo_id"))[:10], combo.get("type"), " ; ".join(_diag)), flush=True)
                except Exception as exc:  # diagnostics must never affect settlement
                    print("OPEN_COMBO_DIAG_FAILED %s" % type(exc).__name__, flush=True)
            if _settle_combo(combo, combo_dedup, combo_signature, context_picks=picks):
                changed = True
                _sync_pick_table(combo)
            # Successful scoped grading always installs a fresh list of
            # observed settlement legs, even on retries after a bad ack.
            if (combo.get("settlement_legs") is not prior_legs and combo.get("settlement_legs")
                    and _status_icon(combo.get("result")) and combo.get("combo_id")):
                verified_caption_keys.add(("combo", str(combo["combo_id"])))

        for card in entry.get("cards") or []:
            if card.get("tg_gone"):
                continue
            text = _card_visual_text(card, picks, combos, allow_pending_design=(
                os.getenv("PH_CARD_VISUAL_MIGRATIONS", "0") in {"1", "today"}))
            if not text:
                continue
            cards_ready += 1
            # Skip network call when identical to the last successful in-place settlement.
            legacy_source = _card_pick(card,picks,combos)
            if _skip_unproven_historical_caption(card, text, legacy_source, verified_caption_keys):
                if _caption_target_pair(card) in caption_targets:
                    _d, _ev = _result_context(legacy_source or {})
                    _dk = str((legacy_source or {}).get("dedup_key") or "")
                    print("CAPTION_TARGET_NO_ROW id=%s reason=%s result_ctx_date=%s dedup_rows=%d same_day_rows=%d total_rows=%d" % (
                        card.get("message_id"), _caption_skip_reason(card, text, legacy_source, verified_caption_keys),
                        _d, sum(1 for k in by_dedup if k[0] == _dk), sum(1 for k in by_dedup if k[1] == _d), len(rows)), flush=True)
                continue
            historical_photo = card.get("image_pick") if card.get("media_type") == "photo" else None
            if (_nfl_nhl_card_leagues(historical_photo) and _original_photo_caption_only(historical_photo)
                    and _caption_target_pair(card) not in caption_targets):
                continue
            # Einmaliges Force-Re-Render fuer gesettlete Ladders, deren Karte die
            # Stufen-Auswertung (Ist: N je Stufe) noch nicht zeigt. LADDER_RUNG_CARD_VERSION
            # hochzaehlen, um kuenftig erneut alle Ladder-Karten aufzufrischen.
            LADDER_RUNG_CARD_VERSION=3  # per-rung status now reaches the actual owner plate
            _is_graded_ladder=bool(legacy_source and legacy_source.get("type")=="ladder"
                and str(legacy_source.get("result") or "pending").lower() in CLOSED
                and any(l.get("result") is not None for l in (legacy_source.get("leg_details") or [])))
            # Owner-only refresh, never broad repainting of old screenshot cards.
            # A 21 Nov NBA slate may have a real 22 Nov Telegram timestamp.
            _rung_upgrade_due=_is_graded_ladder and _verified_owner_rung_refresh_due(
                card, legacy_source, day, LADDER_RUNG_CARD_VERSION
            )
            # Einmaliges Re-Render fuer Datum+Anstoss auf der Karte (auch OFFENE):
            # alte Karten zeigen noch keine Kickoff-Zeit. Nur Foto-Karten, deren
            # image_pick eine commence_time/game_date traegt, kommen in Frage.
            CARD_TIME_VERSION=3
            _img=card.get("image_pick") or {}
            _has_kick=bool(_img.get("commence_time") or _img.get("game_date") or _img.get("date"))
            _time_upgrade_due=(os.getenv("PH_CARD_VISUAL_MIGRATIONS","0")=="1" and card.get("media_type")=="photo" and _has_kick
                and int(card.get("card_time_version") or 0)<CARD_TIME_VERSION
                and image_migrations<migration_limit)
            # One-time design v3 upgrade for already published PHOTO tips, even
            # while result is pending. Keep original message_id and settlement.
            # Never attempt editMessageMedia on a text-only message.
            CARD_DESIGN_VERSION=7  # v7: source-original safe margin + authentic per-leg settlement
            _visual_age=(datetime.now(timezone.utc).date()-timedelta(days=14)).isoformat()
            _today_visual_only=(os.getenv("PH_CARD_VISUAL_MIGRATIONS","0")=="today"
                                and _recent_owner_visual_window(card, day))
            _design_due=((os.getenv("PH_CARD_VISUAL_MIGRATIONS","0")=="1" or _today_visual_only) and day>=_visual_age and card.get("media_type")=="photo"
                and bool(card.get("image_pick"))
                and (not _today_visual_only or (
                    isinstance(card.get("image_pick"), dict)
                    and card["image_pick"].get("_owner_layered_original_v1") is True))
                and int(card.get("card_design_version") or 0)<CARD_DESIGN_VERSION
                and image_migrations<migration_limit)
            _text_design_due=(os.getenv("PH_CARD_VISUAL_MIGRATIONS","0")=="1" and card.get("media_type","text")=="text" and bool(legacy_source)
                and os.getenv("PH_CARD_TEXT_UPGRADE","0")=="1"
                and int(card.get("card_design_version") or 0)<CARD_DESIGN_VERSION
                and day>=_visual_age)
            _formula_target_due=bool(
                _caption_target_pair(card) in formula_image_targets
                and card.get("media_type")=="photo" and isinstance(card.get("image_pick"),dict)
                and legacy_source and str(legacy_source.get("type") or "").lower() not in ("single","longshot","ladder")
                and str(legacy_source.get("result") or "").lower() in ("win","loss","push","void"))
            if _formula_target_due:
                formula_image_targets.discard(_caption_target_pair(card))  # one attempt per target
            if text == card.get("settlement_text") and not _rung_upgrade_due and not _time_upgrade_due and not _design_due and not _text_design_due and not _formula_target_due:
                # Today-only preview must NEVER use the broad legacy-photo migration on older dates.
                if os.getenv("PH_CARD_VISUAL_MIGRATIONS","0")=="today":
                    continue
                if not legacy_source or not _image_upgrade_due(card,day) or image_migrations>=migration_limit:
                    continue
                image_migrations += 1
            elif (_time_upgrade_due or _design_due or _formula_target_due) and text == card.get("settlement_text"):
                # Visual-only refresh (time or design) counts against migration limit.
                image_migrations += 1
            # Text messages cannot be converted by editMessageMedia. For recent
            # bot-owned cards only, replace text atomically: send new image, then
            # delete original, with rollback if deletion fails.
            if (os.getenv("PH_CARD_TEXT_UPGRADE","0")=="1" and legacy_source
                and card.get("media_type","text")=="text"
                and _replace_recent_text_with_photo(card,legacy_source,text)):
                cards_edited += 1
                changed = True
                continue
            # Stage the candidate photo without overwriting the last acknowledged
            # image snapshot. A rejected render or unrelated history save must
            # not replace that evidence. Deep-copy nested quote/leg metadata too.
            render_card = card
            if card.get("image_pick") and legacy_source:
                from copy import deepcopy
                render_card = dict(card)
                render_card["image_pick"] = deepcopy(_card_visual_with_history(card["image_pick"], legacy_source))
            _EDIT_STATE["gone"] = False
            _edit_ok = _edit_card_settlement(render_card, text, legacy_source, verified_caption_keys, caption_targets)
            if _edit_ok is None:
                continue
            if not _edit_ok and _EDIT_STATE["gone"]:
                # Nachricht existiert nicht mehr (geloescht): nie wieder versuchen.
                card["tg_gone"] = True
                changed = True
            receipt = _EDIT_STATE.get("typed_receipt")
            if _edit_ok and _record_settlement_transport(
                    card, text, receipt,
                    rung_version=LADDER_RUNG_CARD_VERSION if _is_graded_ladder else None,
                    time_version=CARD_TIME_VERSION if _time_upgrade_due else None,
                    design_version=CARD_DESIGN_VERSION if _design_due else None):
                if receipt["method"] == "image" and render_card is not card:
                    card["image_pick"] = render_card["image_pick"]
                cards_edited += 1
                changed = True

        if FALLBACK_SUMMARY and not entry.get("cards"):
            closed = [p for p in picks if _status_icon(p.get("result"))]
            if closed:
                fallback_lines.append((day, closed))

    # Repair legacy closed parents whose source key was absent or derived after
    # leg enrichment. Use only a unique full quote match to a real source row.
    combo_sources_synced = 0
    if SUPABASE_URL and SUPABASE_KEY:
        from prop_hunter_shared_utils import select_pick_rows
        for combo, source in _combo_source_repairs(history, select_pick_rows(limit=20000)):
            key, day = source['dedup_key'], _date_of_pick(source)
            if combo.get('dedup_key') != key or combo.get('date') != day:
                combo.update(dedup_key=key,date=day)
                changed = True
            _sync_pick_table(dict(combo, sent_date=day))
            combo_sources_synced += 1
    print(f"Combo source reconciliation requested={combo_sources_synced}")

    if changed:
        _save_history(history)

    if FALLBACK_SUMMARY:
        for day, closed in fallback_lines:
            wins = sum(str(p.get("result")).lower() in {"win", "won"} for p in closed)
            losses = sum(str(p.get("result")).lower() in {"loss", "lost"} for p in closed)
            profit = sum(_to_float(p.get("profit"), 0.0) or 0.0 for p in closed)
            _send_summary(f"📊 PROP HUNTER — Auswertung {day}\n\n{wins}✅ {losses}❌ · {profit:+.2f}u\n\n@prophunter")

    performance = build_performance_summary(history)
    if performance:
        print(performance)
        if str(os.getenv("PH_PERFORMANCE_TELEGRAM","0")).lower() in {"1","true","yes","on"}:
            _send_summary(performance + "\n\n@prophunter")

    print(f"Settlement reporter done: merged={merged} cards_ready={cards_ready} cards_edited={cards_edited}")
    if cards_ready == 0:
        has_cards = any((entry.get("cards") or []) for entry in history if str(entry.get("date") or "")[:10] >= cutoff)
        if has_cards:
            print("No Telegram card has newly settled selections ready for an in-place edit.")
        else:
            print("No recent Telegram card metadata found; future tips need message_id metadata from current prophunter.py.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


