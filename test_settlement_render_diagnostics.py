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

if __name__ == "__main__":
    unittest.main()
