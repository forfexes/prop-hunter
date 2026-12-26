#!/usr/bin/env python3
from datetime import datetime, timezone
from prop_hunter_snapshot_retention import cutoff_iso

cutoff = datetime.fromisoformat(cutoff_iso(7))
now = datetime.now(timezone.utc)
delta = now - cutoff
assert 6.99 < delta.total_seconds() / 86400 < 7.01, delta
print("SNAPSHOT RETENTION TEST PASSED")

from unittest.mock import MagicMock, patch
from prop_hunter_snapshot_retention import apply_retention, TABLE
sb=MagicMock()
query=sb.table.return_value
query.select.return_value.lt.return_value.order.return_value.limit.return_value.execute.side_effect=[
    MagicMock(data=[{'snapshot_id':'old-a'},{'snapshot_id':'old-b'}]), MagicMock(data=[])]
with patch('prop_hunter_snapshot_retention.snapshot_supabase_client',return_value=sb):
    assert apply_retention(7,batch_size=2)==2
assert query.select.call_args.args == ("snapshot_id",)
assert query.select.return_value.lt.return_value.order.call_args.args == ("created_at",)
assert query.select.return_value.lt.return_value.order.call_args.kwargs == {"desc": False}
assert query.select.return_value.lt.return_value.order.return_value.limit.call_args.args == (2,)
assert query.select.return_value.lt.call_args.args[0] == "created_at"
assert query.select.return_value.lt.call_args.args[1] == query.delete.return_value.in_.return_value.lt.call_args.args[1]
assert query.delete.return_value.in_.call_args.args == ('snapshot_id',['old-a','old-b'])
assert query.delete.return_value.in_.return_value.lt.call_args.args[0]=='created_at'
assert all(c.args==(TABLE,) for c in sb.table.call_args_list)
# Propagate write errors; never silently report successful retention.
query.select.return_value.lt.return_value.order.return_value.limit.return_value.execute.side_effect=[MagicMock(data=[{'snapshot_id':'old'}])]
query.delete.return_value.in_.return_value.lt.return_value.execute.side_effect=RuntimeError('write failed')
with patch('prop_hunter_snapshot_retention.snapshot_supabase_client',return_value=sb):
    try: apply_retention()
    except RuntimeError: pass
    else: raise AssertionError('retention write failure swallowed')
print('BOUNDED SNAPSHOT RETENTION TEST PASSED')

# A permanent backlog cannot turn a bounded maintenance job into an endless loop.
sb=MagicMock();q=sb.table.return_value
q.select.return_value.lt.return_value.order.return_value.limit.return_value.execute.return_value.data=[{'snapshot_id':'old'}]
with patch('prop_hunter_snapshot_retention.snapshot_supabase_client',return_value=sb):
    assert apply_retention(max_batches=2)==2
assert q.delete.call_count==2

# A 57014 read timeout must abort immediately, never delete or retry.
class StatementTimeout(RuntimeError):
    code = "57014"

sb=MagicMock(); q=sb.table.return_value
execute=q.select.return_value.lt.return_value.order.return_value.limit.return_value.execute
execute.side_effect=StatementTimeout("canceling statement due to statement timeout")
with patch('prop_hunter_snapshot_retention.snapshot_supabase_client', return_value=sb):
    try:
        apply_retention(7)
    except StatementTimeout:
        pass
    else:
        raise AssertionError("retention SELECT timeout swallowed")
execute.assert_called_once_with()
q.delete.assert_not_called()
print("INDEXED RETENTION SELECT / FAIL-CLOSED TIMEOUT TEST PASSED")
