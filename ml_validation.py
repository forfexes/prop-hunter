"""Offline chronological diagnostics; archive-only evidence cannot authorize a model."""
from collections import Counter, defaultdict
from datetime import datetime, timezone
import re
import numpy as np
from sklearn.linear_model import LogisticRegression
from sklearn.preprocessing import StandardScaler
from sklearn.model_selection import TimeSeriesSplit
from sklearn.metrics import brier_score_loss, log_loss, roc_auc_score


def _utc(value):
    dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if dt.tzinfo is None:
        raise ValueError('timezone required')
    return dt.astimezone(timezone.utc)


def _key(value):
    return ' '.join(str(value or '').lower().split())


def _market_family(market):
    # Strip only a terminal side/line; preserve period and multi-stat qualifiers.
    return re.sub(r'\s+(?:over|under)\s+[+-]?\d+(?:\.\d+)?$', '', market).replace('_', ' ')


def dataset(history, extract, *, with_timeline=False):
    """Use only pregame archived picks with a later terminal settlement timestamp.

    Archive fields are not independently verified quote/result receipts. No new
    source data (including usage, closing prices or mirrors) are imported here.
    The third output remains a list of chronological UTC *fixture* days.
    """
    rows, rejected = [], Counter()
    for entry in history:
        for pick in entry.get('picks', []):
            if pick.get('result') not in ('win', 'loss'):
                continue
            if (pick.get('quote_invalidated') or pick.get('settlement_invalidated')
                    or pick.get('void_reason') or _key(pick.get('status')) in ('void', 'push', 'dnp')):
                rejected['invalidated_or_void'] += 1
                continue
            try:
                issued, kickoff, settled = (_utc(pick.get(k)) for k in
                                           ('created_at', 'commence_time', 'settled_at'))
                if not issued < kickoff < settled:
                    rejected['not_pregame_or_bad_settlement'] += 1
                    continue
                sport, game, player, market = (_key(pick.get(k)) for k in ('sport','game','player','market'))
                if not all((sport, game, player, market)) or pick.get('actual_value') is None:
                    rejected['missing_fixture_or_result'] += 1
                    continue
                odds = float(pick['odds'])
                feats = extract(pick)
                if (feats is None or not np.isfinite(feats).all() or not np.isfinite(odds)
                        or odds <= 1 or float(feats[0]) != odds):
                    raise ValueError('missing or inconsistent archived odds/features')
                fixture = (sport, game, kickoff.isoformat())
                event = _key(pick.get('event_id') or pick.get('game_id'))
                keys = {fixture}
                if event:
                    keys.add((sport, 'event', _key(pick.get('source')), event))
                line = pick.get('line') if pick.get('line') is not None else pick.get('point')
                line = float(line) if line is not None else None
                if line is not None and not np.isfinite(line): raise ValueError('invalid line')
                dedup = (fixture, player, _market_family(market), line, _key(pick.get('direction')))
                prob = pick.get('probability')
                try:
                    prob = float(prob)
                    if not 0 < prob < 1: prob = None
                except (TypeError, ValueError, OverflowError):
                    prob = None
                rows.append((issued, feats, int(pick['result']=='win'), {
                    'issued': issued, 'kickoff': kickoff, 'settled': settled, 'keys': frozenset(keys),
                    'dedup': dedup, 'sport': sport.upper(), 'market': _market_family(market), 'archived_probability': prob,
                    'team_present': bool(_key(pick.get('team'))),
                }))
            except (KeyError, ValueError, TypeError, OverflowError, AttributeError):
                rejected['missing_or_invalid_timestamp_odds_features'] += 1
    # Retain the first archived selection only, even if later prices were recorded.
    rows.sort(key=lambda r: r[0])
    unique, seen = [], set()
    for row in rows:
        key = row[3]['dedup']
        if key in seen:
            rejected['duplicate_fixture_selection'] += 1
            continue
        seen.add(key)
        unique.append(row)
    X = [r[1] for r in unique]
    y = [r[2] for r in unique]
    days = [r[3]['kickoff'].date().isoformat() for r in unique]
    if not with_timeline:
        return X, y, days
    return X, y, days, [r[3] for r in unique], dict(sorted(rejected.items()))


def _fit_calibrated(Xtr, ytr, Xte):
    # The outer fold alone defines the available past: no test rows enter scaler or fit.
    from sklearn.calibration import CalibratedClassifierCV
    base = LogisticRegression(max_iter=500, C=.5)
    try:
        if sum(ytr) >= 5 and len(ytr)-sum(ytr) >= 5:
            cal = CalibratedClassifierCV(base, method='sigmoid', cv=3)
            cal.fit(Xtr, ytr)
            return cal.predict_proba(Xte)[:,1]
    except (ValueError, RuntimeError):
        pass
    base.fit(Xtr, ytr)
    return base.predict_proba(Xte)[:,1]


def _metrics(y, p, b):
    return dict(test_samples=len(y), brier=float(brier_score_loss(y,p)),
                baseline_brier=float(brier_score_loss(y,b)),
                log_loss=float(log_loss(y,p,labels=[0,1])),
                baseline_log_loss=float(log_loss(y,b,labels=[0,1])))


def evaluate(X, y, days, *, timeline=None, rejected=None):
    """Rolling fixture-day holdout with label-availability purge. Shadow only.

    Never returns a deployable model using the archive alone: it has no proof of
    the latest non-live provider quote or independently corroborated final result.
    """
    report = dict(validation_version=2, validated_for_live=False, n_samples=len(y),
                  status='collecting', folds=[], evidence='archive_only_unverified',
                  verified_samples=0, rejected=rejected or {},
                  deployment_blocker='independent_fixture_result_and_latest_prematch_quote_receipts_required')
    if timeline is None or len(timeline) != len(y) or len(X) != len(y) or len(days) != len(y):
        report['deployment_blocker'] = 'missing_aligned_timeline'
        return report,None,None
    report['missing_team'] = sum(not r['team_present'] for r in timeline)
    if len(y)<80 or len(set(y))<2 or len(set(days))<6:
        return report,None,None
    X,y,days = np.asarray(X,dtype=float),np.asarray(y),np.asarray(days)
    unique = sorted(set(days))
    observed,predicted,baseline,indices = [],[],[],[]
    for train,test in TimeSeriesSplit(n_splits=min(5,len(unique)-1)).split(unique):
        train_days=[unique[i] for i in train]; test_days=[unique[i] for i in test]
        original = np.flatnonzero(np.isin(days,train_days)); te = np.flatnonzero(np.isin(days,test_days))
        first_issue = min(timeline[i]['issued'] for i in te)
        test_keys = set().union(*(timeline[i]['keys'] for i in te))
        known = [i for i in original if timeline[i]['settled'] < first_issue]
        tr = np.asarray([i for i in known if timeline[i]['keys'].isdisjoint(test_keys)], dtype=int)
        if len(set(y[tr])) < 2: continue
        scaler=StandardScaler().fit(X[tr])
        p=_fit_calibrated(scaler.transform(X[tr]),y[tr],scaler.transform(X[te]))
        b=np.clip(1/X[te,0],.001,.999)
        observed.extend(y[te]); predicted.extend(p); baseline.extend(b); indices.extend(te)
        report['folds'].append(dict(train_last_day=max(days[tr]),test_first_day=min(test_days),
            first_test_issue=first_issue.isoformat(), last_training_settlement=max(timeline[i]['settled'] for i in tr).isoformat(),
            train_samples=len(tr), test_samples=len(te), purged_unsettled=len(original)-len(known),
            purged_shared_fixture=len(known)-len(tr)))
    if not observed: return report,None,None
    report.update(_metrics(observed,predicted,baseline), status='shadow',
                  auc=float(roc_auc_score(observed,predicted)) if len(set(observed))>1 else .5,
                  baseline='raw_bookmaker_implied_1_over_archived_odds_not_no_vig')
    group_indices=defaultdict(list)
    for j,i in enumerate(indices):
        row=timeline[i]; group_indices[row['sport']].append(j)
    report['by_sport']={}
    Y,P,B=map(np.asarray,(observed,predicted,baseline))
    def scoped_metrics(jj):
        group=_metrics(Y[jj],P[jj],B[jj])
        group['verified_samples']=0
        group['fixture_count']=len({timeline[indices[j]]['dedup'][0] for j in jj})
        paired=[j for j in jj if timeline[indices[j]]['archived_probability'] is not None]
        if paired:
            archived=[timeline[indices[j]]['archived_probability'] for j in paired]
            group['archived_emitted_probability_comparison']={
                'paired_samples':len(paired),
                'archived_brier':float(brier_score_loss(Y[paired],archived)),
                'candidate_brier':float(brier_score_loss(Y[paired],P[paired])),
                'archived_log_loss':float(log_loss(Y[paired],archived,labels=[0,1])),
                'candidate_log_loss':float(log_loss(Y[paired],P[paired],labels=[0,1])),
                'note':'archived emitted probability, not independently verified running model',
            }
        return group
    report['archived_comparison']=scoped_metrics(list(range(len(indices))))
    report['net_return_status']='not_computed_without_verified_exact_prices'

    for key,jj in sorted(group_indices.items()):
        group=scoped_metrics(jj)
        group['markets']={}
        market_indices=defaultdict(list)
        for j in jj: market_indices[timeline[indices[j]]['market']].append(j)
        for market,kk in sorted(market_indices.items()):
            group['markets'][market]=scoped_metrics(kk)
        report['by_sport'][key]=group
    # The old live gate was based on retrospective archived prices, with no
    # latest-quote/identity evidence. Diagnostic scores never activate a model.
    return report,None,None


def evaluate_archive(path='picks_history.json'):
    """Execute the exact production feature extractor without importing collectors."""
    import ast,json
    from pathlib import Path
    tree=ast.parse(Path(__file__).with_name('prophunter_core_1391.py').read_text(encoding='utf-8'))
    fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='_pick_features')
    ns={'datetime':datetime}
    exec(compile(ast.Module(body=[fn],type_ignores=[]),'production-features','exec'),ns)
    X,y,days,timeline,rejected=dataset(json.loads(Path(path).read_text(encoding='utf-8')),ns['_pick_features'],with_timeline=True)
    report,_,_=evaluate(X,y,days,timeline=timeline,rejected=rejected)
    return report


if __name__=='__main__':
    import json
    from pathlib import Path
    report=evaluate_archive()
    Path('prop_hunter_ml_validation.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report,indent=2))
