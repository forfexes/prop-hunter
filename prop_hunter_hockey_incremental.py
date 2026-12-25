"""Bounded hockey history reads and conservative fixture-local insert-only receipts."""
from collections import Counter
from datetime import date
import math
import re
from prop_hunter_shared_utils import select_rows,upsert_rows,norm_name

TABLE="prop_hunter_player_gamelogs"
KEY="sport,league,season,game_id,normalized_name"

def observed(value):
    if type(value) not in (str,int,float):
        return None
    if isinstance(value,str) and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?",value.strip()):
        return None
    try:
        v=float(value)
        return int(v) if math.isfinite(v) and v>=0 and v.is_integer() else None
    except (ValueError,TypeError,OverflowError):
        return None

def minutes(value):
    if not isinstance(value,str):
        return None
    m=re.fullmatch(r"([0-9]{1,3}):([0-5][0-9])",value.strip())
    if not m:
        return None
    seconds=int(m[1])*60+int(m[2])
    return round(seconds/60,4) if seconds>0 else None

def existing_rows(league,cutoff):
    return select_rows(TABLE,limit=None,filters={"league":league},
        minimums={"game_date":cutoff} if cutoff else None,
        columns="id,season,game_id,source_game_id,game_date,normalized_name,team,opponent,source,raw",
        order_by="id",strict=True)

def key(row):
    return row.get("season"),row.get("game_id"),row.get("normalized_name")

def local_receipt(row,require_proof=False):
    raw=row.get("raw")
    if not isinstance(raw,dict) or not all(row.get(k) for k in ("game_id","game_date","team","opponent","normalized_name")):
        return None
    if row["game_id"]!=row.get("source_game_id") or row["team"]==row["opponent"]:
        return None
    try:
        if date.fromisoformat(row["game_date"]).isoformat()!=row["game_date"]:
            return None
    except (ValueError,TypeError):
        return None
    source=row.get("source")
    if source=="shl_statnet_playerreport":
        m=re.fullmatch(r"\s*([0-9]+)\s+(.+)",str(raw.get("jersey_player") or ""))
        if not m or not raw.get("report_url"):
            return None
        jersey=m[1]
        if require_proof:
            game=re.fullmatch(r"SHL_([0-9]{8})_([A-Z0-9]{2,6})-([A-Z0-9]{2,6})",str(row["game_id"]))
            if not game or game[1]!=row["game_date"].replace("-",""):
                return None
            side=raw.get("side")
            if side not in ("home","away"):
                return None
            teams=(game[2],game[3]) if side=="home" else (game[3],game[2])
            expected=f"https://reports.statnet.se/shl/reports/{game[1]}-{game[2]}-{game[3]}-PlayerReport.pdf"
            if (row["team"],row["opponent"])!=teams or raw["report_url"]!=expected or norm_name(m[2])!=row["normalized_name"]:
                return None
    elif source in {"sihf_game_player_csv","sihf_game_goalie_csv"}:
        jersey=str(raw.get("jersey") or "")
        if not re.fullmatch(r"[0-9]+",jersey) or raw.get("side") not in {"home","away"} or not raw.get("sihf_name"):
            return None
        if require_proof:
            fixture=raw.get("fixture")
            if not isinstance(fixture,dict) or not re.fullmatch(r"[0-9]{14}",str(row["game_id"])):
                return None
            if fixture.get("game_id")!=row["game_id"] or fixture.get("date")!=row["game_date"]:
                return None
            teams=(fixture.get("home"),fixture.get("away")) if raw["side"]=="home" else (fixture.get("away"),fixture.get("home"))
            parts=str(raw["sihf_name"]).split()
            name=" ".join([parts[-1],*parts[:-1]]) if parts else ""
            if (row["team"],row["opponent"])!=teams or norm_name(name)!=row["normalized_name"]:
                return None
    else:
        return None
    # Jersey is only fixture-local evidence, not a durable athlete ID.
    return row["season"],row["game_id"],row["team"],int(jersey)

def new_candidates(rows,existing,keep=None):
    old_keys={key(row) for row in existing}
    old_receipts={local_receipt(row) for row in existing} - {None}
    ambiguous_existing={(row.get('season'),row.get('game_id')) for row in existing if local_receipt(row) is None}
    counts=Counter(row.get("normalized_name") for row in existing)
    keys=Counter(key(row) for row in rows)
    receipts=Counter(local_receipt(row,True) for row in rows)
    for row in rows:
        k=key(row); receipt=local_receipt(row,True)
        if (not receipt or keys[k]!=1 or receipts[receipt]!=1 or k in old_keys or receipt in old_receipts or k[:2] in ambiguous_existing
                or (keep is not None and counts[row["normalized_name"]]>=keep)):
            continue
        observed_minutes=row.get("minutes")
        if type(observed_minutes) not in (int,float) or not math.isfinite(observed_minutes) or observed_minutes<=0:
            continue
        counts[row["normalized_name"]]+=1
        yield {name:value for name,value in row.items() if value is not None}

def persist(rows):
    groups={}
    for row in rows:
        groups.setdefault(tuple(sorted(row)),[]).append(row)
    for group in groups.values():
        upsert_rows(TABLE,group,KEY,insert_only=True)
