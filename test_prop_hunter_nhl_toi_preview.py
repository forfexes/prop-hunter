import unittest
from copy import deepcopy
from prop_hunter_nhl_toi_preview import preview_retained_minutes

def fixture(**changes):
    # Synthetic store rows, not an NHL export.
    r = dict(id=1,source="nhl_official_api",sport="NHL",league="NHL",
             season="20262027",game_id="2026029999",source_game_id="2026029999",
             game_date="2026-12-10",team="AAA",opponent="BBB",player_name="Test Player",
             normalized_name="test player",toi="7:08",minutes=None,
             goals=1,assists_hockey=0,hockey_points=1,shots_on_goal=2,
             raw=dict(source_player_id="9000001",gameId=2026029999,gameDate="2026-12-10",
                      teamAbbrev="AAA",opponentAbbrev="BBB",toi="7:08",
                      goals=1,assists=0,points=1,shots=2))
    r.update(changes)
    return r

def audit(*rows,**kwargs):
    return preview_retained_minutes(list(rows),expected_rows=kwargs.pop("expected_rows",len(rows)),
        start_day="2026-12-01",end_day="2026-12-20",as_of="2026-12-21",
        authorised=kwargs.pop("authorised",True),**kwargs)

class TestRetainedTOI(unittest.TestCase):
    def test_exact_minutes_and_no_other_effect(self):
        row=fixture()
        original=deepcopy(row)
        result=audit(row)
        self.assertEqual(row,original)
        self.assertEqual(result["reasons"],{"exact_proposal":1})
        self.assertEqual(result["proposals"][0]["minutes"],428/60)
        self.assertEqual(result["proposals"][0]["measured_agreements"],4)
        self.assertNotIn("goals",result["proposals"][0])
        self.assertEqual(audit(fixture(minutes=0))["reasons"],{"existing_minutes":1})
    def test_missing_or_conflicting_evidence(self):
        for change in ("native_missing","native_conflict","zero","negative","seconds_invalid","raw_toi_mismatch",
                       "source_game_mismatch","date_mismatch","raw_team_mismatch","raw_opp_mismatch",
                       "season_mismatch","name_mismatch","dnp","unfinished","raw_minutes_conflict",
                       "stat_conflict","few_paired","bool_stat"):
            with self.subTest(change=change):
                row=fixture()
                if change=="native_missing":del row["raw"]["source_player_id"]
                elif change=="native_conflict":row["raw"]["playerId"]=9000002
                elif change=="zero":row["toi"]=row["raw"]["toi"]="0:00"
                elif change=="negative":row["toi"]=row["raw"]["toi"]="-1:00"
                elif change=="seconds_invalid":row["toi"]=row["raw"]["toi"]="1:60"
                elif change=="raw_toi_mismatch":row["raw"]["toi"]="7:09"
                elif change=="source_game_mismatch":row["source_game_id"]="2026029998"
                elif change=="date_mismatch":row["raw"]["gameDate"]="2026-12-11"
                elif change=="raw_team_mismatch":row["raw"]["teamAbbrev"]="CCC"
                elif change=="raw_opp_mismatch":row["raw"]["opponentAbbrev"]="CCC"
                elif change=="season_mismatch":row["season"]="20252026"
                elif change=="name_mismatch":row["normalized_name"]="different player"
                elif change=="dnp":row["raw"]["didNotPlay"]=True
                elif change=="unfinished":row["raw"]["gameState"]="LIVE"
                elif change=="raw_minutes_conflict":row["raw"]["minutes"]=1
                elif change=="stat_conflict":row["goals"]=2
                elif change=="bool_stat":row["goals"]=True
                elif change=="few_paired":
                    row.update(goals=None,assists_hockey=None,hockey_points=None)
                self.assertEqual(audit(row)["proposals"],[])
    def test_scope_and_collision_veto(self):
        for second in (fixture(id=2,minutes=1),fixture(id=2),
                       fixture(id=2,normalized_name="different name",player_name="Different Name")):
            self.assertEqual(audit(fixture(),second)["proposals"],[])
        conflict=fixture(id=2,normalized_name="different",player_name="Different")
        conflict["raw"]["playerId"]=9000002
        self.assertEqual(audit(fixture(),conflict)["proposals"],[])
        self.assertEqual(audit(fixture(),fixture(id=2,minutes=1))["reasons"],
                         {"ambiguous_retained_identity":1,"existing_minutes":1})
        with self.assertRaises(ValueError):audit(fixture(),fixture())
        with self.assertRaises(ValueError):audit(fixture(),expected_rows=2)
        with self.assertRaises(ValueError):audit(fixture(game_date="2026-12-21"))
        with self.assertRaises(ValueError):audit(fixture(source="other"))
        no_minutes=fixture();del no_minutes["minutes"]
        with self.assertRaises(ValueError):audit(no_minutes)
        with self.assertRaises(PermissionError):audit(fixture(),authorised=False)

if __name__=="__main__":
    unittest.main()
