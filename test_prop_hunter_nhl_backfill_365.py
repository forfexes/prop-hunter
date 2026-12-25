"""NHL legacy backfill: actual official parser, insert-only transport and quota regression."""
import copy
import os
import unittest
from datetime import date, datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import prop_hunter_backfill_365 as B
import prop_hunter_shared_utils as S

DAY="2026-12-22"
GID=2026020550
CONFLICT="sport,league,season,game_id,normalized_name"
class Clock(datetime):
    @classmethod
    def now(cls,tz=None):
        v=cls(2026,12,23,12,tzinfo=timezone.utc)
        return v.astimezone(tz) if tz else v.replace(tzinfo=None)

def player(pid,name,**stats):
    return dict(playerId=pid,name={"default":name},toi="00:12",**stats)

def fixture():
    g=dict(id=GID,gameDate=DAY,gameState="OFF",season=20262027,
           awayTeam={"abbrev":"CAR","id":12},homeTeam={"abbrev":"NYI","id":2})
    box={**copy.deepcopy(g),"playerByGameStats":{
        "awayTeam":{"forwards":[player(8478427,"Skater One",goals=0,assists=0,sog=0,blockedShots=0,powerPlayPoints=0),
                               player(8478428,"Skater Two",assists=1,sog=2,blockedShots=None)],
                    "goalies":[player(8478429,"Goalie One",shotsAgainst=25,goalsAgainst=2)]},
        "homeTeam":{"defense":[player(8478430,"Skater Three",goals=1,assists=0,points=1,blockedShots=2,powerPlayPoints=0)],
                    "goalies":[dict(player(8478431,"Goalie Bench",saves=0),toi="00:00")]}}}
    return g,box

def parse(g,box,day=DAY):
    with patch.object(B,"CUTOFF",date(2026,12,22)),patch.object(B,"datetime",Clock):
        return B._nhl_backfill_rows(g,day,box)

class FakeTransport:
    def __init__(self,existing=(),fail=None):
        self.rows={self.key(row):copy.deepcopy(row) for row in existing}
        self.calls=[];self.fail=fail
    @staticmethod
    def key(row):return tuple(row.get(k) for k in CONFLICT.split(","))
    def table(self,name):
        assert name=="prop_hunter_player_gamelogs";return self
    def upsert(self,payload,**kwargs):
        self.calls.append((copy.deepcopy(payload),copy.deepcopy(kwargs)))
        def execute():
            if self.fail is not None: raise self.fail
            for row in payload:
                key=self.key(row)
                if key not in self.rows or not kwargs.get("ignore_duplicates"):
                    self.rows[key]=copy.deepcopy(row)
            return SimpleNamespace(data=[])
        return SimpleNamespace(execute=execute)

class NHLBackfill(unittest.TestCase):
    def test_normalized_minutes_from_exact_clock_and_conflict_rejected(self):
        g,box=fixture()
        skater=box["playerByGameStats"]["awayTeam"]["forwards"][0]
        skater["toi"]="7:08"
        by={row["player_name"]:row for row in parse(g,box)}
        self.assertEqual(by["Skater One"]["minutes"],428/60)
        self.assertEqual(by["Skater One"]["raw"]["toi"],"7:08")
        skater["minutes"]=7
        self.assertNotIn("Skater One",{row["player_name"] for row in parse(g,box)})

    def test_measured_zero_unknown_role_and_positive_toi(self):
        g,box=fixture();rows=parse(g,box);by={r["player_name"]:r for r in rows}
        self.assertEqual(len(rows),4)
        self.assertEqual(len({tuple(sorted(r)) for r in rows}),1) # mixed role/provider shapes have fixed columns
        one=by["Skater One"]
        self.assertEqual([one[k] for k in ("goals","assists_hockey","hockey_points","shots_on_goal","blocked_shots","power_play_points")],[0]*6)
        self.assertIsNone(one["goalie_saves"])
        self.assertEqual(one["toi"],"00:12")
        self.assertEqual(one["minutes"],12/60)
        two=by["Skater Two"]
        self.assertIsNone(two["goals"]);self.assertEqual(two["assists_hockey"],1)
        self.assertIsNone(two["hockey_points"]);self.assertIsNone(two["blocked_shots"])
        self.assertIsNone(two["power_play_points"])
        goalie=by["Goalie One"]
        self.assertEqual(goalie["goalie_saves"],23)
        self.assertIsNone(goalie["goals"]);self.assertIsNone(goalie["assists_hockey"])
        self.assertIsNone(goalie["hockey_points"]);self.assertIsNone(goalie["shots_on_goal"])
        self.assertEqual((one["source_game_id"],one["raw"]["source_player_id"],one["raw"]["player_id"],one["opponent"]),(str(GID),"8478427","8478427","NYI"))
    def test_malformed_and_conflicting_counts_stay_unknown(self):
        g,box=fixture();p=box["playerByGameStats"]["awayTeam"]["forwards"][0]
        p.update(goals="0%",assists=True,points=None,sog="1e2",blockedShots=-1,powerPlayPoints=float("nan"))
        goalie=box["playerByGameStats"]["awayTeam"]["goalies"][0];goalie["saves"]=20
        by={r["player_name"]:r for r in parse(g,box)}
        self.assertTrue(all(by["Skater One"][k] is None for k in ("goals","assists_hockey","hockey_points","shots_on_goal","blocked_shots","power_play_points")))
        self.assertIsNone(by["Goalie One"]["goalie_saves"])
    def test_fixture_and_player_identity_reject_ambiguity(self):
        for change in ({"id":GID+1},{"gameDate":"2026-12-21"},{"gameState":"LIVE"},
                       {"awayTeam":{"abbrev":"BOS","id":6}},{"season":20252026}):
            g,box=fixture();box.update(change);self.assertEqual(parse(g,box),[])
        g,box=fixture();self.assertEqual(parse(g,box,"2026-12-21"),[])
        g,box=fixture();a=box["playerByGameStats"]["awayTeam"]["forwards"]
        a.append(copy.deepcopy(a[0]));self.assertEqual(len(parse(g,box)),4)
        a[-1]["goals"]=1
        self.assertNotIn("Skater One",{r["player_name"] for r in parse(g,box)})
        g,box=fixture();a=box["playerByGameStats"]["awayTeam"]["forwards"]
        a.append(player(8478440,"Skater One",goals=1))
        a[1]["playerId"]=True
        self.assertEqual({r["player_name"] for r in parse(g,box)},{"Goalie One","Skater Three"})
        g,box=fixture();box["playerByGameStats"]["awayTeam"]["forwards"][0]["player_id"]="8479999"
        self.assertNotIn("Skater One",{r["player_name"] for r in parse(g,box)})
    def test_actual_importer_and_insert_only_preserve_existing(self):
        g,box=fixture();schedule={"gameWeek":[{"date":DAY,"games":[g,g]}]}
        old=parse(g,box)[0];old["goals"]=3;old["blocked_shots"]=7
        transport=FakeTransport([old])
        with patch.object(B,"CUTOFF",date(2026,12,22)),patch.object(B,"datetime",Clock), \
             patch.object(B,"http_json",side_effect=lambda url,**kw:box if url.endswith("/boxscore") else schedule) as fetch, \
             patch.object(S,"table_supabase_client",return_value=transport),patch.object(S,"_SUPABASE_QUOTA_BLOCKED",False):
            self.assertEqual(B.nhl(),1)
            self.assertEqual(fetch.call_count,2)
        self.assertEqual(len(transport.calls),1)
        self.assertEqual(transport.calls[0][1],{"on_conflict":CONFLICT,"ignore_duplicates":True,"returning":"minimal"})
        self.assertEqual(transport.rows[transport.key(old)],old)
        self.assertEqual(len(transport.rows),4)
        two=next(r for r in transport.rows.values() if r["player_name"]=="Skater Two")
        self.assertIsNone(two["goals"]);self.assertIsNone(two["blocked_shots"])
    def test_shared_insert_only_batching_default_and_conflict(self):
        g,box=fixture();template=parse(g,box)[0]
        rows=[dict(template,normalized_name=f"p{i}") for i in range(51)]
        transport=FakeTransport()
        with patch.dict(os.environ,{"PH_SUPABASE_WRITE_BATCH":"50"}),patch.object(S,"table_supabase_client",return_value=transport),patch.object(S,"_SUPABASE_QUOTA_BLOCKED",False):
            S.upsert_rows("prop_hunter_player_gamelogs",rows,CONFLICT,strict=True)
            self.assertEqual([len(x[0]) for x in transport.calls],[50,1])
            self.assertTrue(all(x[1]=={"on_conflict":CONFLICT,"returning":"minimal"} for x in transport.calls))
            transport.calls.clear()
            S.upsert_rows("prop_hunter_player_gamelogs",rows,CONFLICT,insert_only=True)
            self.assertEqual([len(x[0]) for x in transport.calls],[50,1])
            self.assertTrue(all(x[1].get("ignore_duplicates") is True for x in transport.calls))
            transport.calls.clear()
            with self.assertRaisesRegex(ValueError,"conflict key"):
                S.upsert_rows("prop_hunter_player_gamelogs",rows,insert_only=True)
            with self.assertRaisesRegex(ValueError,"conflicting duplicate"):
                S.upsert_rows("prop_hunter_player_gamelogs",rows+[dict(rows[0],goals=1)],CONFLICT,insert_only=True)
            self.assertEqual(transport.calls,[])
    def test_quota_402_stops_first_batch_without_retry(self):
        g,box=fixture();template=parse(g,box)[0]
        rows=[dict(template,normalized_name=f"p{i}") for i in range(51)]
        fail=RuntimeError("HTTP 402 exceed_egress_quota")
        transport=FakeTransport(fail=fail)
        with patch.dict(os.environ,{"PH_SUPABASE_WRITE_BATCH":"50"}),patch.object(S,"table_supabase_client",return_value=transport),patch.object(S,"_SUPABASE_QUOTA_BLOCKED",False):
            with self.assertRaises(S.SupabaseQuotaError):
                S.upsert_rows("prop_hunter_player_gamelogs",rows,CONFLICT,insert_only=True)
            self.assertTrue(S._SUPABASE_QUOTA_BLOCKED)
        self.assertEqual(len(transport.calls),1)

if __name__=="__main__":unittest.main()
