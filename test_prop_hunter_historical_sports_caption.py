"""Existing NFL/NHL Telegram photos settle without a renderer, unlike new masters."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import prophunter_results as R


class HistoricalSportsCaption(unittest.TestCase):
    def setUp(self):
        self.reply = SimpleNamespace(status_code=200, json=lambda: {
            "ok": True, "result":{"message_id":41, "chat":{"id":-1}, "caption":"@prophunter", "photo":[{"file_id":"mock"}]}
        })
        self.caption = "Auswertung: 1 gewonnen\n@prophunter"

    def _reply(self, url, **kwargs):
        previous = self.reply.json
        payload = previous()
        if "caption" in payload.get("result", {}):
            payload["result"]["caption"] = (
                kwargs["json"]["caption"] if url.endswith("/editMessageCaption") else "@prophunter")
        return SimpleNamespace(status_code=200, json=lambda: payload)

    def edit(self, card, *, text=None, hockey_master=False):
        with patch.dict(os.environ, {"PH_MASTER_CARDS":"1", "PH_MASTER_SETTLE_IMAGE":"1",
             "PH_OWNER_PIXEL_QA":"1", "PH_TELEGRAM_EDIT_DELAY":"0",
             "PH_NHL_PREMIUM_CARDS":"1" if hockey_master else "0"}), \
             patch.object(R, "TG_TOKEN", "OFFLINE"), patch.dict(R._EDIT_STATE,{},clear=True), \
             patch.object(R.requests,"post",side_effect=self._reply) as post, \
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
                    "chat_id":"-1", "message_id":41, "caption":self.caption,
                    "reply_markup":{"inline_keyboard":[]}  # clear old buttons, same original caption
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

class ExactTransportReceipt(unittest.TestCase):
    def response(self, **overrides):
        result={"chat":{"id":-1},"message_id":41,
                "caption":"@prophunter","photo":[{"file_id":"new-photo"}]}
        result.update(overrides)
        return SimpleNamespace(status_code=200,text="",json=lambda:{"ok":True,"result":result})

    def call(self, responses, *, method="image"):
        text="exact settlement"
        photo={"source_sport":"NBA","type":"single","_owner_layered_original_v1":True}
        if method=="caption":
            photo={"source_sport":"NHL","type":"single"}
        if method=="text":
            photo=None
        card={"message_id":41,"chat_id":"-1","media_type":"photo" if photo else "text"}
        with patch.dict(os.environ, {"PH_TELEGRAM_EDIT_DELAY":"0",
                    "PH_TELEGRAM_EDIT_429_RETRIES":"2","PH_OWNER_PIXEL_QA":"0"}), \
             patch.object(R,"TG_TOKEN","OFFLINE"),patch.dict(R._EDIT_STATE,{},clear=True), \
             patch.object(R,"_original_photo_caption_only",return_value=method=="caption"), \
             patch.object(R.requests,"post",side_effect=responses) as post, \
             patch.object(R.time,"sleep") as sleep, \
             patch("prop_hunter_image_cards.settled_image",return_value=b"MOCK-IMAGE"):
            # A stale receipt from the previous card must never survive this attempt.
            R._EDIT_STATE["typed_receipt"]={"method":"image"}
            ok=R._edit_message(41,text,chat_id="-1",image_pick=photo)
            receipt=R._EDIT_STATE.get("typed_receipt")
            marked=ok and R._record_settlement_transport(
                card,text,receipt,rung_version=3,time_version=3,design_version=7)
            return ok,marked,card,post.call_count,sleep.call_count,R._EDIT_STATE.copy()

    def test_exact_image_ack(self):
        ok,marked,card,n,sleep,state=self.call([self.response()])
        self.assertTrue(ok and marked)
        self.assertEqual((n,sleep),(1,0))
        self.assertEqual(card["image_settlement_version"],1)
        self.assertEqual(card["ladder_rung_version"],3)
        self.assertEqual(card["card_design_version"],7)
        self.assertEqual(card["card_time_version"],3)
        receipt=card["settlement_transport_receipt_v1"]
        self.assertEqual((receipt["method"],receipt["chat_id"],receipt["message_id"]),("image","-1","41"))
        from hashlib import sha256
        self.assertEqual(receipt["upload_sha256"],sha256(b"MOCK-IMAGE").hexdigest())

    def test_wrong_or_missing_response_fields_fail_closed(self):
        for fields in ({"chat":{"id":-2}},{"chat":None},{"photo":None},{"photo":[]},
                       {"photo":[{}]},{"photo":"invalid"},{"caption":None},{"caption":"wrong"},
                       {"message_id":42},{"message_id":None}):
            with self.subTest(fields=fields):
                ok,marked,card,n,sleep,state=self.call([self.response(**fields)])
                self.assertFalse(ok or marked)
                self.assertNotIn("image_settlement_version",card)
                self.assertNotIn("settlement_text",card)
                self.assertNotIn("typed_receipt",state)
                self.assertEqual((n,sleep),(1,0))

    def test_caption_and_text_ack_never_mark_image(self):
        for method,fields in (("caption",{"caption":"exact settlement"}),
                              ("text",{"text":"exact settlement","photo":None})):
            with self.subTest(method=method):
                ok,marked,card,n,sleep,state=self.call([self.response(**fields)],method=method)
                self.assertTrue(ok and marked)
                self.assertEqual(card["settlement_transport_receipt_v1"]["method"],method)
                for key in ("image_settlement_version","ladder_rung_version",
                            "card_design_version","card_time_version"):
                    self.assertNotIn(key,card)

    def test_noop_is_not_a_receipt(self):
        ok,marked,card,n,sleep,state=self.call([
            SimpleNamespace(status_code=400,text="Bad Request: message is not modified")])
        self.assertTrue(ok)
        self.assertFalse(marked)
        self.assertNotIn("image_settlement_version",card)
        self.assertNotIn("typed_receipt",state)
        self.assertTrue(state["unchanged"])
        self.assertEqual((n,sleep),(1,0))

    def test_existing_retry_policy_and_invalid_final_ack(self):
        limited=SimpleNamespace(status_code=429,text="rate limited",json=lambda:{"parameters":{"retry_after":1}})
        for final,expected in ((self.response(),True),(self.response(chat={"id":-2}),False)):
            ok,marked,card,n,sleep,state=self.call([limited,final])
            self.assertEqual(ok,expected)
            self.assertEqual(marked,expected)
            self.assertEqual((n,sleep),(2,1))
        gateway=SimpleNamespace(status_code=502,text="Bad Gateway")
        ok,marked,card,n,sleep,state=self.call([gateway,gateway,gateway])
        self.assertFalse(ok or marked)
        self.assertEqual((n,sleep),(3,2))
        self.assertTrue(state["gateway_unavailable"])
