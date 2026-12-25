"""No network or files on disk: native-ID Retrosheet pitcher evidence."""
from io import BytesIO
from unittest import TestCase
from zipfile import ZipFile
from prop_hunter_retrosheet_pitching import audit_pitching

GID1 = "NYA202609011"
GID2 = "NYA202609012"
GHEAD = "gid,date,number,visteam,hometeam,vruns,hruns,wteam,lteam,forfeit,suspend,gametype,box,season\n"
PHEAD = "gid,id,team,opp,vishome,date,number,stattype,p_bfp,p_ipouts,p_k,gametype,box\n"
ONE = f"{GID1},pitch001,BOS,NYA,v,20260901,1,value,3,0,0,regular,y\n"
TWO = f"{GID2},pitch001,BOS,NYA,v,20260901,2,value,8,3,2,regular,y\n"


THEAD = "gid,team,opp,vishome,date,number,stattype,p_bfp,p_ipouts,p_k,gametype,box\n"
TEAM1 = f"{GID1},BOS,NYA,v,20260901,1,value,35,24,8,regular,y\n"
TEAM2 = f"{GID2},BOS,NYA,v,20260901,2,value,40,27,10,regular,y\n"


def archive(pitchers, fixtures=None, teams=None):
    data = BytesIO()
    with ZipFile(data, "w") as z:
        z.writestr("2026gameinfo.csv", GHEAD + (fixtures if fixtures is not None else
            f"{GID1},20260901,1,BOS,NYA,2,3,NYA,BOS,,,regular,y,2026\n"
            f"{GID2},20260901,2,BOS,NYA,2,3,NYA,BOS,,,regular,y,2026\n"))
        z.writestr("2026pitching.csv", PHEAD + pitchers)
        z.writestr("2026teamstats.csv", THEAD + (TEAM1 + TEAM2 if teams is None else teams))
    data.seek(0)
    return data


class RetrosheetPitching(TestCase):
    def audit(self, rows, games=None, fixtures=None, teams=None):
        return audit_pitching(archive(rows, fixtures, teams), 2026, games or [GID1], ["pitch001"])

    def test_positive_bf_zero_outs_zero_k(self):
        r = self.audit(ONE + TWO)
        self.assertEqual(r["counts"], {"observed_pitching": 1})
        actual = r["observations"][0]
        self.assertEqual((actual["retro_game_id"], actual["retro_player_id"],
                          actual["batters_faced"], actual["pitcher_outs"],
                          actual["pitcher_strikeouts"]), (GID1, "pitch001", 3, 0, 0))

    def test_same_teams_date_score_doubleheader_distinct_native_gid(self):
        r = self.audit(ONE + TWO, [GID1, GID2])
        self.assertEqual([(x["retro_game_id"], x["number"], x["pitcher_strikeouts"])
                          for x in r["observations"]], [(GID1, 1, 0), (GID2, 2, 2)])

    def test_identity_mismatch_or_missing_never_used(self):
        for row in (ONE.replace(",1,value", ",2,value"), ONE.replace(",BOS,NYA,v,", ",BOS,NYA,h,"),
                    ONE.replace("20260901,1", "20260902,1"), ONE.replace(",regular,y", ",regular,n")):
            self.assertEqual(self.audit(row)["observations"], [])
        self.assertEqual(self.audit(TWO)["observations"], [])

    def test_duplicates_estimated_official_and_invalid_counts(self):
        for rows in (ONE + ONE, ONE + ONE.replace(",value,", ",lower,"),
                     ONE + ONE.replace(",value,", ",upper,"), ONE + ONE.replace(",value,", ",official,"),
                     ONE.replace(",value,", ",lower,"), ONE.replace(",3,0,0,", ",3,0,4,"),
                     ONE.replace(",3,0,0,", ",3,,0,"), ONE.replace(",3,0,0,", ",3,0,-1,")):
            self.assertEqual(self.audit(rows)["counts"], {"unproven_stat": 1})
        self.assertEqual(self.audit(ONE.replace(",3,0,0,", ",0,0,0,"))["counts"], {"unproven_participation": 1})

    def test_final_winner_and_suspended_completion_date(self):
        line = f"{GID1},20260901,1,BOS,NYA,2,3,NYA,BOS,,,regular,y,2026\n"
        for altered in (line.replace(",NYA,BOS,,,", ",BOS,NYA,,,"),
                        line.replace(",NYA,BOS,,,", ",NYA,BOS,H,,"),
                        line.replace(",NYA,BOS,,,", ",NYA,BOS,,20260831,")):
            self.assertEqual(self.audit(ONE, fixtures=altered)["counts"], {"fixture_mismatch": 1})
        r = self.audit(ONE, fixtures=line.replace(",NYA,BOS,,,", ",NYA,BOS,,20260903,"))
        self.assertEqual(r["observations"][0]["completed_date"], "2026-09-03")

    def test_team_totals_reject_impossible_player_outs_or_k(self):
        for row in (ONE.replace(",3,0,0,", ",3,25,0,"), ONE.replace(",3,0,0,", ",10,0,9,")):
            self.assertEqual(self.audit(row)["counts"], {"unproven_team_totals": 1})
        self.assertEqual(self.audit(ONE, teams=TEAM1 + TEAM1)["counts"], {"unproven_team_totals": 1})
        # A strikeout may be recorded without an out on a dropped third strike.
        r = self.audit(ONE.replace(",3,0,0,", ",3,0,1,"))
        self.assertEqual(r["observations"][0]["pitcher_strikeouts"], 1)

    def test_unknown_native_ids_do_not_create_zero_or_dnp(self):
        missing = "NYA202609013"
        r = audit_pitching(archive(ONE), 2026, [GID1, missing], ["pitch001", "go--w001"])
        self.assertEqual(r["requested_games_without_unique_fixture"], [missing])
        self.assertEqual(r["requested_players_without_observation"], ["go--w001"])
        self.assertEqual(len(r["observations"]), 1)
        for invalid in ("456", "pitchXYZ", {}):
            with self.assertRaises(ValueError):
                audit_pitching(archive(ONE), 2026, [GID1], [invalid])
        with self.assertRaises(ValueError):
            audit_pitching(archive(ONE), 2026, [GID1], ["pitch001", "pitch001"])

    def test_duplicate_fixture_and_malformed_native_key(self):
        line = f"{GID1},20260901,1,BOS,NYA,2,3,NYA,BOS,,,regular,y,2026\n"
        self.assertEqual(self.audit(ONE, fixtures=line + line)["counts"], {"fixture_mismatch": 1})
        with self.assertRaises(ValueError):
            self.audit(ONE, ["MLBAM123"])


if __name__ == "__main__":
    import unittest
    unittest.main()
