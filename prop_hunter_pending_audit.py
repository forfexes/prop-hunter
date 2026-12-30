#!/usr/bin/env python3
"""Read-only classification of every remaining source pick and retained combo leg."""
from collections import Counter
import re
from datetime import datetime, timezone, timedelta
import os
import json
from urllib.parse import urlsplit
from prop_hunter_shared_utils import select_settlement_picks, select_rows, pick_id, safe_json_write, safe_json_load, now_iso, hash_key, norm_name
from prop_hunter_settler import persist_settlements
from prop_hunter_settler import (
    _load_relevant_gamelogs, _pick_ready_for_settlement, build_log_index,
    detect_stat, find_gamelog, stat_value, line_of_pick, side_of_pick, result_for_value,
)
from prop_hunter_settler_extras import detect_extra_stat, extra_stat_value, extra_line_of_pick


def explicit_nonplayer_scope(pick):
    player = str(pick.get('player_name') or pick.get('player') or '').strip().lower()
    market = str(pick.get('market') or pick.get('prop_type') or '').lower()
    if re.search(r"\bstandings\b", player) or any(word in market for word in ('season ', 'standings', 'fantasy')):
        return 'unsupported_season_or_fantasy_market'
    if player in {'game', 'total goals', 'both teams total'} or player.startswith('total goals by '):
        return 'unsupported_team_or_game_market'
    return None


def evidence_context(pick, index):
    """Diagnostic observations only; never relax settlement matching."""
    from prop_hunter_shared_utils import norm_name
    league = str(pick.get('league') or pick.get('sport') or '').upper()
    name = norm_name(pick.get('player_name') or pick.get('player'))
    candidates = [r for r in index.get(name, [])
                  if not league or not r.get('league') or str(r.get('league')).upper() == league]
    dates = sorted({str(r.get('game_date'))[:10] for r in candidates if r.get('game_date')})
    raw = pick.get('raw') if isinstance(pick.get('raw'), dict) else {}
    return {'quoted_game_id': pick.get('game_id') or pick.get('source_game_id'),
            'quoted_kickoff': pick.get('commence_time') or raw.get('commence_time'),
            'quoted_game': pick.get('game') or raw.get('game'),
            'loaded_player_rows': len(candidates),
            'loaded_game_dates': dates}

def combo_evidence(pick):
    """Expose only each original leg's own fields; do not grade or inherit a parent fixture."""
    raw = pick.get('raw') if isinstance(pick.get('raw'), dict) else {}
    legs = pick.get('leg_details') or raw.get('leg_details') or raw.get('ladder_legs') or []
    if not isinstance(legs, list):
        return {'leg_count': 0, 'quoted_legs': [], 'invalid_leg_container': True}
    quoted = []
    for pos, leg in enumerate(legs, 1):
        if not isinstance(leg, dict):
            quoted.append({'position': pos, 'malformed_leg': True})
            continue
        own_raw = leg.get('raw') if isinstance(leg.get('raw'), dict) else {}
        quoted.append({
            'position': pos,
            'player': leg.get('player_name') or leg.get('player'),
            'market': leg.get('market') or leg.get('prop_type'),
            'league': leg.get('league') or leg.get('sport'),
            'quoted_game_id': leg.get('game_id') or leg.get('source_game_id') or leg.get('event_id'),
            'quoted_kickoff': leg.get('commence_time') or own_raw.get('commence_time'),
            'quoted_game': leg.get('game') or own_raw.get('game'),
        })
    return {'leg_count': len(legs), 'quoted_legs': quoted}


def verified_nonparticipation(pick, index, reviews):
    """Use explicit, independently reviewed evidence; absence from logs proves nothing."""
    if not isinstance(reviews, dict):
        return None
    review = reviews.get(pick_id(pick))
    if not isinstance(review, dict) or review.get('status') != 'did_not_play':
        return None
    context = evidence_context(pick, index)
    league = str(pick.get('league') or pick.get('sport') or '').upper()
    for key, actual in {
        'league': league,
        'player': pick.get('player_name') or pick.get('player'),
        'quoted_game_id': context['quoted_game_id'],
        'quoted_kickoff': context['quoted_kickoff'],
        'quoted_game': context['quoted_game'],
    }.items():
        if not actual or review.get(key) != actual:
            return None
    official_game_id = review.get('official_game_id')
    source_url = review.get('source_url')
    if not isinstance(official_game_id, str) or not official_game_id.strip() or not isinstance(source_url, str):
        return None
    try:
        url = urlsplit(source_url)
        hosts = {'NBA': {'www.nba.com', 'statsdmz.nba.com'},
                 'NHL': {'www.nhl.com', 'api-web.nhle.com'}}
        if (url.scheme != 'https' or url.netloc not in hosts.get(league, set())
                or not url.path.strip('/')):
            return None
    except ValueError:
        return None
    return {'official_game_id': official_game_id, 'source_url': source_url,
            'bookmaker_settlement': 'unverified'}


def classify(pick, logs, index, reviews=None):
    market = str(pick.get('market') or pick.get('prop_type') or '')
    if len(re.findall(r"\b(?:over|under)\s+\d", market.lower())) > 1:
        return 'ambiguous_market_line'
    scope = explicit_nonplayer_scope(pick)
    if scope:
        return scope
    if '/' in str(pick.get('league') or ''):
        return 'ambiguous_league'
    if not _pick_ready_for_settlement(pick):
        return 'awaiting_game_completion'
    stat, extra = detect_stat(market), detect_extra_stat(market)
    if not stat and not extra:
        raw = pick.get('raw') if isinstance(pick.get('raw'), dict) else {}
        if (pick.get('pick_type') or pick.get('type') or raw.get('type')) in {'betbuilder','ladder','acca','lottery','big','super','kombi2','kombi3'} and any(isinstance(x,dict) for x in pick.get('leg_details') or raw.get('leg_details') or raw.get('ladder_legs') or []):
            return 'awaiting_combo_legs'
        return 'unmapped_market'
    gl = find_gamelog(pick, logs, aliases={}, log_index=index)
    if not gl:
        if verified_nonparticipation(pick, index, reviews):
            return 'confirmed_did_not_play'
        return 'no_unique_official_game'
    value = stat_value(gl, stat) if stat else extra_stat_value(gl, extra)
    line = line_of_pick(pick) if stat else extra_line_of_pick(pick, extra)
    if result_for_value(value, line, side_of_pick(pick)) == 'no_result':
        return 'missing_stat_or_line'
    return 'ready_to_settle'


def main():
    picks = [p for p in select_settlement_picks(limit=20000)
             if str(p.get('status') or p.get('result') or 'pending').lower()
             in {'', 'pending', 'open', 'unsettled', 'null', 'none'}]
    results = select_rows('prop_hunter_results', limit=None, order_by='result_id')
    closed = {r.get('pick_id') for r in results if r.get('result') in {'win', 'loss', 'push', 'void'}}
    picks = [p for p in picks if pick_id(p) not in closed]
    logs = _load_relevant_gamelogs(picks)
    index = build_log_index(logs)
    # Optional input for a local review. Never infer evidence from a missing stats row.
    try:
        reviews = json.loads(os.getenv('PH_REVIEWED_PARTICIPATION_JSON', '{}'))
    except ValueError:
        reviews = {}
    details = []
    counts = Counter()
    for p in picks:
        reason = classify(p, logs, index, reviews)
        counts[reason] += 1
        details.append({'pick_id': pick_id(p), 'source': p.get('_source_table'),
                        'date': p.get('date'), 'league': p.get('league') or p.get('sport'),
                        'player': p.get('player') or p.get('player_name'),
                        'market': p.get('market'), 'reason': reason,
                        'evidence': (verified_nonparticipation(p, index, reviews) if reason == 'confirmed_did_not_play'
                                     else evidence_context(p, index) if reason == 'no_unique_official_game'
                                     else combo_evidence(p) if reason == 'awaiting_combo_legs' else None)})
    # ─── AUTO-VOID: terminale Altlasten aufräumen ───────────────────────────
    # Picks mit einem endgültigen (nicht-wartenden) Grund, deren Spiel lange vorbei
    # ist, werden nie gradebar (DNP/verletzt, Fantasy/Season-Futures, Team-Märkte,
    # doppelte Linien). Sie bleiben sonst ewig pending und verfälschen die Statistik.
    # Nur mit PH_AUTO_VOID_STALE=1 aktiv; Karenz über PH_AUTO_VOID_DAYS (Default 3).
    TERMINAL = {
        'unsupported_season_or_fantasy_market', 'unsupported_team_or_game_market',
        'ambiguous_market_line', 'ambiguous_league', 'unmapped_market',
    }
    # Weiche terminale Gruende: nicht sofort terminal (die Gamelogs koennen noch
    # eintreffen), aber wenn ein Pick nach deutlich laengerer Karenz IMMER NOCH
    # nicht gradebar ist, ist er faktisch tot (z.B. Spieler-Mismatch, uralte
    # Ladder, fehlende Linie) und darf nicht ewig als pending haengen bleiben.
    TERMINAL_SOFT = {
        'missing_stat_or_line', 'missing_unique_gamelog',
        'no_unique_official_game',
    }
    if os.getenv('PH_AUTO_VOID_STALE', '0').lower() in {'1', 'true', 'yes', 'on'}:
        grace_days = int(os.getenv('PH_AUTO_VOID_DAYS', '3'))
        soft_grace_days = int(os.getenv('PH_AUTO_VOID_SOFT_DAYS', '7'))
        cutoff = datetime.now(timezone.utc) - timedelta(days=grace_days)
        soft_cutoff = datetime.now(timezone.utc) - timedelta(days=soft_grace_days)
        by_id = {pick_id(p): p for p in picks}
        void_rows = []
        for d in details:
            is_hard = d['reason'] in TERMINAL
            is_soft = d['reason'] in TERMINAL_SOFT
            # Missing game logs alone are not evidence of DNP or a voidable wager.
            if d['reason'] == 'no_unique_official_game':
                continue
            if not is_hard and not is_soft:
                continue
            p = by_id.get(d['pick_id'])
            if not p:
                continue
            # Spieldatum bestimmen (commence_time, sonst date) — nur alte voiden
            ref = str(p.get('commence_time') or p.get('date') or p.get('sent_date') or '')
            try:
                dt = datetime.fromisoformat(ref.replace('Z', '+00:00'))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            except (ValueError, TypeError):
                try:
                    dt = datetime.fromisoformat(str(p.get('date'))[:10]).replace(tzinfo=timezone.utc)
                except (ValueError, TypeError):
                    continue
            # Harte Gruende nach normaler Karenz, weiche erst nach langer Karenz.
            limit = cutoff if is_hard else soft_cutoff
            if dt > limit:
                continue  # noch zu frisch — in Ruhe lassen
            pid = d['pick_id']
            void_rows.append({
                'result_id': hash_key('pick', pid),
                'pick_id': pid,
                'sport': p.get('sport') or p.get('league'),
                'league': p.get('league') or p.get('sport'),
                'player_name': p.get('player_name') or p.get('player'),
                'normalized_name': norm_name(p.get('player_name') or p.get('player')),
                'market': p.get('market') or p.get('prop_type') or p.get('selection'),
                'stat_key': None, 'line': None, 'side': None, 'actual_value': None,
                'result': 'void', 'game_id': p.get('game_id') or p.get('source_game_id'),
                'settled_at': now_iso(), 'pick_raw': p,
                'result_raw': {'void_reason': d['reason'], 'auto_void': True,
                               'grace_days': grace_days},
            })
        if void_rows:
            persist_settlements(void_rows)
            vc = Counter(r['result_raw']['void_reason'] for r in void_rows)
            print(f'Auto-void: {len(void_rows)} stale picks voided reasons={dict(vc)}', flush=True)
        else:
            print('Auto-void: no stale terminal picks past grace window', flush=True)

    # ─── AUTO-VOID fuer HISTORY-KOMBIS/LADDERS ──────────────────────────────
    # select_settlement_picks liefert nur flache Singles aus Supabase. Kombis und
    # Ladders leben in picks_history.json (kombis[]) und waren fuer das Auto-Void
    # unsichtbar — eine nie gradebare Ladder (z.B. Keegan Murray, 25.10.) blieb
    # darum ewig pending. Hier dieselbe Soft-Karenz direkt auf die History-Kombis.
    if (os.getenv('PH_AUTO_VOID_STALE', '0').lower() in {'1', 'true', 'yes', 'on'}
            and os.getenv('PH_ALLOW_UNVERIFIED_COMBO_VOID', '0').lower() in {'1', 'true', 'yes', 'on'}):
        combo_grace = int(os.getenv('PH_AUTO_VOID_SOFT_DAYS', '7'))
        combo_cutoff = datetime.now(timezone.utc) - timedelta(days=combo_grace)
        try:
            hist = safe_json_load('picks_history.json', [])
            voided = 0
            for entry in hist:
                for c in entry.get('kombis', []) or []:
                    if str(c.get('result') or 'pending').lower() != 'pending':
                        continue
                    ref = str(c.get('date') or entry.get('date') or '')[:10]
                    try:
                        dt = datetime.fromisoformat(ref).replace(tzinfo=timezone.utc)
                    except (ValueError, TypeError):
                        continue
                    if dt > combo_cutoff:
                        continue
                    c['result'] = 'void'
                    c['profit'] = 0.0
                    c['settlement_invalidated'] = True
                    c['void_reason'] = 'stale_combo_never_gradeable'
                    c['settled_at'] = now_iso()
                    voided += 1
            if voided:
                safe_json_write('picks_history.json', hist)
                print(f'Auto-void combos: {voided} stale history combos voided', flush=True)
            else:
                print('Auto-void combos: none past grace window', flush=True)
        except Exception as exc:
            print(f'Auto-void combos skipped: {str(exc)[:120]}', flush=True)

    # Include the complete retained history backlog, not only selected DB picks.
    history_counts = Counter()
    history_pending = []
    hist = safe_json_load('picks_history.json', [])
    if isinstance(hist, dict):
        hist = hist.get('days') or hist.get('history') or hist.get('entries') or []
    if isinstance(hist, list):
        for entry in hist:
            if not isinstance(entry, dict):
                continue
            for group in ('picks', 'kombis'):
                items = entry.get(group) or []
                if not isinstance(items, list):
                    continue
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    state = str(item.get('result') or item.get('status') or 'pending').lower()
                    if state not in {'', 'pending', 'open', 'unsettled', 'none', 'null'}:
                        continue
                    history_counts[group] += 1
                    history_pending.append({
                        'group': group,
                        'date': item.get('date') or entry.get('date'),
                        'player': item.get('player_name') or item.get('player'),
                        'market': item.get('market') or item.get('type'),
                        'id': item.get('id') or item.get('pick_id'),
                    })
    report = {'generated_at': now_iso(), 'unresolved': len(details), 'counts': dict(counts), 'picks': details,
              'history_pending_counts': dict(history_counts),
              'history_pending_total': len(history_pending),
              'history_pending': history_pending}
    safe_json_write('prop_hunter_pending_audit.json', report)
    print(f'Pending audit: unresolved={len(details)} reasons={dict(counts)} history_pending={len(history_pending)} by_group={dict(history_counts)}', flush=True)


if __name__ == '__main__':
    main()

