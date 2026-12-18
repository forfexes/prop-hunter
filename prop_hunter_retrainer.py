#!/usr/bin/env python3
"""PROP HUNTER — guarded automatic retraining.

Runs only in maintenance/results contexts. It refuses to retrain with insufficient
settled history and records the outcome in the model registry.
"""
from __future__ import annotations
import json
from pathlib import Path
from datetime import datetime, timezone

MIN_RETRAIN_SAMPLES=80


def main():
    from prop_hunter_model_registry import build_registry, FILE
    reg=build_registry()
    active=sum(1 for v in reg.get("groups",{}).values() if v.get("status") in {"active","degraded"})
    try:
        import prophunter
        X,y=prophunter.build_ml_dataset()
        if len(y) < MIN_RETRAIN_SAMPLES or len(set(y)) < 2:
            reg["global_model"]={"status":"collecting","samples":len(y),"min_samples":MIN_RETRAIN_SAMPLES}
        else:
            payload=prophunter.train_ml_model()
            if payload:
                auc=float(payload.get("auc") or 0)
                reg["global_model"]={"status":payload.get("status","shadow"),"validated_for_live":payload.get("validated_for_live",False),"validation":{k:payload.get(k) for k in ("brier","baseline_brier","log_loss","baseline_log_loss","test_samples","folds","evidence","verified_samples","deployment_blocker","rejected","by_sport")},"samples":payload.get("n_samples",len(y)),
                    "auc":round(auc,4),"trained_at":payload.get("trained_at")}
            else:
                reg["global_model"]={"status":"skipped","samples":len(y)}
    except Exception as exc:
        reg["global_model"]={"status":"error","error":str(exc)[:300]}
        import traceback as _tb
        print("retrainer global error:", str(exc)[:300])
        _tb.print_exc()
    reg["updated_at"]=datetime.now(timezone.utc).isoformat(); reg["active_groups"]=active
    FILE.write_text(json.dumps(reg,ensure_ascii=False,indent=2,default=str),encoding="utf-8")
    print(f"retrainer: groups={len(reg.get('groups',{}))} global={reg.get('global_model',{}).get('status')}")

def offline(history):
    """Read only: no production module import, model pickle, or database calls."""
    from ml_validation import evaluate_archive
    return evaluate_archive(history)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="run shadow diagnostics on local history only")
    parser.add_argument("--history", default="picks_history.json", help="local archive for --offline")
    args = parser.parse_args()
    if args.offline:
        print(json.dumps(offline(args.history),ensure_ascii=False,indent=2))
    else:
        main()
