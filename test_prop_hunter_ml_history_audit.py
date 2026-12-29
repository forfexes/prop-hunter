"""Synthetic audit fixtures only. No real history or network."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import math
import unittest
from unittest.mock import patch

import prop_hunter_ml_history_audit as a


BASE=datetime(2026,1,1,12,tzinfo=timezone.utc)
ASOF=BASE+timedelta(days=60)


def pick(day=0,index=0,delay=1,**change):
    issue=BASE+timedelta(days=day,minutes=index)
    p=dict(created_at=issue.isoformat(),date=issue.date().isoformat(),
           settled_at=(issue+timedelta(days=delay)).isoformat(),
           result="win" if index%2 else "loss",odds=2.0+(index%3)/5,
           stake=.5,sport="NBA",direction="over")
    p.update(change)
    return p


def history(days=12,each=10):
    return [{"date":(BASE+timedelta(days=d)).date().isoformat(),
             "picks":[pick(d,i,delay=4 if i%3==0 else .25) for i in range(each)],
             "kombis":[{"result":"win","odds":100}]} for d in range(days)]


class AuditTests(unittest.TestCase):
    def test_missing_defaults_and_label_status(self):
        rows=[pick(index=0,features={"edge_pct":.1,"tier":"stabil"}),
              pick(index=1,settled_at=None),
              pick(index=2,settled_at="2026-01-02T12:00:00"),
              pick(index=3,settled_at="2025-12-31T12:00:00Z"),
              pick(index=4,settled_at=(ASOF+timedelta(days=1)).isoformat()),
              pick(index=5,created_at="2026-01-01"),
              pick(index=6,created_at=(ASOF+timedelta(days=1)).isoformat()),
              pick(index=7,result="pending"),pick(index=8,quote_invalidated=True),
              pick(index=9,odds="bad")]
        r=a.audit([{"date":"2026-01-01","picks":rows}],ASOF)
        self.assertEqual(r["legacy_eligible"],7)
        self.assertEqual(r["stored_label_availability"],{
            "issue_after_audit":1,"issue_timestamp_missing_or_naive":1,
            "label_after_audit":1,"label_not_after_issue":1,
            "label_timestamp_invalid_or_naive":1,"label_timestamp_missing":1,
            "stored_timestamps_valid":1})
        self.assertEqual(r["feature_missing_and_id_presence"]["edge_pct_missing_or_null"],7)
        self.assertEqual(r["feature_missing_and_id_presence"]["edge_pct_nested_only"],1)
        self.assertIn("edge",r["zero_variance_features"])
        self.assertIn("tier",r["zero_variance_features"])
        self.assertFalse(r["event_level_grouping_verified"])

    def test_feature_mirror_legacy_defaults_not_new_training_values(self):
        self.assertEqual(a.feature_mirror(dict(odds=2,stake=0,features={"edge_pct":.1},date="2026-01-01")),
                         [2.0,.5,1,0.,0.,0.,0.,3,0,0.])
        self.assertEqual(a.feature_mirror(dict(odds=2,stake=.8,tier="stabil",edge_pct=.12,sport="WNBA",
                                                direction="under",created_at="2026-01-01T17:12:00Z")),
                         [2.,.8,2,1.,0.,1.,1.,3,17,.12])

    def test_actual_odds_calibration_compares_same_rows_and_no_mutation(self):
        rows=history()
        before=deepcopy(rows)
        r=a.audit(rows,ASOF)
        self.assertEqual(rows,before)
        self.assertEqual(r["legacy_eligible"],120)
        self.assertEqual(r["comparison_status"],"descriptive_only")
        self.assertEqual(r["issue_day_groups"],12)
        self.assertEqual(r["largest_issue_day_group"],10)
        self.assertEqual(len(r["folds"]),5)
        self.assertTrue(all(f["day_overlap"]==0 for f in r["folds"]))
        self.assertTrue(any(f["train_known_labels_not_available_before_cutoff"]>0 for f in r["folds"]))
        comparison=r["odds_only_comparison"]
        self.assertEqual(comparison["same_test_samples"],sum(f["comparison_samples"] for f in r["folds"]))
        for values in (comparison["raw_stored_implied"],comparison["calibrated_odds_only"]):
            self.assertTrue(all(math.isfinite(v) for v in values.values()))
        self.assertFalse(r["event_level_grouping_verified"])
        self.assertNotIn("model",r)
        json.dumps(r,allow_nan=False)

    def test_fold_training_labels_strictly_before_midnight_and_opaque_overlap(self):
        rows=history()
        for entry in rows:
            # Same opaque game ID across all days: conservative exclusion count.
            entry["picks"][0]["game_id"]="opaque-test-id"
            entry["picks"][1]["features"]={"source_event_id":"opaque-event-id"}
        # Missing odds would default to 2 in original feature extractor, not here.
        del rows[-1]["picks"][2]["odds"]
        def check_train(training,testing):
            cutoff=datetime.fromisoformat(min(r["day"] for r in testing)).replace(tzinfo=timezone.utc)
            self.assertTrue(all(r["settled"]<cutoff for r in training))
            self.assertFalse(set(r["day"] for r in training)&set(r["day"] for r in testing))
            self.assertTrue(all(r["game_key"] is None and r["event_key"] is None for r in training))
            self.assertTrue(all(r["stored_odds"] for r in training+testing))
            return [.5]*len(testing)
        with patch.object(a,"_odds_only_predict",side_effect=check_train):
            r=a.audit(rows,ASOF)
        self.assertEqual(r["opaque_top_game_ids_seen_across_days"],1)
        self.assertEqual(r["opaque_source_event_ids_seen_across_days"],1)
        self.assertEqual(r["feature_missing_and_id_presence"]["unsafe_or_defaulted_odds_excluded_from_comparison"],1)
        self.assertTrue(any(f["train_available_but_opaque_id_overlap"]>0 for f in r["folds"]))
        self.assertNotIn("opaque-test-id",json.dumps(r))

    def test_no_timestamp_evidence_no_comparison(self):
        rows=history()
        for entry in rows:
            for p in entry["picks"]:p.pop("settled_at")
        r=a.audit(rows,ASOF)
        self.assertEqual(r["stored_label_availability"],{"label_timestamp_missing":120})
        self.assertEqual(r["comparison_status"],"no_comparable_folds")
        self.assertIsNone(r["odds_only_comparison"])
        self.assertTrue(all(f["train_comparison_rows"]==0 for f in r["folds"]))

    def test_auc_ties_single_class_and_exact_shared_rows(self):
        self.assertEqual(a._auc([0,1],[.1,.9]),1.0)
        self.assertEqual(a._auc([0,1],[.9,.1]),0.0)
        self.assertEqual(a._auc([0,1],[.5,.5]),.5)
        self.assertIsNone(a._auc([1,1],[.1,.9]))
        self.assertIsNone(a._metrics([0,0],[.1,.9])["auc"])
        r=a.audit(history(),ASOF)["odds_only_comparison"]
        self.assertEqual(r["same_test_samples"],sum(f["comparison_samples"] for f in a.audit(history(),ASOF)["folds"]))
        self.assertTrue(0 <= r["raw_stored_implied"]["auc"] <= 1)
        self.assertTrue(0 <= r["calibrated_odds_only"]["auc"] <= 1)

    def test_aware_utc_day_and_exact_label_cutoff(self):
        # Two local calendar dates, one UTC issue day.
        x=pick(created_at="2026-01-01T23:30:00-02:00",settled_at="2026-01-02T02:00:00Z")
        y=pick(index=1,created_at="2026-01-02T02:30:00+00:00",settled_at="2026-01-02T03:00:00Z")
        r=a.audit([{"picks":[x,y]}],ASOF)
        self.assertEqual(r["issue_day_groups"],1)
        self.assertEqual(r["largest_issue_day_group"],2)
        self.assertEqual(r["stored_label_availability"],{"stored_timestamps_valid":2})
        rows=history(6,15)
        rows[0]["picks"][0]["settled_at"]="2026-01-02T00:00:00Z"
        rows[0]["picks"][1]["settled_at"]="2026-01-01T23:59:59Z"
        for p in rows[0]["picks"][2:]:
            p["settled_at"]="2026-01-01T23:00:00Z"
        with patch.object(a,"_odds_only_predict",side_effect=lambda train,test:[.5]*len(test)):
            r=a.audit(rows,ASOF)
        first=r["folds"][0]
        self.assertEqual(first["test_first_day"],"2026-01-02")
        self.assertEqual(first["train_known_labels_not_available_before_cutoff"],1)
        self.assertEqual(first["train_labels_available_before_cutoff"],14)
        self.assertEqual(first["day_overlap"],0)
        self.assertIn("test_valid_stored_timestamp_rows",first)
        self.assertNotIn("test_verified_timestamp_rows",first)

    def test_malformed_huge_numeric_boolean_and_opaque_ids(self):
        enormous=10**10000
        picks=[pick(odds=enormous),pick(index=1,odds=False),
               pick(index=2,game_id=enormous,features={"source_event_id":True}),
               pick(index=3,game_id=True,source_event_id="bad id"),
               pick(index=4,game_id={"n":1},source_event_id=["x"]),
               pick(index=5,game_id="x"*1000,source_event_id="A",features={"source_event_id":"B"}),
               pick(index=6,game_id="2026_16_NE_NYJ",source_event_id="valid-opaque"),
               pick(index=7,edge_pct=enormous)]
        r=a.audit([{"picks":picks}],ASOF)
        self.assertEqual(r["legacy_eligible"],6)
        fields=r["feature_missing_and_id_presence"]
        self.assertEqual(fields["unsafe_or_defaulted_odds_excluded_from_comparison"],1)
        self.assertEqual(fields["top_level_game_id_invalid"],4)
        self.assertEqual(fields["source_event_id_invalid_or_conflicting"],4)
        self.assertEqual(fields["top_level_game_id_present"],1)
        self.assertEqual(fields["source_event_id_present"],1)
        self.assertNotIn("valid-opaque",json.dumps(r))
        self.assertFalse(a._stored_odds(enormous))
        self.assertFalse(a._stored_odds(True))
        self.assertIsNone(a._opaque_id(enormous))
        self.assertIsNone(a._opaque_id(False))

    def test_inner_stratified_cv_not_day_grouped_characterization(self):
        # Default integer CV=3 in sklearn classifier calibration uses
        # StratifiedKFold, not chronological day groups. This is an inner
        # calibration ordering risk, not an outer-test leakage claim.
        from sklearn.model_selection import StratifiedKFold
        days=[d for d in range(6) for _ in range(10)]
        y=[i%2 for i in range(len(days))]
        overlap=[];future_training=[]
        for training,calibration in StratifiedKFold(n_splits=3).split([[0]]*len(y),y):
            train_days={days[i] for i in training}
            calibration_days={days[i] for i in calibration}
            overlap.append(bool(train_days&calibration_days))
            future_training.append(max(train_days)>min(calibration_days))
        # A divisible case can align folds accidentally: construct an
        # uneven number of days so the row boundary necessarily slices a day.
        days=[d for d in range(7) for _ in range(10)]
        labels=[i%2 for i in range(len(days))]
        for training,calibration in StratifiedKFold(n_splits=3).split([[0]]*len(labels),labels):
            train_days={days[i] for i in training}
            cal_days={days[i] for i in calibration}
            overlap.append(bool(train_days&cal_days))
            future_training.append(max(train_days)>min(cal_days))
        self.assertTrue(any(overlap))
        self.assertTrue(any(future_training))

    def test_strict_json_rejects_duplicate_keys_and_constants(self):
        with self.assertRaises(ValueError):
            json.loads('{"x":1,"x":2}',object_pairs_hook=a._unique_json_keys)
        with self.assertRaises(ValueError):
            json.loads('{"x":NaN}',parse_constant=a._invalid_json_constant)

    def test_fail_closed_invalid_shape_or_missing_asof(self):
        for bad in (None,{},[{"picks":None}],[{"picks":[None]}]):
            with self.assertRaises(ValueError):a.audit(bad,ASOF)
        with self.assertRaises(ValueError):a.audit(history(),ASOF.replace(tzinfo=None))
        self.assertEqual(a.audit(history(2,3),ASOF)["comparison_status"],"insufficient_legacy_sample")


if __name__=="__main__":
    unittest.main()
