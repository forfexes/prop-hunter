import unittest
from unittest.mock import patch
from datetime import datetime, timezone

import prop_hunter_settler as settler
import prophunter_results as reporter


class ComboLegEvidenceTest(unittest.TestCase):
    def test_dec18_watson_actual_closes_only_fixture_bound_combo(self):
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026,12,19,8,25,tzinfo=timezone.utc)
        leg = {"player":"Peyton Watson","market":"Rebounds Over 3.5",
               "game":"CLE Cavaliers @ DET Pistons","event_id":"35206244",
               "commence_time":"2026-12-19T00:40:00+00:00","line":3.5}
        ticket = {"sport":"NBA","type":"kombi2","pick_type":"kombi2","date":"2026-12-18",
                  "leg_details":[leg,dict(leg, player="Unobserved Player")], "result":"pending"}
        log = {"league":"NBA","player_name":"Peyton Watson","minutes":30,"rebounds":3,
               "game_id":"401910138","game_date":"2026-12-18","source":"espn_summary",
               "raw":{"start_time_utc":"2026-12-19T00:30Z",
                      "fixture_teams":[["Detroit Pistons","Pistons","DET"],
                                       ["Cleveland Cavaliers","Cavaliers","CLE"]]}}
        out={}
        with patch.object(settler,"datetime",Clock), patch.object(reporter,"datetime",Clock), \
                patch.object(settler,"load_picks",return_value=[ticket]), \
                patch.object(settler,"_load_relevant_gamelogs",return_value=[log]), \
                patch.object(settler,"safe_json_write",side_effect=lambda p,v:out.update({p:v})), \
                patch.object(settler,"persist_settlements") as db, \
                patch.dict("os.environ",{"RUNNER_TEMP":"/unused"}):
            settler.main()
            db.assert_called_once_with([])
            self.assertEqual(len(out["/unused/prop_hunter_combo_leg_evidence.json"]),1)
            evidence = out["/unused/prop_hunter_combo_leg_evidence.json"]
            by_dedup,by_signature = reporter._index_results(evidence)
            self.assertTrue(reporter._settle_combo(ticket,by_dedup,by_signature))
            self.assertEqual(ticket["result"],"loss")
            self.assertEqual(ticket["settlement_legs"][0]["actual_value"],3)
            self.assertNotIn("actual_value",ticket["settlement_legs"][1])
            candidate = next(settler._nba_accumulator_legs([ticket]))
            self.assertIsNone(settler.find_gamelog(dict(candidate,game="CLE Cavaliers @ BOS Celtics"),[log]))
            self.assertIsNone(settler.find_gamelog(dict(candidate,commence_time="2026-12-19T02:00:00Z"),[log]))

            after = [dict(x) for x in ticket["settlement_legs"]]
            self.assertFalse(reporter._settle_combo(ticket,{},{}))
            self.assertEqual(ticket["result"],"loss")
            self.assertEqual(ticket["settlement_legs"],after)
            ticket["status"] = "loss"
            settler.main()
            self.assertEqual(len(out["/unused/prop_hunter_combo_leg_evidence.json"]),1)
            conflict = dict(evidence[0], actual_value=5)
            self.assertEqual(reporter._safe_combo_only_rows(evidence+[conflict]),[])
            self.assertEqual(len(reporter._safe_combo_only_rows(evidence+evidence)),1)
            ticket["leg_details"] = [dict(leg,game_id="401910138")]
            without_metadata = dict(log,raw={})
            with patch.object(settler,"_load_relevant_gamelogs",return_value=[without_metadata]):
                settler.main()
            self.assertEqual(out["/unused/prop_hunter_combo_leg_evidence.json"],[])

            self.assertTrue(settler._strict_fixture_matchup(
                dict(candidate,game="UTA Jazz @ BOS Celtics"),
                {"fixture_teams":[["Utah Jazz","Jazz","UTAH"],
                                  ["Boston Celtics","Celtics","BOS"]]}))
            self.assertFalse(settler._strict_fixture_matchup(
                dict(candidate,game="UTA Jazz @ DET Pistons"),
                {"fixture_teams":[["Utah Jazz","Jazz","UTAH"],
                                  ["Boston Celtics","Celtics","BOS"]]}))

            self.assertTrue(settler._strict_fixture_matchup(
                dict(candidate,game="LA Lakers @ MIN Timberwolves"),
                {"fixture_teams":[["Los Angeles Lakers","Lakers","LAL"],
                                  ["Minnesota Timberwolves","Timberwolves","MIN"]]}))
            self.assertFalse(settler._strict_fixture_matchup(
                dict(candidate,game="LA Lakers @ MIN Timberwolves"),
                {"fixture_teams":[["Los Angeles Clippers","Clippers","LAC"],
                                  ["Minnesota Timberwolves","Timberwolves","MIN"]]}))
