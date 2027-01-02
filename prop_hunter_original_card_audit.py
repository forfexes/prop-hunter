"""Read-only original-card receipt inventory; never authorizes settlement edits.

Ticket results below are retained history labels, not independently validated
results. Exact transport ACK and rendered-result verification are distinct.
"""
from collections import Counter, defaultdict
from datetime import datetime
import re

TERMINAL = {"win", "won", "loss", "lost", "void", "push", "dnp"}
PENDING = {"", "pending", "open", "unsettled", "null", "none"}
_CANONICAL = {"won":"win", "lost":"loss"}


def _state(ticket):
    result, status = (str(ticket.get(k) or "").strip().lower() for k in ("result", "status"))
    if result and status and status in TERMINAL | PENDING:
        if _CANONICAL.get(result, result) != _CANONICAL.get(status, status):
            # Pending aliases refer to the same unresolved state.
            if not (result in PENDING and status in PENDING):
                return "conflict"
    return result or status
INVALID_FLAGS = ("quote_invalidated", "quality_invalidated", "settlement_invalidated")


def _clock(value):
    if not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.utcoffset() is not None else None
    except (ValueError, OverflowError):
        return None


def _pair(card):
    a, b = str(card.get("chat_id") or ""), str(card.get("message_id") or "")
    if re.fullmatch(r"-?[1-9][0-9]*", a) and re.fullmatch(r"[1-9][0-9]*", b):
        return a, b
    return None


def _references(card, entry):
    found = []
    for keys, group, field in (("pick_keys", "picks", "dedup_key"),
                               ("combo_ids", "kombis", "combo_id")):
        refs = card.get(keys)
        if refs is None:
            continue
        if not isinstance(refs, list):
            return None
        if any(not isinstance(v, (str, int)) or isinstance(v, bool) or not str(v).strip() for v in refs):
            return None
        if len(set(map(str, refs))) != len(refs):
            return None
        rows = entry.get(group) or []
        if not isinstance(rows, list):
            return None
        index = defaultdict(list)
        for row in rows:
            if isinstance(row, dict) and row.get(field) not in (None, ""):
                index[str(row[field])].append(row)
        for key in refs:
            matches = index.get(str(key), [])
            if len(matches) != 1:
                return None
            found.append(matches[0])
    return found or None


def _exact_ack(card, pair):
    receipt = card.get("settlement_transport_receipt_v1")
    if not isinstance(receipt, dict) or _pair(receipt) != pair:
        return None
    method = receipt.get("method")
    actual_media = card.get("media_type")
    if method == "image":
        digest = receipt.get("upload_sha256")
        if actual_media != "photo" or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            return None
    elif method == "caption":
        if actual_media != "photo":
            return None
    elif method == "text":
        if actual_media not in (None, "text"):
            return None
    else:
        return None
    time = _clock(card.get("settlement_updated_at"))
    if not time or not isinstance(card.get("settlement_text"), str) or not card["settlement_text"].strip():
        return None
    return method, time


def summarize_original_cards(history):
    """Count each history-card record once, separate from database pending counts."""
    entries = history if isinstance(history, list) else []
    cards = [(e, c) for e in entries if isinstance(e, dict)
             for c in (e.get("cards") if isinstance(e.get("cards"), list) else []) if isinstance(c, dict)]
    multiplicity = Counter(_pair(c) for _, c in cards)
    counts = Counter()
    by_kind = defaultdict(Counter)
    methods = Counter()
    for entry, card in cards:
        raw_kind = card.get("card_kind")
        # Known kinds are not required for a valid receipt; keep unknown/malformed
        # labels in a single bucket and avoid emitting arbitrary stored strings.
        kind = raw_kind if isinstance(raw_kind, str) and raw_kind in {
            "single", "singles", "ladder", "ladders", "betbuilder", "builder",
            "lottery", "cross", "cross_mix", "combo", "kombi", "kombi2", "kombi3",
            "acca", "main", "longshot", "big", "super"} else "other"
        pair = _pair(card)
        tickets = _references(card, entry)
        if not pair or multiplicity[pair] != 1 or card.get("tg_gone"):
            status = "unsafe_or_unavailable_original"
        elif not tickets:
            status = "unbound_or_ambiguous_ticket"
        elif any(any(t.get(f) for f in INVALID_FLAGS) for t in tickets):
            status = "invalidated_ticket_review"
        else:
            states = [_state(t) for t in tickets]
            if any(s not in TERMINAL | PENDING for s in states):
                status = "unknown_ticket_state"
            elif any(s in PENDING for s in states):
                status = "history_pending_card"
            else:
                ack = _exact_ack(card, pair)
                if not ack:
                    status = "terminal_history_without_exact_transport_ack"
                else:
                    settled = [_clock(t.get("settled_at")) for t in tickets]
                    if any(t is None for t in settled):
                        status = "terminal_history_ack_age_unknown"
                    elif ack[1] < max(settled):
                        status = "terminal_history_ack_older_than_result"
                    else:
                        status = "terminal_history_with_post_result_transport_ack"
                        methods[ack[0]] += 1
        counts[status] += 1
        by_kind[kind][status] += 1
    return {"scope": "retained original-card history; labels and transport only, no independent result or Telegram readback",
            "card_records": len(cards), "counts": dict(counts),
            "by_card_kind": {k: dict(v) for k, v in by_kind.items()},
            "post_result_transport_methods": dict(methods)}
