"""Read verified NBA USG% form from Supabase, keyed ONLY by canonical NBA ID.

Optional feature enrichment. Missing data and incomplete windows stay None.
No name-based join, no season-to-game substitution.
"""
import math
import unicodedata
from datetime import date, timedelta

from prop_hunter_nba_usage_mirror_probe import SOURCE as MIRROR_SOURCE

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


def enrich_nba_usage(feature, player_id, official, mirror, *, today):
    row = mirror.get(player_id, {})
    try:
        day = date.fromisoformat(row.get("latest_game_date"))
    except (TypeError, ValueError):
        day = None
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
