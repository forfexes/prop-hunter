"""One private-key, read-only BALLDONTLIE smoke test; never logs response contents."""
import json
import os
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, build_opener

from prop_hunter_bdl_subscription_probe import NoRedirect
from prop_hunter_provider_game_preview import preview

HOST = "https://api.balldontlie.io"
ROUTES = {
    "nba_game": "/v1/games/15907438",
    "nba_usage": "/nba/v1/stats/advanced",
    "nba_minutes": "/v1/stats",
    "wnba_game": "/wnba/v1/games",
    "wnba_usage": "/wnba/v1/player_game_advanced_stats",
    "wnba_minutes": "/wnba/v1/player_stats",
    "nhl_boxes": "/nhl/v1/box_scores",
}


def get(route, filters, key, opener):
    request = Request(HOST + ROUTES[route] + ("?" + urlencode(filters) if filters else ""),
                      headers={"Authorization": key, "Accept": "application/json"})
    with opener(request, timeout=8) as response:
        raw = response.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("response_limit")
    payload = json.loads(raw)
    if not isinstance(payload, dict) or "data" not in payload:
        raise ValueError("invalid_payload")
    return payload["data"]


def check(league, key, opener):
    def fetch(route, opts=()):
        return get(route, opts, key, opener)

    if league == "nhl":
        rows = fetch("nhl_boxes", [("game_ids[]", 74509), ("per_page", 100)])
        qualified = set()
        for r in rows:
            game, p, team = (r.get(k) or {} for k in ("game", "player", "team"))
            teams = [game.get(k, {}).get("id") for k in ("home_team", "away_team")]
            toi, n = r.get("time_on_ice"), r.get("blocked_shots")
            if (game.get("id") == 74509 and game.get("status_state") == "final"
                    and all(type(i) is int and i > 0 for i in (p.get("id"), team.get("id"), *teams))
                    and len(set(teams)) == 2 and team["id"] in teams
                    and isinstance(toi, str) and re.fullmatch(r"[0-9]{1,3}:[0-5][0-9]", toi)
                    and any(int(x) for x in toi.split(":")) and type(n) is int and n >= 0):
                qualified.add(p["id"])
        return len(qualified) >= 10

    if league == "nba":
        gid = 15907438
        game = fetch("nba_game")
    else:
        gid = 24752
        matches = [g for g in fetch("wnba_game", [("dates[]", "2026-05-08"), ("per_page", 100)])
                   if g.get("id") == gid]
        if len(matches) != 1:
            return False
        game = matches[0]
    if game.get("id") != gid or game.get("status_state") != "final":
        return False
    target = {"id": gid, "status_state": "final",
              "team_ids": [game.get(k, {}).get("id") for k in ("home_team", "visitor_team")]}
    opts = [("game_ids[]", gid), ("per_page", 100)]
    rows = preview(league, {"game": target,
                            "advanced": fetch(league + "_usage", opts + ([("period", 0)] if league == "wnba" else [])),
                            "standard": fetch(league + "_minutes", opts)}, approved=True)
    return len(rows) >= 10


def main():
    key = os.environ.get("BALLDONTLIE_API_KEY")
    if not key or not re.fullmatch(r"[!-~]{1,300}", key):
        print("Provider credential unavailable.")
        return 1
    opener = build_opener(NoRedirect()).open
    results = {}
    for league in ("nba", "wnba", "nhl"):
        try:
            results[league] = "confirmed" if check(league, key, opener) else "not_verified"
        except HTTPError as error:
            if error.code == 429:
                print("Provider rate limit; no further requests made.")
                return 1
            results[league] = {400: "request_rejected", 401: "access_denied", 403: "access_denied",
                               404: "endpoint_or_game_unavailable"}.get(error.code, "provider_http_error")
        except (URLError, OSError):
            results[league] = "network_error"
        except (ValueError, TypeError, KeyError, AttributeError):
            results[league] = "unexpected_response"
    print(json.dumps(results, sort_keys=True))
    return 0 if all(v == "confirmed" for v in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
