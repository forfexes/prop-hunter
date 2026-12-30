"""Offline regressions for actual settlement collector and main entrypoint."""
import unittest
from copy import deepcopy
from datetime import datetime, timezone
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
       "raw":{"start_time_utc":TIP, "fixture_final":True, "fixture_athlete_name_unique":True,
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

    def test_nba_exact_compound_team_alias_requires_ordered_official_labels(self):
        pick = deepcopy(PICK)
        pick["raw"]["game"] = "AC Comets @ BB Bears"
        row = deepcopy(LOG)
        row["team"] = "Alpha City Comets"
        row["raw"]["fixture_home_away"] = {
            "away": ["Alpha City Comets", "Comets", "AC"],
            "home": ["Beta Bay Bears", "Bears", "Bears", "BB"],
        }
        row["raw"]["fixture_teams"] = list(row["raw"]["fixture_home_away"].values())
        self.assertEqual(settler.find_gamelog(pick, [row]), row)
        self.assertEqual(settler.result_for_value(row["points"], 1.5, "under"), "win")
        full = deepcopy(pick)
        full["raw"]["game"] = "Alpha City Comets @ Beta Bay Bears"
        self.assertEqual(settler.find_gamelog(full, [row]), row)
        for quoted in ("BB Bears @ AC Comets", "ZZ Comets @ BB Bears",
                       "AC Comet @ BB Bears", "AC Bears @ BB Comets"):
            with self.subTest(quoted=quoted):
                wrong = deepcopy(pick)
                wrong["raw"]["game"] = quoted
                self.assertIsNone(settler.find_gamelog(wrong, [row]))
        for labels in (["Alpha City Comets", "Other", "AC"],
                       ["Alpha City Comets", "Comets", "ac"],
                       ["Alpha City Comets", "Comets", "AC", "BB"],
                       ["Comets", "AC"], ["Alpha City Comets", "AC", "Comets"]):
            with self.subTest(labels=labels):
                wrong = deepcopy(row)
                wrong["raw"]["fixture_home_away"]["away"] = labels
                self.assertIsNone(settler.find_gamelog(pick, [wrong]))
        ambiguous = deepcopy(row)
        ambiguous["raw"]["fixture_home_away"]["home"][0] = "AC Comets"
        self.assertIsNone(settler.find_gamelog(pick, [ambiguous]))
        different = deepcopy(row)
        different["raw"]["athlete"]["id"] = "456"
        self.assertIsNone(settler.find_gamelog(pick, [row, different]))
        for field, value in (("fixture_final", False),
                             ("fixture_athlete_name_unique", False),
                             ("start_time_utc", "2026-12-22T02:00:00Z")):
            wrong = deepcopy(row)
            wrong["raw"][field] = value
            self.assertIsNone(settler.find_gamelog(pick, [wrong]))
        non_nba = dict(pick, league="NFL", sport="NFL")
        self.assertIsNone(settler.find_gamelog(non_nba, [dict(row, league="NFL")]))
        self.assertIsNone(settler._ordered_fixture_match(pick, row["raw"]))

    def test_wrong_or_missing_proof_never_grades(self):
        for key,val in [("fixture_final",False),("fixture_home_away",{}),
                       ("fixture_home_away",{"away":["Home Club"],"home":["Away Club"]}),
                       ("start_time_utc","2026-12-22T02:00:00Z"),("athlete",{"id":"0","displayName":"Exact Player"}),
                       ("athlete",{"id":"123","displayName":"Other Player"})]:
            with self.subTest(key=key,val=val):
                wrong=deepcopy(LOG)
                wrong["raw"][key]=val
                self.assertIsNone(settler.find_gamelog(PICK,[wrong]))
        wrong = deepcopy(LOG); wrong["raw"]["fixture_athlete_name_unique"]=False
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

    def test_outer_bookmaker_namespace_and_event_only_do_not_bind(self):
        incomplete = dict(LOG,game_id="book-a",source_game_id="book-a",raw={"stat_map":{"PTS":"0"}})
        for fields in ({"bookmaker":"bovada"},{"book":"bovada"},{"source":"kambi"},
                       {"features":{"bookmaker":"draftkings"}},{"source_event_id":"book-a"}):
            with self.subTest(fields=fields):
                pick=dict(PICK,raw={},**fields)
                self.assertIsNone(settler.find_gamelog(pick,[incomplete]))
        event_only=dict(PICK,raw={},game_id=None)
        self.assertIsNone(settler.find_gamelog(event_only,[incomplete]))
        self.assertEqual(settler.find_gamelog(dict(event_only,source="espn_summary"),[incomplete]),incomplete)

    def test_same_name_conflicting_athlete_even_when_other_row_invalid(self):
        other = deepcopy(LOG)
        other["raw"]["athlete"]["id"]="999"
        other["raw"]["fixture_final"]=False
        other["raw"]["stat_map"]={}
        self.assertIsNone(settler.find_gamelog(PICK,[LOG,other]))
        other["raw"]["athlete"].pop("id")
        self.assertIsNone(settler.find_gamelog(PICK,[LOG,other]))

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
            {"homeAway":"home","team":{"displayName":"Home Club","id":"2"}},
            {"homeAway":"away","team":{"displayName":"Away Club","id":"1"}}]}
        data={"header":{"id":"401910001","competitions":[comp]},"boxscore":{"players":[
            {"team":{"displayName":"Away Club","id":"1"},"statistics":[{"labels":["MIN","PTS","REB","AST"],
             "athletes":[{"athlete":{"displayName":"Exact Player","id":"123"},"stats":["20","0","1","2"]}]}]}]}}
        with patch.object(nba,"_espn_game_payload",return_value=(data,"espn_summary")):
            row=nba.espn_summary_players("401910001",["Exact Player"])[0]
        self.assertEqual(row["raw"]["fixture_home_away"],{"home":["Home Club"],"away":["Away Club"]})
        self.assertIs(row["raw"]["fixture_final"],True)
        self.assertIs(row["raw"]["fixture_athlete_name_unique"],True)
        self.assertEqual(settler.find_gamelog(PICK,[row]),row)
        stat_group=data["boxscore"]["players"][0]["statistics"][0]
        stat_group["athletes"].append({"athlete":{"displayName":"Exact Player","id":"456"},"didNotPlay":True})
        with patch.object(nba,"_espn_game_payload",return_value=(data,"espn_summary")):
            self.assertEqual(nba.espn_summary_players("401910001",["Exact Player"]),[])
        stat_group["athletes"].pop()
        data["header"]["competitions"][0]["competitors"][1]["homeAway"]="home"
        with patch.object(nba,"_espn_game_payload",return_value=(data,"espn_summary")):
            self.assertEqual(nba.espn_summary_players("401910001",["Exact Player"]),[])

    def test_recovery_prioritizes_actual_us_day_and_keeps_older_slot(self):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026,12,25,tzinfo=timezone.utc)
        exact=[dict(PICK, player_name=f"Player {i}", raw=dict(PICK["raw"]))
               for i in range(4)]
        old=[dict(PICK,player_name="Old Player",date="2026-11-16",sent_date="2026-11-16",
                  raw={"game":"Away Club @ Home Club"})]
        calls=[]
        def board(day):
            calls.append(day)
            return []
        with patch.object(nba,"datetime",Clock), patch.object(nba,"espn_scoreboard",side_effect=board):
            self.assertEqual(nba.espn_pending_logs(exact+old),[])
        self.assertEqual(calls[0],"20261221")
        self.assertNotIn("20261222",calls)
        self.assertTrue(any(day.startswith("202611") for day in calls))
        self.assertLessEqual(len(calls),5)
        self.assertEqual(len(calls),len(set(calls)))

    def test_recovery_main_requires_native_final_athlete_and_minutes(self):
        eid="401910001"
        comp={"id":eid,"date":TIP,"status":{"type":{"completed":True,"state":"post"}},"competitors":[
            {"homeAway":"home","team":{"displayName":"Home Club","id":"2"}},
            {"homeAway":"away","team":{"displayName":"Away Club","id":"1"}}]}
        good={"header":{"id":eid,"competitions":[comp]},"boxscore":{"players":[
            {"team":{"displayName":"Away Club","id":"1"},"statistics":[{"labels":["MIN","PTS","REB","AST"],
             "athletes":[{"athlete":{"displayName":"Exact Player","id":"123"},"stats":["20","0","1","2"]}]}]}]}}
        board={"id":eid,"date":TIP,"status":{"type":{"completed":True,"state":"post"}},
               "competitions":[comp]}
        bad=[deepcopy(good) for _ in range(10)]
        bad[0]["header"]["id"]="401910002"
        bad[1]["header"]["competitions"][0]["status"]["type"]["completed"]=False
        bad[2]["boxscore"]["players"][0]["statistics"][0]["athletes"][0]["athlete"]["id"]="0"
        bad[3]["boxscore"]["players"][0]["statistics"][0]["athletes"][0]["stats"][0]="0"
        bad[4]["header"]["competitions"][0]["date"]="2026-12-22T02:00Z"
        bad[5]["boxscore"]["players"][0]["statistics"][0]["athletes"][0]["stats"][0]=True
        duplicate=deepcopy(bad[6]["boxscore"]["players"][0]["statistics"][0]["athletes"][0])
        duplicate["stats"][1]="8"
        bad[6]["boxscore"]["players"][0]["statistics"][0]["athletes"].append(duplicate)
        bad[7]["header"]["competitions"][0]["competitors"][0]["homeAway"]="away"
        bad[7]["header"]["competitions"][0]["competitors"][1]["homeAway"]="home"
        bad[8]["header"]["competitions"][0]["competitors"][0]["team"]["displayName"]="Other Club"
        bad[9]["boxscore"]["players"][0]["team"]["id"]="2"
        for data in bad+[good]:
            with patch.object(nba,"pending_picks",return_value=[PICK]), \
                 patch.object(nba,"espn_scoreboard",side_effect=lambda day:[board] if day=="20261221" else []), \
                 patch.object(nba,"_espn_game_payload",return_value=(data,"espn_summary")), \
                 patch.object(nba,"safe_json_write"), patch.object(nba,"upsert_rows") as write, \
                 patch.dict("os.environ",{"PH_NBA_API_RESULTS_ENABLED":"0"}):
                nba.main()
            if data is good:
                rows=write.call_args.args[1]
                self.assertEqual(len(rows),1)
                self.assertEqual((rows[0]["game_id"],rows[0]["points"],rows[0]["minutes"]),(eid,0,20))
            else:
                write.assert_not_called()

    def test_conflicting_scoreboard_id_poisoned_in_both_orders(self):
        eid="401910001"
        roles=[{"homeAway":"away","team":{"id":"1","displayName":"Away Club"}},
               {"homeAway":"home","team":{"id":"2","displayName":"Home Club"}}]
        ev={"id":eid,"date":TIP,"status":{"type":{"completed":True,"state":"post"}},
            "competitions":[{"id":eid,"competitors":roles}]}
        invalid=[deepcopy(ev) for _ in range(7)]
        invalid[0]["date"]="2026-12-22T00:05Z"
        invalid[1]["status"]["type"]["completed"]=False
        invalid[2]["competitions"][0]["competitors"][0]["homeAway"]="home"
        invalid[3]["competitions"][0]["competitors"][0]["team"]["id"]="3"
        invalid[4]["date"]="2026-12-23T00:00Z" # incorrect board day
        invalid[5]["competitions"][0]["status"]={"type":{"completed":False}}
        invalid[6]["competitions"][0]["date"]="2026-12-22T00:10Z"
        for bad in invalid:
            for events in ([ev,bad],[bad,ev]):
                with patch.object(nba,"espn_scoreboard",side_effect=lambda day:events if day=="20261221" else []), \
                     patch.object(nba,"espn_summary_players") as summary:
                    self.assertEqual(nba.espn_pending_logs([PICK]),[])
                summary.assert_not_called()

    def test_reviewed_nhl_points_uses_exact_native_log_only(self):
        event, gid = "1028410739", "2026020587"
        key = "trevor zegras|points under 1|1|under"
        day = "2026-12-21"
        start = "2026-12-22T00:00:00+00:00"
        market = "points Under 1"
        game = "Columbus Blue Jackets @ Philadelphia Flyers"
        shared = dict(source="kambi", bookmaker="kambi_ub", source_event_id=event, commence_time=start)
        pick = dict(id=2442, _source_table="prop_hunter_picks", _source_tables=["prop_hunter_picks"],
                    pick_type="single", player="Trevor Zegras", player_name="Trevor Zegras",
                    sport="NHL", league="NHL", sent_date=day, date=day, result="pending", status="pending",
                    pick_key=key, dedup_key=key, game_id=event, source_game_id=event, event_id=event,
                    market=market, selection=market, prop_type=market, market_key=market,
                    line=1, prop_line=1, side="under", direction="under", stake=1, odds=1.92, odds_decimal=1.92,
                    source="kambi", book="kambi_ub", bookmaker="kambi_ub", raw=dict(shared, game=game),
                    features=dict(shared, odds_observed=True, away_team="Columbus Blue Jackets",
                                  home_team="Philadelphia Flyers"))
        url = f"https://api-web.nhle.com/v1/gamecenter/{gid}/boxscore"
        receipt = dict(source=url, game_id=gid, player_id="8481533", game_date=day,
                       toi="16:22", team="PHI", opponent="CBJ")
        log = dict(source="nhl_official_api", league="NHL", player_name="Trevor Zegras",
                   game_id=gid, source_game_id=gid, game_date=day, team="PHI", opponent="CBJ",
                   hockey_points=1, goals=0, assists_hockey=1, toi="16:22",
                   raw=dict(gameId=int(gid), gameDate=day, source_player_id="8481533",
                            teamAbbrev="PHI", opponentAbbrev="CBJ", homeRoadFlag="H", toi="16:22",
                            points=1, assists=1, goals=0, nhl_boxscore_blocks=receipt))
        with patch.object(settler, "_pick_ready_for_settlement", return_value=True):
            found = settler.find_gamelog(pick,[log])
            self.assertEqual(found["reviewed_final_boxscore"], url)
            actual = settler.stat_value(found, settler.detect_stat(market))
            self.assertEqual(settler.result_for_value(actual, settler.line_of_pick(pick),
                                                      settler.side_of_pick(pick)), "push")
            for changes in (dict(id=2443), dict(pick_type="ladder"), dict(quality_invalidated=True),
                            dict(_source_tables=["prop_picks"]),dict(line=True),dict(line=0.5),
                            dict(official_player_id="8470000"),dict(event_id="other"),
                            dict(raw=dict(pick["raw"], game="Philadelphia Flyers @ Columbus Blue Jackets")),
                            dict(features=dict(pick["features"], commence_time=None))):
                self.assertIsNone(settler.find_gamelog(dict(pick,**changes),[log]),changes)
            for changes in (dict(source="other"),dict(hockey_points=True),dict(hockey_points=2),
                            dict(raw=dict(log["raw"], goals=1)),dict(raw=dict(log["raw"], fixture_final=False)),
                            dict(raw=dict(log["raw"], source_player_id="8481500")),
                            dict(raw=dict(log["raw"], nhl_boxscore_blocks=dict(receipt,player_id="other")))):
                self.assertIsNone(settler.find_gamelog(pick,[dict(log,**changes)]),changes)
            self.assertIsNone(settler.find_gamelog(pick,[log,deepcopy(log)]))
        with patch.object(settler, "_pick_ready_for_settlement", return_value=False):
            self.assertIsNone(settler.find_gamelog(pick,[log]))

    def test_existing_reviewed_lyles_crosswalk_only(self):
        pick={"player":"Trey Lyles","sport":"NBA","game":"Los Angeles Lakers @ Minnesota Timberwolves",
              "market":"points","side":"under","line":9.5,"commence_time":"2026-12-17T02:30:00Z"}
        ev={"id":"401910129","date":"2026-12-17T02:47:00Z","status":{"type":{"completed":True}},
             "competitions":[{"competitors":[
                 {"homeAway":"away","team":{"displayName":"Los Angeles Lakers","id":"13"}},
                 {"homeAway":"home","team":{"displayName":"Minnesota Timberwolves","id":"16"}}]}]}
        self.assertTrue(nba._event_matches(ev,pick))
        for changed in (dict(pick,player="Other Player"),dict(pick,line=13.5),dict(pick,side="over")):
            self.assertFalse(nba._event_matches(ev,changed))
        self.assertFalse(nba._event_matches(dict(ev,id="401910130"),pick))

if __name__=="__main__": unittest.main()
