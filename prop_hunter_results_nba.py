#!/usr/bin/env python3
"""PROP HUNTER — NBA RESULTS

Pending-pick-driven NBA gamelogs. Primary: nba_api for explicitly selected
players. Fallback: public ESPN scoreboard + summary for the exact pending games.
Never sweeps the complete NBA player list.
"""
from __future__ import annotations

import os
import math
from prop_hunter_basketball_boxscore import official_gameday, observed_stats, measured_count, espn_verified_opponent
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from prop_hunter_shared_utils import (
    http_json, log, norm_name, safe_json_write, select_settlement_picks as select_pick_rows, to_float,
    upsert_rows, warn
)

OUT = "prop_hunter_results_nba_raw.json"

def current_nba_season(now=None):
    now = now or datetime.now(timezone.utc)
    # Treat September as the upcoming season so preseason picks in late September
    # are not queried against the previous year's player logs.
    start = now.year if now.month >= 9 else now.year - 1
    return f"{start}-{(start+1)%100:02d}"

def _pending(row):
    return str(row.get("status") or row.get("result") or "pending").strip().lower() in {
        "", "pending", "open", "none", "null", "unsettled"
    }

def _is_nba(row):
    return str(row.get("league") or row.get("sport") or "").upper() == "NBA"

def _date_only(value):
    if not value:
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except Exception:
        try:
            return datetime.fromisoformat(text[:10]).date()
        except Exception:
            return None

def _pick_date(row):
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    for v in (
        row.get("commence_time"), raw.get("commence_time"), row.get("game_date"),
        row.get("sent_date"), row.get("date"), row.get("created_at")
    ):
        d = _date_only(v)
        if d:
            return d
    return None

def _quoted_start(row):
    raw = row.get('raw') if isinstance(row.get('raw'), dict) else {}
    value = row.get('commence_time') or raw.get('commence_time')
    try:
        parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else None
    except (TypeError, ValueError):
        return None

def _native_id(value):
    text = str(value or '')
    return text if text.isascii() and text.isdigit() and int(text) > 0 else None

def _game_text(row):
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    return " ".join(str(x or "") for x in (
        row.get("game"), row.get("team"), row.get("home_team"), row.get("away_team"),
        raw.get("game"), raw.get("home_team"), raw.get("away_team")
    )).lower()

def pending_picks(limit=5000):
    return [r for r in select_pick_rows(limit=limit) if _pending(r) and _is_nba(r)]

def pending_players(picks):
    seen = {}
    for r in picks:
        n = str(r.get("player_name") or r.get("player") or "").strip()
        if n:
            seen.setdefault(norm_name(n), n)
    return list(seen.values())[:max(1, int(os.getenv("NBA_RESULTS_PLAYER_CAP", "40")))]

def nba_api_gameday(value):
    text = str(value or "").strip()
    for fmt in ("%b %d, %Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            pass
    return None


def nba_api_player_logs(players=None, season=None, last_n=20):
    try:
        from nba_api.stats.static import players as nba_players
        from nba_api.stats.endpoints import playergamelog
    except Exception as e:
        warn(f"nba_api unavailable: {e}")
        return []
    season = season or os.getenv("NBA_SEASON") or current_nba_season()
    wanted = {norm_name(x) for x in (players or []) if x}
    if not wanted:
        log("NBA results: no pending players -> skip nba_api")
        return []
    all_players = nba_players.get_players()
    selected = [p for p in all_players if norm_name(p.get("full_name")) in wanted]
    if not selected:
        for p in all_players:
            pn = norm_name(p.get("full_name"))
            if any(w in pn or pn in w for w in wanted):
                selected.append(p)
    rows = []
    api_timeout = int(os.getenv("NBA_RESULTS_TIMEOUT", "8"))
    for p in selected[:int(os.getenv("NBA_RESULTS_PLAYER_CAP", "40"))]:
        full = p.get("full_name")
        try:
            gl = playergamelog.PlayerGameLog(
                player_id=p.get("id"), season=season,
                season_type_all_star=os.getenv("NBA_SEASON_TYPE", "Regular Season"),
                timeout=api_timeout,
            )
            df = gl.get_data_frames()[0]
        except Exception as e:
            warn(f"NBA gamelog failed {full}: {e}")
            continue
        for _, r in df.head(last_n).iterrows():
            labels = ["MIN", "PTS", "REB", "AST", "STL", "BLK", "TO"]
            observed = observed_stats({"labels": labels}, {"stats": [
                r.get(key) for key in ("MIN", "PTS", "REB", "AST", "STL", "BLK", "TOV")
            ]})
            if not observed or not observed["minutes"] or observed["minutes"] <= 0:
                continue
            pts, reb, ast = (observed[key] for key in ("points", "rebounds", "assists"))
            gameday = nba_api_gameday(r.get("GAME_DATE"))
            if not gameday:
                continue
            gid = str(r.get("Game_ID") or r.get("GAME_ID") or "")
            rows.append({
                "sport": "BASKETBALL", "league": "NBA", "season": season, "source": "nba_api",
                "source_game_id": gid, "game_id": gid,
                "game_date": gameday,
                "player_name": full, "normalized_name": norm_name(full), "opponent": str(r.get("MATCHUP") or ""),
                "minutes": to_float(r.get("MIN")), "points": pts, "rebounds": reb, "assists": ast,
                "pra": observed["pra"], "ra": observed["ra"], "threes_made": to_float(r.get("FG3M")),
                "steals": observed["steals"], "blocks": observed["blocks"], "turnovers": to_float(r.get("TOV")),
                "double_double": observed["double_double"],
                "triple_double": observed["triple_double"],
                "raw": dict(r),
            })
    return rows

def _made(v):
    if isinstance(v, str) and re.fullmatch(r"[0-9]+[-/][0-9]+", v.strip()):
        made, attempted = map(int, re.split(r"[-/]", v.strip(), maxsplit=1))
        return made if made <= attempted else None
    return measured_count(v)

def espn_scoreboard(ymd):
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
    return (http_json(url, params={"dates": ymd}, retries=1) or {}).get("events", []) or []

def _event_final(ev):
    typ = (ev.get("status") or {}).get("type") or {}
    return typ.get("completed") is True and str(typ.get("state") or "post").lower() == "post"


def _event_team_names(ev):
    comp = (ev.get("competitions") or [{}])[0]
    out = []
    for c in comp.get("competitors") or []:
        t = c.get("team") or {}
        for k in ("displayName", "shortDisplayName", "name", "abbreviation"):
            if t.get(k):
                out.append(str(t[k]).lower())
    return out

def _ordered_teams(competition):
    """Two distinct official teams, each assigned its explicit home/away role."""
    result = {}
    for comp in competition.get("competitors") or []:
        if not isinstance(comp, dict):
            return None
        role, team = comp.get("homeAway"), comp.get("team") or {}
        names = sorted({norm_name(team.get(k)) for k in
                        ("displayName", "shortDisplayName", "name", "abbreviation")
                        if team.get(k)})
        native = _native_id(team.get("id"))
        if (role not in ("away", "home") or role in result or not names
                or (team.get("id") is not None and native is None)):
            return None
        result[role] = {"id": native, "names": names}
    if set(result) != {"away", "home"}:
        return None
    a, h = result["away"], result["home"]
    if (a["id"] and a["id"] == h["id"]) or set(a["names"]) & set(h["names"]):
        return None
    return result


def _same_ordered_teams(a, b):
    if not a or not b:
        return False
    for role in ("away", "home"):
        x, y = a[role], b[role]
        if x["id"] and y["id"] and x["id"] != y["id"]:
            return False
        # Native ID equality cannot rescue a contradictory name/team role.
        if not set(x["names"]) & set(y["names"]):
            return False
    return True


def _event_matches(ev, pick):
    wanted_start = _quoted_start(pick)
    if wanted_start:
        try:
            actual_start = datetime.fromisoformat(str(ev.get("date")).replace("Z", "+00:00"))
            if actual_start.tzinfo is None:
                return False
            if abs((actual_start - wanted_start).total_seconds()) > 900:
                # Reuse only the existing reviewed historical settlement
                # crosswalk; never broaden the normal 15-minute tolerance.
                from prop_hunter_settler import _explicit_nba_fixture_id
                if (_explicit_nba_fixture_id(pick) != _native_id(ev.get("id"))
                        or actual_start != datetime.fromisoformat("2026-12-17T02:47:00+00:00")):
                    return False
        except (TypeError, ValueError):
            return False
    game = _game_text(pick)
    if not game:
        return False
    # Require BOTH teams from the ESPN event to be represented in the quoted
    # sportsbook matchup. One shared city/nickname is not enough and previously
    # allowed players to be attached to the wrong NBA event.
    comp = (ev.get("competitions") or [{}])[0]
    matched_teams = 0
    for c in comp.get("competitors") or []:
        t = c.get("team") or {}
        variants = [str(t.get(k) or "").lower() for k in ("displayName","shortDisplayName","name","abbreviation")]
        variants = [v for v in variants if v]
        ok = any(v in game for v in variants)
        if not ok:
            tokens = {tok for v in variants for tok in re.split(r"[^a-z0-9]+", v) if len(tok) >= 4}
            ok = any(tok in game for tok in tokens)
        if ok:
            matched_teams += 1
    return matched_teams >= 2

def _espn_game_payload(game_id):
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
    data = http_json(url, params={"event": game_id}, retries=1) or {}
    if ((data.get("boxscore") or {}).get("players") or []):
        return data, "espn_summary"
    # Independent keyless ESPN CDN fallback. The payload mirrors the site
    # summary under gamepackageJSON and often survives site-summary gaps.
    cdn = http_json("https://cdn.espn.com/core/nba/boxscore",
                    params={"xhr": 1, "gameId": game_id}, retries=1) or {}
    package = cdn.get("gamepackageJSON") if isinstance(cdn, dict) else {}
    if isinstance(package, dict) and ((package.get("boxscore") or {}).get("players") or []):
        return package, "espn_cdn_boxscore"
    return data, "espn_summary"

def espn_summary_players(game_id, wanted):
    data, result_source = _espn_game_payload(game_id)
    wanted_n = {norm_name(x) for x in wanted if x}
    rows = []
    header = data.get("header") or {}
    competition = (header.get("competitions") or [{}])[0]
    native = _native_id(game_id)
    ids = [obj.get("id") for obj in (header, competition) if obj.get("id") is not None]
    if not native or not ids or any(_native_id(value) != native for value in ids):
        return []
    if not _event_final(competition):
        return []
    start_time = competition.get("date")
    # Keep official matchup evidence with the observed boxscore, not the quote.
    fixture_teams = []
    fixture_home_away = {}
    fixture_role_conflict = False
    for competitor in competition.get("competitors") or []:
        team_info = competitor.get("team") or {}
        names = [str(team_info[k]) for k in ("displayName", "shortDisplayName", "name", "abbreviation")
                 if team_info.get(k)]
        if names:
            fixture_teams.append(names)
            role = competitor.get("homeAway")
            if role not in ("home", "away") or role in fixture_home_away:
                fixture_role_conflict = True
            else:
                fixture_home_away[role] = names
    if len(fixture_teams) != 2:
        fixture_teams = []
    if fixture_role_conflict or set(fixture_home_away) != {"home", "away"} or len(fixture_teams) != 2:
        fixture_home_away = {}
    if not fixture_home_away:
        return []
    fixture_identity = _ordered_teams(competition)
    if not fixture_identity:
        return []
    fixture_final = True
    game_date = official_gameday(start_time)
    if not game_date or not _quoted_start({"commence_time": start_time}):
        return []
    # Count original native identities before dropping unplayed/unobserved rows;
    # the same-name ambiguity must survive normalized-name storage deduplication.
    fixture_name_ids = {}
    for team_box in ((data.get("boxscore") or {}).get("players") or []):
        for stat_group in team_box.get("statistics") or []:
            for entry in stat_group.get("athletes") or []:
                athlete_info = entry.get("athlete") or {}
                athlete_name = norm_name(athlete_info.get("displayName") or athlete_info.get("shortName"))
                native_id = str(athlete_info.get("id") or "")
                if athlete_name:
                    fixture_name_ids.setdefault(athlete_name, set()).add(
                        native_id if native_id.isdigit() and int(native_id) > 0 else None)
    for tb in ((data.get("boxscore") or {}).get("players") or []):
        team_info = tb.get("team") or {}
        team = team_info.get("displayName") or team_info.get("abbreviation")
        roles = [role for role, identity in fixture_identity.items()
                 if team and norm_name(team) in identity["names"]]
        box_team_id = _native_id(team_info.get("id"))
        if (len(roles) != 1 or (team_info.get("id") is not None and not box_team_id)
                or (box_team_id and fixture_identity[roles[0]]["id"]
                    and box_team_id != fixture_identity[roles[0]]["id"])):
            continue
        opponent = espn_verified_opponent(
            competition, ((data.get("boxscore") or {}).get("players") or []), tb, roles[0], norm_name)
        for group in tb.get("statistics") or []:
            labels = group.get("labels") or group.get("keys") or []
            for ath in group.get("athletes") or []:
                info = ath.get("athlete") or {}
                name = info.get("displayName") or info.get("shortName")
                if not name or (wanted_n and norm_name(name) not in wanted_n):
                    continue
                athlete_id = _native_id(info.get("id"))
                if (not athlete_id or fixture_name_ids.get(norm_name(name)) != {athlete_id}
                        or not labels or len(labels) != len(ath.get("stats") or [])):
                    continue
                observed = observed_stats(group, ath)
                if not observed:
                    continue
                minutes = observed.get("minutes")
                if (isinstance((observed.get("stat_map") or {}).get("MIN"), bool)
                        or minutes is None or not math.isfinite(minutes) or minutes <= 0):
                    continue
                sm = observed["stat_map"]
                pts, reb, ast = (observed[k] for k in ("points", "rebounds", "assists"))
                rows.append({
                    "sport": "BASKETBALL", "league": "NBA", "season": current_nba_season(), "source": result_source,
                    "source_game_id": str(game_id), "game_id": str(game_id), "game_date": game_date,
                    "player_name": name, "normalized_name": norm_name(name), "team": team,
                    **({"opponent": opponent} if opponent else {}),
                    "minutes": minutes, "points": pts, "rebounds": reb, "assists": ast,
                    "pra": observed["pra"], "ra": observed["ra"], "threes_made": _made(sm["3PM"] if "3PM" in sm else sm.get("3PT")),
                    "steals": observed["steals"], "blocks": observed["blocks"],
                    "turnovers": measured_count(sm["TO"] if "TO" in sm else sm.get("TOV")),
                    "double_double": observed["double_double"],
                    "triple_double": observed["triple_double"],
                    "raw": {"stat_map": sm, "athlete": info, "start_time_utc": start_time, "fixture_teams": fixture_teams,
                            "fixture_home_away": fixture_home_away, "fixture_final": fixture_final, "fixture_event_id": native,
                            "fixture_ordered_identity": fixture_identity, "boxscore_team_id": box_team_id,
                            "boxscore_team_role": roles[0],
                            "fixture_athlete_name_unique": bool(
                                len(fixture_name_ids.get(norm_name(name), set())) == 1
                                and None not in fixture_name_ids.get(norm_name(name), set()))},
                })
    unique, conflict = {}, set()
    for row in rows:
        key = row["normalized_name"]
        if key in unique and unique[key] != row:
            conflict.add(key)
        unique.setdefault(key, row)
    return [row for key,row in unique.items() if key not in conflict]

def espn_pending_logs(picks):
    by_date = {}
    exact_dates = {}
    today = datetime.now(timezone.utc).date()
    for p in picks:
        start = _quoted_start(p)
        dated_game = official_gameday(start.isoformat()) if start else None
        d = datetime.fromisoformat(dated_game).date() if dated_game else _pick_date(p)
        if d is None:
            continue
        # Exact kickoffs map to the actual US scoreboard day only.
        # Older ambiguous rows retain the existing ± one-day lookup.
        days = (d,) if start else (d - timedelta(days=1), d, d + timedelta(days=1))
        for dd in days:
            key = dd.strftime("%Y%m%d")
            by_date.setdefault(key, []).append(p)
            if start and today - timedelta(days=7) <= dd <= today:
                exact_dates.setdefault(key, set()).add(
                    (norm_name(p.get("player_name") or p.get("player")), str(start)))
    max_dates = max(1, min(5, int(os.getenv("NBA_ESPN_MAX_DATES", "5"))))
    max_events = max(1, min(16, int(os.getenv("NBA_ESPN_MAX_EVENTS", "16"))))
    # At most two catch-up days prioritized, preserving historical rotation.
    priority = sorted(exact_dates, key=lambda key: (len(exact_dates[key]), key),
                      reverse=True)[:min(2, max_dates - 1)]
    from prop_hunter_scan_dates import select_scan_dates
    rest = {key: rows for key, rows in by_date.items() if key not in priority}
    chosen = [(key, by_date[key]) for key in priority]
    chosen += select_scan_dates(rest, max_dates - len(priority), today)
    event_players = {}
    event_starts = {}
    event_days = {}
    event_teams = {}
    rejected = set()
    for ymd, ps in chosen:
        for ev in espn_scoreboard(ymd):
            eid = _native_id(ev.get("id"))
            if not eid:
                continue
            board_start = _quoted_start({"commence_time": ev.get("date")})
            comp = (ev.get("competitions") or [{}])[0]
            board_teams = _ordered_teams(comp)
            if (not _event_final(ev) or not board_start or not board_teams
                    or official_gameday(board_start.isoformat()).replace("-", "") != ymd
                    or (comp.get("id") is not None and _native_id(comp.get("id")) != eid)
                    or ("status" in comp and not _event_final(comp))
                    or ("date" in comp and _quoted_start({"commence_time": comp["date"]}) != board_start)):
                rejected.add(eid)
                continue
            if eid in event_starts and (event_starts[eid] != board_start
                    or not _same_ordered_teams(event_teams[eid], board_teams)):
                rejected.add(eid)
                continue
            # Record ALL native event sightings, even those without a pending
            # match, so an earlier or later contradictory duplicate poisons
            # the entire ID instead of silently keeping the first result.
            event_starts[eid] = board_start
            event_teams.setdefault(eid, board_teams)
            event_days.setdefault(eid, ymd)
            matched = [p for p in ps if _event_matches(ev, p)]
            if matched:
                event_players.setdefault(eid, set()).update(
                    str(p.get("player_name") or p.get("player") or "").strip() for p in matched
                )
    for eid in rejected:
        event_players.pop(eid, None)
    # Reserve a bounded share of summary lookups for the rotated backlog.
    # Within each group prioritize more actual pending names, then native ID.
    fresh = sorted((eid for eid in event_players if event_days[eid] in priority),
                   key=lambda eid: (-len(event_players[eid]), eid))
    debt = sorted((eid for eid in event_players if event_days[eid] not in priority),
                  key=lambda eid: (-len(event_players[eid]), eid))
    reserve = min(len(debt), max(1, max_events // 4)) if max_events > 1 else 0
    selected = fresh[:max_events - reserve]
    selected += debt[:max_events - len(selected)]
    selected += [eid for eid in fresh if eid not in selected][:max_events - len(selected)]
    log(f"NBA recovery: scoreboard_dates={len(chosen)}/{max_dates} "
        f"priority_dates={','.join(priority) or 'none'} "
        f"summary_events={len(selected)}/{max_events} "
        f"older_events={sum(eid in debt for eid in selected)}")
    rows = []
    for eid in selected:
        names = event_players[eid]
        for row in espn_summary_players(eid, names):
            start = _quoted_start({"commence_time": (row.get("raw") or {}).get("start_time_utc")})
            raw = row.get("raw") or {}
            role = raw.get("boxscore_team_role")
            board_team = event_teams[eid].get(role)
            box_id = raw.get("boxscore_team_id")
            if (start is not None and abs((start - event_starts[eid]).total_seconds()) <= 900
                    and row.get("game_id") == row.get("source_game_id") == eid
                    and board_team and norm_name(row.get("team")) in board_team["names"]
                    and not (box_id and board_team["id"] and box_id != board_team["id"])
                    and _same_ordered_teams(event_teams[eid], raw.get("fixture_ordered_identity"))):
                rows.append(row)
    return rows

def dedupe_player_date(rows):
    priority = {"nba_api": 3, "espn_summary": 2, "espn_cdn_boxscore": 1}
    best = {}
    espn_ids = {}
    conflicts = set()
    for r in rows:
        if not r.get("normalized_name") or not r.get("game_date"):
            continue
        k = (r.get("normalized_name"), r.get("game_date"))
        if str(r.get("source") or "").startswith("espn"):
            ids = espn_ids.setdefault(k, set())
            ids.add(r.get("game_id"))
            if len(ids) > 1:
                conflicts.add(k)
        cur = best.get(k)
        if cur is None or priority.get(r.get("source"), 0) > priority.get(cur.get("source"), 0):
            best[k] = r
    return [row for key,row in best.items() if key not in conflicts]

def main():
    picks = pending_picks(limit=int(os.getenv("NBA_PICK_SCAN_LIMIT", "5000")))
    names = pending_players(picks)
    # ESPN event summaries are faster and event-scoped. stats.nba.com is kept as
    # an opt-in fallback because repeated PlayerGameLog calls routinely time out
    # on GitHub runners and can waste a full minute without adding a single row.
    rows = espn_pending_logs(picks)
    if str(os.getenv("PH_NBA_API_RESULTS_ENABLED", "0")).lower() in {"1","true","yes","on"}:
        rows.extend(nba_api_player_logs(names, last_n=int(os.getenv("LAST_N_GAMES", "20"))))
    else:
        log("NBA results: nba_api disabled; using event-scoped ESPN summaries")
    rows = dedupe_player_date(rows)
    safe_json_write(OUT, rows)
    if rows:
        upsert_rows("prop_hunter_player_gamelogs", rows, "sport,league,season,game_id,normalized_name")
    log(f"NBA results done: pending={len(picks)} players={len(names)} rows={len(rows)}")

if __name__ == "__main__":
    main()
