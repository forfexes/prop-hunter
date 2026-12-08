import unittest
from unittest.mock import patch
import prop_hunter_image_cards as c

class FakeImg:
    pass

TEAMS={"sports":[{"leagues":[{"teams":[
 {"team":{"displayName":"San Diego State Aztecs","shortDisplayName":"San Diego St","name":"Aztecs","nickname":"Aztecs","abbreviation":"SDSU","logos":[{"href":"http://x/sdsu.png"}]}},
 {"team":{"displayName":"San Diego Toreros","shortDisplayName":"San Diego","name":"Toreros","nickname":"Toreros","abbreviation":"USD","logos":[{"href":"http://x/usd.png"}]}},
]}]}]}

class SchoolNames(unittest.TestCase):
    def run_lookup(self, name):
        c._CACHE.pop("teams:college-football", None)
        seen=[]
        with patch.object(c, "_get_json", return_value=TEAMS), \
             patch.object(c, "_get_image", side_effect=lambda u,*a,**k: seen.append(u)):
            try:
                c.team_logo(name, ("football","college-football"))
            except Exception:
                pass
        return seen

    def test_bare_school_name_and_ranking_prefix_resolve(self):
        for n in ("San Diego State", "(23) San Diego State"):
            self.assertTrue(any("sdsu" in u for u in self.run_lookup(n)), n)

    def test_other_school_not_borrowed(self):
        self.assertFalse(any("sdsu" in u for u in self.run_lookup("San Diego")))

    def test_trailing_rank_suffix_is_removed(self):
        for n in ("San Diego State (#8)", "San Diego State (8)"):
            self.assertTrue(any("sdsu" in u for u in self.run_lookup(n)), n)

    def test_ranked_team_with_parenthesised_state_is_not_stripped(self):
        self.assertFalse(any("sdsu" in u for u in self.run_lookup("San Diego State (FL)")))


if __name__=="__main__":
    unittest.main()
