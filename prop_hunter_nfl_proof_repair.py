"""Offline planner for a proof-only repair of stored nflverse game logs.

The collector writes insert-only, so rows stored before the fixture proof existed
keep a raw payload without it. This module only PLANS an additive raw patch from
freshly collected rows and fails closed: duplicates in either input, a differing
or extra value in either direction, an already present proof key, a missing native
athlete id, or a missing counter-observation block the row. Nothing here writes.
"""
import re
from collections import Counter

from prop_hunter_results_nfl import PROOF_KEYS, PROOF_VERSION

_SKIP_COLUMNS = {"raw", "id", "created_at", "updated_at"}
_GAME = re.compile(r"[0-9]{4}_[0-9]{2}_[A-Z]+_[A-Z]+")
_PLAYER = re.compile(r"[0-9]{2}-[0-9]{7}")


def _raw(row):
    return row.get("raw") if isinstance(row.get("raw"), dict) else {}


def _pair(row):
    return (row.get("game_id"), row.get("normalized_name"))


def _native(row):
    raw = _raw(row)
    return (row.get("source") == "nflreadpy" and str(row.get("league")).upper() == "NFL"
            and isinstance(row.get("game_id"), str) and _GAME.fullmatch(row["game_id"])
            and row.get("source_game_id") == row.get("game_id") and raw.get("game_id") == row.get("game_id")
            and isinstance(raw.get("player_id"), str) and _PLAYER.fullmatch(raw["player_id"])
            and isinstance(row.get("game_date"), str) and row.get("team") and row.get("normalized_name"))


def _differences(old, new, exact=False):
    old_raw, new_raw = _raw(old), _raw(new)
    bad = [c for c in set(old) | set(new) if c not in _SKIP_COLUMNS
           and (c not in old or c not in new or old[c] != new[c])
           and not (c not in new and old[c] is None) and not (c not in old and new[c] is None)]
    keys = (set(old_raw) | set(new_raw)) - set(PROOF_KEYS) - {"fixture_completed_schedule"}
    bad += [f"raw.{k}" for k in keys if k not in old_raw or k not in new_raw or old_raw[k] != new_raw[k]]
    old_fcs, new_fcs = old_raw.get("fixture_completed_schedule"), new_raw.get("fixture_completed_schedule")
    if not isinstance(old_fcs, dict) or not isinstance(new_fcs, dict):
        bad.append("raw.fixture_completed_schedule")
    else:
        rest_old = {k: v for k, v in old_fcs.items() if k != "start_time_utc"}
        rest_new = {k: v for k, v in new_fcs.items() if k != "start_time_utc"}
        if exact and old_fcs != new_fcs:
            bad.append("raw.fixture_completed_schedule")
        if (rest_old != rest_new or not new_fcs.get("start_time_utc")
                or old_fcs.get("start_time_utc") not in (None, new_fcs["start_time_utc"])):
            bad.append("raw.fixture_completed_schedule")
    return sorted(set(map(str, bad)))


def plan_proof_repairs(stored_rows, fresh_rows):
    stored_rows, fresh_rows = list(stored_rows), list(fresh_rows)
    stored_n = Counter(_pair(r) for r in stored_rows)
    fresh_n = Counter(_pair(r) for r in fresh_rows)
    fresh = {_pair(r): r for r in fresh_rows}
    plans, conflicts, missing, already = [], [], 0, 0
    for old in stored_rows:
        raw = _raw(old)
        if old.get("source") != "nflreadpy":
            continue
        pair = _pair(old)
        present = [k for k in PROOF_KEYS if k in raw]
        if stored_n[pair] > 1 or fresh_n[pair] > 1:
            conflicts.append({"key": pair, "fields": ["duplicate"]})
            continue
        new = fresh.get(pair)
        if new is None:
            if not present:
                missing += 1  # no fresh observation: not repairable without more data
            continue
        if not _native(old) or not _native(new):
            conflicts.append({"key": pair, "fields": ["not_native"]})
            continue
        if _raw(new).get("fixture_proof_version") != PROOF_VERSION or any(k not in _raw(new) for k in PROOF_KEYS):
            conflicts.append({"key": pair, "fields": ["fresh_without_proof"]})
            continue
        if raw.get("player_id") != _raw(new).get("player_id"):
            conflicts.append({"key": pair, "fields": ["athlete"]})
            continue
        if present:  # never overwrite; "already proven" needs identical athlete, proof and data
            if (len(present) == len(PROOF_KEYS) and all(raw[k] == _raw(new)[k] for k in PROOF_KEYS)
                    and not _differences(old, new, exact=True)):
                already += 1
            else:
                conflicts.append({"key": pair, "fields": ["existing_proof"]})
            continue
        bad = _differences(old, new)
        if bad:
            conflicts.append({"key": pair, "fields": bad})
            continue
        patch = {k: _raw(new)[k] for k in PROOF_KEYS}
        patch["fixture_completed_schedule"] = {**raw["fixture_completed_schedule"],
                                               "start_time_utc": _raw(new)["fixture_completed_schedule"]["start_time_utc"]}
        plans.append({"key": pair + (raw["player_id"],), "raw_patch": patch, "raw_after": {**raw, **patch}})
    return {"plans": plans, "conflicts": conflicts, "no_fresh_observation": missing, "already_proven": already}
