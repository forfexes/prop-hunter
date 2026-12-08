"""Hardtest the exact production re-entry/form/dedup segment, without I/O."""
import ast
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType, SimpleNamespace as NS
from unittest.mock import Mock, patch
import sys

from prop_hunter_combo_prices import calculated_combo_quote, formula_reentry_rejection


def candidate(marker, *, receipt=True, form=True, sport="NBA"):
    now = datetime.now(timezone.utc)
    return NS(type="betbuilder", sport=sport, features={"combo_scope":"same_game"},
              leg_details=[{
        "player": f"{marker}-{i}", "sport": sport, "bookmaker":"testbook",
        "game":"Boston Celtics @ New York Knicks", "event_id":"fixture",
        "commence_time":now+timedelta(hours=1), "source":"testsource",
        "quote_observed_at":now-timedelta(minutes=10) if receipt else None,
        "market":"points", "direction":"over", "point":20.5, "odds":1.8,
        "features":{"odds_observed":True, "gamelog_l15_n":15 if form else 1,
                    "gamelog_l15_line":20.5, "gamelog_l15_direction":"over"},
       } for i in range(2)])


def test_formula_exact_production_segment_reports_private_counts():
    source = Path(__file__).with_name("prophunter_core_1391.py").read_text()
    tree = ast.parse(source)
    dedup = next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=="filter_picks")
    start = source.index("    from collections import Counter\n"
                         "    from prop_hunter_combo_prices import calculated_combo_quote, formula_reentry_rejection")
    end = source.index("    if not picks:", start)
    import textwrap
    segment = compile(textwrap.dedent(source[start:end]), "production-reentry", "exec")
    log = Mock()
    accepted = candidate("accepted")
    no_receipt = candidate("PRIVATE NAME",receipt=False)
    renderer = candidate("other",sport="WNBA")
    bad_form = candidate("thin",form=False)
    duplicate = candidate("existing")
    assert calculated_combo_quote(accepted)==3.24
    assert formula_reentry_rejection(accepted) is None
    assert formula_reentry_rejection(no_receipt)=="quote_receipt_missing_or_invalid"
    ns = dict(picks=[], formula_deferred=[accepted,no_receipt,renderer,bad_form,duplicate],
              log=log, already_posted=lambda: (set(),set()),
              _posted_combo_sigs=lambda: {"existing"},
              _combo_sig=lambda p:p.leg_details[0]["player"].rsplit("-",1)[0])
    exec(compile(ast.Module(body=[dedup],type_ignores=[]), "production-dedup","exec"),ns)
    # Keep real formula, form and dedup gates; isolate external image dependencies only.
    cards=ModuleType("prop_hunter_image_cards")
    cards.league_of=lambda sport:sport
    gate=ModuleType("prop_hunter_image_publication_gate")
    gate.formula_card_enabled=lambda sport:sport=="NBA"
    with patch.dict(sys.modules,{cards.__name__:cards,gate.__name__:gate}):
        exec(segment,ns)
    assert ns["picks"]==[accepted]
    calls=[call.args for call in log.info.call_args_list if call.args[0].startswith("Formula strict")]
    assert len(calls)==1
    assert calls[0][1:]==(5,3,{"quote_receipt_missing_or_invalid":1,"renderer_not_enabled":1},1,1)
    assert "PRIVATE NAME" not in repr(log.info.call_args_list)
