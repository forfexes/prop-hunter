"""Exercise production formula selection ranking without network or publication."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from unittest.mock import patch
import ast
import sys
import textwrap

from test_prop_hunter_formula_reentry_diagnostics import candidate


def test_ranked_eligible_formula_not_hidden_by_earlier_invalid_candidate():
    src = Path(__file__).with_name("prop_hunter_builder_engine.py").read_text()
    defs = [n for n in ast.parse(src).body if isinstance(n, ast.FunctionDef)
            and n.name == "_first_publishable_ranked_formula"]
    namespace = {"_sport": lambda item: item.sport}
    exec(compile(ast.Module(body=defs, type_ignores=[]), "production-ranker", "exec"), namespace)
    now = datetime.now(timezone.utc)
    no_receipt, stale, thin, builder = (candidate("no_receipt", receipt=False),
                                       candidate("stale"), candidate("thin", form=False),
                                       candidate("eligible_builder"))
    for leg in stale.leg_details:
        leg["quote_observed_at"] = now - timedelta(hours=3)
    cross_bad, cross = candidate("bad_cross", receipt=False), candidate("eligible_cross")
    for item in (cross_bad, cross):
        item.type = "kombi2"
        item.features["combo_scope"] = "cross_game"
        item.leg_details[1].update(game="LA Lakers @ Dallas Mavericks", event_id="fixture2")

    for items in ([no_receipt, stale, thin, builder], [cross_bad, cross]):
        for rank, item in enumerate(items):
            item.ev = 0.5 - rank/10
            item.legs = [leg["player"] for leg in item.leg_details]

    begin = src.index("    for (_book_key, _game_key), items in same_game_candidates.items():")
    end = src.index("    # Preserve one dedicated HR lottery", begin)
    real_selection = compile(textwrap.dedent(src[begin:end]), "production-ranking-lanes", "exec")
    namespace.update(formula_now=now, extras=[], same_game_candidates={("book","game"):[no_receipt, stale, thin, builder]},
                     candidates={"SAFE":[cross_bad,cross], "VALUE":[], "RISK":[], "LOTTERY":[]})
    gate = ModuleType("prop_hunter_image_publication_gate")
    cards = ModuleType("prop_hunter_image_cards")
    cards.league_of = lambda sport: ("basketball", "nba") if sport == "NBA" else None
    gate.formula_card_enabled = lambda league: bool(league and league[1] == "nba")
    with patch.dict(sys.modules,{gate.__name__:gate, cards.__name__:cards}):
        exec(real_selection,namespace)
    assert namespace["extras"] == [builder,cross]
