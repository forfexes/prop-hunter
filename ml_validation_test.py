from ml_validation import dataset,evaluate
import numpy as np
# Scrambled issue times and invalid historical tips must not contaminate folds.
h=[dict(date='2026-10-02',picks=[dict(result='win',odds=2,created_at='2026-10-02T10:00:00Z'),dict(result='loss',odds=2,quote_invalidated=True)]),dict(date='2026-10-01',picks=[dict(result='loss',odds=2)])]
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


# Actual prediction entrypoint, without loading models or initializing collectors.
import ast
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

source=Path("prophunter_core_1391.py").read_text()
names={"_pick_features","ml_predict_proba","blend_with_ml"}
nodes=[n for n in ast.parse(source).body if isinstance(n,ast.FunctionDef) and n.name in names]
assert {n.name for n in nodes} == names
class Scaler:
    def __init__(self,bad=False): self.bad=bad; self.calls=0
    def transform(self,X):
        self.calls+=1
        return np.full_like(X,np.nan) if self.bad else X
class Model:
    def __init__(self,p): self.p=p; self.calls=0
    def predict_proba(self,X):
        self.calls+=1
        return np.array([[1-self.p,self.p]])
pick=SimpleNamespace(odds=2.,stake=1.,tier=1,direction="over",edge_pct=4.)
log=SimpleNamespace(debug=lambda *a,**kw:None)
def run_payload(payload):
    ns=dict(Pick=SimpleNamespace,datetime=datetime,timezone=timezone,
            load_ml_model=lambda:payload,ML_BLEND_WEIGHT=.2,log=log)
    exec(compile(ast.Module(body=nodes,type_ignores=[]),"prediction-core","exec"),ns)
    return ns
for auc in (float("nan"),float("inf"),-float("inf"),1.01,0.51,None,True):
    scaler,model=Scaler(),Model(.6)
    ns=run_payload(dict(validated_for_live=True,auc=auc,scaler=scaler,model=model))
    assert ns["ml_predict_proba"](pick,"NBA") is None, auc
    assert scaler.calls==model.calls==0
for prob in (float("nan"),float("inf"),-float("inf"),-0.01,1.01):
    ns=run_payload(dict(validated_for_live=True,auc=.62,scaler=Scaler(),model=Model(prob)))
    assert ns["ml_predict_proba"](pick,"NBA") is None, prob
    assert ns["blend_with_ml"](pick,.55,"NBA")==.55
for prob in (0.,.6,1.):
    ns=run_payload(dict(validated_for_live=True,auc=.62,scaler=Scaler(),model=Model(prob)))
    assert ns["ml_predict_proba"](pick,"NBA")==prob
model=Model(.6)
ns=run_payload(dict(validated_for_live=True,auc=.62,scaler=Scaler(bad=True),model=model))
assert ns["ml_predict_proba"](pick,"NBA") is None and model.calls==0
scaler,model=Scaler(),Model(.6)
ns=run_payload(dict(validated_for_live=True,auc=.62,scaler=scaler,model=model))
bad=SimpleNamespace(**vars(pick));bad.odds=float("nan")
assert ns["ml_predict_proba"](bad,"NBA") is None and scaler.calls==model.calls==0
print("ML RUNTIME FINITE METRIC/FEATURE/PROBABILITY GATE PASSED")
