import ast
from datetime import datetime, timezone
from pathlib import Path
import re
import unittest
from types import SimpleNamespace as NS


class FormulaCaptionTests(unittest.TestCase):
    def setUp(self):
        tree = ast.parse(Path(__file__).with_name("prophunter_results.py").read_text())
        names = {"_nba_formula_photo", "_nba_formula_caption", "_edit_message"}
        functions = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in names]
        self.requests = []
        self.env = dict(Any=object, re=re, CLOSED={"win", "loss"}, TG_TOKEN="test", TG_CHAT="",
                        TIMEOUT=2, _EDIT_STATE={}, os=NS(getenv=lambda k, d: "0" if "DELAY" in k else d),
                        requests=NS(post=self.record), _status_icon=lambda s: {"win":"✅","loss":"❌"}.get(s),
                        _norm=lambda s: str(s or "").lower().replace("_"," "),
                        _commence_dt=lambda x: x.get("commence_time"),
                        _signature=lambda x: (x["player"], x["market"], x["point"], x["direction"]),
                        _to_float=lambda x: float(x) if x is not None else None,
                        _result_status=lambda x: x["result"], _result_pick=lambda x: x["pick_raw"],
                        _match_result=lambda x, *args: self.official.get(x["player"]))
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
        return self.env["_nba_formula_caption"](self.card,self.linked,{("combo","c")},{},{})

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
        self.card["image_pick"]["leg_details"][0]["market"] = "🏀" * 550
        self.linked["settlement_legs"][0]["market"] = "🏀" * 550
        self.official["A"]["pick_raw"]["market"] = "🏀" * 550
        self.assertIsNone(self.caption())

    def test_telegram_ack_caption_must_match(self):
        self.env["requests"] = NS(post=lambda *args, **kwargs: NS(
            status_code=200, json=lambda: dict(ok=True, result=dict(
                message_id=2, chat={"id": -3}, photo=[{}], caption="Different"))))
        self.assertFalse(self.env["_edit_message"](2,self.caption(),"-3",force_original_caption=True))
