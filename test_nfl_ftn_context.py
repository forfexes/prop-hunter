import unittest

from prop_hunter_nfl_ftn_context import tally


def chart(play=1, **overrides):
    return dict(season="2026", week="13", nflverse_game_id="2026_13_BUF_KC",
                nflverse_play_id=str(play), qb_location="s", is_motion="true",
                is_rpo="false", is_play_action="") | overrides


def pbp(play=1, **overrides):
    return dict(season="2026", week="13", season_type="REG", game_id="2026_13_BUF_KC",
                play_id=str(play), play_type="pass", posteam="BUF") | overrides


class TestFTNTeamContext(unittest.TestCase):
    def test_real_zero_and_unknown_are_distinct(self):
        d = tally([chart()], [pbp("1.0"), pbp(2)], 2026, 13)
        self.assertFalse(d["write_enabled"])
        g, = d["games"]
        self.assertEqual((g["charted_plays"], g["pbp_plays"]), (1, 2))
        self.assertEqual(g["features"]["motion"]["rate"], 1)
        self.assertEqual(g["features"]["rpo"]["rate"], 0)
        self.assertIsNone(g["features"]["play_action"]["rate"])
        self.assertEqual(g["qb_alignment"]["shotgun"], 1)

    def test_does_not_join_duplicate_chart_or_pbp(self):
        self.assertEqual(tally([chart(), chart()], [pbp()], 2026, 13)["audit"], {"ambiguous_play": 1})
        self.assertEqual(tally([chart()], [pbp(), pbp("1.0")], 2026, 13)["audit"], {"ambiguous_play": 1})

    def test_excludes_kicks_future_plays_and_playoffs(self):
        self.assertEqual(tally([chart()], [pbp(play_type="punt")], 2026, 13)["audit"], {"excluded_play": 1})
        self.assertEqual(tally([chart()], [pbp()], 2026, 12)["games"], [])
        self.assertEqual(tally([chart()], [pbp(season_type="POST")], 2026, 13)["games"], [])

    def test_wrong_week_and_unknown_alignment(self):
        self.assertEqual(tally([chart()], [pbp(week="12")], 2026, 13)["audit"], {"unmatched_play": 1})
        d = tally([chart(qb_location="other")], [pbp()], 2026, 13)
        self.assertEqual(d["games"][0]["qb_alignment"]["known"], 0)


if __name__ == "__main__":
    unittest.main()
