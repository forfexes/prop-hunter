import copy
import json
import subprocess
import sys
import unittest
from prop_hunter_nhl_stat_preview import preview

class NHLTest(unittest.TestCase):
    def setUp(self):
        self.data = {
            "boxscores": [{"id": 2026020515, "gameDate":"2026-12-12", "gameState":"OFF",
                "homeTeam":{"abbrev":"CBJ"}, "awayTeam":{"abbrev":"MTL"},
                "playerByGameStats":{"homeTeam":{"forwards":[],"defense":[],"goalies":[]},"awayTeam":{"defense":[],"goalies":[],"forwards":[
                   {"playerId":8471234, "toi":"12:50", "blockedShots":0}]}}}],
            "game_logs": [[8471234, {"gameLog":[{"gameId":2026020515,"gameDate":"2026-12-12",
               "teamAbbrev":"MTL","toi":"12:50","powerPlayPoints":2}]}]],
            "rows":[{"league":"NHL","source":"nhl_official_api","game_id":"2026020515","game_date":"2026-12-12",
               "team":"MTL","raw":{"source_player_id":"8471234","gameId":2026020515,"gameDate":"2026-12-12","teamAbbrev":"MTL","toi":"12:50"},"id":77}]}

    def test_cli_actual_output(self):
        p = subprocess.run([sys.executable,"prop_hunter_nhl_stat_preview.py","--authorised-source"],
            input=json.dumps(self.data), text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(p.stdout), [{"id":77,"blocked_shots":0,"power_play_points":2}])

    def test_requires_final_evidence_even_for_log(self):
        self.data["boxscores"][0]["gameState"] = "LIVE"
        self.assertEqual(preview(self.data,authorised=True),[])

    def test_duplicate_box_is_ambiguous(self):
        self.data["boxscores"].append(copy.deepcopy(self.data["boxscores"][0]))
        self.assertEqual(preview(self.data,authorised=True),[])

    def test_require_matching_team_and_player(self):
        self.data["rows"][0]["player_id"] = 8471235
        self.assertEqual(preview(self.data,authorised=True),[])

    def test_missing_not_zero_and_no_override(self):
        del self.data["boxscores"][0]["playerByGameStats"]["awayTeam"]["forwards"][0]["blockedShots"]
        self.data["rows"][0]["power_play_points"] = 1
        self.assertEqual(preview(self.data,authorised=True),[])

    def test_native_aliases_all_must_agree(self):
        for bad in (None, "", False, "123", "0847123", 8471234.0, "8471235", "847１２３４"):
            with self.subTest(bad=bad):
                data = copy.deepcopy(self.data)
                data["rows"][0]["raw"]["playerId"] = bad
                self.assertEqual(preview(data, authorised=True), [])
        self.data["rows"][0]["raw"]["playerId"] = 8471234
        self.data["rows"][0]["player_id"] = "8471234"
        self.assertEqual(preview(self.data, authorised=True), [{"id":77,"blocked_shots":0,"power_play_points":2}])

    def test_raw_receipt_and_positive_source_toi(self):
        for field, value in (("gameId", 2026020516), ("gameDate", "2026-12-13"), ("teamAbbrev", "CBJ"), ("toi", "00:00")):
            with self.subTest(field=field):
                data = copy.deepcopy(self.data)
                data["rows"][0]["raw"][field] = value
                self.assertEqual(preview(data, authorised=True), [])
        for value in ("0:00", "12:5", "12:60", "１２:50", 1250, None):
            with self.subTest(toi=value):
                data = copy.deepcopy(self.data)
                data["boxscores"][0]["playerByGameStats"]["awayTeam"]["forwards"][0]["toi"] = value
                data["game_logs"][0][1]["gameLog"][0]["toi"] = value
                self.assertEqual(preview(data, authorised=True), [])

    def receipt(self, metric, value):
        return {"source":"https://api-web.nhle.com/v1/gamecenter/2026020515/boxscore",
                "game_id":"2026020515", "game_date":"2026-12-12",
                "player_id":"8471234","team":"MTL","opponent":"CBJ","toi":"12:50",metric:value}

    def test_retained_raw_scalar_conflicts_are_field_local(self):
        for key, field, matching, surviving in (
                ("blockedShots","blocked_shots",0,{"power_play_points":2}),
                ("blocked_shots","blocked_shots",0,{"power_play_points":2}),
                ("blocks","blocked_shots",0,{"power_play_points":2}),
                ("powerPlayPoints","power_play_points",2,{"blocked_shots":0}),
                ("power_play_points","power_play_points",2,{"blocked_shots":0}),
                ("ppp","power_play_points",2,{"blocked_shots":0})):
            for bad in (matching+1, True, -1, str(matching), float(matching), {}, []):
                with self.subTest(key=key,bad=bad):
                    data=copy.deepcopy(self.data); data["rows"][0]["raw"][key]=bad
                    self.assertEqual(preview(data,authorised=True),[{"id":77,**surviving}])
            for good in (matching,None):
                data=copy.deepcopy(self.data); data["rows"][0]["raw"][key]=good
                self.assertEqual(preview(data,authorised=True),[{"id":77,"blocked_shots":0,"power_play_points":2}])

    def test_retained_nested_receipt_conflicts_are_field_local(self):
        for key, field, observed, surviving in (
                ("nhl_boxscore_blocks","blocked_shots",0,{"power_play_points":2}),
                ("nhl_boxscore_ppp","power_play_points",2,{"blocked_shots":0})):
            for bad in (None, {}, True, self.receipt(field,observed+1),
                        self.receipt(field,-1), self.receipt(field,True),
                        self.receipt(field,str(observed)),
                        dict(self.receipt(field,observed),player_id="8471235"),
                        dict(self.receipt(field,observed),game_id="2026020516"),
                        dict(self.receipt(field,observed),game_date="2026-12-13"),
                        dict(self.receipt(field,observed),team="CBJ"),
                        dict(self.receipt(field,observed),opponent="TOR"),
                        dict(self.receipt(field,observed),toi="00:00"),
                        dict(self.receipt(field,observed),source="unknown")):
                with self.subTest(key=key,bad=bad):
                    data=copy.deepcopy(self.data); data["rows"][0]["raw"][key]=bad
                    self.assertEqual(preview(data,authorised=True),[{"id":77,**surviving}])
            self.data["rows"][0]["raw"][key]=self.receipt(field,observed)
            self.assertEqual(preview(self.data,authorised=True),[{"id":77,"blocked_shots":0,"power_play_points":2}])

    def test_all_retained_equivalent_observations_must_agree(self):
        raw=self.data["rows"][0]["raw"]
        raw["blockedShots"]=0
        raw["blocked_shots"]=1
        raw["nhl_boxscore_blocks"]=self.receipt("blocked_shots",0)
        self.assertEqual(preview(self.data,authorised=True),[{"id":77,"power_play_points":2}])
        raw["blocked_shots"]=0
        raw["powerPlayPoints"]=1
        raw["nhl_boxscore_ppp"]=self.receipt("power_play_points",2)
        self.assertEqual(preview(self.data,authorised=True),[{"id":77,"blocked_shots":0}])


    def test_wrong_source_not_a_native_target(self):
        self.data["rows"][0]["source"] = "espn"
        self.assertEqual(preview(self.data, authorised=True), [])

    def test_full_roster_identity_collisions(self):
        for side,group in (("homeTeam","forwards"),("awayTeam","goalies"),("awayTeam","defense")):
            with self.subTest(side=side,group=group):
                d=copy.deepcopy(self.data)
                d["boxscores"][0]["playerByGameStats"][side][group].append(
                    {"playerId":8471234,"toi":"00:00"})
                self.assertEqual(preview(d,authorised=True), [])
        del self.data["boxscores"][0]["playerByGameStats"]["homeTeam"]["goalies"]
        self.assertEqual(preview(self.data,authorised=True), [])

    def test_target_raw_or_row_toi_mismatch(self):
        for location in ("row","raw"):
            d=copy.deepcopy(self.data)
            row=d["rows"][0]
            (row if location=="row" else row["raw"])["toi"]="12:51"
            self.assertEqual(preview(d,authorised=True), [])

    def test_log_toi_conflict_is_ppp_only(self):
        self.data["game_logs"][0][1]["gameLog"][0]["toi"]="12:51"
        self.assertEqual(preview(self.data,authorised=True), [{"id":77,"blocked_shots":0}])

    def test_ppp_cannot_exceed_observed_points(self):
        for location in ("row","raw"):
            d=copy.deepcopy(self.data)
            row=d["rows"][0]
            if location=="row":
                row["hockey_points"]=1
            else:
                row["raw"]["points"]=1
            self.assertEqual(preview(d,authorised=True), [{"id":77,"blocked_shots":0}])

    def test_fresh_log_points_bound_field_local(self):
        for bad in (0, 1, True, -1, "2", 2.0):
            with self.subTest(points=bad):
                d=copy.deepcopy(self.data)
                d["game_logs"][0][1]["gameLog"][0]["points"]=bad
                self.assertEqual(preview(d,authorised=True), [{"id":77,"blocked_shots":0}])
        for good in (2, 3, None):
            with self.subTest(points=good):
                d=copy.deepcopy(self.data)
                d["game_logs"][0][1]["gameLog"][0]["points"]=good
                self.assertEqual(preview(d,authorised=True), [{"id":77,"blocked_shots":0,"power_play_points":2}])

    def test_receipt_toi_mismatch_field_local(self):
        self.data["rows"][0]["raw"]["nhl_boxscore_blocks"]=dict(self.receipt("blocked_shots",0),toi="12:51")
        self.assertEqual(preview(self.data,authorised=True), [{"id":77,"power_play_points":2}])

    def test_requires_rights(self):
        with self.assertRaises(PermissionError): preview(self.data)

if __name__ == "__main__":
    unittest.main()
