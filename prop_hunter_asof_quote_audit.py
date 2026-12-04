"""Offline-only exact quote provenance. No database, model or send side effects."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation


def _time(value):
    try:
        dt = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        return dt if dt.utcoffset() is not None else None
    except (TypeError, ValueError, OverflowError):
        return None


def _decimal(value):
    try:
        result = Decimal(str(value))
        return result if result.is_finite() else None
    except (InvalidOperation, ValueError):
        return None


def _key(row, snapshot=False):
    identity = tuple(row.get(k) for k in ('sport', 'source'))
    identity += (row.get('bookmaker' if snapshot else 'book'),
                 row.get('source_event_id' if snapshot else 'evt'),
                 row.get('player_name'), row.get('market_key' if snapshot else 'market'),
                 row.get('direction'))
    line = _decimal(row.get('line'))
    if line is None or not all(isinstance(v, str) and v and v.strip() == v for v in identity):
        return None
    if identity[-1] not in ('over', 'under'):
        return None
    return (*identity, line)


def audit_quotes(picks, snapshots, freshness=timedelta(hours=6)):
    """Count exact latest pre-issue price evidence on normalized audit inputs.

    Pick market is canonical and bare (the adapter verifies side/line suffix
    before handing it off). Event IDs belong to the same provider namespace.
    Snapshot created_at is persistence time, not a guessed source tick.
    """
    if not isinstance(freshness, timedelta) or freshness < timedelta(0):
        raise ValueError('non-negative freshness required')
    by_key = defaultdict(list)
    for quote in snapshots:
        key = _key(quote, snapshot=True)
        if key is not None:
            by_key[key].append(quote)
    picks = list(picks)
    ids = Counter(p.get('stable') for p in picks if isinstance(p.get('stable'), str))
    status, confirmed_sport = Counter(), Counter()
    for pick in picks:
        ident = pick.get('stable')
        key = _key(pick)
        issue, start, settled = (_time(pick.get(k)) for k in ('issue_at', 'kickoff', 'settled_at'))
        price = _decimal(pick.get('odds'))
        if not isinstance(ident, str) or not ident or ids[ident] != 1:
            status['missing_or_duplicate_pick_id'] += 1
        elif key is None or price is None or price <= 1:
            status['invalid_pick_evidence'] += 1
        elif issue is None or start is None or settled is None or not issue < start < settled:
            status['invalid_pick_clocks'] += 1
        elif key not in by_key:
            status['missing_exact_quote_key'] += 1
        else:
            prior = []
            for quote in by_key[key]:
                seen, scheduled = (_time(quote.get(k)) for k in ('created_at', 'commence_time'))
                if (seen is None or seen > issue or scheduled != start or quote.get('is_live') is not False
                        or quote.get('odds_observed') is False or quote.get('price_type') not in (None, 'bookmaker')):
                    continue
                odds = _decimal(quote.get('odds_decimal'))
                if odds is not None and odds > 1:
                    prior.append((seen, odds))
            if not prior:
                status['missing_preissue_quote'] += 1
                continue
            latest = max(t for t, _ in prior)
            prices = {v for t, v in prior if t == latest}
            if len(prices) != 1:
                status['latest_price_conflict'] += 1
            elif price not in prices:
                status['older_price_only' if any(price == value for _, value in prior)
                       else 'price_not_matched'] += 1
            elif issue - latest > freshness:
                status['quote_too_old'] += 1
            else:
                status['confirmed_latest_price'] += 1
                confirmed_sport[pick['sport']] += 1
    return {'counts': dict(status), 'confirmed_by_sport': dict(confirmed_sport)}
