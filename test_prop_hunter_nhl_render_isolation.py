"""Parallel NHL repairs must never capture another card's player or result."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace
from unittest.mock import patch

import prop_hunter_master_sports as master
import prop_hunter_nhl_cards as cards


def test_parallel_nhl_renders_keep_card_data_local():
    players = ("Card One", "Card Two", "Card Three", "Card Four")
    ready = Barrier(len(players))
    drawn = Barrier(len(players))
    original = cards.render

    def legacy(pick, details, helpers, *, formula_quote=None, draw=None):
        ready.wait(timeout=5)
        (draw or cards.render)(
            "single", [{"player": pick.player, "match": "Away @ Home", "event": ""}],
            player=pick.player, price="1.80", assets={}, result=pick.player,
            l5="4/5", l10="8/10", l15="12/15", production=True, calculated=False,
        )
        drawn.wait(timeout=5)

    def render_one(player):
        pick = SimpleNamespace(player=player, commence_time="2026-12-14T01:00:00Z", features={})
        return cards.render_nhl_pick(pick, [], None)

    def inspect_card(kind, rows, assets, price, calculated, result, *args, **kwargs):
        return rows[0]["player"], result

    with (
        patch.object(cards, "_legacy_render_nhl_pick", legacy),
        patch.object(master, "enabled", return_value=True),
        patch.object(master, "nhl", side_effect=inspect_card),
        ThreadPoolExecutor(max_workers=len(players)) as pool,
    ):
        actual = tuple(pool.map(render_one, players))

    assert actual == tuple((name, name) for name in players)
    assert cards.render is original
