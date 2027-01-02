#!/usr/bin/env python3
"""PROP HUNTER V13.9.2 hardened compatibility entrypoint.

This thin entrypoint loads the verified V13.9.1 core into this module namespace and
applies the V13.9.2 safety/source/settlement changes.  Keeping the core separate
lets GitHub reuse the already committed verified blob while preserving one public
``prophunter`` module for imports and Actions.
"""
from pathlib import Path as _PatchPath

_core_path = _PatchPath(__file__).with_name("prophunter_core_1391.py")
_core_source = _core_path.read_text(encoding="utf-8")
# Load the verified core without executing its CLI tail; keep this module's real
# __name__ so Pydantic resolves postponed annotations against the correct module.
_core_source = _core_source.rsplit('if __name__=="__main__":', 1)[0]
exec(compile(_core_source, str(_core_path), "exec"), globals(), globals())

# ---------------------------------------------------------------------------
# V13.9.2 HARDENED SOURCES + SETTLEMENT
# ---------------------------------------------------------------------------
PH_RUNTIME_VERSION = "13.9.2-HARDENED-SOURCES-SETTLEMENT"
BDL_PROPS_ENABLED = str(os.getenv("PH_BDL_PROPS_ENABLED", "0")).lower() in {"1", "true", "yes", "on"}
SPORTSGAMEODDS_KEY = (
    os.environ.get("SPORTSGAMEODDS_KEY", "")
    or os.environ.get("SPORTSGAMEODDS_API_KEY", "")
    or os.environ.get("SPORTS_GAME_ODDS_KEY", "")
).strip()

# The Odds API player props remain eventwise at /events/{eid}/odds.


class HistoricalPick(BaseModel):
    date: str
    player: str
    team: str
    market: str
    sport: str
    odds: float
    stake: float
    direction: Optional[str] = None
    probability: Optional[float] = None
    dedup_key: str
    point: Optional[float] = None
    line: Optional[float] = None
    game: Optional[str] = None
    game_id: Optional[str] = None
    event_id: Optional[str] = None
    commence_time: Optional[str] = None
    bookmaker: Optional[str] = None
    source: Optional[str] = None
    raw: dict = Field(default_factory=dict)
    result: Optional[str] = "pending"
    profit: Optional[float] = None
    closing_odds: Optional[float] = None
    clv_pct: Optional[float] = None
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


def fetch_snapshot_props(sport_filter=None) -> list:
    """Read recent sportsbook snapshots from Supabase.

    Only rows with an actually observed decimal price are converted into sportsbook
    Props. Pick'em/fantasy rows without a standalone price stay in the database for
    analysis but are never disguised as @1.85 bets.
    """
    from prop_hunter_shared_utils import snapshot_supabase_client
    c = snapshot_supabase_client()
    if c is None:
        return []
    out = []
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=18)).isoformat()
        res = c.table("prop_hunter_prop_snapshots").select(
            "sport,league,source_event_id,player_name,market,market_key,direction,line,odds_decimal,commence_time,created_at,home_team,away_team,bookmaker,source"
        ).gte("created_at", cutoff).limit(5000).execute()
        snapshot_rows = list(res.data or [])
        try:
            from prop_hunter_market_intelligence import movement_index, market_key as _mi_key, consensus_count
            _movement = movement_index(snapshot_rows)
        except Exception as exc:
            log.warning("line movement unavailable: %s", exc)
            _movement = {}
            _mi_key = lambda row: ()
            consensus_count = lambda row, rows: 0
        emoji_map = {"NBA":"🏀","WNBA":"🏀","MLB":"⚾","NFL":"🏈","NHL":"🏒","NCAAB":"🏀","NCAAF":"🏈"}
        SEASON_MARKERS = ("season", "futures", "to win", "mvp", "champion", "award",
                          "regular season", "playoff", "total wins", "make the",
                          "division", "conference", "over/under wins")
        now_month = datetime.now(timezone.utc).month
        active_sports = {"MLB", "WNBA", "NCAAF"}
        if now_month >= 9 or now_month <= 2:
            active_sports |= {"NFL", "NBA", "NHL", "NCAAB"}
        if 4 <= now_month <= 6:
            active_sports |= {"NBA", "NHL"}

        for r in snapshot_rows:
            odds = r.get("odds_decimal")
            line = r.get("line")
            player = r.get("player_name")
            market = r.get("market")
            sport = (r.get("sport") or r.get("league") or "").upper()
            if not (player and market and line is not None):
                continue
            if sport_filter and sport_filter.lower() not in sport.lower():
                continue
            if any(m in market.lower() for m in SEASON_MARKERS):
                continue
            if sport and sport not in active_sports:
                continue
            try:
                if float(line) > 100 and sport not in ("MLB", "NFL"):
                    continue
                odds_val = float(odds)
            except Exception:
                continue
            if not (1.01 < odds_val < 50):
                continue
            book = str(r.get("bookmaker") or r.get("source") or "").strip().lower()
            if not book:
                continue
            observed_direction = str(r.get("direction") or "").lower().strip()
            from types import SimpleNamespace
            special = _basket_binary_special(SimpleNamespace(sport=sport, market=market))
            binary_key = {
                "player_double_double": "double double", "double_double": "double double",
                "player_triple_double": "triple double", "triple_double": "triple double",
            }.get(str(r.get("market_key") or "").strip().lower())
            if sport in {"NBA", "WNBA"} and (special or binary_key):
                # Never infer Yes from a missing or opposite stored side.
                # Explicit Over 0.5 denotes the same binary achievement.
                if (not special or (binary_key and special[0] != binary_key)
                        or special[1].startswith(("no", "under"))
                        or observed_direction not in {"yes", "over"}
                        or float(line) != 0.5):
                    continue
            elif observed_direction not in {"over", "under"}:
                observed_direction = "under" if "under" in market.lower() else "over"
            try:
                ct = None
                if r.get("commence_time"):
                    try:
                        ct = datetime.fromisoformat(str(r.get("commence_time")).replace("Z", "+00:00"))
                    except Exception:
                        ct = None
                out.append(Prop(
                    player=player,
                    market=market,
                    odds=odds_val,
                    point=float(line),
                    sport=sport,
                    emoji=emoji_map.get(sport, "🎯"),
                    game=f"{r.get('away_team','')} @ {r.get('home_team','')}",
                    home=r.get("home_team") or None,
                    away=r.get("away_team") or None,
                    commence_time=ct,
                    direction=observed_direction,
                    enrichment=f"src:{book}",
                    features={
                        "odds_observed": True,
                        "price_type": "bookmaker",
                        "bookmaker": book,
                        "source": r.get("source") or book,
                        "source_event_id": r.get("source_event_id"),
                        "commence_time": r.get("commence_time"),
                        "home_team": r.get("home_team"),
                        "away_team": r.get("away_team"),
                        "consensus_sources": consensus_count(r, snapshot_rows),
                        **(_movement.get(_mi_key(r), {}) or {}),
                    },
                ))
            except Exception:
                continue
        if out:
            log.info("Snapshot sportsbook props (Supabase): %d", len(out))
    except Exception as e:
        log.warning("snapshot props: %s", e)
    return out


_fetch_bdl_props_1391 = fetch_bdl_props
def fetch_bdl_props(sport="nba"):
    if not BDL_KEY or not BDL_PROPS_ENABLED:
        return {}
    return _fetch_bdl_props_1391(sport)


def extract_props_from_data(data,mkey,label,min_pt,min_odds,sport,emoji,home,away,ct_iso):
    """Normalize The Odds API rows while preserving a real, placeable book price."""
    agg={}
    binary_ddtd = mkey in {"player_double_double", "player_triple_double"}
    from prop_hunter_combo_prices import _formula_datetime
    cached=data.get("_ph_cache_fallback") is True
    for bm in data.get("bookmakers",[]):
        bk=str(bm.get("key","") or "").lower()
        for mkt in bm.get("markets",[]):
            if mkt.get("key")!=mkey:
                continue
            receipt=_formula_datetime(mkt.get("last_update"))
            if cached:
                now=datetime.now(timezone.utc); kickoff=_formula_datetime(ct_iso)
                if receipt is None or kickoff is None or receipt>now or receipt>=kickoff or now-receipt>timedelta(hours=12):
                    continue
            for o in mkt.get("outcomes",[]):
                desc=o.get("description","") or ""
                nf=o.get("name","") or ""
                pt=o.get("point")
                price=o.get("price",0)
                if nf in {"Over","Under","Yes","No",""}:
                    pl,ot=desc,nf
                else:
                    pl,ot=nf,desc
                if not pl or pl in {"Over","Under","Yes","No",""}:
                    continue
                # Binary achievements are explicitly Yes/No, not numeric or
                # unnamed outcomes. Do not let an ambiguous price displace Yes.
                if binary_ddtd and ot not in {"Yes", "No"}:
                    continue
                if min_pt and pt is not None and pt<min_pt:
                    continue
                try:
                    price=float(price)
                except Exception:
                    continue
                if price<=1:
                    continue
                k=f"{pl}|{pt if pt is not None else ''}"
                rec=agg.setdefault(k,{"player":pl,"point":pt,"prices":[],"po":None,"pu":None})
                if bk==SHARP_BOOK:
                    if ot in ("Over","Yes"):
                        rec["po"]=price
                    elif ot in ("Under","No"):
                        rec["pu"]=price
                if ot in ("Over","Yes") or ot=="":
                    rec["prices"].append((price,bk,receipt))
    out=[]
    ct=None
    if ct_iso:
        try:
            ct=datetime.fromisoformat(ct_iso.replace("Z","+00:00"))
        except Exception:
            pass
    for rec in agg.values():
        prices=[x for x in rec["prices"] if x[0]>1 and x[1]]
        if not prices:
            continue
        best_price,best_book,receipt=max(prices,key=lambda x:x[0])
        if best_price<min_odds:
            continue
        fair=no_vig(rec["po"],rec["pu"]) if rec["po"] and rec["pu"] else None
        feats={
            "odds_observed":True,
            "price_type":"bookmaker",
            "bookmaker":best_book,
            "source":"the_odds_api",
            "source_event_id": str(data.get("id") or data.get("event_id") or ""),
            "commence_time": ct_iso or "",
            "home_team": home,
            "away_team": away,
        }
        if cached:
            feats["cache_fallback"]=True
        if receipt is not None:
            # The provider timestamps the entire market, not this specific outcome.
            feats["market_observed_at"]=receipt.isoformat()
            if cached:
                # Existing individual cache gate uses the original market clock;
                # cached formula legs are rejected independently.
                feats["quote_observed_at"]=receipt.isoformat()
        if fair is not None:
            feats["fair_prob"]=fair
        # Every retained DD/TD offer above is explicitly Yes. Keep that side
        # paired with the selected price; other market shapes stay unchanged.
        extra = {"direction": "yes"} if binary_ddtd else {}
        out.append(Prop(
            player=rec["player"],market=label,odds=round(best_price,2),point=rec["point"],
            sport=sport,emoji=emoji,game=f"{away} @ {home}",home=home,away=away,
            commence_time=ct,pinnacle_odds=rec["po"],pinnacle_opp_odds=rec["pu"],features=feats,**extra
        ))
    return out


def sb_insert(row):
    """Persist a posted single to the canonical pick table, with legacy fallback."""
    sb=_get_sb()
    if not sb:
        return
    src=dict(row or {})
    line=src.get("line") if src.get("line") is not None else src.get("point")
    player=src.get("player") or src.get("player_name")
    market=src.get("market")
    direction=src.get("direction")
    probability=src.get("probability")
    odds=src.get("odds")
    canonical={
        "pick_key": src.get("dedup_key"),
        "dedup_key": src.get("dedup_key"),
        "date": src.get("date"),
        "sent_date": src.get("date"),
        "created_at": src.get("created_at"),
        "sport": src.get("sport"),
        "league": src.get("league") or src.get("sport"),
        "game_id": src.get("game_id") or src.get("event_id"),
        "source_game_id": src.get("game_id") or src.get("event_id"),
        "event_id": src.get("event_id") or src.get("game_id"),
        "player": player,
        "player_name": player,
        "team": src.get("team"),
        "market": market,
        "prop_type": market,
        "market_key": market,
        "selection": market,
        "side": direction,
        "direction": direction,
        "line": line,
        "prop_line": line,
        "odds": odds,
        "odds_decimal": odds,
        "bookmaker": src.get("bookmaker"),
        "book": src.get("bookmaker"),
        "source": src.get("source"),
        "probability": probability,
        "prob": probability,
        "stake": src.get("stake"),
        "pick_type": src.get("pick_type") or src.get("type") or "single",
        "category": src.get("category"),
        "result": src.get("result") or "pending",
        "status": src.get("result") or "pending",
        "features": src.get("features") or {},
        "legs": src.get("legs") or [],
        "leg_details": src.get("leg_details") or src.get("ladder_legs") or [],
        "raw": src.get("raw") or {},
    }
    canonical={k:v for k,v in canonical.items() if v is not None}
    # Idempotent persistence: repeated public verification runs must not create
    # duplicate canonical picks for the same card/event/book.
    try:
        q=(sb.table("prop_hunter_picks").select("id").eq("date",canonical.get("date")).eq("dedup_key",canonical.get("dedup_key")))
        if canonical.get("event_id"):
            q=q.eq("event_id",canonical.get("event_id"))
        if canonical.get("bookmaker"):
            q=q.eq("bookmaker",canonical.get("bookmaker"))
        existing=q.limit(1).execute()
        if existing.data:
            return
    except Exception as e:
        log.warning("canonical duplicate precheck failed; continuing with insert: %s", e)
    try:
        sb.table("prop_hunter_picks").insert(canonical).execute()
        return
    except Exception as e:
        low=str(e).lower()
        if "duplicate key" in low or "23505" in low or "already exists" in low:
            return
        log.warning("canonical prop_hunter_picks insert failed; using legacy fallback: %s", e)

    # Legacy fallback keeps settlement alive if the canonical table is temporarily unavailable.
    safe={k:v for k,v in src.items() if k not in ("closing_odds","clv_pct","features")}
    for _ in range(8):
        try:
            sb.table("prop_picks").insert(safe).execute()
            return
        except Exception as e:
            msg=str(e); low=msg.lower()
            if "duplicate key" in low or "23505" in low or "already exists" in low:
                return
            m=re.search(r"Could not find the '([^']+)' column", msg)
            if m and m.group(1) in safe:
                missing=m.group(1)
                log.warning("prop_picks schema missing %s; retry without it", missing)
                safe={k:v for k,v in safe.items() if k != missing}
                continue
            log.warning("legacy prop_picks fallback failed: %s", e)
            return


def _confirmed_formula_display_quote(pick, sent, index):
    """Recover the existing display-only formula contract after an exact photo send.

    This is not a publication gate: the normal send has already verified its
    real individual quotes, fixture and owner image. Never upgrade uncertain,
    synthetic or confirmed bookmaker tickets into the formula history path.
    """
    from prop_hunter_combo_prices import calculated_combo_quote

    def encode(value):
        def clean(item):
            if item is None or type(item) in (str, int, float, bool):
                return item
            if isinstance(item, datetime):
                return str(item)  # identical to the existing photo snapshot
            if type(item) is list:
                return [clean(x) for x in item]
            if type(item) is dict and all(type(k) is str for k in item):
                return {k: clean(v) for k,v in item.items()}
            raise TypeError("unsupported snapshot value")
        return json.dumps(clean(value), sort_keys=True, allow_nan=False)

    def value(obj,key):
        return obj.get(key) if isinstance(obj,dict) else getattr(obj,key,None)

    try:
        quote = calculated_combo_quote(pick)
        if quote is None or not isinstance(sent,dict):
            return None
        if (type(sent.get("message_id")) is not int or sent["message_id"] <= 0
                or sent.get("media_type") != "photo" or sent.get("kind") != pick.type
                or sent.get("single_indices") != [] or sent.get("include_singles") is not False
                or type(sent.get("combo_indices")) is not list or len(sent["combo_indices"]) != 1
                or type(sent["combo_indices"][0]) is not int or sent["combo_indices"][0] != index):
            return None
        snapshot=sent.get("image_pick")
        if not isinstance(snapshot,dict) or calculated_combo_quote(snapshot) != quote:
            return None
        for obj in (pick,snapshot):
            f=value(obj,"features")
            if (not isinstance(f,dict) or f.get("price_type") != "calculated_from_leg_odds"
                    or f.get("builder_odds_estimated_from_legs") is not True
                    or f.get("combined_odds_observed") is not False
                    or f.get("combined_quote_id") not in (None,"")
                    or type(value(obj,"stake")) not in (int,float) or value(obj,"stake") != 0
                    or type(value(obj,"odds")) not in (int,float) or value(obj,"odds") != quote
                    or value(obj,"profit") is not None or value(obj,"result") not in (None,"pending")):
                return None
        for key in ("type","player","market","sport","source_sport","game","commence_time",
                    "odds","stake","features","leg_details","probability","direction","point",
                    "game_date","date","team","combo_scope","result","actual_value","profit",
                    "edge_pct","confidence_score","model_confidence"):
            if key not in snapshot or encode(value(pick,key)) != encode(value(snapshot,key)):
                return None
        text=sent.get("text")
        if not isinstance(text,str):
            return None
        lines=text.splitlines()
        label=value(pick,"market") or f"{len(value(pick,'legs') or [])}-Leg"
        if (lines.count("Einzelquoten multipliziert · keine Buchmacherquote") != 1
                or lines.count(f"• {label} · Berechnete Gesamtquote @{quote:.2f}") != 1
                or sum("Berechnete Gesamtquote" in line for line in lines) != 1
                or not lines or lines[-1] != "@prophunter"):
            return None
        return quote
    except (AttributeError,TypeError,ValueError,OverflowError,RecursionError):
        return None


def persist(picks, telegram_message_id=None, telegram_text=None, telegram_cards=None):
    today=datetime.now(timezone.utc).strftime("%Y-%m-%d")
    h=load_history()
    entry=next((e for e in h if e.get("date")==today),None)
    if entry is None:
        entry={"date":today,"picks":[],"kombis":[]}
        h.append(entry)
    singles=[p for p in picks if p.type=="single"]
    combos=[p for p in picks if p.type in ("kombi2","kombi3","big","super","lottery","betbuilder","ladder")]

    # Production uses THIS 1392 persistence implementation (it overrides 1391).
    # Validate the full Telegram manifest before any DB/history writes.
    delivered=list(telegram_cards) if telegram_cards is not None else list(
        globals().get("_LAST_TELEGRAM_CARDS") or [])
    if telegram_cards is not None:
        if not isinstance(telegram_cards,(list,tuple)):
            raise RuntimeError("Telegram card manifest must be a list")
        if len(delivered)!=len(singles)+len(combos):
            raise RuntimeError("Telegram card manifest incomplete; refusing history write")
        known={int(c["message_id"]) for e in h for c in (e.get("cards") or [])
               if c.get("message_id")}
        message_ids=set();seen_singles=set();seen_combos=set()
        for sent in delivered:
            if not isinstance(sent,dict):
                raise RuntimeError("Invalid Telegram card manifest entry")
            mid=int(sent.get("message_id") or 0)
            if mid<1 or mid in known or mid in message_ids:
                raise RuntimeError("Telegram card ID missing or duplicated")
            message_ids.add(mid)
            si=sent.get("single_indices") or []
            ci=sent.get("combo_indices") or []
            if len(si)+len(ci)!=1:
                raise RuntimeError("Telegram card must contain exactly one tip")
            if si:
                idx=int(si[0])
                if idx<0 or idx>=len(singles) or idx in seen_singles:
                    raise RuntimeError("Unmatched or duplicate Telegram single")
                seen_singles.add(idx)
            if ci:
                idx=int(ci[0])
                if idx<0 or idx>=len(combos) or idx in seen_combos:
                    raise RuntimeError("Unmatched or duplicate Telegram combo")
                seen_combos.add(idx)
            if sent.get("media_type")=="photo" and not isinstance(sent.get("image_pick"),dict):
                raise RuntimeError("Original Telegram photo snapshot missing")
        if len(seen_singles)!=len(singles) or len(seen_combos)!=len(combos):
            raise RuntimeError("Telegram card coverage incomplete")
    # Only the explicitly passed, fully validated confirmed manifest proves
    # a sent formula photo; the legacy single-message/fallback path does not.
    formula_quotes={}
    if telegram_cards is not None:
        for sent in delivered:
            ci=sent.get("combo_indices") or []
            if len(ci)==1:
                index=int(ci[0])
                quote=_confirmed_formula_display_quote(combos[index],sent,index)
                if quote is not None:
                    formula_quotes[index]=quote
    sport_map={"⚾":"MLB","🏀":"NBA/WNBA","🏈":"NFL"}
    def _clean_sport(p):
        s = (getattr(p, "source_sport", "") or getattr(p, "sport", "") or "").upper()
        if s in ("MLB","NBA","WNBA","NFL","NHL","NCAAB","NCAAF"):
            return s
        return sport_map.get(p.emoji or "", "?")
    for p in singles:
        dk=dedup_key(p.player or "",p.market or "",getattr(p,"point",None),p.direction)
        real_sport=_clean_sport(p)
        _point=getattr(p,"point",None)
        _features=getattr(p,"features",{}) or {}
        _event_id=str(getattr(p,"event_id",None) or _features.get("source_event_id") or _features.get("event_id") or "") or None
        _commence=getattr(p,"commence_time",None) or _features.get("commence_time")
        if isinstance(_commence, datetime):
            _commence=_commence.isoformat()
        hp=HistoricalPick(
            date=today,player=p.player or "",team=p.team or "",market=p.market or "",sport=real_sport,
            odds=p.odds,stake=p.stake,direction=p.direction,probability=p.probability,dedup_key=dk,
            point=_point,line=_point,game=getattr(p,"game",None),game_id=_event_id,event_id=_event_id,
            commence_time=str(_commence) if _commence else None,
            bookmaker=_features.get("bookmaker"),source=_features.get("source"),
            raw={"game":getattr(p,"game",None),"commence_time":str(_commence) if _commence else None,
                 "source_event_id":_event_id,"bookmaker":_features.get("bookmaker"),"source":_features.get("source")}
        )
        from prop_hunter_form_quality import evidence
        entry["picks"].append(dict(hp.model_dump(), features=evidence(_features)))
        sb_insert({**hp.model_dump(),"league":real_sport,"features":_features})
    for combo_index,p in enumerate(combos):
        combo = {
            "type":p.type,"category":getattr(p,"category",None),"player":p.player or "",
            "market":p.market or "","sport":_clean_sport(p),"legs":p.legs or [],
            "leg_details":getattr(p,"leg_details",[]) or [],"odds":p.odds,"stake":p.stake,
            "features":getattr(p,"features",{}) or {},"game":getattr(p,"game",None),
            "commence_time":getattr(p,"commence_time",None),"event_id":getattr(p,"event_id",None),
            "probability":p.probability,"result":"pending","created_at":datetime.now(timezone.utc).isoformat()
        }
        formula_quote=formula_quotes.get(combo_index)
        if formula_quote is not None:
            # Mirror the established 1391 non-bookable history contract.
            # Do not change the Pick, original photo, price or any other route.
            combo["calculated_display_quote"]=formula_quote
            combo["stake"]=0.0
            combo["profit"]=None
            combo["probability"]=None
        if p.type == "ladder":
            combo["ladder_legs"]=[x.model_dump() for x in (p.picks or [])]
            combo["direction"]=p.direction or "over"
            combo["point"]=getattr(p,"point",None)
        entry["kombis"].append(combo)
        # Persist every published combo/ladder canonically as well.  Previously
        # only singles reached prop_hunter_picks, which made ladder ROI and
        # rung-level settlement impossible to audit from Supabase.
        _combo_legs = combo.get("ladder_legs") or combo.get("leg_details") or combo.get("legs") or []
        _combo_key = hashlib.sha1(json.dumps({
            "date": today, "type": combo.get("type"), "player": combo.get("player"),
            "market": combo.get("market"), "legs": _combo_legs,
        }, sort_keys=True, default=str).encode("utf-8")).hexdigest()
        # Carry the exact canonical database identity into picks_history.json
        # so later ladder/builder settlements can mirror their status/profit.
        combo["dedup_key"] = _combo_key
        sb_insert({
            "date": today, "created_at": combo.get("created_at"), "sport": combo.get("sport"),
            "league": combo.get("sport"), "player": combo.get("player"),
            "market": combo.get("market"), "direction": combo.get("direction"),
            "line": combo.get("point"), "odds": combo.get("odds"), "stake": combo.get("stake"),
            "probability": combo.get("probability"), "dedup_key": _combo_key,
            "pick_type": combo.get("type"), "type": combo.get("type"),
            "category": combo.get("category"), "legs": combo.get("legs") or [],
            "leg_details": combo.get("leg_details") or [],
            "ladder_legs": combo.get("ladder_legs") or [],
            "features": getattr(p, "features", {}) or {},
            "raw": combo,
        })
    if telegram_message_id or telegram_cards is not None:
        cards = entry.setdefault("cards", [])
        pick_keys = [
            dedup_key(p.player or "", p.market or "", getattr(p, "point", None), p.direction)
            for p in singles
        ]
        recent_combos = entry.get("kombis", [])[-len(combos):] if combos else []
        combo_ids = []
        for idx, combo in enumerate(recent_combos):
            cid = combo.get("combo_id")
            if not cid:
                raw = json.dumps({
                    "type": combo.get("type"), "legs": combo.get("legs"),
                    "leg_details": combo.get("leg_details"), "odds": combo.get("odds"),
                    "stake": combo.get("stake"), "created_at": combo.get("created_at"),
                }, sort_keys=True, default=str)
                cid = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
                combo["combo_id"] = cid
            combo_ids.append(cid)

        if delivered:
            for sent in delivered:
                idxs = sent.get("combo_indices")
                if idxs is None:
                    scoped_combo_ids = list(combo_ids)
                else:
                    scoped_combo_ids = [
                        combo_ids[int(i)] for i in idxs
                        if isinstance(i, int) and 0 <= int(i) < len(combo_ids)
                    ]
                sidxs = sent.get("single_indices")
                if sidxs is None:
                    scoped_pick_keys = list(pick_keys) if sent.get("include_singles") else []
                else:
                    scoped_pick_keys = [
                        pick_keys[int(i)] for i in sidxs
                        if isinstance(i, int) and 0 <= int(i) < len(pick_keys)
                    ]
                cards.append({
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "message_id": int(sent.get("message_id")),
                    "chat_id": str(TG_CHAT),
                    "text": str(sent.get("text") or ""),
                    "pick_keys": scoped_pick_keys,
                    "combo_ids": scoped_combo_ids,
                    "card_kind": sent.get("kind") or "main",
                    "media_type": sent.get("media_type", "text"),
                    "image_pick": sent.get("image_pick"),
                    "card_design_version": (5 if os.getenv("PH_USE_USER_ORIGINALS","1")!="0" else 3) if sent.get("media_type")=="photo" else 0,
                })
            globals()["_LAST_TELEGRAM_CARDS"] = []
        else:
            cards.append({
                "created_at": datetime.now(timezone.utc).isoformat(),
                "message_id": int(telegram_message_id),
                "chat_id": str(TG_CHAT),
                "text": telegram_text or "",
                "pick_keys": pick_keys,
                "combo_ids": combo_ids,
                "card_kind": "main",
            })
    save_history(h)
    log.info("persisted %d singles + %d combos",len(singles),len(combos))


def _observed_rows_to_props(rows: list, source_name: str, sport_key: str) -> list:
    """Convert normalized observed sportsbook rows into Prop objects."""
    out=[]
    emoji=SPORTS.get(sport_key, SPORTS["baseball_mlb"]).emoji
    for raw in rows or []:
        try:
            dec=float(raw.get("decimal_odds") or raw.get("odds_decimal") or 0)
            if dec <= 1:
                continue
            player=str(raw.get("player_name") or "").strip()
            market=str(raw.get("market") or raw.get("market_key") or "").strip()
            line=raw.get("line")
            if not player or not market or line is None:
                continue
            sport_label=str(raw.get("sport") or raw.get("league") or "").upper()
            if not sport_label:
                sport_label={
                    "baseball_mlb":"MLB","basketball_nba":"NBA","basketball_wnba":"WNBA",
                    "americanfootball_nfl":"NFL","icehockey_nhl":"NHL",
                    "basketball_ncaab":"NCAAB","americanfootball_ncaaf":"NCAAF",
                }.get(sport_key, "?")
            commence = None
            if raw.get("commence_time"):
                try:
                    commence = datetime.fromisoformat(str(raw.get("commence_time")).replace("Z", "+00:00"))
                except Exception:
                    commence = None
            out.append(Prop(
                player=player,
                market=market,
                odds=round(dec,2),
                point=line,
                sport=sport_label,
                game=f"{raw.get('away_team','')} @ {raw.get('home_team','')}",
                direction=str(raw.get("direction") or "over").lower(),
                commence_time=commence,
                features={
                    "odds_observed": True,
                    "price_type": "sportsbook_observed",
                    "source": source_name,
                    "bookmaker": raw.get("bookmaker"),
                    "source_event_id": raw.get("source_event_id") or raw.get("event_id"),
                    "commence_time": raw.get("commence_time"),
                    "home_team": raw.get("home_team"),
                    "away_team": raw.get("away_team"),
                },
                emoji=emoji,
            ))
        except Exception:
            continue
    return out


_fetch_bdl_live_props_1391 = fetch_bdl_live_props
def fetch_bdl_live_props(sport_key):
    if not BALLDONTLIE_KEY or not BDL_PROPS_ENABLED:
        return []
    return _fetch_bdl_live_props_1391(sport_key)


_build_jk_extras_1391 = build_jk_extras
def build_jk_extras(picks):
    """Keep legacy extras but never synthesize ladder rungs from a single price."""
    return [x for x in (_build_jk_extras_1391(picks) or []) if getattr(x, "type", "") != "ladder"]


_filter_picks_1391 = filter_picks


def _nhl_single_fixture_pick(pick):
    """Return a source-scoped fixture and market identity, never a date guess."""
    if isinstance(pick, dict):
        get = pick.get
        kind = get("type") or "single"  # Caller only reads history `picks`.
    else:
        get = lambda name: getattr(pick, name, None)
        kind = get("type")
    if kind != "single":
        return None
    league = str(get("source_sport") or get("sport") or get("league") or "").strip().upper()
    if league != "NHL":
        return None

    features = get("features")
    features = features if isinstance(features, dict) else {}
    raw = get("raw")
    raw = raw if isinstance(raw, dict) else {}
    # Match the provenance written by persist(): features carry the source for a live Pick.
    source = str(features.get("source") or get("source") or raw.get("source") or "").strip().lower()
    event = str(get("event_id") or features.get("source_event_id") or features.get("event_id")
                or raw.get("source_event_id") or raw.get("event_id") or "").strip()
    kickoff = get("commence_time") or raw.get("commence_time") or features.get("commence_time")
    player = str(get("player") or "").strip()
    market = str(get("market") or "").strip()
    direction = str(get("direction") or "").strip().lower()
    if not source or not event or not kickoff or not player or not market or direction not in {"over", "under", "yes", "no"}:
        return None
    try:
        kickoff = datetime.fromisoformat(str(kickoff).replace("Z", "+00:00"))
        if kickoff.utcoffset() is None:
            return None
        point = get("point")
        if point is None:
            point = get("line")
        if isinstance(point, bool) or (point is None and direction in {"over", "under"}):
            return None
        point = float(point) if point is not None else None
        from math import isfinite
        if point is not None and not isfinite(point):
            return None
    except (TypeError, ValueError, OverflowError):
        return None
    return source, event, kickoff.astimezone(timezone.utc), dedup_key(
        player, market, point, direction)


def filter_picks(picks):
    """Keep existing filters and block exact previously sent NHL singles across UTC days."""
    filtered = _filter_picks_1391(picks)
    keyed = [(pick, _nhl_single_fixture_pick(pick)) for pick in filtered]
    candidates = {key for _, key in keyed if key is not None}
    if not candidates:
        return filtered
    seen = {
        key
        for entry in load_history()
        for pick in entry.get("picks", [])
        if (key := _nhl_single_fixture_pick(pick)) in candidates
    }
    output = []
    blocked = 0
    for pick, key in keyed:
        if key is not None:
            if key in seen:
                blocked += 1
                continue
            seen.add(key)
        output.append(pick)
    if blocked:
        log.info("NHL exact fixture single dedup: blocked %d", blocked)
    return output


def main():
    """CLI compatible with the verified core's original entrypoint."""
    import argparse
    parser = argparse.ArgumentParser(description=f"PROP HUNTER {PH_RUNTIME_VERSION}")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sport", choices=["mlb","nba","wnba","nfl","nhl","ncaab","ncaaf","euroleague"])
    parser.add_argument("-v", "--verbose", action="store_true")
    parser.add_argument("--train-ml", action="store_true", help="train ML model from picks_history.json and exit")
    args = parser.parse_args()
    if args.train_ml:
        if args.verbose:
            setup_logging(logging.DEBUG)
        result = train_ml_model()
        if result:
            log.info("✅ ML Training fertig: n=%d AUC=%.3f", result["n_samples"], result["auc"])
        else:
            log.info("❌ ML Training nicht möglich (zu wenig Daten oder sklearn fehlt)")
        return 0
    if args.verbose:
        setup_logging(logging.DEBUG)
    run(dry_run=args.dry_run, sport_filter=args.sport)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

