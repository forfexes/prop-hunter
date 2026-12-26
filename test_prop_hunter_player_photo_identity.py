"""Never attach an unrelated ESPN athlete photo when identities are ambiguous."""
from unittest.mock import patch
import prop_hunter_image_cards as cards


def _item(pid, name="Alex Smith", league="nba"):
    return {"id": str(pid), "displayName": name, "league": league}


def test_unique_exact_player_id_is_accepted():
    cards._CACHE.clear()
    marker = object()
    with patch.object(cards, "_get_json", return_value={"items":[_item(123), _item(123), _item(99, "Other Player")]}), \
         patch.object(cards, "_get_image", return_value=marker) as load:
        assert cards.player_photo("Alex Smith", cards.LEAGUES["nba"]) is marker
        assert load.call_count == 1
        assert "/123.png" in load.call_args.args[0]
    cards._CACHE.clear()


def test_same_name_two_ids_is_rejected_without_image_fetch():
    cards._CACHE.clear()
    with patch.object(cards, "_get_json", return_value={"items":[_item(123), _item(456)]}), \
         patch.object(cards, "_get_image", side_effect=AssertionError("Wrong image fetch")):
        assert cards.player_photo("Alex Smith", cards.LEAGUES["nba"]) is None
    cards._CACHE.clear()


def test_other_league_cannot_supply_same_name_face():
    cards._CACHE.clear()
    with patch.object(cards, "_get_json", return_value={"items":[_item(123, league="wnba")]}), \
         patch.object(cards, "_get_image", side_effect=AssertionError("Wrong league image")):
        assert cards.player_photo("Alex Smith", cards.LEAGUES["nba"]) is None
    cards._CACHE.clear()


def test_no_name_or_league_rejected_before_search():
    with patch.object(cards, "_get_json", side_effect=AssertionError("Unexpected search")):
        assert cards.player_photo("", cards.LEAGUES["nba"]) is None
        assert cards.player_photo("Alex Smith", None) is None


def test_accented_player_name_uses_ascii_query_but_exact_identity():
    cards._CACHE.clear()
    marker = object()
    with patch.object(cards, "_get_json", side_effect=[
        {"items": []},
        {"items": [_item(123, "Julio Rodriguez", "mlb")]}
    ]) as search, patch.object(cards, "_get_image", return_value=marker) as load:
        assert cards.player_photo("Julio Rodríguez", cards.LEAGUES["mlb"]) is marker
        assert search.call_count == 2
        assert search.call_args_list[0].args[1]["query"] == "Julio Rodríguez"
        assert search.call_args_list[1].args[1]["query"] == "Julio Rodriguez"
        assert "/123.png" in load.call_args.args[0]
    cards._CACHE.clear()

def test_nba_lookup_failure_reports_unique_espn_id_without_extra_requests(capsys):
    import json
    cards._CACHE.clear()
    with patch.object(cards, "_get_json", return_value={"items":[_item(123)]}) as search, \
         patch.object(cards, "_get_image", return_value=None) as load:
        assert cards.player_photo("Alex Smith", cards.LEAGUES["nba"]) is None
        assert search.call_count == load.call_count == 1
    line, = capsys.readouterr().out.splitlines()
    prefix, payload = line.split(" ",1)
    assert prefix == "NBA_PHOTO_LOOKUP_DEFERRED"
    assert json.loads(payload) == {"player":"Alex Smith","reason":"image_unavailable","espn_athlete_id":"123"}
    assert not cards._CACHE


def test_nba_lookup_ambiguity_reports_no_invented_identity(capsys):
    import json
    cards._CACHE.clear()
    with patch.object(cards, "_get_json", return_value={"items":[_item(123),_item(456)]}) as search, \
         patch.object(cards, "_get_image", side_effect=AssertionError("Ambiguous image fetch")):
        assert cards.player_photo("Alex Smith", cards.LEAGUES["nba"]) is None
        assert search.call_count == 1
    line, = capsys.readouterr().out.splitlines()
    assert json.loads(line.split(" ",1)[1]) == {"player":"Alex Smith","reason":"ambiguous_player_identity"}


def test_actual_nba_builder_third_photo_failure_identifies_exact_leg(capsys):
    import json, sys
    from types import SimpleNamespace
    from PIL import Image, ImageDraw
    def cutout(color):
        im=Image.new("RGBA",(100,120),(0,0,0,0))
        ImageDraw.Draw(im).ellipse((20,20,80,100),fill=color)
        return im
    photo=cutout((80,120,160,255))
    legs=[dict(player=n, sport="NBA", market="points", direction="over", point=20.5,
               odds=1.8, bookmaker="QA Book", game="QA HOME vs QA AWAY",
               commence_time="2099-01-01T19:00:00Z", player_id=str(7000+i),
               fixture_id="101") for i,n in enumerate(("QA First","QA Second","QA Third"),1)]
    pick=SimpleNamespace(type="betbuilder",source_sport="NBA",game="QA HOME vs QA AWAY",
          features={"bookmaker":"QA Book"},commence_time="2099-01-01T19:00:00Z",odds=5.5,
          leg_details=legs)
    with patch.dict(sys.modules, {"render_cards": SimpleNamespace()}), \
         patch.object(cards,"ON",True), \
         patch.object(cards,"player_photo",side_effect=[photo,photo,None]) as player, \
         patch.object(cards,"team_logo",side_effect=[cutout((20,70,100,255)),cutout((100,70,20,255))]), \
         patch("prop_hunter_combo_prices.publishable_extra",return_value=True), \
         patch("prop_hunter_image_publication_gate.sport_card_enabled",return_value=False), \
         patch("prop_hunter_image_publication_gate.formula_card_enabled",return_value=False):
        assert cards.build_for_pick(pick) is None
    assert [a.args[0] for a in player.call_args_list] == ["QA First","QA Second","QA Third"]
    lines=capsys.readouterr().out.splitlines()
    assert any("NBA_LEG_PHOTO_DEFERRED" in line for line in lines), lines
    identity,=[json.loads(line.split(" ",1)[1]) for line in lines
               if line.startswith("NBA_LEG_PHOTO_DEFERRED ")]
    assert identity == {"player":"QA Third","reason":"missing","leg_slot":3,
                        "candidate_player_id":"7003","fixture_id":"101"}
    assert any("Missing authentic leg_3_photo" in line for line in lines)


def test_nba_photo_diagnostic_omits_non_public_fields(capsys):
    import json
    from prop_hunter_asset_identity import log_nba_photo_failure
    log_nba_photo_failure("NBA_LEG_PHOTO_DEFERRED","https://invalid/?key=SECRET",
                          reason="missing",slot=3,candidate_id="token:SECRET",
                          fixture_id="secret:SECRET",espn_id="https://invalid")
    line,=capsys.readouterr().out.splitlines()
    assert json.loads(line.split(" ",1)[1]) == {"reason":"missing","leg_slot":3}
    assert "SECRET" not in line

def test_nba_lookup_unavailable_distinct_from_empty_search(capsys):
    import json
    for response, reason in ((None,"search_unavailable"), ({"items":[]},"no_unique_player_identity")):
        cards._CACHE.clear()
        with patch.object(cards,"_get_json",return_value=response) as search, \
             patch.object(cards,"_get_image",side_effect=AssertionError("Unexpected image fetch")):
            assert cards.player_photo("Alex Smith",cards.LEAGUES["nba"]) is None
            assert search.call_count == 1
        line,=capsys.readouterr().out.splitlines()
        assert json.loads(line.split(" ",1)[1]) == {"player":"Alex Smith","reason":reason}
        assert not cards._CACHE


def test_nba_lookup_fallback_timeout_is_not_empty_search(capsys):
    import json
    cards._CACHE.clear()
    with patch.object(cards,"_get_json",side_effect=[{"items":[]},None]) as search, \
         patch.object(cards,"_get_image",side_effect=AssertionError("Unexpected image fetch")):
        assert cards.player_photo("É. Smith",cards.LEAGUES["nba"]) is None
        assert search.call_count == 2
    line,=capsys.readouterr().out.splitlines()
    assert json.loads(line.split(" ",1)[1]) == {"player":"É. Smith","reason":"search_unavailable"}
