import unittest
from datetime import datetime, timezone
from prop_hunter_settlement_backlog import plan

class PlannerTest(unittest.TestCase):
    def setUp(self):
        self.now=datetime(2026,12,12,tzinfo=timezone.utc)
        self.tip={"dedup_key":"p","commence_time":"2026-12-11T20:00:00Z","result":"win"}
        self.card={"chat_id":"-99","message_id":17,"pick_keys":["p"]}
        self.history=[{"date":"2026-12-11","cards":[self.card],"picks":[self.tip]}]
        self.db=[{"sent_date":"2026-12-11","dedup_key":"p","result":"won"}]

    def test_exact_single_and_page(self):
        r, targets=plan(self.history,self.db,self.now,limit=1)
        self.assertEqual(r["counts"],{"eligible_offline":1})
        self.assertNotIn("chat_id",str(r))
        self.assertTrue(targets[0]["edit_only"])

    def test_duplicate_and_conflict(self):
        self.assertFalse(plan(self.history,self.db*2,self.now)[1])
        self.db[0]["result"]="void"
        self.assertFalse(plan(self.history,self.db,self.now)[1])
        self.history[0]["cards"].append(self.card.copy())
        self.assertEqual(plan(self.history,self.db,self.now)[0]["counts"],{"unsafe_original":2})

    def test_future_and_prior_edit(self):
        self.tip["commence_time"]="2026-12-14T20:00:00Z"
        self.assertFalse(plan(self.history,self.db,self.now)[1])
        self.card.update(settlement_text="formatted",settlement_updated_at="present")
        self.assertIn("prior_edit_needs_receipt_review",plan(self.history,self.db,self.now)[0]["counts"])

    def test_prior_edit_is_not_a_verdict_for_pending_ticket(self):
        self.tip["result"]="pending"
        self.card.update(settlement_text="visual refresh",settlement_updated_at="present")
        for result in ("pending", "void"):
            self.db[0]["result"]=result
            report,targets=plan(self.history,self.db,self.now)
            self.assertEqual(report["counts"], {"pending_after_prior_edit":1})
            self.assertFalse(targets)
        self.card.update(pick_keys=[],combo_ids=["c"])
        self.tip.update(combo_id="c")
        self.history[0]["kombis"]=[self.tip]
        self.assertEqual(plan(self.history,self.db,self.now)[0]["counts"],
                         {"pending_after_prior_edit":1})

    def test_nonparticipation_requires_manual_official_proof(self):
        for value in ("void","dnp"):
            self.db[0]["result"]=self.tip["result"]=value
            report,targets=plan(self.history,self.db,self.now)
            self.assertEqual(report["counts"], {"nonparticipation_or_void_review":1})
            self.assertFalse(targets)

    def test_invalidated_or_conflicting_evidence_cannot_enter_manifest(self):
        for item in (self.tip,self.db[0]):
            for field,value in (("settlement_invalidated",True),("quote_invalidated",True),
                                ("quality_invalidated",True),("status","pending"),("status","loss")):
                item[field]=value
                self.assertFalse(plan(self.history,self.db,self.now)[1],field)
                del item[field]

    def test_ladder_identity_missing_swapped_or_pending(self):
        self.card.update(pick_keys=[],combo_ids=["c"],card_kind="ladder")
        a={"point":2,"direction":"over","odds":2,"market":"2+ shots"}
        b=dict(a,point=3,market="3+ shots")
        self.tip.update(type="ladder",combo_id="c",player="P",game="T at U",
                        ladder_legs=[a,b],settlement_legs=[dict(b,result="win"),dict(a,result="win")])
        self.history[0]["kombis"]=[self.tip]
        self.assertEqual(len(plan(self.history,self.db,self.now)[1]),1)
        for changed in [dict(a,result="pending"),dict(a,result="void"),dict(a,result="win",status="loss"),dict(a,result="win",point=3),dict(a,result="win",game="Other")]:
            self.tip["settlement_legs"][1]=changed
            self.assertFalse(plan(self.history,self.db,self.now)[1])

if __name__=="__main__":
    unittest.main()
