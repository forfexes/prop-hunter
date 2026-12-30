import copy
import unittest
from prop_hunter_nhl_blocks_job import plan_existing, provider_matches
G="2026020528"
DAY="2026-12-13"
PID="8471234"
ROW=dict(id=10,game_id=G,source_game_id=G,game_date=DAY,
         source="nhl_official_api",player_name="Alexis Lafrenière",team="NYR",opponent="BOS",
         toi="18:21",blocked_shots=None,
         raw=dict(source_player_id=PID,gameId=G,gameDate=DAY,teamAbbrev="NYR",
                  opponentAbbrev="BOS",toi="18:21"))
P=dict(name="Alexis Lafreniere",team_name="New York Rangers",
       stats={"time_on_ice":{"value":"18:21"},"position":{"value":"L"},
              "blocked_shots":{"value":"0.0"}})


def donor():
    d=copy.deepcopy(ROW)
    d.update(id=11,blocked_shots=0)
    d["raw"]["blockedShots"]=0
    return d


class TestNhlBlocksJob(unittest.TestCase):
    def plan(self,*rows):
        return plan_existing(list(rows),"BOS","NYR")

    def test_exact_donor_zero(self):
        _,target,known,unresolved=self.plan(ROW,donor())
        self.assertEqual([r["id"] for r in target],[10])
        self.assertEqual(known,{10:0})
        self.assertEqual(unresolved,[])

    def test_bad_donor_is_held_not_new_provider_request(self):
        for field,bad in (("source","espn"),("toi","18:22"),("source_game_id","2026020529"),
                          ("game_date","2026-12-14"),("opponent","CBJ")):
            d=donor();d[field]=bad
            with self.subTest(field=field):
                _,_,known,unresolved=self.plan(ROW,d)
                self.assertEqual((known,unresolved),({},[]))
        for field,bad in (("source_player_id","8471235"),("blockedShots",1),("toi","18:22"),
                          ("opponentAbbrev","CBJ"),("gameId","2026020529")):
            d=donor();d["raw"][field]=bad
            with self.subTest(field=field):
                _,_,known,unresolved=self.plan(ROW,d)
                self.assertEqual((known,unresolved),({},[]))
        for missing in ("source_player_id","blockedShots"):
            d=donor();del d["raw"][missing]
            _,_,known,unresolved=self.plan(ROW,d)
            self.assertEqual((known,unresolved),({},[]))

    def test_donor_duplicates_even_equal_are_held(self):
        d2=donor();d2["id"]=12
        _,_,known,unresolved=self.plan(ROW,donor(),d2)
        self.assertEqual((known,unresolved),({},[]))
        x=copy.deepcopy(ROW);x["id"]=13
        _,_,known,unresolved=self.plan(ROW,x,donor())
        self.assertEqual((known,unresolved),({},[]))

    def test_target_raw_conflict_is_held(self):
        x=copy.deepcopy(ROW);x["raw"]["blockedShots"]=1
        _,_,known,unresolved=self.plan(x,donor())
        self.assertEqual((known,unresolved),({},[]))

    def test_full_inventory_fallback_does_not_hide_collision(self):
        x=copy.deepcopy(ROW);x.update(id=12,source="espn")
        all_rows=[ROW,x]
        _,_,known,unresolved=self.plan(*all_rows)
        self.assertEqual(known,{})
        self.assertEqual(unresolved,[ROW])  # no new request added; preexisting unresolved still eligible
        self.assertEqual(provider_matches(all_rows,unresolved,[P],G),{})
        self.assertEqual(provider_matches([ROW],unresolved,[P],G),{10:0})
        self.assertEqual(provider_matches([ROW],[],[P],G),{})

    def test_multiple_missing_primary_rows_not_resolved(self):
        x=copy.deepcopy(ROW);x["id"]=12
        all_rows=[ROW,x]
        _,_,known,unresolved=self.plan(*all_rows)
        self.assertEqual(known,{})
        self.assertEqual(len(unresolved),2)
        self.assertEqual(provider_matches(all_rows,unresolved,[P],G),{})

if __name__=="__main__":
    unittest.main()
