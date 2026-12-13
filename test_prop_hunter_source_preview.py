from datetime import date, timedelta
import json
from pathlib import Path
import subprocess
import sys
import unittest


class SourcePreviewTest(unittest.TestCase):
    def run_cli(self, verified, payload):
        cmd = [sys.executable, str(Path(__file__).with_name("prop_hunter_source_preview.py")),
               "--source", "sportsdataverse_espn"]
        if verified:
            cmd.append("--authorised-source")
        return subprocess.run(cmd, input=json.dumps(payload), capture_output=True, text=True)

    def test_formula_strict_appearance_end_to_end(self):
        games, appearances = [], []
        for i in range(16):
            day = (date(2026, 5, 8) + timedelta(days=i)).isoformat()
            g = str(123 + i)
            ctx = dict(league="WNBA", game_id=g, game_date=day, overtime=1, final=True)
            player = dict(game_id=g, team_id="50", athlete_id="24", minutes="22:30",
                          field_goals_attempted=10, free_throws_attempted=2, turnovers=1)
            team = dict(game_id=g, team_id="50", field_goals_attempted=50,
                        free_throws_attempted=10, total_turnovers=10)
            games.append(dict(context=ctx, player=player, team=team))
            appearances.append(dict(league="WNBA", player_id="24", team_id="50", game_id=g,
                                    game_date=day, minutes=22.5, final=True, game_type="regular"))
        profile = dict(league="WNBA", player_id="24", as_of="2026-06-01", appearances=appearances)
        result = self.run_cli(True, dict(games=games, profiles=[profile]))
        self.assertEqual(result.returncode, 0, result.stderr)
        values = json.loads(result.stdout)
        self.assertEqual(len(values["observations"]), 16)
        self.assertEqual(values["windows"][0]["usage_l15"], 36.8944)
        del games[-1]["team"]["total_turnovers"]
        result = self.run_cli(True, dict(games=games, profiles=[profile]))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(json.loads(result.stdout)["windows"][0]["usage_l15"])

    def test_default_is_denied(self):
        result = self.run_cli(False, {"games": []})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("verified source permission required", result.stderr)


if __name__ == "__main__":
    unittest.main()
