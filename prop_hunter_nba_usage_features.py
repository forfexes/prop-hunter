"""Read verified NBA USG% form from Supabase, keyed ONLY by canonical NBA ID.

Optional feature enrichment. Missing data and incomplete windows stay None.
No name-based join, no season-to-game substitution.
"""
import math
import unicodedata
from datetime import date, timedelta

from prop_hunter_nba_usage_mirror_probe import SOURCE as MIRROR_SOURCE, MIRROR_MAX_AGE_DAYS

OFFICIAL_SOURCE = "nba_official_boxscore_usage_v3"
WINDOWS = (5, 10, 15)


def player_key(name):
    if not isinstance(name, str):
        return ""
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


def unique_nba_player_ids(players):
    """Map exact full names only when the NBA roster lists a single ID."""
    by_name = {}
    for row in players:
        name, player_id = player_key(row.get("full_name")), row.get("id")
        if name and type(player_id) is int and player_id > 0:
            by_name.setdefault(name, set()).add(player_id)
    return {name: next(iter(ids)) for name, ids in by_name.items() if len(ids) == 1}


def attach_nba_usage_form(feature, nba_player_id, usage_by_id, *, source=OFFICIAL_SOURCE):
    enriched = dict(feature)
    if nba_player_id is None:
        return enriched
    try:
        key = int(nba_player_id)
    except (TypeError, ValueError):
        return enriched
    row = usage_by_id.get(key)
    if not row:
        return enriched
    for n in WINDOWS:
        count = row.get(f"l{n}_observed")
        value = row.get(f"usage_l{n}")
        try:
            count = int(count)
            value = float(value)
        except (TypeError, ValueError):
            continue
        if count == n and math.isfinite(value) and 0 <= value <= 100:
            if source == MIRROR_SOURCE and enriched.get(f"nba_usage_l{n}_source") == OFFICIAL_SOURCE:
                continue
            enriched[f"nba_usage_l{n}"] = value
            enriched[f"nba_usage_l{n}_source"] = source
    return enriched


def load_nba_usage_form(client, page_size=1000, *, mirror=False):
    """Optional read-only projection, with pagination and canonical IDs."""
    if client is None:
        return {}
    output = {}
    last_id = 0
    while True:
        table = "prop_hunter_nba_mirror_usage_form" if mirror else "prop_hunter_nba_usage_form"
        response = (client.table(table)
                    .select("*").gt("nba_player_id", last_id)
                    .order("nba_player_id").limit(page_size).execute())
        rows = response.data or []
        if not rows:
            break
        for row in rows:
            key = int(row["nba_player_id"])
            if key <= last_id:
                raise ValueError("NBA usage form pagination did not advance")
            output[key] = row
        last_id = max(output)
        if len(rows) < page_size:
            break
    return output


def _mirror_day(row):
    try:
        return date.fromisoformat(row.get("latest_game_date"))
    except (AttributeError, TypeError, ValueError):
        return None


def current_mirror_usage(mirror, *, today):
    """One source-wide check of already-loaded form; no extra IO.

    Freshness requires a valid canonical row with a complete measured window.
    Future/invalid dates or invalid IDs/counts/rates cannot revive stale data.
    """
    valid = {}
    source_fresh = False
    for player_id, row in mirror.items():
        if type(player_id) is not int or player_id <= 0 or not isinstance(row, dict):
            continue
        if type(row.get("nba_player_id")) is not int or row["nba_player_id"] != player_id:
            continue
        day = _mirror_day(row)
        if not day or not today - timedelta(days=14) <= day <= today:
            continue
        clean = {"nba_player_id": player_id, "latest_game_date": day.isoformat()}
        for n in WINDOWS:
            count, value = row.get(f"l{n}_observed"), row.get(f"usage_l{n}")
            if type(count) is not int or count != n or isinstance(value, bool):
                continue
            try:
                value = float(value)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(value) and 0 <= value <= 100:
                clean[f"l{n}_observed"] = n
                clean[f"usage_l{n}"] = value
        if len(clean) > 2:
            valid[player_id] = clean
            if day >= today - timedelta(days=MIRROR_MAX_AGE_DAYS):
                source_fresh = True
    return valid if source_fresh else {}


def enrich_nba_usage(feature, player_id, official, mirror, *, today):
    """Enrich using a mirror projection prevalidated by current_mirror_usage."""
    # Rebuild mirror-only feature fields from validated current evidence; do not
    # change any official-source or unrelated features when mirror is stale.
    feature = dict(feature)
    for n in WINDOWS:
        prefix = f"nba_usage_l{n}"
        if feature.get(f"{prefix}_source") == MIRROR_SOURCE:
            feature.pop(prefix, None)
            feature.pop(f"{prefix}_source", None)
    row = mirror.get(player_id, {})
    day = _mirror_day(row)
    if day and today - timedelta(days=14) <= day < today:
        feature = attach_nba_usage_form(feature, player_id, mirror, source=MIRROR_SOURCE)
    return attach_nba_usage_form(feature, player_id, official)


def nba_usage_card_label(features):
    fields = []
    for n in WINDOWS:
        prefix = f"nba_usage_l{n}"
        if features.get(f"{prefix}_source") not in (OFFICIAL_SOURCE, MIRROR_SOURCE):
            continue
        value = features.get(prefix)
        if type(value) in (int, float) and math.isfinite(value) and 0 <= value <= 100:
            fields.append(f"L{n} {value:.1f}%")
    return "USG%  " + " · ".join(fields) if fields else ""
