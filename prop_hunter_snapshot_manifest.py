#!/usr/bin/env python3
"""Offline equality check for complete, independently exported snapshot JSONL files.

Export each frozen table independently with the same PostgreSQL settings:
UTC, ISO DateStyle, extra_float_digits=3; one to_jsonb(t)::text object per line.
Preserve all 61 columns and numeric lexemes. Supply the independently verified
source count from the same frozen snapshot. This tool does not establish
backup completeness itself, copy data, access credentials, or permit cutover.
No raw row or ID is printed. Input files are opened read-only; only an
ephemeral in-memory SQLite index of IDs and SHA256 row hashes is used.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta

COLUMNS = {"snapshot_id":"text",
    "source":"text",
    "bookmaker":"text",
    "sport":"text",
    "league":"text",
    "source_event_id":"text",
    "event_id":"text",
    "game_id":"text",
    "player_name":"text",
    "normalized_name":"text",
    "market":"text",
    "market_key":"text",
    "direction":"text",
    "line":"float8",
    "odds":"float8",
    "odds_decimal":"float8",
    "period":"text",
    "is_live":"bool",
    "commence_time":"timestamptz",
    "raw":"jsonb",
    "created_at":"timestamptz",
    "updated_at":"timestamptz",
    "id":"int8",
    "source_sport_key":"text",
    "home_team":"text",
    "away_team":"text",
    "snapshot_ts":"timestamptz",
    "run_id":"text",
    "country":"text",
    "game_date":"date",
    "game":"text",
    "team":"text",
    "opponent":"text",
    "market_group":"text",
    "implied_prob":"float8",
    "fair_prob":"float8",
    "edge_pct":"float8",
    "source_confidence":"float8",
    "date":"date",
    "player":"text",
    "side":"text",
    "book":"text",
    "cache_fallback":"bool",
    "cache_age_hours":"float8",
    "source_trust":"float8",
    "consensus_line":"float8",
    "line_dispersion":"float8",
    "best_odds":"float8",
    "book_consensus":"float8",
    "consensus_sources":"int4",
    "price_type":"text",
    "market_original":"text",
    "alternate_line":"bool",
    "bet_builder":"bool",
    "card_eligible":"bool",
    "settlement_supported":"bool",
    "risk_class":"text",
    "odds_observed":"bool",
    "source_url":"text",
    "game_title":"text",
    "selection":"text"}
REQUIRED = {"snapshot_id", "created_at", "updated_at"}
MAX_ROWS = 500_000  # per export; hard bound on in-memory index
MAX_LINE_BYTES = 8 * 1024 * 1024
MAX_ID_BYTES = 1024
MAX_INDEX_KEY_BYTES = 64 * 1024 * 1024  # per export
NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)$")
SCHEMA_SHA256 = hashlib.sha256(
    json.dumps(COLUMNS, sort_keys=True, separators=(",", ":")).encode("ascii")
).hexdigest()


class InvalidExport(ValueError):
    """Input cannot prove snapshot parity."""


class JsonNumber(str):
    """Retain JSON number token exactly (no float rounding or exponent rewriting)."""


def rejected_constant(_):
    raise InvalidExport("non-JSON constant")


def object_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidExport("duplicate JSON object key")
        result[key] = value
    return result


def canonical(value):
    if isinstance(value, JsonNumber):
        return str(value)
    if type(value) is str:
        # PostgreSQL text/jsonb does not contain NUL or invalid Unicode scalars.
        if "\x00" in value:
            raise InvalidExport("NUL in JSON string")
        value.encode("utf-8", "strict")
        return json.dumps(value, ensure_ascii=True)
    if value is None:
        return "null"
    if type(value) is bool:
        return "true" if value else "false"
    if type(value) is list:
        return "[" + ",".join(canonical(v) for v in value) + "]"
    if type(value) is dict:
        return "{" + ",".join(canonical(k) + ":" + canonical(value[k])
                              for k in sorted(value)) + "}"
    raise InvalidExport("unsupported JSON value")


def validate_row(row):
    if type(row) is not dict or set(row) != set(COLUMNS):
        raise InvalidExport("expected exactly all 61 snapshot columns")
    sid = row["snapshot_id"]
    if type(sid) is not str or not sid.strip() or len(sid.encode("utf-8")) > MAX_ID_BYTES:
        raise InvalidExport("invalid snapshot_id")
    for field, datatype in COLUMNS.items():
        value = row[field]
        if value is None:
            # SQL NULL is impossible for raw, but JSONB literal null is valid.
            if field in REQUIRED:
                raise InvalidExport("required column is null")
            continue
        if datatype == "text" and type(value) is not str:
            raise InvalidExport("invalid text column")
        if datatype == "bool" and type(value) is not bool:
            raise InvalidExport("invalid boolean column")
        if datatype in ("int4", "int8"):
            if not isinstance(value, JsonNumber) or not NUMBER.fullmatch(value):
                raise InvalidExport("invalid integer column")
            lo, hi = (-2**31, 2**31 - 1) if datatype == "int4" else (-2**63, 2**63 - 1)
            if len(value) > 20 or not lo <= int(value) <= hi:
                raise InvalidExport("integer out of range")
        if datatype == "float8" and not (
            isinstance(value, JsonNumber) or
            (type(value) is str and value in {"NaN", "Infinity", "-Infinity"})
        ):
            raise InvalidExport("invalid float column")
        if datatype == "float8" and isinstance(value, JsonNumber):
            fvalue = float(value)
            if not math.isfinite(fvalue):
                raise InvalidExport("float out of range")
        if datatype == "date" and (type(value) is not str or
                                  date.fromisoformat(value).isoformat() != value):
            raise InvalidExport("invalid ISO date column")
        if datatype == "timestamptz":
            if type(value) is not str or "T" not in value:
                raise InvalidExport("invalid timestamp column")
            parsed = datetime.fromisoformat(value)
            if parsed.utcoffset() != timedelta(0):
                raise InvalidExport("timestamp must have UTC offset")
    return sid


def load_export(db, table, stream):
    if table not in {"source", "target"}:
        raise ValueError("invalid index table")
    count = 0
    key_bytes = 0
    while True:
        line = stream.readline(MAX_LINE_BYTES + 1)
        if not line:
            break
        count += 1
        if count > MAX_ROWS:
            raise InvalidExport(f"{table} exceeds maximum rows")
        try:
            if len(line) > MAX_LINE_BYTES:
                raise InvalidExport("JSONL line too long")
            row = json.loads(line.decode("utf-8"), parse_int=JsonNumber,
                             parse_float=JsonNumber, parse_constant=rejected_constant,
                             object_pairs_hook=object_pairs)
            sid = validate_row(row)
            key_bytes += len(sid.encode("utf-8"))
            if key_bytes > MAX_INDEX_KEY_BYTES:
                raise InvalidExport("index key budget exceeded")
            digest = hashlib.sha256(canonical(row).encode("ascii")).digest()
            db.execute(f"INSERT INTO {table}(id,digest) VALUES (?,?)", (sid, digest))
        except sqlite3.IntegrityError:
            raise InvalidExport(f"{table} row {count}: duplicate snapshot_id") from None
        except (ValueError, UnicodeError, RecursionError):
            raise InvalidExport(f"{table} row {count}: malformed snapshot record") from None
    return count


def manifest_sha256(db, table):
    if table not in {"source", "target"}:
        raise ValueError("invalid index table")
    digest = hashlib.sha256(b"PH snapshot JSONL manifest v1\0" + bytes.fromhex(SCHEMA_SHA256))
    for sid, row_hash in db.execute(f"SELECT id,digest FROM {table} ORDER BY id COLLATE BINARY"):
        encoded = sid.encode("utf-8")
        digest.update(len(encoded).to_bytes(4, "big"))
        digest.update(encoded)
        digest.update(row_hash)
    return digest.hexdigest()


def compare_exports(source, target, expected_source_count):
    if (type(expected_source_count) is not int or
            not 0 < expected_source_count <= MAX_ROWS):
        raise InvalidExport("authoritative source count must be positive and within maximum")
    db = sqlite3.connect(":memory:")
    try:
        db.execute("PRAGMA temp_store=MEMORY")
        for table in ("source", "target"):
            db.execute(f"CREATE TABLE {table}(id TEXT PRIMARY KEY COLLATE BINARY, digest BLOB NOT NULL) WITHOUT ROWID")
        source_count = load_export(db, "source", source)
        target_count = load_export(db, "target", target)
        matching, conflicts = db.execute(
            "SELECT count(*) FILTER (WHERE s.digest=t.digest),"
            " count(*) FILTER (WHERE s.digest<>t.digest)"
            " FROM source s JOIN target t ON s.id=t.id"
        ).fetchone()
        missing = source_count - matching - conflicts
        extra = target_count - matching - conflicts
        source_hash = manifest_sha256(db, "source")
        target_hash = manifest_sha256(db, "target")
        verified = (source_count == expected_source_count == target_count and
                    matching == source_count and missing == extra == conflicts == 0 and
                    source_hash == target_hash)
        return {
            "status": "verified_equal" if verified else "not_equal",
            "expected_source_count": expected_source_count,
            "source_count": source_count, "target_count": target_count,
            "matching_rows": matching, "conflicting_rows": conflicts,
            "missing_target_rows": missing, "extra_target_rows": extra,
            "source_manifest_sha256": source_hash, "target_manifest_sha256": target_hash,
            "schema_sha256": SCHEMA_SHA256,
        }
    finally:
        db.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_jsonl")
    parser.add_argument("target_jsonl")
    parser.add_argument("--expected-source-count", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        with open(args.source_jsonl, "rb") as source, open(args.target_jsonl, "rb") as target:
            if os.path.samestat(os.fstat(source.fileno()), os.fstat(target.fileno())):
                raise InvalidExport("source and target must be independent files")
            report = compare_exports(source, target, args.expected_source_count)
    except InvalidExport as exc:
        print(json.dumps({"status": "invalid_export", "error": str(exc)}, sort_keys=True))
        return 2
    except (OSError, sqlite3.Error):
        # Avoid file paths or underlying provider record material in logs.
        print(json.dumps({"status": "invalid_export", "error": "file or local index unavailable"}))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "verified_equal" else 1


if __name__ == "__main__":
    sys.exit(main())
