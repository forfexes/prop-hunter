"""Read-only inventory of archived formula-photo settlement prerequisites.

Not a replay or Telegram verifier: no official-result lookup, network request,
history mutation, or inferred original caption is performed by this tool.
"""
from collections import Counter
import json
from pathlib import Path
import re

from prophunter_results import _card_pick, _card_visual_text, _nba_formula_photo, _status_icon


def archive_audit(history):
    counts = Counter()
    blocked = Counter()
    targets = Counter()
    for entry in history:
        for card in entry.get("cards") or []:
            if isinstance(card, dict):
                targets[(str(card.get("chat_id") or ""), str(card.get("message_id") or ""))] += 1

    for entry in history:
        picks, combos = entry.get("picks") or [], entry.get("kombis") or []
        for card in entry.get("cards") or []:
            if not isinstance(card, dict) or card.get("media_type") != "photo":
                continue
            counts["archived_photos"] += 1
            if card.get("original_caption") == "@prophunter":
                counts["all_photos_documented_handle_only"] += 1
            image = card.get("image_pick")
            if not isinstance(image, dict):
                continue
            linked = _card_pick(card, picks, combos)
            # Report formula markers even if the strict production predicate
            # will reject an inconsistent quote, league, or ticket identity.
            if not linked or (linked.get("calculated_display_quote") is None
                              and image.get("calculated_display_quote") is None):
                continue
            counts["linked_formula_marked_photos"] += 1
            if not _nba_formula_photo(card, linked):
                blocked["not_strict_nba_formula"] += 1
                continue
            counts["strict_nba_formula_photos"] += 1
            if card.get("tg_gone"):
                blocked["message_gone"] += 1
                continue
            if any(linked.get(key) for key in ("quality_invalidated", "quote_invalidated", "settlement_invalidated")):
                blocked["invalidated_ticket"] += 1
                continue
            if not _status_icon(linked.get("result")):
                blocked["no_terminal_parent"] += 1
                continue
            text = _card_visual_text(card, picks, combos)
            if not text:
                blocked["no_settlement_text"] += 1
                continue
            if text == card.get("settlement_text"):
                # This is a stored text match, NOT evidence of a photo edit.
                blocked["stored_settlement_text_unchanged"] += 1
                continue
            counts["strict_formula_changed_terminal_text"] += 1
            if card.get("original_caption") != "@prophunter":
                blocked["missing_exact_archived_handle_caption"] += 1
                continue
            chat, message = str(card.get("chat_id") or ""), str(card.get("message_id") or "")
            source_id = str(linked.get("combo_id") or "")
            if (not re.fullmatch(r"-?\d+", chat) or not re.fullmatch(r"[1-9]\d*", message)
                    or targets[(chat, message)] != 1 or not source_id
                    or not isinstance(card.get("combo_ids"), list)
                    or list(map(str, card["combo_ids"])) != [source_id] or card.get("pick_keys")):
                blocked["missing_unique_original_target"] += 1
                continue
            original, settled = image.get("leg_details") or [], linked.get("settlement_legs") or []
            if (not 2 <= len(original) == len(settled) <= 12
                    or not all(isinstance(leg, dict) and _status_icon(leg.get("result")) for leg in settled)):
                blocked["incomplete_terminal_leg_archive"] += 1
                continue
            counts["archive_prerequisites_only"] += 1
    keys = ("archived_photos", "all_photos_documented_handle_only", "linked_formula_marked_photos",
            "strict_nba_formula_photos", "strict_formula_changed_terminal_text", "archive_prerequisites_only")
    return {"counts": {key: counts[key] for key in keys}, "blocked": dict(sorted(blocked.items())),
            "official_results_and_live_caption_verified": False}


if __name__ == "__main__":
    history = json.loads(Path("picks_history.json").read_text(encoding="utf-8"))
    print("FORMULA_CAPTION_ARCHIVE_AUDIT " + json.dumps(archive_audit(history), sort_keys=True))
