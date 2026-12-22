import json
import os
from types import SimpleNamespace as P
from unittest.mock import patch

import prop_hunter_bet_links as L
import prophunter_results as R


def _url(markup):
    return json.loads(markup)["inline_keyboard"][0][0]["url"]


def test_button_for_group_books_only():
    assert _url(L.reply_markup({"bookmaker": "22bet"})) == "https://22bet.com"
    assert _url(L.reply_markup(P(features={"bookmaker": "megapari"}))) == "https://megapari.com"
    assert _url(L.reply_markup({"leg_details": [{"features": {"bookmaker": "betandyou"}}]})) == "https://betandyou.com"
    assert L.reply_markup({"bookmaker": "bovada"}) is None
    assert L.reply_markup({}) is None


def test_custom_partner_link_and_switch_off():
    with patch.dict(os.environ, {"PH_BET_LINKS": json.dumps({"22bet": "https://partner.example/x", "1xbet": "http://bad"})}):
        assert _url(L.reply_markup({"bookmaker": "22bet"})) == "https://partner.example/x"
        assert _url(L.reply_markup({"bookmaker": "1xbet"})) == "https://1xbet.com"  # nur https
    with patch.dict(os.environ, {"PH_BET_LINKS_ENABLED": "0"}):
        assert L.reply_markup({"bookmaker": "22bet"}) is None


def test_edit_keeps_button():
    data = R._bet_markup_data({"bookmaker": "1xbet"})
    assert _url(data["reply_markup"]) == "https://1xbet.com"
    assert R._bet_markup_data({"bookmaker": "bovada"}) == {}


def test_event_url_for_1xbet_platform():
    ev = {"I": 123456, "LI": 987, "LE": "USA. NBA", "O1E": "Los Angeles Lakers", "O2E": "Indiana Pacers"}
    url = L.event_url("https://22bet.com/service-api/LineFeed", "NBA", ev)
    assert url == "https://22bet.com/en/line/basketball/987-usa-nba/123456-los-angeles-lakers-indiana-pacers"
    assert L.event_url("https://22bet.com/service-api/LineFeed", "NBA", {"I": 1}) is None          # keine Liga-ID
    assert L.event_url("https://evil.example/service-api/LineFeed", "NBA", ev) is None           # fremder Host
    assert L.event_url("https://22bet.com/service-api/LineFeed", "CRICKET", ev) is None


def test_button_prefers_direct_link_for_same_book_only():
    direct = "https://22bet.com/en/line/basketball/987-usa-nba/123456-x"
    leg = {"bookmaker": "22bet", "features": {"bet_url": direct}}
    assert _url(L.reply_markup({"leg_details": [leg]})) == direct
    assert _url(L.reply_markup({"bookmaker": "megapari", "features": {"bet_url": direct}})) == "https://megapari.com"
    assert _url(L.reply_markup({"bookmaker": "22bet", "features": {"bet_url": "https://evil.example/x"}})) == "https://22bet.com"


def test_three_buttons_quote_book_first():
    mk = json.loads(L.reply_markup({"bookmaker": "megapari"}))["inline_keyboard"][0]
    assert [b["text"] for b in mk] == ["🔗 Megapari", "🔗 22bet", "🔗 BetAndYou"]
    assert [b["url"] for b in mk] == ["https://megapari.com", "https://22bet.com", "https://betandyou.com"]
