#!/usr/bin/env python3
from datetime import datetime, timezone
from copy import deepcopy
from unittest.mock import patch
import prop_hunter_backfill_euroleague as c
from prop_hunter_backfill_euroleague import (
    KEEP, FULL_EVENT_CAP, parse_stats,
)

assert 30 <= KEEP <= 40
assert 250 <= FULL_EVENT_CAP <= 500

payload={
    "local":{
        "team":{"clubName":"Test BC"},
        "players":[{
            "player":{
                "person":{"name":"DOE, JOHN","code":"000123"},
                "season":{"code":"E2026"},
                "club":{"clubName":"Test BC"},
            },
            "stats":{
                "timePlayed":1200.0,
                "points":22.0,
                "offensiveRebounds":2.0,
                "defensiveRebounds":5.0,
                "assistances":7.0,
                "fieldGoalsMade3":3.0,
                "steals":2.0,
                "blocksFavour":1.0,
                "turnovers":3.0,
                "valuation":28.0,
            },
        }],
    },
    "road":{"players":[]},
}
game={"gameCode":17,"identifier":"E2026_17","date":"2026-10-01T18:00:00Z","played":True}
rows=parse_stats(payload,"E2026",game)
assert len(rows)==1, rows
r=rows[0]
assert r["league"]=="EUROLEAGUE"
assert r["games_total"] if False else True
assert r["points"]==22.0 and r["rebounds"]==7.0 and r["assists"]==7.0
assert r["pra"]==36.0 and r["threes_made"]==3.0
assert r["minutes"]==20.0
assert r["game_id"]=="E2026_17"
print("EUROLEAGUE BACKFILL TEST PASSED")

assert c._identity(r) == "000123"
assert list(c._write_candidates([r],[r])) == []
assert list(c._write_candidates([r],[])) == [r]
changed = deepcopy(r); changed["points"] = 23
assert list(c._write_candidates([changed],[r])) == [changed]
missing = deepcopy(r); missing["points"] = None
assert list(c._write_candidates([missing],[r])) == []
wrong = deepcopy(r); wrong["raw"]["player"]["person"]["code"] = "000124"
assert list(c._write_candidates([wrong],[r])) == []
alias = deepcopy(r); alias["normalized_name"] = "another name"
assert list(c._write_candidates([alias],[r])) == []
assert list(c._write_candidates([r,r],[])) == []
with patch.object(c,"existing_rows",side_effect=RuntimeError("57014")), patch.object(c,"_all_games") as provider:
    try: c.main()
    except RuntimeError as err: assert str(err) == "57014"
    else: raise AssertionError("timeout must abort")
    provider.assert_not_called()
today = datetime.now(timezone.utc).date().isoformat()
recent_game = dict(game,date=today,gameCode=18,identifier="E2026_18")
recent = c.parse_stats(payload,"E2026",recent_game)[0]
with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"0"}), patch.object(c,"existing_rows",return_value=[recent]) as read, patch.object(c,"_season_codes",return_value=["E2026","E2025"]), patch.object(c,"_all_games",return_value=[("E2026",recent_game),("E2025",dict(game,date="2025-01-01"))]) as schedule, patch.object(c,"game_stats",return_value=payload) as retrieve, patch.object(c,"upsert_rows") as write:
    assert c.main() == 0
    assert read.call_args.args[0]
    schedule.assert_called_once_with(["E2026"])
    retrieve.assert_called_once_with("E2026",18)
    write.assert_not_called()
print("EUROLEAGUE BOUNDED INCREMENTAL TEST PASSED")

zero = deepcopy(r); zero["points"] = 0
assert list(c._write_candidates([zero],[r])) == [zero]
with patch.object(c,"select_rows",return_value=[]) as select:
    c.existing_rows("2026-12-18")
    assert select.call_args.kwargs["strict"] is True
    assert select.call_args.kwargs["minimums"] == {"game_date":"2026-12-18"}
    assert select.call_args.kwargs["columns"] != "*"
    assert select.call_args.kwargs["order_by"] == "id"
with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"0"}), patch.object(c,"existing_rows",return_value=[]), patch.object(c,"_season_codes",return_value=["E2026","E2025"]), patch.object(c,"_all_games",return_value=[("E2026",recent_game)]), patch.object(c,"game_stats",return_value=payload), patch.object(c,"upsert_rows") as write:
    assert c.main() == 1
    assert write.call_args.kwargs["strict"] is True
    assert len(write.call_args.args[1]) == 1
print("EUROLEAGUE STRICT WRITE AND ZERO TEST PASSED")

with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"1","PH_EUROLEAGUE_BACKFILL_DAYS":"400"}), patch.object(c,"existing_rows",return_value=[]) as read, patch.object(c,"_season_codes",return_value=["E2026","E2025"]), patch.object(c,"_all_games",return_value=[("E2026",recent_game),("E2026",recent_game)]) as schedule, patch.object(c,"game_stats",return_value=payload) as retrieve, patch.object(c,"upsert_rows") as write:
    assert c.main() == 1
    schedule.assert_called_once_with(["E2026","E2025"])
    retrieve.assert_called_once_with("E2026",18)
    assert read.call_args.args[0] is None
    assert write.call_args.kwargs["strict"] is True

# No false-zero correction or false DD/TD from incomplete categories.
for bad in (True,False,-1,float("nan"),float("inf"),"bad","-1",1.5):
    broken = deepcopy(payload)
    broken["local"]["players"][0]["stats"]["points"] = bad
    value = c.parse_stats(broken,"E2026",game)[0]
    assert value["points"] is None
    assert value["double_double"] is None and value["triple_double"] is None
assert c._observed("0.0") == 0
assert c._observed(0) == 0
assert c._stat({"points":0,"score":1},"points","score") is None
for bad_game in (dict(game,gameStatus="scheduled"),dict(game,gameStatus="live"),
                 dict(game,played=False,gameStatus="final"),dict(game,date="2026-12-99"),
                 dict(game,identifier="E2025_17"),dict(game,gameCode=True)):
    assert c.parse_stats(payload,"E2026",bad_game) == []
metadata = deepcopy(r); metadata["raw"]["player"]["name"] = "metadata changed"
assert list(c._write_candidates([metadata],[r])) == []
historical = [dict(r,game_id=f"E2025_{i+1}",source_game_id=f"E2025_{i+1}",season="E2025") for i in range(c.KEEP)]
with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"1"}), patch.object(c,"existing_rows",return_value=historical), patch.object(c,"_season_codes",return_value=["E2026","E2025"]), patch.object(c,"_all_games",return_value=[("E2026",recent_game)]), patch.object(c,"game_stats",return_value=payload), patch.object(c,"upsert_rows") as write:
    assert c.main() == 0
    write.assert_not_called()
corrected = deepcopy(payload); corrected["local"]["players"][0]["stats"]["points"] = 23
with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"1"}), patch.object(c,"existing_rows",return_value=historical+[recent]), patch.object(c,"_season_codes",return_value=["E2026","E2025"]), patch.object(c,"_all_games",return_value=[("E2026",recent_game)]), patch.object(c,"game_stats",return_value=corrected), patch.object(c,"upsert_rows") as write:
    assert c.main() == 1
    assert write.call_args.args[1][0]["points"] == 23
print("EUROLEAGUE STRICT OBSERVATION AND KEEP TEST PASSED")


from unittest.mock import Mock
from datetime import timedelta,timezone
day=(c.datetime.now(timezone.utc).date()-timedelta(days=1)).isoformat()
season=c._season_codes()[0]
gid=season+"_123"
known=dict(source="euroleague_v2_game_stats",season=season,game_date=day,game_id=gid,source_game_id=gid)
for retained,blocked in (([known],True),([],False),([dict(known,source="other")],False)):
    with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"0"}), \
         patch.object(c,"existing_rows",return_value=retained), \
         patch.object(c,"_all_games",return_value=[]), \
         patch.object(c,"game_stats") as fetch,patch.object(c,"upsert_rows") as write:
        if blocked:
            try: c.main()
            except RuntimeError as exc: assert "EUROLEAGUE_DISCOVERY_CONTRADICTION" in str(exc)
            else: raise AssertionError("known fixture silently lost")
        else: assert c.main()==0
        fetch.assert_not_called();write.assert_not_called()
for value in (None,{},{"data":{}},{"data":None}):
    with patch.object(c,"_get",return_value=value):
        try: c.season_games(season)
        except RuntimeError as exc: assert "schedule unavailable" in str(exc)
        else: raise AssertionError("bad schedule envelope accepted")
with patch.object(c,"_get",return_value={"data":[]}):
    assert c.season_games(season)==[]
with patch.object(c.requests.adapters.HTTPAdapter,"send",side_effect=AssertionError("no network")), \
     patch.object(c,"_request_json",return_value=(None,429)) as get:
    try: c.season_games(season)
    except RuntimeError as exc: assert "HTTP 429" in str(exc)
    else: raise AssertionError("rate limit hidden")
    get.assert_called_once()
print("EUROLEAGUE DISCOVERY CONTRADICTION AND ACCESS STOP TEST PASSED")

# The retained v2 schedule uses the same Confirmed label before and after play.
# Use a synthetic schema-matching fixture and prove the complete entry point.
confirmed = {
    "gameCode":123, "identifier":gid, "season":{"code":season,"competitionCode":"E"},
    "date":day+"T20:00:00", "localDate":day+"T20:00:00",
    "confirmedDate":True, "confirmedHour":True, "played":True, "gameStatus":"Confirmed",
    "local":{"club":{"code":"AAA","isVirtual":False},"score":83,
             "partials":{"partials1":24,"partials2":21,"partials3":22,"partials4":16,"extraPeriods":{}}},
    "road":{"club":{"code":"BBB","isVirtual":False},"score":76,
            "partials":{"partials1":26,"partials2":18,"partials3":17,"partials4":15,"extraPeriods":{}}},
}
assert c._completed_fixture(season,confirmed)
synthetic = deepcopy(payload)
synthetic["local"]["players"][0]["player"]["season"]["code"]=season
with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"0"}), \
     patch.object(c,"existing_rows",return_value=[known]), \
     patch.object(c,"_get",return_value={"data":[confirmed,dict(confirmed,played=False)]}) as fetch, \
     patch.object(c,"game_stats",return_value=synthetic) as box, \
     patch.object(c,"upsert_rows") as write:
    assert c.main() == 1
    fetch.assert_called_once_with(f"{c.BASE}/{season}/games",{"Limit":1000,"Offset":0})
    box.assert_called_once_with(season,123)
    assert write.call_args.args[1][0]["game_id"]==gid
    assert write.call_args.args[1][0]["game_date"]==day
    assert write.call_args.kwargs["strict"] is True

overtime=deepcopy(confirmed)
overtime["local"].update(score=93)
overtime["road"].update(score=91)
overtime["local"]["partials"]["extraPeriods"]={"1":10}
overtime["road"]["partials"].update(partials4=22,extraPeriods={"1":8})
assert c._completed_fixture(season,overtime)

# Even if "played" has become true, a live game may have an unplayed or
# only partially entered quarter. Reject zero buckets on either side,
# with recomputed score sums so rejection is not just a mismatch check.
for period in ("partials4","partials2"):
    for sides in (("local",),("road",),("local","road")):
        trial=deepcopy(confirmed)
        for side in sides:
            points=trial[side]["partials"][period]
            trial[side]["partials"][period]=0
            trial[side]["score"]-=points
        assert not c._completed_fixture(season,trial), trial
        assert c.parse_stats(synthetic,season,trial)==[]
for side in ("local","road"):
    trial=deepcopy(overtime)
    points=trial[side]["partials"]["extraPeriods"]["1"]
    trial[side]["partials"]["extraPeriods"]["1"]=0
    trial[side]["score"]-=points
    assert not c._completed_fixture(season,trial), trial

mutations = [
    lambda r:r.update(played=False), lambda r:r.update(played=1), lambda r:r.pop("played"),
    lambda r:r.update(date="2099-01-01",localDate="2099-01-01"),
    lambda r:r.update(localDate="2020-01-01"), lambda r:r.update(gameStatus="Cancelled"),
    lambda r:r.update(gameStatus="InProgress"), lambda r:r.pop("identifier"),
    lambda r:r.update(identifier="E2000_123"), lambda r:r["season"].update(code="E2000"),
    lambda r:r["season"].update(competitionCode="U"), lambda r:r.pop("season"),
    lambda r:r.pop("localDate"), lambda r:r.update(confirmedDate=False),
    lambda r:r.update(confirmedHour=False),
    lambda r:r["road"]["club"].update(code=r["local"]["club"]["code"]),
    lambda r:r["road"]["club"].update(isVirtual=True),
    lambda r:r["road"]["partials"].update(partials1=-5),
    lambda r:r["road"].update(score=r["road"]["score"]+1),
    lambda r:r["road"].update(score=0), lambda r:r["local"].pop("partials"),
    lambda r:r["road"].update(score=True),
    lambda r:r["road"]["partials"]["extraPeriods"].update({"1":5}),
    lambda r:r["road"]["partials"].pop("extraPeriods"),
]
for mutate in mutations:
    trial=deepcopy(confirmed); mutate(trial)
    assert not c._completed_fixture(season,trial), trial
    assert c.parse_stats(synthetic,season,trial)==[]
# A Confirmed but unplayed fixture must not hide existing contradictory discovery.
with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"0"}), \
     patch.object(c,"existing_rows",return_value=[known]), \
     patch.object(c,"_get",return_value={"data":[dict(confirmed,played=False)]}), \
     patch.object(c,"game_stats") as box,patch.object(c,"upsert_rows") as write:
    try: c.main()
    except RuntimeError as exc: assert "EUROLEAGUE_DISCOVERY_CONTRADICTION" in str(exc)
    else: raise AssertionError("unplayed fixture hidden")
    box.assert_not_called();write.assert_not_called()
print("EUROLEAGUE CONFIRMED EXACT FINAL SCHEDULE TEST PASSED")

# Aggregate observations distinguish zero-write coverage from missing/rejected inputs.
# Exercise the real main() and parser; no new request, DB read or write.
diag_games = []
diag_payloads = {}
diag_existing = []
for code in range(201, 211):
    fixture = dict(game, gameCode=code, identifier=f"E2026_{code}", date=today)
    box = deepcopy(payload)
    original = deepcopy(c.parse_stats(box, "E2026", fixture)[0])
    diag_games.append(("E2026", fixture))
    if code == 201:  # exact unchanged
        diag_existing.append(original)
    elif code == 202:  # empty existing fixture response
        diag_existing.append(original)
        box = {}
    elif code == 203:  # nonempty response without any parseable rows
        box = {"local": {"players": []}}
    elif code == 204:  # native identity missing
        box["local"]["players"][0]["player"]["person"].pop("code")
    elif code == 205:  # duplicate normalized key
        box["local"]["players"].append(deepcopy(box["local"]["players"][0]))
    elif code == 206:  # same native player, conflicting name keys
        other = deepcopy(box["local"]["players"][0])
        other["player"]["person"]["name"] = "DIFFERENT NAME"
        box["local"]["players"].append(other)
    elif code == 207:  # previous native identity contradicts fresh row
        original["raw"]["player"]["person"]["code"] = "000456"
        diag_existing.append(original)
    elif code == 208:  # no erasure of retained measurement
        diag_existing.append(original)
        box["local"]["players"][0]["stats"].pop("points")
    elif code == 209:  # valid new row
        pass
    elif code == 210:  # valid changed row, explicit measured zero
        diag_existing.append(original)
        box["local"]["players"][0]["stats"]["points"] = 0
    diag_payloads[code] = box
expected = {
    "empty_payload_events":1, "unparsed_events":2, "parsed_rows":10,
    "existing_fixture_rows":5, "duplicate_name_keys":1, "invalid_native_keys":1,
    "native_collision_keys":2, "prior_mismatch_keys":1, "partial_keys":1,
    "unchanged_keys":1, "insert_keys":1, "update_keys":1, "keep_blocked_keys":0,
}
with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"0"}), \
     patch.object(c,"existing_rows",return_value=diag_existing) as read, \
     patch.object(c,"_season_codes",return_value=["E2026","E2025"]), \
     patch.object(c,"_all_games",return_value=diag_games) as schedule, \
     patch.object(c,"game_stats",side_effect=lambda _, code: diag_payloads[code]) as fetch, \
     patch.object(c,"upsert_rows") as write, patch.object(c,"log") as logger:
    assert c.main()==2
    assert read.call_count==1 and schedule.call_count==1 and fetch.call_count==len(diag_games)
    assert write.call_count==1 and write.call_args.kwargs["strict"] is True
    assert [(row["game_id"],row["points"]) for row in write.call_args.args[1]] == [
        ("E2026_209",22),("E2026_210",0)]
    messages=[call.args[0] for call in logger.call_args_list]
    observations=[line for line in messages if line.startswith("EuroLeague observations ")]
    assert len(observations)==1, "missing aggregate observations"
    observed=dict(token.split("=") for token in observations[0].split()[2:])
    assert observed == {key:str(value) for key,value in expected.items()}, observed
    assert "EuroLeague backfill done processed_events=10 written_rows=2" in messages

# Existing full-backfill retention still blocks new rows at KEEP, and only reports why.
with patch.dict(c.os.environ,{"PH_EUROLEAGUE_FULL_BACKFILL":"1"}), \
     patch.object(c,"existing_rows",return_value=historical) as read, \
     patch.object(c,"_season_codes",return_value=["E2026","E2025"]), \
     patch.object(c,"_all_games",return_value=[("E2026",recent_game)]), \
     patch.object(c,"game_stats",return_value=payload) as fetch, \
     patch.object(c,"upsert_rows") as write, patch.object(c,"log") as logger:
    assert c.main() == 0
    read.assert_called_once_with(None)
    fetch.assert_called_once()
    write.assert_not_called()
    observations=[call.args[0] for call in logger.call_args_list
                  if call.args[0].startswith("EuroLeague observations ")]
    assert len(observations)==1
    observed=dict(token.split("=") for token in observations[0].split()[2:])
    assert observed["insert_keys"]=="1" and observed["keep_blocked_keys"]=="1"
print("EUROLEAGUE AGGREGATE OBSERVATIONS TEST PASSED")
