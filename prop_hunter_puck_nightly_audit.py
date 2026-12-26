"""Offline validation of a local Puck Nightly derived analytics export.

Attribution: Puck Nightly, https://pucknightly.com/data-license (CC BY 4.0).
Only publisher-derived xG/GSAx values are checked; upstream official scores,
measured player stats, photos and odds are not imported or emitted. Source:
https://github.com/nightlydata-official/nhl-analytics-open-data (datapackage.json).
Weekly exports are mutable; supply independently pinned hashes for a frozen copy.
A structural pass is not authority for settlement or point-in-time model input.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
from collections import Counter
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

SOURCE = "Puck Nightly (CC BY 4.0), https://pucknightly.com/data-license"
PREFIX = "game_id,season,game_type,date,start_utc,end_utc,player_id,name,team,opponent,home"
SKATER = (PREFIX + ",position,unblocked_shots,ixg,unblocked_shots_5v5,ixg_5v5,"
          "unblocked_shots_power_play,ixg_power_play,high_danger_shots,high_danger_ixg,"
          "on_ice_xgf_5v5,on_ice_xga_5v5,on_ice_xg_share_5v5").split(",")
GOALIE = (PREFIX + ",unblocked_shots_faced,xga,gsax,unblocked_shots_faced_5v5,xga_5v5,"
          "gsax_5v5,high_danger_shots_faced,high_danger_xga,high_danger_gsax").split(",")
GAMES = ("game_id,date,game_type,away,home,away_score,home_score,ending,away_sog,home_sog,"
         "away_xg,home_xg,start_utc,end_utc").split(",")
TABLES = {"games": GAMES, "skater-game-xg": SKATER, "goalie-game-gsax": GOALIE}
EAST = ZoneInfo("America/New_York")
ZERO = Decimal(0)
XG_HALF = Decimal(".0005")
SHARE_HALF = Decimal(".00005")
EPS = Decimal(".001")
UTC_RE = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z")

def utc(value):
    if not isinstance(value, str) or not UTC_RE.fullmatch(value):
        raise ValueError("UTC timestamp required")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))

def integer(value):
    if not isinstance(value, str) or not re.fullmatch(r"0|[1-9][0-9]*", value):
        raise ValueError("nonnegative integer required")
    return int(value)

def decimal(value, signed=False):
    if not isinstance(value, str) or not re.fullmatch(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?", value):
        raise ValueError("finite decimal required")
    try:
        value = Decimal(value)
    except InvalidOperation as exc:
        raise ValueError("invalid decimal") from exc
    if not value.is_finite() or (not signed and value < ZERO):
        raise ValueError("invalid metric")
    return value

def rows(data, columns):
    reader = csv.DictReader(io.StringIO(data.decode("utf-8"), newline=""))
    if reader.fieldnames != columns:
        raise ValueError("unexpected export schema")
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("malformed CSV row")
        yield row

def fixture(row):
    game_id = row["game_id"]
    if not re.fullmatch(r"[0-9]{4}0[23][0-9]{4}", game_id) or row["game_type"] != game_id[5]:
        raise ValueError("invalid native game/type")
    start = utc(row["start_utc"])
    day = date.fromisoformat(row["date"])
    if day.isoformat() != row["date"] or start.astimezone(EAST).date() != day:
        raise ValueError("date and start conflict")
    end = utc(row["end_utc"]) if row["end_utc"] else None
    if end is not None and end <= start:
        raise ValueError("invalid end")
    return start, end

def subset(total, parts, tolerance=ZERO):
    if sum(parts) > total + tolerance:
        raise ValueError("inconsistent subset")

def skater_metrics(row):
    if row['position'] not in {'C', 'L', 'R', 'D'}:
        raise ValueError('unexpected skater position')
    counts = [integer(row[k]) for k in ("unblocked_shots","unblocked_shots_5v5",
                                        "unblocked_shots_power_play","high_danger_shots")]
    values = [decimal(row[k]) for k in ("ixg","ixg_5v5","ixg_power_play","high_danger_ixg")]
    subset(counts[0], counts[1:3])
    subset(counts[0], counts[3:])
    for count, value in zip(counts, values):
        subset(count, [value], EPS)
    subset(values[0], values[1:3], 2 * EPS)
    subset(values[0], values[3:], EPS)
    if values[3] + EPS < Decimal(".15") * counts[3]:
        raise ValueError("invalid danger xG")
    xf, xa, share = (row[k] for k in ("on_ice_xgf_5v5","on_ice_xga_5v5","on_ice_xg_share_5v5"))
    if not xf and not xa and not share:
        return "missing_shift"
    a, b = decimal(xf), decimal(xa)
    if not share:
        if a == b == ZERO:
            return "undefined_share"
        raise ValueError("partial on-ice metrics")
    c = decimal(share)
    if c > 1:
        raise ValueError("invalid share")
    # Observed export precision: 3 decimals for xGF/xGA, 4 for share. Test feasible
    # intervals rather than comparing ratios of already-rounded values.
    amin, amax = max(ZERO, a - XG_HALF), a + XG_HALF
    bmin, bmax = max(ZERO, b - XG_HALF), b + XG_HALF
    low, high = amin / (amin + bmax), amax / (amax + bmin)
    if c + SHARE_HALF < low or c - SHARE_HALF > high:
        raise ValueError("inconsistent on-ice share")
    return "observed_share"

def goalie_metrics(row):
    counts = [integer(row[k]) for k in ("unblocked_shots_faced","unblocked_shots_faced_5v5",
                                        "high_danger_shots_faced")]
    values = [decimal(row[k]) for k in ("xga","xga_5v5","high_danger_xga")]
    gsax = [decimal(row[k], signed=True) for k in ("gsax","gsax_5v5","high_danger_gsax")]
    if counts[0] <= 0:
        raise ValueError("goalie without an unblocked attempt")
    for count, value, saved in zip(counts, values, gsax):
        diff = value - saved
        if diff < -EPS or diff > count + EPS or abs(diff - diff.to_integral_value()) > 2 * EPS:
            raise ValueError("GSAx arithmetic conflict")
    for count, value in zip(counts[1:], values[1:]):
        subset(counts[0], [count])
        subset(values[0], [value], EPS)

def audit_export(exports, *, snapshot_at, model_version, pinned_hashes=None,
                 target_start=None, verified_memberships=()):
    """Validate complete CSV bytes locally; return aggregate diagnostics only.

    snapshot_at must be the independently evidenced export publication time,
    not the underlying data refresh timestamp. pinned_hashes must originate from
    an independently retained immutable snapshot manifest. This code verifies matching bytes, not the manifest's
    authority. verified_memberships is caller-supplied independently proven
    exact tuples (game_id, player_id, date, start_utc, end_utc, team, opponent,
    home); the publisher's own identity columns do not establish that proof.
    Unknown end times or a late/unpinned publication can never be PIT eligible.
    """
    if set(exports) != set(TABLES) or not model_version or not isinstance(model_version, str):
        raise ValueError("complete export and model version required")
    snapshot = utc(snapshot_at)
    target = utc(target_start) if target_start is not None else None
    hashes = {key: hashlib.sha256(blob).hexdigest() for key, blob in exports.items()}
    if pinned_hashes is not None and hashes != pinned_hashes:
        raise ValueError("frozen export hash mismatch")
    frozen = pinned_hashes is not None
    memberships = set(verified_memberships)
    games = {}
    diagnostics = Counter()
    for row in rows(exports["games"], GAMES):
        start, end = fixture(row)
        game_id = row["game_id"]
        if (game_id in games or start >= snapshot or (end and end > snapshot)
                or row["ending"] not in {"REG","OT","SO"}
                or row["home"] == row["away"]
                or not all(re.fullmatch(r"[A-Z]{2,4}", row[k]) for k in ("home","away"))):
            raise ValueError("invalid or duplicate finished fixture")
        # Do not use official score, SOG or any upstream result stat.
        games[game_id] = {k: row[k] for k in ("date","start_utc","end_utc","game_type","home","away")}
    if not games:
        raise ValueError("empty finished-game export")
    keys, seen_names, team_counts = set(), {}, Counter()
    for tag, columns, metrics in (("skater-game-xg",SKATER,skater_metrics),
                                  ("goalie-game-gsax",GOALIE,goalie_metrics)):
        covered = set()
        for row in rows(exports[tag], columns):
            game_id, athlete = row["game_id"], row["player_id"]
            game = games.get(game_id)
            start, end = fixture(row)
            if (game is None or not re.fullmatch(r"[1-9][0-9]{6}", athlete)
                    or row["season"] != game_id[:4] + str(int(game_id[:4]) + 1)
                    or row["home"] not in {"true","false"} or not row["name"].strip()
                    or (game_id, athlete) in keys
                    or any(row[k] != game[k] for k in ("date","start_utc","end_utc","game_type"))
                    or row["team"] != game["home" if row["home"] == "true" else "away"]
                    or row["opponent"] != game["away" if row["home"] == "true" else "home"]):
                raise ValueError("unmatched or duplicate player fixture")
            if athlete in seen_names and seen_names[athlete] != row["name"]:
                raise ValueError("player identity conflict")
            keys.add((game_id, athlete))
            seen_names[athlete] = row["name"]
            covered.add(game_id)
            diagnostics[tag] += 1
            diagnostics["missing_end"] += end is None
            state = metrics(row)
            if state is not None:
                diagnostics[state] += 1
            team_counts[tag, game_id, row["team"]] += 1
            identity = tuple(row[k] for k in ("game_id","player_id","date","start_utc",
                                               "end_utc","team","opponent","home"))
            # Snapshot must already have existed before the target kickoff;
            # explicit end and independently established membership required.
            if frozen and target is not None and end is not None and end <= snapshot < target and identity in memberships:
                diagnostics["pit_candidate"] += 1
        if covered != games.keys():
            raise ValueError("incomplete game coverage")
    for game_id, game in games.items():
        for side in ("home","away"):
            team = game[side]
            if team_counts["skater-game-xg",game_id,team] != 18:
                raise ValueError("incomplete skater side")
            if not 1 <= team_counts["goalie-game-gsax",game_id,team] <= 2:
                raise ValueError("incomplete goalie side")
    diagnostics["games"] = len(games)
    diagnostics["pit_candidate"] += 0
    return {"source": SOURCE, "snapshot_at": snapshot_at, "model_version": model_version,
            "hashes": hashes, "frozen_hash_match": frozen, "counts": dict(diagnostics),
            "settlement_eligible": 0}

def main():
    """Print aggregate audit to stdout; no network, no writes."""
    import argparse
    import json
    from pathlib import Path
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("directory", type=Path, help="Local publisher export data directory")
    parser.add_argument("--snapshot-at", required=True, help="Proven export publication time, UTC")
    parser.add_argument("--model-version", required=True)
    parser.add_argument("--pinned-hashes", type=Path, help="Independent immutable SHA256 manifest")
    parser.add_argument("--target-start", help="Target kickoff time, UTC")
    parser.add_argument("--verified-memberships", type=Path, help="Independently verified identity tuples JSON")
    args = parser.parse_args()
    exports = {name: (args.directory / (name + ".csv")).read_bytes() for name in TABLES}
    hashes = json.loads(args.pinned_hashes.read_text()) if args.pinned_hashes else None
    identities = [tuple(x) for x in json.loads(args.verified_memberships.read_text())] if args.verified_memberships else ()
    result = audit_export(exports, snapshot_at=args.snapshot_at, model_version=args.model_version,
                          pinned_hashes=hashes, target_start=args.target_start, verified_memberships=identities)
    print(json.dumps(result, sort_keys=True))

if __name__ == "__main__":
    main()
