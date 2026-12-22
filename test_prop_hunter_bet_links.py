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
