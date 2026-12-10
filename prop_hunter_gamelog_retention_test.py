#!/usr/bin/env python3
import prop_hunter_gamelog_retention as _ret
# Test ist deterministisch für KEEP=15, unabhängig von der Job-Umgebung
# (Daily-Control setzt z.B. PH_GAMELOG_KEEP_PER_PLAYER=40 global).
_ret.KEEP = 15
from prop_hunter_gamelog_retention import rank_delete_ids

rows=[]
rid=1
for player,count in (("alpha",45),("beta",12)):
    for day in range(count):
        rows.append({
            "id": rid,
            "sport": "BASKETBALL",
            "league": "NBA",
            "normalized_name": player,
            "game_date": f"2026-01-{(day%28)+1:02d}",
            "created_at": f"2026-01-{(day%28)+1:02d}T00:00:00+00:00",
        })
        rid += 1

ids=rank_delete_ids(rows)
assert len(ids)==30, ids
assert all(i <= 45 for i in ids)
assert not any(i > 45 for i in ids)
print("RETENTION TEST PASSED")

# A scheduled legacy --apply must skip before it can open Supabase.
from unittest.mock import Mock, call, patch
with patch("sys.argv", ["prop_hunter_gamelog_retention.py", "--apply"]), \
     patch.object(_ret, "supabase_client", side_effect=AssertionError("unexpected Supabase access")), \
     patch.object(_ret, "fetch_meta", side_effect=AssertionError("unexpected full table scan")):
    _ret.main()
print("RETENTION LEGACY APPLY IS READ/WRITE-FREE")

# A PostgREST server may cap pages below the requested limit.
from types import SimpleNamespace

client = Mock()
query = client.table.return_value.select.return_value.order.return_value.limit.return_value
query.gt.return_value = query
query.execute.side_effect = [
    SimpleNamespace(data=[{"id": 4}, {"id": 9}]),
    SimpleNamespace(data=[{"id": 12}]),
    SimpleNamespace(data=[]),
]
with patch.object(_ret, "supabase_client", return_value=client):
    assert _ret.fetch_meta() == [{"id": 4}, {"id": 9}, {"id": 12}]
assert query.gt.call_args_list == [call("id", 9), call("id", 12)]
print("RETENTION REPORT WALKS ALL PAGES BY ID")
