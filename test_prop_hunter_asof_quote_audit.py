from datetime import timedelta
from prop_hunter_asof_quote_audit import audit_quotes


def _pick(**changes):
    return dict(dict(stable='id1', sport='NFL', source='feed', book='book', evt='42',
                     player_name='Player A', market='passing_yards', direction='over', line='20.5',
                     issue_at='2026-11-27T18:30:00Z', kickoff='2026-11-27T19:00:00Z',
                     settled_at='2026-11-27T22:00:00Z', odds='2.10'), **changes)


def _quote(**changes):
    return dict(dict(sport='NFL', source='feed', bookmaker='book', source_event_id='42',
                     player_name='Player A', market_key='passing_yards', direction='over', line=20.5,
                     created_at='2026-11-27T18:00:00Z', commence_time='2026-11-27T19:00:00Z',
                     is_live=False, odds_decimal=2.1), **changes)


def main():
    def reason(why, snapshots, picks=None, **options):
        r = audit_quotes(picks or [_pick()], snapshots, **options)
        assert r['counts'] == {why: len(picks or [_pick()])}, r
        return r
    assert reason('confirmed_latest_price', [_quote()])['confirmed_by_sport'] == {'NFL': 1}
    reason('confirmed_latest_price', [_quote(), _quote(created_at='2026-11-27T18:45:00Z', odds_decimal=2.2)])
    reason('older_price_only', [_quote(), _quote(created_at='2026-11-27T18:05:00Z', odds_decimal=2.2)])
    reason('latest_price_conflict', [_quote(), _quote(odds_decimal=2.2)])
    reason('missing_exact_quote_key', [_quote(bookmaker='another_book'), _quote(player_name='Player À')])
    reason('missing_preissue_quote', [_quote(created_at='2026-11-27T18:00:00'),
                                     _quote(is_live=True), _quote(odds_observed=False),
                                     _quote(commence_time='2026-11-27T19:08:00Z')])
    reason('invalid_pick_clocks', [_quote()], [_pick(settled_at='2026-11-27T18:55:00Z')])
    reason('missing_or_duplicate_pick_id', [_quote()], [_pick(), _pick()])
    reason('quote_too_old', [_quote()], freshness=timedelta(minutes=15))
    print('PASS: 9 exact read-only replay scenarios')

if __name__ == '__main__':
    main()
