"""Read authorised fixture JSON from stdin and emit proposals only, never writes."""
import argparse
import json
import sys

from ph_strict_usage import usage_windows
from prop_hunter_basket_usage_sources import (
    balldontlie_usage, box_usage, espn_summary_usage, official_v3, unique,
)
from prop_hunter_nhl_stat_preview import preview as nhl_preview


METHOD = {
    "league_boxscore_usage_v3": "official",
    "balldontlie_game_advanced": "provider",
    "sportsdataverse_espn": "calculated",
    "espn": "calculated",
}


def run(payload, source, *, authorised=False):
    if authorised is not True:
        raise PermissionError("Verified reuse permission required")
    if source == "nhl_official":
        return {"patches": nhl_preview(payload, authorised=True)}
    method = METHOD[source]
    rows = []
    for item in payload["games"]:
        ctx = item["context"]
        if source == "league_boxscore_usage_v3":
            rows.extend(official_v3(item["payload"], **ctx))
        elif source == "espn":
            rows.extend(espn_summary_usage(item["payload"], **ctx))
        elif source == "sportsdataverse_espn":
            rows.append(box_usage(item["player"], item["team"], **ctx))
        elif source == "balldontlie_game_advanced":
            rows.append(balldontlie_usage(item["payload"], **ctx))
    rows = unique(rows)
    windows = []
    # Requests must use the same provider's canonical game, team and player IDs.
    for profile in payload.get("profiles", []):
        league, player = profile["league"], profile["player_id"]
        result = usage_windows(profile["appearances"], rows, league=league,
                               player_id=player, as_of=profile["as_of"], method=method)
        windows.append({"league": league, "player_id": player, **result})
    return {"source": source, "observations": rows, "windows": windows}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, choices=sorted([*METHOD, "nhl_official"]))
    parser.add_argument("--authorised-source", action="store_true")
    args = parser.parse_args()
    if not args.authorised_source:
        parser.error("verified source permission required")
    print(json.dumps(run(json.load(sys.stdin), args.source, authorised=True), allow_nan=False))


if __name__ == "__main__":
    main()
