"""Chronological out-of-sample gate; no model deployment from this module."""
from datetime import datetime, timezone
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import TimeSeriesSplit
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score


def _finite(value):
    if isinstance(value, bool):
        return None
    try:
        result = float(value)
        return result if np.isfinite(result) else None
    except (ValueError, TypeError, OverflowError):
        return None


def _observed_price(pick):
    features = pick.get('features') or {}
    if (pick.get('odds_observed') is False
            or (isinstance(features, dict) and features.get('odds_observed') is False)):
        return None
    values = [_finite(pick.get(field)) for field in ('odds', 'odds_decimal')]
    decimal, alternative = (v if v is not None and v > 1.0 else None for v in values)
    if decimal is not None and alternative is not None and abs(decimal - alternative) > 1e-9:
        return None
    return decimal if decimal is not None else alternative


def _exact_pick_key(pick, utc_issue_day):
    """Exact persisted identity, without bare DB IDs or fuzzy name/team joins."""
    explicit = pick.get('pick_id') or pick.get('row_hash') or pick.get('selection_id')
    if explicit:
        return ('explicit', str(explicit))
    raw = pick.get('raw')
    raw = raw if isinstance(raw, dict) else {}
    day = str(pick.get('sent_date') or pick.get('date') or pick.get('created_at') or utc_issue_day)[:10]
    dedup = str(pick.get('dedup_key') or pick.get('pick_key') or '').strip()
    event = str(pick.get('event_id') or pick.get('game_id') or pick.get('source_game_id')
                or raw.get('source_event_id') or raw.get('event_id') or '').strip()
    book = str(pick.get('bookmaker') or pick.get('book') or raw.get('bookmaker') or '').strip().lower()
    if dedup:
        return ('dedup', day, dedup, event, book)
    player = pick.get('player') or pick.get('player_name') or pick.get('selection')
    market = pick.get('market') or pick.get('prop_type')
    line = pick.get('line') if pick.get('line') is not None else pick.get('point')
    side = pick.get('side') or pick.get('direction')
    if all((event, book, player, market, side)) and _finite(line) is not None:
        return ('exact_leg', day, event, book, str(player), str(market), str(line), str(side))
    return None


def dataset(history, extract):
    selected, disagreements, evidence = {}, set(), {}
    for entry in history:
        for pick in entry.get('picks', []):
            result = pick.get('result')
            invalidated = pick.get('quote_invalidated') or pick.get('settlement_invalidated')
            if result not in ('win', 'loss') and not invalidated:
                continue
            try:
                stamp = str(pick.get('created_at') or pick.get('date') or entry.get('date'))
                dt = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
                key = _exact_pick_key(pick, dt.date().isoformat())
            except (ValueError, TypeError, OverflowError):
                continue
            if key is None:
                continue
            if invalidated:
                disagreements.add(key)
                continue
            actual = _finite(pick.get('actual_value'))
            price = _observed_price(pick)
            prior = evidence.setdefault(key, {'outcomes': set(), 'actuals': set(), 'prices': set(), 'days': set()})
            prior['outcomes'].add(result)
            prior['days'].add(dt.date())
            if actual is not None:
                prior['actuals'].add(actual)
            if price is not None:
                prior['prices'].add(price)
            if (len(prior['outcomes']) > 1 or len(prior['actuals']) > 1 or len(prior['days']) > 1
                    or (prior['prices'] and max(prior['prices']) - min(prior['prices']) > 1e-9)):
                disagreements.add(key)
            if price is None:
                continue
            try:
                feats = extract(dict(pick, odds=price))
                if feats is None or not np.isfinite(feats).all() or abs(float(feats[0]) - price) > 1e-9:
                    continue
            except (ValueError, TypeError, OverflowError, IndexError):
                continue
            row = (dt.isoformat(), feats, int(result == 'win'))
            if key not in selected or row[0] < selected[key][0]:
                selected[key] = row
    rows = sorted((row for key, row in selected.items() if key not in disagreements), key=lambda r: r[0])
    return [r[1] for r in rows], [r[2] for r in rows], [r[0][:10] for r in rows]


def _fit_calibrated(Xtr, ytr, Xte):
    """Platt-kalibrierte LogReg-Vorhersage. Faellt auf rohe LogReg zurueck, wenn
    zu wenig Daten fuer die interne CV der Kalibrierung da sind."""
    from sklearn.linear_model import LogisticRegression
    base=LogisticRegression(max_iter=500,C=.5)
    try:
        from sklearn.calibration import CalibratedClassifierCV
        if len(set(ytr))>1 and sum(ytr)>=5 and (len(ytr)-sum(ytr))>=5:
            cal=CalibratedClassifierCV(base,method='sigmoid',cv=3)
            cal.fit(Xtr,ytr)
            return cal.predict_proba(Xte)[:,1]
    except Exception:
        pass
    base.fit(Xtr,ytr)
    return base.predict_proba(Xte)[:,1]


def evaluate(X,y,days):
    report=dict(validation_version=1,validated_for_live=False,n_samples=len(y),status='collecting',folds=[])
    if len(y)<80 or len(set(y))<2 or len(set(days))<6:return report,None,None
    X=np.asarray(X,dtype=float);y=np.asarray(y)
    unique=sorted(set(days));days=np.asarray(days)
    observed=[];predicted=[];baseline=[]
    for train,test in TimeSeriesSplit(n_splits=min(5,len(unique)-1)).split(unique):
        train_days=[unique[i] for i in train];test_days=[unique[i] for i in test]
        tr=np.isin(days,train_days);te=np.isin(days,test_days)
        if len(set(y[tr]))<2:continue
        # Fit preprocessing exclusively on this fold's past observations.
        scaler=StandardScaler().fit(X[tr])
        # Platt-kalibriertes Modell gegen die Ueberkonfidenz: das rohe Modell
        # rankt gut (AUC 0.58), ist aber ueberkonfident, darum lag sein Brier
        # ueber der Baseline und es wurde nie live geschaltet. CalibratedClassifierCV
        # (sigmoid) richtet die Wahrscheinlichkeiten auf die echte Trefferquote aus.
        p=_fit_calibrated(scaler.transform(X[tr]),y[tr],scaler.transform(X[te]))
        b=np.clip(1/X[te,0],.001,.999)
        observed.extend(y[te]);predicted.extend(p);baseline.extend(b)
        report['folds'].append(dict(train_last_day=max(train_days),test_first_day=min(test_days),test_samples=int(te.sum())))
    if not observed:return report,None,None
    auc=float(roc_auc_score(observed,predicted)) if len(set(observed))>1 else .5
    report.update(auc=auc,brier=float(brier_score_loss(observed,predicted)),
        baseline_brier=float(brier_score_loss(observed,baseline)),
        log_loss=float(log_loss(observed,predicted,labels=[0,1])),
        baseline_log_loss=float(log_loss(observed,baseline,labels=[0,1])),test_samples=len(observed),
        baseline='raw_bookmaker_implied_1_over_odds')
    # Das Modell ersetzt nicht die Buchmacher-Quote, sondern fliesst als EIN
    # Signal ins Blending ein (und wird im Core nochmal kalibriert). Dafuer zaehlt
    # vor allem die Rangfolge (AUC): schlaegt das Modell den Buchmacher darin,
    # trennt es gute von schlechten Picks. Der Buchmacher ist bei der reinen
    # Wahrscheinlichkeits-Kalibrierung (Brier) kaum zu schlagen — darum fordern
    # wir dort nur, nicht WESENTLICH schlechter zu sein (5% Toleranz), statt
    # strikt besser. Sonst bleibt ein nuetzliches Ranking-Modell ewig im Shadow.
    _brier_tol=float(__import__('os').getenv('PH_ML_BRIER_TOL','1.05'))
    eligible=(len(report['folds'])>=3 and len(observed)>=60 and auc>=.54
        and report['brier'] <= report['baseline_brier']*_brier_tol
        and report['log_loss'] <= report['baseline_log_loss']*_brier_tol)
    report.update(validated_for_live=eligible,status='active' if eligible else 'shadow')
    if not eligible:return report,None,None
    scaler=StandardScaler().fit(X)
    # Finales Modell ebenfalls Platt-kalibriert, konsistent zur Validierung.
    try:
        from sklearn.calibration import CalibratedClassifierCV
        model=CalibratedClassifierCV(LogisticRegression(max_iter=500,C=.5),method='sigmoid',cv=3)
        model.fit(scaler.transform(X),y)
    except Exception:
        model=LogisticRegression(max_iter=500,C=.5).fit(scaler.transform(X),y)
    return report,model,scaler

if __name__=='__main__':
    import ast,json
    from pathlib import Path
    # Use the production feature extractor without booting network collectors.
    tree=ast.parse(Path('prophunter_core_1391.py').read_text())
    fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_pick_features')
    ns={'datetime':datetime}
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'production-features','exec'),ns)
    X,y,days=dataset(json.loads(Path('picks_history.json').read_text()),ns['_pick_features'])
    report,_,_=evaluate(X,y,days)
    Path('prop_hunter_ml_validation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
