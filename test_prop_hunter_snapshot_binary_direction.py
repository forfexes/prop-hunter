"""Regression for retained explicit binary sides, with fake DB only."""
from datetime import datetime,timezone,timedelta
from types import SimpleNamespace
from unittest import TestCase,main
from unittest.mock import patch
import prophunter_core_1392 as c
import prop_hunter_shared_utils as shared
import prop_hunter_market_intelligence as mi

class Fake:
    def table(self,name):return self
    def select(self,q):return self
    def gte(self,*a):self.gte_args=a;return self
    def limit(self,*a):return self
    def execute(self):return SimpleNamespace(data=self.rows)
class FrozenDatetime(datetime):
    @classmethod
    def now(cls,tz=None):
        v=cls(2027,1,2,12,5,0,tzinfo=timezone.utc)
        return v.astimezone(tz) if tz is not None else v.replace(tzinfo=None)
class SnapshotBinaryDirection(TestCase):
    def setUp(self):
        self.f=Fake()
        for obj,name,value in [(shared,'snapshot_supabase_client',lambda:self.f),(mi,'movement_index',lambda rows:{}),(mi,'market_key',lambda row:()),(mi,'consensus_count',lambda row,rows:0),(c,'datetime',FrozenDatetime)]:
            p=patch.object(obj,name,value);p.start();self.addCleanup(p.stop)
        now=FrozenDatetime.now(timezone.utc)
        self.base={"sport":"NBA","source_event_id":"test_event","player_name":"A Player","market":"Double Double","market_key":"player_double_double","line":.5,"odds_decimal":3.0,"commence_time":(now+timedelta(hours=2)).isoformat(),"created_at":now.isoformat(),"home_team":"Home","away_team":"Away","bookmaker":"testbook","source":"testsource"}
    def parse(self,**kw):
        self.f.rows=[dict(self.base,**kw)]
        return c.fetch_snapshot_props()
    def metrics(self,p):
        p.features.update(gamelog_n=15,gamelog_l15_n=15,gamelog_dd_rate=.6)
        return c._basket_binary_yes_metrics(p,c._basket_binary_special(p))
    def test_reject_directions(self):
        for side in ("no","","under","bad",None):
            with self.subTest(side=side):self.assertEqual(self.parse(direction=side),[])
    def test_yes_preserved(self):
        (p,)=self.parse(direction="Yes")
        self.assertEqual(p.direction,"yes");self.assertIsNone(self.metrics(p)[1])
    def test_over_line_only(self):
        self.assertEqual(self.parse(direction="over")[0].direction,"over")
        self.assertEqual(self.parse(direction="over",line=1.5),[])
        self.assertEqual(self.parse(direction="yes",line=1.5),[])
    def test_negative_label(self):
        for label in ("Double Double No","Double Double Under 0.5"):
            self.assertEqual(self.parse(direction="yes",market=label),[])
    def test_key_conflict_or_unknown_label(self):
        for key in ("player_double_double","double_double"):
            for market in ("Triple Double","Points","Double Double Other"):
                with self.subTest(key=key,market=market):self.assertEqual(self.parse(direction="yes",market=market,market_key=key),[])
    def test_wnba_triple_and_no_key_label(self):
        for key in ("player_triple_double","triple_double"):
            (p,)=self.parse(direction="YES",sport="WNBA",market="Triple-Double",market_key=key,odds_decimal=9.)
            self.assertEqual(p.direction,"yes")
            self.assertEqual(self.parse(direction="no",sport="WNBA",market="Triple-Double",market_key=key),[])
        self.assertEqual(self.parse(direction="no",market_key=""),[])
    def test_ordinary_market_unchanged(self):
        self.assertEqual(self.parse(direction="",market="Points",market_key="player_points",line=20.5)[0].direction,"over")
        self.assertEqual(self.parse(direction="under",market="Points",market_key="player_points",line=20.5)[0].direction,"under")
    def test_missing_form_not_promoted(self):
        p=self.parse(direction="yes")[0]
        self.assertEqual(c._basket_binary_yes_metrics(p,c._basket_binary_special(p))[1],"ddtd_l15_sample")
    def test_query_age_unchanged(self):
        self.parse(direction="yes")
        field,timestamp=self.f.gte_args
        self.assertEqual(field,"created_at")
        self.assertAlmostEqual((FrozenDatetime.now(timezone.utc)-datetime.fromisoformat(timestamp)).total_seconds(),18*3600,delta=1)
if __name__=="__main__":main()
