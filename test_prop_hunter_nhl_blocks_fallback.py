import unittest
from prop_hunter_nhl_blocks_fallback import blocks, fixture, reconcile

G="2026020528"
ROW=dict(id=10,game_id=G,source="nhl_official_api",player_name="Alexis Lafrenière",team="NYR",toi="18:21",blocked_shots=None)
P=dict(name="Alexis Lafreniere",team_name="New York Rangers",stats={"time_on_ice":{"value":"18:21"},"position":{"value":"L"},"blocked_shots":{"value":"0.0"}})

class TestNhlBlocks(unittest.TestCase):
    def test_zero_is_observed(self):
        self.assertEqual(reconcile([ROW],[P],G),{10:0})
        self.assertIsNone(blocks({"value":"—"}))
        self.assertIsNone(blocks(True))
    def test_refuse_overwrite_and_wrong_fixture(self):
        self.assertFalse(reconcile([dict(ROW,blocked_shots=2)],[P],G))
        self.assertFalse(reconcile([ROW],[P],"2026020529"))
    def test_require_team_time_and_real_skater(self):
        self.assertFalse(reconcile([dict(ROW,team="CBJ")],[P],G))
        self.assertFalse(reconcile([dict(ROW,toi="18:22")],[P],G))
        self.assertFalse(reconcile([ROW],[dict(P,stats=dict(P["stats"],position="G"))],G))
    def test_ambiguity(self):
        self.assertFalse(reconcile([ROW,dict(ROW,id=11)],[P],G))
        self.assertFalse(reconcile([ROW],[P,P],G))
    def test_exact_start_and_side(self):
        mid="b5ee3a37-f398-4456-99d2-dcc0979207f9"
        t="2026-12-13T23:00:00Z"
        m=dict(id=mid,away={"name":"Columbus Blue Jackets"},home={"name":"New York Rangers"},status="finished",kickoff_utc=t)
        self.assertEqual(fixture([m],"Columbus Blue Jackets","New York Rangers",t),mid)
        self.assertIsNone(fixture([m],"New York Rangers","Columbus Blue Jackets",t))
        self.assertIsNone(fixture([m],"Columbus Blue Jackets","New York Rangers","2026-12-13T23:01:00Z"))

    def test_both_ordered_labels_must_be_present(self):
        mid="b5ee3a37-f398-4456-99d2-dcc0979207f9"
        t="2026-12-13T23:00:00Z"
        for blank in ("", None, "—", " "):
            nameless=dict(id=mid,away={"name":None},home={"name":"New York Rangers"},status="final",kickoff_utc=t)
            self.assertIsNone(fixture([nameless],blank,"New York Rangers",t))
            self.assertIsNone(fixture([dict(nameless,away={"name":"—"})],blank,"New York Rangers",t))
            self.assertIsNone(fixture([dict(nameless,away={"name":"Columbus Blue Jackets"},home={"name":None})],"Columbus Blue Jackets",blank,t))
        ok=dict(id=mid,away={"name":"Columbus Blue Jackets"},home={"name":"New York Rangers"},status="final",kickoff_utc=t)
        self.assertEqual(fixture([ok],"Columbus Blue Jackets","New York Rangers",t),mid)       # exact unique fixture unchanged
        self.assertEqual(fixture([ok,dict(ok,id=mid[:-1]+"0",status="live")],"Columbus Blue Jackets","New York Rangers",t),mid)

if __name__=="__main__":
    unittest.main()
