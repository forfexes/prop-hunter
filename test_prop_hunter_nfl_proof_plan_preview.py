import unittest
from copy import deepcopy
from datetime import date
from test_prop_hunter_nfl_fixture_proof import _pair, NAMES
from prop_hunter_nfl_proof_plan_preview import preview, Refused
import prop_hunter_nfl_proof_plan_preview as w
from pathlib import Path
from unittest.mock import patch
from tempfile import TemporaryDirectory
import json
import hashlib
import io
from contextlib import redirect_stdout

def cases():
    s,f=_pair()
    s["id"]=100
    return [s],[f],[{"id":100,"game_id":s["game_id"],"player_id":s["raw"]["player_id"],"normalized_name":s["normalized_name"]}]
def run(s,f,a):
    return preview(s,f,a,lookup=(2026,NAMES),today=date(2026,12,30))
class Tests(unittest.TestCase):
    def test_data_binds_digest(self):
        s,f,a=cases(); p=run(s,f,a)
        self.assertEqual(len(p["rows"]),1)
        s[0]["passing_yards"]=f[0]["passing_yards"]=250.0
        self.assertNotEqual(p["digest"],run(s,f,a)["digest"])
    def test_bad_structural_proof(self):
        for key,value in [("fixture_final",False),("fixture_final",1),("fixture_athlete_name_unique",False),
                          ("fixture_home_away",{}),("start_time_utc","2026-12-25T21:30:00"),("start_time_utc","2026-12-26T21:30:00+00:00")]:
            s,f,a=cases(); f[0]["raw"][key]=value
            with self.subTest(key=key,value=value),self.assertRaises(Refused): run(s,f,a)
    def test_non_target_conflict_changes_digest(self):
        s,f,a=cases(); p=run(s,f,a); f.append({"game_id":"other","normalized_name":"other","value":1})
        self.assertNotEqual(p["digest"],run(s,f,a)["digest"])
        self.assertEqual(run(s,f,a)["digest"],run(s,list(reversed(f)),a)["digest"])
    def test_duplicate_and_race(self):
        s,f,a=cases(); s[0]["passing_yards"]=250.0
        with self.assertRaises(Refused): run(s,f,a)
        s,f,a=cases(); f.append(deepcopy(f[0]))
        with self.assertRaises(Refused): run(s,f,a)
    def test_bad_schedule(self):
        for key,value in [("completed",False),("status","LIVE"),("home_score",-1),("game_date","2026-12-24")]:
            s,f,a=cases()
            s[0]["raw"]["fixture_completed_schedule"][key]=value
            f[0]["raw"]["fixture_completed_schedule"][key]=value
            with self.subTest(key=key),self.assertRaises(Refused): run(s,f,a)

    def test_local_cli_hash_same_bytes_and_no_clobber(self):
        s,f,a=cases()
        with TemporaryDirectory() as td:
            files=[Path(td)/name for name in ("stored.json","fresh.json","allow.json")]
            for p,data in zip(files,(s,f,a)): p.write_text(json.dumps(data))
            args = [z for name,p in zip(("stored","fresh","allow"),files) for z in ("--"+name,str(p))]
            dest=Path(td)/"plan.json"
            with patch.object(w,"reviewed_team_lookup",return_value=(2026,NAMES)), patch.object(w,"datetime", wraps=w.datetime) as dt:
                dt.now.return_value=w.date(2026,12,30)
                # datetime.now returns a datetime-like object supporting .date().
                from datetime import datetime, timezone
                dt.now.return_value=datetime(2026,12,30,tzinfo=timezone.utc)
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(w.main(args+["--out",str(dest)]),0)
                    self.assertEqual(w.main(args+["--out",str(files[0])]),2)
                    self.assertEqual(w.main(args+["--out",str(dest)]),2)
            out=json.loads(dest.read_text())
            self.assertTrue(out["applies_nothing"])
            self.assertEqual(out["rows"][0]["expected_row"],s[0])
            self.assertEqual(out["input_sha256"], {name:hashlib.sha256(p.read_bytes()).hexdigest() for name,p in zip(("stored","fresh","allow"),files)})
            self.assertEqual(json.loads(files[0].read_text()),s)
            with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()):
                w.main(args+["--apply"])
    def test_duplicate_json_keys(self):
        with TemporaryDirectory() as td:
            f=Path(td)/"bad.json"; f.write_text('{"id":1,"id":2}')
            with self.assertRaises(Refused): w._load(f)
    def test_max12_allowlist_and_full_evidence(self):
        s,f,a=cases(); p=run(s,f,a)
        for i in range(1,13):
            old,new=_pair(f"00-{i+1:07d}")
            old["id"]=100+i
            for r in (old,new):
                r["player_name"]=f"Player {i}";r["normalized_name"]=f"player {i}"
            s.append(old);f.append(new);a.append({"id":old["id"],"game_id":old["game_id"],"player_id":old["raw"]["player_id"],"normalized_name":old["normalized_name"]})
        with self.assertRaises(Refused): run(s,f,a)
        self.assertEqual(len(run(s,f,a[:12])["rows"]),12)
        self.assertNotEqual(p["digest"],run(s,f,a[:1])["digest"])
if __name__=="__main__": unittest.main()

