from io import BytesIO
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

    def test_duplicate_target_across_sides_is_rejected(self):
        self.assertEqual(self.run_audit(self.target, dict(self.target, id=99, team="NYY"))["counts"],
                         {"duplicate_target": 2})

    def test_pa_official_alternate_or_two_teams_not_proven(self):
        with ZipFile(self.archive) as z:
            gameinfo = z.read("2026gameinfo.csv")
            batting = z.read("2026batting.csv")
        for extra in (b"NYA202609011,match001,BOS,20260901,official,2\n",
                      b"NYA202609011,match001,NYA,20260901,value,3\n"):
            with ZipFile(self.archive, "w") as z:
                z.writestr("2026gameinfo.csv", gameinfo)
                z.writestr("2026batting.csv", batting + extra)
            self.assertEqual(self.run_audit(self.target)["counts"], {"unproven_pa": 1})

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

class RetrosheetBattingEvidence(TestCase):
    def setUp(self):
        self.games = [
            dict(game_id="123", retro_id="NYA202609011", date="2026-09-01",
                 away="BOS", home="NYY", away_runs=2, home_runs=3),
            dict(game_id="124", retro_id="NYA202609012", date="2026-09-01",
                 away="BOS", home="NYY", away_runs=1, home_runs=4),
        ]
        self.players = [dict(player_id="456", retro_id="match001"),
                        dict(player_id="789", retro_id="match002"),
                        dict(player_id="790", retro_id="match003")]
        self.g = ["NYA202609011,20260901,1,BOS,NYA,2,3,NYA,BOS,,20260902,regular,y,2026",
                  "NYA202609012,20260901,2,BOS,NYA,1,4,NYA,BOS,,,regular,y,2026"]
        # G1 batter 1: walk-only appearance, zero AB/H/HR/RBI.
        # G1 batter 2: pinch runner, no plate appearance; zero PA is not a batting loss.
        # G2 batter 1: home run, double (6 total bases).
        self.b = [
            "NYA202609011,match001,BOS,NYA,v,20260901,1,value,regular,y,1,0,0,0,0,0,0,0,1,0,0",
            "NYA202609011,match002,BOS,NYA,v,20260901,1,value,regular,y,0,0,0,0,0,0,0,1,0,0,1",
            "NYA202609012,match001,BOS,NYA,v,20260901,2,value,regular,y,4,4,2,1,0,1,2,1,0,1,0",
        ]
        self.t = [
            "NYA202609011,BOS,NYA,v,20260901,1,value,regular,y,35,31,8,2,1,1,2,2,3,5,1",
            "NYA202609012,BOS,NYA,v,20260901,2,value,regular,y,35,31,8,2,1,1,2,2,3,5,1",
        ]

    def report(self):
        metrics = "b_pa,b_ab,b_h,b_d,b_t,b_hr,b_rbi,b_r,b_w,b_k,b_sb"
        archive = BytesIO()
        with ZipFile(archive, "w") as z:
            z.writestr("2026gameinfo.csv",
                       "gid,date,number,visteam,hometeam,vruns,hruns,wteam,lteam,forfeit,suspend,gametype,box,season\n"
                       + "\n".join(self.g) + "\n")
            z.writestr("2026batting.csv",
                       "gid,id,team,opp,vishome,date,number,stattype,gametype,box," + metrics + "\n"
                       + "\n".join(self.b) + "\n")
            z.writestr("2026teamstats.csv",
                       "gid,team,opp,vishome,date,number,stattype,gametype,box," + metrics + "\n"
                       + "\n".join(self.t) + "\n")
        return audit(archive, 2026, self.games, self.players, [], batting_metrics=True)

    def test_walk_only_and_measured_zero_not_dnp(self):
        r = self.report()
        a, b = r["batting_observations"]
        self.assertEqual((a["pa"], a["at_bats"], a["walks_batter"], a["hits"], a["home_runs"], a["rbi"]),
                         (1, 0, 1, 0, 0, 0))
        self.assertEqual((a["date"], a["completed_date"], a["number"]), ("2026-09-01", "2026-09-02", 1))
        self.assertEqual((b["game_id"], b["number"], b["hits"], b["home_runs"], b["total_bases"], b["rbi"]),
                         ("124", 2, 2, 1, 6, 2))
        self.assertEqual([(v["player_id"], v["pa"]) for v in r["no_plate_appearance"]], [("789", 0)])
        self.assertEqual(r["requested_players_without_observation"], ["789", "790"])

    def test_ambiguous_official_or_bound_rejects(self):
        for kind in ("official", "lower", "upper"):
            original = list(self.b)
            self.b.append(self.b[0].replace(",value,", "," + kind + ","))
            r = self.report()
            self.assertEqual(r["counts"]["unproven_stat"], 1)
            self.assertEqual(len(r["batting_observations"]), 1)
            self.b = original

    def test_doubleheader_number_or_score_mismatch_rejected(self):
        self.b[0] = self.b[0].replace(",1,value,", ",2,value,")
        self.games[1]["home_runs"] = 9
        r = self.report()
        self.assertEqual(r["batting_observations"], [])
        self.assertEqual(r["counts"]["fixture_mismatch"], 2)

    def test_suspended_completion_must_be_valid(self):
        self.g[0] = self.g[0].replace("20260902", "20260831")
        r = self.report()
        self.assertEqual(r["counts"]["fixture_mismatch"], 2)
        self.assertEqual(len(r["batting_observations"]), 1)

    def test_missing_or_impossible_stats_never_measured_zero(self):
        self.b[0] = self.b[0].replace(",1,0,0,0,0,0,0,0,1,0,0", ",1,0,,0,0,0,0,0,1,0,0")
        self.b[2] = self.b[2].replace(",4,4,2,", ",4,4,5,")
        r = self.report()
        self.assertEqual(r["batting_observations"], [])
        self.assertEqual(r["counts"]["unproven_stat"], 2)

    def test_missing_team_total_or_player_side_mismatch(self):
        self.t.pop()
        self.b[0] = self.b[0].replace(",BOS,NYA,v,", ",BOS,NYA,h,")
        r = self.report()
        self.assertEqual(r["batting_observations"], [])
        self.assertEqual(r["counts"]["unproven_team_totals"], 1)
        self.assertEqual(r["counts"]["fixture_mismatch"], 1)
