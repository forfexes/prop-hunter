"""Offline season boundaries; avoid importing the runner and its side effects."""
import ast
from datetime import datetime, timezone
from pathlib import Path

import pytest

_CORE = Path(__file__).with_name("prophunter_core_1391.py")
_CASES = [
  [
    "baseball_mlb",
    2026,
    2,
    2025
  ],
  [
    "baseball_mlb",
    2026,
    3,
    2026
  ],
  [
    "baseball_mlb",
    2026,
    11,
    2026
  ],
  [
    "baseball_mlb",
    2026,
    12,
    2026
  ],
  [
    "baseball_mlb",
    2027,
    1,
    2026
  ],
  [
    "baseball_mlb",
    2027,
    3,
    2027
  ],
  [
    "basketball_wnba",
    2026,
    4,
    2025
  ],
  [
    "basketball_wnba",
    2026,
    5,
    2026
  ],
  [
    "basketball_wnba",
    2026,
    10,
    2026
  ],
  [
    "basketball_wnba",
    2026,
    11,
    2026
  ],
  [
    "basketball_wnba",
    2026,
    12,
    2026
  ],
  [
    "basketball_wnba",
    2027,
    1,
    2026
  ],
  [
    "basketball_wnba",
    2027,
    5,
    2027
  ],
  [
    "basketball_nba",
    2026,
    12,
    2026
  ],
  [
    "americanfootball_nfl",
    2026,
    12,
    2026
  ],
  [
    "icehockey_nhl",
    2026,
    12,
    2026
  ]
]

@pytest.mark.parametrize("league, year, month, expected", _CASES)
def test_season_boundaries(league, year, month, expected):
    syntax = ast.parse(_CORE.read_text(encoding="utf-8"))
    function = next(node for node in syntax.body
                    if isinstance(node, ast.FunctionDef) and node.name == "season_for")
    namespace = {"datetime": datetime, "timezone": timezone}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(_CORE), "exec"), namespace)
    assert namespace["season_for"](league, datetime(year, month, 1, tzinfo=timezone.utc)) == expected
