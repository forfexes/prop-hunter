#!/usr/bin/env python3
from pathlib import Path
from copy import deepcopy
from unittest.mock import patch
import prop_hunter_backfill_ahl as collector
from prop_hunter_backfill_ahl import _clean_jsonp, profile_to_rows, KEEP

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
    collector.main()
assert upsert.call_count == 1 and len(upsert.call_args.args[1]) == 1

with patch.object(collector,"upsert_rows") as upsert:
    collector._persist_rows([r,row])
assert upsert.call_count == 2
assert not any("goals" in group[0] for _,group,_ in [call.args for call in upsert.call_args_list] if group[0] is row)
print("AHL NATIVE OBSERVATION TESTS PASSED")

# The previous full-row lookup could exhaust egress; only raw is used.
sample_existing = [{"raw":{"player_id":"1234","extra":"payload"}}, {"raw":{"player_id":1234}}, {"raw":{"player_id":"5678"}}, {"raw":None}, {"raw":{}}, {"raw":"bad"}]
with patch.object(collector,"select_rows",return_value=sample_existing) as select:
    ids = collector.existing_player_ids()
assert ids == {"1234":2,"5678":1}
select.assert_called_once_with("prop_hunter_player_gamelogs",limit=None,filters={"league":"AHL"},order_by="id",columns="raw",strict=True)
# Any incomplete database inventory aborts before provider calls or writes.
with patch.object(collector,"select_rows",side_effect=RuntimeError("incomplete read")), \
     patch.object(collector,"resolve_regular_seasons") as seasons_call, \
     patch.object(collector,"current_players") as players_call, \
     patch.object(collector,"fetch_profile") as profile_call, \
     patch.object(collector,"upsert_rows") as writes:
    try:
        collector.main()
    except RuntimeError as exc:
        assert str(exc) == "incomplete read"
    else:
        raise AssertionError("partial inventory was accepted")
    assert not any(mock.called for mock in (seasons_call,players_call,profile_call,writes))
print("AHL EGRESS AND FAIL-CLOSED INVENTORY TESTS PASSED")
