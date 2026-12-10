import datetime as dt
import json
from unittest.mock import MagicMock
from prop_hunter_nba_usage_mirror_probe import SOURCE, upsert_observations, validate, validated_games
today=dt.date(2026,11,24)
row={"game_id":"0022600001","game_date":"2026-11-23","player_id":"123","team_id":"1","min":32,"usg_pct":.27,"win":True}
other={**row,"player_id":"456","team_id":"2","win":False}
assert validate([row,other],today)["observations"]==2
assert validate([row],today)["observations"]==0
assert validate([row,{**other,"usg_pct":27}],today)["observations"]==0
assert validate([row,{**other,"min":0}],today)["observations"]==0
try:
    validate([row,other,row],today)
except ValueError:
    pass
else:
    raise AssertionError("duplicate player/game accepted")
open_request = MagicMock()
open_request.return_value.__enter__.return_value.status = 201
assert upsert_observations(validated_games([row, other], today),
                           url="https://example.supabase.co", key="test", open_request=open_request) == 2
request = open_request.call_args.args[0]
assert request.full_url.endswith("/prop_hunter_nba_mirror_usage?on_conflict=nba_player_id,nba_game_id")
assert json.loads(request.data)[0] == {"nba_game_id": "0022600001", "nba_player_id": 123,
    "game_date": "2026-11-23", "usage_pct": 27.0, "source": SOURCE}
print("Mirror usage provenance and fixture validation passed")
