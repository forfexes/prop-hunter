"""Bounded ESPN NFL settlement fallback. Missing observations stay missing."""
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
import math
import re
from prop_hunter_shared_utils import http_json, norm_name, log
from prop_hunter_scan_dates import select_scan_dates

BASE='https://site.api.espn.com/apis/site/v2/sports/football/nfl/'

def timestamp(value):
    try:
        d=datetime.fromisoformat(str(value).replace('Z','+00:00'))
        return d.astimezone(timezone.utc) if d.tzinfo else None
    except (ValueError,TypeError):return None

def final(event):
    status=(event.get('status') or {}).get('type') or {}
    return status.get('completed') is True and status.get('state')=='post'

def pick_start(p):
    raw=p.get('raw') if isinstance(p.get('raw'),dict) else {}
    return timestamp(p.get('commence_time') or raw.get('commence_time'))

def event_matches(event,p):
    start=timestamp(event.get('date'))
    if not start:return False
    quoted=pick_start(p)
    if quoted and abs((start-quoted).total_seconds())>900:return False
    raw=p.get('raw') if isinstance(p.get('raw'),dict) else {}
    hint=str(p.get('game') or raw.get('game') or '')
    parts=re.split(r'\s+(?:@|vs\.?|at)\s+',hint,flags=re.I)
    if len(parts)!=2:return quoted is not None
    day=str(p.get('date') or p.get('sent_date') or '')[:10]
    if not quoted and day not in {start.date().isoformat(),start.astimezone(ZoneInfo('America/New_York')).date().isoformat()}:return False
    comps=(event.get('competitions') or [{}])[0].get('competitors') or []
    aliases=[]
    for comp in comps:
        team=comp.get('team') or {}
        aliases.append({norm_name(team.get(k) or '') for k in ('displayName','shortDisplayName','abbreviation')} |
                       {norm_name(str(team.get('abbreviation') or '')+' '+str(team.get('name') or ''))})
    return len(aliases)==2 and any(norm_name(parts[0]) in aliases[i] and norm_name(parts[1]) in aliases[1-i] for i in (0,1))

from prop_hunter_td_parse import producer_fields, td_count

def number(value):
    try:
        x=float(str(value).replace(',',''))
        return x if math.isfinite(x) else None
    except (ValueError,TypeError):return None

MAP={
 'passing':{'YDS':'passing_yards','TD':'passing_touchdowns','INT':'interceptions'},
 'rushing':{'YDS':'rushing_yards','CAR':'rushing_attempts','TD':'rushing_touchdowns'},
 'receiving':{'YDS':'receiving_yards','REC':'receptions','TGTS':'targets','TD':'receiving_touchdowns'},
 'defensive':{'TOT':'tackles'},
}

def summary_rows(summary,event,wanted):
    # Recheck the official event status in the summary itself.
    header=summary.get('header') or {}
    competitions=header.get('competitions') or []
    if str(header.get('id') or '')!=str(event.get('id')) or not competitions or not final(competitions[0]):return []
    start=timestamp(event.get('date'))
    observed=timestamp(competitions[0].get('date'))
    if not start or not observed or abs((start-observed).total_seconds())>900:return []
    athletes={}; names={}; conflicts=set()
    adverse_ids=set()
    # Inventory explicit non-participation before category/stat filtering.
    # An unsupported category can still contradict an active athlete record.
    for team in (summary.get('boxscore') or {}).get('players') or []:
        for group in team.get('statistics') or []:
            for athlete in group.get('athletes') or []:
                info=athlete.get('athlete') or {}; aid=str(info.get('id') or '')
                nk=norm_name(info.get('displayName') or '')
                if not aid or athlete.get('didNotPlay') is not True:continue
                if nk in wanted:names.setdefault(nk,set()).add(aid)
                adverse_ids.add(aid)
    for team in (summary.get('boxscore') or {}).get('players') or []:
        for group in team.get('statistics') or []:
            category=group.get('name');mapping=MAP.get(category)
            if not mapping:continue
            labels=group.get('labels') or []
            if category=='defensive':
                # Accept only an explicitly unique total-tackles observation.
                # If ESPN supplies its native statistic names, require agreement.
                if not isinstance(labels,list) or labels.count('TOT')!=1:continue
                native_names=group.get('names')
                if native_names is not None and (
                        not isinstance(native_names,list) or len(native_names)!=len(labels)
                        or native_names[labels.index('TOT')]!='totalTackles'):
                    continue
            for athlete in group.get('athletes') or []:
                info=athlete.get('athlete') or {}; aid=str(info.get('id') or '')
                name=info.get('displayName') or ''; nk=norm_name(name)
                stats=athlete.get('stats') or []
                if nk not in wanted or not aid or athlete.get('didNotPlay') is True or not stats or len(labels)!=len(stats):continue
                names.setdefault(nk,set()).add(aid)
                if category=='defensive':
                    total=td_count(stats[labels.index('TOT')])
                    if not (team.get('team') or {}).get('abbreviation') or total is None:continue
                    # A valid observed component cannot exceed its total. Do not
                    # infer a total, nor assume every source's components sum to it.
                    parts=(td_count(value) for label,value in zip(labels,stats) if label in ('SOLO','AST'))
                    if any(part is not None and part>total for part in parts):
                        conflicts.add(aid);continue
                row=athletes.setdefault(aid,dict(player_name=name,normalized_name=nk,team=(team.get('team') or {}).get('abbreviation'),raw={'athlete_id':aid,'start_time_utc':event.get('date'),'categories':{}}))
                if (category=='defensive' or 'tackles' in row) and (row['team']!=(team.get('team') or {}).get('abbreviation') or row['normalized_name']!=nk):
                    conflicts.add(aid);continue
                sm=dict(zip(labels,stats));row['raw']['categories'][category]=sm
                for key,column in mapping.items():
                    # TD and tackle counts use the strict shared parser: "1,0" is not 10, "--" is unknown.
                    value=td_count(sm.get(key)) if key in ('TD','TOT') else number(sm.get(key))
                    if value is None:continue
                    if column in row and row[column]!=value:conflicts.add(aid)
                    row[column]=value
    rows=[]
    for aid,row in athletes.items():
        if aid in conflicts or aid in adverse_ids or len(names[row['normalized_name']])!=1:continue
        if not any(key in row for mapping in MAP.values() for key in mapping.values()):continue
        # Do not assume absent rushing/receiving categories imply zero TDs.
        # Exact aggregate only from two valid parts; a partial part proves a win flag at most.
        fields=producer_fields(row.get('receiving_touchdowns'),row.get('rushing_touchdowns'))
        row.update({k:v for k,v in fields.items() if k in ('touchdowns','anytime_td','two_plus_td','three_plus_td') and v is not None})
        day=start.astimezone(ZoneInfo('America/New_York')).date()
        row.update(sport='AMERICAN_FOOTBALL',league='NFL',season=str(day.year if day.month>=8 else day.year-1),game_id=str(event['id']),source_game_id=str(event['id']),game_date=day.isoformat(),source='espn_nfl_summary')
        rows.append(row)
    return rows

def collect(picks,primary,get=http_json,max_dates=5,max_events=8,*,adverse_veto=None):
    eligible=[p for p in picks if str(p.get('league') or p.get('sport') or '').upper()=='NFL' and str(p.get('status') or p.get('result') or 'pending').lower() in {'pending','open','unsettled'}]
    by_date={}
    for p in eligible:
        start=pick_start(p)
        try:day=(start or datetime.fromisoformat(str(p.get('date') or p.get('sent_date'))[:10])).date()
        except (ValueError,TypeError):continue
        for offset in (-1,0,1):by_date.setdefault((day+timedelta(days=offset)).strftime('%Y%m%d'),[]).append(p)
    events={};matches={}
    for day,ps in select_scan_dates(by_date,max_dates,datetime.now(timezone.utc).date()):
        board=get(BASE+'scoreboard',params={'dates':day,'limit':100})
        if board is None:raise RuntimeError('NFL ESPN scoreboard unavailable')
        for ev in board.get('events') or []:
            if not final(ev) or not ev.get('id'):continue
            for p in ps:
                if event_matches(ev,p):
                    key=(norm_name(p.get('player_name') or p.get('player') or ''),pick_start(p),str(p.get('date') or p.get('sent_date') or ''))
                    matches.setdefault(key,set()).add(str(ev['id']));events[str(ev['id'])]=ev
    requests={}
    for (name,_,_),ids in matches.items():
        if name and len(ids)==1:requests.setdefault(next(iter(ids)),set()).add(name)
    if len(requests)>max_events:
        # Voller NFL-Sonntag kann das Budget sprengen — nie komplett abbrechen,
        # sonst bleiben ALLE NFL-Picks pending. Stattdessen auf die ersten
        # max_events Spiele kappen und den Rest überspringen (besser teilweise als gar nicht).
        log(f'NFL ESPN event budget {max_events} ueberschritten ({len(requests)} events) — kappe auf {max_events}')
        requests=dict(list(requests.items())[:max_events])
    native={(norm_name(r.get('player_name') or ''),r.get('game_date')) for r in primary}
    # Both suppliers' game_date is America/New_York. The veto only excludes
    # observations; it does not assert native identity or participation.
    native.update(adverse_veto or ())
    rows=[]
    for eid,names in requests.items():
        summary=get(BASE+'summary',params={'event':eid})
        if summary is None:raise RuntimeError('NFL ESPN summary unavailable')
        for row in summary_rows(summary,events[eid],names):
            if (row['normalized_name'],row['game_date']) not in native:rows.append(row)
    log(f'NFL ESPN fallback: picks={len(eligible)} events={len(requests)} added={len(rows)}')
    return rows
