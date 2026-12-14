"""Big Balls NBA provider Usage fallback; read-only import planning.

Call with a verified NBA-to-provider ID manifest from persisted appearances.
Primary records retain precedence. Outputs are proposals, not official Usage.
"""
import argparse
import json
import math
import os
import re
from datetime import date
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import UUID

SOURCE = "bigballsdata"
BASE = "https://api.bigballsdata.com"


def _uuid(value):
    if not isinstance(value, str):
        raise ValueError("Expected an exact provider UUID")
    return str(UUID(value))


def _date(value):
    if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
        raise ValueError("Expected ISO game date")
    return value


def _official_ids(player, game):
    if type(player) is not int or player <= 0 or not isinstance(game, str) or not re.fullmatch(r"[0-9]{10}", game):
        raise ValueError("Invalid official NBA player/game identity")
    return player, game


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def fetch_advanced(player_uuid, season, *, api_key, opener=None):
    player_uuid = _uuid(player_uuid)
    if type(season) is not int or not 1946 <= season <= 2100 or not api_key:
        raise ValueError("A valid season and Big Balls API key are required")
    query = urlencode({"season": season, "period": 0, "limit": 15})
    request = Request(
        f"{BASE}/v1/nba/players/{player_uuid}/advanced-game-stats?{query}",
        headers={"Authorization": f"Bearer {api_key}", "Accept": "application/json"},
    )
    opener = opener if opener is not None else build_opener(_NoRedirect)
    with opener.open(request, timeout=15) as response:
        raw = response.read(4_000_001)
    if len(raw) > 4_000_000:
        raise ValueError("Provider response exceeds size limit")
    return json.loads(raw)


def _normalize(response, player_uuid, season):
    rows = response.get("data") if isinstance(response, dict) else None
    if not isinstance(rows, list):
        raise ValueError("Missing provider data array")
    by_game = {}
    for row in rows:
        if not isinstance(row, dict) or type(row.get("period")) is not int or row["period"] != 0:
            raise ValueError("Usage requires full-game provider rows")
        if _uuid(row.get("player_id")) != player_uuid or str(row.get("season")) != str(season):
            raise ValueError("Provider player or season mismatch")
        match = _uuid(row.get("match_id"))
        team = _uuid(row.get("team_id"))
        day = _date(row.get("game_date"))
        if match in by_game:
            raise ValueError("Duplicate provider match, even with identical stats")
        stats = row.get("stats")
        value = stats.get("usage_percentage") if isinstance(stats, dict) else None
        # The validated API supplies a fraction, not an already-scaled percentage.
        # Estimated-only rows are not substitutes for the provider Usage field.
        if value is None:
            by_game[match] = (day, team, None)
        elif type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ValueError("Provider Usage fraction out of range")
        else:
            by_game[match] = (day, team, round(100 * value, 8))
    return by_game


def plan_usage(manifest, *, fetch):
    """Build a gap-only plan for one player; fetch(player_uuid, season) is read-only.

    The manifest comes from the authoritative appearance inventory, not the
    provider stats payload alone. Include played_seconds and a verified exact
    player/game/team crosswalk for each completed appearance.
    """
    if manifest.get("league") != "NBA":
        raise ValueError("Only the verified NBA endpoint is supported")
    player = manifest.get("nba_player_id")
    provider_player = _uuid(manifest.get("provider_player_id"))
    data = manifest.get("appearances")
    if not isinstance(data, list):
        raise ValueError("Missing verified appearance inventory")
    observed = []
    seen = set()
    seen_provider = set()
    for appearance in data:
        if appearance.get("final") is not True:
            continue
        seconds = appearance.get("played_seconds")
        if type(seconds) is not int or seconds <= 0:
            continue
        _, game = _official_ids(player, appearance.get("nba_game_id"))
        day = _date(appearance.get("game_date"))
        match = _uuid(appearance.get("provider_match_id"))
        team = _uuid(appearance.get("provider_team_id"))
        season = appearance.get("provider_season")
        if type(season) is not int or not 1946 <= season <= 2100:
            raise ValueError("Invalid provider season")
        if game in seen or match in seen_provider:
            raise ValueError("Duplicate in verified appearance inventory")
        seen.add(game)
        seen_provider.add(match)
        usage = appearance.get("existing_usage_pct")
        if usage is not None and (type(usage) not in (int, float) or not math.isfinite(usage) or not 0 <= usage <= 100):
            raise ValueError("Invalid value in primary Usage inventory")
        observed.append((day, game, match, team, season, usage))

    latest = sorted(observed, reverse=True)[:15]
    # No API calls for seasons where current inventory already covers the window.
    source = {
        season: _normalize(fetch(provider_player, season), provider_player, season)
        for season in sorted({r[4] for r in latest if r[5] is None})
    }
    proposal, unresolved = [], []
    for day, game, match, team, season, usage in latest:
        if usage is not None:
            continue
        observation = source[season].get(match)
        if observation is None or observation[:2] != (day, team) or observation[2] is None:
            unresolved.append(game)
            continue
        proposal.append({
            "nba_player_id": player, "nba_game_id": game, "game_date": day,
            "provider_player_id": provider_player, "provider_match_id": match,
            "provider_team_id": team, "usage_pct": observation[2],
            "source": SOURCE, "method": "provider",
        })
    return {
        "appearance_count": len(latest),
        "verified_before_import": sum(r[5] is not None for r in latest),
        "l15_complete_after_proposed_import": len(latest) == 15 and not unresolved,
        "unresolved_game_ids": unresolved, "proposals": proposal,
    }


def main():
    parser = argparse.ArgumentParser(description="Plan NBA Usage gap fills; no writes")
    parser.add_argument("manifest", type=argparse.FileType("r"))
    args = parser.parse_args()
    try:
        manifest = json.load(args.manifest)
        api_key = os.getenv("BIGBALLS_API_KEY", "").strip()
        report = plan_usage(manifest, fetch=lambda player, season: fetch_advanced(player, season, api_key=api_key))
    except (OSError, TypeError, ValueError, KeyError) as error:
        # Provider failures may include response metadata; report only class.
        parser.exit(1, f"Read-only Usage planning failed: {type(error).__name__}\n")
    print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
