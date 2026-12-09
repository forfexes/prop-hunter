"""Offline identity tests for approved provider team-name aliases. No network."""
import unittest
from unittest.mock import patch
import prop_hunter_image_cards as cards


class VerifiedTeamAliases(unittest.TestCase):
    def test_correct_league_and_exact_team_match(self):
        cases = [
            ("nba", "Los Angeles Clippers", "LA Clippers", "LAC"),
            ("nba", "WAS Wizards", "Washington Wizards", "WSH"),
            ("nba", "UTA Jazz", "Utah Jazz", "UTAH"),
            ("nhl", "UTA Mammoth", "Utah Mammoth", "UTA"),
            ("nfl", "LA Chargers", "Los Angeles Chargers", "LAC"),
            ("nba", "LA Lakers", "Los Angeles Lakers", "LAL"),
            ("nhl", "NY Rangers", "New York Rangers", "NYR"),
            ("nhl", "WAS Capitals", "Washington Capitals", "WSH"),
            ("nfl", "WAS Commanders", "Washington Commanders", "WSH"),
            ("nfl", "NY Giants", "New York Giants", "NYG"),
        ]
        for sport, feed_name, official, abbr in cases:
            with self.subTest(feed_name=feed_name):
                fake_photo = object()
                source = {"sports":[{"leagues":[{"teams":[{"team":{
                    "displayName": official,
                    "abbreviation": abbr,
                    "nickname": official.split()[-1],
                    "logos": [{"href":"https://a.espncdn.com/verified.png"}]
                }}]}]}]}
                with patch.object(cards, "_CACHE", {}), \
                     patch.object(cards, "_get_json", return_value=source), \
                     patch.object(cards, "_get_image", return_value=fake_photo):
                    self.assertIs(cards.team_logo(feed_name, cards.LEAGUES[sport]), fake_photo)
                    self.assertIsNone(cards.team_logo("Other Team", cards.LEAGUES[sport]))


    def test_full_college_team_list_and_rank_prefix(self):
        logo = object()
        feed = {"sports":[{"leagues":[{"teams":[{"team":{
            "displayName":"Florida Gators", "shortDisplayName":"Florida",
            "name":"Gators", "abbreviation":"FLA",
            "nickname":"Gators", "logos":[{"href":"https://a.espncdn.com/florida.png"}]
        }}]}]}]}
        with patch.object(cards,"_CACHE",{}), \
             patch.object(cards,"_get_json",return_value=feed) as get, \
             patch.object(cards,"_get_image",return_value=logo) as fetch_image:
            self.assertIs(cards.team_logo("(23) Florida", cards.LEAGUES["ncaaf"]),logo)
            self.assertIsNone(cards.team_logo("(23) Florida State", cards.LEAGUES["ncaaf"]))
            get.assert_called_once_with(
                "https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams",
                {"limit": 1000, "groups": 90},
            )
            fetch_image.assert_called_once_with("https://a.espncdn.com/florida.png")

    def test_ranked_school_collision_never_fetches_a_crest(self):
        teams = [
            {"team": {
                "displayName": f"Miami {nickname}",
                "shortDisplayName": "Miami",
                "name": nickname,
                "abbreviation": abbr,
                "logos": [{"href": f"https://a.espncdn.com/{abbr}.png"}],
            }}
            for nickname, abbr in (("Hurricanes", "MIA"), ("RedHawks", "M-OH"))
        ]
        feed = {"sports": [{"leagues": [{"teams": teams}]}]}
        with patch.object(cards, "_CACHE", {}), \
             patch.object(cards, "_get_json", return_value=feed) as get, \
             patch.object(cards, "_get_image") as fetch_image:
            self.assertIsNone(cards.team_logo("(23) Miami", cards.LEAGUES["ncaaf"]))
            self.assertIsNone(cards.team_logo("Miami (#8)", cards.LEAGUES["ncaab"]))
            self.assertEqual(
                [call.args for call in get.call_args_list],
                [
                    ("https://site.api.espn.com/apis/site/v2/sports/football/college-football/teams",
                     {"limit": 1000, "groups": 90}),
                    ("https://site.api.espn.com/apis/site/v2/sports/basketball/mens-college-basketball/teams",
                     {"limit": 500}),
                ],
            )
            fetch_image.assert_not_called()


if __name__ == "__main__":
    unittest.main()
