#!/usr/bin/env python3
from prop_hunter_backfill_swiss_nl import (
    _display_name,_minutes,_skater_rows,_goalie_rows,schedule_game_ids,
    GAME_META,KEEP
)

assert 30<=KEEP<=40
assert _display_name("Geering Patrick")=="Patrick Geering"
assert _display_name("von Rohr Manuel")=="Manuel von Rohr"
assert _minutes("13:50")>13.8

class _FakeResponse:
    def __init__(self,text,status=200,ctype="text/csv"):
        self.content=text.encode("utf-8")
        self.text=text
        self.status_code=status
        self.headers={"content-type":ctype}
    def raise_for_status(self):
        return None

class _FakeSession:
    def get(self,url,params=None,headers=None,timeout=None):
        season=str((params or {}).get("season") or "")
        if season=="2027":
            return _FakeResponse(
                "Tag;Datum;Zeit;Home;Away;Resultat;Drittel;OT/SO;Status;Versch.;Stadion;Zus.;TV/Online;Id;Liga;Region;Phase\n"
                "Di;29.09.2026;19:45;ZSC Lions;EHC Biel-Bienne;4:2;;;Ende;False;;;;20271105000049;NL;CH;Regular Season\n"
                "Sa;31.10.2099;19:45;A;B;;;;Wie geplant;False;;;;20991105000001;NL;CH;Regular Season\n"
            )
        return _FakeResponse(
            "Tag;Datum;Zeit;Home;Away;Resultat;Drittel;OT/SO;Status;Versch.;Stadion;Zus.;TV/Online;Id;Liga;Region;Phase\n"
            "Sa;28.03.2026;20:00;SC Bern;EV Zug;3:1;;;Ende;False;;;;20261105000310;NL;CH;Playoffs\n"
            "Fr;08.08.2025;18:00;Test;Test;1:0;;;Ende;False;;;;20266105000001;NL;CH;---\n"
        )

ids=schedule_game_ids(_FakeSession())
assert "20271105000049" in ids and "20261105000310" in ids, ids
assert "20991105000001" not in ids and "20266105000001" not in ids, ids
assert GAME_META["20271105000049"]["home"]=="ZSC Lions"

sk=[{"No":"4","Spieler":"Geering Patrick","Pos":"Verteidiger","G":"1","A":"2","PTS":"3","PIM Total":"0","+/-":"2","SOG":"4","SHM Total":"1","SHP Total":"0","BkS":"2","FOW Total":"0","FOL Total":"0","FO%":"0.00","TOI Total":"13:50","TOI PP":"00:10","TOI PK":"01:18"}]
r=_skater_rows(sk,"20271105000049","2026-09-29","gamePlayerStatsHome")[0]
assert r["player_name"]=="Patrick Geering" and r["goals"]==1 and r["assists_hockey"]==2
assert r["shots_on_goal"]==4 and r["blocked_shots"]==2
assert r["team"]=="ZSC Lions" and r["opponent"]=="EHC Biel-Bienne"

g=[{"No":"30","Spieler":"Hrubec Simon","GA":"3","SVS":"25","SA":"28","SVS%":"89.29","MIP":"60:00","GAA":"3","PIM":"0"}]
gr=_goalie_rows(g,"20271105000049","2026-09-29","gameGoalieStatsHome")[0]
assert gr["player_name"]=="Simon Hrubec" and gr["goalie_saves"]==25 and gr["minutes"]==60
assert gr["team"]=="ZSC Lions"
print("SWISS NL BACKFILL TEST PASSED")

from unittest.mock import patch
import prop_hunter_backfill_swiss_nl as swiss
import prop_hunter_hockey_incremental as helper
missing=dict(sk[0],G="",A=None,PTS="-",SOG="",BkS="bad")
unknown=_skater_rows([missing],"20271105000049","2026-09-29","gamePlayerStatsHome")[0]
assert all(unknown[k] is None for k in ("goals","assists_hockey","hockey_points","shots_on_goal","blocked_shots"))
assert _goalie_rows([dict(g[0],SVS="0")],"20271105000049","2026-09-29","gameGoalieStatsHome")[0]["goalie_saves"]==0
assert not _goalie_rows([dict(g[0],MIP="00:00")],"20271105000049","2026-09-29","gameGoalieStatsHome")
assert list(helper.new_candidates([r],[r]))==[]
assert list(helper.new_candidates([r,r],[]))==[]
with patch.object(swiss,"history_rows",side_effect=RuntimeError("57014")), patch.object(swiss,"_session") as session:
    try: swiss.main()
    except RuntimeError: pass
    else: raise AssertionError("failed read must abort")
    session.assert_not_called()
with patch.dict(swiss.os.environ,{"PH_SWISS_NL_FULL_BACKFILL":"0"}), patch.object(swiss,"history_rows",return_value=[r]) as read, patch.object(swiss,"_session"), patch.object(swiss,"schedule_game_ids",return_value=["20271105000049"]) as schedule, patch.object(swiss,"fetch_game",return_value=[r]), patch.object(swiss,"persist") as write:
    assert swiss.main()==0 and read.call_args.args[1] and schedule.call_args.kwargs["cutoff"]
    write.assert_not_called()
with patch.dict(swiss.os.environ,{"PH_SWISS_NL_FULL_BACKFILL":"1"}), patch.object(swiss,"history_rows",return_value=[dict(r,game_id=str(i)) for i in range(KEEP)]), patch.object(swiss,"_session"), patch.object(swiss,"schedule_game_ids",return_value=["20271105000049"]), patch.object(swiss,"fetch_game",return_value=[r]), patch.object(swiss,"persist") as write:
    assert swiss.main()==0
    write.assert_not_called()
print("SWISS NL STRICT BOUNDED IMPORT TEST PASSED")

assert len(list(helper.new_candidates([r],[])))==1
assert list(helper.new_candidates([dict(r,raw=dict(r["raw"],fixture=dict(r["raw"]["fixture"],date="2026-09-30")))],[]))==[]
