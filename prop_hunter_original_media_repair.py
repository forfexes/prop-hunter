"""Exact legacy photo repair. Dry-run by default; no new messages or result writes."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from prop_hunter_original_replay import LABELS
from prop_hunter_settlement_backlog import pair, verdict

PENDING = "🏁 Auswertung: ⏳ offen"


def digest(data):
    return sha256(data).hexdigest()


def prepare(history, target, caption_sha, renderer):
    if not re.fullmatch(r"-100[0-9]+:[1-9][0-9]*", target):
        raise ValueError("Exact Telegram group and original message required")
    chat, mid = target.split(":")
    matching = [(day, card) for day in history for card in day.get("cards", [])
                if pair(card) == (chat, mid)]
    if len(matching) != 1:
        raise ValueError("Ambiguous or missing original photo")
    day, card = matching[0]
    original = card.get("image_pick")
    keys = card.get("pick_keys") or []
    if (card.get("media_type") != "photo" or card.get("card_kind") != "single"
            or card.get("combo_ids") or len(keys) != 1 or not isinstance(original, dict)
            or original.get("_verified_nfl_nhl_master_photo_v1") is not True):
        raise ValueError("Only provenance-stamped original singles are supported")
    league = str(original.get("source_sport") or "").upper()
    if league not in ("NHL", "NFL") or str(original.get("sport") or "").upper() != league:
        raise ValueError("Conflicting original sport")
    rows = [p for p in day.get("picks", []) if p.get("dedup_key") == keys[0]]
    if len(rows) != 1:
        raise ValueError("Ambiguous settlement evidence")
    pick = rows[0]
    outcome = verdict(pick)
    if (outcome not in ("win", "loss", "push") or not pick.get("settled_at")
            or not pick.get("settlement_source") or pick.get("actual_value") is None
            or any(str(pick.get(k) or "").strip().casefold() !=
                   str(original.get(k) or "").strip().casefold() for k in ("player", "market", "game"))):
        raise ValueError("Original and measured result do not match")
    text = card.get("text")
    if not isinstance(text, str) or text.count(PENDING) != 1 or text.casefold().count("auswertung:") != 1:
        raise ValueError("Cannot reconstruct current caption")
    caption = text.replace(PENDING, "🏁 Auswertung: " + LABELS[outcome])
    if len(caption.encode("utf-16-le")) // 2 > 1024 or digest(caption.encode()) != caption_sha:
        raise ValueError("Caption differs from independently reviewed live caption")
    formatted = {"win": "1✅ 0❌", "loss": "0✅ 1❌", "push": "0✅ 0❌ 1↔"}[outcome]
    if isinstance(pick.get("profit"), (int, float)):
        formatted += f" · {pick['profit']:+.2f}u"
    png = renderer(dict(original, result=outcome, actual_value=pick["actual_value"],
                        profit=pick.get("profit")), caption + "\n🏁 Auswertung: " + formatted)
    if not isinstance(png, bytes) or not png.startswith(b'\x89PNG\r\n\x1a\n') or len(png) > 10_000_000:
        raise ValueError("Approved original renderer did not return a valid photo")
    approval = digest((target + "/" + caption_sha + "/" + digest(png)).encode())
    return target, caption, png, approval


def apply(prepared, approval, token, post):
    target, caption, png, expected = prepared
    if approval != expected or not token:
        raise ValueError("Exact reviewed approval and original bot credentials required")
    chat, mid = target.split(":")
    try:
        response = post("https://api.telegram.org/bot" + token + "/editMessageMedia",
            data={"chat_id": chat, "message_id": mid, "media": json.dumps(
                {"type": "photo", "media": "attach://card", "caption": caption})},
            files={"card": ("settled.png", png, "image/png")}, timeout=25, allow_redirects=False)
        payload = response.json()
        result = payload.get("result")
        if (response.status_code == 200 and payload.get("ok") is True and isinstance(result, dict)
                and pair({"chat_id": result["chat"]["id"], "message_id": result["message_id"]}) == (chat, mid)
                and result.get("caption") == caption and bool(result.get("photo"))):
            return True
    except Exception:
        # Do not print exception objects containing the authenticated URL.
        pass
    return False  # No retries after possible partial success.


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=Path("picks_history.json"))
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    from prop_hunter_image_cards import settled_image
    # Run this process independently from other settlement schedules.
    prepared = prepare(json.loads(args.history.read_text()), os.getenv("PH_MEDIA_TARGET", ""),
                       os.getenv("PH_MEDIA_CAPTION_SHA", ""), settled_image)
    if not args.apply:
        if args.preview:
            args.preview.write_bytes(prepared[2])
        print("Offline exact repair approval digest:", prepared[3])
        return 0
    import requests
    if not apply(prepared, os.getenv("PH_MEDIA_APPROVAL", ""), os.getenv("TELEGRAM_BOT_TOKEN"), requests.post):
        print("Original photo edit not confirmed. Do not retry before checking the message.")
        return 2
    print("Exact original photo transport confirmed; visual read-back still required.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
