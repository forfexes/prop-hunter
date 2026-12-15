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


if __name__=='__main__':
    unittest.main()
