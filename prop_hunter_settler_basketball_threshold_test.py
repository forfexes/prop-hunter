"""Offline actual-settler guard for incomplete basketball double/triple doubles."""
import unittest
from unittest.mock import patch
import prop_hunter_settler as settler


class BasketballThresholdEvidenceTest(unittest.TestCase):
    def test_missing_and_legacy_flags(self):
        for stat, count in (("double_double", 2), ("triple_double", 3)):
            with self.subTest(stat=stat):
                partial = dict(zip(("points", "rebounds", "assists"), [10] * (count - 1)))
                for invalid in (None, "", "unknown", "NaN", "0%", -1, 0.5, False):
                    self.assertIsNone(settler.stat_value({**partial, "blocks": invalid, stat: False}, stat))
                self.assertIsNone(settler.stat_value({**partial, stat: True}, stat))
                self.assertEqual(settler.result_for_value(None, .5, "over"), "no_result")
                self.assertEqual(settler.result_for_value(None, .5, "under"), "no_result")

    def test_measured_zero_and_positive_threshold(self):
        zero = dict(points=0, rebounds=0, assists=0, blocks=0, steals=0)
        for stat, count in (("double_double", 2), ("triple_double", 3)):
            with self.subTest(stat=stat):
                self.assertIs(settler.stat_value({**zero, stat: True}, stat), False)
                positive = dict(zip(("points", "blocks", "steals"), ["10.0"] * count))
                self.assertIs(settler.stat_value({**positive, stat: False}, stat), True)
                self.assertEqual(settler.result_for_value(False, .5, "over"), "loss")
                self.assertEqual(settler.result_for_value(False, .5, "under"), "win")
                self.assertEqual(settler.result_for_value(True, .5, "over"), "win")

    def test_main_keeps_unknown_pending_and_persists_only_proven(self):
        rows = [
            dict(id=1,pick_id="missing",player="A",sport="NBA",market="double double",side="over",line=.5,status="pending"),
            dict(id=2,pick_id="zero",player="B",sport="NBA",market="double double",side="over",line=.5,status="pending"),
            dict(id=3,pick_id="yes",player="C",sport="NBA",market="triple double",side="over",line=.5,status="pending"),
        ]
        logs = {
            "A":dict(game_id="one",points=10,double_double=False),
            "B":dict(game_id="two",points=0,rebounds=0,assists=0,blocks=0,steals=0),
            "C":dict(game_id="three",points=10,rebounds=10,assists=10,triple_double=False),
        }
        with patch.object(settler,"load_picks",return_value=rows), \
             patch.object(settler,"_load_relevant_gamelogs",return_value=list(logs.values())), \
             patch.object(settler,"learn_aliases",return_value={}), \
             patch.object(settler,"build_log_index",return_value={}), \
             patch.object(settler,"find_gamelog",side_effect=lambda p,*args,**kw:logs[p["player"]]), \
             patch.object(settler,"safe_json_write"), \
             patch.object(settler,"persist_settlements") as persist:
            settler.main()
        actual = {r["pick_id"]:(r["result"],r["actual_value"]) for r in persist.call_args.args[0]}
        self.assertEqual(actual,{"zero":("loss",0.0),"yes":("win",1.0)})

    def test_nonfinite_statistics_and_lines_never_grade(self):
        invalid = (float("nan"), float("inf"), float("-inf"))
        for value in invalid + ("NaN", "Infinity", "-Infinity"):
            for side in ("over", "under"):
                self.assertEqual(settler.result_for_value(value, .5, side), "no_result")
        for line in invalid:
            for value in (0, 2, True, False):
                for side in ("over", "under"):
                    self.assertEqual(settler.result_for_value(value, line, side), "no_result")
        # Negative yardage may be measured and is not itself invalid.
        self.assertEqual(settler.result_for_value(-3, -2, "under"), "win")
        self.assertEqual(settler.result_for_value(0, .5, "under"), "win")
        self.assertEqual(settler.result_for_value(2, 2, "over"), "push")

    def test_main_excludes_invalid_numeric_results(self):
        samples = [
            ("nan", float("nan"), .5, "over"),
            ("inf", float("inf"), .5, "over"),
            ("negative_inf", float("-inf"), .5, "under"),
            ("bad_line", 3, float("nan"), "over"),
            ("inf_line", 3, float("inf"), "under"),
            ("zero", 0, .5, "under"),
            ("win", 3, .5, "over"),
            ("push", 3, 3, "over"),
        ]
        picks = [dict(pick_id=pid, player=pid, market="points", sport="NBA",
                      line=line, side=side, status="pending") for pid, value, line, side in samples]
        logs = {pid: dict(game_id=pid, points=value) for pid, value, line, side in samples}
        with patch.object(settler,"load_picks",return_value=picks), \
             patch.object(settler,"_load_relevant_gamelogs",return_value=list(logs.values())), \
             patch.object(settler,"learn_aliases",return_value={}), \
             patch.object(settler,"build_log_index",return_value={}), \
             patch.object(settler,"find_gamelog",side_effect=lambda p,*args,**kw:logs[p["player"]]), \
             patch.object(settler,"safe_json_write") as output, \
             patch.object(settler,"persist_settlements") as persist:
            settler.main()
        actual = {r["pick_id"]:r["result"] for r in persist.call_args.args[0]}
        self.assertEqual(actual, {"zero":"win", "win":"win", "push":"push"})
        self.assertEqual(output.call_args_list[0].args[1], persist.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
