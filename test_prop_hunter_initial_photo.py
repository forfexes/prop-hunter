import unittest
from unittest.mock import patch
import prop_hunter_image_cards as c

def items(*rows):
    return {"items": [{"id": i, "displayName": n, "league": "nhl"} for i, n in rows]}

class InitialPhoto(unittest.TestCase):
    def lookup(self, name, data):
        c._CACHE.clear()
        urls = []
        with patch.object(c, "_get_json", return_value=data), \
             patch.object(c, "_get_image", side_effect=lambda u: urls.append(u)):
            c.player_photo(name, ("hockey", "nhl"))
        return urls

    def test_unique_initial_and_surname_resolves(self):
        urls = self.lookup("C. Wolanin", items(("111", "Christian Wolanin"), ("222", "Chris Smith")))
        self.assertTrue(urls and urls[0].endswith("/111.png"))

    def test_two_athletes_with_same_initial_stay_blocked(self):
        urls = self.lookup("J. Willis", items(("1", "Jordan Willis"), ("2", "Jack Willis")))
        self.assertEqual(urls, [])

    def test_wrong_initial_stays_blocked(self):
        self.assertEqual(self.lookup("C. Wolanin", items(("9", "Adam Wolanin"))), [])

if __name__ == "__main__":
    unittest.main()
