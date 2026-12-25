"""Offline: real L15 enrichment, detect_stat aliases and old-result adoption for NFL touchdowns.

* prophunter_core_1391.enrich_gamelogs_fairprob (live L15 builder) counts only source-aware exact TD counts.
* prop_hunter_settler.detect_stat: exact receiving/rushing/passing aliases, no period/first-scorer markets.
* prophunter_results._index_results: an old closed NFL TD result is adopted only while its own stored
  gamelog still proves it; nothing is reopened, re-graded or posted. No network, DB, Telegram."""
import ast
import logging
import os
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

import prop_hunter_settler as S
import prophunter_results as P

NAN = float("nan")


class Query:
    def __init__(self, db):
        self.db = db
        self.not_ = self

    def select(self, *a): return self
    def in_(self, *a): return self
    def eq(self, *a): return self
    def is_(self, *a): return self
    def order(self, *a, **k): return self
    def limit(self, *a): return self
    def execute(self): return SimpleNamespace(data=self.db.rows)


def make_rows(n=16, override=None):
    override = override or {}
    """NFL weekly rows, newest first; row i may be overridden via override[i]."""
    rows = []
    for i in range(n):
        day = date(2026, 12, 13) - timedelta(days=7 * i)
        if day < date(2026, 7, 1):
            break
        gid = f"2026_{16-i:02d}_MIA_BUF"
        raw = dict(game_id=gid, player_id="00-0123456", team="BUF", opponent_team="MIA",
                   receiving_tds=0, rushing_tds=0, passing_tds=0)
        row = dict(normalized_name="test receiver", league="NFL", season="2026", game_id=gid, game_date=day.isoformat(),
                   source="nflreadpy", team="BUF", opponent="MIA",
                   receiving_touchdowns=0, rushing_touchdowns=0, passing_touchdowns=0, touchdowns=0,
                   raw=raw)
        changes = dict(override.get(i, {}))
        if "raw" in changes and changes.get("source", "nflreadpy") == "nflreadpy":
            # Synthetic test fixtures retain native identity independently of
            # the category-cell overrides under test.
            identity = {k: raw[k] for k in ("game_id", "player_id", "team", "opponent_team")}
            changes["raw"] = {**identity, **changes["raw"]}
        row.update(changes)
        rows.append(row)
    return rows


def harness(rows):
    path = Path(__file__).with_name("prophunter_core_1391.py")
    source = path.read_text()
    names = {"enrich_gamelogs_fairprob", "_basket_binary_special", "_binary_history_identity", "_basket_binary_yes_metrics"}
    functions = [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name in names]
    db = SimpleNamespace(rows=rows)
    db.table = lambda table: Query(db)
    ns = dict(_sb_read=lambda: db, norm_name=str.lower, datetime=datetime, timezone=timezone, os=os,
              re=__import__("re"), _GAMELOG_CACHE={}, log=logging.getLogger(__name__), edge_pct=lambda p, o: p - 1 / o)
    exec(compile(ast.Module(body=functions, type_ignores=[]), str(path), "exec"), ns)
    return ns


def prop(market, point):
    return SimpleNamespace(player="Test Receiver", sport="NFL", market=market, point=point, direction="over", odds=2.0,
                           commence_time=datetime(2026, 12, 20, tzinfo=timezone.utc),
                           features={"odds_observed": True, "bookmaker": "t", "source": "t"}, enrichment="")


def l15(rows, market="Receiving Touchdowns", point=0.5):
    ns = harness(rows)
    p = prop(market, point)
    ns["enrich_gamelogs_fairprob"]([p])
    return p.features


# ---- real L15 -------------------------------------------------------------------------------
def test_l15_true_zeros_count_fifteen_real_games():
    for market in ("Receiving Touchdowns", "Rushing Touchdowns", "Passing Touchdowns", "Anytime TD"):
        f = l15(make_rows(), market, 0.5 if "Passing" not in market else 0.5)
        assert f["gamelog_l15_n"] == 15 and f["gamelog_l15_hits"] == 0, market


def test_l15_unevidenced_games_are_not_counted_so_the_window_stays_below_15():
    legacy_zero = {"receiving_touchdowns": 0, "rushing_touchdowns": 0, "touchdowns": 0,
                   "raw": {"receiving_tds": 0, "rushing_tds": None}}          # normalized 0 / raw NULL
    f = l15(make_rows(override={2: legacy_zero}), "Anytime TD")
    assert f["gamelog_l15_n"] == 14                                            # was 15 with a synthetic zero
    f = l15(make_rows(override={2: legacy_zero}), "Receiving Touchdowns")
    assert f["gamelog_l15_n"] == 15                                            # receiving part IS evidenced


def test_l15_forged_aggregate_and_missing_components_are_ignored():
    forged = {"source": "other", "receiving_touchdowns": None, "rushing_touchdowns": None, "touchdowns": 5, "raw": {}}
    f = l15(make_rows(override={0: forged, 1: forged}), "Anytime TD")
    assert f["gamelog_l15_n"] == 13 and f["gamelog_l15_hits"] == 0            # touchdowns=5 never counted as a hit


def test_l15_raw_normalized_contradiction_is_not_counted():
    conflict = {"receiving_touchdowns": 0, "raw": {"receiving_tds": 1, "rushing_tds": 0}}
    f = l15(make_rows(override={0: conflict}), "Receiving Touchdowns")
    assert f["gamelog_l15_n"] == 14 and f["gamelog_l15_hits"] == 0


def test_l15_passing_uses_source_aware_count():
    bad = {"passing_touchdowns": 0, "raw": {"receiving_tds": 0, "rushing_tds": 0, "passing_tds": None}}
    f = l15(make_rows(override={0: bad}), "Passing Touchdowns")
    assert f["gamelog_l15_n"] == 14
    espn = {"source": "espn_nfl_summary", "passing_touchdowns": 10,
            "raw": {"categories": {"passing": {"TD": "1,0"}}}}                 # old "1,0" -> 10 conversion
    f = l15(make_rows(override={0: espn}), "Passing Touchdowns")
    assert f["gamelog_l15_n"] == 14


def test_l15_real_hits_are_counted():
    hit = {"receiving_touchdowns": 1, "touchdowns": 1, "raw": {"receiving_tds": 1, "rushing_tds": 0, "passing_tds": 0}}
    f = l15(make_rows(override={0: hit, 3: hit}), "Receiving Touchdowns")
    assert f["gamelog_l15_n"] == 15 and f["gamelog_l15_hits"] == 2


# ---- detect_stat ----------------------------------------------------------------------------
@pytest.mark.parametrize("market,stat", [
    ("Receiving Touchdown", "receiving_touchdowns"), ("Receiving Touchdowns Over 0.5", "receiving_touchdowns"),
    ("Receiving TDs", "receiving_touchdowns"), ("Rushing Touchdown", "rushing_touchdowns"),
    ("Rushing Touchdowns", "rushing_touchdowns"), ("Rush TDs", "rushing_touchdowns"),
    ("Passing Touchdown", "passing_touchdowns"), ("Player Passing TDs", "passing_touchdowns"),
    ("Passing Touchdowns Over 1.5", "passing_touchdowns"), ("Pass TD", "passing_touchdowns"),
    ("Anytime TD", "anytime_td"), ("Anytime Touchdown Scorer", "anytime_td"), ("1+ TD", "anytime_td"),
    ("2+ TD", "two_plus_td"), ("3+ Touchdowns", "three_plus_td"), ("Touchdown", "anytime_td"),
])
def test_detect_stat_exact_td_aliases(market, stat):
    assert S.detect_stat(market) == stat


@pytest.mark.parametrize("market", ["First Touchdown Scorer", "Last Touchdown Scorer", "1st Half Passing Touchdowns",
                                    "Team Touchdowns", "Longest Touchdown", "2nd Half Anytime TD", "Q1 Receiving TDs",
                                    "First Drive Touchdown"])
def test_detect_stat_rejects_period_first_last_team_markets(market):
    assert S.detect_stat(market) is None


def test_singular_component_markets_are_no_longer_anytime():
    for market in ("Receiving Touchdown", "Rushing Touchdown", "Passing Touchdown"):
        assert S.detect_stat(market) != "anytime_td"


# ---- settlement of direct component markets ---------------------------------------------------
def nfl(**kw):
    return {"league": "NFL", "sport": "AMERICAN_FOOTBALL", **kw}


@pytest.mark.parametrize("stat,which", [("receiving_touchdowns", "receiving"), ("rushing_touchdowns", "rushing"),
                                        ("passing_touchdowns", "passing")])
def test_direct_component_stat_is_source_aware(stat, which):
    tds, col = f"{which}_tds", f"{which}_touchdowns"
    legacy_null = nfl(source="nflreadpy", **{col: 0}, raw={tds: None})
    assert S.stat_value(legacy_null, stat) is None                              # synthetic normalized 0
    assert S.stat_value(nfl(source="nflreadpy", **{col: 0}, raw={tds: 0}), stat) == 0.0     # true zero
    assert S.stat_value(nfl(source="nflreadpy", **{col: 0}, raw={tds: 2}), stat) is None    # contradiction
    assert S.stat_value(nfl(source="nflreadpy", **{col: 2}, raw={tds: "2,0"}), stat) is None  # malformed raw
    assert S.stat_value(nfl(source="nflreadpy", **{col: None}, raw={tds: 2}), stat) == 2.0
    assert S.stat_value(nfl(source="other", **{col: 3}), stat) == 3.0           # non-legacy: strict normalized
    assert S.stat_value(nfl(source="other", **{col: "3%"}), stat) is None
    assert S.stat_value(nfl(source="other"), stat) is None


# ---- old closed results read by the reporter ---------------------------------------------------
def result_row(market, gl, status, *, line=0.5, side="over", actual=None, **extra):
    return {"result": status, "stat_key": S.detect_stat(market), "line": line, "side": side,
            "actual_value": (1.0 if status == "win" else 0.0) if actual is None else actual,
            "result_raw": gl, "pick_raw": {"player": "Test Receiver", "market": market, "sport": "NFL", "league": "NFL",
            "date": "2026-10-29", "commence_time": "2026-10-30T00:15:00Z", "game_id": "g1", "line": line,
            "direction": side, "dedup_key": "k-" + market}, **extra}


def indexed(*rows):
    by_dedup, by_sig = P._index_results(list(rows))
    return len(by_dedup), len(by_sig)


def good_gl(**raw):
    return {"league": "NFL", "source": "nflreadpy", "receiving_touchdowns": 0, "rushing_touchdowns": 0,
            "raw": {"receiving_tds": 0, "rushing_tds": 0, **raw}}


def test_old_td_results_are_adopted_only_while_their_own_evidence_proves_them():
    # true 0/0 loss: still proven
    assert indexed(result_row("Anytime TD", good_gl(), "loss")) == (1, 1)
    # legacy synthetic zero (raw NULL): unproven -> NOT adopted (ticket keeps its old state)
    assert indexed(result_row("Anytime TD", good_gl(rushing_tds=None), "loss")) == (0, 0)
    # contradiction: stored loss, but raw shows a TD
    assert indexed(result_row("Anytime TD", good_gl(receiving_tds=1), "loss")) == (0, 0)
    # forged win without evidence
    assert indexed(result_row("Anytime TD", {"league": "NFL", "source": "x", "anytime_td": 1.0}, "win")) == (0, 0)
    # proven win from a partial but sufficient observation stays valid
    win = {"league": "NFL", "source": "other", "receiving_touchdowns": 1}
    assert indexed(result_row("Anytime TD", win, "win")) == (1, 1)
    # stored result disagrees with today's proof
    assert indexed(result_row("Anytime TD", win, "loss")) == (0, 0)
    # no stored evidence at all
    assert indexed(result_row("Anytime TD", None, "loss")) == (0, 0)


def test_component_markets_and_unrelated_markets_in_the_reporter():
    gl = good_gl()
    assert indexed(result_row("Receiving Touchdowns", gl, "loss")) == (1, 1)
    assert indexed(result_row("Receiving Touchdowns", good_gl(receiving_tds=None), "loss")) == (0, 0)
    assert indexed(result_row("Receiving Touchdowns", gl, "win")) == (0, 0)           # wrong stored outcome
    # non-TD markets are untouched even without any evidence
    assert indexed(result_row("Receiving Yards", None, "win", line=40.5)) == (1, 1)
    # withdrawn and explicit DNP voids are kept as before
    assert indexed(result_row("Anytime TD", None, "withdrawn")) == (1, 1)


def test_reporter_check_never_edits_rows_or_reopens_tickets():
    row = result_row("Anytime TD", good_gl(rushing_tds=None), "loss")
    before = repr(row)
    P._index_results([row])
    assert repr(row) == before
    combo = {"type": "kombi2", "sport": "NFL", "date": "2026-10-29", "stake": 1.0, "odds": 4.0, "result": "loss",
             "leg_details": [dict(row["pick_raw"], odds=2.0), dict(row["pick_raw"], odds=2.0, player="Other")]}
    snapshot = repr(combo)
    assert P._settle_combo(combo, *P._index_results([row])) is False
    assert repr(combo) == snapshot                                           # old loss untouched, not reopened


def test_legacy_passing_tds_column_alias_stays_valid_but_strict():
    assert S.stat_value({"league": "NFL", "passing_tds": 3}, "passing_touchdowns") == 3.0   # runtime-guard contract
    assert S.stat_value({"league": "NFL", "passing_tds": "3%"}, "passing_touchdowns") is None
    assert S.stat_value({"league": "NFL", "passing_tds": 3, "passing_touchdowns": 2}, "passing_touchdowns") is None
    assert S.stat_value({"league": "NFL", "passing_tds": 2, "passing_touchdowns": 2}, "passing_touchdowns") == 2.0


def test_live_l15_365_backfill_requires_raw_cells_and_exact_row_identity():
    # Use an authentic native ID shape and the same projection fields as live.
    gid = "2026_17_MIA_BUF"
    raw = dict(game_id=gid, player_id="00-0123456", normalized_name="test receiver",
               game_date="2026-12-13", team="BUF", opponent="MIA", receiving_tds=0, rushing_tds=0, passing_tds=0)
    base = dict(source="nflreadpy_backfill", game_id=gid, raw=raw)
    for market, cell in (("Receiving Touchdowns","receiving_tds"),
                         ("Rushing Touchdowns","rushing_tds"), ("Passing Touchdowns","passing_tds")):
        assert l15(make_rows(override={0:base}), market)["gamelog_l15_n"] == 15
        for bad in (None, "0%", "1,0"):
            invalid = dict(base, raw={**raw, cell:bad})
            assert l15(make_rows(override={0:invalid}), market)["gamelog_l15_n"] == 14
        old = dict(base, raw={"backfill_days":365,"player_id":"00-0123456"})
        assert l15(make_rows(override={0:old}), market)["gamelog_l15_n"] == 14
        wrong = dict(base, raw={**raw, "game_id":"2026_16_MIA_BUF"})
        assert l15(make_rows(override={0:wrong}), market)["gamelog_l15_n"] == 14


def test_td_l15_same_native_game_counts_only_once_before_window_limit():
    rows = make_rows(n=15)
    rows.insert(1, dict(rows[0]))
    f = l15(rows, "Receiving Touchdowns")
    # Fifteen distinct, valid games remain fifteen, not merely fourteen raw rows.
    assert f["gamelog_l15_n"] == 15
    # Fourteen distinct games cannot pass with a duplicate.
    assert l15(rows[:-1], "Receiving Touchdowns")["gamelog_l15_n"] == 14


def test_td_l15_conflicting_duplicate_keeps_unknown_slot_not_older_replacement():
    rows = make_rows(n=16)
    conflict = dict(rows[0], receiving_touchdowns=1,
                    raw={**rows[0]["raw"], "receiving_tds":1})
    rows.insert(1, conflict)
    f = l15(rows, "Receiving Touchdowns")
    assert f["gamelog_l15_n"] == 14 and f["gamelog_l15_hits"] == 0


def test_td_l15_same_day_unmapped_or_provider_conflict_is_unknown():
    for extra in (
        dict(game_id="401932185", source="espn_nfl_summary",
             raw={"athlete_id":"21926","start_time_utc":"2026-12-13T18:00:00Z",
                  "categories":{"receiving":{"TD":0}}}),
        dict(game_id="other", source="unknown", raw={}),
    ):
        rows = make_rows(n=16)
        rows.insert(1, dict(rows[0], **extra))
        assert l15(rows, "Receiving Touchdowns")["gamelog_l15_n"] == 14


def test_td_l15_distinct_provider_athletes_not_merged_by_same_name():
    rows = make_rows()
    rows[0] = dict(rows[0], game_id="401932185", source="espn_nfl_summary",
                   raw={"athlete_id":"21926","start_time_utc":"2026-12-13T18:00:00Z",
                        "categories":{"receiving":{"TD":0}}})
    assert l15(rows, "Receiving Touchdowns")["gamelog_l15_n"] == 0
    rows = make_rows()
    rows[0]["raw"]["player_id"] = "00-7654321"
    assert l15(rows, "Receiving Touchdowns")["gamelog_l15_n"] == 0


def test_td_l15_all_single_namespace_espn_final_games_keep_observed_zeros():
    rows = make_rows()
    for i, r in enumerate(rows):
        r.update(source="espn_nfl_summary", game_id=str(401932185+i),
                 raw={"athlete_id":"21926","start_time_utc":r["game_date"]+"T18:00:00Z",
                      "categories":{"receiving":{"TD":0}}})
    assert l15(rows, "Receiving Touchdowns")["gamelog_l15_n"] == 15


def test_td_l15_identity_mismatch_same_game_id_different_dates_is_unknown():
    rows = make_rows()
    rows[1] = dict(rows[0], game_date=rows[1]["game_date"])
    assert l15(rows, "Receiving Touchdowns")["gamelog_l15_n"] == 13
    rows = make_rows()
    rows[0]["raw"]["game_id"] = "2026_10_MIA_BUF"
    assert l15(rows, "Receiving Touchdowns")["gamelog_l15_n"] == 14


def test_td_l15_previous_season_supplement_never_merges_provider_identity():
    from prop_hunter_form_windows import nfl_td_form_window
    current = make_rows(n=3)
    old = []
    for i, r in enumerate(make_rows(n=12)):
        gid = f"2025_{16-i:02d}_MIA_BUF"
        d = (date(2025,12,14) - timedelta(days=i*7)).isoformat()
        old.append(dict(r, season="2025", game_id=gid, game_date=d,
                        raw={**r["raw"],"game_id":gid}))
    window, c, p = nfl_td_form_window(current + old, date(2026,12,20), "receiving_touchdowns")
    assert len(window) == 15 and len(c) == 3 and len(p) == 12
    old[0]["raw"]["player_id"] = "00-7654321"
    window, c, p = nfl_td_form_window(current + old, date(2026,12,20), "receiving_touchdowns")
    assert len(window) == 15 and not c and not p


def test_td_l15_conflict_invalidates_previously_cached_full_window():
    rows = make_rows(n=15)
    ns = harness(rows)
    first = prop("Receiving Touchdowns", .5)
    ns["enrich_gamelogs_fairprob"]([first])
    assert first.features["gamelog_l15_n"] == 15
    conflict = dict(rows[0], receiving_touchdowns=1,
                    raw={**rows[0]["raw"],"receiving_tds":1})
    rows.insert(1, conflict)
    second = prop("Receiving Touchdowns", .5)
    ns["enrich_gamelogs_fairprob"]([second])
    assert second.features["gamelog_l15_n"] == 14


def test_td_l15_excludes_target_local_gameday_and_future():
    rows = make_rows(n=14)
    for d in ("2026-12-19", "2026-12-20"):
        # The pick starts Dec20 UTC, Dec19 Eastern. Neither local target-day
        # nor future/UTC-day data may become the missing fifteenth appearance.
        gid = "2026_17_MIA_BUF"
        candidate = dict(rows[0], game_date=d, game_id=gid, receiving_touchdowns=1,
                         raw={**rows[0]["raw"],"game_id":gid,"receiving_tds":1})
        f = l15([candidate] + rows, "Receiving Touchdowns")
        assert f["gamelog_l15_n"] == 14 and f["gamelog_l15_hits"] == 0


def test_td_l15_malformed_date_same_native_athlete_cannot_hide_newer_appearance():
    rows = make_rows(n=15)
    bad = dict(rows[0], game_date="not-a-date", game_id="2026_17_MIA_BUF",
               raw={**rows[0]["raw"],"game_id":"2026_17_MIA_BUF"})
    assert l15([bad] + rows, "Receiving Touchdowns")["gamelog_l15_n"] == 0
    other = dict(bad, raw={**bad["raw"],"player_id":"00-7654321"})
    # A malformed unrelated native athlete is not evidence about this one.
    assert l15([other] + rows, "Receiving Touchdowns")["gamelog_l15_n"] == 15
