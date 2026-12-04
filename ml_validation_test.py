from ml_validation import dataset,evaluate
import numpy as np
# Scrambled issue times and invalid historical tips must not contaminate folds.
h=[dict(date='2026-10-02',picks=[dict(result='win',odds=2,pick_id='original-win',created_at='2026-10-02T10:00:00Z'),dict(result='loss',odds=2,quote_invalidated=True)]),dict(date='2026-10-01',picks=[dict(result='loss',odds=2,pick_id='original-loss')])]
X,y,d=dataset(h,lambda p:[p['odds'],0])
assert d==['2026-10-01','2026-10-02'] and y==[0,1]
r,m,s=evaluate(X,y,d);assert not r['validated_for_live'] and m is None
# A genuine predictive signal must pass against uninformative even-money odds.
n=360;y=np.tile([0,1],n//2);X=np.column_stack([np.full(n,2),y]);days=[f'2026-10-{i//15+1:02}' for i in range(n)]
r,m,s=evaluate(X,y,days)
assert r['validated_for_live'] and m is not None
assert all(f['train_last_day']<f['test_first_day'] for f in r['folds'])
# A flat signal must not deploy against the same even-money baseline.
X[:,1]=0
r,m,s=evaluate(X,y,days)
assert not r['validated_for_live'] and m is None
print('ML CHRONOLOGY / INVALIDATION / BASELINE DEPLOYMENT GATE PASSED')

def pick(key, result='win', **fields):
    defaults = dict(pick_id=key, result=result, created_at='2026-10-03T11:00:00Z')
    return dict(defaults, **fields)

picks = [
    pick('missing'), pick('bad-odds', odds='NaN'), pick('invalid-price', odds=1),
    pick('not-observed', odds=2, features={'odds_observed': False}),
    pick('different-columns', odds=1.98, odds_decimal=2.1),
    pick('same', odds=1.8, actual_value=5), pick('same', odds=1.8, actual_value=5),
    pick('different-score', odds=1.9, actual_value=7), pick('different-score', odds=1.9, actual_value=8),
    pick('different-outcome', odds=2.1), pick('different-outcome', 'loss', odds=2.1),
    pick('different-quote', odds=2.1), pick('different-quote', odds=2.2),
    pick('revoked', odds=1.91), pick('revoked', quote_invalidated=True),
    pick('decimal-alias', 'loss', odds_decimal=2.3),
    dict(id=45, result='win', odds=2.2, created_at='2026-10-03T11:00:00Z'),
    dict(dedup_key='exact-dedup', event_id='evt', bookmaker='book', result='loss',
         odds=1.95, created_at='2026-10-03T11:00:00Z'),
    dict(dedup_key='exact-dedup', event_id='evt', bookmaker='BOOK', result='loss',
         odds=1.95, created_at='2026-10-03T11:00:00Z'),
]
X, y, d = dataset([{'picks': picks}], lambda row: [row.get('odds', 2.0), 0])
assert [(xx[0], yy) for xx, yy in zip(X, y)] == [(1.8, 1), (2.3, 0), (1.95, 0)]
assert d == ['2026-10-03'] * 3
assert dataset([{'picks': [pick('price-disagrees-with-extractor', odds=1.85)]}], lambda row: [2., 0]) == ([], [], [])
print('ML OBSERVED ODDS AND EXACT SETTLEMENT CONFLICT GATES PASSED')
