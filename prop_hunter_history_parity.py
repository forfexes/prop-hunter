"""Offline independent full-record parity for an immutable gamelog archive namespace.

This module never exports, copies, uploads, prunes, applies, or opens a
database. Caller opens an existing archive read-only and independently
establishes source scope, full column schema, row count and frozen manifest.
Matching a caller-reviewed manifest does not authenticate data or establish
redistribution rights. A subset needs an isolated archive namespace; no
filter or fallback silently narrows an existing namespace.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from hmac import compare_digest

from prop_hunter_history_sqlite import NATURAL_KEY, required_text, verify_expected_snapshot
from prop_hunter_snapshot_manifest import (
    JsonNumber, canonical, object_pairs, rejected_constant, MAX_LINE_BYTES, MAX_ROWS,
)

_REQUIRED = frozenset(NATURAL_KEY) | {"id", "game_date", "raw"}
_HEX = re.compile(r"[0-9a-f]{64}")


def _digest_text(value):
    if type(value) is not str or _HEX.fullmatch(value) is None:
        raise ValueError("Invalid independently reviewed digest")
    return value


def _schema_hash(schema, expected):
    if (type(schema) is not dict or not _REQUIRED <= set(schema)
            or any(type(k) is not str or not k or type(v) is not str or not v
                   for k, v in schema.items())):
        raise ValueError("Invalid independently reviewed full schema")
    actual = hashlib.sha256(json.dumps(
        schema, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("ascii")).hexdigest()
    if not compare_digest(actual, _digest_text(expected)):
        raise ValueError("Source schema differs from reviewed full schema")
    return actual


def _parse(raw):
    return json.loads(raw, parse_int=JsonNumber, parse_float=JsonNumber,
                      parse_constant=rejected_constant, object_pairs_hook=object_pairs)


def _read_rows(stream, schema, expected_rows, match=None):
    if type(expected_rows) is not int or not 0 < expected_rows <= MAX_ROWS:
        raise ValueError("Invalid independent source count")
    seen = {}
    while True:
        line = stream.readline(MAX_LINE_BYTES + 1)
        if not line:
            break
        if type(line) is not bytes or len(line) > MAX_LINE_BYTES or len(seen) >= expected_rows:
            raise ValueError("Source export exceeds bounds")
        row = _parse(line)
        if type(row) is not dict or set(row) != set(schema):
            raise ValueError("Incomplete source export columns")
        key = row["id"]
        if (not isinstance(key, JsonNumber) or not re.fullmatch(r"[1-9][0-9]{0,18}", key)
                or not 0 < int(key) < 2**63 or int(key) in seen):
            raise ValueError("Duplicate or invalid source row ID")
        day = row["game_date"]
        if type(day) is not str or date.fromisoformat(day).isoformat() != day:
            raise ValueError("Missing or noncanonical game date")
        for field in NATURAL_KEY:
            if type(row[field]) is not str or not row[field] or row[field] != row[field].strip():
                raise ValueError("Invalid source row identity")
        digest = hashlib.sha256(canonical(row).encode("ascii")).digest()
        if match is not None:
            match(int(key), digest)
        seen[int(key)] = digest
    if len(seen) != expected_rows:
        raise ValueError("Independent cohort cardinality mismatch")
    return seen


def _manifest(source, source_scope, schema_sha, seen):
    # Scope labels are explicit opaque reviewed identities, not inferred dates.
    if type(source) is not str or type(source_scope) is not str:
        raise ValueError("Invalid source namespace or scope")
    h = hashlib.sha256(b"PH gamelog archive parity v1\0" + bytes.fromhex(schema_sha))
    for field in (required_text(source), required_text(source_scope)):
        encoded = field.encode("utf-8")
        if len(encoded) > 1024:
            raise ValueError("Invalid source namespace or scope")
        h.update(len(encoded).to_bytes(4, "big"))
        h.update(encoded)
    h.update(len(seen).to_bytes(8, "big"))
    for key, digest in sorted(seen.items()):
        h.update(key.to_bytes(8, "big"))
        h.update(digest)
    return h.hexdigest()


def source_manifest(stream, source, source_scope, *, schema, expected_schema_sha256,
                    expected_rows):
    """Plan-only digest for the independent frozen source export; no archive I/O."""
    schema_sha = _schema_hash(schema, expected_schema_sha256)
    rows = _read_rows(stream, schema, expected_rows)
    return {"status": "source_manifest_only", "rows": len(rows), "schema_sha256": schema_sha,
            "manifest_sha256": _manifest(source, source_scope, schema_sha, rows)}


def verify_complete_archive_readback(db, stream, source, source_scope, *, schema,
                                     expected_schema_sha256, expected_rows,
                                     expected_source_manifest_sha256):
    """Compare exact independently exported payloads with immutable archive readback.

    The source manifest must already be independently established. No delete,
    migration, update or other authority is returned. Only read-only SQL.
    """
    expected_manifest = _digest_text(expected_source_manifest_sha256)
    schema_sha = _schema_hash(schema, expected_schema_sha256)
    verify_expected_snapshot(db, source, expected_rows)

    def match(row_id, digest):
        payload = db.execute(
            "SELECT payload FROM gamelog_archive_v1 WHERE source=? AND row_id=?",
            (source, row_id),
        ).fetchone()
        if (not payload or not compare_digest(
                hashlib.sha256(canonical(_parse(payload[0])).encode("ascii")).digest(), digest
        )):
            raise ValueError("Source/archive row mismatch")

    rows = _read_rows(stream, schema, expected_rows, match)
    manifest = _manifest(source, source_scope, schema_sha, rows)
    if not compare_digest(manifest, expected_manifest):
        raise ValueError("Frozen source manifest or scope mismatch")
    return {"status": "verified_equal", "rows": len(rows), "schema_sha256": schema_sha,
            "manifest_sha256": manifest}
