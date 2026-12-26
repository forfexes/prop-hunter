"""Offline publication contract: no bookmaker presentation, receipts retained.

Runs the actual sender / settlement functions extracted from the pinned module,
with fake rendering and Telegram transport only. Never contacts a provider.
"""
import ast
import json
import os
from pathlib import Path
from types import ModuleType, SimpleNamespace as P
from typing import Any
import unittest
from unittest.mock import Mock, patch

import prop_hunter_bet_links as links


def _actual(file, names, scope):
    tree = ast.parse(Path(__file__).with_name(file).read_text())
    functions = [node for node in tree.body
                 if isinstance(node, ast.FunctionDef) and node.name in names]
    assert {f.name for f in functions} == set(names)
    exec(compile(ast.Module(body=functions, type_ignores=[]), file, "exec"), scope)
    return scope


class PrivateBookmakerPresentation(unittest.TestCase):
    def test_old_env_and_deep_link_cannot_enable_buttons(self):
        pick = P(type="single", sport="NBA", odds=1.85,
                 features={"bookmaker":"22bet", "source":"synthetic_receipt",
                           "bet_url":"https://example.invalid/legacy", "odds_observed":True,
                           "quote_id":"OFFLINE_PROOF_ONLY"})
        with patch.dict(os.environ, {"PH_BET_LINKS_ENABLED":"1",
                                     "PH_BET_LINKS":'{"22bet":"https://example.invalid/partner"}'}):
            self.assertIsNone(links.reply_markup(pick))
            self.assertIsNone(links.reply_markup({"bookmaker":"megapari"}))
            self.assertIsNone(links.reply_markup({"leg_details":[{"bookmaker":"betandyou"}]}))
        self.assertEqual(links.bookmaker_of(pick), "22bet")
        self.assertEqual(pick.features["quote_id"], "OFFLINE_PROOF_ONLY")
        self.assertEqual(pick.odds, 1.85)

    def test_internal_event_identity_helper_unchanged(self):
        ev = {"I":123456,"LI":987,"LE":"USA. NBA","O1E":"Home","O2E":"Away"}
        # Formatting only; no navigation, request or public transmission.
        self.assertTrue(links.event_url("https://22bet.com/service-api/LineFeed", "NBA", ev).endswith("/123456-home-away"))
        self.assertIsNone(links.event_url("https://example.invalid", "NBA", ev))
        self.assertIsNone(links.event_url("https://22bet.com/service-api/LineFeed", "NBA", {"I":1}))

    def test_actual_new_photo_sender_drops_legacy_markup_preserves_quote(self):
        pick = P(type="single", sport="NBA", odds=1.85,
                 features={"bookmaker":"22bet", "source":"synthetic_receipt",
                           "odds_observed":True, "quote_id":"OFFLINE_PROOF_ONLY"})
        payload = {"kind":"single", "text":"test", "single_indices":[0],
                   "bet_markup":'{"inline_keyboard":[[{"text":"legacy","url":"https://example.invalid"}]]}'}
        fake = ModuleType("prop_hunter_image_cards")
        fake.ON = True
        fake.league_of = lambda sport: ("basketball","nba")
        fake.snapshot = lambda obj: {"odds":obj.odds, "features":dict(obj.features)}
        fake.build_for_pick = Mock(return_value=b"owner-verified-image")
        prices = ModuleType("prop_hunter_combo_prices")
        prices.calculated_combo_quote = lambda obj: None
        gate = ModuleType("prop_hunter_image_publication_gate")
        gate.sport_card_enabled = lambda league: True
        gate.formula_card_enabled = lambda league: False
        reply = P(status_code=200, content=b"{}", text="",
                  json=lambda: {"ok":True,"result":{"message_id":17}})
        post = Mock(return_value=reply)
        scope = _actual("prophunter_core_1391.py", {"send_telegram","_payload_card_image"}, {
            "os":os,"TG_TOKEN":"TEST","TG_CHAT":"-42","TIMEOUT":1,"log":Mock(),
            "time":P(sleep=Mock()),"requests":P(post=post),
            "_telegram_payloads":lambda *a:[payload],
        })
        with patch.dict(os.environ, {"PH_BET_LINKS_ENABLED":"1","PH_NBA_OWNER_ORIGINALS":"1",
                                     "PH_TELEGRAM_SEND_DELAY":"0","PH_MASTER_CARDS":"0",
                                     "PH_OWNER_PIXEL_QA":"0"}, clear=True), \
             patch.dict("sys.modules", {"prop_hunter_image_cards":fake,
                                        "prop_hunter_combo_prices":prices,
                                        "prop_hunter_image_publication_gate":gate}):
            self.assertEqual(scope["send_telegram"]("test",picks=[pick]),17)
        post.assert_called_once()
        self.assertTrue(post.call_args.args[0].endswith("/sendPhoto"))
        self.assertEqual(post.call_args.kwargs["data"], {"chat_id":"-42","caption":"@prophunter"})
        self.assertEqual(post.call_args.kwargs["files"]["photo"][1],b"owner-verified-image")
        fake.build_for_pick.assert_called_once_with(pick)
        # Proof and odds remain in the original card history and input object.
        self.assertNotIn("bet_markup",payload)
        self.assertEqual(payload["image_pick"]["features"],pick.features)
        self.assertEqual(payload["image_pick"]["odds"],pick.odds)
        self.assertEqual(scope["_LAST_TELEGRAM_CARDS"][0]["message_id"],17)

    def test_actual_scheduled_original_edit_clears_old_keyboard(self):
        pick = {"sport":"NBA","type":"single","odds":1.85,
                "features":{"bookmaker":"22bet","quote_id":"OFFLINE_PROOF_ONLY"}}
        fake = ModuleType("prop_hunter_image_cards")
        fake.settled_image = Mock(return_value=b"owner-verified-image")
        reply = P(status_code=200, text="", json=lambda: {
            "ok":True, "result":{"message_id":17,"chat":{"id":-42},
                                 "caption":"@prophunter","photo":[{"file_id":"synthetic"}]}})
        post = Mock(return_value=reply)
        scope = _actual("prophunter_results.py", {"_edit_message","_bet_markup_data"}, {
            "Any":Any,"os":os,"TG_TOKEN":"TEST","TG_CHAT":"-42","TIMEOUT":1,
            "_EDIT_STATE":{},"time":P(sleep=Mock()),"requests":P(post=post),
            "_original_photo_caption_only":lambda obj:False,
        })
        with patch.dict(os.environ, {"PH_BET_LINKS_ENABLED":"1","PH_OWNER_PIXEL_QA":"0",
                                     "PH_TELEGRAM_EDIT_DELAY":"0"}, clear=True), \
             patch.dict("sys.modules", {"prop_hunter_image_cards":fake}):
            self.assertTrue(scope["_edit_message"](17,"Auswertung",image_pick=pick))
        post.assert_called_once()
        self.assertTrue(post.call_args.args[0].endswith("/editMessageMedia"))
        data=post.call_args.kwargs["data"]
        self.assertEqual(data["message_id"],17)
        self.assertEqual(json.loads(data["media"])["caption"],"@prophunter")
        self.assertEqual(json.loads(data["reply_markup"]),{"inline_keyboard":[]})
        self.assertEqual(fake.settled_image.call_args.args[0]["features"]["quote_id"],"OFFLINE_PROOF_ONLY")
        self.assertEqual(scope["_EDIT_STATE"]["typed_receipt"]["method"],"image")


if __name__ == "__main__":
    unittest.main()
