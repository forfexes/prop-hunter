from datetime import date
import prop_hunter_results_nfl as nfl

def _g(**kw):
    base = {"game_id": "2026_16_AAA_HHH", "season": 2026, "week": 16, "game_type": "REG",
            "gameday": "2026-12-25", "away_team": "AAA", "home_team": "HHH",
            "away_score": 20, "home_score": 17, "gametime": "16:30"}
    base.update(kw)
    return base

def test_observed_gametime_becomes_utc_kickoff():
    meta = nfl._completed_schedule(_g(), date(2026, 12, 30))
    assert meta["start_time_utc"] == "2026-12-25T21:30:00+00:00"
    late = nfl._completed_schedule(_g(game_id="2026_16_BBB_CCC", away_team="BBB", home_team="CCC",
                                      gametime="20:15"), date(2026, 12, 30))
    assert late["start_time_utc"] == "2026-12-26T01:15:00+00:00"

def test_missing_or_malformed_gametime_adds_nothing_and_keeps_fixture():
    for value in (None, "", "TBD", "4:30 PM", "25:00", "16:61", 1630):
        meta = nfl._completed_schedule(_g(gametime=value), date(2026, 12, 30))
        assert meta is not None and "start_time_utc" not in meta
    g = _g(); del g["gametime"]
    assert "start_time_utc" not in nfl._completed_schedule(g, date(2026, 12, 30))

def test_gates_unchanged_for_unfinished_fixture():
    assert nfl._completed_schedule(_g(home_score=None), date(2026, 12, 30)) is None
    assert nfl._completed_schedule(_g(), date(2026, 12, 25)) is None
