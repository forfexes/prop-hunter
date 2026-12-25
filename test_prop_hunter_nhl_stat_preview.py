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
                "playerByGameStats":{"awayTeam":{"forwards":[
                   {"playerId":8471234, "toi":"12:50", "blockedShots":0}]}}}],
            "game_logs": [[8471234, {"gameLog":[{"gameId":2026020515,"gameDate":"2026-12-12",
               "teamAbbrev":"MTL","toi":"12:50","powerPlayPoints":2}]}]],
            "rows":[{"league":"NHL","game_id":"2026020515","game_date":"2026-12-12",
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

    def test_requires_rights(self):
        with self.assertRaises(PermissionError): preview(self.data)

if __name__ == "__main__":
    unittest.main()
