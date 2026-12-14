from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from prop_hunter_retrosheet_pa import audit


class RetrosheetPA(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Path(tmp.name) / "input.zip"
        self.games = [dict(game_id="123", retro_id="NYA202609011", date="2026-09-01",
                           away="BOS", home="NYY", away_runs=2, home_runs=3)]
        self.players = [dict(player_id="456", retro_id="match001"),
                        dict(player_id="789", retro_id="match002")]
        self.target = dict(id=1, game_id="123", date="2026-09-01", player_id="456", team="BOS", pa=None)
        with ZipFile(self.archive, "w") as z:
            z.writestr("2026gameinfo.csv", "gid,date,visteam,hometeam,vruns,hruns,gametype,box,season\n"
                       "NYA202609011,20260901,BOS,NYA,2,3,regular,y,2026\n"
                       "NYA202609012,20260901,BOS,NYA,0,4,regular,y,2026\n")
            z.writestr("2026batting.csv", "gid,id,team,date,stattype,b_pa\n"
                       "NYA202609011,match001,BOS,20260901,value,3\n"
                       "NYA202609011,match002,BOS,20260901,value,0\n"
                       "NYA202609011,match001,BOS,20260901,start,9\n"
                       "NYA202609012,match001,BOS,20260901,value,5\n")

    def run_audit(self, *rows):
        return audit(self.archive, 2026, self.games, self.players, list(rows))

    def test_correct_doubleheader_game_and_stattype(self):
        r = self.run_audit(self.target)
        self.assertEqual(r["eligible"][0]["pa"], 3)
        self.assertIn("Retrosheet", r["attribution"])

    def test_explicit_zero_never_eligible(self):
        r = self.run_audit(dict(self.target, player_id="789"))
        self.assertEqual(r["counts"], {"no_plate_appearance": 1})
        self.assertEqual(r["eligible"], [])

    def test_never_overwrite_or_pad(self):
        self.assertEqual(self.run_audit(dict(self.target, pa=7))["counts"], {"existing_pa": 1})
        self.assertEqual(self.run_audit(dict(self.target, player_id="777"))["counts"], {"unmapped_identity": 1})

    def test_wrong_score_rejected(self):
        self.games[0]["home_runs"] = 4
        self.assertEqual(self.run_audit(self.target)["counts"], {"fixture_mismatch": 1})

    def test_no_wrong_team_or_date(self):
        for row in (dict(self.target, team="ATL"), dict(self.target, date="2026-09-02")):
            self.assertEqual(self.run_audit(row)["counts"], {"fixture_mismatch": 1})

    def test_duplicate_play_key_excluded(self):
        self.assertEqual(self.run_audit(self.target, dict(self.target, id=99))["counts"],
                         {"duplicate_target": 2})

    def test_ambiguous_player_mapping_rejected(self):
        self.players.append(dict(player_id="555", retro_id="match001"))
        with self.assertRaisesRegex(ValueError, "non-unique"):
            self.run_audit(self.target)

    def test_current_division_series_label_is_eligible(self):
        with ZipFile(self.archive) as z:
            gameinfo = z.read("2026gameinfo.csv").replace(b",regular,", b",divisionseries,")
            batting = z.read("2026batting.csv")
        with ZipFile(self.archive, "w") as z:
            z.writestr("2026gameinfo.csv", gameinfo)
            z.writestr("2026batting.csv", batting)
        self.assertEqual(self.run_audit(self.target)["eligible"][0]["pa"], 3)

    def test_missing_appearance_requires_verified_game_and_positive_pa(self):
        r = audit(self.archive, 2026, self.games, self.players, [], find_missing_appearances=True)
        self.assertEqual([(v["game_id"], v["player_id"], v["pa"]) for v in r["missing_appearances"]],
                         [("123", "456", 3)])
        self.assertEqual(r["counts"], {"missing_appearances": 1})

    def test_missing_appearance_never_duplicates_existing_other_source(self):
        r = audit(self.archive, 2026, self.games, self.players, [dict(self.target, team="ATL")],
                  find_missing_appearances=True)
        self.assertEqual(r["missing_appearances"], [])

    def test_missing_appearance_rejects_fixture_mismatch(self):
        self.games[0]["home_runs"] = 4
        r = audit(self.archive, 2026, self.games, self.players, [], find_missing_appearances=True)
        self.assertEqual(r["missing_appearances"], [])
