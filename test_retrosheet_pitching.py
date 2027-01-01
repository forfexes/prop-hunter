"""No network or files on disk: native-ID Retrosheet pitcher evidence."""
from io import BytesIO
from unittest import TestCase
from zipfile import ZipFile
from prop_hunter_retrosheet_pitching import audit_pitching, audit_pitch_counts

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


PLAYHEAD = "gid,pn,event,date,gametype,pbp,batteam,pitteam,vis_home,pitcher,nump,pitches,pa,k,outs_pre,outs_post,runs\n"
PLAYS = [
    f"{GID1},1,W,20260901,regular,full,NYA,BOS,1,pitch001,4,BBBB,1,0,0,0,0",
    f"{GID1},2,S,20260901,regular,full,NYA,BOS,1,pitch001,1,X,1,0,0,0,0",
    f"{GID1},3,HR,20260901,regular,full,NYA,BOS,1,pitch001,2,BX,1,0,0,0,3",
    f"{GID1},4,HR,20260901,regular,full,BOS,NYA,0,other001,1,X,1,0,0,0,2",
]


class RetrosheetPitchCounts(TestCase):
    def report(self, plays=None, pitchers=ONE, fixtures=None):
        data = archive(pitchers, fixtures)
        with ZipFile(data, "a") as z:
            z.writestr("2026plays.csv", PLAYHEAD + "\n".join(PLAYS if plays is None else plays) + "\n")
        data.seek(0)
        return audit_pitch_counts(data, 2026, [GID1], ["pitch001"])

    def test_exact_pitches_crosschecked_against_box(self):
        r = self.report()
        self.assertEqual(r["observations"][0]["pitcher_pitches"], 7)
        self.assertEqual(r["counts"]["observed_pitch_count"], 1)
        self.assertEqual(r["usage"], "source_native_evidence_only")

    def test_missing_pitch_is_not_zero(self):
        plays = PLAYS.copy()
        plays[1] = plays[1].replace(",1,X,1,", ",,,1,")
        self.assertEqual(self.report(plays)["counts"]["unknown_pitch_count"], 1)

    def test_np_substitution_does_not_inflate_counts(self):
        extra = f"{GID1},5,NP,20260901,regular,full,NYA,BOS,1,pitch001,,,0,0,0,0,0"
        self.assertEqual(self.report(PLAYS + [extra])["observations"][0]["pitcher_pitches"], 7)
        self.assertEqual(self.report(PLAYS+[extra.replace(",NP,",",BK,")])["counts"]["unknown_pitch_count"], 1)

    def test_duplicate_missing_sequence_and_score_mismatch(self):
        for plays in (PLAYS+[PLAYS[0]], PLAYS[:1]+PLAYS[2:],
                      PLAYS[:-1]+[PLAYS[-1][:-1]+"1"]):
            self.assertEqual(self.report(plays)["counts"]["unproven_game_sequence_or_score"], 1)

    def test_native_team_date_and_pbp_coverage(self):
        for old,new in ((",NYA,BOS,1,",",BOS,NYA,1,"),(",20260901,",",20260902,"),
                        (",full,",",deduced,"),(",regular,",",worldseries,")):
            plays = [PLAYS[0].replace(old,new)] + PLAYS[1:]
            self.assertEqual(self.report(plays)["counts"]["unproven_game_sequence_or_score"], 1)

    def test_same_pitcher_wrong_side_rejected(self):
        plays = PLAYS[:-1] + [PLAYS[-1].replace("other001", "pitch001")]
        self.assertEqual(self.report(plays)["counts"]["unknown_pitch_count"], 1)

    def test_box_disagreement(self):
        self.assertEqual(self.report(pitchers=ONE.replace(",3,0,0,",",4,0,0,"))["counts"]["boxscore_disagreement"], 1)

    def test_suspended_games_excluded(self):
        fixture = f"{GID1},20260901,1,BOS,NYA,2,3,NYA,BOS,,20260903,regular,y,2026\n"
        self.assertEqual(self.report(fixtures=fixture)["counts"]["suspended_excluded"], 1)


if __name__ == "__main__":
    import unittest
    unittest.main()
