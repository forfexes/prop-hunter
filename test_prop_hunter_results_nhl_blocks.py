"""Offline regression of the production NHL collector and writer entry point."""
from unittest.mock import patch
import unittest
import prop_hunter_results_nhl as collector


class NHLBlocksWriteTest(unittest.TestCase):
    def test_missing_is_not_zero(self):
        for value in (None, '', False, -1, 1.5, 'NaN', 'inf', []):
            with self.subTest(value=value):
                self.assertIsNone(collector.blocked_shots({'blockedShots':value}))
        self.assertEqual(collector.blocked_shots({'blockedShots':0}),0)
        self.assertEqual(collector.blocked_shots({'blockedShots':3}),3)

    def test_main_separates_batches_and_preserves_existing_verified_value(self):
        common={'gameDate':'2026-12-13','teamAbbrev':'MTL','opponentAbbrev':'BUF','toi':'12:00'}
        data={'gameLog':[{**common,'gameId':2026020490},{**common,'gameId':2026020491,'blockedShots':0}]}
        snapshot={2026020490:4}
        payloads=[]
        def write(table,rows,conflict):
            self.assertEqual(table,'prop_hunter_player_gamelogs')
            self.assertIn('normalized_name',conflict)
            keys=set().union(*(r.keys() for r in rows))
            payloads.append(keys)
            for row in rows:
                self.assertEqual(row['raw']['source_player_id'],'123')
                if 'blocked_shots' in keys:
                    snapshot[int(row['game_id'])]=row.get('blocked_shots')
        with patch.object(collector,'pending_players',return_value=['Test Skater']), \
             patch.object(collector,'active_roster_players',return_value=[]), \
             patch.object(collector,'player_id',return_value=123), \
             patch.object(collector,'http_json',return_value=data), \
             patch.object(collector,'safe_json_write'), \
             patch.object(collector,'upsert_rows',side_effect=write):
            collector.main()
        self.assertEqual(snapshot,{2026020490:4,2026020491:0})
        self.assertEqual(['blocked_shots' in keys for keys in payloads],[False,True])
        self.assertNotIn('source_player_id',data['gameLog'][0])

    def test_missing_powerplay_goals_shots_and_saves_preserve_observations(self):
        common = {'gameId': 1, 'gameDate': '2026-12-13', 'teamAbbrev': 'MTL'}
        feeds = [
            dict(common, blockedShots=0, goals=0, assists=0, points=0),
            dict(common, gameId=2, powerPlayPoints=0, shots=0),
            dict(common, gameId=3, powerPlayPoints='bad', shots=False, saves=None),
            dict(common, gameId=4, shotsAgainst=30, goalsAgainst=2, points=1),
        ]
        with patch.object(collector, 'player_id', return_value=123), patch.object(
            collector, 'http_json', return_value={'gameLog': feeds}
        ):
            rows = collector.logs_for('Test Skater')
        stats = collector._NHL_OBSERVED_STATS
        snapshot = {i: dict.fromkeys(stats, 7) for i in range(1, 5)}
        def write(table, batch, conflict):
            self.assertTrue(all(set(row) == set(batch[0]) for row in batch))
            for row in batch:
                for key in stats:
                    if key in row:
                        self.assertIsNotNone(row[key])
                        snapshot[int(row['game_id'])][key] = row[key]
        with patch.object(collector, 'upsert_rows', side_effect=write):
            collector.persist_gamelogs(rows)
        self.assertEqual(snapshot[1], dict.fromkeys(stats, 7) | {
            'blocked_shots': 0, 'goals': 0, 'assists_hockey': 0, 'hockey_points': 0})
        self.assertEqual(snapshot[2], dict.fromkeys(stats, 7) | {
            'power_play_points': 0, 'shots_on_goal': 0})
        self.assertEqual(snapshot[3], dict.fromkeys(stats, 7))
        self.assertEqual(snapshot[4], dict.fromkeys(stats, 7) | {
            'goalie_saves': 28, 'hockey_points': 1})

    def test_points_require_consistent_observations(self):
        self.assertIsNone(collector.hockey_points({'points': 0}, 1, 0))
        self.assertIsNone(collector.hockey_points({}, 1, None))
        self.assertIsNone(collector.hockey_points({'points': 0}, 1, None))
        self.assertEqual(collector.hockey_points({'points': 2}, 1, None), 2)


if __name__=='__main__':
    unittest.main()
