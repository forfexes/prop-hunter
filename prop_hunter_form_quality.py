"""Exact-line recent form evidence shared by delivery and builder candidates."""
import math

def numeric(x):
    try:
        x=float(x)
        return x if math.isfinite(x) else None
    except (TypeError,ValueError):return None

def profile(values,line,direction):
    values=list(values[:15]);result={'version':1,'line':float(line),'direction':direction}
    success=lambda v: v<float(line) if direction=='under' else v>float(line)
    for n in (5,10,15):
        part=values[:n]
        result[f'l{n}']={'n':len(part),'hits':sum(success(v) for v in part),'avg':round(sum(part)/len(part),4) if part else None}
    # Describe recent changes without manufacturing a new probability.
    previous=values[5:15]
    result['previous']={'n':len(previous),'hits':sum(success(v) for v in previous)}
    return result

def rejection(features,line,direction):
    f=features or {}
    direction={"yes":"over","no":"under"}.get(direction,direction)
    if f.get('gamelog_prob_rejected'):return 'rejected_model_probability'
    n=numeric(f.get('gamelog_l15_n',f.get('gamelog_n')))
    if n is None or n<6:return 'insufficient_current_games'
    if line is None:
        if f.get('gamelog_dd_rate') is None:return 'missing_exact_line'
        line=.5
    verified=numeric(f.get('gamelog_l15_line'))
    if verified is None or numeric(line) is None or abs(verified-float(line))>1e-6:return 'mismatched_form_line'
    if str(f.get('gamelog_l15_direction') or '').lower()!=direction:return 'mismatched_form_side'
    p=f.get('recent_form') or {}
    if p:
        if numeric(p.get('line'))!=verified or p.get('direction')!=direction:return 'mismatched_recent_form'
        # Conservative policy: 0/5 or 1/5 after >=60% in at least five prior games.
        # This is a selection rule, not a statistically validated probability model.
        recent=p.get('l5') or {};prev=p.get('previous') or {}
        if recent.get('n')==5 and recent.get('hits',5)<=1 and prev.get('n',0)>=5:
            if prev.get('hits',0)/prev['n']>=.6:return 'recent_form_deterioration'
    return None

def price_sample_rejection(features,odds):
    price=numeric(odds)
    if price is None or price<=1:return 'invalid_price'
    values=[numeric((features or {}).get(k)) for k in ('gamelog_n','gamelog_l15_n')]
    available=[n for n in values if n is not None]
    if price>=10 and (not available or min(available)<10):return 'longshot_insufficient_form'
    return None


def publication_rejection(features,line,direction):
    """Delivery requires a full, exact-line L15, never a generic sample size."""
    f=features or {}
    if numeric(f.get('gamelog_l15_n')) != 15:
        return 'incomplete_l15'
    reason=rejection(f,line,direction)
    if reason:return reason
    raw_hits=f.get('gamelog_l15_hits')
    hits=numeric(raw_hits)
    if isinstance(raw_hits,bool) or hits is None or not hits.is_integer() or not 0<=hits<=15:
        return 'invalid_l15_hits'
    recent=f.get('recent_form')
    if recent:
        l15=recent.get('l15') or {}
        if numeric(l15.get('n')) != 15 or numeric(l15.get('hits')) != hits:
            return 'mismatched_l15_profile'
    return None


def filter_singles(picks):
    kept=[];rejected={}
    for pick in picks:
        if getattr(pick,'type',None)!='single':kept.append(pick);continue
        f=getattr(pick,'features',{}) or {}
        reason=price_sample_rejection(f,getattr(pick,'odds',None)) or publication_rejection(f,getattr(pick,'point',None),str(getattr(pick,'direction','') or '').lower())
        if reason:rejected[reason]=rejected.get(reason,0)+1
        else:kept.append(pick)
    return kept,rejected

def evidence(features):
    features = features or {}
    retained = {k:v for k,v in features.items() if k in {
        'recent_form','gamelog_n','gamelog_l15_n','gamelog_l15_line',
        'gamelog_l15_direction','gamelog_l15_hits','gamelog_dd_rate',
        'gamelog_prob_rejected','form_window_policy','form_last_game_date',
        'form_reference_date','form_season_start',
        'matchup_label','matchup_favourability','matchup_rank','matchup_of','matchup_stat','matchup_adj','venue'}}
    # Retain only already-attached, valid usage rate/source pairs. These are
    # historical evidence, not eligibility, price, model or display changes.
    from prop_hunter_nba_usage_features import OFFICIAL_SOURCE, MIRROR_SOURCE, WINDOWS
    for n in WINDOWS:
        rate_key = f"nba_usage_l{n}"
        source_key = f"{rate_key}_source"
        rate, source = features.get(rate_key), features.get(source_key)
        if (type(rate) in (int, float) and 0 <= rate <= 100 and math.isfinite(rate)
                and type(source) is str and source in (OFFICIAL_SOURCE, MIRROR_SOURCE)):
            retained[rate_key] = rate
            retained[source_key] = source
    return retained

def filter_tickets(picks):
    picks,counts=filter_singles(picks)
    kept=[]
    for p in picks:
        if getattr(p,'type',None)=='single':kept.append(p);continue
        legs=getattr(p,'leg_details',None) or []
        reason='missing_leg_form' if len(legs)<2 else None
        for leg in legs:
            if reason:break
            if leg.get('kind')=='team':
                from prop_hunter_mixed_builders import team_leg_valid
                reason=None if team_leg_valid(leg) else 'unverified_team_leg'
            else:
                reason=price_sample_rejection(leg.get('features'),leg.get('odds')) or publication_rejection(leg.get('features'),leg.get('point'),str(leg.get('direction') or '').lower())
        if reason:counts[reason]=counts.get(reason,0)+1
        else:kept.append(p)
    return kept,counts

