"""Validate a DunkAPI get_game response against an independently verified fixture.
Offline; never submits API requests or writes to Supabase.
"""
from prop_hunter_nba_bdl_game_ids import utc
from math import isfinite


def exact_game(packet, fixture):
    game = packet.get("game") or {}
    h, a = game.get("home") or {}, game.get("away") or {}
    tip = utc(fixture.get("tipoff"))
    return bool(tip and fixture.get("game_id") and game.get("game_id") == fixture["game_id"]
                and game.get("season_type") == "regular" and game.get("status") == "final"
                and utc(game.get("starts_at")) == tip
                and h.get("team_id") == fixture["home_id"]
                and a.get("team_id") == fixture["away_id"]
                and fixture["home_id"] != fixture["away_id"])


def preview(packet, fixture, target_players, present=()):
    already = set(present)
    proposals, skipped = [], {}
    targets = dict(target_players)
    valid = exact_game(packet, fixture)
    for player_id, team_id in targets.items():
        if not valid:
            skipped[player_id] = "unverified_final_fixture"
            continue
        key = (fixture["game_id"], player_id)
        if key in already:
            skipped[player_id] = "already_present"
            continue
        candidates = [r for r in packet.get("players", []) if r.get("player_id") == player_id]
        if len(candidates) != 1:
            skipped[player_id] = "ambiguous_player" if candidates else "missing_player"
            continue
        row = candidates[0]
        if (team_id not in (fixture["home_id"], fixture["away_id"])
                or row.get("team_id") != team_id or row.get("did_not_play") is not False):
            skipped[player_id] = "unverified_participation_or_team"
            continue
        m, pts, fga, fgm = (row.get(k) for k in ("minutes","pts","fga","fgm"))
        if (type(m) not in (float,int) or not 0 < m <= 90 or not isfinite(m)
                or any(type(x) is not int or not 0 <= x <= 150 for x in (pts,fga,fgm))
                or fgm > fga):
            skipped[player_id] = "invalid_boxscore"
            continue
        opponent = fixture["away_id"] if team_id == fixture["home_id"] else fixture["home_id"]
        proposals.append(dict(source="dunkapi_get_game",game_id=key[0],player_id=key[1],
                              team_id=team_id,opponent_id=opponent,minutes=m,points=pts,fga=fga))
    return dict(write_enabled=False, proposals=proposals, skipped=skipped)
