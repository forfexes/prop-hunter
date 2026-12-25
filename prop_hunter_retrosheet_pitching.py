"""Report exact MLB pitching observations from a local Retrosheet season ZIP.

No download, database, betting feed or publication. Both input manifests contain
native Retrosheet IDs, not provider IDs. An absent pitcher is never called DNP.
"""
from collections import Counter, defaultdict
from datetime import date
import argparse
import json
from pathlib import Path
import re
from zipfile import ZipFile

from prop_hunter_retrosheet_pa import CREDIT, GAME_TYPES, _read, natural


def audit_pitching(archive, season, retro_game_ids, retro_player_ids):
    season = int(season)
    # Short surnames may contain hyphens (e.g. go--w001).
    if (not isinstance(retro_game_ids, (list, tuple)) or not isinstance(retro_player_ids, (list, tuple))
            or any(not isinstance(x, str) or not re.fullmatch(r"[A-Z0-9]{3}[0-9]{8}[0-3]", x)
                   for x in retro_game_ids)
            or any(not isinstance(x, str) or not re.fullmatch(r"[a-z-]{4}[a-z][0-9]{3}", x)
                   for x in retro_player_ids)):
        raise ValueError("invalid native Retrosheet identity")
    wanted_games, wanted_players = set(retro_game_ids), set(retro_player_ids)
    if len(wanted_games) != len(retro_game_ids) or len(wanted_players) != len(retro_player_ids):
        raise ValueError("duplicate native Retrosheet identity")
    games = defaultdict(list)
    pitchers = defaultdict(list)
    teams = defaultdict(list)
    with ZipFile(archive) as z:
        for g in _read(z, season, "gameinfo",
                       {"gid", "date", "number", "visteam", "hometeam",
                        "vruns", "hruns", "wteam", "lteam", "forfeit", "suspend", "gametype", "box", "season"}):
            if g["gid"] in wanted_games:
                games[g["gid"]].append(g)
        for p in _read(z, season, "pitching",
                       {"gid", "id", "team", "opp", "vishome", "date", "number",
                        "stattype", "p_bfp", "p_ipouts", "p_k", "gametype", "box"}):
            if p["gid"] in wanted_games and p["id"] in wanted_players:
                pitchers[p["gid"], p["id"]].append(p)
        for t in _read(z, season, "teamstats",
                       {"gid", "team", "opp", "date", "number", "vishome", "stattype",
                        "p_bfp", "p_ipouts", "p_k", "gametype", "box"}):
            if t["gid"] in wanted_games:
                teams[t["gid"], t["team"]].append(t)
    result = {"season": season, "attribution": CREDIT, "observations": [], "counts": {}}
    counts = Counter()
    for (gid, pid), rows in sorted(pitchers.items()):
        # Do not pick a value row over duplicate, estimated or official-discrepancy rows.
        if len(rows) != 1 or rows[0]["stattype"] != "value":
            counts["unproven_stat"] += 1
            continue
        p = rows[0]
        fixtures = games.get(gid, [])
        if len(fixtures) != 1:
            counts["fixture_mismatch"] += 1
            continue
        g = fixtures[0]
        try:
            gd = date.fromisoformat(g["date"])
            completed = date.fromisoformat(g["suspend"]) if g["suspend"] else gd
        except (TypeError, ValueError):
            counts["fixture_mismatch"] += 1
            continue
        vruns, hruns = natural(g["vruns"]), natural(g["hruns"])
        winner = (g["visteam"], g["hometeam"]) if vruns is not None and hruns is not None and vruns > hruns else (g["hometeam"], g["visteam"])
        side = p["vishome"]
        expected = ((g["hometeam"], g["visteam"]) if side == "h" else
                    (g["visteam"], g["hometeam"]) if side == "v" else (None, None))
        if (gd.year != season or g["season"] != str(season)
                or completed < gd or completed.year != season or g["forfeit"] != ""
                or vruns is None or hruns is None or vruns == hruns
                or (g["wteam"], g["lteam"]) != winner
                or gid[3:11] != gd.strftime("%Y%m%d")
                or gid[:3] != g["hometeam"] or natural(g["number"]) != int(gid[-1])
                or p["date"] != g["date"] or natural(p["number"]) != natural(g["number"])
                or g["gametype"] not in GAME_TYPES or g["box"] != "y"
                or p["gametype"] != g["gametype"] or p["box"] != "y"
                or not all(g[k] for k in ("visteam", "hometeam"))
                or g["visteam"] == g["hometeam"]
                or (p["team"], p["opp"]) != expected
                or any(natural(g[k]) is None for k in ("vruns", "hruns"))):
            counts["fixture_mismatch"] += 1
            continue
        bfp, outs, strikeouts = (natural(p[k]) for k in ("p_bfp", "p_ipouts", "p_k"))
        if bfp is None or outs is None or strikeouts is None or strikeouts > bfp:
            counts["unproven_stat"] += 1
            continue
        # Strikeouts need not be <= outs (a dropped third strike is possible).
        # Instead check measured team totals for all three exact statistics.
        totals = teams.get((gid, p["team"]), [])
        if (len(totals) != 1 or totals[0]["stattype"] != "value"
                or any(totals[0][k] != p[k] for k in ("opp", "date", "number", "vishome", "gametype", "box"))
                or any(natural(totals[0][k]) is None or v > natural(totals[0][k])
                       for k, v in (("p_bfp", bfp), ("p_ipouts", outs), ("p_k", strikeouts)))):
            counts["unproven_team_totals"] += 1
            continue
        if bfp == 0:
            # No positive batter-faced proof; do not infer DNP even if outs are present.
            counts["unproven_participation"] += 1
            continue
        counts["observed_pitching"] += 1
        result["observations"].append({
            "retro_game_id": gid, "retro_player_id": pid, "date": gd.isoformat(),
            "completed_date": completed.isoformat(), "away_runs": vruns, "home_runs": hruns,
            "number": int(gid[-1]), "team": p["team"], "opponent": p["opp"],
            "away": g["visteam"], "home": g["hometeam"], "source": "retrosheet",
            "batters_faced": bfp, "pitcher_outs": outs, "pitcher_strikeouts": strikeouts,
        })
    result["requested_games_without_unique_fixture"] = sorted(g for g in wanted_games if len(games.get(g, [])) != 1)
    observed_players = {r["retro_player_id"] for r in result["observations"]}
    result["requested_players_without_observation"] = sorted(wanted_players - observed_players)
    result["counts"] = dict(counts)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", required=True, type=int)
    for arg in ("archive", "games", "players"):
        parser.add_argument(f"--{arg}", type=Path, required=True)
    args = parser.parse_args()
    games, players = (json.loads(p.read_text(encoding="utf-8"))
                      for p in (args.games, args.players))
    print(json.dumps(audit_pitching(args.archive, args.season, games, players), indent=2))


if __name__ == "__main__":
    main()
