#!/usr/bin/env python3
"""Bounded, read-only 22bet inventory; no market guesses or raw price export."""
import json
import re
from collections import Counter
from prop_hunter_1xbet import _list_events, _game, SPORT_IDS

HOST = "https://22bet.com/service-api/LineFeed"
LEAGUES = {
    "NBA": (SPORT_IDS["NBA"], ("nba", "national basketball association")),
    "WNBA": (SPORT_IDS["WNBA"], ("wnba", "womens national basketball association")),
    "NFL": (SPORT_IDS["NFL"], ("nfl", "national football league")),
    "NHL": (SPORT_IDS["NHL"], ("nhl", "national hockey league")),
    "MLB": (SPORT_IDS["MLB"], ("mlb", "major league baseball")),
    "FOOTBALL": (1, ()),
    "NCAAB": (SPORT_IDS["NBA"], ("ncaa", "college basketball", "ncaab")),
    "NCAAF": (SPORT_IDS["NFL"], ("ncaa", "college football", "ncaaf")),
    "EUROBASKET": (SPORT_IDS["NBA"], ("eurobasket", "euro basket", "european basketball championship")),
    "EUROLEAGUE": (SPORT_IDS["NBA"], ("euroleague", "euro league")),
    "AHL": (SPORT_IDS["NHL"], ("ahl", "american hockey league")),
    "SHL": (SPORT_IDS["NHL"], ("shl", "swedish hockey league")),
    "SWISS_NL": (SPORT_IDS["NHL"], ("swiss national league", "switzerland national league")),
}
INSPECT = ("player", "stat", "shot", "strikeout", "rebound", "assist",
           "point", "yard", "touchdown", "hit", "base", "corner", "card",
           "offside", "foul", "goal", "var")

def phrase(value):
    return " ".join(re.findall(r"[a-z0-9]+", str(value).lower()))

def league_match(event, keywords):
    if not isinstance(event, dict):
        return False
    names = [phrase(event.get(k) or "") for k in ("LE", "L", "League")]
    return not keywords or any(
        f" {phrase(k)} " in f" {name} " for k in keywords for name in names
    )

def unwrap(payload):
    val = payload.get("Value") if isinstance(payload, dict) else None
    return val if isinstance(val, dict) else None

def groups_summary(value):
    if value is None:
        return {"status": "subgame_unavailable"}
    groups = value.get("GE") or []
    types = Counter()
    pair_groups = {}
    names = {}
    with_player = 0
    for group in groups:
        if not isinstance(group, dict):
            continue
        label = str(group.get("GN") or group.get("N") or group.get("PN") or "")[:60]
        for pack in group.get("E") or []:
            for o in pack if isinstance(pack, list) else [pack]:
                if not isinstance(o, dict) or o.get("T") is None:
                    continue
                typ = str(o["T"])
                types[typ] += 1
                if label:
                    names.setdefault(typ, set()).add(label)
                player = o.get("PL")
                if not isinstance(player, dict) or not player.get("N"):
                    continue
                with_player += 1
                # Missing group/player identities cannot be paired into a market.
                if o.get("G") is not None and player.get("I") is not None:
                    key = (o["G"], player["I"], str(o.get("P")))
                    pair_groups.setdefault(key, set()).add(typ)
    pairs = Counter("+".join(sorted(x)) for x in pair_groups.values() if len(x) == 2)
    return {"status": "inspected", "groups": len(groups), "player_named_outcomes": with_player,
            "outcome_types": dict(types), "explicit_labels": {k: sorted(v) for k, v in names.items()},
            "type_pairs": dict(pairs)}

def discover(list_events=_list_events, get_game=_game):
    result, event_cache, details_cache = {}, {}, {}
    for league, (sport_id, keywords) in LEAGUES.items():
        if sport_id not in event_cache:
            event_cache[sport_id] = list_events(HOST, sport_id) or []
        events = event_cache[sport_id]
        matches = [e for e in events if league_match(e, keywords)]
        details = []
        for event in matches[:2 if league in ("NBA","WNBA","NFL","NHL","MLB","FOOTBALL") else 1]:
            eid = event.get("I") or event.get("CI")
            if not eid:
                continue
            if eid in details_cache:
                details.append(details_cache[eid])
                continue
            val = unwrap(get_game(HOST, eid))
            meta = {"event_league": str(event.get("LE") or event.get("L") or "")[:90]}
            if val is None:
                meta["status"] = "event_unavailable"
            else:
                items = [(str(s.get("TG") or s.get("PN") or "")[:72], s)
                         for s in val.get("SG") or [] if isinstance(s, dict)]
                meta["status"] = "event_inspected"
                meta["all_subgame_titles"] = sorted(Counter(n for n, _ in items if n))
                # Discover offers, not historical stats: booleans are not H2H records.
                meta["stats_fields_shape"] = {k: type(val[k]).__name__
                                             for k in ("HHTHS", "HSI", "STI") if k in val}
                # First take one of each title, then repeated titles if slots remain.
                distinct, repeats, seen = [], [], set()
                for title, sub in items:
                    if not any(t in title.lower() for t in INSPECT):
                        continue
                    (repeats if title in seen else distinct).append((title, sub))
                    seen.add(title)
                inspected = []
                priority = lambda pair: 0 if "player" in pair[0].lower() else 1
                for title, sub in (sorted(distinct, key=priority) + repeats)[:8]:
                    sid = sub.get("CI") or sub.get("I")
                    if sid:
                        inspected.append({"title": title, **groups_summary(unwrap(get_game(HOST, sid)))})
                meta["candidate_subgames"] = inspected
            details_cache[eid] = meta
            details.append(meta)
        ok = any(d.get("status") == "event_inspected" for d in details)
        summary = any(s.get("player_named_outcomes") for d in details for s in d.get("candidate_subgames",()))
        status = ("catalog_empty_or_unavailable" if not events else "no_matching_events_in_sample"
                  if not matches else "inspected_with_player_market_data" if summary else
                  "inspected_without_player_market_data" if ok else "event_data_unavailable")
        result[league] = {"catalog_events": len(events), "matching_events": len(matches),
                          "details": details, "status": status}
    return result

if __name__ == "__main__":
    print(json.dumps(discover(), sort_keys=True))
