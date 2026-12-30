"""Synthetic offline tests; no private history, provider calls, or writes."""
import copy
import json
import io
from PIL import Image
import unittest

import prop_hunter_formula_restoration_plan as p
from prop_hunter_combo_prices import (
    prepare_calculated_combo, invalidate_unpriced_combo, archived_formula_settlement
)

# Synthetic valid PNG raster; real production originals require human review.
_buf=io.BytesIO()
Image.new("RGB",(32,32),(1,2,3)).save(_buf,format="PNG")
PHOTO=_buf.getvalue()
DATE="2026-12-20"

def fixture():
    game="Team A @ Team B"
    kickoff=DATE+"T01:00:00Z"
    legs=[dict(player=name,market="Points",point=line,direction="over",game=game,
               sport="NBA",bookmaker="fixture_book",odds=2.0,event_id="fixture-event",
               commence_time=kickoff,features=dict(odds_observed=True,price_type="bookmaker",
               bookmaker="fixture_book",source="fixture_feed",quote_observed_at=DATE+"T00:00:00Z"))
          for name,line in (("Athlete A",5.5),("Athlete B",8.5))]
    raw=dict(type="betbuilder",category="builder",player="Athlete A + Athlete B",market="2-Leg",
        sport="NBA",game=game,commence_time=kickoff,odds=4.0,stake=0.0,probability=.65,
        legs=["Athlete A O5.5","Athlete B O8.5"],leg_details=legs,result="pending",
        created_at=DATE+"T00:20:00Z",features=dict(price_type="bookmaker",bookmaker="fixture_book",combo_scope="same_game"))
    prepare_calculated_combo(raw)
    dk,cid=p.ids(DATE,raw)
    raw["dedup_key"]=dk
    ticket=copy.deepcopy(raw)
    ticket["combo_id"]=cid
    assert invalidate_unpriced_combo(ticket)
    card=dict(created_at=DATE+"T00:30:00Z",chat_id="-1000000001",message_id=42,card_kind="betbuilder",
              media_type="photo",pick_keys=[],combo_ids=[cid],image_pick=copy.deepcopy(raw),
              text="• 2-Leg · Berechnete Gesamtquote @4.00\nEinzelquoten multipliziert · keine Buchmacherquote\n@prophunter")
    card["image_pick"]["result"]=None
    row=dict(id="synthetic-row",date=DATE,sent_date=DATE,dedup_key=dk,pick_key=dk,
             created_at=raw["created_at"],pick_type=raw["type"],sport=raw["sport"],player=raw["player"],
             market=raw["market"],category=raw["category"],features=copy.deepcopy(raw["features"]),
             legs=copy.deepcopy(raw["legs"]),leg_details=copy.deepcopy(raw["leg_details"]),
             status="withdrawn",result="withdrawn",
             odds=raw["odds"],stake=raw["stake"],probability=raw["probability"],profit=None,
             profit_units=None,actual_value=None,raw=copy.deepcopy(raw))
    return [dict(date=DATE,kombis=[ticket],cards=[card])],[row],{"prop_hunter_results":[],"prop_picks":[]}

def bundle(h,rows,results,*,photo=PHOTO,review_override=None):
    hb,cb,rb=(p.canonical(q) for q in (h,rows,results))
    t=h[0]["kombis"][0];c=h[0]["cards"][0];r=rows[0]
    review=dict(date=DATE,chat_id=c["chat_id"],message_id=c["message_id"],combo_id=t["combo_id"],
                dedup_key=t["dedup_key"],row_id=r["id"],photo_sha256=p.sha(photo),
                ticket_sha256=p.digest(t),card_sha256=p.digest(c),canonical_row_sha256=p.digest(r),
                image_pick_sha256=p.digest(c["image_pick"]),reviewed_original_open_photo=True)
    review.update(review_override or {})
    manifest=dict(version=1,history_sha256=p.sha(hb),canonical_sha256=p.sha(cb),
        results_sha256=p.sha(rb),reviewed_complete_no_legacy_or_results_slice=True,tickets=[review])
    return hb,cb,rb,p.canonical(manifest)

class RestorationPlanTests(unittest.TestCase):
    def test_exact_original_plan_unchanged_evidence_no_financial_grade(self):
        h,rows,results=fixture();before=copy.deepcopy((h,rows,results))
        payload=bundle(h,rows,results)
        out=p.plan(*payload,lambda _:PHOTO)
        self.assertEqual((h,rows,results),before)
        self.assertFalse(out["apply_allowed"])
        t=out["tickets"][0];r=t["history_after"];c=t["canonical_after"]
        self.assertEqual(t["sports_result"],"pending")
        self.assertIsNone(t["financial_result"])
        self.assertEqual(r["result"],"pending")
        self.assertEqual(r["calculated_display_quote"],4.0)
        self.assertEqual(r["stake"],0.0)
        self.assertEqual(r["probability"],.65) # original archived stats untouched
        self.assertEqual(r["leg_details"],rows[0]["raw"]["leg_details"])
        self.assertEqual(r["features"],rows[0]["raw"]["features"])
        self.assertIsNone(r["profit"])
        self.assertEqual(c["result"],"pending")
        self.assertEqual(c["status"],"pending")
        self.assertEqual(c["raw"]["calculated_display_quote"],4.0)
        self.assertIsNone(c["profit"])
        self.assertIsNone(c["profit_units"])
        self.assertIsNone(c["raw"]["profit"])
        self.assertEqual(t["card_preserved_sha256"],p.digest(h[0]["cards"][0]))
        self.assertEqual(t["history_before_sha256"],p.digest(h[0]["kombis"][0]))
        self.assertEqual(t["canonical_before_sha256"],p.digest(rows[0]))
        self.assertFalse(invalidate_unpriced_combo(r))
        self.assertEqual(archived_formula_settlement(r)[1],"ticket_not_settled")

    def test_sporting_decisive_loss_only_after_exact_restore(self):
        h,rows,results=fixture()
        t=p.plan(*bundle(h,rows,results),lambda _:PHOTO)["tickets"][0]
        # The planner itself did NOT evaluate anything. This independent
        # synthetic downstream receipt exercises the existing archive validator.
        proved=copy.deepcopy(t["history_after"])
        leg=proved["leg_details"][0]
        leg.update(result="loss",actual_value=3.0,settlement_result_id="synthetic-result",
                   settlement_official_game_id="synthetic-official-game")
        proved.update(result="loss",settlement_decisive_leg=dict(result_id="synthetic-result",
            official_game_id="synthetic-official-game",fixture=[DATE,"fixture-event"],
            player=leg["player"],market=leg["market"],side="over",actual_value=3.0,line=5.5))
        valid,reason=archived_formula_settlement(proved)
        self.assertIsNone(reason)
        self.assertEqual(valid["ticket"],"loss")
        self.assertEqual(valid["leg_results"],["loss","open"])
        self.assertIsNone(proved["profit"])
        self.assertEqual(t["history_after"]["result"],"pending")
        self.assertNotIn("result",t["history_after"]["leg_details"][0])
        wrong=copy.deepcopy(proved)
        wrong["settlement_decisive_leg"]["fixture"][1]="wrong-event"
        self.assertIsNone(archived_formula_settlement(wrong)[0])
        bad=copy.deepcopy(h)
        bad[0]["cards"][0]["image_pick"]["player"]="wrong player"
        with self.assertRaises(p.PlanError):
            p.plan(*bundle(bad,rows,results),lambda _:PHOTO)

    def test_reject_substantive_mismatches_even_with_rehashed_review(self):
        mutations=[
            ("duplicate history",lambda h,r,x:h[0]["kombis"].append(copy.deepcopy(h[0]["kombis"][0]))),
            ("duplicate card",lambda h,r,x:h[0]["cards"].append(copy.deepcopy(h[0]["cards"][0]))),
            ("duplicate row",lambda h,r,x:r.append(copy.deepcopy(r[0]))),
            ("unrelated card id",lambda h,r,x:h[0]["cards"][0].update(combo_ids=["a"*16])),
            ("card extra selection",lambda h,r,x:h[0]["cards"][0].update(pick_keys=["other"])),
            ("card wrong quote",lambda h,r,x:h[0]["cards"][0].update(text=h[0]["cards"][0]["text"].replace("@4.00","@4.01"))),
            ("wrong snapshot odds",lambda h,r,x:h[0]["cards"][0]["image_pick"].update(odds=3.9)),
            ("wrong snapshot player",lambda h,r,x:h[0]["cards"][0]["image_pick"].update(player="other")),
            ("old nonpending result",lambda h,r,x:h[0]["kombis"][0].update(quote_original_result="loss")),
            ("original financial profit",lambda h,r,x:h[0]["kombis"][0].update(quote_original_profit=2.0)),
            ("unrelated incident",lambda h,r,x:h[0]["kombis"][0].update(quote_invalidation_reason="bad odds")),
            ("prior measured value",lambda h,r,x:r[0].update(actual_value=0)),
            ("raw terminal leg",lambda h,r,x:r[0]["raw"]["leg_details"][0].update(result="win",actual_value=1)),
            ("settlement receipt",lambda h,r,x:x["prop_hunter_results"].append({"pick_id":"synthetic-row","status":"loss"})),
            ("raw real bookmaker flag",lambda h,r,x:r[0]["raw"]["features"].update(combined_quote_id="book-native")),
            ("wrong raw stake",lambda h,r,x:r[0]["raw"].update(stake=1)),
            ("canonical stake mismatch",lambda h,r,x:r[0].update(stake=1)),
            ("canonical wrong player",lambda h,r,x:r[0].update(player="other")),
            ("canonical wrong pick key",lambda h,r,x:r[0].update(pick_key="wrong")),
            ("legacy duplicate",lambda h,r,x:x["prop_picks"].append({"dedup_key":"synthetic"})),
            ("raw altered nonfinancial field",lambda h,r,x:r[0]["raw"].update(probability=.71)),
            ("extra history field",lambda h,r,x:h[0]["kombis"][0].update(quality_invalidated=True)),
            ("bool message id",lambda h,r,x:h[0]["cards"][0].update(message_id=True)),
        ]
        for name,mut in mutations:
            with self.subTest(name=name):
                h,r,x=fixture();mut(h,r,x)
                with self.assertRaises(p.PlanError):
                    p.plan(*bundle(h,r,x),lambda _:PHOTO)

    def test_review_bytes_and_original_photo_are_strict(self):
        h,r,x=fixture()
        hb,cb,rb,mb=bundle(h,r,x)
        with self.assertRaises(p.PlanError):p.plan(hb+b" ",cb,rb,mb,lambda _:PHOTO)
        with self.assertRaises(p.PlanError):p.plan(hb,cb,rb,mb,lambda _:PHOTO+b"!changed")
        invalid=b"\x89PNG\r\n\x1a\nnot-a-raster"
        with self.assertRaises(p.PlanError):p.plan(*bundle(h,r,x,photo=invalid),lambda _:invalid)
        with self.assertRaises(p.PlanError):p.plan(*bundle(h,r,x,review_override={"reviewed_original_open_photo":False}),lambda _:PHOTO)
        with self.assertRaises(p.PlanError):p.plan(*bundle(h,r,x,review_override={"ticket_sha256":"0"*64}),lambda _:PHOTO)
        manifest=p.strict_json(mb);manifest["reviewed_complete_no_legacy_or_results_slice"]=False
        with self.assertRaises(p.PlanError):p.plan(hb,cb,rb,p.canonical(manifest),lambda _:PHOTO)
        manifest=p.strict_json(mb);manifest["tickets"]*=2
        with self.assertRaises(p.PlanError):p.plan(hb,cb,rb,p.canonical(manifest),lambda _:PHOTO)
        with self.assertRaises(p.PlanError):p.strict_json(b'{"duplicate":1,"duplicate":2}')

if __name__=="__main__":
    unittest.main()
