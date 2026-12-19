import unittest
from prop_hunter_hockey_shadow import dt, evaluate, probability, replay


class ShadowTest(unittest.TestCase):
    def setUp(self):
        self.live = dict(kind="live",game_id="L",league="NHL",period=3,remaining=540,
                         home=0,away=2,at="2026-12-17T01:00:00Z")
        self.live["quote"] = dict(at=self.live["at"],decimal=2.25,line=3.5,
                                  scope="regulation_total",home=0,away=2)
        self.history = [dict(self.live, kind="history", game_id=str(i),
                             at="2026-12-16T01:00:00Z",final_at="2026-12-16T02:00:00Z",
                             regulation_home=0,regulation_away=4 if i<18 else 3)
                        for i in range(30)]

    def run_eval(self):
        return evaluate(self.live,self.history,dt(self.live["at"]))

    def test_math(self):
        self.assertAlmostEqual(probability(1.6),.4750690532)
        self.assertEqual(probability(0),0)
        self.assertGreater(probability(1e-8),0)

    def test_signal_uses_correct_line(self):
        result = self.run_eval()
        self.assertTrue(result["signal"])
        self.assertEqual(result["line"],3.5)
        self.assertAlmostEqual(result["expected_goals"],1.6)

    def test_low_price(self):
        self.live["quote"]["decimal"]=2.05
        self.assertEqual(self.run_eval()["reason"],"below_threshold")

    def test_overtime_line_blocked(self):
        self.live["quote"]["scope"]="including_overtime"
        self.assertEqual(self.run_eval()["reason"],"wrong_market_or_score")

    def test_stale_quote(self):
        self.live["quote"]["at"]="2026-12-17T00:59:39Z"
        self.assertEqual(self.run_eval()["reason"],"stale_quote")

    def test_state_mismatch(self):
        self.live["quote"]["home"]=1
        self.assertEqual(self.run_eval()["reason"],"wrong_market_or_score")

    def test_history_counts_games_not_snapshots(self):
        self.history = self.history[:29] + self.history[:29]
        self.assertEqual(self.run_eval()["reason"],"insufficient_history")

    def test_future_outcomes_excluded(self):
        self.history[0]["final_at"]="2026-12-17T01:05:00Z"
        self.assertEqual(self.run_eval()["n_history"],29)

    def test_duplicate_signal_is_logged_as_skip(self):
        out = list(replay([self.live,self.live],self.history))
        self.assertEqual([r["reason"] for r in out],["shadow_signal","duplicate"])

    def test_not_third_period(self):
        self.live["period"]=2
        self.assertEqual(self.run_eval()["reason"],"not_third_period")

    def test_late_snapshot(self):
        result = evaluate(self.live,self.history,dt("2026-12-17T01:00:21Z"))
        self.assertEqual(result["reason"],"stale_snapshot")


if __name__ == "__main__":
    unittest.main()
