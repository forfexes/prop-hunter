from prop_hunter_bdl_stat_qa import VerifiedAppearance, candidate
from decimal import Decimal
from datetime import date
from dataclasses import replace
from unittest import TestCase, main
t=date(2026,1,2)
n=VerifiedAppearance("NBA",10,20,30,t,"g","p",True,True,60)
m=VerifiedAppearance("MLB",10,20,30,t,"g","p",True,True)
nr={"game":{"id":10,"date":t.isoformat(),"status_state":"final"},"player":{"id":20},"team":{"id":30},"period":0,"usage_percentage":0.22}
mr={"game_id":10,"player":{"id":20},"team":{"id":30},"plate_appearances":4,"at_bats":2}
call=lambda r,x:candidate(r,x,entitlement_verified=True)
class GateTest(TestCase):
 def test_default(self): self.assertIsNone(candidate(nr,n))
 def test_explicit_entitlement(self): self.assertIsNone(candidate(nr,n,entitlement_verified=1))
 def test_measured(self): self.assertEqual(call(nr,n),("usage_fraction",Decimal("0.22")))
 def test_nba_zero(self): self.assertEqual(call(dict(nr,usage_percentage=0),n),("usage_fraction",Decimal(0)))
 def test_estimated_only(self): self.assertIsNone(call(dict(nr,usage_percentage=None,estimated_usage_percentage=0.25),n))
 def test_fraction_bounds(self):
  for v in (22,-0.1,float("inf"),float("nan"),True,"0.22"): self.assertIsNone(call(dict(nr,usage_percentage=v),n))
 def test_period_mismatch(self):
  for v in (1,False,None): self.assertIsNone(call(dict(nr,period=v),n))
 def test_player_game_team(self):
  for a in [replace(n,provider_game_id=12),replace(n,provider_player_id=22),replace(n,provider_team_id=32),replace(n,game_date=date(2026,1,3))]: self.assertIsNone(call(nr,a))
 def test_inactive_or_live(self):
  for a in [replace(n,appeared=False),replace(n,played_seconds=0),replace(n,completed=False),replace(m,completed=False)]: self.assertIsNone(call(nr if a.league=="NBA" else mr,a))
  self.assertIsNone(call(dict(nr,game=dict(nr["game"],status_state="in_progress")),n))
 def test_pa_not_ab(self): self.assertEqual(call(mr,m),("plate_appearances",4))
 def test_missing_and_non_batting(self):
  for v in (None,0,-1,1.5,True,1): self.assertIsNone(call(dict(mr,plate_appearances=v),m))
 def test_distinct_game_ids(self): self.assertIsNone(call(dict(mr,game_id=11),m))
 def test_walks_only(self): self.assertEqual(call(dict(mr,at_bats=0),m),("plate_appearances",4))

if __name__ == "__main__":
    main(verbosity=2)
