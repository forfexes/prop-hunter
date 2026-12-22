#!/usr/bin/env python3
"""Fail-closed guard for any FUTURE gamelog deletion. Pure functions, no I/O, no deletes.

Deleting history is disabled in prop_hunter_gamelog_retention.py. If it is ever enabled,
it must call `deletion_verdict` first and delete NOTHING unless the verdict is allowed:

* a validated archive proof exists (source, verified_rows, max_id, verified_at, integrity ok),
* the proof is fresh (PH_RETENTION_PROOF_MAX_AGE_DAYS, default 7),
* every candidate id is covered by the proof (max candidate id <= proof max_id),
* the proof row count is at least the number of rows that would be deleted,
* deletion batch size is bounded (PH_RETENTION_MAX_DELETE, default 5000).

`capacity_status` is the explicit growth limit: while deletion is blocked the table must not
grow without bound, so crossing the limit is reported loudly (warning/alert), never "fixed"
by deleting.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

DEFAULT_CAPACITY_ROWS = 400_000
WARN_FRACTION = 0.8


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def capacity_status(total_rows: int, limit: Optional[int] = None) -> Dict[str, Any]:
    limit = _int_env("PH_GAMELOG_CAPACITY_ROWS", DEFAULT_CAPACITY_ROWS) if limit is None else int(limit)
    if limit <= 0:
        return {"level": "invalid", "total_rows": total_rows, "limit": limit,
                "message": "capacity limit must be positive; refusing to run unbounded"}
    if total_rows > limit:
        level = "exceeded"
    elif total_rows >= limit * WARN_FRACTION:
        level = "warn"
    else:
        level = "ok"
    return {"level": level, "total_rows": total_rows, "limit": limit,
            "message": f"gamelogs {total_rows}/{limit} rows ({level})"}


def _parse_time(value: Any) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def deletion_verdict(candidate_ids: Iterable[int], proof: Optional[Dict[str, Any]],
                     *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return {"allowed": bool, "reasons": [...]}; any doubt means not allowed."""
    reasons: List[str] = []
    ids = [i for i in candidate_ids]
    now = now or datetime.now(timezone.utc)
    if not ids:
        return {"allowed": False, "reasons": ["no candidates"]}
    if any(type(i) is not int or i <= 0 for i in ids):
        reasons.append("candidate ids must be positive integers")
    if len(ids) > _int_env("PH_RETENTION_MAX_DELETE", 5000):
        reasons.append("deletion batch exceeds PH_RETENTION_MAX_DELETE")
    if not isinstance(proof, dict):
        reasons.append("no archive proof")
    else:
        if proof.get("integrity_check") != "ok":
            reasons.append("archive integrity not ok")
        verified = proof.get("verified_rows")
        max_id = proof.get("max_id")
        if type(verified) is not int or verified < len(ids):
            reasons.append("archive has fewer verified rows than candidates")
        valid_ids = [i for i in ids if type(i) is int]
        if type(max_id) is not int or (valid_ids and max(valid_ids) > max_id):
            reasons.append("candidate ids not covered by archive max_id")
        if not str(proof.get("source") or "").strip():
            reasons.append("archive proof has no source project")
        stamp = _parse_time(proof.get("verified_at"))
        max_age = timedelta(days=_int_env("PH_RETENTION_PROOF_MAX_AGE_DAYS", 7))
        if stamp is None or now - stamp > max_age or stamp > now + timedelta(minutes=5):
            reasons.append("archive proof missing, stale or from the future")
    return {"allowed": not reasons, "reasons": reasons}
