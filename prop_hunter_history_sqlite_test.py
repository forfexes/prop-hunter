import json
import sqlite3
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from prop_hunter_history_sqlite import (
    create_schema, import_batch, player_rows, verify, main,
    player_stat_l15, verify_expected_snapshot, StatEvidence,
)


def sample(row_id=1, game_id="game1", game_date="2026-12-01", **extra):
    return dict(id=row_id, sport="BASKETBALL", league="NBA",
                season="2026", game_id=game_id, game_date=game_date,
                normalized_name="sample player", points=0, minutes=None,
                raw={"observed": True}, **extra)


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        create_schema(self.db)

    def tearDown(self):
        self.db.close()

    def test_roundtrip_replay_and_unknown_values(self):
        a = sample()
        self.assertEqual(import_batch(self.db, "one", [a]),
                         {"inserted": 1, "replayed": 0})
        self.assertEqual(import_batch(self.db, "one", [a]),
                         {"inserted": 0, "replayed": 1})
        rows = player_rows(self.db, "one", "BASKETBALL", "NBA", "sample player",
                           through="2026-12-02")
        self.assertEqual(rows, [a])
        self.assertIsNone(rows[0]["minutes"])
        self.assertEqual(verify(self.db, "one"), 1)

    def test_conflict_mid_batch_rolls_back(self):
        import_batch(self.db, "one", [sample()])
        conflicting = {**sample(), "points": 44}
        with self.assertRaises(ValueError):
            import_batch(self.db, "one", [sample(2, "game2"), conflicting])
        self.assertEqual(verify(self.db, "one"), 1)

    def test_natural_key_collision_and_sources_isolated(self):
        import_batch(self.db, "one", [sample()])
        with self.assertRaises(ValueError):
            import_batch(self.db, "one", [sample(2)])
        import_batch(self.db, "two", [sample(2)])
        self.assertEqual(verify(self.db, "one"), 1)
        self.assertEqual(verify(self.db, "two"), 1)

    def test_asof_date_and_limit(self):
        rows = [sample(i, f"game{i}", f"2026-12-{i:02d}") for i in range(1, 21)]
        import_batch(self.db, "one", rows)
        result = player_rows(self.db, "one", "BASKETBALL", "NBA", "sample player",
                             through="2026-12-17", limit=15)
        self.assertEqual(result, list(reversed(rows[:17]))[:15])

    def test_invalid_identity_does_not_commit(self):
        with self.assertRaises(ValueError):
            import_batch(self.db, "one", [sample(), {**sample(2, "game2"), "season": None}])
        self.assertEqual(verify(self.db, "one"), 0)

    def test_corruption_detected(self):
        import_batch(self.db, "one", [sample()])
        self.db.execute("UPDATE gamelog_archive_v1 SET payload=?", (json.dumps(sample(2)),))
        with self.assertRaises(ValueError):
            verify(self.db, "one")

    def test_cli_import(self):
        with patch("prop_hunter_history_sqlite.ndjson", return_value=iter([sample()])):
            output = StringIO()
            with redirect_stdout(output):
                main([":memory:", "--source", "one", "import", "test.ndjson"])
        self.assertEqual(json.loads(output.getvalue()),
                         {"inserted": 1, "replayed": 0, "verified_rows": 1})



def measured(row):
    # Synthetic fixture oracle. Production sport/provider evidence policy is
    # deliberately not replaced by this callback.
    if (row.get("source") != "mock-boxscore" or row.get("raw") != {"player_id": "100"}
            or row.get("status") != "final"):
        return None
    ident = ("mock-boxscore", row["game_id"], "100")
    minutes, points = row.get("minutes"), row.get("points")
    if row.get("dnp") is True:
        if minutes == 0 and points is None:
            return StatEvidence(*ident, "dnp")
        return None
    if (type(minutes) not in (int, float) or minutes <= 0
            or type(points) not in (int, float) or points < 0):
        return None
    return StatEvidence(*ident, "played", points)


class StatWindowTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        create_schema(self.db)
        self.good = [dict(sample(i, f"game{i}", f"2026-12-{i:02d}"),
                          minutes=20, points=i-1, source="mock-boxscore",
                          raw={"player_id": "100"}, status="final")
                     for i in range(1, 16)]
        import_batch(self.db, "source-a", self.good)

    def tearDown(self):
        self.db.close()

    def row(self, i, day, **kw):
        return dict(self.good[-1], id=i, game_id=f"game{i}",
                    game_date=f"2026-12-{day:02d}", **kw)

    def window(self, source="source-a", **kw):
        args = {"before": "2026-12-24", "measure": measured,
                "provider": "mock-boxscore", "athlete_id": "100", **kw}
        return player_stat_l15(self.db, source, "BASKETBALL", "NBA", "2026",
                               "sample player", **args)

    def expected(self):
        return [(r["game_id"], float(r["points"])) for r in reversed(self.good)]

    def test_exact_eligible_ids_values_behind_proven_dnp_rows(self):
        dnp = [{**self.row(i, i), "dnp": True, "points": None, "minutes": 0}
               for i in range(16, 20)]
        import_batch(self.db, "source-a", dnp)
        import_batch(self.db, "source-b", [self.row(24, 23)])
        import_batch(self.db, "source-a", [self.row(25, 24)])
        self.assertEqual(self.window(), self.expected())
        self.assertEqual(self.window("source-b"), [])
        self.assertEqual(self.window("unknown"), [])
        # Explicit observed zero in a played game remains valid.
        self.assertEqual(self.window()[-1], ("game1", 0.0))

    def test_newer_unknown_played_or_identity_blocks_instead_of_cherry_picking(self):
        unknown = [
            self.row(16, 16, dnp=True),  # contradictory minutes/stat
            {**self.row(16, 16), "minutes": 0},
            {**self.row(16, 16), "points": None},
            {**self.row(16, 16), "points": True},
            {**self.row(16, 16), "raw": {"player_id": "200"}},
            {**self.row(16, 16), "status": "scheduled"},
            {**self.row(16, 16), "source": "different-provider"},
        ]
        for item in unknown:
            with self.subTest(item=item):
                db = sqlite3.connect(":memory:")
                try:
                    create_schema(db)
                    import_batch(db, "source-a", self.good + [item])
                    self.assertEqual(player_stat_l15(
                        db, "source-a", "BASKETBALL", "NBA", "2026", "sample player",
                        before="2026-12-24", provider="mock-boxscore",
                        athlete_id="100", measure=measured), [])
                finally:
                    db.close()

    def test_other_season_or_name_is_not_a_candidate(self):
        import_batch(self.db, "source-a", [
            {**self.row(22, 22), "season": "2025"},
            {**self.row(23, 23), "normalized_name": "someone else"},
        ])
        self.assertEqual(self.window(), self.expected())

    def test_inconsistent_callback_proof_fails(self):
        for evidence in [
                StatEvidence("wrong", "game15", "100", "played", 14),
                StatEvidence("mock-boxscore", "wrong", "100", "played", 14),
                StatEvidence("mock-boxscore", "game15", "wrong", "played", 14),
                StatEvidence("mock-boxscore", "game15", "100", "unknown"),
                StatEvidence("mock-boxscore", "game15", "100", "dnp", 2),
                StatEvidence("mock-boxscore", "game15", "100", "played", True),
                StatEvidence("mock-boxscore", "game15", "100", "played", float("inf")),
                True, None, 14]:
            with self.subTest(evidence=evidence):
                self.assertEqual(self.window(measure=lambda row: evidence), [])
        self.assertEqual(self.window(athlete_id="wrong"), [])
        self.assertEqual(self.window(provider="wrong"), [])

    def test_current_game_with_conflicting_earlier_date_fails(self):
        self.assertEqual(self.window(exclude_game_id="game15"), [])
        self.assertEqual(self.window(exclude_game_id="new-game"), self.expected())

    def test_same_day_excluded_even_if_row_has_time(self):
        row = {**self.row(24, 24), "start_time_utc": "2026-12-24T01:00:00Z"}
        import_batch(self.db, "source-a", [row])
        self.assertEqual(self.window(), self.expected())

    def test_ambiguous_prior_day_not_arbitrarily_ordered(self):
        import_batch(self.db, "source-a", [self.row(16, 20), self.row(17, 20)])
        self.assertEqual(self.window(), [])

    def test_scan_cap_never_returns_partial_window(self):
        import_batch(self.db, "source-a", [
            {**self.row(i, i), "dnp": True, "points": None, "minutes": 0}
            for i in range(16, 20)])
        self.assertEqual(self.window(scan_limit=18), [])
        self.assertEqual(self.window(scan_limit=19), self.expected())

    def test_scan_cap_cannot_split_day(self):
        # Oldest valid event would appear to be the 15th if its ambiguous
        # same-date sibling were hidden just beyond the scan limit.
        import_batch(self.db, "source-a", [{**self.row(16, 1), "id": 16}])
        self.assertEqual(self.window(scan_limit=15), [])
        self.assertEqual(self.window(scan_limit=16), [])

    def test_changed_row_is_not_a_new_game_and_rolls_back_batch(self):
        corrected = {**self.good[-1], "points": 91}
        with self.assertRaisesRegex(ValueError, "Conflicting archived source row id"):
            import_batch(self.db, "source-a", [self.row(16, 16), corrected])
        self.assertEqual(self.window(), self.expected())
        self.assertEqual(verify_expected_snapshot(self.db, "source-a", 15), 15)

    def test_snapshot_requires_independent_positive_exact_count(self):
        self.assertEqual(verify_expected_snapshot(self.db, "source-a", 15), 15)
        for source, expected in [("source-b", 15), ("source-b", 0),
                                 ("source-a", True), ("source-a", 14),
                                 ("source-a", 16)]:
            with self.subTest(source=source, expected=expected):
                with self.assertRaises(ValueError):
                    verify_expected_snapshot(self.db, source, expected)

    def test_cli_verified_positive_snapshot(self):
        # Exercise the verify command's read-only URI and independent count
        # against a real in-memory SQLite database; patch only the file opener.
        out = StringIO()
        with patch("prop_hunter_history_sqlite.sqlite3.connect", return_value=self.db) as connect:
            with redirect_stdout(out):
                main(["archive.sqlite", "--source", "source-a", "verify",
                      "--expected-rows", "15"])
        self.assertEqual(json.loads(out.getvalue()), {"verified_rows": 15})
        self.assertTrue(connect.call_args.args[0].endswith("?mode=ro"))
        self.assertEqual(connect.call_args.kwargs, {"uri": True})

    def test_corrupt_index_payload_or_hash_cannot_support_window(self):
        self.db.execute("UPDATE gamelog_archive_v1 SET digest='fake' WHERE row_id=15")
        with self.assertRaisesRegex(ValueError, "Archive payload/index/digest mismatch"):
            self.window()


if __name__ == "__main__":
    unittest.main()
