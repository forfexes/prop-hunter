"""Forward-only shadow context from a frozen Puck Nightly analytics export.

Puck Nightly original derived metrics, CC BY 4.0:
https://pucknightly.com/data-license. No official box-score metrics, odds,
historical backtest/settlement or production I/O. Missing final times are never
inferred: the publisher's completed-game export proves only that the game
was known complete at publication. Trust independent snapshot/identity/roster
receipts supplied by the caller; this module does not authenticate issuers.
"""
import hashlib
import re
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal

from prop_hunter_puck_nightly_audit import (SOURCE, SKATER, GOALIE, audit_export,
                                          rows, utc, decimal, fixture)

METRICS = {
    "skater": ("ixg","ixg_5v5","ixg_power_play","high_danger_ixg",
               "on_ice_xgf_5v5","on_ice_xga_5v5","on_ice_xg_share_5v5"),
    "goalie": ("xga","gsax","xga_5v5","gsax_5v5","high_danger_xga","high_danger_gsax"),
}

def git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()

def identity(row):
    """Exact source-native player/game/side/date receipt, never name based."""
    return tuple(row[k] for k in ("game_id","player_id","date","team","opponent"))

def _derive_context(skater_rows, goalie_rows, memberships):
    cohorts = defaultdict(list)
    for role, group in (("skater",skater_rows),("goalie",goalie_rows)):
        for row in group:
            cohorts[(role,row["player_id"])].append(row)
    result = {}
    # The full export has already passed the source structural audit. Never
    # drop unknown latest rows to substitute older verified observations.
    for (role,pid), group in cohorts.items():
        ordered = sorted(group,key=lambda row:utc(row["start_utc"]),reverse=True)[:15]
        if (len(ordered) != 15 or len({row["game_id"] for row in ordered}) != 15
                or len({row["start_utc"] for row in ordered}) != 15
                or any(identity(row) not in memberships for row in ordered)):
            continue
        values = {}
        for stat in METRICS[role]:
            if all(row[stat] != "" for row in ordered):
                measured = [decimal(row[stat],signed=stat.startswith("gsax")) for row in ordered]
                values[stat] = float(sum(measured)/Decimal(15))
        if values:
            result[(role,pid)] = {
                "values_l15":values,
                "window":tuple(identity(row) for row in ordered),
                "window_games":15,
                "latest_start_utc":ordered[0]["start_utc"],
            }
    return result

def snapshot_context(exports, *, snapshot_commit, pinned_git_blobs,
                     published_at, model_version, verified_memberships):
    """Produce frozen as-of context, NOT a current or historical recommendation.

    snapshot_commit, publication time and Git tree blob hashes must be obtained
    independently from an immutable publisher commit. verified_memberships must
    be a complete, independently proven set of exact native participant receipts
    for the desired athlete windows, not copied from this export.
    """
    if not isinstance(snapshot_commit,str) or not re.fullmatch("[0-9a-f]{40}",snapshot_commit):
        raise ValueError("immutable publisher commit required")
    if {name:git_blob(blob) for name,blob in exports.items()} != pinned_git_blobs:
        raise ValueError("publisher blob mismatch")
    audit_export(exports,snapshot_at=published_at,model_version=model_version)
    features = _derive_context(rows(exports["skater-game-xg"],SKATER),
                               rows(exports["goalie-game-gsax"],GOALIE),
                               set(verified_memberships))
    return {"snapshot_commit":snapshot_commit,"published_at":published_at,
            "model_version":model_version,"source":SOURCE,"features":features,
            "purpose":"frozen_as_of_shadow_context","settlement_eligible":0}

def _admit_forward_context(context, *, decision_at, target_fixture, target_roster,
                  verified_latest_windows, freshness_limit_hours):
    """Accept shadow context only for a future target with current independent proof.

    target_fixture: exact native game_id/game_type/date/start_utc/home/away. target_roster:
    independently certified complete roster snapshot {game_id,observed_at,
    complete,members:[{player_id,team,role},...]}. verified_latest_windows:
    {observed_at,complete,windows:{(role,player_id): ordered receipt tuples}}.
    Latest-window receipts must be independently certified complete through the
    decision cutoff, not reconstructed from the frozen source itself.
    """
    decision = utc(decision_at)
    start, _ = fixture({**target_fixture,"end_utc":""})
    published = utc(context["published_at"])
    if (context.get("purpose") != "frozen_as_of_shadow_context"
            or type(freshness_limit_hours) not in (int,float)
            or not 0 < freshness_limit_hours <= 24*14
            or not published <= decision < start
            or start - published > timedelta(hours=freshness_limit_hours)):
        return {}
    if (target_roster.get("complete") is not True or verified_latest_windows.get("complete") is not True
            or target_roster.get("game_id") != target_fixture["game_id"]
            or not published <= utc(target_roster["observed_at"]) <= decision
            or utc(verified_latest_windows["observed_at"]) != decision):
        return {}
    home, away = target_fixture.get("home"),target_fixture.get("away")
    if home == away or any(not isinstance(team,str) or not re.fullmatch("[A-Z]{2,4}",team)
                           for team in (home,away)):
        return {}
    roster = {}
    for member in target_roster["members"]:
        pid,role,team = (member.get(k) for k in ("player_id","role","team"))
        if (not isinstance(pid,str) or not re.fullmatch("[1-9][0-9]{6}",pid)
                or role not in METRICS or team not in (home,away) or pid in roster):
            return {}
        roster[pid] = (role,team)
    # Conservative standard active game roster; other compositions require
    # a separately reviewed evidence path, not a relaxed completeness flag.
    for team in (home,away):
        if sum(role == "skater" and side == team for role,side in roster.values()) != 18:
            return {}
        if sum(role == "goalie" and side == team for role,side in roster.values()) != 2:
            return {}
    admitted = {}
    windows = verified_latest_windows["windows"]
    for pid,(role,team) in roster.items():
        key = role,pid
        record = context["features"].get(key)
        verified = windows.get(key)
        if (not record or not isinstance(verified,(list,tuple))
                or tuple(map(tuple,verified)) != record["window"]
                or utc(record["latest_start_utc"]) >= decision
                or target_fixture["game_id"] in {row[0] for row in record["window"]}):
            continue
        admitted[key] = {"values_l15":record["values_l15"],"window_games":15,
                         "source":context["source"],"snapshot_commit":context["snapshot_commit"],
                         "published_at":context["published_at"],"model_version":context["model_version"],
                         "target_game_id":target_fixture["game_id"],"target_team":team,
                         "purpose":"forward_shadow_only","settlement_eligible":0}
    return admitted

def admit_forward(exports, *, snapshot_commit, pinned_git_blobs, published_at,
                  model_version, verified_memberships, decision_at, target_fixture,
                  target_roster, verified_latest_windows, freshness_limit_hours):
    """Revalidate frozen bytes and identities before any forward shadow admission."""
    context = snapshot_context(exports,snapshot_commit=snapshot_commit,
        pinned_git_blobs=pinned_git_blobs,published_at=published_at,model_version=model_version,
        verified_memberships=verified_memberships)
    return _admit_forward_context(context,decision_at=decision_at,target_fixture=target_fixture,
        target_roster=target_roster,verified_latest_windows=verified_latest_windows,
        freshness_limit_hours=freshness_limit_hours)
