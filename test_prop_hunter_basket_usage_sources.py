from copy import deepcopy
from prop_hunter_basket_usage_sources import box_usage, official_v3, balldontlie_usage, espn_summary_usage, unique


def test_offline_basketball_source_adapters():
    opts=dict(league="WNBA",game_id="123",game_date="2026-05-08",overtime=1,final=True)
    p=dict(game_id="123",team_id="5",athlete_id="2",minutes="22:30",field_goals_attempted=10,free_throws_attempted=2,turnovers=1)
    t=dict(game_id="123",team_id="5",field_goals_attempted=50,free_throws_attempted=10,total_turnovers=10)
    good=box_usage(p,t,**opts)
    assert good["method"]=="calculated" and abs(good["usage_pct"]-36.8944099378882)<1e-6
    assert box_usage({**p,"did_not_play":True},t,**opts) is None
    assert box_usage({**p,"minutes":"0:00"},t,**opts) is None
    assert box_usage({**p,"team_id":"4"},t,**opts) is None
    assert box_usage(p,{**t,"total_turnovers":None},**opts) is None
    assert box_usage({**p,"turnovers":0,"field_goals_attempted":0,"free_throws_attempted":0},t,**opts)["usage_pct"]==0
    assert unique([good,good])==[good]
    assert unique([good,{**good,"usage_pct":0}])==[]
    v3={"boxScoreUsage":{"gameId":"1022500001","homeTeam":{"teamId":5,"players":[{"personId":2,"statistics":{"minutes":"PT30M10.00S","usagePercentage":0}}]}}}
    v3opts={**opts,"game_id":"1022500001"}
    assert official_v3(v3,**v3opts)[0]["usage_pct"]==0
    assert not official_v3(v3,**{**v3opts,"league":"NBA"})
    assert not official_v3(v3,**{**v3opts,"final":False})
    assert not official_v3(v3,**{**v3opts,"game_id":"1022500002"})
    base={"game":{"id":123},"team":{"id":5},"player":{"id":2},"period":0}
    bdl={**base,"stats":{"advanced":{"usage_percentage":0.153}}}
    bo={**opts,"team_id":5,"player_id":2,"participant_minutes":"22:30"}
    assert abs(balldontlie_usage(bdl,**bo)["usage_pct"]-15.3)<1e-9
    assert not balldontlie_usage({**bdl,"period":1},**bo)
    assert not balldontlie_usage(bdl,**{**bo,"team_id":4})
    assert abs(balldontlie_usage({**base,"usage_percentage":.23},**{**bo,"league":"NBA"})["usage_pct"]-23)<1e-9
    s={"header":{"competitions":[{"id":"123","status":{"period":5,"type":{"completed":True}}}]},
       "boxscore":{"teams":[{"team":{"id":"5"},"statistics":[{"name":k,"displayValue":v} for k,v in [
           ("fieldGoalsMade-fieldGoalsAttempted","25-50"),("freeThrowsMade-freeThrowsAttempted","8-10"),("totalTurnovers","10")]]}],
       "players":[{"team":{"id":5},"statistics":[{"labels":["MIN","FG","FT","TO"],"athletes":[
            {"athlete":{"id":2},"didNotPlay":False,"stats":["22:30","5-10","2-2","1"]}]}]}]}}
    assert abs(espn_summary_usage(s,league="WNBA",game_id="123",game_date="2026-05-08")[0]["usage_pct"]-good["usage_pct"])<1e-9
    ss=deepcopy(s); ss["header"]["competitions"][0]["status"]["type"]["completed"]=False
    assert not espn_summary_usage(ss,league="WNBA",game_id="123",game_date="2026-05-08")

    data = deepcopy(s)
    game = data["header"]["competitions"][0]
    del game["status"]["period"]
    game["competitors"] = [
        {"id": "5", "linescores": [{"displayValue": "10"}] * 5},
        {"id": "4", "linescores": [{"displayValue": "10"}] * 5},
    ]
    out = espn_summary_usage(data, league="WNBA", game_id="123", game_date="2026-05-08")
    assert len(out) == 1 and abs(out[0]["usage_pct"] - good["usage_pct"]) < 1e-9
    game["competitors"][1]["linescores"].pop()
    assert not espn_summary_usage(data, league="WNBA", game_id="123", game_date="2026-05-08")


if __name__ == "__main__":
    test_offline_basketball_source_adapters()
    print("20 offline basketball source checks passed")
