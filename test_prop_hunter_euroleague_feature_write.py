import os
import unittest
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

import prop_hunter_feature_builder as b


def sample(league="EUROLEAGUE"):
    return [
        dict(id=i, game_date="2026-12-04", league=league,
             sport="BASKETBALL", player_name=f"Player {i}",
             minutes=25, points=i, rebounds=4, assists=2, raw={})
        for i in range(1, 6)
    ]


class EuroLeagueFeatureWriteTest(unittest.TestCase):
    def run_builder(self, scope, history, failure=None):
        actions = MagicMock()
        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {"PH_FEATURE_LEAGUE": scope}))
            stack.enter_context(patch.object(b, "FEATURE_WRITE_BATCH", 2))
            stack.enter_context(patch.object(b, "load_feature_logs", return_value=history))
            stack.enter_context(patch.object(b, "now_iso", return_value="fixed"))
            stack.enter_context(patch.object(b, "safe_json_write", actions.local))
            stack.enter_context(patch.object(b, "upsert_rows", actions.db))
            stack.enter_context(patch.object(b, "log", actions.log))
            if failure is not None:
                actions.db.side_effect = [None] * failure + [RuntimeError("write failed")]
                with self.assertRaisesRegex(RuntimeError, "write failed"):
                    b.main()
            elif scope == "EUROLEAGUE" and not history:
                with self.assertRaisesRegex(b.FeatureRefreshDeferred, "generated no rows"):
                    b.main()
            else:
                b.main()
        return actions

    def test_empty_history_aborts_before_publication(self):
        a = self.run_builder("EUROLEAGUE", [])
        a.db.assert_not_called()
        a.local.assert_not_called()
        self.assertFalse(any("done players" in x.args[0] for x in a.log.call_args_list))

    def test_strict_early_and_late_failure(self):
        for failure in (0, 2):
            with self.subTest(failure=failure):
                a = self.run_builder("EUROLEAGUE", sample(), failure)
                a.local.assert_not_called()
                self.assertEqual(a.db.call_count, failure + 1)
                self.assertTrue(all(c.kwargs == {"strict": True} for c in a.db.call_args_list))
                self.assertEqual(a.log.call_count, failure)
                self.assertFalse(any("done players" in x.args[0] for x in a.log.call_args_list))

    def test_success_preserves_rows_and_order(self):
        a = self.run_builder("EUROLEAGUE", sample())
        legacy = self.run_builder("", sample())
        self.assertEqual(a.local.call_args, legacy.local.call_args)
        self.assertEqual([c.args for c in a.db.call_args_list],
                         [c.args for c in legacy.db.call_args_list])
        self.assertEqual([len(c.args[1]) for c in a.db.call_args_list], [2, 2, 1])
        self.assertTrue(all(c.kwargs == {"strict": True} for c in a.db.call_args_list))
        self.assertTrue(all(c.kwargs == {} for c in legacy.db.call_args_list))
        self.assertEqual([c[0] for c in a.mock_calls], ["db", "log", "db", "log", "db", "log", "local", "log"])
        self.assertEqual(legacy.mock_calls[0][0], "local")

    def test_other_scope_unchanged(self):
        a = self.run_builder("NBA", [])
        a.local.assert_called_once_with(b.OUT, [])
        a.db.assert_not_called()
        a.log.assert_called_once_with("feature builder done players=0")
        # Non-EuroLeague nonempty paths retain nonstrict upsert and local-first ordering.
        a = self.run_builder("NFL", sample("NFL"))
        self.assertEqual(a.mock_calls[0][0], "local")
        self.assertTrue(all(c.kwargs == {} for c in a.db.call_args_list))


if __name__ == "__main__":
    unittest.main()
