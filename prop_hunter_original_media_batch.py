"""Offline pre-check (and gated apply) for bundled NFL/NHL original-photo repairs.

Extends the single-card repair in prop_hunter_original_media_repair.py to at most
five cards per reviewed batch. Dry-run is the default and needs neither a token
nor networking. Every card record binds together:

  settled outcome · Telegram chat · message id · the existing stored text ·
  the reviewed live caption · the original render input · the rendered PNG

The batch approval digest covers all card records plus their order, so a changed
result, caption, image or an added/removed target invalidates the approval.
No send, delete, Supabase or workflow write happens here; apply only edits the
exact original messages, stops at the first unconfirmed edit and never retries.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re

import prop_hunter_original_media_repair as repair
from prop_hunter_settlement_backlog import pair, verdict

MAX_BATCH = 5


def _digest_json(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _manifest(items):
    if not isinstance(items, list) or not 1 <= len(items) <= MAX_BATCH:
        raise ValueError("Batch needs 1-%d explicit cards" % MAX_BATCH)
    seen = set()
    for item in items:
        if (not isinstance(item, dict) or set(item) != {"target", "caption_sha"}
                or not isinstance(item["target"], str) or not isinstance(item["caption_sha"], str)
                or not re.fullmatch(r"[0-9a-f]{64}", item["caption_sha"])):
            raise ValueError("Each card needs exactly target and 64-hex caption_sha")
        if item["target"] in seen:
            raise ValueError("Duplicate target in batch")
        seen.add(item["target"])
    return items


def _locate(history, target):
    chat, mid = target.split(":")
    found = [(day, card) for day in history for card in day.get("cards", [])
             if pair(card) == (chat, mid)]
    if len(found) != 1:
        raise ValueError("Ambiguous or missing original photo")
    day, card = found[0]
    key = (card.get("pick_keys") or [None])[0]
    rows = [p for p in day.get("picks", []) if p.get("dedup_key") == key]
    if len(rows) != 1:
        raise ValueError("Ambiguous settlement evidence")
    return card, rows[0]


def preflight(history, items, renderer):
    """Return (records, batch_digest, prepared). Raises ValueError on any doubt."""
    items = _manifest(items)
    records, prepared = [], []
    for item in items:
        # Re-uses every single-card guard: provenance stamp, league, evidence,
        # caption hash and renderer validity. Any failure aborts the whole batch.
        one = repair.prepare(history, item["target"], item["caption_sha"], renderer)
        target, caption, png, approval = one
        card, pick = _locate(history, target)
        chat, mid = target.split(":")
        records.append({
            "chat_id": chat, "message_id": mid,
            "outcome": verdict(pick),
            "existing_text_sha": repair.digest(card["text"].encode()),
            "caption_sha": repair.digest(caption.encode()),
            "original_sha": _digest_json(card["image_pick"]),
            "png_sha": repair.digest(png),
            "card_approval": approval,
        })
        prepared.append(one)
    return records, _digest_json(["original-media-batch-v1", records]), prepared


def apply_batch(prepared, records, batch_approval, token, post, receipt):
    """Edit the reviewed cards in order; stop at the first unconfirmed edit."""
    if not token or batch_approval != _digest_json(["original-media-batch-v1", records]):
        raise ValueError("Exact reviewed batch approval and original bot credentials required")
    if len(prepared) != len(records) or [p[3] for p in prepared] != [r["card_approval"] for r in records]:
        raise ValueError("Prepared cards differ from reviewed records")
    confirmed = 0
    for one, record in zip(prepared, records):
        ok = repair.apply(one, one[3], token, post)
        # Digests only: never log IDs, captions or exception text.
        receipt.write(json.dumps({"png_sha": record["png_sha"], "confirmed": ok}) + "\n")
        receipt.flush()
        if not ok:
            return {"confirmed": confirmed, "stopped_at": confirmed}
        confirmed += 1
    return {"confirmed": confirmed, "stopped_at": None}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=Path("picks_history.json"))
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    from prop_hunter_image_cards import settled_image
    items = json.loads(os.getenv("PH_MEDIA_BATCH", "[]"))
    records, digest, prepared = preflight(json.loads(args.history.read_text()), items, settled_image)
    print(json.dumps({"cards": len(records), "outcomes": [r["outcome"] for r in records],
                      "batch_digest": digest}, sort_keys=True))
    if not args.apply:
        return 0
    if not args.receipt:
        parser.error("--apply needs a new private --receipt path")
    import requests
    fd = os.open(args.receipt, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as receipt:
        result = apply_batch(prepared, records, os.getenv("PH_MEDIA_BATCH_APPROVAL", ""),
                             os.getenv("TELEGRAM_BOT_TOKEN"), requests.post, receipt)
    print(json.dumps(result))
    return 0 if result["stopped_at"] is None else 2


if __name__ == "__main__":
    raise SystemExit(main())
