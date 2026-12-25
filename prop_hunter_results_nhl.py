#!/usr/bin/env python3
"""PROP HUNTER — NHL official pending-pick result/gamelog collector."""
from __future__ import annotations
import os
from datetime import datetime, timezone
from prop_hunter_shared_utils import select_settlement_picks as select_pick_rows, upsert_rows, safe_json_write, log, warn, norm_name, http_json
from prop_hunter_identity_hub import identity_match
from prop_hunter_nhl_stat_preview import native, player_identity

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
    data=http_json(SEARCH,params={'q':name,'culture':'en-us','limit':8},retries=1) or []
    if isinstance(data,dict): data=data.get('searchResults') or data.get('playerSearchResults') or data.get('data') or []
    if not isinstance(data,list): return None
    exact=[]; fuzzy=[]
    for row in data:
        if not isinstance(row,dict) or not row.get('playerId'): continue
        cname=_candidate_name(row)
        if not cname: continue
        if norm_name(cname)==norm_name(name): exact.append(row)
        elif identity_match(name,cname,threshold=96): fuzzy.append(row)
    matches=exact or fuzzy
    if len(matches)>1:
        active=[r for r in matches if str(r.get('active') or '').lower() in ('true','1') or r.get('teamAbbrev') or r.get('currentTeamAbbrev')]
        if len(active)==1: matches=active
    if len(matches)!=1:
        if len(matches)>1: warn(f'NHL player search ambiguous: {name} matches={len(matches)}')
        elif data: warn(f'NHL player search no safe identity match: {name}')
        return None
    return matches[0].get('playerId')

def observed_count(game, key):
    """Only a finite, nonnegative integer is an observed count; zero is real."""
    value = game.get(key)
    if value is None or isinstance(value, bool):
        return None
    try:
        count = float(value)
        return int(count) if count >= 0 and count.is_integer() else None
    except (TypeError, ValueError, OverflowError):
        return None


def goalie_saves(game):
    """Official goalie logs may expose shotsAgainst/goalsAgainst instead of saves."""
    direct = observed_count(game, 'saves')
    if direct is not None:
        return direct
    shots, goals = observed_count(game, 'shotsAgainst'), observed_count(game, 'goalsAgainst')
    return shots - goals if shots is not None and goals is not None and shots >= goals else None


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


def persist_gamelogs(rows):
    # PostgREST bulk writes use the union of payload keys. Group by identical
    # keys so unobserved fields cannot erase verified values on conflict.
    groups = {}
    for row in rows:
        payload = {k: v for k, v in row.items() if k not in _NHL_OBSERVED_STATS or v is not None}
        if observed_toi(payload.get('toi')) is None:
            payload.pop('toi', None)
        groups.setdefault(tuple(sorted(payload)), []).append(payload)
    for keys in sorted(groups, key=len):
        upsert_rows('prop_hunter_player_gamelogs', groups[keys],
                    'sport,league,season,game_id,normalized_name')


def logs_for(name,last_n=30):
    pid=player_id(name)
    if not pid: return []
    data=http_json(f'{API}/player/{pid}/game-log/now',retries=1) or {}
    rows=[]; season=season_id()
    for g in (data.get('gameLog') or [])[:last_n]:
        goals=observed_count(g, 'goals'); assists=observed_count(g, 'assists')
        rows.append({'sport':'NHL','league':'NHL','season':season,'source':'nhl_official_api',
          'source_game_id':str(g.get('gameId') or ''),'game_id':str(g.get('gameId') or ''),
          'game_date':str(g.get('gameDate') or '')[:10],'player_name':name,'normalized_name':norm_name(name),
          'team':g.get('teamAbbrev'),'opponent':g.get('opponentAbbrev'),
          'goals':goals,'assists_hockey':assists,'hockey_points':hockey_points(g, goals, assists),
          'shots_on_goal':observed_count(g, 'shots'),'goalie_saves':goalie_saves(g),
          'blocked_shots':blocked_shots(g),
          'power_play_points':observed_count(g, 'powerPlayPoints'),
          'toi':g.get('toi'),'raw':{**g,'source_player_id':str(pid)}})
    return [r for r in rows if r['game_id'] and r['game_date']]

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

def _boxscore_blocks(row, box):
    """Return an observed skater count only for the exact final official fixture."""
    if not isinstance(box, dict) or str(box.get('gameState') or '').upper() not in ('OFF', 'FINAL'):
        return None
    if str(box.get('id') or '') != row.get('game_id') or box.get('gameDate') != row.get('game_date'):
        return None
    if str(row.get('source') or '') != 'nhl_official_api' or row.get('blocked_shots') is not None:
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
            or "teamAbbrev" in raw and raw["teamAbbrev"] != row["team"]):
        return None
    away, home = box.get('awayTeam'), box.get('homeTeam')
    if not isinstance(away, dict) or not isinstance(home, dict):
        return None
    away, home = away.get('abbrev'), home.get('abbrev')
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
                if isinstance(player, dict) and native(player.get('playerId'), 7) == pid:
                    matches.append((side, group, player))
    if len(matches) != 1:
        return None
    side, group, player = matches[0]
    if side != expected_side or group not in ('forwards', 'defense'):
        return None
    # Zero blocks is valid only for a skater who actually took the ice.
    toi = observed_toi(player.get('toi'))
    count = player.get('blockedShots')
    if toi is None or type(count) is not int or count < 0:
        return None
    return count, toi


def enrich_missing_blocks(rows, *, max_games=None, get_json=None):
    """Bounded one-call-per-game official backup; never replace observed blocks."""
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
                and game.isascii() and game.isdigit() and len(game) == 10
                and isinstance(raw, dict) and player_identity(row) is not None
                and native(raw.get('source_player_id'), 7) == player_identity(row)):
            by_game.setdefault(game, []).append(row)
    games = sorted(by_game, key=lambda gid: (max(str(r.get('game_date') or '') for r in by_game[gid]), gid),
                   reverse=True)[:max_games]
    queried, filled, failures = 0, 0, 0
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
            observed = _boxscore_blocks(row, box)
            if observed is None:
                continue
            count, toi = observed
            row['blocked_shots'] = count
            row['raw'] = {**row['raw'], 'nhl_boxscore_blocks': {
                'source': url, 'game_id': game_id, 'game_date': row['game_date'],
                'player_id': str(row['raw']['source_player_id']), 'team': row['team'],
                'blocked_shots': count, 'toi': toi,
            }}
            filled += 1
    if by_game:
        log(f'NHL official boxscore blocks: games={queried}/{len(by_game)} filled={filled}')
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
