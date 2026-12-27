"""Break-even ladders settle as push; float noise must not decide win/loss."""
import os
import unittest
os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test")
import prophunter_results as R
PAST, DAY, GAME = "2026-12-01T00:00:00Z", "2026-12-02", "SAC @ DEN"

def settle_ladder(rungs, actual, side="over"):
    legs = [dict(player="Synthetic Player", market="Points", point=line, direction=side, odds=odds, stake=stake,
                 game=GAME, event_id="e1", date=DAY, commence_time=PAST, sport="NBA")
            for line, odds, stake in rungs]
    combo = dict(type="ladder", player="Synthetic Player", sport="NBA", stake=1.0, date=DAY, game=GAME,
                 event_id="e1", commence_time=PAST, ladder_legs=legs, leg_details=[{} for _ in rungs])
    raw = dict(player="Synthetic Player", market="Points", point=rungs[0][0], direction=side, game=GAME, date=DAY,
               event_id="e1", commence_time=PAST, sport="NBA", dedup_key="k")
    row = dict(result="win", actual_value=actual, pick_raw=raw, result_id="k")
    by_dedup, by_signature = R._index_results([row])
    assert R._settle_combo(combo, by_dedup, by_signature, [])
    return combo

class LadderBreakEven(unittest.TestCase):
    def test_exact_breakeven_is_push_with_positive_zero_profit(self):
        combo = settle_ladder([(19.5, 1.1, 1.0), (21.5, 1.4, 0.5), (30.5, 2.0, 0.3)], 25)
        self.assertEqual([l["result"] for l in combo["settlement_legs"]], ["win", "win", "loss"])
        self.assertEqual((combo["result"], str(combo["profit"])), ("push", "0.0"))

    def test_negative_noise_order_is_also_push_not_minus_zero(self):
        combo = settle_ladder([(19.5, 1.3, 1.0), (30.5, 2.0, 0.1), (35.5, 2.0, 0.2)], 25)
        self.assertEqual([l["result"] for l in combo["settlement_legs"]], ["win", "loss", "loss"])
        self.assertEqual((combo["result"], str(combo["profit"])), ("push", "0.0"))

    def test_real_profit_and_real_loss_are_unchanged(self):
        win = settle_ladder([(19.5, 1.1, 1.0), (21.5, 1.4, 0.5), (30.5, 2.0, 0.2)], 25)
        self.assertEqual((win["result"], win["profit"]), ("win", 0.1))
        loss = settle_ladder([(19.5, 1.1, 1.0), (21.5, 1.4, 0.5), (30.5, 2.0, 0.4)], 25)
        self.assertEqual((loss["result"], loss["profit"]), ("loss", -0.1))

    def test_one_cent_difference_is_not_hidden(self):
        combo = settle_ladder([(19.5, 1.1, 1.0), (21.5, 1.4, 0.5), (30.5, 2.0, 0.29)], 25)
        self.assertEqual((combo["result"], combo["profit"]), ("win", 0.01))

if __name__ == "__main__":
    unittest.main()
