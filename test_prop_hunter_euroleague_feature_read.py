import os
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
import prop_hunter_feature_builder as b
import prop_hunter_shared_utils as u


def row(row_id, day, **kw):
    return dict(id=row_id, game_date=day, league="EUROLEAGUE",
                sport="BASKETBALL", player_name="Player One", points=row_id,
                rebounds=4, assists=2, raw={"stat_map":{"FG":"3-8"}},
                minutes=23, usage_pct=20.0, **kw)


class EuroLeagueFeatureReadTest(unittest.TestCase):
    def setUp(self):
        for name,value in (("_EGRESS_BYTES",0),("_MAX_EGRESS_ROW_BYTES",{}),
                           ("_SUPABASE_QUOTA_BLOCKED",False)):
            ctx=patch.object(u,name,value)
            ctx.start()
            self.addCleanup(ctx.stop)
        ctx=patch.object(u,"_egress_budget",return_value=0)
        ctx.start()
        self.addCleanup(ctx.stop)

    def setup_client(self, batches):
        client = MagicMock()
        queries = []
        for batch in batches:
            q = MagicMock()
            for method in ("select", "eq", "is_", "order", "limit", "lte", "or_", "gt"):
                getattr(q, method).return_value = q
            q.not_.is_.return_value = q
            if isinstance(batch, Exception):
                q.execute.side_effect = batch
            else:
                q.execute.return_value = SimpleNamespace(data=batch)
            queries.append(q)
        client.table.side_effect = queries
        return client, queries

    def test_scope_keyset_full_projection_and_short_pages(self):
        rows = [row(10,"2026-12-04"),row(2,"2026-12-04"),row(16,"2026-12-03")]
        client, q = self.setup_client([[],rows[:1],rows[1:2],rows[2:],[]])
        with patch.object(b,"supabase_client",return_value=client):
            self.assertEqual(b.load_feature_logs("EUROLEAGUE"),sorted(rows,key=lambda x:x["id"]))
        q[0].select.assert_called_once_with("id")
        q[0].eq.assert_called_once_with("league","EUROLEAGUE")
        q[0].is_.assert_called_once_with("game_date","null")
        for query in q[1:]:
            query.select.assert_called_once_with("*")
            query.eq.assert_called_once_with("league","EUROLEAGUE")
            query.not_.is_.assert_called_once_with("game_date","null")
            self.assertEqual([x.args for x in query.order.call_args_list],[("game_date",),("id",)])
            self.assertTrue(all(x.kwargs=={"desc":True} for x in query.order.call_args_list))
            query.limit.assert_called_once_with(250)
            query.gt.assert_not_called()
        q[2].or_.assert_called_once_with("game_date.lt.2026-12-04,and(game_date.eq.2026-12-04,id.lt.10)")
        q[3].or_.assert_called_once_with("game_date.lt.2026-12-04,and(game_date.eq.2026-12-04,id.lt.2)")

    def test_malformed_and_duplicate_rows_abort(self):
        for bad in [row(2,"2026-99-99"),row(2,None),row(True,"2026-12-03"),
                    dict(row(2,"2026-12-03"),league="NBA"),
                    row(10,"2026-12-03"),row(11,"2026-12-04")]:
            with self.subTest(bad=bad):
                client,_=self.setup_client([[],[row(10,"2026-12-04")],[bad]])
                with patch.object(b,"supabase_client",return_value=client), self.assertRaises(b.FeatureRefreshDeferred):
                    b.load_feature_logs("EUROLEAGUE")

    def test_undated_and_midstream_timeout_never_publish_partial(self):
        for batches, exc in [([[{"id":1}]],b.FeatureRefreshDeferred),
                             ([[],[row(10,"2026-12-04")],RuntimeError("57014")],RuntimeError),
                             ([[],[row(10,"2026-12-04")],None],RuntimeError)]:
            with self.subTest(batches=batches):
                client,_=self.setup_client(batches)
                with patch.dict(os.environ,{"PH_FEATURE_LEAGUE":"EUROLEAGUE"}), patch.object(b,"supabase_client",return_value=client), patch.object(b,"safe_json_write") as local, patch.object(b,"upsert_rows") as db, self.assertRaises(exc):
                    b.main()
                local.assert_not_called()
                db.assert_not_called()

    def test_feature_output_parity_same_day_ties_and_old_season(self):
        history=[row(i,f"2026-12-{15-i//2:02d}") for i in range(1,19)]+[row(99,"2025-12-01")]
        old_order=sorted(history,key=lambda x:x["id"])
        pages=sorted(history,key=lambda x:(x["game_date"],x["id"]),reverse=True)
        client,_=self.setup_client([[],pages[:7],pages[7:],[]])
        def run(client=None):
            with patch.dict(os.environ,{"PH_FEATURE_LEAGUE":"EUROLEAGUE"}), patch.object(b,"now_iso",return_value="fixed"), patch.object(b,"safe_json_write") as local, patch.object(b,"upsert_rows") as db:
                if client is None:
                    with patch.object(b,"load_feature_logs",return_value=old_order):
                        b.main()
                else:
                    with patch.object(b,"supabase_client",return_value=client):
                        b.main()
                return local.call_args,db.call_args_list
        self.assertEqual(run(),run(client))

    def test_bounded_pages_and_rows_never_return_partial(self):
        descending=[row(i,"2026-12-04") for i in range(20001,0,-1)]
        # One empty probe, 81 short pages: no false completion.
        client,_=self.setup_client([[]]+[[r] for r in descending[:81]])
        with patch.object(b,"supabase_client",return_value=client), self.assertRaisesRegex(b.FeatureRefreshDeferred,"page budget"):
            b.load_feature_logs("EUROLEAGUE")
        # Exactly 20k is allowed when followed by a verified empty page.
        full=descending[:20000]
        client,_=self.setup_client([[]]+[full[i:i+250] for i in range(0,len(full),250)]+[[]])
        with patch.object(b,"supabase_client",return_value=client):
            self.assertEqual(len(b.load_feature_logs("EUROLEAGUE")),20000)
        # A 20,001st row is a hard failure, not the start of an incomplete profile.
        client,_=self.setup_client([[]]+[descending[i:i+250] for i in range(0,len(descending),250)])
        with patch.object(b,"supabase_client",return_value=client), self.assertRaisesRegex(b.FeatureRefreshDeferred,"row budget"):
            b.load_feature_logs("EUROLEAGUE")

    def test_swiss_keeps_previous_projection_and_undated_message(self):
        data=dict(row(1,"2026-12-04"),league="SWISS_NL")
        client,q=self.setup_client([[],[data],[]])
        with patch.object(b,"supabase_client",return_value=client):
            self.assertEqual(b.load_feature_logs("SWISS_NL"),[data])
        q[1].select.assert_called_once_with(b._SWISS_FEATURE_COLUMNS)
        q[1].eq.assert_called_once_with("league","SWISS_NL")
        client,_=self.setup_client([[{"id":1}]])
        with patch.object(b,"supabase_client",return_value=client), self.assertRaisesRegex(b.FeatureRefreshDeferred,"Swiss NL retained history has undated rows"):
            b.load_feature_logs("SWISS_NL")

    def test_other_leagues_read_path_unchanged(self):
        client,q=self.setup_client([[dict(row(1,"2026-12-04"),league="NBA")]])
        with patch.object(b,"supabase_client",return_value=client):
            self.assertEqual(len(b.load_feature_logs("NBA")),1)
        q[0].order.assert_called_once_with("id")
        q[0].eq.assert_called_once_with("league","NBA")
        q[0].limit.assert_called_once_with(1000)


if __name__ == "__main__":
    unittest.main()
