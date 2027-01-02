import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from prop_hunter_nba_live_context import attach_verified_nba_context
from prop_hunter_nba_matchup_preview import preview, sandbox_enrich


class TestMatchupPreview(unittest.TestCase):
    def setUp(self):
        now = datetime(2026, 12, 13, tzinfo=timezone.utc)
        self.games = []
        self.defenses = []
        self.packet = dict(offer_line=19.5, direction="over",
                           opponent="ATL", player_id=123, fixture_id="0022609999",
                           as_of=now.isoformat(), games=self.games, defenses=self.defenses,
                           category="pull_up", provider="sandbox")
        def rank(team, when, r):
            return dict(team=team, rank=r, observed_at=when.isoformat(),
                        category="pull_up", provider="sandbox")
        self.defenses.append(rank("ATL", now-timedelta(hours=1), 24))
        for i in range(16):
            start = now - timedelta(days=2*(i+1))
            opponent = "IND" if i < 6 else "DET"
            self.games.append(dict(player_id=123, game_id=f"002260{i:04}",
                                   opponent=opponent, final=True, played=True,
                                   tipoff=start.isoformat(),
                                   available_at=(start+timedelta(hours=3)).isoformat(),
                                   minutes=32, points=25 if i < 6 else 15,
                                   fga=19 if i < 6 else 15))
            self.defenses.append(rank(opponent, start-timedelta(hours=1), 23 if i < 6 else 2))

    def test_separate_true_l15_and_filtered_sample(self):
        result = preview(**self.packet)
        self.assertEqual((15, 6, 6), (result["l15"]["n"], result["filtered"]["n"],
                                     result["filtered"]["hits"]))
        self.assertEqual(result["filtered"]["avg_fga"], 19)
        self.assertEqual(result["l15"]["avg_fga"], 16.6)
        self.assertFalse(result["model_ready"])
        self.assertIsNone(result["expected_minutes"])

    def test_no_filler_for_missing_recent_presentation(self):
        self.games[1]["points"] = None
        self.assertIsNone(preview(**self.packet))

    def test_dnp_and_identical_duplicate_not_counted(self):
        self.games[0].update(played=False, minutes=0, points=None)
        self.games.append(deepcopy(self.games[2]))
        result = preview(**self.packet)
        self.assertEqual((15, 5), (result["l15"]["n"], result["filtered"]["n"]))
        self.games.pop(15)
        self.assertIsNone(preview(**self.packet))

    def test_conflicting_duplicates_and_ranks(self):
        row = dict(self.games[0], points=50)
        self.games.append(row)
        self.assertIsNone(preview(**self.packet))
        self.games.pop()
        self.defenses.append(dict(self.defenses[0], rank=12))
        self.assertIsNone(preview(**self.packet))

    def test_future_rank_not_used(self):
        self.defenses[0]["observed_at"] = "2026-12-14T01:00:00Z"
        self.assertIsNone(preview(**self.packet))

    def test_no_other_categories_or_sources_used(self):
        for rank in self.defenses[1:]:
            rank["provider"] = "other"
        result = preview(**self.packet)
        self.assertEqual((0, 0), (result["known_ranks"], result["filtered"]["n"]))

    def test_partial_ranks_and_void(self):
        self.packet["offer_line"] = 25
        self.packet["direction"] = "under"
        result = preview(**self.packet)
        self.assertEqual(6, result["filtered"]["pushes"])
        self.assertEqual(0, result["filtered"]["hits"])
        self.assertEqual(9, result["l15"]["hits"])

    def test_expected_minutes_are_point_in_time_and_fixture_specific(self):
        est = dict(game_id="0022609999", observed_at="2026-12-12T23:10:00Z",
                   source="sandbox", minutes=31)
        self.packet["expected_minutes"] = est
        self.assertEqual(31, preview(**self.packet)["expected_minutes"])
        est["observed_at"] = "2026-12-14T00:00:00Z"
        self.assertIsNone(preview(**self.packet)["expected_minutes"])

    def test_existing_context_entry_point_is_opt_in_and_neutral(self):
        p = SimpleNamespace(sport="NBA", home="Boston Celtics", away="Atlanta Hawks",
                            market="player_points", point=19.5, direction="over",
                            commence_time=datetime(2026,12,13,1,tzinfo=timezone.utc),
                            probability=0.61, odds=1.96,
                            features={"official_nba_player_id": 123,
                                      "official_nba_game_id": "0022609999",
                                      "player_team": "Boston Celtics", "fair_prob": 0.62})
        attach_verified_nba_context([p], cache_path="/nonexistent/test.json")
        self.assertNotIn("nba_points_matchup_preview", p.features)
        payload = {k:v for k,v in self.packet.items()
                   if k not in {"player_id","fixture_id","opponent","offer_line","direction"}}
        sandbox_enrich([p], {"0022609999": payload})
        self.assertEqual(6, p.features["nba_points_matchup_preview"]["filtered"]["hits"])
        self.assertEqual("Matchup: ATL Rang 24/30 (Team-Proxy)", p.features["nba_opponent_card_preview_line"])
        self.assertIsNone(p.features["nba_opponent_matchup_shadow"]["direct_defender"])
        self.assertEqual((0.61, 1.96, 0.62), (p.probability, p.odds, p.features["fair_prob"]))

    def test_exact_private_card_context_does_not_guess_defender(self):
        from prop_hunter_nba_matchup_preview import shadow_card_line, shadow_matchup
        fixed = dict(player_id=123, fixture_id="0022609999", player_team="BOS",
                     opponent="ATL", as_of="2026-12-13T00:00:00Z", tipoff="2026-12-13T01:00:00Z")
        observed = dict(game_id=fixed["fixture_id"], team="ATL", source="fixture_test",
                        verified=True, observed_at="2026-12-12T23:40:00Z")
        lineup = dict(observed, status="confirmed", starter_ids=[1,2,3,4,5])
        role = dict(observed, team="BOS", player_id=123, role="starter", position="SG",
                    minutes=33, minutes_kind="provider_projection")
        direct = dict(observed, player_id=123, defender_id=3,
                      evidence_kind="documented_direct_assignment")
        out = shadow_matchup(**fixed, opponent_lineups=[lineup], role_rows=[role],
                             defender_rows=[dict(direct, observed_at="2026-12-13T01:00:00Z")])
        self.assertIsNone(out["direct_defender"])
        self.assertIsNone(shadow_card_line(out))
        self.assertEqual(33, out["role"]["expected_minutes"])
        out = shadow_matchup(**fixed, defender_rows=[direct])
        self.assertEqual("Matchup: direkter Gegenspieler für ATL belegt", shadow_card_line(out))
        self.assertIsNone(shadow_matchup(**fixed, defender_rows=[direct, dict(direct, defender_id=4)]))

if __name__ == "__main__":
    unittest.main()
