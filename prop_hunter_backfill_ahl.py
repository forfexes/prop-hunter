#!/usr/bin/env python3
"""Bounded AHL player-game backfill from the public HockeyTech feed.

Fetches players who have appeared in the current regular season, then combines
their current + previous regular-season game-by-game logs. The global gamelog
retention job keeps only the newest 40 games per player.
"""
from __future__ import annotations

import json
import os
import re
import time
from datetime import date
from collections import Counter
from typing import Any, Dict, Iterable, List

import requests

from prop_hunter_shared_utils import (
    log, norm_name, to_float, upsert_rows, table_supabase_client,
    _check_quota, _reserve_read, _measure_read, _raise_on_quota,
)

BASE = "https://lscluster.hockeytech.com/feed/index.php"
def _authorized() -> bool:
    # A publicly visible client key is not a data-use license. Require explicit
    # owner-confirmed data rights and a separately provisioned provider key.
    return (os.getenv("PH_AHL_DATA_RIGHTS_VERIFIED", "").strip() == "1"
            and bool(os.getenv("PH_AHL_HOCKEYTECH_KEY", "").strip()))

CLIENT = "ahl"
LEAGUE_ID = "4"
SITE_ID = "3"
LEAGUE = "AHL"
SPORT = "ICE_HOCKEY"
KEEP = max(30, min(40, int(os.getenv("PH_AHL_LAST_N", "40"))))
PROFILE_LIMIT = max(25, min(600, int(os.getenv("PH_AHL_PROFILE_LIMIT", "250"))))
COOLDOWN = max(0.25, float(os.getenv("PH_AHL_COOLDOWN", "0.52")))
TIMEOUT = max(4, min(20, int(os.getenv("PH_AHL_TIMEOUT", "10"))))
BATCH = max(100, min(1000, int(os.getenv("PH_AHL_BATCH", "500"))))


def _clean_jsonp(text: str) -> Any:
    text = str(text or "").strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if not starts:
        return None
    start = min(starts)
    end_char = "}" if text[start] == "{" else "]"
    end = text.rfind(end_char)
    if end < start:
        return None
    try:
        return json.loads(text[start:end + 1])
    except Exception:
        return None


def _get(params: Dict[str, Any]) -> Any:
    if not _authorized():
        log("AHL HockeyTech blocked: data rights or configured provider key missing")
        return None
    payload = dict(params)
    payload["key"] = os.environ["PH_AHL_HOCKEYTECH_KEY"].strip()
    payload.setdefault("client_code", CLIENT)
    payload.setdefault("league_id", LEAGUE_ID)
    try:
        r = requests.get(
            BASE,
            params=payload,
            timeout=TIMEOUT,
            headers={"Accept": "application/json,text/javascript,*/*", "User-Agent": "PROP-HUNTER/ahl-data"},
        )
        if r.status_code in {401, 403, 429}:
            log(f"AHL HockeyTech HTTP {r.status_code} view={payload.get('view')}")
            return None
        r.raise_for_status()
        return _clean_jsonp(r.text)
    except Exception as exc:
        log(f"AHL HockeyTech request failed view={payload.get('view')}: {type(exc).__name__}")
        return None


def _sitekit(payload: Any) -> Dict[str, Any]:
    if isinstance(payload, dict):
        value = payload.get("SiteKit")
        if isinstance(value, dict):
            return value
        return payload
    return {}


def _season_id(item: Any) -> int | None:
    if not isinstance(item, dict):
        return None
    for key in ("season_id", "seasonId", "id", "season"):
        try:
            value = int(str(item.get(key) or "").strip())
            if value > 0:
                return value
        except Exception:
            pass
    return None


def resolve_regular_seasons() -> List[int]:
    explicit = [x.strip() for x in os.getenv("PH_AHL_SEASONS", "").split(",") if x.strip()]
    if explicit:
        return [int(x) for x in explicit[:2]]

    payload = _get({
        "feed": "statviewfeed",
        "view": "bootstrap",
        "season": os.getenv("PH_AHL_BOOTSTRAP_SEASON", "90"),
        "pageName": "scorebar",
        "site_id": SITE_ID,
    })
    root = _sitekit(payload)
    values = root.get("regularSeasons") or root.get("regular_seasons") or []
    ids = sorted({sid for sid in (_season_id(x) for x in values) if sid}, reverse=True)
    if len(ids) >= 2:
        return ids[:2]

    current = None
    try:
        current = int(root.get("current_season_id") or 0)
    except Exception:
        current = None
    fallback = []
    if current:
        fallback.append(current)
        # HockeyTech commonly assigns the intervening playoff season the next id.
        if current >= 2:
            fallback.append(current - 2)
    for candidate in (92, 90):
        if candidate not in fallback:
            fallback.append(candidate)
    return fallback[:2]


def _unwrap_players(payload: Any) -> List[Dict[str, Any]]:
    root = _sitekit(payload)
    players = root.get("Players") or root.get("players")
    if isinstance(players, list):
        return [dict(x.get("row") or x) for x in players if isinstance(x, dict)]

    if isinstance(payload, list):
        out = []
        for top in payload:
            for section in (top.get("sections") or []) if isinstance(top, dict) else []:
                for item in section.get("data") or []:
                    if isinstance(item, dict):
                        row = item.get("row") or item
                        if isinstance(row, dict):
                            out.append(dict(row))
        return out
    return []


def current_players(season: int) -> List[Dict[str, Any]]:
    payload = _get({
        "feed": "statviewfeed",
        "view": "players",
        "season": season,
        "team": "all",
        "site_id": SITE_ID,
        "start": 0,
        "limit": 2000,
    })
    rows = _unwrap_players(payload)
    seen: Dict[str, Dict[str, Any]] = {}
    conflicting = set()
    for row in rows:
        pid = _unique_id((row, ("player_id", "playerId", "id")))
        name = str(row.get("playerName") or row.get("name") or "").strip()
        gp = to_float(row.get("GP") if row.get("GP") is not None else row.get("games_played"), 0) or 0
        if not pid or not name or gp <= 0:
            continue
        item = dict(row)
        item["_player_id"] = pid
        item["_player_name"] = name
        item["_gp"] = gp
        if pid in seen and norm_name(seen[pid]["_player_name"]) != norm_name(name):
            conflicting.add(pid)
        seen[pid] = item
    return sorted((item for pid, item in seen.items() if pid not in conflicting), key=lambda r: (-float(r.get("_gp") or 0), r.get("_player_name") or ""))


def _game_rows(profile: Any) -> Iterable[Dict[str, Any]]:
    root = _sitekit(profile)
    gbg = root.get("gameByGame") or root.get("game_by_game") or []
    for block in gbg if isinstance(gbg, list) else []:
        if not isinstance(block, dict):
            continue
        for section in block.get("sections") or []:
            if not isinstance(section, dict):
                continue
            for item in section.get("data") or []:
                if isinstance(item, dict):
                    yield item


def _native_id(value: Any) -> str | None:
    return str(value) if type(value) in (int, str) and re.fullmatch(r"[1-9][0-9]*", str(value)) else None


def _unique_id(*sources) -> str | None:
    ids = [_native_id(obj[key]) for obj, keys in sources if isinstance(obj, dict)
           for key in keys if key in obj]
    return ids[0] if ids and ids[0] and all(value == ids[0] for value in ids) else None


def _nested_game_id(item: Dict[str, Any], row: Dict[str, Any]) -> str | None:
    prop = item.get("prop")
    game = prop.get("game") if isinstance(prop, dict) else None
    return _unique_id(
        (game, ("gameLink", "game_link", "id")),
        (prop, ("game.gameLink", "gameLink")),
        (row, ("game_id", "gameId", "game_link", "gameLink")),
    )


def _observed_count(value: Any) -> int | None:
    if type(value) not in (int, str) or not re.fullmatch(r"[0-9]+", str(value)):
        return None
    return int(value)


def _exact_date(row: Dict[str, Any]) -> str | None:
    days = [row[k] for k in ("date_played", "date") if k in row]
    if not days or not isinstance(days[0], str) or not all(day == days[0] for day in days):
        return None
    try:
        return days[0] if date.fromisoformat(days[0]).isoformat() == days[0] else None
    except ValueError:
        return None


def _game_teams(value):
    if not isinstance(value, str):
        return None
    teams = re.fullmatch(r"([A-Z]{2,4}) @ ([A-Z]{2,4})", value)
    return teams.groups() if teams and teams[1] != teams[2] else None


def _historical_side(row, teams):
    # Current roster teamCode does not establish the team for an old game.
    sides = [row[k] for k in ("teamCode", "team_code") if k in row]
    if sides and sides[0] in teams and all(side == sides[0] for side in sides):
        return sides[0], next(team for team in teams if team != sides[0])
    return None


def _unique_profile_rows(rows):
    """One native game/player across requested seasons; conflicts stay unresolved."""
    by_key = {}
    conflicts = set()
    for row in rows:
        raw = row["raw"]
        key = row["game_id"], raw["player_id"]
        proof = {k: v for k, v in row.items() if k not in ("season", "raw")}
        proof["raw"] = {k: v for k, v in raw.items() if k != "hockeytech_season_id"}
        if key in by_key:
            if by_key[key][0] != proof:
                conflicts.add(key)
        else:
            by_key[key] = (proof, row)
    return [row for key, (_, row) in by_key.items() if key not in conflicts]


def fetch_profile(player_id: str, season: int) -> Any:
    data = _get({
        "feed": "statviewfeed",
        "view": "player",
        "player_id": player_id,
        "season_id": season,
        "site_id": SITE_ID,
        "lang": "en",
        "statsType": "standard",
    })
    time.sleep(COOLDOWN)
    return data


def existing_player_ids() -> Counter:
    """Complete bounded AHL inventory via the existing league/date index.

    Exact totals before/after detect count drift, not an atomic snapshot.
    Never return a partial inventory or infer a missing native player ID.
    """
    table = "prop_hunter_player_gamelogs"
    columns = "id,league,game_date,player_id:raw->player_id"
    page_size, max_rows = 500, 50000
    _check_quota()
    client = table_supabase_client(table)
    if client is None:
        raise RuntimeError("AHL inventory: Supabase unavailable")

    def read(query, projection, size):
        _check_quota()
        try:
            _reserve_read(table, projection, size)
            response = query.execute()
        except Exception as exc:
            _raise_on_quota(exc)
            raise
        if not isinstance(response.data, list):
            raise RuntimeError("AHL inventory: invalid page")
        _measure_read(table, projection, response.data)
        return response

    def exact_total():
        response = read(client.table(table).select("id", count="exact")
                        .eq("league", LEAGUE).limit(1), "id", 1)
        total = response.count
        if (type(total) is not int or not 0 <= total <= max_rows
                or len(response.data) != min(1, total)):
            raise RuntimeError("AHL inventory: missing or out-of-budget exact count")
        return total

    total = exact_total()
    # Do not silently omit undated rows while changing the cursor ordering.
    undated = read(client.table(table).select("id").eq("league", LEAGUE)
                   .is_("game_date", "null").limit(1), "id", 1)
    if undated.data:
        raise RuntimeError("AHL inventory: retained history has undated rows")
    counts: Counter = Counter()
    cursor, seen = None, set()
    # One extra empty end probe also covers a count exactly on a page boundary.
    for _ in range(max_rows // page_size + 1):
        query = (client.table(table).select(columns).eq("league", LEAGUE)
                 .not_.is_("game_date", "null").order("game_date", desc=True)
                 .order("id", desc=True).limit(page_size))
        if cursor:
            day, row_id = cursor
            query = query.lte("game_date", day).or_(
                f"game_date.lt.{day},and(game_date.eq.{day},id.lt.{row_id})")
        response = read(query, columns, page_size)
        batch = response.data
        if len(batch) != min(page_size, total - len(seen)):
            raise RuntimeError("AHL inventory: incomplete or oversized page")
        if not batch:
            if exact_total() != total:
                raise RuntimeError("AHL inventory: exact count changed")
            return counts
        for row in batch:
            if not isinstance(row, dict):
                raise RuntimeError("AHL inventory: invalid page row")
            row_id, day = row.get("id"), row.get("game_date")
            try:
                valid_day = isinstance(day, str) and date.fromisoformat(day).isoformat() == day
            except (TypeError, ValueError):
                valid_day = False
            if (type(row_id) is not int or not 0 < row_id <= 9223372036854775807
                    or row_id in seen or not valid_day or row.get("league") != LEAGUE
                    or "player_id" not in row):
                raise RuntimeError("AHL inventory: invalid or duplicate row identity")
            next_cursor = (day, row_id)
            if cursor and next_cursor >= cursor:
                raise RuntimeError("AHL inventory: non-monotonic row identity")
            cursor = next_cursor
            seen.add(row_id)
            # JSON (not text) projection preserves the prior native cell type,
            # including null/missing cells; do not infer values from aliases.
            pid = str(row["player_id"] or "").strip()
            if pid:
                counts[pid] += 1
    raise RuntimeError("AHL inventory: bounded page budget exhausted")


def profile_to_rows(profile: Any, player: Dict[str, Any], season: int) -> List[Dict[str, Any]]:
    pid = _native_id(player.get("_player_id"))
    name = str(player.get("_player_name") or "").strip()
    if not pid or not name or not norm_name(name) or not _native_id(season):
        return []
    out = []
    for item in _game_rows(profile):
        row = item.get("row") if isinstance(item.get("row"), dict) else item
        if not isinstance(row, dict):
            continue
        day = _exact_date(row)
        gid = _nested_game_id(item, row)
        game_label = row.get("game")
        teams = _game_teams(game_label)
        if not gid or not day or teams is None:
            continue
        if any(_native_id(row[k]) != pid for k in ("player_id", "playerId") if k in row):
            continue
        cells = {key: row[key] for key in ("goals", "assists", "points", "shots") if key in row}
        goals, assists, points = (_observed_count(cells.get(key)) for key in ("goals", "assists", "points"))
        if (goals is not None and points is not None and goals > points
                or assists is not None and points is not None and assists > points
                or None not in (goals, assists, points) and goals + assists != points):
            goals = assists = points = None
        shot_count = _observed_count(cells.get("shots"))
        # Separate shootout fields are never used to calculate a regulation stat.
        observed = {"goals": goals, "assists_hockey": assists, "hockey_points": points,
                    "shots_on_goal": shot_count}
        side = _historical_side(row, teams)
        raw = {
            "player_id": pid,
            "game_id": gid,
            "game_date": day,
            "game": game_label,
            "hockeytech_season_id": season,
            "source_stat_cells": cells,
            "plus_minus": row.get("plusminus"),
            "penalty_minutes": row.get("penalty_minutes"),
            "power_play_goals": row.get("pp"),
            "short_handed_goals": row.get("sh"),
            "game_winning_goals": row.get("gw"),
            "shootout_goals": row.get("shootout_goals"),
            "shootout_attempts": row.get("shootout_attempts"),
        }
        payload = {
            "sport": SPORT, "league": LEAGUE, "season": str(season),
            "source": "ahl_hockeytech_profile", "source_game_id": gid, "game_id": gid,
            "game_date": day, "player_name": name, "normalized_name": norm_name(name),
            "raw": raw,
        }
        if side:
            payload.update(team=side[0], opponent=side[1])
            raw["observed_team_code"] = {k: row[k] for k in ("teamCode", "team_code") if k in row}
        payload.update({key: value for key, value in observed.items() if value is not None})
        out.append(payload)
    return out


def _persist_rows(rows):
    # Missing measured fields must not overwrite prior observations through the
    # union of PostgREST bulk payload fields.
    groups = {}
    for row in rows:
        groups.setdefault(tuple(sorted(row)), []).append(row)
    for group in groups.values():
        upsert_rows("prop_hunter_player_gamelogs", group, "sport,league,season,game_id,normalized_name")


def _profile_response_category(profile: Any, parsed_rows: List[Dict[str, Any]]) -> str:
    """Classify response shape for aggregate diagnostics only; never gate writes."""
    bad = "missing_malformed_competing"
    if not isinstance(profile, dict):
        return bad
    keys = ("gameByGame", "game_by_game")
    if "SiteKit" in profile:
        root = profile["SiteKit"]
        if not isinstance(root, dict) or any(key in profile for key in keys):
            return bad
    else:
        root = profile
    found = [key for key in keys if key in root]
    if len(found) != 1 or not isinstance(root[found[0]], list):
        return bad

    nonempty = False
    for block in root[found[0]]:
        if not isinstance(block, dict) or not isinstance(block.get("sections"), list):
            return bad
        for section in block["sections"]:
            if not isinstance(section, dict) or not isinstance(section.get("data"), list):
                return bad
            if any(not isinstance(item, dict) for item in section["data"]):
                return bad
            nonempty = nonempty or bool(section["data"])
    if parsed_rows:
        return "parsed_valid"
    return "nonempty_none_valid" if nonempty else "empty_unproven"


def main() -> None:
    if not _authorized():
        log("AHL backfill blocked: data rights or configured provider key missing")
        return
    # Raise on lookup errors before contacting the provider; keep existing paging.
    existing = existing_player_ids()
    seasons = resolve_regular_seasons()
    if not seasons:
        log("AHL backfill: no regular seasons resolved")
        return
    current, previous = seasons[0], seasons[1] if len(seasons) > 1 else seasons[0]
    players = current_players(current)
    # Any stored row means the player's two-season profile completed in an
    # earlier batch. Players can legitimately have fewer than 30 career games,
    # so using a "<30" threshold would re-download them forever and starve the
    # remaining roster.
    pending = [p for p in players if existing.get(str(p.get("_player_id")), 0) == 0][:PROFILE_LIMIT]
    log(f"AHL backfill seasons={seasons} current_players={len(players)} pending={len(pending)} limit={PROFILE_LIMIT}")

    rows: List[Dict[str, Any]] = []
    processed = 0
    profile_diag: Counter = Counter()
    exactly_one_parsed_season_players = 0
    requested_seasons = tuple(dict.fromkeys((current, previous)))
    for player in pending:
        pid = str(player.get("_player_id"))
        per_player: List[Dict[str, Any]] = []
        parsed_seasons = 0
        for season in requested_seasons:
            profile = fetch_profile(pid, season)
            season_rows = profile_to_rows(profile, player, season) if profile else []
            profile_diag[_profile_response_category(profile, season_rows)] += 1
            parsed_seasons += bool(season_rows)
            per_player.extend(season_rows)
        if len(requested_seasons) == 2 and parsed_seasons == 1:
            exactly_one_parsed_season_players += 1
        # Keep only latest 40 before writing; global retention is the final guard.
        per_player = _unique_profile_rows(per_player)
        per_player.sort(key=lambda r: str(r.get("game_date") or ""), reverse=True)
        rows.extend(per_player[:KEEP])
        processed += 1
        if len(rows) >= BATCH:
            _persist_rows(rows)
            rows.clear()
        if processed % 25 == 0:
            log(f"AHL backfill progress={processed}/{len(pending)}")

    if rows:
        _persist_rows(rows)
    log(f"AHL backfill done processed_players={processed}")
    log("AHL_PROFILE_DIAG "
        f"responses={sum(profile_diag.values())} "
        f"parsed_valid={profile_diag['parsed_valid']} "
        f"nonempty_none_valid={profile_diag['nonempty_none_valid']} "
        f"empty_unproven={profile_diag['empty_unproven']} "
        f"missing_malformed_competing={profile_diag['missing_malformed_competing']} "
        f"exactly_one_parsed_season_players={exactly_one_parsed_season_players}")


if __name__ == "__main__":
    main()
