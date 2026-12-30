"""Offline regression of the production NHL collector and writer entry point."""
from unittest.mock import patch
import unittest
from datetime import datetime, timezone

class NHLClock(datetime):
    @classmethod
    def now(cls,tz=None):
        return cls(2026,12,25,12,0,tzinfo=timezone.utc)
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
        data={'gameLog':[{**common,'gameId':2026020490},{**common,'gameId':2026020491,'gameDate':'2026-12-14','blockedShots':0}]}
        snapshot={2026020490:4}
        payloads=[]
        def write(table,rows,conflict,insert_only=False):
            self.assertTrue(insert_only)
            self.assertEqual(table,'prop_hunter_player_gamelogs')
            self.assertIn('normalized_name',conflict)
            keys=set().union(*(r.keys() for r in rows))
            payloads.append(keys)
            for row in rows:
                self.assertEqual(row['raw']['source_player_id'],'8476461')
                if int(row['game_id']) not in snapshot and 'blocked_shots' in keys:
                    snapshot[int(row['game_id'])]=row.get('blocked_shots')
        with patch.object(collector,'pending_players',return_value=['Test Skater']), \
             patch.object(collector,'active_roster_players',return_value=[]), \
             patch.object(collector,'player_id',return_value=8476461), \
             patch.object(collector,'http_json',return_value=data), \
             patch.object(collector,'safe_json_write'), \
             patch.object(collector,'upsert_rows',side_effect=write):
            collector.main()
        self.assertEqual(snapshot,{2026020490:4,2026020491:0})
        self.assertEqual(['blocked_shots' in keys for keys in payloads],[False,True])
        self.assertNotIn('source_player_id',data['gameLog'][0])

    def test_missing_powerplay_goals_shots_and_saves_preserve_observations(self):
        common = {'gameId': 2026020401, 'gameDate': '2026-12-13', 'teamAbbrev': 'MTL',
                  'opponentAbbrev':'BUF','toi':'12:00'}
        feeds = [
            dict(common, blockedShots=0, goals=0, assists=0, points=0),
            dict(common, gameId=2026020402, gameDate='2026-12-14', powerPlayPoints=0, shots=0),
            dict(common, gameId=2026020403, gameDate='2026-12-15', powerPlayPoints='bad', shots=False, saves=None),
            dict(common, gameId=2026020404, gameDate='2026-12-16', shotsAgainst=30, goalsAgainst=2, points=1),
        ]
        with patch.object(collector, 'player_id', return_value=8476461), patch.object(
            collector, 'http_json', return_value={'gameLog': feeds}
        ):
            rows = collector.logs_for('Test Skater')
        stats = collector._NHL_OBSERVED_STATS
        snapshot = {i: dict.fromkeys(stats, 7) for i in range(1, 5)}
        def write(table, batch, conflict, insert_only=False):
            self.assertTrue(insert_only)
            self.assertTrue(all(set(row) == set(batch[0]) for row in batch))
            for row in batch:
                for key in stats:
                    if key in row:
                        self.assertIsNotNone(row[key])
                        snapshot[int(row['game_id'])-2026020400][key] = row[key]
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


    def test_actual_shared_upsert_omits_invalid_toi_and_keeps_row_shape(self):
        from prop_hunter_shared_utils import __name__ as utils_module
        common = {'gameDate':'2026-12-13','teamAbbrev':'MTL','opponentAbbrev':'BUF'}
        values = [None, '', '00:00', '12:60', True, 17, 'bad', '0:09', '12:34']
        data = {'gameLog': [dict(common, gameId=2026020400+i, gameDate=f'2026-12-{8+i:02}', toi=v, blockedShots=0)
                            for i, v in enumerate(values)]}
        stored = {str(2026020400+i): {'toi':'19:13'} for i in range(7)}
        batch_shapes = []

        class FakeDB:
            def table(self, table):
                assert table == 'prop_hunter_player_gamelogs'
                return self

            def upsert(self, rows, on_conflict, returning, ignore_duplicates):
                assert on_conflict == 'sport,league,season,game_id,normalized_name'
                assert returning == 'minimal'
                assert ignore_duplicates is True
                assert all(set(r) == set(rows[0]) for r in rows)
                batch_shapes.append(set(rows[0]))
                for row in rows:
                    stored.setdefault(row['game_id'], row)
                return self

            def execute(self):
                return None

        with patch.object(collector,'pending_players',return_value=['Test Skater']), \
             patch.object(collector,'active_roster_players',return_value=[]), \
             patch.object(collector,'player_id',return_value=8476461), \
             patch.object(collector,'http_json',return_value=data), \
             patch.object(collector,'safe_json_write'), \
             patch(utils_module + '.table_supabase_client',return_value=FakeDB()):
            collector.main()

        self.assertEqual([stored[str(2026020400+i)]['toi'] for i in range(len(values))],
                         ['19:13']*7 + ['0:09','12:34'])
        self.assertEqual(['toi' in keys for keys in batch_shapes], [True])
        self.assertTrue(all(r.get('blocked_shots') is None for r in list(stored.values())[:7]))
        self.assertTrue(all(r['blocked_shots'] == 0 for r in list(stored.values())[7:]))
        self.assertTrue(all(r['raw']['source_player_id'] == '8476461' for r in list(stored.values())[7:]))


class NativeSearchIdentityTest(unittest.TestCase):
    def test_exact_normalized_duplicate_same_native_identity(self):
        candidates = [
            {'name': '  Test  Skater ', 'playerId': '8476461'},
            {'firstName': {'default': 'Test'}, 'lastName': {'default': 'Skater'}, 'playerId': 8476461},
            {'name': 'Test Skaters', 'playerId': 8476462, 'active': True},
        ]
        with patch.object(collector, 'http_json', return_value={'searchResults': candidates}) as get:
            self.assertEqual(collector.player_id('TEST SKATER'), 8476461)
        get.assert_called_once_with(collector.SEARCH, params={'q':'TEST SKATER','culture':'en-us','limit':8}, retries=1)

    def test_actual_gamelog_requires_exact_native_receipt(self):
        source = {'name':'Test Skater', 'playerId':8476461}
        game = {'gameId':2026020547,'gameDate':'2026-12-16','teamAbbrev':'PHI',
                'opponentAbbrev':'NYR','toi':'16:21','blockedShots':0}
        with patch.object(collector,'http_json',side_effect=[[source], {'gameLog':[game]}]) as get:
            rows = collector.logs_for('TEST SKATER')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]['raw']['source_player_id'],'8476461')
        self.assertEqual(rows[0]['normalized_name'],'test skater')
        self.assertEqual(rows[0]['blocked_shots'],0)
        self.assertEqual(get.call_args_list[1].args[0], collector.API+'/player/8476461/game-log/now')

    def test_actual_main_does_not_write_for_ambiguous_search(self):
        candidates = [{'name':'Test Skater','playerId':8476461,'active':True},
                      {'name':'test skater','playerId':8476462,'active':False}]
        with patch.object(collector,'pending_players',return_value=['Test Skater']), \
             patch.object(collector,'active_roster_players',return_value=[]), \
             patch.object(collector,'http_json',return_value=candidates) as get, \
             patch.object(collector,'safe_json_write') as save, \
             patch.object(collector,'upsert_rows') as upsert:
            collector.main()
        self.assertEqual(get.call_count,1)
        self.assertEqual(save.call_args.args[1],[])
        upsert.assert_not_called()

    def test_no_fuzzy_or_invalid_duplicate_fallback(self):
        valid = {'name':'Test Skater', 'playerId':8476461}
        inputs = [
            [{'name':'Test Skaters','playerId':8476461,'active':True}],
            [valid, {'name':'TEST SKATER','active':False}],
            [valid, {'name':'Test Skater','playerId':None}],
            [valid, {'name':'Test Skater','playerId':False}],
            [valid, {'name':'Test Skater','playerId':8476461.0}],
            [valid, {'name':'Test Skater','playerId':'123'}],
            [valid, {'name':'Test Skater','playerId':'0847646'}],
            [valid | {'source_player_id':8476462}],
            [{'name':'Test Skater','playerId':8476461,'player_id':None}],
        ]
        for candidates in inputs:
            with self.subTest(candidates=candidates), patch.object(collector,'http_json',return_value=candidates) as get:
                self.assertEqual(collector.logs_for('Test Skater'), [])
                self.assertEqual(get.call_count,1)


class OfficialBoxscoreBlocksTest(unittest.TestCase):
    # Exact public boxscore field layout observed for game 2026020547 (16 Dec 2026).
    def row(self, pid='8476461', team='PHI', opponent='NYR', **values):
        return dict(game_id='2026020547', game_date='2026-12-16', team=team,
                    opponent=opponent, source='nhl_official_api', blocked_shots=None,
                    raw={'source_player_id': pid}) | values

    def box(self):
        return dict(id=2026020547, gameDate='2026-12-16', gameState='OFF',
                    awayTeam={'abbrev': 'NYR'}, homeTeam={'abbrev': 'PHI'},
                    playerByGameStats={
                        'awayTeam': {'forwards': [
                            {'playerId': 8482109, 'blockedShots': 0, 'toi': '22:08'}],
                            'defense': [], 'goalies': []},
                        'homeTeam': {'forwards': [
                            {'playerId': 8476461, 'blockedShots': 3, 'toi': '16:21'}],
                            'defense': [], 'goalies': [
                            {'playerId': 8482783, 'blockedShots': 0, 'toi': '00:00'}]},
                    })

    def test_one_request_per_game_exact_players_and_explicit_zero(self):
        rows = [self.row(), self.row('8482109', 'NYR', 'PHI'), self.row(blocked_shots=9),
                self.row('8482783'), self.row('8482109'), self.row('123')]
        calls = []
        def get(url, **kwargs):
            calls.append(url)
            return self.box()
        self.assertEqual(collector.enrich_missing_blocks(rows, max_games=1, get_json=get), 2)
        self.assertEqual([row['blocked_shots'] for row in rows], [3, 0, 9, None, None, None])
        self.assertEqual(calls, ['https://api-web.nhle.com/v1/gamecenter/2026020547/boxscore'])
        self.assertEqual(rows[0]['raw']['nhl_boxscore_blocks']['player_id'], '8476461')
        self.assertNotIn('nhl_boxscore_blocks', rows[2]['raw'])

    def test_live_collector_passes_verified_boxscore_count_into_writer(self):
        official = {'gameId': 2026020547, 'gameDate': '2026-12-16',
                    'teamAbbrev': 'PHI', 'opponentAbbrev': 'NYR', 'toi': '16:21'}
        def get(url, **kwargs):
            if '/game-log/' in url:
                return {'gameLog': [official]}
            if '/gamecenter/' in url:
                return self.box()
            raise AssertionError(url)
        with patch.object(collector, 'pending_players', return_value=['Test Skater']), patch.object(
            collector, 'active_roster_players', return_value=[]
        ), patch.object(collector, 'player_id', return_value=8476461), patch.object(
            collector, 'http_json', side_effect=get
        ), patch.object(collector, 'safe_json_write') as save, patch.object(
            collector, 'upsert_rows'
        ) as upsert:
            collector.main()
        self.assertEqual(save.call_args.args[1][0]['blocked_shots'], 3)
        self.assertEqual(upsert.call_args.args[1][0]['blocked_shots'], 3)
        self.assertEqual(upsert.call_args.args[1][0]['raw']['nhl_boxscore_blocks']['player_id'], '8476461')

    def test_wrong_game_date_state_duplicate_or_invalid_data_fail_closed(self):
        cases = [
            {'id': 2026020548}, {'gameDate': '2026-12-15'}, {'gameState': 'LIVE'},
            {'homeTeam': {'abbrev': 'BOS'}}, {'playerByGameStats': {}},
        ]
        for changes in cases:
            row = self.row()
            self.assertEqual(collector.enrich_missing_blocks([row], max_games=1,
                get_json=lambda *a, **k: self.box() | changes), 0)
            self.assertIsNone(row['blocked_shots'])
        for bad in [None, False, 'NaN', -1, 1.5]:
            box = self.box()
            box['playerByGameStats']['homeTeam']['forwards'][0]['blockedShots'] = bad
            row = self.row()
            self.assertEqual(collector.enrich_missing_blocks([row], max_games=1,
                get_json=lambda *a, **k: box), 0)
        box = self.box()
        box['playerByGameStats']['awayTeam']['forwards'].append(
            box['playerByGameStats']['homeTeam']['forwards'][0])
        self.assertIsNone(collector._boxscore_blocks(self.row(), box))

    def test_exact_native_aliases_and_positive_clock_in_producer(self):
        for bad in (None, "", False, 123, "0847646", 8476461.0, 8476462, "８476461"):
            with self.subTest(bad=bad):
                row = self.row(raw={"source_player_id":"8476461","playerId":bad})
                self.assertIsNone(collector._boxscore_blocks(row, self.box()))
                calls = []
                self.assertEqual(collector.enrich_missing_blocks([row], get_json=lambda *a, **k: calls.append(a)), 0)
                self.assertFalse(calls)
        for bad in ("12:3", "12:60", "0:00", "１２:34", None, 123):
            with self.subTest(toi=bad):
                row = self.row()
                box = self.box()
                box["playerByGameStats"]["homeTeam"]["forwards"][0]["toi"] = bad
                self.assertIsNone(collector._boxscore_blocks(row, box))
        row = self.row(raw={"source_player_id":"8476461", "playerId":8476461,
                           "gameId":2026020547,"gameDate":"2026-12-16","teamAbbrev":"PHI"})
        self.assertEqual(collector._boxscore_blocks(row,self.box()), (3,"16:21"))
        for field, value in (("gameId",2026020548),("gameDate","2026-12-15"),("teamAbbrev","NYR"),("toi","16:22")):
            badraw = row["raw"]|{field:value}
            self.assertIsNone(collector._boxscore_blocks(row|{"raw":badraw},self.box()))

    def test_never_request_unknown_identity_and_respect_budget(self):
        rows = [self.row(raw={}), self.row(raw={'source_player_id': 'x'}), self.row(blocked_shots=0)]
        with patch.object(collector, 'http_json') as get:
            self.assertEqual(collector.enrich_missing_blocks(rows), 0)
            self.assertEqual(collector.enrich_missing_blocks([self.row()], max_games=0), 0)
            get.assert_not_called()
        fresh = [self.row(game_id=str(2026020540+i), game_date='2026-12-16') for i in range(5)]
        with patch.object(collector, 'http_json', return_value=None) as get:
            self.assertEqual(collector.enrich_missing_blocks(fresh, max_games=5), 0)
            self.assertEqual(get.call_count, 3)


class NativeLiveProducerTest(unittest.TestCase):
    def test_actual_main_only_persists_native_positive_appearance(self):
        valid={"gameId":2026020547,"gameDate":"2026-12-16","teamAbbrev":"PHI",
               "opponentAbbrev":"NYR","toi":"7:08","goals":0,"assists":0,"shots":0,
               "powerPlayPoints":0,"blockedShots":0}
        invalid=[
            {"gameId":"bad"},{"gameDate":"2026-12-16T00:00Z"},
            {"gameDate":"2026-12-30"},{"gameId":2026020548,"gameDate":"2026-01-01"},
            {"teamAbbrev":"PHI","opponentAbbrev":"PHI"},{"toi":"00:00"},{"toi":None},
            {"playerId":8476462},{"source_player_id":None},{"didNotPlay":True},
            {"gameState":"LIVE"},{"seasonId":20252026},{"source_game_id":2026020548},
            {"opponent":"BOS"},{"game_date":"2026-12-15"},{"minutes":7.0},{"minutes":False},
        ]
        for changes in invalid:
            feed={"playerId":8476461,"gameLog":[valid | changes]}
            with patch.object(collector,"pending_players",return_value=["Test Skater"]), \
                 patch.object(collector,"active_roster_players",return_value=[]), \
                 patch.object(collector,"player_id",return_value=8476461), \
                 patch.object(collector,"http_json",return_value=feed) as get, \
                 patch.object(collector,"datetime",NHLClock), \
                 patch.object(collector,"safe_json_write"),patch.object(collector,"upsert_rows") as write:
                collector.main()
            self.assertEqual(get.call_count,1)
            write.assert_not_called()
        feed={"playerId":8476461,"gameLog":[valid]}
        with patch.object(collector,"pending_players",return_value=["Test Skater"]), \
             patch.object(collector,"active_roster_players",return_value=[]), \
             patch.object(collector,"player_id",return_value=8476461), \
             patch.object(collector,"http_json",return_value=feed) as get, \
             patch.object(collector,"safe_json_write"),patch.object(collector,"upsert_rows") as write:
            collector.main()
        self.assertEqual(get.call_count,1)
        row=write.call_args.args[1][0]
        self.assertTrue(write.call_args.kwargs["insert_only"])
        self.assertEqual(row["raw"]["source_player_id"],"8476461")
        self.assertEqual(row["game_id"],row["source_game_id"])
        self.assertEqual((row["toi"],row["blocked_shots"],row["power_play_points"]),("7:08",0,0))
        self.assertEqual(row["minutes"],428/60)
        self.assertEqual(row["raw"]["toi"],"7:08")
        with patch.object(collector,"player_id",return_value=8476461), patch.object(
            collector,"http_json",return_value=feed | {"playerId":8476462}):
            self.assertEqual(collector.logs_for("Test Skater"),[])
        with patch.object(collector,"player_id",return_value=8476461), patch.object(
            collector,"http_json",return_value=feed | {"seasonId":20252026}):
            self.assertEqual(collector.logs_for("Test Skater"),[])

    def test_conflicting_duplicates_and_malformed_stats_stay_unknown(self):
        valid={"gameId":2026020547,"gameDate":"2026-12-16","teamAbbrev":"PHI",
               "opponentAbbrev":"NYR","toi":"16:21","goals":0,"assists":0,
               "powerPlayPoints":"1e2","blockedShots":"0%"}
        with patch.object(collector,"player_id",return_value=8476461),patch.object(
            collector,"http_json",return_value={"gameLog":[valid]}
        ):
            row=collector.logs_for("Test Skater")[0]
        self.assertIsNone(row["blocked_shots"])
        self.assertIsNone(row["power_play_points"])
        for duplicate in (valid | {"blockedShots":3}, valid | {"toi":"00:00"},
                          valid | {"gameId":2026020548}):
            for rows in ([valid,duplicate],[duplicate,valid]):
                with patch.object(collector,"player_id",return_value=8476461),patch.object(
                    collector,"http_json",return_value={"gameLog":rows}
                ):
                    self.assertEqual(collector.logs_for("Test Skater"),[])

    def test_ppp_from_existing_boxscore_only_no_added_calls_or_derived_counts(self):
        fixture=OfficialBoxscoreBlocksTest()
        row=fixture.row()
        second=fixture.row("8482109","NYR","PHI",blocked_shots=4,power_play_points=None)
        unrelated=fixture.row(game_id="2026020548",blocked_shots=4,power_play_points=None)
        box=fixture.box()
        box["playerByGameStats"]["homeTeam"]["forwards"][0]["powerPlayPoints"]=0
        box["playerByGameStats"]["awayTeam"]["forwards"][0]["powerPlayPoints"]=2
        with patch.object(collector,"http_json",return_value=box) as get:
            self.assertEqual(collector.enrich_missing_blocks([row,second,unrelated]),1)
        get.assert_called_once()
        self.assertEqual((row["blocked_shots"],row["power_play_points"]),(3,0))
        self.assertEqual((second["blocked_shots"],second["power_play_points"]),(4,2))
        self.assertIsNone(unrelated["power_play_points"])
        self.assertEqual(row["raw"]["nhl_boxscore_ppp"]["player_id"],"8476461")
        for bad in (None,False,"0",1.5,-1):
            row=fixture.row()
            box=fixture.box()
            player=box["playerByGameStats"]["homeTeam"]["forwards"][0]
            player["powerPlayPoints"]=bad
            player["powerPlayGoals"]=1
            collector.enrich_missing_blocks([row],get_json=lambda *a,**k:box)
            self.assertIsNone(row.get("power_play_points"))
        row=fixture.row(raw={"source_player_id":"8476461","opponentAbbrev":"BOS"})
        self.assertIsNone(collector._boxscore_blocks(row, fixture.box()))
        with patch.object(collector,"http_json") as get:
            self.assertEqual(collector.enrich_missing_blocks([row]),0)
        get.assert_not_called()


    def test_global_writer_conflict_key_across_shapes_rejects_both(self):
        from copy import deepcopy
        original={"gameId":2026020547,"gameDate":"2026-12-16","teamAbbrev":"PHI",
                  "opponentAbbrev":"NYR","toi":"7:08","blockedShots":0}
        with patch.object(collector,"player_id",return_value=8476461),patch.object(
            collector,"http_json",return_value={"gameLog":[original]}
        ):
            row=collector.logs_for("Test Skater")[0]
        self.assertEqual(row["minutes"],428/60)
        conflict=deepcopy(row)
        conflict["power_play_points"]=1 # different shape, same storage key
        conflict["raw"]["powerPlayPoints"]=1
        raw_clock=deepcopy(row);raw_clock["raw"]["toi"]="7:00"
        wrong_minutes=deepcopy(row);wrong_minutes["minutes"]=7.0
        wrong_raw_minutes=deepcopy(row);wrong_raw_minutes["raw"]["minutes"]=7.0
        different_id=deepcopy(row);different_id["raw"]["source_player_id"]="8476462"
        for invalid in (conflict,raw_clock,wrong_minutes,wrong_raw_minutes,different_id):
            for rows in ([row,invalid],[invalid,row]):
                with patch.object(collector,"pending_players",return_value=["Test Skater"]), \
                     patch.object(collector,"active_roster_players",return_value=[]), \
                     patch.object(collector,"logs_for",return_value=rows), \
                     patch.object(collector,"safe_json_write"),patch.object(collector,"upsert_rows") as write:
                    collector.main()
                write.assert_not_called()
        with patch.object(collector,"upsert_rows") as write:
            collector.persist_gamelogs([row,deepcopy(row)])
        write.assert_called_once()
        self.assertEqual(len(write.call_args.args[1]),1)
        self.assertEqual(write.call_args.args[1][0]["minutes"],428/60)



class NativeHomeAwayTest(unittest.TestCase):
    def fixture(self, **overrides):
        return dict(gameId=2026020547, gameDate="2026-12-16", teamAbbrev="PHI",
                    opponentAbbrev="NYR", toi="16:21", blockedShots=0,
                    powerPlayPoints=0, goals=0, assists=0, points=0) | overrides

    def log(self, game):
        from datetime import date
        return collector._native_log_row("Test Skater", "8476461", game, date(2026,12,25))

    def test_native_explicit_home_and_road_only(self):
        for flag, expected in (("H", "home"), ("R", "away")):
            game=self.fixture(homeRoadFlag=flag)
            row=self.log(game)
            self.assertEqual(row["home_away"], expected)
            self.assertEqual(row["raw"]["homeRoadFlag"], flag)
            self.assertEqual(row["game_id"], row["source_game_id"])
            self.assertEqual(row["team"], "PHI")
            self.assertEqual(row["opponent"], "NYR")
            self.assertNotIn("home_away", game)

    def test_unknown_or_contradictory_side_stays_absent_only(self):
        missing=self.log(self.fixture())
        self.assertNotIn("home_away", missing)
        for extra in ({'homeRoadFlag': x} for x in (None,"","h","A","Home", " H",True,0,[],{})):
            row=self.log(self.fixture(**extra))
            self.assertNotIn("home_away", row)
            self.assertEqual({k:v for k,v in row.items() if k!="raw"},
                             {k:v for k,v in missing.items() if k!="raw"})
        for extra in (
            {"homeRoadFlag":"H","home_away":"away"},
            {"homeRoadFlag":"R","homeAway":"home"},
            {"homeRoadFlag":"H","homeTeamAbbrev":"NYR"},
            {"homeRoadFlag":"R","awayTeamAbbrev":"NYR"},
            {"homeRoadFlag":"H","home_away":False},
        ):
            row=self.log(self.fixture(**extra))
            self.assertNotIn("home_away", row)
        self.assertEqual(self.log(self.fixture(homeRoadFlag="H", home_away="home",
                         homeTeamAbbrev="PHI", awayTeamAbbrev="NYR"))["home_away"], "home")

    def test_invalid_native_identity_is_not_rescued_by_side(self):
        for extra in (
            {"gameId":2026020547.0},{"opponentAbbrev":"PHI"},
            {"teamAbbrev":"???"},
            {"source_game_id":"2026020548"},{"toi":"00:00"},
            {"gameState":"LIVE"},{"source_player_id":"8476462"},
        ):
            with self.subTest(extra=extra):
                self.assertIsNone(self.log(self.fixture(homeRoadFlag="H") | extra))

    def test_main_no_extra_provider_calls_and_new_rows_only(self):
        one=self.fixture(homeRoadFlag="H")
        two=self.fixture(gameId=2026020548, gameDate="2026-12-17", homeRoadFlag="R")
        three=self.fixture(gameId=2026020549, gameDate="2026-12-18", homeRoadFlag="unknown")
        data={"playerId":8476461,"gameLog":[one,two,three]}
        stored={"2026020547":{"home_away":None,"blocked_shots":5}}
        def write(table,batch,conflict,insert_only=False):
            self.assertTrue(insert_only)
            self.assertTrue(all(set(row)==set(batch[0]) for row in batch))
            for row in batch:
                stored.setdefault(row["game_id"],row)
        with patch.object(collector,"pending_players",return_value=["Test Skater"]), \
             patch.object(collector,"active_roster_players",return_value=[]), \
             patch.object(collector,"player_id",return_value=8476461), \
             patch.object(collector,"http_json",return_value=data) as get, \
             patch.object(collector,"datetime",NHLClock), \
             patch.object(collector,"safe_json_write"), \
             patch.object(collector,"upsert_rows",side_effect=write):
            collector.main()
        self.assertEqual(get.call_count,1)
        self.assertEqual(stored["2026020547"],{"home_away":None,"blocked_shots":5})
        self.assertEqual(stored["2026020548"]["home_away"],"away")
        self.assertNotIn("home_away",stored["2026020549"])

if __name__=='__main__':
    unittest.main()
