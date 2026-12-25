"""Offline: NFL touchdown markets settle only from evidence.

Missing / NaN / negative / unparseable TD parts are unknown (pick stays open),
a loss needs both components observed or a documented explicit zero, and an
observed sum >= threshold is a win. Entry points: stat_value, the ESPN fallback
probe, ESPN summary_rows -> settler.main(). No network, DB or Telegram."""
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

import prop_hunter_settler as S
from prop_hunter_nfl_espn import summary_rows

TD = {"anytime_td": 1, "two_plus_td": 2, "three_plus_td": 3}
NFL = {"sport": "AMERICAN_FOOTBALL", "league": "NFL"}
BAD = (None, float("nan"), float("inf"), -1, -0.0001, "n/a", "", "1.5", 0.5, True, [], {}, "0%", "1,0", 100)


def val(rec=None, rush=None, stat="anytime_td", **extra):
    gl = dict(NFL, **extra)
    if rec is not None:
        gl["receiving_touchdowns"] = rec
    if rush is not None:
        gl["rushing_touchdowns"] = rush
    return S.stat_value(gl, stat)


@pytest.mark.parametrize("stat", TD)
def test_no_td_data_is_unknown(stat):
    for gl in ({}, {"receiving_touchdowns": None, "rushing_touchdowns": None},
               {"passing_touchdowns": 3, "passing_yards": 280}, {"receiving_yards": 90}):
        assert S.stat_value({**NFL, **gl}, stat) is None, (stat, gl)
    assert S.result_for_value(S.stat_value(dict(NFL), stat), None, "over") == "no_result"


@pytest.mark.parametrize("stat", TD)
@pytest.mark.parametrize("bad", BAD, ids=repr)
def test_invalid_part_never_makes_a_loss(stat, bad):
    # valid part below threshold + invalid other part -> unknown
    assert S.stat_value({**NFL, "receiving_touchdowns": 0, "rushing_touchdowns": bad}, stat) is None
    assert S.stat_value({**NFL, "receiving_touchdowns": bad, "rushing_touchdowns": 0}, stat) is None
    assert S.stat_value({**NFL, "receiving_touchdowns": bad, "rushing_touchdowns": bad}, stat) is None


@pytest.mark.parametrize("stat", TD)
def test_one_missing_part_below_threshold_is_open(stat):
    need = TD[stat]
    for below in range(need):
        assert val(rec=below, stat=stat) is None, (stat, below)
        assert val(rush=below, stat=stat) is None, (stat, below)


@pytest.mark.parametrize("stat", TD)
def test_one_observed_part_at_or_above_threshold_is_win(stat):
    need = TD[stat]
    assert val(rec=need, stat=stat) is True
    assert val(rush=need + 1, stat=stat) is True
    assert val(rec=need, rush=None, stat=stat, rushing_touchdowns="n/a") is True  # junk other part


@pytest.mark.parametrize("stat", TD)
def test_both_observed_zero_is_a_loss_and_sums_cross_threshold(stat):
    need = TD[stat]
    assert val(rec=0, rush=0, stat=stat) is False
    assert val(rec=0.0, rush=0.0, stat=stat) is False
    for rec in range(4):
        for rush in range(4):
            assert val(rec=rec, rush=rush, stat=stat) is (rec + rush >= need), (stat, rec, rush)
    assert S.stat_value({**NFL, "receiving_touchdowns": "1", "rushing_touchdowns": "0"}, "anytime_td") is True


@pytest.mark.parametrize("stat", TD)
def test_no_marker_exists_any_marker_value_is_irrelevant(stat):
    """There is no explicit-zero marker: whatever a row carries under that name
    (incl. unhashable / malformed values) can neither rescue a missing part nor raise."""
    for marker in ([[]], [{}], [[], {}], ["rushing_touchdowns"], ["receiving_touchdowns", "rushing_touchdowns"],
                   ["receiving_touchdowns", "receiving_touchdowns"], "rushing_touchdowns", {}, {"a": 1}, 1, True):
        base = dict(NFL, td_zero_components=marker)
        assert S.stat_value(base, stat) is None, marker                                  # no data at all
        assert S.stat_value({**base, "receiving_touchdowns": 0}, stat) is None, marker   # one real 0, one missing
        assert S.stat_value({**base, "rushing_touchdowns": 0}, stat) is None, marker
        assert S.stat_value({**base, "receiving_touchdowns": TD[stat]}, stat) is True, marker
        assert S.stat_value({**base, "receiving_touchdowns": 0, "rushing_touchdowns": 0}, stat) is False, marker
    assert not hasattr(S, "_TD_ZERO_MARKER") and "td_zero_components" not in open("prop_hunter_settler.py").read()


@pytest.mark.parametrize("stat", TD)
@pytest.mark.parametrize("text", ["0%", "1%", "100%", "1,0", "1,5", "+1", "-0", "1e0", "0x1", " 1", "1 ", "1\n", "١",
                                  "1.", ".5", "1.5", "１", "TD", "1/2", "nan", "inf", "100", "007x"])
def test_text_is_never_reinterpreted_as_a_count(stat, text):
    assert S._td_component(text) is None
    assert S.stat_value({**NFL, "receiving_touchdowns": text, "rushing_touchdowns": 0}, stat) is None
    assert S.stat_value({**NFL, "receiving_touchdowns": text, "rushing_touchdowns": TD[stat]}, stat) is True


def test_strict_count_accepts_only_whole_non_negative_decimals():
    for ok, expect in ((0, 0), (3, 3), (2.0, 2), ("0", 0), ("2", 2), ("2.0", 2), ("02", 2), ("10", 10), (99, 99)):
        assert S._td_component(ok) == expect, ok
    for bad in (True, False, -1, 100, 0.5, 2.0000001, float("nan"), float("inf"), float("-inf"), 10 ** 30, None, b"1", 1 + 0j):
        assert S._td_component(bad) is None, bad


def test_espn_name_day_fallback_never_grades_even_complete_td_fields():
    pick = {"player_name": "Test Quarterback", "sport": "NFL", "league": "NFL", "date": "2026-12-20"}
    with patch("prop_hunter_espn_boxscore.espn_player_statline",
               return_value={"passing_yards": 250.0, "passing_touchdowns": 2.0,
                             "receiving_touchdowns": 0.0, "rushing_touchdowns": 0.0}) as probe:
        assert S._espn_fallback_gamelog(dict(pick), "anytime_td") is None
        assert S._espn_fallback_gamelog(dict(pick), "passing_touchdowns") is None
        probe.assert_not_called()
    native = dict(pick, game_id="2026_15_AAA_BBB", source="nflreadpy")
    row = {"player_name":"Test Quarterback", "league":"NFL", "source":"nflreadpy",
           "game_id":"2026_15_AAA_BBB", "game_date":"2026-12-20",
           "passing_touchdowns":2, "raw":{"passing_tds":2}}
    assert S.find_gamelog(native, [row]) == row
    assert S.stat_value(row, "passing_touchdowns") == 2.0


# ---- end to end: ESPN summary -> gamelog row -> settler.main() ------------------------
EVENT = {"id": "123", "date": "2026-10-30T00:15:00Z",
         "status": {"type": {"completed": True, "state": "post"}}}
GROUPS = {
    "receiving": (["REC", "YDS", "TD", "TGTS"], "{rec}"),
    "rushing": (["CAR", "YDS", "TD"], "{rush}"),
}


def summary(groups):
    stats = []
    for name, stat in groups.items():
        labels = {"receiving": ["REC", "YDS", "TD", "TGTS"], "rushing": ["CAR", "YDS", "TD"]}[name]
        stats.append({"name": name, "labels": labels,
                      "athletes": [{"athlete": {"id": "17", "displayName": "Test Receiver"}, "stats": stat}]})
    return {"header": {"id": "123", "competitions": [deepcopy(EVENT)]},
            "boxscore": {"players": [{"team": {"abbreviation": "BUF"}, "statistics": stats}]}}


def espn_row(groups):
    rows = summary_rows(summary(groups), EVENT, {"test receiver"})
    assert len(rows) == 1
    return rows[0]


def run_settler(row, market="Anytime TD"):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 10, 31, 12, 0, tzinfo=timezone.utc)
    pick = {"player": "Test Receiver", "player_name": "Test Receiver", "market": market, "sport": "NFL",
            "league": "NFL", "date": "2026-10-29", "commence_time": "2026-10-30T00:15:00Z",
            "game_id": "123", "direction": "over", "line": 0.5, "status": "pending"}
    saved = {}
    with patch.object(S, "datetime", Clock), patch.object(S, "load_picks", return_value=[pick]), \
            patch.object(S, "_load_relevant_gamelogs", return_value=[row]), \
            patch.object(S, "_espn_fallback_gamelog", return_value=None), \
            patch.object(S, "safe_json_write", side_effect=lambda p, v: saved.update({p: v})), \
            patch.object(S, "persist_settlements") as db:
        S.main()
    return db.call_args[0][0]


def test_espn_receiver_with_only_receiving_group_below_threshold_stays_open():
    row = espn_row({"receiving": ["5", "60", "0", "7"]})
    assert "rushing_touchdowns" not in row and "anytime_td" not in row
    assert S.stat_value(row, "anytime_td") is None
    assert run_settler(row) == []


def test_espn_receiver_receiving_td_proves_win_without_rushing_group():
    row = espn_row({"receiving": ["5", "60", "1", "7"]})
    assert S.stat_value(row, "anytime_td") is True
    assert S.stat_value(row, "two_plus_td") is None
    settled = run_settler(row)
    assert len(settled) == 1 and settled[0]["result"] == "win" and settled[0]["actual_value"] == 1.0


def test_espn_both_groups_zero_is_a_real_loss_and_open_otherwise():
    row = espn_row({"receiving": ["5", "60", "0", "7"], "rushing": ["2", "9", "0"]})
    assert S.stat_value(row, "anytime_td") == 0  # ESPN adapter wrote an explicit 0.0 for both observed parts
    settled = run_settler(row)
    assert len(settled) == 1 and settled[0]["result"] == "loss" and settled[0]["actual_value"] == 0.0


def test_espn_unparseable_td_cell_stays_open_end_to_end():
    row = espn_row({"receiving": ["5", "60", "--", "7"], "rushing": ["2", "9", "0"]})
    assert "receiving_touchdowns" not in row
    assert run_settler(row) == []
