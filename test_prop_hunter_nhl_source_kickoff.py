"""Offline preselection regressions for price sources with shifted NHL kickoff."""
import ast
from datetime import datetime
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import prop_hunter_nhl_cards as nhl
import prop_hunter_matchup as schedule

OFFICIAL = "2026-12-04T00:00:00Z"
NOW = datetime.fromisoformat("2026-12-03T19:00:00+00:00")
GAME = "Florida Panthers @ Toronto Maple Leafs"


def fixture_feed(url):
    if url.endswith("/standings/now"):
        return {"standings": [
            {"teamAbbrev": "FLA", "teamName": "Florida Panthers"},
            {"teamAbbrev": "TOR", "teamName": "Toronto Maple Leafs"},
        ]}
    return {"gameWeek": [{"games": [{
        "id": 2026020448, "homeTeam": {"abbrev": "TOR"},
        "awayTeam": {"abbrev": "FLA"}, "startTimeUTC": OFFICIAL
    }]}]}


def item(when, book="kambi", game=GAME, sport="NHL"):
    return SimpleNamespace(
        sport=sport, game=game, commence_time=when, odds=1.84,
        features={"bookmaker": book, "odds_observed": True},
    )


def extract_core(name, scope):
    file = Path(__file__).with_name("prophunter_core_1391.py")
    tree = ast.parse(file.read_text())
    fn = next(x for x in tree.body if isinstance(x, ast.FunctionDef) and x.name == name)
    exec(compile(ast.Module(body=[fn], type_ignores=[]), str(file), "exec"), scope)
    return scope[name]


def test_only_exact_full_fixture_quote_survives_without_mutating_sources():
    good = item(OFFICIAL)
    same_in_et = item("2026-12-03T19:00:00-05:00", game="FLA @ TOR")
    late = [item(f"2026-12-04T00:{minute:02}:00Z", book) for minute, book in
            [(8, "bovada"), (9, "fanduel"), (10, "draftkings")]]
    unknown = item(OFFICIAL, game="Unknown @ TOR")
    reversed_teams = item(OFFICIAL, game="TOR @ FLA")
    same_teams = item(OFFICIAL, game="FLA @ FLA")
    no_zone = item("2026-12-04T00:00:00")
    missing = item(None)
    elapsed = item("2026-12-03T18:59:59Z")
    outside_nhl = item(None, sport="SHL")
    incoming = [good, same_in_et, *late, unknown, reversed_teams, same_teams,
                no_zone, missing, elapsed, outside_nhl]
    before = [(x.commence_time, x.odds, dict(x.features)) for x in incoming]
    valid, rejects = nhl.filter_verified_nhl_starts(incoming, fixture_feed, now=NOW)
    assert valid == [good, same_in_et, outside_nhl]
    assert rejects == {"official_exact_fixture_unverified": 6,
                       "missing_or_invalid_source_time": 2, "stale_source_time": 1}
    assert before == [(x.commence_time, x.odds, x.features) for x in incoming]


def test_unavailable_verified_source_does_not_affect_other_sports():
    nba = item(None, sport="NBA")
    valid, rejects = nhl.filter_verified_nhl_starts(
        [item(OFFICIAL), nba], lambda url: None, now=NOW)
    assert valid == [nba]
    assert rejects == {"official_exact_fixture_unverified": 1}


def test_missing_nhl_quote_kickoff_cannot_be_filled_from_schedule():
    enrich = extract_core("enrich_commence", {
        "datetime": datetime, "log": logging.getLogger(__name__),
    })
    nhl_without = item(None)
    nba_without = item(None, sport="NBA")
    with patch.object(schedule, "game_start", return_value=OFFICIAL) as start, \
         patch.object(schedule, "game_venue", return_value=None):
        assert enrich([nhl_without, nba_without]) == [nhl_without, nba_without]
    start.assert_called_once_with("NBA", GAME)
    assert nhl_without.commence_time is None
    assert nba_without.commence_time is not None


def test_core_run_passes_only_exact_nhl_rows_to_ranking():
    good = item(OFFICIAL)
    bad = item("2026-12-04T00:10:00Z", "draftkings")
    seen = []

    class AnalysisReached(Exception):
        pass

    def analyse(props, **kwargs):
        seen.extend(props)
        raise AnalysisReached

    run = extract_core("run", {
        "log": logging.getLogger(__name__), "PH_RUNTIME_VERSION": "offline",
        "gather": lambda sport: [bad, good], "analyse": analyse,
    })
    original = nhl.filter_verified_nhl_starts
    with patch.object(nhl, "filter_verified_nhl_starts",
                      side_effect=lambda rows, _: original(rows, fixture_feed, now=NOW)):
        try:
            run(dry_run=True, sport_filter="NHL")
        except AnalysisReached:
            pass
    assert seen == [good]
