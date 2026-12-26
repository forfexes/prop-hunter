import csv
import hashlib
import io
import unittest
from copy import deepcopy
from prop_hunter_puck_nightly_audit import audit_export, TABLES

def pack(rows):
    out = {}
    for name, columns in TABLES.items():
        stream = io.StringIO(newline="")
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows[name])
        out[name] = stream.getvalue().encode()
    return out

def synthetic():
    # Synthetic IDs and metrics; schema mirrors publisher, not actual NHL data.
    fixture = dict(game_id="2026029999",date="2026-12-19",game_type="2",
                   start_utc="2026-12-20T00:00:00Z",end_utc="2026-12-20T03:00:00Z")
    games = [dict(fixture,home="AAA",away="BBB",ending="REG",
                  away_score="",home_score="",away_sog="",home_sog="",away_xg="",home_xg="")]
    group = {"games": games, "skater-game-xg": [],"goalie-game-gsax": []}
    for j, (team,opp,home) in enumerate((("AAA","BBB","true"),("BBB","AAA","false"))):
        for i in range(18):
            row = dict(fixture,season="20262027",player_id=str(9000000+j*100+i),name=f"Person {j}-{i}",
                       team=team,opponent=opp,home=home,position="C",unblocked_shots="4",ixg="0.4",
                       unblocked_shots_5v5="2",ixg_5v5="0.25",unblocked_shots_power_play="1",
                       ixg_power_play="0.1",high_danger_shots="1",high_danger_ixg="0.15",
                       on_ice_xgf_5v5="0.1",on_ice_xga_5v5="0.025",on_ice_xg_share_5v5="0.8")
            group["skater-game-xg"].append(row)
        group["goalie-game-gsax"].append(dict(fixture,season="20262027",player_id=str(9000500+j),
            name=f"Goalie {j}",team=team,opponent=opp,home=home,unblocked_shots_faced="30",
            xga="2.123",gsax="-0.877",unblocked_shots_faced_5v5="25",xga_5v5="1.5",
            gsax_5v5="-0.5",high_danger_shots_faced="4",high_danger_xga="0.8",high_danger_gsax="-0.2"))
    return group

def pinned(data):
    return {k:hashlib.sha256(v).hexdigest() for k,v in data.items()}

def audit(data,**kwargs):
    return audit_export(data,snapshot_at="2026-12-21T10:00:00Z",model_version="synthetic",**kwargs)

class TestExport(unittest.TestCase):
    def test_valid_structure_and_pit_gate(self):
        raw = synthetic()
        data = pack(raw)
        identity = tuple(raw["skater-game-xg"][0][k] for k in ("game_id","player_id","date","start_utc",
                                                        "end_utc","team","opponent","home"))
        target="2026-12-22T00:00:00Z"
        result = audit(data)
        self.assertEqual(result["counts"]["games"],1)
        self.assertEqual(result["counts"]["skater-game-xg"],36)
        self.assertEqual(result["counts"]["goalie-game-gsax"],2)
        self.assertEqual(result["settlement_eligible"],0)
        self.assertEqual(audit(data, target_start=target,verified_memberships=[identity])["counts"]["pit_candidate"],0)
        self.assertEqual(audit(data, target_start=target,pinned_hashes=pinned(data))["counts"]["pit_candidate"],0)
        self.assertEqual(audit(data, target_start=target,pinned_hashes=pinned(data),verified_memberships=[identity])["counts"]["pit_candidate"],1)
        self.assertEqual(audit(data, target_start="2026-12-21T10:00:00Z",pinned_hashes=pinned(data),verified_memberships=[identity])["counts"]["pit_candidate"],0)
        with self.assertRaises(ValueError):
            audit(data,pinned_hashes=dict(pinned(data),games="wrong"))
    def test_missing_end_and_shift_chart(self):
        raw=synthetic()
        for cohort in raw.values():
            for row in cohort:
                row["end_utc"]=""
        fields=("on_ice_xgf_5v5","on_ice_xga_5v5","on_ice_xg_share_5v5")
        raw["skater-game-xg"][0].update(dict.fromkeys(fields,""))
        raw["skater-game-xg"][1].update(dict(zip(fields,("0","0",""))))
        raw["skater-game-xg"][2].update(dict(zip(fields,("0.01","0.02","0.3448"))))
        data=pack(raw)
        result=audit(data,pinned_hashes=pinned(data),target_start="2026-12-22T00:00:00Z")
        self.assertEqual(result["counts"]["missing_end"],38)
        self.assertEqual(result["counts"]["missing_shift"],1)
        self.assertEqual(result["counts"]["undefined_share"],1)
        self.assertEqual(result["counts"]["pit_candidate"],0)
    def test_invalid_row_cases(self):
        for table, field, value in (
            ("skater-game-xg","team","ZZZ"),("skater-game-xg","home","false"),
            ("skater-game-xg","player_id","NaN"),("skater-game-xg","date","2026-12-20"),
            ("skater-game-xg","start_utc","2026-12-20T00:01:00Z"),
            ("skater-game-xg","end_utc",""),("skater-game-xg","game_id","2026029998"),
            ("skater-game-xg","season","20252026"),("skater-game-xg","ixg","NaN"),
            ("skater-game-xg","unblocked_shots","-1"),("skater-game-xg","ixg_5v5","99"),
            ("skater-game-xg","high_danger_ixg","0.01"),("skater-game-xg","on_ice_xg_share_5v5","0.1"),
            ("skater-game-xg","on_ice_xg_share_5v5",""),("skater-game-xg","on_ice_xgf_5v5",""),
            ("goalie-game-gsax","gsax","10"),("goalie-game-gsax","unblocked_shots_faced","0"),
            ("games","ending","PRE"),("games","end_utc","2026-12-22T00:00:00Z")):
            with self.subTest(table=table,field=field):
                raw=synthetic()
                raw[table][0][field]=value
                with self.assertRaises(ValueError):
                    audit(pack(raw))
    def test_invalid_cohorts(self):
        for kind in ("duplicate","cross_role","missing_skater","missing_goalie","missing_game","empty"):
            with self.subTest(kind=kind):
                raw=synthetic()
                if kind=="duplicate":raw["skater-game-xg"].append(deepcopy(raw["skater-game-xg"][0]))
                elif kind=="cross_role":raw["goalie-game-gsax"][0]["player_id"]=raw["skater-game-xg"][0]["player_id"]
                elif kind=="missing_skater":raw["skater-game-xg"].pop()
                elif kind=="missing_goalie":raw["goalie-game-gsax"].pop()
                elif kind=="missing_game":raw["games"]=[]
                else:raw={k:[] for k in TABLES}
                with self.assertRaises(ValueError):
                    audit(pack(raw))

if __name__ == "__main__":
    unittest.main()
