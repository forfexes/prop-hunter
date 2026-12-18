"""Offline chronology/eligibility regressions, using explicitly synthetic QA picks."""
from datetime import datetime, timedelta, timezone
from ml_validation import dataset,evaluate
import numpy as np

start=datetime(2026,10,1,tzinfo=timezone.utc)

def qa_pick(i, **overrides):
    issue=start+timedelta(days=i//15,hours=10)
    vals=dict(created_at=issue.isoformat(), commence_time=(issue+timedelta(hours=1)).isoformat(),
        settled_at=(issue+timedelta(hours=3)).isoformat(), sport='NBA', game='QA A @ QA B',
        event_id=f'QA-{i//15}', player=f'QA-{i}', market='points over 1.5', line=1.5, direction='over',
        odds=2.0, actual_value=2 if i%2 else 1, result='win' if i%2 else 'loss')
    return dict(vals,**overrides)

# Reject post-kickoff bets, impossible settlement, missing timestamps, void, duplicates and invalidation.
p=qa_pick(0)
invalid=[dict(p,created_at=p['commence_time']),dict(p,settled_at=p['created_at']),
         dict(p,settled_at=None),dict(p,quote_invalidated=True),dict(p,void_reason='DNP'),dict(p)]
X,y,d,t,rejected=dataset([{'picks':[p]+invalid}],lambda p:[p['odds'],0],with_timeline=True)
assert y==[0] and sum(rejected.values())==6,rejected
assert evaluate(X,y,d,timeline=t)[0]['validated_for_live'] is False

# A candidate can score well, but neither synthetic targets nor unchecked archive odds activate it.
# Deliberately defer settlement of one pick across the holdout boundary for each week.
picks=[qa_pick(i) for i in range(360)]
for i in range(0,360,15):
    picks[i]['settled_at']=(datetime.fromisoformat(picks[i]['commence_time'])+timedelta(days=10)).isoformat()
X,y,days,t,rejected=dataset([{'picks':picks}],lambda p:[p['odds'],int(p['player'].split('-')[1])%2],with_timeline=True)
r,m,s=evaluate(X,y,days,timeline=t,rejected=rejected)
assert r['status']=='shadow' and r['brier']<r['baseline_brier'] and m is None and s is None
assert not r['validated_for_live'] and r['verified_samples']==0
assert sum(f['purged_unsettled'] for f in r['folds'])>0
for fold in r['folds']:
    assert datetime.fromisoformat(fold['last_training_settlement'])<datetime.fromisoformat(fold['first_test_issue'])
    assert fold['train_last_day']<fold['test_first_day']
# A provider event identifier repeated across the boundary is purged as well.
t[1]['keys'] = t[1]['keys'] | t[-1]['keys']
r,m,s=evaluate(X,y,days,timeline=t)
assert sum(f['purged_shared_fixture'] for f in r['folds'])>0
# Without precise aligned timeline the gate fails closed.
r,m,s=evaluate(X,y,days);assert not r['validated_for_live'] and m is None and not r['folds']
print('PASS: pregame, void/duplicate, label-availability purge, missing timeline, archive-only shadow gate')
