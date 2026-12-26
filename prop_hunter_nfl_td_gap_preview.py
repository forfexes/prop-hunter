"""Read-only NFL settlement gap proposals from nflverse/PFR snaps and PBP.

Data: nflverse and PFR via nflverse; attribute when using the output.
No database, Telegram, API key, or automatic production activation.
"""
import argparse
import csv
import gzip
import json
import re
from collections import Counter, defaultdict
from urllib.request import urlopen
from io import TextIOWrapper

MARKETS = {"touchdowns": None, "anytime_td": 1, "two_plus_td": 2, "three_plus_td": 3}
ROOT = "https://github.com/nflverse/nflverse-data/releases/download/"


def _int(value):
    text = str(value).strip()
    return int(float(text)) if re.fullmatch(r"\d+(?:\.0+)?", text) else None


def _txt(row, key):
    return str(row.get(key) or "").strip()


def _csv(src, zipped=False):
    source = urlopen(src, timeout=40) if src.startswith("https://") else open(src, "rb")
    with source:
        with (gzip.GzipFile(fileobj=source) if zipped else source) as stream:
            with TextIOWrapper(stream, encoding="utf-8-sig", newline="") as text:
                yield from csv.DictReader(text)


def _players(rows):
    crosswalk = defaultdict(set)
    reverse = defaultdict(set)
    for row in rows:
        gsis, pfr = _txt(row, "gsis_id"), _txt(row, "pfr_id")
        if gsis and pfr:
            crosswalk[pfr].add(gsis)
            reverse[gsis].add(pfr)
    return {pfr: next(iter(ids)) for pfr, ids in crosswalk.items()
            if len(ids) == 1 and len(reverse[next(iter(ids))]) == 1}


def _completed(schedules, requested):
    games = {}
    duplicate = set()
    seen = set()
    for row in schedules:
        game = _txt(row, "game_id")
        if game not in requested:
            continue
        if game in seen:
            duplicate.add(game)
        seen.add(game)
        game_date = _txt(row, "gameday")
        home, away = _txt(row, "home_team"), _txt(row, "away_team")
        hs, av = _int(row.get("home_score")), _int(row.get("away_score"))
        if game_date and home and away and home != away and hs is not None and av is not None:
            games[game] = (game_date, home, away, hs, av)
    return {k: v for k, v in games.items() if k not in duplicate}


def _touchdowns(plays, game):
    """Require a complete, internally scoring-consistent final play sequence."""
    _, home, away, home_final, away_final = game
    by_play = {}
    for row in plays:
        play = _int(row.get("play_id"))
        if play is None or (play in by_play and row != by_play[play]):
            return None
        by_play[play] = row
    if not by_play:
        return None
    # nflverse play_id identifies a play, but inserted administrative events
    # can carry larger IDs than the plays they precede.
    sequence = [_int(row.get("order_sequence")) for row in by_play.values()]
    if all(n is not None for n in sequence):
        if len(set(sequence)) != len(sequence):
            return None
        ordered = sorted(by_play.values(), key=lambda r: _int(r.get("order_sequence")))
    elif not any(_txt(row, "order_sequence") for row in by_play.values()):
        ordered = [row for _, row in sorted(by_play.items())]
    else:
        return None
    last = ordered[-1]
    if _txt(last, "desc").upper().rstrip(".") not in {"END GAME", "END OF GAME"}:
        return None
    counts = Counter()
    score = (0, 0)
    for row in ordered:
        new = (_int(row.get("total_home_score")), _int(row.get("total_away_score")))
        if None in new:
            if _int(row.get("touchdown")) == 1:
                return None
            continue
        delta = new[0] - score[0], new[1] - score[1]
        score = new
        if any(d not in (0, 1, 2, 3, 6) for d in delta) or (delta[0] and delta[1]):
            return None
        scorer, team = _txt(row, "td_player_id"), _txt(row, "td_team")
        if _int(row.get("touchdown")) == 1:
            if not scorer or team not in (home, away) or delta[0 if team == home else 1] != 6:
                return None
            counts[(team, scorer)] += 1
        elif 6 in delta:
            return None
    return counts if score == (home_final, away_final) else None


def propose(requests, schedules, players, snaps, plays):
    """Only propose null, exact game/team/date/GSIS targets. Never infer a DNP zero."""
    requested = {_txt(r, "game_id") for r in requests}
    games = _completed(schedules, requested)
    ids = _players(players)
    played = set()
    conflicts = set()
    observed = {}
    for row in snaps:
        game, team = _txt(row, "game_id"), _txt(row, "team")
        gsis = ids.get(_txt(row, "pfr_player_id"))
        if game not in games or not gsis:
            continue
        identity = (game, gsis)
        # Compare all observations before checking participation. A zero,
        # incomplete or different-team record cannot silently disappear.
        stats = tuple(_int(row.get(key)) for key in ("offense_snaps", "defense_snaps", "st_snaps"))
        evidence = (team, stats)
        if team not in games[game][1:3]:
            conflicts.add(identity)
            continue
        if identity in observed and observed[identity] != evidence:
            conflicts.add(identity)
        observed[identity] = evidence
        if any(n is not None and n > 0 for n in stats):
            played.add((game, team, gsis))
    grouped = defaultdict(list)
    for row in plays:
        game = _txt(row, "game_id")
        if game in games:
            grouped[game].append(row)
    counts = {game: _touchdowns(grouped[game], fixture) for game, fixture in games.items()}
    proposals = []
    for r in requests:
        game, team, gsis = (_txt(r, k) for k in ("game_id", "team", "gsis_id"))
        count = counts.get(game)
        if (not gsis or count is None or team not in games[game][1:3]
                or _txt(r, "game_date") != games[game][0] or (game, gsis) in conflicts):
            continue
        total = count[team, gsis]
        if total == 0 and (game, team, gsis) not in played:
            continue
        if any(n for (td_team, td_id), n in count.items() if td_id == gsis and td_team != team):
            continue
        values = {key: total if threshold is None else int(total >= threshold)
                  for key, threshold in MARKETS.items()
                  if key in r and r[key] is None}
        # A disagreement with an existing settled value makes the row unsafe.
        if any(r.get(k) is not None and _int(r[k]) != (total if t is None else int(total >= t))
               for k, t in MARKETS.items()):
            continue
        if values:
            proposals.append({"game_id": game, "game_date": games[game][0], "team": team,
                              "gsis_id": gsis, "values": values, "source": "nflverse_pbp_snap_counts"})
    return proposals


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", type=int, required=True)
    parser.add_argument("--requests", required=True, help="JSON array keyed by game_id/game_date/team/gsis_id; requested TD columns must be explicit null")
    parser.add_argument("--schedules", default="https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv")
    parser.add_argument("--players", default=ROOT + "players/players.csv.gz")
    parser.add_argument("--snaps")
    parser.add_argument("--pbp")
    args = parser.parse_args()
    with open(args.requests, encoding="utf-8") as file:
        wanted = json.load(file)
    if not isinstance(wanted, list) or any(not isinstance(row, dict) for row in wanted):
        parser.error("requests must be a JSON array of objects")
    if not wanted:
        print("[]")
        return
    snap = args.snaps or f"{ROOT}snap_counts/snap_counts_{args.season}.csv"
    pbp = args.pbp or f"{ROOT}pbp/play_by_play_{args.season}.csv.gz"
    print(json.dumps(propose(wanted, _csv(args.schedules, args.schedules.endswith(".gz")),
                             _csv(args.players, args.players.endswith(".gz")),
                             _csv(snap, snap.endswith(".gz")), _csv(pbp, pbp.endswith(".gz")))))


if __name__ == "__main__":
    main()
