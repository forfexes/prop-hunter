import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch

import prop_hunter_backfill_365 as backfill


class Frame:
    def __init__(self, rows):
        self.rows = rows

    def iterrows(self):
        return enumerate(self.rows)


class NFLBackfillTest(unittest.TestCase):
    def test_exact_fixture_and_touchdown_evidence(self):
        fixture = dict(game_id="2026_09_TB_CHI", gameday="2026-11-08",
                       away_team="TB", home_team="CHI", away_score=24, home_score=27)
        row = dict(season=2026, week=9, game_id=fixture["game_id"], team="CHI",
                   opponent_team="TB", player_display_name="Rome Odunze",
                   player_id="00-0039919", rushing_tds=0, receiving_tds=1,
                   special_teams_tds=1, def_tds=0, passing_interceptions=0)
        source = SimpleNamespace(load_player_stats=lambda **kw: Frame([
            row, dict(row, game_id="2026_09_SF_CHI"), dict(row, opponent_team="SF"),
            dict(row, special_teams_tds=None), dict(row, player_id="")]),
            load_schedules=lambda **kw: Frame([fixture]))
        writes = []
        with patch.dict("sys.modules", nflreadpy=source), patch.object(backfill, "CUTOFF", date(2026, 11, 1)), \
                patch.object(backfill, "upsert_rows", side_effect=lambda *a, **kw: writes.extend(a[1])):
            backfill.nfl()
        self.assertEqual(len(writes), 1)
        self.assertEqual(writes[0]["touchdowns"], 2)
        self.assertEqual(writes[0]["two_plus_td"], 1)
        self.assertEqual(writes[0]["interceptions"], 0)
        self.assertEqual(writes[0]["raw"]["player_id"], "00-0039919")


if __name__ == "__main__":
    unittest.main()
