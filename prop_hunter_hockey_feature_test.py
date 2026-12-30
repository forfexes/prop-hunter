#!/usr/bin/env python3
import prop_hunter_feature_builder as fb

rows = [
    {"goals": 1, "assists_hockey": 1, "hockey_points": 2, "shots_on_goal": 4, "goalie_saves": None, "blocked_shots": 2},
    {"goals": 0, "assists_hockey": 1, "hockey_points": 1, "shots_on_goal": 2, "goalie_saves": None, "blocked_shots": 1},
]
assert fb.avg(rows, "goals") == 0.5
assert fb.avg(rows, "assists_hockey") == 1
assert fb.avg(rows, "hockey_points") == 1.5
assert fb.avg(rows, "shots_on_goal") == 3
assert fb.hit(rows, "goals", 0.5) == 0.5
assert fb.hit(rows, "shots_on_goal", 2.5) == 0.5
for stat in ("goals","assists_hockey","hockey_points","shots_on_goal","goalie_saves","blocked_shots","power_play_points"):
    assert stat in fb.STATS, stat
print("HOCKEY FEATURE TEST PASSED")

# Actual Swiss NL feature refresh with bounded date/ID keyset and mocked SDK.
from unittest.mock import patch
from types import SimpleNamespace
import os
import re
import prop_hunter_shared_utils as shared

def record(i, day, name="Fixture"):
    return dict(id=i,game_date=day,game_id=str(i),sport="ICE_HOCKEY",league="SWISS_NL",
                player_name=name,normalized_name=name.lower(),goals=0,assists_hockey=1,
                hockey_points=1,shots_on_goal=2,minutes=10,raw={})

class Query:
    def __init__(self, db):
        self.db=db;self.columns=None;self.cursor=None;self.undated=False;self.orders=[]
        self.not_=self;self.size=None;self.date_bound=None
    def select(self, columns): self.columns=columns;return self
    def eq(self,key,value):
        assert (key,value)==("league",self.db.scope);return self
    def is_(self,key,value):
        assert (key,value)==("game_date","null")
        self.undated=self.columns=="id"
        return self
    def order(self,key,desc=False):
        self.orders.append((key,desc));return self
    def limit(self,n): self.size=n;return self
    def lte(self,key,value):
        assert key=="game_date";self.date_bound=value;return self
    def or_(self,expr):
        match=re.fullmatch(r"game_date\.lt\.(\d{4}-\d{2}-\d{2}),and\(game_date\.eq\.\1,id\.lt\.(\d+)\)",expr)
        assert match,expr
        self.cursor=(match[1],int(match[2]))
        assert self.date_bound==self.cursor[0]
        return self
    def execute(self):
        self.db.calls.append(self)
        if len(self.db.calls)==self.db.fail_at:raise self.db.error
        if self.undated:
            return SimpleNamespace(data=[{"id":r["id"]} for r in self.db.rows if r["game_date"] is None][:1])
        assert self.orders==[("game_date",True),("id",True)]
        assert self.columns==(fb._SWISS_FEATURE_COLUMNS if self.db.scope=="SWISS_NL" else "*")
        assert self.size<=250
        kept=[r for r in self.db.rows if r["game_date"] and (self.cursor is None or
              (r["game_date"],r["id"])<self.cursor)]
        kept.sort(key=lambda r:(r["game_date"],r["id"]),reverse=True)
        # Simulate a lower server page cap: never assume short means complete.
        size=min(self.size,self.db.server_cap)
        return SimpleNamespace(data=kept[:size])

class DB:
    def __init__(self, rows, fail_at=None,error=None,server_cap=2,scope="SWISS_NL"):
        self.rows=rows;self.calls=[];self.fail_at=fail_at;self.error=error;self.server_cap=server_cap;self.scope=scope
    def table(self, name):
        assert name=="prop_hunter_player_gamelogs"
        return Query(self)

class APIError(RuntimeError):
    def __init__(self, code):
        super().__init__(f"statement failure {code}")
        self.code=code

records=[record(1,"2026-12-18"),record(4,"2026-12-18"),record(3,"2026-12-19"),
         record(2,"2026-12-19"),record(8,"2026-12-20","Another")]
with patch.multiple(shared,_SUPABASE_QUOTA_BLOCKED=False,_EGRESS_BYTES=0,_MAX_EGRESS_ROW_BYTES={}), \
     patch.dict(os.environ,{"PH_SUPABASE_RUN_EGRESS_BYTES":"0","PH_FEATURE_LEAGUE":"SWISS_NL"}):
    db=DB(records)
    with patch.object(fb,"supabase_client",return_value=db):
        got=fb.load_feature_logs("SWISS_NL",page_size=3)
    assert [r["id"] for r in got]==[1,2,3,4,8]
    assert len(db.calls)==5 and all(q.size<=3 for q in db.calls)
    # Exact same feature rows as the earlier full read, despite different page order.
    with patch.object(fb,"load_feature_logs",return_value=sorted(records,key=lambda r:r["id"])),patch.object(fb,"now_iso",return_value="fixture"), \
         patch.object(fb,"safe_json_write") as old_out,patch.object(fb,"upsert_rows"):
        fb.main()
    expected={r["feature_id"]:r for r in old_out.call_args.args[1]}
    db=DB(records)
    with patch.object(fb,"supabase_client",return_value=db),patch.object(fb,"now_iso",return_value="fixture"), \
         patch.object(fb,"safe_json_write") as out,patch.object(fb,"upsert_rows") as write:
        fb.main()
    assert {r["feature_id"]:r for r in out.call_args.args[1]}==expected
    write.assert_called_once()
    # Timeout after at least one completed data page: no partial feature write.
    db=DB(records,fail_at=3,error=APIError("57014"))
    with patch.object(fb,"supabase_client",return_value=db),patch.object(fb,"safe_json_write") as out, \
         patch.object(fb,"upsert_rows") as write,patch.object(fb,"log") as message:
        fb.main()
    assert len(db.calls)==3 and not out.called and not write.called
    assert "FEATURE_REFRESH_SKIPPED scope=SWISS_NL" in message.call_args.args[0]
    db=DB(records+[record(9,None)])
    with patch.object(fb,"supabase_client",return_value=db),patch.object(fb,"safe_json_write") as out, \
         patch.object(fb,"upsert_rows") as write:
        fb.main()
    assert len(db.calls)==1 and not out.called and not write.called
    db=DB(records,fail_at=2,error=APIError("403"))
    with patch.object(fb,"supabase_client",return_value=db),patch.object(fb,"safe_json_write") as out, \
         patch.object(fb,"upsert_rows") as write:
        try:fb.main()
        except APIError:pass
        else:raise AssertionError("access error treated as timeout")
    assert len(db.calls)==2 and not out.called and not write.called
    # A cap exhaustion cannot silently produce a truncated profile.
    db=DB([record(i,"2026-12-18") for i in range(1,84)],server_cap=1)
    with patch.object(fb,"supabase_client",return_value=db):
        try:fb.load_feature_logs("SWISS_NL",page_size=1)
        except fb.FeatureRefreshDeferred:pass
        else:raise AssertionError("bounded page cap returned partial history")
    assert len(db.calls)==82
print("SWISS NL INDEXED FEATURE REFRESH / TIMEOUT FAIL-CLOSED REGRESSIONS PASSED")


# EuroLeague production feature read timed out after a successful 118-row import.
# Preserve the full feature inputs, exact league, ascending-ID tie break and
# fail-closed behavior; do not treat incomplete history as an empty season.
euro=[dict(r,league="EUROLEAGUE",sport="BASKETBALL",points=12,fga=9) for r in records]
with patch.multiple(shared,_SUPABASE_QUOTA_BLOCKED=False,_EGRESS_BYTES=0,_MAX_EGRESS_ROW_BYTES={}), \
     patch.dict(os.environ,{"PH_SUPABASE_RUN_EGRESS_BYTES":"0","PH_FEATURE_LEAGUE":"EUROLEAGUE"}):
    db=DB(euro,scope="EUROLEAGUE")
    with patch.object(fb,"supabase_client",return_value=db):
        got=fb.load_feature_logs("EUROLEAGUE",page_size=3)
    assert [r["id"] for r in got]==[1,2,3,4,8]
    assert all(r["fga"]==9 for r in got)
    assert len(db.calls)==5
    with patch.object(fb,"load_feature_logs",return_value=sorted(euro,key=lambda r:r["id"])), \
         patch.object(fb,"now_iso",return_value="fixture"),patch.object(fb,"safe_json_write") as old_out, \
         patch.object(fb,"upsert_rows"):
        fb.main()
    expected={r["feature_id"]:r for r in old_out.call_args.args[1]}
    db=DB(euro,scope="EUROLEAGUE")
    with patch.object(fb,"supabase_client",return_value=db),patch.object(fb,"now_iso",return_value="fixture"), \
         patch.object(fb,"safe_json_write") as out,patch.object(fb,"upsert_rows") as write:
        fb.main()
    assert {r["feature_id"]:r for r in out.call_args.args[1]}==expected
    write.assert_called_once()
    for db in (DB(euro,scope="EUROLEAGUE",fail_at=3,error=APIError("57014")),
               DB(euro+[dict(euro[0],id=10,game_date=None)],scope="EUROLEAGUE")):
        with patch.object(fb,"supabase_client",return_value=db),patch.object(fb,"safe_json_write") as out, \
             patch.object(fb,"upsert_rows") as write:
            try:fb.main()
            except (APIError,fb.FeatureRefreshDeferred):pass
            else:raise AssertionError("incomplete EuroLeague history must fail visibly")
        assert not out.called and not write.called
print("EUROLEAGUE INDEXED FEATURE REBUILD / TIMEOUT FAIL-CLOSED REGRESSIONS PASSED")
