#!/usr/bin/env python3
"""Bounded EuroLeague player-game backfill from the public EuroLeague v2 feed.

Initial mode loads current + previous season game boxscores and keeps at most
the newest 40 games per player. Later runs scan only recent/current-season games.
"""
from __future__ import annotations

import os
import re
import time
from collections import Counter
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, Iterable, List

import requests

from prop_hunter_shared_utils import log, norm_name, select_rows, to_float, upsert_rows

BASE = "https://api-live.euroleague.net/v2/competitions/E/seasons"
MIRROR_BASE = "https://feeds.incrowdsports.com/provider/euroleague-feeds/v2/competitions/E/seasons"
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
        r = requests.get(url, params=params or {}, headers=HEADERS, timeout=TIMEOUT)
        status = int(r.status_code)
        if status in {401, 403, 404, 429}:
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
    if status == 429 and url.startswith(BASE):
        mirror = url.replace(BASE, MIRROR_BASE, 1)
        time.sleep(0.35)
        data2, status2 = _request_json(mirror, params)
        if data2 is not None:
            log(f"EuroLeague mirror fallback OK {mirror}")
            return data2
        log(f"EuroLeague mirror HTTP {status2} {mirror}")
        return None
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
    if not isinstance(payload, dict):
        return []
    rows = payload.get("data") or []
    out = []
    for game in rows if isinstance(rows, list) else []:
        if not isinstance(game, dict):
            continue
        played = game.get("played")
        status = str(game.get("gameStatus") or "").lower()
        if played is not True and status not in {"final", "finished", "completed"}:
            continue
        if game.get("gameCode") is None:
            continue
        out.append(game)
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
    return str(game.get("date") or game.get("localDate") or "")[:10]


def _stat(stats: Dict[str, Any], *names: str) -> float | None:
    for name in names:
        if stats.get(name) not in (None, ""):
            return to_float(stats.get(name))
    return None


def parse_stats(payload: Dict[str, Any], season: str, game: Dict[str, Any]) -> List[Dict[str, Any]]:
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
            if reb is None and oreb is not None and dreb is not None:
                reb = oreb + dreb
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
                "double_double": (sum(1 for v in vals if v >= 10) >= 2) if vals else None,
                "triple_double": (sum(1 for v in vals if v >= 10) >= 3) if vals else None,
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


def _write_candidates(rows, existing):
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
        if row is None or not _identity(row):
            continue
        native_key = (key[0],key[1],_identity(row))
        if new_native.get(native_key) != {key} or old_native.get(native_key,{key}) != {key}:
            continue
        if key not in old:
            yield row
            continue
        prior = old[key]
        if (prior is None or _identity(prior) != _identity(row)
                or prior.get("game_date") != row.get("game_date")):
            continue
        measurable = ("minutes","points","rebounds","assists","pra","ra","pa","pr","threes_made",
                      "steals","blocks","turnovers","double_double","triple_double","team")
        # No partial provider response may erase already known values.
        if any(prior.get(k) is not None and row.get(k) is None for k in measurable):
            continue
        if any(prior.get(k) != row.get(k) for k in measurable) or prior.get("raw") != row.get("raw"):
            yield row


def main() -> int:
    full_mode = os.getenv("PH_EUROLEAGUE_FULL_BACKFILL", "0") == "1"
    days = max(1,min(30,int(os.getenv("PH_EUROLEAGUE_INCREMENTAL_DAYS", "7"))))
    if full_mode:
        days = max(30,min(730,int(os.getenv("PH_EUROLEAGUE_BACKFILL_DAYS","400"))))
    cutoff = (datetime.now(timezone.utc).date()-timedelta(days=days)).isoformat()
    # Read before any provider requests: timeout/quota never becomes "empty DB".
    existing = existing_rows(cutoff)
    seasons = _season_codes() if full_mode else _season_codes()[:1]
    listed = _all_games(seasons)
    by_fixture = {}
    for season, game in listed:
        key = season,str(game.get("gameCode"))
        if key in by_fixture and by_fixture[key] != (season,game):
            by_fixture[key] = None
        elif key not in by_fixture:
            by_fixture[key] = (season,game)
    games = [item for item in by_fixture.values() if item is not None]
    cap = FULL_EVENT_CAP if full_mode else INCREMENTAL_EVENT_CAP
    if cutoff:
        games = [(season,game) for season,game in games if _game_date(game) >= cutoff]
    eligible = len(games)
    games = games[:cap]
    log(f"EuroLeague backfill mode={'manual' if full_mode else 'incremental'} existing={len(existing)} eligible={eligible} events={len(games)} cap={cap} cutoff={cutoff} oldest={min((_game_date(g) for _,g in games),default='none')}")

    pending = []
    written = 0
    processed = 0
    for season, game in games:
        payload = game_stats(season,game.get("gameCode"))
        rows = list(_write_candidates(parse_stats(payload,season,game),existing))
        processed += 1
        pending.extend(rows)
        if len(pending) >= BATCH:
            upsert_rows("prop_hunter_player_gamelogs",pending,"sport,league,season,game_id,normalized_name",strict=True)
            written += len(pending)
            pending.clear()
    if pending:
        upsert_rows("prop_hunter_player_gamelogs",pending,"sport,league,season,game_id,normalized_name",strict=True)
        written += len(pending)
    log(f"EuroLeague backfill done processed_events={processed} written_rows={written}")
    return written


if __name__ == "__main__":
    changed = main()
    outputs = os.getenv("GITHUB_OUTPUT")
    if outputs:
        with open(outputs, "a", encoding="utf-8") as handle:
            handle.write(f"changed={'true' if changed else 'false'}\n")
            handle.write(f"weekly_refresh={'true' if datetime.now(timezone.utc).weekday() == 6 else 'false'}\n")
