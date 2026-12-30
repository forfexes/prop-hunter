"""Synthetic tests only; no external data, network, archive files or writes."""
import hashlib
import io
import json
import sqlite3
import unittest

from prop_hunter_history_sqlite import create_schema, import_batch
from prop_hunter_history_parity import source_manifest, verify_complete_archive_readback

SCHEMA = dict(id="bigint", sport="text", league="text", season="text",
              game_id="text", normalized_name="text", game_date="date",
              raw="jsonb", points="double precision", optional="text")
HASH = hashlib.sha256(json.dumps(SCHEMA, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
SOURCE = "synthetic-project"
SCOPE = "synthetic-frozen-cohort"


def row(idx=1):
    return dict(id=idx, sport="SYNTHETIC", league="TEST", season="2000",
                game_id=f"game-{idx}", normalized_name="fake-player",
                game_date=f"2000-01-{idx:02}", raw={"measurement": 0}, points=7, optional=None)


def stream(rows):
    return io.BytesIO(b"".join((json.dumps(x) + "\n").encode() for x in rows))


class ParityTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        create_schema(self.db)
        self.rows = [row(1), row(2)]
        import_batch(self.db, SOURCE, self.rows)
        self.source_proof = source_manifest(stream(self.rows), SOURCE, SCOPE, schema=SCHEMA,
                                            expected_schema_sha256=HASH, expected_rows=2)

    def tearDown(self):
        self.db.close()

    def check(self, rows=None, *, stream_override=None, db=None, **kwargs):
        args = dict(schema=SCHEMA, expected_schema_sha256=HASH, expected_rows=2,
                    expected_source_manifest_sha256=self.source_proof["manifest_sha256"])
        args.update(kwargs)
        source = args.pop("source", SOURCE)
        scope = args.pop("source_scope", SCOPE)
        data = stream_override if stream_override is not None else stream(self.rows if rows is None else rows)
        return verify_complete_archive_readback(db or self.db, data, source, scope, **args)

    def test_exact_order_independent(self):
        self.assertEqual(self.check()["status"], "verified_equal")
        swapped = [dict(reversed(list(r.items()))) for r in reversed(self.rows)]
        self.assertEqual(self.check(swapped)["manifest_sha256"], self.source_proof["manifest_sha256"])

    def test_partial_payload_import_is_not_archive_proof(self):
        one = row()
        del one["raw"]
        d = sqlite3.connect(":memory:")
        try:
            create_schema(d)
            import_batch(d, SOURCE, [one, row(2)])
            with self.assertRaises(ValueError):
                self.check(db=d)
        finally:
            d.close()
        with self.assertRaises(ValueError):
            self.check([one, row(2)])

    def test_wrong_payload_and_cardinality(self):
        for case in ([dict(row(), points=8), row(2)], [dict(row(), raw={"measurement": 1}), row(2)],
                     [], [row()], [row(), row()], [row(), row(2), row(3)], [dict(row(), id=3), row(2)]):
            with self.subTest(case=case), self.assertRaises(ValueError):
                self.check(case)

    def test_required_identity_and_game_date(self):
        for row1 in (dict(row(), id=True), dict(row(), id=1.0), dict(row(), game_date=None),
                     dict(row(), game_date="2000-1-1"), dict(row(), normalized_name=""),
                     dict(row(), game_id=" game")):
            with self.subTest(row=row1), self.assertRaises(ValueError):
                self.check([row1, row(2)])

    def test_reviewed_schema_digest_count_scope(self):
        reduced = {k:v for k,v in SCHEMA.items() if k!="optional"}
        for update in (dict(schema=reduced), dict(schema=dict(SCHEMA,points="numeric")),
                       dict(expected_schema_sha256="0"*64), dict(expected_rows=1),
                       dict(expected_rows=True), dict(expected_rows=0),
                       dict(expected_source_manifest_sha256="0"*64),
                       dict(source_scope="different"), dict(source="different")):
            with self.subTest(update=update), self.assertRaises(ValueError):
                self.check(**update)

    def test_duplicate_json_key_and_precision_loss(self):
        bad = json.dumps(row()).replace('"id": 1', '"id": 1, "id": 1') + "\n" + json.dumps(row(2)) + "\n"
        with self.assertRaises(ValueError):
            self.check(stream_override=io.BytesIO(bad.encode()))
        high = json.dumps(dict(row(), raw={"measurement": "FLOAT"})).replace('"FLOAT"', "1.0000000000000000001")
        frozen = high + "\n" + json.dumps(row(2)) + "\n"
        d=sqlite3.connect(":memory:")
        try:
            create_schema(d)
            import_batch(d, SOURCE, [json.loads(high), row(2)])
            proof = source_manifest(io.BytesIO(frozen.encode()), SOURCE, SCOPE, schema=SCHEMA,
                                    expected_schema_sha256=HASH, expected_rows=2)
            with self.assertRaises(ValueError):
                self.check(db=d,stream_override=io.BytesIO(frozen.encode()),
                           expected_source_manifest_sha256=proof["manifest_sha256"])
        finally:
            d.close()

    def test_no_writes_during_readback(self):
        def deny_writes(action, _a, _b, _db, _source):
            if action in (sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE,
                          sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_ALTER_TABLE):
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK
        self.db.set_authorizer(deny_writes)
        self.assertEqual(self.check()["rows"],2)


if __name__ == "__main__":
    unittest.main()
