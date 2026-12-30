"""Bounded administrative captions for exact withdrawn original photos."""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path


def plan(history, targets):
    if not 1 <= len(targets) <= 20 or len(set(targets)) != len(targets):
        raise ValueError('1–20 distinct exact original pairs required')
    if any(not re.fullmatch(r'-[1-9][0-9]*:[1-9][0-9]*', value) for value in targets):
        raise ValueError('invalid original pair')
    found = {value: [] for value in targets}
    for entry in history:
        for card in entry.get('cards') or []:
            pair = f"{card.get('chat_id')}:{card.get('message_id')}"
            if pair not in found:
                continue
            picks = [p for p in entry.get('picks', []) if p.get('dedup_key') in card.get('pick_keys', [])]
            combos = [p for p in entry.get('kombis', []) if p.get('combo_id') in card.get('combo_ids', [])]
            found[pair].append((card, picks + combos))
    output = []
    for pair, matches in found.items():
        if len(matches) != 1:
            raise ValueError(f'{pair}: missing or duplicate original')
        card, linked = matches[0]
        if (len(linked) != 1 or card.get('tg_gone') or card.get('media_type') != 'photo'
                or not isinstance(card.get('image_pick'), dict)):
            raise ValueError(f'{pair}: unsafe original')
        ticket = linked[0]
        reason = ticket.get('quality_invalidation_reason') or ticket.get('quote_invalidation_reason')
        if (ticket.get('result') != 'withdrawn' or ticket.get('settlement_invalidated') is not True
                or not (ticket.get('quality_invalidated') is True or ticket.get('quote_invalidated') is True)
                or ticket.get('profit') is not None or not isinstance(reason, str) or not reason.strip()):
            raise ValueError(f'{pair}: no administrative withdrawal proof')
        text = '⚠️ TIPP ZURÜCKGEZOGEN\n\n' + reason.strip() + '\n\nKeine bestätigte sportliche Abrechnung.\nVon der Tippstatistik ausgeschlossen.\n@prophunter'
        if len(text) > 1024:
            raise ValueError(f'{pair}: caption too long')
        output.append((pair, card, text))
    return output


def apply(history, targets, token, post):
    # Validate the complete selection before the first external write.
    candidates = plan(history, targets)
    changed = 0
    for pair, card, caption in candidates:
        chat, mid = pair.split(':')
        if card.get('withdrawal_caption_receipt', {}).get('caption') == caption:
            continue
        response = post(f'https://api.telegram.org/bot{token}/editMessageCaption',
                        json={'chat_id': chat, 'message_id': int(mid), 'caption': caption}, timeout=30)
        ack = response.json()
        result = ack.get('result') if isinstance(ack, dict) and ack.get('ok') is True else None
        if (not response.ok or not isinstance(result, dict) or result.get('message_id') != int(mid)
                or str((result.get('chat') or {}).get('id')) != chat or result.get('caption') != caption):
            raise RuntimeError(f'{pair}: no exact caption acknowledgement')
        card['withdrawal_caption_receipt'] = {'chat_id': chat, 'message_id': int(mid), 'caption': caption,
                                             'acknowledged_at': datetime.now(timezone.utc).isoformat()}
        changed += 1
        print(f'WITHDRAWAL_CAPTION_ACK original={pair}', flush=True)
    return changed


def main():
    import requests
    path = Path('picks_history.json')
    history = json.loads(path.read_text())
    targets = os.environ['PH_WITHDRAWAL_TARGETS'].split(',')
    try:
        count = apply(history, targets, os.environ['TELEGRAM_TOKEN'], requests.post)
        print(f'WITHDRAWAL_CAPTIONS confirmed={count}', flush=True)
    finally:
        # Retain every confirmed receipt if a later target fails.
        temporary = path.with_suffix('.withdrawal.tmp')
        temporary.write_text(json.dumps(history, ensure_ascii=False, indent=2))
        temporary.replace(path)


if __name__ == '__main__':
    main()
