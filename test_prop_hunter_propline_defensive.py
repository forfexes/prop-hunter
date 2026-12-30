import unittest
import copy

import prop_hunter_propline as adapter
from test_prop_hunter_propline_upstream import payload


class DefensiveTest(unittest.TestCase):
    def check_blocked(self, level, key, value):
        data = payload()
        event = data[0]
        book = event["bookmakers"][0]
        market = book["markets"][0]
        outcome = market["outcomes"][0]
        {"event":event,"book":book,"market":market,"outcome":outcome}[level][key] = value
        self.assertEqual(adapter.parse_payload(data, "NBA"), [], (level,key,value))

    def test_non_single_dfs_book_keys(self):
        for key in ("prizepicks", "sleeper", "dabble", "parlayplay", "pick6", "underdog"):
            with self.subTest(book=key):
                self.check_blocked("book","key",key)

    def test_explicit_invalid_source_flags(self):
        for level, field, values in (
            ("event", "live", (True, 0, 1, None, "false", {})),
            ("event", "completed", (True, 0, None, "false")),
            ("event", "is_outright", (True, 0, None, "false")),
            ("book", "pregame_only", (True, 0, None, "false")),
            ("market", "period", ("q1", "h1", "", 0, False)),
            ("market", "suspended_at", ("2026-12-30T12:00:00Z", "", False, 0)),
            ("outcome", "dfs_odds_type", ("standard", "goblin", "demon", "promo", "", False)),
            ("outcome", "payout_multiplier", (1.0, .8, False, "", {})),
            ("outcome", "decided", ("won", "lost", False, "", {})),
        ):
            for value in values:
                with self.subTest(field=field, value=value):
                    self.check_blocked(level,field,value)

    def test_explicit_stale_or_invalid_clock(self):
        for value in ("2026-12-30T11:59:59Z", "2026-12-30T12:00:01Z", "not-a-time",
                      "2026-12-30T12:00:00", None, 0):
            self.check_blocked("outcome","last_seen_at",value)
        for value in ("not-a-time", "2026-12-30T12:00:00", None, False):
            self.check_blocked("market","last_update",value)

    def test_exact_offsets_normal_legacy_parity(self):
        data = payload()
        event = data[0]
        book = event["bookmakers"][0]
        market = book["markets"][0]
        outcome = market["outcomes"][0]
        outcome["last_seen_at"] = "2026-12-30T13:00:00+01:00"
        event["completed"] = False
        book["pregame_only"] = False
        parsed, = adapter.parse_payload(data, "NBA")
        self.assertEqual(parsed["odds_decimal"],1.9091)
        self.assertEqual(parsed["line"],5.5)
        for obj,fields in ((event,("completed","live")),(book,("pregame_only",)),
                           (market,("period","suspended_at","last_update")),
                           (outcome,("dfs_odds_type","last_seen_at"))):
            for field in fields:
                obj.pop(field,None)
        legacy, = adapter.parse_payload(data,"NBA")
        legacy["raw"].pop("propline_upstream_v1")
        parsed["raw"].pop("propline_upstream_v1")
        self.assertEqual(legacy,parsed)

    def test_does_not_drop_valid_sibling(self):
        data=payload()
        outcomes=data[0]["bookmakers"][0]["markets"][0]["outcomes"]
        invalid=copy.deepcopy(outcomes[0]);invalid["dfs_odds_type"]="standard"
        outcomes.append(invalid)
        self.assertEqual(len(adapter.parse_payload(data,"NBA")),1)

if __name__ == '__main__':
    unittest.main()
