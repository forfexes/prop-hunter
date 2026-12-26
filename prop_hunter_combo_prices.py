"""Keep multiplied same-game prices out of published tips and realised P/L."""
import math
import os
import re

def _estimated_same_game_allowed():
    # Opt-in: publish same-game builders with an ESTIMATED (multiplied) price,
    # clearly flagged on the card and invalidated in realised P/L, instead of
    # dropping them. Honest middle ground — the user still sees the combo but
    # knows the final quote must be checked at the book.
    return os.getenv("PH_ESTIMATED_SAME_GAME_BUILDERS", "0").strip().lower() in {"1","true","yes","on"}

def value(obj,key,default=None):
    return obj.get(key,default) if isinstance(obj,dict) else getattr(obj,key,default)

def features(obj):
    result=value(obj,'features',{})
    return result if isinstance(result,dict) else {}

def confirmed_ticket(obj):
    f=features(obj)
    # Whitespace or placeholder IDs are not bookmaker-issued receipts.
    # A contradictory "observed" marker cannot rehabilitate a product of
    # individual leg prices. These flags make a same-game or cross-game total
    # unbookable even when a stale ticket ID remains in storage.
    for marker in ('combined_quote_calculated', 'builder_odds_estimated_from_legs',
                   'acca_odds_estimated_from_legs'):
        if f.get(marker) is True or value(obj, marker) is True:
            return False
    estimated_types = {'estimated', 'derived_builder', 'calculated_from_leg_odds'}
    if (str(f.get('price_type') or '').strip().lower() in estimated_types
            or str(value(obj, 'price_type') or '').strip().lower() in estimated_types):
        return False
    return (f.get('combined_odds_observed') is True
            and bool(str(f.get('combined_quote_id') or '').strip()))

def unpriced_sgp(obj):
    if value(obj,'type') in {'single','ladder'} or confirmed_ticket(obj):
        return False
    legs=value(obj,'leg_details',[]) or []
    games=[re.sub(r'\s+',' ',str(value(x,'game','') or '').strip().lower()) for x in legs]
    # Cross-Game zuerst ausschliessen: unabhaengige Spiele, das Quoten-PRODUKT
    # ist mathematisch korrekt (keine Korrelation), also KEIN unpriced SGP —
    # auch wenn der Builder aus Einzelquoten abgeleitet wurde. Vorher hat das
    # Flag 'derived_builder'/'estimated_from_legs' unten faelschlich auch alle
    # Cross-Game-Builder invalidiert (combo_scope=cross_game wurde ignoriert).
    scope=str(value(obj,'combo_scope') or features(obj).get('combo_scope') or '').lower()
    if scope=='cross_game':
        return False
    if len(legs)>=2 and all(games) and len(set(games))==len(games):
        return False
    f=features(obj)
    if value(obj,'builder_odds_estimated_from_legs') or f.get('builder_odds_estimated_from_legs') or f.get('price_type')=='derived_builder':
        return True
    if len(legs)<2:
        return False
    # A repeated event creates an SGP component even in a mixed-match ticket.
    if not all(games) or len(set(games))==len(games):
        return False
    try:
        product=math.prod(float(value(x,'odds')) for x in legs)
        return abs(float(value(obj,'odds'))-product)<=.02
    except (TypeError,ValueError):
        return False

def calculated_combo_odds(obj):
    """Product of observed decimal leg odds; not a bookmaker combined ticket."""
    legs=value(obj,'leg_details',[]) or []
    if len(legs)<2:
        return None
    prices=[]
    for leg in legs:
        try:
            price=float(value(leg,'odds'))
        except (TypeError,ValueError,OverflowError):
            return None
        if not math.isfinite(price) or price<=1.01:
            return None
        prices.append(price)
    result=math.prod(prices)
    return result if math.isfinite(result) and result>1.01 else None



def prepare_calculated_combo(obj):
    """Attach formula analysis to Combo/Builder/Lottery without inventing EV.

    The mathematical leg-product is retained in a SEPARATE marked feature.
    Real combined ticket prices, when present, remain authoritative.
    Unknown same-game correlations never produce a fair model probability.
    """
    f=features(obj)
    # Formula diagnostics are derived from the current legs, never cached proof.
    # Preserve price-provenance flags so stale calculated odds cannot become a
    # confirmed bookmaker ticket after invalidation.
    for key in ('formula_indicative_leg_product', 'formula_joint_probability',
                'formula_fair_odds', 'formula_method', 'formula_scope',
                'formula_ev_real_ticket_only', 'formula_individual_odds_verified',
                'calculated_combined_odds'):
        f.pop(key, None)
    if str(value(obj, 'type') or '').lower() in {'single', 'longshot', 'ladder'}:
        return obj
    legs=value(obj, 'leg_details', []) or []
    if len(legs)<2:
        return obj
    from premium_joint_formula import estimate_combo
    ticket=dict(combined_odds_observed=True,
                combined_quote_id=f.get('combined_quote_id'),
                odds=value(obj,'odds')) if confirmed_ticket(obj) else None
    try:
        analysis=estimate_combo(
            legs,
            conditional_probabilities=f.get('conditional_probabilities'),
            joint_observations=f.get('joint_observations'),
            observed_ticket=ticket)
    except (TypeError, ValueError, OverflowError):
        return obj
    calculated=analysis['indicative_leg_product']
    if calculated is None:
        return obj
    f.update(formula_indicative_leg_product=calculated,
             formula_joint_probability=analysis['joint_probability'],
             formula_fair_odds=analysis['fair_model_odds'],
             formula_method=analysis['joint_probability_method'],
             formula_scope=analysis['scope'],
             formula_ev_real_ticket_only=analysis['ev_percent_using_real_ticket_only'],
             formula_individual_odds_verified=analysis['individual_prices_observed'])
    if confirmed_ticket(obj):
        return obj
    # Preserve an honest calculation preview for offline diagnostics only.
    # publishable_extra() still blocks an unbookable combined ticket.
    f.update(builder_odds_estimated_from_legs=True,
             combined_odds_observed=False, price_type='calculated_from_leg_odds',
             calculated_combined_odds=round(calculated,4))
    if isinstance(obj,dict):
        obj['features']=f
        obj['odds']=round(calculated,4)
    else:
        setattr(obj,'features',f)
        setattr(obj,'odds',round(calculated,4))
    return obj


def _published_legs(obj):
    """Check all historically used leg containers, not just leg_details.

    A combined bet mislabeled as a single or ladder must never bypass the
    global bookmaker-ticket gate.
    """
    for key in ('leg_details', 'ladder_legs', 'legs', 'picks'):
        raw = value(obj, key)
        if isinstance(raw, (list, tuple)) and raw:
            return raw
    return []


def _ladder_stages_are_individual(obj, legs):
    """One athlete, one prop market and independently observed rung prices.

    A same-player multi-stat builder is not a ladder: it requires a verified
    combined bookmaker ticket even if stored with type='ladder'.
    """
    if len(legs) < 2:
        return True
    parent = str(value(obj, 'player') or '').strip().casefold()
    players = {
        str(value(leg, 'player') or value(leg, 'player_name') or '').strip().casefold()
        for leg in legs
    }
    players.discard('')
    if len(players) > 1 or (parent and players and players != {parent}):
        return False
    if not parent and not players:
        return False

    # The ladder builder deliberately emits e.g. "10+ Points" for Over
    # 9.5. Drop the anchored rung threshold, not "+" within a stat name.
    plus_prefix = re.compile(r'^\d+(?:[.,]\d+)?\+\s+(?=\S)')

    def market_key(raw):
        # Ignore each rung's threshold while keeping the underlying prop.
        market = str(raw or '').strip().casefold()
        market = plus_prefix.sub('', market)
        market = re.sub(r'\b(?:over|under)\s*\d+(?:[.,]\d+)?', '', market)
        market = re.sub(r'\s+', ' ', market).strip(' -:')
        return market

    markets = {market_key(value(leg, 'market') or value(obj, 'market')) for leg in legs}
    markets.discard('')
    # A genuine ladder has a known, single statistical category. Unknown
    # categories cannot justify a claimed single-market multi-rung price.
    if len(markets) != 1:
        return False
    def stage_direction(leg):
        explicit = str(value(leg, 'direction') or value(obj, 'direction') or '').strip().lower()
        raw = str(value(leg, 'market') or value(obj, 'market') or '').strip().lower()
        embedded = re.search(r'\b(over|under)\b', raw)
        stated = embedded.group(1) if embedded else ''
        if plus_prefix.match(raw):
            if stated == 'under':
                return 'conflicting:under'
            stated = 'over'
        if explicit and stated and explicit != stated:
            return 'conflicting:' + explicit
        return explicit or stated
    directions = {stage_direction(leg) for leg in legs}
    directions.discard('')
    if len(directions) > 1 or any(x.startswith('conflicting:') for x in directions):
        return False
    games = {
        re.sub(r'\s+', ' ', str(value(leg, 'game') or value(obj, 'game') or '').strip().casefold())
        for leg in legs
    }
    games.discard('')
    if len(games) > 1:
        return False
    for leg in legs:
        try:
            price = float(value(leg, 'odds'))
        except (TypeError, ValueError, OverflowError):
            return False
        if not math.isfinite(price) or price <= 1:
            return False
    return True


def _formula_datetime(raw):
    from datetime import datetime, timezone
    try:
        stamp = raw if isinstance(raw, datetime) else datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return stamp.astimezone(timezone.utc) if stamp.utcoffset() is not None else None
    except (TypeError, ValueError, OverflowError):
        return None

def captured_22bet_quote(row, *, direct_payload=False, allow_cached=False):
    """Return a captured receipt timestamp for this exact, uncached observed offer."""
    book = value(row,"bookmaker")
    if (book not in ("22bet", "megapari", "betandyou") or value(row,"source") != f"{book}_linefeed"
            or value(row,"odds_observed") is not True or not value(row,"source_event_id")
            or (value(row,"cache_fallback") is True and not allow_cached)):
        return None
    raw = value(row,"raw") or {}
    if not isinstance(raw,dict) or not raw.get("player_id"):
        return None
    field = "observed_at" if direct_payload else "snapshot_ts"
    captured = _formula_datetime(value(row,field))
    return captured.isoformat() if captured else None


_DIRECT_SNAPSHOT_BOOKS = {f"{book}_direct": book
                          for book in ("draftkings", "fanduel", "bovada", "betrivers")}


def _direct_quote_identity(row, *, allow_cached=False):
    """Complete selection identity, not a timestamp shared by different offers."""
    from decimal import Decimal, InvalidOperation
    source = value(row, "source")
    book = _DIRECT_SNAPSHOT_BOOKS.get(source)
    if not book or value(row, "bookmaker") != book or value(row, "odds_observed") is not True:
        return None
    keys = ("sport", "source_event_id", "home_team", "away_team", "player_name",
            "market_key", "direction")
    labels = [str(value(row, key) or "").strip() for key in keys]
    if not all(labels) or labels[2].casefold() == labels[3].casefold() or labels[-1] not in {"over", "under"}:
        return None
    kickoff = _formula_datetime(value(row, "commence_time"))
    if not kickoff or value(row, "is_live") is True or (value(row, "cache_fallback") is True and not allow_cached):
        return None
    try:
        line = Decimal(str(value(row, "line")))
        price = Decimal(str(value(row, "odds_decimal")))
        if not line.is_finite() or not price.is_finite() or not Decimal(1) < price < Decimal(75):
            return None
    except (InvalidOperation, ValueError):
        return None
    return [source, book, *labels, kickoff.isoformat(), str(line.normalize()), str(price.normalize())]


def mark_direct_snapshot_quote(row, observed_at):
    """Record the actual observation clock of a returned response, never DB insertion."""
    captured = dict(row, odds_observed=True)
    ident = _direct_quote_identity(captured)
    observed = _formula_datetime(observed_at)
    if ident is None or observed is None or observed >= _formula_datetime(value(row, "commence_time")):
        return row
    raw = value(row, "raw")
    raw = dict(raw) if isinstance(raw, dict) else {}
    raw["direct_response_receipt_v1"] = {"selection": ident, "observed_at": observed.isoformat()}
    return dict(captured, raw=raw, snapshot_ts=observed.isoformat())


def captured_direct_snapshot_quote(row, *, allow_cached=False):
    ident = _direct_quote_identity(row, allow_cached=allow_cached)
    raw = value(row, "raw")
    proof = raw.get("direct_response_receipt_v1") if isinstance(raw, dict) else None
    if ident is None or not isinstance(proof, dict) or proof.get("selection") != ident:
        return None
    observed = _formula_datetime(proof.get("observed_at"))
    if (observed is None or observed != _formula_datetime(value(row, "snapshot_ts"))
            or observed >= _formula_datetime(value(row, "commence_time"))):
        return None
    return observed.isoformat()


def verified_snapshot_observation(row, now, max_age_hours=12):
    """Original receipt for an exact, pregame snapshot, not its database/cache time.

    Cached receipts may support an individual historical price within the owner's
    cap. This does not enable cached formula legs: their existing stricter gate
    still rejects cache_fallback and receipts older than two hours.
    """
    from datetime import timedelta
    clock = _formula_datetime(now)
    kickoff = _formula_datetime(value(row, "commence_time"))
    if (clock is None or kickoff is None or kickoff <= clock
            or value(row, "is_live") is True or value(row, "odds_observed") is not True):
        return None
    try:
        age_limit = float(max_age_hours)
        if not math.isfinite(age_limit) or age_limit < 0:
            return None
        limit = timedelta(hours=min(12.0, age_limit))
        price, line = float(value(row, "odds_decimal")), float(value(row, "line"))
        if not (math.isfinite(price) and 1 < price < 75 and math.isfinite(line) and line >= 0):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    if (not all(str(value(row, key) or "").strip() for key in
                ("source_event_id", "player_name", "market_key", "home_team", "away_team"))
            or str(value(row, "home_team")).strip().casefold() == str(value(row, "away_team")).strip().casefold()
            or value(row, "direction") not in {"over", "under"}):
        return None
    stamp = captured_22bet_quote(row, allow_cached=True) or captured_direct_snapshot_quote(row, allow_cached=True)
    observed = _formula_datetime(stamp)
    if observed is None or observed > clock or observed >= kickoff or clock - observed > limit:
        return None
    return observed.isoformat()


def verified_cached_oddsapi_payload(data, event_id, home, away, kickoff, now):
    """Filter a reused Odds API response by its original market update clocks."""
    from datetime import timedelta
    if not isinstance(data, dict) or str(data.get("id") or "") != str(event_id or ""):
        return None
    start, clock = _formula_datetime(kickoff), _formula_datetime(now)
    if (start is None or clock is None or start <= clock
            or _formula_datetime(data.get("commence_time")) != start
            or data.get("home_team") != home or data.get("away_team") != away):
        return None
    bookmakers = []
    for book in data.get("bookmakers") or []:
        if not isinstance(book, dict):
            continue
        markets = []
        for market in book.get("markets") or []:
            if not isinstance(market, dict):
                continue
            observed = _formula_datetime(market.get("last_update"))
            if (observed is not None and observed <= clock and observed < start
                    and clock - observed <= timedelta(hours=12)):
                markets.append(market)
        if markets:
            bookmakers.append(dict(book, markets=markets))
    if not bookmakers:
        return None
    return dict(data, bookmakers=bookmakers, _ph_cache_fallback=True)


def _explicit_formula_legs(obj, *, now=None, rejection=None):
    """Recheck exact per-leg identities, quote and clock; never inherit parent price."""
    def deny(reason):
        if rejection is not None:
            rejection.append(reason)
        return None

    kind = str(value(obj, "type", "") or "").strip().lower()
    if kind not in {"builder","betbuilder","cross","cross_mix","kombi","kombi2","kombi3","combo"}:
        return deny("unsupported_format")
    f = features(obj)
    if (confirmed_ticket(obj) or f.get("combined_odds_observed") is True
            or value(obj, "combined_odds_observed") is True
            or f.get("combined_quote_id") or value(obj, "combined_quote_id")):
        return deny("combined_ticket_marker")
    legs = list(value(obj, "leg_details") or [])
    if not 2 <= len(legs) <= 12:
        return deny("invalid_leg_count")
    from premium_joint_formula import estimate_combo
    try:
        report = estimate_combo(legs)
    except (ValueError, TypeError, OverflowError):
        return deny("invalid_formula_input")
    if not report["individual_prices_observed"]:
        return deny("individual_quote_unverified")
    identities = set()
    fixtures = set()
    fixture_clocks = {}
    fixture_ids = {}
    event_ids_by_fixture = {}
    leagues = set()
    books = set()
    for leg in legs:
        lf = features(leg)
        clean = lambda x: " ".join(str(x or "").casefold().split())
        player = clean(value(leg, "player"))
        market = clean(value(leg, "market"))
        sport = clean(value(leg, "sport"))
        sport = {"basketball_nba": "nba", "icehockey_nhl": "nhl",
                 "americanfootball_nfl": "nfl"}.get(sport, sport)
        side = clean(value(leg, "direction"))
        book = clean(value(leg, "bookmaker") or lf.get("bookmaker"))
        if (not all((player, market, sport, book)) or side not in {"over","under","yes","no"}
                or book in {"unknown", "model", "estimated", "synthetic", "calculated", "n/a", "none"}
                or (lf.get("bookmaker") and clean(lf["bookmaker"]) != book)):
            return deny("invalid_selection_or_book")
        game = clean(value(leg, "game") or value(leg, "match"))
        pair = re.split(r"\s+(?:@|vs\.?|v\.)\s+", game)
        stamp = _formula_datetime(value(leg, "commence_time"))
        if len(pair) != 2 or not all(pair) or pair[0] == pair[1] or stamp is None:
            return deny("fixture_or_kickoff_missing")
        # The Odds API market-level clock is not an individual outcome receipt.
        # No provider-native exact outcome receipt contract is registered here yet.
        if clean(value(leg, "source") or lf.get("source")) == "the_odds_api":
            return deny("quote_receipt_missing_or_invalid")
        receipt = _formula_datetime(value(leg, "quote_observed_at") or lf.get("quote_observed_at"))
        if (receipt is None or receipt >= stamp or not clean(value(leg, "source") or lf.get("source"))
                or lf.get("cache_fallback") is True):
            return deny("quote_receipt_missing_or_invalid")
        if now is not None:
            from datetime import timedelta
            if stamp <= now or receipt > now or now-receipt > timedelta(hours=2):
                return deny("stale_or_started")
        fixture = (sport, tuple(sorted(pair)))
        if fixture in fixture_clocks and fixture_clocks[fixture] != stamp:
            return deny("fixture_kickoff_conflict")
        fixture_clocks[fixture] = stamp
        event = clean(value(leg, "event_id") or value(leg,"source_event_id"))
        if event and event in fixture_ids and fixture_ids[event] != fixture:
            return deny("event_fixture_conflict")
        if event:
            if fixture in event_ids_by_fixture and event_ids_by_fixture[fixture] != event:
                return deny("fixture_event_conflict")
            fixture_ids[event] = fixture
            event_ids_by_fixture[fixture] = event
        # Normalize selection display suffixes before identifying a duplicate.
        market = re.sub(r"\b(?:over|under)\s*[+-]?\d+(?:[.,]\d+)?\s*$","",market).strip()
        market = re.sub(r"^\d+(?:[.,]\d+)?\+\s+", "", market)
        identity = (fixture, player, market, side, str(value(leg, "point")))
        if not market or identity in identities:
            return deny("duplicate_or_empty_selection")
        identities.add(identity)
        fixtures.add(fixture)
        leagues.add(sport)
        books.add(book)
    if len(leagues) != 1 or len(books) != 1:
        return deny("mixed_league_or_book")
    scope = "same_game" if len(fixtures) == 1 else "cross_game" if len(fixtures) == len(legs) else ""
    declared = str(value(obj,"combo_scope") or f.get("combo_scope") or "").strip().lower()
    if not scope or (declared and declared != scope):
        return deny("scope_conflict")
    if scope == "same_game" and (kind not in {"builder","betbuilder"}
                                 or not leagues <= {"nba","wnba","nfl","nhl","mlb"}):
        return deny("unsupported_same_game")
    if scope == "cross_game" and (declared != "cross_game" and kind not in {"cross","cross_mix"}):
        return deny("cross_scope_missing")
    return report["indicative_leg_product"], scope


def formula_reentry_rejection(obj):
    """Fixed reason for the exact production quote eligibility, or None."""
    rejection = []
    _explicit_formula_legs(obj, rejection=rejection)
    return rejection[0] if rejection else None


def calculated_combo_quote(obj):
    """Explicitly observed component-price product; never a bookmaker ticket."""
    formula = _explicit_formula_legs(obj)
    return formula[0] if formula else None


def current_formula_quote(obj, now):
    """Publication-only quote that also checks every leg is still pre-match."""
    formula = _explicit_formula_legs(obj, now=now)
    return formula[0] if formula else None

_SETTLED_LEG = {"win", "won", "loss", "lost", "push"}


def archived_formula_settlement(obj):
    """Prove a SENT formula card may show its archived quote next to results.

    Returns ``(settlement, None)`` or ``(None, reason)``. The archived formula
    quote is the product of the legs' own pre-match receipts (identity, book,
    fixture and receipt time are re-verified WITHOUT the 'still pre-match'
    clock, because the games are over). It is never a bookmaker ticket and is
    never guessed: every leg must also carry its own verified result, and the
    quote that was shown on the card must still equal the archived product.
    """
    def deny(reason):
        return None, reason

    formula = _explicit_formula_legs(obj)
    if formula is None:
        return deny("archived_formula_legs_unverified")
    product, scope = formula
    shown = value(obj, "odds")
    try:
        if shown is not None and abs(float(shown) - product) > .02:
            return deny("shown_quote_differs_from_archive")
        for key in ("calculated_combined_odds", "formula_indicative_leg_product"):
            stored = features(obj).get(key)
            if stored is not None and abs(float(stored) - product) > .02:
                return deny("stored_formula_quote_differs")
    except (TypeError, ValueError, OverflowError):
        return deny("quote_not_numeric")
    ticket = str(value(obj, "result") or "").strip().lower()
    if ticket not in _SETTLED_LEG | {"void"}:
        return deny("ticket_not_settled")
    results = []
    for leg in value(obj, "leg_details") or []:
        state = str(value(leg, "result") or "").strip().lower()
        if state in _SETTLED_LEG:
            try:
                if not math.isfinite(float(value(leg, "actual_value"))):
                    return deny("leg_actual_missing")
            except (TypeError, ValueError, OverflowError):
                return deny("leg_actual_missing")
            # An old closed touchdown result (possibly from a synthetic zero) is never re-used
            # as archive evidence: the leg must carry the explicit read-time touchdown proof.
            from prop_hunter_td_parse import receipt_problem, td_market
            if td_market(leg if isinstance(leg, dict) else getattr(leg, "__dict__", {})):
                problem = receipt_problem(leg if isinstance(leg, dict) else getattr(leg, "__dict__", {}),
                                          value(leg, "settlement_td_receipt_v1"))
                if problem:
                    return deny("nfl_td_leg_unproven")
        elif state == "void":
            if str(value(leg, "void_reason") or "").lower() not in {"dnp", "did_not_play"}:
                return deny("leg_void_unexplained")
        elif (ticket == "loss" and state in {"", "pending", "open"}
              and value(leg, "actual_value") is None and _decisive_loss_proven(obj)):
            # A ticket already lost on a verified leg may still have legs without
            # official evidence. They stay visibly OPEN: never guessed, never DNP.
            state = "open"
        else:
            return deny("leg_result_missing")
        results.append(state)
    return {"quote": product, "scope": scope, "leg_results": results, "ticket": ticket}, None


def _decisive_loss_proven(obj):
    decisive = value(obj, "settlement_decisive_leg")
    if (not isinstance(decisive, dict)
            or not str(decisive.get("result_id") or "").strip()
            or not str(decisive.get("official_game_id") or "").strip()):
        return False
    fixture = decisive.get("fixture")
    if (not isinstance(fixture, (list, tuple)) or len(fixture) != 2
            or not all(isinstance(x, str) and x.strip() for x in fixture)):
        return False
    # An unrelated result ID and finite number are not decisive evidence.
    # Bind the receipt to exactly one losing selection from this archive.
    def finite(raw):
        if isinstance(raw, bool):
            return None
        try:
            num = float(raw)
            return num if math.isfinite(num) else None
        except (TypeError, ValueError, OverflowError):
            return None

    actual = finite(decisive.get("actual_value"))
    line = finite(decisive.get("line"))
    side = decisive.get("side")
    if actual is None or line is None or side not in {"over", "under", "yes", "no"}:
        return False
    if (side == "over" and not actual < line
            or side == "under" and not actual > line
            or side == "yes" and actual != 0
            or side == "no" and actual != 1):
        return False
    matching = []
    for leg in value(obj, "leg_details") or []:
        if str(value(leg, "result") or "").strip().lower() not in {"loss", "lost"}:
            continue
        if (value(leg, "player") != decisive.get("player")
                or value(leg, "market") != decisive.get("market")
                or value(leg, "direction") != side
                or finite(value(leg, "actual_value")) != actual):
            continue
        leg_line = next((finite(value(leg, key)) for key in ("line", "point", "prop_line", "threshold")
                         if finite(value(leg, key)) is not None), None)
        if leg_line != line:
            continue
        raw = value(leg, "raw") or {}
        raw = raw if isinstance(raw, dict) else {}
        event = str(value(leg, "event_id") or value(leg, "game_id") or value(leg, "source_game_id")
                    or raw.get("source_event_id") or raw.get("event_id") or "").strip()
        date = str(value(leg, "sent_date") or value(leg, "date") or raw.get("sent_date")
                   or raw.get("date") or value(leg, "created_at") or "")[:10]
        if not date:
            kickoff = _formula_datetime(value(leg, "commence_time") or raw.get("commence_time"))
            date = kickoff.date().isoformat() if kickoff else ""
        if (date, event) != tuple(fixture):
            continue
        # Reporter-only rows also carry their exact IDs on the leg; ordinary
        # rows bind via the decisive receipt generated by the same reporter.
        if any(value(leg, field) not in (None, "", decisive[key]) for field, key in (
                ("settlement_result_id", "result_id"), ("settlement_official_game_id", "official_game_id"))):
            continue
        matching.append(leg)
    return len(matching) == 1


def publishable_tip(obj):
    """Allow explicitly labelled formula tips without accepting them as tickets."""
    return calculated_combo_quote(obj) is not None or publishable_extra(obj)


def publishable_extra(obj):
    """Never present an unverified multi-leg product as a bookmaker quote.

    Includes deliberately misclassified Single/Longshot/Ladder picks. Genuine
    one-player ladders have separate observed rung prices, not a multiplied
    combined price; all other multi-leg tickets require their actual receipt.
    """
    kind = str(value(obj, 'type') or '').strip().lower()
    legs = _published_legs(obj)
    if kind in {'single', 'longshot'}:
        return len(legs) <= 1
    if kind == 'ladder':
        return _ladder_stages_are_individual(obj, legs)
    if not confirmed_ticket(obj):
        return False
    try:
        price = float(value(obj, 'odds'))
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(price) and price > 1


def quote_withdrawal_reason(ticket):
    legs=value(ticket,'leg_details',[]) or []
    games=[re.sub(r'\s+',' ',str(value(x,'game','') or '').strip().lower()) for x in legs]
    if len(games)>=2 and all(games):
        scope='Cross-Game-' if len(set(games))==len(games) else 'Same-Game-'
    else:
        scope='Kombi-'
    return scope+'Gesamtquote nur aus Einzelquoten berechnet; keine bestätigte Buchmacherquote'

def invalidate_unpriced_combo(ticket):
    if ticket.get('calculated_display_quote') is not None:
        return False
    if ticket.get('quote_invalidated'):
        # Migrate only our old generic reason; preserve other incident evidence
        # and original result/profit. This does not reinstate withdrawn tips.
        old='Same-Game-Gesamtquote nur aus Einzelquoten berechnet; keine bestätigte Buchmacherquote'
        if ticket.get('quote_invalidation_reason')==old and unpriced_sgp(ticket):
            reason=quote_withdrawal_reason(ticket)
            if reason!=old:
                ticket['quote_invalidation_reason']=reason
                return True
        return False
    # Publishing without a combined quote is allowed; do not retroactively
    # withdraw otherwise valid selections solely for this missing quote.
    # Previously withdrawn records are left untouched by the branch above.
    if publishable_extra(ticket) or not unpriced_sgp(ticket):
        return False
    ticket['quote_original_result']=ticket.get('result')
    ticket['quote_original_profit']=ticket.get('profit')
    ticket.update(quote_invalidated=True,settlement_invalidated=True,
        quote_invalidation_reason=quote_withdrawal_reason(ticket),
        result='withdrawn',status='withdrawn',profit=None,actual_value=None)
    return True


def publishable_extra_reason(obj):
    """Explain price-scope rejection without relaxing the safety gate."""
    if publishable_extra(obj):
        return "accepted"
    if unpriced_sgp(obj):
        return "same_game_unverified_combined_price"
    legs=value(obj,"leg_details",[]) or []
    if len(legs)<2:
        return "missing_or_single_leg_details"
    games=[re.sub(r"\s+"," ",str(value(x,"game","") or "").strip().lower()) for x in legs]
    if not all(games):
        return "missing_event_identity"
    if len(set(games))<len(games):
        return "same_game_missing_confirmed_quote"
    return "cross_game_missing_confirmed_quote"


def formula_card_metadata(obj):
    """Display-only contract for a calculated ticket, never a settlement price.

    Only verified leg-price products and identified fixtures qualify.
    No bookable ticket, cash profit, or bookmaker EV is implied.
    """
    kind=str(value(obj, "type") or "").strip().lower()
    if kind not in {"kombi","kombi2","kombi3","combo","cross","cross_mix",
                    "big","super","lottery","builder","betbuilder"}:
        return None
    f=features(obj)
    if confirmed_ticket(obj):
        return None
    # Revalidate the current legs rather than trusting cached formula markers.
    # A changed or removed leg must never inherit a previously approved card.
    from premium_joint_formula import estimate_combo
    try:
        analysis=estimate_combo(value(obj, "leg_details") or [],
            conditional_probabilities=f.get("conditional_probabilities"),
            joint_observations=f.get("joint_observations"))
    except (TypeError,ValueError,OverflowError):
        return None
    if analysis["individual_prices_observed"] is not True:
        return None
    if analysis["scope"] not in {"separate_games_independence_assumed",
                                  "shared_game_correlated"}:
        return None
    quote=analysis["indicative_leg_product"]
    if quote is None or not math.isfinite(quote) or quote<=1:
        return None
    return {"display_quote":quote,"label":"BERECHNET – KEINE BUCHMACHERQUOTE",
            "price_type":"calculated_from_leg_odds","settle_as_bookmaker_ticket":False,
            "bookmaker_ev":None,"realised_profit":None}


def analyse_formula_candidates(candidates):
    """One pass: compute every extra, then partition without changing live P/L.
    A calculated-only candidate is not an observed ticket. Keep it separately
    for model-card QA; it must never enter ordinary settlement/history.
    """
    from collections import Counter
    accepted, deferred = [], []
    reasons = Counter()
    verified_formula = 0
    formula_card_ready = 0
    for candidate in candidates:
        candidate = prepare_calculated_combo(candidate)
        if features(candidate).get("formula_individual_odds_verified") is True:
            verified_formula += 1
        if publishable_extra(candidate):
            accepted.append(candidate)
        else:
            deferred.append(candidate)
            if formula_card_metadata(candidate) is not None:
                formula_card_ready += 1
            reasons[publishable_extra_reason(candidate)] += 1
    return accepted, deferred, {"total":len(accepted)+len(deferred),
        "accepted":len(accepted),"offline_unbookable":len(deferred),
        "verified_leg_formulas":verified_formula,"formula_card_ready":formula_card_ready,"reasons":dict(reasons)}


def isolated_formula_qa():
    """Formula pictures are explicit disconnected dry-run artifacts only."""
    return (os.getenv("PH_NBA_FORMULA_OFFLINE_QA") == "1"
            and os.getenv("PH_NBA_OWNER_ORIGINALS") == "1"
            and not any(os.getenv(k) for k in ("TELEGRAM_TOKEN", "TELEGRAM_BOT_TOKEN",
                        "TELEGRAM_CHAT_ID", "TG_BOT_TOKEN", "TG_TOKEN", "TG_CHAT")))


def render_formula_previews(candidates, output_dir, renderer):
    """Render verified formula cards separately, never return publishable picks."""
    from pathlib import Path
    if not isolated_formula_qa():
        return 0
    directory=Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    count=0
    for candidate in candidates:
        if formula_card_metadata(candidate) is None:
            continue
        png=renderer(candidate, formula_preview=True)
        if isinstance(png, bytes) and png.startswith(bytes((137,80,78,71,13,10,26,10))):
            count+=1
            (directory / f"formula-qa-{count:03}.png").write_bytes(png)
    return count
