from copy import deepcopy
from unittest.mock import patch

import prophunter_results as r

COMMON = {"game": "A @ B", "event_id":"book", "date":"2026-12-14",
          "commence_time":"2026-12-15T01:00:00Z", "sport":"NBA", "direction":"over"}
FIRST = dict(COMMON, player="Confirmed Loss", market="Points Over 10.5", point=10.5)
DNP = dict(COMMON, player="Absent Player", market="Points Over 18.5", point=18.5)
LATE = dict(COMMON, player="Played", market="Points Over 15.5", point=15.5)
WIN = dict(COMMON, player="Confirmed Win", market="Points Over 10.5", point=10.5)


def evidence(leg, status, value):
    return {"pick_raw":leg,"result":status,"actual_value":value,
            "result_id":"observed","game_id":"book"}


def test_decisive_loss_can_later_complete_explicit_void_and_observed_other_line():
    card = {"type":"betbuilder","result":"pending","stake":1,"leg_details":[FIRST,DNP,LATE]}
    with patch.object(r, "_settlement_ready_time", return_value=True):
        first = evidence(FIRST,"loss",2)
        assert r._settle_combo(card,*r._index_results([first]))
        assert [x.get("result") for x in card["settlement_legs"]] == ["loss",None,None]
        other_line = dict(LATE, market="Points Over 8.5", point=8.5)
        feed = [first,evidence(DNP,"void",None),evidence(other_line,"loss",1)]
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
