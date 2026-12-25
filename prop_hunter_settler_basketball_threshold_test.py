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


if __name__ == "__main__":
    unittest.main()
