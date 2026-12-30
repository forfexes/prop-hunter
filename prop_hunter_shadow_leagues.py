#!/usr/bin/env python3
"""Collect additional leagues in shadow mode.

Shadow rows enrich the data lake but are never card-eligible. They reuse the
existing prop snapshot table and its 7-day retention, so no new table or
unbounded storage path is introduced.
"""
from __future__ import annotations

import os
import math
from collections import Counter
from typing import Any, Dict, List

from prop_hunter_shared_utils import log, now_iso, to_float, upsert_rows
from prop_hunter_source_orchestrator import _normalise, _snapshot_rows_for_db

MAX_EVENTS = max(1, min(5, int(os.getenv("PH_SHADOW_MAX_EVENTS", "3"))))
SHADOW_LEAGUES = {
    "SWISS_NL": {"oddspapi": "icehockey_swiss_nl", "oddspapi_events": 2},
    "AHL": {"sgo": "icehockey_ahl", "oddspapi": "icehockey_ahl", "oddspapi_events": 2},
    "CFL": {"sgo": "americanfootball_cfl", "oddspapi": "americanfootball_cfl", "oddspapi_events": 2},
    "EUROCUP": {"oddspapi": "basketball_eurocup", "oddspapi_events": 2},
    "NBA_G_LEAGUE": {"sgo": "basketball_g_league", "oddspapi": "basketball_g_league", "oddspapi_events": 2},
    "SHL": {"sgo": "icehockey_shl", "oddspapi": "icehockey_shl", "oddspapi_events": 2},
}


def _shadow_row(row: Dict[str, Any], league: str, source_name: str) -> Dict[str, Any] | None:
    if not isinstance(row, dict):
        return None
    row = dict(row)
    # Do not silently relabel a quote from a different competition.
    labels = {str(row[k]).strip().upper() for k in ("league", "sport") if row.get(k)}
    if labels != {league}:
        return None
    row["sport"] = league
    row["league"] = league
    row["card_eligible"] = False
    row["settlement_supported"] = False
    row["risk_class"] = "shadow"
    raw = dict(row["raw"]) if isinstance(row.get("raw"), dict) else {}
    raw.update({
        "shadow_league": True,
        "shadow_source": source_name,
        "card_eligible": False,
        "collected_at": now_iso(),
    })
    row["raw"] = raw
    if not row.get("created_at"):
        row["created_at"] = raw.get("last_updated") or raw.get("changed_at") or now_iso()
    out = _normalise(row, source_name)
    if not out:
        return None
    price = to_float(out.get("odds_decimal"))
    if not str(out.get("player_name") or "").strip() or price is None or not math.isfinite(price) or price <= 1:
        return None
    # Normalisation may drop flags: the shadow source is never publishable.
    out.update(card_eligible=False, settlement_supported=False, risk_class="shadow")
    return out


def _fetch_sgo(key: str):
    try:
        import prop_hunter_sgo as sgo
        if not sgo.configured():
            return [], "not_configured"
        rows = sgo.fetch_sgo_props(key, max_events=MAX_EVENTS)
        return rows, "ok" if rows else sgo.last_status()
    except Exception:
        return [], "request_error"


def _fetch_oddspapi(key: str, max_events: int = 1):
    try:
        import prop_hunter_oddspapi as op
        if not op.configured():
            return [], "not_configured"
        before = op.last_http()
        # The adapter has already latched all configured keys as exhausted.
        # Further league calls cannot make a new request in this process.
        # Report this separately from the actual provider refusal and no games.
        for item in before.values():
            if (isinstance(item, dict) and item.get("all_keys_exhausted") is True
                    and item.get("status") in (401, 429)):
                return [], f"deferred_http_{item['status']}"
        rows = op.fetch_oddspapi_props(key, max_events=max_events, pregame_only=True)
        if rows:
            return rows, "ok"
        after = op.last_http()
        # A cached failed sports catalogue and exhausted-key state are
        # relevant to all subsequent leagues in this process. Otherwise only
        # consider changed diagnostics from this request, never log URLs.
        relevant = [v for k, v in after.items() if isinstance(v, dict)
                    and (k == "sports" or v.get("all_keys_exhausted") or before.get(k) != v)]
        for item in relevant:
            status = item.get("status")
            if isinstance(status, int) and status >= 400:
                return [], f"http_{status}"
        if any(v.get("status") == "exception" for v in relevant):
            return [], "request_error"
        return [], "ok"
    except Exception:
        return [], "request_error"


def _collect_league(league, providers):
    attempts = []
    plans = []
    if providers.get("sgo"):
        plans.append(("sportsgameodds", lambda: _fetch_sgo(providers["sgo"])))
    if providers.get("oddspapi"):
        plans.append(("oddspapi", lambda: _fetch_oddspapi(
            providers["oddspapi"], int(providers.get("oddspapi_events") or 1))))
    for provider, fetch in plans:
        raw_rows, status = fetch()
        normalized = [_shadow_row(row, league, provider) for row in raw_rows]
        rows = list({str(r["snapshot_id"]): r for r in normalized
                     if r and r.get("snapshot_id")}.values())
        if raw_rows and not rows:
            status = "invalid_rows"
        attempts.append({"provider": provider, "status": status, "rows": len(rows)})
        if rows:
            return rows, provider, attempts
    return [], "", attempts


def main() -> None:
    all_rows: List[Dict[str, Any]] = []
    audit_rows: List[Dict[str, Any]] = []

    for league, providers in SHADOW_LEAGUES.items():
        rows, used, attempts = _collect_league(league, providers)
        status = ("active" if rows else
                  "empty" if attempts and all(x["status"] == "ok" for x in attempts)
                  else "degraded")
        all_rows.extend(rows)

        markets = Counter(str(r.get("market_key") or r.get("market") or "") for r in rows)
        books = {str(r.get("bookmaker") or "") for r in rows if r.get("bookmaker")}
        players = {str(r.get("player_name") or "").lower() for r in rows if r.get("player_name")}
        audit_rows.append({
            "source_name": f"shadow_{league.lower()}",
            "sport": league,
            "check_type": "shadow_data",
            "status": status,
            "message": f"provider={used or 'none'} rows={len(rows)} players={len(players)} books={len(books)} "
                       + ",".join(f"{x['provider']}:{x['status']}" for x in attempts),
            "latency_ms": 0,
            "raw": {
                "provider": used or None,
                "attempts": attempts,
                "rows": len(rows),
                "players": len(players),
                "books": len(books),
                "markets": dict(markets.most_common(25)),
                "card_eligible": False,
                "generated_at": now_iso(),
            },
        })
        log(f"shadow {league}: {audit_rows[-1]['message']} status={status}")
        if status == "degraded":
            log(f"::warning::Shadow {league} coverage degraded; inspect provider status")

    db_rows = _snapshot_rows_for_db(all_rows)
    for start in range(0, len(db_rows), 200):
        upsert_rows("prop_hunter_prop_snapshots", db_rows[start:start + 200], "snapshot_id")
    if audit_rows:
        upsert_rows("prop_hunter_source_audit", audit_rows, None)
    log(f"shadow data done rows={len(db_rows)} leagues={len(SHADOW_LEAGUES)}")


if __name__ == "__main__":
    main()

