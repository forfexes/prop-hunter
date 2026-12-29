"""Optional verified NBA position defense / usage evidence on live Prop objects.

Scraper cache is read-only and never substitutes odds, event identity or model
probabilities. Missing data => unchanged props, no Telegram disruption.
"""
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from prop_hunter_nba_context_engine import index_position_defense, matchup_position_evidence
from prop_hunter_nba_context_sources import DVP_POSITION_BASIS, current_dvp_season
from prop_hunter_nba_usage_features import (
    current_mirror_usage, enrich_nba_usage, load_nba_usage_form, player_key, unique_nba_player_ids,
)


def attach_verified_nba_context(props, *, cache_path="output/nba_dvp_observed.json", sb_client=None, now=None):
    now=now or datetime.now(timezone.utc).date()
    dvp={}
    usage={}
    mirror={}
    roster={}
    if not any(str(getattr(p,"sport","")).upper()=="NBA" for p in props or ()):
        return props
    try:
        doc=json.loads(Path(cache_path).read_text(encoding="utf-8"))
        if (isinstance(doc,dict) and doc.get("season")==current_dvp_season(now)
                and doc.get("position_basis")==DVP_POSITION_BASIS and isinstance(doc.get("rows"),list)):
            dvp=index_position_defense([row for row in doc["rows"] if isinstance(row,dict)
                                        and row.get("position_basis")==DVP_POSITION_BASIS],as_of=now.isoformat())
    except (OSError,ValueError,TypeError,KeyError):
        pass
    if sb_client is not None:
        try:
            usage=load_nba_usage_form(sb_client)
        except Exception:
            usage={}
        try:
            mirror=current_mirror_usage(load_nba_usage_form(sb_client, mirror=True), today=now)
        except Exception:
            mirror={}
    if usage or mirror:
        try:
            from nba_api.stats.static.players import get_players
            roster=unique_nba_player_ids(get_players())
        except ImportError:
            pass
    attached=0
    for p in props or ():
        if str(getattr(p,"sport","")).upper()!="NBA":continue
        features=dict(getattr(p,"features",{}) or {})
        # Refresh this auxiliary evidence from the verified current cache only.
        features.pop("nba_dvp_position_evidence",None)
        official_id=features.get("official_nba_player_id") or features.get("nba_player_id")
        roster_id=roster.get(player_key(getattr(p,"player",None)))
        player_id=None
        if official_id is not None:
            if type(official_id) is int or isinstance(official_id,str) and official_id.isdecimal():
                if roster_id is None or roster_id==int(official_id):
                    player_id=int(official_id)
        else:
            player_id=roster_id
        features=enrich_nba_usage(features,player_id,usage,mirror,today=now)
        # Position and team must be explicit; never guess an NBA position.
        position=str(features.get("verified_position") or "").upper().strip()
        own_team=str(features.get("player_team") or features.get("roster_team") or "").strip()
        if dvp and position and own_team:
            try:
                from prop_hunter_matchup import team_abbr
                own=team_abbr(own_team)
                home=team_abbr(getattr(p,"home",""))
                away=team_abbr(getattr(p,"away",""))
                opponent=away if own==home and home!=away else home if own==away and home!=away else None
                market=unicodedata.normalize("NFKC",str(getattr(p,"market","") or "")).lower()
                market=re.sub(r"[‐‑‒–—−]","-",market)
                market=" ".join(market.split())
                label=re.fullmatch(r"(?:player\s+)?(points?|rebounds?|assists?|(?:threes?|3\s*-?\s*(?:pm|pt|pointers?)|three[\s-]+pointers?)(?: made)?)(?:\s+(?:over|under)\s+\d+(?:\.\d+)?)?",market)
                stat={"point":"points","points":"points","rebound":"rebounds","rebounds":"rebounds","assist":"assists","assists":"assists"}.get(label.group(1),"threes") if label else ""
                if opponent and stat:
                    evidence=matchup_position_evidence(dvp,opponent=opponent,position=position,stat=stat)
                    if evidence:
                        features["nba_dvp_position_evidence"]=evidence
                        attached+=1
            except Exception:
                pass
        p.features=features
    return props

