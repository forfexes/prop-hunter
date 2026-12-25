"""Offline result migration/withdrawal regression through the actual learner."""
from copy import deepcopy
import unittest

from prop_hunter_learning_update import unique_results


def version(result_id="old", result="win", settled_at="2026-12-01T10:00:00Z", **fields):
    row = dict(pick_id="pick-a", result_id=result_id, result=result,
               settled_at=settled_at, pick_raw={"date": "2026-12-01"},
               result_raw={"source": "espn_summary", "raw": {"stat_map": {"PTS": 12}}})
    row.update(fields)
    return row


class UniqueLearningResults(unittest.TestCase):
    def test_newest_unknown_void_withdrawn_cannot_resurrect_old(self):
        old = version()
        for result in ("pending", "open", "no_result", "void", "withdrawn", "conflict", None):
            with self.subTest(result=result):
                new = version("new", result, "2026-12-02T10:00:00Z")
                self.assertEqual(unique_results([old, new]), [])
                self.assertEqual(unique_results([new, old]), [])

    def test_newest_known_bad_quote_and_unobserved_logs_invalidate_old(self):
        old = version()
        for extra in (
            {"pick_raw": dict(date="2026-10-29", bookmaker="fanduel", player="Charlie Coyle",
                              direction="over", market="shots on goal", point=1.5, odds=8.10,
                              game="Columbus Blue Jackets @ Carolina Hurricanes")},
            {"result_raw": dict(source="espn_summary_backfill", raw={"stat_map": {}})},
            {"result_raw": []},
        ):
            with self.subTest(extra=extra):
                self.assertEqual(unique_results([old, version("new", "loss", "2026-12-02T10:00:00Z", **extra)]), [])

    def test_all_invalidation_locations_checked_after_version_selection(self):
        old = version()
        for flag in ("quote_invalidated", "settlement_invalidated", "quality_invalidated"):
            for loc in ("row", "pick_raw", "raw", "result_raw"):
                with self.subTest(flag=flag, location=loc):
                    new = version("new", "loss", "2026-12-02T10:00:00Z")
                    target = (new if loc == "row" else
                              new["pick_raw"].setdefault("raw", {}) if loc == "raw" else new[loc])
                    target[flag] = True
                    self.assertEqual(unique_results([old, new]), [])
        invalid = version("invalid-only", quote_invalidated=True)
        self.assertEqual(unique_results([invalid]), [])

    def test_newer_valid_supersedes_older_invalid_and_deduplicates(self):
        old = version(result="withdrawn", quote_invalidated=True)
        new = version("new", "loss", "2026-12-02T10:00:00Z")
        replay = deepcopy(new)
        self.assertEqual(unique_results([old, replay, new]), [new])
        self.assertEqual(unique_results([version(), new]), [new])

    def test_utc_chronology_beats_lexical_offset_sort(self):
        earlier = version("earlier", "loss", "2026-12-01T13:00:00+03:00")
        later = version("later", "win", "2026-12-01T11:00:00Z")
        self.assertEqual(unique_results([earlier, later]), [later])
        newer_invalid = version("new-invalid", "void", "2026-12-01T11:00:00Z")
        self.assertEqual(unique_results([earlier, newer_invalid]), [])

    def test_conflicting_equal_instant_rejected_exact_migration_allowed(self):
        old = version(settled_at="2026-12-01T13:00:00+03:00")
        tied = version("same-proof", settled_at="2026-12-01T10:00:00Z")
        self.assertEqual(len(unique_results([old, tied])), 1)
        conflict = version("different", "void", "2026-12-01T10:00:00Z")
        self.assertEqual(unique_results([old, conflict]), [])
        contradiction = version("different", "loss", "2026-12-01T10:00:00Z")
        self.assertEqual(unique_results([old, contradiction]), [])

    def test_missing_or_bad_timestamp_on_multiple_versions_fails_closed(self):
        for ts in (None, "", "invalid datetime"):
            self.assertEqual(unique_results([version(), version("unknown-order", "void", ts)]), [])
        legacy = version(settled_at=None)
        self.assertEqual(unique_results([legacy]), [legacy])

    def test_distinct_valid_picks_keep_descending_order_and_result_id_fallback(self):
        older = version("old", "win", "2026-12-01T10:00:00Z", pick_id=None)
        newest = version("new", "push", "2026-12-03T10:00:00Z", pick_id="pick-b")
        middle = version("mid", "loss", "2026-12-02T10:00:00Z")
        self.assertEqual(unique_results([older, middle, newest, {}, None]), [newest, middle, older])

    def test_no_mutation(self):
        rows = [version(), version("new", "void", "2026-12-02T10:00:00Z")]
        snapshot = deepcopy(rows)
        unique_results(rows)
        self.assertEqual(rows, snapshot)


if __name__ == "__main__":
    unittest.main()
