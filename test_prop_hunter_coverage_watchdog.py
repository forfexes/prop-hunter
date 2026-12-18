"""Offline regressions for complete recent snapshot coverage."""
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import patch

import prop_hunter_coverage_watchdog as watchdog

END = datetime(2026, 12, 14, 8, tzinfo=timezone.utc)
CUTOFF = END - timedelta(hours=36)
FRESH = (END - timedelta(hours=1)).isoformat()
OLD = (CUTOFF - timedelta(hours=1)).isoformat()

def row(key, ts, created, market="shots", sport="NHL"):
    return dict(snapshot_id=key, snapshot_ts=ts, created_at=created,
                sport=sport, market=market, source="test")

class Query:
    def __init__(self, rows):
        self.rows = list(rows)
    def select(self, columns):
        return self
    def gte(self, field, value):
        self.rows = [r for r in self.rows if r.get(field) is not None and r[field] >= value]
        return self
    def lte(self, field, value):
        self.rows = [r for r in self.rows if r.get(field) is not None and r[field] <= value]
        return self
    def is_(self, field, value):
        assert value == "null"
        self.rows = [r for r in self.rows if r.get(field) is None]
        return self
    def gt(self, field, value):
        self.rows = [r for r in self.rows if r[field] > value]
        return self
    def order(self, field):
        self.rows.sort(key=lambda r: r[field])
        return self
    def limit(self, size):
        # Deliberately emulate a shorter server page cap.
        self.rows = self.rows[:min(size, 2)]
        return self
    def execute(self):
        return SimpleNamespace(data=self.rows)

class Client:
    def __init__(self, rows):
        self.rows = rows
    def table(self, table):
        assert table == watchdog.TABLE
        return Query(self.rows)

class WatchdogTests(unittest.TestCase):
    def test_complete_paging_and_timestamp_precedence(self):
        rows = [row(str(i).zfill(6), FRESH, OLD) for i in range(6)]
        rows.extend([row("save", FRESH, OLD, "total_saves"),
                     row("legacy", None, FRESH, "goals"),
                     row("stale", OLD, FRESH, "saves"),
                     row("future", (END + timedelta(hours=1)).isoformat(), FRESH)])
        actual = list(watchdog.recent_snapshots(Client(rows), CUTOFF, END, page_size=10))
        self.assertEqual(len(actual), 8)
        self.assertEqual(len({r["snapshot_id"] for r in actual}), 8)
        self.assertIn("save", {r["snapshot_id"] for r in actual})
        self.assertIn("legacy", {r["snapshot_id"] for r in actual})
        self.assertNotIn("stale", {r["snapshot_id"] for r in actual})
        self.assertNotIn("future", {r["snapshot_id"] for r in actual})

    def test_missing_client_is_unavailable_not_empty_coverage(self):
        with patch.object(watchdog, "table_supabase_client", return_value=None), \
             patch.object(watchdog, "safe_json_write") as write, \
             patch.object(watchdog, "log"):
            watchdog.main()
        report = write.call_args.args[1]
        self.assertEqual(report["status"], "unavailable")
        self.assertEqual(report["sports"], {})
        self.assertEqual(report["issues"][0]["issue"], "snapshot_read_failed")

if __name__ == "__main__":
    unittest.main()
