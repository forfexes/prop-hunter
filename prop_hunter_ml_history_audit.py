"""Offline aggregate audit of PROP HUNTER history. No model promotion or writes.

Reads only a supplied complete local picks_history JSON. The feature mirror
matches public Main a96858125c52fe19b2ee962398df1b1cfcec0452's
_pick_features; it is not a replacement for the production model.
"""
import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import json
import math
import re
from pathlib import Path


FEATURES = ("odds", "stake", "tier", "is_under", "is_mlb", "is_nba",
            "is_wnba", "weekday", "hour", "edge")


def feature_mirror(p):
    """Mirror legacy production feature semantics for audit only."""
    try:
        odds = float(p.get("odds", 2.0) or 2.0)
        stake = float(p.get("stake", 0.5) or 0.5)
        tier = 2 if "stabil" in str(p.get("tier","")).lower() else 1
        direction = (p.get("direction") or "over").lower()
        is_under = 1.0 if direction == "under" else 0.0
        sport = (p.get("sport") or "").upper()
        is_mlb = 1.0 if sport == "MLB" else 0.0
        is_nba = 1.0 if "NBA" in sport else 0.0
        is_wnba = 1.0 if "WNBA" in sport else 0.0
        created = p.get("created_at") or p.get("date") or ""
        weekday = hour = 0
        try:
            dt = datetime.fromisoformat(str(created).replace("Z","+00:00")) if "T" in str(created) else datetime.strptime(created,"%Y-%m-%d")
            weekday = dt.weekday(); hour = getattr(dt,"hour",17)
        except Exception:
            pass
        edge = float(p.get("edge_pct", 0) or 0)
        return [odds, stake, tier, is_under, is_mlb, is_nba, is_wnba, weekday, hour, edge]
    except Exception:
        return None


def _instant(value, *, assume_utc=False):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            if not assume_utc:
                return None
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _opaque_id(value):
    """Bounded opaque ID presence only, not an official identity proof."""
    if type(value) is int:
        # Avoid converting arbitrary-size integers to private/loggable strings.
        if not 0 < value < 10**128:
            return None
        return str(value)
    if type(value) is str and 1 <= len(value) <= 128:
        if (value == value.strip()
                and value.lower() not in {"none", "null", "nan", "unknown"}
                and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}", value)
                and (not value.isdigit() or int(value)>0)):
            return value
    return None


def _stored_odds(value):
    if type(value) not in (int,float):
        return False
    try:
        return math.isfinite(value) and value>1
    except (ValueError,TypeError,OverflowError):
        return False


def _label_status(pick, issue, asof):
    if issue is None:
        return "issue_timestamp_missing_or_naive"
    if issue > asof:
        return "issue_after_audit"
    value = pick.get("settled_at")
    if not value:
        return "label_timestamp_missing"
    settled = _instant(value)
    if settled is None:
        return "label_timestamp_invalid_or_naive"
    if settled <= issue:
        return "label_not_after_issue"
    if settled > asof:
        return "label_after_audit"
    return "stored_timestamps_valid"


def _grouped_folds(days):
    # TimeSeriesSplit's default expanding-day window, not row-wise CV.
    unique = sorted(set(days))
    if len(unique) < 6:
        return
    splits = min(5, len(unique)-1)
    test_size = len(unique)//(splits+1)
    for start in range(len(unique)-splits*test_size, len(unique), test_size):
        yield set(unique[:start]), set(unique[start:start+test_size])


def _raw_probability(odds):
    return min(.999,max(.001,1.0/odds))


def _odds_only_predict(training, testing):
    # Ephemeral odds-only sigmoid calibration. No fitted object returned or saved.
    from sklearn.linear_model import LogisticRegression
    def x(row):
        probability = _raw_probability(row["features"][0])
        return [math.log(probability/(1-probability))]
    model = LogisticRegression(max_iter=500,C=.5)
    model.fit([x(r) for r in training],[r["y"] for r in training])
    return [float(v) for v in model.predict_proba([x(r) for r in testing])[:,1]]


def _auc(y, probability):
    positives=sum(y)
    negatives=len(y)-positives
    if not positives or not negatives:
        return None
    # Mann-Whitney ranking with average ranks for exact probability ties.
    ranked=sorted(zip(probability,y))
    positive_rank_sum=0.0
    i=0
    while i<len(ranked):
        j=i+1
        while j<len(ranked) and ranked[j][0]==ranked[i][0]:
            j+=1
        average_rank=(i+1+j)/2
        positive_rank_sum+=average_rank*sum(label for _,label in ranked[i:j])
        i=j
    return (positive_rank_sum-positives*(positives+1)/2)/(positives*negatives)


def _metrics(y, probability):
    clipped = [min(1-1e-15,max(1e-15,v)) for v in probability]
    return {
        "auc": _auc(y,probability),
        "brier": sum((p-v)**2 for p,v in zip(probability,y))/len(y),
        "log_loss": -sum(v*math.log(p)+(1-v)*math.log(1-p) for p,v in zip(clipped,y))/len(y),
    }


def audit(history, asof):
    """Aggregate reports only; all stored timestamps are unverified attestations."""
    if (type(history) is not list or not isinstance(asof, datetime)
            or asof.tzinfo is None or asof.utcoffset() is None):
        raise ValueError("Complete local JSON history and explicit aware as-of required")
    asof = asof.astimezone(timezone.utc)
    exclusions, missing, label_counts = Counter(), Counter(), Counter()
    rows=[]
    game_days, event_days = defaultdict(set), defaultdict(set)
    for entry in history:
        if not isinstance(entry, dict) or not isinstance(entry.get("picks", []), list):
            raise ValueError("Invalid history entry/picks shape")
        for pick in entry.get("picks", []):
            if not isinstance(pick, dict):
                raise ValueError("Invalid pick shape")
            if pick.get("result") not in ("win","loss"):
                exclusions["not_win_loss"]+=1;continue
            if pick.get("quote_invalidated") or pick.get("settlement_invalidated"):
                exclusions["invalidated"]+=1;continue
            stamp = pick.get("created_at") or pick.get("date") or entry.get("date")
            legacy_issue = _instant(stamp,assume_utc=True)
            feats=feature_mirror(pick)
            if legacy_issue is None or feats is None or not all(math.isfinite(x) for x in feats) or not feats[0]>1:
                exclusions["legacy_invalid_date_or_features"]+=1;continue
            issue = _instant(pick.get("created_at"))
            status = _label_status(pick,issue,asof)
            label_counts[status]+=1
            features=pick.get("features") if isinstance(pick.get("features"),dict) else {}
            for name in ("odds","edge_pct","tier","stake"):
                if pick.get(name) is None:
                    missing[name+"_missing_or_null"]+=1
                    if features.get(name) is not None:
                        missing[name+"_nested_only"]+=1
            day=legacy_issue.date().isoformat()
            # Presence of an opaque game/event ID is not proof of a canonical namespace.
            game_id=pick.get("game_id")
            event_values=[v for v in (pick.get("source_event_id"),features.get("source_event_id")) if v is not None]
            game_key=None
            event_key=None
            sport=(pick.get("sport") or "unknown").upper()  # legacy extractor already checks sport string shape
            opaque_game=_opaque_id(game_id)
            if opaque_game is not None:
                game_key=(sport,opaque_game)
                game_days[game_key].add(day)
                missing["top_level_game_id_present"]+=1
            else:
                missing["top_level_game_id_missing"]+=1
                if game_id is not None:
                    missing["top_level_game_id_invalid"]+=1
            opaque_events=[_opaque_id(v) for v in event_values]
            if opaque_events and all(v is not None for v in opaque_events) and len(set(opaque_events))==1:
                event_key=(sport,opaque_events[0])
                event_days[event_key].add(day)
                missing["source_event_id_present"]+=1
            else:
                missing["source_event_id_missing"]+=1
                if event_values:
                    missing["source_event_id_invalid_or_conflicting"]+=1
            if features.get("odds_observed") is True and features.get("price_type")=="bookmaker":
                missing["nested_observed_bookmaker_flag_present"]+=1
            else:
                missing["nested_observed_bookmaker_flag_unverified"]+=1
            odds=pick.get("odds")
            stored_odds=_stored_odds(odds)
            if not stored_odds:
                missing["unsafe_or_defaulted_odds_excluded_from_comparison"]+=1
            rows.append({"day":day,"features":feats,"y":int(pick["result"]=="win"),
                         "label_status":status,"settled":_instant(pick.get("settled_at")),
                         "stored_odds":stored_odds,"game_key":game_key,"event_key":event_key})
    day_sizes=Counter(r["day"] for r in rows)
    constants=[name for j,name in enumerate(FEATURES)
               if rows and len({r["features"][j] for r in rows})==1]
    report={"mode":"offline_aggregate_diagnostics_only",
            "source_authentication":"not_verified_by_audit",
            "timestamp_scope":"stored_aware_timestamps_only_not_independently_verified",
            "issue_day_basis":"UTC_created_at_for_strict_comparison_legacy_fallback_days_diagnostic_only",
            "event_level_grouping_verified":False,
            "as_of_utc":asof.isoformat(),
            "legacy_eligible":len(rows),"excluded_before_legacy_dataset":dict(sorted(exclusions.items())),
            "stored_label_availability":dict(sorted(label_counts.items())),
            "feature_missing_and_id_presence":dict(sorted(missing.items())),
            "zero_variance_features":constants,
            "issue_day_groups":len(day_sizes),
            "largest_issue_day_group":max(day_sizes.values(),default=0),
            "opaque_top_game_ids_seen_across_days":sum(len(v)>1 for v in game_days.values()),
            "opaque_source_event_ids_seen_across_days":sum(len(v)>1 for v in event_days.values()),
            "folds":[],"odds_only_comparison":None}
    if len(rows)<80 or len(day_sizes)<6 or len({r["y"] for r in rows})<2:
        report["comparison_status"]="insufficient_legacy_sample"
        return report
    observed, raw, calibrated=[],[],[]
    for train_days,test_days in _grouped_folds(day_sizes):
        train=[r for r in rows if r["day"] in train_days]
        test=[r for r in rows if r["day"] in test_days]
        cutoff=datetime.fromisoformat(min(test_days)).replace(tzinfo=timezone.utc)
        available=[r for r in train if r["label_status"]=="stored_timestamps_valid" and r["settled"]<cutoff]
        testing=[r for r in test if r["label_status"]=="stored_timestamps_valid" and r["stored_odds"]]
        # Matching opaque identifiers do not establish a canonical fixture,
        # but defensively hold them from calibration training across days.
        test_games={r["game_key"] for r in test if r["game_key"] is not None}
        test_events={r["event_key"] for r in test if r["event_key"] is not None}
        overlap=lambda r: r["game_key"] in test_games or r["event_key"] in test_events
        training=[r for r in available if r["stored_odds"] and not overlap(r)]
        fold={"train_last_day":max(train_days),"test_first_day":min(test_days),
              "day_overlap":len(train_days&test_days),
              "train_legacy_rows":len(train),"test_legacy_rows":len(test),
              "train_labels_available_before_cutoff":len(available),
              "train_available_but_opaque_id_overlap":sum(overlap(r) for r in available),
              "train_comparison_rows":len(training),
              "train_known_labels_not_available_before_cutoff":sum(r["label_status"]=="stored_timestamps_valid" and r["settled"]>=cutoff for r in train),
              "train_unverified_timestamp_rows":sum(r["label_status"]!="stored_timestamps_valid" for r in train),
              "test_valid_stored_timestamp_rows":sum(r["label_status"]=="stored_timestamps_valid" for r in test),
              "test_stored_odds_and_timestamp_rows":len(testing),"comparison_samples":0}
        report["folds"].append(fold)
        classes=Counter(r["y"] for r in training)
        if min(classes.get(0,0),classes.get(1,0))<5 or not testing:
            fold["comparison_skipped"]="insufficient_available_training_labels_or_test_rows";continue
        try:
            values=_odds_only_predict(training,testing)
        except (ImportError,ValueError,RuntimeError):
            fold["comparison_skipped"]="calibration_unavailable";continue
        if len(values)!=len(testing) or not all(math.isfinite(x) and 0<=x<=1 for x in values):
            fold["comparison_skipped"]="invalid_calibration";continue
        observed.extend(r["y"] for r in testing)
        raw.extend(_raw_probability(r["features"][0]) for r in testing)
        calibrated.extend(values)
        fold["comparison_samples"]=len(testing)
    if observed:
        report["comparison_status"]="descriptive_only"
        report["odds_only_comparison"]={"same_test_samples":len(observed),
                                        "raw_stored_implied":_metrics(observed,raw),
                                        "calibrated_odds_only":_metrics(observed,calibrated)}
    else:
        report["comparison_status"]="no_comparable_folds"
    return report


def _unique_json_keys(pairs):
    out={}
    for key,value in pairs:
        if key in out:
            raise ValueError("duplicate JSON object field")
        out[key]=value
    return out


def _invalid_json_constant(_):
    raise ValueError("nonfinite JSON constant")


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("history",type=Path)
    parser.add_argument("--as-of",required=True,help="UTC audit timestamp")
    args=parser.parse_args(argv)
    asof=_instant(args.as_of)
    if asof is None:
        parser.error("as-of must include a valid timezone")
    try:
        with args.history.open("r",encoding="utf-8") as f:
            history=json.load(f,object_pairs_hook=_unique_json_keys,parse_constant=_invalid_json_constant)
        report=audit(history,asof)
    except (OSError,ValueError,TypeError,OverflowError):
        parser.error("invalid or unreadable local history")
    print(json.dumps(report,indent=2,sort_keys=True,allow_nan=False))


if __name__=="__main__":
    main()
