#!/usr/bin/env python3
"""Fault-tolerant multi-source orchestrator for PROP HUNTER.

No single source can stop a run. Every result is normalized, cached, audited and
stored as a raw pre-game snapshot. The active card reads only fresh rows.
"""
from __future__ import annotations

import argparse
import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from prop_hunter_shared_utils import hash_key, norm_name, now_iso, safe_json_load, safe_json_write, to_float, upsert_rows, warn
from prop_hunter_source_catalog import SOURCES, as_rows
from prop_hunter_provider_status import ProviderAccessError

SPORTS = tuple(x.strip().upper() for x in os.getenv("PROP_HUNTER_SPORTS", "MLB,WNBA,NBA,NFL,NHL,NCAAB,NCAAF").split(",") if x.strip())
CACHE_DIR = Path(os.getenv("PH_SOURCE_CACHE_DIR", ".prop_hunter_cache"))
OUT_FILE = Path(os.getenv("PH_SOURCE_OUTPUT", "prop_hunter_all_sources.json"))


def _row_key(row: Dict[str, Any]) -> str:
    return str(row.get("snapshot_id") or hash_key(
        row.get("source"), row.get("sport"), row.get("source_event_id") or row.get("game_id"),
        row.get("player_name"), row.get("market_key") or row.get("market"),
        row.get("direction"), row.get("line"), row.get("odds_decimal"),
        row.get("period"), row.get("is_live"),
    ))


def _normalise(row: Dict[str, Any], source: str) -> Optional[Dict[str, Any]]:
    if not isinstance(row, dict):
        return None
    player = row.get("player_name") or row.get("player")
    market = row.get("market_key") or row.get("market")
    line = row.get("line") if row.get("line") is not None else row.get("point")
    if not player or not market or line is None:
        return None
    out = dict(row)
    out["player_name"] = str(player).strip()
    out["normalized_name"] = str(out.get("normalized_name") or norm_name(player)).strip()
    out["source"] = str(out.get("source") or source).lower()
    out["bookmaker"] = str(out.get("bookmaker") or out["source"]).lower()
    out["sport"] = str(out.get("sport") or out.get("league") or "").upper()
    out["league"] = str(out.get("league") or out.get("sport") or "").upper()
    out["direction"] = str(out.get("direction") or ("under" if "under" in str(out.get("market", "")).lower() else "over")).lower()
    out["snapshot_id"] = _row_key(out)
    out["created_at"] = out.get("created_at") or now_iso()
    out["raw"] = out.get("raw") if isinstance(out.get("raw"), dict) else {"raw": out.get("raw")}
    return out


def _cache_path(source: str) -> Path:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return CACHE_DIR / f"{source}.json"


def _write_cache(source: str, rows: List[Dict[str, Any]]) -> None:
    if rows:
        safe_json_write(_cache_path(source), {"saved_at": now_iso(), "rows": rows})


def _read_cache(source: str, max_age_hours: float) -> List[Dict[str, Any]]:
    payload = safe_json_load(_cache_path(source), {}) or {}
    from prop_hunter_combo_prices import _formula_datetime, verified_snapshot_observation
    now = datetime.now(timezone.utc)
    saved_at = _formula_datetime(payload.get("saved_at"))
    if saved_at is None:
        return []
    age = (now - saved_at).total_seconds() / 3600
    if age < 0 or age > min(max_age_hours, 12):
        return []
    rows = []
    for row in payload.get("rows") or []:
        if not isinstance(row, dict):
            continue
        cached = dict(row, cache_fallback=True)
        observed = verified_snapshot_observation(cached, now, max_age_hours)
        if observed is None:
            continue  # unknown/stale prices must not count as source coverage or consensus
        cached["cache_age_hours"] = round((now - _formula_datetime(observed)).total_seconds() / 3600, 2)
        rows.append(cached)
    return rows


def _audit(source: str, status: str, rows: List[Dict[str, Any]], elapsed: float, error: str = "", cached: bool = False) -> Dict[str, Any]:
    odds_rows = sum(1 for r in rows if r.get("odds_decimal"))
    players = len({str(r.get("player_name") or "").lower() for r in rows if r.get("player_name")})
    sports = sorted({str(r.get("sport") or "") for r in rows if r.get("sport")})
    return {
        "audit_id": hash_key(source, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H")),
        "section": "source_health",
        "item_key": source,
        "status": status,
        "message": error[:500],
        "payload": {
            "rows": len(rows), "players": players, "odds_rows": odds_rows,
            "odds_coverage": round(odds_rows / max(1, len(rows)), 4),
            "sports": sports, "elapsed_s": round(elapsed, 2), "cached": cached,
        },
        "updated_at": now_iso(),
    }


def _linefeed_denied(source: str) -> bool:
    """Existing shared LineFeed transport denial, not a per-book attribution.

    1xBet, 22bet and the configured group adapters reuse the same sticky guard.
    Do not reinterpret that refusal as ordinary missing data or try another
    transport/host. No network activity or new permission is granted here.
    """
    name = str(source or "").lower()
    family = any(name == prefix or name.startswith(prefix + "_")
                 for prefix in ("1xbet", "22bet"))
    if name in {"megapari_all", "betandyou_all"}:
        family = True
    if not family and name.endswith("_all"):
        # The wrapper schedules custom group books as <book>_all.
        family = any(book.strip().lower() == name[:-4] and host.strip()
                     for book, _, host in (part.partition("=")
                                           for part in os.getenv("PH_XBET_GROUP", "").split(",")))
    if not family:
        return False
    from prop_hunter_1xbet import _SOURCE_DENIED
    return _SOURCE_DENIED is True


def _linefeed_denied_result(source: str, elapsed: float):
    # The adapter does not expose a request-specific status or attribution.
    # Report proved transport scope only, never claim a specific host refused.
    audit = _audit(source, "blocked", [], elapsed, "shared LineFeed denial guard active")
    audit["payload"]["block_reason"] = "shared_linefeed_denial"
    return [], audit


def _call(source: str, fn: Callable[[], List[Dict[str, Any]]], max_cache_age: float) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    started = time.monotonic()
    error = ""
    if _linefeed_denied(source):
        return _linefeed_denied_result(source, 0.0)
    try:
        raw = fn() or []
        rows = [x for x in (_normalise(r, source) for r in raw) if x]
    except ProviderAccessError as exc:
        # Denied or exhausted sources cannot promote stale cached observations.
        audit = _audit(source, "blocked", [], time.monotonic() - started, str(exc))
        audit["payload"].update(http_status=exc.status_code, block_reason=exc.reason)
        return [], audit
    except Exception as exc:
        rows = []
        error = f"{type(exc).__name__}: {exc}"
    elapsed = time.monotonic() - started
    if _linefeed_denied(source):
        # Match the explicit ProviderAccessError path: withhold the entire
        # job's result and never read/write its cache after a refusal.
        return _linefeed_denied_result(source, elapsed)
    if rows:
        _write_cache(source, rows)
        return rows, _audit(source, "active", rows, elapsed, error)
    cached_rows = _read_cache(source, max_cache_age)
    if cached_rows:
        return cached_rows, _audit(source, "cached", cached_rows, elapsed, error or "live source empty", cached=True)
    return [], _audit(source, "blocked" if error else "empty", [], elapsed, error)


def _direct_jobs(sports: Iterable[str]) -> List[Tuple[str, Callable[[], List[Dict[str, Any]]]]]:
    """Return fast, non-browser jobs ordered by reliability/cost.

    Real sportsbook APIs go first. Public fantasy/scraper-style fallbacks come
afterwards and can be skipped entirely on lean card runs.
    """
    import prop_hunter_odds_pp_ud as ppud
    jobs: List[Tuple[str, Callable[[], List[Dict[str, Any]]]]] = []

    try:
        import prop_hunter_sgo as sgo
        if sgo.configured():
            for sport in sports:
                jobs.append((f"sportsgameodds_{sport.lower()}", lambda s=sport: sgo.fetch_sgo_props({
                    "MLB":"baseball_mlb", "NBA":"basketball_nba", "WNBA":"basketball_wnba",
                    "NFL":"americanfootball_nfl", "NHL":"icehockey_nhl",
                    "NCAAB":"basketball_ncaab", "NCAAF":"americanfootball_ncaaf",
                }.get(s, s))))
    except Exception:
        pass

    try:
        import prop_hunter_oddsapi_io as oai
        if oai.configured():
            for sport in sports:
                jobs.append((f"oddsapi_io_{sport.lower()}", lambda s=sport: oai.fetch_oddsapi_io_props(s)))
    except Exception:
        pass

    try:
        import prop_hunter_kambi as kambi
        if kambi.configured():
            for sport in _season_active_sports(sports):
                jobs.append((f"kambi_{sport.lower()}", lambda s=sport: kambi.fetch_kambi_props(
                    s, max_events=max(1, int(os.getenv("PH_KAMBI_MAX_EVENTS", "2")))
                )))
    except Exception:
        pass

    jobs.extend([("underdog", ppud.fetch_underdog), ("sleeper", ppud.fetch_sleeper)])

    skip_blocked = str(os.getenv("PH_SKIP_BLOCKED_FREE", "0")).lower() in {"1","true","yes","on"}
    if not skip_blocked:
        for sport in sports:
            jobs.extend([
                (f"prizepicks_{sport.lower()}", lambda s=sport: ppud.fetch_prizepicks(s)),
                (f"draftkings_{sport.lower()}", lambda s=sport: ppud.fetch_draftkings(s)),
                (f"fanduel_{sport.lower()}", lambda s=sport: ppud.fetch_fanduel(s)),
                (f"bovada_{sport.lower()}", lambda s=sport: ppud.fetch_bovada(s)),
                (f"espn_bet_{sport.lower()}", lambda s=sport: ppud.fetch_espn_bet(s)),
            ])
    return jobs


def _browser_jobs(sports: Iterable[str], books: Iterable[str]) -> List[Tuple[str, Callable[[], List[Dict[str, Any]]]]]:
    try:
        from prop_hunter_browser_bookies import fetch_browser_source
    except Exception as exc:
        warn(f"browser source module unavailable; browser jobs skipped: {exc}")
        return []
    jobs: List[Tuple[str, Callable[[], List[Dict[str, Any]]]]] = []
    for book in books:
        for sport in sports:
            jobs.append((f"browser_{book}_{sport.lower()}", lambda b=book, s=sport: fetch_browser_source(b, s)[0]))
    return jobs


def _season_active_sports(sports: Iterable[str]) -> List[str]:
    month = datetime.now(timezone.utc).month
    active = []
    for sport in sports:
        if sport == "MLB" and 3 <= month <= 11:
            active.append(sport)
        elif sport == "WNBA" and 5 <= month <= 10:
            active.append(sport)
        elif sport == "NFL" and (month >= 8 or month <= 2):
            active.append(sport)
        elif sport == "NBA" and (month >= 9 or month <= 6):
            active.append(sport)
        elif sport == "NHL" and (month >= 9 or month <= 6):
            active.append(sport)
        elif sport == "NCAAB" and (month >= 10 or month <= 4):
            active.append(sport)
        elif sport == "NCAAF" and (month >= 8 or month <= 1):
            active.append(sport)
    return active or list(sports)


def _upsert_chunks(table: str, rows: List[Dict[str, Any]], conflict: Optional[str] = None, size: int = 250) -> None:
    for i in range(0, len(rows), size):
        upsert_rows(table, rows[i:i + size], conflict=conflict)

def persist_registry() -> None:
    rows = []
    for spec in as_rows():
        rows.append({
            "source_name": spec["key"], "source_type": spec["category"],
            "url": spec["homepage"], "sport": ",".join(spec["sports"]),
            "league": ",".join(spec["sports"]) or "ALL",
            "enabled": spec["active_by_default"], "priority": spec["priority"],
            "notes": spec["notes"],
            "raw": {"display_name": spec["name"], "access": spec["access"], "methods": list(spec["methods"])},
            "updated_at": now_iso(),
        })
    _upsert_chunks("prop_hunter_source_registry", rows, conflict="source_name", size=100)
    safe_json_write("prop_hunter_source_registry.json", rows)


def _snapshot_rows_for_db(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Keep live cache richness without requiring another Supabase migration.

    The current table already stores ``raw`` JSON, so new Underdog side-price and
    joined game/player fields remain available there while unknown top-level keys
    are removed from the database payload.
    """
    transient = {
        "higher_odds_decimal", "lower_odds_decimal",
        "higher_american", "lower_american",
        "higher_payout_multiplier", "lower_payout_multiplier",
        "game_title", "position", "source_payload_observed",
        "observed_at",  # provider receipt is persisted canonically as snapshot_ts
    }
    # The deployed snapshot table has no market_label column. Preserve the
    # exact optional provider label in raw JSON rather than retrying a rejected
    # database write for every chunk. Keep all local rows unchanged.
    result = []
    for row in rows or []:
        payload = {k: v for k, v in row.items() if k not in transient and k != "market_label"}
        if "market_label" in row and isinstance(payload.get("raw"), dict):
            payload["raw"] = dict(payload["raw"])
            payload["raw"].setdefault("market_label", row["market_label"])
        result.append(payload)
    return result


def collect(sport_filter: Optional[str] = None, mode: str = "fast") -> List[Dict[str, Any]]:
    sports = [sport_filter.upper()] if sport_filter else list(SPORTS)
    sports = [s for s in sports if s in {"MLB", "NBA", "WNBA", "NFL", "NHL", "NCAAB", "NCAAF"}]
    max_cache_age = 8 if mode == "fast" else 30
    all_rows: List[Dict[str, Any]] = []
    audits: List[Dict[str, Any]] = []

    fallback_target = max(1, int(os.getenv("PH_DIRECT_ROWS_PER_SPORT_TARGET", "20")))
    priced_by_sport: Dict[str, int] = {}
    for source, fn in _direct_jobs(sports):
        source_sport = source.rsplit("_", 1)[-1].upper() if "_" in source else ""
        is_fallback_api = source.startswith("oddsapi_io_") or source.startswith("kambi_")
        if is_fallback_api and priced_by_sport.get(source_sport, 0) >= fallback_target:
            audit = _audit(source, "skipped_covered", [], 0.0,
                           f"earlier source already has {priced_by_sport[source_sport]} priced rows")
            audits.append(audit)
            print(f"source {source}: 0 | skipped_covered", flush=True)
            continue
        rows, audit = _call(source, fn, max_cache_age)
        all_rows.extend(rows); audits.append(audit)
        for row in rows:
            try:
                dec = float(row.get("odds_decimal") or 0)
            except Exception:
                dec = 0.0
            if dec > 1:
                sp = str(row.get("sport") or row.get("league") or source_sport).upper()
                priced_by_sport[sp] = priced_by_sport.get(sp, 0) + 1
        print(f"source {source}: {len(rows)} | {audit['status']}", flush=True)

    direct_odds_rows = sum(1 for row in all_rows if to_float(row.get("odds_decimal")) and float(row.get("odds_decimal")) > 1)
    priced_pickem_rows = sum(1 for row in all_rows if to_float(row.get("higher_odds_decimal")) and to_float(row.get("lower_odds_decimal")))
    print(f"direct coverage: sportsbook={direct_odds_rows} priced_pickem={priced_pickem_rows}", flush=True)

    browser_enabled = str(os.getenv("PH_BROWSER_ENABLED", "0")).lower() in {"1", "true", "yes", "on"}
    run_browser = browser_enabled and (mode in {"all", "browser"} or (mode == "fast" and direct_odds_rows == 0))
    if run_browser:
        if mode == "fast":
            books = [x.strip() for x in os.getenv(
                "PH_FAST_BROWSER_BOOKS", "bet365"
            ).split(",") if x.strip()]
            max_browser = int(os.getenv("PH_FAST_BROWSER_JOBS", "2"))
            browser_sports = _season_active_sports(sports)
            print(
                f"no verified direct prices — browser fallback: "
                f"{','.join(browser_sports)} / {max_browser} jobs",
                flush=True,
            )
        else:
            books = [x.strip() for x in os.getenv(
                "PH_BROWSER_BOOKS", "bet365,betmgm,caesars,betrivers,superbook,fanatics,hardrock,thescore,betr,dabble,chalkboard,parlayplay"
            ).split(",") if x.strip()]
            max_browser = int(os.getenv("PH_MAX_BROWSER_JOBS", "12"))
            browser_sports = _season_active_sports(sports)

        for source, fn in _browser_jobs(browser_sports, books)[:max_browser]:
            rows, audit = _call(source, fn, max_cache_age)
            all_rows.extend(rows)
            audits.append(audit)
            print(f"source {source}: {len(rows)} | {audit['status']}", flush=True)

    dedup: Dict[str, Dict[str, Any]] = {}
    for row in all_rows:
        dedup[_row_key(row)] = row
    rows = list(dedup.values())
    try:
        from prop_hunter_market_consensus import enrich as _enrich_consensus
        rows = _enrich_consensus(rows)
    except Exception as exc:
        warn(f"market consensus skipped: {exc}")

    safe_json_write(OUT_FILE, rows)
    safe_json_write("prop_hunter_source_health.json", audits)
    _upsert_chunks("prop_hunter_prop_snapshots", _snapshot_rows_for_db(rows), conflict="snapshot_id", size=200)
    audit_db = [{
        "source_name": a.get("item_key"), "sport": ",".join((a.get("payload") or {}).get("sports", [])),
        "check_type": "source_health", "status": a.get("status"), "message": a.get("message"),
        "latency_ms": int(float((a.get("payload") or {}).get("elapsed_s", 0)) * 1000),
        "raw": a.get("payload") or {},
    } for a in audits]
    _upsert_chunks("prop_hunter_source_audit", audit_db, conflict=None, size=100)
    persist_registry()
    print(f"ALL FREE SOURCES: {len(rows)} unique rows from {len(audits)} checks", flush=True)
    return rows


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", choices=["fast", "all", "browser"], default="fast")
    parser.add_argument("--sport", choices=["MLB", "NBA", "WNBA", "NFL", "NHL", "NCAAB", "NCAAF"])
    args = parser.parse_args()
    collect(args.sport, args.mode)


if __name__ == "__main__":
    main()

