"""Offline guard diagnostics; real edit and fixture functions, no IO."""
import ast
import contextlib
import io
import os
from pathlib import Path
import re
import sys
import time
import types
import unittest
from typing import Any
from unittest.mock import Mock, patch

def scope():
    tree = ast.parse(Path(__file__).with_name("prophunter_results.py").read_text())
    wanted = {"_result_pick", "_fixture_guard_reason", "_edit_card_settlement",
              "_edit_message", "_log_image_render_failure", "_bet_markup_data"}
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in wanted]
    requests = types.SimpleNamespace(post=Mock(side_effect=AssertionError("unexpected network")))
    ns = dict(os=os, re=re, time=time, Any=Any, TG_TOKEN="synthetic", TG_CHAT="synthetic",
              _EDIT_STATE={}, requests=requests, TIMEOUT=1,
              _skip_unproven_historical_caption=lambda *a: False,
              _nfl_nhl_card_leagues=lambda *a: False,
              _original_photo_caption_only=lambda *a: False)
    exec(compile(tree, "prophunter_results.py", "exec"), ns)
    return ns

class DiagnosticTests(unittest.TestCase):
    def test_missing_game_presence_no_leaks(self):
        ns = scope()
        row = {"result_id": "secret-result", "source_game_id": "secret-top",
               "result_raw": {"source": "espn_summary", "game_id": "secret-event",
                              "raw": {"source_game_id": "secret-inner"}}}
        reason = ns["_fixture_guard_reason"]({}, row)
        self.assertEqual(reason, "no_game_id_or_result_id gid=False rid=True raw_game_id=True "
                         "raw_source_game_id=False inner_game_id=False inner_source_game_id=True "
                         "source_game_id=True source=espn_summary")
        self.assertNotIn("secret", reason)
        row["result_raw"]["source"] = "private\nlog"
        self.assertTrue(ns["_fixture_guard_reason"]({}, row).endswith("source=unknown"))

    def test_actual_producer_labels_and_unknown_or_injected_values(self):
        ns = scope()
        # Current production and retained-history producer literals in the repository.
        producers = (
            "nba_api", "nba_official_injury_report", "official_nba_final_book",
            "espn_summary", "espn_cdn_boxscore", "espn_summary_backfill",
            "espn_final_team_score", "espn_nfl_summary", "nhl_official_api",
            "nhl_official_boxscore_backfill", "nflreadpy", "nflreadpy_backfill",
            "mlb_statsapi", "mlb_statsapi_boxscore_backfill",
            "euroleague_v2_game_stats", "nba_stats_gleague", "espn_gleague_summary",
            "ahl_hockeytech_profile", "shl_statnet_playerreport",
            "sihf_game_player_csv", "sihf_game_goalie_csv",
        )
        for source in producers:
            with self.subTest(source=source):
                reason = ns["_fixture_guard_reason"]({}, {"result_id": "synthetic",
                    "result_raw": {"source": source, "source_game_id": "synthetic"}})
                self.assertTrue(reason.startswith("no_game_id_or_result_id gid=False rid=True "))
                self.assertTrue(reason.endswith("source=" + source))
        for source in ("unknown_provider", "nhl_api", "mlb_api", "wnba_api", "nflverse",
                       "hockeytech", "espn_summary\nprivate-data", "espn_summary extra"):
            with self.subTest(source=source):
                reason = ns["_fixture_guard_reason"]({}, {"result_raw": {"source": source}})
                self.assertTrue(reason.endswith("source=unknown"))

    def test_malformed_source_and_raw_safe(self):
        ns = scope()
        for raw in (None, [], {"source": [], "raw": "bad"}):
            reason = ns["_fixture_guard_reason"]({}, {"result_raw": raw})
            self.assertIn("gid=False rid=False", reason)
            self.assertIn("source=unknown", reason)

    def edit(self, message, linked, *, image=True, preempt=False):
        ns = scope()
        if preempt:
            ns["_EDIT_STATE"]["gateway_unavailable"] = True
        render = Mock(return_value=None)
        module = types.SimpleNamespace(settled_image=render)
        card = {"message_id": message, "chat_id": "private-chat-id", "media_type": "photo",
                "image_pick": {"type": "betbuilder"} if image else None}
        captured = io.StringIO()
        with patch.dict(sys.modules, {"prop_hunter_image_cards": module}), contextlib.redirect_stdout(captured):
            result = ns["_edit_card_settlement"](card, "test", linked, set())
        self.assertIs(result, False)
        ns["requests"].post.assert_not_called()
        return captured.getvalue(), render.call_count

    def test_real_failed_render_pointer(self):
        out, count = self.edit(3476, {"combo_id": "a123456789abcdef", "result": "loss"})
        self.assertEqual(count, 1)
        self.assertIn("Telegram image settlement render failed; retry next run", out)
        self.assertIn("SETTLEMENT_IMAGE_RENDER_FAILED message_id=3476 ticket_ref=a123456789 result=loss", out)
        self.assertNotIn("private-chat-id", out)
        self.assertEqual(out.count("SETTLEMENT_IMAGE_RENDER_FAILED"), 1)

    def test_private_identifier_hash_and_result_enum(self):
        from hashlib import sha256
        key = "private dedup\nuser"
        out, count = self.edit("345", {"dedup_key": key, "result": "private-result"})
        self.assertEqual(count, 1)
        self.assertIn("ticket_ref=" + sha256(key.encode()).hexdigest()[:10] + " result=unknown", out)
        self.assertNotIn(key, out)
        self.assertNotIn("private-result", out)

    def test_invalid_pointer_and_missing_link(self):
        out, count = self.edit("invalid-chat\nsecret", None)
        self.assertEqual(count, 1)
        self.assertIn("message_id=unknown ticket_ref=unknown result=unknown", out)
        self.assertNotIn("secret", out)

    def test_successful_original_ack_no_diagnostic(self):
        ns = scope()
        response = types.SimpleNamespace(status_code=200, json=lambda: {
            "ok": True, "result": {"chat": {"id": "-123"}, "message_id": 3476,
                "caption": "@prophunter", "photo": [{"file_id": "synthetic"}]}})
        ns["requests"].post = Mock(return_value=response)
        render = Mock(return_value=b"offline fake image bytes")
        captured = io.StringIO()
        with patch.dict(sys.modules, {"prop_hunter_image_cards": types.SimpleNamespace(settled_image=render)}), contextlib.redirect_stdout(captured), patch.dict(os.environ, {"PH_OWNER_PIXEL_QA": "0", "PH_TELEGRAM_EDIT_DELAY": "0"}):
            result = ns["_edit_card_settlement"]({"message_id": 3476, "chat_id": "-123",
                "media_type": "photo", "image_pick": {"type": "betbuilder"}},
                "test", {"result": "loss"}, set())
        self.assertIs(result, True)
        self.assertEqual(render.call_count, 1)
        self.assertEqual(ns["requests"].post.call_count, 1)
        self.assertNotIn("SETTLEMENT_IMAGE_RENDER_FAILED", captured.getvalue())

    def test_preempted_edit_no_diagnostic_or_attempt(self):
        out, count = self.edit(3476, {"result": "loss"}, preempt=True)
        self.assertEqual(count, 0)
        self.assertNotIn("SETTLEMENT_IMAGE_RENDER_FAILED", out)

def reporter_scope():
    """Use the real reporter loop and transport, replacing only external services."""
    from datetime import datetime, timedelta, timezone
    ns = scope()
    tree = ast.parse(Path(__file__).with_name("prophunter_results.py").read_text())
    wanted = {"main", "_record_settlement_transport", "_card_visual_with_history", "_card_pick"}
    tree.body = [node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name in wanted]
    ns.update(datetime=datetime, timedelta=timedelta, timezone=timezone,
              LOOKBACK_DAYS=365, SUPABASE_URL="", SUPABASE_KEY="", FALLBACK_SUMMARY=False,
              time=types.SimpleNamespace(sleep=Mock()),
              _fetch_results=lambda: [], _index_results=lambda *a, **k: ({}, {}),
              _reset_premature_result=lambda *a: False, _match_result=lambda *a: None,
              _approved_caption_targets=set, _approved_formula_image_targets=set,
              _caption_target_pair=lambda card: (str(card["chat_id"]), str(card["message_id"])),
              _card_visual_text=lambda *a, **k: "verified synthetic settlement",
              _recent_owner_visual_window=lambda *a, **k: False,
              _image_upgrade_due=lambda *a: False, build_performance_summary=lambda *a: None,
              _original_photo_caption_only=lambda image: image.get("test_mode") == "caption")
    exec(compile(tree, "prophunter_results.py", "exec"), ns)
    return ns


class SnapshotCommitTests(unittest.TestCase):
    def test_actual_reporter_preserves_unacknowledged_snapshot_during_unrelated_save(self):
        self.run_reporter_case(mutate=False)

    def test_staged_visual_does_not_alias_archived_nested_data(self):
        self.run_reporter_case(mutate=True)

    def run_reporter_case(self, *, mutate):
        from copy import deepcopy
        from datetime import datetime, timezone
        import json
        ns = reporter_scope()
        modes = ["render_none", "render_exception", "wrong_ack", "noop",
                 "caption", "text", "exact_ack", "skipped"]
        picks, cards = [], []
        for i, mode in enumerate(modes, 1):
            key = "synthetic-%s" % mode
            picks.append({"dedup_key": key, "result": "win", "actual_value": 12,
                          "profit": 0.7, "leg_details": [{"verified": {"value": 12}}]})
            cards.append({"message_id": i, "chat_id": "-123", "pick_keys": [key],
                          "media_type": "text" if mode == "text" else "photo",
                          "image_pick": {"type": "single", "test_mode": mode, "result": "pending",
                                         "features": {"nested": {"old": True}},
                                         "leg_details": [{"original": True}]},
                          "settlement_text": "last acknowledged",
                          "image_settlement_version": 1,
                          "settlement_transport_receipt_v1": {"method": "image", "message_id": str(i),
                                                               "chat_id": "-123", "upload_sha256": "old"}})
        history = [{"date": datetime.now(timezone.utc).date().isoformat(),
                    "picks": picks, "cards": cards}]
        originals, original_picks = deepcopy(cards), deepcopy(picks)
        saves = []
        ns["_load_history"] = lambda: history
        ns["_save_history"] = lambda data: saves.append(deepcopy(data))

        def render(image, text):
            # Simulate an adversarial nested renderer mutation as well as ordinary
            # no-image and exception paths; it must not corrupt the old snapshot.
            if mutate:
                image["features"]["nested"]["rendered"] = True
                image["leg_details"][0]["verified"]["renderer_mutation"] = True
            if image["test_mode"] == "render_exception":
                raise ValueError("synthetic renderer failed")
            return None if image["test_mode"] == "render_none" else b"fake image bytes"

        def post(url, **kw):
            payload = kw.get("json") or kw["data"]
            mid = int(payload["message_id"])
            mode = modes[mid - 1]
            if mode == "noop":
                return types.SimpleNamespace(status_code=400, text="message is not modified")
            method = url.rsplit("/", 1)[1]
            result = {"message_id": 999 if mode == "wrong_ack" else mid,
                      "chat": {"id": "-123"}}
            if method == "editMessageText":
                result["text"] = payload["text"]
            else:
                result["caption"] = (payload["caption"] if method == "editMessageCaption"
                                     else json.loads(payload["media"])["caption"])
                result["photo"] = [{"file_id": "synthetic"}]
            return types.SimpleNamespace(status_code=200, json=lambda: {"ok": True, "result": result})

        ns["requests"].post = Mock(side_effect=post)
        real_edit = ns["_edit_card_settlement"]
        def edit(card, *args):
            if card["message_id"] == len(modes):
                return None
            return real_edit(card, *args)
        ns["_edit_card_settlement"] = edit
        modules = {
            "prop_hunter_image_cards": types.SimpleNamespace(settled_image=render),
            "prop_hunter_quote_incidents": types.SimpleNamespace(invalidate=lambda *a: False),
            "prop_hunter_combo_prices": types.SimpleNamespace(invalidate_unpriced_combo=lambda *a: False),
        }
        env = {"RUNNER_TEMP": "", "PH_CARD_VISUAL_MIGRATIONS": "0", "PH_CARD_TEXT_UPGRADE": "0",
               "PH_OWNER_PIXEL_QA": "0", "PH_TELEGRAM_EDIT_429_RETRIES": "1",
               "PH_TELEGRAM_EDIT_DELAY": "0", "PH_IMAGE_MIGRATION_LIMIT": "0"}
        with patch.dict(sys.modules, modules), patch.dict(os.environ, env), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(ns["main"](), 0)
        self.assertEqual(len(saves), 1)  # exact image/caption/text ACK forces save
        self.assertEqual(picks, original_picks)  # staged nested edits cannot leak into history
        for i in (0, 1, 2, 3, 7):
            self.assertEqual(cards[i], originals[i], modes[i])
            self.assertEqual(saves[0][0]["cards"][i], originals[i], modes[i])
        for i, method in ((4, "caption"), (5, "text")):
            self.assertEqual(cards[i]["image_pick"], originals[i]["image_pick"], method)
            self.assertEqual(cards[i]["image_settlement_version"], 1)
            self.assertEqual(cards[i]["settlement_transport_receipt_v1"]["method"], method)
        self.assertEqual(cards[6]["image_pick"]["result"], "win")
        self.assertEqual(cards[6]["image_pick"]["features"]["nested"].get("rendered", False), mutate)
        self.assertEqual(cards[6]["settlement_transport_receipt_v1"]["method"], "image")
        self.assertNotEqual(cards[6]["settlement_transport_receipt_v1"]["upload_sha256"], "old")
        self.assertEqual(saves[0][0]["cards"], cards)
        # No additional calls for render failure, local exception, or skipped card.
        self.assertEqual(ns["requests"].post.call_count, 5)


if __name__ == "__main__":
    unittest.main()
