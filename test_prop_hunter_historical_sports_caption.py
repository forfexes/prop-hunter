"""Existing NFL/NHL Telegram photos settle without a renderer, unlike new masters."""
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import prophunter_results as R


class HistoricalSportsCaption(unittest.TestCase):
    def setUp(self):
        self.reply = SimpleNamespace(status_code=200, json=lambda: {
            "ok": True, "result":{"message_id":41, "photo":[{"file_id":"mock"}]}
        })
        self.caption = "Auswertung: 1 gewonnen\n@prophunter"

    def edit(self, card, *, text=None, hockey_master=False):
        def telegram_reply(url, **kwargs):
            payload = self.reply.json()
            exact = payload["result"]
            exact["chat"] = {"id": -1}
            exact["caption"] = (json.loads(kwargs["data"]["media"])["caption"]
                                if url.endswith("/editMessageMedia") else kwargs["json"]["caption"])
            return SimpleNamespace(status_code=self.reply.status_code, json=lambda: payload)

        with patch.dict(os.environ, {"PH_MASTER_CARDS":"1", "PH_MASTER_SETTLE_IMAGE":"1",
             "PH_OWNER_PIXEL_QA":"1", "PH_TELEGRAM_EDIT_DELAY":"0",
             "PH_NHL_PREMIUM_CARDS":"1" if hockey_master else "0"}), \
             patch.object(R, "TG_TOKEN", "OFFLINE"), patch.dict(R._EDIT_STATE,{},clear=True), \
             patch.object(R.requests,"post",side_effect=telegram_reply) as post, \
             patch("prop_hunter_image_cards.settled_image",return_value=b"mock replaced image") as render, \
             patch("prop_hunter_owner_pixel_qa.owner_pixel_provenance",return_value=(True,"mock")):
            ok = R._edit_message(41, text if text is not None else self.caption, chat_id="-1", image_pick=card)
            return ok, post, render, R._EDIT_STATE.copy()

    def test_historical_nfl_and_nhl_never_call_renderer(self):
        for league in ("NFL", "NHL"):
            with self.subTest(league=league):
                ok, post, render, _ = self.edit({"source_sport":league,"type":"single","card_design_version":5})
                self.assertTrue(ok)
                render.assert_not_called()
                post.assert_called_once()
                self.assertTrue(post.call_args.args[0].endswith("/editMessageCaption"))
                self.assertEqual(post.call_args.kwargs["json"], {
                    "chat_id":"-1", "message_id":41, "caption":self.caption
                })
                self.assertNotIn("files",post.call_args.kwargs)

    def test_stamped_new_hockey_and_nba_ladder_keep_same_photo_media_route(self):
        for card in ({"source_sport":"NHL","type":"single","_verified_nfl_nhl_master_photo_v1":True},
                     {"source_sport":"NBA","type":"ladder","_owner_layered_original_v1":True}):
            with self.subTest(card=card):
                ok,post,render,_ = self.edit(card,hockey_master=True)
                self.assertTrue(ok)
                render.assert_called_once_with(card,self.caption)
                self.assertTrue(post.call_args.args[0].endswith("/editMessageMedia"))

    def test_disabled_hockey_renderer_keeps_even_stamped_photo(self):
        card = {"source_sport":"NHL","type":"single","_verified_nfl_nhl_master_photo_v1":True}
        ok,post,render,_ = self.edit(card)
        self.assertTrue(ok)
        self.assertTrue(post.call_args.args[0].endswith("/editMessageCaption"))
        render.assert_not_called()

    def test_long_historical_caption_is_not_truncated_or_posted(self):
        ok,post,render,state = self.edit({"sport":"NFL"},text="x"*1025)
        self.assertFalse(ok)
        self.assertEqual(state["reason"],"original_photo_caption_exceeds_1024_no_truncation")
        post.assert_not_called()
        render.assert_not_called()

    def test_bad_acknowledgment_does_not_advance_settlement(self):
        self.reply.json = lambda: {"ok": True,"result":{"message_id":42}}
        ok,post,render,state = self.edit({"league":"NHL"})
        self.assertFalse(ok)
        self.assertTrue(state["reason"].startswith("telegram_ack_invalid:"))
        post.assert_called_once()
        render.assert_not_called()
