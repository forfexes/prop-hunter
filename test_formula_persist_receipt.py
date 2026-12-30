"""Offline regression: the production 1392 override must retain verified formula-only photo history.

Extract real function definitions (no import-time bot setup, credentials, HTTP, Telegram,
or database). Only delivery receipts and database transport are synthetic.
Run: python -m unittest test_formula_persist_receipt.py
"""
from __future__ import annotations
import ast
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT))
import prop_hunter_combo_prices as prices

def read_source(name):
    return (ROOT/name).read_text(encoding="utf-8")

def install(g, path, names):
    tree=ast.parse(read_source(path),filename=path)
    found={node.name:node for node in tree.body if isinstance(node,ast.FunctionDef) and node.name in names}
    if set(found)!=set(names):
        raise AssertionError(f"Missing actual runtime definitions: {set(names)-set(found)}")
    # Future annotations: the actual _fmt_leg signature references Pick.
    mod=ast.Module(body=[ast.ImportFrom(module="__future__",names=[ast.alias(name="annotations")],level=0)]+list(found.values()),type_ignores=[])
    exec(compile(ast.fix_missing_locations(mod),path,"exec"),g)

class Fixed(datetime):
    @classmethod
    def now(cls,tz=None):
        return cls(2026,12,29,0,30,tzinfo=timezone.utc)

class Log:
    def info(self,*args): pass
    def warning(self,*args): pass
    def error(self,*args): pass

class DB:
    def __init__(self): self.rows=[]
    def table(self,t):
        db=self
        class Q:
            def select(s,*a): return s
            def eq(s,*a): return s
            def limit(s,*a): return s
            def insert(s,row): db.rows.append((t,copy.deepcopy(row))); return s
            def execute(s): return NS(data=[])
        return Q()

def setup(base=False, existing=None):
    h=copy.deepcopy(existing or [])
    saved=[]
    db=DB()
    g=dict(datetime=Fixed,timezone=timezone,os=os,hashlib=hashlib,json=json,
           log=Log(),load_history=lambda:h,save_history=lambda value:saved.append(copy.deepcopy(value)),
           _get_sb=lambda:db,TG_CHAT="-10099999999",
           sb_insert=lambda row:db.rows.append(("base",copy.deepcopy(row))))
    install(g,"prophunter_core_1391.py",{"_fmt_leg","_combo_pro_title","_render_combo_pro_tip","_telegram_payloads","persist_confirmed_telegram_cards"})
    install(g,"prop_hunter_image_cards.py",{"snapshot"})
    if base:
        install(g,"prophunter_core_1391.py",{"persist"})
    else:
        install(g,"prophunter_core_1392.py",{"sb_insert","persist"})
        if "def _confirmed_formula_display_quote(" in read_source("prophunter_core_1392.py"):
            install(g,"prophunter_core_1392.py",{"_confirmed_formula_display_quote"})
    return g,h,saved,db.rows

def fixture(g,mid=5000,point=8.5,kind="betbuilder",real=False,index=0,cross=False,dates=False):
    kickoff="2026-12-29T01:00:00Z"
    observed="2026-12-29T00:00:00Z"
    book="fixture_book"
    legs=[dict(player=name,market=f"Points Over {line}",point=line,direction="over",
               game="Team A @ Team B",sport="NBA",bookmaker=book,odds=2.0,event_id="123",
               commence_time=kickoff,features=dict(odds_observed=True,price_type="bookmaker",
               bookmaker=book,source="fixture_feed",quote_observed_at=observed))
          for name,line in (("P1",5.5),("P2",point))]
    if cross:
        legs[1].update(game="Team C @ Team D",event_id="456")
        kind="kombi2"
    f=dict(price_type="bookmaker",bookmaker=book,combo_scope="cross_game" if cross else "same_game")
    if real:
        f.update(combined_odds_observed=True,combined_quote_id="book-native-ticket")
    if dates:
        legs[0]["commence_time"]=Fixed(2026,12,29,1,tzinfo=timezone.utc)
    p=NS(type=kind,category="builder",player="P1 + P2",market="2-Leg",sport="NBA",source_sport=None,
         game="Cross games" if cross else "Team A @ Team B",commence_time=kickoff,
         odds=3.8 if real else 4.0,stake=1.0 if real else 0.0,features=f,leg_details=legs,
         legs=["P1","P2"],probability=.65,picks=[],profit=None,result=None,emoji="🏀",direction="over")
    if not real:
        prices.prepare_calculated_combo(p)
        assert prices.current_formula_quote(p,Fixed.now())==4.0
    # Actual production Telegram renderer and manifest builder; transport alone is synthetic.
    sent=g["_telegram_payloads"]("",[p])[0]
    sent.update(message_id=mid,combo_indices=[index],media_type="photo",image_pick=g["snapshot"](p))
    return p,sent

def combo(h): return h[-1]["kombis"][-1]

class FormulaPhotoPersistence(unittest.TestCase):
    def persist(self,g,p,m,explicit=True):
        g["persist"]([p],telegram_cards=[m] if explicit else None,
                     telegram_message_id=m["message_id"])

    def assert_formula(self,h,rows,p,m):
        c=combo(h)
        self.assertEqual(c["calculated_display_quote"],4.0)
        self.assertEqual(c["stake"],0.0)
        self.assertIsNone(c["profit"])
        self.assertIsNone(c["probability"])
        self.assertEqual(c["result"],"pending")
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0][0],"prop_hunter_picks")
        row=rows[0][1]
        self.assertEqual(row["odds"],4.0)
        self.assertEqual(row["stake"],0.0)
        self.assertEqual(row["result"],"pending")
        self.assertEqual(row["status"],"pending")
        for key in ("probability","prob","profit","profit_units"):
            self.assertNotIn(key,row) # DB NULL defaults; don't manufacture financial data
        self.assertEqual(row["raw"]["calculated_display_quote"],4.0)
        self.assertIsNone(row["raw"]["profit"])
        self.assertIsNone(row["raw"]["probability"])
        self.assertEqual(h[-1]["cards"][0]["image_pick"],m["image_pick"])
        self.assertFalse(prices.invalidate_unpriced_combo(c))

    def test_matches_1391_formula_contract_and_preserves_original(self):
        for cross,dates in ((False,False),(True,False),(False,True)):
            with self.subTest(cross=cross,dates=dates):
                g,h,_,rows=setup()
                p,m=fixture(g,cross=cross,dates=dates)
                self.assertIn("• 2-Leg · Berechnete Gesamtquote @4.00",m["text"])
                self.assertIn("Einzelquoten multipliziert · keine Buchmacherquote",m["text"])
                before=copy.deepcopy((p,m))
                base,bh,_,_=setup(base=True)
                self.persist(base,p,m)
                self.assertEqual(combo(bh)["calculated_display_quote"],4.0)
                self.persist(g,p,m)
                self.assert_formula(h,rows,p,m)
                self.assertEqual((p,m),before)

    def test_real_bookmaker_receipt_unchanged(self):
        g,h,_,rows=setup()
        p,m=fixture(g,real=True)
        before=copy.deepcopy((p,m))
        self.persist(g,p,m)
        self.assertNotIn("calculated_display_quote",combo(h))
        self.assertEqual(rows[0][1]["odds"],3.8)
        self.assertEqual(rows[0][1]["stake"],1.0)
        self.assertEqual(rows[0][1]["probability"],.65)
        self.assertEqual((p,m),before)

    def test_no_explicit_photo_manifest_no_formula_marker(self):
        g,h,_,rows=setup()
        p,m=fixture(g)
        self.persist(g,p,m,False)
        self.assertNotIn("calculated_display_quote",combo(h))

    def test_mismatched_and_malformed_receipts_not_upgraded(self):
        cases=[
            ("snapshot player",lambda p,m:m["image_pick"].update(player="other")),
            ("leg line",lambda p,m:m["image_pick"]["leg_details"][0].update(point=7.5)),
            ("leg event",lambda p,m:m["image_pick"]["leg_details"][0].update(event_id="wrong")),
            ("leg source",lambda p,m:m["image_pick"]["leg_details"][0]["features"].update(source="other")),
            ("receipt time",lambda p,m:m["image_pick"]["leg_details"][0]["features"].update(quote_observed_at="2026-12-28T23:00:00Z")),
            ("wrong price",lambda p,m:m["image_pick"].update(odds=9)),
            ("missing formula marker",lambda p,m:m["image_pick"]["features"].pop("price_type")),
            ("snapshot stake",lambda p,m:m["image_pick"].update(stake=1)),
            ("snapshot profit",lambda p,m:m["image_pick"].update(profit=2)),
            ("snapshot result",lambda p,m:m["image_pick"].update(result="win")),
            ("snapshot sport",lambda p,m:m["image_pick"].update(sport="NHL")),
            ("snapshot direction",lambda p,m:m["image_pick"].update(direction="under")),
            ("snapshot field missing",lambda p,m:m["image_pick"].pop("result")),
            ("caption missing",lambda p,m:m.update(text="")),
            ("caption wrong quote",lambda p,m:m.update(text=m["text"].replace("@4.00","@4.01"))),
            ("caption wrong label",lambda p,m:m.update(text=m["text"].replace("2-Leg · Berechnete","other · Berechnete"))),
            ("caption contradictory",lambda p,m:m.update(text=m["text"].replace("@prophunter","• 2-Leg · Berechnete Gesamtquote @9.99\n@prophunter"))),
            ("wrong media",lambda p,m:m.update(media_type="text")),
            ("bool receipt",lambda p,m:m.update(message_id=True)),
            ("str receipt",lambda p,m:m.update(message_id="5000")),
            ("bool index",lambda p,m:m.update(combo_indices=[False])),
            ("str index",lambda p,m:m.update(combo_indices=["0"])),
            ("unknown price mode",lambda p,m:p.features.update(price_type="unknown")),
            ("no individual receipt",lambda p,m:p.leg_details[0]["features"].pop("quote_observed_at")),
        ]
        for name,mut in cases:
            with self.subTest(name=name):
                g,h,_,rows=setup()
                p,m=fixture(g)
                mut(p,m)
                before=copy.deepcopy((p,m))
                self.persist(g,p,m)
                self.assertNotIn("calculated_display_quote",combo(h))
                self.assertNotIn("calculated_display_quote",rows[0][1]["raw"])
                self.assertEqual((p,m),before)

    def test_partial_transport_exact_confirmed_pick_only(self):
        g,h,_,rows=setup()
        p1,m1=fixture(g,mid=5001,index=0)
        p2,m2=fixture(g,mid=5002,point=9.5,index=1)
        before=copy.deepcopy((p1,m1,p2,m2))
        self.assertEqual(g["persist_confirmed_telegram_cards"]([p1,p2],[m2]),1)
        self.assertEqual(len(h[-1]["kombis"]),1)
        self.assertEqual(len(h[-1]["cards"]),1)
        self.assertEqual(h[-1]["cards"][0]["message_id"],5002)
        self.assertEqual(combo(h)["leg_details"][1]["point"],9.5)
        self.assert_formula(h,rows,p2,m2)
        self.assertEqual((p1,m1,p2,m2),before)

    def test_duplicate_and_incomplete_manifest_reject_before_writes(self):
        for duplicate in (True,False):
            with self.subTest(duplicate=duplicate):
                g,h,saved,rows=setup()
                p1,m1=fixture(g,mid=5001,index=0)
                p2,m2=fixture(g,mid=5002,index=1)
                with self.assertRaises(RuntimeError):
                    g["persist"]([p1,p2],telegram_cards=[m1,m1] if duplicate else [m1])
                self.assertFalse(rows)
                self.assertFalse(saved)

if __name__=="__main__":
    unittest.main()
