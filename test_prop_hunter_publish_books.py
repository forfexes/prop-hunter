import os
from unittest.mock import patch
import prop_hunter_source_orchestrator as O


def _row(book):
    return dict(bookmaker=book, sport="NBA", player_name="A", market="points", direction="over", line=20.5, odds_decimal=1.9, source=book + "_x")


def test_only_publish_books_survive():
    rows = [_row("bovada"), _row("22bet"), _row("1xbet"), _row("draftkings")]
    jobs = [("fake_nba", lambda: rows)]
    with patch.dict(os.environ, {"PH_PUBLISH_BOOKS": "22bet,1xbet"}), \
         patch.object(O, "_direct_jobs", return_value=jobs), \
         patch.object(O, "_call", side_effect=lambda s, f, a: (f(), {"status": "active", "item_key": s, "payload": {}})), \
         patch.object(O, "safe_json_write") as w, patch.object(O, "_upsert_chunks"), patch.object(O, "persist_registry"), \
         patch.object(O, "_snapshot_rows_for_db", return_value=[]):
        out = O.collect("NBA", mode="fast")
    assert {r["bookmaker"] for r in out} == {"22bet", "1xbet"}


def test_main_line_only_drops_low_alt_lines():
    def r(d, odds, line, player="A"):
        return dict(bookmaker="22bet", event_id="1", player_name=player, market="points", direction=d, line=line, odds_decimal=odds)
    rows = [r("over", 1.9, 25.5), r("under", 1.9, 25.5),      # main line
            r("over", 1.1, 15.5), r("under", 6.0, 15.5),      # low alt pair
            r("over", 2.75, 5.5, "B"),                         # lone long price
            r("over", 1.85, 20.5, "C")]                        # lone near-even
    kept = O._main_lines_only(rows)
    assert sorted((x["player_name"], x["line"], x["direction"]) for x in kept) == [
        ("A", 25.5, "over"), ("A", 25.5, "under"), ("C", 20.5, "over")]
