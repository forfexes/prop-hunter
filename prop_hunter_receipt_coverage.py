"""Offline source/market/column inventory for already-obtained snapshot rows.

No requests, credentials, database connections, implicit current-time defaults,
provider access, publication, or raw-record output. A technical snapshot receipt
pass is not source authorization, a card admission, or settlement proof.
"""
from collections import Counter
import argparse
import json
import math
import sys

from prop_hunter_combo_prices import (
    _formula_datetime,
    captured_22bet_quote,
    captured_direct_snapshot_quote,
    verified_snapshot_observation,
)

# Deliberately bounded metadata vocabulary; do not echo unknown input labels
# (they may contain raw player names, IDs or arbitrary source payloads).
SPORTS=frozenset("nba wnba nfl nhl mlb ahl ncaab ncaaf euroleague".split())
BOOKS=frozenset(
    "22bet 1xbet megapari betandyou draftkings fanduel bovada betrivers "
    "pinnacle bet365 kambi unibet sportsgameodds opticodds oddspapi parlayapi "
    "propline oddsapi_io the_odds_api underdog prizepicks sleeper".split()
)
SOURCES=BOOKS | frozenset(
    "22bet_linefeed 1xbet_linefeed megapari_linefeed betandyou_linefeed "
    "draftkings_direct fanduel_direct bovada_direct betrivers_direct "
    "kambi_betrivers kambi_unibet cache_fallback".split()
)
MARKETS=frozenset(
    "points rebounds assists threes three_pointers threes_made blocks steals "
    "turnovers points_rebounds points_assists rebounds_assists points_rebounds_assists "
    "pr pa ra pra double_double triple_double passing_yards passing_touchdowns "
    "passing_tds rushing_yards receiving_yards receptions anytime_td touchdowns "
    "interceptions passing_interceptions rushing_attempts passing_attempts "
    "passing_completions shots_on_goal goals power_play_points blocked_shots "
    "hits goalie_saves saves hits_allowed hits_records home_runs total_bases "
    "rbis rbi strikeouts pitcher_strikeouts pitching_outs earned_runs walks "
    "batter_hits batter_total_bases batter_home_runs batter_rbis batter_strikeouts "
    "pitcher_hits_allowed pitcher_walks pitcher_earned_runs".split()
)
MAX_ROWS=100000
MAX_GROUPS=2048
MAX_INPUT_BYTES=64*1024*1024


def _label(value, choices):
    value=value.strip().lower() if isinstance(value,str) else ""
    return value if value in choices else "unknown"


def _text(v):
    return isinstance(v,str) and bool(v.strip())


def _scalar_id(v):
    return (isinstance(v,str) and bool(v.strip()) and len(v)<=256
            and v.strip().lower() not in {"none","null","unknown","n/a","0"}) or (
            type(v) is int and v>0)


def _num(v,low,strict=False):
    if v is None or isinstance(v,bool):
        return False
    try:
        v=float(v)
    except (ValueError,TypeError,OverflowError):
        return False
    return math.isfinite(v) and (v>low if strict else v>=low)


def _boolean(v):
    return type(v) is bool


def _valid_stamp(v):
    return _formula_datetime(v) is not None


def _get(row,path):
    obj=row
    for field in path.split("."):
        if not isinstance(obj,dict) or field not in obj:
            return False,None
        obj=obj[field]
    return True,obj


# A field is counted as available only under its explicit name. Source event
# IDs, player IDs and provider type identifiers are not canonical substitutes.
FIELDS={
    "source":_text, "bookmaker":_text, "sport":_text, "league":_text,
    "source_event_id":_scalar_id,"event_id":_scalar_id,"game_id":_scalar_id,
    "fixture_id":_scalar_id,"player_name":_text,"player_id":_scalar_id,
    "source_player_id":_scalar_id,"raw.player_id":_scalar_id,
    "raw.event_id":_scalar_id,"home_team":_text,"away_team":_text,
    "commence_time":_valid_stamp,"market_key":_text,"market":_text,
    "raw.type":_scalar_id,"source_market_id":_scalar_id,"raw.market_id":_scalar_id,
    "source_selection_id":_scalar_id,"raw.selection_id":_scalar_id,"raw.outcome_id":_scalar_id,
    "selection":_text,
    "direction":lambda v:isinstance(v,str) and v in {"over","under","yes","no"},
    "line":lambda v:_num(v,0),"odds_decimal":lambda v:_num(v,1,True),
    "observed_at":_valid_stamp,"snapshot_ts":_valid_stamp,
    "snapshot_id":_scalar_id,"quote_id":_scalar_id,
    "raw.direct_response_receipt_v1":lambda v:isinstance(v,dict) and bool(v),
    "raw.direct_response_receipt_v1.observed_at":_valid_stamp,
    "odds_observed":_boolean,"source_payload_observed":_boolean,
    "is_live":_boolean,"cache_fallback":_boolean,"status":_text,
    "card_eligible":_boolean,"settlement_supported":_boolean,
}


def _missing_value(value):
    return value is None or isinstance(value,str) and not value.strip()


def _gate_reason(row,clock):
    if not _num(row.get("line"),0) or not _num(row.get("odds_decimal"),1,True) or float(row["odds_decimal"])>=75:
        return "invalid_price_or_line"
    if any(not _text(row.get(k)) for k in ("player_name","market_key","home_team","away_team")) or not _scalar_id(row.get("source_event_id")):
        return "missing_selection_identity"
    if row["home_team"].strip().casefold()==row["away_team"].strip().casefold():
        return "conflicting_team_identity"
    kickoff=_formula_datetime(row.get("commence_time"))
    if kickoff is None:
        return "missing_or_invalid_kickoff"
    if kickoff<=clock or row.get("is_live") is True:
        return "not_pregame"
    if row.get("odds_observed") is not True:
        return "not_observed_odds"
    if not isinstance(row.get("direction"),str) or row["direction"] not in {"over","under"}:
        return "direction_outside_snapshot_gate"
    try:
        stamp=_formula_datetime(captured_22bet_quote(row,allow_cached=True) or
                                captured_direct_snapshot_quote(row,allow_cached=True))
    except (TypeError,ValueError,OverflowError):
        return "malformed_receipt"
    if stamp is None:
        return "missing_or_unrecognized_source_receipt"
    if stamp>clock or stamp>=kickoff:
        return "illegal_observation_time"
    if (clock-stamp).total_seconds()>12*3600:
        return "stale_observation"
    return "snapshot_gate_other_rejection"


def _flag(counts,value):
    counts["true" if value is True else "false" if value is False else "unknown"]+=1


def report(rows,*,now):
    """Return only bounded, aggregated metadata for supplied rows.

    'provided' is a nonempty value, not verification; 'valid_shape' applies a
    syntactic check only. 'snapshot_receipt_gate_pass' calls the existing exact
    current-pregame guard. Card/settlement flags are historical stored markers,
    not decisions by this auditor. No eligibility or rights are established.
    """
    clock=_formula_datetime(now)
    if clock is None:
        raise ValueError("An explicit timezone-aware reference clock is required")
    if not isinstance(rows,list) or len(rows)>MAX_ROWS:
        raise ValueError("Expected a bounded list of snapshot records")
    groups={}
    malformed=0
    for row in rows:
        if not isinstance(row,dict):
            malformed+=1
            continue
        key=(_label(row.get("source"),SOURCES),_label(row.get("bookmaker"),BOOKS),
             _label(row.get("sport"),SPORTS),_label(row.get("market_key"),MARKETS))
        if key not in groups:
            if len(groups)>=MAX_GROUPS:
                raise ValueError("Too many metadata groups")
            groups[key]={"rows":0,"columns":{k:Counter(present=0,provided=0,valid_shape=0) for k in FIELDS},
                "snapshot_receipt_gate_pass":0,"snapshot_receipt_gate_fail":0,
                "snapshot_gate_rejection_reasons":Counter(),"card_eligible_flag":Counter(true=0,false=0,unknown=0),
                "settlement_supported_flag":Counter(true=0,false=0,unknown=0)}
        group=groups[key]
        group["rows"]+=1
        for field,check in FIELDS.items():
            present,val=_get(row,field)
            counter=group["columns"][field]
            if present:
                counter["present"]+=1
            if present and not _missing_value(val):
                counter["provided"]+=1
                if check(val):
                    counter["valid_shape"]+=1
        try:
            accepted=verified_snapshot_observation(row,clock) is not None
        except (TypeError,ValueError,OverflowError):
            accepted=False
        if accepted:
            group["snapshot_receipt_gate_pass"]+=1
        else:
            group["snapshot_receipt_gate_fail"]+=1
            group["snapshot_gate_rejection_reasons"][_gate_reason(row,clock)]+=1
        _flag(group["card_eligible_flag"],row.get("card_eligible"))
        _flag(group["settlement_supported_flag"],row.get("settlement_supported"))
    result=[]
    for key,group in sorted(groups.items()):
        for counter in group["columns"].values():
            counter["missing_or_empty"]=group["rows"]-counter["provided"]
            counter["malformed"]=counter["provided"]-counter["valid_shape"]
        result.append(dict(zip(("source","bookmaker","sport","market"),key),**group))
    return {"reference_utc":clock.isoformat(),"input_rows":len(rows),"malformed_rows":malformed,
            "scope":"offline_technical_snapshot_gate_only",
            "publication_eligibility":"not_assessed",
            "source_authorization":"not_assessed",
            "groups":result}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--now",required=True,help="Explicit timezone-aware evaluation clock")
    args=parser.parse_args(argv)
    try:
        raw=sys.stdin.read(MAX_INPUT_BYTES+1)
        if len(raw.encode("utf-8"))>MAX_INPUT_BYTES:
            raise ValueError("Input too large")
        data=json.loads(raw)
        result=report(data,now=args.now)
    except (TypeError,ValueError,OverflowError,RecursionError):
        # Do not echo input, parser fragments, raw exception strings or rows.
        print("invalid input: bounded snapshot JSON and aware clock required",file=sys.stderr)
        return 2
    print(json.dumps(result,ensure_ascii=True,sort_keys=True,separators=(",",":")))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
