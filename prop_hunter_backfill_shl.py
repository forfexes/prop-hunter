#!/usr/bin/env python3
"""Bounded SHL player-game backfill from public Statnet PlayerReport PDFs.

The public reports expose one per-game table for skaters and goalkeepers.
Initial mode crawls current + previous calendar year and keeps at most the
newest 40 games per player. Incremental mode checks only recent dates.
"""
from __future__ import annotations

import os
import re
import time
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from io import BytesIO
from typing import Any, Dict, Iterable, List, Tuple
from urllib.parse import parse_qs, urljoin, urlparse

import pdfplumber
import requests

from prop_hunter_shared_utils import log, norm_name
from prop_hunter_hockey_incremental import existing_rows as history_rows, observed, minutes, new_candidates, persist

BASE = "https://reports.statnet.se/shl/"
LEAGUE = "SHL"
SPORT = "ICE_HOCKEY"
KEEP = max(30, min(40, int(os.getenv("PH_SHL_LAST_N", "40"))))
FULL_EVENT_CAP = max(150, min(400, int(os.getenv("PH_SHL_MAX_EVENTS", "320"))))
INCREMENTAL_DAYS = max(2, min(14, int(os.getenv("PH_SHL_INCREMENTAL_DAYS", "7"))))
INCREMENTAL_EVENT_CAP = max(10, min(100, int(os.getenv("PH_SHL_INCREMENTAL_MAX_EVENTS", "50"))))
INITIAL_COMPLETE_ROWS = max(2500, int(os.getenv("PH_SHL_INITIAL_COMPLETE_ROWS", "4500")))
TIMEOUT = max(5, min(30, int(os.getenv("PH_SHL_TIMEOUT", "15"))))
COOLDOWN = max(0.02, min(0.5, float(os.getenv("PH_SHL_COOLDOWN", "0.06"))))
BATCH = max(100, min(1000, int(os.getenv("PH_SHL_BATCH", "500"))))
HEADERS = {"Accept": "text/html,application/pdf,*/*", "User-Agent": "PROP-HUNTER/shl-data"}

def _redirect_location_class(location, request_url):
    """Diagnostic category only; never expose or follow the supplied Location."""
    if not isinstance(location, str):
        return "missing" if location is None else "malformed"
    if not location.strip():
        return "missing"
    if len(location) > 4096 or any(ord(c) < 33 or ord(c) > 126 for c in location) or "\\" in location:
        return "malformed"
    try:
        target = urlparse(urljoin(request_url, location))
        base = urlparse(BASE)
        if target.scheme not in ("http", "https") or not target.hostname or target.username is not None or target.password is not None:
            return "malformed"
        target_port = target.port if target.port is not None else (443 if target.scheme == "https" else 80)
        base_port = base.port if base.port is not None else (443 if base.scheme == "https" else 80)
        return "same_origin" if (target.scheme, target.hostname, target_port) == (base.scheme, base.hostname, base_port) else "other_origin"
    except (TypeError, ValueError, UnicodeError):
        return "malformed"


def _get(url: str) -> requests.Response | None:
    if not str(url).startswith(BASE):
        return None
    try:
        r = requests.get(url, headers=HEADERS, timeout=TIMEOUT, allow_redirects=False)
        if r.status_code in {401, 403, 429}:
            raise RuntimeError(f"SHL source access denied HTTP {r.status_code}")
        if r.status_code == 404:
            log("SHL Statnet HTTP 404")
            return None
        if 300 <= r.status_code < 400:
            raise RuntimeError(f"SHL source redirect requires validation HTTP {r.status_code}; location={_redirect_location_class(r.headers.get('Location'), url)}")
        r.raise_for_status()
        time.sleep(COOLDOWN)
        return r
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"SHL Statnet request failed: {type(exc).__name__}") from exc


def existing_rows(cutoff=None):
    return history_rows(LEAGUE,cutoff)


def _hrefs(html: str) -> List[str]:
    return re.findall(r'href=["\']([^"\']+)["\']', str(html or ""), flags=re.I)


def _day_value(href: str) -> str:
    try:
        return str(parse_qs(urlparse(urljoin(BASE, href)).query).get("day", [""])[0])
    except Exception:
        return ""


def _game_value(href: str) -> str:
    try:
        return str(parse_qs(urlparse(urljoin(BASE, href)).query).get("game", [""])[0])
    except Exception:
        return ""


def discover_full_games() -> List[Tuple[str, str]]:
    now = datetime.now(timezone.utc).date()
    years = {str(now.year), str(now.year - 1)}
    queue = deque(f"Default.aspx?day={y}" for y in sorted(years, reverse=True))
    seen_pages = set()
    games = set()

    while queue:
        rel = queue.popleft()
        url = urljoin(BASE, rel)
        if url in seen_pages:
            continue
        seen_pages.add(url)
        r = _get(url)
        if r is None:
            continue
        for href in _hrefs(r.text):
            day = _day_value(href)
            game = _game_value(href)
            if not day or day[:4] not in years:
                continue
            if len(day) == 8 and game:
                try:
                    d = datetime.strptime(day, "%Y%m%d").date()
                except Exception:
                    continue
                if d < now:
                    games.add((day, game))
                continue
            if len(day) in {4, 6, 8}:
                queue.append(href)
    out = sorted(games, reverse=True)
    log(f"SHL discovery pages={len(seen_pages)} games={len(out)}")
    return out


def discover_recent_games(days: int = INCREMENTAL_DAYS) -> List[Tuple[str, str]]:
    now = datetime.now(timezone.utc).date()
    games = set()
    for offset in range(1, days + 1):
        day = (now - timedelta(days=offset)).strftime("%Y%m%d")
        r = _get(urljoin(BASE, f"Default.aspx?day={day}"))
        if r is None:
            continue
        for href in _hrefs(r.text):
            hday = _day_value(href)
            game = _game_value(href)
            if hday == day and game:
                games.add((day, game))
    return sorted(games, reverse=True)


def report_url(day: str, game: str) -> str:
    return urljoin(BASE, f"reports/{day}-{game}-PlayerReport.pdf")


def _minutes(value):
    return minutes(value)


def _num(value, zero_blank=False):
    # Missing/invalid PDF cells are unknown, not observed zeros.
    return observed(value)


def _player_name(cell: Any) -> str:
    s = str(cell or "").strip()
    return re.sub(r"^\s*\d+\s*", "", s).strip()


def _season(day: str) -> str:
    d = datetime.strptime(day, "%Y%m%d").date()
    start = d.year if d.month >= 8 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def parse_tables(tables: Iterable[List[List[Any]]], day: str, game: str) -> List[Dict[str, Any]]:
    teams = [x.strip() for x in str(game).split("-", 1)]
    if len(teams)!=2 or teams[0]==teams[1] or not all(re.fullmatch(r"[A-Z0-9]{2,6}",t) for t in teams):
        return []
    try:
        if datetime.strptime(day,"%Y%m%d").strftime("%Y%m%d")!=day:
            return []
    except (ValueError,TypeError):
        return []
    tables=list(tables)
    skater_tables=[t for t in tables if t and t[0] and str(t[0][0]).strip().lower()=="player"]
    expected=["player","sog","goals","assists","points","+/-","pim","hits","blocks","fo","fo%","shifts","toi"]
    if len(skater_tables)!=2 or any([str(v or "").strip().lower() for v in t[0]][:13]!=expected for t in skater_tables):
        return []
    rows: List[Dict[str, Any]] = []
    player_table_count = 0
    current_team_index = 0
    game_id = f"SHL_{day}_{game}"
    season = _season(day)

    for table in tables:
        if not table or not table[0]:
            continue
        header = [str(x or "").strip() for x in table[0]]
        kind = header[0].lower()
        if kind == "player":
            current_team_index = min(player_table_count, 1)
            player_table_count += 1
            for row in table[1:]:
                if not row or not row[0]:
                    continue
                name = _player_name(row[0])
                toi = _minutes(row[12] if len(row) > 12 else None)
                if not name or toi is None or toi <= 0:
                    continue
                vals = list(row) + [""] * max(0, 13 - len(row))
                goals = _num(vals[2])
                assists = _num(vals[3])
                points = _num(vals[4])
                if points is not None and goals is not None and assists is not None and points!=goals+assists:
                    goals=assists=points=None
                team = teams[current_team_index]
                opp = teams[1 - current_team_index]
                rows.append({
                    "sport": SPORT, "league": LEAGUE, "country": "SE", "season": season,
                    "source": "shl_statnet_playerreport", "source_game_id": game_id,
                    "game_id": game_id, "game_date": f"{day[:4]}-{day[4:6]}-{day[6:8]}",
                    "player_name": name, "normalized_name": norm_name(name),
                    "team": team or None, "opponent": opp or None, "minutes": toi,
                    "goals": goals, "assists_hockey": assists, "hockey_points": points,
                    "shots_on_goal": _num(vals[1], True),
                    "blocked_shots": _num(vals[8], True),
                    "raw": {
                        "jersey_player": vals[0], "side":"home" if current_team_index==0 else "away", "plus_minus": vals[5], "pim": _num(vals[6], True),
                        "hits": _num(vals[7], True), "blocks": _num(vals[8], True),
                        "faceoffs": vals[9], "faceoff_pct": vals[10], "shifts": _num(vals[11], True),
                        "source_count_cells": {"shots":vals[1],"goals":vals[2],"assists":vals[3],"points":vals[4],"blocks":vals[8]}, "report_url": report_url(day, game),
                    },
                })
        elif kind == "goalkeeper":
            if player_table_count <= 0 or [v.lower() for v in header][:10]!=["goalkeeper","saves","ga","swa","saves%","pp svs%","eq svs%","shutout","pim","toi"]:
                continue
            team_index = min(max(player_table_count - 1, 0), 1)
            for row in table[1:]:
                if not row or not row[0]:
                    continue
                vals = list(row) + [""] * max(0, 10 - len(row))
                name = _player_name(vals[0])
                toi = _minutes(vals[9])
                if not name or toi is None or toi <= 0:
                    continue
                team = teams[team_index]
                opp = teams[1 - team_index]
                rows.append({
                    "sport": SPORT, "league": LEAGUE, "country": "SE", "season": season,
                    "source": "shl_statnet_playerreport", "source_game_id": game_id,
                    "game_id": game_id, "game_date": f"{day[:4]}-{day[4:6]}-{day[6:8]}",
                    "player_name": name, "normalized_name": norm_name(name),
                    "team": team or None, "opponent": opp or None, "minutes": toi,
                    "goalie_saves": _num(vals[1], True),
                    "raw": {
                        "jersey_player": vals[0], "side":"home" if team_index==0 else "away", "goals_against": _num(vals[2], True),
                        "shots_without_attempt": _num(vals[3], True), "save_pct": vals[4],
                        "pp_save_pct": vals[5], "eq_save_pct": vals[6],
                        "shutout": bool(str(vals[7] or "").strip()), "pim": _num(vals[8], True),
                        "source_count_cells": {"saves":vals[1]}, "report_url": report_url(day, game),
                    },
                })
    return rows


def fetch_game(day: str, game: str) -> List[Dict[str, Any]]:
    r = _get(report_url(day, game))
    if r is None or not r.content.startswith(b"%PDF"):
        return []
    try:
        tables: List[List[List[Any]]] = []
        with pdfplumber.open(BytesIO(r.content)) as pdf:
            for page in pdf.pages:
                tables.extend(page.extract_tables() or [])
        return parse_tables(tables, day, game)
    except Exception as exc:
        log(f"SHL PDF parse failed {day} {game}: {type(exc).__name__}: {exc}")
        return []


def main():
    full_mode=os.getenv("PH_SHL_FULL_BACKFILL","0")=="1"
    cutoff=None if full_mode else (datetime.now(timezone.utc).date()-timedelta(days=INCREMENTAL_DAYS)).isoformat()
    existing=existing_rows(cutoff) # a failed read aborts before any source request
    games=discover_full_games() if full_mode else discover_recent_games()
    cap=FULL_EVENT_CAP if full_mode else INCREMENTAL_EVENT_CAP
    games=list(dict.fromkeys(games))[:cap]
    if not full_mode and not games:
        # Existing same-source fixture IDs in exactly the scanned window
        # demonstrate this is not a verified empty schedule.
        now = datetime.now(timezone.utc).date().isoformat()
        known = {row["game_id"] for row in existing if row.get("source") == "shl_statnet_playerreport"
                 and isinstance(row.get("game_date"), str) and cutoff <= row["game_date"] < now
                 and isinstance(row.get("game_id"), str) and row.get("source_game_id") == row["game_id"]
                 and re.fullmatch(r"SHL_[0-9]{8}_[A-Z0-9]{2,6}-[A-Z0-9]{2,6}", row["game_id"])
                 and row["game_id"].split("_")[1] == row["game_date"].replace("-", "")}
        if known:
            raise RuntimeError(f"SHL_DISCOVERY_CONTRADICTION: no games discovered; {len(known)} known source fixtures in scanned date window")
    log(f"SHL mode={'manual' if full_mode else 'incremental'} existing={len(existing)} games={len(games)} cap={cap} cutoff={cutoff}")
    pending=[]; processed=written=0
    for day,game in games:
        rows=list(new_candidates(fetch_game(day,game),existing,KEEP if full_mode else None))
        existing.extend(rows)
        processed+=1
        pending.extend(rows)
        if len(pending)>=BATCH:
            persist(pending); written+=len(pending); pending.clear()
    if pending:
        persist(pending); written+=len(pending)
    log(f"SHL backfill done processed_games={processed} insert_candidates={written}")
    return written


if __name__ == "__main__":
    changed=main()
    if os.getenv("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"],"a",encoding="utf-8") as handle:
            handle.write(f"changed={'true' if changed else 'false'}\n")
            handle.write(f"weekly_refresh={'true' if datetime.now(timezone.utc).weekday()==6 else 'false'}\n")
