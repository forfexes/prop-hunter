"""The actual pending-audit main must never invent a terminal result."""
import ast
from copy import deepcopy
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import patch
from collections import Counter
from datetime import datetime, timezone, timedelta
import json
import os
from prop_hunter_original_card_audit import summarize_original_cards

class PendingAuditReadOnlyTests(TestCase):
    def test_old_and_missing_stat_reasons_do_not_write_even_when_both_flags_enabled(self):
        path=Path(__file__).with_name("prop_hunter_pending_audit.py")
        tree=ast.parse(path.read_text(encoding="utf-8"))
        fn=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="main")
        code=compile(ast.Module(body=[fn],type_ignores=[]),str(path),"exec")
        history=[{"date":"2020-01-01","kombis":[{"combo_id":"x","result":"pending"}]}]
        picks=[{"id":str(i),"date":"2020-01-01","reason":reason}
               for i,reason in enumerate(("missing_stat_or_line","unmapped_market","no_unique_official_game","ambiguous_market_line"))]
        writes=[]
        def write(path,value):
            writes.append((path,deepcopy(value)))
        def forbidden(*args,**kwargs):
            self.fail("Audit must never persist a settlement")
        namespace={"Counter":Counter,"os":os,"json":json,"select_settlement_picks":lambda **kw:picks,
            "select_rows":lambda *a,**kw:[],"pick_id":lambda p:p["id"],
            "_load_relevant_gamelogs":lambda p:[],"build_log_index":lambda l:{},
            "classify":lambda p,*a:p["reason"],"evidence_context":lambda *a:{},
            "safe_json_load":lambda *a:deepcopy(history),"safe_json_write":write,
            "now_iso":lambda:"2027-01-02T00:00:00Z","summarize_original_cards":summarize_original_cards,
            "persist_settlements":forbidden,"datetime":datetime,"timezone":timezone,"timedelta":timedelta,
            "hash_key":lambda *args:"hash","norm_name":lambda s:s}
        exec(code,namespace)
        with patch.dict(os.environ,{"PH_AUTO_VOID_STALE":"1","PH_ALLOW_UNVERIFIED_COMBO_VOID":"1"}):
            namespace["main"]()
        self.assertEqual([p for p,_ in writes],["prop_hunter_pending_audit.json"])
        report=writes[0][1]
        self.assertEqual(report["unresolved"],4)
        self.assertEqual(report["history_pending_total"],1)
        self.assertEqual(report["original_card_audit"]["card_records"],0)

if __name__=="__main__":
    main()
