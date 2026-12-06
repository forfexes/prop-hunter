import importlib
import sys
import types
import unittest
from unittest.mock import Mock, patch

from prop_hunter_mlb_pa import observed_pa, write_mlb_gamelogs


class PlateAppearanceTests(unittest.TestCase):
    def test_exact_positive_and_zero(self):
        self.assertEqual(observed_pa({"plateAppearances": 4}), {"pa": 4})
        self.assertEqual(observed_pa({"plateAppearances": "0"}), {"pa": 0})

    def test_absence_is_not_inferred(self):
        self.assertEqual(observed_pa({"atBats": 3}), {})
        for bad in (None, -1, True, 2.5, "N/A"):
            self.assertEqual(observed_pa({"plateAppearances": bad}), {})

    def test_writes_keep_unobserved_pa_out_of_batch(self):
        send=Mock()
        write_mlb_gamelogs([{"pa":0, "id":1},{"id":2}], send)
        self.assertEqual(len(send.call_args_list),2)
        self.assertEqual([c.args[1] for c in send.call_args_list],[[{"pa":0,"id":1}],[{"id":2}]])

    def test_both_production_paths(self):
        fake=types.ModuleType("prop_hunter_shared_utils")
        fake.to_float=lambda x: None if x is None else float(x)
        fake.norm_name=lambda s:s.lower()
        fake.log=fake.warn=fake.safe_json_write=fake.select_settlement_picks=Mock()
        fake.upsert_rows=Mock()
        basket=types.ModuleType("prop_hunter_basketball_boxscore")
        basket.official_gameday=basket.observed_stats=Mock()
        with patch.dict(sys.modules,{fake.__name__:fake,basket.__name__:basket}):
            fake.http_json=Mock(side_effect=[
                {"dates":[{"date":"2026-10-28","games":[{"gamePk":849799,"status":{"abstractGameState":"Final"}}]}]},
                {"teams":{"home":{"team":{"abbreviation":"MIL"},"players":{
                    "ID11":{"person":{"id":11,"fullName":"A Batter"},"stats":{"batting":{"plateAppearances":4}}},
                    "ID22":{"person":{"id":22,"fullName":"A Pitcher"},"stats":{"pitching":{"strikeOuts":2}}}
                }}}}
            ])
            m=importlib.import_module("prop_hunter_results_mlb")
            b=importlib.import_module("prop_hunter_backfill_365")
            self.assertEqual(m.parse_hitting("A Batter",{"game":{"gamePk":849799},"stat":{"plateAppearances":4}},"2026")["pa"],4)
            self.assertNotIn("pa",m.parse_hitting("A Batter",{"stat":{"atBats":4}},"2026"))
            self.assertEqual(b.mlb(),1)
            written=[row for c in fake.upsert_rows.call_args_list for row in c.args[1]]
            self.assertEqual(len(written),2)
            self.assertEqual(written[0]["pa"],4)
            self.assertNotIn("pa",written[1])

if __name__=="__main__":
    unittest.main()
