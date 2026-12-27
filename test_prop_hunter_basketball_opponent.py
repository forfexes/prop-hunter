"""Producer-only offline fixtures; no external sources, writes or model changes."""
import copy
import unittest
from unittest.mock import patch
import prop_hunter_results_nba as nba
import prop_hunter_results_wnba as wnba

def payload():
    home = {"id": "10", "displayName": "Home City Club", "shortDisplayName":"Home Club", "abbreviation":"HOM"}
    away = {"id": "20", "displayName": "Away City Club", "shortDisplayName":"Away Club", "abbreviation":"AWY"}
    def box(team, name, athlete):
        return {"team":copy.deepcopy(team),"statistics":[{"labels":["MIN","PTS","REB","AST","STL","BLK","TO"],
                "athletes":[{"athlete":{"id":athlete,"displayName":name},"stats":["20","15","4","3","1","0","2"]}]}]}
    return {"header":{"id":"123","competitions":[{"id":"123","date":"2026-07-12T21:00:00Z",
             "status":{"type":{"completed":True,"state":"post"}},
             "competitors":[{"homeAway":"home","team":home},{"homeAway":"away","team":away}]}]},
            "boxscore":{"players":[box(home,"Home Athlete","101"),box(away,"Away Athlete","202")]}}

def rows(module, data):
    if module is nba:
        with patch.object(module, "_espn_game_payload",return_value=(data,"espn_summary")):
            return module.espn_summary_players("123",[])
    with patch.object(module,"http_json",return_value=data):
        return module.espn_summary_players("123",[])

def comp(data):
    return data["header"]["competitions"][0]["competitors"]

def boxes(data):
    return data["boxscore"]["players"]

MISSING_OR_CONFLICT = (
    lambda d: boxes(d).pop(),
    lambda d: boxes(d)[0]["team"].pop("id"),
    lambda d: comp(d)[1]["team"].pop("id"),
    lambda d: comp(d)[1]["team"].pop("displayName"),
    lambda d: boxes(d)[0]["team"].update(id="999"),
    lambda d: boxes(d)[0].update(homeAway="away"),
    lambda d: boxes(d)[0]["team"].update(abbreviation="AWY"),
    lambda d: boxes(d)[0]["team"].update(shortDisplayName="Unknown Alias"),
    lambda d: boxes(d)[1]["team"].update(id="10"),
    lambda d: boxes(d)[0]["team"].update(homeAway="away"),
    lambda d: comp(d)[0].update(id="999"),
    lambda d: comp(d)[0]["team"].update(homeAway="away"),
    lambda d: boxes(d)[0]["team"].update(name=999),
    lambda d: comp(d)[0]["team"].update(name=999),
    lambda d: boxes(d)[0]["team"].update(id=True),
)

SAME_TEAMS = (
    lambda d: comp(d)[1]["team"].update(id="10"),
    lambda d: comp(d)[1].update(homeAway="home"),
    lambda d: comp(d)[1]["team"].update(displayName="Home City Club"),
)

class OpponentEvidenceTest(unittest.TestCase):
    def test_exact_opponents_from_both_roles(self):
        for module in (nba,wnba):
            with self.subTest(sport=module.__name__):
                data=payload()
                for flip in (False,True):
                    if flip: comp(data).reverse();boxes(data).reverse()
                    observed=rows(module,data)
                    self.assertEqual({row["player_name"]:row["opponent"] for row in observed},
                                  {"Home Athlete":"Away City Club","Away Athlete":"Home City Club"})
                    self.assertTrue(all(row["minutes"]==20 and row["points"]==15 for row in observed))

    def test_optional_opponent_unset_without_complete_or_consistent_team_proof(self):
        for module in (nba,wnba):
            for change in MISSING_OR_CONFLICT:
                data=payload();change(data)
                with self.subTest(sport=module.__name__,change=change):
                    observed=rows(module,data)
                    self.assertTrue(all("opponent" not in row for row in observed))
                    self.assertTrue(all(row["minutes"]==20 and row["points"]==15 for row in observed))
    def test_same_team_or_duplicate_role_rejected_by_existing_fixture_guard(self):
        for module in (nba,wnba):
            for change in SAME_TEAMS:
                data=payload();change(data)
                self.assertEqual(rows(module,data),[])

if __name__=="__main__":
    unittest.main()
