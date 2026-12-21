from prop_hunter_settler import _strict_fixture_matchup


def _m(game, teams, reporter=True):
    return _strict_fixture_matchup({"game": game, "_reporter_only": reporter}, {"fixture_teams": teams})


BOS = ["Boston Celtics", "Celtics", "BOS"]
WSH = ["Washington Wizards", "Wizards", "WSH"]


def test_was_vs_wsh_matches():
    assert _m("WAS Wizards @ BOS Celtics", [BOS, WSH])
    assert _m("BOS Celtics @ WAS Wizards", [BOS, WSH])


def test_gs_and_ny_alias():
    assert _m("GS Warriors @ NY Knicks", [["Golden State Warriors", "Warriors", "GS"], ["New York Knicks", "Knicks", "NY"]])


def test_wrong_opponent_still_rejected():
    assert not _m("WAS Wizards @ MIA Heat", [BOS, WSH])
    assert not _m("WAS Wizards @ BOS Celtics", [BOS, WSH], reporter=False)
