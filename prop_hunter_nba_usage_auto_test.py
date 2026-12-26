"""Hermetic automatic NBA usage tests; no network or database writes."""
import datetime as dt
from prop_hunter_nba_usage_auto import completed_games, collect, discover, existing_counts

today=dt.date(2026,11,24)
payload={"leagueSchedule":{"gameDates":[{"gameDate":"11/23/2026 00:00:00","games":[
    {"gameId":"0022600001","gameStatus":3},
    {"gameId":"0022600002","gameStatus":1},
    {"gameId":"0012600003","gameStatus":3},
    {"gameId":"0022600004","gameStatus":"3","gameDateEst":"2026-11-22T00:00:00"},
]}]}}
games=completed_games(payload,today)
assert games==[("0022600001",dt.date(2026,11,23)),("0022600004",dt.date(2026,11,22))]
assert discover(today,45,fetch=lambda url:payload)==games
from prop_hunter_nba_usage_auto import completed_log_games
log_rows = [
    {"GAME_ID":"0022600001","GAME_DATE":"2026-11-23","TEAM_ID":1,"WL":"W"},
    {"GAME_ID":"0022600001","GAME_DATE":"2026-11-23","TEAM_ID":2,"WL":"L"},
    {"GAME_ID":"0022600002","GAME_DATE":"2026-11-23","TEAM_ID":1,"WL":"W"},
    {"GAME_ID":"0012600003","GAME_DATE":"2026-11-23","TEAM_ID":1,"WL":"W"},
]
verified = [("0022600001", dt.date(2026,11,23))]
assert completed_log_games(log_rows, today, 45) == verified
assert discover(today,45,fetch=lambda url:{},
                fetch_log=lambda d,n:completed_log_games(log_rows,d,n)) == verified
try:
    discover(today,45,fetch=lambda url:{},fetch_log=lambda d,n:[])
except RuntimeError:
    pass
else:
    raise AssertionError("Unavailable sources must not report success")

posted=[]
def get(gid,day,timeout):
    assert timeout==7
    return [{"game_id":gid,"game_date":day,"player_id":123}]
def put(rows,**kw):
    posted.extend(rows)
    return len(rows)
s=collect(games,{"0022600001":20},url="https://example.supabase.co",key="fake",
          today=today,fetch_game=get,upsert=put)
assert s["attempted"]==1 and s["rows_upserted"]==1 and posted[0]["game_id"]=="0022600004"
s=collect(games,{},url="https://example.supabase.co",key="fake",today=today,
          fetch_game=lambda *a,**k:[],upsert=put)
assert s["unavailable_games"]==2 and s["rows_upserted"]==0
assert existing_counts("https://example.supabase.co","fake",today,
    fetch=lambda *a,**k:[{"nba_game_id":"0022600001","nba_player_id":1}])=={"0022600001":1}
print("AUTOMATIC NBA USAGE DISCOVERY / IDEMPOTENT BACKFILL / NO FAKE ROWS PASSED")

empty_schedule={"leagueSchedule":{"gameDates":[{"gameDate":"11/24/2026","games":[]}]}}
assert discover(today,45,fetch=lambda url:empty_schedule,fetch_log=lambda d,n:verified)==verified

# A typed discovery outage is visible and never starts database operations.
import contextlib
import io
import json
import sys
from unittest.mock import patch
import prop_hunter_nba_usage_auto as auto

with patch.object(sys, "argv", ["prop_hunter_nba_usage_auto.py"]), \
     patch.dict(auto.os.environ, {"SUPABASE_URL":"https://example.test","SUPABASE_SERVICE_ROLE_KEY":"test-only"}), \
     patch.object(auto, "discover", side_effect=auto.OfficialUsageUnavailable("unavailable")), \
     patch.object(auto, "existing_counts") as reads, patch.object(auto, "collect") as writes, \
     contextlib.redirect_stdout(io.StringIO()) as output:
    assert auto.main()==3
    reads.assert_not_called()
    writes.assert_not_called()
    assert json.loads(output.getvalue()) == {
        "source":"official_nba","stage":"fixture_discovery","status":"official_unavailable",
        "reason":"no_verified_completed_games","attempted":0,"rows_upserted":0,
        "official_source_checked":True,"mirror_used_as_official":False,
    }

for unexpected in (ValueError("unexpected validation failure"), RuntimeError("unexpected programming failure")):
    with patch.object(sys, "argv", ["prop_hunter_nba_usage_auto.py"]), \
         patch.dict(auto.os.environ, {"SUPABASE_URL":"https://example.test","SUPABASE_SERVICE_ROLE_KEY":"test-only"}), \
         patch.object(auto, "discover", side_effect=unexpected), \
         patch.object(auto, "existing_counts") as reads, patch.object(auto, "collect") as writes:
        try:
            auto.main()
        except (RuntimeError, ValueError) as exc:
            assert exc is unexpected
        else:
            raise AssertionError("Unexpected errors must not be classified as official unavailability")
        reads.assert_not_called()
        writes.assert_not_called()
