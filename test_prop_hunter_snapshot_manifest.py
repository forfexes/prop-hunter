#!/usr/bin/env python3
"""Offline full-row manifest regression for the actual consolidation checker."""
import contextlib
import io
import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import prop_hunter_snapshot_manifest as M


def row(sid, **changes):
    value = dict.fromkeys(M.COLUMNS)
    value.update(snapshot_id=sid, raw={"note": "test", "high": 9007199254740993},
                 created_at="2026-12-21T00:00:00+00:00", updated_at="2026-12-21T00:00:00+00:00")
    value.update(changes)
    return value


def export(*rows):
    return io.BytesIO("".join(json.dumps(r, ensure_ascii=True) + "\n" for r in rows).encode())


def compare(source, target, expected=2):
    return M.compare_exports(export(*source), export(*target), expected)


class SnapshotManifest(unittest.TestCase):
    def test_reordered_rows_and_json_object_keys_match(self):
        a, b = row("x", raw={"b": 2, "a": 1}), row("é", odds_decimal=2.1)
        r = compare([a,b], [dict(reversed(list(b.items()))), row("x", raw={"a":1,"b":2})])
        self.assertEqual(r["status"], "verified_equal")
        self.assertEqual(r["matching_rows"], 2)
        self.assertEqual(r["source_manifest_sha256"], r["target_manifest_sha256"])
        self.assertEqual(len(M.COLUMNS), 61)

    def test_missing_extra_and_conflict_are_distinct(self):
        r = compare([row("same", raw={"n":1}),row("missing"),row("ok")],
                    [row("same",raw={"n":2}),row("extra"),row("ok")], 3)
        self.assertEqual(r["status"], "not_equal")
        self.assertEqual((r["matching_rows"],r["conflicting_rows"],
                          r["missing_target_rows"],r["extra_target_rows"]), (1,1,1,1))

    def test_all_columns_are_in_hash(self):
        changes = {"text":"new","bool":True,"int4":1,"int8":1,
                   "float8":1.25,"date":"2026-12-22",
                   "timestamptz":"2026-12-22T00:00:00+00:00","jsonb":{"n":1}}
        for column, datatype in M.COLUMNS.items():
            if column == "snapshot_id":
                continue
            with self.subTest(column=column):
                r = compare([row("a")], [row("a", **{column:changes[datatype]})], 1)
                self.assertEqual(r["conflicting_rows"], 1)
                self.assertNotEqual(r["target_manifest_sha256"],r["source_manifest_sha256"])

    def test_numeric_lexemes_do_not_round_or_collide_with_string(self):
        a = row("a",raw={"n":"PLACE"})
        data = json.dumps(a).replace('"PLACE"', '9007199254740993')
        for other in ('9007199254740992','9007199254740993.0','"9007199254740993"'):
            target = data.replace('9007199254740993',other)
            r = M.compare_exports(io.BytesIO(data.encode()),io.BytesIO(target.encode()),1)
            self.assertEqual(r["conflicting_rows"],1)

    def test_expected_source_count_rejects_equal_truncated_or_empty_exports(self):
        self.assertEqual(compare([row("a")],[row("a")],2)["status"],"not_equal")
        self.assertEqual(compare([],[],1)["status"],"not_equal")
        for value in (0, -1, True, M.MAX_ROWS+1):
            with self.assertRaises(M.InvalidExport):
                compare([],[],value)

    def test_duplicates_rejected_on_both_sides_even_if_equal(self):
        for source,target in (([row("x"),row("x")],[row("x")]),
                              ([row("x")],[row("x"),row("x")])):
            with self.assertRaisesRegex(M.InvalidExport,"duplicate snapshot_id"):
                compare(source,target,1)

    def test_malformed_rows_and_nested_duplicate_keys_rejected(self):
        missing=row("a");missing.pop("raw")
        extra=row("a",unknown="x")
        invalid=[missing,extra,row(""),row("a",created_at=None),row("a",created_at="2026-12-21T00:00:00+01:00"),
                 row("a",is_live=1),row("a",id=2**63),row("a",odds_decimal="1.3"),
                 row("a",game_date="2026-02-30"),row("a",source=1),[]]
        for bad in invalid:
            with self.subTest(badtype=type(bad).__name__),self.assertRaises(M.InvalidExport):
                compare([bad],[row("a")],1)
        raw=json.dumps(row("a",raw={"n":0})).replace('"n": 0','"n":0,"n":1')
        for data in (raw.encode(), b"\xff", b"\n", b"{"):
            with self.assertRaises(M.InvalidExport):
                M.compare_exports(io.BytesIO(data),export(row("a")),1)

    def test_resource_caps_fail_closed(self):
        with patch.object(M,"MAX_ROWS",1):
            with self.assertRaisesRegex(M.InvalidExport,"maximum rows"):
                compare([row("a"),row("b")],[],1)
        with patch.object(M,"MAX_INDEX_KEY_BYTES",1):
            with self.assertRaises(M.InvalidExport):
                compare([row("ab")],[],1)
        with patch.object(M,"MAX_LINE_BYTES",64):
            with self.assertRaises(M.InvalidExport):
                compare([row("a")],[],1)

    def test_cli_real_entrypoint_codes_and_no_row_values(self):
        class Input(io.BytesIO):
            def __init__(self, data, fd):
                super().__init__(data);self.fd=fd
            def fileno(self):return self.fd
        cases=[([row("private-id")],[row("private-id")],0),
               ([row("private-id")],[row("private-id",raw={"private-value":1})],1),
               ([row("private-id")],[row("private-id"),row("private-id")],2)]
        for first,second,status in cases:
            with self.subTest(status=status):
                files=[Input(export(*first).getvalue(),1),Input(export(*second).getvalue(),2)]
                out=io.StringIO()
                with patch("builtins.open",side_effect=files) as opened, \
                     patch.object(M.os,"fstat",side_effect=lambda fd:SimpleNamespace(st_dev=1,st_ino=fd)), \
                     contextlib.redirect_stdout(out):
                    self.assertEqual(M.main(["source","target","--expected-source-count","1"]),status)
                self.assertEqual([c.args[1] for c in opened.call_args_list],["rb","rb"])
                self.assertNotIn("private-id",out.getvalue())
                self.assertNotIn("private-value",out.getvalue())
        out=io.StringIO()
        with patch("builtins.open",side_effect=[Input(b"",1),Input(b"",1)]), \
             patch.object(M.os,"fstat",return_value=SimpleNamespace(st_dev=1,st_ino=1)), \
             contextlib.redirect_stdout(out):
            self.assertEqual(M.main(["source","target","--expected-source-count","1"]),2)
        self.assertIn("independent files",out.getvalue())


if __name__ == "__main__":
    unittest.main()
