from copy import deepcopy
from unittest.mock import patch
import unittest
import json

import prophunter_results as r

COMMON = {"game": "A @ B", "event_id":"book", "date":"2026-12-14",
          "commence_time":"2026-12-15T01:00:00Z", "sport":"NBA", "direction":"over"}
FIRST = dict(COMMON, player="Confirmed Loss", market="Points Over 10.5", point=10.5)
DNP = dict(COMMON, player="Absent Player", market="Points Over 18.5", point=18.5)
LATE = dict(COMMON, player="Played", market="Points Over 15.5", point=15.5)
WIN = dict(COMMON, player="Confirmed Win", market="Points Over 10.5", point=10.5)


def evidence(leg, status, value):
    row = {"pick_raw":dict(leg),"result":status,"actual_value":value,
            "result_id":"observed-"+leg["player"],"game_id":leg.get("event_id", "book")}
    return row


def test_decisive_loss_can_later_complete_explicit_void_and_observed_other_line():
    card = {"type":"betbuilder","result":"pending","stake":1,"leg_details":[FIRST,DNP,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        first = evidence(FIRST,"loss",2)
        assert r._settle_combo(card,*r._index_results([first]))
        assert [x.get("result") for x in card["settlement_legs"]] == ["loss",None,None]
        other_line = dict(LATE, market="Points Over 8.5", point=8.5)
        dnp = dict(evidence(DNP,"void",None), void_reason="dnp",
                   result_raw={"did_not_play": True, "game_id": "book"})
        feed = [first,dnp,evidence(other_line,"loss",1)]
        assert r._settle_combo(card,*r._index_results(feed))
        assert [x.get("result") for x in card["settlement_legs"]] == ["loss","void","loss"]
        assert [x.get("actual_value") for x in card["settlement_legs"]] == [2,None,1]
        assert card["profit"] == -1
        assert not r._settle_combo(card,*r._index_results(feed))


def test_same_parent_result_still_persists_new_leg_evidence():
    card = {"type":"kombi2","result":"win","stake":1,"odds":2,"profit":1,"leg_details":[WIN]}
    feed = [evidence(WIN,"win",12)]
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card,*r._index_results(feed))
        assert card["settlement_legs"][0]["actual_value"] == 12
        assert not r._settle_combo(card,*r._index_results(feed))


def test_other_fixture_and_missing_stats_do_not_become_evidence():
    card = {"type":"betbuilder","result":"pending","stake":1,"leg_details":[FIRST,DNP,LATE]}
    wrong = deepcopy(DNP)
    wrong.update(game="C @ D",event_id="other")
    without_actual = evidence(LATE,"loss",None)
    feed = [evidence(FIRST,"loss",2), evidence(wrong,"void",None),without_actual]
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card,*r._index_results(feed))
    assert [x.get("result") for x in card["settlement_legs"]] == ["loss",None,None]



def test_unexplained_void_and_nan_actual_never_close_a_late_leg():
    card = {"type": "betbuilder", "result": "pending", "stake": 1,
            "leg_details": [FIRST, DNP, LATE]}
    feed = [evidence(FIRST, "loss", 2), evidence(DNP, "void", None),
            evidence(LATE, "loss", float("nan"))]
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results(feed))
    assert [x.get("result") for x in card["settlement_legs"]] == ["loss", None, None]


def test_cross_missing_fixture_never_copies_parent_or_other_players_fixture():
    sparse = {"player":"Absent Player", "market":"Points Over 18.5", "point":18.5, "direction":"over"}
    card = {"type":"betbuilder", "combo_scope":"cross_game", "result":"pending", "stake":1,
            "game":FIRST["game"], "event_id":FIRST["event_id"], "commence_time":FIRST["commence_time"],
            "date":FIRST["date"], "leg_details":[FIRST,sparse]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",2), evidence(DNP,"win",20)]),
                               context_picks=[DNP])
    assert card["result"] == "loss"
    assert card["settlement_legs"][1] == sparse


def test_verified_loss_survives_result_window_and_late_evidence():
    card = {"type":"betbuilder", "result":"pending", "stake":1, "leg_details":[FIRST,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",2)]))
        card = json.loads(json.dumps(card))
        assert r._settle_combo(card, *r._index_results([evidence(LATE,"win",22)]))
        assert card["result"] == "loss" and card["profit"] == -1
        assert [x.get("actual_value") for x in card["settlement_legs"]] == [2,22]
        assert not r._settle_combo(card, *r._index_results([evidence(LATE,"win",22)]))


def test_formula_loss_has_no_wager_profit_and_is_idempotent():
    card = {"type":"betbuilder", "result":"pending", "stake":1,
            "calculated_display_quote":4.5, "leg_details":[FIRST,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        feed = r._index_results([evidence(FIRST,"loss",2), evidence(LATE,"win",22)])
        assert r._settle_combo(card, *feed)
        assert card["result"] == "loss" and card["profit"] is None
        assert not r._settle_combo(card, *feed)


def test_different_game_actual_cannot_grade_another_line():
    other = dict(LATE, game="X @ Y", event_id="other", point=8.5, market="Points Over 8.5")
    card = {"type":"betbuilder", "combo_scope":"cross_game", "result":"pending", "stake":1,
            "leg_details":[FIRST,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",2), evidence(other,"loss",1)]))
    assert card["settlement_legs"][1].get("result") is None


def test_inconsistent_official_grade_is_not_promoted():
    card = {"type":"betbuilder", "result":"pending", "stake":1, "leg_details":[FIRST,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert not r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",22)]))
        assert card["result"] == "pending"


def test_corrected_decisive_loss_is_not_reused():
    card = {"type":"betbuilder", "result":"pending", "stake":1, "odds":3,
            "leg_details":[FIRST,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",2)]))
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"win",22), evidence(LATE,"win",22)]))
        assert card["result"] == "win" and card["profit"] == 2
        assert "settlement_decisive_leg" not in card


def test_nba_official_matchup_required_when_bookmaker_id_differs():
    first = evidence(FIRST, "loss", 2)
    first["game_id"] = "official"
    first["result_raw"] = {"source":"espn_summary", "game_id":"official",
                           "raw":{"start_time_utc":FIRST["commence_time"],"fixture_teams":[["X"],["Y"]]}}
    card = {"type":"betbuilder", "result":"pending", "stake":1, "leg_details":[FIRST,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert not r._settle_combo(card, *r._index_results([first]))
        first["result_raw"]["raw"]["fixture_teams"] = [["A"],["B"]]
        assert r._settle_combo(card, *r._index_results([first]))
        assert card["result"] == "loss"


def test_withdrawn_decisive_evidence_reopens_not_reuses_loss():
    card = {"type":"betbuilder", "result":"pending", "stake":1, "leg_details":[FIRST,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",2)]))
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"withdrawn",None), evidence(LATE,"win",22)]))
        assert card["result"] == "pending" and card["profit"] is None


def test_corrected_loss_with_unresolved_leg_reopens_and_keeps_correction():
    card = {"type":"betbuilder", "result":"pending", "stake":1, "leg_details":[LATE,FIRST]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",2)]))
        assert card["result"] == "loss"
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"win",22)]))
        assert card["result"] == "pending" and card["profit"] is None
        assert "settlement_decisive_leg" not in card
        assert card["settlement_legs"][1]["result"] == "win"
        assert not r._settle_combo(card, *r._index_results([evidence(FIRST,"win",22)]))
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"win",22), evidence(LATE,"win",25)]))
        assert card["result"] == "win" and not card.get("settlement_invalidated")


def test_contradictory_current_result_is_not_a_missing_result():
    card = {"type":"betbuilder", "result":"pending", "stake":1, "leg_details":[FIRST,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",2)]))
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",22)]))
        assert card["result"] == "pending" and card["profit"] is None
        assert card["settlement_legs"][0]["result"] == "pending"
        assert "settlement_decisive_leg" not in card


def test_withdrawn_loss_does_not_hide_another_current_verified_loss():
    card = {"type":"betbuilder", "result":"pending", "stake":1, "leg_details":[FIRST,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",2)]))
        feed = r._index_results([evidence(FIRST,"withdrawn",None), evidence(LATE,"loss",2)])
        assert r._settle_combo(card, *feed)
        assert card["result"] == "loss" and card["settlement_decisive_leg"]["player"] == LATE["player"]
        assert card["settlement_legs"][0]["result"] == "pending"
        assert not r._settle_combo(card, *feed)


def test_historical_market_text_and_parent_sport_are_used_without_guessing():
    leg = dict(FIRST, market="Points Under 10.5")
    for key in ("sport", "direction"):
        leg.pop(key)
    card = {"type":"betbuilder", "sport":"NBA", "result":"pending", "stake":1, "leg_details":[leg,LATE]}
    wrong = evidence(leg,"loss",20)
    wrong.update(game_id="official", result_raw={"source":"espn_summary", "game_id":"official",
                 "raw":{"start_time_utc":leg["commence_time"],"fixture_teams":[["X"],["Y"]]}})
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert not r._settle_combo(card, *r._index_results([wrong]))
        wrong["result_raw"]["raw"]["fixture_teams"] = [["A"],["B"]]
        assert r._settle_combo(card, *r._index_results([wrong]))
        assert card["settlement_legs"][0]["sport"] == "NBA"
        assert card["result"] == "loss"
        ambiguous = dict(leg,direction="over")
        card = {"type":"betbuilder", "sport":"NBA", "result":"pending", "stake":1, "leg_details":[ambiguous,LATE]}
        assert not r._settle_combo(card, *r._index_results([evidence(ambiguous,"loss",20)]))


def test_reporter_only_receipts_survive_legacy_main_marker_and_reject_wrong_actual():
    leg = dict(FIRST,game="CLE Cavaliers @ DET Pistons",market="Points Over 10.5")
    card = {"type":"betbuilder", "sport":"NBA", "result":"pending", "stake":1, "leg_details":[leg,LATE]}
    row = evidence(dict(leg,_reporter_only=True),"loss",2)
    row.update(game_id="official",result_raw={"source":"espn_summary","game_id":"official",
               "player_name":leg["player"],"minutes":20,"points":2,"game_date":"2026-12-14",
               "raw":{"start_time_utc":leg["commence_time"],"fixture_teams":[["Cleveland Cavaliers","Cavaliers","CLE"],
                       ["Detroit Pistons","Pistons","DET"]]}})
    with patch.object(r, "_settlement_ready_time", return_value=True):
        assert r._settle_combo(card, *r._index_results([row]))
        saved = card["settlement_legs"][0]
        assert saved["settlement_result_id"] == row["result_id"]
        assert saved["settlement_official_game_id"] == "official"
        # Current main's receipt predates the new fixture/line/side keys.
        for key in ("fixture","line","side"):
            card["settlement_decisive_leg"].pop(key)
        assert r._settle_combo(card, *r._index_results([evidence(LATE,"win",25)]))
        assert card["result"] == "loss" and card["settlement_legs"][1]["result"] == "win"
        assert not r._settle_combo(card, *r._index_results([evidence(LATE,"win",25)]))
        forged = dict(row, actual_value=5)
        assert r._settle_combo(card, *r._index_results([forged]))
        assert card["result"] == "pending" and card["profit"] is None


def test_invalidated_combination_cannot_be_settled_again():
    for key in ("quality_invalidated", "quote_invalidated"):
        card = {"type":"betbuilder", "result":"pending", "stake":1, key:True, "leg_details":[FIRST,LATE]}
        with patch.object(r, "_settlement_ready_time", return_value=True):
            assert not r._settle_combo(card, *r._index_results([evidence(FIRST,"loss",2),evidence(LATE,"win",22)]))
        assert card["result"] == "pending"


def test_explicit_dnp_is_not_an_unobserved_empty_boxscore_on_combo_path():
    card = {"type":"betbuilder","result":"pending","stake":1,"leg_details":[FIRST,DNP]}
    dnp = dict(evidence(DNP,"void",None), void_reason="dnp",
               result_raw={"source":"espn_summary","game_id":"book",
                           "raw":{"didNotPlay":True,"stat_map":{}}})
    with patch.object(r, "_settlement_ready_time", return_value=True):
        feed = [evidence(FIRST,"loss",2), dnp]
        assert r._settle_combo(card, *r._index_results(feed,preserve_explicit_dnp=True))
        assert card["settlement_legs"][1]["result"] == "void"
        assert card["settlement_legs"][1]["actual_value"] is None
        assert card["settlement_legs"][1]["void_reason"] == "dnp"
        assert r._result_status(r._match_result(DNP,*r._index_results(feed))) == "withdrawn"


# unittest discovery is used by the existing offline CI, no pytest dependency.
def load_tests(loader, tests, pattern):
    suite = unittest.TestSuite()
    for name in sorted(globals()):
        if name.startswith("test_") and callable(globals()[name]):
            suite.addTest(unittest.FunctionTestCase(globals()[name]))
    return suite


if __name__ == "__main__":
    unittest.main()
