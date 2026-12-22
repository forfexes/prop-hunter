"""Offline behavioral regression for complete, capped, and stable paginated reads."""
from types import SimpleNamespace
from unittest.mock import patch
import os
import prop_hunter_shared_utils as u


class FakeQuery:
    def __init__(self, dataset, calls):
        self.dataset = list(dataset)
        self.calls = calls
        self.selected = None
        self.ordering = []
        self.bounds = None

    def select(self, columns):
        self.selected = columns
        return self

    def eq(self, key, value):
        self.dataset = [r for r in self.dataset if r[key] == value]
        return self

    def order(self, key, desc=False):
        self.ordering.append((key, desc))
        return self

    def range(self, start, end):
        self.bounds = (start, end)
        return self

    def execute(self):
        assert self.selected == "*"
        assert self.ordering == [("id", True)]
        assert self.bounds is not None
        start, end = self.bounds
        assert end >= start and end - start + 1 <= 1000
        self.calls.append(self.bounds)
        for key, desc in reversed(self.ordering):
            self.dataset.sort(key=lambda row: row[key], reverse=desc)
        return SimpleNamespace(data=[dict(r) for r in self.dataset[start:end+1]])


def test_pagination_contract():
    # Scrambled input ensures the descending sort has a real observable effect.
    data = [{"id": n, "league": "NBA" if n % 2 == 0 else "NHL"}
            for n in range(1, 5011)]
    data = data[::2] + data[1::2][::-1]
    expected = sorted((r for r in data if r["league"] == "NBA"),
                      key=lambda r: r["id"], reverse=True)

    def run(limit, expected_rows, expected_ranges, dataset=data):
        calls = []
        client = SimpleNamespace(table=lambda _name: FakeQuery(dataset, calls))
        with patch.object(u, "table_supabase_client", return_value=client):
            rows = u.select_rows("prop_hunter_player_gamelogs", limit=limit,
                                 filters={"league": "NBA"}, order_by="id",
                                 desc=True, strict=True)
        assert rows == expected_rows, (len(rows), len(expected_rows))
        assert calls == expected_ranges, calls
        assert len({r["id"] for r in rows}) == len(rows)

    with patch.dict(os.environ, {"PH_SUPABASE_RUN_EGRESS_BYTES": "0"}):
        with patch.object(u, "_SUPABASE_QUOTA_BLOCKED", False), \
             patch.object(u, "_EGRESS_BYTES", 0), \
             patch.object(u, "_MAX_EGRESS_ROW_BYTES", {}), \
             patch.object(u, "_DIAGNOSTIC_CACHE", {}):
            run(None, expected, [(0,999),(1000,1999),(2000,2999)])
            run(1205, expected[:1205], [(0,999),(1000,1204)])
            run(1, expected[:1], [(0,0)])
            run(0, [], [])
            # Exact multiple requires an empty final probe, without duplicates.
            exact = expected[:2000]
            run(None, exact, [(0,999),(1000,1999),(2000,2999)], exact)
    print("SUPABASE PAGINATION BEHAVIOR: PASS")


if __name__ == "__main__":
    test_pagination_contract()
