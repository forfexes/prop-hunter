"""Read-only crosswalk against BALLDONTLIE /v1/games metadata.
Use canonical NBA team abbreviations, not free text. No player identity inference.
"""
from collections import defaultdict
from datetime import datetime, timezone
import re


def utc(raw):
    try:
        t = datetime.fromisoformat(raw)
        return t.astimezone(timezone.utc) if t.utcoffset() is not None else None
    except (TypeError, ValueError):
        return None


def code(raw):
    return isinstance(raw, str) and re.fullmatch("[A-Z]{3}", raw)


def good_id(x):
    return type(x) is int and x > 0


def match_games(schedule, provider_games):
    """Match only same season, exact UTC tipoff, exact ordered home/away teams.
    Input schedule must independently establish regular-season status.
    """
    candidates = defaultdict(set)
    by_id = defaultdict(set)
    for g in provider_games:
        h,a = g.get("home_team") or {}, g.get("visitor_team") or {}
        gid, hid, aid = g.get("id"), h.get("id"), a.get("id")
        tip, season = utc(g.get("datetime")), g.get("season")
        home,away = h.get("abbreviation"),a.get("abbreviation")
        if not (all(good_id(i) for i in (gid,hid,aid,season)) and hid!=aid and tip
                and code(home) and code(away) and home!=away and g.get("postseason") is False
                and g.get("postponed") is False and g.get("status_state") == "final"):
            continue
        key = (season,tip,home,away)
        day = g.get("date")
        try:
            if datetime.strptime(day,"%Y-%m-%d").date().isoformat() != day:
                continue
        except (TypeError,ValueError):
            continue
        by_id[gid].add((key,hid,aid,day))
        candidates[key].add((gid,hid,aid,day))

    rows, skipped, seen = [], [], set()
    for g in schedule:
        canonical = g.get("game_key")
        if not isinstance(canonical,str) or not canonical or canonical in seen:
            raise ValueError("duplicate or invalid canonical game key")
        seen.add(canonical)
        key = (g.get("season"),utc(g.get("tipoff")),g.get("home"),g.get("away"))
        if g.get("season_type") != "regular" or not key[1] or not code(key[2]) or not code(key[3]):
            skipped.append((canonical,"unverified_canonical_fixture"))
            continue
        selection = candidates.get(key,())
        if len(selection)!=1:
            skipped.append((canonical,"ambiguous_match" if selection else "no_exact_match"))
            continue
        gid,hid,aid,day=next(iter(selection))
        if len(by_id[gid])!=1:
            skipped.append((canonical,"conflicting_provider_game"))
            continue
        rows.append(dict(game_key=canonical,bdl_game_id=gid,bdl_home_team_id=hid,
                         bdl_away_team_id=aid,game_date=day,season=key[0]))
    usage=defaultdict(list)
    for r in rows:
        usage[r["bdl_game_id"]].append(r)
    return {"matched":[a[0] for a in usage.values() if len(a)==1],
            "skipped":skipped+[(r["game_key"],"ambiguous_canonical_fixture")
                               for a in usage.values() if len(a)>1 for r in a]}
