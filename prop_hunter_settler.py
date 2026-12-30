#!/usr/bin/env python3
"""
PROP HUNTER — SETTLER
=====================

Setzt Picks gegen gespeicherte Player-Gamelogs ab.

Input:
- prop_hunter_picks oder prop_picks
- prop_hunter_player_gamelogs

Output:
- prop_hunter_results
- prop_hunter_results_settled.json

Unterstützte Märkte:
NBA/WNBA/NCAAB: points, rebounds, assists, pra, ra/rba, threes, double_double, triple_double
MLB: hits, doubles, triples, total_bases, home_runs, rbi, runs, stolen_bases, pitcher props
NFL/NCAAF: receiving_yards, rushing_yards, passing_yards, passing_touchdowns, anytime/2+/3+ TD, receptions
NHL: goals, assists, points, shots_on_goal, goalie_saves, blocked_shots, power_play_points
"""

from __future__ import annotations

import math
import os
from prop_hunter_basketball_boxscore import unobserved_log
import re
from datetime import date, datetime, timezone, timedelta
from typing import Any, Dict, Optional, Tuple, List

from prop_hunter_shared_utils import (
    select_rows, select_settlement_picks as select_pick_rows, upsert_rows, safe_json_write, log, warn, norm_name, norm_market,
    to_float, hash_key, now_iso, pick_id, supabase_client
)

try:
    from prop_hunter_identity_hub import identity_match, learn_aliases
except Exception:
    identity_match = lambda a, b, threshold=94, aliases=None: norm_name(a) == norm_name(b)
    learn_aliases = lambda rows: {}

OUT = "prop_hunter_results_settled.json"

MARKET_STAT_MAP = {
    # NBA / WNBA / NCAAB
    "points rebounds assists": "pra", "pra": "pra",
    "points rebounds": "pr", "points assists": "pa", "pr": "pr", "pa": "pa",
    "rebs plus asts": "ra", "rebounds assists": "ra", "rba": "ra", "ra": "ra",
    "double double": "double_double", "triple double": "triple_double",
    "3 pt made": "threes_made", "three pointers": "threes_made", "3 pointers": "threes_made", "3pm": "threes_made", "threes": "threes_made",
    "rebounds": "rebounds", "reb": "rebounds",
    "assists": "assists", "ast": "assists",
    "blocks": "blocks", "steals": "steals", "points": "points", "pts": "points",
    # MLB — order-specific keys are sorted longest-first in detect_stat
    "pitcher hits allowed": "pitcher_hits_allowed", "hits allowed": "pitcher_hits_allowed",
    "pitcher earned runs": "pitcher_earned_runs", "earned runs": "pitcher_earned_runs",
    "pitcher outs": "pitcher_outs", "outs recorded": "pitcher_outs",
    "pitcher strikeouts": "pitcher_strikeouts", "pitcher k": "pitcher_strikeouts",
    "hits plus runs plus rbis": "hits_runs_rbis", "hits runs rbis": "hits_runs_rbis",
    "stolen bases": "stolen_bases", "stolen base": "stolen_bases",
    "total bases": "total_bases", "home runs": "home_runs", "home run": "home_runs", "hr": "home_runs",
    "triples": "triples", "triple": "triples", "doubles": "doubles", "double": "doubles",
    "singles": "singles", "single": "singles",
    "rbi": "rbi", "hits": "hits", "hit": "hits", "runs": "runs",
    # NFL / NCAAF
    "passing touchdowns": "passing_touchdowns", "passing touchdown": "passing_touchdowns",
    "passing tds": "passing_touchdowns", "passing td": "passing_touchdowns",
    "pass touchdowns": "passing_touchdowns", "pass touchdown": "passing_touchdowns",
    "pass tds": "passing_touchdowns", "pass td": "passing_touchdowns",
    "receiving touchdowns": "receiving_touchdowns", "receiving touchdown": "receiving_touchdowns",
    "receiving tds": "receiving_touchdowns", "receiving td": "receiving_touchdowns",
    "rushing touchdowns": "rushing_touchdowns", "rushing touchdown": "rushing_touchdowns",
    "rushing tds": "rushing_touchdowns", "rushing td": "rushing_touchdowns",
    "rush touchdowns": "rushing_touchdowns", "rush touchdown": "rushing_touchdowns",
    "rush tds": "rushing_touchdowns", "rush td": "rushing_touchdowns",
    "anytime touchdown scorer": "anytime_td", "anytime touchdown": "anytime_td", "touchdown scorer": "anytime_td",
    "3 plus touchdowns": "three_plus_td", "3 plus tds": "three_plus_td",
    "2 plus touchdowns": "two_plus_td", "2 plus tds": "two_plus_td",
    "1 plus touchdowns": "anytime_td", "1 plus tds": "anytime_td",
    "receiving yards": "receiving_yards", "rushing yards": "rushing_yards",
    "rushing attempts": "rushing_attempts", "rush attempts": "rushing_attempts",
    "carries": "rushing_attempts",
    "pass yds": "passing_yards", "passing yards": "passing_yards", "receptions": "receptions",
    "tackles": "tackles", "defensive tackles": "tackles",
    "field goals made": "field_goals_made", "successful field goals": "field_goals_made",
    "kicking points": "kicking_points",
    "3 plus td": "three_plus_td", "3plus td": "three_plus_td", "3 td": "three_plus_td",
    "2 plus td": "two_plus_td", "2plus td": "two_plus_td", "2 td": "two_plus_td",
    "anytime td": "anytime_td", "1 plus td": "anytime_td", "1plus td": "anytime_td", "1 td": "anytime_td", "touchdown": "anytime_td",
    # NHL
    "total saves": "goalie_saves", "shots on goal": "shots_on_goal", "goalie saves": "goalie_saves",
    "blocked shots": "blocked_shots", "power play points": "power_play_points",
    "goals": "goals", "nhl assists": "nhl_assists", "nhl points": "nhl_points",
}


def unsupported_interception_market(market: Any) -> bool:
    """No dedicated passing-interception settlement contract is active."""
    return isinstance(market, str) and bool(re.search(r"\binterceptions?\b", norm_market(market)))


def detect_stat(market: Any) -> Optional[str]:
    if unsupported_interception_market(market):
        return None
    from prop_hunter_mlb_pa import explicit_batter_strikeouts
    if explicit_batter_strikeouts(market):
        return "strikeouts_batter"
    m = norm_market(market)
    if len(re.findall(r"\b(?:over|under)\s+\d", m)) > 1:
        return None
    if re.search(r"\b(season|fantasy|standings)\b", m):
        return None
    # Period / first-or-last scorer / team-total touchdown markets are different bets
    # (a half or a first scorer is not "anytime"): never grade them from full-game counts.
    if re.search(r"\b(?:td|tds|touchdowns?)\b", m) and re.search(
            r"\b(?:first|1st|last|second|2nd|half|quarter|q[1-4]|drive|team|longest)\b", m):
        return None
    for short, full in (("pts", "points"), ("rebs", "rebounds"), ("asts", "assists")):
        m = re.sub(r"\b" + short + r"\b", full, m)
    m = re.sub(r"\b(points|rebounds|assists)\s+plus\s+", r"\1 ", m)
    for k in sorted(MARKET_STAT_MAP, key=len, reverse=True):
        if re.search(r"\b" + re.escape(k) + r"\b", m):
            return MARKET_STAT_MAP[k]
    return None


from prop_hunter_td_parse import THRESHOLDS as _TD_THRESHOLDS, components as _td_components, decide as _td_decide, td_count as _td_component  # noqa: E402


def _touchdown_result(gl: Dict[str, Any], stat: str) -> Optional[bool]:
    """TD markets settle only from component evidence, never from stored aggregates.

    Legacy nflreadpy / espn_nfl_summary rows are judged by their original raw
    cells (see prop_hunter_td_parse.components); a forged or synthetic
    anytime_td / touchdowns / normalized 0 is ignored. Unknown stays open.
    """
    return _td_decide(*_td_components(gl), stat)


def _baseball_innings_outs(value):
    """Native baseball notation: 5.2 is five innings and two outs, not 5.2 innings."""
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    match = re.fullmatch(r"(0|[1-9][0-9]{0,2})(?:\.([012])0*)?", str(value).strip())
    if not match:
        return None
    return int(match.group(1)) * 3 + int(match.group(2) or 0)


def _pitcher_outs_value(row):
    """Use actual pitching evidence, not ambiguous mixed-unit legacy numbers."""
    from prop_hunter_mlb_pa import count, native_id

    if str(row.get("league") or row.get("sport") or "").upper() not in {"MLB", "BASEBALL"}:
        return None
    raw = row.get("raw")
    gid = native_id(row.get("game_id"))
    day = str(row.get("game_date") or "")
    if not isinstance(raw, dict) or not gid or gid != native_id(row.get("source_game_id")):
        return None
    try:
        if date.fromisoformat(day).isoformat() != day:
            return None
    except ValueError:
        return None

    def no_appearance(record):
        return (record.get("did_not_play") is True or record.get("didNotPlay") is True
                or record.get("participated") is False or record.get("played") is False)

    if no_appearance(row) or no_appearance(raw):
        return None
    source = row.get("source")

    def ids(record, keys):
        values = [record[k] for k in keys if record.get(k) is not None]
        normalized = {native_id(v) for v in values}
        return normalized if None not in normalized and len(normalized) <= 1 else None

    row_players = ids(row, ("player_id", "native_player_id", "official_player_id", "source_player_id"))
    if row_players is None:
        return None
    if source == "mlb_statsapi":
        # Current results wrap split/group; older history kept the raw split.
        # A two-way player can also have the pitching wrapper nested by merge_rows.
        wrappers = [raw, raw.get("pitching")]
        candidates = []
        player_ids = set(row_players)
        for wrapped in wrappers:
            if not isinstance(wrapped, dict):
                continue
            if wrapped.get("group") == "pitching":
                split = wrapped.get("split")
            elif wrapped is raw and "group" not in raw and "stat" in raw:
                split = raw
            else:
                continue
            if not isinstance(split, dict) or no_appearance(split) or no_appearance(wrapped):
                return None
            game, cells = split.get("game"), split.get("stat")
            if (not isinstance(game, dict) or not isinstance(cells, dict)
                    or ids(game, ("gamePk", "id")) != {gid}
                    or str(split.get("date") or "") != day or no_appearance(cells)):
                return None
            player = split.get("player") or {}
            if not isinstance(player, dict):
                return None
            wrapper_ids = ids(wrapped, ("official_player_id", "player_id", "native_player_id", "source_player_id"))
            native_ids = ids(player, ("id",))
            if wrapper_ids is None or native_ids is None:
                return None
            candidate_ids = wrapper_ids | native_ids
            if len(candidate_ids) != 1:
                return None  # older raw split without an athlete ID stays unknown
            player_ids.update(candidate_ids)
            outs = _baseball_innings_outs(cells.get("inningsPitched"))
            if outs is None or (cells.get("outs") is not None and count(cells["outs"]) != outs):
                return None
            if outs == 0 and not any((count(cells.get(key)) or 0) > 0
                                     for key in ("battersFaced", "numberOfPitches")):
                return None  # zero outs without positive participation is not evidence
            candidates.append(outs)
        if not candidates or len(set(candidates)) != 1 or len(player_ids) != 1:
            return None
        outs = candidates[0]
        normalized = row.get("pitcher_innings")
        if normalized is not None:
            # Historical history_scraper stored true fractional innings, whereas
            # results_mlb stored baseball notation. Both must agree with raw.
            numeric = to_float(normalized)
            decimal_matches = (not isinstance(normalized, bool) and numeric is not None
                               and math.isfinite(numeric)
                               and (math.isclose(numeric, outs / 3, rel_tol=0, abs_tol=1e-6)
                                    or numeric == round(outs / 3, 2)))
            if _baseball_innings_outs(normalized) != outs and not decimal_matches:
                return None
    elif source == "mlb_statsapi_boxscore_backfill":
        # Existing backfill stores the provider's native notation directly,
        # but its lifetime schema omitted raw pitching cells. Never infer a
        # played zero from that incomplete evidence.
        raw_person = native_id(raw.get("person_id"))
        if (raw_person is None or len(row_players | {raw_person}) != 1
                or (raw.get("game_id") is not None and native_id(raw["game_id"]) != gid)
                or (raw.get("game_date") is not None and str(raw["game_date"]) != day)):
            return None
        outs = _baseball_innings_outs(row.get("pitcher_innings"))
        if outs is None or outs == 0:
            return None
    else:
        return None

    if row.get("pitcher_outs") is not None and count(row["pitcher_outs"]) != outs:
        return None
    return outs


def stat_value(gl: Dict[str, Any], stat: str) -> Any:
    if unsupported_interception_market(stat):
        return None
    if str(gl.get("league") or gl.get("sport") or "").upper() == "WNBA":
        from prop_hunter_basketball_boxscore import wnba_measured_participation
        if not wnba_measured_participation(gl):
            return None
    if stat == "pitcher_outs":
        return _pitcher_outs_value(gl)
    if str(gl.get("league") or gl.get("sport") or "").upper() in {"MLB", "BASEBALL"}:
        from prop_hunter_mlb_pa import PA_STATS, batting_value
        if stat in PA_STATS:
            return batting_value(gl, stat)  # unknown or no batting opportunity is not a loss/win/void
    if stat == "goalie_saves" and str(gl.get("league") or "").upper() == "NHL" and gl.get("goalie_saves") is None and gl.get("saves") is None and gl.get("source") == "nhl_official_api":
        from prop_hunter_results_nhl import goalie_saves
        return goalie_saves(gl.get("raw") or {})
    if str(gl.get("league") or "").upper() == "NFL" and stat in {"points", "kicking_points", "field_goals_made"}:
        from prop_hunter_results_nfl import kicking_stats
        raw = gl.get("raw") or {}
        if stat == "points" and str(raw.get("position") or "").upper() == "K":
            return gl.get("kicking_points") if gl.get("kicking_points") is not None else kicking_stats(raw).get("kicking_points")
        if stat != "points" and gl.get(stat) is None:
            return kicking_stats(raw).get(stat)
    if stat in _TD_THRESHOLDS:
        return _touchdown_result(gl, stat)
    if stat in ("receiving_touchdowns", "rushing_touchdowns", "passing_touchdowns"):
        # Source-aware exact component; a stored direct column is not evidence by itself.
        from prop_hunter_td_parse import row_value
        return row_value(gl, stat)
    if stat in {"double_double", "triple_double"}:
        # Cached booleans from older collectors may be derived from partial boxes.
        # Require observed counts; absence or malformed values must not assert a loss.
        vals = []
        for key in ("points", "rebounds", "assists", "blocks", "steals"):
            raw_value = gl.get(key)
            valid_type = (isinstance(raw_value, (int, float)) and not isinstance(raw_value, bool)
                          or isinstance(raw_value, str) and re.fullmatch(r"[0-9]+(?:\.0+)?", raw_value.strip()))
            value = to_float(raw_value) if valid_type else None
            vals.append(value if value is not None and math.isfinite(value)
                        and value >= 0 and float(value).is_integer() else None)
        needed = 2 if stat == "double_double" else 3
        if sum(v is not None and v >= 10 for v in vals) >= needed:
            return True
        return False if all(v is not None for v in vals) else None
    if stat in gl and gl.get(stat) is not None:
        return gl.get(stat)
    if stat == "hits_runs_rbis":
        parts = [to_float(gl.get(x)) for x in ("hits", "runs", "rbi")]
        return sum(parts) if all(v is not None for v in parts) else None
    if stat == "singles":
        parts = [to_float(gl.get(x)) for x in ("hits", "doubles", "triples", "home_runs")]
        if any(v is None for v in parts):
            return None
        return max(0.0, parts[0] - parts[1] - parts[2] - parts[3])
    if stat == "pra":
        vals = [to_float(gl.get(x)) for x in ("points", "rebounds", "assists")]
        return sum(vals) if all(v is not None for v in vals) else None
    if stat == "pr":
        vals = [to_float(gl.get(x)) for x in ("points", "rebounds")]
        return sum(vals) if all(v is not None for v in vals) else None
    if stat == "pa":
        vals = [to_float(gl.get(x)) for x in ("points", "assists")]
        return sum(vals) if all(v is not None for v in vals) else None
    if stat == "ra":
        vals = [to_float(gl.get(x)) for x in ("rebounds", "assists")]
        return sum(vals) if all(v is not None for v in vals) else None
    aliases = {
        "passing_touchdowns": ("passing_touchdowns", "passing_tds"),
        "nhl_assists": ("assists", "nhl_assists", "assists_hockey"),
        "nhl_points": ("points", "nhl_points", "hockey_points"),
        "shots_on_goal": ("shots_on_goal", "shots"),
        "goalie_saves": ("goalie_saves", "saves"),
        "blocked_shots": ("blocked_shots", "blocks"),
        "power_play_points": ("power_play_points", "ppp"),
    }
    league = str(gl.get("league") or gl.get("sport") or "").upper()
    if league == "NHL" and stat == "points":
        for key in ("hockey_points", "nhl_points", "points"):
            if gl.get(key) is not None:
                return gl.get(key)
    if league == "NHL" and stat == "assists":
        for key in ("assists_hockey", "nhl_assists", "assists"):
            if gl.get(key) is not None:
                return gl.get(key)
    for key in aliases.get(stat, ()):
        if gl.get(key) is not None:
            return gl.get(key)
    return None

def side_of_pick(pick: Dict[str, Any]) -> str:
    s = str(pick.get("side") or pick.get("direction") or pick.get("over_under") or pick.get("pick_side") or "").lower()
    text = str(pick.get("market") or pick.get("selection") or pick.get("pick") or "").lower()
    if "under" in s or "under" in text:
        return "under"
    return "over"

def line_of_pick(pick: Dict[str, Any]) -> Optional[float]:
    market = str(pick.get("market") or pick.get("prop_type") or pick.get("selection") or pick.get("pick") or "")
    market_norm = re.sub(r"[^a-z0-9]+", " ", market.lower()).strip()
    binary = (
        "home run" in market_norm or re.search(r"\bhr\b", market_norm) or
        "anytime td" in market_norm or "anytime touchdown" in market_norm or
        "double double" in market_norm or "triple double" in market_norm
    )
    for k in ("line", "point", "prop_line", "points", "threshold"):
        v = to_float(pick.get(k))
        if v is not None:
            # Guard legacy parser corruption such as Home Run Over 0.5 -> 5000.
            if binary and (v < 0 or v > 10):
                continue
            return v
    nums = re.findall(r"(?<![A-Za-z])(\d+(?:\.\d+)?)", market)
    if nums:
        v = float(nums[-1])
        if not binary or v <= 10:
            return v
    # Yes/no and scorer-style props are 0.5 thresholds when no explicit line exists.
    if binary:
        return 0.5
    return None

def result_for_value(value: Any, line: Optional[float], side: str) -> str:
    if value is None:
        return "no_result"
    if line is not None and not math.isfinite(line):
        return "no_result"
    if isinstance(value, bool):
        return "win" if value == (side != "under") else "loss"
    v = to_float(value)
    if v is None or not math.isfinite(v) or line is None:
        return "no_result"
    if v == line:
        return "push"
    if side == "under":
        return "win" if v < line else "loss"
    return "win" if v > line else "loss"

def _date_only(value: Any):
    from datetime import date, datetime
    if not value:
        return None
    text = str(value).strip()
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except Exception:
        try:
            return date.fromisoformat(text[:10])
        except Exception:
            return None


def _pick_commence_dt(pick: Dict[str, Any]):
    raw = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    value = pick.get("commence_time") or raw.get("commence_time")
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None


def _pick_ready_for_settlement(pick: Dict[str, Any]) -> bool:
    """Never grade a pick against an older gamelog before its event could be final."""
    start = _pick_commence_dt(pick)
    if start is None:
        target = _pick_target_date(pick)
        return target is not None and target < datetime.now(timezone.utc).date()
    sport = str(pick.get("sport") or pick.get("league") or "").upper()
    hours = {
        "MLB": 4.0,
        "BASEBALL": 4.0,
        "NFL": 5.0,
        "NCAAF": 5.0,
        "NBA": 3.5,
        "WNBA": 3.5,
        "NCAAB": 3.5,
        "EUROLEAGUE": 3.5,
        "NHL": 4.0,
    }.get(sport, 4.0)
    return datetime.now(timezone.utc) >= start + timedelta(hours=hours)


def _pick_target_date(pick: Dict[str, Any]):
    raw = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    for value in (
        pick.get("commence_time"), raw.get("commence_time"),
        pick.get("game_date"), pick.get("sent_date"), pick.get("date"), pick.get("created_at"),
    ):
        d = _date_only(value)
        if d is not None:
            return d
    return None


def _explicit_nba_fixture_id(pick: dict) -> Optional[str]:
    """One reviewed historical schedule-to-boxscore crosswalk, no tolerance change."""
    start = _pick_commence_dt(pick)
    raw_pick = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    if (str(pick.get("league") or pick.get("sport") or "").upper() == "NBA"
            and norm_name(pick.get("player_name") or pick.get("player") or "") == "trey lyles"
            and str(pick.get("game") or raw_pick.get("game") or "").strip().casefold() ==
                "los angeles lakers @ minnesota timberwolves"
            and detect_stat(pick.get("market")) == "points"
            and side_of_pick(pick) == "under"
            and line_of_pick(pick) in (9.5, 10.5, 11.5)
            and start == datetime.fromisoformat("2026-12-17T02:30:00+00:00")):
        # NBA game 0022600380: scheduled 02:30 UTC; ESPN 401910129's
        # verified boxscore records actual tipoff at 02:47 UTC.
        return "401910129"
    return None


def build_log_index(logs: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    """Index gamelogs by canonical player name for fast settlement lookups."""
    out: Dict[str, List[Dict[str, Any]]] = {}
    for gl in logs:
        nk = str(gl.get("normalized_name") or "").strip() or norm_name(gl.get("player_name"))
        if nk:
            out.setdefault(nk, []).append(gl)
    return out


def _settlement_starts_match(quoted, official) -> bool:
    try:
        actual = datetime.fromisoformat(str(official).replace("Z", "+00:00"))
        return actual.tzinfo is not None and abs((actual - quoted).total_seconds()) <= 900
    except (ValueError, TypeError):
        return False


def _strict_fixture_matchup(pick, raw_log) -> bool:
    """Both quoted sides must match separate official teams, in either order."""
    raw = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    game = str(pick.get("game") or raw.get("game") or "")
    sides = re.split(r"\s+(?:@|vs\.?|v)\s+", game, flags=re.I)
    teams = raw_log.get("fixture_teams")
    if len(sides) != 2 or not isinstance(teams, list) or len(teams) != 2:
        return False
    if not all(isinstance(team, list) for team in teams):
        return False
    def aliases(team):
        names = {norm_name(name) for name in team if name}
        # ESPN supplies [display name, nickname, abbreviation]. Book odds can
        # publish abbreviation + nickname, e.g. 'CLE Cavaliers'.
        if pick.get("_reporter_only") is True and len(team) == 3 and re.fullmatch(r"[A-Z]{2,4}", str(team[2] or "")) and team[1]:
            abbreviation, nickname = team[2], team[1]
            names.add(norm_name(f"{abbreviation} {nickname}"))
            alternate = {
                "utah jazz": ("UTA", "UTAH"),
                "new orleans pelicans": ("NO", "NOP"),
                "san antonio spurs": ("SA", "SAS"),
                "los angeles clippers": ("LA", "LAC"),
                "la clippers": ("LA", "LAC"),
                "los angeles lakers": ("LA", "LAL"),
                # Book vs ESPN abbreviation differences (reporter-only, both
                # teams must still match separately, so no loosening of identity).
                "washington wizards": ("WAS", "WSH"),
                "washington capitals": ("WAS", "WSH"),
                "washington commanders": ("WAS", "WSH"),
                "golden state warriors": ("GS", "GSW"),
                "new york knicks": ("NY", "NYK"),
                "new york jets": ("NYJ", "NY"),
                "new york giants": ("NYG", "NY"),
                "brooklyn nets": ("BKN", "BK"),
                "phoenix suns": ("PHX", "PHO"),
                "charlotte hornets": ("CHA", "CHO"),
                "tampa bay lightning": ("TB", "TBL"),
                "los angeles rams": ("LA", "LAR"),
                "los angeles kings": ("LA", "LAK"),
                "new jersey devils": ("NJ", "NJD"),
                "san jose sharks": ("SJ", "SJS"),
                "vegas golden knights": ("VGK", "VEG", "LV"),
                "montreal canadiens": ("MTL", "MON"),
            }
            names.update(norm_name(f"{short} {nickname}") for short in
                         alternate.get(norm_name(team[0]), ()))
        return names
    a, b = map(aliases, teams)
    left, right = map(norm_name, sides)
    return bool(left and right and left != right and ((left in a and right in b) or (left in b and right in a)))


def _strict_fixture_date(pick, gl, quoted_start) -> bool:
    target = quoted_start.date() if quoted_start else _pick_target_date(pick)
    actual = _date_only(gl.get("game_date") or gl.get("date"))
    if target is None or actual is None:
        return False
    return actual == target or bool(quoted_start and quoted_start.hour < 7
                                    and actual == target - timedelta(days=1))


def _ordered_fixture_match(pick, raw, *, allow_nba_compound=False):
    raw_pick = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    sides = re.split(r"\s+@\s+", str(pick.get("game") or raw_pick.get("game") or ""))
    ordered = raw.get("fixture_home_away")
    if (len(sides) != 2 or not isinstance(ordered, dict)
            or not all(isinstance(ordered.get(k), list) for k in ("away", "home"))):
        return None
    def aliases(labels):
        names = {norm_name(v) for v in labels if isinstance(v, str) and v}
        # ESPN preserves displayName, shortDisplayName, name, abbreviation,
        # omitting absent fields. Only derive a compound from an exact
        # abbreviation-shaped token and nickname observed in the full name.
        if (allow_nba_compound and len(labels) in (3, 4)
                and all(isinstance(v, str) and v.strip() for v in labels)
                and re.fullmatch(r"[A-Z]{2,4}", labels[-1])):
            full, nickname = map(norm_name, (labels[0], labels[-2]))
            if nickname and full.endswith(" " + nickname):
                names.add(norm_name(f"{labels[-1]} {labels[-2]}"))
        return names
    away, home = [aliases(ordered[k]) for k in ("away", "home")]
    left, right = map(norm_name, sides)
    if not (left and right and left != right and left in away and right in home
            and left not in home and right not in away):
        return None
    return away, home


def _event_namespace_needs_crosswalk(pick, gl):
    """Do not regard equal values from unknown/bookmaker ID namespaces as native."""
    raw = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    feature_maps = [f for f in (pick.get("features"), raw.get("features")) if isinstance(f, dict)]
    if any(obj.get(key) for obj in [pick, raw, *feature_maps] for key in ("bookmaker", "book")):
        return True
    sources = {str(obj.get("source")).strip().lower() for obj in (pick, raw) if obj.get("source")}
    if sources:
        return sources != {str(gl.get("source") or "").strip().lower()}
    if pick.get("source_event_id") or raw.get("source_event_id"):
        return True
    # Explicit game_id retains the existing native-ID path for older rows;
    # event_id/source_game_id alone must either carry producer source or a crosswalk.
    return not bool(pick.get("game_id"))


def _unique_crosswalk_athlete(gl, player_logs):
    """Require one observed native athlete identity for the exact ESPN fixture/name.

    Another same-name ESPN row with a conflicting or missing athlete ID is
    ambiguity, even if its other fields fail the crosswalk predicate.
    """
    game = str(gl.get("game_id") or "")
    raw = gl.get("raw") if isinstance(gl.get("raw"), dict) else {}
    athlete = raw.get("athlete") if isinstance(raw.get("athlete"), dict) else {}
    wanted = str(athlete.get("id") or "")
    if not wanted.isdigit() or int(wanted) <= 0:
        return False
    for other in player_logs:
        if (not str(other.get("source") or "").startswith("espn")
                or str(other.get("game_id") or other.get("source_game_id") or "") != game
                or norm_name(other.get("player_name") or "") != norm_name(gl.get("player_name") or "")):
            continue
        other_raw = other.get("raw") if isinstance(other.get("raw"), dict) else {}
        other_athlete = other_raw.get("athlete") if isinstance(other_raw.get("athlete"), dict) else {}
        if str(other_athlete.get("id") or "") != wanted:
            return False
    return True


def _verified_ordered_crosswalk(pick, gl, quoted_start) -> bool:
    """A bookmaker ID is not an official game ID. Cross-source mapping needs
    original completed NBA fixture sides, kickoff, date and exact athlete.
    Do not infer home/away from the order of an unordered team list.
    """
    raw = gl.get("raw") if isinstance(gl.get("raw"), dict) else {}
    raw_pick = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    if (gl.get("source") not in {"espn_summary", "espn_cdn_boxscore"}
            or str(gl.get("league") or "").upper() != "NBA"
            or str(pick.get("league") or pick.get("sport") or "").upper() != "NBA"
            or not quoted_start or not _settlement_starts_match(quoted_start, raw.get("start_time_utc"))
            or not _strict_fixture_date(pick, gl, quoted_start)
            or raw.get("fixture_final") is not True
            or raw.get("fixture_athlete_name_unique") is not True
            or not gl.get("game_id") or str(gl.get("source_game_id") or "") != str(gl.get("game_id"))
            or not (to_float(gl.get("minutes"), 0) > 0)):
        return False
    matched = _ordered_fixture_match(pick, raw, allow_nba_compound=True)
    if matched is None:
        return False
    away, home = matched
    athlete = raw.get("athlete")
    if not isinstance(athlete, dict) or not str(athlete.get("id") or "").isdigit():
        return False
    if int(athlete["id"]) <= 0:
        return False
    name = norm_name(pick.get("player_name") or pick.get("player") or "")
    official_name = norm_name(athlete.get("displayName") or athlete.get("shortName") or "")
    if not name or name != official_name or name != norm_name(gl.get("player_name") or ""):
        return False
    quoted_athlete = pick.get("official_player_id") or raw_pick.get("official_player_id")
    if norm_name(gl.get("team") or "") not in (away | home):
        return False
    return quoted_athlete is None or str(quoted_athlete) == str(athlete["id"])


_NFL_NATIVE_GAME = re.compile(r"([0-9]{4})_([0-9]{2})_([A-Z]+)_([A-Z]+)")
_NFL_NATIVE_PLAYER = re.compile(r"[0-9]{2}-[0-9]{7}")
_NFL_EVENT_COUNTS = ("targets", "receptions", "rushing_attempts", "passing_touchdowns",
                     "interceptions", "tackles")
_NFL_YARDS = ("receiving_yards", "rushing_yards", "passing_yards")


def _finite_number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _nfl_measured_participation(gl) -> bool:
    """Measured action on a native row: a positive event count, or non-zero yardage
    of either sign (a loss of yards is an observed play). Bare zeros/None are not."""
    return (any(_finite_number(gl.get(k)) and gl[k] > 0 for k in _NFL_EVENT_COUNTS)
            or any(_finite_number(gl.get(k)) and gl[k] != 0 for k in _NFL_YARDS))


def _verified_nfl_crosswalk(pick, gl, quoted_start, player_logs) -> bool:
    """Bookmaker IDs are not nflverse IDs. Bind only a final, native, ordered fixture:
    exact full-name away @ home, UTC kickoff within 15 minutes, the player's team one
    of the two sides, one native GSIS id for that game/name and measured activity.
    """
    raw = gl.get("raw") if isinstance(gl.get("raw"), dict) else {}
    raw_pick = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    gid = str(gl.get("game_id") or "")
    m = _NFL_NATIVE_GAME.fullmatch(gid)
    pid = str(raw.get("player_id") or "")
    if (gl.get("source") != "nflreadpy" or not m or not _NFL_NATIVE_PLAYER.fullmatch(pid)
            or str(gl.get("league") or "").upper() != "NFL"
            or str(pick.get("league") or pick.get("sport") or "").upper() != "NFL"
            or raw.get("fixture_proof_version") != "nfl_v1"
            or str(gl.get("source_game_id") or "") != gid or str(raw.get("game_id") or "") != gid
            or not quoted_start or not _settlement_starts_match(quoted_start, raw.get("start_time_utc"))
            or not _strict_fixture_date(pick, gl, quoted_start)
            or raw.get("fixture_final") is not True
            or raw.get("fixture_athlete_name_unique") is not True
            or not _nfl_measured_participation(gl)):
        return False
    schedule = raw.get("fixture_completed_schedule")
    if (not isinstance(schedule, dict) or schedule.get("game_id") != gid
            or schedule.get("start_time_utc") != raw.get("start_time_utc")
            or (schedule.get("away"), schedule.get("home")) != m.groups()[2:]
            or any(type(schedule.get(k)) is not int for k in ("home_score", "away_score"))):
        return False
    matched = _ordered_fixture_match(pick, raw)
    if matched is None and gid == "2026_16_NE_NYJ":
        # Reviewed BetRivers fixture label only. NFL Game Book pp. 1–2
        # https://static.www.nfl.com/image/upload/v1798457124/gamecenter/ac9e4134-4feb-11f1-abca-2c54536568a9.pdf
        # Canonicalize the two exact names for this ticket only. Retain all
        # native schedule, ordered team, GSIS identity and participation gates.
        features = pick.get("features")
        event = "1028825152"
        label = "NE Patriots @ NY Jets"
        start = "2026-12-27T18:00:00+00:00"
        if (not isinstance(features, dict) or pick.get("id") != 2481
                or pick.get("_source_tables") != ["prop_hunter_picks"]
                or pick.get("result") != "pending" or pick.get("status") != "pending"
                or pick.get("dedup_key") != "mason taylor|receiving_yards over 19.5|19.5|over"
                or pick.get("odds") != 1.76 or type(pick.get("stake")) not in (int, float) or pick["stake"] != 1
                or pick.get("pick_type") != "single" or pick.get("legs") or pick.get("leg_details")
                or pick.get("date") != "2026-12-27" or pick.get("sent_date") != pick["date"]
                or pick.get("market") != "receiving_yards Over 19.5"
                or pick.get("line") != 19.5 or pick.get("prop_line") != 19.5
                or pick.get("direction") != "over" or pick.get("side") != "over"
                or any(pick.get(k) != event for k in ("event_id", "game_id", "source_game_id"))
                or raw_pick.get("game") != label or pick.get("game", label) != label
                or features.get("home_team") != "NY Jets" or features.get("away_team") != "NE Patriots"
                or features.get("odds_observed") is not True
                or any(layer.get("source") != "betrivers_direct" or layer.get("bookmaker") != "betrivers"
                       or layer.get("commence_time", start if layer is pick else None) != start
                       or layer.get("source_event_id", event if layer is pick else None) != event
                       or any(layer.get(k) for k in ("quote_invalidated", "quality_invalidated", "settlement_invalidated"))
                       for layer in (pick, raw_pick, features))
                or pid != "00-0040736" or pick.get("player") != "Mason Taylor"
                or raw.get("player_display_name") != pick["player"]
                or gl.get("team") != "NYJ" or raw.get("team") != "NYJ" or gl.get("opponent") != "NE"
                or schedule.get("start_time_utc") != start or schedule.get("game_date") != pick["date"]
                or (schedule["away_score"], schedule["home_score"]) != (0, 34)
                or (gl.get("targets"), gl.get("receptions")) != (3, 2)
                or gl.get("receiving_yards") != 15 or raw.get("receiving_yards") != 15):
            return False
        matched = _ordered_fixture_match(dict(pick, game="New England Patriots @ New York Jets"), raw)
    if matched is None:
        return False
    ordered = raw["fixture_home_away"]
    if (ordered["away"][-1] != m.group(3) or ordered["home"][-1] != m.group(4)
            or gl.get("team") not in (m.group(3), m.group(4))):
        return False
    name = norm_name(pick.get("player_name") or pick.get("player") or "")
    if not name or name != norm_name(gl.get("player_name") or ""):
        return False
    quoted_athlete = pick.get("official_player_id") or raw_pick.get("official_player_id")
    if quoted_athlete is not None and str(quoted_athlete) != pid:
        return False
    for other in player_logs:
        if (other is not gl
                and str(other.get("game_id") or other.get("source_game_id") or "") == gid
                and norm_name(other.get("player_name") or "") == name):
            return False  # any second observation for this game/name is ambiguity
    return True


def _reviewed_nhl_points_log(pick, logs):
    """Bind one archived sportsbook single to a reviewed final NHL game.

    Official source https://api-web.nhle.com/v1/gamecenter/2026020587/boxscore
    State OFF, CBJ at PHI, 2026-12-22 00:00 UTC. Home forward 8481533
    recorded 0 goals, 1 assist, 1 point, 16:22 TOI. The stored log and
    its independent boxscore receipt must still agree. No grade override.
    """
    gid, pid = "2026020587", "8481533"
    start = "2026-12-22T00:00:00+00:00"
    event = "1028410739"
    day = "2026-12-21"
    key = "trevor zegras|points under 1|1|under"
    fixture = "Columbus Blue Jackets @ Philadelphia Flyers"
    raw, features = pick.get("raw"), pick.get("features")
    if not isinstance(raw, dict) or not isinstance(features, dict):
        return None
    if (pick.get("_source_table") != "prop_hunter_picks"
            or pick.get("_source_tables") != ["prop_hunter_picks"]
            or pick.get("id") != 2442 or pick.get("pick_type") != "single"
            or pick.get("dedup_key") != key or pick.get("pick_key") != key
            or pick.get("date") != day or pick.get("sent_date") != day
            or pick.get("result") != "pending" or pick.get("status") != "pending"
            or pick.get("legs") or pick.get("leg_details") or pick.get("_reporter_only")
            or pick.get("sport") != "NHL" or pick.get("league") != "NHL"
            or pick.get("player") != "Trevor Zegras" or pick.get("player_name") != pick["player"]
            or any(pick.get(k) != event for k in ("game_id", "source_game_id", "event_id"))
            or any(pick.get(k) != "points Under 1" for k in ("market", "market_key", "selection", "prop_type"))
            or pick.get("direction") != "under" or pick.get("side") != "under"
            or any(type(pick.get(k)) not in (int, float) or pick[k] != 1 for k in ("line", "prop_line"))
            or pick.get("book") != "kambi_ub" or pick.get("odds") != 1.92
            or pick.get("odds_decimal") != pick.get("odds")
            or type(pick.get("stake")) not in (int, float) or pick["stake"] != 1
            or raw.get("game") != fixture or features.get("away_team") != "Columbus Blue Jackets"
            or features.get("home_team") != "Philadelphia Flyers"
            or features.get("odds_observed") is not True):
        return None
    for obj in (pick, raw, features):
        if (obj.get("source") != "kambi" or obj.get("bookmaker") != "kambi_ub"
                or any(obj[k] != event for k in ("source_event_id", "game_id", "event_id", "source_game_id") if k in obj)
                or obj.get("commence_time", start) != start
                or obj.get("game", fixture) != fixture
                or str(obj.get("official_player_id", pid)) != pid
                or any(obj.get(k) for k in ("quote_invalidated", "settlement_invalidated", "quality_invalidated"))):
            return None
    if any(obj.get("commence_time") != start or obj.get("source_event_id") != event
           for obj in (raw, features)):
        return None
    matches = [r for r in logs if gid in (r.get("game_id"), r.get("source_game_id"))]
    if len(matches) != 1:
        return None
    row = matches[0]
    native = row.get("raw")
    if not isinstance(native, dict) or unobserved_log(row):
        return None
    from prop_hunter_results_nhl import player_identity
    if (player_identity(row) != pid or native.get("start_time_utc", start) != start
            or native.get("fixture_final", True) is not True
            or any(row.get(k) is not None and row[k] != 1 for k in ("points", "nhl_points"))):
        return None
    url = f"https://api-web.nhle.com/v1/gamecenter/{gid}/boxscore"
    receipt = native.get("nhl_boxscore_blocks")
    if (row.get("source") != "nhl_official_api" or row.get("league") != "NHL"
            or row.get("player_name") != pick["player"]
            or row.get("game_id") != gid or row.get("source_game_id") != gid
            or row.get("game_date") != day or native.get("gameDate") != day
            or str(native.get("gameId")) != gid or native.get("source_player_id") != pid
            or row.get("team") != "PHI" or row.get("opponent") != "CBJ"
            or native.get("teamAbbrev") != "PHI" or native.get("opponentAbbrev") != "CBJ"
            or native.get("homeRoadFlag") != "H"
            or row.get("toi") != "16:22" or native.get("toi") != "16:22"
            or not isinstance(receipt, dict) or receipt.get("source") != url
            or receipt.get("game_id") != gid or receipt.get("game_date") != day
            or receipt.get("player_id") != pid or receipt.get("toi") != "16:22"
            or receipt.get("team") != "PHI" or receipt.get("opponent") != "CBJ"):
        return None
    for obj, counts in ((row, {"hockey_points": 1, "goals": 0, "assists_hockey": 1}),
                        (native, {"points": 1, "goals": 0, "assists": 1})):
        if any(type(obj.get(k)) not in (int, float) or obj[k] != v for k, v in counts.items()):
            return None
    return dict(row, reviewed_final_boxscore=url, start_time_utc=start)


def find_gamelog(
    pick: Dict[str, Any],
    logs: List[Dict[str, Any]],
    aliases=None,
    log_index: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Optional[Dict[str, Any]]:
    pname = pick.get("player_name") or pick.get("player") or pick.get("selection")
    strict_fixture = pick.get("_require_exact_settlement_fixture") is True
    game_id = str(pick.get("game_id") or pick.get("source_game_id") or "")
    raw_pick = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    if not game_id:
        game_id = str(pick.get("event_id") or raw_pick.get("source_event_id") or "")
    quoted_start = _pick_commence_dt(pick)
    player_logs: List[Dict[str, Any]] = []
    if pname and log_index is not None:
        player_logs = list(log_index.get(norm_name(pname), []))
    if not player_logs:
        player_logs = [
            gl for gl in logs
            if (not pname or identity_match(pname, gl.get("player_name"), threshold=94, aliases=aliases))
        ]
    league = str(pick.get("league") or pick.get("sport") or "").upper()
    if league in {"NBA", "WNBA", "MLB", "NFL", "NHL", "NCAAB", "NCAAF", "EUROLEAGUE", "AHL", "SHL", "SWISS_NL"}:
        player_logs = [gl for gl in player_logs if not gl.get("league") or str(gl.get("league")).upper() == league]
    identity_logs = list(player_logs)
    player_logs = [gl for gl in player_logs if not unobserved_log(gl)]
    if not player_logs:
        return None

    if not _pick_ready_for_settlement(pick):
        return None

    mapped_id = _explicit_nba_fixture_id(pick)
    if mapped_id and not (pick.get("game_id") or pick.get("source_game_id")):
        exact = [
            gl for gl in player_logs
            if str(gl.get("game_id") or gl.get("source_game_id") or "") == mapped_id
            and str(gl.get("source") or "") == "espn_summary"
            and str(gl.get("league") or "").upper() == "NBA"
            and norm_name(gl.get("player_name") or "") == "trey lyles"
            and str(gl.get("team") or "").strip().casefold() == "minnesota timberwolves"
            and _date_only(gl.get("game_date")) == date(2026, 12, 16)
        ]
        return exact[0] if len(exact) == 1 else None

    if game_id:
        exact = [
            gl for gl in player_logs
            if str(gl.get("game_id") or gl.get("source_game_id") or "") == game_id
        ]
        if len(exact) == 1:
            gl = exact[0]
            if league == "WNBA" or str(gl.get("league") or gl.get("sport") or "").upper() == "WNBA":
                from prop_hunter_basketball_boxscore import wnba_measured_participation
                if not wnba_measured_participation(gl):
                    return None
            if not _strict_fixture_date(pick, gl, quoted_start):
                return None
            if not pname or norm_name(pname) != norm_name(gl.get("player_name") or ""):
                return None
            raw_log = gl.get("raw") if isinstance(gl.get("raw"), dict) else {}
            official = raw_log.get("start_time_utc")
            if quoted_start and official and not _settlement_starts_match(quoted_start, official):
                return None
            if raw_log.get("fixture_teams") and (pick.get("game") or raw_pick.get("game")):
                if not _strict_fixture_matchup(pick, raw_log):
                    return None
            if (not strict_fixture and raw_log.get("fixture_home_away")
                    and " @ " in str(pick.get("game") or raw_pick.get("game") or "")
                    and _ordered_fixture_match(pick, raw_log) is None):
                return None
            # Equal numeric IDs from distinct namespaces are not proof.
            if _event_namespace_needs_crosswalk(pick, gl):
                return gl if (_verified_ordered_crosswalk(pick, gl, quoted_start)
                              and _unique_crosswalk_athlete(gl, identity_logs)) else None
            return gl
        if len(exact) > 1:
            return None

    target = _pick_target_date(pick)
    if target is None:
        return None

    dated = []
    for gl in player_logs:
        gd = _date_only(gl.get("game_date") or gl.get("date"))
        if gd is None:
            continue
        delta = (gd - target).days
        start_dt = _pick_commence_dt(pick)
        # For North-American late-night events, a UTC start shortly after midnight
        # can legitimately have an official local game_date one day earlier.
        allow_previous_day = bool(start_dt and start_dt.hour < 7)
        # NFL sportsbook feeds can label Thursday/Sunday night games by UTC date
        # while nflverse uses the local US gameday.  Accept the immediately
        # previous official gameday for NFL as well, but never a later gamelog.
        league = str(pick.get("league") or pick.get("sport") or "").upper()
        if strict_fixture:
            allow_previous_day = allow_previous_day or league in {"NFL", "AMERICAN_FOOTBALL"}
        # Settlement may match the official event date, or the previous local
        # calendar date. Never match a later gamelog (+1/+2 days): that can
        # grade a future card against a different game by the same player.
        if delta == 0 or (delta == -1 and allow_previous_day):
            # An observed official UTC start disambiguates duplicate/local-day
            # rows. Never use a known different event just because dates match.
            raw_log = gl.get("raw") if isinstance(gl.get("raw"), dict) else {}
            official_start = raw_log.get("start_time_utc")
            verified_start = False
            if quoted_start and official_start:
                if not _settlement_starts_match(quoted_start, official_start):
                    continue
                verified_start = True
            if strict_fixture:
                if not verified_start or not _strict_fixture_matchup(pick, raw_log):
                    continue
            elif not ((_verified_ordered_crosswalk(pick, gl, quoted_start)
                       and _unique_crosswalk_athlete(gl, identity_logs))
                      or _verified_nfl_crosswalk(pick, gl, quoted_start, identity_logs)):
                continue
            dated.append((-1 if verified_start else abs(delta), 0 if delta == 0 else 1, gl))
    if not dated:
        if league == "NHL" and pick.get("id") == 2442 and not strict_fixture:
            return _reviewed_nhl_points_log(pick, identity_logs)
        return None  # No name/day-only fallback after missing or conflicting fixture proof.
    dated.sort(key=lambda x: (x[0], x[1]))
    best_rank = dated[0][:2]
    best = [gl for dist, pref, gl in dated if (dist, pref) == best_rank]
    if len(best) != 1:
        return None
    chosen = best[0]
    if league == "WNBA" or str(chosen.get("league") or chosen.get("sport") or "").upper() == "WNBA":
        from prop_hunter_basketball_boxscore import wnba_measured_participation
        if not wnba_measured_participation(chosen):
            return None
    return chosen

def _load_relevant_gamelogs(picks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Load only current gamelogs for players that actually have pending picks.

    The old global newest-N query became unsafe once backfills pushed the table
    above 100k rows: recent WNBA/NHL rows could sit outside the newest 20k ids
    and remain pending forever.  Filter by normalized player names + game date
    instead, then page deterministically.
    """
    names = sorted({
        norm_name(p.get("player_name") or p.get("player") or p.get("selection"))
        for p in (picks or [])
        if norm_name(p.get("player_name") or p.get("player") or p.get("selection"))
    })
    if not names:
        return []  # No eligible player; do not initialize the database or touch history.

    from prop_hunter_shared_utils import (
        _check_quota, _raise_on_quota, _reserve_read, _measure_read,
        SupabaseQuotaError, SupabaseBudgetError,
    )
    _check_quota()
    sb = supabase_client()
    if sb is None:
        raise RuntimeError("Supabase unavailable for targeted settlement gamelogs; picks remain pending")

    dates = [d for d in (_pick_target_date(p) for p in (picks or [])) if d is not None]
    today = datetime.now(timezone.utc).date()
    lookback = max(3, int(os.getenv("PH_SETTLE_LOOKBACK_DAYS", "14")))
    floor = today - timedelta(days=lookback)
    # Pending debt can be months old (legacy WNBA/MLB).  Do not clamp the
    # targeted read to the recent lookback window: collectors may have just
    # backfilled exactly those historical player/date rows.  The query is
    # already bounded by pending player names, so widening to the oldest
    # pending date remains deterministic and avoids scanning unrelated players.
    oldest_pending = min(dates) if dates else floor
    newest_pending = max(dates) if dates else today
    start = oldest_pending - timedelta(days=1)
    end = min(newest_pending, today + timedelta(days=2)) + timedelta(days=2)

    rows: List[Dict[str, Any]] = []
    seen_ids = set()
    batch_size = max(20, min(100, int(os.getenv("PH_SETTLE_PLAYER_BATCH", "80"))))
    page_size = 1000
    try:
        for offset in range(0, len(names), batch_size):
            batch = names[offset:offset + batch_size]
            start_row = 0
            while True:
                q = (
                    sb.table("prop_hunter_player_gamelogs")
                    .select("*")
                    .in_("normalized_name", batch)
                    .gte("game_date", start.isoformat())
                    .lte("game_date", end.isoformat())
                    .order("id", desc=True)
                )
                _check_quota()
                _reserve_read("prop_hunter_player_gamelogs", "*", page_size)
                res = q.range(start_row, start_row + page_size - 1).execute()
                chunk = getattr(res, "data", None)
                if not isinstance(chunk, list) or len(chunk) > page_size or any(not isinstance(r, dict) for r in chunk):
                    raise RuntimeError("targeted gamelog read returned malformed page")
                _measure_read("prop_hunter_player_gamelogs", "*", chunk)
                # Offset pagination across changing rows can repeat an id. Do
                # not quietly accept a window with a missing/repeated row.
                ids = [str(r["id"]) for r in chunk if r.get("id") is not None]
                if len(ids) != len(chunk) or len(set(ids)) != len(ids) or seen_ids.intersection(ids):
                    raise RuntimeError("targeted gamelog page has missing or repeated ids")
                seen_ids.update(ids)
                rows.extend(chunk)
                if len(chunk) < page_size:
                    break
                start_row += page_size
        log(
            f"settler gamelogs targeted: players={len(names)} "
            f"window={start.isoformat()}..{end.isoformat()} rows={len(rows)}"
        )
        return rows
    except (SupabaseQuotaError, SupabaseBudgetError):
        raise
    except Exception as exc:
        _raise_on_quota(exc)
        # A failed page is not an empty history. No partial rows or unrelated
        # newest-N read may reach settlement/fallback grading.
        raise RuntimeError("targeted settler gamelog read failed; picks remain pending") from exc


def load_picks():
    return select_pick_rows(limit=int(os.getenv("SETTLE_PICK_LIMIT", "5000")))


def mark_source_pick_settled(pick: Dict[str, Any], status: str) -> None:
    """Mirror a verified settlement back to every source pick table.

    Results remain the audit source of truth, but leaving the original row
    pending makes backlog metrics and future collector work repeat forever.
    Match by date + dedup_key so merged legacy/canonical rows are both updated
    without relying on colliding numeric IDs.
    """
    if status == "void" and _reviewed_george_dnd(pick) is None:
        return
    if status not in {"win", "won", "loss", "lost", "push", "void"}:
        return
    sb = supabase_client()
    if sb is None:
        return
    dk = pick.get("dedup_key")
    dt = pick.get("sent_date") or pick.get("date")
    if not dk or not dt:
        return
    if (status == "push" and pick.get("id") == 2442 and pick.get("league") == "NHL"
            and pick.get("_source_tables") == ["prop_hunter_picks"]
            and pick.get("event_id") == "1028410739" and dt == "2026-12-21"
            and dk == "trevor zegras|points under 1|1|under"):
        # Only the still-pending reviewed source row, never a date/key sweep.
        sb.table("prop_hunter_picks").update({"result": status, "status": status}).eq(
            "id", pick["id"]).eq("dedup_key", dk).eq("date", dt).eq(
            "event_id", pick["event_id"]).eq("status", "pending").eq("result", "pending").execute()
        return
    if status == "void" and str(pick.get("id")) in {"2437", "2439"}:
        # Exact source table + primary key; the two reviewed inactive singles
        # have no matching legacy rows. Do not sweep a same-date/key collision.
        try:
            sb.table("prop_hunter_picks").update(
                {"result": "void", "status": "void", "profit": 0.0, "profit_units": 0.0}
            ).eq("id", pick["id"]).eq("date", str(dt)[:10]).eq("sent_date", str(dt)[:10]).eq(
                "dedup_key", dk).eq("source_game_id", pick["source_game_id"]).eq(
                "event_id", pick["event_id"]).eq("game_id", pick["game_id"]).eq(
                "status", "pending").eq("result", "pending").execute()
        except Exception as e:
            warn(f"reviewed NBA settlement mirror failed for {dk}: {e}")
        return
    from prop_hunter_shared_utils import _single_pick_scope_required, _single_pick_scope
    single = _single_pick_scope_required(pick)
    scope = _single_pick_scope(pick) if single else None
    if single and scope is None:
        warn("Source pick mirror held: unscoped historical single")
        return
    for table in (pick.get("_source_tables") or [pick.get("_source_table")]):
        if table not in {"prop_hunter_picks", "prop_picks"}:
            continue
        payload = {"result": status, "status": status}
        try:
            q = sb.table(table).update(payload).eq("dedup_key", dk).eq("date", str(dt)[:10])
            if single:
                q = q.eq("event_id", scope[0]).eq("bookmaker", scope[1])
            q.execute()
        except Exception as e:
            warn(f"{table} settlement mirror failed for {dk}: {e}")

def persist_settlements(rows):
    """Only close source picks after the auditable result write succeeds."""
    if not rows:
        return
    sb = supabase_client()
    if sb is None:
        raise RuntimeError("Supabase missing; source picks remain pending")
    for offset in range(0, len(rows), 200):
        batch = rows[offset:offset + 200]
        sb.table("prop_hunter_results").upsert(batch, on_conflict="result_id").execute()
        for row in batch:
            mark_source_pick_settled(row["pick_raw"], row["result"])


def _espn_fallback_gamelog(pick: Dict[str, Any], stat: str) -> Optional[Dict[str, Any]]:
    """Legacy name/day service returns no official fixture or athlete crosswalk.

    It cannot independently authorize a settlement. The normal collectors
    may still supply verified source-native gamelogs for find_gamelog().
    """
    return None


def _nba_accumulator_legs(picks):
    """Build read-only reporter subjects from original, separately scoped legs."""
    floor = datetime.now(timezone.utc).date() - timedelta(days=5)
    for ticket in picks:
        day = _date_only(ticket.get("sent_date") or ticket.get("date"))
        if day is None or day < floor or ticket.get("quote_invalidated") or ticket.get("settlement_invalidated"):
            continue
        if str(ticket.get("sport") or ticket.get("league") or "").upper() != "NBA":
            continue
        if str(ticket.get("pick_type") or ticket.get("type") or "").lower() not in {"betbuilder","kombi2","combo","cross_mix"}:
            continue
        for leg in ticket.get("leg_details") or []:
            if not isinstance(leg, dict) or not all(leg.get(key) for key in
                    ("player","market","game","event_id","commence_time")):
                continue
            if line_of_pick(leg) is None:
                continue
            yield {**leg, "league":"NBA", "sport":"NBA", "_require_exact_settlement_fixture":True,
                   "_reporter_only":True, "sent_date":ticket.get("sent_date") or ticket.get("date")}


def _reviewed_george_dnd(pick: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Exact reviewed historical NBA singles, never infer DNP from an absent log."""
    raw = pick.get("raw") if isinstance(pick.get("raw"), dict) else {}
    # Only these two exact historical single rows were reviewed against the
    # official final NBA books. Provider event IDs are separately scoped;
    # neither a name/date fuzzy match nor a missing stat is evidence.
    reviewed = {
        "2437": ("Tyler Herro", "points", 17.5, "34976406",
                 "milwaukee bucks @ san antonio spurs", "2026-12-22T01:00:00+00:00",
                 "0022600417", "MILSAS", "Inactive"),
        "2439": ("Darius Garland", "assists", 6.5, "34975441",
                 "denver nuggets @ los angeles clippers", "2026-12-22T03:30:00+00:00",
                 "0022600419", "DENLAC", "Inactive (rest)"),
    }.get(str(pick.get("id")))
    if reviewed:
        name, stat, line, provider_id, game, start, nba_id, book, participation = reviewed
        market = f"{stat} over {line}"
        features = pick.get("features") if isinstance(pick.get("features"), dict) else {}
        if (pick.get("pick_type") != "single"
                or pick.get("_source_table") != "prop_hunter_picks"
                or pick.get("_source_tables") != ["prop_hunter_picks"]
                or isinstance(pick.get("odds"), bool) or isinstance(pick.get("stake"), bool)
                or to_float(pick.get("odds")) != 1.77 or to_float(pick.get("stake")) != 1.0
                or pick.get("legs") or pick.get("leg_details") or pick.get("_reporter_only")
                or any(layer.get(key) for layer in (pick, raw, features)
                       for key in ("quote_invalidated", "settlement_invalidated", "quality_invalidated"))
                or str(pick.get("sent_date") or pick.get("date") or "") != "2026-12-21"
                or any(str(pick[field]) != "2026-12-21" for field in ("sent_date", "date") if pick.get(field))
                or pick.get("dedup_key") != f"{name.lower()}|{market}|{line}|over"
                or str(pick.get("league") or pick.get("sport") or "").upper() != "NBA"
                or any(str(pick[field]).upper() != "NBA" for field in ("league", "sport") if pick.get(field))
                or norm_name(pick.get("player_name") or pick.get("player") or "") != name.lower()
                or any(norm_name(pick[field]) != name.lower() for field in ("player_name", "player") if pick.get(field))
                or str(raw.get("source_event_id")) != provider_id
                or any(str(pick.get(field)) != provider_id for field in ("source_game_id", "event_id", "game_id"))
                or any(str(layer[field]) != provider_id for layer in (raw, features)
                       for field in ("source_event_id", "event_id", "game_id", "source_game_id") if layer.get(field))
                or str(raw.get("game") or "").strip().casefold() != game
                or any(str(layer["game"]).strip().casefold() != game for layer in (pick, features) if layer.get("game"))
                or _pick_commence_dt({"raw": raw}) != datetime.fromisoformat(start)
                or _pick_commence_dt(pick) != datetime.fromisoformat(start)
                or (features.get("commence_time") and _pick_commence_dt({"raw": features}) != datetime.fromisoformat(start))
                or str(pick.get("market") or "").strip().casefold() != market
                or any(str(pick[field]).strip().casefold() != market for field in ("prop_type", "selection", "market_key") if pick.get(field))
                or any(isinstance(pick[field], bool) or to_float(pick[field]) != line
                       for field in ("point", "line", "prop_line", "threshold") if pick.get(field) is not None)
                or detect_stat(pick.get("market")) != stat
                or any(str(pick[field]).strip().lower() != "over" for field in ("side", "direction", "over_under", "pick_side") if pick.get(field))
                or side_of_pick(pick) != "over" or line_of_pick(pick) != line
                or not _pick_ready_for_settlement(pick)):
            return None
        return {"league": "NBA", "player_name": name, "game_id": nba_id,
                "source": "official_nba_final_book", "participation": participation,
                "official_url": f"https://statsdmz.nba.com/pdfs/20261221/20261221_{book}_book.pdf"}
    if (str(pick.get("id")) != "2284"
            or pick.get("pick_type") != "single"
            or str(pick.get("sent_date") or pick.get("date") or "") != "2026-12-16"
            or pick.get("dedup_key") != "paul george|blocks under 1.5|1.5|under"
            or (pick.get("game") and str(pick.get("game")).strip().casefold() !=
                "washington wizards @ boston celtics")
            or pick.get("legs") or pick.get("leg_details")
            or str(pick.get("league") or pick.get("sport") or "").upper() != "NBA"
            or norm_name(pick.get("player_name") or pick.get("player") or "") != "paul george"
            or str(raw.get("source_event_id")) != "1028754357"
            or str(pick.get("source_game_id") or pick.get("event_id") or pick.get("game_id")) != "1028754357"
            or str(raw.get("game") or "").strip().casefold() != "washington wizards @ boston celtics"
            or _pick_commence_dt(pick) != datetime.fromisoformat("2026-12-17T00:00:00+00:00")
            or detect_stat(pick.get("market")) != "blocks"
            or any(str(pick.get(field) or "under").lower() != "under" for field in ("side", "direction"))
            or side_of_pick(pick) != "under" or line_of_pick(pick) != 1.5
            or not _pick_ready_for_settlement(pick)):
        return None
    return {"league": "NBA", "player_name": "Paul George", "game_id": "0022600368",
            "source": "official_nba_final_book", "participation": "DND",
            "official_url": "https://www.nba.com/wizards/game/0022600368-wizards-vs-celtics-boston-ma-12-16-2026"}


def main():
    all_picks = load_picks()
    pending_status = {"", "pending", "open", "none", "null", "unsettled"}
    picks = [
        p for p in all_picks
        if str(p.get("status") or p.get("result") or "pending").lower() in pending_status
    ]
    picks += list(_nba_accumulator_legs(all_picks))
    logs = _load_relevant_gamelogs(picks)
    settled = []
    reporter_only = []
    aliases = learn_aliases(list(picks) + list(logs))
    log_index = build_log_index(logs)
    for p in picks:
        from prop_hunter_mlb_pa import batter_k_scope
        batter_scope = batter_k_scope(p)
        if batter_scope == "blocked":
            continue
        stat = "strikeouts_batter" if batter_scope == "batter" else detect_stat(
            p.get("market") or p.get("prop_type") or p.get("selection"))
        if not stat:
            continue
        dnd = _reviewed_george_dnd(p)
        gl = dnd or find_gamelog(p, logs, aliases=aliases, log_index=log_index)
        if not gl:
            # Only validated gamelogs or the individually reviewed DNP can grade.
            continue
        value = None if dnd else stat_value(gl, stat)
        side = side_of_pick(p)
        line = line_of_pick(p)
        status = "void" if dnd else result_for_value(value, line, side)
        if status == "no_result":
            continue
        shadow = p.get("_reporter_only") is True
        if shadow:
            official = gl.get("raw") if isinstance(gl.get("raw"),dict) else {}
            start = _pick_commence_dt(p)
            if (gl.get("source") != "espn_summary" or not gl.get("game_id")
                    or not (to_float(gl.get("minutes"),0) > 0)
                    or norm_name(p.get("player")) != norm_name(gl.get("player_name"))
                    or not start or not _settlement_starts_match(start,official.get("start_time_utc"))
                    or not _strict_fixture_date(p,gl,start) or not _strict_fixture_matchup(p,official)):
                continue
        pid = pick_id(p)
        # actual_value ist in Supabase eine double-precision-Spalte. Fuer binaere
        # Maerkte (Anytime TD, To Score, Double Double ...) liefert stat_value()
        # einen bool True/False — der als String "false" nach Postgres ginge und
        # den ganzen Settlement-Upsert mit "invalid input syntax for type double
        # precision" abbrechen laesst (blockte ALLE Settlements). Bool -> 1.0/0.0.
        actual_num = float(value) if isinstance(value, bool) else value
        (reporter_only if shadow else settled).append({
            "result_id": hash_key("pick", pid),
            "pick_id": pid,
            "sport": p.get("sport") or gl.get("sport"),
            "league": p.get("league") or gl.get("league"),
            "player_name": p.get("player_name") or p.get("player") or gl.get("player_name"),
            "normalized_name": norm_name(p.get("player_name") or p.get("player") or gl.get("player_name")),
            "market": p.get("market") or p.get("prop_type") or p.get("selection"),
            "stat_key": stat,
            "line": line,
            "side": side,
            "actual_value": actual_num,
            "result": status,
            "game_id": gl.get("game_id"),
            "settled_at": now_iso(),
            "pick_raw": p,
            "result_raw": gl,
        })
    safe_json_write(OUT, settled)
    if os.getenv("RUNNER_TEMP"):
        safe_json_write(os.path.join(os.environ["RUNNER_TEMP"], "prop_hunter_combo_leg_evidence.json"), reporter_only)
    persist_settlements(settled)
    log(f"settler done: picks={len(picks)} logs={len(logs)} settled={len(settled)}")

if __name__ == "__main__":
    main()
