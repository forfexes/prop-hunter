import json
from pathlib import Path
from unittest.mock import patch

import prop_hunter_pending_audit as audit

PICK = {'pick_key': 'test-pick', 'player_name': 'Example Player', 'league': 'NBA',
        'date': '2026-07-01', 'market': 'points Under 10.5',
        'game_id': 'source-123', 'commence_time': '2026-07-01T18:00:00Z',
        'game': 'Away Team @ Home Team'}
REVIEW = {'status': 'did_not_play', 'league': 'NBA', 'player': 'Example Player',
          'quoted_game_id': 'source-123', 'quoted_kickoff': PICK['commence_time'],
          'quoted_game': PICK['game'], 'official_game_id': 'official-123',
          'source_url': 'https://www.nba.com/game/example/box-score'}

def test_pending_run_reports_dnp_without_recording_a_settlement(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PH_AUTO_VOID_STALE', '1')
    monkeypatch.setenv('PH_REVIEWED_PARTICIPATION_JSON', json.dumps({audit.pick_id(PICK): REVIEW}))
    with patch.object(audit, 'select_settlement_picks', return_value=[PICK]), \
         patch.object(audit, 'select_rows', return_value=[]), \
         patch.object(audit, '_load_relevant_gamelogs', return_value=[]), \
         patch.object(audit, 'persist_settlements') as settle:
        audit.main()
        settle.assert_not_called()
    item = json.loads(Path('prop_hunter_pending_audit.json').read_text())['picks'][0]
    assert item['reason'] == 'confirmed_did_not_play'
    assert item['evidence']['bookmaker_settlement'] == 'unverified'

def test_missing_or_mismatched_evidence_stays_open():
    assert audit.classify(PICK, [], {}) == 'no_unique_official_game'
    for key, value in [('quoted_game_id', 'other'), ('quoted_kickoff', 'other'),
                       ('player', 'Other Player'), ('league', 'WNBA'),
                       ('quoted_game', 'Home Team @ Away Team'), ('official_game_id', ''),
                       ('source_url', 'https://www.nba.com.evil.example/game/example')]:
        reviews = {audit.pick_id(PICK): dict(REVIEW, **{key: value})}
        assert audit.classify(PICK, [], {}, reviews) == 'no_unique_official_game'

def test_verified_played_zero_takes_precedence_and_is_not_dnp():
    with patch.object(audit, 'find_gamelog', return_value={'points': 0}), \
         patch.object(audit, 'stat_value', return_value=0):
        assert audit.classify(PICK, [], {}, {audit.pick_id(PICK): REVIEW}) == 'ready_to_settle'


def test_combo_audit_records_own_legs_without_parent_fixture_or_settlement(tmp_path, monkeypatch):
    combo = dict(PICK, player_name='First + Second', market='2-Leg SAFE', pick_type='betbuilder',
                 leg_details=[{'player': 'First', 'market': 'points Over 10.5',
                               'event_id': 'leg-1', 'game': 'A @ B', 'commence_time': '2026-07-01T18:00:00Z'},
                              {'player': 'Second', 'market': 'rebounds Under 5.5'}, None])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv('PH_AUTO_VOID_STALE', '0')
    with patch.object(audit, 'select_settlement_picks', return_value=[combo]), \
         patch.object(audit, 'select_rows', return_value=[]), \
         patch.object(audit, '_load_relevant_gamelogs', return_value=[]), \
         patch.object(audit, 'persist_settlements') as settle:
        audit.main()
        settle.assert_not_called()
    item = json.loads(Path('prop_hunter_pending_audit.json').read_text())['picks'][0]
    assert item['reason'] == 'awaiting_combo_legs'
    evidence = item['evidence']
    assert evidence['leg_count'] == 3
    assert evidence['quoted_legs'][0]['quoted_game_id'] == 'leg-1'
    assert evidence['quoted_legs'][0]['quoted_game'] == 'A @ B'
    assert evidence['quoted_legs'][1]['quoted_game_id'] is None
    assert evidence['quoted_legs'][1]['quoted_game'] is None
    assert evidence['quoted_legs'][1]['quoted_kickoff'] is None
    assert evidence['quoted_legs'][2] == {'position': 3, 'malformed_leg': True}
