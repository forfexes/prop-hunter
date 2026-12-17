"""Exact legacy photo repair. Dry-run by default; no new messages or result writes."""
import argparse
from datetime import datetime
from decimal import Decimal, InvalidOperation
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


def _handle_only_result(pick, original, outcome):
    """Exact archived statistic, line, game time and observed outcome."""
    try:
        side = str(pick.get("direction") or "").strip().casefold()
        line = Decimal(str(pick.get("point")))
        other = Decimal(str(original.get("point")))
        market_line=re.search(r"\b(over|under)\s+([0-9]+(?:\.[0-9]+)?)\s*$",str(original.get("market") or ""),re.I)
        ptime, itime, settled = (datetime.fromisoformat(str(value).replace("Z", "+00:00"))
                                 for value in (pick.get("commence_time"), original.get("commence_time"),
                                               pick.get("settled_at")))
        if (not market_line or market_line[1].casefold()!=side or Decimal(market_line[2])!=line
                or side not in {"over","under"} or side != str(original.get("direction") or "").strip().casefold()
                or not line.is_finite() or line != other or not all(t.utcoffset() is not None for t in (ptime,itime,settled))
                or ptime != itime or settled <= ptime or pick.get("settlement_source") != "prop_hunter_results"):
            return False
        if outcome == "dnp":
            return (pick.get("actual_value") is None
                    and str(pick.get("settlement_note") or "").strip().casefold() == "official nonparticipation"
                    and pick.get("official_nonparticipation") is True)
        actual = Decimal(str(pick.get("actual_value")))
        if not actual.is_finite() or actual < 0:
            return False
        expected = "push" if actual == line else "win" if (actual > line) == (side == "over") else "loss"
        return outcome == expected
    except (ArithmeticError, TypeError, ValueError, InvalidOperation):
        return False


def prepare(history, target, caption_sha, renderer, *, caption_mode="settled-text"):
    if caption_mode not in {"settled-text","handle-only"}:
        raise ValueError("Unknown exact caption mode")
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
    if (outcome not in (("win", "loss", "push", "dnp") if caption_mode=="handle-only" else ("win", "loss", "push")) or not pick.get("settled_at")
            or not pick.get("settlement_source") or (pick.get("actual_value") is None and outcome!="dnp")
            or any(str(pick.get(k) or "").strip().casefold() !=
                   str(original.get(k) or "").strip().casefold() for k in ("player", "market", "game"))):
        raise ValueError("Original and measured result do not match")
    text = card.get("text")
    if not isinstance(text, str) or text.count(PENDING) != 1 or text.casefold().count("auswertung:") != 1:
        raise ValueError("Cannot reconstruct current caption")
    if caption_mode=="handle-only":
        if card.get("tg_gone") or not _handle_only_result(pick,original,outcome):
            raise ValueError("Grade, line, fixture or participation evidence disagrees")
        caption="@prophunter"
    else:
        caption = text.replace(PENDING, "🏁 Auswertung: " + LABELS[outcome])
    if len(caption.encode("utf-16-le")) // 2 > 1024 or digest(caption.encode()) != caption_sha:
        raise ValueError("Caption differs from independently reviewed live caption")
    formatted = {"win": "1✅ 0❌", "loss": "0✅ 1❌", "push": "0✅ 0❌ 1↔", "dnp":"Nicht eingesetzt"}[outcome]
    if outcome != "dnp" and isinstance(pick.get("profit"), (int, float)):
        formatted += f" · {pick['profit']:+.2f}u"
    png = renderer(dict(original, result=outcome, actual_value=pick["actual_value"],
                        profit=pick.get("profit")), caption + "\n🏁 Auswertung: " + formatted)
    if not isinstance(png, bytes) or not png.startswith(b'\x89PNG\r\n\x1a\n') or len(png) > 10_000_000:
        raise ValueError("Approved original renderer did not return a valid photo")
    approval = digest((target + "/" + caption_sha + "/" + digest(png)).encode())
    if caption_mode=="handle-only":
        approval = digest((caption_mode + "/" + target + "/" + caption_sha + "/" + outcome + "/" + digest(png)).encode())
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



def prepare_batch(history, manifest, renderer):
    """Validate and render every original before allowing any edit."""
    rows = json.loads(manifest)
    if not isinstance(rows, list) or not 1 <= len(rows) <= 20:
        raise ValueError("Batch manifest must contain 1–20 photo targets")
    seen = set()
    tickets = []
    for row in rows:
        if (not isinstance(row, dict) or set(row) - {"target", "caption_sha", "caption_mode"}
                or not isinstance(row.get("target"), str)
                or not isinstance(row.get("caption_sha"), str)
                or not re.fullmatch(r"[0-9a-f]{64}", row["caption_sha"])
                or row.get("caption_mode", "settled-text") not in ("settled-text", "handle-only")):
            raise ValueError("Invalid exact photo manifest entry")
        if row["target"] in seen:
            raise ValueError("Duplicate original message in batch")
        seen.add(row["target"])
        tickets.append(prepare(history, row["target"], row["caption_sha"], renderer,
                               caption_mode=row.get("caption_mode", "settled-text")))
    approval = digest(("exact-ordered-original-photo-batch-v1/" +
                       "/".join(ticket[3] for ticket in tickets)).encode())
    return tickets, approval


def apply_batch(prepared, approval, token, post, report):
    tickets, expected = prepared
    if approval != expected or not token:
        raise ValueError("Exact batch approval digest and original bot credentials required")
    for ticket in tickets:
        if not apply(ticket, ticket[3], token, post):
            report("Original photo edit not confirmed: " + ticket[0] +
                   ". Stopped; do not retry without visual read-back.")
            return False
        report("Exact original photo transport confirmed: " + ticket[0] +
               "; visual read-back still required.")
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", type=Path, default=Path("picks_history.json"))
    parser.add_argument("--preview", type=Path)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    from prop_hunter_image_cards import settled_image
    # Run this process independently from other settlement schedules.
    history = json.loads(args.history.read_text())
    manifest = os.getenv("PH_MEDIA_BATCH", "")
    if manifest:
        if (args.preview or os.getenv("PH_MEDIA_TARGET") or os.getenv("PH_MEDIA_CAPTION_SHA")
                or os.getenv("PH_MEDIA_CAPTION_MODE", "settled-text") != "settled-text"):
            raise ValueError("Batch mode cannot be mixed with individual photo inputs")
        batch = prepare_batch(history, manifest, settled_image)
        if not args.apply:
            for target, _, png, _ in batch[0]:
                print("Reviewed original", target, "PNG SHA-256:", digest(png))
            print("Offline exact batch approval digest:", batch[1])
            return 0
        import requests
        return 0 if apply_batch(batch, os.getenv("PH_MEDIA_APPROVAL", ""),
                                os.getenv("TELEGRAM_BOT_TOKEN"), requests.post, print) else 2
    prepared = prepare(history, os.getenv("PH_MEDIA_TARGET", ""),
                       os.getenv("PH_MEDIA_CAPTION_SHA", ""), settled_image,
                       caption_mode=os.getenv("PH_MEDIA_CAPTION_MODE", "settled-text"))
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
