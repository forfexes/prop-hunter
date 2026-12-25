"""Offline: NFL TD evidence from producer to settlement (no network, DB or Telegram).

nflverse frame -> prop_hunter_results_nfl.nflreadpy_weekly -> settler.main (singles),
ESPN summary -> summary_rows -> settler.main, legacy rows (normalized 0 / raw null,
forged aggregates), extras, feature builder, and Cross/Ladder tickets via the
reporter's _settle_combo. Strict fixture identity is never relaxed."""
import sys
import types
from copy import deepcopy
from datetime import datetime, timezone
from unittest.mock import patch

import pytest
import unittest

import prop_hunter_feature_builder as FB
import prop_hunter_results_nfl as R
import prop_hunter_settler as S
import prop_hunter_settler_extras as X
import prophunter_results as P
from prop_hunter_nfl_espn import summary_rows

NAN = float("nan")
GAME = "2026_08_MIA_BUF"


class Frame:
    def __init__(self, rows):
        self.rows = rows

    def iterrows(self):
        return enumerate(self.rows)


def produce(*, rec, rush, name="Test Receiver", passing=0):
    row = dict(season=2026, week=8, game_id=GAME, team="BUF", opponent_team="MIA", player_display_name=name,
               player_id="00-0123456", season_type="REG",
               receiving_tds=rec, rushing_tds=rush, passing_tds=passing, gameday="2026-10-29")
    mod = types.ModuleType("nflreadpy")
    mod.load_player_stats = lambda **kw: Frame([row])
    mod.load_schedules = lambda **kw: Frame([dict(season=2026, week=8, away_team="MIA", home_team="BUF",
                                                  game_id=GAME, gameday="2026-10-29", game_type="REG", away_score=20, home_score=21)])
    with patch.dict(sys.modules, {"nflreadpy": mod}):
        rows = R.nflreadpy_weekly([2026], [name])
    assert len(rows) == 1
    return rows[0]


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 10, 31, 12, 0, tzinfo=timezone.utc)


def pick(market="Anytime TD", name="Test Receiver", game_id=GAME):
    return {"player": name, "player_name": name, "market": market, "sport": "NFL", "league": "NFL",
            "date": "2026-10-29", "commence_time": "2026-10-30T00:15:00Z", "game_id": game_id,
            "direction": "over", "line": 0.5, "status": "pending"}


def settle(row, market="Anytime TD", game_id=GAME):
    with patch.object(S, "datetime", Clock), patch.object(S, "load_picks", return_value=[pick(market, game_id=game_id)]), \
            patch.object(S, "_load_relevant_gamelogs", return_value=[row]), \
            patch.object(S, "_espn_fallback_gamelog", return_value=None), \
            patch.object(S, "learn_aliases", return_value={}), \
            patch.object(S, "safe_json_write"), patch.object(S, "persist_settlements") as db:
        S.main()
    return db.call_args[0][0]


def outcome(row, market="Anytime TD"):
    done = settle(row, market)
    return done[0]["result"] if done else None


# ---- producer: never writes a synthetic zero -------------------------------------------
@pytest.mark.parametrize("rec,rush", [(NAN, 0), (None, 0), ("1,0", 0), ("0%", "0%"), (-1, 0), (0, "n/a"), (NAN, NAN),
                                      (0, None), (100, 0), (True, 0), ("", 0)])
def test_producer_invalid_part_is_unknown_never_zero(rec, rush):
    row = produce(rec=rec, rush=rush)
    assert row["touchdowns"] is None
    assert row["anytime_td"] is None and row["two_plus_td"] is None and row["three_plus_td"] is None
    assert outcome(row) is None


def test_producer_two_valid_zeros_is_exact_loss():
    row = produce(rec=0, rush=0)
    assert (row["receiving_touchdowns"], row["rushing_touchdowns"], row["touchdowns"]) == (0, 0, 0)
    assert (row["anytime_td"], row["two_plus_td"], row["three_plus_td"]) == (0.0, 0.0, 0.0)
    assert outcome(row) == "loss"


def test_producer_partial_proof_is_win_only():
    row = produce(rec=1, rush=NAN)
    assert row["touchdowns"] is None and row["anytime_td"] == 1.0
    assert row["two_plus_td"] is None and row["three_plus_td"] is None
    assert outcome(row) == "win"
    assert outcome(row, "2+ TD") is None
    assert outcome(produce(rec=0, rush=NAN)) is None
    two = produce(rec=2, rush=None)
    assert two["two_plus_td"] == 1.0 and outcome(two, "2+ TD") == "win" and outcome(two, "3+ TD") is None


@pytest.mark.parametrize("rec,rush,flags", [(0, 1, (1, 0, 0)), (1, 1, (1, 1, 0)), (2, 1, (1, 1, 1)), ("2", "0.0", (1, 1, 0))])
def test_producer_exact_aggregates(rec, rush, flags):
    row = produce(rec=rec, rush=rush)
    assert row["touchdowns"] == int(float(rec)) + int(float(rush))
    assert (row["anytime_td"], row["two_plus_td"], row["three_plus_td"]) == tuple(float(f) for f in flags)


def test_producer_passing_td_not_defaulted():
    assert produce(rec=0, rush=0, passing=NAN)["passing_touchdowns"] is None
    assert produce(rec=0, rush=0, passing=3)["passing_touchdowns"] == 3


# ---- legacy / forged rows --------------------------------------------------------------
def legacy(raw, *, rec=0, rush=0, **extra):
    return {"sport": "AMERICAN_FOOTBALL", "league": "NFL", "season": "2026", "source": "nflreadpy", "game_id": GAME,
            "source_game_id": GAME, "game_date": "2026-10-29", "player_name": "Test Receiver",
            "normalized_name": "test receiver", "team": "BUF", "opponent": "MIA",
            "receiving_touchdowns": rec, "rushing_touchdowns": rush, "touchdowns": (rec or 0) + (rush or 0),
            "anytime_td": 0.0, "two_plus_td": 0.0, "three_plus_td": 0.0, "raw": raw, **extra}


def test_legacy_normalized_zero_with_raw_null_is_unknown():
    for raw in ({"rushing_tds": None, "receiving_tds": 0}, {"receiving_tds": 0}, {"rushing_tds": 0},
                {"rushing_tds": NAN, "receiving_tds": 0}, {}, {"rushing_tds": None, "receiving_tds": None}):
        row = legacy(raw)
        assert S.stat_value(row, "anytime_td") is None, raw
        assert outcome(row) is None, raw


def test_legacy_raw_both_zero_is_loss_and_matches_normalized():
    row = legacy({"rushing_tds": 0.0, "receiving_tds": 0.0})
    assert outcome(row) == "loss"


def test_legacy_raw_evidence_beats_forged_normalized_and_aggregate():
    row = legacy({"rushing_tds": None, "receiving_tds": 1}, rec=None, rush=0)  # normalized rush 0 is synthetic
    assert S.stat_value(row, "anytime_td") is True and outcome(row) == "win"
    assert S.stat_value(row, "two_plus_td") is None          # missing raw rushing is never rescued by normalized 0
    forged = legacy({"rushing_tds": 0, "receiving_tds": 0}, rec=0, rush=0, anytime_td=1.0, touchdowns=5)
    assert outcome(forged) == "loss" and S.stat_value(forged, "three_plus_td") is False


def test_legacy_raw_malformed_or_conflicting_stays_unknown():
    assert S.stat_value(legacy({"rushing_tds": "1,0", "receiving_tds": 0}, rec=0, rush=10), "anytime_td") is None
    assert S.stat_value(legacy({"rushing_tds": "0%", "receiving_tds": 0}), "anytime_td") is None
    # raw/normalized contradiction: that part is unknown, the other valid 0 cannot close a loss
    assert S.stat_value(legacy({"rushing_tds": 2, "receiving_tds": 0}, rec=0, rush=1), "anytime_td") is None
    assert S.stat_value(legacy({"rushing_tds": 0, "receiving_tds": 1}, rec=0, rush=0), "anytime_td") is None
    # a contradicting part never hides a proven win from the other, consistent part
    assert S.stat_value(legacy({"rushing_tds": 2, "receiving_tds": 2}, rec=2, rush=1), "two_plus_td") is True


# ---- forged aggregates on non-legacy sources ------------------------------------------------
@pytest.mark.parametrize("source", ["other", "", None, "espn_fallback", "nflreadpy_backfill"])
def test_aggregate_without_components_is_ignored(source):
    forged = {"league": "NFL", "source": source, "anytime_td": 1.0, "two_plus_td": 1.0, "three_plus_td": 1.0, "touchdowns": 9}
    for stat in ("anytime_td", "two_plus_td", "three_plus_td"):
        assert S.stat_value(forged, stat) is None
    assert X.extra_stat_value(forged, "touchdowns") is None
    assert FB.val(forged, "anytime_td") is None and FB.val(forged, "touchdowns") is None
    real = dict(forged, receiving_touchdowns=0, rushing_touchdowns=0)
    if source == "nflreadpy_backfill":
        # Metadata-only history was not raw evidence; older rows stay open.
        assert S.stat_value(real, "anytime_td") is None and X.extra_stat_value(real, "touchdowns") is None
    else:
        assert S.stat_value(real, "anytime_td") is False and X.extra_stat_value(real, "touchdowns") == 0.0


# ---- ESPN legacy rows: original category cell is the evidence --------------------------------
EVENT = {"id": "123", "date": "2026-10-30T00:15:00Z", "status": {"type": {"completed": True, "state": "post"}}}


def espn(rec_cell, rush_cell):
    cats = []
    if rec_cell is not None:
        cats.append({"name": "receiving", "labels": ["REC", "YDS", "TD", "TGTS"],
                     "athletes": [{"athlete": {"id": "17", "displayName": "Test Receiver"}, "stats": ["5", "60", rec_cell, "7"]}]})
    if rush_cell is not None:
        cats.append({"name": "rushing", "labels": ["CAR", "YDS", "TD"],
                     "athletes": [{"athlete": {"id": "17", "displayName": "Test Receiver"}, "stats": ["2", "9", rush_cell]}]})
    summary = {"header": {"id": "123", "competitions": [deepcopy(EVENT)]},
               "boxscore": {"players": [{"team": {"abbreviation": "BUF"}, "statistics": cats}]}}
    rows = summary_rows(summary, EVENT, {"test receiver"})
    return rows[0] if rows else None


def test_espn_collector_does_not_normalize_invalid_td_cells():
    row = espn("1,0", "0")
    assert "receiving_touchdowns" not in row                      # "1,0" was previously converted to 10
    assert row["raw"]["categories"]["receiving"]["TD"] == "1,0"   # original preserved
    assert "touchdowns" not in row and "anytime_td" not in row
    assert S.stat_value(row, "anytime_td") is None
    for bad in ("--", "0%", "-1", "", "x"):
        r = espn(bad, "0")
        assert "receiving_touchdowns" not in r and S.stat_value(r, "anytime_td") is None, bad


def test_espn_valid_parts_exact_and_partial_win_only():
    both = espn("0", "0")
    assert (both["touchdowns"], both["anytime_td"]) == (0, 0.0) and outcome_espn(both) == "loss"
    one = espn("1", None)
    assert "touchdowns" not in one and one["anytime_td"] == 1.0 and "two_plus_td" not in one
    assert S.stat_value(one, "anytime_td") is True and S.stat_value(one, "two_plus_td") is None
    assert S.stat_value(espn("0", None), "anytime_td") is None


def outcome_espn(row):
    done = settle(dict(row, game_id=GAME), "Anytime TD")
    return done[0]["result"] if done else None


def test_legacy_espn_row_normalized_vs_original_cell():
    # old collector wrote "1,0" as 10 and 0 rushing; original cells decide now
    old = espn("0", "0")
    old.update(receiving_touchdowns=10, touchdowns=10, anytime_td=1.0)   # forged by the old conversion
    assert S.stat_value(old, "anytime_td") is None                       # contradiction -> unknown
    old2 = espn("1,0", "0")
    old2.update(receiving_touchdowns=10, touchdowns=10, anytime_td=1.0)
    assert S.stat_value(old2, "anytime_td") is None and S.stat_value(old2, "three_plus_td") is None


# ---- extras / feature builder --------------------------------------------------------------
def test_extras_use_component_evidence_not_stored_totals():
    row = legacy({"rushing_tds": None, "receiving_tds": 0}, rec=0, rush=0)
    assert X.extra_stat_value(row, "touchdowns") is None
    assert X.extra_stat_value(row, "rushing_touchdowns") is None
    assert X.extra_stat_value(row, "receiving_touchdowns") == 0.0
    ok = legacy({"rushing_tds": 1, "receiving_tds": 1}, rec=1, rush=1)
    assert X.extra_stat_value(ok, "touchdowns") == 2.0 and X.extra_stat_value(ok, "rushing_touchdowns") == 1.0
    assert X.extra_stat_value(dict(ok, touchdowns=99), "touchdowns") == 2.0


def test_feature_builder_does_not_turn_unknown_into_zero():
    assert FB.val(legacy({"rushing_tds": None, "receiving_tds": 0}), "anytime_td") is None
    assert FB.val(legacy({"rushing_tds": 0, "receiving_tds": 0}), "anytime_td") == 0.0
    assert FB.val(legacy({"rushing_tds": 1, "receiving_tds": 1}, rec=1, rush=1), "two_plus_td") == 1.0
    assert FB.val(legacy({"rushing_tds": 1, "receiving_tds": 1}, rec=1, rush=1), "touchdowns") == 2.0


# ---- Cross / Ladder tickets via the reporter -------------------------------------------------
def result_rows(*rows_with_markets):
    out = []
    for row, market, name in rows_with_markets:
        row = dict(row, player_name=name, normalized_name=name.lower())
        p = dict(pick(market, name=name))
        with patch.object(S, "datetime", Clock), patch.object(S, "load_picks", return_value=[p]), \
                patch.object(S, "_load_relevant_gamelogs", return_value=[row]), \
                patch.object(S, "_espn_fallback_gamelog", return_value=None), \
                patch.object(S, "safe_json_write"), patch.object(S, "persist_settlements") as db:
            S.main()
        out.extend(db.call_args[0][0])
    return out


def leg(name, market):
    return {"player": name, "market": market, "sport": "NFL", "league": "NFL", "direction": "over", "line": 0.5,
            "odds": 2.0, "game": "BUF Bills @ MIA Dolphins", "game_id": GAME, "date": "2026-10-29",
            "commence_time": "2026-10-30T00:15:00Z", "result": "pending"}


def test_cross_ticket_stays_open_until_every_td_leg_has_component_evidence():
    known = dict(legacy({"rushing_tds": 0, "receiving_tds": 1}, rec=1, rush=0), player_name="Alpha")
    unknown = dict(legacy({"rushing_tds": None, "receiving_tds": 0}), player_name="Bravo")
    rows = result_rows((known, "Anytime TD", "Alpha"), (unknown, "Anytime TD", "Bravo"))
    assert [r["player_name"] for r in rows] == ["Alpha"]            # Bravo produced no result
    by_dedup, by_sig = P._index_results(rows)
    combo = {"type": "kombi2", "pick_type": "kombi2", "sport": "NFL", "date": "2026-10-29", "stake": 1.0, "odds": 4.0,
             "leg_details": [leg("Alpha", "Anytime TD"), leg("Bravo", "Anytime TD")], "result": "pending"}
    P._settle_combo(combo, by_dedup, by_sig)
    assert combo["result"] not in {"win", "loss"}                     # open: unknown leg is not a guessed result
    # a proven lost leg still loses the accumulator; the unknown leg does not matter then
    lost = dict(legacy({"rushing_tds": 0, "receiving_tds": 0}), player_name="Alpha")
    rows = result_rows((lost, "Anytime TD", "Alpha"), (unknown, "Anytime TD", "Bravo"))
    combo2 = dict(combo, leg_details=[leg("Alpha", "Anytime TD"), leg("Bravo", "Anytime TD")], result="pending")
    P._settle_combo(combo2, *P._index_results(rows))
    assert combo2["result"] == "loss"


def test_ladder_rung_with_missing_part_is_not_graded():
    unknown = dict(legacy({"rushing_tds": None, "receiving_tds": 0}), player_name="Bravo")
    rows = result_rows((unknown, "Anytime TD", "Bravo"))
    assert rows == []
    combo = {"type": "ladder", "pick_type": "ladder", "sport": "NFL", "date": "2026-10-29", "stake": 1.0,
             "ladder_legs": [leg("Bravo", "Anytime TD")], "result": "pending"}
    P._settle_combo(combo, *P._index_results(rows))
    assert combo["result"] not in {"win", "loss", "push"}


# ---- ESPN lookup for an incomplete primary row is deliberately NOT activated -----------------
def test_incomplete_primary_row_does_not_pull_in_an_espn_row():
    """Identity of a primary (nflverse) row and an ESPN row is only (name, date); the two sources
    use different game-id namespaces, so same-game cannot be proven and the second row could not be
    told apart in find_gamelog. Until event/player/side evidence exists, collect() keeps skipping."""
    from prop_hunter_nfl_espn import collect
    summary = {"header": {"id": "123", "competitions": [deepcopy(EVENT)]},
               "boxscore": {"players": [{"team": {"abbreviation": "BUF"}, "statistics": [
                   {"name": "receiving", "labels": ["REC", "YDS", "TD", "TGTS"],
                    "athletes": [{"athlete": {"id": "17", "displayName": "Test Receiver"}, "stats": ["5", "60", "1", "7"]}]}]}]}}

    def get(url, params):
        return deepcopy(summary) if url.endswith("summary") else {"events": [deepcopy(EVENT)]}
    p = {"player": "Test Receiver", "league": "NFL", "status": "pending", "commence_time": "2026-10-30T00:15:00Z"}
    incomplete_primary = [dict(legacy({"rushing_tds": None, "receiving_tds": 0}), player_name="Test Receiver")]
    assert len(collect([p], [], get)) == 1                     # no primary row: ESPN row is used
    assert collect([p], incomplete_primary, get) == []         # primary row (even incomplete): not replaced


def test_365_backfill_preserves_exact_source_cells_and_strict_identity():
    import prop_hunter_backfill_365 as B
    gid = "2026_08_MIA_BUF"
    day = "2026-10-29"
    row = dict(season=2026, week=8, game_id=gid, team="BUF", opponent_team="MIA",
                player_display_name="Test Receiver", player_id="00-0123456",
                receiving_tds=0, rushing_tds="0%", passing_tds=None)
    mod = types.ModuleType("nflreadpy")
    mod.load_player_stats = lambda **kw: Frame([row])
    mod.load_schedules = lambda **kw: Frame([dict(season=2026, week=8, game_id=gid, gameday=day,
                                                 away_team="MIA", home_team="BUF", away_score=10, home_score=20)])
    with patch.dict(sys.modules, {"nflreadpy": mod}), patch.object(B, "_insert_nfl_rows") as inserted, \
            patch.object(B, "CUTOFF", datetime(2026, 10, 1).date()):
        B.nfl()
    saved = inserted.call_args.args[0]
    assert len(saved) == 1
    gl = saved[0]
    assert gl["receiving_touchdowns"] == 0
    assert gl["rushing_touchdowns"] is None and gl["passing_touchdowns"] is None
    assert gl["raw"]["rushing_tds"] == "0%" and gl["raw"]["passing_tds"] is None
    assert S.stat_value(gl, "receiving_touchdowns") == FB.val(gl, "receiving_touchdowns") == 0.0
    assert S.stat_value(gl, "rushing_touchdowns") is None
    assert S.stat_value(gl, "passing_touchdowns") is None
    assert S.stat_value(gl, "anytime_td") is None
    assert settle(gl, market="Receiving Touchdowns", game_id=gid)[0]["result"] == "loss"
    assert settle(gl, market="Rushing Touchdowns", game_id=gid) == []
    assert settle(gl, market="Passing Touchdowns", game_id=gid) == []
    confirmed = dict(gl, rushing_touchdowns=0, passing_touchdowns=0,
                     raw={**gl["raw"], "rushing_tds":0, "passing_tds":0})
    assert S.stat_value(confirmed, "anytime_td") is False
    for field, wrong in (("game_id", "2026_09_MIA_BUF"), ("normalized_name", "wrong player"),
                         ("game_date", "2026-10-30"), ("player_id", "bad"), ("team", "MIA")):
        bad = dict(confirmed, raw={**confirmed["raw"], field:wrong})
        assert S.stat_value(bad, "receiving_touchdowns") is None
        assert FB.val(bad, "passing_touchdowns") is None
    # Old compact metadata does not rescue a synthetic normalized zero.
    historical = dict(confirmed, raw={"player_id":"00-0123456","backfill_days":365})
    assert S.stat_value(historical, "anytime_td") is None
    assert FB.val(historical, "receiving_touchdowns") is None

class NativeWeeklyRecovery(unittest.TestCase):
    def fixtures(self):
        from datetime import date, timedelta
        rows, games = [], []
        for week in range(1, 16):
            day = (date(2026,9,10) + timedelta(days=(week-1)*7)).isoformat()
            gid = f"2026_{week:02}_MIA_BUF"
            games.append(dict(game_id=gid,season=2026,week=week,gameday=day,
                              away_team="MIA",home_team="BUF",game_type="REG",
                              away_score=10,home_score=21))
            rows.append(dict(game_id=gid,season=2026,week=week,team="BUF",
                             opponent_team="MIA",season_type="REG",player_id="00-0123456",
                             player_display_name="Test Receiver",gameday=day,
                             receiving_tds=0,rushing_tds=week % 2,passing_tds=2))
        return rows,games

    def collect(self, rows, games):
        src=types.SimpleNamespace(load_player_stats=lambda **kw:Frame(rows),
                                  load_schedules=lambda **kw:Frame(games))
        with patch.dict(sys.modules,{"nflreadpy":src}), patch.object(R,"datetime",Clock20261225):
            return R.nflreadpy_weekly([2026],["Test Receiver"])

    def test_native_rows_feed_actual_l15_and_keep_measured_zero(self):
        from prop_hunter_form_windows import nfl_td_form_window
        from prop_hunter_td_parse import row_value
        rows,games=self.fixtures()
        saved=self.collect(rows,games)
        self.assertEqual(len(saved),15)
        self.assertEqual({row_value(r,"receiving_touchdowns") for r in saved},{0.})
        self.assertEqual({row_value(r,"passing_touchdowns") for r in saved},{2.})
        window, current, previous=nfl_td_form_window(saved,"2026-12-25T20:00Z","receiving_touchdowns")
        self.assertEqual((len(window),len(current),len(previous)),(15,15,0))
        self.assertTrue(all(row_value(r,"receiving_touchdowns")==0 for r in window))
        self.assertEqual(saved[0]["raw"]["player_id"],"00-0123456")
        self.assertEqual(saved[0]["source_game_id"],saved[0]["raw"]["game_id"])
        rows[-1]["receiving_tds"]=None
        saved=self.collect(rows,games)
        window,current,previous=nfl_td_form_window(saved,"2026-12-25T20:00Z","receiving_touchdowns")
        self.assertEqual(len(window),15)
        self.assertEqual(len(current),14)
        self.assertEqual(sum(row_value(r,"receiving_touchdowns") is not None for r in window),14)

    def test_no_synthetic_id_unknown_status_future_or_ambiguous_fixture(self):
        rows,games=self.fixtures()
        base=rows[0]; fixture=games[0]
        for altered in (dict(base,game_id=None),dict(base,player_id="00-1"),
                        dict(base,game_id="2026_01_BUF_MIA"),dict(base,opponent_team="SF"),
                        dict(base,season_type="PRE"),dict(base,gameday="2026-09-11"),
                        dict(base,participated=False),dict(base,recent_team="NYJ")):
            self.assertEqual(self.collect([altered],[fixture]),[])
        for altered in (dict(fixture,home_score=None),dict(fixture,game_type="PRE"),
                        dict(fixture,gameday="2026-12-26"),dict(fixture,status="LIVE"),
                        dict(fixture,home_team="SF"),dict(fixture,completed=False)):
            self.assertEqual(self.collect([base],[altered]),[])
            # Conflicting duplicate poisons original ID even if valid record is first.
            self.assertEqual(self.collect([base],[fixture,altered]),[])
        conflicting_week=dict(fixture,game_id="2026_01_NYJ_BUF",away_team="NYJ")
        self.assertEqual(self.collect([base],[fixture,conflicting_week]),[])
        self.assertEqual(self.collect([base,dict(base,receiving_tds=1)],[fixture]),[])
        self.assertEqual(self.collect([base,dict(base,player_id="00-7654321")],[fixture]),[])
        self.assertEqual(len(self.collect([base,dict(base)],[fixture,dict(fixture)])),1)

    def test_main_reuses_pick_scan_and_insert_only_no_null_overwrite(self):
        rows,games=self.fixtures()
        src=types.SimpleNamespace(load_player_stats=lambda **kw:Frame(rows),
                                  load_schedules=lambda **kw:Frame(games))
        picks=[dict(player_name="Test Receiver",league="NFL",status="pending")]
        with patch.dict(sys.modules,{"nflreadpy":src}), patch.object(R,"datetime",Clock20261225), \
             patch.object(R,"select_pick_rows",return_value=picks) as scan, \
             patch("prop_hunter_nfl_espn.collect",return_value=[]) as espn, \
             patch.object(R,"safe_json_write"), patch.object(R,"upsert_rows") as write:
            R.main()
        scan.assert_called_once()
        espn.assert_called_once()
        write.assert_called_once()
        self.assertTrue(write.call_args.kwargs["insert_only"])
        self.assertEqual(len(write.call_args.args[1]),15)


class Clock20261225(datetime):
    @classmethod
    def now(cls,tz=None):
        return cls(2026,12,25,12,0,tzinfo=timezone.utc)
