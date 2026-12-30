#!/usr/bin/env python3
"""PropLine observed player-prop adapter.

One bounded bulk sport request where possible. Optional: no network call unless
PROPLINE_API_KEY is configured.
"""
from __future__ import annotations
import math, os, re
from datetime import datetime
from typing import Any, Dict, List
import requests
from prop_hunter_provider_status import ProviderAccessError, check_provider_access

API_BASE=os.getenv("PROPLINE_API_BASE","https://api.prop-line.com/v1").rstrip("/")
API_KEY=os.getenv("PROPLINE_API_KEY","").strip()
TIMEOUT=max(3,min(10,int(os.getenv("PH_PROPLINE_TIMEOUT","6"))))
SPORT_KEYS={"MLB":"baseball_mlb","NBA":"basketball_nba","WNBA":"basketball_wnba","NFL":"americanfootball_nfl","NHL":"icehockey_nhl","NCAAB":"basketball_ncaab","NCAAF":"americanfootball_ncaaf"}
MARKETS={
 "MLB":["batter_hits","batter_total_bases","batter_home_runs","batter_rbis","batter_runs_scored","pitcher_strikeouts"],
 "NBA":["player_points","player_rebounds","player_assists","player_threes","player_points_rebounds_assists"],
 "WNBA":["player_points","player_rebounds","player_assists","player_threes","player_points_rebounds_assists"],
 "NFL":["player_pass_yds","player_pass_tds","player_rush_yds","player_receptions","player_reception_yds","player_anytime_td"],
 "NHL":["player_points","player_goals","player_assists","player_shots_on_goal","player_goalie_saves"],
 "NCAAB":["player_points","player_rebounds","player_assists","player_threes"],
 "NCAAF":["player_pass_yds","player_pass_tds","player_rush_yds","player_receptions","player_reception_yds","player_anytime_td"],
}
def configured(): return bool(API_KEY)
def _f(v):
    try:
        x=float(v); return x if math.isfinite(x) else None
    except Exception: return None
def _decimal(v):
    x=_f(v)
    if x is None or x==0: return None
    if x>=100: return round(1+x/100,4)
    if x<=-100: return round(1+100/abs(x),4)
    if 1.01<x<=50: return round(x,4)
    return None
def _norm_market(v): return re.sub(r"[^a-z0-9]+","_",str(v or "").lower()).strip("_") or "player_prop"
def _events(payload):
    if isinstance(payload,list): return [x for x in payload if isinstance(x,dict)]
    if isinstance(payload,dict):
        for k in ("data","events","items"):
            if isinstance(payload.get(k),list): return [x for x in payload[k] if isinstance(x,dict)]
        if payload.get("bookmakers"): return [payload]
    return []
# Keep source data in an explicitly non-authoritative namespace. These are
# provider-returned fields, not independently verified bookmaker receipts.
# outcome_id identifies a mutable outcome, not a unique observed price.
_UPSTREAM_FIELDS = {
    "event": ("id", "sport_key", "commence_time", "home_team_id", "away_team_id",
              "home_team_key", "away_team_key", "espn_event_id", "mlb_game_pk",
              "live", "completed", "is_outright"),
    "book": ("key", "book_event_id", "pregame_only"),
    "market": ("key", "description", "team", "period", "line_type",
               "last_update", "suspended_at"),
    "outcome": ("name", "description", "player_id", "outcome_id",
                "book_outcome_id", "book_fixture_id", "book_market_id", "player_team",
                "point", "price", "price_decimal",
                "last_seen_at", "last_change_at", "book_updated_at",
                "line_type", "dfs_odds_type", "payout_multiplier",
                "decided"),
}
def _upstream_fields(ev, book, market, out):
    result = {}
    for level, source in (("event", ev), ("book", book), ("market", market), ("outcome", out)):
        values = {}
        for field in _UPSTREAM_FIELDS[level]:
            if field not in source:
                continue
            value = source[field]
            if value is None or type(value) in (str, int, bool) or (
                    type(value) is float and math.isfinite(value)):
                values[field] = value
        # Preserve explicitly reported retired event IDs as provenance only.
        # Never use them to merge fixtures or promote an observed quote here.
        if level == "event":
            aliases = source.get("merged_from_event_ids")
            if type(aliases) is list and len(aliases) <= 32 and all(
                    type(v) is str and 0 < len(v) <= 128 for v in aliases
                    ) and len(aliases) == len(set(aliases)):
                values["merged_from_event_ids"] = list(aliases)
        if values:
            result[level] = values
    return result

# The generic sportsbook-prop adapter cannot represent pick'em entry
# payouts, periods, or in-play availability. Keep them out without inventing
# evidence for legacy payloads that omit flags.
_DFS_BOOKS = frozenset({"prizepicks", "sleeper", "dabble", "parlayplay",
                        "pick6", "underdog"})
def _not_false_when_present(obj, key):
    return key in obj and obj[key] is not False

def _source_timestamp(value):
    if type(value) is not str:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return parsed if parsed.utcoffset() is not None else None
    except (ValueError, TypeError, OverflowError):
        return None

def _unsafe_source_outcome(ev, book, market, out, bk):
    if bk.strip().lower() in _DFS_BOOKS:
        return True
    if any(_not_false_when_present(ev, flag) for flag in ("live", "completed", "is_outright")):
        return True
    if _not_false_when_present(book, "pregame_only"):
        return True
    # Provider documents null for full game; non-null means a period.
    if market.get("period") is not None or market.get("suspended_at") is not None:
        return True
    if any(out.get(field) is not None for field in ("dfs_odds_type", "payout_multiplier", "decided")):
        return True
    # PropLine's own consumer rule: last_seen_at older than last_update
    # means the selection was not offered on the latest delivery. A newer
    # sighting also contradicts this snapshot; do not guess which is valid.
    last_seen = _source_timestamp(out.get("last_seen_at"))
    last_market = _source_timestamp(market.get("last_update"))
    if ("last_seen_at" in out and last_seen is None or
            "last_update" in market and last_market is None):
        return True
    return last_seen is not None and last_market is not None and last_seen != last_market

def parse_payload(payload: Any,sport: str)->List[Dict[str,Any]]:
    rows=[]
    for ev in _events(payload):
        eid=str(ev.get("id") or ev.get("event_id") or ev.get("eventId") or ""); home=str(ev.get("home_team") or ev.get("home") or ""); away=str(ev.get("away_team") or ev.get("away") or ""); start=str(ev.get("commence_time") or ev.get("start_time") or ev.get("date") or "")
        books=ev.get("bookmakers") or []
        if isinstance(books,dict): books=[{"key":k,**(v if isinstance(v,dict) else {"markets":v})} for k,v in books.items()]
        for book in books if isinstance(books,list) else []:
            if not isinstance(book,dict): continue
            bk=str(book.get("key") or book.get("name") or "propline").lower(); markets=book.get("markets") or []
            if isinstance(markets,dict): markets=[{"key":k,"outcomes":v} for k,v in markets.items()]
            for market in markets if isinstance(markets,list) else []:
                if not isinstance(market,dict): continue
                mk=_norm_market(market.get("key") or market.get("name"))
                for out in market.get("outcomes") or []:
                    if not isinstance(out,dict): continue
                    if _unsafe_source_outcome(ev,book,market,out,bk): continue
                    name=str(out.get("name") or out.get("side") or "").lower(); direction="under" if name in {"under","no"} or "under" in name else "over" if name in {"over","yes"} or "over" in name else ""
                    if not direction: continue
                    player=str(out.get("description") or out.get("player_name") or out.get("player") or "").strip(); line=_f(out.get("point") if out.get("point") is not None else out.get("line"))
                    if line is None and name in {"yes","no"}: line=.5
                    price=_decimal(out.get("price") if out.get("price") is not None else out.get("odds"))
                    if not player or line is None or not price: continue
                    rows.append({"source":"propline","bookmaker":bk,"sport":sport,"league":sport,"source_event_id":eid,"event_id":eid,"commence_time":start,"home_team":home,"away_team":away,"player_name":player,"market":mk,"market_key":mk,"direction":direction,"line":float(line),"odds_decimal":price,"selection":str(out.get("name") or direction.title()),"raw":{"resolution":out.get("resolution"),"actual_value":out.get("actual_value"),"propline_upstream_v1":_upstream_fields(ev,book,market,out)}})
    return rows
def fetch_propline_props(sport: str)->List[Dict[str,Any]]:
    sport=str(sport or "").upper(); sk=SPORT_KEYS.get(sport)
    if not API_KEY or not sk: return []
    try:
        r=requests.get(f"{API_BASE}/sports/{sk}/odds",params={"markets":",".join(MARKETS.get(sport,[])),"includeBookIds":"true"},headers={"X-API-Key":API_KEY,"Accept":"application/json","User-Agent":"PROP-HUNTER/13.10"},timeout=TIMEOUT)
        check_provider_access(r)
        if r.status_code == 404: return []
        r.raise_for_status(); return parse_payload(r.json(),sport)
    except ProviderAccessError:
        raise
    except Exception: return []
