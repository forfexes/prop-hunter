#!/usr/bin/env python3
"""PROP HUNTER — NHL official pending-pick result/gamelog collector."""
from __future__ import annotations
import os
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from prop_hunter_shared_utils import select_settlement_picks as select_pick_rows, upsert_rows, safe_json_write, log, warn, norm_name, http_json
from prop_hunter_nhl_stat_preview import native, player_identity, game as native_game, team as native_team

OUT='prop_hunter_results_nhl_raw.json'
SEARCH='https://search.d3.nhle.com/api/v1/search/player'
API='https://api-web.nhle.com/v1'

def season_id(now=None):
    now=now or datetime.now(timezone.utc); y=now.year if now.month>=7 else now.year-1
    return f'{y}{y+1}'

def pending_players():
    rows=select_pick_rows(limit=int(os.getenv('NHL_PICK_SCAN_LIMIT','5000')))
    out=[]; seen=set()
    for r in rows:
        if str(r.get('sport') or r.get('league') or '').upper()!='NHL': continue
        if str(r.get('status') or r.get('result') or 'pending').lower() not in ('','pending','open','none','null','unsettled'): continue
        n=str(r.get('player_name') or r.get('player') or '').strip(); k=norm_name(n)
        words=set(k.split())
        bad=bool(words & {'standings','team','october','november','december'}) or len(n.split())<2
        if n and k not in seen and not bad: seen.add(k); out.append(n)
    return out[:max(1,int(os.getenv('NHL_RESULTS_PLAYER_CAP','80')))]

def _candidate_name(row):
    if not isinstance(row,dict): return ''
    for key in ('name','fullName','playerName','displayName'):
        value=row.get(key)
        if isinstance(value,str) and value.strip(): return value.strip()
        if isinstance(value,dict):
            for k2 in ('default','en','value'):
                if isinstance(value.get(k2),str) and value.get(k2).strip(): return value.get(k2).strip()
    first=row.get('firstName'); last=row.get('lastName')
    def _txt(v):
        if isinstance(v,str): return v.strip()
        if isinstance(v,dict):
            for k in ('default','en','value'):
                if isinstance(v.get(k),str) and v.get(k).strip(): return v.get(k).strip()
        return ''
    full=f'{_txt(first)} {_txt(last)}'.strip()
    return full

def player_id(name):
    """Accept only one native identity behind an exact normalized search name."""
    requested = norm_name(name)
    if not requested:
        return None
    data=http_json(SEARCH,params={'q':name,'culture':'en-us','limit':8},retries=1) or []
    if isinstance(data,dict): data=data.get('searchResults') or data.get('playerSearchResults') or data.get('data') or []
    if not isinstance(data,list): return None
    ids = set()
    for row in data:
        if not isinstance(row,dict) or norm_name(_candidate_name(row)) != requested:
            continue
        pid = native(row.get('playerId'), 7)
        if not pid or any(native(row[key], 7) != pid for key in ('player_id', 'source_player_id') if key in row):
            warn(f'NHL player search exact match has invalid identity: {name}')
            return None
        ids.add(pid)
    if len(ids) != 1:
        if len(ids)>1: warn(f'NHL player search ambiguous: {name} matches={len(ids)}')
        elif data: warn(f'NHL player search no safe identity match: {name}')
        return None
    return int(ids.pop())

def observed_count(game, key):
    """Only a finite, nonnegative integer is an observed count; zero is real."""
    value = game.get(key)
    if (type(value) not in (int, float)
            and not (isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.0+)?", value.strip()))):
        return None
    try:
        count = float(value)
        return int(count) if count >= 0 and count.is_integer() else None
    except (TypeError, ValueError, OverflowError):
        return None


def goalie_saves_conflict(game):
    """Only explicitly observed contradictory official counts are a conflict."""
    if not isinstance(game, dict):
        return False
    direct, shots, goals = (observed_count(game, key)
                           for key in ('saves', 'shotsAgainst', 'goalsAgainst'))
    if direct is not None and shots is not None and direct > shots:
        return True  # A goalie cannot save more shots than faced, even if goals are unknown.
    return shots is not None and goals is not None and (
        shots < goals or (direct is not None and direct != shots - goals))


def goalie_saves(game):
    """Official goalie logs may expose shotsAgainst/goalsAgainst instead of saves."""
    if not isinstance(game, dict) or goalie_saves_conflict(game):
        return None
    direct = observed_count(game, 'saves')
    if direct is not None:
        return direct
    shots, goals = observed_count(game, 'shotsAgainst'), observed_count(game, 'goalsAgainst')
    return shots - goals if shots is not None and goals is not None else None


def blocked_shots(game):
    return observed_count(game, 'blockedShots')


def hockey_points(game, goals, assists):
    direct = observed_count(game, 'points')
    if goals is not None and assists is not None:
        total = goals + assists
        return total if direct is None or direct == total else None
    if direct is not None and all(value is None or value <= direct for value in (goals, assists)):
        return direct
    return None


_NHL_OBSERVED_STATS = (
    'goals', 'assists_hockey', 'hockey_points', 'shots_on_goal',
    'goalie_saves', 'blocked_shots', 'power_play_points',
)


def observed_toi(value):
    """Accept exact positive NHL MM:SS on-ice participation, not null or DNP."""
    if not isinstance(value, str) or not value.isascii():
        return None
    fields = value.split(':')
    if len(fields) != 2:
        return None
    minutes, seconds = fields
    if (not minutes.isdigit() or not seconds.isdigit() or len(minutes) > 3
            or len(seconds) != 2 or int(seconds) >= 60
            or int(minutes) * 60 + int(seconds) == 0):
        return None
    return value


def toi_minutes(value):
    """Positive measured on-ice seconds converted to minutes, never a default."""
    toi = observed_toi(value)
    if toi is None:
        return None
    minutes, seconds = map(int, toi.split(":"))
    return (minutes * 60 + seconds) / 60


def _matching_minutes(value, measured):
    return type(value) in (int, float) and measured is not None and value == measured


def persist_gamelogs(rows):
    # The storage key contains a normalized name, not a native athlete ID.
    # Insert new verified appearances only; old rows cannot be overwritten
    # until an exact existing-source identity is independently proven.
    # Group equal payload keys so unknown fields do not become observations.
    groups = {}
    unique, conflicts = {}, set()
    conflict_fields = ("sport","league","season","game_id","normalized_name")
    from prop_hunter_shared_utils import _json_clean
    for row in rows:
        if not isinstance(row, dict):
            continue
        key = tuple(row.get(field) for field in conflict_fields)
        if any(not isinstance(value, str) or not value for value in key):
            continue
        raw = row.get("raw")
        minutes = toi_minutes(row.get("toi"))
        if (row.get("source") != "nhl_official_api" or not player_identity(row)
                or not native_game(row.get("game_id"), row.get("game_date"))
                or not isinstance(raw, dict) or minutes is None
                or toi_minutes(raw.get("toi")) != minutes
                or not _matching_minutes(row.get("minutes"), minutes)
                or ("minutes" in raw and raw["minutes"] is not None
                    and not _matching_minutes(raw["minutes"], minutes))):
            conflicts.add(key)
            continue
        payload = _json_clean({k: v for k, v in row.items()
                               if k not in _NHL_OBSERVED_STATS or v is not None})
        if key in unique and unique[key] != payload:
            conflicts.add(key)
        unique.setdefault(key, payload)
    for key, payload in unique.items():
        if key not in conflicts:
            groups.setdefault(tuple(sorted(payload)), []).append(payload)
    for keys in sorted(groups, key=len):
        upsert_rows('prop_hunter_player_gamelogs', groups[keys],
                    'sport,league,season,game_id,normalized_name', insert_only=True)


def _native_home_away(g, team, opponent):
    """Only the official game-log side flag; no name/date or schedule inference."""
    flag = g.get("homeRoadFlag")
    if type(flag) is not str or flag not in ("H", "R"):
        return None
    side = "home" if flag == "H" else "away"
    if any(key in g and g[key] != side for key in ("home_away", "homeAway")):
        return None
    home, away = (team, opponent) if side == "home" else (opponent, team)
    if any(key in g and g[key] != expected
           for key, expected in (("homeTeamAbbrev", home), ("awayTeamAbbrev", away))):
        return None
    return side


def _native_log_row(name, pid, g, today):
    if not isinstance(g, dict):
        return None
    fixture = native_game(g.get("gameId"), g.get("gameDate"))
    team, opponent = native_team(g.get("teamAbbrev")), native_team(g.get("opponentAbbrev"))
    toi = observed_toi(g.get("toi"))
    minutes = toi_minutes(toi)
    raw = {**g, "source_player_id": pid}
    # Preserve contradictory supplied IDs as a rejection, not a re-label.
    if (not fixture or not team or not opponent or team == opponent or minutes is None
            or ("minutes" in g and g["minutes"] is not None
                and not _matching_minutes(g["minutes"], minutes))
            or player_identity({"raw": g | {"source_player_id": g.get("source_player_id", pid)}}) != pid
            or g.get("didNotPlay") is True):
        return None
    gid, day = fixture
    if (any(native(g[k], 10) != gid for k in ("game_id", "source_game_id") if k in g)
            or any(g[k] != day for k in ("game_date",) if k in g)
            or any(g[k] != team for k in ("team",) if k in g)
            or any(g[k] != opponent for k in ("opponent",) if k in g)):
        return None
    local_day = today.isoformat()
    if day > local_day:
        return None
    if ("gameState" in g and str(g["gameState"]).upper() not in ("OFF", "FINAL")
            or day == local_day and str(g.get("gameState") or "").upper() not in ("OFF", "FINAL")):
        return None
    season = f"{gid[:4]}{int(gid[:4])+1}"
    if season_id(datetime.fromisoformat(day)) != season:
        return None
    if any(str(g[k]) != season for k in ("season", "seasonId") if k in g and g[k] is not None):
        return None
    goals, assists = observed_count(g, "goals"), observed_count(g, "assists")
    points = hockey_points(g, goals, assists)
    saves = goalie_saves(g)
    ppp = observed_count(g, "powerPlayPoints")
    if points is not None and ppp is not None and ppp > points:
        ppp = None
    side = _native_home_away(g, team, opponent)
    return {"sport":"NHL","league":"NHL","season":season,"source":"nhl_official_api",
            "source_game_id":gid,"game_id":gid,"game_date":day,
            "player_name":name,"normalized_name":norm_name(name),"team":team,"opponent":opponent,
            "goals":goals,"assists_hockey":assists,"hockey_points":points,
            "shots_on_goal":observed_count(g, "shots"),"goalie_saves":saves,
            "blocked_shots":blocked_shots(g),"power_play_points":ppp,
            "toi":toi,"minutes":minutes,"raw":raw,
            **({"home_away": side} if side is not None else {})}


def logs_for(name,last_n=30):
    pid=native(player_id(name), 7)
    if not pid:
        return []
    data=http_json(f'{API}/player/{pid}/game-log/now',retries=1) or {}
    if not isinstance(data, dict) or not isinstance(data.get("gameLog"), list):
        return []
    if player_identity({"raw": {k:data[k] for k in ("playerId","player_id","source_player_id") if k in data}
                      | ({"source_player_id":pid} if "source_player_id" not in data else {})}) != pid:
        return []
    today = datetime.now(timezone.utc).astimezone(ZoneInfo("America/New_York")).date()
    by_game, rejected = {}, set()
    # Validate the returned endpoint rows before truncating; a later conflicting
    # occurrence must not silently leave the first row active.
    for g in data["gameLog"]:
        gid = native(g.get("gameId"), 10) if isinstance(g, dict) else None
        row = _native_log_row(name, pid, g, today)
        if row and any(str(data[k]) != row["season"] for k in ("season", "seasonId")
                       if k in data and data[k] is not None):
            row = None
        if not row:
            if gid:
                rejected.add(gid)
            continue
        if gid in by_game and by_game[gid] != row:
            rejected.add(gid)
        by_game.setdefault(gid, row)
    days = {}
    for gid,row in by_game.items():
        days.setdefault(row["game_date"],set()).add(gid)
    for gids in days.values():
        if len(gids)>1:
            rejected.update(gids)
    rows = [r for gid,r in by_game.items() if gid not in rejected]
    return sorted(rows,key=lambda row:(row["game_date"],row["game_id"]),reverse=True)[:max(0,int(last_n))]

def active_roster_players(day=None):
    """Aktive Skater der heutigen/naechsten NHL-Spiele ueber die offizielle API.

    Durchbricht den Teufelskreis: pending_players() liefert nur Spieler mit
    OFFENEN NHL-Picks. Ohne frische Gamelogs tippt der Bot aber keine NHL-Picks
    (nhl_l15_sample-Reject), also gibt es keine pending_players und nie neue
    Gamelogs. Hier holen wir die Roster der angesetzten Spiele, damit die
    L15-Historie da ist, BEVOR getippt wird. Rein additiv, fehlertolerant.
    """
    if os.getenv('NHL_ROSTER_PREFETCH','1').lower() not in ('1','true','yes','on'):
        return []
    day=day or datetime.now(timezone.utc).strftime('%Y-%m-%d')
    names=[]; seen=set(); teams=set()
    try:
        sched=http_json(f'{API}/schedule/{day}',retries=1) or {}
        for wk in sched.get('gameWeek',[]) or []:
            # nur heute + die naechsten 2 Tage, damit wir nicht die ganze Woche ziehen
            if str(wk.get('date') or '')[:10] > (datetime.now(timezone.utc)).strftime('%Y-%m-%d') and len(teams)>=12:
                continue
            for g in wk.get('games',[]) or []:
                for side in ('awayTeam','homeTeam'):
                    ab=(g.get(side) or {}).get('abbrev')
                    if ab: teams.add(ab)
    except Exception as e:
        warn(f'NHL schedule fetch failed: {e}')
        return []
    cap=int(os.getenv('NHL_ROSTER_PLAYER_CAP','180'))
    for ab in sorted(teams):
        try:
            roster=http_json(f'{API}/roster/{ab}/current',retries=1) or {}
            for grp in ('forwards','defensemen'):  # Goalies separat ueber Saves-Pfad
                for pl in roster.get(grp,[]) or []:
                    fn=(pl.get('firstName') or {}); ln=(pl.get('lastName') or {})
                    fn=fn.get('default') if isinstance(fn,dict) else fn
                    ln=ln.get('default') if isinstance(ln,dict) else ln
                    nm=f'{fn or ""} {ln or ""}'.strip()
                    k=norm_name(nm)
                    if nm and k not in seen and len(nm.split())>=2:
                        seen.add(k); names.append(nm)
        except Exception as e:
            warn(f'NHL roster {ab} failed: {e}')
        if len(names)>=cap: break
    return names[:cap]

def _boxscore_skater(row, box):
    """Locate one played native skater in the exact final official fixture."""
    if not isinstance(box, dict) or str(box.get('gameState') or '').upper() not in ('OFF', 'FINAL'):
        return None
    if (native_game(box.get("id"),box.get("gameDate")) is None
            or str(box.get('id') or '') != row.get('game_id') or box.get('gameDate') != row.get('game_date')):
        return None
    if str(row.get('source') or '') != 'nhl_official_api':
        return None
    raw = row.get('raw')
    if not isinstance(raw, dict):
        return None
    pid = player_identity(row)
    if not pid or native(raw.get('source_player_id'), 7) != pid:
        return None
    if ("source_game_id" in row and native(row["source_game_id"], 10) != row["game_id"]
            or "gameId" in raw and native(raw["gameId"], 10) != row["game_id"]
            or "gameDate" in raw and raw["gameDate"] != row["game_date"]
            or "teamAbbrev" in raw and raw["teamAbbrev"] != row["team"]
            or "opponentAbbrev" in raw and raw["opponentAbbrev"] != row.get("opponent")
            or any(key in obj and obj[key] is not None and observed_toi(obj[key]) is None
                   for obj in (row, raw) for key in ("toi",))):
        return None
    away, home = box.get('awayTeam'), box.get('homeTeam')
    if not isinstance(away, dict) or not isinstance(home, dict):
        return None
    away, home = native_team(away.get('abbrev')), native_team(home.get('abbrev'))
    if not away or not home or away == home:
        return None
    if (row.get('team'), row.get('opponent')) == (away, home):
        expected_side = 'awayTeam'
    elif (row.get('team'), row.get('opponent')) == (home, away):
        expected_side = 'homeTeam'
    else:
        return None
    stats = box.get('playerByGameStats')
    if not isinstance(stats, dict):
        return None
    matches = []
    for side in ('awayTeam', 'homeTeam'):
        team_stats = stats.get(side)
        if not isinstance(team_stats, dict):
            return None
        for group in ('forwards', 'defense', 'goalies'):
            players = team_stats.get(group)
            if not isinstance(players, list):
                return None
            for player in players:
                if isinstance(player, dict) and any(native(player.get(k),7)==pid
                        for k in ("playerId","player_id","source_player_id")):
                    matches.append((side, group, player))
    if len(matches) != 1:
        return None
    side, group, player = matches[0]
    if (side != expected_side or group not in ('forwards', 'defense')
            or native(player.get("playerId"),7)!=pid or player_identity({"raw":player}) != pid):
        return None
    # Zero blocks is valid only for a skater who actually took the ice.
    toi = observed_toi(player.get('toi'))
    if toi is None:
        return None
    measured = toi_minutes(toi)
    if any(obj.get("toi") is not None and toi_minutes(obj["toi"]) != measured
           for obj in (row, raw)):
        return None
    return player, toi


def _boxscore_blocks(row, box):
    if row.get("blocked_shots") is not None:
        return None
    observed = _boxscore_skater(row, box)
    if observed is None:
        return None
    player, toi = observed
    count = player.get("blockedShots")
    return (count, toi) if type(count) is int and count >= 0 else None


def enrich_missing_blocks(rows, *, max_games=None, get_json=None):
    """Existing bounded blocks lookups may also supply explicit PPP at no extra cost."""
    if max_games is None:
        try:
            max_games = int(os.getenv('NHL_BLOCKS_BOXSCORE_GAME_CAP', '40'))
        except ValueError:
            max_games = 40
    max_games = max(0, min(80, max_games))
    get_json = get_json or http_json
    by_game = {}
    for row in rows:
        game = str(row.get('game_id') or '')
        raw = row.get('raw')
        if (row.get('source') == 'nhl_official_api' and row.get('blocked_shots') is None
                and native_game(game, row.get("game_date")) is not None
                and native_team(row.get("team")) and native_team(row.get("opponent"))
                and row.get("team") != row.get("opponent")
                and isinstance(raw, dict) and player_identity(row) is not None
                and native(raw.get('source_player_id'), 7) == player_identity(row)
                and ("opponentAbbrev" not in raw or raw["opponentAbbrev"] == row.get("opponent"))
                and ("teamAbbrev" not in raw or raw["teamAbbrev"] == row.get("team"))
                and ("gameId" not in raw or native(raw["gameId"],10) == game)
                and ("gameDate" not in raw or raw["gameDate"] == row.get("game_date"))
                and ("source_game_id" not in row or native(row["source_game_id"],10) == game)
                and all(obj.get("toi") is None or observed_toi(obj.get("toi")) for obj in (row, raw))):
            by_game.setdefault(game, []).append(row)
    games = sorted(by_game, key=lambda gid: (max(str(r.get('game_date') or '') for r in by_game[gid]), gid),
                   reverse=True)[:max_games]
    # A player whose blocks are already present may share one of the games
    # selected for another skater. PPP-only rows never add a new request.
    for row in rows:
        if (row.get("blocked_shots") is not None and row.get("power_play_points") is None
                and row.get("game_id") in by_game):
            by_game[row["game_id"]].append(row)
    queried, filled, ppp_filled, failures = 0, 0, 0, 0
    for game_id in games:
        url = f'{API}/gamecenter/{game_id}/boxscore'
        queried += 1
        try:
            box = get_json(url, retries=1)
        except Exception:
            box = None
        if not isinstance(box, dict) or not box:
            failures += 1
            if failures >= 3:
                break  # Don't burn the action budget on an unreachable provider.
            continue
        failures = 0
        for row in by_game[game_id]:
            observed = _boxscore_skater(row, box)
            if observed is None:
                continue
            player, toi = observed
            identity = {
                'source': url, 'game_id': game_id, 'game_date': row['game_date'],
                'player_id': str(row['raw']['source_player_id']), 'team': row['team'],
                'opponent': row['opponent'], 'toi': toi}
            count = player.get("blockedShots")
            if row.get("blocked_shots") is None and type(count) is int and count >= 0:
                row["blocked_shots"] = count
                row["raw"] = {**row["raw"], "nhl_boxscore_blocks": {**identity, "blocked_shots": count}}
                filled += 1
            ppp = player.get("powerPlayPoints")
            points = row.get("hockey_points")
            if (row.get("power_play_points") is None and type(ppp) is int and ppp >= 0
                    and (points is None or ppp <= points)):
                row["power_play_points"] = ppp
                row["raw"] = {**row["raw"], "nhl_boxscore_ppp": {**identity, "power_play_points": ppp}}
                ppp_filled += 1
    if by_game:
        log(f'NHL official boxscore blocks: games={queried}/{len(by_game)} filled={filled} explicit_ppp={ppp_filled}')
    return filled



def main():
    players=pending_players()
    pending_n=len(players)
    # Roster-Prefetch ergaenzt die pending-Spieler (ohne Duplikate), damit NHL-
    # Gamelogs auch dann vorhanden sind, wenn gerade keine NHL-Picks offen sind.
    seen={norm_name(n) for n in players}
    for nm in active_roster_players():
        if norm_name(nm) not in seen:
            seen.add(norm_name(nm)); players.append(nm)
    rows=[]
    for name in players:
        try: rows.extend(logs_for(name,int(os.getenv('LAST_N_GAMES','15'))))
        except Exception as e: warn(f'NHL gamelog failed {name}: {e}')
    enrich_missing_blocks(rows)
    safe_json_write(OUT,rows)
    persist_gamelogs(rows)
    log(f'NHL results done: pending_players={pending_n} roster_added={len(players)-pending_n} players={len(set(r["normalized_name"] for r in rows))} rows={len(rows)}')
if __name__=='__main__': main()
