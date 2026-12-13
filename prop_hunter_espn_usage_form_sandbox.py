"""Read-only Usage form from ESPN summaries and an independent ESPN-ID appearance list."""
import argparse
from datetime import date
import json
import sys

from ph_strict_usage import usage_windows
from prop_hunter_espn_usage_sandbox import espn_summary_usage, ids


def preview(packet, *, league, player_id, as_of):
    if not ids(player_id) or date.fromisoformat(as_of).isoformat() != as_of:
        raise ValueError("Valid ESPN player ID and ISO cutoff date required")
    if packet.get("appearance_namespace") != "espn":
        raise ValueError("Appearance game, player and team IDs must be in the ESPN namespace")
    observed = []
    for item in packet["summaries"]:
        observed.extend(espn_summary_usage(item["payload"], league=league,
                                          game_id=item["game_id"], game_date=item["game_date"]))
    # Both inputs use ESPN IDs and the same reported minutes. A conflicting
    # minutes value is not evidence for the appearance in the supplied list.
    spine = packet["appearances"]
    exact = {(str(r.get("game_id")), str(r.get("team_id")), str(r.get("player_id")),
              r.get("game_date"), r.get("minutes"))
             for r in spine if r.get("league") == league and type(r.get("minutes")) in (int, float)}
    observed = [r for r in observed
                if (r["game_id"], r["team_id"], r["player_id"], r["game_date"], r["minutes"]) in exact]
    form = usage_windows(spine, observed, league=league, player_id=player_id,
                         as_of=as_of, method="calculated")
    return dict(form, mode="sandbox", source="espn", official=False, importable_rows=0)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--league", required=True, choices=["NBA", "WNBA"])
    p.add_argument("--player-id", required=True)
    p.add_argument("--as-of", required=True, help="Exclusive cutoff date in UTC")
    args = p.parse_args()
    print(json.dumps(preview(json.load(sys.stdin), league=args.league, player_id=args.player_id,
                             as_of=args.as_of)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
