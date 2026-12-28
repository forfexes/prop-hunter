#!/usr/bin/env python3
"""Bounded EuroLeague player-game backfill from the public EuroLeague v2 feed.

Initial mode loads current + previous season game boxscores and keeps at most
the newest 40 games per player. Later runs scan only recent/current-season games.
"""
from __future__ import annotations

import os
import math
import re
import time
from collections import Counter
from datetime import date, datetime, timezone, timedelta
from typing import Any, Dict, Iterable, List

import requests

from prop_hunter_shared_utils import log, norm_name, select_rows, upsert_rows

BASE = "https://api-live.euroleague.net/v2/competitions/E/seasons"
LEAGUE = "EUROLEAGUE"
SPORT = "BASKETBALL"
KEEP = max(30, min(40, int(os.getenv("PH_EUROLEAGUE_LAST_N", "40"))))
FULL_EVENT_CAP = max(250, min(500, int(os.getenv("PH_EUROLEAGUE_MAX_EVENTS", "430"))))
INCREMENTAL_EVENT_CAP = max(20, min(100, int(os.getenv("PH_EUROLEAGUE_INCREMENTAL_MAX_EVENTS", "50"))))
INITIAL_COMPLETE_ROWS = max(3000, int(os.getenv("PH_EUROLEAGUE_INITIAL_COMPLETE_ROWS", "5000")))
COOLDOWN = max(0.03, min(0.5, float(os.getenv("PH_EUROLEAGUE_COOLDOWN", "0.08"))))
TIMEOUT = max(5, min(30, int(os.getenv("PH_EUROLEAGUE_TIMEOUT", "12"))))
BATCH = max(100, min(1000, int(os.getenv("PH_EUROLEAGUE_BATCH", "500"))))
HEADERS = {"Accept": "application/json", "User-Agent": "PROP-HUNTER/euroleague-data"}


def _season_codes() -> List[str]:
    explicit = [x.strip().upper() for x in os.getenv("PH_EUROLEAGUE_SEASONS", "").split(",") if x.strip()]
    if explicit:
        return explicit[:2]
    now = datetime.now(timezone.utc)
    current = now.year if now.month >= 8 else now.year - 1
    return [f"E{current}", f"E{current-1}"]


def _request_json(url: str, params: Dict[str, Any] | None = None) -> tuple[Any, int]:
    try:
        r = requests.get(url, params=params or {}, headers=HEADERS, timeout=TIMEOUT, allow_redirects=False)
        status = int(r.status_code)
        if status in {401, 403, 404, 429} or 300 <= status < 400:
            return None, status
        r.raise_for_status()
        return r.json(), status
    except Exception as exc:
        log(f"EuroLeague request failed {url}: {type(exc).__name__}: {exc}")
        return None, 0


def _get(url: str, params: Dict[str, Any] | None = None) -> Any:
    data, status = _request_json(url, params)
    if data is not None:
        return data
    if status in {401, 403, 429}:
        raise RuntimeError(f"EuroLeague source access denied HTTP {status}")
    if status:
        log(f"EuroLeague HTTP {status} {url}")
    return None


def existing_rows(cutoff=None) -> List[Dict[str, Any]]:
    return select_rows(
        "prop_hunter_player_gamelogs",
        limit=None,
        filters={"league": LEAGUE},
        order_by="id",
        minimums={"game_date": cutoff} if cutoff else None,
        columns="id,game_id,source_game_id,game_date,season,source,normalized_name,team,minutes,points,rebounds,assists,pra,ra,pa,pr,threes_made,steals,blocks,turnovers,double_double,triple_double,raw",
        strict=True,
    )


def season_games(season: str) -> List[Dict[str, Any]]:
    payload = _get(f"{BASE}/{season}/games", {"Limit": 1000, "Offset": 0})
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise RuntimeError(f"EuroLeague {season}: schedule unavailable or invalid response shape")
    rows = payload["data"]
    out = []
    for game in rows if isinstance(rows, list) else []:
        if not isinstance(game, dict):
            continue
        if not _completed_fixture(season,game):
            continue
        out.append(game)
    log(f"EuroLeague {season}: schedule_rows={len(rows)} completed_games={len(out)}")
    return out


def game_stats(season: str, game_code: Any) -> Dict[str, Any]:
    payload = _get(f"{BASE}/{season}/games/{game_code}/stats")
    time.sleep(COOLDOWN)
    return payload if isinstance(payload, dict) else {}


def _name(player: Dict[str, Any]) -> str:
    person = player.get("person")
    if isinstance(person, str):
        return person.strip()
    if isinstance(person, dict):
        for key in ("name", "nameLatin", "displayName", "fullName"):
            if person.get(key):
                return str(person[key]).strip()
        first = str(person.get("firstName") or person.get("nameFirst") or "").strip()
        last = str(person.get("lastName") or person.get("nameLast") or "").strip()
        if first or last:
            return f"{first} {last}".strip()
    for key in ("name", "playerName", "displayName"):
        if player.get(key):
            return str(player[key]).strip()
    return ""


def _team(player: Dict[str, Any], side: Dict[str, Any]) -> str | None:
    club = player.get("club")
    if isinstance(club, str):
        return club.strip() or None
    if isinstance(club, dict):
        for key in ("name", "clubName", "clubPermanentName", "abbreviation", "code"):
            if club.get(key):
                return str(club[key]).strip()
    team = side.get("team")
    if isinstance(team, dict):
        for key in ("name", "clubName", "clubPermanentName", "abbreviation", "code"):
            if team.get(key):
                return str(team[key]).strip()
    return None


def _game_date(game: Dict[str, Any]) -> str:
    values = [game[key] for key in ("date","localDate") if game.get(key)]
    days = []
    for value in values:
        if not isinstance(value,str):
            return ""
        try:
            if len(value) == 10:
                days.append(date.fromisoformat(value).isoformat())
            else:
                days.append(datetime.fromisoformat(value.replace("Z","+00:00")).date().isoformat())
        except ValueError:
            return ""
    return days[0] if days and all(day == days[0] for day in days) else ""


def _confirmed_played_scores(season, game):
    """The retained v2 schedule marks finished and scheduled fixtures as Confirmed.

    Require explicit participation and native, coherent complete scores instead of
    treating Confirmed alone as a terminal status.
    """
    if (game.get("played") is not True or not game.get("identifier")
            or not game.get("date") or not game.get("localDate")
            or game.get("confirmedDate") is not True or game.get("confirmedHour") is not True):
        return False
    season_info=game.get("season")
    if not isinstance(season_info, dict) or season_info.get("code") != season or season_info.get("competitionCode") != "E":
        return False
    game_day=_game_date(game)
    if not game_day or game_day>datetime.now(timezone.utc).date().isoformat():
        return False
    all_scores=[]
    clubs=[]
    extra_keys=[]
    phase_totals=[]
    for name in ("local","road"):
        side=game.get(name)
        if not isinstance(side,dict):
            return False
        club=side.get("club")
        if not isinstance(club,dict) or club.get("isVirtual") is not False or not isinstance(club.get("code"),str) or not re.fullmatch(r"[A-Z0-9]{1,12}",club["code"]):
            return False
        clubs.append(club["code"])
        score=side.get("score")
        if type(score) is not int or score<=0:
            return False
        partials=side.get("partials")
        if not isinstance(partials,dict):
            return False
        regular=[partials.get(f"partials{i}") for i in range(1,5)]
        extra=partials.get("extraPeriods")
        if not isinstance(extra,dict) or set(extra)!={str(i+1) for i in range(len(extra))}:
            return False
        ot=[extra[str(i+1)] for i in range(len(extra))]
        # Confirmed is not itself a terminal status; a zero period cannot
        # distinguish unfinished scoring from a complete period in this schema.
        if any(type(n) is not int or n<=0 for n in regular+ot):
            return False
        if sum(regular+ot)!=score:
            return False
        all_scores.append(score)
        extra_keys.append(len(ot))
        phase_totals.append([sum(regular)]+[sum(regular)+sum(ot[:i+1]) for i in range(len(ot))])
    return (clubs[0]!=clubs[1] and all_scores[0]!=all_scores[1]
            and extra_keys[0]==extra_keys[1]
            and phase_totals[0][:-1]==phase_totals[1][:-1])

def _completed_fixture(season, game):
    code = game.get("gameCode")
    if type(code) not in (int,str) or not re.fullmatch(r"[1-9][0-9]*",str(code)):
        return False
    if not re.fullmatch(r"E[0-9]{4}",str(season)) or not _game_date(game):
        return False
    if "identifier" in game and game["identifier"] != f"{season}_{code}":
        return False
    played = game.get("played")
    status = str(game.get("gameStatus") or "").strip().lower()
    final = {"final","finished","completed","played","closed","ended"}
    if status == "confirmed":
        return _confirmed_played_scores(season,game)
    if played is False or (status and status not in final):
        return False
    return played is True or status in final


def _observed(value):
    if type(value) not in (int,float,str):
        return None
    if isinstance(value,str) and not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?",value):
        return None
    try:
        value = float(value)
        return value if math.isfinite(value) and value >= 0 and value.is_integer() else None
    except (ValueError,TypeError,OverflowError):
        return None


def _stat(stats: Dict[str, Any], *names: str) -> float | None:
    values = [_observed(stats[name]) for name in names if name in stats and stats[name] not in (None,"")]
    return values[0] if values and values[0] is not None and all(v == values[0] for v in values) else None


def parse_stats(payload: Dict[str, Any], season: str, game: Dict[str, Any]) -> List[Dict[str, Any]]:
    if not _completed_fixture(season,game):
        return []
    game_code = str(game.get("gameCode") or "")
    game_id = str(game.get("identifier") or f"{season}_{game_code}")
    date = _game_date(game)
    rows: List[Dict[str, Any]] = []
    for side_name in ("local", "road"):
        side = payload.get(side_name) or {}
        if not isinstance(side, dict):
            continue
        for item in side.get("players") or []:
            if not isinstance(item, dict):
                continue
            player = item.get("player") or {}
            stats = item.get("stats") or {}
            if not isinstance(player, dict) or not isinstance(stats, dict):
                continue
            name = _name(player)
            if not name:
                continue
            pts = _stat(stats, "points", "score")
            oreb = _stat(stats, "offensiveRebounds")
            dreb = _stat(stats, "defensiveRebounds")
            reb = _stat(stats, "totalRebounds", "rebounds")
            if oreb is not None and dreb is not None:
                if reb is None and not any(k in stats and stats[k] not in (None,"") for k in ("totalRebounds","rebounds")):
                    reb = oreb + dreb
                elif reb is not None and reb != oreb + dreb:
                    reb = None
            ast = _stat(stats, "assistances", "assists")
            threes = _stat(stats, "fieldGoalsMade3")
            stl = _stat(stats, "steals")
            blk = _stat(stats, "blocksFavour", "blocks")
            tov = _stat(stats, "turnovers")
            vals = [v for v in (pts, reb, ast, stl, blk) if v is not None]
            minutes_seconds = _stat(stats, "timePlayed")
            rows.append({
                "sport": SPORT,
                "league": LEAGUE,
                "country": "EU",
                "season": season,
                "source": "euroleague_v2_game_stats",
                "source_game_id": game_id,
                "game_id": game_id,
                "game_date": date or None,
                "player_name": name,
                "normalized_name": norm_name(name),
                "team": _team(player, side),
                "minutes": round(minutes_seconds / 60.0, 4) if minutes_seconds is not None else None,
                "points": pts,
                "rebounds": reb,
                "assists": ast,
                "pra": (pts + reb + ast) if None not in (pts, reb, ast) else None,
                "ra": (reb + ast) if None not in (reb, ast) else None,
                "pa": (pts + ast) if None not in (pts, ast) else None,
                "pr": (pts + reb) if None not in (pts, reb) else None,
                "threes_made": threes,
                "steals": stl,
                "blocks": blk,
                "turnovers": tov,
                "double_double": (sum(1 for v in vals if v >= 10) >= 2) if len(vals)==5 else None,
                "triple_double": (sum(1 for v in vals if v >= 10) >= 3) if len(vals)==5 else None,
                "raw": {
                    "competition": "E",
                    "season_code": season,
                    "game_code": game_code,
                    "side": side_name,
                    "player": player,
                    "valuation": stats.get("valuation"),
                    "field_goals_made_2": stats.get("fieldGoalsMade2"),
                    "field_goals_made_3": stats.get("fieldGoalsMade3"),
                    "free_throws_made": stats.get("freeThrowsMade"),
                    "offensive_rebounds": stats.get("offensiveRebounds"),
                    "defensive_rebounds": stats.get("defensiveRebounds"),
                },
            })
    return rows


def _all_games(seasons: Iterable[str]) -> List[tuple[str, Dict[str, Any]]]:
    out: List[tuple[str, Dict[str, Any]]] = []
    for season in seasons:
        games = season_games(season)
        log(f"EuroLeague {season}: completed_games={len(games)}")
        out.extend((season, g) for g in games)
    out.sort(key=lambda sg: (_game_date(sg[1]), int(sg[1].get("gameCode") or 0)), reverse=True)
    return out


def _identity(row):
    raw = row.get("raw") or {}
    if not isinstance(raw,dict):
        return None
    player = raw.get("player") or {}
    if not isinstance(player,dict):
        return None
    person = player.get("person") or {}
    if not isinstance(person, dict):
        return None
    # EuroLeague player code is a provider-native identity, not a name.
    code = person.get("code")
    if not isinstance(code, str) or not re.fullmatch(r"[0-9]+", code) or not int(code):
        return None
    player_season = player.get("season")
    if not isinstance(player_season,dict):
        return None
    if (row.get("source") != "euroleague_v2_game_stats"
            or row.get("game_id") != row.get("source_game_id")
            or raw.get("competition") != "E"
            or player_season.get("code") != row.get("season")
            or str(raw.get("season_code")) != str(row.get("season"))
            or str(row.get("game_id")) != f"{raw.get('season_code')}_{raw.get('game_code')}"):
        return None
    return code


def _write_candidates(rows, existing, diagnostics=None):
    # Observational counters only; each unique parsed key receives one outcome.
    diagnostics = Counter() if diagnostics is None else diagnostics
    old = {}
    seen = {}
    old_native = {}
    new_native = {}
    for row in existing:
        key = (row.get("season"), row.get("game_id"), row.get("normalized_name"))
        old[key] = row if key not in old else None
        if _identity(row):
            old_native.setdefault((key[0],key[1],_identity(row)),set()).add(key)
    for row in rows:
        key = (row.get("season"), row.get("game_id"), row.get("normalized_name"))
        seen[key] = row if key not in seen else None
        if _identity(row):
            new_native.setdefault((key[0],key[1],_identity(row)),set()).add(key)
    for key, row in seen.items():
        if row is None:
            diagnostics['duplicate_name_keys'] += 1
            continue
        if not _identity(row):
            diagnostics['invalid_native_keys'] += 1
            continue
        native_key = (key[0],key[1],_identity(row))
        if new_native.get(native_key) != {key} or old_native.get(native_key,{key}) != {key}:
            diagnostics['native_collision_keys'] += 1
            continue
        if key not in old:
            diagnostics['insert_keys'] += 1
            yield row
            continue
        prior = old[key]
        if (prior is None or _identity(prior) != _identity(row)
                or prior.get("game_date") != row.get("game_date")):
            diagnostics['prior_mismatch_keys'] += 1
            continue
        measurable = ("minutes","points","rebounds","assists","pra","ra","pa","pr","threes_made",
                      "steals","blocks","turnovers","double_double","triple_double","team")
        # No partial provider response may erase already known values.
        if any(prior.get(k) is not None and row.get(k) is None for k in measurable):
            diagnostics['partial_keys'] += 1
            continue
        observed_raw = ("field_goals_made_2","field_goals_made_3","free_throws_made",
                        "offensive_rebounds","defensive_rebounds")
        prior_raw, new_raw = prior.get("raw") or {}, row.get("raw") or {}
        if any(_observed(prior_raw.get(k)) is not None and _observed(new_raw.get(k)) is None
               for k in observed_raw):
            diagnostics['partial_keys'] += 1
            continue
        if any(prior.get(k) != row.get(k) for k in measurable) or any(
                _observed(prior_raw.get(k)) != _observed(new_raw.get(k)) for k in observed_raw):
            diagnostics['update_keys'] += 1
            yield row
        else:
            diagnostics['unchanged_keys'] += 1


def main() -> int:
    full_mode = os.getenv("PH_EUROLEAGUE_FULL_BACKFILL", "0") == "1"
    days = max(1,min(30,int(os.getenv("PH_EUROLEAGUE_INCREMENTAL_DAYS", "7"))))
    if full_mode:
        days = max(30,min(730,int(os.getenv("PH_EUROLEAGUE_BACKFILL_DAYS","400"))))
    cutoff = (datetime.now(timezone.utc).date()-timedelta(days=days)).isoformat()
    # Read before any provider requests: timeout/quota never becomes "empty DB".
    existing = existing_rows(None if full_mode else cutoff)
    existing_keys = {(r.get("season"),r.get("game_id"),r.get("normalized_name")) for r in existing}
    counts = Counter(r.get("normalized_name") for r in existing if r.get("normalized_name")) if full_mode else Counter()
    seasons = _season_codes() if full_mode else _season_codes()[:1]
    listed = _all_games(seasons)
    by_fixture = {}
    for season, game in listed:
        key = season,str(game.get("gameCode"))
        if not _completed_fixture(season,game):
            continue
        if key in by_fixture and by_fixture[key] != (season,game):
            by_fixture[key] = None
        elif key not in by_fixture:
            by_fixture[key] = (season,game)
    games = [item for item in by_fixture.values() if item is not None]
    cap = FULL_EVENT_CAP if full_mode else INCREMENTAL_EVENT_CAP
    if cutoff:
        games = [(season,game) for season,game in games if _game_date(game) >= cutoff]
    eligible = len(games)
    if not full_mode and not eligible:
        now = datetime.now(timezone.utc).date().isoformat()
        known = {row["game_id"] for row in existing if row.get("source") == "euroleague_v2_game_stats"
                 and row.get("season") in seasons and isinstance(row.get("game_date"), str)
                 and cutoff <= row["game_date"] <= now and isinstance(row.get("game_id"), str)
                 and row.get("source_game_id") == row["game_id"]
                 and re.fullmatch(re.escape(row["season"]) + r"_[1-9][0-9]*", row["game_id"])}
        if known:
            raise RuntimeError(f"EUROLEAGUE_DISCOVERY_CONTRADICTION: no eligible games; {len(known)} known source fixtures in scanned season/date window")
    games = games[:cap]
    log(f"EuroLeague backfill mode={'manual' if full_mode else 'incremental'} existing={len(existing)} eligible={eligible} events={len(games)} cap={cap} cutoff={cutoff} oldest={min((_game_date(g) for _,g in games),default='none')}")

    pending = []
    written = 0
    processed = 0
    diagnostics = Counter()
    existing_by_fixture = Counter((row.get('season'), row.get('game_id')) for row in existing)
    for season, game in games:
        payload = game_stats(season,game.get("gameCode"))
        parsed = parse_stats(payload,season,game)
        diagnostics['empty_payload_events'] += int(not payload)
        diagnostics['unparsed_events'] += int(not parsed)
        diagnostics['parsed_rows'] += len(parsed)
        diagnostics['existing_fixture_rows'] += existing_by_fixture[(season, str(game.get('identifier') or f"{season}_{game.get('gameCode')}"))]
        rows = list(_write_candidates(parsed, existing, diagnostics))
        processed += 1
        for row in rows:
            key = row["season"],row["game_id"],row["normalized_name"]
            if full_mode and key not in existing_keys:
                if counts[row["normalized_name"]] >= KEEP:
                    diagnostics['keep_blocked_keys'] += 1
                    continue
                counts[row["normalized_name"]] += 1
            pending.append(row)
        if len(pending) >= BATCH:
            upsert_rows("prop_hunter_player_gamelogs",pending,"sport,league,season,game_id,normalized_name",strict=True)
            written += len(pending)
            pending.clear()
    if pending:
        upsert_rows("prop_hunter_player_gamelogs",pending,"sport,league,season,game_id,normalized_name",strict=True)
        written += len(pending)
    fields = ('empty_payload_events','unparsed_events','parsed_rows','existing_fixture_rows',
              'duplicate_name_keys','invalid_native_keys','native_collision_keys','prior_mismatch_keys',
              'partial_keys','unchanged_keys','insert_keys','update_keys','keep_blocked_keys')
    log('EuroLeague observations ' + ' '.join(f'{key}={diagnostics[key]}' for key in fields))
    log(f"EuroLeague backfill done processed_events={processed} written_rows={written}")
    return written


if __name__ == "__main__":
    changed = main()
    outputs = os.getenv("GITHUB_OUTPUT")
    if outputs:
        with open(outputs, "a", encoding="utf-8") as handle:
            handle.write(f"changed={'true' if changed else 'false'}\n")
            handle.write(f"weekly_refresh={'true' if datetime.now(timezone.utc).weekday() == 6 else 'false'}\n")
