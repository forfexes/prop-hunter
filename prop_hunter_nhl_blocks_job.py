#!/usr/bin/env python3
"""Bounded targeted fallback for NHL blocks; dry-run unless explicitly enabled."""
from __future__ import annotations
import argparse
from datetime import datetime, timedelta
import os
from urllib.parse import urlsplit
import requests
from prop_hunter_nhl_blocks_fallback import blocks, fixture, key, reconcile, toi, TEAM
from prop_hunter_nhl_stat_preview import native, player_identity, game as native_game, retained_field_agrees
from prop_hunter_shared_utils import table_supabase_client

TABLE = "prop_hunter_player_gamelogs"
# This job operates on Prop Hunter only, never on the user's other databases.
HOST = "mqfulzyocsycbxodgaqn.supabase.co"
BASE = "https://api.bigballsdata.com"
FINAL_LIMIT = 90


def response(session, path, params=None):
    r = session.get(BASE + path, params=params, timeout=12, allow_redirects=False)
    if r.status_code != 200:
        raise RuntimeError(f"Big Balls HTTP {r.status_code}")
    payload = r.json()
    if not isinstance(payload, dict):
        raise ValueError("Unexpected provider envelope")
    return payload


def load_games(session, date1, date2):
    out = []
    for dt in sorted({date1, date2}):
        raw = response(session, "/v1/matches", dict(sport="hockey",league="nhl",date=dt,limit=50))
        rows = raw.get("data", [])
        if isinstance(rows,dict):
            rows=rows.get("matches",[])
        if not isinstance(rows,list):
            raise ValueError("Unexpected schedule shape")
        out.extend(rows)
    return out


def read_game(db, game, day):
    results=db.table(TABLE).select(
        "id,game_id,source_game_id,game_date,player_name,team,opponent,toi,source,blocked_shots,raw"
    ).eq("league","NHL").eq("game_id",game).eq("game_date",day).limit(FINAL_LIMIT+1).execute()
    rows = results.data or []
    if len(rows)>FINAL_LIMIT:
        raise ValueError("Unexpected player row budget")
    return rows


def _native_donor_identity(row):
    raw = row.get("raw")
    gid = str(row.get("game_id") or "")
    day = row.get("game_date")
    own, opp = row.get("team"), row.get("opponent")
    pid = player_identity(row)
    seconds = toi(row.get("toi"))
    if (row.get("source") != "nhl_official_api" or not pid or not isinstance(raw, dict)
            or not native_game(gid, day) or native(row.get("source_game_id"), 10) != gid
            or native(raw.get("source_player_id"), 7) != pid
            or native(raw.get("gameId"), 10) != gid or raw.get("gameDate") != day
            or raw.get("teamAbbrev") != own or raw.get("opponentAbbrev") != opp
            or any(native(raw[k],10) != gid for k in ("game_id", "source_game_id") if k in raw)
            or ("game_date" in raw and raw["game_date"] != day)
            or ("team" in raw and raw["team"] != own)
            or ("opponent" in raw and raw["opponent"] != opp)
            or not seconds or toi(raw.get("toi")) != seconds
            or row.get("didNotPlay") is True or raw.get("didNotPlay") is True
            or ("gameState" in raw and raw["gameState"] not in ("OFF", "FINAL"))):
        return None
    return gid, day, own, opp, pid, seconds


def plan_existing(games, away, home):
    """No inferred copies: existing donors need one exact native measured peer."""
    inventory = {}
    for row in games:
        inventory.setdefault((key(row.get("player_name")), row.get("team")), []).append(row)
    primary = [r for r in games if r.get("source") == "nhl_official_api" and r.get("team") in (away, home)
               and r.get("opponent") == (home if r.get("team") == away else away)]
    target = [r for r in primary if r.get("blocked_shots") is None]
    known, unresolved = {}, []
    for row in target:
        peers = inventory[(key(row.get("player_name")), row.get("team"))]
        donors = [p for p in peers if p.get("blocked_shots") is not None]
        if not donors:
            unresolved.append(row)
            continue
        # Preserve the existing no-provider-fallback rule for every key with
        # a pre-existing observation, even if its provenance is inadequate.
        if len(peers) != 2 or len(donors) != 1:
            continue
        donor = donors[0]
        identity = _native_donor_identity(row)
        n = blocks(donor["blocked_shots"])
        if not identity or _native_donor_identity(donor) != identity or n is None:
            continue
        gid, day, own, opp, pid, seconds = identity
        raw = donor["raw"]
        receipt = raw.get("nhl_boxscore_blocks")
        if raw.get("blockedShots") is None and receipt is None:
            continue
        if not retained_field_agrees(raw, "blocked_shots", n, (gid, day, own, pid), {own, opp}):
            continue
        if receipt is not None and (receipt.get("opponent") != opp or toi(receipt.get("toi")) != seconds):
            continue
        if not retained_field_agrees(row["raw"], "blocked_shots", n, (gid, day, own, pid), {own, opp}):
            continue
        target_receipt = row["raw"].get("nhl_boxscore_blocks")
        if target_receipt is not None and (target_receipt.get("opponent") != opp or toi(target_receipt.get("toi")) != seconds):
            continue
        rid = row.get("id")
        if type(rid) is int and rid > 0:
            known[rid] = n
    return primary, target, known, unresolved


def provider_matches(inventory, unresolved, candidates, game):
    eligible = {r.get("id") for r in unresolved}
    return {rid: n for rid, n in reconcile(inventory, candidates, game).items() if rid in eligible}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("official_game_id")
    p.add_argument("game_day",help="Official game date")
    p.add_argument("expected_start",help="Verified scheduled start, including timezone")
    p.add_argument("away",choices=TEAM)
    p.add_argument("home",choices=TEAM)
    a=p.parse_args()
    if urlsplit(os.getenv("SUPABASE_URL","")).hostname!=HOST:
        raise SystemExit("Wrong or missing Prop Hunter Supabase project")
    db=table_supabase_client(TABLE)
    if db is None:
        raise SystemExit("Prop Hunter database connection unavailable")
    start=datetime.fromisoformat(a.expected_start.replace("Z","+00:00"))
    if not start.tzinfo:
        raise SystemExit("Scheduled start requires timezone")
    from datetime import date, timezone
    gd=date.fromisoformat(a.game_day)
    utc=start.astimezone(timezone.utc).date()
    if not 0<=(utc-gd).days<=1:
        raise SystemExit("Scheduled start does not belong to the requested game day")
    games=read_game(db,a.official_game_id,a.game_day)
    primary,target,known,unresolved=plan_existing(games,a.away,a.home)
    changes={**known}
    provider={}
    if unresolved:
        token=os.getenv("BIGBALLS_API_KEY","").strip()
        if not token:
            raise SystemExit("Big Balls fallback credential unavailable")
        with requests.Session() as sess:
            sess.headers["Authorization"]="Bearer "+token
            found=fixture(load_games(sess,gd.isoformat(),utc.isoformat()),TEAM[a.away],TEAM[a.home],a.expected_start)
            if not found:
                raise SystemExit("No unique completed provider fixture with exact start")
            payload=response(sess,"/v1/stored/matches/"+found+"/stats")
            box=payload.get("data",{})
            if not isinstance(box,dict) or not isinstance(box.get("players"),list):
                raise SystemExit("No usable player rows")
            provider=provider_matches(games,unresolved,box["players"],a.official_game_id)
            changes.update(provider)
    print(f"NHL blocks: missing={len(target)} existing_source_matches={len(known)} fallback_matches={len(provider)} unresolved={len(target)-len(changes)}",flush=True)


if __name__=="__main__":
    main()
