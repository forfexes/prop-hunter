#!/usr/bin/env python3
"""Fail-closed guard for any FUTURE gamelog deletion. Pure functions, no I/O, no deletes.

No real deletion path exists or is wired to this module. If one is ever added it must call
`deletion_verdict` first and delete NOTHING unless the verdict is allowed.

Archive proof format (all fields required):
    {"source_project": "<exact Supabase project ref>",
     "integrity_check": "ok",
     "verified_at": "<ISO time>",
     "entries": {"<row id>": {"digest": "<sha256 hex of canonical payload>", "version": <int>}}}

`deletion_verdict(candidates, proof, expected_project, current_digests)`:
* candidates: ids that would be deleted (positive ints, bounded batch).
* expected_project: exact project ref of the database the rows come from.
* current_digests: {id: sha256 hex} computed from the CURRENT live payload of each candidate.
Every candidate id needs its own archive entry whose digest equals the current payload digest.
Missing id, corrected (changed) payload, wrong project, stale or malformed proof -> blocked.
A count or max_id is deliberately NOT accepted as evidence.

`capacity_status` is the explicit growth limit; `unknown` (count failed) is treated as unsafe.
"""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Mapping, Optional

DEFAULT_CAPACITY_ROWS = 400_000
WARN_FRACTION = 0.8
_SHA256 = re.compile(r"[0-9a-f]{64}")  # used with fullmatch: "$" would accept a trailing newline


def _int_env(name: str, default: int) -> int:
    try:
        return max(0, int(os.getenv(name, str(default))))
    except ValueError:
        return default


def capacity_status(total_rows: Optional[int], limit: Optional[int] = None) -> Dict[str, Any]:
    limit = _int_env("PH_GAMELOG_CAPACITY_ROWS", DEFAULT_CAPACITY_ROWS) if limit is None else limit
    if type(limit) is not int or limit <= 0:
        return {"level": "invalid", "total_rows": total_rows, "limit": limit,
                "message": "capacity limit must be a positive integer; refusing to run unbounded"}
    if type(total_rows) is not int or total_rows < 0:
        return {"level": "unknown", "total_rows": total_rows, "limit": limit,
                "message": "row count unavailable; treated as unsafe (fail closed)"}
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


def deletion_verdict(candidate_ids: Iterable[Any], proof: Optional[Mapping[str, Any]],
                     expected_project: Optional[str] = None,
                     current_digests: Optional[Mapping[Any, str]] = None,
                     *, now: Optional[datetime] = None) -> Dict[str, Any]:
    """Return {"allowed": bool, "reasons": [...]}; any doubt means not allowed."""
    reasons: List[str] = []
    ids = list(candidate_ids)
    now = now or datetime.now(timezone.utc)
    if not ids:
        return {"allowed": False, "reasons": ["no candidates"]}
    if any(type(i) is not int or i <= 0 for i in ids):
        return {"allowed": False, "reasons": ["candidate ids must be positive integers"]}
    if len(set(ids)) != len(ids):
        reasons.append("duplicate candidate ids")
    if len(ids) > _int_env("PH_RETENTION_MAX_DELETE", 5000):
        reasons.append("deletion batch exceeds PH_RETENTION_MAX_DELETE")
    project = str(expected_project or "").strip()
    if not project:
        reasons.append("expected project id not given")
    if not isinstance(current_digests, Mapping):
        reasons.append("current payload digests not given")
        current_digests = {}
    if not isinstance(proof, Mapping):
        reasons.append("no archive proof")
        return {"allowed": False, "reasons": reasons}

    if proof.get("integrity_check") != "ok":
        reasons.append("archive integrity not ok")
    source = proof.get("source_project")
    if not isinstance(source, str) or not source.strip() or (project and source != project):
        reasons.append("archive source project does not match expected project")
    stamp = _parse_time(proof.get("verified_at"))
    max_age = timedelta(days=_int_env("PH_RETENTION_PROOF_MAX_AGE_DAYS", 7))
    if stamp is None or now - stamp > max_age or stamp > now + timedelta(minutes=5):
        reasons.append("archive proof missing, stale or from the future")

    entries = proof.get("entries")
    if not isinstance(entries, Mapping):
        reasons.append("archive proof has no per-id entries")
        entries = {}
    missing = corrected = malformed = ambiguous = 0
    for i in ids:
        # Exactly one key per id: the int key XOR its string form, never both.
        keys = [k for k in (i, str(i)) if k in entries]
        if len(keys) > 1:
            ambiguous += 1
            continue
        entry = entries[keys[0]] if keys else None
        if not isinstance(entry, Mapping):
            missing += 1
            continue
        digest = entry.get("digest")
        version = entry.get("version")
        live_keys = [k for k in (i, str(i)) if k in current_digests]
        live = current_digests[live_keys[0]] if len(live_keys) == 1 else None
        if len(live_keys) > 1:
            ambiguous += 1
        elif not (type(version) is int and version > 0
                  and isinstance(digest, str) and _SHA256.fullmatch(digest)
                  and isinstance(live, str) and _SHA256.fullmatch(live)):
            malformed += 1
        elif digest != live:
            corrected += 1
    if missing:
        reasons.append(f"{missing} candidate id(s) not in archive")
    if ambiguous:
        reasons.append(f"{ambiguous} candidate id(s) with ambiguous duplicate keys")
    if malformed:
        reasons.append(f"{malformed} candidate id(s) with missing/invalid version or digest")
    if corrected:
        reasons.append(f"{corrected} candidate id(s) changed since archive (payload digest differs)")
    return {"allowed": not reasons, "reasons": reasons}
