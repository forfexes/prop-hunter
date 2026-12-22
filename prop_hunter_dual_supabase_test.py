"""Offline check: only snapshot tables use secondary; picks and gamelogs stay primary."""
import os
from unittest.mock import patch
import prop_hunter_shared_utils as u

class Client:
    def __init__(self, label): self.label=label
created=[]
def factory(url,key):
    created.append((url,key))
    return Client(url)

with patch.object(u,"create_client",side_effect=factory):
    with patch.dict(os.environ,{
        "SUPABASE_URL":"https://primary.example","SUPABASE_KEY":"primary-test-key",
        "SUPABASE_SECONDARY_URL":"https://secondary.example",
        "SUPABASE_SECONDARY_SERVICE_ROLE_KEY":"secondary-test-key",
    }):
        assert u.table_supabase_client("prop_hunter_prop_snapshots").label=="https://secondary.example"
        assert u.table_supabase_client("prop_hunter_picks").label=="https://primary.example"
        assert u.table_supabase_client("prop_hunter_player_gamelogs").label=="https://primary.example"
        assert u.table_supabase_client("prop_hunter_results").label=="https://primary.example"
        assert created[0]==("https://secondary.example","secondary-test-key")
        assert created[1]==("https://primary.example","primary-test-key")
    with patch.dict(os.environ,{
        "SUPABASE_URL":"https://primary.example","SUPABASE_KEY":"primary-test-key",
        "SUPABASE_SECONDARY_URL":"","SUPABASE_SECONDARY_SERVICE_ROLE_KEY":""
    }):
        assert u.table_supabase_client("prop_hunter_prop_snapshots") is None
        assert u.table_supabase_client("prop_hunter_picks").label=="https://primary.example"
print("SUPABASE TWO-PROJECT ROUTING: PASS")

# Regression: bookmaker event times sometimes arrive as Unix seconds/milliseconds.
from datetime import datetime, timezone
stamp=1794972600
iso=datetime.fromtimestamp(stamp,timezone.utc).isoformat()
clean=u._snapshot_temporal_fields({
    "commence_time":str(stamp),
    "snapshot_ts":stamp*1000,
    "game_date":str(stamp),
    "date":stamp,
    "created_at":"2026-11-18T02:00:00+00:00",
    "raw":{"original_timestamp":stamp},
})
assert clean["commence_time"]==iso
assert clean["snapshot_ts"]==iso
assert clean["game_date"]==iso[:10]
assert clean["date"]==iso[:10]
assert clean["created_at"]=="2026-11-18T02:00:00+00:00"
assert clean["raw"]=={"original_timestamp":stamp}
print("SUPABASE SNAPSHOT UNIX TIMESTAMP NORMALIZATION: PASS")


from types import SimpleNamespace
class Query:
    def __init__(self): self.calls=[]; self.failure=None
    def select(self, columns): self.calls.append(("select",columns)); return self
    def eq(self,k,v): self.calls.append(("eq",k,v)); return self
    def gte(self,k,v): self.calls.append(("gte",k,v)); return self
    def order(self,k,desc=False): self.calls.append(("order",k,desc)); return self
    def range(self,a,b): self.calls.append(("range",a,b)); return self
    def upsert(self,rows,*,on_conflict,returning): self.calls.append(("upsert",on_conflict,returning)); return self
    def insert(self,rows,*,returning): self.calls.append(("insert",returning)); return self
    def execute(self):
        if self.failure: raise self.failure
        return SimpleNamespace(data=[{"sport":"NBA"}])
q=Query()
client=SimpleNamespace(table=lambda name:q)
with patch.object(u,"table_supabase_client",return_value=client) as factory_mock:
    rows=u.select_rows("prop_hunter_prop_snapshots",limit=4,columns="sport",
                       minimums={"created_at":"2026-12-20T00:00:00Z"},
                       order_by="snapshot_id",strict=True)
    assert rows==[{"sport":"NBA"}]
    assert ("select","sport") in q.calls and ("gte","created_at","2026-12-20T00:00:00Z") in q.calls
    u.upsert_rows("prop_hunter_picks",[{"id":1}],"id",strict=True)
    u.upsert_rows("prop_hunter_picks",[{"id":2}],strict=True)
    assert ("upsert","id","minimal") in q.calls and ("insert","minimal") in q.calls
    q.failure=RuntimeError("exceed_egress_quota")
    try:
        u.select_rows("prop_hunter_prop_snapshots")
        raise AssertionError("Quota error was treated as empty rows")
    except u.SupabaseQuotaError:
        pass
    calls=factory_mock.call_count
    try:
        u.upsert_rows("prop_hunter_picks",[{"id":3}])
        raise AssertionError("Quota latch did not stop subsequent writes")
    except u.SupabaseQuotaError:
        pass
    assert factory_mock.call_count==calls
u._SUPABASE_QUOTA_BLOCKED=False
print("SUPABASE EGRESS READ/WRITE GUARDS: PASS")


# Configured budget stops a read before query execution; disabled default does not.
q.failure=None
u._EGRESS_BYTES=0
u._MAX_EGRESS_ROW_BYTES.clear()
u._DIAGNOSTIC_CACHE.clear()
with patch.object(u,"table_supabase_client",return_value=client):
    with patch.dict(os.environ,{"PH_SUPABASE_RUN_EGRESS_BYTES":"1024"}):
        try:
            u.select_rows("prop_hunter_prop_snapshots",limit=3,columns="sport")
            raise AssertionError("Budget did not prevent estimated 1536-byte read")
        except u.SupabaseBudgetError:
            pass
        assert u._EGRESS_BYTES==0
    with patch.dict(os.environ,{"PH_SUPABASE_RUN_EGRESS_BYTES":"0"}):
        calls=len(q.calls)
        kwargs=dict(limit=4,columns="sport",cache_ttl_seconds=30)
        first=u.select_rows("prop_hunter_prop_snapshots",**kwargs)
        returned=len(q.calls)
        assert returned>calls
        first[0]["sport"]="MUTATED"
        second=u.select_rows("prop_hunter_prop_snapshots",**kwargs)
        assert second==[{"sport":"NBA"}] and len(q.calls)==returned
        u.select_rows("prop_hunter_picks",**kwargs)
        before=len(q.calls)
        u.select_rows("prop_hunter_picks",**kwargs)
        assert len(q.calls)>before
        u.upsert_rows("prop_hunter_picks",[{"id":4}],"id")
        before=len(q.calls)
        u.select_rows("prop_hunter_prop_snapshots",**kwargs)
        assert len(q.calls)>before
print("SUPABASE LOCAL BUDGET AND DIAGNOSTIC CACHE: PASS")
