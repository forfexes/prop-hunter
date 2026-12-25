"""Offline reconciliation of explicitly supplied namespace evidence, not a backfill.

Input is authorized, normalized evidence already in the operator's possession.
This checker tests structural consistency, never authenticates its provenance,
accesses providers, writes records, discloses values, or determines publication.

Input JSON object:
* snapshots: normalized stored snapshots, source/bookmaker/sport/snapshot_id,
  native source_event_id, raw.player_id/raw.type, ordered homes/aways, kickoff,
  exact selection/side/line/decimal price and original snapshot_ts.
* fixture_links: source scope/event, explicit official namespace/event/team IDs,
  source and official ordered team labels, exact source/official starts/status.
* athlete_links: source scope/event/athlete ID, explicit official namespace,
  event/athlete/team/opponent IDs and source/official athlete labels.
* market_links: source scope/native market and group IDs, original and semantic
  market keys, direction, full-game period and explicit overtime policy.
* quote_receipts: source scope/snapshot/event/athlete/market/group/outcome IDs,
  exact observed selection/price/line/time, source kickoff and issued timestamp.
All evidence records require an evidence_id, evidence_kind, evidence_namespace,
and explicit evidence_verified marker. Fixture, athlete and semantic crosswalk
proof must name a distinct namespace. These supplied claims are never
independently authenticated; see synthetic tests for the exact schema.
"""
import argparse
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
import json
import sys

from prop_hunter_receipt_coverage import (
    BOOKS, SOURCES, SPORTS, MARKETS, MAX_ROWS, MAX_GROUPS, MAX_INPUT_BYTES, _label,
)
from prop_hunter_combo_prices import _formula_datetime

LINK_KIND={"fixture_links":"fixture_crosswalk","athlete_links":"athlete_crosswalk",
           "market_links":"market_contract","quote_receipts":"issued_outcome_receipt"}
PLACEHOLDERS={"unknown","none","null","n/a","na","0","model","estimated"}


def ident(v):
    if type(v) is int:
        return str(v) if v>0 else None
    return v if isinstance(v,str) and 0<len(v)<=256 and v==v.strip() and v.lower() not in PLACEHOLDERS else None


def text(v):
    return v if isinstance(v,str) and 0<len(v)<=256 and v==v.strip() and v.lower() not in PLACEHOLDERS else None


def clock(v):
    return _formula_datetime(v)


def num(v,minimum,strict=False):
    if isinstance(v,bool):
        return None
    try:
        n=Decimal(str(v))
        return n if n.is_finite() and (n>minimum if strict else n>=minimum) else None
    except (InvalidOperation,ValueError,TypeError):
        return None


def source_key(r):
    if not isinstance(r,dict):
        return None
    s,b,sp=(text(r.get(k)) for k in ("source","bookmaker","sport"))
    return (s.lower(),b.lower(),sp.upper()) if s and b and sp and sp.lower() in SPORTS else None


def fields_key(r,*fields):
    key=source_key(r)
    values=tuple(ident(r.get(f)) for f in fields) if key else ()
    return key+values if key and all(values) else None


def snapshot_key(row):
    return fields_key(row,"snapshot_id")


def _receipt_key(row):
    return snapshot_key(row)


def evidence(record,kind,namespace_key,*,independent):
    # These assertions describe the operator's supplied evidence, not an
    # independently verified external source or authorization decision.
    namespace=text(record.get("evidence_namespace"))
    return (record.get("evidence_kind")==kind and record.get("evidence_verified") is True
            and ident(record.get("evidence_id")) and namespace and
            (namespace.casefold() not in namespace_key[:2] if independent else namespace.casefold()==namespace_key[0]))


def _fingerprint(record):
    try:
        return json.dumps(record,sort_keys=True,separators=(",",":"),allow_nan=False)
    except (ValueError,TypeError,OverflowError):
        return None


class Index:
    """Track invalid/conflicting copies before choosing any evidence."""
    def __init__(self,records,keyfn):
        self.rows={}
        self.fingerprint={}
        self.conflicts=set()
        self.unkeyed=0
        self.all_rows=[]
        for r in records:
            key=keyfn(r)
            if key is None:
                self.unkeyed+=1
                continue
            self.all_rows.append((key,r))
            mark=_fingerprint(r)
            if mark is None:
                self.conflicts.add(key)
                continue
            if key in self.fingerprint and self.fingerprint[key]!=mark:
                self.conflicts.add(key)
            self.fingerprint.setdefault(key,mark)
            self.rows.setdefault(key,r)

    def get(self,key):
        if key is None:
            return None,"missing_native_key"
        if key in self.conflicts:
            return None,"conflicting_evidence"
        if key not in self.rows:
            return None,"missing_evidence"
        return self.rows[key],None


def _one_to_one(index,mapper):
    """Conflicting explicit native-to-official IDs block both sides."""
    forward,reverse=defaultdict(set),defaultdict(set)
    for key,r in index.all_rows:
        pair=mapper(key,r)
        if pair:
            src,official=pair
            forward[src].add(official)
            reverse[official].add(src)
    for key,r in index.all_rows:
        pair=mapper(key,r)
        if pair and (len(forward[pair[0]])!=1 or len(reverse[pair[1]])!=1):
            index.conflicts.add(key)


def _fixture_map(k,r):
    namespace=text(r.get("official_namespace"));official=ident(r.get("official_event_id"))
    if namespace and official:
        return k,(*k[:3],namespace,official)
    return None


def _athlete_map(k,r):
    namespace=text(r.get("official_namespace"));official=ident(r.get("official_athlete_id"))
    if namespace and official:
        # The native athlete ID is global within the supplied source/sport;
        # team membership evidence is scoped separately to that exact fixture.
        return (*k[:3],k[-1]),(*k[:3],namespace,official)
    return None


def _receipt_identity_conflicts(index):
    contracts=defaultdict(set)
    owners=defaultdict(set)
    for sk,r in index.all_rows:
        ids=tuple(ident(r.get(f)) for f in ("source_event_id","source_quote_id","source_athlete_id",
                   "source_market_id","source_market_group_id"))
        if not all(ids):
            continue
        key=(*sk[:3],ids[0],ids[1]); line=num(r.get("line"),0)
        side=r.get("direction")
        if line is None or not isinstance(side,str):
            continue
        contracts[key].add((*ids[2:],side,line))
        owners[key].add(sk)
    for key,values in contracts.items():
        if len(values)!=1:
            index.conflicts.update(owners[key])


def _validate_fixture(row,record):
    key=source_key(row)
    if not evidence(record,"fixture_crosswalk",key,independent=True):
        return "missing_independent_fixture_proof"
    namespace=text(record.get("official_namespace"))
    oid=ident(record.get("official_event_id"))
    home=ident(record.get("official_home_team_id"));away=ident(record.get("official_away_team_id"))
    if not (namespace and namespace.casefold() not in key[:2] and oid and home and away and home!=away
            and record.get("official_status") in ("scheduled","live","final")):
        return "missing_official_fixture_identity"
    if ((row.get("game_id") is not None and ident(row["game_id"])!=oid) or
            (row.get("official_namespace") is not None and row["official_namespace"]!=namespace)):
        return "existing_official_fixture_conflict"
    h,a=row.get("home_team"),row.get("away_team")
    if (not text(h) or not text(a) or h.casefold()==a.casefold() or
          record.get("source_home_team")!=h or record.get("source_away_team")!=a or
          not text(record.get("official_home_team")) or not text(record.get("official_away_team")) or
          record["official_home_team"].casefold()==record["official_away_team"].casefold()):
        return "ordered_team_conflict"
    start=clock(row.get("commence_time"))
    if not start or clock(record.get("source_start"))!=start or clock(record.get("official_start"))!=start:
        return "fixture_start_conflict"
    return None


def _validate_athlete(row,record,fixture):
    key=source_key(row)
    if not evidence(record,"athlete_crosswalk",key,independent=True):
        return "missing_independent_athlete_proof"
    if not fixture:
        return "fixture_link_required"
    if (record.get("official_namespace")!=fixture.get("official_namespace") or
          ident(record.get("official_event_id"))!=ident(fixture.get("official_event_id")) or
          not ident(record.get("official_athlete_id")) or
          not text(record.get("official_player_name")) or not text(row.get("player_name")) or
          record.get("source_player_name")!=row["player_name"]):
        return "athlete_or_fixture_identity_conflict"
    if row.get("official_player_id") is not None and ident(row["official_player_id"])!=ident(record["official_athlete_id"]):
        return "existing_official_athlete_conflict"
    team=ident(record.get("official_team_id"));opponent=ident(record.get("official_opponent_id"))
    h,a=(ident(fixture.get(k)) for k in ("official_home_team_id","official_away_team_id"))
    if not team or not opponent or (team,opponent) not in ((h,a),(a,h)):
        return "athlete_team_membership_unproved"
    # If the snapshot already has source team labels, preserve contradictions.
    team_label=fixture.get("source_home_team") if team==h else fixture.get("source_away_team")
    opponent_label=fixture.get("source_away_team") if team==h else fixture.get("source_home_team")
    for k,expected in (("team",team_label),("opponent",opponent_label)):
        if row.get(k) is not None and row.get(k)!=expected:
            return "athlete_team_membership_conflict"
    return None


def _validate_market(row,record):
    key=source_key(row)
    if not evidence(record,"market_contract",key,independent=True):
        return "missing_independent_market_proof"
    if not (ident(record.get("source_market_group_id")) and text(record.get("market_original"))
            and text(record.get("official_stat")) and record.get("market_key")==row.get("market_key")
            and isinstance(row.get("market_key"),str) and row["market_key"].lower() in MARKETS
            and record.get("official_stat")==row["market_key"]
            and isinstance(row.get("direction"),str) and row["direction"] in {"over","under","yes","no"}
            and record.get("direction")==row["direction"] and record.get("period")=="full_game"
            and record.get("overtime_policy") in ("included","excluded","not_applicable")):
        return "market_semantics_unproved"
    raw=row.get("raw") if isinstance(row.get("raw"),dict) else {}
    for value in (row.get("market_group"),raw.get("group")):
        if value is not None and ident(value)!=ident(record["source_market_group_id"]):
            return "market_semantics_conflict"
    if row.get("market_original") is not None and row["market_original"]!=record["market_original"]:
        return "market_semantics_conflict"
    return None


def _validate_receipt(row,record,market):
    key=source_key(row)
    if not evidence(record,"issued_outcome_receipt",key,independent=False):
        return "missing_native_receipt_proof"
    raw=row.get("raw") if isinstance(row.get("raw"),dict) else {}
    for field,value in (("source_event_id",row.get("source_event_id")),("source_athlete_id",raw.get("player_id")),
                        ("source_market_id",raw.get("type"))):
        observed=ident(value)
        if not observed or ident(record.get(field))!=observed:
            return "native_receipt_identity_conflict"
    qid=ident(record.get("source_quote_id"))
    group=ident(record.get("source_market_group_id"))
    if (not qid or not group or (raw.get("quote_id") is not None and ident(raw["quote_id"])!=qid)
            or (row.get("quote_id") is not None and ident(row["quote_id"])!=qid)):
        return "missing_or_conflicting_native_quote_id"
    if ((market and group!=ident(market.get("source_market_group_id"))) or
            any(value is not None and ident(value)!=group for value in (row.get("market_group"),raw.get("group")))):
        return "receipt_market_group_conflict"
    original=record.get("market_original")
    if (not text(original) or (market and original!=market.get("market_original")) or
            (row.get("market_original") is not None and row["market_original"]!=original)):
        return "receipt_market_semantics_conflict"
    if not text(row.get("selection")) or record.get("selection")!=row["selection"]:
        return "receipt_selection_conflict"
    side=row.get("direction")
    line=num(row.get("line"),0);price=num(row.get("odds_decimal"),1,True)
    if (not isinstance(side,str) or side not in {"over","under","yes","no"} or record.get("direction")!=side
          or line is None or (side in {"yes","no"} and line!=Decimal(".5")) or price is None or price>=75 or num(record.get("line"),0)!=line or
          num(record.get("odds_decimal"),1,True)!=price):
        return "receipt_selection_conflict"
    start=clock(row.get("commence_time"));stamp=clock(row.get("snapshot_ts"))
    actual=clock(record.get("observed_at"));issued=clock(record.get("issued_at"))
    if (not start or not stamp or not actual or not issued or actual!=stamp or
          not issued<=actual<start or clock(record.get("source_start"))!=start or
          (row.get("observed_at") is not None and clock(row["observed_at"])!=actual)):
        return "receipt_observation_clock_conflict"
    price_type=row.get("price_type")
    if (row.get("odds_observed") is not True or row.get("is_live") is True or record.get("odds_observed") is not True
            or row.get("price_estimated") is True or (isinstance(price_type,str) and price_type.casefold() in {"estimated","synthetic","model","calculated","formula"})):
        return "missing_observed_pregame_receipt"
    return None


def _stage(index,key,validator):
    record,reason=index.get(key)
    if reason:
        return None,reason
    reason=validator(record)
    return (None,reason) if reason else (record,None)


def report(payload,*,now):
    """Aggregate only. Consistency depends on operator-supplied proof."""
    ref=clock(now)
    if not ref or not isinstance(payload,dict):
        raise ValueError("Explicit aware clock and bounded evidence object required")
    keys=("snapshots",*LINK_KIND)
    if any(not isinstance(payload.get(k,[]),list) or len(payload.get(k,[]))>MAX_ROWS for k in keys) or (
            sum(len(payload.get(k,[])) for k in keys)>MAX_ROWS):
        raise ValueError("Evidence exceeds limit")
    snapshots=payload.get("snapshots",[])
    fidx=Index(payload.get("fixture_links",[]),lambda r:fields_key(r,"source_event_id"))
    aidx=Index(payload.get("athlete_links",[]),lambda r:fields_key(r,"source_event_id","source_athlete_id"))
    midx=Index(payload.get("market_links",[]),lambda r:fields_key(r,"source_market_id"))
    qidx=Index(payload.get("quote_receipts",[]),_receipt_key)
    sidx=Index(snapshots,snapshot_key)
    _one_to_one(fidx,_fixture_map)
    _one_to_one(aidx,_athlete_map)
    _receipt_identity_conflicts(qidx)
    groups={}
    seen_snapshots=set()
    malformed=0
    stages=("fixture","athlete","market","receipt")
    for row in snapshots:
        if not isinstance(row,dict):
            malformed+=1
            continue
        label=(_label(row.get("source"),SOURCES),_label(row.get("bookmaker"),BOOKS),
               _label(row.get("sport"),SPORTS),_label(row.get("market_key"),MARKETS))
        if label not in groups:
            if len(groups)>=MAX_GROUPS:
                raise ValueError("Too many metadata groups")
            groups[label]=dict(rows=0,evaluated_rows=0,duplicate_snapshot_copies=0,consistent={s:0 for s in stages},missing={s:0 for s in stages},
                 stage_reasons={s:Counter() for s in stages},all_evidence_consistent=0,
                 current_window_consistent=0,noncurrent_window=0,current_window_reasons=Counter())
        g=groups[label];g["rows"]+=1
        sk=snapshot_key(row)
        if sk is not None and sk in seen_snapshots:
            g["duplicate_snapshot_copies"]+=1
            continue
        if sk is not None:
            seen_snapshots.add(sk)
        g["evaluated_rows"]+=1
        if sk is None or sk in sidx.conflicts:
            reason="missing_snapshot_identity" if sk is None else "conflicting_snapshot_identity"
            for s in stages:
                g["missing"][s]+=1;g["stage_reasons"][s][reason]+=1
            continue
        raw=row.get("raw") if isinstance(row.get("raw"),dict) else {}
        fx,fr=_stage(fidx,fields_key(row,"source_event_id"),lambda x:_validate_fixture(row,x))
        aid=ident(raw.get("player_id"));etype=ident(raw.get("type"))
        event=ident(row.get("source_event_id"));source=source_key(row)
        ak=source+(event,aid) if source and event and aid else None
        mk=source+(etype,) if source and etype else None
        au,ar=_stage(aidx,ak,lambda x:_validate_athlete(row,x,fx))
        ma,mr=_stage(midx,mk,lambda x:_validate_market(row,x))
        re,rr=_stage(qidx,sk,lambda x:_validate_receipt(row,x,ma))
        reasons=(fr,ar,mr,rr)
        for s,reason in zip(stages,reasons):
            if reason:
                g["missing"][s]+=1;g["stage_reasons"][s][reason]+=1
            else:
                g["consistent"][s]+=1
        if not any(reasons):
            g["all_evidence_consistent"]+=1
            start=clock(row["commence_time"]);stamp=clock(row["snapshot_ts"])
            if stamp>ref:
                reason="observation_after_reference"
            elif start<=ref or fx.get("official_status")!="scheduled":
                reason="fixture_no_longer_pregame"
            elif (ref-stamp).total_seconds()>12*3600:
                reason="stale_receipt"
            else:
                reason=None
            if reason:
                g["noncurrent_window"]+=1;g["current_window_reasons"][reason]+=1
            else:
                g["current_window_consistent"]+=1
    result=[dict(zip(("source","bookmaker","sport","market"),k),**v) for k,v in sorted(groups.items())]
    return {"reference_utc":ref.isoformat(),"input_rows":len(snapshots),"malformed_rows":malformed,
        "scope":"supplied_namespace_evidence_consistency_only","source_authorization":"not_assessed",
        "publication_eligibility":"not_assessed","evidence_authenticity":"not_independently_verified",
        "input_evidence_counts":{k:{"unique_keyed":len(i.rows),"conflicting_keys":len(i.conflicts),"malformed_keys":i.unkeyed}
             for k,i in (("fixture_links",fidx),("athlete_links",aidx),("market_links",midx),("quote_receipts",qidx))},
        "groups":result}


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--now",required=True)
    args=p.parse_args(argv)
    try:
        raw=sys.stdin.read(MAX_INPUT_BYTES+1)
        if len(raw.encode("utf-8"))>MAX_INPUT_BYTES:
            raise ValueError("Input exceeds limit")
        result=report(json.loads(raw),now=args.now)
    except (TypeError,ValueError,OverflowError,RecursionError):
        print("invalid bounded evidence input or reference clock",file=sys.stderr)
        return 2
    print(json.dumps(result,sort_keys=True,separators=(",",":")))
    return 0


if __name__=="__main__":
    raise SystemExit(main())
