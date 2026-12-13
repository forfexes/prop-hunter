import io
import json
import unittest
from urllib.parse import urlsplit

import prop_hunter_provider_sample_readonly as sample


class ReadOnlyProviderSampleTest(unittest.TestCase):
    def make_fixture(self, league):
        gid = {"nba": 15907438, "wnba": 24752, "nhl": 74509}[league]
        one, two = {"id": 1}, {"id": 2}
        game = {"id": gid, "status_state": "final", "home_team": one,
                "away_team": two, "visitor_team": two}
        rows = [{"game": game, "team": one, "player": {"id": i}}
                for i in range(1, 13)]
        responses = {
            sample.ROUTES["nba_game"]: game,
            sample.ROUTES["wnba_game"]: [game],
            sample.ROUTES[league + "_boxes" if league == "nhl" else league + "_minutes"]:
                [dict(r, min="04:15", time_on_ice="01:01", blocked_shots=0) for r in rows],
        }
        if league != "nhl":
            responses[sample.ROUTES[league + "_usage"]] = [
                dict(r, period=0, usage_percentage=.25,
                     stats={"advanced": {"usage_percentage": .25}}) for r in rows]

        def opener(req, timeout):
            parts = urlsplit(req.full_url)
            self.assertEqual((parts.scheme, parts.netloc), ("https", "api.balldontlie.io"))
            self.assertEqual(req.get_method(), "GET")
            self.assertEqual(req.get_header("Authorization"), "fake_key")
            self.assertEqual(timeout, 8)
            return io.BytesIO(json.dumps({"data": responses[parts.path]}).encode())

        return game, responses, opener

    def test_exact_completed_samples(self):
        for name in ("nba", "wnba", "nhl"):
            _, _, opener = self.make_fixture(name)
            self.assertTrue(sample.check(name, "fake_key", opener))

    def test_unfinal_rejected(self):
        for name in ("nba", "wnba", "nhl"):
            g, _, opener = self.make_fixture(name)
            g["status_state"] = "in_progress"
            self.assertFalse(sample.check(name, "fake_key", opener))

    def test_empty_and_wrong_game_do_not_pass(self):
        g, data, opener = self.make_fixture("wnba")
        data[sample.ROUTES["wnba_usage"]] = []
        self.assertFalse(sample.check("wnba", "fake_key", opener))
        g["id"] += 1
        self.assertFalse(sample.check("wnba", "fake_key", opener))


if __name__ == "__main__":
    unittest.main()
