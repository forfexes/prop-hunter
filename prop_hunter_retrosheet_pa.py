"""Prepare an offline MLB PA backfill report. Never writes to the bot or database.

Usage: python prop_hunter_retrosheet_pa.py --season 2026 --archive 2026csvs.zip \
    --games verified-games.json --players verified-players.json --rows existing-rows.json

All manifests are JSON arrays. Supply exact, independently verified crosswalks.
Game: game_id, retro_id, date, away, home, away_runs, home_runs.
Player: player_id (MLBAM), retro_id. Row: id, game_id, date, player_id, team, pa.
With --find-missing-appearances, supply all existing rows across sources in the
selected fixture scope. The player crosswalk selects the tracked players.
Use numeric MLBAM IDs as strings and MLB team abbreviations. Output is a report,
not an import command. Feed: https://www.retrosheet.org/downloads/csvdownloads.html
"""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import date
import io
import json
from pathlib import Path
import re
from zipfile import ZipFile

CREDIT = "The information used here was obtained free of charge from and is copyrighted by Retrosheet. Interested parties may contact Retrosheet at 20 Sunset Rd., Newark, DE 19711."
TEAMS = dict(ANA="LAA", CHA="CWS", CHN="CHC", KCA="KC", LAN="LAD",
             NYA="NYY", NYN="NYM", SDN="SD", SFN="SF", SLN="STL", TBA="TB",
             WAS="WSH", OAK="ATH", AZ="ARI", CHW="CWS", SDP="SD", SFG="SF",
             WSN="WSH", TBR="TB", KCR="KC")
GAME_TYPES = {"regular", "wildcard", "division", "divisionseries", "lcs", "worldseries", "postseason"}


def team(value):
    value = str(value or "").strip().upper()
    return TEAMS.get(value, value)


def natural(value):
    return int(str(value)) if re.fullmatch(r"[0-9]{1,9}", str(value)) else None


def index(rows, key, other):
    result = {}
    seen = set()
    for row in rows:
        k, o = str(row[key]), str(row[other])
        if not k or not o or k in result or o in seen:
            raise ValueError(f"non-unique or empty {key}/{other} crosswalk")
        result[k] = row
        seen.add(o)
    return result


def _read(z, season, filename, required):
    name = f"{season}{filename}.csv"
    if z.namelist().count(name) != 1 or z.getinfo(name).file_size > 32_000_000:
        raise ValueError(f"invalid archive member: {name}")
    with z.open(name) as raw, io.TextIOWrapper(raw, encoding="utf-8-sig", newline="") as fp:
        rows = csv.DictReader(fp)
        if not required.issubset(rows.fieldnames or ()):
            raise ValueError(f"missing expected headings: {name}")
        yield from rows


def audit(archive, season, games, players, rows, *, find_missing_appearances=False):
    season = int(season)
    game_map = index(games, "game_id", "retro_id")
    player_map = index(players, "player_id", "retro_id")
    wanted = {str(g["retro_id"]) for g in games}
    matched = {}
    batting = defaultdict(list)
    with ZipFile(archive) as z:
        headings = {"gid", "date", "away", "home"}
        heads = (headings - {"away", "home"}) | {"visteam", "hometeam", "vruns", "hruns", "gametype", "box", "season"}
        for g in _read(z, season, "gameinfo", heads):
            if g["gid"] in wanted:
                if g["gid"] in matched:
                    raise ValueError("non-unique Retrosheet fixture")
                matched[g["gid"]] = g
        for b in _read(z, season, "batting", {"gid", "id", "team", "date", "stattype", "b_pa"}):
            if b["gid"] in wanted and b["stattype"] == "value":
                batting[b["gid"], b["id"], team(b["team"])].append(b)
    result = {"attribution": CREDIT, "season": season, "eligible": [], "no_plate_appearance": [],
              "counts": {}}
    ids = Counter(str(r["id"]) for r in rows)
    appearances = Counter((str(r["game_id"]), str(r["player_id"]), team(r["team"])) for r in rows)
    counts = Counter()
    for r in rows:
        rid, gid, pid, side = str(r["id"]), str(r["game_id"]), str(r["player_id"]), team(r["team"])
        if ids[rid] != 1 or appearances[gid, pid, side] != 1:
            counts["duplicate_target"] += 1
            continue
        if r["pa"] is not None:
            counts["existing_pa"] += 1
            continue
        g, p = game_map.get(gid), player_map.get(pid)
        if not g or not p or not re.fullmatch(r"[1-9][0-9]*", pid):
            counts["unmapped_identity"] += 1
            continue
        retro = str(g["retro_id"])
        b = matched.get(retro)
        d = date.fromisoformat(r["date"])
        if (not b or g["date"] != r["date"] or b["date"] != d.strftime("%Y%m%d")
                or d.year != season or b["season"] != str(season)
                or b["gametype"] not in GAME_TYPES or b["box"] != "y"
                or side not in {team(g["home"]), team(g["away"])}
                or (team(b["visteam"]), team(b["hometeam"])) != (team(g["away"]), team(g["home"]))
                or any(natural(b[k]) is None or natural(b[k]) != natural(g[v])
                       for k, v in (("vruns", "away_runs"), ("hruns", "home_runs")))):
            counts["fixture_mismatch"] += 1
            continue
        bb = batting[retro, str(p["retro_id"]), side]
        pa = natural(bb[0]["b_pa"]) if len(bb) == 1 and bb[0]["date"] == b["date"] else None
        if pa is None:
            counts["unproven_pa"] += 1
            continue
        key = "eligible" if pa else "no_plate_appearance"
        counts[key] += 1
        result[key].append({"id": r["id"], "game_id": gid, "player_id": pid, "team": side,
                            "date": r["date"], "pa": pa, "retro_game_id": retro,
                            "retro_player_id": str(p["retro_id"]), "source": "retrosheet"})
    if find_missing_appearances:
        # Deduplicate across all prior sources regardless of stored team or PA.
        existing = {(str(r["game_id"]), str(r["player_id"])) for r in rows}
        games_by_retro = {str(g["retro_id"]): g for g in games}
        players_by_retro = {str(p["retro_id"]): str(p["player_id"]) for p in players}
        sides = Counter((retro, pid) for retro, pid, _ in batting)
        result["missing_appearances"] = []
        for (retro, retro_pid, side), bb in sorted(batting.items()):
            g = games_by_retro[retro]
            p_id = players_by_retro.get(retro_pid, "")
            game_id = str(g["game_id"])
            if (not re.fullmatch(r"[1-9][0-9]*", p_id) or (game_id, p_id) in existing
                    or sides[retro, retro_pid] != 1 or len(bb) != 1):
                continue
            b = matched.get(retro)
            d = date.fromisoformat(g["date"])
            pa = natural(bb[0]["b_pa"])
            if (not pa or not b or d.year != season or b["season"] != str(season)
                    or b["date"] != d.strftime("%Y%m%d") or bb[0]["date"] != b["date"]
                    or b["gametype"] not in GAME_TYPES or b["box"] != "y"
                    or side not in {team(g["home"]), team(g["away"])}
                    or (team(b["visteam"]), team(b["hometeam"])) != (team(g["away"]), team(g["home"]))
                    or any(natural(b[k]) is None or natural(b[k]) != natural(g[v])
                           for k, v in (("vruns", "away_runs"), ("hruns", "home_runs")))):
                continue
            counts["missing_appearances"] += 1
            result["missing_appearances"].append({
                "game_id": game_id, "player_id": p_id, "team": side, "date": g["date"],
                "pa": pa, "retro_game_id": retro, "retro_player_id": retro_pid, "source": "retrosheet",
            })
    result["counts"] = dict(counts)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", required=True, type=int)
    for arg in ("archive", "games", "players", "rows"):
        parser.add_argument(f"--{arg}", type=Path, required=True)
    parser.add_argument("--find-missing-appearances", action="store_true",
                        help="report positive-PA appearances absent from a complete existing-row manifest")
    args = parser.parse_args()
    values = [json.loads(p.read_text(encoding="utf-8")) for p in (args.games, args.players, args.rows)]
    print(json.dumps(audit(args.archive, args.season, *values,
                           find_missing_appearances=args.find_missing_appearances), indent=2))


if __name__ == "__main__":
    main()
