import unittest
import prop_hunter_retrosheet_import as m


def prop(market, **kw):
    return m.Prop(player="Nikola Jokic", market=market, odds=2.6, point=None, sport="NBA",
                  emoji="🏀", game="DEN @ LAL", features={"fair_prob": 0.62}, **kw)


class BinaryPropsTest(unittest.TestCase):
    def test_lineless_markets_detected(self):
        for label in ("Double Double", "Triple-Double", "player_triple_double"):
            self.assertTrue(m._is_lineless_binary_market(label), label)
        self.assertFalse(m._is_lineless_binary_market("Points"))

    def test_double_double_survives_rescue_without_line(self):
        out = m.rescue_picks_from_props([prop("Double Double")])
        self.assertEqual(len(out), 1)

    def test_plain_basket_prop_without_line_still_rejected(self):
        self.assertEqual(m.rescue_picks_from_props([prop("Points")]), [])

    def test_probability_fallback_for_binary_market(self):
        p = m.Prop(player="X Y", market="Triple Double", odds=4.0, point=None,
                   sport="NBA", emoji="🏀", game="A @ B")
        self.assertIsNotNone(m._source_prop_probability(p))


if __name__ == "__main__":
    unittest.main()
