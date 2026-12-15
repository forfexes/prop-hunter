import io
import json
import unittest
from prop_hunter_luma_nba_smoke import smoke, rows_from, URL


class Smoke(unittest.TestCase):
    def test_one_query_and_aggregate_only(self):
        apps = [dict(league="NBA", player_id="203999", game_id=f"0022600{i:03}",
                     game_date=f"2026-11-{i:02}", team="DEN", opp="BOS", final=True,
                     played=True) for i in range(1, 16)]
        calls = []
        def open_request(req, timeout):
            calls.append(req)
            self.assertEqual(req.full_url, URL)
            self.assertEqual(req.method, "POST")
            self.assertEqual(timeout, 10)
            q = json.loads(req.data)["args"]["query"]
            self.assertIn("where pid = 203999", q)
            self.assertIn("22600001", q)
            return io.BytesIO(json.dumps({"ok":True, "tool":"sql", "truncated":False,
               "columns":["pid","game_id","date","team","opp","min","pts"], "rows":[
               [203999,22600001,"2026-11-01","DEN","BOS",38,34],
               [203999,22600002,"2026-11-02","DEN","BOS",0,0],
               [203999,22600003,"2026-11-03","DEN","LAL",30,10],
               [203999,22600004,"2026-11-04","DEN","BOS",20,12],
               [203999,22600004,"2026-11-04","DEN","BOS",0,0]
               ]}).encode())
        summary = smoke(apps, "2026-11-16", opener=open_request)
        self.assertEqual(summary, dict(expected=15, returned=5, exact_positive_matches=1,
                                      proposals=0, production_enabled=False))
        self.assertEqual(len(calls), 1)
        with self.assertRaises(ValueError):
            smoke([{**apps[0], "player_id":"1; drop table x"}]+apps[1:],
                  "2026-11-16", opener=open_request)
        with self.assertRaises(ValueError):
            smoke(apps, "2026-11-15", opener=open_request)
        self.assertEqual(len(calls), 1)

    def test_fail_closed_envelope(self):
        for data in ({}, {"ok":True,"tool":"sql","truncated":True,"rows":[]},
                     {"ok":True,"tool":"sql","truncated":False,"rows":[[1,2]],"columns":["x","x"]}):
            with self.assertRaises(ValueError):
                rows_from(data)


if __name__ == "__main__":
    unittest.main()
