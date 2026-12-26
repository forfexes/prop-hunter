"""MLB batting opportunity evidence: PA=0 is not a batting loss or DNP."""
from datetime import date
import math
import re

PA_STATS = frozenset(("hits", "home_runs", "total_bases", "rbi", "doubles", "triples",
                      "singles", "strikeouts_batter", "walks_batter", "hits_runs_rbis"))

def explicit_batter_strikeouts(market):
    """Only existing full-game batter-K names; never infer an unqualified K."""
    if not isinstance(market, str):
        return False
    name = re.sub(r"[\s_-]+", " ", market.lower().strip()).strip()
    return name in {"batter strikeouts", "strikeouts batter"}


def count(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    if isinstance(value, str) and not re.fullmatch(r"[0-9]+(?:\.0+)?", value.strip()):
        return None
    try:
        n = float(value)
        return int(n) if math.isfinite(n) and n >= 0 and n.is_integer() else None
    except (ValueError, OverflowError):
        return None

def native_id(value):
    return str(value) if type(value) in (int, str) and re.fullmatch(r"[1-9][0-9]*", str(value)) else None

def evidence(row):
    """Return (native person, native game, measured PA) or None. No inferred zeros."""
    raw = row.get("raw")
    if not isinstance(raw, dict):
        return None
    source = row.get("source")
    if source == "mlb_statsapi":
        hitting = raw.get("hitting") if isinstance(raw.get("hitting"), dict) else raw
        split = hitting.get("split")
        if hitting.get("group") != "hitting" or not isinstance(split, dict):
            return None
        game = split.get("game") or {}
        player = split.get("player") or {}
        stat = split.get("stat") or {}
        if not all(isinstance(v, dict) for v in (game, player, stat)):
            return None
        gid = native_id(game.get("gamePk") or game.get("id"))
        pid = native_id(hitting.get("official_player_id") or player.get("id"))
        if player.get("id") is not None and native_id(player["id"]) != pid:
            return None
        day = split.get("date")
        pa = count(stat.get("plateAppearances"))
    elif source == "mlb_statsapi_boxscore_backfill":
        gid, pid = native_id(raw.get("game_id")), native_id(raw.get("person_id"))
        day = raw.get("game_date")
        pa = count(raw.get("plateAppearances"))
    else:
        return None
    if (not gid or not pid or pa is None or gid != native_id(row.get("game_id"))
            or gid != native_id(row.get("source_game_id")) or str(day or "")[:10] != str(row.get("game_date") or "")[:10]):
        return None
    if row.get("pa") is not None and count(row["pa"]) != pa:
        return None
    return pid, gid, pa

STAT_FIELDS = {
    "hits":"hits", "doubles":"doubles", "triples":"triples", "home_runs":"homeRuns",
    "total_bases":"totalBases", "rbi":"rbi", "runs":"runs",
    "strikeouts_batter":"strikeOuts", "walks_batter":"baseOnBalls",
}

def batting_value(row, stat):
    ev = evidence(row)
    if ev is None or ev[2] == 0:
        return None
    raw = row["raw"]
    if row["source"] == "mlb_statsapi":
        hitting = raw.get("hitting") if isinstance(raw.get("hitting"), dict) else raw
        cells = hitting["split"]["stat"]
    else:
        cells = raw.get("batting")
    if not isinstance(cells, dict):
        return None
    fields = ("hits","doubles","triples","home_runs") if stat == "singles" else (
        ("hits","runs","rbi") if stat == "hits_runs_rbis" else (stat,))
    values = []
    for field in fields:
        value = count(cells.get(STAT_FIELDS.get(field)))
        if value is None or (row.get(field) is not None and count(row[field]) != value):
            return None
        values.append(value)
    if stat == "singles":
        value = values[0] - sum(values[1:])
    else:
        value = sum(values)
    if (value < 0 or (stat == "strikeouts_batter" and value > ev[2])
            or (row.get(stat) is not None and count(row.get(stat)) != value)):
        return None
    return value

def batting_window(rows, reference, stat, limit=15):
    """Newest unique native fixtures. Only proven 0-PA rows may be skipped.
    Unknown rows consume a slot; never replace them with an older opportunity.
    Same-date multiple fixtures have unknown ordering without a verified kickoff.
    """
    ref = date.fromisoformat(str(reference)[:10])
    by_day = {}
    identities = set()
    for row in rows:
        if str(row.get("league") or "").upper() != "MLB":
            continue
        try:
            day = date.fromisoformat(str(row.get("game_date") or "")[:10])
        except (ValueError, TypeError):
            continue
        if day.year != ref.year or day >= ref:
            continue
        ev = evidence(row)
        if ev:
            identities.add(ev[0])
        by_day.setdefault(day, []).append((row, ev))
    if len(identities) > 1:
        return []
    selected = []
    seen_games = set()
    for day in sorted(by_day, reverse=True):
        daily = by_day[day]
        groups = {}
        for row, ev in daily:
            gid = native_id(row.get("game_id"))
            groups.setdefault(gid, []).append((row, ev))
        if len(groups) != 1 or None in groups:
            # Ambiguous chronology, do not manufacture a full ordered L15.
            return []
        gid = next(iter(groups))
        if gid in seen_games:
            return []
        seen_games.add(gid)
        group = next(iter(groups.values()))
        signatures = {(ev, batting_value(row, stat)) for row, ev in group}
        if len(signatures) != 1:
            selected.append({})
        else:
            row, ev = group[0]
            if ev and ev[2] == 0:
                continue
            selected.append(row if ev and ev[2] > 0 else {})
        if len(selected) >= limit:
            break
    return selected
