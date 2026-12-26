"""Internal bookmaker/event identity helpers.

Public card and Telegram keyboard bookmaker links are disabled. Existing
source receipts and event identifiers remain available for internal processing.
"""
from __future__ import annotations

from typing import Any, Optional

SPORT_SLUGS = {"NBA": "basketball", "WNBA": "basketball", "NCAAB": "basketball", "EUROLEAGUE": "basketball",
               "NFL": "american-football", "NCAAF": "american-football", "NHL": "ice-hockey", "MLB": "baseball"}
ALLOWED_HOSTS = ("22bet.com", "1xbet.com", "megapari.com", "betandyou.com")


def _slug(text: Any) -> str:
    import re
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower()).strip("-")


def event_url(host: str, sport: str, event: dict) -> Optional[str]:
    """Direkter Event-Link der 1xBet-Plattform: /en/line/<sport>/<LI>-<liga>/<I>-<team1>-<team2>.

    `host` ist die LineFeed-Adresse (https://22bet.com/service-api/LineFeed). Fehlt eine ID,
    gibt es keinen Link (dann bleibt der Button auf der Startseite).
    """
    from urllib.parse import urlsplit
    parts = urlsplit(str(host or ""))
    base_host = parts.netloc.lower().removeprefix("www.")
    slug = SPORT_SLUGS.get(str(sport or "").upper())
    ev = event if isinstance(event, dict) else {}
    league_id = ev.get("LI")
    event_id = ev.get("I") or ev.get("CI")
    if parts.scheme != "https" or base_host not in ALLOWED_HOSTS or not slug or not league_id or not event_id:
        return None
    league = _slug(ev.get("LE") or ev.get("L"))
    teams = _slug(f"{ev.get('O1E') or ev.get('O1') or ''} {ev.get('O2E') or ev.get('O2') or ''}")
    return f"https://{base_host}/en/line/{slug}/{league_id}-{league}/{event_id}-{teams}".replace("//en", "/en").rstrip("-")


def _safe_url(url: Any) -> Optional[str]:
    from urllib.parse import urlsplit
    parts = urlsplit(str(url or ""))
    host = parts.netloc.lower().removeprefix("www.")
    return str(url) if parts.scheme == "https" and host in ALLOWED_HOSTS else None


def bet_url_of(obj: Any) -> Optional[str]:
    for holder in (obj, _get(obj, "features")):
        url = _safe_url(_get(holder, "bet_url")) if holder is not None else None
        if url:
            return url
    legs = _get(obj, "leg_details") or _get(obj, "legs") or []
    for leg in legs if isinstance(legs, (list, tuple)) else []:
        for holder in (leg, _get(leg, "features")):
            url = _safe_url(_get(holder, "bet_url")) if holder is not None else None
            if url:
                return url
    return None


def _get(obj: Any, key: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(key)
    return getattr(obj, key, None)


def bookmaker_of(obj: Any) -> str:
    """Buchmacher der Quote: direkt, in den Features oder im ersten Leg."""
    for holder in (obj, _get(obj, "features"), _get(obj, "pick_raw")):
        value = _get(holder, "bookmaker") if holder is not None else None
        if value:
            return str(value).strip().lower()
    legs = _get(obj, "leg_details") or _get(obj, "legs") or []
    for leg in legs if isinstance(legs, (list, tuple)) else []:
        value = _get(leg, "bookmaker") or _get(_get(leg, "features"), "bookmaker")
        if value:
            return str(value).strip().lower()
    return ""


def reply_markup(obj: Any) -> Optional[str]:
    """Owner display rule: never attach public bookmaker buttons, even if stale env enables them."""
    return None
