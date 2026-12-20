import prophunter_results as R

START = "2026-12-17T00:10:00Z"


def leg():
    return {"sport": "NBA", "player": "Zion Williamson", "market": "Rebounds Over 5.5", "direction": "over",
            "game": "New Orleans Pelicans @ Utah Jazz", "event_id": "35194791", "date": "2026-12-16",
            "commence_time": "2026-12-17T00:10:00+00:00"}


def row(teams=None):
    raw = {"start_time_utc": START}
    if teams:
        raw["fixture_teams"] = teams
    return {"game_id": "401910126", "result_id": "r1", "actual_value": 8, "sport": "NBA",
            "result_raw": {"source": "espn_summary", "game_id": "401910126", "game_date": "2026-12-17", "raw": raw}}


def test_missing_fixture_teams_are_taken_from_the_official_header_when_start_matches(monkeypatch):
    R._OFFICIAL_FIXTURE_TEAMS_CACHE.clear()
    monkeypatch.setattr(R, "_official_fixture_teams", lambda gid, start: [["New Orleans Pelicans", "Pelicans", "NO"], ["Utah Jazz", "Jazz", "UTA"]])
    assert R._late_official_fixture_verified(leg(), row())


def test_no_official_header_means_still_unverified(monkeypatch):
    monkeypatch.setattr(R, "_official_fixture_teams", lambda gid, start: None)
    assert not R._late_official_fixture_verified(leg(), row())


def test_wrong_official_matchup_is_rejected(monkeypatch):
    monkeypatch.setattr(R, "_official_fixture_teams", lambda gid, start: [["Boston Celtics"], ["Miami Heat"]])
    assert not R._late_official_fixture_verified(leg(), row())


def test_book_abbreviation_nicknames_match_official_triples(monkeypatch):
    monkeypatch.setattr(R, "_official_fixture_teams",
                        lambda gid, start: [["Golden State Warriors", "Warriors", "GS"], ["Indiana Pacers", "Pacers", "IND"]])
    quoted = dict(leg(), game="GS Warriors @ IND Pacers")
    assert R._late_official_fixture_verified(quoted, row())
    wrong = dict(leg(), game="GS Warriors @ BOS Celtics")
    assert not R._late_official_fixture_verified(wrong, row())
