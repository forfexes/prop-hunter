from unittest.mock import MagicMock, patch
import unittest
import prop_hunter_shared_utils as U
import prop_hunter_settler as S
import prophunter_results as R

DAY="2026-12-27"
def row(event="fixture-101", book="book_a", **kw):
    out=dict(id=1,date=DAY,sent_date=DAY,pick_type="single",dedup_key="test|points|2.5|under",
             event_id=event,game_id=event,source_game_id=event,bookmaker=book,status="pending",result="pending")
    out.update(kw)
    return out
def read(canonical,legacy):
    with patch.object(U,"select_rows",side_effect=[canonical,legacy]):
        return U.select_pick_rows()

class ScopeTest(unittest.TestCase):
    def test_same_day_distinct_event_never_transfers(self):
        a=row()
        b=row("fixture-102",status="win",result="win",profit=2.0)
        result=read([a],[b])
        self.assertEqual(len(result),2)
        self.assertEqual([r["result"] for r in result],["pending","win"])
        self.assertNotIn("profit",result[0])
        self.assertNotEqual(U.pick_id(a),U.pick_id(b))
    def test_same_event_distinct_book(self):
        self.assertEqual(len(read([row()],[row(book="book_b")])),2)
    def test_exact_scope_still_merges(self):
        result=read([row()],[row(result="win",status="win",profit=2.0)])
        self.assertEqual(len(result),1)
        self.assertEqual(result[0]["result"],"win")
        self.assertEqual(result[0]["_source_tables"],["prop_hunter_picks","prop_picks"])
    def test_conflicting_or_absent_scope_kept_separate(self):
        for a in (row(None),row(book=None),row(raw={"source_event_id":"another"}),row(features={"bookmaker":"wrong"}),
                  row(True),row([],book="ok"),row(" fixture-101"),row(book="unknown"),row(date="2026-12-26"),
                  row(event=10**1000),row(raw={"event_id":False})):
            with self.subTest(a=str(a)[:100]):
                self.assertIsNone(U._single_pick_scope(a))
                self.assertEqual(len(read([row()],[a])),2)
    def test_conflicting_types_do_not_bypass_single_scope(self):
        self.assertTrue(U._single_pick_scope_required(row(type="ladder")))
        self.assertTrue(U._single_pick_scope_required(row(pick_type="ladder",raw={"type":True})))

    def test_historical_combo_parity(self):
        a=row(None,None,pick_type="ladder")
        b=dict(a,status="win",result="win",raw={"type":"ladder"})
        self.assertEqual(len(read([a],[b])),1)
        self.assertEqual(read([a],[b])[0]["result"],"win")
    def test_generic_mirror_scopes(self):
        db=MagicMock()
        q=db.table.return_value.update.return_value
        q.eq.return_value=q
        a=row(_source_tables=["prop_hunter_picks","prop_picks"])
        with patch.object(S,"supabase_client",return_value=db):
            S.mark_source_pick_settled(a,"win")
        self.assertEqual(q.execute.call_count,2)
        self.assertEqual(q.eq.call_args_list.count(unittest.mock.call("event_id","fixture-101")),2)
        self.assertEqual(q.eq.call_args_list.count(unittest.mock.call("bookmaker","book_a")),2)
    def test_generic_mirror_holds_bad_scope(self):
        db=MagicMock()
        with patch.object(S,"supabase_client",return_value=db):
            S.mark_source_pick_settled(row(None,_source_tables=["prop_hunter_picks"]),"win")
        db.table.assert_not_called()
    def test_reporter_mirror_scopes_and_holds(self):
        with patch.object(R,"SUPABASE_URL","https://fixture.invalid"),patch.object(R,"SUPABASE_KEY","fixture"),patch.object(R.requests,"patch") as request:
            R._sync_pick_table(row(result="loss"))
            self.assertEqual(request.call_count,2)
            for args in request.call_args_list:
                params=args.kwargs["params"]
                self.assertEqual(params["event_id"],"eq.fixture-101")
                self.assertEqual(params["bookmaker"],"eq.book_a")
            request.reset_mock()
            R._sync_pick_table(row(None,result="loss"))
            request.assert_not_called()

if __name__=="__main__": unittest.main()
