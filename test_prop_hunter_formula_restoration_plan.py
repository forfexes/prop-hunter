"""Synthetic offline tests; no private history, provider calls, or writes."""
import copy
import json
import io
import os
import stat
import tempfile
from pathlib import Path
from contextlib import redirect_stdout,redirect_stderr
from unittest.mock import patch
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

class PrivateCliTests(unittest.TestCase):
    def inputs(self,directory):
        base=Path(directory)
        h,r,x=fixture()
        hb,cb,rb,mb=bundle(h,r,x)
        manifest=p.strict_json(mb)
        manifest["tickets"][0]["photo_file"]="private-original.png"
        files=[base/"private-history.json",base/"private-canonical.json",
               base/"private-results.json",base/"private-review.json"]
        for path,data in zip(files,(hb,cb,rb,p.canonical(manifest))): path.write_bytes(data)
        photo=base/"private-original.png";photo.write_bytes(PHOTO)
        args=[v for flag,path in zip(("--history","--canonical","--results","--manifest"),files)
              for v in (flag,str(path))]
        return args,files,photo

    def invoke(self,args,*,ci=False):
        out,err=io.StringIO(),io.StringIO()
        with patch.dict(os.environ,{"GITHUB_ACTIONS":"true" if ci else "false"}):
            with redirect_stdout(out),redirect_stderr(err):
                rc=p.main(args)
        return rc,out.getvalue(),err.getvalue()

    def assert_rejected(self,receipt):
        self.assertEqual(receipt,(1,"","RESTORATION_PLAN_REJECTED\n"))

    def test_exclusive_private_output_and_sanitized_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            args,files,photo=self.inputs(tmp)
            target=Path(tmp)/"private-planned.json"
            with patch.object(p,"__file__",str(Path(tmp)/"public-code"/"planner.py"),create=True):
                call=args+["--out",str(target)]
                self.assertEqual(self.invoke(call),(0,"RESTORATION_PLAN_ONLY count=1 apply_allowed=false\n",""))
                self.assertTrue(target.is_file())
                content=target.read_bytes()
                self.assertFalse(p.strict_json(content)["apply_allowed"])
                if os.name=="posix":
                    self.assertEqual(stat.S_IMODE(target.stat().st_mode)&0o077,0)
                self.assert_rejected(self.invoke(call))
                self.assertEqual(target.read_bytes(),content)
                for source in files+[photo]:
                    with self.subTest(source=source.name):
                        before=source.read_bytes()
                        self.assert_rejected(self.invoke(args+["--out",str(source)]))
                        self.assertEqual(source.read_bytes(),before)
                link=Path(tmp)/"private-link.json"
                link.symlink_to(target)
                self.assert_rejected(self.invoke(args+["--out",str(link)]))
                self.assertTrue(link.is_symlink())
                self.assertEqual(target.read_bytes(),content)

    def test_invalid_input_ci_and_private_path_not_disclosed(self):
        with tempfile.TemporaryDirectory() as tmp:
            args,files,photo=self.inputs(tmp)
            target=Path(tmp)/"private-plan.json"
            with patch.object(p,"__file__",str(Path(tmp)/"public-code"/"planner.py"),create=True):
                call=args+["--out",str(target)]
                self.assert_rejected(self.invoke(args)) # missing explicit output
                self.assert_rejected(self.invoke(call+["--private-unknown-file","private-sensitive-id"]))
                self.assert_rejected(self.invoke(call,ci=True))
                self.assertFalse(target.exists())
                content=files[0].read_bytes()
                files[0].write_bytes(content+b" ")
                self.assert_rejected(self.invoke(call))
                self.assertFalse(target.exists())
                files[0].write_bytes(content)
                photo.write_bytes(PHOTO+b"changed")
                self.assert_rejected(self.invoke(call))
                self.assertFalse(target.exists())
                photo.write_bytes(PHOTO)
                with patch.object(p,"MAX_MANIFEST_BYTES",1):
                    self.assert_rejected(self.invoke(call))
                    self.assertFalse(target.exists())
                checkout=Path(tmp)/"public-code"
                checkout.mkdir()
                inside=checkout/"private-plan.json"
                self.assert_rejected(self.invoke(args+["--out",str(inside)]))
                self.assertFalse(inside.exists())

class PrivateCliPureTests(unittest.TestCase):
    def test_exclusive_flags_and_no_output_to_checkout_or_inputs(self):
        from unittest.mock import MagicMock
        from types import SimpleNamespace
        file_handle=MagicMock()
        fd=99
        target=Path("/private-review/new-plan.json")
        with patch.object(p,"__file__","/public-code/planner.py",create=True), \
             patch.object(Path,"resolve",lambda self,strict=False:self), \
             patch.object(Path,"is_symlink",return_value=False), \
             patch.object(p.os,"open",return_value=fd) as op, \
             patch.object(p.os,"fstat",return_value=SimpleNamespace(st_dev=1,st_ino=2)), \
             patch.object(p.os,"fdopen",return_value=file_handle):
            p.write_plan_exclusive(target,{"apply_allowed":False},{Path("/private-review/input.json")})
            op.assert_called_once_with(target,p.os.O_WRONLY|p.os.O_CREAT|p.os.O_EXCL,0o600)
            self.assertEqual(p.strict_json(file_handle.__enter__.return_value.write.call_args.args[0]),
                             {"apply_allowed":False})
            for path,inputs in ((Path("/public-code/private-plan.json"),set()),(target,{target})):
                with self.assertRaises(p.PlanError):
                    p.write_plan_exclusive(path,{},inputs)
            self.assertEqual(op.call_count,1)

    def test_main_redacts_exception_and_invalid_arguments(self):
        for exc in (ValueError("private-secret-row"),OSError("private-sensitive-path")):
            out,err=io.StringIO(),io.StringIO()
            with patch.object(p,"run_cli",side_effect=exc),redirect_stdout(out),redirect_stderr(err):
                self.assertEqual(p.main([]),1)
            self.assertEqual(out.getvalue(),"")
            self.assertEqual(err.getvalue(),"RESTORATION_PLAN_REJECTED\n")

if __name__=="__main__":
    unittest.main()
