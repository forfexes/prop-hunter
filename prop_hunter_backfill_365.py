#!/usr/bin/env python3
"""PROP HUNTER — 365-day league-wide player gamelog backfill.

Idempotent historical importer for MLB, NBA, WNBA, NFL and NHL.
Uses public/official sources already accepted by the project and writes to
prop_hunter_player_gamelogs with the canonical conflict key.
"""
from __future__ import annotations
import os, re, time
from prop_hunter_basketball_boxscore import official_gameday, observed_stats
from prop_hunter_td_parse import td_count
from prop_hunter_nhl_stat_preview import native as _nhl_native_id, game as _nhl_native_game, team as _nhl_native_team, player_identity as _nhl_player_identity
from datetime import date, datetime, timedelta, timezone
from typing import Any
from prop_hunter_shared_utils import http_json, log, norm_name, to_float, upsert_rows, warn, table_supabase_client, _json_clean

DAYS=max(1,int(os.getenv("PH_BACKFILL_DAYS","365")))
CUTOFF=(datetime.now(timezone.utc).date()-timedelta(days=DAYS))
BATCH=max(100,int(os.getenv("PH_BACKFILL_FLUSH_ROWS","1500")))

def flush(rows):
    if rows:
        upsert_rows(
            "prop_hunter_player_gamelogs",
            rows,
            "sport,league,season,game_id,normalized_name",
            strict=True,
        )
        log(f"backfill flush rows={len(rows)}")
        rows.clear()


def _insert_nfl_rows(rows):
    if not rows:
        return
    table = "prop_hunter_player_gamelogs"
    client = table_supabase_client(table)
    if client is None:
        raise RuntimeError(f"Supabase missing for {table}")
    conflict = "sport,league,season,game_id,normalized_name"
    limit = max(50,min(500,int(os.getenv("PH_SUPABASE_WRITE_BATCH","200"))))
    for start in range(0,len(rows),limit):
        batch = [_json_clean(row) for row in rows[start:start+limit]]
        client.table(table).upsert(batch, on_conflict=conflict, ignore_duplicates=True).execute()
        log(f"NFL backfill insert-only submitted rows={len(batch)}")


def season_basketball(d):
    return f"{d.year if d.month>=9 else d.year-1}-{(d.year+1)%100:02d}" if d.month>=9 else f"{d.year-1}-{d.year%100:02d}"

def made(v):
    if v in (None,"","--"): return None
    s=str(v).strip()
    if re.fullmatch(r"\d+(?:\.\d+)?[-/]\d+(?:\.\d+)?",s): s=re.split(r"[-/]",s,1)[0]
    return to_float(s)

def espn_basketball(league):
    """League-wide ESPN scoreboard+summary. NBA/WNBA completed games only."""
    rows=[]; total=0
    endpoint="wnba" if league=="WNBA" else "nba"
    d=CUTOFF
    while d<=datetime.now(timezone.utc).date():
        ymd=d.strftime("%Y%m%d")
        events=(http_json(f"https://site.api.espn.com/apis/site/v2/sports/basketball/{endpoint}/scoreboard",
                          params={"dates":ymd,"limit":100},retries=1) or {}).get("events",[]) or []
        for ev in events:
            status=((ev.get("status") or {}).get("type") or {})
            if not status.get("completed"): continue
            gid=str(ev.get("id") or "")
            if not gid: continue
            data=http_json(f"https://site.api.espn.com/apis/site/v2/sports/basketball/{endpoint}/summary",
                           params={"event":gid},retries=1) or {}
            start_time=((data.get("header") or {}).get("competitions") or [{}])[0].get("date")
            gd=official_gameday(start_time) or d.isoformat()
            for tb in ((data.get("boxscore") or {}).get("players") or []):
                team=((tb.get("team") or {}).get("abbreviation") or (tb.get("team") or {}).get("displayName"))
                for group in tb.get("statistics") or []:
                    labels=[str(x).upper() for x in (group.get("labels") or group.get("keys") or [])]
                    for ath in group.get("athletes") or []:
                        info=ath.get("athlete") or {}; name=info.get("displayName") or info.get("shortName")
                        if not name: continue
                        observed=observed_stats(group,ath)
                        if not observed: continue
                        sm=observed["stat_map"]
                        pts,reb,ast=(observed[k] for k in ("points","rebounds","assists"))
                        rows.append({"sport":"BASKETBALL","league":league,"season":str(d.year) if league=="WNBA" else season_basketball(d),
                          "source":"espn_summary_backfill","source_game_id":gid,"game_id":gid,"game_date":gd,
                          "player_name":name,"normalized_name":norm_name(name),"team":team,
                          "minutes":to_float(sm.get("MIN")),"points":pts,"rebounds":reb,"assists":ast,
                          "pra":observed["pra"],"ra":observed["ra"],"threes_made":made(sm.get("3PM") or sm.get("3PT")),
                          "steals":to_float(sm.get("STL")),"blocks":to_float(sm.get("BLK")),
                          "turnovers":to_float(sm.get("TO") or sm.get("TOV")),
                          "double_double":observed["double_double"],
                          "triple_double":observed["triple_double"],
                          "raw":{"stat_map":sm,"athlete_id":info.get("id"),"backfill_days":DAYS,"start_time_utc":start_time}})
            total+=1
            if len(rows)>=BATCH: flush(rows)
        if events: log(f"{league} backfill {ymd}: games={len(events)} total_games={total}")
        d+=timedelta(days=1)
    flush(rows); return total

def mlb():
    from prop_hunter_mlb_pa import count as measured_count, STAT_FIELDS
    rows=[]; games=0
    start=CUTOFF.isoformat(); end=datetime.now(timezone.utc).date().isoformat()
    data=http_json("https://statsapi.mlb.com/api/v1/schedule",
                   params={"sportId":1,"startDate":start,"endDate":end,"gameType":"R,F,D,L,W"},retries=2) or {}
    for block in data.get("dates") or []:
        gd=str(block.get("date") or "")[:10]
        for g in block.get("games") or []:
            if str((g.get("status") or {}).get("abstractGameState") or "").lower()!="final": continue
            gid=str(g.get("gamePk") or "")
            box=http_json(f"https://statsapi.mlb.com/api/v1/game/{gid}/boxscore",retries=2) or {}
            for side in ("away","home"):
                team=((box.get("teams") or {}).get(side) or {})
                tab=((team.get("team") or {}).get("abbreviation") or (team.get("team") or {}).get("name"))
                for p in (team.get("players") or {}).values():
                    person=p.get("person") or {}; name=person.get("fullName")
                    if not name: continue
                    st=p.get("stats") or {}; bat=st.get("batting") or {}; pit=st.get("pitching") or {}
                    if not bat and not pit: continue
                    row={"sport":"BASEBALL","league":"MLB","country":"USA","season":gd[:4],
                         "source":"mlb_statsapi_boxscore_backfill","source_game_id":gid,"game_id":gid,"game_date":gd,
                         "player_name":name,"normalized_name":norm_name(name),"team":tab,
                         "raw":{"person_id":person.get("id"),"backfill_days":DAYS}}
                    if bat:
                        row["raw"].update({"game_id":gid,"game_date":gd,"plateAppearances":bat.get("plateAppearances"),
                                           "batting":{key:bat.get(key) for key in STAT_FIELDS.values()}})
                        row.update({"pa":measured_count(bat.get("plateAppearances")),"hits":to_float(bat.get("hits")),"doubles":to_float(bat.get("doubles")),
                         "triples":to_float(bat.get("triples")),"total_bases":to_float(bat.get("totalBases")),
                         "home_runs":to_float(bat.get("homeRuns")),"rbi":to_float(bat.get("rbi")),
                         "runs":to_float(bat.get("runs")),"strikeouts_batter":to_float(bat.get("strikeOuts")),
                         "walks_batter":to_float(bat.get("baseOnBalls")),"stolen_bases":to_float(bat.get("stolenBases"))})
                    if pit:
                        row.update({"pitcher_strikeouts":to_float(pit.get("strikeOuts")),
                         "pitcher_innings":to_float(pit.get("inningsPitched")),"pitcher_hits_allowed":to_float(pit.get("hits")),
                         "pitcher_earned_runs":to_float(pit.get("earnedRuns")),"pitcher_walks":to_float(pit.get("baseOnBalls")),
                         "pitcher_home_runs_allowed":to_float(pit.get("homeRuns"))})
                    rows.append(row)
            games+=1
            if len(rows)>=BATCH: flush(rows)
        if block.get("games"): log(f"MLB backfill {gd}: games={len(block.get('games') or [])} total_final={games}")
    flush(rows); return games

def nfl():
    try:
        import nflreadpy as nfl
    except Exception as e:
        warn(f"NFL backfill unavailable: {e}"); return 0
    seasons=sorted({CUTOFF.year-1,CUTOFF.year,datetime.now(timezone.utc).year})
    try:
        df=nfl.load_player_stats(seasons=seasons)
        try: df=df.to_pandas()
        except Exception: pass
        sdf=nfl.load_schedules(seasons=seasons)
        try: sdf=sdf.to_pandas()
        except Exception: pass
    except Exception as e:
        warn(f"NFL backfill load failed: {e}"); return 0
    smap={}
    ambiguous=set()
    for _,g in sdf.iterrows():
        gd=str(g.get("gameday") or g.get("game_date") or "")[:10]
        gid=str(g.get("game_id") or "")
        if not re.fullmatch(r"\d{4}_\d{2}_[A-Z]+_[A-Z]+",gid): continue
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}",gd) or gd<CUTOFF.isoformat(): continue
        if any(to_float(g.get(k)) is None for k in ("home_score","away_score")): continue
        for team,opp in ((str(g.get("away_team") or ""),str(g.get("home_team") or "")),
                         (str(g.get("home_team") or ""),str(g.get("away_team") or ""))):
            key=(gid,team)
            if key in smap: ambiguous.add(key)
            smap[key]=(gid,gd,opp)
    rows=[]
    identity_ids={}
    for _,r in df.iterrows():
        season=str(r.get("season") or ""); week=str(r.get("week") or ""); team=str(r.get("recent_team") or r.get("team") or "")
        season_match=re.fullmatch(r"(\d{4})_(\d{2})_[A-Z]+_[A-Z]+",str(r.get("game_id") or ""))
        if not season_match or season_match.group(1)!=season or to_float(week)!=int(season_match.group(2)): continue
        key=(season_match.group(0),team)
        meta=smap.get(key) if key not in ambiguous else None
        if not meta or str(r.get("opponent_team") or "")!=meta[2]: continue
        gid,gd,opp=meta; name=r.get("player_display_name") or r.get("player_name") or r.get("name")
        pid=str(r.get("player_id") or "")
        if not isinstance(name,str) or not name.strip() or name.lower()=="nan" or not re.fullmatch(r"\d{2}-\d+",pid): continue
        normalized=norm_name(name)
        if not normalized: continue
        identity_ids.setdefault((gid,normalized),set()).add(pid)
        raw_td = {k: r.get(k) for k in ("passing_tds", "rushing_tds", "receiving_tds")}
        rows.append({"sport":"AMERICAN_FOOTBALL","league":"NFL","season":season,"week":week,
          "source":"nflreadpy_backfill","source_game_id":gid,"game_id":gid,"game_date":gd,
          "player_name":name,"normalized_name":normalized,"team":team,"opponent":opp,
          "receptions":to_float(r.get("receptions")),"receiving_yards":to_float(r.get("receiving_yards")),
          "rushing_yards":to_float(r.get("rushing_yards")),"rushing_attempts":to_float(r.get("carries")),
          "passing_yards":to_float(r.get("passing_yards")),"passing_touchdowns":td_count(raw_td["passing_tds"]),
          "interceptions":to_float(r.get("passing_interceptions")),"targets":to_float(r.get("targets")),
          "rushing_touchdowns":td_count(raw_td["rushing_tds"]),
          "receiving_touchdowns":td_count(raw_td["receiving_tds"]),
          # Don't infer all-scoring TDs from a partial weekly player row.
          "raw":{"backfill_days":DAYS,"player_id":pid,"game_id":str(r.get("game_id")),
                 "normalized_name":normalized,"game_date":gd,"team":team,"opponent":opp,
                 "attribution":"nflverse weekly player stats and schedules",**raw_td}})
    confirmed=[row for row in rows if len(identity_ids[(row["game_id"],row["normalized_name"])])==1]
    _insert_nfl_rows(confirmed)
    return len(smap)//2

def _nhl_backfill_rows(game, week_date, box):
    """Exact official fixture and played athlete evidence; absent counts stay NULL."""
    from prop_hunter_results_nhl import observed_count, observed_toi, toi_minutes, _matching_minutes, goalie_saves, hockey_points
    if not isinstance(game, dict) or not isinstance(box, dict):
        return []
    gid = _nhl_native_id(game.get("id"), 10)
    gd = str(game.get("gameDate") or week_date or "")
    season = str(box.get("season") or "")
    try:
        day = date.fromisoformat(gd)
    except (ValueError, TypeError):
        return []
    if (gid is None or _nhl_native_game(gid,gd) is None or _nhl_native_id(box.get("id"), 10) != gid
            or game.get("gameState") not in ("OFF","FINAL")
            or box.get("gameState") not in ("OFF","FINAL")
            or box.get("gameDate") != gd
            or (week_date and str(week_date) != gd)
            or season != f"{gid[:4]}{int(gid[:4])+1}"
            or (game.get("season") is not None and str(game["season"]) != season)
            or day < CUTOFF or day > datetime.now(timezone.utc).date()):
        return []
    teams = {}
    for side in ("awayTeam","homeTeam"):
        schedule_team, box_team = game.get(side), box.get(side)
        if not isinstance(schedule_team, dict) or not isinstance(box_team, dict):
            return []
        code = schedule_team.get("abbrev")
        if (_nhl_native_team(code) is None
                or box_team.get("abbrev") != code):
            return []
        if schedule_team.get("id") is not None and box_team.get("id") is not None:
            if str(schedule_team["id"]) != str(box_team["id"]):
                return []
        teams[side] = code
    if teams["awayTeam"] == teams["homeTeam"]:
        return []
    stats = box.get("playerByGameStats")
    if not isinstance(stats, dict):
        return []
    by_id, names, conflicts = {}, {}, set()
    for side in ("awayTeam","homeTeam"):
        team_stats=stats.get(side)
        if not isinstance(team_stats,dict):
            continue
        tab=teams[side]
        opp=teams["homeTeam" if side=="awayTeam" else "awayTeam"]
        for bucket in ("forwards","defense","goalies"):
            group=team_stats.get(bucket) or []
            if not isinstance(group,list):
                continue
            for p in group:
                if not isinstance(p,dict):
                    continue
                pid=_nhl_native_id(p.get("playerId"),7)
                name=p.get("name")
                if isinstance(name,dict): name=name.get("default")
                if (pid is None or _nhl_player_identity({"raw":p}) != pid
                        or not isinstance(name,str) or not name.strip()):
                    continue
                name=name.strip()
                normalized=norm_name(name)
                if not normalized:
                    continue
                # Check duplicate official identities even if one row lacks TOI.
                names.setdefault(normalized,set()).add(pid)
                toi=observed_toi(p.get("toi"))
                minutes=toi_minutes(toi)
                if (minutes is None or ("minutes" in p and p["minutes"] is not None
                                       and not _matching_minutes(p["minutes"], minutes))):
                    conflicts.add(pid)
                    continue
                skater=bucket != "goalies"
                cells={key:p.get(key) for key in ("goals","assists","points","sog","saves",
                                                  "shotsAgainst","goalsAgainst","blockedShots","powerPlayPoints")}
                measured={key:observed_count(cells,key) if (
                    type(value) in (int,float) or isinstance(value,str)
                    and re.fullmatch(r"[0-9]+(?:\.0+)?",value.strip())) else None
                    for key,value in cells.items()}
                goals,assists=measured["goals"],measured["assists"]
                saves=goalie_saves(measured) if not skater else None
                if (not skater and measured["saves"] is not None
                        and measured["shotsAgainst"] is not None and measured["goalsAgainst"] is not None
                        and measured["saves"] != measured["shotsAgainst"]-measured["goalsAgainst"]):
                    saves=None
                row={"sport":"NHL","league":"NHL","season":season,
                     "source":"nhl_official_boxscore_backfill","source_game_id":gid,"game_id":gid,"game_date":gd,
                     "player_name":name,"normalized_name":normalized,"team":tab,"opponent":opp,
                     "goals":goals,"assists_hockey":assists,"hockey_points":hockey_points(measured,goals,assists),
                     "shots_on_goal":measured["sog"] if skater else None,
                     "goalie_saves":saves,
                     "blocked_shots":measured["blockedShots"] if skater else None,
                     "power_play_points":measured["powerPlayPoints"] if skater else None,
                     "toi":toi,"minutes":minutes,"raw":{"player_id":pid,"source_player_id":pid,"playerId":p["playerId"],"official_player_name":name,
                                      "game_id":gid,"game_date":gd,"team":tab,"opponent":opp,
                                      "gameId":box["id"],"gameDate":box["gameDate"],"teamAbbrev":tab,
                                      "bucket":bucket,"toi":toi,"backfill_days":DAYS,**cells}}
                if pid in by_id and by_id[pid] != row:
                    conflicts.add(pid)
                else:
                    by_id[pid]=row
    for ids in names.values():
        if len(ids)>1:
            conflicts.update(ids)
    return [row for pid,row in by_id.items() if pid not in conflicts]


def _flush_nhl_insert_only(rows):
    if rows:
        # NHL's name-based unique key is storage identity, not a provider
        # crosswalk. Never overwrite any existing historical row via backfill.
        upsert_rows("prop_hunter_player_gamelogs",rows,
                    "sport,league,season,game_id,normalized_name",
                    strict=True,insert_only=True)
        log(f"NHL backfill insert-only submitted rows={len(rows)}")
        rows.clear()


def nhl():
    """Official NHL schedule + boxscore, league-wide, insert-only."""
    rows=[]; games=0; seen=set()
    d=CUTOFF
    while d<=datetime.now(timezone.utc).date():
        data=http_json(f"https://api-web.nhle.com/v1/schedule/{d.isoformat()}",retries=1) or {}
        for week in data.get("gameWeek") or []:
            for g in week.get("games") or []:
                if not isinstance(g,dict): continue
                gid=_nhl_native_id(g.get("id"),10)
                if gid is None or gid in seen or g.get("gameState") not in ("OFF","FINAL"): continue
                seen.add(gid)
                box=http_json(f"https://api-web.nhle.com/v1/gamecenter/{gid}/boxscore",retries=1) or {}
                measured=_nhl_backfill_rows(g,week.get("date"),box)
                if not measured:
                    continue
                rows.extend(measured)
                games+=1
                if len(rows)>=BATCH: _flush_nhl_insert_only(rows)
        d+=timedelta(days=7)
        if games: log(f"NHL backfill through {min(d,datetime.now(timezone.utc).date())}: total_games={games}")
    _flush_nhl_insert_only(rows); return games

def main():
    sports=[x.strip().upper() for x in os.getenv("PH_BACKFILL_SPORTS","MLB,NBA,WNBA,NFL,NHL").split(",") if x.strip()]
    log(f"365d backfill start cutoff={CUTOFF} sports={','.join(sports)}")
    counts={}
    if "NFL" in sports: counts["NFL"]=nfl()
    if "MLB" in sports: counts["MLB"]=mlb()
    if "NBA" in sports: counts["NBA"]=espn_basketball("NBA")
    if "WNBA" in sports: counts["WNBA"]=espn_basketball("WNBA")
    if "NHL" in sports: counts["NHL"]=nhl()
    log("365d backfill done "+", ".join(f"{k} games={v}" for k,v in counts.items()))

if __name__=="__main__":
    main()
