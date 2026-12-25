"""Prepare an offline MLB PA backfill report. Never writes to the bot or database.

Usage: python prop_hunter_retrosheet_pa.py --season 2026 --archive 2026csvs.zip \
    --games verified-games.json --players verified-players.json --rows existing-rows.json

All manifests are JSON arrays. Supply exact, independently verified crosswalks.
Game: game_id, retro_id, date, away, home, away_runs, home_runs.
Player: player_id (MLBAM), retro_id. Row: id, game_id, date, player_id, team, pa.
With --find-missing-appearances, supply all existing rows across sources in the
selected fixture scope. The player crosswalk selects the tracked players.
Use numeric MLBAM IDs as strings and MLB team abbreviations. Output is a report,
not an import command. --batting-metrics returns strict full batting observations
with exact native fixture and completion date, measured team totals, and no
plate appearance distinguished from a measured zero. It never writes or stages
source rows. Feed: https://www.retrosheet.org/downloads/csvdownloads.html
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


BATTER_FIELDS = {
    "pa": "b_pa", "at_bats": "b_ab", "hits": "b_h", "doubles": "b_d",
    "triples": "b_t", "home_runs": "b_hr", "rbi": "b_rbi", "runs": "b_r",
    "walks_batter": "b_w", "strikeouts_batter": "b_k", "stolen_bases": "b_sb",
}


def strict_batting_report(season, games, players, fixtures, batting, team_totals):
    """Build offline observations from exact MLBAM/Retrosheet crosswalks.

    One value row, one exact native fixture, one exact team row are required.
    Unknown/official discrepancies and no PA are never treated as measured zero.
    """
    counts = Counter()
    observations = []
    no_pa = []
    games_by_retro = {str(g["retro_id"]): g for g in games.values()}
    players_by_retro = {str(p["retro_id"]): p for p in players.values()}
    for (gid, pid), rows in sorted(batting.items()):
        fixture, crosswalk = fixtures.get(gid), games_by_retro.get(gid)
        person = players_by_retro.get(pid)
        if not fixture or not crosswalk or not person:
            counts["unmapped_identity"] += 1
            continue
        mlbam = str(person["player_id"])
        mlbgame = str(crosswalk["game_id"])
        if (not re.fullmatch(r"[1-9][0-9]*", mlbam)
                or not re.fullmatch(r"[1-9][0-9]*", mlbgame)
                or not re.fullmatch(r"[A-Z0-9]{3}[0-9]{8}[0-3]", gid)
                or not re.fullmatch(r"[a-z-]{4}[a-z][0-9]{3}", pid)):
            counts["unmapped_identity"] += 1
            continue
        if len(rows) != 1 or rows[0]["stattype"] != "value":
            counts["unproven_stat"] += 1
            continue
        b, g = rows[0], fixture
        try:
            day = date.fromisoformat(g["date"])
            finished = date.fromisoformat(g["suspend"]) if g["suspend"] else day
        except (TypeError, ValueError):
            counts["fixture_mismatch"] += 1
            continue
        vr, hr = natural(g["vruns"]), natural(g["hruns"])
        winner = ((g["visteam"], g["hometeam"]) if vr is not None and hr is not None and vr > hr
                  else (g["hometeam"], g["visteam"]))
        side = b["vishome"]
        expected = ((g["hometeam"], g["visteam"]) if side == "h" else
                    (g["visteam"], g["hometeam"]) if side == "v" else (None, None))
        if (day.year != season or g["season"] != str(season)
                or finished < day or finished.year != season or g["forfeit"] != ""
                or vr is None or hr is None or vr == hr or (g["wteam"], g["lteam"]) != winner
                or crosswalk["date"] != day.isoformat()
                or (team(g["visteam"]), team(g["hometeam"])) !=
                   (team(crosswalk["away"]), team(crosswalk["home"]))
                or vr != natural(crosswalk["away_runs"]) or hr != natural(crosswalk["home_runs"])
                or not all((g["hometeam"], g["visteam"])) or g["hometeam"] == g["visteam"]
                or gid[:3] != g["hometeam"] or gid[3:11] != day.strftime("%Y%m%d")
                or natural(g["number"]) != int(gid[-1])
                or b["date"] != g["date"] or natural(b["number"]) != natural(g["number"])
                or g["gametype"] not in GAME_TYPES or g["box"] != "y"
                or b["gametype"] != g["gametype"] or b["box"] != "y"
                or (b["team"], b["opp"]) != expected):
            counts["fixture_mismatch"] += 1
            continue
        vals = {key: natural(b[col]) for key, col in BATTER_FIELDS.items()}
        if any(v is None for v in vals.values()):
            counts["unproven_stat"] += 1
            continue
        if (vals["at_bats"] + vals["walks_batter"] > vals["pa"]
                or vals["hits"] > vals["at_bats"]
                or vals["doubles"] + vals["triples"] + vals["home_runs"] > vals["hits"]
                or vals["strikeouts_batter"] > vals["at_bats"]):
            counts["unproven_stat"] += 1
            continue
        totals = team_totals.get((gid, b["team"]), [])
        if (len(totals) != 1 or totals[0]["stattype"] != "value"
                or any(totals[0][k] != b[k] for k in ("opp", "date", "number", "vishome", "gametype", "box"))
                or any(natural(totals[0][col]) is None or vals[key] > natural(totals[0][col])
                       for key, col in BATTER_FIELDS.items())):
            counts["unproven_team_totals"] += 1
            continue
        ident = {"game_id": mlbgame, "player_id": mlbam, "retro_game_id": gid,
                 "retro_player_id": pid, "date": day.isoformat(),
                 "completed_date": finished.isoformat(), "number": int(gid[-1]),
                 "team": team(b["team"]), "opponent": team(b["opp"]),
                 "away": team(g["visteam"]), "home": team(g["hometeam"]),
                 "away_runs": vr, "home_runs": hr, "source": "retrosheet"}
        if vals["pa"] == 0:
            # Pinch runners or defensive replacements may still score/steal.
            # Never manufacture a negative batting sample from no opportunity.
            counts["no_plate_appearance"] += 1
            no_pa.append(dict(ident, pa=0))
            continue
        vals["total_bases"] = (vals["hits"] + vals["doubles"]
                               + 2 * vals["triples"] + 3 * vals["home_runs"])
        counts["observed_batting"] += 1
        observations.append(dict(ident, **vals))
    observed_players = {row["player_id"] for row in observations}
    return {"attribution": CREDIT, "season": season, "batting_observations": observations,
            "no_plate_appearance": no_pa,
            "requested_players_without_observation": sorted(set(players) - observed_players),
            "counts": dict(counts)}


def audit(archive, season, games, players, rows, *, find_missing_appearances=False, batting_metrics=False):
    season = int(season)
    game_map = index(games, "game_id", "retro_id")
    player_map = index(players, "player_id", "retro_id")
    wanted = {str(g["retro_id"]) for g in games}
    matched = {}
    batting = defaultdict(list)
    native_batting = defaultdict(list)
    team_totals = defaultdict(list)
    if batting_metrics and find_missing_appearances:
        raise ValueError("Select batting evidence or missing-appearance reporting, not both")
    with ZipFile(archive) as z:
        headings = {"gid", "date", "away", "home"}
        heads = (headings - {"away", "home"}) | {"visteam", "hometeam", "vruns", "hruns", "gametype", "box", "season"}
        if batting_metrics:
            heads |= {"number", "forfeit", "suspend", "wteam", "lteam"}
        for g in _read(z, season, "gameinfo", heads):
            if g["gid"] in wanted:
                if g["gid"] in matched:
                    raise ValueError("non-unique Retrosheet fixture")
                matched[g["gid"]] = g
        batter_heads = {"gid", "id", "team", "date", "stattype", "b_pa"}
        context_heads = {"gid", "team", "opp", "date", "number", "vishome", "stattype", "gametype", "box"}
        if batting_metrics:
            batter_heads |= context_heads | set(BATTER_FIELDS.values())
        player_wanted = {str(p["retro_id"]) for p in players}
        for b in _read(z, season, "batting", batter_heads):
            if b["gid"] in wanted and b["id"] in player_wanted:
                if batting_metrics:
                    native_batting[b["gid"], b["id"]].append(b)
                elif b["stattype"] in {"value", "official", "lower", "upper"}:
                    batting[b["gid"], b["id"], team(b["team"])].append(b)
        if batting_metrics:
            for t in _read(z, season, "teamstats", context_heads | set(BATTER_FIELDS.values())):
                if t["gid"] in wanted:
                    team_totals[t["gid"], t["team"]].append(t)
    if batting_metrics:
        return strict_batting_report(season, game_map, player_map, matched, native_batting, team_totals)
    result = {"attribution": CREDIT, "season": season, "eligible": [], "no_plate_appearance": [],
              "counts": {}}
    ids = Counter(str(r["id"]) for r in rows)
    appearances = Counter((str(r["game_id"]), str(r["player_id"])) for r in rows)
    sides = Counter((retro, player) for retro, player, _ in batting)
    counts = Counter()
    for r in rows:
        rid, gid, pid, side = str(r["id"]), str(r["game_id"]), str(r["player_id"]), team(r["team"])
        if ids[rid] != 1 or appearances[gid, pid] != 1:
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
        pa = (natural(bb[0]["b_pa"]) if len(bb) == 1 and sides[retro, str(p["retro_id"])] == 1
              and bb[0]["stattype"] == "value" and bb[0]["date"] == b["date"] else None)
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
        result["missing_appearances"] = []
        for (retro, retro_pid, side), bb in sorted(batting.items()):
            g = games_by_retro[retro]
            p_id = players_by_retro.get(retro_pid, "")
            game_id = str(g["game_id"])
            if (not re.fullmatch(r"[1-9][0-9]*", p_id) or (game_id, p_id) in existing
                    or sides[retro, retro_pid] != 1 or len(bb) != 1 or bb[0]["stattype"] != "value"):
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
    parser.add_argument("--batting-metrics", action="store_true",
                        help="report independently checked native full batting box evidence, no writes")
    args = parser.parse_args()
    values = [json.loads(p.read_text(encoding="utf-8")) for p in (args.games, args.players, args.rows)]
    print(json.dumps(audit(args.archive, args.season, *values,
                           find_missing_appearances=args.find_missing_appearances,
                           batting_metrics=args.batting_metrics), indent=2))


if __name__ == "__main__":
    main()
