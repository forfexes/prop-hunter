"""Read-only NHL fallback matching. Existing observations win over providers."""
from collections import defaultdict
from datetime import date, datetime, timezone
import math
import re
import unicodedata

TEAM = dict(BOS="Boston Bruins", CAR="Carolina Hurricanes",
            CBJ="Columbus Blue Jackets", NYR="New York Rangers",
            ANA="Anaheim Ducks", TOR="Toronto Maple Leafs")
SKATER = {"C", "D", "L", "R", "F", "LW", "RW", "LD", "RD"}
FINAL = {"final", "finished", "completed", "complete", "ft", "aot", "ot", "so", "full_time", "post", "ended"}


def key(text):
    flat = unicodedata.normalize("NFKD", str(text or "").casefold())
    return "".join(c for c in flat if c.isalnum())


def unbox(x):
    return x.get("value") if isinstance(x, dict) else x


def blocks(v):
    v = unbox(v)
    if isinstance(v, str) and re.fullmatch(r"[0-9]{1,2}(?:[.]0+)?", v.strip()):
        v = float(v)
    if type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 99 or int(v) != v:
        return None
    return int(v)


def toi(v):
    v = unbox(v)
    if not isinstance(v, str):
        return None
    m = re.fullmatch(r"([0-9]{1,2}):([0-5][0-9])", v.strip())
    if not m:
        return None
    seconds = 60 * int(m[1]) + int(m[2])
    return seconds if seconds > 0 else None


def fixture(matches, away, home, expected_start):
    """Use ordered franchise labels and the independently verified exact start."""
    def as_utc(s):
        try:
            d = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
            return d.astimezone(timezone.utc) if d.tzinfo else None
        except ValueError:
            return None
    t = as_utc(expected_start)
    if not t or not key(away) or not key(home) or key(home) == key(away):
        return None
    hits = set()
    for m in matches:
        if not isinstance(m, dict):
            continue
        a, h = m.get("away"), m.get("home")
        if not isinstance(a, dict) or not isinstance(h, dict):
            continue
        mid = m.get("id")
        if (key(a.get("name")) == key(away) and key(h.get("name")) == key(home)
                and str(m.get("status") or "").lower() in FINAL
                and as_utc(m.get("kickoff_utc")) == t
                and re.fullmatch(r"[a-fA-F0-9-]{36}", str(mid or ""))):
            hits.add(mid)
    return next(iter(hits)) if len(hits) == 1 else None


def reconcile(rows, candidates, game_id, team_names=None):
    """Stage, never persist: unique exact name/team/TOI, one verified NHL game.

    Call only with data from the already matched fixture. No fuzzy matching.
    A candidate with no validated skater position or real count is discarded.
    A collision on either side is rejected even if only one row reports blocks.
    """
    names = TEAM if team_names is None else team_names
    out, by_key, db = {}, defaultdict(list), defaultdict(list)
    if not re.fullmatch(r"20[0-9]{8}",str(game_id)):
        return out
    for p in candidates:
        if isinstance(p,dict):
            by_key[(key(p.get("name")),key(p.get("team_name")))].append(p)
    for row in rows:
        if isinstance(row,dict) and str(row.get("game_id"))==str(game_id):
            db[(key(row.get("player_name")),key(names.get(row.get("team"))))].append(row)
    for k, rr in db.items():
        pp = by_key.get(k, [])
        if not all(k) or len(rr)!=1 or len(pp)!=1:
            continue
        row,p = rr[0],pp[0]
        if row.get("blocked_shots") is not None or row.get("source")!="nhl_official_api":
            continue
        stats=p.get("stats")
        if not isinstance(stats,dict):
            continue
        if str(unbox(stats.get("position")) or p.get("position") or "").upper() not in SKATER:
            continue
        provider_toi, target_toi = toi(stats.get("time_on_ice")),toi(row.get("toi"))
        if not provider_toi or provider_toi != target_toi:
            continue
        n=blocks(stats.get("blocked_shots"))
        rid=row.get("id")
        if n is not None and type(rid) is int and rid>0:
            out[rid]=n
    return out
