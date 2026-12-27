"""Offline preview ONLY; inputs are untrusted exports, not authentic-source proof.

A matching digest identifies the exact supplied evidence, not its freshness,
completeness, or authorization. This module cannot write to the database.
"""
import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo
from prop_hunter_nfl_proof_repair import plan_proof_repairs
from prop_hunter_shared_utils import norm_name
from prop_hunter_results_nfl import PROOF_KEYS, fixture_proof, reviewed_team_lookup

PLAN_VERSION = "nfl_proof_plan_v2"
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_ROWS = 12
MAX_INPUT_ROWS = 10000
_GAME = re.compile(r"[0-9]{4}_[0-9]{2}_[A-Z]+_[A-Z]+")
_PLAYER = re.compile(r"[0-9]{2}-[0-9]{7}")
_ID = re.compile(r"[1-9][0-9]{0,18}")


class Refused(ValueError):
    pass


def canonical(value):
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    except (TypeError, ValueError):
        raise Refused("non-canonical evidence") from None


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def _valid_proof(row, season, names, today):
    raw = row.get("raw")
    if not isinstance(raw, dict):
        return False
    gid = row.get("game_id")
    m = _GAME.fullmatch(gid) if isinstance(gid, str) else None
    sched = raw.get("fixture_completed_schedule")
    if not m or not isinstance(sched, dict) or not isinstance(names, dict):
        return False
    _, _, away, home = m.group(0).split("_")
    if (row.get("source") != "nflreadpy" or row.get("league") != "NFL"
            or row.get("source_game_id") != m.group(0) or raw.get("game_id") != m.group(0)
            or sched.get("game_id") != m.group(0) or (sched.get("away"), sched.get("home")) != (away, home)
            or away == home or row.get("team") not in (home, away) or raw.get("team") != row["team"]
            or row.get("opponent") != (away if row["team"] == home else home)
            or sched.get("game_date") != row.get("game_date")
            or not isinstance(raw.get("player_id"), str) or not _PLAYER.fullmatch(raw["player_id"])
            or not isinstance(row.get("player_name"), str) or not norm_name(row["player_name"])
            or row.get("normalized_name") != norm_name(row["player_name"])
            or (raw.get("normalized_name") is not None and raw["normalized_name"] != row["normalized_name"])
            or (raw.get("game_date") is not None and raw["game_date"] != row["game_date"])
            or (raw.get("opponent_team") is not None and raw["opponent_team"] != row["opponent"])
            or raw.get("fixture_final") is not True or raw.get("fixture_athlete_name_unique") is not True
            or sched.get("game_type") not in {"REG", "WC", "DIV", "CON", "SB", "POST"}
            or sched.get("status") not in (None, "FINAL", "COMPLETED", "POST")
            or (sched.get("completed") is not None and sched["completed"] is not True)
            or any(type(sched.get(k)) is not int or sched[k] < 0 for k in ("away_score", "home_score"))):
        return False
    try:
        day = date.fromisoformat(row["game_date"])
        kickoff = datetime.fromisoformat(raw["start_time_utc"].replace("Z","+00:00"))
        if (kickoff.tzinfo is None or kickoff.utcoffset() is None or kickoff.utcoffset().total_seconds() != 0
                or kickoff.astimezone(ZoneInfo("America/New_York")).date() != day or day >= today):
            return False
    except (KeyError, ValueError, TypeError, AttributeError):
        return False
    expected = fixture_proof(sched, row["team"], names, season)
    return (set(expected) == set(PROOF_KEYS)
            and canonical(expected) == canonical({k: raw.get(k) for k in PROOF_KEYS}))


def preview(stored_rows, fresh_rows, allow, *, lookup=None, today=None):
    # The optional arguments are for deterministic offline fixtures only.
    today = today or datetime.now(timezone.utc).date()
    season, names = lookup if lookup is not None else reviewed_team_lookup()
    for records in (stored_rows, fresh_rows):
        if not isinstance(records, list) or not 1 <= len(records) <= MAX_INPUT_ROWS or any(not isinstance(r,dict) for r in records):
            raise Refused("invalid evidence list")
        canonical(records)
        if any(not isinstance(r.get("game_id"),str) or not isinstance(r.get("normalized_name"),str) for r in records):
            raise Refused("missing or malformed evidence identity")
    if not isinstance(allow,list) or not 1 <= len(allow) <= MAX_ROWS:
        raise Refused("invalid allowlist")
    # Bind explicit allowlist to IDs as well as actual native identity.
    seen_ids, pairs, exact = set(), set(), {}
    for a in allow:
        if not isinstance(a,dict) or set(a)!={"id","game_id","normalized_name","player_id"}:
            raise Refused("invalid allowlist fields")
        rid=a["id"]
        if (type(rid) not in (int,str) or not _ID.fullmatch(str(rid)) or not isinstance(a["game_id"],str)
                or not _GAME.fullmatch(a["game_id"]) or not isinstance(a["player_id"],str)
                or not _PLAYER.fullmatch(a["player_id"]) or not isinstance(a["normalized_name"],str)
                or not a["normalized_name"] or a["normalized_name"] != a["normalized_name"].strip()):
            raise Refused("invalid allowlist identity")
        pair=(a["game_id"],a["normalized_name"])
        if str(rid) in seen_ids or pair in pairs:
            raise Refused("duplicate allowlist")
        seen_ids.add(str(rid)); pairs.add(pair); exact[pair]=a
    ids=[str(r["id"]) for r in stored_rows if r.get("id") is not None]
    if len(ids)!=len(set(ids)):
        raise Refused("duplicate stored IDs")
    def pair(r):
        return r.get("game_id"),r.get("normalized_name")
    old=[r for r in stored_rows if pair(r) in pairs]
    new=[r for r in fresh_rows if pair(r) in pairs]
    if len(old)!=len(pairs) or len(new)!=len(pairs) or {pair(r) for r in old}!=pairs or {pair(r) for r in new}!=pairs:
        raise Refused("missing or duplicate matching evidence")
    for r in old:
        a=exact[pair(r)]
        if str(r.get("id"))!=str(a["id"]) or not isinstance(r.get("raw"),dict) or r["raw"].get("player_id")!=a["player_id"]:
            raise Refused("stored identity mismatch")
    for r in new:
        if not _valid_proof(r,season,names,today):
            raise Refused("invalid structural terminal proof")
    result=plan_proof_repairs(old,new)
    if result["conflicts"] or result["already_proven"] or result["no_fresh_observation"] or len(result["plans"])!=len(allow):
        raise Refused("planner refused")
    old_by={pair(r):r for r in old}; new_by={pair(r):r for r in new}
    plans=[]
    for p in result["plans"]:
        k=tuple(p["key"][:2]); r=old_by[k]; f=new_by[k]
        if set(p["raw_patch"])!=set(PROOF_KEYS)|{"fixture_completed_schedule"}:
            raise Refused("non-additive patch")
        plans.append({"id":str(r["id"]),"key":list(p["key"]),"expected_row":r,"fresh_observation":f,
                      "raw_patch":p["raw_patch"],"raw_after":p["raw_after"]})
    plans.sort(key=lambda p:int(p["id"]))
    # Fingerprint all supplied snapshots (including non-target observations and duplicates),
    # approval lookup and date, and full proposed patch. Never report raw publicly.
    evidence={"version":PLAN_VERSION,"stored":sorted(stored_rows,key=canonical),"fresh":sorted(fresh_rows,key=canonical),
              "allow":sorted(allow,key=canonical),"lookup":[season,names], "today":today.isoformat(),"plans":plans}
    return {"version":PLAN_VERSION,"rows":plans,"digest":digest(evidence),
            "input_provenance":"unverified: completeness, origin and freshness not established",
            "applies_nothing":True,"status":"OFFLINE_PREVIEW_UNVERIFIED_PROVENANCE"}

def _unique_object(pairs):
    obj = {}
    for key, val in pairs:
        if key in obj:
            raise Refused("duplicate JSON key")
        obj[key] = val
    return obj


def _load(path):
    with open(path, "rb") as fh:
        data = fh.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise Refused("input exceeds preview file limit")
    value = json.loads(data.decode("utf-8"), object_pairs_hook=_unique_object)
    return value, hashlib.sha256(data).hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    for name in ("stored", "fresh", "allow"):
        ap.add_argument("--" + name, type=Path, required=True)
    ap.add_argument("--out", type=Path, help="optional NEW local JSON file")
    args = ap.parse_args(argv)
    try:
        names = ("stored", "fresh", "allow")
        inputs = [_load(getattr(args, name)) for name in names]
        plan = preview(*(i[0] for i in inputs))
        plan["input_sha256"] = {name: item[1] for name, item in zip(names, inputs)}
        if args.out:
            # Exclusive local creation; do not replace any existing file, including inputs.
            with open(args.out, "x", encoding="utf-8") as fh:
                fh.write(canonical(plan))
        print(f"NFL proof preview: rows={len(plan['rows'])} digest={plan['digest']} provenance=UNVERIFIED no apply mode")
        return 0
    except (Refused, OSError, UnicodeError, TypeError, ValueError, RecursionError):
        print("REFUSED: invalid, conflicting, or unavailable local evidence/output")
        return 2


if __name__ == "__main__":
    sys.exit(main())
