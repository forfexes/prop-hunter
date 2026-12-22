#!/usr/bin/env python3
"""Offline lossless player-gamelog archive. No network or source mutations.

    python prop_hunter_history_sqlite.py archive.sqlite --source project-ref import batch.ndjson
    python prop_hunter_history_sqlite.py archive.sqlite --source project-ref verify

Input: bounded NDJSON exports of complete player_gamelogs records, including
the database id; use actual source project ID. Replays are idempotent and
conflicts abort the entire batch. Source licensing and export authorization
must be verified before storing an archive in GitHub. Does not change the
production L15 or settlement path.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
from datetime import date

MAX_BATCH_ROWS = 10000
NATURAL_KEY = ("sport", "league", "season", "game_id", "normalized_name")

SCHEMA = """
CREATE TABLE IF NOT EXISTS gamelog_archive_v1 (
    source TEXT NOT NULL,
    row_id INTEGER NOT NULL,
    sport TEXT NOT NULL,
    league TEXT NOT NULL,
    season TEXT NOT NULL,
    game_id TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    game_date TEXT NOT NULL,
    payload TEXT NOT NULL,
    digest TEXT NOT NULL,
    PRIMARY KEY (source, row_id),
    UNIQUE (source,sport,league,season,game_id,normalized_name)
);
CREATE INDEX IF NOT EXISTS gamelog_archive_v1_player_date
ON gamelog_archive_v1(source,sport,league,normalized_name,game_date DESC,row_id DESC);
"""


def required_text(value):
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError("Missing or invalid identity field")
    value = str(value)
    if not value or value != value.strip():
        raise ValueError("Empty or non-canonical identity field")
    return value


def prepare(source, row):
    source = required_text(source)
    if not isinstance(row, dict):
        raise ValueError("Expected complete gamelog object")
    row_id = row.get("id")
    if type(row_id) is not int or not 0 < row_id < 2**63:
        raise ValueError("Missing immutable source row id")
    identity = tuple(required_text(row.get(field)) for field in NATURAL_KEY)
    day = required_text(row.get("game_date"))
    if date.fromisoformat(day).isoformat() != day:
        raise ValueError("Expected canonical game date")
    payload = json.dumps(row, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
    return (source, row_id, *identity, day, payload, digest)


def create_schema(db):
    db.executescript(SCHEMA)


def import_batch(db, source, rows):
    """Atomic bounded import; do not call inside another transaction."""
    source = required_text(source)
    if db.in_transaction:
        raise ValueError("Import requires an independent transaction")
    inserted = replayed = 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        for index, row in enumerate(rows):
            if index >= MAX_BATCH_ROWS:
                raise ValueError("Split input into bounded batches")
            record = prepare(source, row)
            old = db.execute(
                "SELECT * FROM gamelog_archive_v1 WHERE source=? AND row_id=?",
                record[:2],
            ).fetchone()
            if old is not None:
                if tuple(old) != record:
                    raise ValueError("Conflicting archived source row id")
                replayed += 1
                continue
            try:
                db.execute(
                    "INSERT INTO gamelog_archive_v1 VALUES (?,?,?,?,?,?,?,?,?,?)",
                    record,
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("Conflicting archived game identity") from exc
            inserted += 1
    return {"inserted": inserted, "replayed": replayed}


def player_rows(db, source, sport, league, normalized_name, *, through, limit=15):
    """Read-only same-source payload retrieval; caller still applies form policy.

    Never joins players by name between sources, invents missing stats, counts
    DNPs, or treats this result as proof of L15 completeness.
    """
    day = date.fromisoformat(through)
    if day.isoformat() != through or type(limit) is not int or not 1 <= limit <= 10000:
        raise ValueError("Invalid date or limit")
    records = db.execute(
        """SELECT payload FROM gamelog_archive_v1
        WHERE source=? AND sport=? AND league=? AND normalized_name=? AND game_date<=?
        ORDER BY game_date DESC,row_id DESC LIMIT ?""",
        (source, sport, league, normalized_name, through, limit),
    )
    return [json.loads(payload) for payload, in records]


def verify(db, source):
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise ValueError("SQLite integrity check failed")
    count = 0
    for row in db.execute(
        "SELECT * FROM gamelog_archive_v1 WHERE source=? ORDER BY row_id",
        (required_text(source),),
    ):
        if prepare(source, json.loads(row[-2])) != tuple(row):
            raise ValueError("Archive payload/index/digest mismatch")
        count += 1
    return count


def ndjson(path):
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                yield json.loads(line)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database")
    parser.add_argument("--source", required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify")
    imp = commands.add_parser("import")
    imp.add_argument("input")
    args = parser.parse_args(argv)
    if args.command == "verify":
        from pathlib import Path
        uri = Path(args.database).resolve().as_uri() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True)
    else:
        db = sqlite3.connect(args.database)
    try:
        if args.command == "import":
            create_schema(db)
            result = import_batch(db, args.source, ndjson(args.input))
            result["verified_rows"] = verify(db, args.source)
        else:
            result = {"verified_rows": verify(db, args.source)}
        print(json.dumps(result, sort_keys=True))
    finally:
        db.close()


if __name__ == "__main__":
    main()
