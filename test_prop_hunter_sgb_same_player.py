from types import SimpleNamespace as NS
import prop_hunter_builder_engine as eng


def _leg(player, market, point, odds, game="LAL @ MIN"):
    return NS(player=player, market=f"{market} Over {point}", odds=odds, probability=0.6,
              game=game, bookmaker="bet365", side="over", line=point,
              features={"bet_builder": True, "source": "bet365", "odds_observed": True},
              type="single")


def test_same_player_two_markets_same_game_allowed(monkeypatch):
    monkeypatch.setattr(eng, "_real_price", lambda x: True)
    legs = [_leg("Luka Doncic", "Assists", 4.5, 1.5), _leg("Luka Doncic", "Points", 24.5, 1.8)]
    assert eng._valid_combo(legs) is True


def test_same_player_cross_game_rejected(monkeypatch):
    monkeypatch.setattr(eng, "_real_price", lambda x: True)
    legs = [_leg("Luka Doncic", "Assists", 4.5, 1.5, "A @ B"), _leg("Luka Doncic", "Points", 24.5, 1.8, "C @ D")]
    assert eng._valid_combo(legs) is False


def test_same_player_same_market_rejected(monkeypatch):
    monkeypatch.setattr(eng, "_real_price", lambda x: True)
    legs = [_leg("Luka Doncic", "Points", 19.5, 1.3), _leg("Luka Doncic", "Points", 24.5, 1.8)]
    assert eng._valid_combo(legs) is False
