#!/usr/bin/env python3
"""PROP HUNTER — WNBA RESULTS

Pending-pick-driven ESPN scoreboard/summary collector. It fetches only games
linked to unresolved WNBA picks and writes player-level gamelogs.
"""
from __future__ import annotations

import math
import os
from prop_hunter_basketball_boxscore import official_gameday, observed_stats, measured_count, espn_verified_opponent
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from prop_hunter_shared_utils import (
    http_json, log, norm_name, safe_json_write, select_settlement_picks as select_pick_rows, to_float,
    upsert_rows, warn
)

OUT = "prop_hunter_results_wnba_raw.json"

def _wnba_season(date_value: str | None = None) -> str:
    env = str(os.getenv("WNBA_SEASON") or "").strip()
    if env:
        return env
    raw = str(date_value or "")
    m = re.search(r"(20\d{2})", raw)
    if m:
        return m.group(1)
    return str(datetime.now(timezone.utc).year)

def _pending(row):
    return str(row.get("status") or row.get("result") or "pending").strip().lower() in {
        "", "pending", "open", "none", "null", "unsettled"
    }

def _is_wnba(row):
    return str(row.get("league") or row.get("sport") or "").upper() == "WNBA"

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
    return datetime.now(timezone.utc).date()

def _game_text(row):
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    return " ".join(str(x or "") for x in (
        row.get("game"), row.get("team"), row.get("home_team"), row.get("away_team"),
        raw.get("game"), raw.get("home_team"), raw.get("away_team")
    )).lower().strip()

def pending_picks(limit=5000):
    return [r for r in select_pick_rows(limit=limit) if _pending(r) and _is_wnba(r)]

def espn_scoreboard(ymd):
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/wnba/scoreboard"
    return (http_json(url, params={"dates": ymd}, retries=1) or {}).get("events", []) or []

def _event_team_names(ev):
    comp = (ev.get("competitions") or [{}])[0]
    out = []
    for c in comp.get("competitors") or []:
        t = c.get("team") or {}
        for k in ("displayName", "shortDisplayName", "name", "abbreviation"):
            if t.get(k):
                out.append(str(t[k]).lower())
    return out

def _event_final(ev):
    status = ev.get("status") if isinstance(ev, dict) else None
    typ = status.get("type") if isinstance(status, dict) else None
    if not isinstance(typ, dict):
        return False
    if typ.get("completed") is not True or str(typ.get("state") or "post").lower() != "post":
        return False
    name = str(typ.get("name") or "").lower()
    return not any(token in name for token in ("cancel", "postpon", "suspend", "abandon", "forfeit", "delay"))


def _event_matches(ev, pick):
    game = _game_text(pick)
    # Legacy PROP HUNTER rows often contain only player + pick date and no
    # matchup/team metadata.  In that case event matching is resolved safely
    # later by player presence in the final boxscore instead of rejecting every
    # event up front.
    if not game or game.strip() in {"wnba"}:
        return True
    matched = 0
    comp = (ev.get("competitions") or [{}])[0]
    for competitor in comp.get("competitors") or []:
        team = competitor.get("team") or {}
        variants = [str(team.get(k) or "").lower() for k in ("displayName","shortDisplayName","name","abbreviation")]
        variants = [v for v in variants if v]
        ok = any(v in game for v in variants)
        if not ok:
            toks = {t for v in variants for t in re.split(r"[^a-z0-9]+", v) if len(t) >= 4}
            ok = any(t in game for t in toks)
        if ok:
            matched += 1
    raw = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    explicit_game = pick.get("game") or raw.get("game")
    home = pick.get("home_team") or raw.get("home_team")
    away = pick.get("away_team") or raw.get("away_team")
    if not explicit_game and not (home and away):
        # A legacy team-only hint narrows candidate boxscores. The final
        # boxscore must still contain the exact requested player; this never
        # relaxes the two-team check for an explicitly quoted matchup.
        return matched >= 1
    return matched >= 2

def _native_id(value):
    return str(value) if re.fullmatch(r"[1-9][0-9]*", str(value or "")) else None


def _ordered_teams(competition):
    """Require unique official home and away teams, without guessing aliases."""
    roles = {}
    for competitor in competition.get("competitors") or []:
        if not isinstance(competitor, dict):
            return None
        role, team = competitor.get("homeAway"), competitor.get("team")
        if not isinstance(team, dict) or role not in ("home", "away") or role in roles:
            return None
        names = sorted({norm_name(team.get(k)) for k in
                        ("displayName", "shortDisplayName", "name", "abbreviation") if team.get(k)})
        native = _native_id(team.get("id"))
        if not names or native is None:
            return None
        roles[role] = {"id": native, "names": names}
    if set(roles) != {"home", "away"}:
        return None
    a, h = roles["away"], roles["home"]
    if a["id"] == h["id"] or set(a["names"]) & set(h["names"]):
        return None
    return roles


def _made(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]+[-/][0-9]+", value.strip()):
        made, attempted = map(int, re.split(r"[-/]", value.strip(), maxsplit=1))
        return made if made <= attempted else None
    return None  # 3PT is made-attempted, not a verified made-only scalar


def _optional_value(stat_map, parsers):
    """Preserve measured zero; explicit conflicting/malformed aliases stay unknown."""
    values = [parser(stat_map[k]) for k, parser in parsers if k in stat_map and stat_map[k] not in (None, "", "--")]
    return values[0] if values and None not in values and len(set(values)) == 1 else None


def _box_team_role(team_info, fixture_identity):
    if not isinstance(team_info, dict):
        return None
    team = team_info.get("displayName") or team_info.get("abbreviation")
    native = _native_id(team_info.get("id"))
    roles = [role for role, identity in fixture_identity.items() if native and identity["id"] == native]
    if not team or len(roles) != 1 or norm_name(team) not in fixture_identity[roles[0]]["names"]:
        return None
    aliases = {norm_name(team_info[k]) for k in
               ("displayName", "shortDisplayName", "name", "abbreviation") if team_info.get(k)}
    if any(aliases & set(identity["names"]) for role, identity in fixture_identity.items() if role != roles[0]):
        return None
    return roles[0]


def espn_summary_players(game_id, wanted):
    url = "https://site.api.espn.com/apis/site/v2/sports/basketball/wnba/summary"
    data = http_json(url, params={"event": game_id}, retries=1) or {}
    if not isinstance(data, dict):
        return []
    wanted_n = {norm_name(x) for x in wanted if x}
    header = data.get("header")
    if not isinstance(header, dict):
        return []
    comps = header.get("competitions")
    if not isinstance(comps, list) or len(comps) != 1 or not isinstance(comps[0], dict):
        return []
    competition = comps[0]
    native = _native_id(game_id)
    ids = [obj["id"] for obj in (header, competition) if obj.get("id") is not None]
    if (not native or not ids or any(_native_id(value) != native for value in ids)
            or not _event_final(competition) or ("status" in header and not _event_final(header))):
        return []
    fixture_identity = _ordered_teams(competition)
    if not fixture_identity:
        return []
    start_time = competition.get("date")
    try:
        start = datetime.fromisoformat(str(start_time).replace("Z", "+00:00"))
        if start.tzinfo is None:
            return []
    except (TypeError, ValueError):
        return []
    game_date = official_gameday(start_time)
    if not game_date:
        return []
    teams = ((data.get("boxscore") or {}).get("players") or [])
    if not isinstance(teams, list):
        return []
    # Count EVERY original identity before filtering DNP or invalid stat lines.
    # A duplicate name cannot become unique merely because one row is ignored.
    name_ids, id_names, id_roles, dnp_ids = {}, {}, {}, set()
    for tb in teams:
        if not isinstance(tb, dict):
            continue
        box_role = _box_team_role(tb.get("team"), fixture_identity)
        for group in tb.get("statistics") or []:
            for ath in group.get("athletes") or []:
                info = ath.get("athlete") or {}
                name = norm_name(info.get("displayName") or info.get("shortName"))
                aid = _native_id(info.get("id"))
                if name:
                    name_ids.setdefault(name, set()).add(aid)
                if aid:
                    id_names.setdefault(aid, set()).add(name or None)
                    id_roles.setdefault(aid, set()).add(box_role)
                    if ath.get("didNotPlay") is True:
                        dnp_ids.add(aid)
    rows, conflicts = {}, set()
    for tb in teams:
        if not isinstance(tb, dict):
            continue
        team_info = tb.get("team") or {}
        role = _box_team_role(team_info, fixture_identity)
        if role is None:
            continue
        team = team_info.get("displayName") or team_info.get("abbreviation")
        box_id = _native_id(team_info.get("id"))
        opponent = espn_verified_opponent(competition, teams, tb, role, norm_name)
        for group in tb.get("statistics") or []:
            labels = group.get("labels") or group.get("keys") or []
            for ath in group.get("athletes") or []:
                info = ath.get("athlete") or {}
                name = info.get("displayName") or info.get("shortName")
                normalized = norm_name(name)
                if not normalized or (wanted_n and normalized not in wanted_n):
                    continue
                aid = _native_id(info.get("id"))
                values = ath.get("stats")
                if (not aid or aid in dnp_ids or name_ids.get(normalized) != {aid} or id_names.get(aid) != {normalized}
                        or id_roles.get(aid) != {role}
                        or not isinstance(labels, list) or not labels or not isinstance(values, list)
                        or len(labels) != len(values)):
                    continue
                observed = observed_stats(group, ath)
                if not observed:
                    continue
                sm = observed["stat_map"]
                minutes = observed["minutes"]
                if (len(sm) != len(labels) or isinstance(sm.get("MIN"), bool)
                        or minutes is None or not math.isfinite(minutes) or minutes <= 0):
                    continue
                pts, reb, ast = (observed[k] for k in ("points", "rebounds", "assists"))
                row = {
                    "sport": "BASKETBALL", "league": "WNBA", "season": _wnba_season(game_date), "source": "espn_summary",
                    "source_game_id": native, "game_id": native, "game_date": game_date,
                    "player_name": name, "normalized_name": normalized, "team": team,
                    **({"opponent": opponent} if opponent else {}),
                    "minutes": minutes, "points": pts, "rebounds": reb, "assists": ast,
                    "pra": observed["pra"], "ra": observed["ra"],
                    "threes_made": _optional_value(sm, (("3PM", measured_count), ("3PT", _made))),
                    "steals": observed["steals"], "blocks": observed["blocks"],
                    "turnovers": _optional_value(sm, (("TO", measured_count), ("TOV", measured_count))),
                    "double_double": observed["double_double"], "triple_double": observed["triple_double"],
                    "raw": {"stat_map": sm, "athlete": info, "start_time_utc": start_time,
                            "fixture_event_id": native, "fixture_final": True,
                            "fixture_ordered_identity": fixture_identity, "boxscore_team_id": box_id,
                            "boxscore_team_role": role, "fixture_athlete_name_unique": True},
                }
                if normalized in rows and rows[normalized] != row:
                    conflicts.add(normalized)
                rows.setdefault(normalized, row)
    return [row for key, row in rows.items() if key not in conflicts]


def dedupe_player_date(rows):
    """Collapse exact duplicates, never choose an arbitrary name/date collision."""
    best, conflicts, name_ids = {}, set(), {}
    for row in rows:
        name, day = row.get("normalized_name"), row.get("game_date")
        aid = _native_id(((row.get("raw") or {}).get("athlete") or {}).get("id"))
        if not name or not day or not aid:
            continue
        name_ids.setdefault(name, set()).add(aid)
        key = (name, day)
        if key in best and best[key] != row:
            conflicts.add(key)
        best.setdefault(key, row)
    return [row for key, row in best.items() if key not in conflicts and len(name_ids[key[0]]) == 1]


def main():
    picks = pending_picks(limit=int(os.getenv("WNBA_PICK_SCAN_LIMIT", "5000")))
    if not picks:
        safe_json_write(OUT, [])
        log("WNBA results: no pending picks")
        return
    by_date = {}
    for p in picks:
        d = _pick_date(p)
        for dd in (d - timedelta(days=1), d, d + timedelta(days=1)):
            by_date.setdefault(dd.strftime("%Y%m%d"), []).append(p)
    event_players = {}
    # Historical debt can span months. Five scoreboard dates per run was too
    # small and repeatedly revisited dates whose legacy picks did not correspond
    # to an actual game. Process a bounded but useful backlog batch instead.
    max_dates = max(1, int(os.getenv("WNBA_RESULTS_MAX_DATES", "18")))
    max_events = max(1, int(os.getenv("WNBA_RESULT_GAME_CAP", "48")))
    today = datetime.now(timezone.utc).date()
    from prop_hunter_scan_dates import select_scan_dates
    for ymd, ps in select_scan_dates(by_date, max_dates, today):
        for ev in espn_scoreboard(ymd):
            eid = str(ev.get("id") or "")
            if not eid or not _event_final(ev):
                continue
            matched = [p for p in ps if _event_matches(ev, p)]
            if not matched:
                continue
            event_players.setdefault(eid, set()).update(
                str(p.get("player_name") or p.get("player") or "").strip() for p in matched
            )
            if len(event_players) >= max_events:
                break
        if len(event_players) >= max_events:
            break
    rows = []
    for eid, names in event_players.items():
        try:
            rows.extend(espn_summary_players(eid, names))
        except Exception as e:
            warn(f"WNBA summary failed {eid}: {e}")
    rows = dedupe_player_date(rows)
    safe_json_write(OUT, rows)
    if rows:
        upsert_rows("prop_hunter_player_gamelogs", rows, "sport,league,season,game_id,normalized_name")
    log(f"WNBA results done: pending={len(picks)} events={len(event_players)} rows={len(rows)}")

if __name__ == "__main__":
    main()
