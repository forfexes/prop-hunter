"""Network-free current-main integration with the actual production models and ledger."""
import ast
import copy
import hashlib
import io
import json
import os
import re
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace as N
from typing import List, Literal, Optional
from unittest.mock import patch

from PIL import Image, ImageDraw
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator
from prop_hunter_builder_engine import _real_ladders
from prop_hunter_combo_prices import calculated_combo_quote
from prop_hunter_final_audit import audit_publishable_tips
from prop_hunter_image_publication_gate import single_price_policy
from prop_hunter_owner_clean_ladder import render
from prophunter_results import _settle_combo

ROOT = Path(__file__).resolve().parent


def source(path):
    return ast.parse((ROOT / path).read_text(encoding="utf-8"))


def extract(path, names, scope):
    nodes = [n for n in source(path).body if getattr(n, "name", None) in names
             or (isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in names for t in n.targets))]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), path, "exec"), scope)


class LadderIntegration(unittest.TestCase):
    def setUp(self):
        self.scope = dict(globals())
        extract("prophunter_core_1391.py", {"PickType", "Pick", "LadderLeg", "HistoricalPick",
                "dedup_key", "load_history", "save_history", "_safe_display_team", "_render_ladder_card"}, self.scope)
        self.Pick, self.Leg = self.scope["Pick"], self.scope["LadderLeg"]
        self.enterContext(patch("requests.sessions.Session.request", side_effect=AssertionError("Network forbidden")))
        self.enterContext(patch.dict(os.environ, {"PH_MAX_LADDER_RUNGS": "6", "PH_MAX_LADDERS": "6"}))

    def make_ladder(self, n=6):
        now = datetime.now(timezone.utc)
        props = [N(player="QA Athlete", game="Boston Celtics @ New York Knicks", sport="NBA",
                   market="Points", direction="over", point=4.5+5*i, odds=2.001+.1*i,
                   commence_time=(now+timedelta(hours=1)).isoformat(), emoji="🏀",
                   features=dict(odds_observed=True, price_type="bookmaker", bookmaker="qa_book",
                                 gamelog_n=15, gamelog_l15_n=15, gamelog_l15_hits=15,
                                 gamelog_l15_line=4.5+5*i, gamelog_l15_direction="over",
                                 model_prob=.85)) for i in range(n)]
        with patch.dict(os.environ, {"PH_LADDER_NBA_GATE": "0"}):
            tickets = _real_ladders(props, self.Pick, self.Leg)
        self.assertEqual(len(tickets), 1)
        self.assertEqual(len(tickets[0].picks), n)
        return tickets[0]

    def test_all_lengths_and_real_schema_roundtrip(self):
        for n in range(2, 7):
            ticket = self.make_ladder(n)
            self.assertEqual(ticket.picks[0].odds, 2.001)
            self.assertEqual(audit_publishable_tips([ticket])[0], [ticket])
            model = self.Pick.model_validate_json(ticket.model_dump_json())
            self.assertEqual(model.stake, n)
            self.assertEqual([r.stake for r in model.picks], [1.0]*n)
            self.assertEqual([d["stake"] for d in model.leg_details], [1.0]*n)
        for kind in ("single", "betbuilder", "lottery"):
            with self.assertRaises(ValidationError):
                self.Pick(type=kind, odds=2, stake=6)
        with self.assertRaises(ValidationError):
            self.Pick(type="ladder", odds=2, stake=6.01)

    def test_bad_rungs_do_not_abort_or_mutate_good_neighbors(self):
        for change in ("quote", "direction", "market", "duplicate", "nonfinite", "missing"):
            bad, good = self.make_ladder(), self.make_ladder()
            if change == "quote": bad.picks[0].odds += .001
            if change == "direction": bad.picks[0].direction = "under"
            if change == "market": bad.picks[0].market = "Other market"
            if change == "duplicate":
                bad.picks[1] = bad.picks[0].model_copy()
                bad.leg_details[1] = copy.deepcopy(bad.leg_details[0])
            if change == "nonfinite": bad.picks[0].point = float("inf")
            if change == "missing": bad.picks = []
            before = bad.model_dump_json()
            # Execute the actual initial flat-stake block from the run function.
            run = next(n for n in source("prophunter_core_1391.py").body if getattr(n,"name",None)=="run")
            i = next(i for i,n in enumerate(run.body) if isinstance(n,ast.Assign)
                     and any(isinstance(t,ast.Name) and t.id=="_flat_all" for t in n.targets))
            with patch.dict(os.environ, {"PH_FLAT_ALL_STAKE":"1.0"}):
                scope = dict(globals(), picks=[bad,good])
                exec(compile(ast.Module(body=run.body[i:i+2],type_ignores=[]),"stake-stage","exec"),scope)
            self.assertEqual(bad.model_dump_json(), before)
            eligible, reasons, _ = audit_publishable_tips([bad,good])
            self.assertEqual(eligible, [good], change)
            self.assertEqual(sum(reasons.values()), 1)
            self.assertEqual(bad.model_dump_json(), before)
            self.assertEqual(good.stake, 6.0)

    def test_hr_exception_is_narrow_and_provenance_still_required(self):
        row = N(type="single", sport="MLB", market="Home Run", direction="over", odds=4.5)
        self.assertEqual(single_price_policy(row), (True,"mlb_hr_dedicated_price_policy"))
        row.sport = "NBA"
        self.assertFalse(single_price_policy(row)[0])
        row.sport, row.market = "MLB", "Hits"
        self.assertFalse(single_price_policy(row)[0])
        row.market, row.direction = "Home Run", "under"
        self.assertFalse(single_price_policy(row)[0])
        row.direction = "over"
        row.odds = float("inf")
        self.assertFalse(single_price_policy(row)[0])
        from test_prop_hunter_final_audit import single
        hr = single()
        hr.sport,hr.market,hr.odds,hr.point = "MLB","Home Run",4.5,.5
        hr.features["gamelog_l15_line"] = .5
        self.assertEqual(audit_publishable_tips([hr])[0], [hr])
        hr.features["odds_observed"] = False
        self.assertEqual(audit_publishable_tips([hr])[1], {"single_missing_observed_bookmaker":1})

    def test_card_history_db_payload_settlement_and_legacy_stakes(self):
        ticket = self.make_ladder()
        self.assertEqual(audit_publishable_tips([ticket])[0], [ticket])
        caption = self.scope["_render_ladder_card"](ticket)
        self.assertEqual(caption.count("→ 1.0u"), 6)
        # Synthetic in-memory QA assets, never sent or treated as original art.
        logo = Image.new("RGBA", (100,100))
        ImageDraw.Draw(logo).rectangle((10,10,89,89),fill=(120,145,170,255))
        portrait = Image.new("RGBA", (180,220))
        ImageDraw.Draw(portrait).rectangle((5,5,174,214),fill=(160,170,180,255))
        rows = [dict(name=ticket.player, label=r.market, odds=f"{r.odds:.2f}",
                     form="L5 5/5 · L10 10/10 · L15 15/15", photo=portrait) for r in ticket.picks]
        png=render(Image.new("RGBA",(691,865),(8,20,30,255)),subtitle="",teams=[("QA A",logo),("QA B",logo)],
                   rows=rows,footer=f"Einsatz {ticket.stake:g}u",settlement="OFFEN")
        with Image.open(io.BytesIO(png)) as image:
            self.assertEqual(image.size,(1080,round(1080*985/691)))
            image.verify()
        # Use production 1392.persist and the real history reader/writer, with
        # only the actual DB transport stubbed. No historical file is touched.
        db=[]
        scope=self.scope
        scope.update(TG_CHAT="offline",sb_insert=lambda row:db.append(copy.deepcopy(row)),
                     log=N(info=lambda *args:None,warning=lambda *args:None))
        extract("prophunter_core_1392.py",{"persist", "_confirmed_formula_display_quote"},scope)
        with tempfile.TemporaryDirectory() as tmp:
            scope["HISTORY_FILE"]=str(Path(tmp)/"history.json")
            snapshot=ticket.model_dump(mode="json")
            manifest=[dict(message_id=1,kind="ladder",single_indices=[],combo_indices=[0],
                           media_type="photo",image_pick=snapshot,text=caption)]
            scope["persist"]([ticket],telegram_cards=manifest)
            history=scope["load_history"]()
        stored=history[0]["kombis"][0]
        self.assertEqual(stored["stake"],6)
        self.assertEqual(db[0]["stake"],6)
        for key in ("ladder_legs","leg_details"):
            self.assertEqual([r["stake"] for r in stored[key]],[1.0]*6)
            self.assertEqual(db[0][key],stored[key])
        self.assertEqual(history[0]["cards"][0]["image_pick"]["stake"],6)
        self.assertEqual(db[0]["dedup_key"],stored["dedup_key"])
        # Official-result lookup boundary is stubbed; actual settlement sums
        # per-rung stakes and prices, not the parent stake or a combined quote.
        for obj in (stored,):
            for leg in obj["leg_details"]:
                leg["commence_time"]=(datetime.now(timezone.utc)-timedelta(days=1)).isoformat()
        legacy=copy.deepcopy(stored)
        legacy["stake"]=1.2
        for key in ("ladder_legs","leg_details"):
            for rung in legacy[key]: rung["stake"]=.2
        def result(leg,*args):
            return {"result":"win" if leg["point"]<15 else "loss","actual_value":15}
        for combo,unit in ((stored,1.0),(legacy,.2)):
            expected=round(sum(round((leg["odds"]-1)*unit,2) if leg["point"]<15 else -unit
                               for leg in combo["ladder_legs"]),2)
            with patch("prophunter_results._match_result",side_effect=result):
                self.assertTrue(_settle_combo(combo,{},{}))
                self.assertEqual(combo["profit"],expected)
                self.assertFalse(_settle_combo(combo,{},{}))
            self.assertEqual([r["stake"] for r in combo["ladder_legs"]],[unit]*6)


if __name__ == "__main__":
    unittest.main()
