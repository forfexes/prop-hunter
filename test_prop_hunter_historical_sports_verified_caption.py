"""Run the exact card settlement entrypoint with no Telegram network."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import prophunter_results as R


class HistoricalSportsVerifiedCaption(unittest.TestCase):
    def attempt(self, league="NFL", known=True, current="win", previous=None, text=None, media=False, bad=False, targets=(("-1","41"),), wrong_chat=False, unchanged=False):
        pending = "Original\n🏁 Auswertung: ⏳ offen\n@prophunter"
        new = "Original\n   ✅ Rebounds · Ergebnis 7 · +0.50u\n🏁 Auswertung: 1✅ 0❌ · +0.50u\n@prophunter"
        caption = text if text is not None else new
        photo = {"source_sport":league,"type":"ladder" if league=="NBA" else "single"}
        if media: photo["_owner_layered_original_v1"] = True
        record = {"message_id":41,"chat_id":"-1","media_type":"photo","image_pick":photo,
                  "text":pending,"settlement_text":previous}
        pick = {"dedup_key":"exact","result":current,"type":"single"}
        keys = {("pick","exact")} if known else set()
        reply = SimpleNamespace(status_code=400 if unchanged else 200, text="message is not modified" if unchanged else "", json=lambda:{"ok":True,"result":{
            "message_id":42 if bad else 41,"photo":[{"file_id":"mock"}],
            "chat":{"id":-2 if wrong_chat else -1}, "caption":"@prophunter" if media else caption}})
        with patch.dict(os.environ,{"PH_MASTER_CARDS":"1","PH_MASTER_SETTLE_IMAGE":"1",
              "PH_OWNER_PIXEL_QA":"1","PH_TELEGRAM_EDIT_DELAY":"0"}), \
            patch.object(R,"TG_TOKEN","OFFLINE"), patch.dict(R._EDIT_STATE,{},clear=True), \
            patch.object(R.requests,"post",return_value=reply) as post, \
            patch("prop_hunter_image_cards.settled_image",return_value=b"dummy offline PNG") as render, \
            patch("prop_hunter_owner_pixel_qa.owner_pixel_provenance",return_value=(True,"mock")):
            result = R._edit_card_settlement(record,caption,pick,keys,set(targets))
            self.last_record = record
            self.typed_receipt = R._EDIT_STATE.get("typed_receipt")
            if result:
                R._record_settlement_transport(record, caption, self.typed_receipt, rung_version=3)
            return result,post,render

    def test_new_verified_nfl_and_nhl_go_to_same_caption(self):
        for league in ("NFL","NHL"):
            with self.subTest(league=league):
                ok,post,render = self.attempt(league=league)
                self.assertTrue(ok)
                self.assertTrue(post.call_args.args[0].endswith("/editMessageCaption"))
                self.assertEqual(post.call_args.kwargs["json"]["message_id"],41)
                self.assertNotIn("files", post.call_args.kwargs)
                render.assert_not_called()

    def test_pending_unverified_and_already_acknowledged_do_not_edit(self):
        previous = "Old look\n🏁 Auswertung: 1✅ 0❌ · +0.50u\n@prophunter"
        for args in ({"current":"pending"},{"known":False},{"previous":previous},
                     {"text":"New look, no result\n🏁 Auswertung: ⏳ offen"}):
            with self.subTest(args=args):
                ok,post,render = self.attempt(**args)
                self.assertIsNone(ok)
                post.assert_not_called()
                render.assert_not_called()

    def test_corrected_verified_actual_is_not_mistaken_for_visual_only(self):
        previous = "Old look\n✅ Rebounds · Ergebnis 6 · +0.50u\n🏁 Auswertung: 1✅ 0❌ · +0.50u"
        ok,post,render=self.attempt(previous=previous)
        self.assertTrue(ok)
        post.assert_called_once()
        render.assert_not_called()

    def test_nba_ladder_media_route_unchanged(self):
        ok,post,render = self.attempt(league="NBA",known=False,media=True)
        self.assertTrue(ok)
        self.assertTrue(post.call_args.args[0].endswith("/editMessageMedia"))
        render.assert_called_once()

    def test_default_off_and_chat_id_must_match(self):
        for targets in ((), (("-2","41"),), (("-1","42"),)):
            with self.subTest(targets=targets):
                ok,post,render = self.attempt(targets=targets)
                self.assertIsNone(ok)
                post.assert_not_called()
                render.assert_not_called()

    def test_allowlist_bounds_and_rejects_bad_tokens(self):
        for env in ("", "-1:41,all", ",".join(f"-1:{i}" for i in range(40,46))):
            with self.subTest(env=env), patch.dict(os.environ,{"PH_NFL_NHL_CAPTION_TARGETS":env}):
                self.assertEqual(R._approved_caption_targets(),set())
        with patch.dict(os.environ,{"PH_NFL_NHL_CAPTION_TARGETS":"-1:41,-3:7,-1:41"}):
            self.assertEqual(R._approved_caption_targets(),{("-1","41"),("-3","7")})

    def test_bad_ack_remains_unconfirmed(self):
        ok,post,render = self.attempt(bad=True)
        self.assertFalse(ok)
        post.assert_called_once()
        render.assert_not_called()


    def test_caption_does_not_mark_image_or_rung_settled(self):
        self.assertTrue(self.attempt()[0])
        self.assertEqual(self.last_record["settlement_transport_receipt_v1"], {"method": "caption"})
        self.assertNotIn("image_settlement_version", self.last_record)
        self.assertNotIn("ladder_rung_version", self.last_record)

    def test_real_media_ack_marks_upload_but_not_visual_verification(self):
        self.assertTrue(self.attempt(league="NBA", media=True)[0])
        self.assertEqual(self.typed_receipt["method"], "image")
        self.assertEqual(len(self.typed_receipt["upload_sha256"]), 64)
        self.assertEqual(self.last_record["image_settlement_version"], 1)
        self.assertNotIn("visible_image_verified", self.last_record)

    def test_wrong_chat_and_noop_do_not_record_any_receipt(self):
        self.assertFalse(self.attempt(wrong_chat=True)[0])
        self.assertIsNone(self.typed_receipt)
        self.attempt(unchanged=True)
        self.assertIsNone(self.typed_receipt)
        self.assertNotIn("settlement_transport_receipt_v1", self.last_record)
