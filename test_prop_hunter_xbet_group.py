import os
from unittest.mock import patch
import prop_hunter_22bet_all as A
from prop_hunter_combo_prices import captured_22bet_quote


def _row(book):
    return {"source": f"{book}_linefeed", "bookmaker": book, "odds_observed": True, "source_event_id": "1",
            "observed_at": "2026-12-21T15:00:00+00:00", "raw": {"player_id": 7}}


def test_group_rows_relabelled_and_receipt_accepted():
    with patch.dict(os.environ, {"PH_22BET_ALL_ENABLED": "1"}), \
         patch.object(A, "fetch_22bet_all", return_value=[{"bookmaker": "22bet", "source": "22bet_linefeed"}]) as f:
        rows = A.fetch_group_all("megapari")
    assert f.call_args.kwargs["host"].startswith("https://megapari.com/")
    assert rows == [{"bookmaker": "megapari", "source": "megapari_linefeed"}]
    for b in ("22bet", "megapari", "betandyou"):
        assert captured_22bet_quote(_row(b), direct_payload=True)
    assert captured_22bet_quote(dict(_row("megapari"), source="22bet_linefeed"), direct_payload=True) is None
    assert captured_22bet_quote(_row("bovada"), direct_payload=True) is None
