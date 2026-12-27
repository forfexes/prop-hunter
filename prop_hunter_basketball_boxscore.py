"""Observed ESPN basketball stats and the North-American official gameday."""
from datetime import date, datetime
from zoneinfo import ZoneInfo


BINARY_FIELDS = ("points", "rebounds", "assists", "steals", "blocks")


def measured_count(value):
    """A measured basketball category is a finite non-negative integer, never bool."""
    import math
    import re
    from numbers import Real
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        if not re.fullmatch(r"[0-9]+(?:\.0+)?", value.strip()):
            return None
    elif not isinstance(value, Real):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 and number.is_integer() else None


def measured_threshold(row, stat, *, check_stored=False):
    """True with sufficient measured hits; False only with all five observed."""
    if stat not in ("double_double", "triple_double"):
        raise ValueError("Unsupported basketball threshold")
    vals = [measured_count(row.get(key)) for key in BINARY_FIELDS]
    needed = 2 if stat == "double_double" else 3
    verdict = (True if sum(v is not None and v >= 10 for v in vals) >= needed
               else False if all(v is not None for v in vals) else None)
    if check_stored and row.get(stat) is not None:
        stored = row[stat]
        flag = int(stored) if type(stored) is bool else measured_count(stored)
        if flag not in (0, 1) or verdict is None or bool(flag) != verdict:
            return None
    return verdict


def played_threshold(row, stat):
    """A cached box cannot support pregame form without participation evidence."""
    import math
    from numbers import Real
    minutes = row.get("minutes")
    if isinstance(minutes, bool) or not isinstance(minutes, (Real, str)):
        return None
    try:
        minutes = float(minutes)
    except (TypeError, ValueError, OverflowError):
        return None
    raw = row.get("raw")
    if (not math.isfinite(minutes) or minutes <= 0
            or row.get("didNotPlay") is True
            or (isinstance(raw, dict) and raw.get("didNotPlay") is True)):
        return None
    # Where an original box is retained, normalized counts must agree with it.
    # Old provider rows without a retained stat map keep the strict normalized
    # category checks, but a retained missing/invalid cell is never rescued.
    source = row.get("source")
    source_box = None
    if isinstance(raw, dict):
        if source == "nba_api":
            source_box = raw
        elif str(source or "").startswith("espn") and "stat_map" in raw:
            source_box = raw["stat_map"] if isinstance(raw["stat_map"], dict) else {}
    if source_box is not None:
        row = dict(row)
        for field, key in zip(BINARY_FIELDS, ("PTS", "REB", "AST", "STL", "BLK")):
            original = measured_count(source_box.get(key))
            normalized = measured_count(row.get(field))
            row[field] = original if original is not None and original == normalized else None
    return measured_threshold(row, stat, check_stored=True)


def official_gameday(value):
    text = str(value or '').strip()
    if not text:
        return None
    if len(text) == 10:
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return None
    try:
        start = datetime.fromisoformat(text.replace('Z', '+00:00'))
        if start.tzinfo is None:
            return None
        return start.astimezone(ZoneInfo('America/New_York')).date().isoformat()
    except ValueError:
        return None


def observed_stats(group, athlete):
    if athlete.get('didNotPlay') is True or not athlete.get('stats'):
        return None
    aliases = {'MINUTES': 'MIN', 'POINTS': 'PTS', 'REBOUNDS': 'REB', 'ASSISTS': 'AST',
               'STEALS': 'STL', 'BLOCKS': 'BLK', 'TURNOVERS': 'TO',
               'THREEPOINTFIELDGOALSMADE-THREEPOINTFIELDGOALSATTEMPTED': '3PT'}
    labels = group.get('labels') or group.get('keys') or []
    sm = {aliases.get(str(label).upper(), str(label).upper()): value
          for label, value in zip(labels, athlete['stats'])}
    def number(key):
        value = sm.get(key)
        if value in (None, '', '--'):
            return None
        try:
            return float(value)
        except (ValueError, TypeError):
            return None
    pts, reb, ast = (measured_count(sm.get(key)) for key in ('PTS', 'REB', 'AST'))
    if all(value is None for value in (pts, reb, ast)):
        return None
    stl, blk = measured_count(sm.get('STL')), measured_count(sm.get('BLK'))
    counts = dict(zip(BINARY_FIELDS, (pts, reb, ast, stl, blk)))
    return {'stat_map': sm, 'points': pts, 'rebounds': reb, 'assists': ast,
            'minutes': number('MIN'), 'steals': stl, 'blocks': blk,
            'turnovers': number('TO') if 'TO' in sm else number('TOV'),
            'pra': sum((pts, reb, ast)) if None not in (pts, reb, ast) else None,
            'ra': reb + ast if None not in (reb, ast) else None,
            'double_double': measured_threshold(counts, 'double_double'),
            'triple_double': measured_threshold(counts, 'triple_double')}


def unobserved_log(row):
    raw = row.get('raw') if isinstance(row.get('raw'), dict) else {}
    return (str(row.get('source') or '').startswith('espn')
            and 'stat_map' in raw and not raw['stat_map'])


def wnba_measured_participation(row):
    """A WNBA gamelog contributes evidence only after measured positive minutes.

    Unknown/zero is not proof of DNP. If an original ESPN stat_map is retained,
    require the normalized minute cell to agree with its actual observation.
    This does not establish source licensing or substitute for fixture identity.
    """
    import math
    import re
    from numbers import Real

    def minute(value):
        if isinstance(value, bool):
            return None
        if isinstance(value, str):
            if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value.strip()):
                return None
        elif not isinstance(value, Real):
            return None
        try:
            n = float(value)
        except (TypeError, ValueError, OverflowError):
            return None
        return n if math.isfinite(n) and n > 0 else None

    raw = row.get("raw") if isinstance(row.get("raw"), dict) else {}
    for record in (row, raw):
        if (record.get("didNotPlay") is True or record.get("did_not_play") is True
                or record.get("played") is False or record.get("participated") is False):
            return False
    normalized = minute(row.get("minutes"))
    if normalized is None:
        return False
    # ESPN's two WNBA collectors preserve the original canonical MIN cell.
    if str(row.get("source") or "").startswith("espn"):
        sm = raw.get("stat_map")
        if not isinstance(sm, dict) or minute(sm.get("MIN")) != normalized:
            return False
    return True

def espn_verified_opponent(competition, boxes, own_box, own_role, normalize):
    """Optional team field only: bind both official team records and box roles.

    Do not weaken the collectors' participation or fixture checks. Missing,
    contradictory or ambiguous metadata leaves the optional opponent unset.
    """
    import re

    def native(value):
        return str(value) if type(value) in (str, int) and re.fullmatch(r"[1-9][0-9]*", str(value)) else None

    def aliases(team):
        keys = ("displayName", "shortDisplayName", "name", "abbreviation")
        if any(team.get(k) is not None and not isinstance(team[k], str) for k in keys):
            return None
        names = {normalize(team[k]) for k in keys if isinstance(team.get(k), str) and team[k].strip()}
        return names if names and not names.intersection({"", "none", "null", "unknown", "na", "home", "away"}) else None

    if not isinstance(competition, dict) or own_role not in ("home", "away"):
        return None
    competitors = competition.get("competitors")
    if not isinstance(competitors, list) or len(competitors) != 2 or not isinstance(boxes, list) or len(boxes) != 2:
        return None
    identity = {}
    for competitor in competitors:
        if not isinstance(competitor, dict):
            return None
        team, role = competitor.get("team"), competitor.get("homeAway")
        if not isinstance(team, dict) or role not in ("home", "away") or role in identity:
            return None
        name, team_id = team.get("displayName"), native(team.get("id"))
        names = aliases(team)
        if (not team_id or not isinstance(name, str) or not name.strip()
                or not normalize(name) or not names
                or (competitor.get("id") is not None and native(competitor["id"]) != team_id)
                or (team.get("homeAway") is not None and team["homeAway"] != role)):
            return None
        identity[role] = (team_id, name.strip(), names)
    if set(identity) != {"home", "away"}:
        return None
    if identity["home"][0] == identity["away"][0] or identity["home"][2] & identity["away"][2]:
        return None
    roles = {}
    for box in boxes:
        if not isinstance(box, dict) or not isinstance(box.get("team"), dict):
            return None
        team = box["team"]
        team_id = native(team.get("id"))
        matches = [role for role, ent in identity.items() if team_id and ent[0] == team_id]
        if len(matches) != 1 or matches[0] in roles:
            return None
        role = matches[0]
        names = aliases(team)
        display = team.get("displayName") or team.get("abbreviation")
        if (not isinstance(display, str) or not display.strip() or normalize(display) not in identity[role][2]
                or not names or not names <= identity[role][2]
                or any(obj.get("homeAway") is not None and obj["homeAway"] != role for obj in (box, team))):
            return None
        roles[role] = box
    if set(roles) != {"home", "away"} or roles.get(own_role) is not own_box:
        return None
    opposite = "away" if own_role == "home" else "home"
    return identity[opposite][1]
