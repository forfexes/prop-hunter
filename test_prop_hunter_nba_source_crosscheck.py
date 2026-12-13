import unittest

from prop_hunter_nba_source_crosscheck import compare


class OfflineSourceCrosscheck(unittest.TestCase):
    def setUp(self):
        self.ts = "2026-12-11T03:30:00Z"
        self.game = dict(league="nba", season="2026-27", season_type="regular",
                         event_id="1", date="2026-12-10", start_utc=self.ts, status="Final",
                         home_abbr="LAC", away_abbr="HOU", home_score="100", away_score="90")
        self.schedule = dict(game_id="1", season="2027", season_type="2",
                             game_date_time=self.ts, status_type_completed="true",
                             status_type_state="post", status_type_name="STATUS_FINAL",
                             home_id="12", away_id="10", home_abbreviation="LAC",
                             away_abbreviation="HOU", home_score="100", away_score="90")
        self.player = dict(league="nba", season="2026-27", event_id="1", date="2026-12-10",
                           team_abbr="LAC", opponent_abbr="HOU", player="Test Player",
                           did_not_play="false", MIN="0:12", PTS="0", FG="0-0")
        self.box = dict(game_id="1", athlete_id="34", season="2027", season_type="2",
                        game_date_time=self.ts, team_id="12", opponent_team_id="10",
                        team_abbreviation="LAC", opponent_team_abbreviation="HOU",
                        athlete_display_name="Test Player", home_away="home", did_not_play="false",
                        minutes="0:12", points="0", field_goals_made="0", field_goals_attempted="0")

    def report(self, players=None, boxes=None):
        return compare([self.game], [self.player] if players is None else players, [self.schedule],
                       [self.box] if boxes is None else boxes, "2027", "2026-27")

    def test_schedule_must_be_unique(self):
        result = compare([self.game], [self.player], [self.schedule] * 2,
                         [self.box], "2027", "2026-27")
        self.assertEqual(result["verified_fixtures"], 0)

    def test_box_abbreviations_must_agree_with_team_ids(self):
        self.box.update(team_id="10", opponent_team_id="12", home_away="away")
        self.assertEqual(self.report()["counts"]["matched_appearances"], 0)

    def test_valid_away_player(self):
        self.box.update(team_id="10", opponent_team_id="12", home_away="away",
                        team_abbreviation="HOU", opponent_team_abbreviation="LAC")
        self.player.update(team_abbr="HOU", opponent_abbr="LAC")
        self.assertEqual(self.report()["counts"]["matched_appearances"], 1)

    def test_tied_final_rejected_even_when_sources_agree(self):
        self.schedule["away_score"] = self.game["away_score"] = "100"
        self.assertEqual(self.report()["verified_fixtures"], 0)

    def test_observed_zero_in_short_appearance(self):
        report = self.report()
        self.assertEqual(report["counts"]["matched_appearances"], 1)
        self.assertEqual(report["official_usage_rows"], 0)
        self.assertEqual(report["importable_rows"], 0)

    def test_conflicting_box_value_keeps_row_out(self):
        self.box["minutes"] = "1:12"
        self.assertEqual(self.report()["counts"]["minutes_or_stat_disagreement"], 1)

    def test_game_must_match_score_and_exact_utc_start(self):
        self.game["start_utc"] = "2026-12-11T03:31:00Z"
        self.assertEqual(self.report()["verified_fixtures"], 0)
        self.game["start_utc"] = self.ts
        self.game["home_score"] = "99"
        self.assertEqual(self.report()["verified_fixtures"], 0)

    def test_conflicting_same_name_does_not_assign_any_id(self):
        report = self.report(boxes=[self.box, dict(self.box, athlete_id="56")])
        self.assertEqual(report["counts"]["no_unique_exact_identity"], 1)

    def test_duplicate_ball_rows_do_not_count(self):
        self.assertEqual(self.report(players=[self.player] * 2)["counts"]["ambiguous_ball_line"], 2)

    def test_dnp_does_not_get_positive_minutes_from_other_source(self):
        self.player["did_not_play"] = "true"
        self.assertEqual(self.report()["counts"]["matched_appearances"], 0)


if __name__ == "__main__":
    unittest.main()
