"""Build a write-free NBA backfill plan from a complete, licensed BDL stats export.

The operator supplies a verified, one-to-one crosswalk; no name/date guessing.
No API credentials, network calls, database mutations or workflow hooks.
"""
import argparse
import json
from pathlib import Path
import re


def seconds(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,2}(:[0-5][0-9])?", value):
        return None
    parts = value.split(":")
    n = int(parts[0]) * 60 + (int(parts[1]) if len(parts) == 2 else 0)
    return n if 0 < n <= 5400 else None


def valid_id(value):
    return type(value) is int and value > 0


def build_plan(targets, pages, occupied=(), *, season_type="regular"):
    """Crosswalk entries carry canonical keys, BDL ids, side, date and NBA season."""
    if season_type != "regular":
        raise ValueError("regular-season export required")
    if not pages or any(not isinstance(p.get("data"), list) or not isinstance(p.get("meta"), dict)
                        for p in pages):
        raise ValueError("invalid stats export")
    # Every page after the first must state the cursor actually used to request it.
    seen = set()
    for i, page in enumerate(pages):
        request_cursor = page.get("request_cursor")
        expected = pages[i-1]["meta"].get("next_cursor") if i else None
        if (request_cursor != expected or (i and request_cursor is None)
                or (request_cursor is not None and request_cursor in seen)):
            raise ValueError("discontinuous pagination")
        seen.add(request_cursor)
    if pages[-1]["meta"].get("next_cursor") is not None:
        raise ValueError("incomplete stats export")
    keyed = {}
    for page in pages:
        for r in page["data"]:
            g, p = r.get("game") or {}, r.get("player") or {}
            key = (g.get("id"), p.get("id"))
            if all(valid_id(k) for k in key):
                keyed.setdefault(key, []).append(r)
    mapped_games, mapped_players = {}, {}
    reverse_games, reverse_players = {}, {}
    seen_targets = set()
    occupied = set(map(tuple, occupied))
    proposals, skipped = [], []
    for t in targets:
        gid, pid = t["bdl_game_id"], t["bdl_player_id"]
        cg, cp = t["game_key"], t["player_key"]
        key = (cg, cp)
        if (not all(valid_id(x) for x in (gid, pid, t["bdl_team_id"], t["bdl_opponent_id"]))
                or not cg or not cp or t["bdl_team_id"] == t["bdl_opponent_id"] or key in seen_targets):
            raise ValueError("invalid or duplicate crosswalk entry")
        seen_targets.add(key)
        for table, origin, canonical in ((mapped_games,gid,cg),(mapped_players,pid,cp),
                                         (reverse_games,cg,gid),(reverse_players,cp,pid)):
            if table.setdefault(origin, canonical) != canonical:
                raise ValueError("ambiguous crosswalk")
        rows = keyed.get((gid,pid), [])
        reason = "already_present" if key in occupied else None
        if reason is None and len(rows) != 1:
            reason = "no_stats" if not rows else "ambiguous_stats"
        if reason is None:
            r = rows[0]
            g = r["game"]
            side_ids = {g.get("home_team_id"), g.get("visitor_team_id")}
            if (g.get("status_state") != "final" or g.get("postponed") is not False
                    or g.get("season") != t["season"]
                    or g.get("date") != t["game_date"] or g.get("postseason") is not False
                    or side_ids != {t["bdl_team_id"], t["bdl_opponent_id"]}
                    or (r.get("team") or {}).get("id") != t["bdl_team_id"]):
                reason = "unverified_game_or_team"
            else:
                played_seconds = seconds(r.get("min"))
                pts, fga, fgm = r.get("pts"), r.get("fga"), r.get("fgm")
                if (played_seconds is None or any(type(x) is not int or not 0 <= x <= 150
                                                  for x in (pts,fga,fgm)) or fgm > fga):
                    reason = "invalid_played_stats"
                else:
                    proposals.append(dict(game_key=cg, player_key=cp, source="balldontlie_nba_stats",
                                          bdl_game_id=gid, bdl_player_id=pid, game_date=t["game_date"],
                                          team_id=t["bdl_team_id"], opponent_id=t["bdl_opponent_id"],
                                          points=pts, fga=fga, minutes_seconds=played_seconds,
                                          minutes_precision="seconds" if ":" in r["min"] else "whole_minutes"))
        if reason:
            skipped.append(dict(game_key=cg, player_key=cp, reason=reason))
    return dict(write_enabled=False, coverage=len(proposals), proposals=proposals, skipped=skipped)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    args = parser.parse_args()
    packet = json.loads(args.input.read_text(encoding="utf-8"))
    print(json.dumps(build_plan(**packet), indent=2))
