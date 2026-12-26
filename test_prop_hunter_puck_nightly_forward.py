import unittest
from copy import deepcopy
from datetime import date,timedelta
from prop_hunter_puck_nightly_forward import (snapshot_context,admit_forward,_admit_forward_context,git_blob,identity)
from test_prop_hunter_puck_nightly_audit import synthetic,pack

PUBLISHED="2026-12-20T10:00:00Z"
DECISION="2026-12-21T20:00:00Z"
TARGET={"game_id":"2026029998","game_type":"2","date":"2026-12-21",
        "start_utc":"2026-12-22T00:00:00Z","home":"AAA","away":"BBB"}
COMMIT="a"*40
KEY=("skater","9000000")

def fifteen():
    all_rows={"games":[],"skater-game-xg":[],"goalie-game-gsax":[]}
    for i in range(15):
        d=date(2026,12,1)+timedelta(days=i)
        for kind, group in synthetic().items():
            for row in group:
                row.update(game_id=str(2026029000+i),date=d.isoformat(),
                           start_utc=(d+timedelta(days=1)).isoformat()+"T00:00:00Z",end_utc="")
                all_rows[kind].append(row)
    return all_rows

def receipts(data):
    return {identity(row) for row in data["skater-game-xg"] if row["player_id"]==KEY[1]}

def frozen(data, membership=None, blobs=None):
    exports=pack(data)
    return snapshot_context(exports,snapshot_commit=COMMIT,
        pinned_git_blobs=blobs if blobs is not None else {k:git_blob(v) for k,v in exports.items()},
        published_at=PUBLISHED,model_version="synthetic",verified_memberships=receipts(data) if membership is None else membership)

def roster():
    members=[]
    for i,team in enumerate(("AAA","BBB")):
        members.extend({"player_id":str(9000000+i*100+j),"role":"skater","team":team} for j in range(18))
        members.extend({"player_id":str(9000500+i*100+j),"role":"goalie","team":team} for j in range(2))
    return {"game_id":TARGET["game_id"],"observed_at":DECISION,"complete":True,"members":members}

def admit(ctx,**changes):
    args=dict(decision_at=DECISION,target_fixture=TARGET,target_roster=roster(),
        verified_latest_windows={"observed_at":DECISION,"complete":True,
                                 "windows":{KEY:ctx["features"][KEY]["window"]}},
        freshness_limit_hours=48)
    args.update(changes)
    return _admit_forward_context(ctx,**args)

class TestForward(unittest.TestCase):
    def test_frozen_context_and_forward_only(self):
        data=fifteen()
        ctx=frozen(data)
        self.assertEqual(set(ctx["features"]),{KEY})
        self.assertEqual(ctx["features"][KEY]["values_l15"]["ixg"],0.4)
        accepted=admit(ctx)
        exports=pack(data)
        public=admit_forward(exports,snapshot_commit=COMMIT,
            pinned_git_blobs={k:git_blob(v) for k,v in exports.items()},
            published_at=PUBLISHED,model_version="synthetic",verified_memberships=receipts(data),
            decision_at=DECISION,target_fixture=TARGET,target_roster=roster(),
            verified_latest_windows={"observed_at":DECISION,"complete":True,
                                     "windows":{KEY:ctx["features"][KEY]["window"]}},
            freshness_limit_hours=48)
        self.assertEqual(public,accepted)
        self.assertEqual(set(accepted),{KEY})
        self.assertEqual(accepted[KEY]["settlement_eligible"],0)
        self.assertEqual(accepted[KEY]["purpose"],"forward_shadow_only")
        self.assertEqual(admit(ctx,freshness_limit_hours=12),{})
        self.assertEqual(admit(ctx,decision_at="2026-12-22T00:00:00Z"),{})
        self.assertEqual(admit(ctx,decision_at="2026-12-19T00:00:00Z"),{})
    def test_missing_latest_or_revision_never_substitute(self):
        data=fifteen()
        proof=receipts(data)
        newest=next(x for x in data["skater-game-xg"] if x["game_id"]=="2026029014" and x["player_id"]==KEY[1])
        proof.remove(identity(newest))
        self.assertEqual(frozen(data,proof)["features"],{})
        old_blobs={k:git_blob(v) for k,v in pack(data).items()}
        newest["ixg"]="0.401"
        with self.assertRaises(ValueError):frozen(data,blobs=old_blobs)
    def test_per_stat_complete_window(self):
        data=fifteen()
        row=next(x for x in data["skater-game-xg"] if x["game_id"]=="2026029014" and x["player_id"]==KEY[1])
        for field in ("on_ice_xgf_5v5","on_ice_xga_5v5","on_ice_xg_share_5v5"):row[field]=""
        ctx=frozen(data)
        self.assertEqual(ctx["features"][KEY]["values_l15"]["ixg"],0.4)
        self.assertNotIn("on_ice_xg_share_5v5",ctx["features"][KEY]["values_l15"])
    def test_require_current_independent_roster_and_windows(self):
        ctx=frozen(fifteen())
        basic={"observed_at":DECISION,"complete":True,"windows":{KEY:ctx["features"][KEY]["window"]}}
        for proof in (dict(basic,complete=False),dict(basic,windows={}),dict(basic,observed_at=PUBLISHED),
                      dict(basic,windows={KEY:ctx["features"][KEY]["window"][1:]}),
                      dict(basic,windows={KEY:tuple(reversed(ctx["features"][KEY]["window"]))})):
            self.assertEqual(admit(ctx,verified_latest_windows=proof),{})
        for r in (dict(roster(),complete=False),dict(roster(),observed_at="2026-12-22T00:00:00Z"),
                  dict(roster(),members=roster()["members"][:-1]),
                  dict(roster(),members=roster()["members"]+[roster()["members"][0]])):
            self.assertEqual(admit(ctx,target_roster=r),{})

if __name__=="__main__":
    unittest.main()
