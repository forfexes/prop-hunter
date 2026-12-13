from datetime import date, timedelta
import unittest

from prop_hunter_espn_usage_form_sandbox import preview
from test_prop_hunter_espn_usage_sandbox import payload


def batch():
    out = dict(appearance_namespace="espn", appearances=[], summaries=[])
    for idx in range(16):
        game = str(100 + idx)
        day = (date(2026, 11, 1) + timedelta(days=idx)).isoformat()
        p = payload()
        p["header"]["competitions"][0].update(id=game, date=f"{day}T12:00Z")
        out["appearances"].append(dict(league="NBA", player_id="11", team_id="1",
                                      game_id=game, game_date=day, game_type="regular",
                                      minutes=24, did_not_play=False, final=True))
        out["summaries"].append(dict(payload=p, game_id=game, game_date=day))
    return out


def evaluate(packet, as_of="2026-11-17"):
    return preview(packet, league="NBA", player_id="11", as_of=as_of)


class TestUsageForm(unittest.TestCase):
    def test_full_l15(self):
        result = evaluate(batch())
        self.assertEqual(15, result["usage_l15_observed"])
        self.assertGreater(result["usage_l15"], 0)
        self.assertFalse(result["official"])
        self.assertEqual(0, result["importable_rows"])

    def test_missing_latest_cannot_swap_in_older_game(self):
        p = batch()
        p["summaries"].pop()
        result = evaluate(p)
        self.assertEqual(14, result["usage_l15_observed"])
        self.assertIsNone(result["usage_l15"])

    def test_cutoff_exclusive_and_duplicates_do_not_inflate(self):
        p = batch()
        p["summaries"].extend(p["summaries"][:2])
        result = evaluate(p, "2026-11-15")
        self.assertEqual(14, result["usage_l15_observed"])
        self.assertIsNone(result["usage_l15"])

    def test_cross_provider_ids_rejected(self):
        p = batch()
        p["appearance_namespace"] = "nba"
        with self.assertRaises(ValueError):
            evaluate(p)

    def test_conflicting_minutes_leave_gap(self):
        p = batch()
        p["appearances"][-1]["minutes"] = 25
        result = evaluate(p)
        self.assertEqual(14, result["usage_l15_observed"])
        self.assertIsNone(result["usage_l15"])
