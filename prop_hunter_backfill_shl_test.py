#!/usr/bin/env python3
from prop_hunter_backfill_shl import KEEP, parse_tables
from unittest.mock import patch
import prop_hunter_backfill_shl as shl
import prop_hunter_hockey_incremental as helper

assert 30 <= KEEP <= 40
tables=[
  [
    ["Player","SOG","Goals","Assists","Points","+/-","PIM","Hits","Blocks","FO","FO%","Shifts","TOI"],
    ["15 Jack Berglund","1","1","","1","+1","","1","1","0 - 5","00.00%","14","10:10"],
    ["18 Did Not Play","","","","","0","","","","","","",""],
  ],
  [
    ["Goalkeeper","Saves","GA","SWA","Saves%","PP SVS%","EQ SVS%","Shutout","PIM","TOI"],
    ["33 Emil Larmi","20","1","5","95.24%","80.00%","100.00%","","","40:00"],
  ],
  [
    ["Player","SOG","Goals","Assists","Points","+/-","PIM","Hits","Blocks","FO","FO%","Shifts","TOI"],
    ["81 Jan Mysak","1","1","","1","-1","","","1","8 - 4","66.67%","15","11:12"],
  ],
]
rows=parse_tables(tables,"20261003","FBK-HV71")
assert len(rows)==3, rows
jack=rows[0]
assert jack["team"]=="FBK" and jack["opponent"]=="HV71"
assert jack["goals"]==1 and jack["assists_hockey"] is None and jack["shots_on_goal"]==1
assert jack["blocked_shots"]==1 and jack["raw"]["hits"]==1
goalie=rows[1]
assert goalie["goalie_saves"]==20 and goalie["minutes"]==40
mysak=rows[2]
assert mysak["team"]=="HV71" and mysak["goals"]==1
print("SHL BACKFILL TEST PASSED")

assert jack["raw"]["source_count_cells"]["assists"]==""
assert helper.observed(0)==0 and helper.observed("0.0")==0
for bad in (None,True,False,-1,1.5,"bad","NaN","inf",""):
    assert helper.observed(bad) is None
assert helper.minutes("0:00") is None and helper.minutes("12:60") is None
assert parse_tables(tables[:2],"20261003","FBK-HV71")==[]
assert list(helper.new_candidates([jack,jack],[]))==[]
assert list(helper.new_candidates([jack],[jack]))==[]
assert len(list(helper.new_candidates([jack],[])))==1
with patch.object(shl,"existing_rows",side_effect=RuntimeError("57014")), patch.object(shl,"discover_recent_games") as discover, patch.object(shl,"discover_full_games") as full:
    try: shl.main()
    except RuntimeError: pass
    else: raise AssertionError("failed read must abort")
    discover.assert_not_called(); full.assert_not_called()
with patch.dict(shl.os.environ,{"PH_SHL_FULL_BACKFILL":"0"}), patch.object(shl,"existing_rows",return_value=[jack]) as read, patch.object(shl,"discover_recent_games",return_value=[("20261003","FBK-HV71")]), patch.object(shl,"discover_full_games") as full, patch.object(shl,"fetch_game",return_value=[jack]), patch.object(shl,"persist") as write:
    assert shl.main()==0 and read.call_args.args[0]
    full.assert_not_called(); write.assert_not_called()
with patch.dict(shl.os.environ,{"PH_SHL_FULL_BACKFILL":"1"}), patch.object(shl,"existing_rows",return_value=[dict(jack,game_id=str(i)) for i in range(KEEP)]), patch.object(shl,"discover_full_games",return_value=[("20261003","FBK-HV71")]), patch.object(shl,"fetch_game",return_value=[jack]), patch.object(shl,"persist") as write:
    assert shl.main()==0
    write.assert_not_called()
with patch.object(helper,"select_rows",return_value=[]) as select:
    helper.existing_rows("SHL","2026-12-18")
    assert select.call_args.kwargs["strict"] is True and select.call_args.kwargs["minimums"]=={"game_date":"2026-12-18"}
with patch.object(helper,"upsert_rows") as write:
    helper.persist(list(helper.new_candidates([jack,goalie],[])))
    assert write.call_count==2 and all(call.kwargs["insert_only"] for call in write.call_args_list)
print("SHL STRICT BOUNDED IMPORT TEST PASSED")

assert list(helper.new_candidates([dict(jack,raw=dict(jack["raw"],report_url="wrong"))],[]))==[]
assert list(helper.new_candidates([dict(jack,team="HV71",opponent="FBK")],[]))==[]

assert list(helper.new_candidates([jack],[dict(jack,normalized_name="unclear",raw={})]))==[]


# Discovery must not report a normal empty scan when the same already-stored
# source fixture is in the exact requested date window.
from datetime import timedelta,timezone
from unittest.mock import Mock
day=(shl.datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat()
gid="SHL_"+day.replace("-","")+"_FBK-HV71"
known=dict(source="shl_statnet_playerreport",game_date=day,game_id=gid,source_game_id=gid)
for retained,blocked in (([known],True),([],False),([dict(known,source="other")],False)):
    with patch.dict(shl.os.environ,{"PH_SHL_FULL_BACKFILL":"0"}), \
         patch.object(shl,"existing_rows",return_value=retained), \
         patch.object(shl,"discover_recent_games",return_value=[]), \
         patch.object(shl,"fetch_game") as fetch,patch.object(shl,"persist") as write:
        if blocked:
            try: shl.main()
            except RuntimeError as exc: assert "SHL_DISCOVERY_CONTRADICTION" in str(exc)
            else: raise AssertionError("known fixture silently lost")
        else: assert shl.main()==0
        fetch.assert_not_called();write.assert_not_called()
# Actual transport wrapper: access denied once; no insecure TLS override or redirect.
with patch.object(shl.requests.adapters.HTTPAdapter,"send",side_effect=AssertionError("no network")), \
     patch.object(shl.requests,"get",return_value=Mock(status_code=429)) as get:
    try: shl.discover_recent_games(7)
    except RuntimeError as exc: assert "HTTP 429" in str(exc)
    else: raise AssertionError("rate limit hidden")
    get.assert_called_once()
    assert get.call_args.kwargs.get("verify",True) is True
    assert get.call_args.kwargs["allow_redirects"] is False
print("SHL DISCOVERY CONTRADICTION AND ACCESS STOP TEST PASSED")

# A redirect is still a hard stop, and the diagnostic carries only fixed categories:
# never a raw Location, destination hostname, path, query, credentials or headers.
redirect_cases = [
    (None, "missing"), ("", "missing"), ("   ", "missing"),
    ("/shl/moved?secret=token", "same_origin"),
    ("Default.aspx?secret=token", "same_origin"),
    ("//reports.statnet.se/path?secret=token", "same_origin"),
    ("https://reports.statnet.se:443/path", "same_origin"),
    ("https://other.invalid/path?secret=token", "other_origin"),
    ("http://reports.statnet.se/path", "other_origin"),
    ("https://reports.statnet.se:444/path", "other_origin"),
    ("https://user:secret@reports.statnet.se/path", "malformed"),
    ("https://reports.statnet.se:bad/path", "malformed"),
    ("javascript:secret", "malformed"),
    ("https://reports.statnet.se/\nsecret", "malformed"),
    ("https://reports.statnet.se\\path/", "malformed"),
    (5, "malformed"), ("a" * 4097, "malformed"),
]
for location, expected in redirect_cases:
    response = Mock(status_code=302, headers={} if location is None else {"Location": location})
    with patch.object(shl.requests.adapters.HTTPAdapter, "send", side_effect=AssertionError("no network")), \
         patch.object(shl.requests, "get", return_value=response) as get, patch.object(shl.time, "sleep") as sleep:
        try: shl.discover_recent_games(7)
        except RuntimeError as exc:
            assert str(exc) == f"SHL source redirect requires validation HTTP 302; location={expected}"
        else: raise AssertionError("redirect followed or treated as success")
        get.assert_called_once()
        assert get.call_args.kwargs["allow_redirects"] is False and get.call_args.kwargs.get("verify", True) is True
        response.raise_for_status.assert_not_called()
        sleep.assert_not_called()
for status in (301, 303, 304, 307, 308, 399):
    with patch.object(shl.requests.adapters.HTTPAdapter, "send", side_effect=AssertionError("no network")), \
         patch.object(shl.requests, "get", return_value=Mock(status_code=status, headers={})) as get:
        try: shl.discover_recent_games(7)
        except RuntimeError as exc: assert str(exc) == f"SHL source redirect requires validation HTTP {status}; location=missing"
        else: raise AssertionError("3xx must still stop")
        get.assert_called_once()
for status in (401,403,429):
    with patch.object(shl.requests.adapters.HTTPAdapter,"send",side_effect=AssertionError("no network")), \
         patch.object(shl.requests,"get",return_value=Mock(status_code=status)) as get:
        try: shl.discover_recent_games(7)
        except RuntimeError as exc: assert str(exc)==f"SHL source access denied HTTP {status}"
        else: raise AssertionError("access-denied guard weakened")
        get.assert_called_once()
        assert get.call_args.kwargs["allow_redirects"] is False and get.call_args.kwargs.get("verify",True) is True
print("SHL REDIRECT DIAGNOSTIC TEST PASSED")
