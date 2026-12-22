"""Offline: the formula archive (prop_hunter_combo_prices.archived_formula_settlement) never re-uses an
old closed NFL touchdown leg unless the leg carries the read-time proof written by the reporter, and
the reporter writes that proof only from a result row whose own stored gamelog still proves it.
No Telegram, DB or network; no ticket is reopened or edited by these checks."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import prop_hunter_combo_prices as prices
import prophunter_results as P
from prop_hunter_td_parse import td_market

NOW = datetime.now(timezone.utc)
KICK = NOW - timedelta(hours=6)
RECEIPT = KICK - timedelta(hours=1)


def leg(player, market, point, odds, game, event, result, actual, **extra):
    d = {"sport": "NFL", "player": player, "market": market, "direction": "over", "point": point, "odds": odds,
         "game": game, "event_id": event, "commence_time": KICK.isoformat(), "bookmaker": "qa_book",
         "quote_observed_at": RECEIPT.isoformat(), "source": "qa_feed", "result": result, "actual_value": actual,
         "features": {"bookmaker": "qa_book", "source": "qa_feed", "odds_observed": True, "price_type": "bookmaker",
                      "quote_observed_at": RECEIPT.isoformat()}}
    d.update(extra)
    return d


def card(td_extra=None):
    legs = [leg("Qb One", "Passing Yards", 240.5, 1.60, "DET @ BOS", "g1", "win", 280),
            leg("Wr Two", "Anytime TD", 0.5, 1.75, "HOU @ DAL", "g2", "loss", 0.0, **(td_extra or {}))]
    return {"type": "betbuilder", "sport": "NFL", "source_sport": "NFL", "game": "MULTI-GAME", "odds": 2.80,
            "stake": 1.0, "result": "loss", "profit": None, "features": {"combo_scope": "cross_game"},
            "leg_details": legs}


def test_td_market_detection():
    for m in ("Anytime TD", "Receiving Touchdowns", "Rush TDs", "2+ Touchdowns", "Passing TD", "touchdown scorer"):
        assert td_market({"market": m})
    for m in ("Passing Yards", "Rushing Attempts", "Receptions", "Points", "Standard"):
        assert not td_market({"market": m})


def result_row(gl, status, market="Anytime TD", rid=7, player="Wr Two", event="g2", actual=0.0, line=0.5, side="over"):
    return {"result_id": rid, "result": status, "game_id": event, "actual_value": actual, "result_raw": gl,
            "pick_raw": {"player": player, "market": market, "sport": "NFL", "league": "NFL", "line": line,
                         "direction": side, "dedup_key": "k", "event_id": event, "commence_time": KICK.isoformat(),
                         "_reporter_only": True}}


def true_zero():
    return {"league": "NFL", "source": "nflreadpy", "receiving_touchdowns": 0, "rushing_touchdowns": 0,
            "raw": {"receiving_tds": 0, "rushing_tds": 0}}


def bound_card(gl=None, status="loss", **row_kw):
    c = card()
    row = result_row(gl or true_zero(), status, **row_kw)
    P._record_combo_leg(c["leg_details"][1], row, status)
    return c


def verdict(c):
    return prices.archived_formula_settlement(c)[1]


def test_old_closed_td_leg_without_receipt_is_not_archive_evidence():
    assert verdict(card()) == "nfl_td_leg_unproven"


def test_free_old_bool_flag_is_worthless():
    for flag in (True, 1, "true", {"ok": True}):
        c = card({"settlement_td_proof_v1": flag, "settlement_td_receipt_v1": flag})
        assert verdict(c) == "nfl_td_leg_unproven"


def test_receipt_written_for_the_exact_matched_row_is_accepted():
    c = bound_card()
    leg = c["leg_details"][1]
    rec = leg["settlement_td_receipt_v1"]
    assert rec["result_id"] == "7" and rec["official_game_id"] == "g2" and rec["identity"]["player"] == "wr two"
    assert rec["identity"]["line"] == 0.5 and rec["identity"]["side"] == "over"
    assert leg["settlement_result_id"] == 7 and leg["settlement_official_game_id"] == "g2"
    assert verdict(c) is None
    assert prices.archived_formula_settlement(c)[0]["leg_results"] == ["win", "loss"]


def test_every_binding_field_is_checked_against_the_leg():
    def mutated(**changes):
        c = bound_card()
        c["leg_details"][1].update(changes)
        return c
    for field, value in (("player", "Other Player"), ("market", "Receiving Touchdowns"), ("point", 1.5),
                         ("direction", "under"), ("event_id", "g9"), ("settlement_result_id", 8),
                         ("settlement_official_game_id", "g9"), ("actual_value", 1.0), ("result", "win")):
        assert verdict(mutated(**{field: value})) == "nfl_td_leg_unproven", field
    c = bound_card()
    del c["leg_details"][1]["settlement_td_receipt_v1"]["digest"]
    assert verdict(c) == "nfl_td_leg_unproven"
    c = bound_card()
    c["leg_details"][1]["settlement_td_receipt_v1"]["actual"] = 1.0         # edited receipt, stale digest
    assert verdict(c) == "nfl_td_leg_unproven"


def test_receipt_copied_from_another_leg_or_recomputed_for_other_identity_is_refused():
    from prop_hunter_td_parse import make_receipt
    c = bound_card()
    leg = c["leg_details"][1]
    other = card()["leg_details"][0]                                         # the passing-yards leg
    other["settlement_td_receipt_v1"] = leg["settlement_td_receipt_v1"]
    other["market"] = "Anytime TD"
    assert prices.archived_formula_settlement(dict(c, leg_details=[other, leg]))[1] == "nfl_td_leg_unproven"
    forged = make_receipt(dict(leg, player="Somebody Else"), result_id=7, official_game_id="g2", stat="anytime_td", actual=0.0)
    leg["settlement_td_receipt_v1"] = forged                                 # valid digest, wrong player
    assert verdict(c) == "nfl_td_leg_unproven"


def test_reporter_writes_no_receipt_without_exact_fixture_player_market_line_side():
    for kw in (dict(player="Other Receiver"), dict(event="g9"), dict(line=1.5), dict(side="under"),
               dict(market="Receiving Touchdowns")):
        c = bound_card(**kw)
        assert "settlement_td_receipt_v1" not in c["leg_details"][1], kw
        assert verdict(c) == "nfl_td_leg_unproven"


def test_reporter_writes_no_receipt_for_unproven_or_contradicting_evidence():
    legacy = dict(true_zero(), raw={"receiving_tds": 0, "rushing_tds": None})     # synthetic normalized zero
    assert "settlement_td_receipt_v1" not in bound_card(legacy)["leg_details"][1]
    conflict = dict(true_zero(), raw={"receiving_tds": 1, "rushing_tds": 0})
    assert "settlement_td_receipt_v1" not in bound_card(conflict)["leg_details"][1]
    assert "settlement_td_receipt_v1" not in bound_card(true_zero(), "win")["leg_details"][1]   # status contradicts
    assert "settlement_td_receipt_v1" not in bound_card(true_zero(), "withdrawn")["leg_details"][1]
    c = bound_card()
    leg = c["leg_details"][1]
    P._record_combo_leg(leg, result_row(legacy, "loss"), "loss")                   # later re-record without proof
    assert "settlement_td_receipt_v1" not in leg and verdict(c) == "nfl_td_leg_unproven"


def test_open_or_void_td_legs_and_non_td_legs_are_not_blocked():
    c = card()
    c["leg_details"][1].update(result="void", void_reason="dnp", actual_value=None)
    c["result"] = "win"
    assert verdict(c) != "nfl_td_leg_unproven"
    c = bound_card()
    assert "settlement_td_receipt_v1" not in c["leg_details"][0]                   # passing yards leg: no receipt needed


def test_checks_never_modify_the_ticket():
    c = bound_card(); before = deepcopy(c)
    prices.archived_formula_settlement(c)
    assert c == before and c["result"] == "loss"


# ---- stored number / identity must equal what result_raw proves ------------------------------------
def gl_counts(rec, rush=0, **extra):
    return dict({"league": "NFL", "source": "nflreadpy", "receiving_touchdowns": rec, "rushing_touchdowns": rush,
                 "raw": {"receiving_tds": rec, "rushing_tds": rush}}, **extra)


def receipt_of(c):
    return c["leg_details"][1].get("settlement_td_receipt_v1")


def test_direct_count_with_wrong_stored_number_is_not_certified_even_if_same_win():
    for true_count, stored, ok in ((2, 1.0, False), (3, 1.0, False), (3, 2.0, False), (3, 3.0, True), (1, 1.0, True)):
        c = card(); leg_ = c["leg_details"][1]; leg_.update(market="Receiving Touchdowns", result="win", actual_value=stored)
        row = result_row(gl_counts(true_count), "win", market="Receiving Touchdowns", actual=stored)
        P._record_combo_leg(leg_, row, "win")
        assert (receipt_of(c) is not None) is ok, (true_count, stored)
        c["result"] = "win"
        assert (verdict(c) is None) == ok, (true_count, stored, verdict(c))


def test_wrong_number_never_reaches_the_archive_even_with_a_valid_digest():
    from prop_hunter_td_parse import make_receipt
    c = card(); leg_ = c["leg_details"][1]
    leg_.update(market="Receiving Touchdowns", result="win", actual_value=1.0)
    row = result_row(gl_counts(3), "win", market="Receiving Touchdowns", actual=1.0)
    P._record_combo_leg(leg_, row, "win")
    assert receipt_of(c) is None and verdict(c) == "nfl_td_leg_unproven"


def test_binary_and_threshold_flags_follow_the_result_semantics():
    cases = (("Anytime TD", gl_counts(2), 1.0, "win", True),       # flag, not the count
             ("Anytime TD", gl_counts(2), 2.0, "win", False),      # a count stored where a flag is defined
             ("Anytime TD", gl_counts(0), 0.0, "loss", True),
             ("2+ TD", gl_counts(1, 1), 1.0, "win", True),
             ("2+ TD", gl_counts(1, 1), 2.0, "win", False),
             ("3+ Touchdowns", gl_counts(1, 1), 0.0, "loss", True),
             ("3+ Touchdowns", gl_counts(1, 1), 1.0, "loss", False))
    for market, gl, stored, status, ok in cases:
        c = card(); leg_ = c["leg_details"][1]
        side, point = ("over", 0.5)
        leg_.update(market=market, result=status, actual_value=stored, direction=side, point=point)
        P._record_combo_leg(leg_, result_row(gl, status, market=market, actual=stored), status)
        assert (receipt_of(c) is not None) is ok, (market, stored)


def test_result_raw_identity_contradicting_the_row_or_leg_is_not_certified():
    for extra in (dict(game_id="g9"), dict(player_name="Someone Else"), dict(normalized_name="someone else")):
        c = bound_card(true_zero() | extra)
        assert receipt_of(c) is None, extra
    ok = bound_card(true_zero() | {"game_id": "g2", "player_name": "Wr Two"})
    assert receipt_of(ok) is not None                                   # present and consistent -> certified


def ordinary_row(gl, status="loss"):
    row = result_row(gl, status)
    row["pick_raw"].pop("_reporter_only")
    return row


def test_ordinary_rows_without_matching_settlement_ids_get_no_orphaned_receipt():
    c = card(); leg_ = c["leg_details"][1]
    P._record_combo_leg(leg_, ordinary_row(true_zero()), "loss")
    assert "settlement_td_receipt_v1" not in leg_ and "settlement_result_id" not in leg_
    assert verdict(c) == "nfl_td_leg_unproven"
    # an ordinary row whose ids the leg already carries (from the reporter) keeps a consistent receipt
    c = bound_card(); leg_ = c["leg_details"][1]
    P._record_combo_leg(leg_, ordinary_row(true_zero()), "loss")
    assert leg_["settlement_td_receipt_v1"]["result_id"] == "7" and verdict(c) is None
    # an ordinary correction with a different id removes ids and receipt together
    P._record_combo_leg(leg_, dict(ordinary_row(true_zero()), result_id=8), "loss")
    assert "settlement_td_receipt_v1" not in leg_ and "settlement_result_id" not in leg_


# ---- Index -> Single / Combo: an unproven shown number is never re-used ----------------------------
def pick_for(row):
    return {"player": "Wr Two", "market": row["pick_raw"]["market"], "sport": "NFL", "league": "NFL", "line": 0.5,
            "direction": "over", "dedup_key": "k", "event_id": "g2", "commence_time": KICK.isoformat(),
            "date": KICK.date().isoformat(), "stake": 1.0, "odds": 2.0, "result": "pending"}


def indexed(row):
    return P._index_results([row])


def test_index_skips_wrong_stored_count_with_same_win_and_single_stays_untouched():
    for true_count, stored, kept in ((3, 1.0, False), (2, 1.0, False), (3, 3.0, True)):
        row = result_row(gl_counts(true_count), "win", market="Receiving Touchdowns", actual=stored)
        by_dedup, by_sig = indexed(row)
        assert bool(by_dedup) is kept, (true_count, stored)
        single = pick_for(row)
        found = P._match_result(single, by_dedup, by_sig)
        assert (found is not None) is kept
        if found:
            P._merge_single(single, found)
            assert single["actual_value"] == 3.0 and single["result"] == "win"
        else:
            assert single["result"] == "pending" and "actual_value" not in single      # no wrong 1.0 shown


def test_index_skips_binary_flag_stored_as_count_and_raw_identity_conflicts():
    bad = (result_row(gl_counts(2), "win", actual=2.0),                                  # flag expected: 1.0
           result_row(true_zero() | {"game_id": "g9"}, "loss"),                          # raw game contradicts row
           result_row(true_zero() | {"player_name": "Someone Else"}, "loss"))            # raw player contradicts pick
    for row in bad:
        assert indexed(row) == ({}, {}), row["result_raw"]
    assert indexed(result_row(gl_counts(2), "win", actual=1.0))[0]                       # correct flag is kept
    assert indexed(result_row(true_zero() | {"game_id": "g2", "player_name": "Wr Two"}, "loss"))[0]


def test_index_to_combo_does_not_record_wrong_leg_value_but_records_proven_value():
    def combo():
        c = card(); c["result"] = "pending"
        for l in c["leg_details"]:
            l.update(result="pending", actual_value=None, date=KICK.date().isoformat(), dedup_key="k")
        c["leg_details"][1].update(market="Receiving Touchdowns")
        return c
    wrong = result_row(gl_counts(3), "win", market="Receiving Touchdowns", actual=1.0)
    c = combo(); before = deepcopy(c)
    assert P._settle_combo(c, *indexed(wrong)) in (False, None)
    assert c["leg_details"][1]["actual_value"] is None and c["leg_details"][1]["result"] == "pending"
    assert c == before                                                                    # nothing written at all
    good = result_row(gl_counts(3), "win", market="Receiving Touchdowns", actual=3.0)
    by_dedup, by_sig = indexed(good)
    assert by_dedup
    leg_ = combo()["leg_details"][1]
    row, status = P._combo_leg_result(leg_, by_dedup, by_sig, strict_fixture=True)
    assert row is not None and status == "win"                                            # exact fixture matched
    P._record_combo_leg(leg_, row, status)
    assert leg_["actual_value"] == 3.0 and leg_["result"] == "win"
    wrong_leg = combo()["leg_details"][1]
    assert P._combo_leg_result(wrong_leg, *indexed(wrong), strict_fixture=True) == (None, "")


def test_conflicting_raw_names_even_when_one_matches_are_rejected():
    for fields in ({"player_name": "Wr Two", "normalized_name": "Someone Else"},
                   {"player_name": "Someone Else", "normalized_name": "wr two"}):
        row = result_row(true_zero() | fields, "loss")
        assert indexed(row) == ({}, {})
        assert receipt_of(bound_card(true_zero() | fields)) is None
    assert indexed(result_row(true_zero() | {"player_name": "Wr Two", "normalized_name": "wr two"}, "loss"))[0]


def test_malformed_receipt_cannot_crash_archive_or_be_accepted():
    from prop_hunter_td_parse import _digest, receipt_problem
    c = bound_card()
    leg_ = c["leg_details"][1]
    valid = leg_["settlement_td_receipt_v1"]
    keys = ("v", "result_id", "official_game_id", "stat", "actual", "identity")
    for changes in ({"stat": []}, {"actual": {}}, {"actual": True}, {"actual": float("inf")}, {"actual": 10**400}):
        receipt = dict(valid, **changes)
        receipt["digest"] = _digest({k: receipt.get(k) for k in keys})
        assert receipt_problem(leg_, receipt) is not None
    for value in (True, 10**400):
        row = result_row(true_zero(), "loss", actual=value)
        assert indexed(row) == ({}, {})
