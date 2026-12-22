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
LABELS = {"22bet": "22bet", "1xbet": "1xBet", "megapari": "Megapari", "betandyou": "BetAndYou"}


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
    url = _links().get(book)
    if not url:
        return None
    return json.dumps({"inline_keyboard": [[{"text": f"🔗 Jetzt bei {LABELS.get(book, book)} wetten", "url": url}]]})
