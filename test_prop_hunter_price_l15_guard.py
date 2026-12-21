from types import SimpleNamespace as P
import prop_hunter_builder_engine as B


def _prop(point, hits, n=15, odds=2.75):
    return P(market="Points", direction="over", point=point, odds=odds, bookmaker="bovada",
             features=dict(gamelog_l15_line=point, gamelog_l15_hits=hits, gamelog_l15_n=n, gamelog_l15_direction="over"))


def test_impossible_price_is_rejected():
    assert B._price_contradicts_l15(_prop(5.5, 15), 2.75)


def test_normal_prices_pass():
    assert not B._price_contradicts_l15(_prop(19.5, 13, odds=1.59), 1.59)
    assert not B._price_contradicts_l15(_prop(17.5, 12, odds=1.77), 1.77)


def test_bovada_period_markets_skipped():
    import prop_hunter_keyless_books as K
    ev = [{"id": "1", "startTime": 4102444800000, "description": "A @ B", "competitors": [{"home": True, "name": "B"}, {"name": "A"}],
           "displayGroups": [{"description": "Player Props", "markets": [
               {"description": "Total Points 1st Quarter - Luka Doncic", "outcomes": [{"description": "Over", "price": {"handicap": "5.5", "american": "+175"}}]},
               {"description": "Total Points 2nd Half - Luka Doncic", "outcomes": [{"description": "Over", "price": {"handicap": "12.5", "american": "-110"}}]}]}]}]
    assert K.parse_bovada_events(ev, "NBA") == []
