import ast
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
import re
import unittest
from types import SimpleNamespace as NS
from typing import Any, Optional, Tuple
from unittest.mock import patch


class FormulaCaptionTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(Path(__file__).with_name("prophunter_results.py").read_text())
        names = {"_nba_formula_photo", "_nba_formula_caption", "_edit_message",
                 "_norm", "_to_float", "_result_status", "_result_pick", "_commence_dt",
                 "_line_of_pick", "_side_of_pick", "_signature", "_result_context",
                 "_fixture_compatible", "_match_result", "_grade_from_actual", "_status_icon"}
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        self.requests = []
        self.env = dict(Any=Any, Optional=Optional, Tuple=Tuple, datetime=datetime, timezone=timezone,
                        re=re, CLOSED={"win", "won", "loss", "lost", "push", "void"}, TG_TOKEN="test", TG_CHAT="",
                        TIMEOUT=2, _EDIT_STATE={}, os=NS(getenv=lambda k, d: "0" if "DELAY" in k else d),
                        requests=NS(post=self.record))
        exec(compile(ast.Module(body=functions,type_ignores=[]),"settle","exec"),self.env)
        originals = [dict(player=p, sport="NBA", market="Points", point=20.5, direction="over",
                          commence_time="2026-10-01T00:00:00Z", game="Away @ Home") for p in ("A","B")]
        settlements = [dict(p, actual_value=22, result="win") for p in originals]
        self.official = {p["player"]: dict(p, pick_raw=dict(p),
                          result_raw=dict(source="espn_summary", game_id="fixture")) for p in settlements}
        self.linked = dict(type="betbuilder", combo_id="c", result="win", calculated_display_quote=2.5,
                           settlement_legs=settlements)
        self.card = dict(media_type="photo", message_id=2, chat_id="-3", combo_ids=["c"], original_caption="@prophunter",
                         image_pick=dict(leg_details=originals))

    def record(self, url, **kwargs):
        self.requests.append((url, kwargs))
        return NS(status_code=200, json=lambda: dict(ok=True, result=dict(message_id=2, chat={"id": -3}, photo=[{}], caption=kwargs["json"]["caption"])))

    def caption(self):
        # Exercise the real matcher. A reused key with incompatible fixture
        # data is still rejected by the production lookup and caption gate.
        by_signature = {}
        for row in self.official.values():
            raw = row["pick_raw"]
            day, event = self.env["_result_context"](raw)
            by_signature[(self.env["_signature"](raw), day, event)] = row
        return self.env["_nba_formula_caption"](self.card,self.linked,{("combo","c")},{},by_signature)

    def test_caption_route_preserves_photo(self):
        self.assertTrue(self.env["_nba_formula_photo"](self.card,self.linked))
        caption = self.caption()
        self.assertIn("Ist: 22", caption)
        self.assertTrue(self.env["_edit_message"](2,caption,"-3",force_original_caption=True))
        self.assertEqual(len(self.requests), 1)
        self.assertTrue(self.requests[0][0].endswith("/editMessageCaption"))
        self.assertNotIn("files",self.requests[0][1])

    def test_one_missing_official_leg_blocks_entire_edit(self):
        del self.official["B"]
        self.assertIsNone(self.caption())
        self.assertEqual(self.requests, [])

    def test_requires_exact_original_link_and_fixture(self):
        self.card["combo_ids"]=["other"]
        self.assertIsNone(self.caption())
        self.card["combo_ids"]="c"
        self.assertIsNone(self.caption())
        self.card["combo_ids"]=["c"]
        self.official["B"]["pick_raw"]["game"]="Other @ Home"
        self.assertIsNone(self.caption())

    def test_no_chat_default(self):
        del self.card["chat_id"]
        self.assertIsNone(self.caption())

    def test_real_replay_caption_follows_primary_path(self):
        tree = ast.parse(Path(__file__).with_name("prophunter_results.py").read_text())
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            calls = {n.func.id: n.lineno for n in ast.walk(node)
                     if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
            if {"_nba_formula_caption", "_card_visual_with_history", "_edit_card_settlement"} <= calls.keys():
                self.assertGreater(calls["_nba_formula_caption"], calls["_card_visual_with_history"])
                self.assertGreater(calls["_nba_formula_caption"], calls["_edit_card_settlement"])
                return
        self.fail("Replay did not invoke the guarded caption path")

    def test_telegram_ack_must_identify_original_chat_photo(self):
        self.env["requests"] = NS(post=lambda *args, **kwargs: NS(
            status_code=200, json=lambda: dict(ok=True, result=dict(message_id=2, chat={"id": -4}))))
        self.assertFalse(self.env["_edit_message"](2,self.caption(),"-3",force_original_caption=True))

    def test_unknown_or_custom_original_caption_stays_untouched(self):
        self.card["original_caption"] = "A caption to preserve"
        self.assertIsNone(self.caption())
        del self.card["original_caption"]
        self.assertIsNone(self.caption())

    def test_utf16_budget(self):
        # Keep a valid normalized player and stat signature while exceeding
        # Telegram's UTF-16 caption limit with non-BMP display characters.
        self.card["image_pick"]["leg_details"][0]["player"] = "A" + "🏀" * 550
        self.assertIsNone(self.caption())

    def test_telegram_ack_caption_must_match(self):
        self.env["requests"] = NS(post=lambda *args, **kwargs: NS(
            status_code=200, json=lambda: dict(ok=True, result=dict(
                message_id=2, chat={"id": -3}, photo=[{}], caption="Different"))))
        self.assertFalse(self.env["_edit_message"](2,self.caption(),"-3",force_original_caption=True))

    def test_identical_caption_http_400_is_not_a_confirmed_receipt(self):
        self.env["requests"] = NS(post=lambda *args, **kwargs: NS(
            status_code=400, text="Bad Request: message is not modified"))
        self.assertFalse(self.env["_edit_message"](2,self.caption(),"-3",force_original_caption=True))
        self.assertEqual(self.env["_EDIT_STATE"]["reason"], "telegram_caption_ack_unverified")
        self.assertFalse(self.env["_EDIT_STATE"]["unchanged"])

    def test_official_kickoff_must_match_even_inside_matcher_tolerance(self):
        self.official["B"]["pick_raw"]["commence_time"] = "2026-10-01T00:15:00Z"
        self.assertIsNone(self.caption())

    def test_missing_or_conflicting_direction_fails_closed(self):
        orig = self.card["image_pick"]["leg_details"][0]
        del orig["direction"]
        self.assertIsNone(self.caption())
        orig.update(direction="over", side="under")
        self.assertIsNone(self.caption())

    def test_duplicate_leg_and_nonfinite_line_rejected(self):
        originals = self.card["image_pick"]["leg_details"]
        original_b = originals[1]
        originals[1] = dict(originals[0])
        self.linked["settlement_legs"][1] = dict(self.linked["settlement_legs"][0])
        self.assertIsNone(self.caption())
        originals[1] = original_b
        originals[0]["point"] = float("inf")
        self.assertIsNone(self.caption())

    def test_grade_and_parent_outcome_must_match_actuals(self):
        self.official["B"]["actual_value"] = 10
        self.linked["settlement_legs"][1]["actual_value"] = 10
        self.assertIsNone(self.caption())
        self.official["B"]["result"] = "loss"
        self.linked["settlement_legs"][1]["result"] = "loss"
        self.assertIsNone(self.caption())  # stale parent win
        self.linked["result"] = "loss"
        self.assertIn("🏁 Auswertung: ❌", self.caption())

    def test_missing_formula_and_wrong_quote_are_not_recovered(self):
        image = self.card["image_pick"]
        image["calculated_display_quote"] = 2.6
        self.assertIsNone(self.caption())
        del self.linked["calculated_display_quote"]
        self.assertIsNone(self.caption())

    def test_formula_caption_requires_explicit_chat_even_if_default_exists(self):
        self.env["TG_CHAT"] = "-3"
        self.assertFalse(self.env["_edit_message"](2,self.caption(),force_original_caption=True))
        self.assertFalse(self.requests)

    def test_unexplained_void_cannot_be_rendered_as_a_numeric_result(self):
        self.official["B"]["result"] = "void"
        self.linked["settlement_legs"][1]["result"] = "void"
        self.assertIsNone(self.caption())

    def test_archive_inventory_is_read_only_and_does_not_claim_live_proof(self):
        from prop_hunter_formula_caption_archive_audit import archive_audit
        unknown = deepcopy(self.card)
        unknown.pop("original_caption")
        unknown["message_id"] = 3
        history = [{"date":"2026-10-01", "picks":[], "kombis":[self.linked],
                    "cards":[self.card, unknown]}]
        before = deepcopy(history)
        with patch("prop_hunter_formula_caption_archive_audit._card_visual_text", return_value="settled"):
            result = archive_audit(history)
        self.assertEqual(history, before)
        self.assertEqual(result["counts"]["strict_nba_formula_photos"], 2)
        self.assertEqual(result["counts"]["archive_prerequisites_only"], 1)
        self.assertEqual(result["blocked"]["missing_exact_archived_handle_caption"], 1)
        self.assertFalse(result["official_results_and_live_caption_verified"])
