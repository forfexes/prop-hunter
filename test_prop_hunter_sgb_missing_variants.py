from types import SimpleNamespace as NS
import prop_hunter_builder_engine as eng


def _leg(player, market, point, odds, game="LAL @ MIN", direction="over", prob=0.6, feats=None):
    f = {"bet_builder": True, "source": "bet365", "odds_observed": True}
    f.update(feats or {})
    return NS(player=player, market=market, odds=odds, probability=prob, game=game,
              bookmaker="bet365", direction=direction, point=point, features=f, type="single")


def _ok(monkeypatch):
    monkeypatch.setattr(eng, "_real_price", lambda x: True)


def test_same_player_two_markets_same_game(monkeypatch):
    _ok(monkeypatch)
    assert eng._valid_combo([_leg("Luka Doncic", "Assists", 4.5, 1.5), _leg("Luka Doncic", "Points", 24.5, 1.8)])


def test_same_player_cross_game_or_same_market_rejected(monkeypatch):
    _ok(monkeypatch)
    assert not eng._valid_combo([_leg("L D", "Assists", 4.5, 1.5, "A @ B"), _leg("L D", "Points", 24.5, 1.8, "C @ D")])
    assert not eng._valid_combo([_leg("L D", "Points", 19.5, 1.3), _leg("L D", "Points", 24.5, 1.8)])


def test_double_double_yes_allowed_in_builder(monkeypatch):
    _ok(monkeypatch)
    dd = _leg("Camara", "Double Double", 0.5, 2.6, direction="yes")
    assert eng._is_dd_yes(dd)
    assert eng._valid_combo([dd, _leg("Okongwu", "Rebounds", 6.5, 1.7)])
    assert "Double Double" in eng._leg_text(dd) and "Yes" not in eng._leg_text(dd)


def test_double_double_no_and_unders_rejected(monkeypatch):
    _ok(monkeypatch)
    assert not eng._valid_combo([_leg("A", "Double Double", 0.5, 1.5, direction="no"), _leg("B", "Rebounds", 6.5, 1.7)])
    assert not eng._valid_combo([_leg("A", "Points", 20.5, 1.9, direction="under"), _leg("B", "Rebounds", 6.5, 1.7)])


def test_points_and_combo_milestones_get_proven_cap():
    feats = dict(gamelog_l15_direction="over", gamelog_l15_line=24.5, gamelog_l15_hits=12, gamelog_l15_n=15)
    for m in ("Points Over 24.5", "Points + Assists Over 24.5", "Assists & Rebounds Over 24.5"):
        assert eng._milestone_over_proven(_leg("X", m, 24.5, 2.8, feats=feats)), m
