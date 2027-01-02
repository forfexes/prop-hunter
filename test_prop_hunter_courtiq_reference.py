import unittest
from prop_hunter_courtiq_reference import parse_row, parse_rows

BASE = "Example Player AAA @ BBB · 1 Jan 2027, 02:00 Over 18.5 PRA Posted 31 Dec 2026, 13:04 "

class CourtIQReferenceTests(unittest.TestCase):
    def test_valid_and_no_prices(self):
        row = parse_row(BASE + "19 Final stat Win")
        self.assertEqual(row["actual"], 19)
        self.assertTrue(row["reference_only"])
        self.assertIsNone(row["bookmaker_odds"])
        self.assertIsNone(row["native_game_id"])
        self.assertEqual(row["start_utc"], "2027-01-01T02:00:00+00:00")
    def test_void_not_zero(self):
        self.assertIsNone(parse_row(BASE + "— Final stat Void")["actual"])
        with self.assertRaises(ValueError):
            parse_row(BASE + "0 Final stat Void")
    def test_conflict_and_missing(self):
        for tail in ("19 Final stat Loss", "— Final stat Win", "Pending"):
            with self.assertRaises(ValueError):
                parse_row(BASE + tail)
    def test_dedup_and_conflict(self):
        row = BASE + "19 Final stat Win"
        self.assertEqual(len(parse_rows([row, row])[0]), 1)
        result, rejected = parse_rows([row, BASE + "20 Final stat Win", row])
        self.assertEqual(result, [])
        self.assertEqual(rejected[0]["reason"], "conflicting_display_key")
    def test_distinct_stat_and_game_time(self):
        row = BASE + "19 Final stat Win"
        rows, _ = parse_rows([row, row.replace("PRA", "PTS"), row.replace("02:00", "03:00")])
        self.assertEqual(len(rows), 3)
    def test_publish_after_start(self):
        with self.assertRaises(ValueError):
            parse_row(BASE.replace("31 Dec 2026, 13:04", "1 Jan 2027, 03:00") + "19 Final stat Win")

if __name__ == "__main__":
    unittest.main()
