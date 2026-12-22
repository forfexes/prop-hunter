import json
import sqlite3
import unittest
from contextlib import redirect_stdout
from io import StringIO
from unittest.mock import patch

from prop_hunter_history_sqlite import (
    create_schema, import_batch, player_rows, verify, main,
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


if __name__ == "__main__":
    unittest.main()
