"""Exact stored snapshot market labels for read-only coverage diagnostics.

This is not an admission, offer-validation, quote or settlement gate.
No inference from price, selection, or substring of another market.
"""
import re

SPECIAL = {
    "NBA": ("double_double", "triple_double"),
    "WNBA": ("double_double", "triple_double"),
    "NFL": ("anytime_td", "2_plus_td", "3_plus_td"),
    "MLB": ("home_runs",),
}
_ALIASES = {
    "double double": "double_double", "player double double": "double_double",
    "triple double": "triple_double", "player triple double": "triple_double",
    "anytime td": "anytime_td", "anytime touchdown": "anytime_td",
    "player anytime touchdown": "anytime_td", "to score a touchdown": "anytime_td",
    "2 plus td": "2_plus_td", "2 plus touchdowns": "2_plus_td",
    "player 2plus touchdowns": "2_plus_td", "2plus touchdowns": "2_plus_td",
    "3 plus td": "3_plus_td", "3 plus touchdowns": "3_plus_td",
    "player 3plus touchdowns": "3_plus_td", "3plus touchdowns": "3_plus_td",
    "home runs": "home_runs", "home run": "home_runs",
    "batter home runs": "home_runs", "batter home run": "home_runs",
}

def normalized_label(value):
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(value or "").casefold().replace("+", " plus ")).split())

def special_key(sport, market):
    key = _ALIASES.get(normalized_label(market))
    return key if key in SPECIAL.get(str(sport or "").upper(), ()) else None
