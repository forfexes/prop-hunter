#!/usr/bin/env python3
"""Bounded targeted fallback for NHL blocks; dry-run unless explicitly enabled."""
from __future__ import annotations
import argparse
from datetime import datetime, timedelta
import os
from urllib.parse import urlsplit
import requests
from prop_hunter_nhl_blocks_fallback import blocks, fixture, key, reconcile, TEAM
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
        "id,game_id,game_date,player_name,team,opponent,toi,source,blocked_shots"
    ).eq("league","NHL").eq("game_id",game).eq("game_date",day).limit(FINAL_LIMIT+1).execute()
    rows = results.data or []
    if len(rows)>FINAL_LIMIT:
        raise ValueError("Unexpected player row budget")
    return rows


def guarded_apply(db, changes, local, game, day):
    confirmed=not_changed=0
    for rid,n in sorted(changes.items()):
        hit=local[rid]
        q=db.table(TABLE).update({"blocked_shots":n}).eq("id",rid).eq("league","NHL")
        q=q.eq("source","nhl_official_api").eq("game_id",game).eq("game_date",day)
        q=q.eq("player_name",hit["player_name"]).eq("team",hit["team"]).eq("toi",hit["toi"])
        reply=q.is_("blocked_shots","null").execute()
        if not reply.data:
            not_changed+=1
            continue
        if len(reply.data)!=1:
            raise RuntimeError("Unexpected write receipt")
        reread=db.table(TABLE).select("id,blocked_shots").eq("id",rid).limit(2).execute().data or []
        if len(reread)!=1 or reread[0].get("id")!=rid or blocks(reread[0].get("blocked_shots"))!=n:
            raise RuntimeError("NHL blocks readback failed")
        confirmed+=1
    return confirmed,not_changed


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("official_game_id")
    p.add_argument("game_day",help="Official game date")
    p.add_argument("expected_start",help="Verified scheduled start, including timezone")
    p.add_argument("away",choices=TEAM)
    p.add_argument("home",choices=TEAM)
    p.add_argument("--apply",action="store_true")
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
    existing={}
    for row in games:
        if row.get("blocked_shots") is not None:
            existing.setdefault((key(row.get("player_name")),row.get("team")),set()).add(row["blocked_shots"])
    primary=[r for r in games if r.get("source")=="nhl_official_api" and r.get("team") in (a.away,a.home)
             and r.get("opponent")==(a.home if r.get("team")==a.away else a.away)]
    target=[r for r in primary if r.get("blocked_shots") is None]
    local={r["id"]:r for r in target}
    known={r["id"]:next(iter(v)) for r in target
           if len(v:=existing.get((key(r["player_name"]),r["team"]),set()))==1
           and blocks(next(iter(v))) is not None}
    unresolved=[r for r in target if (key(r.get("player_name")),r.get("team")) not in existing]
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
            provider=reconcile(unresolved,box["players"],a.official_game_id)
            changes.update(provider)
    print(f"NHL blocks: missing={len(target)} existing_source_matches={len(known)} fallback_matches={len(provider)} unresolved={len(target)-len(changes)}",flush=True)
    if a.apply:
        confirmed,skipped=guarded_apply(db,changes,local,a.official_game_id,a.game_day)
        print(f"NHL blocks written_and_read_back={confirmed} unchanged_on_write={skipped}",flush=True)


if __name__=="__main__":
    main()
