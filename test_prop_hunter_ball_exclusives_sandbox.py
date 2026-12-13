import io
import unittest
import zipfile
from prop_hunter_ball_exclusives_sandbox import inspect_archive, parse_player

GAME = "nba,2026-27,401937117,2026-12-10,2026-12-11T03:30Z,regular,Final/OT,LAC,HOU"
PLAYER = "nba,2026-27,401937117,2026-12-10,LAC,HOU,Darius Garland,false,34,22,9-15"


def fixture(game=GAME, players=(PLAYER,)):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("games.csv", "league,season,event_id,date,start_utc,season_type,status,home_abbr,away_abbr\n" + game)
        z.writestr("players.csv", "league,season,event_id,date,team_abbr,opponent_abbr,player,did_not_play,MIN,PTS,FG\n" + "\n".join(players))
    return out.getvalue()


class SandboxTest(unittest.TestCase):
    def test_overtime_final(self):
        report = inspect_archive(fixture())
        self.assertTrue(report["control_match"])
        self.assertEqual(report["importable_rows"], 0)

    def test_unfinished_and_wrong_time_rejected(self):
        for g in (GAME.replace("Final/OT", "In progress"), GAME.replace("03:30", "02:30")):
            with self.assertRaises(ValueError):
                inspect_archive(fixture(game=g))

    def test_duplicate_control_rejected(self):
        with self.assertRaises(ValueError):
            inspect_archive(fixture(players=(PLAYER, PLAYER)))

    def test_dnp_minutes_and_real_zero(self):
        base = dict(did_not_play="false", MIN="0:22", PTS="0", FG="0-1")
        self.assertEqual(parse_player(base), (22, 0, 0, 1))
        for patch in (dict(did_not_play="true"), dict(did_not_play=""), dict(MIN="0:00"),
                      dict(MIN="NO"), dict(PTS=""), dict(FG="2-1")):
            self.assertIsNone(parse_player(base | patch))

    def test_wrong_team_or_opponent_rejected(self):
        for p in (PLAYER.replace(",LAC,", ",NY,"), PLAYER.replace(",HOU,", ",NY,")):
            with self.assertRaises(ValueError):
                inspect_archive(fixture(players=(p,)))
