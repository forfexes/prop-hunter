"""Regression: a missing official field is not an observed skater zero."""
from unittest import TestCase, main
from unittest.mock import patch
import prop_hunter_results_nhl as nhl


class OfficialNhlMissingStats(TestCase):
    def read(self, **stats):
        base = {'gameId': 2026020196, 'gameDate': '2026-10-27', 'teamAbbrev': 'VGK'}
        with patch.object(nhl, 'player_id', return_value=8478499), patch.object(
            nhl, 'http_json', return_value={'gameLog': [dict(base, **stats)]},
        ):
            [row] = nhl.logs_for('Example Player')
        return row

    def test_goalie_saves_dont_fabricate_skater_stats(self):
        row = self.read(shotsAgainst=26, goalsAgainst=1)
        self.assertEqual(row['goalie_saves'], 25)
        for k in ('goals', 'assists_hockey', 'hockey_points', 'shots_on_goal',
                  'blocked_shots', 'power_play_points'):
            self.assertIsNone(row[k], k)

    def test_explicit_skater_zeros_keep_form_coverage(self):
        row = self.read(goals=0, assists='0', shots=0, blockedShots=0, powerPlayPoints=0)
        for k in ('goals', 'assists_hockey', 'hockey_points', 'shots_on_goal',
                  'blocked_shots', 'power_play_points'):
            self.assertEqual(row[k], 0, k)
        self.assertIsNone(row['goalie_saves'])

    def test_partial_or_invalid_observation_not_promoted(self):
        row = self.read(goals=1, shots=False, blockedShots='bad',
                        powerPlayPoints='NaN', shotsAgainst=12, goalsAgainst=22)
        self.assertEqual(row['goals'], 1)
        for k in ('assists_hockey', 'hockey_points', 'shots_on_goal',
                  'blocked_shots', 'power_play_points', 'goalie_saves'):
            self.assertIsNone(row[k], k)


if __name__ == '__main__':
    main()
