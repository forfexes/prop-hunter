"""Inline "Wetten"-Button unter den Telegram-Karten (Link zum Buchmacher der Quote).

Der Button haengt als reply_markup an der Nachricht. Bild, Caption ("@prophunter") und
Auswertung im Bild bleiben unveraendert. Standard-Links sind die Startseiten der Buecher;
eigene (Partner-)Links per Umgebungsvariable PH_BET_LINKS='{"22bet":"https://..."}'.
Abschalten: PH_BET_LINKS_ENABLED=0.
"""
from __future__ import annotations

import json
import os
from typing import Any, Optional

DEFAULT_LINKS = {
    "22bet": "https://22bet.com",
    "1xbet": "https://1xbet.com",
    "megapari": "https://megapari.com",
    "betandyou": "https://betandyou.com",
}
SHOWN_BOOKS = ("22bet", "megapari", "betandyou")
LABELS = {"22bet": "22bet", "1xbet": "1xBet", "megapari": "Megapari", "betandyou": "BetAndYou"}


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


def _links() -> dict:
    links = dict(DEFAULT_LINKS)
    raw = os.getenv("PH_BET_LINKS", "").strip()
    if raw:
        try:
            custom = json.loads(raw)
            if isinstance(custom, dict):
                links.update({str(k).lower(): str(v) for k, v in custom.items() if str(v).startswith("https://")})
        except ValueError:
            pass
    return links


def reply_markup(obj: Any) -> Optional[str]:
    """JSON fuer Telegram `reply_markup` oder None (kein Button)."""
    if os.getenv("PH_BET_LINKS_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        return None
    book = bookmaker_of(obj)
    links = _links()
    if book not in links:
        return None
    direct = bet_url_of(obj)
    buttons = []
    # Buch der Quote zuerst (mit Direktlink zum Spiel), danach die Schwester-Buecher.
    for name in [book] + [b for b in SHOWN_BOOKS if b != book]:
        url = links.get(name)
        if not url:
            continue
        if name == book and direct and direct.split("/")[2].removeprefix("www.").startswith(book):
            url = direct
        buttons.append({"text": f"🔗 {LABELS.get(name, name)}", "url": url})
    return json.dumps({"inline_keyboard": [buttons]})
