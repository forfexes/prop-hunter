"""Offline regressions for actual settlement collector and main entrypoint."""
import unittest
from copy import deepcopy
from unittest.mock import patch
import prop_hunter_settler as settler
import prop_hunter_results_nba as nba

TIP = "2026-12-22T00:00:00Z"
PICK = {"id": 1, "player_name": "Exact Player", "league": "NBA", "sport": "NBA",
        "game_id": "book-a", "event_id": "book-a", "date": "2026-12-21", "sent_date":"2026-12-21",
        "market":"Points Under 1.5", "side":"under", "line":1.5, "type":"single",
        "raw":{"source":"kambi", "source_event_id":"book-a", "game":"Away Club @ Home Club", "commence_time":TIP}}
LOG = {"source":"espn_summary", "game_id":"401910001", "source_game_id":"401910001",
       "game_date":"2026-12-21", "league":"NBA", "player_name":"Exact Player",
       "normalized_name":"exact player", "team":"Away Club", "minutes":20, "points":0,
       "raw":{"start_time_utc":TIP, "fixture_final":True,
              "fixture_home_away":{"away":["Away Club"],"home":["Home Club"]},
              "fixture_teams":[["Home Club"],["Away Club"]],
              "athlete":{"id":"123","displayName":"Exact Player"}, "stat_map":{"PTS":"0"}}}

class FixtureTests(unittest.TestCase):
    def test_ordered_native_crosswalk_and_measured_zero(self):
        self.assertEqual(settler.find_gamelog(PICK,[LOG]),LOG)
        self.assertEqual(settler.stat_value(LOG,"points"),0)
        bad = deepcopy(LOG)
        bad["game_id"] = bad["source_game_id"] = "401910002"
        self.assertIsNone(settler.find_gamelog(PICK,[LOG,bad]))

    def test_wrong_or_missing_proof_never_grades(self):
        for key,val in [("fixture_final",False),("fixture_home_away",{}),
                       ("fixture_home_away",{"away":["Home Club"],"home":["Away Club"]}),
                       ("start_time_utc","2026-12-22T02:00:00Z"),("athlete",{"id":"0","displayName":"Exact Player"}),
                       ("athlete",{"id":"123","displayName":"Other Player"})]:
            with self.subTest(key=key,val=val):
                wrong=deepcopy(LOG)
                wrong["raw"][key]=val
                self.assertIsNone(settler.find_gamelog(PICK,[wrong]))
        wrong = deepcopy(LOG); wrong["minutes"]=0
        self.assertIsNone(settler.find_gamelog(PICK,[wrong]))
        wrong = deepcopy(LOG); wrong["game_date"]="2026-12-22"
        wrong["raw"]["start_time_utc"]="2026-12-23T00:00:00Z"
        self.assertIsNone(settler.find_gamelog(PICK,[wrong]))
        self.assertIsNone(settler.find_gamelog(dict(PICK,official_player_id="456"),[LOG]))

    def test_exact_native_and_conflicting_date(self):
        native = dict(PICK,raw={},game_id="401910001",event_id="401910001")
        self.assertEqual(settler.find_gamelog(native,[LOG]),LOG)
        self.assertIsNone(settler.find_gamelog(native,[dict(LOG,game_date="2026-12-20")]))
        same_num = dict(LOG,game_id="book-a",source_game_id="book-a",raw={"stat_map":{"PTS":"0"}})
        self.assertIsNone(settler.find_gamelog(PICK,[same_num]))

    def test_no_id_or_date_only_helper(self):
        noid = dict(PICK,game_id=None,event_id=None,raw={})
        self.assertIsNone(settler.find_gamelog(noid,[LOG]))
        with patch.dict("os.environ",{"PH_ESPN_FALLBACK":"1","PH_SETTLE_NAME_DATE_FALLBACK":"1"}):
            self.assertIsNone(settler._espn_fallback_gamelog(PICK,"points"))

    def test_actual_main_only_verified_settles(self):
        wrong_pick=deepcopy(PICK); wrong_pick["id"]=2
        wrong_pick["raw"]["game"]="Other Away @ Other Home"
        with patch.object(settler,"load_picks",return_value=[PICK,wrong_pick]), \
             patch.object(settler,"_load_relevant_gamelogs",return_value=[LOG]), \
             patch.object(settler,"_espn_fallback_gamelog",side_effect=AssertionError("legacy fallback called")), \
             patch.object(settler,"learn_aliases",return_value={}), \
             patch.object(settler,"safe_json_write"), \
             patch.object(settler,"persist_settlements") as persist:
            settler.main()
        result=persist.call_args.args[0]
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["pick_raw"]["id"],1)
        self.assertEqual((result[0]["result"],result[0]["actual_value"],result[0]["game_id"]),("win",0,"401910001"))

    def test_nba_collector_retains_observed_roles_and_final(self):
        comp={"date":TIP,"status":{"type":{"completed":True}},"competitors":[
            {"homeAway":"home","team":{"displayName":"Home Club"}},
            {"homeAway":"away","team":{"displayName":"Away Club"}}]}
        data={"header":{"competitions":[comp]},"boxscore":{"players":[
            {"team":{"displayName":"Away Club"},"statistics":[{"labels":["MIN","PTS","REB","AST"],
             "athletes":[{"athlete":{"displayName":"Exact Player","id":"123"},"stats":["20","0","1","2"]}]}]}]}}
        with patch.object(nba,"_espn_game_payload",return_value=(data,"espn_summary")):
            row=nba.espn_summary_players("401910001",["Exact Player"])[0]
        self.assertEqual(row["raw"]["fixture_home_away"],{"home":["Home Club"],"away":["Away Club"]})
        self.assertIs(row["raw"]["fixture_final"],True)
        self.assertEqual(settler.find_gamelog(PICK,[row]),row)
        data["header"]["competitions"][0]["competitors"][1]["homeAway"]="home"
        with patch.object(nba,"_espn_game_payload",return_value=(data,"espn_summary")):
            row=nba.espn_summary_players("401910001",["Exact Player"])[0]
        self.assertEqual(row["raw"]["fixture_home_away"],{})
        self.assertIsNone(settler.find_gamelog(PICK,[row]))

if __name__=="__main__": unittest.main()
