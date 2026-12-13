"""Read BALLDONTLIE subscription status without printing credentials or account data."""
import json
import os
import sys
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


URL = "https://api.balldontlie.io/account/v1/subscriptions"
SPORTS = ("nba", "wnba", "mlb", "nhl")
TIERS = {"free", "paid", "paid_plus", "all_access", "all_access_v3", "all_star", "goat"}
STATES = {"active", "trialing", "past_due", "canceled", "incomplete", "unpaid"}
LIMIT = 100_000


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def status_report(key, *, open_request=None):
    if not key:
        return {"result": "key_not_available"}
    if not isinstance(key, str) or any(ord(c) < 33 or ord(c) > 126 for c in key):
        return {"result": "key_format_invalid"}
    request = Request(URL, headers={"Authorization": "Bearer " + key,
                                   "Accept": "application/json"}, method="GET")
    opener = open_request or build_opener(NoRedirect()).open
    try:
        with opener(request, timeout=10) as resp:
            raw = resp.read(LIMIT + 1)
        if len(raw) > LIMIT:
            return {"result": "invalid_response"}
        payload = json.loads(raw)
    except HTTPError as exc:
        return {"result": "http_error", "code": exc.code}
    except (TypeError, ValueError, UnicodeError):
        return {"result": "invalid_response"}
    except (OSError, URLError):
        return {"result": "unreachable"}
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return {"result": "invalid_response"}
    rows = set()
    for row in data:
        if not isinstance(row, dict):
            continue
        sport, tier, state = [row.get(k) for k in ("sport", "tier", "status")]
        if not all(isinstance(v, str) or v is None for v in (sport, tier, state)):
            continue
        if sport not in SPORTS and tier not in {"all_access", "all_access_v3"}:
            continue
        rows.add((sport if sport in SPORTS else "all_access",
                  tier if tier in TIERS else "unknown",
                  state if state in STATES else "not_reported"))
    return {"result": "ok", "subscriptions": [dict(zip(("sport", "tier", "status"), r)) for r in sorted(rows)]}


def main():
    result = status_report(os.environ.get("BALLDONTLIE_API_KEY") or os.environ.get("BDL_API_KEY"))
    print(json.dumps(result, sort_keys=True))
    return 0 if result["result"] == "ok" else 1


if __name__ == "__main__":
    sys.exit(main())
