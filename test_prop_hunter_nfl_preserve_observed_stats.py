"""NFL collector cannot replace an observed stat with a missing value."""
import unittest
from prop_hunter_results_nfl import kicking_stats, nfl_gamelog_write_groups


def row(player, **vals):
    return dict(dict(sport='AMERICAN_FOOTBALL', league='NFL', season='2026',
                     game_id='2026_10_MIN_DET', normalized_name=player), **vals)


class Vote(unittest.TestCase):
    def test_null_does_not_share_a_batch_with_observed_column(self):
        rows = [row('a', interceptions=0, tackle_assists=None),
                row('b', interceptions=None, tackle_assists=2),
                row('c', interceptions=None)]
        groups = nfl_gamelog_write_groups(rows)
        self.assertEqual(len(groups), 3)
        mocked = {x: {'interceptions': 9.0, 'tackle_assists': 8.0} for x in 'abc'}
        for batch in groups:
            cols = set().union(*(r.keys() for r in batch)) & {'interceptions', 'tackle_assists'}
            for r in batch:
                mocked[r['normalized_name']].update({k: r.get(k) for k in cols})
        self.assertEqual(mocked, {
            'a': {'interceptions': 0.0, 'tackle_assists': 8.0},
            'b': {'interceptions': 9.0, 'tackle_assists': 2.0},
            'c': {'interceptions': 9.0, 'tackle_assists': 8.0},
        })
        self.assertIsNone(rows[1]['interceptions'])

    def test_same_identity_dedups_without_losing_observed_zero(self):
        [[out]] = nfl_gamelog_write_groups([row('a', interceptions=0, source='first'),
                                              row('a', interceptions=None, source='second')])
        self.assertEqual(out['source'], 'second')
        self.assertEqual(out['interceptions'], 0)

    def test_conflicting_observations_are_omitted_not_guessed(self):
        [[out]] = nfl_gamelog_write_groups([row('a', interceptions=1, tackle_assists=2),
                                              row('a', interceptions=2, tackle_assists=2)])
        self.assertNotIn('interceptions', out)
        self.assertEqual(out['tackle_assists'], 2)

    def test_invalid_values_are_omitted(self):
        [[out]] = nfl_gamelog_write_groups([row('a', interceptions=True, tackle_assists='NaN')])
        self.assertNotIn('interceptions', out)
        self.assertNotIn('tackle_assists', out)

    def test_field_goal_count_uses_explicit_nflverse_kicker_value(self):
        self.assertEqual(kicking_stats(dict(position='K', fg_made=2, pat_made=1))['field_goals_made'], 2)
        self.assertEqual(kicking_stats(dict(position='K', fg_made=0))['field_goals_made'], 0)
        self.assertIsNone(kicking_stats(dict(position='K', fg_att=2))['field_goals_made'])
        self.assertIsNone(kicking_stats(dict(position='K', fg_made=True))['field_goals_made'])
        self.assertNotIn('field_goals_made', kicking_stats(dict(position='QB', fg_made=2)))

    def test_field_goal_count_is_protected_too(self):
        groups = nfl_gamelog_write_groups([row('kicker', field_goals_made=0),
                                          row('unobserved', field_goals_made=None)])
        self.assertEqual(len(groups), 2)
        self.assertEqual(groups[0][0]['field_goals_made'], 0)
        self.assertNotIn('field_goals_made', groups[1][0])
        [[out]] = nfl_gamelog_write_groups([row('kicker', field_goals_made=1),
                                              row('kicker', field_goals_made=2)])
        self.assertNotIn('field_goals_made', out)


if __name__ == '__main__':
    unittest.main()
