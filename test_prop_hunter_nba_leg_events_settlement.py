"""NBA ladder/combo settlement keeps each leg's own fixture and shows exact leg results.

Synthetic data only: no Telegram, no Supabase, no network.
"""
import json
import os

os.environ.setdefault("SUPABASE_URL", "https://example.supabase.co")
os.environ.setdefault("SUPABASE_KEY", "test")

import prophunter_results as R
from prop_hunter_image_cards import _result_text
from prop_hunter_owner_leg_status import leg_result_mark

PAST = "2026-12-01T00:00:00Z"
DAY = "2026-12-02"


def result_row(player, market, line, side, actual, result, game, event, **extra):
    raw = dict(player=player, market=market, point=line, direction=side, game=game, date=DAY,
               event_id=event, commence_time=PAST, sport="NBA",
               dedup_key="%s|%s|%s|%s" % (player, market, line, side))
    return dict(result=result, actual_value=actual, pick_raw=raw, result_id=raw["dedup_key"], **extra)


def leg(player, market, line, side, odds, game, event, **extra):
    return dict(player=player, market=market, point=line, direction=side, odds=odds,
                game=game, event_id=event, date=DAY, commence_time=PAST, sport="NBA", **extra)


def settle(combo, rows):
    by_dedup, by_signature = R._index_results(rows)
    return R._settle_combo(combo, by_dedup, by_signature, [])


def test_three_under_rungs_after_21_points_keep_event_and_grade_each_rung():
    combo = dict(type="ladder", player="Trey Lyles", sport="NBA", stake=1.0, date=DAY,
                 game="SAC @ DEN", event_id="e1", commence_time=PAST,
                 ladder_legs=[leg("Trey Lyles", "Points", line, "under", odds, "SAC @ DEN", "e1")
                              for line, odds in ((19.5, 3.0), (21.5, 1.9), (23.5, 1.5))],
                 leg_details=[{}, {}, {}])
    assert settle(combo, [result_row("Trey Lyles", "Points", 21.5, "under", 21.0, "win", "SAC @ DEN", "e1")])
    legs = combo["settlement_legs"]
    assert [l["result"] for l in legs] == ["loss", "win", "win"]
    assert {l["event_id"] for l in legs} == {"e1"} and {l["game"] for l in legs} == {"SAC @ DEN"}
    assert [l["point"] for l in legs] == [19.5, 21.5, 23.5]
    assert combo["result"] == "win" and combo["profit"] == round(-1 + 0.9 + 0.5, 2)
    # exact per-rung labels in the image rows (21.0 is shown as 21)
    assert [_result_text(l) for l in legs] == [
        "Ist: 21 · VERLOREN", "Ist: 21 · GEWONNEN", "Ist: 21 · GEWONNEN"]
    assert [leg_result_mark(i + 1, _result_text(l))[1] for i, l in enumerate(legs)] == ["lost", "won", "won"]


def combo3(scope="cross_game", **extra):
    legs = [leg("A One", "Points", 20.5, "over", 1.9, "LAL @ BOS", "e1"),
            leg("B Two", "Rebounds", 5.5, "over", 1.8, "NYK @ MIA", "e2"),
            leg("C Three", "Assists", 4.5, "over", 1.7, "DEN @ UTA", "e3")]
    return dict(type="kombi", combo_id="c1", sport="NBA", stake=1.0, odds=3.5, date=DAY,
                combo_scope=scope, leg_details=legs, **extra)


def test_combo_with_one_dnp_leg_is_labelled_not_played_and_never_shows_zero():
    rows = [result_row("A One", "Points", 20.5, "over", 25, "win", "LAL @ BOS", "e1"),
            result_row("B Two", "Rebounds", 5.5, "over", 0, "void", "NYK @ MIA", "e2", void_reason="dnp"),
            result_row("C Three", "Assists", 4.5, "over", 6, "win", "DEN @ UTA", "e3")]
    combo = combo3()
    assert settle(combo, rows)
    legs = combo["settlement_legs"]
    assert [l["result"] for l in legs] == ["win", "void", "win"]
    assert legs[1]["void_reason"] == "dnp" and legs[1]["actual_value"] is None
    assert [_result_text(l) for l in legs] == ["Ist: 25 · GEWONNEN", "NICHT EINGESETZT", "Ist: 6 · GEWONNEN"]
    assert leg_result_mark(2, _result_text(legs[1])) == ("2–", "void")
    # remaining legs are repriced from their own observed quotes (cross-game only)
    assert combo["result"] == "win" and combo["profit"] == round(1.9 * 1.7 - 1, 2)
    # a measured zero without explicit DNP evidence is not relabelled
    plain = combo3()
    rows[1] = result_row("B Two", "Rebounds", 5.5, "over", 0, "void", "NYK @ MIA", "e2")
    settle(plain, rows)
    assert plain["settlement_legs"][1].get("void_reason") is None
    assert _result_text(plain["settlement_legs"][1]) == "Ist: 0 · VOID"


def test_same_game_combo_with_dnp_is_not_repriced_without_bookmaker_price():
    legs = [leg("A One", "Points", 20.5, "over", 1.9, "LAL @ BOS", "e1"),
            leg("B Two", "Rebounds", 5.5, "over", 1.8, "LAL @ BOS", "e1")]
    combo = dict(type="kombi", combo_id="c2", sport="NBA", stake=1.0, odds=3.0, date=DAY,
                 combo_scope="same_game", game="LAL @ BOS", event_id="e1", commence_time=PAST,
                 leg_details=legs)
    rows = [result_row("A One", "Points", 20.5, "over", 25, "win", "LAL @ BOS", "e1"),
            result_row("B Two", "Rebounds", 5.5, "over", 0, "void", "LAL @ BOS", "e1", void_reason="dnp")]
    assert settle(combo, rows) is False
    assert combo.get("result") in (None, "pending")


def test_early_loss_with_late_added_leg_stays_loss_and_late_leg_keeps_no_foreign_event():
    # Combo-level fixture describes only leg 1; leg 3 was added later without its own fixture.
    late = dict(player="C Three", market="Assists", point=4.5, direction="over", odds=1.7, sport="NBA")
    combo = combo3(event_id="e1", game="LAL @ BOS", commence_time=PAST)
    combo["leg_details"][2] = late
    # A same-day row of the SAME stat from another fixture must not grade the late leg.
    rows = [result_row("A One", "Points", 20.5, "over", 12, "loss", "LAL @ BOS", "e1"),
            result_row("C Three", "Assists", 4.5, "over", 9, "win", "LAL @ BOS", "e1")]
    assert settle(combo, rows)
    assert combo["result"] == "loss" and combo["profit"] == -1.0
    assert combo["settlement_decisive_leg"]["player"] == "A One"
    third = combo["settlement_legs"][2]
    assert third.get("result") is None and not third.get("event_id") and not third.get("game")
    assert _result_text(third) == ""
    assert leg_result_mark(3, _result_text(third)) == ("3.", "open")
    # second pass (history rewrite) is idempotent
    before = json.dumps(combo, sort_keys=True, default=str)
    settle(combo, rows)
    assert json.dumps(combo, sort_keys=True, default=str) == before


def test_late_leg_without_fixture_blocks_a_win_instead_of_borrowing_another_game():
    late = dict(player="C Three", market="Assists", point=4.5, direction="over", odds=1.7, sport="NBA")
    combo = combo3(event_id="e1", game="LAL @ BOS", commence_time=PAST)
    combo["leg_details"][2] = late
    rows = [result_row("A One", "Points", 20.5, "over", 25, "win", "LAL @ BOS", "e1"),
            result_row("B Two", "Rebounds", 5.5, "over", 7, "win", "NYK @ MIA", "e2"),
            result_row("C Three", "Assists", 4.5, "over", 9, "win", "LAL @ BOS", "e1")]
    assert settle(combo, rows) is False
    assert combo.get("result") in (None, "pending")
