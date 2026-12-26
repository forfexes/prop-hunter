from prop_hunter_nfl_td_gap_preview import propose

GAME = "2026_14_AWAY_HOME"
SCHEDULE = [{"game_id": GAME, "gameday":"2026-12-13","home_team":"HOME","away_team":"AWAY","home_score":7,"away_score":0}]
PLAYERS = [{"gsis_id":"G0","pfr_id":"P0"},{"gsis_id":"G1","pfr_id":"P1"}]
SNAPS = [{"game_id":GAME,"team":"HOME","pfr_player_id":"P0","st_snaps":2}]
PLAYS = [
    {"game_id":GAME,"play_id":100,"touchdown":1,"td_player_id":"G1","td_team":"HOME","total_home_score":6,"total_away_score":0, "desc":"punt returned for touchdown"},
    {"game_id":GAME,"play_id":120,"touchdown":0,"total_home_score":7,"total_away_score":0},
    {"game_id":GAME,"play_id":999,"touchdown":0,"total_home_score":7,"total_away_score":0,"desc":"END GAME"}
]


def one(gsis="G0", **changes):
    return {"game_id":GAME,"game_date":"2026-12-13","team":"HOME","gsis_id":gsis,
            "touchdowns":None, "anytime_td":None, "two_plus_td":None, **changes}


def run(requests, plays=PLAYS, snaps=SNAPS, schedule=SCHEDULE, players=PLAYERS):
    return propose(requests, schedule, players, snaps, plays)


def test_returns_and_played_zero():
    result = run([one("G1"),one(),one("DNP")])
    assert [r["gsis_id"] for r in result] == ["G1","G0"]
    assert result[0]["values"] == {"touchdowns":1,"anytime_td":1,"two_plus_td":0}
    assert result[1]["values"] == {"touchdowns":0,"anytime_td":0,"two_plus_td":0}


def test_deduplicates_identical_play_but_rejects_conflicts():
    assert run([one("G1")], plays=PLAYS + [PLAYS[0]])[0]["values"]["touchdowns"] == 1
    assert not run([one("G1")], plays=PLAYS + [dict(PLAYS[0], td_player_id="G0")])


def test_requires_complete_final_pbp_and_scorer():
    assert not run([one()], plays=PLAYS[:-1])
    assert not run([one()], plays=PLAYS[1:])
    assert not run([one()], plays=[dict(PLAYS[0], td_player_id=""),*PLAYS[1:]])
    assert not run([one()], schedule=[dict(SCHEDULE[0],home_score=None)])
    assert not run([one()], schedule=[dict(SCHEDULE[0],home_score=10)])


def test_preserves_populated_fields_and_declines_conflicting_outcomes():
    result = run([one("G1", touchdowns=1)])
    assert result[0]["values"] == {"anytime_td":1,"two_plus_td":0}
    assert not run([one("G1", touchdowns=2)])


def test_exact_fixture_team_crosswalk_and_date():
    assert not run([one(team="AWAY"),one(game_date="2026-12-14"),one(game_id="other")])
    assert not run([one()], players=PLAYERS + [{"gsis_id":"other","pfr_id":"P0"}])
    assert not run([one()], snaps=SNAPS+[dict(SNAPS[0],team="AWAY")])
    assert not run([one()], snaps=[dict(SNAPS[0],st_snaps=0)])


def test_nflverse_order_sequence_handles_inserted_timeout():
    timeout = dict(PLAYS[0], play_id=110, order_sequence=90, play_type="no_play",
                   touchdown=0, td_team="", td_player_id="", total_home_score=0)
    rows = [dict(PLAYS[0], order_sequence=100), timeout,
            dict(PLAYS[1], order_sequence=120), dict(PLAYS[2], order_sequence=999)]
    assert len(run([one("G1")], plays=rows)) == 1
    rows[0].pop("order_sequence")
    assert run([one("G1")], plays=rows) == []

def test_rejects_duplicate_fixture_rows_regardless_of_order():
    malformed = dict(SCHEDULE[0], home_score=None)
    for other in (malformed, SCHEDULE[0], dict(SCHEDULE[0], away_team="OTHER")):
        for schedule in ([other, SCHEDULE[0]], [SCHEDULE[0], other]):
            assert not run([one(), one("G1")], schedule=schedule)


def test_rejects_conflicting_snap_rows_regardless_of_order():
    for other in (dict(SNAPS[0], st_snaps=0),
                  dict(SNAPS[0], st_snaps=1),
                  dict(SNAPS[0], st_snaps=None),
                  dict(SNAPS[0], team="OTHER"),
                  dict(SNAPS[0], team="AWAY", st_snaps=0),
                  dict(SNAPS[0], team="AWAY", st_snaps=2)):
        for snaps in ([other, SNAPS[0]], [SNAPS[0], other]):
            assert not run([one()], snaps=snaps)


def test_identical_snaps_stay_valid_but_missing_or_zero_does_not_prove_play():
    assert run([one()], snaps=SNAPS + SNAPS)[0]["values"]["touchdowns"] == 0
    assert not run([one()], snaps=[])
    assert not run([one()], snaps=[dict(SNAPS[0], st_snaps=None)])
    assert not run([one()], snaps=[dict(SNAPS[0], st_snaps=0)])
    assert run([one("G1")], snaps=[])[0]["values"]["touchdowns"] == 1


def test_cli_local_snapshots_no_provider_request():
    import csv
    import io
    import json
    from contextlib import redirect_stdout
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from unittest.mock import patch
    import prop_hunter_nfl_td_gap_preview as preview

    with TemporaryDirectory() as temp:
        root = Path(temp)
        (root / "requests.json").write_text(json.dumps([one(), one("G1")]))
        inputs = {"schedules": SCHEDULE, "players": PLAYERS,
                  "snaps": SNAPS + [dict(SNAPS[0], st_snaps=0)], "pbp": PLAYS}
        argv = ["preview", "--season", "2026", "--requests", str(root / "requests.json")]
        for name, rows in inputs.items():
            path = root / (name + ".csv")
            with path.open("w", newline="") as file:
                writer = csv.DictWriter(file, sorted(set().union(*(row.keys() for row in rows))))
                writer.writeheader()
                writer.writerows(rows)
            argv.extend(["--" + name, str(path)])
        output = io.StringIO()
        with patch("sys.argv", argv), patch.object(preview, "urlopen") as network, redirect_stdout(output):
            preview.main()
        network.assert_not_called()
        result = json.loads(output.getvalue())
        assert [row["gsis_id"] for row in result] == ["G1"]
        assert result[0]["values"]["touchdowns"] == 1


def load_tests(loader, tests, pattern):
    import unittest
    return unittest.TestSuite(unittest.FunctionTestCase(func)
                              for name, func in sorted(globals().items())
                              if name.startswith("test_") and callable(func))
