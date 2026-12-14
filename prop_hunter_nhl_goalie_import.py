#!/usr/bin/env python3
"""Small, isolated official NHL goalie-Saves import; never runs settlement or sends cards."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import json
import os
import re
import unicodedata
from urllib.parse import urlsplit

import requests

NHL = "https://api-web.nhle.com/v1"
TABLE = "prop_hunter_player_gamelogs"
SOURCE = "nhl_official_boxscore_backfill"
CONFLICT = "sport,league,season,game_id,normalized_name"
MAX_GAMES = 8
MAX_WRITE = 48
FINAL = {"FINAL", "OFF"}


def _norm(value):
    text = unicodedata.normalize("NFKD", str(value)).casefold()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", "".join(c for c in text if not unicodedata.combining(c))).split())


def _storage_key(value):
    # Match prop_hunter_shared_utils.norm_name, the existing gamelog key.
    return " ".join(re.sub(r"[^a-z0-9\s.\-']", " ", str(value).strip().lower()).split())


def _name_part(value):
    return str(value.get("default") or "") if isinstance(value, dict) else str(value or "")


def _digits(value, digits):
    value = str(value or "")
    return value if re.fullmatch(rf"[1-9][0-9]{{{digits - 1}}}", value) else None


def _toi_seconds(value):
    match = re.fullmatch(r"([0-9]{1,3}):([0-5][0-9])", str(value or ""))
    return int(match[1]) * 60 + int(match[2]) if match else None


def _count(value):
    if type(value) is int and 0 <= value <= 150:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}", value) and int(value) <= 150:
        return int(value)
    return None


def _saves(game):
    direct = _count(game.get("saves"))
    shots = _count(game.get("shotsAgainst"))
    goals = _count(game.get("goalsAgainst"))
    fraction = re.fullmatch(r"([0-9]{1,3})/([0-9]{1,3})", str(game.get("saveShotsAgainst") or ""))
    if direct is None or shots is None or goals is None or shots != direct + goals:
        return None
    if fraction and ((direct, shots) != tuple(int(v) for v in fraction.groups())):
        return None
    return direct


def _json_get(session, path):
    response = session.get(NHL + path, timeout=10, allow_redirects=False)
    if response.status_code != 200:
        raise RuntimeError(f"NHL source status {response.status_code}")
    return response.json()


def _candidate_rows(session, today, stats, game_date=None):
    if game_date is not None and game_date >= today:
        raise ValueError("Target date must be a completed past calendar day")
    since = game_date if game_date is not None else today - timedelta(days=2)
    through = game_date if game_date is not None else today
    schedule = _json_get(session, f"/schedule/{since}")
    games = {}
    for day in schedule.get("gameWeek") or []:
        try:
            game_day = date.fromisoformat(str(day.get("date")))
        except ValueError:
            continue
        if not since <= game_day <= through:
            continue
        for game in day.get("games") or []:
            gid = _digits(game.get("id"), 10)
            if gid and gid[4:6] in ("02", "03") and game.get("gameState") in FINAL:
                away, home = [(game.get(side) or {}).get("abbrev") for side in ("awayTeam", "homeTeam")]
                if away != home and all(isinstance(t, str) and re.fullmatch(r"[A-Z]{2,3}", t) for t in (away, home)):
                    games[gid] = (game_day, away, home)
    rosters, landing = {}, {}
    game_limit = 16 if game_date is not None else MAX_GAMES
    stats["scheduled_final_games"] = len(games)
    if game_date is not None and len(games) > game_limit:
        raise RuntimeError("Target day exceeds NHL fixture budget; no writes attempted")
    stats["games_deferred"] = max(0, len(games) - game_limit)
    for gid, (game_day, away, home) in sorted(games.items(), reverse=True)[:game_limit]:
        try:
            box = _json_get(session, f"/gamecenter/{gid}/boxscore")
        except (RuntimeError, ValueError, requests.RequestException):
            stats["source_errors"] += 1
            stats["source_errors_boxscore"] += 1
            continue
        if (_digits(box.get("id"), 10), box.get("gameDate"),
                (box.get("awayTeam") or {}).get("abbrev"),
                (box.get("homeTeam") or {}).get("abbrev")) != (gid, game_day.isoformat(), away, home) or box.get("gameState") not in FINAL:
            stats["source_errors"] += 1
            stats["source_errors_boxscore_mismatch"] += 1
            continue
        yr = int(gid[:4])
        season = f"{yr}{yr+1}"
        if not yr <= game_day.year <= yr + 1 or str(box.get("season")) != season:
            stats["source_errors"] += 1
            stats["source_errors_boxscore_mismatch"] += 1
            continue
        players = box.get("playerByGameStats") or {}
        all_goalies = [(team, opp, (players.get(side) or {}).get("goalies"))
                      for side,team,opp in (("awayTeam",away,home),("homeTeam",home,away))]
        if any(not isinstance(goalies, list) or not goalies for _,_,goalies in all_goalies):
            stats["source_errors"] += 1
            stats["source_errors_no_goalies"] += 1
            continue
        stats["boxscores_read"] += 1
        distinct = {}
        for team, opp, goalies in all_goalies:
            for goalie in goalies:
                pid = _digits(goalie.get("playerId"), 7)
                name = _name_part(goalie.get("name"))
                seconds, value = _toi_seconds(goalie.get("toi")), _saves(goalie)
                if seconds == 0:
                    stats["bench_skipped"] += 1
                    continue
                if not (pid and _norm(name) and goalie.get("position") == "G" and seconds and value is not None):
                    stats["unverified_skipped"] += 1
                    continue
                roster_key = (team, season)
                if roster_key not in rosters:
                    try:
                        roster = _json_get(session, f"/roster/{team}/{season}").get("goalies") or []
                        names = defaultdict(set)
                        for player in roster:
                            native = _digits(player.get("id"), 7)
                            first, last = (_name_part(player.get(k)) for k in ("firstName", "lastName"))
                            if native and _norm(first) and _norm(last):
                                names[native].add((first, last))
                        rosters[roster_key] = names
                    except (RuntimeError, ValueError, requests.RequestException):
                        stats["source_errors"] += 1
                        stats["source_errors_roster"] += 1
                        rosters[roster_key] = {}
                options = rosters[roster_key].get(pid) or ()
                if not options and pid not in landing and len(landing) < 8:
                    landing[pid] = None
                    try:
                        card = _json_get(session, f"/player/{pid}/landing")
                        names = [_name_part(card.get(k)) for k in ("firstName", "lastName")]
                        if _digits(card.get("playerId"), 7) == pid and card.get("position") == "G" and all(map(_norm, names)):
                            landing[pid] = tuple(names)
                    except (RuntimeError, ValueError, requests.RequestException):
                        stats["source_errors"] += 1
                        stats["source_errors_landing"] += 1
                if len(options) == 1:
                    first, last = next(iter(options))
                elif not options and landing.get(pid):
                    first, last = landing[pid]
                else:
                    stats["unverified_skipped"] += 1
                    continue
                full_name = first + " " + last
                short_key = _norm(first[0] + " " + last)
                if _norm(name) not in {_norm(full_name), short_key}:
                    stats["unverified_skipped"] += 1
                    continue
                row = dict(sport="NHL", league="NHL", season=season, source=SOURCE,
                           source_game_id=gid, game_id=gid, game_date=game_day.isoformat(), player_name=full_name,
                           normalized_name=_storage_key(full_name), team=team, opponent=opp, toi=goalie["toi"],
                           goalie_saves=value, raw={**goalie, "player_id":int(pid),
                                                     "source_url":f"{NHL}/gamecenter/{gid}/boxscore"})
                candidate = (row, short_key)
                if pid in distinct and distinct[pid] != candidate:
                    distinct[pid] = None
                elif pid not in distinct:
                    distinct[pid] = candidate
        for candidate in distinct.values():
            if candidate is not None:
                yield candidate


def _read_rows(db, gids):
    for start in range(0, len(gids), 8):
        batch = gids[start:start+8]
        rows = db.get(dict(select="id,game_id,game_date,team,toi,goalie_saves,normalized_name,raw",
                           league="eq.NHL",game_id="in.(" + ",".join(batch) + ")",limit=1000))
        if len(rows) >= 1000:
            raise RuntimeError("gamelog read hit page cap; no writes attempted")
        yield from rows


def _native(row):
    raw = row.get("raw") or {}
    if not isinstance(raw, dict):
        return None
    return _digits(raw.get("player_id") or raw.get("playerId"), 7)


def _strict_match(candidate, row):
    return (row["game_id"] == candidate["game_id"] and
            row.get("game_date") == candidate["game_date"] and
            row.get("team") == candidate["team"] and
            _native(row) == _native(candidate))


def plan(candidates, existing, stats):
    by_game = defaultdict(list)
    for row in existing:
        by_game[row["game_id"]].append(row)
    inserts, fills = [], []
    for candidate, short_key in candidates:
        rows = by_game[candidate["game_id"]]
        exact = [r for r in rows if _strict_match(candidate, r)]
        if len(exact) == 1:
            item = exact[0]
            actual = item.get("goalie_saves")
            if actual is not None:
                stats["already_verified" if actual == candidate["goalie_saves"] else "conflicts_skipped"] += 1
            elif item.get("id") is not None and item.get("toi") and _toi_seconds(item["toi"]) == _toi_seconds(candidate["toi"]):
                fills.append((item["id"], candidate))
            else:
                stats["ambiguous_skipped"] += 1
        elif len(exact) > 1 or any(_native(r) == _native(candidate) or
                                   _norm(r.get("normalized_name") or "") in {_norm(candidate["normalized_name"]), short_key}
                                   for r in rows):
            stats["ambiguous_skipped"] += 1
        else:
            inserts.append(candidate)
    return inserts, fills


class PostgREST:
    def __init__(self, url, key, session):
        parsed = urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or
                not re.fullmatch(r"[a-z0-9-]+\.supabase\.co", parsed.hostname) or
                parsed.netloc != parsed.hostname or parsed.path not in ("", "/") or parsed.query or parsed.fragment or not key):
            raise RuntimeError("Missing or invalid primary Supabase credentials")
        self.url = f"https://{parsed.hostname}/rest/v1/{TABLE}"
        self.headers = {"apikey":key, "Authorization":"Bearer " + key}
        self.session = session

    def request(self, method, params, payload=None, prefer=None):
        headers = dict(self.headers)
        if prefer:
            headers["Prefer"] = prefer
        try:
            r = self.session.request(method, self.url, headers=headers, params=params,
                                     json=payload, timeout=12, allow_redirects=False)
            if r.status_code not in (200, 201):
                raise RuntimeError(f"Supabase {method} failed: HTTP {r.status_code}")
            out = r.json()
        except (ValueError, requests.RequestException):
            raise RuntimeError(f"Supabase {method} failed before complete receipt") from None
        if not isinstance(out, list):
            raise RuntimeError(f"Supabase {method} returned no row representation")
        return out

    def get(self, params):
        return self.request("GET", params)

    def insert(self, rows):
        return self.request("POST", {"on_conflict":CONFLICT}, rows,
                            "resolution=ignore-duplicates,return=representation")

    def fill(self, row_id, candidate):
        return self.request("PATCH", dict(id=f"eq.{row_id}", league="eq.NHL",
                            game_id=f"eq.{candidate['game_id']}", team=f"eq.{candidate['team']}",
                            game_date=f"eq.{candidate['game_date']}",goalie_saves="is.null"),
                            {"goalie_saves":candidate["goalie_saves"]}, "return=representation")


def run(session, db, today, apply=False, game_date=None):
    stats = Counter()
    candidates = list(_candidate_rows(session, today, stats, game_date=game_date))
    stats["observed"] = len(candidates)
    if not candidates:
        stats["no_observations"] = 1
        return stats
    gids = sorted({row["game_id"] for row, _ in candidates})
    inserts, fills = plan(candidates, _read_rows(db, gids), stats)
    stats["planned_inserts"], stats["planned_fills"] = len(inserts), len(fills)
    if not apply:
        return stats
    if len(inserts) + len(fills) > MAX_WRITE:
        raise RuntimeError("NHL save write cap exceeded")
    for start in range(0, len(inserts), 30):
        stats["inserted"] += len(db.insert(inserts[start:start+30]))
    for row_id, row in fills:
        stats["filled_existing"] += len(db.fill(row_id, row))
    # Public logs include only aggregate counts. Never say a save was confirmed
    # merely because an HTTP request succeeded.
    if inserts or fills:
        readback = defaultdict(list)
        for record in _read_rows(db, gids):
            readback[record["game_id"]].append(record)
        for row in inserts + [r for _, r in fills]:
            exact = [r for r in readback[row["game_id"]] if _strict_match(row, r)]
            if len(exact) == 1 and exact[0].get("goalie_saves") == row["goalie_saves"]:
                stats["verified_after_write"] += 1
            else:
                stats["not_verified_after_write"] += 1
    return stats


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--apply", action="store_true", help="insert and fill verified goalie saves; otherwise read-only")
    cli.add_argument("--game-date", type=date.fromisoformat, help="one completed NHL schedule day (YYYY-MM-DD)")
    args = cli.parse_args(argv)
    today = datetime.now(timezone.utc).date()
    if args.game_date is not None and args.game_date >= today:
        cli.error("--game-date must be before the current UTC date")
    with requests.Session() as session:
        db = PostgREST(os.getenv("SUPABASE_URL", ""), os.getenv("SUPABASE_KEY", ""),session)
        result = run(session, db, today,args.apply,game_date=args.game_date)
    print(json.dumps({"apply":args.apply, "game_date":args.game_date.isoformat() if args.game_date else None, **dict(result)}, sort_keys=True))
    return 2 if result["not_verified_after_write"] or (result["source_errors"] and result["no_observations"]) else 0


if __name__ == "__main__":
    raise SystemExit(main())
