#!/usr/bin/env python3
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch
import os
import prop_hunter_backfill_ahl as collector
from prop_hunter_backfill_ahl import _clean_jsonp, profile_to_rows, KEEP

# The rights gate must prevent network AND database work for every incomplete
# configuration. Dummy credentials are local fixtures only.
for env in ({}, {"PH_AHL_DATA_RIGHTS_VERIFIED":"1"}, {"PH_AHL_HOCKEYTECH_KEY":"dummy"}):
    with patch.dict(os.environ, env, clear=True), \
         patch.object(collector.requests, "get") as request, \
         patch.object(collector, "existing_player_ids") as inventory:
        assert not collector._authorized()
        assert collector._get({"view":"test"}) is None
        collector.main()
        assert not request.called and not inventory.called
with patch.dict(os.environ, {"PH_AHL_DATA_RIGHTS_VERIFIED":"1", "PH_AHL_HOCKEYTECH_KEY":"dummy"}, clear=True):
    assert collector._authorized()

# Remaining original regression cases use mocked providers and DB; explicitly
# bypass the rights gate only inside this standalone offline regression.
def run_authorized():
    with patch.object(collector, "_authorized", return_value=True):
        collector.main()


assert _clean_jsonp('cb({"SiteKit":{"current_season_id":92}});')["SiteKit"]["current_season_id"] == 92
assert _clean_jsonp('cb([{"x":1}]);')[0]["x"] == 1

player = {
    "_player_id": "1234",
    "_player_name": "Test Skater",
    "teamCode": "TST",
}
profile = {
    "SiteKit": {
        "gameByGame": [{
            "sections": [{
                "data": [{
                    "prop": {"game": {"gameLink": "1029999"}},
                    "row": {
                        "date_played": "2026-10-02",
                        "shots": "5",
                        "goals": "1",
                        "assists": "2",
                        "points": "3",
                        "pp": "1",
                        "sh": "0",
                        "gw": "0",
                        "game": "TST @ OPP",
                    },
                }]
            }]
        }]
    }
}
rows = profile_to_rows(profile, player, 92)
assert len(rows) == 1
r = rows[0]
assert r["league"] == "AHL"
assert r["sport"] == "ICE_HOCKEY"
assert r["game_id"] == "1029999"
assert r["game_date"] == "2026-10-02"
assert r["goals"] == 1
assert r["assists_hockey"] == 2
assert r["hockey_points"] == 3
assert r["shots_on_goal"] == 5
assert r["raw"]["player_id"] == "1234"
assert 30 <= KEEP <= 40
src = Path("prop_hunter_backfill_ahl.py").read_text(encoding="utf-8")
assert 'existing.get(str(p.get("_player_id")), 0) == 0' in src
assert 'existing.get(str(p.get("_player_id")), 0) < 30' not in src
print("AHL BACKFILL TEST PASSED")

# The roster's current team is not per-game historical evidence.
assert "team" not in r and "opponent" not in r
assert r["raw"]["source_stat_cells"] == {"goals":"1","assists":"2","points":"3","shots":"5"}

def one(**changes):
    data = deepcopy(profile)
    row = data["SiteKit"]["gameByGame"][0]["sections"][0]["data"][0]["row"]
    row.update(changes)
    return data

def first_row(data):
    return data["SiteKit"]["gameByGame"][0]["sections"][0]["data"][0]

# Missing counts stay absent even though other numbers could yield a derived zero.
missing = one(goals=None, assists=None, points=None, shots=None, shootout_goals="1")
row = profile_to_rows(missing, player, 92)[0]
assert all(k not in row for k in ("goals", "assists_hockey", "hockey_points", "shots_on_goal"))
assert row["raw"]["source_stat_cells"]["goals"] is None
positive = profile_to_rows(one(goals="1", assists=None, points="3"), player, 92)[0]
assert positive["goals"] == 1 and positive["hockey_points"] == 3 and "assists_hockey" not in positive
zero = profile_to_rows(one(goals="0", assists="0", points="0", shots="0", shootout_goals="1"), player, 92)[0]
assert all(zero[k] == 0 for k in ("goals", "assists_hockey", "hockey_points", "shots_on_goal"))
contradiction = profile_to_rows(one(goals="2", assists="1", points="0"), player, 92)[0]
assert all(k not in contradiction for k in ("goals", "assists_hockey", "hockey_points"))
for value in (False, True, -1, 1.5, "NaN", "1.0"):
    invalid = profile_to_rows(one(goals=value, assists=None, points=None), player, 92)[0]
    assert "goals" not in invalid

# No synthetic/native ID confusion, no ambiguous alias/date/player.
bad = deepcopy(profile)
del first_row(bad)["prop"]
assert profile_to_rows(bad, player, 92) == []
for kwargs in ({"game_id":"1029998"},{"gameId":False},{"date":"2026-10-03"},{"date_played":"2026-10-02xxx"},
               {"game":"TST @ TST"},{"player_id":"9999"}):
    assert profile_to_rows(one(**kwargs), player, 92) == [], kwargs
assert profile_to_rows(profile, dict(player,_player_id=""), 92) == []
side = profile_to_rows(one(teamCode="OPP"), player, 92)[0]
assert side["team"] == "OPP" and side["opponent"] == "TST"
assert "team" not in profile_to_rows(one(teamCode="OPP",team_code="TST"), player, 92)[0]

# Across season aliases identical native observations count once; conflicting
# duplicates remain unresolved, even when the native ID is otherwise valid.
second = profile_to_rows(profile, player, 90)[0]
assert len(collector._unique_profile_rows([r,second])) == 1
conflicting = profile_to_rows(one(goals="2",assists="1",points="3"), player, 90)[0]
assert collector._unique_profile_rows([r,conflicting]) == []
with patch.object(collector,"resolve_regular_seasons",return_value=[92,90]), \
     patch.object(collector,"current_players",return_value=[player]), \
     patch.object(collector,"existing_player_ids",return_value={}), \
     patch.object(collector,"fetch_profile",side_effect=[profile,profile]), \
     patch.object(collector,"upsert_rows") as upsert:
    run_authorized()
assert upsert.call_count == 1 and len(upsert.call_args.args[1]) == 1

# Pure diagnostics must be exclusive and accept no ambiguous shape as proof.
empty_profiles = [
    {"SiteKit": {"gameByGame": []}},
    {"game_by_game": [{"sections": []}]},
    {"SiteKit": {"gameByGame": [{"sections": [{"data": []}]}]}},
]
invalid_game = one(game="TST @ TST")
competing = deepcopy(profile)
competing["SiteKit"]["game_by_game"] = []
for payload, expected in [
    (profile, "parsed_valid"), (invalid_game, "nonempty_none_valid"),
    (None, "missing_malformed_competing"), ({}, "missing_malformed_competing"),
    ({"SiteKit": {"error": "unavailable"}}, "missing_malformed_competing"),
    ({"SiteKit": {"gameByGame": "not-a-list"}}, "missing_malformed_competing"),
    (competing, "missing_malformed_competing"),
    ({"SiteKit": {}, "gameByGame": []}, "missing_malformed_competing"),
    ({"SiteKit": {"gameByGame": [{"sections":[{"data": [1]}]}]}}, "missing_malformed_competing"),
    *((p, "empty_unproven") for p in empty_profiles),
]:
    parsed = profile_to_rows(payload, player, 92) if payload else []
    assert collector._profile_response_category(payload, parsed) == expected

# Observe actual loop behavior, including the current partial persistence;
# this change is diagnostic only (not a recovery, retry, or publication gate).
other = dict(player, _player_id="5678", _player_name="Other Skater")
third = dict(player, _player_id="9101", _player_name="Third Skater")
fourth = dict(player, _player_id="9102", _player_name="Fourth Skater")
with patch.object(collector,"resolve_regular_seasons",return_value=[92,90]), \
     patch.object(collector,"current_players",return_value=[player,other,third,fourth]), \
     patch.object(collector,"existing_player_ids",return_value={}), \
     patch.object(collector,"fetch_profile",side_effect=[profile,None,profile,invalid_game,
                                                          empty_profiles[0],competing,profile,profile]) as fetch, \
     patch.object(collector,"upsert_rows") as upsert, \
     patch.object(collector,"log") as log:
    run_authorized()
assert [call.args for call in fetch.call_args_list] == [
    (p["_player_id"], season) for p in (player,other,third,fourth) for season in (92,90)
]
assert upsert.call_count == 1
assert [row["raw"]["player_id"] for row in upsert.call_args.args[1]] == ["1234","5678","9101","9102"]
assert [row["game_id"] for row in upsert.call_args.args[1]] == ["1029999"] * 4
logged = [c.args[0] for c in log.call_args_list]
assert logged[-1] == ("AHL_PROFILE_DIAG responses=8 parsed_valid=4 nonempty_none_valid=1 "
                      "empty_unproven=1 missing_malformed_competing=2 exactly_one_parsed_season_players=3")

# A single configured season must not count as an incomplete pair.
with patch.object(collector,"resolve_regular_seasons",return_value=[92]), \
     patch.object(collector,"current_players",return_value=[player]), \
     patch.object(collector,"existing_player_ids",return_value={}), \
     patch.object(collector,"fetch_profile",return_value=profile) as fetch, \
     patch.object(collector,"upsert_rows") as upsert, \
     patch.object(collector,"log") as log:
    run_authorized()
assert fetch.call_count == upsert.call_count == 1
assert log.call_args.args[0].endswith("exactly_one_parsed_season_players=0")

with patch.object(collector,"upsert_rows") as upsert:
    collector._persist_rows([r,row])
assert upsert.call_count == 2
assert not any("goals" in group[0] for _,group,_ in [call.args for call in upsert.call_args_list] if group[0] is row)
print("AHL NATIVE OBSERVATION TESTS PASSED")


# Exact totals, indexed date/id cursor and scalar JSON player ID projection.
from types import SimpleNamespace
from contextlib import ExitStack
from collections import Counter

PAGE=500
COLS="id,league,game_date,player_id:raw->player_id"

class InventoryClient:
    def __init__(self, pages):
        self.pages = iter(pages)
        self.queries = []
        self.ops = None
    def table(self, name):
        assert name == "prop_hunter_player_gamelogs"
        self.ops=[]
        return self
    def select(self, columns, count=None):
        assert (columns,count) in (("id","exact"),("id",None),(COLS,None))
        self.ops.append(("select",columns,count))
        return self
    def eq(self, column, value):
        assert (column,value) == ("league","AHL")
        self.ops.append(("eq",column,value))
        return self
    @property
    def not_(self):
        self.ops.append(("not",))
        return self
    def is_(self, column, value):
        assert (column,value)==("game_date","null")
        self.ops.append(("is",column,value))
        return self
    def order(self, column, desc=False):
        assert (column,desc) in (("game_date",True),("id",True))
        self.ops.append(("order",column,desc))
        return self
    def limit(self, limit):
        assert limit in (1,PAGE)
        self.ops.append(("limit",limit))
        return self
    def lte(self, column, value):
        assert column=="game_date"
        self.ops.append(("lte",column,value))
        return self
    def or_(self, predicate):
        self.ops.append(("or",predicate))
        return self
    def execute(self):
        self.queries.append(list(self.ops))
        response=next(self.pages)
        if isinstance(response,Exception):
            raise response
        return response

def page(rows,count=None):
    return SimpleNamespace(data=rows,count=count)

def exact_count(n):
    return page([{"id":1}] if n else [],n)

def inventory_pages(rows):
    return [exact_count(len(rows)),page([]),
            *[page(rows[i:i+PAGE]) for i in range(0,len(rows),PAGE)],
            page([]),exact_count(len(rows))]

def valid_inventory(pages):
    client=InventoryClient(pages)
    with patch.object(collector,"table_supabase_client",return_value=client), \
         patch.object(collector,"_check_quota"), patch.object(collector,"_reserve_read"), \
         patch.object(collector,"_measure_read"):
        result=collector.existing_player_ids()
    return result,client.queries

sample=[{"id":i,"league":"AHL","game_date":"2026-12-20" if i>1000 else "2026-12-19",
         "player_id":str(i%17+1)} for i in range(2001,0,-1)]
result,queries=valid_inventory(inventory_pages(sample))
assert result==Counter(row["player_id"] for row in sample)
assert len(queries)==9 # 2 exact counts + undated probe + 5 pages + end
count_query=[("select","id","exact"),("eq","league","AHL"),("limit",1)]
assert queries[0]==queries[-1]==count_query
assert queries[1]==[("select","id",None),("eq","league","AHL"),
                    ("is","game_date","null"),("limit",1)]
base_query=[("select",COLS,None),("eq","league","AHL"),("not",),
            ("is","game_date","null"),("order","game_date",True),("order","id",True),("limit",PAGE)]
assert queries[2]==base_query
for index in range(3,8):
    row=sample[min((index-2)*PAGE,len(sample))-1]
    day,rid=row["game_date"],row["id"]
    assert queries[index]==base_query+[("lte","game_date",day),
            ("or",f"game_date.lt.{day},and(game_date.eq.{day},id.lt.{rid})")]
assert valid_inventory(inventory_pages([]))[0]==Counter()
assert len(valid_inventory(inventory_pages(sample[:1000]))[1])==6 # exact-page end probe
json_cells=[dict(sample[0],player_id=1234),dict(sample[1],player_id=None),
            dict(sample[2],player_id="")]
assert valid_inventory(inventory_pages(json_cells))[0]=={"1234":1}

# Every malformed, truncated, duplicate, drifting or denied response aborts
# before *any* provider collection or write. No same-head retry.
class HTTPFailure(RuntimeError):
    def __init__(self,status):
        super().__init__("HTTP "+str(status))
        self.status_code=status

bad_pages=[
    [page([],1)], [page(None,0)], [page([],None)], [page([],False)], [page([],-1)],
    [page([{"id":1}],0)], [exact_count(50001)],
    [exact_count(1),page([{"id":1}])],  # undated
    [exact_count(2),page([]),page([sample[0]])],
    [exact_count(1),page([]),page(sample[:2])],
    [exact_count(2),page([]),page([sample[0],sample[0]])],
    [exact_count(2),page([]),page([sample[1],sample[0]])],
    [exact_count(2),page([]),page([sample[0],dict(sample[1],id=sample[0]["id"],game_date="2026-12-19")])],
    [exact_count(1),page([]),page([dict(sample[0],id=False)])],
    [exact_count(1),page([]),page([dict(sample[0],id="1")])],
    [exact_count(1),page([]),page([dict(sample[0],game_date=None)])],
    [exact_count(1),page([]),page([dict(sample[0],league="NHL")])],
    [exact_count(1),page([]),page([{"id":1,"league":"AHL","game_date":"2026-12-20"}])],
    [exact_count(1),page([]),page([sample[0]]),page([sample[1]])],  # nonempty end
    [exact_count(1),page([]),page([sample[0]]),page([]),exact_count(2)],  # count drift
    [exact_count(1000),page([]),page(sample[:500]),page(sample[499:999])], # overlapping cursor
    [exact_count(1000),page([]),page(sample[:500]),page([])],
    [exact_count(1000),page([]),page(sample[:500]),HTTPFailure(402)],
    [HTTPFailure(429)],
]
for pages in bad_pages:
    client=InventoryClient(pages)
    with ExitStack() as stack:
        stack.enter_context(patch.object(collector,"table_supabase_client",return_value=client))
        stack.enter_context(patch.object(collector,"_check_quota"))
        stack.enter_context(patch.object(collector,"_reserve_read"))
        stack.enter_context(patch.object(collector,"_measure_read"))
        quota=stack.enter_context(patch.object(collector,"_raise_on_quota"))
        blocked=[stack.enter_context(patch.object(collector,name)) for name in
                 ("resolve_regular_seasons","current_players","fetch_profile","upsert_rows")]
        try:
            run_authorized()
        except RuntimeError:
            pass
        else:
            raise AssertionError("invalid inventory accepted")
        assert not any(mock.called for mock in blocked)
        assert len(client.queries)==len(pages), (client.queries,len(pages))
        if isinstance(pages[-1],HTTPFailure):
            quota.assert_called_once_with(pages[-1])
print("AHL INDEXED COUNT, CURSOR AND FAIL-CLOSED INVENTORY TESTS PASSED")

# Actual SDK URL/JSON decoding, with a deliberately unroutable dummy endpoint.
# No real HTTP request or key: the entire HTTPX send is replaced.
import httpx
from postgrest import SyncPostgrestClient
wire=[]
responses=iter(inventory_pages(json_cells))
def mock_send(self,request,*args,**kwargs):
    assert request.url.host=="qa.invalid" and request.method=="GET"
    wire.append(request)
    value=next(responses)
    headers={}
    if value.count is not None:
        headers["content-range"]=f"0-0/{value.count}" if value.count else "*/0"
    return httpx.Response(200,json=value.data,headers=headers,request=request)
with patch("httpx.Client.send",new=mock_send), \
     patch.object(collector,"table_supabase_client",return_value=SyncPostgrestClient("https://qa.invalid")), \
     patch.object(collector,"_check_quota"), patch.object(collector,"_reserve_read"), \
     patch.object(collector,"_measure_read"):
    assert collector.existing_player_ids()=={"1234":1}
assert len(wire)==5
assert wire[0].url.params.get("select")=="id" and "count=exact" in wire[0].headers.get("prefer","")
assert wire[1].url.params.get("game_date")=="is.null"
assert wire[2].url.params.get("select")==COLS
assert wire[2].url.params.get("order")=="game_date.desc,id.desc"
assert wire[2].url.params.get("game_date")=="not.is.null"
assert wire[3].url.params.get("or")==f"(game_date.lt.{json_cells[-1]['game_date']},and(game_date.eq.{json_cells[-1]['game_date']},id.lt.{json_cells[-1]['id']}))"
assert "count=exact" in wire[-1].headers.get("prefer","")
assert not any("raw" in (req.url.params.get("select") or "").split(",") for req in wire)
print("AHL REAL SDK PROJECTED JSON AND INDEX QUERY CONTRACT PASSED")

# Exercise the real quota detector's sticky state with the actual entrypoint.
import prop_hunter_shared_utils as shared
for status in (402,429):
    client=InventoryClient([HTTPFailure(status)])
    with patch.object(shared,"_SUPABASE_QUOTA_BLOCKED",False), \
         patch.object(collector,"table_supabase_client",return_value=client), \
         patch.object(collector,"_reserve_read"), patch.object(collector,"_measure_read"), \
         patch.object(collector,"resolve_regular_seasons") as resolve:
        try:
            run_authorized()
        except shared.SupabaseQuotaError:
            assert status==402 and shared._SUPABASE_QUOTA_BLOCKED
        except HTTPFailure as exc:
            assert status==429 and exc.status_code==429 and not shared._SUPABASE_QUOTA_BLOCKED
        else:
            raise AssertionError("HTTP failure accepted")
        assert len(client.queries)==1 and not resolve.called
print("AHL REAL QUOTA GUARD TESTS PASSED")
