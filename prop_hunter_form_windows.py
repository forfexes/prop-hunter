"""Current-season form windows, with retained older history kept for comparison."""
from datetime import date,datetime,timedelta,timezone
import re
from collections import defaultdict
from zoneinfo import ZoneInfo

def reference_date(value=None):
    if isinstance(value,datetime):return value.date()
    if isinstance(value,date):return value
    try:return date.fromisoformat(str(value)[:10])
    except (ValueError,TypeError):return datetime.now(timezone.utc).date()

def season_floor(league,reference):
    league=str(league or '').upper()
    day=reference_date(reference)
    if league == 'NBA':
        season_year = day.year if day.month >= 9 else day.year - 1
        # NBA 2026/27 regular season starts on Oct 20, 2026. Earlier
        # October ESPN backfill rows include preseason and must not
        # inflate L10/L15 player-prop evidence. Fail closed for this season.
        if season_year == 2026:
            return date(2026,10,20)
        if season_year == 2025:
            return date(2025,10,21)  # 2025/26 regular season start (no preseason)
        return date(season_year,9,1)
    if league in {'NHL','NCAAB','EUROLEAGUE','AHL','SHL','SWISS_NL'}:
        return date(day.year if day.month>=9 else day.year-1,9,1)
    if league in {'NFL','NCAAF'}:
        return date(day.year if day.month>=7 else day.year-1,7,1)
    if league in {'MLB','WNBA'}:
        return date(day.year,1,1)
    return None

def dedupe_ahl_hockeytech_rows(rows):
    """One HockeyTech game per athlete; a season alias is not another game."""
    unique = []
    seen = {}
    for row in rows:
        raw = row.get("raw")
        if row.get("source") != "ahl_hockeytech_profile" or not isinstance(raw, dict):
            unique.append(row)
            continue
        game_id = str(row.get("game_id") or "").strip()
        player_id = str(raw.get("player_id") or "").strip()
        if not (game_id.isascii() and game_id.isdigit() and player_id.isascii() and player_id.isdigit()):
            unique.append(row)
            continue
        key = (game_id, player_id)
        payload = {k: v for k, v in row.items() if k not in ("season", "raw", "id", "row_id", "created_at", "updated_at")}
        payload["raw"] = {k: v for k, v in raw.items() if k != "hockeytech_season_id"}
        if key in seen:
            if payload != seen[key]:
                # Conflicting values for one game cannot support a verified window.
                return []
            continue
        seen[key] = payload
        unique.append(row)
    return unique


def _nhl_feature_native_key(row):
    """Exact retained official game and athlete identity; independent of measurements."""
    from prop_hunter_nhl_stat_preview import native, game, player_identity, team, _toi_seconds
    raw = row.get("raw")
    if row.get("league") != "NHL" or row.get("source") != "nhl_official_api" or not isinstance(raw, dict):
        return None
    pid = player_identity(row)
    fixture = game(row.get("game_id"), row.get("game_date"))
    if not pid or not fixture or native(row.get("source_game_id"), 10) != fixture[0]:
        return None
    gid, day = fixture
    own, opp = team(row.get("team")), team(row.get("opponent"))
    if not own or not opp or own == opp:
        return None
    if (native(raw.get("source_player_id"), 7) != pid or native(raw.get("gameId"), 10) != gid
            or raw.get("gameDate") != day or raw.get("teamAbbrev") != own
            or raw.get("opponentAbbrev") != opp or _toi_seconds(raw.get("toi")) is None):
        return None
    if (any(native(raw[k], 10) != gid for k in ("game_id","source_game_id") if k in raw)
            or ("game_date" in raw and raw["game_date"] != day)
            or ("gameState" in raw and raw["gameState"] not in ("OFF","FINAL"))
            or row.get("didNotPlay") is True or raw.get("didNotPlay") is True):
        return None
    return pid, gid, day


def _nhl_feature_measures_valid(row):
    """No optional statistic is manufactured, and raw agreement is required when available."""
    from prop_hunter_nhl_stat_preview import _toi_seconds, _normalized_count, retained_field_agrees
    key = _nhl_feature_native_key(row)
    if key is None:
        return False
    pid, gid, day = key
    raw = row["raw"]
    seconds = _toi_seconds(raw["toi"])
    if (_toi_seconds(row.get("toi")) != seconds or type(row.get("minutes")) not in (int,float)
            or row["minutes"] != seconds / 60
            or ("minutes" in raw and (type(raw["minutes"]) not in (int,float) or raw["minutes"] != seconds / 60))):
        return False
    aliases = {"goals":"goals","assists_hockey":"assists","hockey_points":"points",
               "shots_on_goal":"shots","goalie_saves":"saves","power_play_points":"powerPlayPoints"}
    observed = {}
    for field in tuple(aliases) + ("blocked_shots",):
        value = row.get(field)
        if value is None:
            continue
        number = _normalized_count(value)
        if number is None:
            return False
        observed[field] = number
        alias = aliases.get(field)
        if alias in raw and raw[alias] is not None and _normalized_count(raw[alias]) != number:
            return False
        if field in ("blocked_shots","power_play_points") and not retained_field_agrees(
                raw, field, number, (gid,day,row["team"],pid), {row["team"],row["opponent"]}):
            return False
    g,a,p,ppp = (observed.get(k) for k in ("goals","assists_hockey","hockey_points","power_play_points"))
    return bool(observed) and not ((None not in (g,a,p) and g+a!=p) or (p is not None and ppp is not None and ppp>p))


def nhl_unique_feature_rows(rows):
    """Exact same-source native copies only; unknown/cross-source/name ambiguities unchanged.
    
    Return (rows, counters) or (None, counters) for an exact native conflict.
    Existing game dates, names, and season labels are not inferred or rewritten.
    """
    import json
    from prop_hunter_nhl_stat_preview import player_identity
    groups = defaultdict(list)
    ids, by_day, by_game = set(), defaultdict(set), defaultdict(list)
    counters = dict(exact_duplicate_groups=0, collapsed_rows=0, exact_native_conflict_groups=0,
                    unverified_duplicate_groups=0, multi_id_profiles=0, same_day_multi_game_profiles=0)
    output = list(rows or ())
    for i,row in enumerate(output):
        pid = player_identity(row)
        if pid:
            ids.add(pid)
        gid = str(row.get("game_id") or "").strip()
        day = str(row.get("game_date") or "")[:10]
        if gid:
            by_game[gid].append(i)
            if day:
                by_day[day].add(gid)
        key = _nhl_feature_native_key(row)
        if key:
            groups[key].append(i)
    counters["multi_id_profiles"] = int(len(ids)>1)
    counters["same_day_multi_game_profiles"] = int(any(len(v)>1 for v in by_day.values()))
    duplicate_groups = [inds for inds in groups.values() if len(inds)>1]
    proven_indices = {i for inds in duplicate_groups for i in inds}
    counters["unverified_duplicate_groups"] = sum(
        len(inds)>1 and any(i not in proven_indices for i in inds) for inds in by_game.values())
    excluded = {"id","row_id","created_at","updated_at","season"}
    def signature(row):
        try:
            return json.dumps({k:v for k,v in row.items() if k not in excluded},
                              sort_keys=True, allow_nan=False)
        except (TypeError,ValueError):
            return None
    drop = set()
    for indices in duplicate_groups:
        counters["exact_duplicate_groups"] += 1
        copies = [output[i] for i in indices]
        sig = [signature(row) for row in copies]
        if None in sig:
            counters["unverified_duplicate_groups"] += 1
            continue
        if len(set(sig)) != 1:
            counters["exact_native_conflict_groups"] += 1
            continue
        if not all(_nhl_feature_measures_valid(row) for row in copies):
            counters["unverified_duplicate_groups"] += 1
            continue
        keep = min(indices, key=lambda i: (type(output[i].get("id")) is not int,
                                         output[i].get("id") if type(output[i].get("id")) is int else i))
        drop.update(i for i in indices if i != keep)
    if counters["exact_native_conflict_groups"]:
        return None, counters
    counters["collapsed_rows"] = len(drop)
    return [row for i,row in enumerate(output) if i not in drop], counters


def select_form_rows(rows,league,reference=None,limit=15):
    ref=reference_date(reference)
    floor=season_floor(league,ref)
    selected=[]
    for row in rows or []:
        if str(row.get('league') or '').upper()!=str(league or '').upper():continue
        try:day=date.fromisoformat(str(row.get('game_date') or '')[:10])
        except ValueError:continue
        if floor is None or not floor<=day<=ref:continue
        selected.append(row)
    if str(league).upper() == 'AHL':
        selected = dedupe_ahl_hockeytech_rows(selected)
    if str(league).upper() in {'NBA','WNBA'}:
        by_day={}
        for row in selected:by_day.setdefault(str(row.get('game_date'))[:10],[]).append(row)
        unique=[]
        for daily in by_day.values():
            if len(daily)==1:
                unique.extend(daily);continue
            timed=[row for row in daily if isinstance(row.get('raw'),dict) and row['raw'].get('start_time_utc')]
            if len(timed)==1:
                unique.extend(timed);continue
            fields=('points','rebounds','assists','threes_made','steals','blocks','turnovers')
            signatures={tuple(row.get(k) for k in fields) for row in daily}
            if len(signatures)==1:unique.append(daily[0])
            # Conflicting same-day rows without unique observed event context
            # cannot count as two games or be resolved by an arbitrary game id.
        selected=unique
    selected.sort(key=lambda x:(str(x.get('game_date')),str(x.get('game_id') or '')),reverse=True)
    return selected[:limit]

def form_context(rows,league,reference=None):
    ref=reference_date(reference)
    floor=season_floor(league,ref)
    current=select_form_rows(rows,league,ref)
    if str(league).upper() == 'WNBA':
        from prop_hunter_basketball_boxscore import wnba_measured_participation
        current = [row for row in current if wnba_measured_participation(row)]
    return dict(form_window_policy='current_season',form_reference_date=ref.isoformat(),
                form_season_start=floor.isoformat() if floor else None,
                form_games_available=len(current),
                form_first_game_date=current[-1].get('game_date') if current else None,
                form_last_game_date=current[0].get('game_date') if current else None)


def select_prev_season_rows(rows,league,reference=None,limit=15):
    """Regular-season rows of the PREVIOUS season (never preseason), newest first.
    Used only to pad a thin current-season sample; callers keep current games first."""
    ref=reference_date(reference)
    floor=season_floor(league,ref)
    if floor is None:return []
    prev_floor=season_floor(league,floor-timedelta(days=200))
    if prev_floor is None:return []
    out=[]
    for row in rows or []:
        if str(row.get('league') or '').upper()!=str(league or '').upper():continue
        try:day=date.fromisoformat(str(row.get('game_date') or '')[:10])
        except ValueError:continue
        if str(league).upper()=='NFL':
            # NFL rows from July onward may include preseason: regular season only.
            if not date(prev_floor.year,9,1)<=day<floor:continue
        if prev_floor<=day<floor:out.append(row)
    out.sort(key=lambda x:(str(x.get('game_date')),str(x.get('game_id') or '')),reverse=True)
    return out[:limit]


AHL_STAT_CELLS = {
    "goals": "goals", "assists_hockey": "assists",
    "hockey_points": "points", "shots_on_goal": "shots",
}


def _ahl_native_id(value):
    return str(value) if type(value) in (str, int) and re.fullmatch(r"[1-9][0-9]*", str(value)) else None


def _ahl_identity(row):
    raw = row.get("raw")
    if row.get("source") != "ahl_hockeytech_profile" or not isinstance(raw, dict):
        return None
    game = _ahl_native_id(row.get("game_id"))
    pid = _ahl_native_id(raw.get("player_id"))
    day = row.get("game_date")
    label = raw.get("game")
    try:
        if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
            return None
    except ValueError:
        return None
    teams = re.fullmatch(r"([A-Z]{2,4}) @ ([A-Z]{2,4})", label) if isinstance(label, str) else None
    if (not game or not pid or _ahl_native_id(row.get("source_game_id")) != game
            or not teams or teams[1] == teams[2]):
        return None
    if "game_id" in raw and _ahl_native_id(raw["game_id"]) != game:
        return None
    if "game_date" in raw and raw["game_date"] != day:
        return None
    if "player_id" in row and row["player_id"] is not None and _ahl_native_id(row["player_id"]) != pid:
        return None
    return pid, game


def _ahl_raw_count(value):
    return int(value) if type(value) in (int, str) and re.fullmatch(r"[0-9]+", str(value)) else None


def _ahl_normalized_count(value):
    # PostgreSQL/JSON numeric columns may be returned as integral floats.
    if type(value) is float and value >= 0 and value.is_integer():
        return int(value)
    return _ahl_raw_count(value)


def ahl_measured_value(row, stat):
    """Only read the original HockeyTech cell or documented legacy SOG.

    Old G/A/P columns were zero-filled or calculated on ingestion. Old SOG
    alone was parsed without a default; a valid native player-game identity
    plus an explicit integral normalized SOG can preserve that observation.
    """
    if stat not in AHL_STAT_CELLS or not _ahl_identity(row):
        return None
    raw = row["raw"]
    value = _ahl_normalized_count(row.get(stat))
    if value is None:
        return None
    if "source_stat_cells" not in raw:
        return value if stat == "shots_on_goal" else None
    cells = raw["source_stat_cells"]
    if (not isinstance(cells, dict) or raw.get("game_date") != row["game_date"]
            or _ahl_native_id(raw.get("game_id")) != _ahl_native_id(row["game_id"])):
        return None
    goals, assists, points = (_ahl_raw_count(cells.get(k)) for k in ("goals", "assists", "points"))
    if stat != "shots_on_goal" and (
            (goals is not None and points is not None and goals > points)
            or (assists is not None and points is not None and assists > points)
            or (None not in (goals, assists, points) and goals + assists != points)):
        return None
    observed = _ahl_raw_count(cells.get(AHL_STAT_CELLS[stat]))
    return value if observed == value else None


def ahl_native_window(rows, reference=None, limit=15, *, historical=False):
    """Bounded native appearance slots, newest first; unknown stats stay slots.

    Same-day fixture order cannot be proved by a numeric ID. Fail closed on
    multiple native athletes, conflicting duplicates, or unknown identity.
    No previous-season padding is enabled for AHL live props.
    """
    ref = reference_date(reference)
    # Use the earliest North American calendar date for a timestamp, avoiding
    # same-day result leakage around UTC boundaries.
    try:
        stamp = reference if isinstance(reference, datetime) else datetime.fromisoformat(str(reference).replace("Z", "+00:00"))
        if stamp.tzinfo is not None:
            ref = stamp.astimezone(ZoneInfo("America/Los_Angeles")).date()
    except (ValueError, TypeError):
        pass
    floor = season_floor("AHL", ref)
    selected = []
    for row in rows or []:
        if str(row.get("league") or "").upper() != "AHL":
            continue
        try:
            day = date.fromisoformat(row.get("game_date"))
        except (TypeError, ValueError):
            return []
        if day >= ref or (not historical and day < floor):
            continue
        if not _ahl_identity(row):
            return []
        selected.append(row)
    selected = dedupe_ahl_hockeytech_rows(selected)
    identities = [_ahl_identity(row) for row in selected]
    if (len({x[0] for x in identities}) > 1
            or len({x[1] for x in identities}) != len(identities)
            or len({row["game_date"] for row in selected}) != len(selected)):
        return []
    return sorted(selected, key=lambda row: row["game_date"], reverse=True)[:limit]


def _nfl_td_identity(row):
    """Provider-native identity only; do not join ESPN and nflverse by name."""
    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    source = row.get("source")
    gid = str(row.get("game_id") or "")
    day = str(row.get("game_date") or "")
    if not gid or (row.get("source_game_id") and str(row["source_game_id"]) != gid):
        return None
    if source in {"nflreadpy", "nflreadpy_backfill"}:
        match = re.fullmatch(r"[0-9]{4}_[0-9]{2}_([A-Z]+)_([A-Z]+)", gid)
        pid = str(raw.get("player_id") or "")
        if not match or not re.fullmatch(r"[0-9]{2}-[0-9]+", pid):
            return None
        # nflverse weekly rows have native fixture IDs; the historical 365-day
        # producer validated the original schedule before writing its native ID.
        if (source == "nflreadpy" and not raw.get("game_id")) or (
                raw.get("game_id") and str(raw["game_id"]) != gid):
            return None
        if raw.get("season_type") and str(raw["season_type"]).upper() not in {"REG", "POST"}:
            return None
        if any(str(v) != gid[:4] for v in (row.get("season"), raw.get("season")) if v):
            return None
        teams = {str(x) for x in (row.get("team"), raw.get("team"), raw.get("recent_team")) if x}
        opponents = {str(x) for x in (row.get("opponent"), raw.get("opponent"), raw.get("opponent_team")) if x}
        if len(teams) != 1 or len(opponents) != 1 or teams | opponents != set(match.groups()) or teams & opponents:
            return None
        if any(str(raw[k])[:10] != day for k in ("game_date", "gameday") if raw.get(k)):
            return None
        if raw.get("normalized_name") and raw["normalized_name"] != row.get("normalized_name"):
            return None
        original_name = raw.get("player_display_name") or raw.get("player_name")
        if row.get("player_name") and original_name and str(original_name).strip().casefold() != str(row["player_name"]).strip().casefold():
            return None
        if row.get("player_id") and str(row["player_id"]) != pid:
            return None
        return ("nflverse", pid, gid, day, next(iter(teams)), next(iter(opponents)))
    if source == "espn_nfl_summary":
        # This collector records only a completed event, with the source's
        # exact game and athlete IDs and scheduled UTC time. No GSIS crosswalk.
        pid = str(raw.get("athlete_id") or "")
        team = str(row.get("team") or "")
        if not re.fullmatch(r"[1-9][0-9]*", gid) or not re.fullmatch(r"[1-9][0-9]*", pid) or not team:
            return None
        if raw.get("game_id") and str(raw["game_id"]) != gid:
            return None
        try:
            start = datetime.fromisoformat(str(raw.get("start_time_utc") or "").replace("Z", "+00:00"))
            if start.tzinfo is None or start.astimezone(ZoneInfo("America/New_York")).date().isoformat() != day:
                return None
        except (TypeError, ValueError):
            return None
        return ("espn", pid, gid, day, team, str(row.get("opponent") or ""))
    return None


def nfl_td_form_window(rows, reference, stat):
    """Return one slot per NFL fixture-day, preserving ambiguity, never backfill a missing stat."""
    from prop_hunter_td_parse import TD_STATS, row_value
    if stat not in TD_STATS:
        raise KeyError(stat)
    ref = reference_date(reference)
    # Native NFL gamedays are US Eastern dates. Same-day results may belong
    # to the very fixture being priced, so only earlier local dates count.
    try:
        start = reference if isinstance(reference, datetime) else datetime.fromisoformat(str(reference).replace("Z", "+00:00"))
        if start.tzinfo is not None:
            ref = start.astimezone(ZoneInfo("America/New_York")).date()
    except (TypeError, ValueError):
        pass
    floor = season_floor("NFL", ref)
    prev = season_floor("NFL", floor - timedelta(days=200))
    by_day = defaultdict(list)
    games = defaultdict(set)
    malformed_athletes = set()
    for row in rows or []:
        if str(row.get("league") or "").upper() != "NFL":
            continue
        try:
            day = date.fromisoformat(str(row.get("game_date") or ""))
        except (ValueError, TypeError):
            # A malformed date on the same proven native athlete may conceal
            # a newer appearance. Do not silently substitute an older game.
            raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
            source = row.get("source")
            if source in {"nflreadpy", "nflreadpy_backfill"}:
                pid = str(raw.get("player_id") or "")
                if re.fullmatch(r"[0-9]{2}-[0-9]+", pid):
                    malformed_athletes.add(("nflverse", pid))
            elif source == "espn_nfl_summary":
                pid = str(raw.get("athlete_id") or "")
                if re.fullmatch(r"[1-9][0-9]*", pid):
                    malformed_athletes.add(("espn", pid))
            continue
        # Previous-season supplements obey the existing regular-season floor.
        if not (date(prev.year, 9, 1) <= day < ref):
            continue
        ident = _nfl_td_identity(row)
        by_day[day].append((row, ident))
        if ident:
            games[ident[:3]].add(day)

    def unknown(day):
        # A slot is deliberately retained: a conflict or unproven appearance
        # cannot be replaced with the sixteenth game.
        return ({"league": "NFL", "game_date": day.isoformat()}, None)

    def resolve(day):
        batch = by_day[day]
        identities = [ident for _, ident in batch]
        if (not all(identities) or len(set(identities)) != 1
                or len(games[identities[0][:3]]) != 1):
            return unknown(day)
        values = [row_value(row, stat) for row, _ in batch]
        if any(value is None for value in values) or len(set(values)) != 1:
            return unknown(day)
        return batch[0]

    current = [resolve(day) for day in sorted((d for d in by_day if floor <= d), reverse=True)][:15]
    previous = []
    if 3 <= len(current) < 15:
        previous = [resolve(day) for day in sorted((d for d in by_day if d < floor), reverse=True)][:15-len(current)]
    combined = current + previous
    # Different provider namespaces or native athlete IDs cannot be combined
    # without a verified crosswalk, even on different dates.
    athlete_ids = {ident[:2] for _, ident in combined if ident}
    if len(athlete_ids) > 1 or athlete_ids & malformed_athletes:
        combined = [unknown(date.fromisoformat(row["game_date"])) for row, _ in combined]
        current = combined[:len(current)]
        previous = combined[len(current):]
    proven_current = [row for row, ident in current if ident]
    proven_previous = [row for row, ident in previous if ident]
    return [row for row, _ in combined], proven_current, proven_previous
