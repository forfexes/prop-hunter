#!/usr/bin/env python3
"""PROP HUNTER v3 — Single File Edition
MLB / NBA / WNBA / NFL Player Props Tipster
Verified multisport player-prop engine
"""
from __future__ import annotations
from math import prod
import asyncio, hashlib, json, logging, os, re, time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Literal, Optional, Set, Tuple
import requests
from pydantic import BaseModel, ConfigDict, Field, field_validator, ValidationError

PH_RUNTIME_VERSION = "13.9.1-LIVE-ODDS-RECOVERY"

def norm_name(s) -> str:
    """IDENTISCH zu prop_hunter_shared_utils.norm_name — für korrektes DB-Matching
    gegen normalized_name in prop_hunter_player_gamelogs."""
    s = str(s or "").strip().lower()
    s = re.sub(r"[^a-z0-9\s\.\-']", " ", s)
    return re.sub(r"\s+", " ", s).strip()

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
def _csv(k): return [x.strip() for x in os.environ.get(k,"").split(",") if x.strip()]
ODDS_API_KEYS  = _csv("ODDS_API_KEY")
GEMINI_KEYS    = _csv("GEMINI_API_KEY")
GROQ_KEYS      = _csv("GROQ_API_KEY")
BALLDONTLIE_KEY= os.environ.get("BALLDONTLIE_API_KEY","")
BDL_KEY = BALLDONTLIE_KEY
# The collector supports several rotated keys. Respect its modern multi-key
# secret as a readiness signal; the collector itself performs the rotation.
# Keep older secret names for existing installations.
ODDSPAPI_KEY = next((
    piece.strip()
    for envname in ("ODDSPAPI_KEYS", "ODDSPAPI_KEY", "ODDSPAPI", "ODDSPAPI_API_KEY")
    for piece in re.split(r"[,;\r\n]+", os.environ.get(envname, "") or "")
    if piece.strip()
), "")
SPORTSGAMEODDS_KEY = next((
    str(os.environ.get(name) or "").strip()
    for name in ("SPORTSGAMEODDS_KEY", "SPORTSGAMEODDS_API_KEY", "SPORTS_GAME_ODDS_KEY")
    if str(os.environ.get(name) or "").strip()
), "")
SUPABASE_URL   = os.environ.get("SUPABASE_URL","")
SUPABASE_KEY   = os.environ.get("SUPABASE_KEY","")
TG_TOKEN       = os.environ.get("TELEGRAM_BOT_TOKEN","")
TG_CHAT        = os.environ.get("TELEGRAM_CHAT_ID","")
ODDS_BASE      = "https://api.the-odds-api.com/v4"
BOOKMAKERS     = "bet365,draftkings,fanduel,betmgm,williamhill,pinnacle"
SHARP_BOOK     = "pinnacle"
UA             = "Mozilla/5.0 PropHunter/3.0"
HTTP_H         = {"User-Agent": UA}
TIMEOUT        = 30
MAX_EVENTS     = 8
MAX_PROPS_AI   = 70
KELLY_F        = 0.25
MAX_STAKE      = 1.5
MIN_STAKE      = 0.1
CACHE_TTL      = 6*3600
CACHE_FILE     = "odds_cache.json"
HISTORY_FILE   = "picks_history.json"
CLV_FILE       = "clv_history.json"
LOOKAHEAD_H    = 12
PM_MAX         = 5
STATCAST_DAYS  = 30
NBA_LAST_N     = 10
NFL_LAST_N     = 5
AI_TOKENS      = int(os.getenv("PH_AI_TOKENS", "8000"))
AI_TEMP        = 0.6
AI_RETRY       = max(0, int(os.getenv("PH_AI_RETRY", "0")))

# ─────────────────────────────────────────────
# STRICT PICK FILTERS (v4)
# Ziel: weniger Tipps, bessere Qualität, keine negativen Edges, Basket immer mit Line.
# Alle Edge-Werte sind Prozentpunkte, z.B. +3.0 = +3%.
MIN_EDGE_SINGLE       = 3.0
MIN_EDGE_BASKET       = 3.0
MIN_EDGE_HR           = 1.0
MIN_PROB_BASKET       = 0.57
MIN_PROB_MLB_HITS     = 0.62
MIN_PROB_MLB_HR       = 0.12
MIN_PROB_MLB_OTHER    = 0.55
MIN_PROB_LOTTERY_LEG  = 0.58
MIN_PROB_OTHER_SPORTS = 0.55
MIN_EDGE_OTHER_SPORTS = 1.5
# TD scorer markets are naturally lower-probability than yardage/reception props.
# Require real gamelog history + positive edge instead of an inappropriate 55% floor.
MIN_GAMES_TD          = 6
MIN_PROB_ANYTIME_TD   = 0.25
MIN_EDGE_ANYTIME_TD   = 3.0
MIN_PROB_2PLUS_TD     = 0.08
MIN_EDGE_2PLUS_TD     = 5.0
MIN_PROB_3PLUS_TD     = 0.03
MIN_EDGE_3PLUS_TD     = 8.0
MAX_SINGLES_TOTAL     = int(os.getenv("PH_MAX_SINGLES", "0") or 0)  # 0 = no hard cap; +EV filter decides
RESCUE_MAX_PICKS      = max(12, min(20, int(os.getenv("PH_RESCUE_MAX_PICKS", "18") or 18)))
RESCUE_FILL_TARGET    = max(8, min(RESCUE_MAX_PICKS, int(os.getenv("PH_RESCUE_FILL_TARGET", "12") or 12)))
MAX_HR_SINGLES        = int(os.getenv("PH_MAX_HR_SINGLES", "0") or 0)  # 0 = no global HR cap
MAX_COMBOS_TOTAL      = 2
MAX_LOTTERY_TOTAL     = 2
MAX_LOTTERY_LEGS      = 10  # Mini 2-3, Standard 4-5, Super 6-8, Mega 9-10; bookmaker quote gate still applies

GEMINI_MODEL   = os.getenv("GEMINI_MODEL", "gemini-3.6-flash").strip() or "gemini-3.6-flash"
GROQ_MODELS    = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")
FUZZY_THR      = 85
LINEUP_THR     = 88


# HR HUNTER SETTINGS:
# Für volle MLB/WNBA Slates:
# - bis 12 Singles total
# - bis 3 Singles pro Spiel
# - bis 2 Combos
# - bis 2 Lottery
# Schutz bleibt: keine negative Edge, Basket nur mit Line.

# ─────────────────────────────────────────────
# LOGGING
# ─────────────────────────────────────────────
_LOG_DONE = False
def setup_logging(level=logging.INFO):
    global _LOG_DONE
    if _LOG_DONE: return
    root = logging.getLogger(); root.setLevel(level); root.handlers.clear()
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", datefmt="%H:%M:%S")
    sh = logging.StreamHandler(); sh.setFormatter(fmt); root.addHandler(sh)
    try:
        fh = RotatingFileHandler("prophunter.log", maxBytes=2_000_000, backupCount=3)
        fh.setFormatter(fmt); root.addHandler(fh)
    except OSError: pass
    for n in ("urllib3","requests","httpx"): logging.getLogger(n).setLevel(logging.WARNING)
    _LOG_DONE = True
setup_logging()
log = logging.getLogger("prophunter")

# ─────────────────────────────────────────────
# DATA+ VISIBLE LOGGING / CACHE HELPERS
# ─────────────────────────────────────────────
DATA_PLUS_CACHE_FILE = "prop_hunter_data_cache.json"

def log_data_plus_cache_status():
    try:
        if not os.path.exists(DATA_PLUS_CACHE_FILE):
            log.warning("DATA+ cache missing: %s", DATA_PLUS_CACHE_FILE)
            return {}
        with open(DATA_PLUS_CACHE_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        mlb = data.get("mlb", {}) if isinstance(data, dict) else {}
        wnba = data.get("wnba", {}) if isinstance(data, dict) else {}
        nba = data.get("nba", {}) if isinstance(data, dict) else {}
        nfl = data.get("nfl", {}) if isinstance(data, dict) else {}
        log.info(
            "DATA+ cache found: %s | MLB batters=%d pitchers=%d team_k=%d | NBA events=%d WNBA events=%d NFL events=%d",
            DATA_PLUS_CACHE_FILE,
            len(mlb.get("batters_basic", {}) or {}),
            len(mlb.get("pitchers_basic", {}) or {}),
            len(mlb.get("team_k_rates", {}) or {}),
            len(((nba.get("scoreboard", {}) or {}).get("events", []) or [])),
            len(((wnba.get("scoreboard", {}) or {}).get("events", []) or [])),
            len(((nfl.get("scoreboard", {}) or {}).get("events", []) or [])),
        )
        return data
    except Exception as e:
        log.warning("DATA+ cache read failed: %s", e)
        return {}

def apply_data_plus_visible(props):
    data = log_data_plus_cache_status()
    before = len(props or [])
    if not props:
        log.info("DATA+ enrichment skipped: no props")
        return props
    try:
        from prop_hunter_scoring import apply_data_plus_to_props
        try:
            out = apply_data_plus_to_props(props, data)
        except TypeError:
            out = apply_data_plus_to_props(props)
        log.info("DATA+ enrichment applied: props=%d → %d", before, len(out or []))
        return out or props
    except Exception as e:
        log.warning("DATA+ enrichment skipped: %s", e)
        return props

def limit_singles_per_game(picks, max_per_game=0):
    try:
        if not max_per_game or int(max_per_game) <= 0:
            return picks
        singles = [p for p in picks if getattr(p, "type", None) == "single"]
        others = [p for p in picks if getattr(p, "type", None) != "single"]
        kept = []
        counts = {}
        for p in singles:
            game = (getattr(p, "game", None) or getattr(p, "team", None) or "unknown").strip()
            counts.setdefault(game, 0)
            if counts[game] < max_per_game:
                kept.append(p)
                counts[game] += 1
        if len(kept) != len(singles):
            log.info("per-game cap: singles %d → %d (max %d/game)", len(singles), len(kept), max_per_game)
        return kept + others
    except Exception as e:
        log.warning("per-game cap skipped: %s", e)
        return picks

# Suppress noisy font warnings
logging.getLogger("matplotlib").setLevel(logging.ERROR)
logging.getLogger("PIL").setLevel(logging.ERROR)

# ─────────────────────────────────────────────
# SEASON DETECTION
# ─────────────────────────────────────────────
def season_for(sport, now=None):
    now = now or datetime.now(timezone.utc); y,m = now.year,now.month
    if sport=="baseball_mlb": return y if 3<=m<=11 else y-1
    if sport in ("basketball_nba","basketball_euroleague"): return y-1 if m<10 else y
    if sport=="basketball_wnba": return y if 5<=m<=10 else y-1
    if sport=="americanfootball_nfl": return y-1 if m<8 else y
    if sport=="icehockey_nhl": return y-1 if m<9 else y
    return y
def is_nfl_offseason(): return datetime.now(timezone.utc).month in (2,3,4,5,6,7)
YEAR_MLB=season_for("baseball_mlb"); YEAR_NBA=season_for("basketball_nba")
YEAR_NFL=season_for("americanfootball_nfl")
YEAR_NHL=season_for("icehockey_nhl")
log.info("seasons: MLB=%s | NBA=%s-%02d | NFL=%s%s | NHL=%s-%02d",
    YEAR_MLB, YEAR_NBA, (YEAR_NBA+1)%100, YEAR_NFL, " (OFF)" if is_nfl_offseason() else "",
    YEAR_NHL, (YEAR_NHL+1)%100)

# ─────────────────────────────────────────────
# MODELS
# ─────────────────────────────────────────────
class Prop(BaseModel):
    model_config = ConfigDict(extra="allow")
    player:str; market:str; odds:float=Field(gt=1,lt=1000); point:Optional[float]=None
    sport:str; emoji:str; game:str; home:Optional[str]=None; away:Optional[str]=None
    commence_time:Optional[datetime]=None; pinnacle_odds:Optional[float]=None
    pinnacle_opp_odds:Optional[float]=None; game_total:Optional[float]=None
    enrichment:Optional[str]=None; features:dict=Field(default_factory=dict)

PickType=Literal["single","ladder","betbuilder","kombi2","kombi3","big","super","lottery"]
class LadderLeg(BaseModel):
    market:str; odds:float=Field(gt=1); stake:float=Field(ge=0)
    point:Optional[float]=None; direction:Optional[str]=None
    probability:Optional[float]=Field(default=None,ge=0,le=1)
    edge_pct:Optional[float]=None; bookmaker:Optional[str]=None
class Pick(BaseModel):
    model_config = ConfigDict(extra="allow")
    type:PickType; odds:float=Field(gt=1); stake:float=Field(ge=0,le=6)
    tier:Optional[int]=None; emoji:Optional[str]=None; player:Optional[str]=None
    team:Optional[str]=None; market:Optional[str]=None
    direction:Optional[Literal["over","under","yes","no"]]=None
    probability:Optional[float]=Field(default=None,ge=0,le=1)
    analysis:Optional[str]=None; legs:Optional[List[str]]=None
    picks:Optional[List[LadderLeg]]=None; game:Optional[str]=None
    ev:Optional[float]=None; edge_pct:Optional[float]=None
    @field_validator("stake")
    @classmethod
    def cap(cls,v,info):
        # Only a six-rung Ladder may have a six-unit ticket total.
        if v > 5.0 and info.data.get("type") != "ladder":
            raise ValueError("Non-ladder stake exceeds 5u")
        return round(v,2)
class HistoricalPick(BaseModel):
    date:str; player:str; team:str; market:str; sport:str; odds:float; stake:float
    direction:Optional[str]=None; probability:Optional[float]=None; dedup_key:str
    result:Optional[str]="pending"; profit:Optional[float]=None
    closing_odds:Optional[float]=None; clv_pct:Optional[float]=None
    created_at:str=Field(default_factory=lambda:datetime.now(timezone.utc).isoformat())

def dedup_key(player,market,point,direction):
    return "|".join([(player or "").lower().strip(),(market or "").lower().strip(),
                     f"{point:g}" if point is not None else "",(direction or "over").lower()])


# ─────────────────────────────────────────────
# SPORTS / MARKETS
# ─────────────────────────────────────────────
from typing import NamedTuple
class Market(NamedTuple):
    key:str; label:str; min_point:Optional[float]; min_odds:float
class SportCfg(NamedTuple):
    emoji:str; name:str; markets:List[Market]
SPORTS:Dict[str,SportCfg]={
    "baseball_mlb":SportCfg("⚾","MLB",[
        Market("batter_home_runs","Home Run",None,3.5),
        Market("batter_hits","Hits Over 1.5",None,1.7),
        Market("batter_total_bases","Total Bases",None,1.8),
        Market("pitcher_strikeouts","Pitcher K",None,1.8),
        Market("batter_stolen_bases","Stolen Base",None,4.0),
        Market("batter_rbis","RBI",None,2.5),
        Market("pitcher_outs","Outs Recorded",None,1.8),
        Market("pitcher_earned_runs","Earned Runs U",None,1.8),
        Market("pitcher_hits_allowed","Hits Allowed U",None,1.8),
    ]),
    "basketball_nba":SportCfg("🏀","NBA",[
        Market("player_rebounds_assists","Rebounds+Assists",10,1.8),
        Market("player_points_rebounds_assists","PRA",35,1.8),
        Market("player_points_rebounds","PR",30,1.8),
        Market("player_points_assists","PA",30,1.8),
        Market("player_rebounds_alternate","Rebounds",8,1.9),
        Market("player_assists_alternate","Assists",6,1.9),
        Market("player_threes_alternate","3PM",2,1.9),
        Market("player_double_double","Double Double",None,2.5),
        Market("player_points_alternate","Points",25,3.5),
        Market("player_blocks_alternate","Blocks",2,3.5),
        Market("player_steals_alternate","Steals",2,3.5),
        Market("player_triple_double","Triple Double",None,4.5),
    ]),
    "basketball_wnba":SportCfg("🏀","WNBA",[
        Market("player_rebounds_assists","Rebounds+Assists",8,1.8),
        Market("player_points_rebounds_assists","PRA",20,1.8),
        Market("player_points_rebounds","PR",18,1.8),
        Market("player_points_assists","PA",18,1.8),
        Market("player_points_alternate","Points",15,3.5),
        Market("player_rebounds_alternate","Rebounds",6,1.9),
        Market("player_assists_alternate","Assists",5,1.9),
        Market("player_threes_alternate","3PM",2,2.0),
        Market("player_double_double","Double Double",None,2.5),
        Market("player_triple_double","Triple Double",None,6.0),
    ]),
    "basketball_ncaab":SportCfg("🏀","NCAAB",[
        Market("player_points","Points",None,1.65),
        Market("player_rebounds","Rebounds",None,1.65),
        Market("player_assists","Assists",None,1.65),
        Market("player_threes","3PM",None,1.70),
        Market("player_points_alternate","Points Alt",None,1.80),
        Market("player_rebounds_alternate","Rebounds Alt",None,1.80),
    ]),
    "americanfootball_ncaaf":SportCfg("🏈","NCAAF",[
        Market("player_pass_tds","Pass TDs",None,1.65),
        Market("player_pass_yds","Pass Yds",None,1.65),
        Market("player_rush_yds","Rush Yds",None,1.65),
        Market("player_reception_yds","Rec Yds",None,1.65),
        Market("player_receptions","Receptions",None,1.65),
        Market("player_anytime_td","Anytime TD",None,2.0),
    ]),
    "basketball_euroleague":SportCfg("🏀","Euroleague",[
        Market("player_points_alternate","Points",12,3.0),
        Market("player_rebounds_alternate","Rebounds",5,2.8),
        Market("player_assists_alternate","Assists",4,2.8),
        Market("player_threes_alternate","3PM",2,2.5),
    ]),
    "americanfootball_nfl":SportCfg("🏈","NFL",[
        Market("player_anytime_td","Anytime TD",None,2.0),
        Market("player_pass_tds","Pass TDs",None,1.65),
        Market("player_pass_tds_alternate","Pass TDs Alt",None,2.0),
        Market("player_pass_yds_alternate","Pass Yds",None,1.8),
        Market("player_rush_yds_alternate","Rush Yds",None,3.0),
        Market("player_reception_yds_alternate","Rec Yds",None,3.0),
        Market("player_receptions_alternate","Receptions",None,1.8),
    ]),
    "icehockey_nhl":SportCfg("🏒","NHL",[
        Market("player_shots_on_goal","Shots on Goal",None,1.8),
        Market("player_shots_on_goal_alternate","Shots on Goal",None,1.8),
        Market("player_goals","Goals",None,2.5),
        Market("player_goals_alternate","Goals",None,2.5),
        Market("player_points","Points",None,1.8),
        Market("player_points_alternate","Points",None,1.8),
        Market("player_assists","Assists",None,1.8),
        Market("player_assists_alternate","Assists",None,1.8),
        Market("player_goalie_saves","Goalie Saves",None,1.8),
        Market("player_goalie_saves_alternate","Goalie Saves",None,1.8),
        Market("player_blocked_shots","Blocked Shots",None,1.8),
        Market("player_power_play_points","Power Play Points",None,2.0),
    ]),
}


# ─────────────────────────────────────────────
# BALLPARKS
# ─────────────────────────────────────────────
BALLPARKS:Dict[str,Tuple[float,float,bool]]={
    "Arizona Diamondbacks":(33.4455,-112.0667,False),"Atlanta Braves":(33.8908,-84.4678,True),
    "Baltimore Orioles":(39.2839,-76.6217,True),"Boston Red Sox":(42.3467,-71.0972,True),
    "Chicago Cubs":(41.9484,-87.6553,True),"Chicago White Sox":(41.8299,-87.6338,True),
    "Cincinnati Reds":(39.0975,-84.5069,True),"Cleveland Guardians":(41.4962,-81.6852,True),
    "Colorado Rockies":(39.7559,-104.9942,True),"Detroit Tigers":(42.3390,-83.0485,True),
    "Houston Astros":(29.7572,-95.3556,False),"Kansas City Royals":(39.0517,-94.4803,True),
    "Los Angeles Angels":(33.8003,-117.8827,True),"Los Angeles Dodgers":(34.0739,-118.2400,True),
    "Miami Marlins":(25.7781,-80.2197,False),"Milwaukee Brewers":(43.0280,-87.9712,False),
    "Minnesota Twins":(44.9817,-93.2776,True),"New York Mets":(40.7571,-73.8458,True),
    "New York Yankees":(40.8296,-73.9262,True),"Athletics":(38.7600,-121.2700,True),
    "Philadelphia Phillies":(39.9061,-75.1665,True),"Pittsburgh Pirates":(40.4469,-80.0057,True),
    "San Diego Padres":(32.7073,-117.1566,True),"San Francisco Giants":(37.7786,-122.3893,True),
    "Seattle Mariners":(47.5914,-122.3325,False),"St. Louis Cardinals":(38.6226,-90.1928,True),
    "Tampa Bay Rays":(27.7682,-82.6534,False),"Texas Rangers":(32.7473,-97.0847,False),
    "Toronto Blue Jays":(43.6414,-79.3894,False),"Washington Nationals":(38.8730,-77.0074,True),
}
PARK_FACTORS:Dict[str,int]={
    "Colorado Rockies":118,"Cincinnati Reds":115,"New York Yankees":113,
    "Philadelphia Phillies":108,"Boston Red Sox":107,"Baltimore Orioles":106,
    "Milwaukee Brewers":105,"Atlanta Braves":104,"Chicago Cubs":103,
    "Houston Astros":103,"Toronto Blue Jays":102,"Texas Rangers":102,
    "Minnesota Twins":101,"Arizona Diamondbacks":100,"Washington Nationals":100,
    "Los Angeles Angels":100,"St. Louis Cardinals":99,"Chicago White Sox":99,
    "Kansas City Royals":98,"Detroit Tigers":97,"Tampa Bay Rays":96,
    "New York Mets":96,"Cleveland Guardians":95,"San Francisco Giants":94,
    "Los Angeles Dodgers":93,"Athletics":92,"Pittsburgh Pirates":92,
    "Seattle Mariners":91,"Miami Marlins":89,"San Diego Padres":86,
}

# ─────────────────────────────────────────────
# BETTING MATH
# ─────────────────────────────────────────────
def implied_prob(odds): return 1/odds if odds>1 else 0
def no_vig(over,under):
    if over<=1 or under<=1: return None
    p1,p2=implied_prob(over),implied_prob(under); t=p1+p2
    return p1/t if t>0 else None
def ev(prob,odds,stake=1): return stake*(prob*(odds-1)-(1-prob))
def edge_pct(prob,odds): return prob-implied_prob(odds)
def kelly_stake(prob,odds,frac=KELLY_F):
    if prob<=0 or prob>=1 or odds<=1: return 0
    b=odds-1; q=1-prob; f=(prob*b-q)/b
    return round(max(MIN_STAKE,min(MAX_STAKE,f*frac*100/100)),2) if f>0 else 0
def stake_for(prob,odds,ai=None):
    if prob is None: return ai or 0.25
    k=kelly_stake(prob,odds)
    if ai is None: return k or 0.25
    return min(round((k+ai)/2,2),ai)

def calibrate_prob(prob):
    """Korrigiert die Ueberkonfidenz des Modells. Backtest ueber 758 gegradete
    Picks: vorhergesagt im Schnitt 71%, real getroffen 54% (+17 Punkte zu hoch);
    selbst '90-100%'-Picks trafen nur 54%. Das blaeht Edge/EV/Stake auf und laesst
    schlechte Picks gut aussehen. Wir ziehen die Prob zur 50%-Mitte:
        kalibriert = 0.5 + (prob - 0.5) * SHRINK
    SHRINK=0.4 minimierte den Brier-Score (MSE) im Backtest. Schaltbar."""
    if prob is None:
        return None
    try:
        import os as _os
        if _os.getenv("PH_PROB_CALIBRATION", "1").lower() not in {"1","true","yes","on"}:
            return prob
        shrink = float(_os.getenv("PH_PROB_SHRINK", "0.4"))
        p = float(prob)
        cal = 0.5 + (p - 0.5) * shrink
        return round(max(0.02, min(0.97, cal)), 4)
    except (TypeError, ValueError):
        return prob


# ─────────────────────────────────────────────
# OPTIONAL LIBRARIES
# ─────────────────────────────────────────────
try: from rapidfuzz import fuzz,process; RAPIDFUZZ=True
except: RAPIDFUZZ=False
try:
    import contextlib, io
    from pybaseball import batting_stats as pb_bat,pitching_stats as pb_pit,statcast_batter,playerid_lookup
    def _quiet_lookup(last,first,fuzzy=True):
        with contextlib.redirect_stdout(io.StringIO()):
            return playerid_lookup(last,first,fuzzy=fuzzy)
    PYBASEBALL=True
except Exception: PYBASEBALL=False; _quiet_lookup=None
except: PYBASEBALL=False
try: import statsapi; MLB_STATS=True
except: MLB_STATS=False
try: from py_ball import playerstats as pyball_stats; from py_ball.utils import WNBA_HEADERS; PYBALL=True
except: PYBALL=False
try:
    import nflreadpy as nfl; NFL_DATA=True
except:
    try: import nfl_data_py as nfl; NFL_DATA=True
    except: NFL_DATA=False
try:
    from playwright.async_api import async_playwright
    PLAYWRIGHT = str(os.getenv("PH_BROWSER_ENABLED", "0")).lower() in {"1","true","yes","on"}
except Exception:
    PLAYWRIGHT = False
try: from supabase import create_client; HAS_SUPABASE=True
except: HAS_SUPABASE=False
try: import cloudscraper; HAS_CLOUDSCRAPER=True
except: HAS_CLOUDSCRAPER=False

# ─────────────────────────────────────────────
# CLOUDSCRAPER HELPER
# ─────────────────────────────────────────────
def _cs_get(url, timeout=20):
    """Public-page GET: cloudscraper -> curl_cffi Chrome -> requests fallback."""
    try:
        if HAS_CLOUDSCRAPER:
            cs = cloudscraper.create_scraper()
            r = cs.get(url, timeout=timeout)
            if r.status_code == 200:
                return r.text
            if r.status_code in (401, 402, 403, 406, 429):
                return None
        try:
            from prop_hunter_http import get as _ph_get
            r = _ph_get(url, headers=HTTP_H, timeout=timeout, allow_curl_fallback=True)
            if getattr(r, "status_code", 0) == 200:
                return r.text
            if getattr(r, "status_code", 0) in (401, 402, 403, 406, 429):
                return None
        except Exception as exc:
            if getattr(getattr(exc, "response", None), "status_code", 0) in (401, 402, 403, 406, 429):
                return None
        r = requests.get(url, headers=HTTP_H, timeout=timeout)
        return r.text if r.status_code == 200 else None
    except Exception as e:
        log.debug("cs_get %s: %s", url, e)
        return None

# ─────────────────────────────────────────────
# ENRICHMENT: STATZ.AI (NBA Hit Rates)
# ─────────────────────────────────────────────
_STATZ_CACHE: dict = {}

def fetch_statz_hitrates(sport: str = "nba") -> dict:
    """
    Holt Hit Rates von statz.ai via Playwright (JS-rendered).
    Gibt dict zurück: {player_name_lower: [{prop, l5, l10, season, odds}]}
    """
    cache_key = f"statz_{sport}"
    if cache_key in _STATZ_CACHE:
        return _STATZ_CACHE[cache_key]
    if not PLAYWRIGHT:
        log.warning("statz.ai: Playwright nicht verfügbar")
        return {}
    url = f"https://statz.ai/{sport}/hit-rates"
    result = {}
    try:
        import asyncio, re as _re
        async def _scrape():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                ctx = await browser.new_context(user_agent=UA)
                page = await ctx.new_page()
                await page.goto(url, timeout=30000, wait_until="networkidle")
                # Warten bis Tabelle geladen
                try:
                    await page.wait_for_selector("table tbody tr", timeout=10000)
                except Exception:
                    pass
                await page.wait_for_timeout(2000)
                # Alle Tabellenzeilen extrahieren
                rows = await page.query_selector_all("table tbody tr")
                data = []
                for row in rows:
                    cells = await row.query_selector_all("td")
                    cell_texts = []
                    for cell in cells:
                        t = await cell.inner_text()
                        cell_texts.append(t.strip())
                    data.append(cell_texts)
                await browser.close()
                return data
        rows_data = asyncio.run(_scrape())
        for cells in rows_data:
            if len(cells) < 5: continue
            player = cells[0].split('\n')[0].strip().lower()
            prop   = cells[2].strip() if len(cells) > 2 else ""
            l5     = cells[3].strip() if len(cells) > 3 else ""
            l10    = cells[4].strip() if len(cells) > 4 else ""
            season = cells[5].strip() if len(cells) > 5 else ""
            odds   = cells[6].strip() if len(cells) > 6 else ""
            if not player or not prop: continue
            if "%" not in (l5+l10+season): continue
            result.setdefault(player, []).append({
                "prop": prop, "l5": l5, "l10": l10,
                "season": season, "odds": odds
            })
        log.info("statz.ai: %d Spieler geladen (%s)", len(result), sport)
        _STATZ_CACHE[cache_key] = result
        return result
    except Exception as e:
        log.warning("statz.ai Playwright: %s", e)
        return {}

def enrich_statz(props: list) -> list:
    """Fügt statz.ai Hit Rates als Enrichment hinzu (NBA/WNBA)."""
    nba_props = [p for p in props if p.sport in ("NBA", "WNBA")]
    if not nba_props: return props
    # Beide Sports laden falls nötig
    data: dict = {}
    sports_present = set(p.sport for p in nba_props)
    for s in sports_present:
        sport_key = "wnba" if s == "WNBA" else "nba"
        data.update(fetch_statz_hitrates(sport_key))
    if not data: return props
    enriched = 0
    for p in nba_props:
        name = (p.player or "").lower().strip()
        # Fuzzy match
        matched = data.get(name)
        if not matched and RAPIDFUZZ:
            keys = list(data.keys())
            res = process.extractOne(name, keys, scorer=fuzz.token_sort_ratio)
            if res and res[1] >= FUZZY_THR:
                matched = data[res[0]]
        if not matched: continue
        # Besten passenden Prop finden
        market_lower = (p.market or "").lower()
        best = None
        for entry in matched:
            prop_lower = entry["prop"].lower()
            if any(k in market_lower for k in prop_lower.split()):
                best = entry
                break
        if not best:
            best = matched[0]  # Erstes nehmen
        tag = f"Statz L5:{best['l5']} L10:{best['l10']} Season:{best['season']}"
        p.enrichment = (p.enrichment + " | " if p.enrichment else "") + tag
        enriched += 1
    log.info("statz.ai enriched: %d", enriched)
    return props

# ─────────────────────────────────────────────
# ENRICHMENT: PROPCRUNCHER (Best Play Grade)
# ─────────────────────────────────────────────
_PROPCRUNCHER_CACHE: dict = {}

def fetch_propcruncher(sport: str) -> dict:
    """
    Holt Best Play Grades von propcruncher.com.
    Gibt dict zurück: {player_name_lower: {"grade": "S", "prop": "Rebounds", "line": "o 3.5"}}
    """
    cache_key = f"pc_{sport}"
    if cache_key in _PROPCRUNCHER_CACHE:
        return _PROPCRUNCHER_CACHE[cache_key]
    sport_map = {
        "NBA": "nba", "WNBA": "wnba", "MLB": "mlb",
        "NHL": "nhl", "NFL": "nfl"
    }
    slug = sport_map.get(sport, sport.lower())
    url = f"https://propcruncher.com/props/{slug}/today"
    html = _cs_get(url)
    if not html:
        log.warning("propcruncher: kein Response für %s", sport)
        return {}
    try:
        import re as _re
        result = {}
        # Tabelle: Player | Prop | Line | Grade
        rows = _re.findall(r'<tr[^>]*>(.*?)</tr>', html, _re.DOTALL | _re.IGNORECASE)
        def txt(s): return _re.sub(r'<[^>]+>', '', s).strip()
        for row in rows:
            cells = [txt(c) for c in _re.findall(r'<td[^>]*>(.*?)</td>', row, _re.DOTALL | _re.IGNORECASE)]
            if len(cells) < 4: continue
            player_raw = cells[0].split('\n')[0].strip().lower()
            # Strip team/matchup suffix: "pete crow-armstrongchc vs nym" → "pete crow-armstrong"
            import re as _re2
            player = _re2.sub(r'[a-z]{2,3}\s+vs\s+[a-z]{2,3}.*$', '', player_raw).strip()
            player = _re2.sub(r'\s+[a-z]{2,3}$', '', player).strip()
            prop = cells[1].strip()
            line = cells[2].strip()
            grade = cells[3].strip()
            if not player or grade not in ("S", "A", "B", "C"): continue
            if player not in result or grade < result[player]["grade"]:
                result[player] = {"grade": grade, "prop": prop, "line": line}
        log.info("propcruncher: %d Spieler (%s)", len(result), sport)
        if result:
            sample = list(result.items())[:5]
            log.info("propcruncher sample names: %s", [k for k,_ in sample])
        _PROPCRUNCHER_CACHE[cache_key] = result
        return result
    except Exception as e:
        log.warning("propcruncher parse: %s", e)
        return {}

def enrich_propcruncher(props: list) -> list:
    """Fügt ProCruncher Best Play Grade als Enrichment hinzu."""
    sports = set(p.sport for p in props if p.sport in ("NBA","WNBA","MLB","NHL","NFL"))
    if not sports: return props
    all_data: dict = {}
    for sport in sports:
        d = fetch_propcruncher(sport)
        all_data.update(d)
    enriched = 0
    pc_keys = list(all_data.keys())
    log.info("propcruncher pick names: %s", [(p.player or "").lower().strip() for p in props[:5]])
    log.info("propcruncher pc keys sample: %s", pc_keys[:10])
    for p in props:
        name = (p.player or "").lower().strip()
        matched = all_data.get(name)
        if not matched and RAPIDFUZZ:
            keys = list(all_data.keys())
            res = process.extractOne(name, keys, scorer=fuzz.token_sort_ratio)
            if res and res[1] >= FUZZY_THR:
                matched = all_data[res[0]]
        if not matched: continue
        grade = matched.get("grade", "")
        if grade in ("S", "A"):
            tag = f"PC:{grade} {matched.get('prop','')} {matched.get('line','')}"
            p.enrichment = (p.enrichment + " | " if p.enrichment else "") + tag
            enriched += 1
    log.info("propcruncher enriched: %d", enriched)
    return props

# ─────────────────────────────────────────────
# PROPCRUNCHER ALS PROPS-QUELLE (kein API Key nötig)
# ─────────────────────────────────────────────
_PC_PROPS_CACHE: dict = {}

def fetch_propcruncher_as_props(sport: str) -> list:
    """
    Scrapt ProCruncher als vollständige Props-Quelle via Playwright.
    Gibt Liste von Prop-Objekten zurück (ohne Odds API Key).
    """
    cache_key = f"pc_props_{sport}"
    if cache_key in _PC_PROPS_CACHE:
        return _PC_PROPS_CACHE[cache_key]
    if not PLAYWRIGHT:
        log.warning("ProCruncher props: Playwright nicht verfügbar")
        return []
    sport_map = {"NBA":"nba","WNBA":"wnba","MLB":"mlb","NHL":"nhl","NFL":"nfl"}
    slug = sport_map.get(sport)
    if not slug: return []
    url = f"https://propcruncher.com/props/{slug}/today"
    props_out = []
    try:
        import asyncio, re as _re
        async def _scrape():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                ctx = await browser.new_context(user_agent=UA)
                page = await ctx.new_page()
                await page.goto(url, timeout=30000, wait_until="networkidle")
                try:
                    await page.wait_for_selector("table tbody tr", timeout=10000)
                except Exception:
                    pass
                await page.wait_for_timeout(2000)
                rows = await page.query_selector_all("table tbody tr")
                data = []
                for row in rows:
                    cells = await row.query_selector_all("td")
                    cell_texts = []
                    for cell in cells:
                        t = await cell.inner_text()
                        cell_texts.append(t.strip())
                    if cell_texts:
                        data.append(cell_texts)
                await browser.close()
                return data
        rows_data = asyncio.run(_scrape())
        import re as _re
        for cells in rows_data:
            # ProCruncher Format: Player | Prop | Line | Over/Under | Grade | Best Odds | ...
            if len(cells) < 4: continue
            player_raw = cells[0].split('\n')[0].strip()
            player = _re.sub(r'\s+[A-Z]{2,3}\s+vs\s+[A-Z]{2,3}.*$','',player_raw).strip()
            player = _re.sub(r'\s+[A-Z]{2,3}$','',player).strip()
            if not player or len(player) < 3: continue

            prop_name = ""; line_val = None; direction = "over"; grade = ""
            line_locked = False  # True sobald Linie via O/U Pattern gefunden
            
            for i, cell in enumerate(cells[1:], 1):
                cell = cell.strip()
                if not cell: continue
                
                # Grade erkennen
                if cell in ("S","A","B","C"):
                    grade = cell
                    continue
                
                # Direction + Line kombiniert: "O 3.5", "U 1.5", "Over 3.5", "Under 1.5"
                m = _re.match(r'^([OoUu](?:ver|nder)?)\s+(\d+\.?\d*)$', cell)
                if m:
                    direction = "under" if m.group(1).lower().startswith("u") else "over"
                    line_val = float(m.group(2))
                    line_locked = True
                    continue
                
                # Reine Zahl = Linie NUR wenn noch keine via O/U gefunden
                if _re.match(r'^\d+\.?\d*$', cell):
                    if not line_locked and line_val is None:
                        try: 
                            v = float(cell)
                            if 0.5 <= v <= 100:
                                line_val = v
                        except: pass
                    continue
                
                # "Over" / "Under" allein
                if cell.lower() == "over": direction = "over"; continue
                if cell.lower() == "under": direction = "under"; continue
                
                # Prop-Name (erste nicht-numerische, nicht-grade Zelle)
                skip = {"Over","Under","Today","Props","Best","Odds","Line","Grade",
                        "Player","Prop","Pick","Value","Score","S","A","B","C"}
                if len(cell) > 2 and cell not in skip and not _re.match(r'^[\d\.\+\-\@\%]+$', cell):
                    if not prop_name:
                        prop_name = cell

            if grade not in ("S","A"): continue
            if not prop_name: continue
            # Wenn keine Linie gefunden → überspringen (verhindert "Over 2" Unsinn)
            if line_val is None: continue
            # Sanity: Linie muss zum Markt passen
            market_lower = prop_name.lower()
            if any(k in market_lower for k in ("strikeout","pitcher k")) and line_val < 1:
                continue
            if any(k in market_lower for k in ("points","rebounds","assists","pra","rba")) and line_val < 1:
                continue

            odds_map = {"S": 1.83, "A": 1.80}
            emoji_map = {"NBA":"🏀","WNBA":"🏀","MLB":"⚾","NHL":"🏒","NFL":"🏈"}
            props_out.append({
                "player": player,
                "market": prop_name,
                "odds": odds_map.get(grade, 1.80),
                "line": line_val,
                "sport": sport,
                "direction": direction,
                "grade": grade,
                "game": "",
                "emoji": emoji_map.get(sport,"🎯"),
                "source": "propcruncher",
            })
        # Abgeleitete RA/PRA Props für Basketball (aus Over-Einzelmärkten desselben Spielers)
        if sport in ("NBA","WNBA"):
            odds_map = {"S": 1.83, "A": 1.80}
            emoji_map = {"NBA":"🏀","WNBA":"🏀","MLB":"⚾","NHL":"🏒","NFL":"🏈"}
            by_player = {}
            for pr in props_out:
                if pr["direction"] != "over": continue
                by_player.setdefault(pr["player"], {})[pr["market"].lower()] = pr
            def _find(mkts, keys):
                for k, v in mkts.items():
                    if any(x in k for x in keys): return v
                return None
            for player, mkts in by_player.items():
                pts = _find(mkts, ("point",))
                reb = _find(mkts, ("rebound",))
                ast = _find(mkts, ("assist",))
                base = {"sport": sport, "direction": "over", "game": "",
                        "emoji": emoji_map.get(sport,"🏀"), "source": "propcruncher"}
                if reb and ast:
                    grade = "S" if "S" in (reb["grade"], ast["grade"]) else "A"
                    props_out.append({**base, "player": player,
                        "market": "Rebounds+Assists", "odds": odds_map.get(grade,1.80),
                        "line": round(reb["line"]+ast["line"],1), "grade": grade})
                if pts and reb and ast:
                    grade = "S" if "S" in (pts["grade"], reb["grade"], ast["grade"]) else "A"
                    props_out.append({**base, "player": player,
                        "market": "Pts+Rebs+Asts", "odds": odds_map.get(grade,1.80),
                        "line": round(pts["line"]+reb["line"]+ast["line"],1), "grade": grade})
        log.info("ProCruncher props: %d picks (%s Grade S/A)", len(props_out), sport)
        _PC_PROPS_CACHE[cache_key] = props_out
        return props_out
    except Exception as e:
        log.warning("ProCruncher props Playwright: %s", e)
        return []

_PPUD_CACHE: dict = {}
def fetch_prizepicks_props(sport_label: str) -> list:
    """PrizePicks Linien (kein Key). Odds synthetisch 1.85, Richtung entscheidet DB-Fairprob."""
    if sport_label in _PPUD_CACHE: return _PPUD_CACHE[sport_label]
    pp_ids = {"NBA":7,"WNBA":3,"MLB":2,"NFL":9,"NHL":8}
    lid = pp_ids.get(sport_label)
    if not lid: return []
    out = []
    try:
        import cloudscraper, time as _t
        s = cloudscraper.create_scraper(browser={"browser": "chrome", "platform": "windows", "mobile": False})
        pp_headers = {
            "Accept": "application/json",
            "Origin": "https://app.prizepicks.com",
            "Referer": "https://app.prizepicks.com/",
            "X-Device-Id": "prop-hunter",
        }
        # Cookie-Warmup gegen 403 (Cloudflare), Retry mit Backoff gegen 429 (Rate-Limit).
        try:
            s.get("https://app.prizepicks.com/", timeout=15, headers=pp_headers)
        except Exception:
            pass
        url = f"https://api.prizepicks.com/projections?league_id={lid}&per_page=500&single_stat=true"
        r = None
        for attempt in range(3):
            r = s.get(url, timeout=25, headers=pp_headers)
            if r.status_code == 200:
                break
            if r.status_code in (403, 429):
                _t.sleep(2 * (attempt + 1))  # 2s, 4s, 6s
                continue
            break
        if not r or r.status_code != 200:
            log.warning("PrizePicks %s: %s", sport_label, r.status_code if r else "no-response"); return []
        data = r.json()
        players = {}
        for inc in data.get("included", []) or []:
            if inc.get("type") == "new_player":
                a = inc.get("attributes", {}) or {}
                players[inc.get("id")] = a.get("display_name") or a.get("name")
        emoji_map = {"NBA":"🏀","WNBA":"🏀","MLB":"⚾","NHL":"🏒","NFL":"🏈"}
        for item in data.get("data", []) or []:
            a = item.get("attributes", {}) or {}
            rel = ((item.get("relationships", {}) or {}).get("new_player", {}) or {}).get("data", {}) or {}
            name = players.get(rel.get("id"))
            line = a.get("line_score"); stat = a.get("stat_type")
            if not (name and line and stat): continue
            try:
                out.append(Prop(player=name, market=stat, odds=1.85,
                    point=float(line), sport=sport_label,
                    emoji=emoji_map.get(sport_label,"🎯"), game="",
                    direction="over"))
            except Exception: continue
        log.info("PrizePicks %s: %d props", sport_label, len(out))
    except Exception as e:
        log.warning("PrizePicks %s: %s", sport_label, e)
    _PPUD_CACHE[sport_label] = out
    return out

def fetch_underdog_props(sport_filter=None) -> list:
    """Underdog Fantasy Linien (offene API, kein Key)."""
    if "UD" in _PPUD_CACHE: return _PPUD_CACHE["UD"]
    out = []
    try:
        # HTTP 426 (Upgrade Required) kommt, wenn die Client-Version-Header fehlen.
        # Underdog verlangt eine aktuelle App-Kennung; Browser-aehnliche Header +
        # Client-Version beheben das. cloudscraper umgeht zusaetzlich Cloudflare.
        ud_headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                          "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
            "Accept": "application/json",
            "Origin": "https://underdogfantasy.com",
            "Referer": "https://underdogfantasy.com/",
            "Client-Type": "web",
            "Client-Version": "20241115",
            "User-Latitude": "40.7", "User-Longitude": "-74.0",
        }
        url = "https://api.underdogfantasy.com/beta/v6/over_under_lines"
        try:
            import cloudscraper
            r = cloudscraper.create_scraper().get(url, timeout=25, headers=ud_headers)
        except Exception:
            r = requests.get(url, timeout=25, headers=ud_headers)
        if r.status_code == 404:  # v6 nicht da -> auf v3 zurueck
            try:
                import cloudscraper
                r = cloudscraper.create_scraper().get(
                    "https://api.underdogfantasy.com/beta/v3/over_under_lines", timeout=25, headers=ud_headers)
            except Exception:
                r = requests.get("https://api.underdogfantasy.com/beta/v3/over_under_lines", timeout=25, headers=ud_headers)
        if r.status_code != 200:
            log.warning("Underdog: %s", r.status_code); return []
        data = r.json()
        players = {p.get("id"): p for p in data.get("players", []) or []}
        apps = {}
        for ap in data.get("appearances", []) or []:
            pl = players.get(ap.get("player_id"), {})
            apps[ap.get("id")] = (f"{pl.get('first_name','')} {pl.get('last_name','')}".strip(),
                                  (pl.get("sport_id") or "").upper())
        emoji_map = {"NBA":"🏀","WNBA":"🏀","MLB":"⚾","NHL":"🏒","NFL":"🏈"}
        for ln in data.get("over_under_lines", []) or []:
            ou = (ln.get("over_under") or {})
            name, sport = apps.get(((ou.get("appearance_stat") or {}).get("appearance_id")), ("",""))
            if sport not in ("NBA","WNBA","MLB","NFL","NHL"): continue
            if sport_filter and sport_filter.lower() not in sport.lower(): continue
            stat = (ou.get("appearance_stat") or {}).get("display_stat") or ""
            line = ln.get("stat_value")
            if not (name and stat and line): continue
            try:
                out.append(Prop(player=name, market=stat, odds=1.85,
                    point=float(line), sport=sport,
                    emoji=emoji_map.get(sport,"🎯"), game="", direction="over"))
            except Exception: continue
        log.info("Underdog: %d props", len(out))
    except Exception as e:
        log.warning("Underdog: %s", e)
    _PPUD_CACHE["UD"] = out
    return out

# ─────────────────────────────────────────────
# SUPABASE SNAPSHOT PROPS (von Odds-Connectoren) + GAMELOG FAIR-PROB
# ─────────────────────────────────────────────
def _sb_read():
    if not (HAS_SUPABASE and SUPABASE_URL and SUPABASE_KEY): return None
    try: return create_client(SUPABASE_URL, SUPABASE_KEY)
    except Exception: return None

def fetch_snapshot_props(sport_filter=None) -> list:
    """Read recent sportsbook snapshots from Supabase.

    Only rows with an actually observed decimal price are converted into sportsbook
    Props. Pick'em/fantasy rows without a standalone price stay in the database for
    analysis but are never disguised as @1.85 bets.
    """
    c = _sb_read()
    if c is None: return []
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
            odds = r.get("odds_decimal"); line = r.get("line")
            player = r.get("player_name")
            market = str(r.get("market_key") or r.get("market") or "").strip()
            direction = str(r.get("direction") or "").strip().lower()
            sport = (r.get("sport") or r.get("league") or "").upper()
            if not (player and market and line is not None): continue
            if market == "passing_rushing_yards": continue
            if direction not in ("over", "under"):
                direction = "under" if "under" in str(r.get("market") or "").lower() else "over"
            if sport_filter and sport_filter.lower() not in sport.lower(): continue
            if any(m in market.lower() for m in SEASON_MARKERS): continue
            if sport and sport not in active_sports: continue
            try:
                if float(line) > 100 and sport not in ("MLB", "NFL"): continue
                odds_val = float(odds)
            except Exception:
                continue
            if not (1.01 < odds_val < 50): continue
            book = str(r.get("bookmaker") or r.get("source") or "").strip().lower()
            if not book: continue
            try:
                out.append(Prop(
                    player=player, market=market, odds=odds_val,
                    point=float(line), sport=sport, emoji=emoji_map.get(sport,"🎯"),
                    game=f"{r.get('away_team','')} @ {r.get('home_team','')}",
                    direction=direction,
                    enrichment=f"src:{book}",
                    features={
                        "odds_observed": True, "price_type": "bookmaker", "bookmaker": book,
                        "source": r.get("source") or book,
                        "consensus_sources": consensus_count(r, snapshot_rows),
                        **(_movement.get(_mi_key(r), {}) or {}),
                    },
                ))
            except Exception:
                continue
        if out: log.info("Snapshot sportsbook props (Supabase): %d", len(out))
    except Exception as e:
        log.warning("snapshot props: %s", e)
    return out

_GAMELOG_CACHE: dict = {}

_LEARNING_WEIGHTS: dict = {}
_LEARNING_LOADED: bool = False
def load_learning_weights() -> dict:
    """Lädt learning_weight je Markt/Regel aus prop_hunter_rule_performance (nur mit genug Samples)."""
    global _LEARNING_LOADED
    if _LEARNING_LOADED:
        return _LEARNING_WEIGHTS
    _LEARNING_LOADED = True
    c = _sb_read()
    if c is None:
        return _LEARNING_WEIGHTS
    try:
        res = c.table("prop_hunter_rule_performance").select(
            "group_type,group_key,learning_weight,bets,hit_rate,roi"
        ).gte("bets", 20).execute()
        for r in (res.data or []):
            gt = r.get("group_type"); gk = r.get("group_key")
            w = r.get("learning_weight")
            if gt and gk and w is not None:
                _LEARNING_WEIGHTS[f"{gt}:{gk}"] = {
                    "weight": float(w),
                    "bets": r.get("bets", 0),
                    "hit_rate": r.get("hit_rate", 0),
                    "roi": r.get("roi", 0),
                }
        if _LEARNING_WEIGHTS:
            log.info("Learning weights geladen: %d Gruppen (>=20 bets)", len(_LEARNING_WEIGHTS))
    except Exception as e:
        log.warning("learning weights: %s", e)
    return _LEARNING_WEIGHTS

def norm_market(s) -> str:
    """IDENTISCH zu prop_hunter_shared_utils.norm_market."""
    s = str(s or "").strip().lower()
    s = s.replace("+", " plus ")
    s = re.sub(r"[^a-z0-9\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()

def market_base(market: str) -> str:
    """Linienfreie, richtungsfreie Marktgruppe für STABILE Learning-Keys über Tage hinweg.
    'Total Bases Over 1.5' und 'Total Bases Over 2.5' -> beide 'total bases'."""
    m = norm_market(market)
    m = re.sub(r"\b(over|under|o|u|plus)\b", " ", m)
    m = re.sub(r"\d+", " ", m)
    return re.sub(r"\s+", " ", m).strip()

def market_group_key(sport: str, market: str) -> str:
    """SPORT|LEAGUE|market_base — linienfrei, damit über Tage genug Samples zusammenkommen."""
    s = (sport or "UNKNOWN").upper()
    return f"{s}|{s}|{market_base(market)}"

def learning_multiplier(p) -> float:
    """Gibt den learning_weight für einen Pick zurück (1.0 wenn keine Historie).
    <1.0 = Markt performt historisch schlecht, Stake runter / evtl. blocken."""
    weights = load_learning_weights()
    if not weights:
        return 1.0
    sport = (getattr(p, "sport", "") or getattr(p, "source_sport", "") or "").upper()
    market = getattr(p, "market", "") or ""
    direction = "under" if "under" in str(getattr(p, "direction", "") or market).lower() else "over"
    gk = market_group_key(sport, market)
    # Richtungssensitiv zuerst: Over und Under performen je Markt stark unterschiedlich.
    # market_base aus market_group_key ist "SPORT|SPORT|<market>"; wir bauen den
    # market_dir-Key "SPORT|<market>|<direction>" passend zu learning_update.
    base = gk.split("|")[-1]
    dir_entry = weights.get(f"market_dir:{sport}|{base}|{direction}")
    if dir_entry and dir_entry.get("bets", 0) >= 15:
        # HARTER BLOCK fuer chronische Geldverlierer: Draht runterdrehen reicht
        # nicht, wenn ein Markt+Richtung ueber genug Wetten klar unter Breakeven
        # liegt (z.B. NBA points over 37% -6.8u, NFL rushing_yards over 12%).
        # Block greift nur bei klarer Datenlage (genug Wetten UND miese Trefferquote
        # UND negativer ROI) und loest sich automatisch, sobald der Markt sich
        # erholt — er ist datengetrieben, kein fester Ausschluss.
        _bets = dir_entry.get("bets", 0)
        _hr = dir_entry.get("hit_rate")
        _roi = dir_entry.get("roi", 0)
        _min_bets = int(os.getenv("PH_BLOCK_MIN_BETS", "20"))
        _max_hr = float(os.getenv("PH_BLOCK_MAX_HITRATE", "0.40"))
        _max_roi = float(os.getenv("PH_BLOCK_MAX_ROI", "-0.08"))
        if (os.getenv("PH_HARD_BLOCK_LOSERS", "1").lower() in {"1", "true", "yes", "on"}
                and _bets >= _min_bets and _hr is not None
                and _hr < _max_hr and _roi < _max_roi):
            return 0.0
        return dir_entry["weight"]
    sport_dir = weights.get(f"sport_dir:{sport}|{direction}")
    entry = weights.get(f"market:{gk}")
    if entry:
        # Markt-Gewicht mit Richtungs-Signal kombinieren, wenn genug Samples.
        if sport_dir and sport_dir.get("bets", 0) >= 30:
            return round(max(0.70, min(1.30, entry["weight"] * sport_dir["weight"])), 3)
        return entry["weight"]
    if sport_dir and sport_dir.get("bets", 0) >= 30:
        return sport_dir["weight"]
    return 1.0

def _binary_history_identity(rows, league):
    """Use only producer-documented identifiers, never compare across namespaces."""
    identities, unknown = set(), False
    for row in rows:
        if row.get("league") != league:
            continue
        raw = row.get("raw") or {}
        source = row.get("source")
        if not isinstance(raw, dict):
            unknown = True
            continue
        if source in {"espn_summary", "espn_summary_backfill", "espn_cdn_boxscore"}:
            athlete = raw.get("athlete")
            values = [raw.get("athlete_id"), athlete.get("id") if isinstance(athlete, dict) else None]
            namespace = "espn"
        elif source == "nba_api" and league == "NBA":
            values = [raw.get("Player_ID"), raw.get("PLAYER_ID")]
            namespace = "nba"
        else:
            unknown = True
            continue
        digits = {str(v) for v in values if re.fullmatch(r"[1-9][0-9]*", str(v or ""))}
        if not digits:
            unknown = True
        identities.update((namespace, value) for value in digits)
    return identities, unknown


def enrich_gamelogs_fairprob(props: list) -> list:
    """
    Nutzt prop_hunter_player_gamelogs: L15-Über-Linie-Rate → fair_prob Blend.
    Macht Edges aus EIGENER Datenbank statt nur implied Odds.
    """
    c = _sb_read()
    if c is None or not props: return props
    from prop_hunter_shared_utils import (
        execute_budgeted_read, SupabaseQuotaError, SupabaseBudgetError,
    )

    class GamelogReadDenied(RuntimeError):
        pass

    def abort_on_quota(exc):
        if isinstance(exc, (SupabaseQuotaError, SupabaseBudgetError, GamelogReadDenied)):
            raise exc
        response = getattr(exc, "response", None)
        statuses = (getattr(exc, "status_code", None), getattr(exc, "status", None),
                    getattr(exc, "code", None), getattr(response, "status_code", None))
        if any(str(status) in {"401", "403", "406", "429"} for status in statuses):
            raise GamelogReadDenied("Supabase gamelog read denied or rate limited") from exc

    def read_gamelogs(query, columns, limit):
        return execute_budgeted_read(query.limit(limit), "prop_hunter_player_gamelogs", columns, limit)

    # Kombi-/Nicht-unterstützte Märkte: keine eigene DB-Spalte → nicht anreichern.
    SKIP_MARKETS = ("total hits, runs", "hits runs and rbi", "hits, runs and rbi",
                    "race to", "most hits", "lead after", "both teams", "team total",
                    "innings", "run line", "extra innings", "spread", "money line",
                    "tied at", "result and", "half/quarter", "team to score",
                    "player first", "moneyline")
    def _detect_stat(mkt: str):
        """Erkennt die DB-Statistik aus dem Marktnamen. Kombi-Märkte ZUERST,
        dann HR (aber NICHT in 'threes'), dann Einzelstats."""
        mkt = mkt.lower()
        if any(s in mkt for s in SKIP_MARKETS):
            return None

        has_pts = "point" in mkt
        has_reb = "rebound" in mkt
        has_ast = "assist" in mkt

        # KOMBI-Märkte zuerst (Reihenfolge der Prüfung wichtig: 3er vor 2er)
        if has_pts and has_reb and has_ast:
            return "pra"
        if has_pts and has_reb:
            return "pr"
        if has_pts and has_ast:
            return "pa"
        if has_reb and has_ast:
            return "ra"
        if "double double" in mkt or "double-double" in mkt:
            return "double_double"
        if "triple double" in mkt or "triple-double" in mkt:
            return "triple_double"

        # NFL/NHL player markets before generic "points"/"assists" matching.
        mkt2 = mkt.replace("_", " ")
        if any(x in mkt2 for x in (
            "longest reception", "longest receiving", "longest rush",
            "longest rushing", "longest completed pass", "longest pass completion",
        )):
            return None
        if ("touchdown" in mkt2 or re.search(r"\btds?\b", mkt2)) and any(x in mkt2 for x in (
            "first half", "1st half", "second half", "2nd half",
            "quarter 1", "quarter 2", "quarter 3", "quarter 4",
            "1st quarter", "2nd quarter", "3rd quarter", "4th quarter",
            "drive 1", "first drive", "1st drive", "first touchdown", "1st touchdown",
        )):
            return None
        if mkt2.strip() in {"2 plus td", "2 plus tds", "3 plus td", "3 plus tds"}:
            return "touchdowns"
        if "goalie save" in mkt2 or "saves goalie" in mkt2 or "total saves" in mkt2:
            return "goalie_saves"
        if "shots on goal" in mkt2 or "shot on goal" in mkt2 or re.search(r"\bsog\b", mkt2):
            return "shots_on_goal"
        if "passing yard" in mkt2:
            return "passing_yards"
        if "rushing yard" in mkt2:
            return "rushing_yards"
        if "receiving yard" in mkt2:
            return "receiving_yards"
        if "rushing attempt" in mkt2 or "rush attempt" in mkt2 or "carries" in mkt2:
            return "rushing_attempts"
        if "receiving target" in mkt2 or "receiver target" in mkt2 or mkt2.strip() == "targets":
            return "targets"
        if "reception" in mkt2:
            return "receptions"
        if "passing touchdown" in mkt2 or re.search(r"\bpass(?:ing)?\s+tds?\b", mkt2):
            return "passing_touchdowns"
        if "rushing touchdown" in mkt2 or re.search(r"\brush(?:ing)?\s+tds?\b", mkt2):
            return "rushing_touchdowns"
        if "receiving touchdown" in mkt2 or re.search(r"\breceiv(?:ing)?\s+tds?\b", mkt2):
            return "receiving_touchdowns"
        if "defensive tackle" in mkt2 or mkt2 == "tackles":
            return "tackles"
        if "successful field goal" in mkt2 or "field goals made" in mkt2:
            return "field_goals_made"
        if "kicking point" in mkt2:
            return "kicking_points"
        if any(x in mkt2 for x in ("anytime td", "anytime touchdown", "touchdown scorer")):
            return "touchdowns"

        # Threes VOR HR prüfen (sonst matcht 'hr' in 'threes')
        if "three" in mkt or "3-pt" in mkt or "3pt" in mkt or "3pm" in mkt:
            return "threes_made"

        # HR nur als ganzes Wort oder 'home run'
        if "home run" in mkt or re.search(r"\bhr\b", mkt):
            return "home_runs"
        if "hits allowed" in mkt:
            return "pitcher_hits_allowed"
        if "strikeout" in mkt or re.search(r"\bk\b", mkt):
            return "strikeouts_batter" if "batter" in mkt else "pitcher_strikeouts"

        # Einzelstats
        if has_pts: return "points"
        if has_reb: return "rebounds"
        if has_ast: return "assists"
        if "total base" in mkt: return "total_bases"
        if "runs batted in" in mkt or re.search(r"\brbi", mkt): return "rbi"
        if "batter walk" in mkt or "walk" in mkt: return "walks_batter"

        # NFL player props
        if "passing yard" in mkt: return "passing_yards"
        if "rushing yard" in mkt: return "rushing_yards"
        if "receiving yard" in mkt or "reception yard" in mkt: return "receiving_yards"
        if "reception" in mkt and "yard" not in mkt: return "receptions"
        if "passing touchdown" in mkt or "pass td" in mkt: return "passing_touchdowns"
        if "rushing touchdown" in mkt or "rush td" in mkt: return "rushing_touchdowns"
        if "receiving touchdown" in mkt or "receiving td" in mkt: return "receiving_touchdowns"
        if "anytime td" in mkt or "anytime touchdown" in mkt or re.search(r"\btouchdowns?\b", mkt):
            return "touchdowns"

        # Hockey player props
        if "shot on goal" in mkt or "shots on goal" in mkt or re.search(r"\bsog\b", mkt):
            return "shots_on_goal"
        if "goalie save" in mkt or re.search(r"\bsaves?\b", mkt):
            return "goalie_saves"
        if re.search(r"\bgoals?\b", mkt): return "goals"
        if "hockey assist" in mkt: return "assists_hockey"

        if "steal" in mkt: return "steals"
        if "block" in mkt: return "blocks"
        if "stolen base" in mkt: return "stolen_bases"
        if "hit" in mkt: return "hits"
        if "run" in mkt: return "runs"
        return None
    boosted = 0

    from prop_hunter_nhl_stat_preview import nhl_exact_form_market, nhl_measured_form_values, native as nhl_native_id
    nhl_target_names = {norm_name(p.player) for p in props
                        if str(getattr(p, "sport", "") or "").upper() == "NHL"
                        and nhl_exact_form_market(getattr(p, "market", None))
                        and getattr(p, "player", None)}

    # FAST PATH: preload the last gamelogs for all players in a few Supabase
    # requests instead of doing one HTTP query per player/stat combination.
    # This cuts the enrichment phase from ~45-50s to a few seconds on Actions.
    _prefetched_rows = {}
    _binary_full_rows = {}
    # Never reuse values from a previous enrichment invocation after a
    # fresh database read; only share computed values within this invocation.
    _GAMELOG_CACHE.clear()
    wanted_names = sorted({norm_name(getattr(p, "player", "")) for p in props if getattr(p, "player", None)})
    cols = ("normalized_name,player_name,league,season,game_id,source_game_id,game_date,team,opponent,raw,source,minutes,points,rebounds,assists,threes_made,"
            "double_double,triple_double,home_runs,pitcher_hits_allowed,"
            "strikeouts_batter,pitcher_strikeouts,total_bases,rbi,walks_batter,pa,"
            "steals,blocks,stolen_bases,hits,runs,receptions,receiving_yards,targets,"
            "rushing_yards,rushing_attempts,passing_yards,passing_touchdowns,rushing_touchdowns,"
            "receiving_touchdowns,touchdowns,tackles,field_goals_made,kicking_points,"
            "shots_on_goal,goalie_saves,goals,"
            "assists_hockey,hockey_points")
    def projection(names):
        return cols + ",blocked_shots,power_play_points,toi" if nhl_target_names.intersection(names) else cols

    _complete_names = set()
    chunk_size = max(10, min(int(os.getenv("PH_GAMELOG_PREFETCH_NAMES", "40")), 60))
    for pos in range(0, len(wanted_names), chunk_size):
        names_chunk = wanted_names[pos:pos + chunk_size]
        batch_cols = projection(names_chunk)
        limit = min(1000, max(300, len(names_chunk) * 20))
        try:
            rows = read_gamelogs(
                c.table("prop_hunter_player_gamelogs").select(batch_cols)
                .in_("normalized_name", names_chunk)
                .not_.is_("game_date", "null").order("game_date", desc=True),
                batch_cols, limit)
        except Exception as exc:
            abort_on_quota(exc)
            # A failed batch is NOT equivalent to empty history. Never fan
            # out to one request per player after a failed database read.
            raise RuntimeError("Supabase gamelog batch read failed; no player retries") from exc
        if len(rows) < limit:
            _complete_names.update(names_chunk)
        for row in rows:
            nk = row.get("normalized_name")
            if nk in names_chunk:
                _prefetched_rows.setdefault(nk, []).append(row)
    for nk, rows0 in _prefetched_rows.items():
        rows0.sort(key=lambda r: str(r.get("game_date") or ""), reverse=True)
    if _prefetched_rows:
        log.info("Gamelog prefetch: %d players in batch", len(_prefetched_rows))

    # Kombi-Stats die aus Basisspalten berechnet werden müssen (keine eigene DB-Spalte)
    COMBO_STATS = {
        "pra": ["points", "rebounds", "assists"],
        "pr":  ["points", "rebounds"],
        "pa":  ["points", "assists"],
        "ra":  ["rebounds", "assists"],
    }
    for p in props:
        try:
            point = getattr(p, "point", None)
            mkt = (p.market or "").lower()
            sport_label = (getattr(p, "sport", "") or "").upper()
            strict_nhl = (sport_label == "NHL" and nhl_exact_form_market(mkt) is not None)
            binary = _basket_binary_special(p)
            stat = (nhl_exact_form_market(mkt) if strict_nhl else
                    binary[0].replace(" ", "_") if binary else _detect_stat(mkt))
            if not stat: continue
            # Binary DD/TD markets intentionally have no numeric line.
            # They are evaluated from the real L15 P/R/A history below.
            if point is None and stat not in ("double_double", "triple_double"):
                continue
            sport_label = (getattr(p, "sport", "") or "").upper()
            if sport_label in {"NHL", "AHL"}:
                if stat == "points":
                    stat = "hockey_points"
                elif stat == "assists":
                    stat = "assists_hockey"
            key = norm_name(p.player)
            from prop_hunter_form_windows import select_form_rows, form_context
            reference = getattr(p, "commence_time", None) or datetime.now(timezone.utc)
            cache_k = f"{sport_label}|{key}|{stat}|{str(reference)[:10]}"
            rows0 = _prefetched_rows.get(key)
            if rows0 is None:
                if key in _complete_names:
                    # A non-truncated successful batch proved no rows for
                    # this exact name. Do not query it again for every line.
                    rows0 = []
                else:
                    # Only a saturated batch can hide another player's rows.
                    try:
                        lookup_cols = projection([key])
                        rows0 = read_gamelogs(
                            c.table("prop_hunter_player_gamelogs").select(lookup_cols)
                            .eq("normalized_name", key).not_.is_("game_date", "null")
                            .order("game_date", desc=True), lookup_cols, 100)
                    except Exception as exc:
                        abort_on_quota(exc)
                        # Cache a negative lookup for this invocation so other
                        # props cannot retry this failed name.
                        rows0 = []
                _prefetched_rows[key] = rows0
            fast_rows = select_form_rows(rows0, sport_label, reference)
            if binary and rows0 and len(fast_rows) < 15:
                binary_key = (sport_label, key)
                if binary_key not in _binary_full_rows and cache_k not in _GAMELOG_CACHE:
                    # A batch row budget is shared by many names and leagues.
                    # Re-read this exact player/league once before trusting a thin window.
                    try:
                        _binary_full_rows[binary_key] = read_gamelogs(
                            c.table("prop_hunter_player_gamelogs").select(cols)
                            .eq("normalized_name", key).eq("league", sport_label)
                            .not_.is_("game_date", "null").order("game_date", desc=True),
                            cols, 100)
                    except Exception as exc:
                        abort_on_quota(exc)
                        _binary_full_rows[binary_key] = None
                full_rows = _binary_full_rows.get(binary_key)
                if full_rows is not None:
                    # A name is only a lookup key. Never expand a window by
                    # merging namesakes or assuming provider IDs are compatible.
                    old_ids, old_unknown = _binary_history_identity(rows0, sport_label)
                    new_ids, new_unknown = _binary_history_identity(full_rows, sport_label)
                    if len(old_ids | new_ids) > 1:
                        rows0, fast_rows = [], []
                        _GAMELOG_CACHE.pop(cache_k, None)
                    elif len(old_ids) == 1 and old_ids == new_ids and not (old_unknown or new_unknown):
                        rows0 = full_rows
                        fast_rows = select_form_rows(rows0, sport_label, reference)
            from prop_hunter_mlb_pa import PA_STATS, batting_window
            strict_mlb_pa = sport_label == "MLB" and stat in PA_STATS
            if strict_mlb_pa:
                fast_rows = batting_window(rows0, reference, stat)
            strict_ahl = sport_label == "AHL"
            if strict_ahl:
                from prop_hunter_form_windows import ahl_native_window, ahl_measured_value
                fast_rows = ahl_native_window(rows0, reference)
            n_current = len(fast_rows)
            wnba_unproven_slots = False
            if sport_label == "WNBA":
                from prop_hunter_basketball_boxscore import wnba_measured_participation
                # Unknown participation still consumes its chronological slot.
                # Do not re-read or substitute an older 16th game to fill L15.
                n_current = sum(wnba_measured_participation(row) for row in fast_rows)
                wnba_unproven_slots = n_current != len(fast_rows)
            prev_used = 0
            # Thin early-season sample: pad (never replace) with the previous
            # regular season, clearly flagged. Preseason is never used.
            if sport_label in ("NBA", "NFL") and 3 <= n_current < 15:
                from prop_hunter_form_windows import select_prev_season_rows
                prev_rows = select_prev_season_rows(rows0, sport_label, reference, 15 - n_current)
                prev_used = len(prev_rows)
                fast_rows = list(fast_rows) + prev_rows
            strict_nfl_td = sport_label == "NFL" and stat in ("touchdowns", "receiving_touchdowns", "rushing_touchdowns", "passing_touchdowns")
            if strict_nfl_td:
                from prop_hunter_form_windows import nfl_td_form_window
                fast_rows, confirmed_current, confirmed_previous = nfl_td_form_window(rows0, reference, stat)
                n_current, prev_used = len(confirmed_current), len(confirmed_previous)
            feats = dict(getattr(p, "features", None) or {})
            if strict_nhl:
                # Old generic-stat L15 and its blended probability are not evidence
                # of this NHL market. Never reuse them on an incomplete new window.
                if any(k.startswith("gamelog_") and k not in {"gamelog_prob_rejected", "gamelog_skip_reason"} for k in feats):
                    feats.pop("fair_prob", None)
                    feats.pop("fair_prob_source", None)
                for stale in list(feats):
                    if stale.startswith("gamelog_") or stale in {"recent_form", "monte_carlo_prob", "monte_carlo_n"}:
                        feats.pop(stale, None)
            if strict_ahl:
                # Do not let historical evidence survive a new unproven window.
                for stale in list(feats):
                    if stale.startswith("gamelog_") or stale in {"recent_form", "monte_carlo_prob", "monte_carlo_n"}:
                        feats.pop(stale, None)
            feats.update(form_context(rows0, sport_label, reference))
            if strict_ahl:
                feats.update(form_games_available=n_current,
                             form_first_game_date=fast_rows[-1]["game_date"] if fast_rows else None,
                             form_last_game_date=fast_rows[0]["game_date"] if fast_rows else None)
            if strict_nfl_td:
                feats.update(form_games_available=n_current,
                             form_first_game_date=confirmed_current[-1]["game_date"] if confirmed_current else None,
                             form_last_game_date=confirmed_current[0]["game_date"] if confirmed_current else None)
            feats["form_current_games"] = n_current
            feats["form_prev_season_games"] = prev_used
            feats.pop("nba_binary_l15_game_ids", None)
            feats.pop("nba_binary_l15_market", None)
            p.features = feats
            if strict_nhl:
                # Validate exact native source receipts in the latest 15 already
                # selected games. Unknown slots are never replaced with game 16.
                native_ids = [feats[k] for k in ("nhl_player_id", "official_nhl_player_id")
                              if k in feats]
                expected_id = native_ids[0] if native_ids else None
                vals0 = ([] if (not native_ids or any(nhl_native_id(v,7) is None for v in native_ids)
                                        or len({str(v) for v in native_ids}) > 1) else
                         nhl_measured_form_values(fast_rows, stat, reference, expected_id))
                _GAMELOG_CACHE[cache_k] = vals0
                n_current = len(vals0)
                feats["form_current_games"] = n_current
                feats["form_games_available"] = n_current
            elif binary or strict_nfl_td or strict_mlb_pa or strict_ahl or cache_k not in _GAMELOG_CACHE:
                # New duplicate/identity conflicts must not reuse a previously full TD window.
                vals0 = []
                for row in fast_rows:
                    if sport_label == "WNBA" and not wnba_measured_participation(row):
                        continue
                    if strict_ahl:
                        value = ahl_measured_value(row, stat)
                        if value is not None:
                            vals0.append(value)
                    elif stat in COMBO_STATS:
                        parts = [row.get(col) for col in COMBO_STATS[stat]]
                        if all(x is not None for x in parts):
                            vals0.append(sum(float(x) for x in parts))
                    elif stat in ("double_double", "triple_double"):
                        if sport_label in {"NBA", "WNBA"}:
                            from prop_hunter_basketball_boxscore import played_threshold
                            gid = row.get("game_id")
                            # Distinct completed game identity is required, never a
                            # repeated date's cached flag counted as another game.
                            if (type(gid) not in (str, int) or not re.fullmatch(r"[0-9]+", str(gid))
                                    or not str(gid).strip("0")
                                    or str(row.get("game_date") or "")[:10] >= str(reference)[:10]
                                    or sum(str(r.get("game_id")) == str(gid) for r in fast_rows) != 1):
                                continue
                            value = played_threshold(row, stat)
                            if value is not None:
                                vals0.append(float(value))
                        else:
                            value = row.get(stat)
                            if value is not None:
                                vals0.append(float(value))
                            else:
                                cats = [row.get(k) for k in ("points","rebounds","assists","steals","blocks")]
                                need = 2 if stat == "double_double" else 3
                                hits = sum(x is not None and float(x)>=10 for x in cats)
                                if hits>=need or all(x is not None for x in cats):
                                    vals0.append(float(hits>=need))
                    elif stat in ("touchdowns", "receiving_touchdowns", "rushing_touchdowns", "passing_touchdowns"):
                        # Exact, source-aware count only; an unevidenced game is not counted
                        # (and the L15 window then stays below 15 real games).
                        from prop_hunter_td_parse import row_value
                        value = row_value(row, stat)
                        if value is not None:
                            vals0.append(value)
                    elif strict_mlb_pa:
                        from prop_hunter_mlb_pa import batting_value
                        value = batting_value(row, stat)
                        if value is not None:
                            vals0.append(value)
                    elif row.get(stat) is not None:
                        vals0.append(float(row[stat]))
                _GAMELOG_CACHE[cache_k] = vals0
            vals = _GAMELOG_CACHE[cache_k]
            n = len(vals)
            if n < 6 or n_current < 3 or wnba_unproven_slots or ((strict_mlb_pa or strict_ahl or strict_nhl) and n < 15):
                feats = dict(getattr(p, "features", None) or {})
                feats["gamelog_n"] = n
                feats["gamelog_l15_n"] = n
                # Never reuse stale L15 hit counts/lines from an earlier
                # enrichment when current-season evidence is insufficient.
                for stale_key in ("gamelog_l15_hits", "gamelog_l15_line",
                                  "gamelog_l15_direction", "gamelog_l15_empirical_rate",
                                  "gamelog_model_rate", "monte_carlo_prob",
                                  "monte_carlo_n", "recent_form", "gamelog_dd_rate"):
                    feats.pop(stale_key, None)
                feats["gamelog_prob_rejected"] = True
                if wnba_unproven_slots:
                    for stale_key in ("gamelog_l10_n", "gamelog_l10_hits", "gamelog_l10_rate",
                                      "gamelog_l15_rate"):
                        feats.pop(stale_key, None)
                feats["gamelog_skip_reason"] = ("wnba_unproven_participation" if wnba_unproven_slots else
                                                 "ahl_measured_l15_incomplete" if strict_ahl else
                                                 "nhl_measured_l15_incomplete" if strict_nhl else
                                                 "mlb_batting_opportunity_l15_incomplete" if strict_mlb_pa
                                                else "fewer_than_3_current_or_6_total_games")
                p.features = feats
                # An unpaired bookmaker quote is not a no-vig fair probability.
                # Preserve independent existing evidence; never manufacture +4% EV.
                continue
            # Double/Triple-Double: Rate = Anteil Spiele mit DD (Linie ignoriert, ist ja Ja/Nein)
            if stat in ("double_double", "triple_double"):
                if sport_label == "NBA" and n == len(fast_rows) == 15 and all(v in (0., 1.) for v in vals):
                    distinct_ids = [str(row.get("game_id") or "") for row in fast_rows]
                    days = [str(row.get("game_date") or "")[:10] for row in fast_rows]
                    ids, unknown = _binary_history_identity(fast_rows, sport_label)
                    from prop_hunter_form_quality import numeric
                    if (not unknown and len(ids) == 1 and len(set(days)) == 15
                            and all(day and day < str(reference)[:10] for day in days)
                            and all(re.fullmatch(r"[0-9]+", gid) for gid in distinct_ids)
                            and len(set(distinct_ids)) == 15
                            and all((numeric(row.get("minutes")) or 0) > 0 for row in fast_rows)):
                        feats["nba_binary_l15_game_ids"] = distinct_ids
                        feats["nba_binary_l15_market"] = stat.replace("_", " ")
                dd_rate = sum(vals) / n
                feats = getattr(p, "features", None) or {}
                old = feats.get("fair_prob")
                feats["fair_prob"] = round((float(old)*0.5 + dd_rate*0.5) if old else dd_rate, 4)
                feats["gamelog_dd_rate"] = round(dd_rate, 3)
                from prop_hunter_form_quality import profile
                dd_side = "under" if getattr(p,"direction","over") in {"under","no"} else "over"
                feats["gamelog_l15_n"] = n
                feats["gamelog_l15_line"] = 0.5
                feats["gamelog_l15_direction"] = dd_side
                feats["recent_form"] = profile(vals, 0.5, dd_side)
                feats["gamelog_l15_hits"] = feats["recent_form"]["l15"]["hits"]
                feats["gamelog_n"] = n
                p.features = feats
                p.enrichment = ((getattr(p, "enrichment", "") or "") + f" | DB {stat} {int(dd_rate*100)}% ({n}g)")[:240]
                boosted += 1
                continue
            direction = getattr(p, "direction", "over") or "over"
            # Push-korrekt: bei ganzzahliger Linie zählt Gleichstand nicht als Treffer.
            over_hits = sum(1 for v in vals if v > point)
            over_rate = over_hits / n
            # HR/Home Run: NIEMALS auf Under flippen — bleibt Over-Lottery mit hoher Quote (Verified).
            # Der Bot lernt über rule_performance welche HR-Profile treffen.
            mkt_l = (p.market or "").lower()
            is_hr_market = "home run" in mkt_l or re.search(r"\bhr\b", mkt_l) is not None
            is_sb_market = "stolen base" in mkt_l or "stolen_base" in mkt_l

            if is_hr_market:
                # HR bleibt immer Over mit der beobachteten Originalquote.
                p.direction = "over"; direction = "over"
                rate = over_rate
            elif is_sb_market:
                # Stolen Base nur als beobachtete Over-Seite bewerten; keine Gegenquote erfinden.
                if direction != "over" or over_rate < 0.20:
                    continue
                rate = over_rate
            else:
                # Feste Sicherheitsregel: niemals die Book-Seite drehen oder eine Gegenquote
                # aus der beobachteten Quote ableiten. Gamelogs bewerten ausschließlich
                # die tatsächlich angebotene Richtung zum tatsächlich beobachteten Preis.
                rate = (sum(1 for v in vals if v < point) / n) if direction == "under" else over_rate
            rate = max(0.05, min(0.95, rate))
            feats = getattr(p, "features", None) or {}
            # Store RAW, line-specific L15 observations separately from the
            # smoothed/model probability. Neither the market price nor the
            # bootstrap/clipping below may change these hit counts.
            empirical_hits = over_hits if direction == "over" else sum(1 for v in vals if v < point)
            feats["gamelog_l15_hits"] = empirical_hits
            feats["gamelog_l15_n"] = n
            feats["gamelog_l15_empirical_rate"] = round(empirical_hits / n, 6)
            feats["gamelog_l15_line"] = float(point)
            feats["gamelog_l15_direction"] = direction
            from prop_hunter_form_quality import profile
            feats["recent_form"] = profile(vals, point, direction)
            # Monte-Carlo bootstrap from the same real gamelogs. Cached per player/stat/line/side
            # by the normal Python module import and deterministic seed, so it adds little runtime.
            try:
                from prop_hunter_market_intelligence import monte_carlo_probability
                mc_prob = monte_carlo_probability(
                    vals, float(point), direction,
                    simulations=int(os.getenv("PH_MC_SIMS", "1500")),
                    seed_key=f"{key}|{stat}|{point}|{direction}",
                )
                if mc_prob is not None:
                    feats["monte_carlo_prob"] = mc_prob
                    feats["monte_carlo_n"] = n
                    # Keep historical hit-rate dominant; MC smooths noisy small samples.
                    rate = 0.65 * rate + 0.35 * mc_prob
            except Exception:
                pass
            old = feats.get("fair_prob")
            # Blend: no-vig Marktwahrscheinlichkeit (old) + eigene L-Rate.
            # Gewicht der DB-Rate steigt mit Sample-Größe (6 Spiele→0.30, 10+→0.5; L15 bleibt gecappt).
            if old:
                db_weight = min(0.5, 0.05 * n)  # n=6→0.30, n=10→0.50, capped 0.5
                if prev_used:  # last-season padding counts at half weight
                    db_weight = min(0.5, 0.05 * (n_current + 0.5 * prev_used))
                blended = float(old) * (1 - db_weight) + rate * db_weight
                feats["fair_prob"] = round(blended, 4)
            else:
                feats["fair_prob"] = round(rate, 4)
            feats["gamelog_model_rate"] = round(rate, 6)
            feats["gamelog_l15_rate"] = round(empirical_hits / n, 3)
            l10 = vals[:10]
            l10_hits = sum(1 for v in l10 if (v < point if direction == "under" else v > point))
            feats["gamelog_l10_n"] = len(l10)
            feats["gamelog_l10_hits"] = l10_hits
            feats["gamelog_l10_rate"] = round(l10_hits / len(l10), 3)
            feats["gamelog_n"] = n
            p.features = feats
            avg = sum(vals)/n
            side_label = "unter Linie" if direction == "under" else "über Linie"
            if prev_used:
                feats["gamelog_prev_season_n"] = prev_used
            prev_tag = f"(+{prev_used} Vorsaison)" if prev_used else ""
            extra = f"Form L5 {feats['recent_form']['l5']['hits']}/{feats['recent_form']['l5']['n']} · L{n}{prev_tag} avg {avg:.1f}, {int(empirical_hits/n*100)}% {side_label}"
            p.enrichment = ((getattr(p, "enrichment", "") or "") + " | " + extra)[:240]
            boosted += 1
        except Exception as exc:
            abort_on_quota(exc)
            continue
    if boosted: log.info("Gamelog fair_prob (Supabase DB): %d props", boosted)
    from prop_hunter_shared_utils import log_local_payload_budget
    log_local_payload_budget("gamelog enrichment")
    return props

def gather_propcruncher_fallback(sport_filter=None) -> list:
    """
    Fallback wenn Odds API exhausted + kein OddsPapi Key:
    Nutzt ProCruncher Grade S/A als Props-Quelle.
    """
    if not PLAYWRIGHT:
        reason = "playwright_unavailable" if str(os.getenv("PH_BROWSER_ENABLED", "0")).lower() in {"1","true","yes","on"} else "browser_disabled"
        log.info("ProCruncher browser fallback skipped: %s", reason)
        return []
    log.info("ProCruncher Fallback aktiviert")
    all_props = []
    sports_map = {
        "baseball_mlb": "MLB", "basketball_nba": "NBA",
        "basketball_wnba": "WNBA", "icehockey_nhl": "NHL",
        "americanfootball_nfl": "NFL"
    }
    for sk, sport_label in sports_map.items():
        if sport_filter and sport_filter.lower() not in (sk, sport_label.lower()):
            continue
        raw_list = fetch_propcruncher_as_props(sport_label)
        for raw in raw_list:
            try:
                p = Prop(
                    player=raw["player"],
                    market=raw["market"],
                    odds=raw["odds"],
                    point=raw["line"],
                    sport=raw["sport"],
                    game=raw.get("game",""),
                    direction=raw["direction"],
                    features={"pc_grade": raw["grade"], "odds_observed": False, "price_type": "synthetic", "source": "propcruncher"},
                    emoji=raw["emoji"],
                    enrichment=f"PC:{raw['grade']}",
                )
                all_props.append(p)
            except Exception: continue
    log.info("ProCruncher fallback: %d props total", len(all_props))
    return all_props
_FPP_SLUG_CACHE: dict = {}
_FPP_STATS_CACHE: dict = {}

def _fpp_find_slug(player_name: str, sport: str = "nhl") -> Optional[str]:
    """Sucht den FPP Slug für einen Spieler via Sportseite."""
    sport_map = {"NHL": "hockey/nhl", "NBA": "basketball/nba",
                 "MLB": "baseball/mlb", "NFL": "american-football/nfl"}
    path = sport_map.get(sport, "hockey/nhl")
    cache_key = f"{sport}_slugs"
    if cache_key not in _FPP_SLUG_CACHE:
        url = f"https://freeplayerprops.com/{path}"
        html = _cs_get(url)
        if not html:
            _FPP_SLUG_CACHE[cache_key] = {}
            return None
        import re as _re
        # Links: /hockey/nhl/connor-mcdavid/f65rr45d
        links = _re.findall(
            rf'href="(/{path}/([a-z0-9-]+)/([a-z0-9]+))"', html)
        slug_map = {}
        for full, name_slug, uid in links:
            display = name_slug.replace("-", " ")
            slug_map[display] = full
        _FPP_SLUG_CACHE[cache_key] = slug_map
    slug_map = _FPP_SLUG_CACHE.get(cache_key, {})
    name_lower = player_name.lower()
    if name_lower in slug_map:
        return slug_map[name_lower]
    if RAPIDFUZZ:
        keys = list(slug_map.keys())
        res = process.extractOne(name_lower, keys, scorer=fuzz.token_sort_ratio)
        if res and res[1] >= FUZZY_THR:
            return slug_map[res[0]]
    return None

def fetch_fpp_gamelogs(player_name: str, sport: str = "NHL", season: str = "2025-26") -> list:
    """Holt Game Logs von freeplayerprops.com für NHL/NBA/MLB."""
    cache_key = f"fpp_{sport}_{player_name}"
    if cache_key in _FPP_STATS_CACHE:
        return _FPP_STATS_CACHE[cache_key]
    slug = _fpp_find_slug(player_name, sport)
    if not slug:
        return []
    url = f"https://freeplayerprops.com{slug}/gamelog/{season}/all"
    html = _cs_get(url)
    if not html:
        return []
    try:
        import re as _re
        def txt(s): return _re.sub(r'<[^>]+>', '', s).strip()
        rows = _re.findall(r'<tr[^>]*>(.*?)</tr>', html, _re.DOTALL | _re.IGNORECASE)
        # Header-Zeile überspringen
        games = []
        for row in rows[1:]:
            cells = [txt(c) for c in _re.findall(r'<td[^>]*>(.*?)</td>', row, _re.DOTALL | _re.IGNORECASE)]
            if len(cells) < 10: continue
            try:
                # Spalten: #, Date, Team, Opp, Result, G, A, P, +/-, PIM, PPG, PPP, ...S(shots)
                game = {
                    "date": cells[1], "result": cells[4],
                    "goals": int(cells[5] or 0), "assists": int(cells[6] or 0),
                    "points": int(cells[7] or 0),
                }
                # Shots on goal: Spalte 21 (S)
                if len(cells) > 21:
                    try: game["shots"] = int(cells[21] or 0)
                    except: game["shots"] = 0
                games.append(game)
            except Exception:
                continue
        log.info("FPP %s %s: %d games", sport, player_name, len(games))
        _FPP_STATS_CACHE[cache_key] = games
        return games
    except Exception as e:
        log.warning("FPP parse %s: %s", player_name, e)
        return []

def enrich_injuries(props: list) -> list:
    """Verletzungs-Signal (keyless, nflverse): markiert Picks, deren Spieler
    selbst OUT ist (Flag zum Verwerfen) und zaehlt verletzte Teamkollegen als
    Usage-Edge (die 'VanVleet out -> Assists werden frei'-Logik).

    NFL jetzt (nflverse). NBA/NHL folgen ueber ESPN, wenn verdrahtet.
    """
    if not props:
        return props
    try:
        from prop_hunter_free_data import nfl_out_players, _norm as _inj_norm
    except Exception:
        return props
    nfl_props = [p for p in props if (p.sport or "").upper() == "NFL"]
    if not nfl_props:
        return props
    try:
        outs = nfl_out_players()
    except Exception:
        return props
    if not outs:
        return props
    flagged = 0
    for p in nfl_props:
        try:
            # Spieler selbst verletzt? -> Flag (wird im Filter verworfen).
            rec = outs.get(_inj_norm(p.player or ""))
            if rec and rec.get("status") in ("Out", "Doubtful"):
                p.features["player_injured"] = rec.get("status")
                p.features["player_injury"] = rec.get("injury")
                flagged += 1
            # Verletzte Teamkollegen (Usage frei): zaehlen, grobes Team-Matching
            # ueber die ESPN-Abbrev der beiden Spiel-Teams.
            team_abbrs = [_espn_abbr(p.home or ""), _espn_abbr(p.away or "")]
            mates_out = [v for v in outs.values()
                         if str(v.get("team", "")).upper() in team_abbrs
                         and _inj_norm(v.get("name", "")) != _inj_norm(p.player or "")]
            skill_out = [v for v in mates_out
                         if str(v.get("position", "")).upper() in ("QB", "RB", "WR", "TE")]
            if skill_out:
                p.features["teammates_out"] = len(skill_out)
                p.features["teammates_out_names"] = [v["name"] for v in skill_out[:4]]
        except Exception:
            continue
    if flagged:
        log.info("injury enrichment: %d NFL picks flagged as player-out", flagged)
    return props


def enrich_matchup(props: list) -> list:
    """Haengt das Gegner-Defense-Matchup an jeden Pick (JK-Style-Edge).

    Berechnet via prop_hunter_matchup, wie offen die gegnerische Defense fuer
    die Stat-Kategorie des Picks ist (ligaweit gerankt, keyless aus ESPN), und
    legt features['matchup_*'] ab: rank, favourability (0..1), ein Label fuer
    die Karte ("erlaubt 2.-meiste Rebounds"). Fehlertolerant, additiv.
    """
    if not props:
        return props
    try:
        from prop_hunter_matchup import matchup_rating, combo_matchup_rating, STAT_MATCH, COMBO_STATS
        from prop_hunter_matchup import _ranked as _warm
    except Exception:
        return props

    # Defense history is expensive (many completed-game box scores per
    # league). Warm only when the first rateable prop has an identified
    # opponent and a mapped market; never fetch for a wholly blocked batch.
    defense_sports_attempted = set()
    def _warm_for(p):
        sport = str(getattr(p, "sport", "")).upper()
        if sport in defense_sports_attempted:
            return
        defense_sports_attempted.add(sport)
        try:
            _warm(sport)
        except Exception:
            pass

    def _combo_for(market: str):
        """Kombinierte Maerkte erkennen (DD/TD/PRA/P+R/...) -> (key, stats)."""
        m = (market or "").lower()
        if "triple" in m and "double" in m:
            return "triple_double", COMBO_STATS["triple_double"]
        if "double" in m and "double" in m.replace("double", "", 1):
            return "double_double", COMBO_STATS["double_double"]
        if "double-double" in m or "double double" in m:
            return "double_double", COMBO_STATS["double_double"]
        if "triple-double" in m or "triple double" in m:
            return "triple_double", COMBO_STATS["triple_double"]
        # PRA / P+R / P+A / R+A
        compact = m.replace(" ", "").replace("+", "")
        if "pts" in compact or "points" in m:
            if "reb" in m and "ast" in m: return "pra", COMBO_STATS["pra"]
            if "reb" in m: return "pr", COMBO_STATS["pr"]
            if "ast" in m: return "pa", COMBO_STATS["pa"]
        if "reb" in m and "ast" in m: return "ra", COMBO_STATS["ra"]
        return None, None

    def _stat_for(market: str, sport: str):
        m = (market or "").lower()
        keys = STAT_MATCH.get((sport or "").upper(), {})
        # Reihenfolge: laengere/spezifischere Keys zuerst (threes vor points etc.)
        for k in sorted(keys, key=len, reverse=True):
            token = k.replace("_", " ").split()[0]
            if token in m or k.replace("_", "") in m.replace(" ", ""):
                return k
        # haeufige Synonyme
        if "rebound" in m: return "rebounds" if "rebounds" in keys else None
        if "assist" in m: return "assists" if "assists" in keys else None
        if "point" in m: return "points" if "points" in keys else None
        if "three" in m or "3pt" in m or "3-point" in m: return "threes" if "threes" in keys else None
        if "shot" in m: return "shots_on_goal" if "shots_on_goal" in keys else None
        return None

    def _opponent(p):
        # Der Gegner ist das Team, zu dem der Spieler NICHT gehoert.
        # Kein verifizierter Spielerverein -> keine Gegneranpassung.
        # Return the existing opponent decision and a diagnostic-only reason.
        f = p.features or {}
        home, away = (p.home or ""), (p.away or "")
        # Multiple collectors carry an observed player team under distinct
        # field names. Accept a roster-team field only as a claimed exact
        # source identity, and reject conflicting claims rather than selecting
        # the favourable opposing side. No game/roster lookup or guess.
        claims = [str(f.get(k)).strip() for k in
                  ("player_team", "roster_team", "actual_team", "team")
                  if isinstance(f.get(k), str) and str(f.get(k)).strip()]
        own = getattr(p, "team", None)
        if isinstance(own, str) and own.strip():
            claims.append(own.strip())
        if not claims:
            return None, "missing_player_team"
        normal = {_norm_team(v) for v in claims}
        if len(normal) != 1 or not next(iter(normal)):
            return None, "team_mismatch"
        ptn = next(iter(normal))
        htn, atn = _norm_team(home), _norm_team(away)
        if not htn or not atn or htn == atn:
            return None, "missing_fixture_side"
        if ptn == htn:
            return away, None
        if ptn == atn:
            return home, None
        return None, "team_mismatch"

    enriched = 0
    gaps = defaultdict(int)
    for p in props:
        try:
            direction = (getattr(p, "direction", None)
                         or ("under" if "under" in (p.market or "").lower() else "over"))
            opp, identity_gap = _opponent(p)
            # Never pick whichever of home/away looks most favourable: that
            # silently treats the player's own team as the opponent.
            # Missing verified roster-team identity => no opponent adjustment.
            cand = [opp] if opp else []
            combo_key, combo_stats = _combo_for(p.market)
            best = None
            if combo_key:
                # DD/TD/PRA: kombiniertes Matchup ueber mehrere Kategorien
                # (Sengun-Fall: Rebounds + Assists). Over, da DD/TD ein "Ja".
                for team in cand:
                    if not team:
                        continue
                    _warm_for(p)
                    r = combo_matchup_rating(p.sport, _espn_abbr(team), combo_stats, "over")
                    if r and (best is None or r["favourability"] > best["favourability"]):
                        best = r
                stat = combo_key
            else:
                stat = _stat_for(p.market, p.sport)
                if not stat:
                    gaps[identity_gap or "unknown_stat"] += 1
                    continue
                for team in cand:
                    if not team:
                        continue
                    _warm_for(p)
                    r = matchup_rating(p.sport, _espn_abbr(team), stat, direction)
                    if r and (best is None or r["favourability"] > best["favourability"]):
                        best = r
            if not best:
                gaps[identity_gap or "no_rating"] += 1
                continue
            p.features["matchup_favourability"] = best["favourability"]
            p.features["matchup_label"] = best["label"]
            p.features["matchup_stat"] = stat
            # JK-Style: Matchup verschiebt die Wahrscheinlichkeit konservativ (max ±3pp).
            try:
                if "matchup_adj" not in p.features and p.features.get("fair_prob") is not None:
                    w = float(os.getenv("PH_MATCHUP_PROB_WEIGHT", "0.06"))
                    adj = (best["favourability"] - 0.5) * w
                    old = float(p.features["fair_prob"])
                    p.features["fair_prob"] = round(min(0.95, max(0.05, old + adj)), 4)
                    p.features["matchup_adj"] = round(adj, 4)
            except Exception:
                pass
            if "rank" in best:
                p.features["matchup_rank"] = best["rank"]
                p.features["matchup_of"] = best["of"]
            if "components" in best:
                p.features["matchup_components"] = best["components"]
            enriched += 1
        except Exception as _mx:
            gaps["exception"] += 1
            if os.getenv("PH_MATCHUP_DEBUG"):
                log.warning("matchup error on %s: %s", getattr(p, "player", "?"), str(_mx)[:80])
            continue
    # Diagnostics cannot cause a second, unrelated league fetch. Keep the
    # historical numeric field (-1 = not loaded) and state which leagues were attempted.
    teams_nba = -1
    if "NBA" in defense_sports_attempted:
        try:
            teams_nba = len(_warm("NBA"))
        except Exception:
            pass
    log.info("matchup enrichment: %d/%d picks rated (NBA defense teams=%d)",
             enriched, len(props), teams_nba)
    log.info("matchup defense prefetch: attempted_sports=%s",
             ",".join(sorted(defense_sports_attempted)) or "none")
    # One exclusive terminal reason per unrated prop; no names, IDs or values.
    log.info("MATCHUP_ENRICHMENT_GAPS %s", json.dumps({
        "total": len(props), "rated": enriched,
        "rejected": dict(sorted(gaps.items())),
    }, sort_keys=True, separators=(",", ":")))
    return props


def _norm_team(s: str) -> str:
    return "".join(ch for ch in str(s or "").lower() if ch.isalnum())


def _espn_abbr(team: str) -> str:
    """Offizielle Team-Abkuerzung aus einem Teamnamen (zentrale Tabelle im
    Matchup-Modul). Behebt das Mismatch (Rockets->HOU statt ROC)."""
    try:
        from prop_hunter_matchup import team_abbr
        return team_abbr(team)
    except Exception:
        t = str(team or "").strip()
        return t.split()[-1].upper()[:3] if t else ""


def enrich_fpp_nhl(props: list) -> list:
    """Fügt FreePlayerProps NHL Stats als Enrichment hinzu."""
    nhl_props = [p for p in props if p.sport == "NHL"]
    if not nhl_props: return props
    enriched = 0
    for p in nhl_props:
        games = fetch_fpp_gamelogs(p.player or "", "NHL")
        if not games or len(games) < 3: continue
        l5 = games[:5]
        avg_pts = sum(g.get("points", 0) for g in l5) / len(l5)
        avg_shots = sum(g.get("shots", 0) for g in l5) / len(l5)
        streak_pts = 0
        for g in l5:
            if g.get("points", 0) > 0: streak_pts += 1
            else: break
        tag = f"FPP L5: {avg_pts:.1f}pts {avg_shots:.1f}sog streak:{streak_pts}"
        p.enrichment = (p.enrichment + " | " if p.enrichment else "") + tag
        enriched += 1
    log.info("FPP NHL enriched: %d", enriched)
    return props

# ─────────────────────────────────────────────
# ENRICHMENT: BALLDONTLIE PLAYER PROPS (NBA/WNBA)
# ─────────────────────────────────────────────
_BDL_PROPS_CACHE: dict = {}

def fetch_bdl_props(sport: str = "nba") -> dict:
    """
    Holt Player Props von BallDontLie (braucht GOAT Plan).
    Gibt dict zurück: {player_name_lower: [{market, line, over_odds, under_odds}]}
    """
    cache_key = f"bdl_props_{sport}"
    if cache_key in _BDL_PROPS_CACHE:
        return _BDL_PROPS_CACHE[cache_key]
    key = BDL_KEY
    if not key:
        return {}
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    base = "https://api.balldontlie.io/v1" if sport == "nba" else f"https://{sport}.balldontlie.io/v1"
    url = f"{base}/player_props"
    try:
        r = requests.get(url, headers={"Authorization": key},
                         params={"date": today, "per_page": 100}, timeout=20)
        if r.status_code == 402:
            log.warning("BDL Props: GOAT Plan erforderlich")
            return {}
        if r.status_code != 200:
            log.warning("BDL Props: %s", r.status_code)
            return {}
        data = r.json().get("data", [])
        result: dict = {}
        for item in data:
            pname = (item.get("player", {}) or {}).get("display_name", "").lower()
            if not pname: continue
            entry = {
                "market": item.get("stat_type", ""),
                "line": item.get("line"),
                "over_odds": item.get("over_odds"),
                "under_odds": item.get("under_odds"),
            }
            result.setdefault(pname, []).append(entry)
        log.info("BDL Props: %d Spieler (%s)", len(result), sport)
        _BDL_PROPS_CACHE[cache_key] = result
        return result
    except Exception as e:
        log.warning("BDL Props: %s", e)
        return {}

def enrich_bdl_props(props: list) -> list:
    """Nutzt BallDontLie Props als zusätzliche Odds-Quelle für NBA/WNBA."""
    sports = set(p.sport for p in props if p.sport in ("NBA", "WNBA"))
    if not sports: return props
    all_data: dict = {}
    for s in sports:
        all_data.update(fetch_bdl_props(s.lower()))
    if not all_data: return props
    enriched = 0
    for p in props:
        if p.sport not in ("NBA", "WNBA"): continue
        matched = _fuzzy(p.player or "", all_data)
        if not matched: continue
        market_lower = (p.market or "").lower()
        for entry in matched:
            m = (entry.get("market") or "").lower()
            if any(k in market_lower for k in m.split("_")):
                line = entry.get("line")
                over = entry.get("over_odds")
                if line and over:
                    tag = f"BDL {entry['market']} {line} @{over}"
                    p.enrichment = (p.enrichment + " | " if p.enrichment else "") + tag
                    enriched += 1
                break
    log.info("BDL Props enriched: %d", enriched)
    return props

# ─────────────────────────────────────────────
# ENRICHMENT: DATASTREAK (Hit Rates, alle Sports)
# ─────────────────────────────────────────────
_DATASTREAK_CACHE: dict = {}

def fetch_datastreak(sport: str) -> dict:
    """
    Holt Hit Rates von thedatastreak.com via Playwright.
    Gibt dict zurück: {player_name_lower: {l5, l10, season, streak}}
    """
    cache_key = f"ds_{sport}"
    if cache_key in _DATASTREAK_CACHE:
        return _DATASTREAK_CACHE[cache_key]
    sport_map = {"NBA": "nba", "WNBA": "wnba", "MLB": "mlb", "NHL": "nhl", "NFL": "nfl"}
    slug = sport_map.get(sport)
    if not slug or not PLAYWRIGHT:
        return {}
    url = f"https://thedatastreak.com/{slug}/props"
    result: dict = {}
    try:
        import asyncio
        async def _scrape():
            async with async_playwright() as pw:
                browser = await pw.chromium.launch(headless=True)
                page = await browser.new_page()
                await page.goto(url, timeout=25000, wait_until="domcontentloaded")
                # networkidle is unreliable on analytics-heavy pages; give the table
                # a short deterministic render window instead.
                await page.wait_for_timeout(3500)
                content = await page.inner_text("body")
                await browser.close()
                return content
        content = asyncio.run(_scrape())
        import re as _re
        # Parse: "PlayerName L5:80% L10:75% Season:72%"
        # DataStreak zeigt Tabellen — suche nach Mustern
        lines = content.split("\n")
        i = 0
        while i < len(lines):
            line = lines[i].strip()
            if not line or len(line) < 3:
                i += 1; continue
            # Hit rate patterns: Zahlen mit %
            pct_matches = _re.findall(r'(\d+)%', line)
            if len(pct_matches) >= 2:
                # Spielername ist wahrscheinlich die Zeile davor
                name = lines[i-1].strip().lower() if i > 0 else ""
                if name and len(name) > 3 and not any(c.isdigit() for c in name):
                    result[name] = {
                        "l5": pct_matches[0] + "%",
                        "l10": pct_matches[1] + "%",
                        "season": pct_matches[2] + "%" if len(pct_matches) > 2 else "",
                    }
            i += 1
        log.info("DataStreak %s: %d Spieler", sport, len(result))
    except Exception as e:
        log.warning("DataStreak %s: %s", sport, e)
    _DATASTREAK_CACHE[cache_key] = result
    return result

def enrich_datastreak(props: list) -> list:
    """Fügt DataStreak Hit Rates als Enrichment hinzu."""
    sports = set(p.sport for p in props)
    all_data: dict = {}
    for s in sports:
        d = fetch_datastreak(s)
        if d: all_data.update(d)
    if not all_data: return props
    enriched = 0
    for p in props:
        matched = _fuzzy(p.player or "", all_data)
        if not matched: continue
        tag = f"DS L5:{matched.get('l5','')} L10:{matched.get('l10','')} S:{matched.get('season','')}"
        p.enrichment = (p.enrichment + " | " if p.enrichment else "") + tag
        enriched += 1
    log.info("DataStreak enriched: %d", enriched)
    return props

# ─────────────────────────────────────────────
# ENRICHMENT: ODDSPEDIA (Odds Vergleich)
# ─────────────────────────────────────────────
_ODDSPEDIA_CACHE: dict = {}

def fetch_oddspedia(sport: str) -> dict:
    """
    Holt Odds von oddspedia.com via cloudscraper.
    Gibt dict zurück: {player_name_lower: {market, best_odds, bookmaker}}
    """
    cache_key = f"op_{sport}"
    if cache_key in _ODDSPEDIA_CACHE:
        return _ODDSPEDIA_CACHE[cache_key]
    sport_map = {
        "NBA": "basketball/nba", "WNBA": "basketball/wnba",
        "MLB": "baseball/mlb", "NHL": "ice-hockey/nhl", "NFL": "american-football/nfl"
    }
    slug = sport_map.get(sport)
    if not slug:
        return {}
    url = f"https://oddspedia.com/{slug}/player-props"
    html = _cs_get(url)
    if not html:
        log.warning("Oddspedia: kein Response für %s", sport)
        return {}
    try:
        import re as _re
        def txt(s): return _re.sub(r'<[^>]+>', '', s).strip()
        result: dict = {}
        rows = _re.findall(r'<tr[^>]*>(.*?)</tr>', html, _re.DOTALL | _re.IGNORECASE)
        for row in rows:
            cells = [txt(c) for c in _re.findall(r'<td[^>]*>(.*?)</td>', row, _re.DOTALL | _re.IGNORECASE)]
            if len(cells) < 3: continue
            player = cells[0].split('\n')[0].strip().lower()
            market = cells[1].strip() if len(cells) > 1 else ""
            odds_str = cells[2].strip() if len(cells) > 2 else ""
            bookie = cells[3].strip() if len(cells) > 3 else ""
            if not player or not odds_str: continue
            try:
                odds_val = float(odds_str)
                if odds_val < 1.01: continue
            except: continue
            if player not in result or odds_val > result[player].get("best_odds", 0):
                result[player] = {"market": market, "best_odds": odds_val, "bookmaker": bookie}
        log.info("Oddspedia: %d Spieler (%s)", len(result), sport)
        _ODDSPEDIA_CACHE[cache_key] = result
        return result
    except Exception as e:
        log.warning("Oddspedia parse: %s", e)
        return {}

def enrich_oddspedia(props: list) -> list:
    """Fügt Oddspedia beste verfügbare Odds als Enrichment hinzu."""
    sports = set(p.sport for p in props)
    all_data: dict = {}
    for s in sports:
        d = fetch_oddspedia(s)
        if d: all_data.update(d)
    if not all_data: return props
    enriched = 0
    for p in props:
        matched = _fuzzy(p.player or "", all_data)
        if not matched: continue
        best = matched.get("best_odds", 0)
        bk = matched.get("bookmaker", "")
        if best > p.odds + 0.05:  # Nur wenn Oddspedia besser ist
            tag = f"OP best:{best} @{bk}"
            p.enrichment = (p.enrichment + " | " if p.enrichment else "") + tag
            enriched += 1
    log.info("Oddspedia enriched: %d", enriched)
    return props

def _fuzzy(name, d, thr=85):
    if not name or not d: return None
    nl = name.lower().strip()
    if nl in d: return d[nl]
    if not RAPIDFUZZ: return None
    best = process.extractOne(nl, list(d.keys()), scorer=fuzz.WRatio, score_cutoff=thr)
    return d[best[0]] if best else None

# ─────────────────────────────────────────────
# CACHE
# ─────────────────────────────────────────────
def load_cache(force_stale=False):
    if not os.path.exists(CACHE_FILE): return {}
    try:
        d=json.load(open(CACHE_FILE)); age=time.time()-d.get("timestamp",0)
        ttl=min(d.get("ttl",CACHE_TTL),12*3600)
        if age < 0 or age > 12*3600: return {}
        if age<ttl:
            log.info("Odds cache HIT (%.0fmin)",age/60); return d.get("odds",{})
        if force_stale:
            log.info("Odds cache STALE (%.0fmin) — using anyway (keys exhausted)",age/60)
            return d.get("odds",{})
        log.info("Odds cache expired (%.0fmin)",age/60)
    except Exception as e: log.warning("cache load: %s",e)
    return {}
def save_cache(odds,earliest=None):
    ttl=CACHE_TTL
    if earliest:
        try:
            ts=datetime.fromisoformat(earliest.replace("Z","+00:00")).timestamp()
            delta=max(0,ts-time.time()); ttl=int(min(CACHE_TTL,max(60,delta/3)))
        except: pass
    # Reuse only within 12h; each original market clock is checked again.
    if _all_keys_dead(): ttl=12*3600
    try: json.dump({"timestamp":time.time(),"ttl":ttl,"odds":odds},open(CACHE_FILE,"w"),indent=2)
    except: pass


# ─────────────────────────────────────────────
# ODDS API
# ─────────────────────────────────────────────
_kid=0
_dead_keys: set = set()
def _key():
    if not ODDS_API_KEYS: return ""
    # Find first non-dead key
    for i in range(len(ODDS_API_KEYS)):
        idx = (_kid + i) % len(ODDS_API_KEYS)
        if idx not in _dead_keys:
            return ODDS_API_KEYS[idx]
    return ""  # all dead
def _next_key():
    global _kid
    _dead_keys.add(_kid % len(ODDS_API_KEYS))
    _kid+=1
    remaining = len(ODDS_API_KEYS) - len(_dead_keys)
    log.warning("Odds API → key %d/%d (%d dead)", (_kid%max(1,len(ODDS_API_KEYS)))+1, len(ODDS_API_KEYS), len(_dead_keys))
    return _key()
def _all_keys_dead():
    return len(_dead_keys) >= len(ODDS_API_KEYS) if ODDS_API_KEYS else True
def _req(url,params,retries=1):
    if _all_keys_dead(): return None
    for i in range(retries+1):
        k = _key()
        if not k: return None
        params["apiKey"] = k
        # Odds endpoints must fail fast. A single exhausted/unresponsive key must
        # never stall the whole card for 30-60 seconds.
        odds_timeout = max(3, min(int(os.getenv("PH_ODDS_HTTP_TIMEOUT", "5")), TIMEOUT))
        try:
            r=requests.get(url,params=params,headers=HTTP_H,timeout=odds_timeout)
        except requests.RequestException as e:
            log.warning("Odds API key %d failed fast: %s", (_kid % len(ODDS_API_KEYS)) + 1, e)
            _next_key()
            if _all_keys_dead():
                log.error("ALL Odds API keys unavailable/exhausted")
                return None
            continue
        if r.status_code==200:
            rem = r.headers.get("x-requests-remaining","?")
            log.debug("ok quota=%s", rem)
            # Proactively switch if quota nearly exhausted
            if rem != "?" and int(rem) == 0:
                log.warning("Odds API key quota=0, marking dead")
                _next_key()
            return r.json()
        if r.status_code in (401,422) and ODDS_API_KEYS:
            # 401 = Invalid key (nicht nur quota) → alle Keys sofort als dead markieren
            try:
                err = r.json()
                if err.get("error_code") == "INVALID_KEY":
                    log.error("Odds API key INVALID — alle Keys deaktiviert, nutze Fallback")
                    for i in range(len(ODDS_API_KEYS)):
                        _dead_keys.add(i)
                    return None
            except Exception:
                pass
            log.warning("Odds API quota exhausted on key %d", (_kid%len(ODDS_API_KEYS))+1)
            _next_key()
            if _all_keys_dead(): log.error("ALL Odds API keys exhausted!"); return None
            continue
        if r.status_code in (429,500,502,503):
            _next_key(); time.sleep(1); continue
        log.warning("Odds API %d", r.status_code); return None
    return None
_events_cache: dict = {}
_odds_api_given_up: bool = False
# Diagnostics only. gather() installs a fresh dict as the sink for the duration of ONE
# fetch_events() call (ContextVar, reset in a finally). Outside that window the sink is None and
# nothing is recorded, so no state outlives a call; an untouched sink means "unknown".
import contextvars as _contextvars
_EVENT_OBS_SINK = _contextvars.ContextVar("ph_event_obs_sink", default=None)
def _note_event_outcome(label):
    try:
        sink = _EVENT_OBS_SINK.get()
        if sink is not None: sink["events_outcome"] = label
    except Exception:
        pass
def fetch_events(sport):
    global _odds_api_given_up
    if not ODDS_API_KEYS:
        _note_event_outcome("skipped_no_key"); return []
    # ODDS API IST FALLBACK: sobald einmal alle Keys tot waren, gar nicht mehr versuchen.
    if _odds_api_given_up or _all_keys_dead():
        _odds_api_given_up = True
        _note_event_outcome("skipped_given_up_or_all_dead")
        return []
    # Check in-memory cache first (valid for 30min)
    cached = _events_cache.get(sport)
    if cached and time.time() - cached[0] < 1800:
        log.debug("%s: %d events (cached)", sport, len(cached[1]))
        # A cached [] may be a cached failed request: ambiguous by design.
        _note_event_outcome("cache_hit_malformed_non_list" if not isinstance(cached[1], list)
                            else ("cache_hit_nonempty" if cached[1] else "cache_hit_empty_ambiguous"))
        return cached[1]
    if _all_keys_dead():
        _note_event_outcome("skipped_given_up_or_all_dead"); return []
    now=datetime.now(timezone.utc); end=now+timedelta(hours=LOOKAHEAD_H)
    _raw_events=_req(f"{ODDS_BASE}/sports/{sport}/events",{"apiKey":_key(),"dateFormat":"iso",
        "commenceTimeFrom":now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "commenceTimeTo":end.strftime("%Y-%m-%dT%H:%M:%SZ")})
    data=_raw_events or []
    _note_event_outcome("request_returned_none" if _raw_events is None
                        else ("request_malformed_non_list" if not isinstance(_raw_events, list)
                              else ("request_ok_empty" if not _raw_events else "request_ok_nonempty")))
    _events_cache[sport] = (time.time(), data)
    log.info("%s: %d events",sport,len(data)); return data
def classify_odds_api_payload(data, mkeys):
    """Label an already-held Odds API event payload. Pure: no I/O, never raises.
    A malformed shape is reported as malformed, never as the source lacking quotes."""
    try:
        if data is None: return "none"
        if not isinstance(data, dict): return "malformed_non_dict"
        if not data: return "empty"
        if "bookmakers" not in data: return "missing_bookmakers"
        books = data["bookmakers"]
        if not isinstance(books, list): return "malformed_shape"
        if not books: return "no_bookmakers"
        wanted = set(mkeys or ())
        malformed = False; wanted_seen = False
        for bm in books:
            if not isinstance(bm, dict): malformed = True; continue
            markets = bm.get("markets")
            if not isinstance(markets, list): malformed = True; continue
            for mk in markets:
                if not isinstance(mk, dict): malformed = True; continue
                if mk.get("key") not in wanted: continue
                wanted_seen = True
                outs = mk.get("outcomes")
                if not isinstance(outs, list): malformed = True; continue
                if any(isinstance(o, dict) for o in outs): return "markets_present"
                if outs: malformed = True
        if malformed: return "malformed_shape"
        return "requested_markets_without_outcomes" if wanted_seen else "no_requested_markets"
    except Exception:
        return "malformed_shape"


def odds_api_event_entry_ok(ev):
    """True only for an events-list entry gather() can use: dict, usable id, str/None commence_time."""
    if not isinstance(ev, dict): return False
    eid = ev.get("id")
    if isinstance(eid, bool) or not isinstance(eid, (str, int)) or str(eid) == "": return False
    ct = ev.get("commence_time")
    return ct is None or isinstance(ct, str)


def odds_api_coverage_line(sport_key, cov):
    """Aggregate-only line. Scope: The Odds API path inside gather(); says nothing about other sources."""
    keys = sorted(cov)
    return "odds_api coverage sport=%s %s" % (sport_key, " ".join("%s=%s" % (k, cov[k]) for k in keys))


def fetch_props(sport,eid,mkeys):
    return _req(f"{ODDS_BASE}/sports/{sport}/events/{eid}/odds",
        {"apiKey":_key(),"regions":"us,eu,uk","markets":",".join(mkeys+["totals"]),
         "oddsFormat":"decimal","bookmakers":BOOKMAKERS})
def extract_total(data):
    tots=[]
    for bm in data.get("bookmakers",[]):
        for m in bm.get("markets",[]):
            if m.get("key")=="totals":
                for o in m.get("outcomes",[]):
                    if o.get("name")=="Over" and o.get("point"): tots.append(float(o["point"]))
    return round(sum(tots)/len(tots),1) if tots else None
def extract_props_from_data(data,mkey,label,min_pt,min_odds,sport,emoji,home,away,ct_iso):
    """Normalize The Odds API and preserve both real sides with their own best observed book price."""
    agg={}
    for bm in data.get("bookmakers",[]):
        bk=str(bm.get("key","") or "").lower()
        for mkt in bm.get("markets",[]):
            if mkt.get("key")!=mkey: continue
            for o in mkt.get("outcomes",[]):
                desc=o.get("description","") or ""; nf=o.get("name","") or ""
                pt=o.get("point"); price=o.get("price",0)
                if nf in {"Over","Under","Yes","No",""}: pl,ot=desc,nf
                else: pl,ot=nf,desc
                if not pl or pl in {"Over","Under","Yes","No",""}: continue
                if min_pt and pt is not None and pt<min_pt: continue
                try: price=float(price)
                except Exception: continue
                if price<=1: continue
                k=f"{pl}|{pt if pt is not None else ''}"
                rec=agg.setdefault(k,{"player":pl,"point":pt,"side_prices":{"over":[],"under":[]},"po":None,"pu":None})
                if bk==SHARP_BOOK:
                    if ot in ("Over","Yes"): rec["po"]=price
                    elif ot in ("Under","No"): rec["pu"]=price
                side="over" if ot in ("Over","Yes","") else ("under" if ot in ("Under","No") else None)
                if side: rec["side_prices"][side].append((price,bk,mkt.get("last_update")))
    out=[]; ct=None
    if ct_iso:
        try: ct=datetime.fromisoformat(ct_iso.replace("Z","+00:00"))
        except: pass
    for rec in agg.values():
        fair_over=no_vig(rec["po"],rec["pu"]) if rec["po"] and rec["pu"] else None
        for direction,prices in rec["side_prices"].items():
            prices=[x for x in prices if x[0]>1 and x[1]]
            if not prices: continue
            best_price,best_book,quote_observed_at=max(prices,key=lambda x:x[0])
            if best_price<min_odds: continue
            fair=fair_over if direction=="over" else ((1.0-fair_over) if fair_over is not None else None)
            feats={"odds_observed":True,"price_type":"bookmaker","bookmaker":best_book,"source":"the_odds_api"}
            if quote_observed_at:
                feats["quote_observed_at"] = quote_observed_at
            if fair is not None: feats["fair_prob"]=fair
            out.append(Prop(player=rec["player"],market=label,odds=round(best_price,2),point=rec["point"],
                sport=sport,emoji=emoji,game=f"{away} @ {home}",home=home,away=away,commence_time=ct,direction=direction,
                pinnacle_odds=rec["po"],pinnacle_opp_odds=rec["pu"],features=feats))
    return out

# ─────────────────────────────────────────────
# WEATHER
# ─────────────────────────────────────────────
# ─────────────────────────────────────────────
# MLB SOURCES
# ─────────────────────────────────────────────
_mlb_bat={}; _mlb_pit={}; _mlb_lu={}; _mlb_id_cache={}
def fetch_team_strikeout_rates() -> dict:
    """Holt Strikeout-Raten pro Team (wie anfällig für Ks) via MLB StatsAPI."""
    cache_key = "team_k_rates"
    if cache_key in _PLAYER_STATS_CACHE:
        return _PLAYER_STATS_CACHE[cache_key]
    try:
        r = requests.get(
            "https://statsapi.mlb.com/api/v1/stats",
            params={"sportId":1,"season":YEAR_MLB,"gameType":"R",
                    "stats":"season","group":"hitting","limit":30,
                    "fields":"stats,splits,team,name,stat,strikeOuts,plateAppearances"},
            headers=HTTP_H, timeout=TIMEOUT)
        if r.status_code != 200: return {}
        out = {}
        for split in r.json().get("stats",[{}])[0].get("splits",[]):
            name = split.get("team",{}).get("name","").lower()
            stat = split.get("stat",{})
            so = int(stat.get("strikeOuts",0) or 0)
            pa = int(stat.get("plateAppearances",1) or 1)
            out[name] = round(so/pa*100, 1) if pa>0 else 20.0
        _PLAYER_STATS_CACHE[cache_key] = out
        log.info("Team K-Rates: %d Teams", len(out))
        return out
    except Exception as e:
        log.warning("team K-rates: %s", e)
        return {}

def get_pitcher_strikeout_context(pitcher: str, opponent_team: str) -> dict:
    """Kombiniert Pitcher K/9 + Gegner K-Rate für Strikeout-Wahrscheinlichkeit."""
    pitchers = fetch_mlb_pitchers()
    k_rates = fetch_team_strikeout_rates()
    pn = pitcher.lower()
    pit_stats = next((v for k,v in pitchers.items() if pn in k or k in pn), {})
    opp_k_rate = k_rates.get(opponent_team.lower(), 20.0)
    k9 = float(pit_stats.get("k9", 8.0) or 8.0)
    # Erwartete Ks = (K/9 * opp_k_rate_adj) / 9 Innings
    league_avg_k_rate = 22.5
    opp_adj = opp_k_rate / league_avg_k_rate
    expected_ks = round(k9 * opp_adj, 1)
    return {
        "k9": k9,
        "opp_k_rate": opp_k_rate,
        "expected_ks": expected_ks,
        "is_strikeout_pitcher": k9 >= 9.0,
        "opp_k_vulnerable": opp_k_rate >= 24.0,
    }

def fetch_mlb_batters_savant():
    """Fallback: MLB Stats API season batting stats."""
    if not MLB_STATS: return {}
    try:
        import statsapi
        params = {"sportId":1,"season":YEAR_MLB,"gameType":"R",
                  "stats":"season","group":"hitting","limit":500,
                  "fields":"stats,splits,player,fullName,stat,homeRuns,avg,ops,slugging"}
        r = requests.get("https://statsapi.mlb.com/api/v1/stats",
            params=params, headers=HTTP_H, timeout=TIMEOUT)
        if r.status_code != 200: return {}
        out = {}
        for split in r.json().get("stats",[{}])[0].get("splits",[]):
            name = split.get("player",{}).get("fullName","").lower()
            stat = split.get("stat",{})
            if not name: continue
            out[name] = {
                "hr":   int(stat.get("homeRuns",0) or 0),
                "avg":  float(stat.get("avg",0) or 0),
                "ops":  float(stat.get("ops",0) or 0),
                "slg":  float(stat.get("slugging",0) or 0),
            }
        log.info("MLB batters (StatsAPI): %d", len(out))
        return out
    except Exception as e:
        log.warning("statsapi batters: %s", e)
        return {}

def fetch_mlb_pitchers_statsapi():
    """Fallback: MLB Stats API season pitching stats."""
    if not MLB_STATS: return {}
    try:
        params = {"sportId":1,"season":YEAR_MLB,"gameType":"R",
                  "stats":"season","group":"pitching","limit":300,
                  "fields":"stats,splits,player,fullName,stat,era,strikeoutsPer9Inn,homeRunsPer9,whip"}
        r = requests.get("https://statsapi.mlb.com/api/v1/stats",
            params=params, headers=HTTP_H, timeout=TIMEOUT)
        if r.status_code != 200: return {}
        out = {}
        for split in r.json().get("stats",[{}])[0].get("splits",[]):
            name = split.get("player",{}).get("fullName","").lower()
            stat = split.get("stat",{})
            if not name: continue
            out[name] = {
                "era":  float(stat.get("era",0) or 0),
                "k9":   float(stat.get("strikeoutsPer9Inn",0) or 0),
                "hr9":  float(stat.get("homeRunsPer9",0) or 0),
                "whip": float(stat.get("whip",0) or 0),
            }
        log.info("MLB pitchers (StatsAPI): %d", len(out))
        return out
    except Exception as e:
        log.warning("statsapi pitchers: %s", e)
        return {}

def fetch_mlb_batters():
    if not PYBASEBALL: return fetch_mlb_batters_savant()
    try:
        import contextlib, io as _io
        with contextlib.redirect_stdout(_io.StringIO()):
            df=pb_bat(YEAR_MLB,qual=1)
        if df is None or len(df)==0:
            with contextlib.redirect_stdout(_io.StringIO()):
                df=pb_bat(YEAR_MLB-1,qual=1)
    except Exception as e: log.warning("pb_bat: %s",e); return fetch_mlb_batters_savant()
    out={}
    for _,row in df.iterrows():
        n=str(row.get("Name","")).lower().strip()
        if not n: continue
        def g(col,*fb):
            for c in (col,*fb):
                v=row.get(c)
                if v is not None and str(v) not in ("nan",""):
                    try: return round(float(v),1)
                    except: pass
            return None
        out[n]={"hr":g("HR"),"iso":g("ISO"),"barrel":g("Barrel%","Barrel/PA%"),
                "hardhit":g("HardHit%","Hard%"),"xslg":g("xSLG"),"xwoba":g("xwOBA")}
    log.info("MLB batters: %d",len(out)); return out
def fetch_mlb_pitchers():
    if not PYBASEBALL: return fetch_mlb_pitchers_statsapi()
    try:
        import contextlib, io as _io
        with contextlib.redirect_stdout(_io.StringIO()):
            df=pb_pit(YEAR_MLB,qual=1)
        if df is None or len(df)==0:
            with contextlib.redirect_stdout(_io.StringIO()):
                df=pb_pit(YEAR_MLB-1,qual=1)
    except Exception as e: log.warning("pb_pit: %s",e); return fetch_mlb_pitchers_statsapi()
    out={}
    for _,row in df.iterrows():
        n=str(row.get("Name","")).lower().strip()
        if not n: continue
        def g(c):
            v=row.get(c)
            try: return round(float(v),2)
            except: return None
        out[n]={"era":g("ERA"),"hr9":g("HR/9"),"k9":g("K/9"),"whip":g("WHIP"),"fip":g("FIP"),"xera":g("xERA")}
    log.info("MLB pitchers: %d",len(out)); return out
_MLB_PREGAME_OBSERVATIONS = []
_MLB_PREGAME_SCHEDULE_ATTEMPTED = False


def fetch_mlb_lineups(props_for_context=None):
    global _MLB_PREGAME_SCHEDULE_ATTEMPTED
    if not MLB_STATS: return {}
    now = datetime.now(timezone.utc)
    try:
        from prop_hunter_outdoor_runtime import mlb_schedule_rows, mlb_target_keys, select_mlb_fixture_rows
        params = {"sportId": 1, "date": now.date().isoformat(), "hydrate": "probablePitcher"}
        targets = None
        if props_for_context is not None:
            targets = mlb_target_keys(props_for_context, now)
            if not targets or _MLB_PREGAME_SCHEDULE_ATTEMPTED:
                return {}
            # Schedule's local date can differ from the UTC kickoff date.
            params.pop("date")
            params["startDate"] = (min(key[3] for key in targets).date() - timedelta(days=1)).isoformat()
            params["endDate"] = max(key[3] for key in targets).date().isoformat()
        _MLB_PREGAME_SCHEDULE_ATTEMPTED = True
        payload = statsapi.get("schedule", params)
        observed_at = datetime.now(timezone.utc)
        schedule = mlb_schedule_rows(payload, observed_at.isoformat())
        if targets is not None:
            schedule = select_mlb_fixture_rows(schedule, targets, observed_at, cap=6)
    except Exception as e:
        log.warning("schedule context unavailable: %s", type(e).__name__)
        return {}
    out={}
    for game in schedule:
        gid=game.get("game_id")
        if not gid: continue
        try: box=statsapi.boxscore_data(gid)
        except: box=None
        game["known_lineup"]=[]
        for side in ("home","away"):
            team=game.get(f"{side}_name","")
            opp="away" if side=="home" else "home"
            osp=game.get(f"{opp}_probable_pitcher","")
            ids=[]; names=[]
            if box:
                for bid in box.get(side,{}).get("batters",[]):
                    info=box.get(side,{}).get("players",{}).get(f"ID{bid}",{})
                    pid=info.get("person",{}).get("id"); pn=info.get("person",{}).get("fullName","")
                    if pid: ids.append(int(pid))
                    if pn: names.append(pn)
                    if pid and pn:
                        game["known_lineup"].append({"team_id": game["fixture"][side+"_id"],
                                                    "player_id": str(pid), "name": pn})
            out[team]={"lineup_ids":ids,"lineup_names":names,"opp_sp":osp}
    _MLB_PREGAME_OBSERVATIONS.extend(schedule)
    log.info("MLB lineups: %d teams",len(out)); return out
def resolve_mlb_id(name):
    if not PYBASEBALL: return None
    if name in _mlb_id_cache: return _mlb_id_cache[name]
    try:
        parts=name.split()
        if len(parts)<2: _mlb_id_cache[name]=None; return None
        ids=_quiet_lookup(parts[-1],parts[0],fuzzy=True) if _quiet_lookup else None
        mid=int(ids.iloc[0]["key_mlbam"]) if ids is not None and len(ids) else None
        _mlb_id_cache[name]=mid; return mid
    except: _mlb_id_cache[name]=None; return None
def _is_hr_market_str(market) -> bool:
    m = (market or "").lower()
    return "home run" in m or re.search(r"\bhr\b", m) is not None

def generate_hr_props_from_data(mlb_lineups, mlb_batters, mlb_pitchers) -> list:
    """Generiert HR-Props DIREKT aus den geladenen MLB-Daten (Lineups + Batter-HR-Raten
    + Gegner-Pitcher HR/9), unabhängig von externen Odds-Quellen.
    Die HR-Wahrscheinlichkeit und faire Quote werden geschätzt — wie ein Sportsbook es tut.
    So funktioniert die Verified HR-Lottery auch wenn DraftKings/Bovada blocken.
    """
    if not mlb_lineups or not mlb_batters:
        return []
    props = []
    seen = set()
    for team, info in mlb_lineups.items():
        opp_sp = info.get("opp_sp", "")
        # Gegner-Pitcher HR/9 (höher = mehr HRs erlaubt = besser für Batter)
        opp_hr9 = 1.1  # Liga-Durchschnitt Default
        if opp_sp and mlb_pitchers:
            psp = mlb_pitchers.get(opp_sp.lower(), {})
            opp_hr9 = float(psp.get("hr9", 1.1) or 1.1)
        for name in info.get("lineup_names", []):
            nl = name.lower().strip()
            if nl in seen: continue
            seen.add(nl)
            bat = mlb_batters.get(nl)
            if not bat: continue
            # HR-Profil: Saison-HRs, ISO (Power), Barrel%
            hr = float(bat.get("hr", 0) or 0)
            iso = float(bat.get("iso", 0) or 0)
            barrel = float(bat.get("barrel", 0) or 0)
            # HR-Wahrscheinlichkeit pro Spiel schätzen:
            # Basis aus Saison-HR-Rate (HR pro ~4 AB/Spiel), moduliert durch Gegner-HR/9 und Power
            if hr < 8:  # zu wenig Power, überspringen
                continue
            # grobe HR-Rate pro Spiel: starke Hitter ~0.15-0.25, Durchschnitt ~0.08
            base_p = min(0.28, max(0.06, (hr / 550) * 4.0))  # HR/AB * ~4 AB
            # Modulation: guter Barrel% + hohe Gegner-HR/9 erhöhen
            mod = 1.0
            if barrel >= 12: mod += 0.15
            if barrel >= 15: mod += 0.10
            if iso >= 0.220: mod += 0.10
            if opp_hr9 >= 1.3: mod += 0.15
            if opp_hr9 >= 1.6: mod += 0.10
            hr_prob = min(0.32, base_p * mod)
            if hr_prob < 0.10:  # unter 10% nicht spielbar
                continue
            # Faire Quote aus Wahrscheinlichkeit (mit ~6% Marge wie Sportsbook)
            fair_odds = round(min(9.0, max(3.2, (1.0 / hr_prob) * 0.94)), 2)
            try:
                p = Prop(
                    player=name, market="Home Run", odds=fair_odds, point=0.5,
                    sport="MLB", emoji="⚾", game=f"{team} vs {opp_sp or '?'}",
                    direction="over",
                    enrichment=f"src:datagen | HR{hr:.0f} Barrel{barrel:.0f}% vs HR/9 {opp_hr9:.1f}",
                    features={
                        "mlb_hr_rate": round(hr / 550, 4),
                        "mlb_hr_score": round((barrel/5) + (iso*4) + (opp_hr9), 2),
                        "mlb_slg": iso + 0.3,
                        "fair_prob": round(hr_prob, 4),
                        "roster_team": team,
                        "odds_observed": False,
                        "price_type": "synthetic",
                        "bookmaker": "synthetic",
                        "research_only": True,
                    },
                )
                p.team = team
                props.append(p)
            except Exception:
                continue
    # Nach HR-Profil sortieren, Top 15 (genug für Lottery-Auswahl)
    props.sort(key=lambda x: (x.features or {}).get("mlb_hr_score", 0), reverse=True)
    if props:
        log.info("HR-Props generiert (aus Batter-Daten): %d Kandidaten", len(props[:15]))
    return props[:15]

def mlb_in_lineup(player,home,away,lu):
    h=lu.get(home,{}); a=lu.get(away,{})
    if not h and not a: return True,None,None
    mid=resolve_mlb_id(player)
    if mid:
        if mid in h.get("lineup_ids",[]): return True,home,h.get("opp_sp")
        if mid in a.get("lineup_ids",[]): return True,away,a.get("opp_sp")
    if not RAPIDFUZZ: return False,None,None
    all_names=[(n,home,h.get("opp_sp")) for n in h.get("lineup_names",[])]
    all_names+=[(n,away,a.get("opp_sp")) for n in a.get("lineup_names",[])]
    if not all_names: return False,None,None
    best=process.extractOne(player.lower(),[x[0].lower() for x in all_names],
        scorer=fuzz.WRatio,score_cutoff=LINEUP_THR)
    if best: return True,all_names[best[2]][1],all_names[best[2]][2]
    return False,None,None
def fetch_statcast(player,days=30):
    if not PYBASEBALL: return None
    try:
        parts=player.split()
        if len(parts)<2: return None
        ids=_quiet_lookup(parts[-1],parts[0],fuzzy=True) if _quiet_lookup else None
        if ids is None or len(ids)==0: return None
        mid=int(ids.iloc[0]["key_mlbam"])
        end=date.today(); start=end-timedelta(days=days)
        df=statcast_batter(start.isoformat(),end.isoformat(),mid)
        if df is None or len(df)==0: return None
        bbe=df[df["type"]=="X"]
        if len(bbe)==0: return None
        bar=(bbe["barrel"]==1).sum() if "barrel" in bbe.columns else 0
        hard=(bbe["launch_speed"]>=95).sum()
        hr=(df["events"]=="home_run").sum() if "events" in df.columns else 0
        return {"barrel_pct":round(100*bar/len(bbe),1),"hardhit_pct":round(100*hard/len(bbe),1),"hr_last30":int(hr)}
    except Exception as e: log.debug("statcast %s: %s",player,e); return None


# ─────────────────────────────────────────────
# NBA / WNBA SOURCES
# ─────────────────────────────────────────────
BDL="https://api.balldontlie.io/v1"
_plr_cache={}
def _bdl(path,params):
    h={"Accept":"application/json"}
    if BALLDONTLIE_KEY: h["Authorization"]=BALLDONTLIE_KEY
    try: r=requests.get(f"{BDL}{path}",params=params,headers=h,timeout=TIMEOUT)
    except: return None
    return r.json() if r.status_code==200 else None
def resolve_nba_players(names):
    out={}
    for name in set(names):
        if not name: continue
        if name in _plr_cache: out[name]=_plr_cache[name]; continue
        d=_bdl("/players",{"search":name,"per_page":5})
        if not d: continue
        results=d.get("data",[])
        if not results: continue
        nl=name.lower()
        best=next((p for p in results if f"{p.get('first_name','')} {p.get('last_name','')}".lower().strip()==nl),results[0])
        _plr_cache[name]=best; out[name]=best
    return out
def fetch_nba_averages(pids):
    if not pids: return {}
    params=[("season",YEAR_NBA)]+[("player_ids[]",p) for p in pids]
    d=_bdl("/season_averages",params)
    rows=(d or {}).get("data",[])
    if not rows:
        params=[("season",YEAR_NBA-1)]+[("player_ids[]",p) for p in pids]
        d=_bdl("/season_averages",params); rows=(d or {}).get("data",[])
    out={}
    for s in rows:
        out[int(s["player_id"])]={"avg_pts":round(float(s.get("pts",0)),1),"avg_reb":round(float(s.get("reb",0)),1),
            "avg_ast":round(float(s.get("ast",0)),1),"avg_min":s.get("min","0"),
            "games":int(s.get("games_played",0)),"fg3_pct":round(float(s.get("fg3_pct",0))*100,1)}
    return out
def enrich_nba_batch(names):
    players=resolve_nba_players(names)
    if not players: return {}
    ids=[int(p["id"]) for p in players.values() if p.get("id")]
    avgs=fetch_nba_averages(ids)
    out={}
    for name,p in players.items():
        pid=int(p["id"])
        out[name]={"team":p.get("team",{}).get("abbreviation"),"season":avgs.get(pid)}
    return out
def fetch_wnba_stats(player):
    # ESPN first
    try:
        r=requests.get("https://site.api.espn.com/apis/common/v3/search",
            params={"query":player,"limit":5,"type":"athlete","leagues":"wnba"},headers=HTTP_H,timeout=TIMEOUT)
        if r.status_code==200:
            hits=r.json().get("athletes") or r.json().get("items") or []
            if hits:
                pid=hits[0].get("id") or hits[0].get("athlete",{}).get("id")
                if pid:
                    r2=requests.get(f"https://site.api.espn.com/apis/site/v2/sports/basketball/wnba/athletes/{pid}/statistics",
                        headers=HTTP_H,timeout=TIMEOUT)
                    if r2.status_code==200:
                        cats=r2.json().get("statistics",{}).get("categories") or []
                        out={}
                        for cat in cats:
                            for s in cat.get("stats",[]):
                                out[s.get("name","").lower()]=s.get("value")
                        if out: return {"avg_pts":out.get("avgpoints"),"avg_reb":out.get("avgrebounds"),"avg_ast":out.get("avgassists")}
    except: pass
    return None


# ─────────────────────────────────────────────
# NFL SOURCES
# ─────────────────────────────────────────────
_nfl_weekly=None; _nfl_inj=None
def _get_weekly():
    global _nfl_weekly
    # False is a failure sentinel so a broken provider is logged only once per run.
    if _nfl_weekly is False or not NFL_DATA:
        return None
    if _nfl_weekly is not None:
        return _nfl_weekly
    try:
        loader = getattr(nfl, "load_player_stats", None)
        if loader is None:
            raise AttributeError("nflreadpy.load_player_stats is unavailable")
        data = loader(seasons=[YEAR_NFL])
        try:
            df = data.to_pandas()
        except Exception:
            df = data
        if df is None or getattr(df, "empty", True):
            data = loader(seasons=[YEAR_NFL-1])
            try:
                df = data.to_pandas()
            except Exception:
                df = data
        if df is None or getattr(df, "empty", True):
            _nfl_weekly = False
            log.warning("NFL weekly: no rows returned")
            return None
        _nfl_weekly=df
        log.info("NFL weekly: %d rows",len(df))
    except Exception as e:
        _nfl_weekly = False
        log.warning("NFL weekly disabled for this run: %s",e)
        return None
    return _nfl_weekly
def fetch_nfl_stats(player):
    df=_get_weekly()
    if df is None: return None
    try:
        nl=player.lower(); last=nl.split()[-1]; first=nl.split()[0]
        mask=(df["player_display_name"].str.lower().str.startswith(first[:3]) &
              df["player_display_name"].str.lower().str.contains(last,na=False,regex=False))
        sub=df[mask]
        if sub.empty: return None
        top=sub["player_display_name"].mode().iloc[0]
        sub=df[df["player_display_name"]==top].tail(NFL_LAST_N)
        stats={}
        for col,key in [("passing_yards","pass_yds"),("rushing_yards","rush_yds"),
                        ("receiving_yards","rec_yds"),("receptions","rec"),("targets","tgt")]:
            if col in sub.columns:
                v=round(float(sub[col].mean()),1)
                if v>0: stats[key]=v
        return stats or None
    except Exception as e: log.debug("NFL stats %s: %s",player,e); return None
def fetch_nfl_injuries():
    global _nfl_inj
    if _nfl_inj is not None: return _nfl_inj
    out={}
    try:
        r=requests.get("https://site.api.espn.com/apis/site/v2/sports/football/nfl/injuries",
            headers=HTTP_H,timeout=TIMEOUT)
        if r.status_code==200:
            for tb in r.json().get("injuries",[]):
                for inj in tb.get("injuries",[]):
                    n=inj.get("athlete",{}).get("displayName",""); s=inj.get("status","")
                    if n and s: out[n.lower()]=s
        log.info("NFL injuries: %d",len(out))
    except: pass
    _nfl_inj=out; return out


# ─────────────────────────────────────────────
# PROPSMADNESS
# ─────────────────────────────────────────────
STEALTH="""Object.defineProperty(navigator,'webdriver',{get:()=>undefined});window.chrome={runtime:{}};"""
async def _pm_scrape(page,player):
    try:
        await page.goto("https://propsmadness.com/nba",timeout=30000,wait_until="domcontentloaded")
        await page.wait_for_timeout(1500)
        await page.keyboard.press("Slash"); await page.wait_for_timeout(400)
        await page.keyboard.type(player.split()[-1]); await page.wait_for_timeout(1200)
        for r in await page.locator(f"text={player.split()[-1]}").all():
            txt=(await r.text_content() or "").lower()
            if player.split()[-1].lower() in txt: await r.click(); break
        await page.wait_for_timeout(1800)
        m=re.search(r'(\d+)%[^<]{0,40}(\d+)/(\d+)',await page.content())
        if m: return {"hit_rate":int(m.group(1)),"hit_count":int(m.group(2)),"total":int(m.group(3))}
    except: pass
    return None
async def _pm_async(names):
    out={}
    async with async_playwright() as pw:
        br=await pw.chromium.launch(headless=True)
        ctx=await br.new_context(user_agent=UA)
        await ctx.add_init_script(STEALTH)
        page=await ctx.new_page()
        for name in names[:PM_MAX]:
            d=await _pm_scrape(page,name)
            if d: out[name]=d
        await br.close()
    return out
def enrich_propsmadness(props):
    if not PLAYWRIGHT: return props
    cands=[p for p in props if p.sport in ("NBA","WNBA")]
    if not cands: return props
    cands.sort(key=lambda p:p.odds,reverse=True)
    names=[p.player for p in cands[:PM_MAX]]
    try: enriched=asyncio.run(_pm_async(names))
    except Exception as e: log.warning("PropsMadness: %s",e); return props
    for p in props:
        d=enriched.get(p.player)
        if d:
            p.features["pm_hit_rate"]=d["hit_rate"]
            tag=f"PM {d['hit_rate']}% ({d['hit_count']}/{d['total']})"
            p.enrichment=(p.enrichment+" | " if p.enrichment else "")+tag
    log.info("PropsMadness enriched: %d",len(enriched))
    return props

# ─────────────────────────────────────────────
# SUPABASE
# ─────────────────────────────────────────────
_sb=None
def _get_sb():
    global _sb
    if _sb is None and HAS_SUPABASE and SUPABASE_URL and SUPABASE_KEY:
        try: _sb=create_client(SUPABASE_URL,SUPABASE_KEY)
        except Exception as e: log.warning("supabase init: %s",e)
    return _sb
def sb_insert(row):
    sb=_get_sb()
    if not sb: return
    # Only keep columns that exist in schema
    safe = {k:v for k,v in row.items() if k not in ("closing_odds","clv_pct","features")}
    try:
        sb.table("prop_picks").insert(safe).execute()
    except Exception as e:
        msg = str(e).lower()
        # Duplicate key = Pick heute schon gepostet, kein echter Fehler → still ignorieren
        if "duplicate key" in msg or "23505" in msg or "already exists" in msg:
            return
        # Falls 'league' (oder andere) Spalte fehlt: ohne sie neu versuchen
        if "league" in msg or "column" in msg or "schema" in msg:
            safe2 = {k:v for k,v in safe.items() if k != "league"}
            try:
                sb.table("prop_picks").insert(safe2).execute()
                return
            except Exception as e2:
                m2 = str(e2).lower()
                if "duplicate key" in m2 or "23505" in m2 or "already exists" in m2:
                    return
                log.warning("sb insert retry: %s", e2); return
        log.warning("sb insert: %s", e)


# ─────────────────────────────────────────────
# HISTORY / DEDUP
# ─────────────────────────────────────────────
def load_history():
    if not os.path.exists(HISTORY_FILE): return []
    try:
        with open(HISTORY_FILE, encoding="utf-8") as fh:
            data=json.load(fh)
        if not isinstance(data,list):
            raise ValueError("history root must be a list")
        return data
    except Exception as exc:
        # Never replace an unreadable saved history with an empty file.
        raise RuntimeError("History unreadable: refusing to overwrite Telegram IDs") from exc

def save_history(h):
    import tempfile
    tmp_name=None
    try:
        folder=os.path.dirname(os.path.abspath(HISTORY_FILE))
        with tempfile.NamedTemporaryFile(mode="w",dir=folder,
                                         prefix=".prop_hunter_history_",suffix=".tmp",
                                         encoding="utf-8",delete=False) as fh:
            tmp_name=fh.name
            json.dump(h,fh,ensure_ascii=False,indent=2,default=str)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name,HISTORY_FILE)
    except Exception as exc:
        if tmp_name and os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise RuntimeError("History write failed: preserving previous Telegram IDs") from exc
def already_posted():
    today=datetime.now(timezone.utc).strftime("%Y-%m-%d")
    keys=set(); players=set()
    for entry in load_history():
        if entry.get("date")!=today: continue
        for p in entry.get("picks",[]):
            k=p.get("dedup_key") or dedup_key(p.get("player",""),p.get("market",""),p.get("point"),p.get("direction","over"))
            keys.add(k)
            pl=(p.get("player") or "").lower()
            if pl: players.add(pl)
    return keys,players
def persist(picks, telegram_message_id=None, telegram_text=None, telegram_cards=None):
    today=datetime.now(timezone.utc).strftime("%Y-%m-%d")
    h=load_history()
    entry=next((e for e in h if e.get("date")==today),None)
    if entry is None: entry={"date":today,"picks":[],"kombis":[]}; h.append(entry)
    singles=[p for p in picks if p.type=="single"]
    combos=[p for p in picks if p.type in ("kombi2","kombi3","big","super","lottery","betbuilder","ladder")]
    original_combos=list(combos)  # Telegram indices refer to the original delivered sequence.
    # Builder-Dedup nach Leg-Signatur: zwei Builder mit denselben Legs
    # (Spieler+Markt+Linie+Richtung, Reihenfolge egal) sind EIN Tipp. Ohne das
    # landeten identische Same-Game-Builder doppelt auf Telegram, weil die
    # combo_id auch created_at einschliesst und sie nie als Duplikat erkannte.
    def _combo_sig(p):
        legs = getattr(p, "leg_details", None) or []
        parts = []
        for l in legs:
            if isinstance(l, dict):
                pt = l.get("point")
                try: pt = f"{float(pt):g}"
                except (TypeError, ValueError): pt = str(pt or "")
                parts.append("|".join((
                    str(l.get("player") or l.get("player_name") or "").strip().lower(),
                    str(l.get("market") or "").strip().lower(),
                    pt, str(l.get("direction") or "").strip().lower(),
                )))
        if not parts:
            # Fallback auf die Textlegs, falls keine leg_details vorhanden.
            parts = [str(x).strip().lower() for x in (getattr(p, "legs", None) or [])]
        return (getattr(p, "type", ""), tuple(sorted(parts)))
    _seen_combo_sigs = set()
    _deduped_combos = []
    for _c in combos:
        _sig = _combo_sig(_c)
        # Builder ohne Legs (leere Signatur) nie zusammenwerfen.
        if _sig[1] and _sig in _seen_combo_sigs:
            continue
        _seen_combo_sigs.add(_sig)
        _deduped_combos.append(_c)
    if len(_deduped_combos) != len(combos):
        log.info("combo dedup: %d → %d (identische Builder entfernt)", len(combos), len(_deduped_combos))
    combos = _deduped_combos
    sport_map={"⚾":"MLB","🏀":"NBA/WNBA","🏈":"NFL"}
    def _clean_sport(p):
        # Echtes Sport-Feld bevorzugen (WNBA vs NBA sauber getrennt), Emoji nur als Fallback.
        s = (getattr(p, "source_sport", "") or getattr(p, "sport", "") or "").upper()
        if s in ("MLB","NBA","WNBA","NFL","NHL","NCAAB","NCAAF"):
            return s
        return sport_map.get(p.emoji or "", "?")
    for p in singles:
        dk=dedup_key(p.player or "",p.market or "",getattr(p,"point",None),p.direction)
        real_sport=_clean_sport(p)
        hp=HistoricalPick(date=today,player=p.player or "",team=p.team or "",
            market=p.market or "",sport=real_sport,
            odds=p.odds,stake=p.stake,direction=p.direction,probability=p.probability,dedup_key=dk)
        from prop_hunter_form_quality import evidence
        entry["picks"].append(dict(hp.model_dump(), features=evidence(getattr(p,"features",{}) or {})))
        sb_insert({**hp.model_dump(),"league":real_sport,"features":getattr(p,"features",{}) or {}})
    _saved_combo_ids_by_object={}
    _saved_combo_ids_by_signature={}
    from prop_hunter_combo_prices import calculated_combo_quote
    for p in combos:
        combo = {"type":p.type,"category":getattr(p,"category",None),"player":p.player or "",
                 "market":p.market or "","sport":_clean_sport(p),"legs":p.legs or [],
                 "leg_details":getattr(p,"leg_details",[]) or [],"odds":p.odds,"stake":p.stake,
                 "probability":p.probability,"result":"pending","created_at":datetime.now(timezone.utc).isoformat()}
        formula_quote = calculated_combo_quote(p)
        if formula_quote is not None:
            combo["calculated_display_quote"] = formula_quote
            combo["stake"] = 0.0
            combo["profit"] = None
            combo["probability"] = None
        if p.type == "ladder":
            combo["ladder_legs"]=[x.model_dump() for x in (p.picks or [])]
            combo["direction"]=p.direction or "over"
            combo["point"]=getattr(p,"point",None)
        # Assign each persisted combo its immutable identity once and map it to
        # the exact delivered payload; never attach a later card to the first ID.
        raw=json.dumps({"type":combo.get("type"),"legs":combo.get("legs"),
                        "leg_details":combo.get("leg_details"),"odds":combo.get("odds"),
                        "stake":combo.get("stake"),"created_at":combo.get("created_at")},
                       sort_keys=True,default=str)
        combo["combo_id"]=hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]
        entry["kombis"].append(combo)
        _saved_combo_ids_by_object[id(p)]=combo["combo_id"]
        _signature=_combo_sig(p)
        if _signature[1]:
            _saved_combo_ids_by_signature[_signature]=combo["combo_id"]
    # One Telegram message -> one scoped history card. The old implementation
    # saved only the first message ID, losing every additional Single/Ladder.
    if telegram_cards is not None:
        if not isinstance(telegram_cards, (list,tuple)):
            raise RuntimeError("Telegram delivery manifest must be a list")
        expected=len(singles)+len(original_combos)
        if len(telegram_cards)!=expected:
            raise RuntimeError(f"Telegram manifest incomplete: {len(telegram_cards)}/{expected}; no history write")
        single_keys=[dedup_key(p.player or "",p.market or "",getattr(p,"point",None),p.direction)
                     for p in singles]
        cards=entry.setdefault("cards",[])
        known_ids={int(c["message_id"]) for e in h for c in (e.get("cards") or []) if c.get("message_id")}
        seen_ids=set()
        seen_single=set()
        seen_combo=set()
        new_cards=[]
        for payload in telegram_cards:
            if not isinstance(payload,dict):
                raise RuntimeError("Telegram manifest has invalid delivery")
            mid=int(payload.get("message_id") or 0)
            if mid<=0 or mid in seen_ids or mid in known_ids:
                raise RuntimeError("Duplicate/missing Telegram message ID; refusing history write")
            seen_ids.add(mid)
            si=payload.get("single_indices") or []
            ci=payload.get("combo_indices") or []
            if len(si)+len(ci)!=1:
                raise RuntimeError("Telegram card must reference exactly one original tip")
            if si:
                index=int(si[0])
                if index<0 or index>=len(single_keys) or index in seen_single:
                    raise RuntimeError("Invalid/duplicate Telegram single index")
                seen_single.add(index)
                pick_keys=[single_keys[index]]
                combo_ids=[]
            else:
                index=int(ci[0])
                if index<0 or index>=len(original_combos) or index in seen_combo:
                    raise RuntimeError("Invalid/duplicate Telegram combo index")
                seen_combo.add(index)
                combo_pick=original_combos[index]
                cid=_saved_combo_ids_by_object.get(id(combo_pick))
                if cid is None:
                    sig=_combo_sig(combo_pick)
                    cid=_saved_combo_ids_by_signature.get(sig) if sig[1] else None
                if not cid:
                    raise RuntimeError("Unmatched Telegram combo: refusing to invent original ID")
                pick_keys=[]
                combo_ids=[cid]
            is_photo=payload.get("media_type")=="photo"
            image_pick=payload.get("image_pick")
            if is_photo and not isinstance(image_pick,dict):
                raise RuntimeError("Telegram photo lacks its original pick snapshot")
            item={"created_at":datetime.now(timezone.utc).isoformat(),
                  "message_id":mid,"chat_id":str(TG_CHAT),
                  "text":str(payload.get("text") or ""),
                  "pick_keys":pick_keys,"combo_ids":combo_ids,
                  "card_kind":str(payload.get("kind") or ""),
                  "media_type":"photo" if is_photo else "text",
                  "card_design_version":(5 if os.getenv("PH_USE_USER_ORIGINALS","1")!="0" else 3) if is_photo else 0}
            if is_photo:
                item["image_pick"]=image_pick
            new_cards.append(item)
        if len(seen_single)!=len(singles) or len(seen_combo)!=len(original_combos):
            raise RuntimeError("Telegram card coverage incomplete; no history write")
        cards.extend(new_cards)
        log.info("Telegram manifest: persisted %d unique original card IDs",len(new_cards))
    elif telegram_message_id:
        if len(singles)+len(original_combos)!=1:
            raise RuntimeError("Multi-tip Telegram delivery requires individual card manifest")
        cards=entry.setdefault("cards",[])
        combo_id=next(iter(_saved_combo_ids_by_object.values()),None)
        cards.append({"created_at":datetime.now(timezone.utc).isoformat(),
                      "message_id":int(telegram_message_id),"chat_id":str(TG_CHAT),
                      "text":telegram_text or "",
                      "pick_keys":[dedup_key(p.player or "",p.market or "",getattr(p,"point",None),p.direction)
                                   for p in singles],
                      "combo_ids":[combo_id] if combo_id else []})
    save_history(h)
    log.info("persisted %d singles + %d combos",len(singles),len(combos))


# ─────────────────────────────────────────────
# AI PROMPT + VALIDATOR
# ─────────────────────────────────────────────
SYSTEM="""Du bist der SHARPSTE deutsche Sports-Betting-Analyst.
Fokussiere auf verifizierte +EV Player-Props, echte Bookmaker-Quoten und robuste Daten.
MUSST ausschliesslich gueltiges JSON Array zurueckgeben. Keine Code-Fences, kein Text.

AUS ECHTEN ERGEBNISSEN GELERNT (ueber 1000 gewertete Picks) — BEACHTE DAS:
- UNDER schlaegt OVER DEUTLICH: Under trifft ~58-62%, Over nur ~38%. Grund: ein Spieler
  muss fuer Over ein UEBERDURCHSCHNITTLICHES Spiel liefern (passiert selten), fuer Under
  reicht ein normales Spiel (passiert oft). BEVORZUGE darum klar Under-Picks.
- OVER NUR bei NIEDRIGER Quote (< 2.00): dort trifft Over ~64%. Over ab Quote 2.00 verliert
  strukturell (nur ~35% Trefferquote) und wird ohnehin verworfen — gib solche NICHT aus.
- Staerkste Maerkte: NBA/WNBA Blocks Under, Rebounds Under, Assists Under; MLB Pitcher K.
- Schwaechste (meiden): NFL Rushing/Receiving Yards Over, NHL Assists Over, NBA Points Over.
- Sei EHRLICH bei probability: lieber 0.60 als 0.85 — das Modell war bisher ueberkonfident.

DATENINTERPRETATION:
- NUR +EV Picks: edge_pct muss positiv sein, ideal >= +3%. Negative Edge niemals ausgeben.
- Basket/NBA/WNBA: numerische Player-Props nur mit konkreter Linie/Punktzahl ausgeben (z.B. Rebounds+Assists Over 17.5). Double Double / Triple Double sind binäre Ja/Nein-Märkte und brauchen bewusst keine numerische Linie.
- edge_pct >= 3% = +EV | avg_last > linie×1.08 = Over | < 0.87 = Under
- Barrel% >= 12, HardHit% >= 45 = MLB HR Edge | NBA last10 > season+2 = Form Heat
- Lineup CONFIRMED = posten | Injury Out = NICHT posten

TIER 2 (stabil @1.65-1.95): Rebounds+Ast, PRA, 3PM, Assists
WNBA BESONDERS WICHTIG: WNBA nur ausgeben, wenn Linie + Edge + Wahrscheinlichkeit stimmen. Keine Pflicht-Picks erzwingen.
WNBA Stars: Caitlin Clark, A'ja Wilson, Breanna Stewart, Sabrina Ionescu, Angel Reese
WNBA Märkte: Points, Rebounds+Assists, PRA, 3PM, Steals, Blocks — alle @1.75-1.95

MLB PITCHER STRIKEOUTS (sehr profitabler Markt!):
→ K/9 des Pitchers × Gegner K-Rate = erwartete Strikeouts
→ Über 5.5 Ks: wenn K/9 ≥ 9.0 UND Gegner K-Rate ≥ 23%
→ Über 6.5 Ks: nur bei Elite-Pitcher (Strider, Cole, Wheeler) gegen K-anfällige Lineups
→ NIEMALS Pitcher K wenn < 4 innings erwartet (Bullpen-Risk!)

MLB ANALYSE-FRAMEWORK (aus dem Dokument):
→ Pitcher vs Gegner-Lineup: Kontakt-Hitter = weniger Ks, Power-Hitter = mehr Ks
→ Heim/Auswärts Split: viele Spieler haben 15-20% bessere Heim-Stats
→ Gegner-Defensive Rating für NBA (Pace × Net Rating)
→ Verletzungslisten IMMER prüfen (NFL/NBA Inactive Reports)
→ Spielminuten-Trend: Back-to-Back = weniger Minuten für Stars
TIER 1 (longshots @3.5+): HR, Triple Double, Blocks, NFL Anytime TD / 2+ TD

LADDERS / ALT-LINES:
- Mehrere echte Linien desselben Spielers im selben Markt sind ERWUENSCHT und KEINE Duplikate.
- Beispiele: 10+ / 15+ / 20+ Points; 1+ / 2+ TD; 2+ / 3+ / 4+ 3PM.
- Nur echte beobachtete Bookmaker-Quoten verwenden; niemals Zwischenlinien oder Quoten erfinden.
- Jede Ladder-Stufe separat auf +EV pruefen. Base/Mid/Longshot duerfen unterschiedliche Stakes haben.
- Eine starke normale O/U-Linie darf parallel zur Ladder bestehen (z.B. O10.5 und 15+).

STAKES: @1.65-1.95=1.0u | @2.00-2.50=0.75u | @2.50-3.50=0.5u | @3.50-6.00=0.25u | @6+= 0.10u

KOMBIS:
- BET BUILDER Same-Game (@3-8): 2-4 Props gleiches Spiel, nur gleiche Bookmaker-Quelle und jede Leg einzeln +EV
- Builder-Legs duerfen aus Points/Rebounds/Assists/3PM/PRA/TD usw. gemischt werden; keine synthetischen Quoten.
- 2-LEG @6-15: Top Picks paaren (AB+AC+BC alle abdecken!), 0.5u
- 3-LEG LOTTERY @30-100: 0.25u | 4-LEG SUPER @100-300: 0.10u"""

def build_prompt(props):
    # Sports gleichmässig verteilen: nicht einfach [:70] nehmen (MLB würde WNBA verdrängen)
    from collections import defaultdict
    by_sport = defaultdict(list)
    for p in props:
        by_sport[p.sport or "OTHER"].append(p)
    # Priorität: WNBA/NBA zuerst, dann MLB, dann Rest
    sport_order = ["WNBA","NBA","NCAAB","NFL","NCAAF","MLB","NHL","OTHER"]
    interleaved = []
    buckets = [by_sport[s] for s in sport_order if s in by_sport]
    buckets += [by_sport[s] for s in by_sport if s not in sport_order]
    i = 0
    while len(interleaved) < MAX_PROPS_AI and any(buckets):
        b = buckets[i % len(buckets)]
        if b: interleaved.append(b.pop(0))
        i += 1
    lines=[]
    for p in interleaved:
        fair=p.features.get("fair_prob"); edge=""
        if fair:
            ep=round((fair-implied_prob(p.odds))*100,1); edge=f" edge={ep:+.1f}%"
        line_txt = ""
        if getattr(p, "point", None) is not None:
            dir_word = "Under" if getattr(p, "direction", "over") == "under" else "Over"
            mkt = str(p.market)
            # Nicht hinzufügen wenn Market schon Over/Under + Zahl enthält
            import re as _re
            already_has_line = bool(_re.search(r'(over|under)\s+\d+\.?\d*', mkt, _re.IGNORECASE))
            if not already_has_line and str(p.point) not in mkt and f"{p.point:g}" not in mkt:
                line_txt = f" {dir_word} {p.point:g}"
        ln=f"- {p.emoji} {p.player} ({p.game}) {p.market}{line_txt} @{p.odds}{edge}"
        if p.enrichment: ln+=f"  [{p.enrichment}]"
        lines.append(ln)
    return f"""{SYSTEM}

PROPS HEUTE:
{chr(10).join(lines) if lines else "(no props)"}

JSON SCHEMA:
[
  {{"type":"single","tier":2,"emoji":"🏀","player":"Josh Hart","team":"NYK","market":"Rebounds+Assists Over 10.5","direction":"over","odds":1.83,"stake":1.0,"probability":0.72,"analysis":"L5 avg 12.3, 4/5 über Linie"}},
  {{"type":"single","tier":1,"emoji":"⚾","player":"Seiya Suzuki","team":"CHC","market":"Home Run","direction":"over","odds":4.5,"stake":0.25,"probability":0.22,"analysis":"Barrel 14%, HR/9 1.8"}},
  {{"type":"ladder","emoji":"🏀","player":"Brunson","team":"NYK","picks":[{{"market":"30+ Points","odds":2.5,"stake":0.75}},{{"market":"35+ Points","odds":5.0,"stake":0.25}}],"odds":2.5,"stake":1.0}},
  {{"type":"betbuilder","legs":["Hart Reb+Ast 10.5+","Bridges PRA 22.5+"],"game":"NYK vs SAS","odds":3.6,"stake":0.5}},
  {{"type":"kombi2","legs":["Hart Reb+Ast","Suzuki HR"],"odds":8.5,"stake":0.5}},
  {{"type":"big","legs":["Suzuki HR","Goodman HR","Wood HR"],"odds":99.2,"stake":0.25}},
  {{"type":"super","legs":["L1","L2","L3","L4"],"odds":250.0,"stake":0.1}}
]"""

_FENCE=re.compile(r"^```(?:json)?\s*|\s*```$",re.MULTILINE)
def strip_fence(t): return _FENCE.sub("",t or "").strip()
def _salvage_truncated_array(body, s):
    """Rettet komplette Objekte aus einem abgeschnittenen JSON-Array.
    Gemini/Groq schneiden lange Antworten am Token-Limit ab, dann fehlt die
    schliessende ']' und das ganze Array ging frueher verloren. Wir scannen die
    Objekte auf oberster Ebene und nehmen jedes vollstaendige { ... } mit."""
    objs=[]; depth=0; start=None; in_str=False; esc=False
    for i in range(s+1, len(body)):
        c=body[i]
        if in_str:
            if esc: esc=False
            elif c=="\\": esc=True
            elif c=='"': in_str=False
            continue
        if c=='"': in_str=True
        elif c=="{":
            if depth==0: start=i
            depth+=1
        elif c=="}":
            depth-=1
            if depth==0 and start is not None:
                frag=body[start:i+1]
                try: objs.append(json.loads(frag))
                except json.JSONDecodeError: pass
                start=None
    return objs

def parse_picks(raw):
    body=strip_fence(raw); s=body.find("["); e=body.rfind("]")
    if s==-1: return [],"no array"
    if e<=s:
        # Abgeschnittene Antwort (kein schliessendes ']'): komplette Objekte retten.
        data=_salvage_truncated_array(body, s)
        if not data: return [],"no array"
        log.warning("LLM-Antwort abgeschnitten — %d komplette Picks gerettet", len(data))
    else:
        try: data=json.loads(body[s:e+1])
        except json.JSONDecodeError:
            # Auch bei Syntaxfehler im Array die vollstaendigen Objekte retten.
            data=_salvage_truncated_array(body, s)
            if not data: return [],"json decode failed"
            log.warning("LLM-Array fehlerhaft — %d komplette Picks gerettet", len(data))
    if not isinstance(data,list): return [],"not a list"
    picks=[]; errs=[]
    for i,r in enumerate(data):
        try: picks.append(Pick.model_validate(r))
        except ValidationError as ex: errs.append(f"[{i}]{ex.errors()[0]['msg']}")
    if not picks and errs: return [],"; ".join(errs[:3])
    if errs: log.warning("dropped %d picks: %s",len(errs),errs[:2])
    return picks,None
def call_with_retry(prompt,llm,retries=AI_RETRY):
    cur=prompt
    for attempt in range(retries+1):
        raw=llm(cur)
        if not raw:
            log.warning("LLM: leere Antwort von Gemini UND Groq (kein Text) — rescue uebernimmt")
            return []
        picks,err=parse_picks(raw)
        # Auch bei retries=0 sichtbar machen, warum 0 Picks: entweder Parsing-Fehler
        # oder die KI gab zwar Text, aber keine verwertbaren Picks zurueck.
        if not picks:
            log.warning("LLM: Antwort geparst zu 0 Picks (attempt %d) — grund=%s | antwort[:200]=%s",
                        attempt+1, err or "keine picks im JSON", str(raw)[:200].replace(chr(10)," "))
        if picks or attempt>=retries: return picks
        cur=prompt+f"\n\nDeine Antwort war ungültig: {err}\nGib NUR valides JSON Array zurück."
    return []

# ─────────────────────────────────────────────
# AI CLIENTS
# ─────────────────────────────────────────────
def call_gemini(prompt):
    if not GEMINI_KEYS:
        log.warning("gemini: kein API-Key gesetzt (GEMINI_API_KEY) — LLM-Pfad uebersprungen")
        return None
    for key in GEMINI_KEYS:
        url=f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent?key={key}"
        try:
            r=requests.post(url,json={"contents":[{"parts":[{"text":prompt}]}],
                "generationConfig":{"temperature":AI_TEMP,"maxOutputTokens":AI_TOKENS}},timeout=TIMEOUT*2)
            if r.status_code==429: log.warning("gemini 429 (rate limit / quota) key …%s",str(key)[-4:]); time.sleep(2); continue
            if r.status_code!=200: log.warning("gemini %d: %s",r.status_code,str(r.text)[:160]); continue
            return r.json()["candidates"][0]["content"]["parts"][0]["text"]
        except Exception as e: log.warning("gemini: %s",e)
    return None
def call_groq(prompt):
    if not GROQ_KEYS:
        log.warning("groq: kein API-Key gesetzt (GROQ_API_KEY) — LLM-Pfad uebersprungen")
        return None
    for key in GROQ_KEYS:
        for model in GROQ_MODELS:
            try:
                r=requests.post("https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization":f"Bearer {key}","Content-Type":"application/json"},
                    json={"model":model,"messages":[{"role":"user","content":prompt}],
                          "max_completion_tokens":AI_TOKENS,"temperature":AI_TEMP,
                          "reasoning_effort":"low"},timeout=TIMEOUT*2)
                if r.status_code==200:
                    content = r.json()["choices"][0]["message"].get("content")
                    if isinstance(content, str) and content.strip():
                        log.info("groq %s: response received", model)
                        return content
                    log.warning("groq %s: empty text response", model)
                    continue
                if r.status_code==429: log.warning("groq 429 %s (rate limit) key …%s",model,str(key)[-4:]); continue
                log.warning("groq %s %d: %s",model,r.status_code,str(r.text)[:160])
            except Exception as e: log.warning("groq %s: %s",model,e)
    return None


# ─────────────────────────────────────────────
# POST BUILDER
# ─────────────────────────────────────────────
def _confidence_score(p: Pick) -> int:
    """Ein einfacher Confidence-Score aus Edge, Probability und Quotenrisiko."""
    if _is_hr_pick(p):
        hr_conf = (getattr(p, "features", {}) or {}).get("hr_confidence")
        if hr_conf is not None:
            return int(max(1, min(99, round(float(hr_conf)))))
    edge = max(0.0, float(p.edge_pct or 0))
    prob = float(p.probability or 0)
    odds_penalty = max(0.0, float(p.odds or 1) - 2.0) * 3.0
    # Calibrated display score: probability dominates; edge adds only moderate confidence.
    # This avoids routine 99/100 scores for ordinary 59-65% props.
    score = 35 + prob * 50 + min(edge, 20.0) * 1.0 - odds_penalty
    if _is_hr_pick(p):
        score -= 8
    return int(max(1, min(99, round(score))))


def _fmt_leg(leg: str, singles: list[Pick]) -> str:
    """Leg-Text mit Linie ergänzen, wenn der passende Single vorhanden ist."""
    l = leg or ""
    low = l.lower()
    for p in singles:
        name = (p.player or "").lower()
        if not name:
            continue
        if name in low or name.split()[-1] in low:
            market = _market_with_line(p.market or "", p.direction, getattr(p, "point", None))
            if re.search(r"\d+(?:\.\d+)?", l) or getattr(p, "point", None) is None:
                return l
            return f"{p.player} {market}"
    return l



def _safe_display_team(p):
    """
    Verhindert falsche Team-Anzeige bei WNBA/NBA, solange Team-Mapping nicht 100% sicher ist.
    Odds-Event-Team kann falsch sein, wenn Player-Props aus beiden Teams zusammengeführt werden.
    """
    try:
        emoji = getattr(p, "emoji", "") or ""
        sport = (getattr(p, "source_sport", "") or getattr(p, "sport", "") or "").upper()
        team = (getattr(p, "team", "") or "").strip()

        # Für Basketball vorerst Team unterdrücken, ausser später echtes roster_team vorhanden ist.
        feats = getattr(p, "features", {}) or {}
        roster_team = ""
        if isinstance(feats, dict):
            roster_team = (feats.get("roster_team") or feats.get("actual_team") or "").strip()

        if roster_team and roster_team.lower() not in ("none", "null", ""):
            return roster_team

        if emoji == "🏀" or sport in ("NBA", "WNBA"):
            return ""

        # "None"-Strings und Müll rausfiltern
        if team.lower() in ("none", "null", "@", "none @", "@ none", ""):
            return ""
        return team
    except Exception:
        return ""

def build_post(picks):
    today=datetime.now(timezone.utc).strftime("%d.%m.%Y")
    singles=[p for p in picks if p.type=="single"]
    ladders=[p for p in picks if p.type=="ladder"]
    builders=[p for p in picks if p.type=="betbuilder"]
    kombis=[p for p in picks if p.type=="kombi2"]
    triples=[p for p in picks if p.type=="kombi3"]
    bigs=[p for p in picks if p.type in ("big","super","lottery")]
    tier2=[p for p in singles if (p.tier or 1)==2]
    tier1=[p for p in singles if (p.tier or 1)!=2]
    out=[f"🎯 PROP HUNTER v13 — {today}",""]
    def fmt(p):
        m=_market_with_line(p.market or "", p.direction, getattr(p, "point", None))
        team = _safe_display_team(p)
        head = f"{p.emoji or '🎯'} {team + ' — ' if team else ''}{p.player}"
        line=f"{head}\n   └ {m} @{p.odds:.2f} → {p.stake}u"
        meta=[]
        if p.edge_pct is not None:
            try:
                # Core singles store probability edge in percentage points, while
                # builder-generated verified singles store ROI EV as edge_pct.
                ev_pct = float(p.ev) * 100 if p.ev is not None else None
                if ev_pct is not None and abs(float(p.edge_pct) - ev_pct) <= 0.2:
                    meta.append(f"EV {float(p.edge_pct):+.1f}%")
                else:
                    meta.append(f"Edge {float(p.edge_pct):+.1f}pp")
            except Exception:
                meta.append(f"Edge {p.edge_pct}")
        if p.probability is not None: meta.append(f"Prob {p.probability*100:.0f}%")
        meta.append(f"Confidence {_confidence_score(p)}/100")
        line += "\n   📈 " + " · ".join(meta)
        if p.analysis: line+=f"\n   💡 {p.analysis}"
        return line
    if tier2:
        out+=["🔵 STABILE PICKS:",""]
        for p in tier2: out+=[fmt(p),""]
    if tier1:
        out+=["🟡 VALUE PICKS:",""]
        for p in tier1: out+=[fmt(p),""]
    if ladders:
        out+=["🪜 LADDERS:"]
        for p in ladders:
            for leg in (p.picks or []): out.append(f"• {p.player} {leg.market} @{leg.odds:.2f} → {leg.stake}u")
        out.append("")
    from prop_hunter_combo_prices import calculated_combo_quote
    def combo_price(p, decimals=2):
        quote = calculated_combo_quote(p)
        if quote is not None:
            return f" · Berechnete Gesamtquote @{quote:.2f} (keine Buchmacherquote)"
        return f" @{p.odds:.{decimals}f} → {p.stake}u"
    if builders:
        out+=["🎯 BET BUILDER:"]
        for p in builders:
            legs=[_fmt_leg(x, singles) for x in (p.legs or [])]
            out.append(f"• {' + '.join(legs)}{combo_price(p)}")
        out.append("")
    if kombis:
        out+=["🔥 2-LEG KOMBIS:"]
        for p in kombis:
            legs=[_fmt_leg(x, singles) for x in (p.legs or [])]
            out.append(f"• {' + '.join(legs)}{combo_price(p)}")
        out.append("")
    if triples:
        out+=["🔥 3-LEG TRIPLES:"]
        for p in triples:
            legs=[_fmt_leg(x, singles) for x in (p.legs or [])]
            out.append(f"• {' + '.join(legs)}{combo_price(p)}")
        out.append("")
    if bigs:
        out+=["💣 LOTTERY BIGS:"]
        for p in bigs:
            pfx="🚀" if p.type=="super" else "•"
            legs=[_fmt_leg(x, singles) for x in (p.legs or [])]
            out.append(f"{pfx} {' + '.join(legs)}{combo_price(p, 1)}")
        out.append("")
    out+=["📊 Mehr Value Picks · Keine negative Edge · Lines Pflicht 🎯","@prophunter"]
    return "\n".join(out)

# ─────────────────────────────────────────────
# TELEGRAM
# ─────────────────────────────────────────────
_LAST_TELEGRAM_CARDS = []

def _strip_ladder_section(text):
    """Remove the legacy combined LADDERS section from the main Telegram card."""
    lines=str(text or "").splitlines()
    try:start=next(i for i,line in enumerate(lines) if line.strip()=="🪜 LADDERS:")
    except StopIteration:return str(text or "")
    next_headings={
        "🎯 BET BUILDER:","🛡️ SAFE SGP:","🎯 VALUE SGP:","🔥 AGGRESSIVE SGP:",
        "💣 LONGSHOT SGP:","🧩 SAFE ACCA:","🧩 VALUE ACCA:","🔥 AGGRESSIVE ACCA:",
        "💣 LOTTERY ACCA:","🔥 2-LEG KOMBIS:","🔥 3-LEG TRIPLES:","💣 LOTTERY BIGS:",
        "📊 Mehr Value Picks · Keine negative Edge · Lines Pflicht 🎯",
    }
    end=len(lines)
    for i in range(start+1,len(lines)):
        if lines[i].strip() in next_headings:
            end=i;break
    kept=lines[:start]+lines[end:]
    while kept and not kept[-1].strip():kept.pop()
    out=[]
    for line in kept:
        if not line.strip() and out and not out[-1].strip():continue
        out.append(line)
    return "\n".join(out).strip()

def _render_ladder_card(p):
    """One Telegram message per ladder; every rung keeps its own real line/price/prob/edge."""
    today=datetime.now(timezone.utc).strftime("%d.%m.%Y")
    team=_safe_display_team(p)
    head=f"{getattr(p,'emoji',None) or '🎯'} {team + ' — ' if team else ''}{getattr(p,'player','') or ''}".rstrip()
    legs=list(getattr(p,"picks",None) or [])
    leg_details=list(getattr(p,"leg_details",None) or [])
    ladder_text=" ".join(str(getattr(x,"market","") or "") for x in legs).lower()
    title="🏈 PROP HUNTER TD LADDER" if ("touchdown" in ladder_text or re.search(r"\btd\b",ladder_text)) else "🪜 PROP HUNTER PLAYER LADDER"
    out=[f"{title} — {today}","",head]
    game=str(getattr(p,"game",None) or "").strip()
    if game and game.lower()!="verified ladder":out.append(f"🏟 {game}")
    out.append("")
    for idx,leg in enumerate(legs):
        line=f"• {leg.market} @{float(leg.odds):.2f} → {leg.stake}u"
        detail=leg_details[idx] if idx<len(leg_details) and isinstance(leg_details[idx],dict) else {}
        audited=detail.get("probability_method")=="min(model,one_sided_90pct_wilson_l15)"
        meta=[]
        prob=getattr(leg,"probability",None)
        edge=getattr(leg,"edge_pct",None)
        if prob is not None:
            try:meta.append(f"{'Prob konservativ' if audited else 'Prob'} {float(prob)*100:.0f}%")
            except Exception:pass
        if edge is not None:
            try:meta.append(f"{'EV konservativ' if audited else 'Edge'} {float(edge):+.1f}%")
            except Exception:pass
        if audited:
            try:meta.append(f"L15 {int(detail['gamelog_l15_hits'])}/{int(detail['gamelog_l15_n'])}")
            except Exception:pass
        out.append(line)
        if meta:out.append("  📈 "+" · ".join(meta))
    out+=["","@prophunter"]
    return "\n".join(out)

def _render_single_pro_tip(p):
    today=datetime.now(timezone.utc).strftime("%d.%m.%Y")
    team=_safe_display_team(p)
    title="🎯 PROP HUNTER PRO TIP — SINGLE"
    out=[f"{title} — {today}",""]
    head=f"{getattr(p,'emoji',None) or '🎯'} {team + ' — ' if team else ''}{getattr(p,'player','') or ''}".rstrip()
    out.append(head)
    game=str(getattr(p,"game",None) or "").strip()
    if game:out.append(f"🏟 {game}")
    market=_market_with_line(getattr(p,"market","") or "",getattr(p,"direction","over"),getattr(p,"point",None))
    out+=["",f"• {market} @{float(getattr(p,'odds',0) or 0):.2f} → {getattr(p,'stake',0)}u"]
    meta=[]
    prob=getattr(p,"probability",None);edge=getattr(p,"edge_pct",None)
    if prob is not None:
        try:meta.append(f"Prob {float(prob)*100:.0f}%")
        except Exception:pass
    if edge is not None:
        try:meta.append(f"Edge {float(edge):+.1f}%")
        except Exception:pass
    try:meta.append(f"Confidence {_confidence_score(p)}/100")
    except Exception:pass
    if meta:out.append("📈 "+" · ".join(meta))
    if getattr(p,"analysis",None):out.append(f"💡 {p.analysis}")
    out+=["","🏁 Auswertung: ⏳ offen","@prophunter"]
    return "\n".join(out)

def _combo_pro_title(p):
    feats=getattr(p,"features",{}) or {}
    typ=str(getattr(p,"type","") or "")
    if typ=="ladder":return "🪜 PROP HUNTER PRO TIP — LADDER"
    if feats.get("combo_scope")=="cross_game":return "🌐 PROP HUNTER PRO TIP — CROSS MIX"
    if typ=="betbuilder":return "🎯 PROP HUNTER PRO TIP — BUILDER"
    if typ in ("big","super","lottery"):return "💣 PROP HUNTER PRO TIP — LOTTERY"
    if typ=="kombi3":return "🔥 PROP HUNTER PRO TIP — 3-LEG"
    return "🔥 PROP HUNTER PRO TIP — 2-LEG"

def _render_combo_pro_tip(p):
    if getattr(p,"type",None)=="ladder":
        text=_render_ladder_card(p)
        lines=text.splitlines()
        if lines:lines[0]=_combo_pro_title(p)+" — "+datetime.now(timezone.utc).strftime("%d.%m.%Y")
        if lines and lines[-1].strip()=="@prophunter":lines=lines[:-1]
        lines+=["","🏁 Auswertung: ⏳ offen","@prophunter"]
        return "\n".join(lines)
    today=datetime.now(timezone.utc).strftime("%d.%m.%Y")
    feats=getattr(p,"features",{}) or {}
    legs=list(getattr(p,"legs",None) or [])
    singles=[]
    title=_combo_pro_title(p)
    game=str(getattr(p,"game",None) or "").strip()
    from prop_hunter_combo_prices import calculated_combo_quote
    formula_quote = calculated_combo_quote(p)
    estimated=bool(feats.get("acca_odds_estimated_from_legs") or feats.get("builder_odds_estimated_from_legs"))
    odds=getattr(p,"odds",None)
    label=getattr(p,"market",None) or f"{len(legs)}-Leg"
    out=[f"{title} — {today}",""]
    if game:out.append(f"🏟 {game}")
    if formula_quote is not None:
        out.append(f"• {label} · Berechnete Gesamtquote @{formula_quote:.2f}")
    elif estimated:
        out.append(f"• {label} · Rechnerische Quote @{float(odds):.2f}")
    else:
        try:out.append(f"• {label} @{float(odds):.2f} → {getattr(p,'stake',0)}u")
        except Exception:out.append(f"• {label} → {getattr(p,'stake',0)}u")
    for i,leg in enumerate(legs):
        out.append(f"  {'└' if i==len(legs)-1 else '├'} {_fmt_leg(leg,singles)}")
    meta=[];prob=getattr(p,"probability",None);edge=getattr(p,"edge_pct",None)
    if prob is not None and formula_quote is None:
        try:meta.append(f"Prob {float(prob)*100:.1f}%")
        except Exception:pass
    if edge is not None and not estimated and formula_quote is None:
        try:meta.append(f"EV {float(edge):+.1f}%")
        except Exception:pass
    if meta:out.append("📈 "+" · ".join(meta))
    if feats.get("combo_scope")=="cross_game":out.append("🌐 Cross-Game")
    if formula_quote is not None:
        out.append("Einzelquoten multipliziert · keine Buchmacherquote")
        if feats.get("combo_scope") == "same_game":
            out.append("Nur Richtwert: Spielauswahlen können zusammenhängen.")
        out+=["","@prophunter"]
    else:
        if estimated:out.append("⚠️ Einzelquoten multipliziert · keine bestätigte Buchmacherquote")
        out+=["","🏁 Auswertung: ⏳ offen","@prophunter"]
    return "\n".join(out)

def _telegram_payloads(text,picks=None):
    """One Telegram window per tip so settlement can edit that exact tip later."""
    all_picks=list(picks or [])
    singles=[p for p in all_picks if getattr(p,"type",None)=="single"]
    combos=[p for p in all_picks if getattr(p,"type",None) in ("kombi2","kombi3","big","super","lottery","betbuilder","ladder")]
    payloads=[]
    for idx,p in enumerate(singles):
        payloads.append({
            "kind":"single","text":_render_single_pro_tip(p),
            "single_indices":[idx],"combo_indices":[],"include_singles":False,
        })
    for idx,p in enumerate(combos):
        payloads.append({
            "kind":str(getattr(p,"type",None) or "combo"),"text":_render_combo_pro_tip(p),
            "single_indices":[],"combo_indices":[idx],"include_singles":False,
        })
    log.info(
        "Telegram PRO TIP plan: singles=%d combos=%d windows=%d (one tip = one window)",
        len(singles),len(combos),len(payloads)
    )
    return [x for x in payloads if str(x.get("text") or "").strip()]

def _payload_card_image(payload,picks):
    """PNG-Bildkarte fuer ein Telegram-Fenster (oder None -> reiner Text). Abschalten: PH_IMAGE_CARDS=0."""
    # Never retain old bookmaker buttons in any new public card payload.
    payload.pop("bet_markup", None)
    # Strict mode requires an image even when classification or rendering fails.
    payload["premium_required"] = os.getenv("PH_OWNER_APPROVED_ALL_SPORTS","0") == "1"
    try:
        import prop_hunter_image_cards as cards
        if not picks:return None
        all_picks=list(picks)
        if payload.get("kind")=="single":
            pool=[p for p in all_picks if getattr(p,"type",None)=="single"];idx=(payload.get("single_indices") or [None])[0]
        else:
            pool=[p for p in all_picks if getattr(p,"type",None) in ("kombi2","kombi3","big","super","lottery","betbuilder","ladder")];idx=(payload.get("combo_indices") or [None])[0]
        if idx is None or idx>=len(pool):return None
        pick=pool[idx]
        # Do not render an attractive but false NBA tipoff time. Production
        # publication gate performs the same check before any Telegram call.
        feats=getattr(pick,"features",{}) or {}
        if isinstance(feats,dict) and feats.get("verified_fixture_kickoff_conflict") is True:
            log.error("NBA_CARD_OFFICIAL_KICKOFF_CONFLICT: %s",getattr(pick,"game",""))
            return None
        details=list(getattr(pick,"leg_details",None) or [])
        # Builder/Ladder legs can be dicts, Pydantic objects or typed
        # SimpleNamespace models. The source classifier must never abort
        # a genuine premium photo simply because .get() does not exist.
        first=details[0] if details else None
        leg_sport=(first.get("sport") if isinstance(first,dict)
                   else getattr(first,"sport",None)) if first is not None else None
        hint=(getattr(pick,"source_sport",None) or getattr(pick,"sport",None)
              or leg_sport)
        league=cards.league_of(hint)
        from prop_hunter_combo_prices import calculated_combo_quote
        from prop_hunter_image_publication_gate import sport_card_enabled, formula_card_enabled
        enabled = sport_card_enabled(league)
        is_nba = bool(league and league[1] == "nba")
        payload["premium_required"] = bool(payload["premium_required"] or enabled
                                           or (is_nba and os.getenv("PH_NBA_OWNER_ORIGINALS") == "1"))
        formula_quote = calculated_combo_quote(pick)
        if formula_quote is not None:
            from prop_hunter_combo_prices import current_formula_quote
            payload["premium_required"] = True
            if not formula_card_enabled(league) or current_formula_quote(pick,datetime.now(timezone.utc)) != formula_quote:
                return None  # No caption-only fallback, even if eligibility changed.
        payload["image_pick"]=cards.snapshot(pick)
        if not cards.ON:
            return None
        # Same authentic bytes used by the prepublication quality gate:
        # avoids a second ESPN portrait/crest lookup and transient mismatch.
        png=(getattr(pick,"_verified_owner_png",None)
             if payload.get("premium_required") else None)
        if png:
            # Revalidate even an approved preflight bitmap against the CURRENT
            # pick. A subsequently changed bookmaker ticket, player, price or
            # approval mode must not reuse an old owner-original PNG.
            from prop_hunter_image_publication_gate import owner_image_signature
            signature=owner_image_signature(pick)
            if signature!=getattr(pick,"_verified_owner_signature",None):
                for attr in ("_verified_owner_png","_verified_owner_signature"):
                    try:
                        delattr(pick,attr)
                    except (AttributeError,TypeError):
                        pass
                log.error("OWNER_PNG_TICKET_CHANGED: refusing stale image before Telegram")
                return None
        if not png:
            png=cards.build_for_pick(pick)
        if png and is_nba and payload.get("premium_required") and (
                os.getenv("PH_BLOCK_OVERPAINTED_MASTERS", "0") == "1"
                and os.getenv("PH_ALLOW_VERIFIED_LAYERED_OWNER", "0") == "1"
                and os.getenv("PH_OWNER_PIXEL_QA", "0") == "1"):
            # Persist the proven compositor provenance with the actual
            # message ID. Only these NEW owner-layered photos may later
            # receive an in-photo settlement. Old overpainted Telegram
            # screenshots are never promoted by date or design_version.
            from prop_hunter_owner_pixel_qa import owner_pixel_provenance
            approved, reason = owner_pixel_provenance(pick, png)
            if not approved:
                log.error("OWNER_IMAGE_PUBLISH_BLOCKED: %s", reason)
                return None
            payload["image_pick"]["_owner_layered_original_v1"] = True
            # Preserve which REAL user-original card was rendered. Settlement
            # must never repaint an older 691px Single with the new 512px
            # source just because today's production feature flag changed.
            if (str(getattr(pick,"type","")).lower()=="single"
                    and os.getenv("PH_NBA_USER_SINGLE_20261122","0")=="1"):
                payload["image_pick"]["_owner_single_master_20261122"] = True
                from prop_hunter_nba_owner_bridge import centered_single_enabled
                payload["image_pick"]["_owner_single_centered_20261125"] = centered_single_enabled(pick)
        if png and enabled and os.getenv("PH_MASTER_CARDS", "1") != "0":
            # Only stamp the snapshot that actually travels with the photo.
            # The strict PNG check excludes unverified or legacy artwork.
            from prop_hunter_master_cards import is_master_card
            proof = is_master_card(png)
            if proof and proof[0] is True:
                payload["image_pick"]["_verified_nfl_nhl_master_photo_v1"] = True
        if png: payload["media_type"]="photo"
        return png
    except Exception as exc:
        log.error("OWNER_PHOTO_PAYLOAD_PREFLIGHT_FAILED: %s", type(exc).__name__)
        return None

def send_telegram(text,dry_run=False,picks=None):
    """Send one Telegram PRO TIP window per single/ladder/builder/cross/lottery."""
    global _LAST_TELEGRAM_CARDS
    payloads=_telegram_payloads(text,picks)
    # Every qualified PRO TIP gets its own Telegram window. Do not silently
    # suppress valid tips with an arbitrary payload cap; transport throttling
    # belongs in the sender/backoff layer instead.
    _LAST_TELEGRAM_CARDS=[]
    if dry_run:
        from pathlib import Path
        preview_dir=Path("output/card_previews");preview_dir.mkdir(parents=True,exist_ok=True)
        rendered=0
        for index,payload in enumerate(payloads):
            png=_payload_card_image(payload,picks)
            if png:
                (preview_dir/f"card-{index+1:03}.png").write_bytes(png);rendered+=1
        log.info("Image card dry run: rendered=%d/%d",rendered,len(payloads))
        log.info("DRY-RUN Telegram: %d messages (%s)",len(payloads),", ".join(x.get("kind","?") for x in payloads))
        return 0
    if not TG_TOKEN or not TG_CHAT:
        log.warning("Telegram not configured")
        return None
    # All NBA photo cards are validated BEFORE any Telegram publication.
    # Never post text instead of the exact owner-approved artwork; this also
    # avoids a partially delivered batch when later NBA photos are missing.
    image_cache={}
    if (os.getenv("PH_NBA_OWNER_ORIGINALS","0")=="1" or
            os.getenv("PH_OWNER_APPROVED_ALL_SPORTS","0")=="1" or
            os.getenv("PH_NFL_PREMIUM_CARDS","0")=="1" or
            os.getenv("PH_NHL_PREMIUM_CARDS","0")=="1"):
        for payload in payloads:
            png=_payload_card_image(payload,picks)
            image_cache[id(payload)]=png
            if payload.get("premium_required") and not png:
                log.error("NBA_OWNER_ORIGINAL_BLOCKED kind=%s; no text/photo sent",
                          payload.get("kind"))
                return None
    sent=[]
    max_retries=max(1,min(5,int(os.getenv("PH_TELEGRAM_429_RETRIES","3"))))
    send_delay=max(0.0,min(5.0,float(os.getenv("PH_TELEGRAM_SEND_DELAY","3.2"))))
    log.info("Telegram delivery: payloads=%d delay=%.1fs 429_retries=%d",len(payloads),send_delay,max_retries)
    for payload_idx,payload in enumerate(payloads):
        body=str(payload.get("text") or "")
        if len(body)>4096:
            log.error("Telegram payload too long kind=%s chars=%d",payload.get("kind"),len(body))
            _LAST_TELEGRAM_CARDS=sent
            return None
        delivered=False
        for attempt in range(max_retries+1):
            try:
                r=None
                png=(image_cache[id(payload)] if id(payload) in image_cache
                     else _payload_card_image(payload,picks))
                if payload.get("premium_required") and not png:
                    log.error("NBA_OWNER_ORIGINAL_BLOCKED kind=%s during retry",
                              payload.get("kind"))
                    _LAST_TELEGRAM_CARDS=sent
                    return None
                if png:
                    # Bildkarte: nur "@prophunter" als Caption (Owner-Regel); message_id bleibt fuer Settlement gespeichert.
                    r=requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendPhoto",
                        data={"chat_id":TG_CHAT,"caption":"@prophunter"},files={"photo":("card.png",png,"image/png")},timeout=max(TIMEOUT,30))
                    if r.status_code not in (200,429):
                        if payload.get("premium_required"):
                            log.error("NBA_OWNER_ORIGINAL_TRANSPORT_FAIL http=%d kind=%s; NEVER send text fallback",
                                      r.status_code,payload.get("kind"))
                            _LAST_TELEGRAM_CARDS=sent
                            return None
                        log.warning("sendPhoto %d kind=%s -> Text-Fallback: %s",r.status_code,payload.get("kind"),r.text[:120]);r=None;payload.pop("media_type",None)
                if r is None:
                    r=requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                        json={"chat_id":TG_CHAT,"text":body,"disable_web_page_preview":True},timeout=TIMEOUT)
                if r.status_code==429:
                    retry_after=1
                    try:
                        retry_after=int(((r.json().get("parameters") or {}).get("retry_after")) or 1)
                    except Exception:
                        pass
                    if attempt>=max_retries:
                        log.error("Telegram 429 exhausted kind=%s retry_after=%ss",payload.get("kind"),retry_after)
                        break
                    wait_s=max(1,min(90,retry_after+1))
                    log.warning("Telegram 429 kind=%s attempt=%d/%d; retrying after %ss",
                                payload.get("kind"),attempt+1,max_retries,wait_s)
                    time.sleep(wait_s)
                    continue
                if r.status_code!=200:
                    log.error("Telegram %d kind=%s: %s",r.status_code,payload.get("kind"),r.text[:160])
                    break
                data=r.json() if r.content else {}
                mid=((data.get("result") or {}).get("message_id"))
                if data.get("ok") is not True or type(mid) is not int or mid<=0:
                    log.error("Telegram returned invalid positive message receipt kind=%s",payload.get("kind"))
                    break
                item=dict(payload);item["message_id"]=mid;sent.append(item)
                delivered=True
                break
            except Exception as e:
                log.error("Telegram kind=%s attempt=%d: %s",payload.get("kind"),attempt+1,e)
                if attempt>=max_retries:
                    break
                time.sleep(min(3,attempt+1))
        if not delivered:
            _LAST_TELEGRAM_CARDS=sent
            return None
        if send_delay and payload_idx < len(payloads)-1:
            time.sleep(send_delay)
    _LAST_TELEGRAM_CARDS=sent
    first=sent[0]["message_id"] if sent else None
    log.info("Telegram OK message_id=%s messages=%d ids=%s",first,len(sent),[x["message_id"] for x in sent])
    return first



def persist_confirmed_telegram_cards(picks, delivered):
    """Persist only proven Telegram sends if a later card in the batch fails.

    Transport failure may happen after multiple successful sendPhoto calls.
    Each confirmed message ID and its precise original pick must survive, while
    unsent picks must NOT be inserted or marked posted.
    """
    if not delivered:
        return 0
    singles=[p for p in picks if p.type=="single"]
    combos=[p for p in picks if p.type in ("kombi2","kombi3","big","super",
                                           "lottery","betbuilder","ladder")]
    selected=[]
    manifest=[]
    seen=set()
    single_count=0
    combo_count=0
    for delivery in delivered:
        si=delivery.get("single_indices") or []
        ci=delivery.get("combo_indices") or []
        if len(si)+len(ci)!=1:
            raise RuntimeError("Partial Telegram delivery has ambiguous pick identity")
        d=dict(delivery)
        if si:
            index=int(si[0])
            if index<0 or index>=len(singles) or ("s",index) in seen:
                raise RuntimeError("Invalid partial Telegram single index")
            seen.add(("s",index))
            selected.append(singles[index])
            d["single_indices"]=[single_count]
            d["combo_indices"]=[]
            single_count+=1
        else:
            index=int(ci[0])
            if index<0 or index>=len(combos) or ("c",index) in seen:
                raise RuntimeError("Invalid partial Telegram combo index")
            seen.add(("c",index))
            selected.append(combos[index])
            d["single_indices"]=[]
            d["combo_indices"]=[combo_count]
            combo_count+=1
        manifest.append(d)
    persist(selected,telegram_cards=manifest)
    log.warning("Saved %d confirmed Telegram cards despite later transport failure",
                len(manifest))
    return len(manifest)

# ─────────────────────────────────────────────
# GATHER (main data pipeline)
# ─────────────────────────────────────────────

# ─────────────────────────────────────────────
# ODDSPAPI — dynamic American-sports player props
# ─────────────────────────────────────────────
def fetch_oddspapi_props(sport_key: str) -> list:
    """Real OddsPapi player props with dynamic sport/market discovery.

    The dedicated module is intentionally isolated so failures never stop the card.
    """
    if not ODDSPAPI_KEY:
        return []
    try:
        from prop_hunter_oddspapi import fetch_oddspapi_props as _fetch
        rows = _fetch(sport_key, lookahead_hours=max(LOOKAHEAD_H, 18), max_events=MAX_EVENTS)
        log.info("OddsPapi: %d observed player-prop quotes (%s)", len(rows), sport_key)
        return rows
    except Exception as exc:
        log.warning("OddsPapi: %s", exc)
        return []


def fetch_sportsgameodds_props(sport_key: str) -> list:
    """Fast optional SportsGameOdds source (one league request, key-gated)."""
    if not SPORTSGAMEODDS_KEY:
        return []
    try:
        from prop_hunter_sgo import fetch_sgo_props as _fetch
        rows = _fetch(sport_key, max_events=min(MAX_EVENTS, 5))
        log.info("SportsGameOdds: %d observed player-prop quotes (%s)", len(rows), sport_key)
        return rows
    except Exception as exc:
        log.warning("SportsGameOdds: %s", exc)
        return []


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
            out.append(Prop(
                player=player, market=market, odds=round(dec,2), point=line,
                sport=sport_label,
                game=f"{raw.get('away_team','')} @ {raw.get('home_team','')}",
                direction=str(raw.get("direction") or "over").lower(),
                features={
                    "odds_observed": True, "price_type": "sportsbook_observed",
                    "source": source_name, "bookmaker": raw.get("bookmaker"),
                },
                emoji=emoji,
            ))
        except Exception:
            continue
    return out



# ─────────────────────────────────────────────
# BALLDONTLIE LIVE SPORTSBOOK PLAYER PROPS
# ─────────────────────────────────────────────
def _american_to_decimal(value):
    try:
        a=float(value)
        if a==0: return 0.0
        return round(1.0 + (a/100.0 if a>0 else 100.0/abs(a)), 4)
    except Exception:
        return 0.0

def fetch_bdl_live_props(sport_key: str) -> list:
    """Live sportsbook player props from BALLDONTLIE.

    This is a real-price fallback for periods when The Odds API quota is exhausted.
    Calls are bounded so the normal card run remains minute-safe.
    """
    if not BALLDONTLIE_KEY:
        return []
    spec={
        'basketball_nba': ('NBA','🏀','https://api.balldontlie.io/v1/games','https://api.balldontlie.io/v2/odds/player_props','https://api.balldontlie.io/v1/players'),
        'baseball_mlb': ('MLB','⚾','https://api.balldontlie.io/mlb/v1/games','https://api.balldontlie.io/mlb/v1/odds/player_props','https://api.balldontlie.io/mlb/v1/players'),
        'americanfootball_nfl': ('NFL','🏈','https://api.balldontlie.io/nfl/v1/games','https://api.balldontlie.io/nfl/v1/odds/player_props','https://api.balldontlie.io/nfl/v1/players'),
        'americanfootball_ncaaf': ('NCAAF','🏈','https://api.balldontlie.io/ncaaf/v1/games','https://api.balldontlie.io/ncaaf/v1/odds/player_props','https://api.balldontlie.io/ncaaf/v1/players'),
    }.get(sport_key)
    if not spec:
        return []
    label,emoji,games_url,props_url,players_url=spec
    timeout=max(3,min(8,int(os.getenv('PH_BDL_TIMEOUT','5'))))
    max_games=max(1,min(8,int(os.getenv('PH_BDL_MAX_GAMES','4'))))
    headers={'Authorization':BALLDONTLIE_KEY}
    today=datetime.now(timezone.utc).date()
    params=[('dates[]',today.isoformat()),('dates[]',(today+timedelta(days=1)).isoformat()),('per_page',25)]
    try:
        rg=requests.get(games_url,headers=headers,params=params,timeout=timeout)
        if rg.status_code in (401,402,403,429):
            log.warning('BDL %s games unavailable HTTP %s',label,rg.status_code)
            return []
        if rg.status_code!=200:
            log.warning('BDL %s games HTTP %s',label,rg.status_code); return []
        games=list((rg.json() or {}).get('data') or [])[:max_games]
    except Exception as e:
        log.warning('BDL %s games: %s',label,e); return []
    if not games:
        return []
    raw=[]; game_map={}
    for g in games:
        gid=g.get('id')
        if gid is None: continue
        home=(g.get('home_team') or {}).get('full_name') or (g.get('home_team') or {}).get('name') or ''
        away=(g.get('visitor_team') or g.get('away_team') or {}).get('full_name') or (g.get('visitor_team') or g.get('away_team') or {}).get('name') or ''
        game_map[str(gid)]=(home,away,g.get('date') or g.get('datetime'))
        try:
            rp=requests.get(props_url,headers=headers,params={'game_id':gid},timeout=timeout)
            if rp.status_code in (401,402,403):
                log.warning('BDL %s player props require a plan with props access (HTTP %s)',label,rp.status_code)
                return []
            if rp.status_code==429:
                log.warning('BDL %s player props rate limited',label); break
            if rp.status_code!=200: continue
            raw.extend((rp.json() or {}).get('data') or [])
        except Exception as e:
            log.warning('BDL %s props game=%s: %s',label,gid,e)
    if not raw:
        return []
    ids=sorted({str(x.get('player_id')) for x in raw if x.get('player_id') is not None})
    names={}
    for start in range(0,len(ids),100):
        batch=ids[start:start+100]
        try:
            pp=[('player_ids[]',x) for x in batch]+[('per_page',100)]
            rr=requests.get(players_url,headers=headers,params=pp,timeout=timeout)
            if rr.status_code!=200: continue
            for pl in (rr.json() or {}).get('data') or []:
                pid=str(pl.get('id'))
                name=pl.get('full_name') or pl.get('display_name') or ('%s %s'% (pl.get('first_name',''),pl.get('last_name',''))).strip()
                if pid and name: names[pid]=name
        except Exception:
            continue
    out=[]
    for x in raw:
        pid=str(x.get('player_id') or '')
        player=names.get(pid)
        if not player: continue
        market=str(x.get('prop_type') or '').strip()
        try: line=float(x.get('line_value'))
        except Exception: continue
        vendor=str(x.get('vendor') or 'balldontlie').lower()
        m=x.get('market') or {}
        gid=str(x.get('game_id') or '')
        home,away,ct=game_map.get(gid,('','',''))
        base=dict(player=player,market=market,point=line,sport=label,emoji=emoji,game=f'{away} @ {home}'.strip(' @'),home=home or None,away=away or None,features={'odds_observed':True,'price_type':'sportsbook_observed','source':'balldontlie','bookmaker':vendor,'bdl_game_id':gid})
        if m.get('type')=='over_under':
            for direction,key in [('over','over_odds'),('under','under_odds')]:
                dec=_american_to_decimal(m.get(key))
                if dec>1.01:
                    try: out.append(Prop(**base,odds=dec,direction=direction))
                    except Exception: pass
        else:
            dec=_american_to_decimal(m.get('odds'))
            if dec>1.01:
                try: out.append(Prop(**base,odds=dec,direction='yes'))
                except Exception: pass
    log.info('BDL live props: %d (%s, %d games)',len(out),label,len(games))
    return out

def enrich_commence(props):
    """Setzt commence_time aus dem ESPN-Spielplan, wo die Quelle keine liefert."""
    try:
        from prop_hunter_matchup import game_start, game_venue, official_fixture_start
        from prop_hunter_fixture_time_guard import mark_official_conflict
    except Exception:
        return props
    n = 0
    for p in props:
        try:
            sp_, gm_ = str(getattr(p, "sport", "")), getattr(p, "game", "") or ""
            claim = getattr(p, "commence_time", None) or (
                (getattr(p, "features", None) or {}).get("commence_time"))
            # An exact, independent TWO-TEAM ESPN fixture schedule outranks an
            # odds-feed timestamp. Never alter the source value to hide a
            # conflict: flag and let preflight block the mismatched tip.
            if sp_.upper() == "NBA" and claim:
                official = official_fixture_start("NBA", gm_, claim)
                if official and mark_official_conflict(p, official) == "conflict":
                    log.warning("NBA_OFFICIAL_KICKOFF_MISMATCH: game=%s source=%s official=%s",
                                gm_, str(claim), str(official))
                    continue
            if not getattr(p, "commence_time", None):
                st = game_start(sp_, gm_)
                if st:
                    p.commence_time = datetime.fromisoformat(st.replace("Z", "+00:00"))
                    n += 1
            if isinstance(getattr(p, "features", None), dict) and not p.features.get("venue"):
                v = game_venue(sp_, gm_)
                if v:
                    p.features["venue"] = v
        except Exception:
            continue
    log.info("commence_time filled from schedule: %d/%d", n, len(props))
    return props


def _late_enrich(props):
    """Injury + JK-style Matchup auch auf den Fallback-Pfaden (Snapshots/PP/UD...)."""
    try:
        props = enrich_injuries(props)
        props = enrich_matchup(props)
        props = enrich_commence(props)
    except Exception as _e:
        log.warning("late injury/matchup enrichment: %s", str(_e)[:80])
    return props


def gather(sport_filter=None):
    all_props=[]; active=[]; earliest=None
    cache=load_cache(); new_cache={}
    # If all keys dead upfront, try stale cache
    if _all_keys_dead() and not cache:
        log.warning("All keys dead — trying stale cache")
        cache=load_cache(force_stale=True)

    def _try_oddspapi():
        """OddsPapi als Fallback wenn Odds API Keys exhausted."""
        if not ODDSPAPI_KEY: return False
        log.info("OddsPapi source aktiviert — dynamische Player-Prop Discovery")
        active_oddspapi_keys = [
            "baseball_mlb", "basketball_nba", "basketball_wnba",
            "americanfootball_nfl", "icehockey_nhl",
        ]
        sports_to_try = [k for k in active_oddspapi_keys if k in SPORTS] if not sport_filter else \
            [k for k in active_oddspapi_keys if k in SPORTS and SPORTS[k].name.lower()==sport_filter.lower()]
        found = False
        for sk in sports_to_try:
            op_props = fetch_oddspapi_props(sk)
            if not op_props: continue
            found = True
            active.append(f"(OP){sk.split('_')[-1].upper()}({len(op_props)})")
            for raw in op_props:
                try:
                    # OddsPapi rows already carry the canonical league label
                    # (MLB/NBA/WNBA/NFL/NHL). Older code incorrectly tried to
                    # map that label as if it were an internal sport key.
                    sport_label = str(raw.get("sport") or raw.get("league") or "").upper()
                    if sport_label not in {"MLB","NBA","WNBA","NFL","NHL"}:
                        sport_label = {
                            "baseball_mlb":"MLB","basketball_nba":"NBA",
                            "basketball_wnba":"WNBA","americanfootball_nfl":"NFL",
                            "icehockey_nhl":"NHL"
                        }.get(sk, "?")
                    dec = raw.get("decimal_odds") or raw.get("odds_decimal") or 0
                    if not dec or dec<=1: continue
                    feats = {"odds_observed": True, "price_type": "sportsbook_observed",
                             "source": "oddspapi", "bookmaker": raw.get("bookmaker")}
                    commence = None
                    # OddsPapi attaches changedAt to this individual player/outcome
                    # price. Never substitute fixture or ingestion timestamps.
                    if (raw.get("source") == "oddspapi"
                            and raw.get("source_payload_observed") is True
                            and raw.get("active") is True
                            and raw.get("cache_fallback") is not True
                            and raw.get("source_event_id")
                            and str(raw.get("odds_payload_fixture_id") or "") == str(raw["source_event_id"])
                            and raw.get("player_id") and raw.get("market_id") and raw.get("outcome_id")
                            and raw.get("direction") in {"over", "under"}
                            and raw.get("line") is not None):
                        from prop_hunter_combo_prices import _formula_datetime
                        receipt = _formula_datetime(raw.get("changed_at"))
                        kickoff = _formula_datetime(raw.get("commence_time"))
                        payload_kickoff = _formula_datetime(raw.get("odds_payload_start_time"))
                        if receipt and kickoff and kickoff == payload_kickoff and receipt < kickoff:
                            commence = kickoff
                            feats.update(quote_observed_at=receipt.isoformat(),
                                         source_event_id=str(raw["source_event_id"]))
                    p = Prop(
                        player=raw.get("player_name",""),
                        market=raw.get("market") or raw.get("market_key", ""),
                        odds=round(dec,2),
                        point=raw.get("line"),
                        sport=sport_label,
                        game=f"{raw.get('away_team','')} @ {raw.get('home_team','')}",
                        direction=(raw.get("direction") or ("over" if "over" in (raw.get("selection","")).lower() or "+" in (raw.get("selection","")).lower() else "under" if "under" in (raw.get("selection","")).lower() else "yes")), 
                        commence_time=commence,
                        features=feats,
                        emoji=SPORTS.get(sk,SPORTS["baseball_mlb"]).emoji,
                    )
                    all_props.append(p)
                except Exception: continue
        return found
    mlb_b={}; mlb_lu={}; nfl_inj={}
    _odds_stopped=False   # a malformed Odds API response stopped >=1 sport (never set on genuine empties)
    sports=SPORTS
    if sport_filter:
        sports={k:v for k,v in SPORTS.items() if v.name.lower()==sport_filter.lower()}
    for sk,cfg in sports.items():
        cov={}; _sink={}
        try: _tok=_EVENT_OBS_SINK.set(_sink)
        except Exception: _tok=None
        try:
            events=fetch_events(sk)
        finally:
            try:
                if _tok is not None: _EVENT_OBS_SINK.reset(_tok)
            except Exception: pass
        try:
            cov["events_outcome"]=_sink.get("events_outcome","unknown")
            cov["events_listed"]=len(events) if isinstance(events,(list,tuple)) else ("malformed" if events else 0)
        except Exception:
            pass
        if not events:
            try: log.info(odds_api_coverage_line(sk,cov))
            except Exception: pass
            # Wenn Odds API keine Events → ProCruncher als direkte Quelle nutzen
            sport_label = {"baseball_mlb":"MLB","basketball_nba":"NBA",
                          "basketball_wnba":"WNBA","icehockey_nhl":"NHL",
                          "americanfootball_nfl":"NFL","basketball_ncaab":"NCAAB",
                          "americanfootball_ncaaf":"NCAAF"}.get(sk)
            if sport_label and PLAYWRIGHT:
                pc_props = fetch_propcruncher_as_props(sport_label)
                if pc_props:
                    log.info("ProCruncher direkt: %d props (%s, Odds API 0 events)", len(pc_props), sport_label)
                    active.append(f"{cfg.emoji}{cfg.name}(PC:{len(pc_props)})")
                    for raw in pc_props:
                        try:
                            p = Prop(
                                player=raw["player"], market=raw["market"],
                                odds=raw["odds"], point=raw["line"],
                                sport=raw["sport"], game=raw.get("game",""),
                                direction=raw["direction"],
                                features={"pc_grade": raw["grade"], "odds_observed": False, "price_type": "synthetic", "source": "propcruncher"},
                                emoji=raw["emoji"],
                                enrichment=f"PC:{raw['grade']}",
                            )
                            all_props.append(p)
                        except Exception: continue
            continue
        # Malformed events response (not a list, or an unusable entry among the ones that would be
        # scanned): fail closed for the Odds API portion of THIS sport. Not treated as empty, so none
        # of the "0 events" fallbacks above run; no fetch_props call, no cache write, no prefetch.
        _scan_events = list(events[:MAX_EVENTS]) if isinstance(events,(list,tuple)) else None
        if _scan_events is None or not all(odds_api_event_entry_ok(_e) for _e in _scan_events):
            log.warning("Odds API events response malformed for %s: Odds API portion of this sport skipped", sk)
            _odds_stopped=True
            try:
                cov["sport_stopped"]="malformed_events"
                log.info(odds_api_coverage_line(sk,cov))
            except Exception: pass
            continue
        active.append(f"{cfg.emoji}{cfg.name}({len(events)})")
        if sk=="baseball_mlb":
            if not mlb_b: mlb_b=fetch_mlb_batters()
            if not mlb_lu and not _MLB_PREGAME_SCHEDULE_ATTEMPTED: mlb_lu=fetch_mlb_lineups()
        if sk=="americanfootball_nfl" and not nfl_inj:
            nfl_inj=fetch_nfl_injuries()
        mkeys=[m.key for m in cfg.markets]
        for ev in _scan_events:
            home=ev.get("home_team",""); away=ev.get("away_team",""); ct=ev.get("commence_time")
            _earliest_before=earliest
            if ct and (earliest is None or ct<earliest): earliest=ct
            ck=f"{sk}_{ev['id']}"
            from prop_hunter_combo_prices import verified_cached_oddsapi_payload
            cached=verified_cached_oddsapi_payload(cache.get(ck),ev["id"],home,away,ct,datetime.now(timezone.utc))
            _src="cached" if cached else "fetched"
            try: _dead_before=len(_dead_keys)
            except Exception: _dead_before=None
            data=cached or fetch_props(sk,ev["id"],mkeys)
            _extracted=0; _kept=0
            try:   # diagnostics only: never affects data, requests or selection
                _k=f"{_src}_{classify_odds_api_payload(data,mkeys)}"
                cov[_k]=cov.get(_k,0)+1
                cov["events_scanned"]=cov.get("events_scanned",0)+1
                if _src=="fetched" and _dead_before is not None and len(_dead_keys)>_dead_before:
                    cov["events_with_key_died_during_fetch"]=cov.get("events_with_key_died_during_fetch",0)+1
            except Exception: pass
            if not data: continue
            # Shape gate: run the two pure parsers for ALL markets before any state changes. If the
            # payload is malformed nothing from this event is appended, cached or counted; the Odds
            # API portion of this sport stops here (no further fetch_props for it, no retry).
            try:
                if not isinstance(data, dict): raise TypeError("payload is not an object")
                total=extract_total(data)
                _rows_by_market=[extract_props_from_data(data,m.key,m.label,m.min_point,m.min_odds,
                                                  cfg.name,cfg.emoji,home,away,ct) for m in cfg.markets]
            except (AttributeError,TypeError,ValueError,KeyError) as _shape_err:
                earliest=_earliest_before
                _odds_stopped=True
                log.warning("Odds API payload malformed for %s (%s): Odds API portion of this sport stopped; "
                            "this event contributes nothing", sk, type(_shape_err).__name__)
                try:
                    cov["sport_stopped"]="malformed_payload"
                    cov["events_dropped_malformed"]=cov.get("events_dropped_malformed",0)+1
                except Exception: pass
                break
            if cached is None and data.get("_ph_cache_fallback") is not True:
                new_cache[ck]=data
            for m,_extracted_rows in zip(cfg.markets,_rows_by_market):
                for p in _extracted_rows:
                    _extracted+=1
                    p.game_total=total; extras=[]
                    # MLB enrichment
                    if cfg.name=="MLB":
                        ok,team,_=mlb_in_lineup(p.player,home,away,mlb_lu)
                        if not ok and mlb_lu: continue
                        if team: p.team=team
                        bat=_fuzzy(p.player,mlb_b)
                        if bat:
                            for k,lbl in [("barrel","Barrel"),("hardhit","HardHit"),("xwoba","xwOBA")]:
                                if bat.get(k): extras.append(f"{lbl}{bat[k]}")
                    # NFL enrichment
                    if cfg.name=="NFL":
                        status=nfl_inj.get(p.player.lower())
                        if status and status.lower() in ("out","injured reserve","ir"): continue
                        if status: extras.append(f"⚠️{status}")
                        ns=fetch_nfl_stats(p.player)
                        if ns: extras+=[f"{k}:{v}" for k,v in list(ns.items())[:4]]
                    if total: extras.append(f"O/U{total}")
                    # Player ML: historische Hit-Rate einrechnen
                    try:
                        import re as _re2
                        _line_m = _re2.search(r"(\d+\.?\d*)", p.market or "")
                        if _line_m:
                            _ml = player_ml_probability(
                                p.player, p.sport or m.sport, p.market or "", 
                                float(_line_m.group(1)),
                                direction=p.direction or "over"
                            )
                            if _ml is not None:
                                extras.append(f"ML:{round(_ml*100,0):.0f}%")
                                if p.probability:
                                    p.probability = int(0.4*_ml*100 + 0.6*p.probability)
                    except Exception:
                        pass
                    if extras: p.enrichment=" | ".join(extras)
                    p.event_id=ev["id"]; p.sport_key=sk
                    all_props.append(p); _kept+=1
            try:
                cov["extracted"]=cov.get("extracted",0)+_extracted
                cov["kept_after_enrichment_filters"]=cov.get("kept_after_enrichment_filters",0)+_kept
            except Exception: pass
        try: log.info(odds_api_coverage_line(sk,cov))
        except Exception: pass
    # OddsPapi: always query as a real observed-odds source (quota-capped/cached).
    # It must not wait until every The Odds API key is dead; otherwise we never
    # compare its Pinnacle/Bet365/etc. player-prop prices on normal runs.
    if ODDSPAPI_KEY:
        _try_oddspapi()

    # SportsGameOdds: optional, one bounded request per active league. It is additive
    # only when the key exists and never triggers browser/proxy fallbacks.
    if SPORTSGAMEODDS_KEY and str(os.getenv("PH_SGO_DIRECT", "0")).lower() in {"1","true","yes","on"}:
        sgo_keys=[k for k in ("baseball_mlb","basketball_nba","basketball_wnba","americanfootball_nfl","icehockey_nhl","basketball_ncaab","americanfootball_ncaaf") if k in sports]
        for sk in sgo_keys:
            sgo_rows=fetch_sportsgameodds_props(sk)
            if not sgo_rows:
                continue
            props=_observed_rows_to_props(sgo_rows, "sportsgameodds", sk)
            if props:
                all_props.extend(props)
                active.append(f"(SGO){SPORTS[sk].name}({len(props)})")

    # BALLDONTLIE: bounded real-price fallback/additive source. The key is already
    # present in the card workflow and this avoids a total blackout when Odds API
    # quotas are exhausted.
    if BALLDONTLIE_KEY:
        for sk in [k for k in ('baseball_mlb','basketball_nba','americanfootball_nfl','americanfootball_ncaaf') if k in sports]:
            bdl_props=fetch_bdl_live_props(sk)
            if bdl_props:
                all_props.extend(bdl_props)
                active.append(f'(BDL){SPORTS[sk].name}({len(bdl_props)})')

    # Verify direct NHL fixture receipts before enrichment and before the
    # same-player/market/book snapshot merge can displace an exact offer.
    if any(p.sport == "NHL" for p in all_props):
        from prop_hunter_image_cards import _get_json
        from prop_hunter_nhl_cards import verified_live_fixtures
        all_props, nhl_unverified = verified_live_fixtures(all_props, _get_json)
        if nhl_unverified:
            log.info("NHL direct fixture gate: excluded %d unverified receipts", nhl_unverified)

    # NBA/WNBA batch enrichment
    nba=[p for p in all_props if p.sport=="NBA"]
    if nba:
        data=enrich_nba_batch([p.player for p in nba])
        for p in nba:
            d=data.get(p.player)
            if not d: continue
            if d.get("team"): p.team=d["team"]
            s=d.get("season")
            if s:
                tags=[f"PTS{s['avg_pts']}","REB{:.0f}".format(s['avg_reb'] or 0),"AST{:.0f}".format(s['avg_ast'] or 0),f"3P%{s.get('fg3_pct',0)}"]
                p.enrichment=(p.enrichment+" | " if p.enrichment else "")+" ".join(tags)
    for p in [p for p in all_props if p.sport=="WNBA"]:
        ws=fetch_wnba_stats(p.player)
        if ws:
            tags=[f"PTS{ws.get('avg_pts')}","REB{:.1f}".format(ws.get('avg_reb') or 0)]
            p.enrichment=(p.enrichment+" | " if p.enrichment else "")+" ".join(t for t in tags if t)
    all_props=enrich_propsmadness(all_props)
    if str(os.getenv("PH_STATZ_ENABLED","0")).lower() in {"1","true","yes","on"}:
        all_props=enrich_statz(all_props)
    all_props=enrich_propcruncher(all_props)
    all_props=enrich_injuries(all_props)
    all_props=enrich_matchup(all_props)
    all_props=enrich_commence(all_props)
    all_props=enrich_fpp_nhl(all_props)
    all_props=enrich_bdl_props(all_props)
    if str(os.getenv("PH_DATASTREAK_ENABLED","0")).lower() in {"1","true","yes","on"}:
        all_props=enrich_datastreak(all_props)
    if str(os.getenv("PH_ODDSPEDIA_ENABLED","0")).lower() in {"1","true","yes","on"}:
        all_props=enrich_oddspedia(all_props)
    if new_cache:
        combined={**cache,**new_cache}; save_cache(combined,earliest)
    # QUELLEN-KETTE: Odds API → OddsPapi → ProCruncher → Supabase Snapshots
    if not all_props and _all_keys_dead() and _odds_stopped:
        # A malformed Odds API response aborted a run that used to crash before reaching this chain. Do not
        # let that failure newly unlock the key-dead fallbacks (OddsPapi/BDL/ProCruncher/PrizePicks/Underdog/
        # snapshots); the card fails closed as an empty card instead.
        log.warning("Key-dead fallback chain suppressed: Odds API malformed response stopped a sport this run")
    if not all_props and _all_keys_dead() and not _odds_stopped:
        _try_oddspapi()
        if all_props:
            all_props=enrich_propsmadness(all_props)
            all_props=enrich_propcruncher(all_props)
            all_props=enrich_gamelogs_fairprob(all_props)
            all_props=_late_enrich(all_props)
            log.info("ACTIVE (OddsPapi): %s | props: %d"," ".join(active),len(all_props))
            return all_props
        # BALLDONTLIE live sportsbook props before browser/synthetic fallbacks.
        if BALLDONTLIE_KEY:
            for sk in [k for k in ('baseball_mlb','basketball_nba','americanfootball_nfl','americanfootball_ncaaf') if k in sports]:
                all_props.extend(fetch_bdl_live_props(sk))
            if all_props:
                all_props=enrich_gamelogs_fairprob(all_props)
                all_props=_late_enrich(all_props)
                log.info("ACTIVE (BALLDONTLIE): props: %d",len(all_props))
                return all_props
        # ProCruncher Fallback wenn alle echten Preisquellen leer sind
        all_props = gather_propcruncher_fallback(sport_filter)
        if all_props:
            if str(os.getenv("PH_STATZ_ENABLED","0")).lower() in {"1","true","yes","on"}:
                all_props=enrich_statz(all_props)
            all_props=enrich_gamelogs_fairprob(all_props)
            all_props=_late_enrich(all_props)
            log.info("ACTIVE (ProCruncher): props: %d",len(all_props))
            return all_props
        # PrizePicks + Underdog (echte Linien, keine Keys)
        ppud = []
        for sl in ("MLB","NBA","WNBA","NHL","NFL"):
            if sport_filter and sport_filter.lower() not in sl.lower(): continue
            ppud.extend(fetch_prizepicks_props(sl))
        ppud.extend(fetch_underdog_props(sport_filter))
        if ppud:
            # Dedupe player+market
            seen=set(); uniq=[]
            for p in ppud:
                k=(p.player.lower(), p.market.lower())
                if k in seen: continue
                seen.add(k); uniq.append(p)
            all_props = uniq
            all_props = enrich_gamelogs_fairprob(all_props)
            all_props=_late_enrich(all_props)
            log.info("ACTIVE (PrizePicks/Underdog): props: %d", len(all_props))
            return all_props
        # Letzter Fallback: Supabase Snapshots (odds-api.io/SGO/OpticOdds Connectoren)
        all_props = fetch_snapshot_props(sport_filter)
        if all_props:
            all_props=enrich_gamelogs_fairprob(all_props)
            all_props=_late_enrich(all_props)
            log.info("ACTIVE (Snapshots): props: %d",len(all_props))
            return all_props
    # Independently confirmed wrong NBA kickoff must not occupy the existing
    # same-player/market/book key and displace a valid stored observation.
    from prop_hunter_fixture_time_guard import without_known_nba_conflicts
    all_props, nba_conflicts = without_known_nba_conflicts(all_props)
    if nba_conflicts:
        log.info("NBA direct fixture conflict gate before snapshot merge: excluded %d", nba_conflicts)
    # ADDITIV: Supabase-Snapshots (DraftKings echte HR-Odds, Underdog, Sleeper) IMMER dazumischen.
    # Nicht nur als Notfall-Fallback — sonst fehlen an Odds-API-Tagen die HR-Props mit echten Quoten.
    try:
        snap = fetch_snapshot_props(sport_filter)
        if snap:
            def _prop_identity(x):
                feats = getattr(x, "features", {}) or {}
                book = str(feats.get("bookmaker") or "").lower().strip()
                pt = getattr(x, "point", None)
                return (
                    (getattr(x, "player", "") or "").lower().strip(),
                    market_base(getattr(x, "market", "") or ""),
                    (getattr(x, "direction", "over") or "over").lower(),
                    round(float(pt), 4) if pt is not None else None,
                    book,
                )
            existing = {_prop_identity(p) for p in all_props}
            added = 0
            for sp in snap:
                k = _prop_identity(sp)
                if k not in existing:
                    all_props.append(sp); existing.add(k); added += 1
            if added:
                log.info("Snapshots additiv beigemischt: +%d props (DK/UD/Sleeper)", added)
    except Exception as e:
        log.warning("snapshot merge: %s", e)

    # No synthetic HR betting rows: HR picks require a real observed sportsbook price.
    # Statistical HR profiles remain enrichment/model inputs only.
    all_props = apply_data_plus_visible(all_props)
    all_props = enrich_gamelogs_fairprob(all_props)
    # Props aus Snapshots/22bet kommen erst nach der ersten Enrichment-Kette dazu.
    try:
        all_props = enrich_injuries(all_props)
        all_props = enrich_matchup(all_props)
        all_props = enrich_commence(all_props)
    except Exception as _e:
        log.warning("late injury/matchup enrichment: %s", str(_e)[:80])
    log.info("ACTIVE: %s | props: %d"," ".join(active),len(all_props))
    return all_props

# ─────────────────────────────────────────────
# ANALYSE
# ─────────────────────────────────────────────
def _same_market(ai_market: str, prop_market: str) -> bool:
    """Robuster Market-Match zwischen AI-Text und originalem Prop."""
    a = (ai_market or "").lower()
    b = (prop_market or "").lower()
    if not a or not b:
        return False
    if a in b or b in a:
        return True
    aliases = {
        "reb+ast": ["rebounds+assists", "rebounds assists", "ra"],
        "pra": ["points rebounds assists", "points+rebounds+assists"],
        "points": ["points"],
        "hits": ["hits"],
        "home run": ["home run", "hr"],
        "3pm": ["3pm", "threes", "3-pointers"],
    }
    text = a + " " + b
    for key, vals in aliases.items():
        if key in text and any(v in text for v in vals):
            return True
    return False


def _find_source_prop(pk: Pick, props: list[Prop]) -> Optional[Prop]:
    """Findet den originalen Prop zur AI-Auswahl, damit Line/Team/Edge sauber übernommen werden."""
    player = (pk.player or "").lower().strip()
    if not player:
        return None
    candidates = [p for p in props if (p.player or "").lower().strip() == player]
    if not candidates and RAPIDFUZZ:
        names = list({(p.player or "").lower().strip() for p in props if p.player})
        res = process.extractOne(player, names, scorer=fuzz.WRatio, score_cutoff=90)
        if res:
            candidates = [p for p in props if (p.player or "").lower().strip() == res[0]]
    # Never let the LLM's matchup select a same-name/similar-name prop from a
    # different event. If the AI supplied a game, restrict source candidates to
    # that exact source matchup before copying line/team/event metadata.
    ai_game = str(getattr(pk, "source_game", None) or getattr(pk, "game", None) or "").lower().strip()
    if ai_game and candidates:
        def _game_tokens(value):
            return {t for t in re.split(r"[^a-z0-9]+", str(value or "").lower()) if len(t) >= 3}
        wanted = _game_tokens(ai_game)
        scoped = [p for p in candidates if len(wanted & _game_tokens(getattr(p, "game", ""))) >= 2]
        # Fail closed. A player/name match from another event must never be used
        # to copy line/team/event metadata into the AI pick.
        if not scoped:
            return None
        candidates = scoped
    if not candidates:
        return None
    market_matches = [p for p in candidates if _same_market(pk.market or "", p.market or "")]
    if market_matches:
        candidates = market_matches
    # Direction is part of quote identity. Never attach an Over model/fair probability
    # to an Under price (or vice versa) merely because the decimal odds are similar.
    wanted_dir = str(getattr(pk, "direction", "") or "").lower().strip()
    if wanted_dir in ("yes","higher"): wanted_dir = "over"
    elif wanted_dir in ("no","lower"): wanted_dir = "under"
    if wanted_dir in ("over","under"):
        directional = [
            p for p in candidates
            if str(getattr(p, "direction", "") or "").lower().strip() == wanted_dir
        ]
        if not directional:
            return None
        candidates = directional
    # Wenn Odds ähnlich sind, diesen bevorzugen
    try:
        close = sorted(candidates, key=lambda p: abs(float(p.odds) - float(pk.odds)))
        return close[0]
    except Exception:
        return candidates[0]


def _market_with_line(market: str, direction: Optional[str], point: Optional[float]) -> str:
    """Einheitlicher Market-Text mit Linie."""
    m = (market or "").strip()
    if point is None:
        return m
    low = m.lower()
    if str(point) in m or f"{point:g}" in m:
        return m
    dir_word = "Under" if (direction or "over").lower() == "under" else "Over"
    # Bei Yes/No-Märkten wie Home Run keine Over-Line anhängen
    if any(x in low for x in ["home run", "anytime td", "double double", "triple double"]):
        return m
    return f"{m} {dir_word} {point:g}".strip()


def analyse(props, *, diagnostics=None):
    if not props: return []
    prompt=build_prompt(props)
    def llm(p): return call_gemini(p) or call_groq(p)
    picks=call_with_retry(prompt,llm)
    log.info("LLM: %d picks",len(picks))
    if diagnostics is not None:
        diagnostics["model_candidates"] = len(picks)
    for pk in picks:
        if pk.type != "single":
            continue
        m = _find_source_prop(pk, props)
        if not m:
            continue
        source_is_nfl_or_nhl = str(m.sport or "").upper() in ("NFL", "NHL")
        binary_source = _basket_binary_special(m)
        if (source_is_nfl_or_nhl or binary_source) and not _same_market(pk.market or "", m.market or ""):
            pk.features = {}
            continue
        # Originaldaten übernehmen: verhindert Basket ohne Linie und falsche Teams.
        pk.emoji = pk.emoji or m.emoji
        pk.team = pk.team or getattr(m, "team", None) or m.home or ""
        # Source quote owns the side. LLM direction must never override bookmaker identity.
        pk.direction = getattr(m, "direction", None) or pk.direction or "over"
        # Linie IMMER von Source Prop nehmen — LLM darf Linie nicht erfinden
        source_point = getattr(m, "point", None)
        pk.point = source_point
        # Market von Source nehmen wenn LLM-Market unrealistische Linie enthält
        import re as _re2
        llm_nums = _re2.findall(r'\d+\.?\d*', pk.market or "")
        if source_point and llm_nums:
            max_llm_num = max(float(n) for n in llm_nums)
            if max_llm_num > source_point * 3:
                # LLM hat viel zu hohe Zahl → Market von Source nehmen
                pk.market = m.market
        pk.source_sport = m.sport
        pk.source_game = m.game
        pk.features = getattr(m, "features", {}) or {}
        if source_is_nfl_or_nhl or binary_source:
            pk.game = m.game
            pk.commence_time = getattr(m, "commence_time", None)
            pk.team = _source_prop_team(m)
            pk.player = m.player
            pk.odds = m.odds
            pk.market = m.market
        pk.market = _market_with_line(pk.market or m.market, pk.direction, pk.point)
        if m.enrichment and pk.analysis:
            # kurz halten, aber Zusatzinfos nicht verlieren
            pk.analysis = f"{pk.analysis} | {m.enrichment[:90]}"
        elif m.enrichment and not pk.analysis:
            pk.analysis = m.enrichment[:120]
        fair=m.features.get("fair_prob") if getattr(m, "features", None) else None
        base_prob = fair if fair else pk.probability
        sport_label = m.sport
        blended_prob = blend_with_ml(pk, base_prob, sport_label)
        if blended_prob:
            # Kalibrierung GEGEN die Modell-Ueberkonfidenz, bevor Edge/EV/Stake
            # darauf aufbauen — sonst sind alle drei aufgeblaeht.
            cal_prob = calibrate_prob(blended_prob)
            pk.probability = round(float(cal_prob), 4)
            pk.edge_pct=round(edge_pct(cal_prob,pk.odds)*100,2)
            pk.ev=round(ev(cal_prob,pk.odds),3)
            pk.stake=stake_for(cal_prob,pk.odds,pk.stake)
        elif pk.probability:
            cal_prob = calibrate_prob(pk.probability)
            pk.probability = round(float(cal_prob), 4)
            pk.edge_pct=round(edge_pct(cal_prob,pk.odds)*100,2)
            pk.stake=stake_for(cal_prob,pk.odds,pk.stake)
        # Flat-Stake fuer Singles: wenn gesetzt, bekommt JEDER Single denselben
        # festen Einsatz (z.B. 1.0u) statt variabler Kelly-Stakes wie 0.22u/0.36u.
        # Gilt nur fuer Singles — Builder/Ladders behalten ihre eigenen Stakes.
        _flat = os.getenv("PH_FLAT_SINGLE_STAKE", "").strip()
        if _flat:
            try:
                pk.stake = float(_flat)
            except ValueError:
                pass
    picks = quality_filter_picks(picks)
    return picks


def _is_basket_pick(p: Pick) -> bool:
    sport = (getattr(p, "source_sport", "") or "").upper()
    return sport in ("NBA", "WNBA") or (p.emoji == "🏀")


def _is_mlb_pick(p: Pick) -> bool:
    sport = (getattr(p, "source_sport", "") or "").upper()
    return sport == "MLB" or (p.emoji == "⚾")


def _is_hr_pick(p: Pick) -> bool:
    return "home run" in (p.market or "").lower() or re.search(r"\bhr\b", (p.market or "").lower()) is not None


def _is_hits_pick(p: Pick) -> bool:
    return "hit" in (p.market or "").lower() and not _is_hr_pick(p)


def _leg_matches_accepted(leg: str, accepted_singles: list[Pick]) -> bool:
    l = (leg or "").lower()
    for p in accepted_singles:
        name = (p.player or "").lower()
        if name and name in l:
            return True
        # Nachname reicht oft bei Kombis
        if name and name.split()[-1] in l:
            return True
    return False


def _lottery_leg_score(p: Pick) -> tuple:
    """Lottery-Auswahl: zuerst Wahrscheinlichkeit, dann Edge, nicht einfach höchste Quote."""
    prob = p.probability if p.probability is not None else implied_prob(p.odds)
    edge = p.edge_pct if p.edge_pct is not None else 0.0
    # Longshots/HR leicht bestrafen: Lottery ja, aber nur wenn Wahrscheinlichkeit stark ist.
    risk_penalty = 0.08 if _is_hr_pick(p) else 0.0
    return (float(prob) - risk_penalty, float(edge), -float(p.odds or 1))


def _unique_probability_legs(singles: list[Pick], max_legs: int = MAX_LOTTERY_LEGS) -> list[Pick]:
    """Nimmt die wahrscheinlichsten akzeptierten Singles, max. ein HR, keine doppelten Spieler."""
    ordered = sorted(singles, key=_lottery_leg_score, reverse=True)
    out=[]; players=set(); hr_count=False
    for p in ordered:
        name=(p.player or "").lower().strip()
        if not name or name in players:
            continue
        if _is_hr_pick(p):
            if hr_count:
                continue
            hr_count=True
        # Wahrscheinlichkeit muss für Lottery trotzdem Sinn machen
        prob = p.probability if p.probability is not None else implied_prob(p.odds)
        if _is_hr_pick(p):
            if prob < MIN_PROB_MLB_HR:
                continue
        elif prob < MIN_PROB_LOTTERY_LEG:
            continue
        out.append(p); players.add(name)
        if len(out) >= max_legs:
            break
    return out


def _make_probability_lottery(singles: list[Pick]) -> list[Pick]:
    """Baut 1 Lottery aus den höchsten Wahrscheinlichkeiten, nicht aus den höchsten Quoten."""
    legs = _unique_probability_legs(singles, MAX_LOTTERY_LEGS)
    if len(legs) < 2:
        return []
    odds=1.0
    leg_txt=[]
    for p in legs:
        odds *= float(p.odds)
        leg_txt.append(f"{p.player} {_market_with_line(p.market or '', p.direction, getattr(p, 'point', None))}")
    # Zu extreme Quoten sind eher Lotto-Müll; cap nur für Anzeige/Stake nicht nötig, aber filtern.
    if odds < 4.0:
        return []
    stake = 0.25 if odds <= 50 else 0.10
    return [Pick(type="big", legs=leg_txt, odds=round(odds, 2), stake=stake, analysis="Probability Lottery: höchste Trefferwahrscheinlichkeiten")]


def _has_observed_price(p) -> bool:
    feats = getattr(p, "features", {}) or {}
    explicit = feats.get("odds_observed")
    if explicit is not None:
        return bool(explicit)
    return str(feats.get("price_type") or "").lower() in {"bookmaker", "observed", "exchange"}

def _basket_binary_special(p):
    sport = str(getattr(p, "source_sport", None) or getattr(p, "sport", "")).upper()
    if sport not in {"NBA", "WNBA"}:
        return None
    label = re.sub(r"[_‐‑–-]+", " ", str(getattr(p, "market", "")).lower())
    match = re.fullmatch(r"\s*(double double|triple double)(?:[\s:]+(yes|no|over\s+0[.,]5|under\s+0[.,]5))?\s*", label)
    return (match.group(1), " ".join((match.group(2) or "").split())) if match else None


def _basket_binary_yes_metrics(p, special):
    """Use verified Yes prices and binary-form thresholds; never grade No with Yes form."""
    import math
    market, suffix = special
    feats = getattr(p, "features", {}) or {}
    direction = str(getattr(p, "direction", "") or "").strip().lower()
    selection = str(feats.get("selection") or getattr(p, "selection", "") or "").strip().lower()
    if (direction not in {"over", "yes"} or suffix.startswith(("no", "under"))
            or selection in {"no", "under"}):
        return None, "ddtd_unverified_side"
    if (feats.get("odds_observed") is not True
            or not str(feats.get("bookmaker") or getattr(p, "bookmaker", "") or "").strip()
            or not str(feats.get("source") or "").strip()):
        return None, "unverified_odds"
    point = getattr(p, "point", None)
    try:
        if point is not None and float(point) != 0.5:
            return None, "ddtd_unverified_line"
        n = int(feats.get("gamelog_n"))
        l15_n = int(feats.get("gamelog_l15_n"))
        rate = float(feats.get("gamelog_dd_rate"))
        odds = float(p.odds)
    except (TypeError, ValueError, OverflowError):
        return None, "ddtd_l15_sample"
    if not (10 <= n == l15_n <= 15 and math.isfinite(rate) and 0 <= rate <= 1):
        return None, "ddtd_l15_sample"
    if not math.isfinite(odds) or odds <= 1:
        return None, "bad_odds"
    triple = market == "triple double"
    prob = max(0.01, min(0.98, rate))
    edge = edge_pct(prob, odds) * 100
    if prob < (0.04 if triple else 0.28):
        return None, "ddtd_prob"
    if edge < (4.0 if triple else 2.0):
        return None, "ddtd_edge"
    return (prob, edge), None


def quality_filter_picks(picks: list[Pick]) -> list[Pick]:
    """Strenger v4 Filter: weniger Picks, keine negativen Edges, Basket nur mit Line."""
    accepted_singles=[]
    rejected=defaultdict(int)
    hr_count=0

    def _sanity_line(p) -> bool:
        """Gibt False zurück wenn Linie unrealistisch ist."""
        feats = getattr(p, "features", {}) or {}
        # Verletzter Spieler (nflverse Out/Doubtful): NIE auf einen Spieler
        # tippen, der nicht spielt. Hart raus.
        if feats.get("player_injured") in ("Out", "Doubtful"):
            return False
        # PropsMadness Hit-Rate Blocker: <25% bei 8+ Samples = Finger weg
        pm = feats.get("pm_hit_rate")
        try:
            if pm is not None and float(pm) < 25:
                return False
        except Exception:
            pass
        pt = getattr(p, "point", None)
        if pt is None: return True
        mkt = (p.market or "").lower()
        direction = (p.direction or "over").lower()
        # Points Under 5 oder Under 3 für NBA/WNBA ist Unsinn
        if _is_basket_pick(p) and direction == "under":
            if "point" in mkt and pt < 8: return False
            if "rebound" in mkt and pt < 2: return False
            if "assist" in mkt and pt < 1.5: return False
        # Points Over 0.5 oder Over 1 für NBA/WNBA ist Unsinn
        if _is_basket_pick(p) and direction == "over":
            if "point" in mkt and pt < 5: return False
            if ("pra" in mkt or "pts+reb" in mkt) and pt < 10: return False
        # Pitcher Strikeouts Over 1 oder Under 1 ist Unsinn
        if "pitcher" in mkt or "strikeout" in mkt:
            if pt < 2: return False
        return True
    # Singles zuerst prüfen und nach Edge/EV sortieren
    singles=[p for p in picks if p.type=="single"]
    singles.sort(key=lambda p: ((p.edge_pct if p.edge_pct is not None else -999), (p.probability or 0)), reverse=True)
    for p in singles:
        edge = p.edge_pct
        prob = p.probability
        special = _basket_binary_special(p)
        if special:
            metrics, why = _basket_binary_yes_metrics(p, special)
            if metrics is None:
                rejected[why] += 1; continue
            prob, edge = metrics
        # Reject invalid prices/probabilities and unsupported extreme longshots.
        try:
            import math
            price = float(p.odds)
            probability = float(prob)
            if not (math.isfinite(price) and price > 1.0 and
                    math.isfinite(probability) and 0.0 < probability <= 1.0):
                rejected["invalid_price_probability"] += 1; continue
            if price >= 10.0:
                feats = getattr(p, "features", {}) or {}
                sample = int(feats.get("gamelog_n") or 0)
                if sample < 10:
                    rejected["longshot_insufficient_form"] += 1; continue
        except (TypeError, ValueError, OverflowError):
            rejected["invalid_price_probability"] += 1; continue
        if not _has_observed_price(p):
            rejected["unverified_odds"] += 1; continue
        if edge is None:
            rejected["no_edge"] += 1; continue
        if edge <= 0:
            rejected["negative_edge"] += 1; continue
        # Datengestuetzter OVER-Quoten-Filter: Over-Singles verlieren strukturell
        # bei mittleren/hohen Quoten. Ueber 430 Over-Picks:
        #   Quote <2.0 : 104-59  (64%)  ±0u   -> behalten
        #   Quote 2.x  :  63-117 (35%)  -9.1u -> der ganze Over-Verlust
        #   Quote 3-5  :  20-49  (29%)  -1.1u
        # Grund: Over braucht ein ueberdurchschnittliches Spiel; Spieler liefern
        # viel haeufiger ein normales/schwaches. Under braucht nur ein normales
        # Spiel. Darum: Over nur bei niedriger Quote zulassen, wo es echt trifft.
        _over_cap = float(os.getenv("PH_OVER_ODDS_CAP", "2.0"))
        if (os.getenv("PH_OVER_ODDS_FILTER", "1").lower() in {"1","true","yes","on"}
                and not special and (p.direction or "over").lower() == "over"
                and float(p.odds) >= _over_cap):
            # Ausnahme: Home-Run-Lotterie (bewusst Longshot) nicht hierdurch kippen.
            if "home run" not in (p.market or "").lower() and "hr" != (p.market or "").lower():
                rejected["over_odds_too_high"] += 1; continue
        if not _sanity_line(p):
            rejected["bad_line"] += 1; continue
        if special:
            p.probability, p.edge_pct, p.ev = round(prob, 4), round(edge, 2), round(ev(prob, price), 3)
        elif _is_basket_pick(p):
            if getattr(p, "point", None) is None and not re.search(r"\d+(?:\.\d+)?", p.market or ""):
                rejected["basket_no_line"] += 1; continue
            if edge < MIN_EDGE_BASKET:
                rejected["basket_edge"] += 1; continue
            if prob is not None and prob < MIN_PROB_BASKET:
                rejected["basket_prob"] += 1; continue
        elif _is_mlb_pick(p):
            if _is_hr_pick(p):
                if edge < MIN_EDGE_HR:
                    rejected["hr_edge"] += 1; continue
                if prob is not None and prob < MIN_PROB_MLB_HR:
                    rejected["hr_prob"] += 1; continue
                if MAX_HR_SINGLES > 0 and hr_count >= MAX_HR_SINGLES:
                    rejected["hr_cap"] += 1; continue
                hr_count += 1
            elif _is_hits_pick(p):
                if edge < MIN_EDGE_SINGLE:
                    rejected["hits_edge"] += 1; continue
                if prob is not None and prob < MIN_PROB_MLB_HITS:
                    rejected["hits_prob"] += 1; continue
            elif edge < MIN_EDGE_SINGLE:
                rejected["mlb_edge"] += 1; continue
            elif prob is not None and prob < MIN_PROB_MLB_OTHER:
                rejected["mlb_prob"] += 1; continue
        else:
            if edge < MIN_EDGE_SINGLE:
                rejected["edge"] += 1; continue
        accepted_singles.append(p)
        if MAX_SINGLES_TOTAL > 0 and len(accepted_singles) >= MAX_SINGLES_TOTAL:
            break

    # AI-generated combos/ladders are intentionally discarded here. The dedicated
    # verified builder runs after final singles selection and requires same-book,
    # observed prices for every leg.
    out = accepted_singles

    # ─── SELF-LEARNING: Markt + Quelle gemeinsam gewichten ───
    # Missing/new sources remain neutral. A source is only blocked after a
    # meaningful settled sample, so discovery cannot kill fresh sources.
    weights = load_learning_weights()
    try:
        from prop_hunter_source_manager import source_weight, source_is_blocked
    except Exception:
        source_weight = lambda source, sport=None, market=None: 1.0
        source_is_blocked = lambda source: False
    learned_out = []
    learn_blocked = source_blocked = 0
    for p in out:
        if p.type == "single":
            feats = getattr(p, "features", {}) or {}
            source = feats.get("source") or feats.get("bookmaker") or getattr(p, "bookmaker", None)
            if source_is_blocked(source):
                source_blocked += 1
                continue
            market_w = learning_multiplier(p) if weights else 1.0
            source_w = source_weight(source, getattr(p, "sport", None), getattr(p, "market", None))
            if market_w <= 0.75:
                learn_blocked += 1
                continue
            combined_w = max(0.65, min(1.35, market_w * source_w))
            # Flat-Stake bleibt fix: das Learning blockt weiter schwache Maerkte
            # (market_w <= 0.75 oben), aendert aber bei festem Single-Einsatz den
            # Betrag nicht mehr — sonst waere 1.0u wieder z.B. 0.87u.
            _flat_single = os.getenv("PH_FLAT_SINGLE_STAKE", "").strip()
            if _flat_single:
                try:
                    p.stake = float(_flat_single)
                except ValueError:
                    p.stake = round(max(MIN_STAKE, min(MAX_STAKE, (p.stake or 0.33) * combined_w)), 2)
            else:
                p.stake = round(max(MIN_STAKE, min(MAX_STAKE, (p.stake or 0.33) * combined_w)), 2)
            try:
                p.features = dict(feats)
                p.features["learning_market_weight"] = round(market_w, 3)
                p.features["learning_source_weight"] = round(source_w, 3)
                p.features["learning_combined_weight"] = round(combined_w, 3)
            except Exception:
                pass
        learned_out.append(p)
    if learn_blocked or source_blocked:
        log.info("Learning: market_blocked=%d source_blocked=%d", learn_blocked, source_blocked)
    out = learned_out

    log.info("quality filter: %d → %d | rejected=%s", len(picks), len(out), dict(rejected))
    return out

# ─────────────────────────────────────────────
# FILTER DEDUP
# ─────────────────────────────────────────────
def _combo_sig(obj):
    """Signatur eines Kombi/Ladder/Builder aus seinen Legs (Spieler+Markt+Linie+Richtung)."""
    get=(lambda k: obj.get(k)) if isinstance(obj,dict) else (lambda k: getattr(obj,k,None))
    legs=get("leg_details") or get("ladder_legs") or []
    parts=[]
    for l in legs:
        if not isinstance(l,dict): continue
        parts.append((str(l.get("player") or l.get("team") or "").lower().strip(),
                      str(l.get("source_market") or l.get("market") or "").lower().strip(),
                      l.get("point"),str(l.get("direction") or "").lower()))
    if not parts: return None
    return (str(get("type") or ""),frozenset(parts))


def _ladder_fixture_sig(obj):
    """Match an exact NBA ladder across UTC card-date rollover."""
    get = obj.get if isinstance(obj, dict) else lambda k: getattr(obj, k, None)
    if get("type") != "ladder":
        return None
    legs = get("leg_details") or []
    signature = _combo_sig(obj)
    if not signature or not legs:
        return None
    fixtures = set()
    for leg in legs:
        try:
            if str(leg.get("sport") or "").strip().upper() != "NBA":
                return None
            game = " ".join(str(leg.get("game") or "").casefold().split())
            at = datetime.fromisoformat(str(leg.get("commence_time") or "").replace("Z", "+00:00"))
            if not game or at.utcoffset() is None:
                return None
            fixtures.add((game, at.astimezone(timezone.utc)))
        except (AttributeError, TypeError, ValueError, OverflowError):
            return None
    if len(fixtures) != 1:
        return None
    return ("nba_ladder_fixture", next(iter(fixtures)), signature)


def _posted_combo_sigs():
    now = datetime.now(timezone.utc)
    today = now.strftime("%Y-%m-%d")
    yesterday = (now - timedelta(days=1)).strftime("%Y-%m-%d")
    sigs = set()
    for entry in load_history():
        day = entry.get("date")
        if day not in (today, yesterday):
            continue
        receipt_ids = {str(cid) for card in entry.get("cards", []) or []
                       if card.get("message_id") and not card.get("withdrawn")
                       for cid in card.get("combo_ids", []) or []}
        for k in entry.get("kombis", []) or []:
            if day == today:
                s = _combo_sig(k)
            elif str(k.get("combo_id")) in receipt_ids:
                s = _ladder_fixture_sig(k)
            else:
                continue
            if s:
                sigs.add(s)
    return sigs


def filter_picks(picks):
    posted_keys,posted_players=already_posted()
    combo_sigs=_posted_combo_sigs()
    if not posted_keys and not combo_sigs: return picks
    before=len(picks)
    out=[]
    batch_sigs=set()
    for p in picks:
        if p.type=="single":
            dk=dedup_key(p.player or "",p.market or "",getattr(p,"point",None),p.direction)
            if dk in posted_keys: continue
        else:
            s=_combo_sig(p)
            if s:
                if s in combo_sigs or s in batch_sigs or _ladder_fixture_sig(p) in combo_sigs: continue
                batch_sigs.add(s)
        out.append(p)
    log.info("dedup: %d → %d",before,len(out))
    return out


# ─────────────────────────────────────────────
# ML MODEL — Win Probability Calibration
# ─────────────────────────────────────────────
ML_MIN_SAMPLES = 60         # min settled picks before ML kicks in
ML_MODEL_FILE  = "ml_model.pkl"
ML_BLEND_WEIGHT = 0.4       # 40% ML, 60% LLM/Kelly when blending

try:
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from sklearn.model_selection import TimeSeriesSplit
    from sklearn.metrics import roc_auc_score, brier_score_loss
    import pickle
    SKLEARN_OK = True
except Exception:
    SKLEARN_OK = False

ML_FEATURE_NAMES = [
    "odds", "stake", "tier", "is_under", "is_mlb", "is_nba", "is_wnba",
    "weekday", "hour", "edge_pct",
]

def _pick_features(p: dict):
    """Extract numeric feature vector from a historical pick dict."""
    try:
        odds = float(p.get("odds", 2.0) or 2.0)
        stake = float(p.get("stake", 0.5) or 0.5)
        tier = 2 if "stabil" in str(p.get("tier","")).lower() else 1
        direction = (p.get("direction") or "over").lower()
        is_under = 1.0 if direction == "under" else 0.0
        sport = (p.get("sport") or "").upper()
        is_mlb = 1.0 if sport == "MLB" else 0.0
        is_nba = 1.0 if "NBA" in sport else 0.0
        is_wnba = 1.0 if "WNBA" in sport else 0.0
        created = p.get("created_at") or p.get("date") or ""
        weekday = hour = 0
        try:
            dt = datetime.fromisoformat(str(created).replace("Z","+00:00")) if "T" in str(created) else datetime.strptime(created,"%Y-%m-%d")
            weekday = dt.weekday(); hour = getattr(dt,"hour",17)
        except Exception:
            pass
        edge = float(p.get("edge_pct", 0) or 0)
        return [odds, stake, tier, is_under, is_mlb, is_nba, is_wnba, weekday, hour, edge]
    except Exception:
        return None

def build_ml_dataset():
    from ml_validation import dataset
    X, y, _, _ = dataset(load_history(), _pick_features)
    return X, y

def train_ml_model():
    """Only persist models beating the bookmaker baseline out of sample."""
    if not SKLEARN_OK:
        return None
    from ml_validation import dataset, evaluate
    import json
    X, y, days, settled_days = dataset(load_history(), _pick_features)
    report, model, scaler = evaluate(X, y, days, settled_days)
    report["trained_at"] = datetime.now(timezone.utc).isoformat()
    log.info("ML validation: %s", json.dumps(report, sort_keys=True))
    payload = dict(report, model=model, scaler=scaler)
    if report["validated_for_live"]:
        with open(ML_MODEL_FILE, "wb") as f:
            pickle.dump(payload, f)
    return payload

def load_ml_model():
    if not SKLEARN_OK or not os.path.exists(ML_MODEL_FILE):
        return None
    try:
        import pickle
        with open(ML_MODEL_FILE, "rb") as f:
            return pickle.load(f)
    except Exception:
        return None

def ml_predict_proba(pick: Pick, sport_label: str) -> float | None:
    """Returns ML win-probability for a Pick, or None if no model / not enough data."""
    import math
    from numbers import Real
    payload = load_ml_model()
    if not isinstance(payload, dict) or payload.get("validated_for_live") is not True:
        return None
    auc = payload.get("auc")
    if (isinstance(auc, bool) or not isinstance(auc, Real)
            or not 0.52 <= auc <= 1.0 or not math.isfinite(auc)):
        return None  # invalid metric or model not better than coinflip
    feats = _pick_features({
        "odds": pick.odds, "stake": pick.stake, "tier": "stabil" if (pick.tier or 1)==2 else "value",
        "direction": pick.direction, "sport": sport_label,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "edge_pct": pick.edge_pct or 0,
    })
    if feats is None: return None
    try:
        import numpy as np
        X = np.array([feats], dtype=float)
        if not np.isfinite(X).all():
            return None
        Xs = payload["scaler"].transform(X)
        if not np.isfinite(Xs).all():
            return None
        prob = float(payload["model"].predict_proba(Xs)[0][1])
        return prob if math.isfinite(prob) and 0.0 <= prob <= 1.0 else None
    except Exception:
        return None

def blend_with_ml(pick: Pick, llm_prob: float | None, sport_label: str) -> float | None:
    """Blends LLM/fair probability with ML model probability if available."""
    ml_prob = ml_predict_proba(pick, sport_label)
    if ml_prob is None or llm_prob is None:
        return llm_prob
    blended = ML_BLEND_WEIGHT * ml_prob + (1 - ML_BLEND_WEIGHT) * llm_prob
    log.debug("ML blend: llm=%.2f ml=%.2f -> %.2f", llm_prob, ml_prob, blended)
    return blended



# ─────────────────────────────────────────────
# SOURCE-PROP RESCUE PICKS
# ─────────────────────────────────────────────
def _source_prop_probability(p):
    """Return only an explicitly supplied probability; never infer it from odds/text."""
    import math
    feats = getattr(p, "features", {}) or {}
    if isinstance(feats, dict):
        for key in ("calibrated_prob", "model_prob", "hit_prob", "proj_prob", "fair_prob"):
            value = feats.get(key)
            if value is None:
                continue
            try:
                probability = float(value)
            except (TypeError, ValueError):
                continue
            if math.isfinite(probability) and 0.0 < probability < 1.0:
                return probability

    for key in ("calibrated_prob", "model_prob", "hit_prob", "proj_prob", "fair_prob", "probability"):
        value = getattr(p, key, None)
        if value is None:
            continue
        try:
            probability = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(probability) and 0.0 < probability < 1.0:
            return probability

    # Missing model/fair probability is a hard rejection. Odds, narrative markers,
    # DATA+ score and market type are not a substitute for a calibrated probability.
    return None

def _source_prop_team(p):
    """Return only a verified player-team value; event home/away is not player identity."""
    team = getattr(p, "team", None)
    if team:
        return team
    feats = getattr(p, "features", {}) or {}
    if isinstance(feats, dict):
        for key in ("roster_team", "actual_team", "player_team", "team"):
            value = str(feats.get(key) or "").strip()
            if value and value.lower() not in ("none", "null"):
                return value
    return ""

def _source_prop_game(p):
    return getattr(p, "game", None) or ""

def _source_prop_direction(p):
    return getattr(p, "direction", None) or "over"

def _source_prop_score_tuple(p):
    prob = _source_prop_probability(p)
    if prob is None:
        return (-999.0, -999.0)
    try:
        edge = edge_pct(prob, float(p.odds)) * 100
    except Exception:
        edge = -999.0
    # Erst Edge, dann Wahrscheinlichkeit. Das verhindert reine Favoriten ohne Value.
    return (edge, prob)


def limit_total_singles(picks, max_singles=0):
    try:
        if not max_singles or int(max_singles) <= 0:
            return picks
        singles = [p for p in picks if getattr(p, "type", None) == "single"]
        others = [p for p in picks if getattr(p, "type", None) != "single"]
        singles.sort(key=lambda p: ((getattr(p, "edge_pct", 0) or 0), (getattr(p, "probability", 0) or 0)), reverse=True)
        kept = singles[:max_singles]
        if len(kept) != len(singles):
            log.info("total singles cap: %d → %d", len(singles), len(kept))
        return kept + others
    except Exception as e:
        log.warning("total singles cap skipped: %s", e)
        return picks

def _rescue_select_diverse(candidates, max_picks, min_per_sport=1):
    """Select only pre-qualified props, without allowing NBA to occupy every slot.

    The upstream source-prop rescue has ALREADY verified real price, line,
    modeled probability, minimum edge and sport-specific L15 gates. This
    function never introduces a pick that failed those gates. Reweighting only
    applies when multiple eligible sports genuinely exist.
    """
    max_picks = max(0, int(max_picks))
    min_per_sport = max(0, min(2, int(min_per_sport)))
    chosen, seen_players, per_game = [], set(), defaultdict(int)

    def _sport(p):
        return str(getattr(p, "sport", None) or getattr(p, "source_sport", None) or "UNKNOWN").upper()

    def _add(p):
        if len(chosen) >= max_picks:
            return False
        name = str(getattr(p, "player", "") or "").casefold().strip()
        game = str(getattr(p, "game", None) or getattr(p, "team", None) or "unknown").strip()
        if not name or name in seen_players or per_game[game] >= 3:
            return False
        chosen.append(p)
        seen_players.add(name)
        per_game[game] += 1
        return True

    # Each sport can claim up to one slot, but ONLY from its already qualified
    # ranked candidate list. These slots are not forced when no pick qualifies.
    if min_per_sport and max_picks:
        sports = list(dict.fromkeys(_sport(p) for p in candidates))
        for sport in sports:
            filled = 0
            for p in candidates:
                if _sport(p) == sport and _add(p):
                    filled += 1
                    if filled >= min_per_sport:
                        break
            if len(chosen) >= max_picks:
                break

    # Remaining slots use the existing global edge/probability ordering.
    for p in candidates:
        if len(chosen) >= max_picks:
            break
        _add(p)
    return chosen


def rescue_picks_from_props(props, max_picks=RESCUE_MAX_PICKS):
    """
    Baut konservative Singles direkt aus Source-Props, wenn LLM/Filter 0 Picks liefern.
    Regeln:
    - keine negative Edge
    - Basket nur mit Line
    - Basket prob >= 55%, edge >= 1.5%
    - MLB Hits prob >= 56%, edge >= 1.2%
    - MLB HR prob >= 18%, edge >= 3.0%, max 1 HR
    - max 3 Picks pro Spiel
    """
    candidates = []
    candidates_hr = []
    rejected = defaultdict(int)
    # Spieler→Team Map aus allen Props (Lineup-Matches), gegen falsche Team-Labels
    player_team = {}
    for _sp in props or []:
        t = getattr(_sp, "team", None)
        if t:
            player_team[(_sp.player or "").lower().strip()] = t
    def _team_for(sp):
        return player_team.get((sp.player or "").lower().strip()) or _source_prop_team(sp)
    hr_count = 0
    per_game = defaultdict(int)

    for sp in props or []:
        feats = getattr(sp, "features", {}) or {}
        player_label = str(getattr(sp, "player", "") or "").strip()
        player_norm = re.sub(r"[^a-z0-9]+", " ", player_label.lower()).strip()
        home_norm = re.sub(r"[^a-z0-9]+", " ", str((feats or {}).get("home_team") or "").lower()).strip()
        away_norm = re.sub(r"[^a-z0-9]+", " ", str((feats or {}).get("away_team") or "").lower()).strip()
        eventish = bool((feats or {}).get("event_market"))
        eventish = eventish or player_norm in {"game", "home", "away"} or player_norm.startswith("team ")
        eventish = eventish or player_norm.startswith(("total goals", "team total", "game total", "point spread", "alternate spread"))
        # Some book feeds put the TEAM NAME into player_name for team totals,
        # e.g. player="BYU", away_team="BYU (#10)". Strip ranking numbers and
        # reject exact team aliases before they can become player singles.
        def _team_base(value):
            value = re.sub(r"\b\d+\b", " ", value or "")
            return re.sub(r"\s+", " ", value).strip()
        home_base, away_base = _team_base(home_norm), _team_base(away_norm)
        if player_norm and player_norm in {home_base, away_base}:
            eventish = True
        if not eventish and ("total" in player_norm or "spread" in player_norm):
            eventish = bool((home_norm and home_norm in player_norm) or (away_norm and away_norm in player_norm))
        if eventish:
            rejected["event_market_single"] += 1
            continue
        special = _basket_binary_special(sp)
        if special:
            metrics, why = _basket_binary_yes_metrics(sp, special)
            if metrics is None:
                rejected[why] += 1
                continue
            prob, _ = metrics
        else:
            prob = _source_prop_probability(sp)
        # PropsMadness Blocker auch im Rescue
        _pm = (getattr(sp, "features", {}) or {}).get("pm_hit_rate")
        try:
            if _pm is not None and float(_pm) < 25:
                rejected["pm_low"] += 1; continue
        except Exception:
            pass
        if prob is None:
            rejected["no_prob"] += 1
            continue
        try:
            odds = float(sp.odds)
            edge = edge_pct(prob, odds) * 100
        except Exception:
            rejected["bad_odds"] += 1
            continue
        sport = (getattr(sp, "sport", "") or "").upper()
        market = getattr(sp, "market", "") or ""
        market_norm = re.sub(r"[^a-z0-9]+", "_", market.lower()).strip("_")
        is_hr = sport == "MLB" and ("home run" in market.lower() or re.search(r"\bhr\b", market.lower()) is not None)
        is_td_scorer = sport in ("NFL", "NCAAF") and (
            market_norm.startswith("anytime_td")
            or market_norm.startswith("2_plus_td")
            or market_norm.startswith("3_plus_td")
        )
        if not _has_observed_price(sp):
            rejected["unverified_odds"] += 1
            continue

        # Over-Odds-Cap AUCH im Rescue-Pfad (konsistent zum Hauptfilter oben und
        # zum Builder). Over bei hoher Quote verliert strukturell; ohne diesen Cap
        # rutschten Rescue-Overs wie NFL receiving/rushing Over @2.6-3.6 durch, die
        # der Hauptfilter laengst blockt. Bewusste Longshot-Lanes (MLB HR, NFL/NCAAF
        # Anytime-TD) bleiben ausgenommen. Abschaltbar via PH_OVER_ODDS_FILTER=0.
        # Richtung steckt im market-Text ("... Over 29.5" / "... Under 1.5"),
        # Prop hat kein eigenes direction-Feld — nur echte Over-Props filtern.
        _mkt_low = market.lower()
        # Source Prop.direction is authoritative: many direct bookmakers send
        # market="points" and direction="over" as separate fields.
        # Previously the rescue branch missed these rows and bypassed the
        # same high-price Over cap used by the primary quality filter.
        _source_direction = str(getattr(sp, "direction", "") or "").lower().strip()
        _is_over = (_source_direction == "over" or
                    (not _source_direction and (
                        bool(re.search(r"\bover\b", _mkt_low)) or
                        ("under" not in _mkt_low and bool(feats.get("is_over"))))))
        if (os.getenv("PH_OVER_ODDS_FILTER", "1").lower() in {"1", "true", "yes", "on"}
                and not special and not is_hr and not is_td_scorer and _is_over):
            _over_cap = float(os.getenv("PH_OVER_ODDS_CAP", "2.0"))
            if odds >= _over_cap:
                rejected["over_odds_too_high"] += 1
                continue

        # VERIFIED HR LANE: HR ist Lottery, kein +EV-Zwang.
        # Kriterium: starkes HR-Profil aus DATA+ (HR-Rate/Score), Odds 3.0–9.0.
        if is_hr:
            feats = getattr(sp, "features", {}) or {}
            hr_rate = feats.get("mlb_hr_rate")
            hr_score = float(feats.get("mlb_hr_score") or 0)
            slg = feats.get("mlb_slg")
            ops = feats.get("mlb_ops")
            try:
                odds = float(sp.odds)
            except Exception:
                rejected["bad_odds"] += 1; continue
            if not (3.0 <= odds <= 9.0):
                rejected["hr_odds"] += 1; continue
            strong_profile = (hr_rate is not None and float(hr_rate) >= 0.04) or hr_score >= 1.5
            if not strong_profile:
                rejected["hr_profile"] += 1; continue
            # Fail closed: season HR rate / DATA+ score are profile features, not a
            # calibrated per-game probability. Never turn them into a synthetic floor.
            # The probability must come from the upstream independent model.
            if prob is None or not math.isfinite(float(prob)) or not (0.0 < float(prob) < 1.0):
                rejected["hr_prob_unavailable"] += 1
                continue
            hr_prob = float(prob)
            # Require positive edge at the actually observed bookmaker price.
            hr_edge = edge_pct(hr_prob, odds) * 100
            if hr_edge < MIN_EDGE_HR:
                rejected["hr_edge"] += 1
                continue
            # Confidence: kombiniert HR-Rate, DATA+ Score, SLG/OPS und DB-Fairprob-Boost.
            conf = 0.0
            if hr_rate: conf += min(float(hr_rate), 0.15) * 300  # bis 45
            conf += min(hr_score, 5.0) * 8                        # bis 40
            if slg: conf += max(0.0, (float(slg) - 0.400)) * 60   # SLG-Bonus
            if ops: conf += max(0.0, (float(ops) - 0.750)) * 30   # OPS-Bonus
            db_rate = feats.get("gamelog_l15_rate", feats.get("gamelog_l10_rate"))
            if db_rate: conf += float(db_rate) * 20               # DB L15 Boost
            conf = round(min(99, max(1, conf)), 1)
            candidates_hr.append((sp, hr_prob, odds, conf, hr_edge))
            continue

        point = getattr(sp, "point", None)
        direction = _source_prop_direction(sp)
        is_basket = sport in ("NBA", "WNBA")
        is_ddtd = bool(special)
        is_mlb = sport == "MLB"
        is_nhl = sport == "NHL"
        is_hits = ("hit" in market.lower()) and not is_hr

        # DD/TD gets its edge from the real L15 rate below; all other markets
        # must already have positive edge at this stage.
        if not is_ddtd and edge <= 0:
            rejected["negative_edge"] += 1
            continue

        # NHL rescue/fill-up must be backed by real recent history.  A sportsbook
        # price alone is not enough to publish a fallback pick when our NHL L15
        # database is available. Require a meaningful sample and the L15-derived
        # fair-prob feature so rescue cannot bypass the main selection quality gate.
        if is_nhl:
            try:
                nhl_n = int((feats or {}).get("gamelog_n") or 0)
            except Exception:
                nhl_n = 0
            nhl_rate = (feats or {}).get("gamelog_l15_rate")
            if nhl_n < 10 or nhl_rate is None:
                rejected["nhl_l15_sample"] += 1
                continue

        if is_basket:
            # Double-/Triple-Double sind echte Yes/No-Märkte und haben absichtlich
            # keine Zahlenlinie. Sie werden ausschließlich aus realer L15-Historie
            # plus beobachteter Bookmaker-Quote bewertet.
            if not is_ddtd and point is None:
                rejected["basket_no_line"] += 1
                continue
            # Sanity check für Basket Linien
            mkt_lower = market.lower()
            if not is_ddtd and "point" in mkt_lower and direction == "under" and point < 8:
                rejected["bad_line"] += 1; continue
            if not is_ddtd and "point" in mkt_lower and direction == "over" and point < 5:
                rejected["bad_line"] += 1; continue
            if not is_ddtd and ("3-pt" in mkt_lower or "three" in mkt_lower) and point < 0.5:
                rejected["bad_line"] += 1; continue
            if not is_ddtd:
                if prob < MIN_PROB_BASKET:
                    rejected["basket_prob"] += 1
                    continue
                if edge < MIN_EDGE_BASKET:
                    rejected["basket_edge"] += 1
                    continue
        elif is_mlb:
            # HR wird bereits weiter oben von der Verified HR-Lane behandelt (continue).
            if is_hits:
                if prob < MIN_PROB_MLB_HITS:
                    rejected["hits_prob"] += 1
                    continue
                if edge < MIN_EDGE_SINGLE:
                    rejected["hits_edge"] += 1
                    continue
            else:
                if prob is not None and prob < MIN_PROB_MLB_OTHER:
                    rejected["mlb_prob"] += 1
                    continue
                if edge < MIN_EDGE_SINGLE:
                    rejected["mlb_edge"] += 1
                    continue
        elif is_td_scorer:
            try:
                td_n = int((feats or {}).get("gamelog_n") or 0)
            except Exception:
                td_n = 0
            if td_n < MIN_GAMES_TD:
                rejected["td_sample"] += 1
                continue
            if market_norm.startswith("3_plus_td"):
                td_min_prob, td_min_edge = MIN_PROB_3PLUS_TD, MIN_EDGE_3PLUS_TD
            elif market_norm.startswith("2_plus_td"):
                td_min_prob, td_min_edge = MIN_PROB_2PLUS_TD, MIN_EDGE_2PLUS_TD
            else:
                td_min_prob, td_min_edge = MIN_PROB_ANYTIME_TD, MIN_EDGE_ANYTIME_TD
            if prob < td_min_prob:
                rejected["td_prob"] += 1
                continue
            if edge < td_min_edge:
                rejected["td_edge"] += 1
                continue
        else:
            if prob < MIN_PROB_OTHER_SPORTS or edge < MIN_EDGE_OTHER_SPORTS:
                rejected["other_low"] += 1
                continue

        try:
            pk = Pick(
                type="single",
                emoji=getattr(sp, "emoji", None),
                player=getattr(sp, "player", None),
                team=_team_for(sp),
                market=_market_with_line(market, direction, point),
                direction=direction,
                odds=round(odds, 2),
                stake=stake_for(prob, odds, 0.55),
                probability=round(prob, 4),
                edge_pct=round(edge, 2),
                ev=round(ev(prob, odds), 3),
                game=_source_prop_game(sp),
                analysis=(getattr(sp, "enrichment", None) or "Rescue Pick aus Source-Props/Fair-Prob")[:140],
            )
            pk.point = point
            pk.source_sport = sport
            pk.sport = sport
            pk.source_game = _source_prop_game(sp)
            if sport in ("NFL", "NHL") or special:
                pk.commence_time = getattr(sp, "commence_time", None)
            pk.features = getattr(sp, "features", {}) or {}
            candidates.append(pk)
        except Exception:
            rejected["pick_build_error"] += 1

    candidates.sort(key=lambda p: ((p.edge_pct or 0), (p.probability or 0)), reverse=True)

    # VERIFIED HR PICKS bauen — keine globale künstliche HR-Begrenzung.
    candidates_hr.sort(key=lambda t: t[3], reverse=True)
    for sp, hr_prob, odds, conf, hr_edge in candidates_hr:
        try:
            pk = Pick(
                type="single",
                category="hr_lottery",
                player=sp.player,
                emoji=getattr(sp, "emoji", "⚾") or "⚾",
                team=_team_for(sp),
                market="Home Run",
                direction="over",
                odds=round(odds, 2),
                stake=0.25,
                probability=round(hr_prob, 4),
                edge_pct=round(hr_edge, 2),
                ev=round(ev(hr_prob, odds), 3),
                game=_source_prop_game(sp),
                analysis=(f"HR Model Confidence {int(conf)}/99 — " + (getattr(sp, "enrichment", None) or "starkes HR-Profil (DATA+)"))[:160],
            )
            pk.point = getattr(sp, "point", None)
            pk.source_sport = "MLB"
            pk.sport = "MLB"
            pk.source_game = _source_prop_game(sp)
            pk.features = dict(getattr(sp, "features", {}) or {})
            pk.features["hr_confidence"] = conf
            candidates.append(pk)
        except Exception:
            rejected["hr_build_error"] += 1

    # Filter for league approval before slots are allocated.
    from prop_hunter_owner_rescue_select import select_publishable_owner_rescue
    candidates, owner_release_stats = select_publishable_owner_rescue(candidates)
    if owner_release_stats["mode"] == "approved_leagues":
        log.info("owner original rescue pool: %s", owner_release_stats)
    diversity = os.getenv("PH_RESCUE_SPORT_MIN", "1")
    out = _rescue_select_diverse(candidates, max_picks, min_per_sport=diversity)
    from collections import Counter
    eligible_by_sport = dict(Counter(str(getattr(p, "sport", "") or getattr(p, "source_sport", "") or "?").upper() for p in candidates))
    selected_by_sport = dict(Counter(str(getattr(p, "sport", "") or getattr(p, "source_sport", "") or "?").upper() for p in out))
    log.info("source-prop rescue sports: qualified=%s published=%s", eligible_by_sport, selected_by_sport)
    log.info("source-prop rescue: %d candidates → %d picks | rejected=%s", len(candidates), len(out), dict(rejected))
    return out

# ─────────────────────────────────────────────
# MAIN PIPELINE
# ─────────────────────────────────────────────


def merge_unique_picks(primary, extra, max_singles=8, max_total=12):
    """
    Füllt Picks mit Rescue-Picks auf, ohne Spieler-Duplikate.
    """
    try:
        out = []
        seen = set()
        single_count = 0

        for source in (primary or []), (extra or []):
            for p in source:
                key = (
                    (getattr(p, "type", "") or "").lower(),
                    (getattr(p, "player", "") or "").lower().strip(),
                    (getattr(p, "market", "") or "").lower().strip(),
                    str(getattr(p, "point", "") or ""),
                )
                if key in seen:
                    continue
                if getattr(p, "type", None) == "single":
                    if single_count >= max_singles:
                        continue
                    single_count += 1
                seen.add(key)
                out.append(p)
                if len(out) >= max_total:
                    return out
        return out
    except Exception as e:
        log.warning("merge unique skipped: %s", e)
        return primary or extra or []

def prioritize_best_single_per_player(picks):
    """For the normal card keep only the strongest qualified Single per player.

    Probability is primary. L15 support/sample depth and EV break ties.
    Raw props are untouched, so ladders/builders still see every verified line.
    """
    singles=[p for p in (picks or []) if getattr(p,"type",None)=="single"]
    others=[p for p in (picks or []) if getattr(p,"type",None)!="single"]
    best={}
    def score(p):
        prob=float(getattr(p,"probability",0) or 0)
        edge=float(getattr(p,"edge_pct",0) or 0)
        feats=getattr(p,"features",{}) or {}
        try: n=int(feats.get("gamelog_n") or 0)
        except Exception: n=0
        try: l15=float(feats.get("gamelog_l15_rate")) if feats.get("gamelog_l15_rate") is not None else -1.0
        except Exception: l15=-1.0
        observed=1 if _has_observed_price(p) else 0
        return (observed,prob,l15,min(n,15),edge)
    for p in singles:
        player=(getattr(p,"player",None) or "").strip().lower()
        sport=(getattr(p,"sport",None) or getattr(p,"source_sport",None) or "").strip().upper()
        game=(getattr(p,"game",None) or "").strip().lower()
        if not player: continue
        key=(sport,player,game)
        if key not in best or score(p)>score(best[key]): best[key]=p
    kept=sorted(best.values(),key=score,reverse=True)
    if len(kept)!=len(singles):
        log.info("best-single/player: %d -> %d; raw prop pool retained for ladders/builders",len(singles),len(kept))
    return kept+others

def build_hr_321(picks):
    """
    HR 3-2-1 Struktur aus den drei stärksten verifizierten HR-Singles:
    zwei Doubles (Top1+Top2, Top1+Top3) und ein Triple (Top1+2+3).
    """
    try:
        hrs = [p for p in picks if p.type == "single" and _is_hr_pick(p)]
        hrs.sort(key=lambda p: (getattr(p, "features", {}) or {}).get("hr_confidence", 0), reverse=True)
        hrs = hrs[:3]
        if len(hrs) < 2:
            return []
        out = []
        def _combo(legs, stake):
            odds = round(prod(float(l.odds) for l in legs), 2)
            prob = round(prod(float(l.probability or 0.15) for l in legs), 4)
            names = " + ".join(f"{l.player} HR" for l in legs)
            pk = Pick(
                type="big", category="hr_lottery",
                player=names, emoji="⚾", team="",
                market=f"{len(legs)}x Home Run",
                direction="over", odds=odds, stake=stake,
                probability=prob, edge_pct=0, ev=round(ev(prob, odds), 3),
                game="HR 3-2-1 Special",
                analysis=f"Verified: die {len(legs)} besten HR-Profile kombiniert.",
            )
            pk.legs = legs
            return pk
        pairs = [(0,1)] + ([(0,2)] if len(hrs) >= 3 else [])
        for i, j in pairs:
            out.append(_combo([hrs[i], hrs[j]], 0.15))
        if len(hrs) >= 3:
            out.append(_combo(hrs, 0.10))
        log.info("HR 3-2-1: %d singles → %d doubles + %d triple",
                 len(hrs), sum(1 for p in out if len(p.legs)==2), sum(1 for p in out if len(p.legs)==3))
        return out
    except Exception as e:
        log.warning("HR 3-2-1 skipped: %s", e)
        return []

def build_hr_lottery_from_picks(picks, max_tickets=2, legs_per_ticket=3):
    """
    Baut aus vorhandenen HR Singles zusätzlich 2 kleine HR-Lottery Kombis.
    Nur Anzeige/Posting als extra Picks, falls genügend HR Kandidaten vorhanden sind.
    """
    try:
        hrs = [p for p in picks if getattr(p, "type", None) == "single" and _is_hr_pick(p)]
        hrs.sort(key=lambda p: ((getattr(p, "edge_pct", 0) or 0), float(getattr(p, "odds", 0) or 0)), reverse=True)
        if len(hrs) < 2:
            return []
        tickets = []
        used = 0
        for i in range(max_tickets):
            legs = hrs[used:used + legs_per_ticket]
            if len(legs) < 2:
                break
            used += legs_per_ticket
            try:
                combo_odds = 1.0
                combo_prob = 1.0
                names = []
                for leg in legs:
                    combo_odds *= float(leg.odds)
                    combo_prob *= float(leg.probability or 0.01)
                    names.append(leg.player)
                pk = Pick(
                    type="lottery",
                    emoji="🎯",
                    player=" + ".join(names[:3]),
                    team="MLB HR Hunter",
                    market=f"{len(legs)}er HR Lottery",
                    direction="over",
                    odds=round(combo_odds, 2),
                    stake=0.25,
                    probability=round(combo_prob, 4),
                    edge_pct=0,
                    ev=0,
                    game="MLB HR Lottery",
                    analysis="High-Risk HR Kombi: kleiner Einsatz, hohe Quote, nur Value-Kandidaten.",
                )
                pk.legs = legs
                tickets.append(pk)
            except Exception:
                continue
        if tickets:
            log.info("HR lottery built: %d tickets from %d HR singles", len(tickets), len(hrs))
        return tickets
    except Exception as e:
        log.warning("HR lottery skipped: %s", e)
        return []

def build_jk_extras(picks):
    """
    Verified Struktur garantiert aus den finalen Singles bauen:
    - DOUBLES: 2er-Kombis aus den sichersten Singles (Prob >= 0.55)
    - LADDER:  gestaffelte Alt-Linien desselben Spielers (sicher + value)
    - LOTTERY: 3-Leg Wahrscheinlichkeits-Kombi ODER HR 3-2-1 wenn HR-Singles da
    Gibt eine Liste zusätzlicher Picks zurück (Singles bleiben unberührt).
    """
    extras = []
    singles = [p for p in picks if getattr(p, "type", None) == "single"]
    if not singles:
        return extras
    has_lottery = any(getattr(p, "type", None) in ("big", "super") for p in picks)
    has_combo   = any(getattr(p, "type", None) in ("kombi2", "betbuilder") for p in picks)
    has_ladder  = any(getattr(p, "type", None) == "ladder" for p in picks)

    by_prob = sorted(singles, key=lambda p: (p.probability or 0), reverse=True)

    # ── DOUBLES: zwei beste Singles verschiedener Spieler ──
    if not has_combo and len(by_prob) >= 2:
        try:
            top2 = []
            seen_players = set()
            for p in by_prob:
                pl = (p.player or "").lower()
                if pl in seen_players:
                    continue
                if (p.probability or 0) >= 0.55:
                    top2.append(p); seen_players.add(pl)
                if len(top2) == 2:
                    break
            if len(top2) == 2:
                odds = round(prod(float(l.odds) for l in top2), 2)
                prob = round(prod(float(l.probability or 0.55) for l in top2), 4)
                pk = Pick(type="kombi2", category="combo",
                    player=" + ".join(l.player for l in top2), emoji="🎯", team="",
                    market="2-Leg Kombi", direction="over", odds=odds, stake=0.3,
                    probability=prob, edge_pct=0, ev=round(ev(prob, odds), 3),
                    game="Verified Double", analysis="Die zwei sichersten Singles kombiniert.")
                pk.legs = [f"{l.player} {l.market}" for l in top2]
                extras.append(pk)
                log.info("Verified Double gebaut @ %.2f", odds)
        except Exception as e:
            log.warning("legacy double skipped: %s", e)

    # Ladders are created only by prop_hunter_builder_engine from independently
    # observed same-book alternate lines. Never derive a missing rung or price here.

    # ── LOTTERY: HR 3-2-1 bevorzugt, sonst Probability-Lottery ──
    hr_extras = build_hr_321(picks)
    if hr_extras:
        extras.extend(hr_extras)
    elif not has_lottery and len(by_prob) >= 3:
        try:
            lot = _make_probability_lottery(singles)
            if lot:
                extras.extend(lot[:MAX_LOTTERY_TOTAL])
                log.info("Probability-Lottery gebaut: %d", len(lot[:MAX_LOTTERY_TOTAL]))
        except Exception as e:
            log.warning("prob lottery: %s", e)

    return extras

def _attach_pregame_outdoor_context(props):
    try:
        from prop_hunter_outdoor_runtime import attach_context, load_verified_context
        # Keyless/snapshot HR candidates may bypass the legacy MLB gathering loop.
        if not _MLB_PREGAME_SCHEDULE_ATTEMPTED and not _MLB_PREGAME_OBSERVATIONS:
            fetch_mlb_lineups(props_for_context=props)
        records = _MLB_PREGAME_OBSERVATIONS + load_verified_context(os.getenv("PH_OUTDOOR_CONTEXT_FILE"))
        count = attach_context(props, records)
        if count:
            contexts = [(getattr(p, "features", {}) or {}).get("pregame_outdoor_context") for p in props]
            contexts = [item for item in contexts if isinstance(item, dict)]
            log.info("Pregame outdoor context: verified candidates=%d starters=%d roof=%d wind=%d (no model weight)",
                     count, sum(item.get("opposing_starter") is not None for item in contexts),
                     sum(item.get("roof") is not None for item in contexts),
                     sum(item.get("wind") is not None for item in contexts))
    except Exception as exc:
        # Optional verified context must not block any candidate or existing market.
        log.warning("Pregame outdoor context unavailable: %s", type(exc).__name__)


def run(dry_run=False,sport_filter=None):
    global _MLB_PREGAME_SCHEDULE_ATTEMPTED
    _MLB_PREGAME_SCHEDULE_ATTEMPTED = False
    log.info("="*40)
    log.info("PROP HUNTER %s (dry=%s sport=%s)", PH_RUNTIME_VERSION, dry_run, sport_filter or "all")
    _MLB_PREGAME_OBSERVATIONS.clear()
    props=gather(sport_filter)
    # Also cover snapshot/fallback sources marked during late enrichment.
    from prop_hunter_fixture_time_guard import without_known_nba_conflicts
    props, nba_conflicts = without_known_nba_conflicts(props)
    if nba_conflicts:
        log.info("NBA final source fixture conflict gate before model: excluded %d", nba_conflicts)
    if not props:
        log.error("CARD EMPTY at DATA COLLECTION: gather returned zero observed props")
        if not dry_run and os.getenv("PH_FAIL_ON_EMPTY_CARD", "1") == "1":
            raise RuntimeError("PROP HUNTER EMPTY CARD: no observed props from gather")
        return

    _attach_pregame_outdoor_context(props)
    log.info("CARD PIPELINE: gathered_props=%d", len(props))
    analysis_diagnostics = {}
    picks=analyse(props, diagnostics=analysis_diagnostics)

    if not picks:
        log.warning("no picks from LLM — trying source-prop rescue")
        picks = rescue_picks_from_props(props, max_picks=RESCUE_MAX_PICKS)
        picks = filter_picks(picks)
    else:
        picks=filter_picks(picks)
        picks=quality_filter_picks(picks)

        # Fill-Up: Wenn die KI zu wenig übrig lässt, füllen wir aus den besten Source-Props auf.
        singles_now = sum(1 for p in picks if getattr(p, "type", None) == "single")
        if singles_now < RESCUE_FILL_TARGET:
            rescue = rescue_picks_from_props(props, max_picks=RESCUE_MAX_PICKS)
            before = len(picks)
            picks = merge_unique_picks(picks, rescue, max_singles=RESCUE_MAX_PICKS, max_total=RESCUE_MAX_PICKS)
            # Fill-Up-Rescue gegen die HEUTE schon geposteten deduplizieren: ohne das
            # kamen dieselben Rescue-Singles (z.B. MarShawn Lloyd Over 9.5) bei jedem
            # Lauf neu durch, weil merge_unique_picks nur innerhalb des Laufs dedupt.
            picks = filter_picks(picks)
            log.info("fill-up rescue: picks %d → %d (singles %d → %d)",
                     before, len(picks), singles_now,
                     sum(1 for p in picks if getattr(p, "type", None) == "single"))

    if not picks:
        log.warning("no picks after dedup/quality filter/rescue — trying relaxed edge")
        # Letzter Versuch: Edge Filter lockern
        rescue2 = rescue_picks_from_props(props, max_picks=4)
        if rescue2:
            picks = filter_picks(rescue2)  # auch hier gegen heute Gepostete deduppen
            log.info("relaxed rescue: %d picks", len(picks))
        if not picks:
            # Optional structural diagnosis only. Never re-enter candidate delivery.
            if os.getenv("PH_INDEPENDENT_BUILDER_DIAG", "0") == "1":
                try:
                    from prop_hunter_early_empty_diagnostics import diagnose
                    log.info("EARLY_EMPTY_STRUCTURAL_DIAG %s", diagnose(props))
                except Exception:
                    log.warning("EARLY_EMPTY_STRUCTURAL_DIAG failed")
            # A real model response followed by successful quality/rescue evaluation
            # may legitimately yield no eligible bets. Never send or persist an empty card.
            # A missing/invalid model response is still a diagnostic failure.
            if analysis_diagnostics.get("model_candidates", 0) > 0:
                log.info("NO_QUALIFIED_PICKS at MODEL/RESCUE: gathered_props=%d model_candidates=%d; no Telegram delivery attempted",
                         len(props), analysis_diagnostics["model_candidates"])
                return
            log.error("CARD EMPTY at MODEL/RESCUE: gathered_props=%d; no valid model candidates and no source-rescue picks", len(props))
            if not dry_run and os.getenv("PH_FAIL_ON_EMPTY_CARD", "1") == "1":
                raise RuntimeError("PROP HUNTER EMPTY CARD: zero qualified LLM and source-rescue picks")
            return

    # No arbitrary pick-count cap: every verified +EV single may survive.
    # Optional env PH_MAX_SINGLES can re-enable a hard cap if ever desired.
    from prop_hunter_form_quality import filter_singles
    picks, form_rejected = filter_singles(picks)
    log.info("recent-form singles filter: %s", form_rejected)
    picks = prioritize_best_single_per_player(picks)
    picks = limit_singles_per_game(picks, max_per_game=0)
    picks = limit_total_singles(picks, max_singles=MAX_SINGLES_TOTAL)
    # Real-price builder only: no invented ladder lines/odds. Supports same-book
    # 2/3/4-leg combinations, including mixed sports, plus verified HR tickets.
    try:
        from prop_hunter_builder_engine import build_autonomous_extras
        extras = build_autonomous_extras(picks, props, Pick, LadderLeg)
        # A failure in optional mixed builders must not discard already built
        # independent ladders and same-game builders.
        try:
            from prop_hunter_mixed_builders import build as build_mixed
            mixed_extras = build_mixed(props, Pick)
            extras += list(mixed_extras or [])
        except Exception as mixed_exc:
            log.warning("optional mixed builder skipped; retaining autonomous extras: %s", mixed_exc)
        # Estimated team+player same-game builders (opt-in, flagged + P/L-invalidated).
        try:
            from prop_hunter_estimated_mixed import build_estimated_mixed
            est_mixed = build_estimated_mixed(props, Pick)
            if est_mixed:
                extras += list(est_mixed)
                log.info("estimated team+player builders: +%d", len(est_mixed))
        except Exception as est_exc:
            log.warning("estimated mixed builder skipped: %s", est_exc)
        picks = picks + extras
        log.info("builder extras before formula and ticket gates: +%d", len(extras))
    except Exception as exc:
        log.warning("verified builder skipped: %s", exc)
    from prop_hunter_combo_prices import analyse_formula_candidates
    # Formula-only candidates are evaluated before rejection; the real-ticket
    # publication and accounting gates remain unchanged until renderer approval.
    picks, formula_deferred, formula_diagnostics = analyse_formula_candidates(picks)
    log.info("Kombi/Builder/Lottery formula analysed before ticket gate: %s", formula_diagnostics)
    if dry_run:
        from prop_hunter_combo_prices import isolated_formula_qa, render_formula_previews
        if isolated_formula_qa():
            import prop_hunter_image_cards as _formula_cards
            _formula_count = render_formula_previews(formula_deferred,
                "output/formula_card_previews", _formula_cards.build_for_pick)
            log.info("Isolated NBA formula previews rendered=%d", _formula_count)
    from collections import Counter
    from prop_hunter_combo_prices import calculated_combo_quote, formula_reentry_rejection
    from prop_hunter_image_cards import league_of
    from prop_hunter_image_publication_gate import formula_card_enabled
    formula_reentry_rejected = Counter()
    formula_reentered = set()
    for candidate in formula_deferred:
        sport = getattr(candidate, "source_sport", None) or getattr(candidate, "sport", None)
        if not formula_card_enabled(league_of(sport)):
            formula_reentry_rejected["renderer_not_enabled"] += 1
        else:
            reason = formula_reentry_rejection(candidate)
            if reason is not None:
                formula_reentry_rejected[reason] += 1
            else:
                picks.append(candidate)
                formula_reentered.add(id(candidate))
    formula_reentered_count = sum(id(p) in formula_reentered for p in picks)
    from prop_hunter_form_quality import filter_tickets
    picks, form_rejected = filter_tickets(picks)
    log.info("final form evidence filter: %s", form_rejected)
    formula_after_form = sum(id(p) in formula_reentered for p in picks)
    # Builder/Ladder/Kombi entstehen nach dem ersten Dedup -> hier gegen heute bereits Gepostetes pruefen.
    picks = filter_picks(picks)
    if formula_deferred:
        formula_after_dedup = sum(id(p) in formula_reentered for p in picks)
        log.info("Formula strict re-entry: deferred=%d reentered=%d rejected=%s form_removed=%d dedup_removed=%d",
                 len(formula_deferred), formula_reentered_count, dict(formula_reentry_rejected),
                 formula_reentered_count-formula_after_form, formula_after_form-formula_after_dedup)
    if not picks:
        log.error("CARD EMPTY at FINAL GATES: gathered_props=%d; inspect recent-form, ticket-price, and dedup rejection logs above", len(props))
        if not dry_run and os.getenv("PH_FAIL_ON_EMPTY_CARD", "1") == "1":
            raise RuntimeError("PROP HUNTER EMPTY CARD: every candidate rejected by final gates")
        return
    # Display-only source evidence: attach an NBA start time ONLY when all
    # independently observed timestamps for the EXACT same player/game agree.
    # No schedule guessing, current-date defaults or opponent substitutions.
    from prop_hunter_verified_tipoffs import enrich_verified_tipoffs
    confirmed_starts=enrich_verified_tipoffs(picks,props)
    log.info("verified NBA ticket kickoffs recovered=%d from exact source game/player keys",
             confirmed_starts)
    # Flat stake for non-ladders only; the final audit validates and normalizes
    # each new ladder independently before rendering and persistence.
    _flat_all = os.getenv("PH_FLAT_ALL_STAKE", "1.0").strip()
    if _flat_all:
        try:
            _stake_all = float(_flat_all)
            if not (0 < _stake_all <= 5):
                raise ValueError("flat stake outside 0..5")
            from prop_hunter_stake_policy import apply_flat_ticket_stake
            for _ticket in picks:
                if _ticket.type == "ladder":
                    continue  # Audit owns ladder validation and stake normalization.
                if calculated_combo_quote(_ticket) is None:
                    apply_flat_ticket_stake(_ticket, _stake_all)
                else:
                    _ticket.stake=0.0
        except (ValueError, TypeError) as _stake_exc:
            raise RuntimeError("Invalid PH_FLAT_ALL_STAKE") from _stake_exc
    from prop_hunter_final_audit import audit_publishable_tips
    picks, rejected_publication, publication_audit = audit_publishable_tips(picks)
    log.info("Final Telegram evidence audit: eligible=%d rejected=%s",
             len(picks), rejected_publication)
    missing_single_fields = Counter(field for entry in publication_audit
        if entry["reason"] == "missing_single_identity"
        for field in entry.get("missing_fields", ()))
    if missing_single_fields:
        log.info("SINGLE_IDENTITY_MISSING_FIELDS: %s", dict(missing_single_fields))
    for entry in publication_audit:
        log.debug("Telegram tip evidence: %s", entry)
    if not picks:
        log.info("NO_QUALIFIED_PICKS at FINAL EVIDENCE AUDIT; no Telegram delivery attempted")
        return
    # Verify each enabled league's renderer, image and quote before sending.
    # Filter BEFORE both Telegram transport and history persistence; otherwise
    # a text-only/deferred pick would be falsely recorded as posted.
    if any(os.getenv(flag) == "1" for flag in (
            "PH_NBA_OWNER_ORIGINALS", "PH_OWNER_APPROVED_ALL_SPORTS",
            "PH_NFL_PREMIUM_CARDS", "PH_NHL_PREMIUM_CARDS")):
        import prop_hunter_image_cards as _owner_cards
        from prop_hunter_image_publication_gate import filter_verified_nba_images
        picks, photo_blocked=filter_verified_nba_images(picks,_owner_cards)
        log.info("Premium image publication preflight: blocked=%d publishable=%d",
                 photo_blocked,len(picks))
        if not picks:
            log.error("No verified premium image cards available; nothing published")
            if not dry_run:
                raise RuntimeError("PROP HUNTER: all qualified cards failed original-image preflight")
            return
    body=build_post(picks)
    print("\n"+body+"\n")
    telegram_message_id = send_telegram(body,dry_run=dry_run,picks=picks)
    if not dry_run:
        if not telegram_message_id:
            # Never let GitHub report a green card run when Telegram delivery failed.
            # Also do not persist phantom "posted" picks, otherwise dedup would hide
            # them from the next successful run.
            log.error("card delivery failed — Telegram returned no complete batch message_id")
            if _LAST_TELEGRAM_CARDS:
                persist_confirmed_telegram_cards(picks,_LAST_TELEGRAM_CARDS)
            raise RuntimeError("PROP HUNTER Telegram delivery failed")
        primary_text=body
        if _LAST_TELEGRAM_CARDS:
            primary_text=str(_LAST_TELEGRAM_CARDS[0].get("text") or body)
        persist(picks, telegram_message_id=telegram_message_id, telegram_text=primary_text,
                telegram_cards=_LAST_TELEGRAM_CARDS)
    log.info("done — %d picks (%d singles)",len(picks),sum(1 for p in picks if p.type=="single"))


# ─────────────────────────────────────────────
# NHL API (aktiv ab Oktober)
# ─────────────────────────────────────────────
NHL_BASE = "https://api-web.nhle.com/v1"

def fetch_nhl_player_gamelogs(player_name: str, num_games: int = 20) -> list:
    """Holt NHL Game Logs via offizielle NHL API (kein Key nötig!)."""
    cache_key = f"nhl_{player_name}"
    if cache_key in _PLAYER_STATS_CACHE:
        return _PLAYER_STATS_CACHE[cache_key]
    try:
        # Spieler suchen
        r = requests.get(f"{NHL_BASE}/player/search?q={player_name.replace(' ','+')}&limit=5",
            headers=HTTP_H, timeout=TIMEOUT)
        if r.status_code != 200: return []
        players = r.json().get("searchResults", {}).get("playerSearchResults", [])
        if not players: return []
        pid = players[0].get("playerId")
        if not pid: return []
        # Game Log der aktuellen Saison
        r2 = requests.get(f"{NHL_BASE}/player/{pid}/game-log/20242025/2",
            headers=HTTP_H, timeout=TIMEOUT)
        if r2.status_code != 200: return []
        games = r2.json().get("gameLog", [])[:num_games]
        result = []
        for g in games:
            result.append({
                "date": str(g.get("gameDate",""))[:10],
                "goals": int(g.get("goals",0) or 0),
                "assists": int(g.get("assists",0) or 0),
                "points": int(g.get("points",0) or 0),
                "shots": int(g.get("shots",0) or 0),
                "toi": str(g.get("toi","0:00")),
                "is_home": g.get("homeRoadFlag","H") == "H",
                "opponent": str(g.get("opponentAbbrev","")),
            })
        _PLAYER_STATS_CACHE[cache_key] = result
        log.info("NHL API: %d game logs für %s", len(result), player_name)
        return result
    except Exception as e:
        log.warning("NHL gamelogs: %s", e)
        return []

# ─────────────────────────────────────────────
# PLAYER PERFORMANCE MODEL (historische Daten)
# ─────────────────────────────────────────────

_PLAYER_STATS_CACHE = {}

def _nba_season_label(start_year: int | None = None) -> str:
    y = YEAR_NBA if start_year is None else int(start_year)
    return f"{y}-{(y+1)%100:02d}"

def fetch_nba_api_gamelogs(player_name: str, num_games: int = 30, include_prior: bool = True) -> list:
    """Current NBA season first; at season start append prior-season games as a controlled prior."""
    try:
        from nba_api.stats.static import players as nba_players
        from nba_api.stats.endpoints import playergamelog
        wanted = norm_name(player_name)
        matches = [p for p in nba_players.get_players() if norm_name(p.get("full_name")) == wanted]
        if not matches:
            matches = [p for p in nba_players.get_players() if wanted in norm_name(p.get("full_name")) or norm_name(p.get("full_name")) in wanted]
        if not matches: return []
        pid = matches[0].get("id")
        seasons = [_nba_season_label()]
        if include_prior: seasons.append(_nba_season_label(YEAR_NBA-1))
        out=[]
        for idx, season in enumerate(seasons):
            try:
                df=playergamelog.PlayerGameLog(player_id=pid,season=season,season_type_all_star="Regular Season",timeout=25).get_data_frames()[0]
            except Exception as exc:
                log.warning("NBA API gamelog %s %s: %s", player_name, season, exc); continue
            for _,g in df.iterrows():
                pts=float(g.get("PTS") or 0); reb=float(g.get("REB") or 0); ast=float(g.get("AST") or 0)
                matchup=str(g.get("MATCHUP") or "")
                out.append({"date":str(g.get("GAME_DATE") or "")[:10],"pts":pts,"reb":reb,"ast":ast,"pra":pts+reb+ast,"pa":pts+ast,"pr":pts+reb,"ra":reb+ast,"fg3m":float(g.get("FG3M") or 0),"blk":float(g.get("BLK") or 0),"stl":float(g.get("STL") or 0),"min":float(g.get("MIN") or 0),"is_home":" vs. " in matchup,"opponent":matchup,"season":season,"prior_season":idx>0})
            # once current season has 10 games, no prior-season prior is needed
            if idx == 0 and len(out) >= 10: break
        out.sort(key=lambda x:x.get("date") or "", reverse=True)
        return out[:num_games]
    except Exception as exc:
        log.warning("NBA API gamelogs error %s: %s", player_name, exc); return []

def fetch_nba_player_gamelogs(player_name: str, num_games: int = 30) -> list:
    """Holt historische NBA Game Logs — nba_api zuerst, balldontlie als Fallback."""
    cache_key = f"nba_gl_{player_name}"
    if cache_key in _PLAYER_STATS_CACHE:
        return _PLAYER_STATS_CACHE[cache_key]
    # Primär: nba_api (offizielle NBA.com Daten)
    result = fetch_nba_api_gamelogs(player_name)
    if result:
        _PLAYER_STATS_CACHE[cache_key] = result[:num_games]
        return result[:num_games]
    h = {"Accept": "application/json"}
    if BDL_KEY: h["Authorization"] = BDL_KEY
    try:
        r = requests.get("https://api.balldontlie.io/v1/players",
            params={"search": player_name, "per_page": 5}, headers=h, timeout=20)
        if r.status_code != 200: return []
        players = r.json().get("data", [])
        if not players: return []
        pid = players[0]["id"]
        r2 = requests.get("https://api.balldontlie.io/v1/stats",
            params=[("player_ids[]", pid),("per_page", num_games),("seasons[]", YEAR_NBA),("seasons[]", YEAR_NBA-1)],
            headers=h, timeout=20)
        if r2.status_code != 200: return []
        games = r2.json().get("data", [])
        result = []
        for g in games:
            try:
                result.append({
                    "date": g.get("game", {}).get("date", "")[:10],
                    "pts": float(g.get("pts") or 0),
                    "reb": float(g.get("reb") or 0),
                    "ast": float(g.get("ast") or 0),
                    "blk": float(g.get("blk") or 0),
                    "stl": float(g.get("stl") or 0),
                    "fg3m": float(g.get("fg3m") or 0),
                    "min": float(str(g.get("min") or "0").split(":")[0]),
                    "opponent": g.get("game", {}).get("visitor_team_id", ""),
                    "is_home": g.get("game", {}).get("home_team_id") == g.get("team", {}).get("id"),
                    "team": g.get("team", {}).get("abbreviation", ""),
                })
            except Exception:
                continue
        _PLAYER_STATS_CACHE[cache_key] = result
        return result
    except Exception as e:
        log.warning("NBA gamelogs error: %s", e)
        return []



def fetch_nhl_player_stats(player_name: str, last_n: int = 20) -> list:
    """Holt NHL Game Logs via offizieller NHL API (kein Key nötig!)."""
    cache_key = f"nhl_gl_{player_name}"
    if cache_key in _PLAYER_STATS_CACHE:
        return _PLAYER_STATS_CACHE[cache_key]
    try:
        # Spieler suchen
        r = requests.get(
            "https://search.d3.nhle.com/api/v1/search",
            params={"q": player_name, "type": "player", "culture": "en-us", "limit": 5},
            headers=HTTP_H, timeout=10)
        if r.status_code != 200: return []
        results = r.json()
        if not results: return []
        pid = results[0].get("playerId")
        if not pid: return []
        # Game Log
        r2 = requests.get(
            f"https://api-web.nhle.com/v1/player/{pid}/game-log/now",
            headers=HTTP_H, timeout=10)
        if r2.status_code != 200: return []
        games = r2.json().get("gameLog", [])[:last_n]
        result = []
        for g in games:
            result.append({
                "date": g.get("gameDate","")[:10],
                "goals": int(g.get("goals",0) or 0),
                "assists": int(g.get("assists",0) or 0),
                "points": int(g.get("points",0) or 0),
                "shots": int(g.get("shots",0) or 0),
                "ppp": int(g.get("powerPlayPoints",0) or 0),
                "toi": g.get("toi","0:00"),
                "is_home": g.get("homeRoadFlag","H") == "H",
                "team": g.get("teamAbbrev",""),
                "opponent": g.get("opponentAbbrev",""),
            })
        _PLAYER_STATS_CACHE[cache_key] = result
        return result
    except Exception as e:
        log.warning("NHL stats error: %s", e)
        return []

def fetch_nhl_player_gamelogs(player_name: str, num_games: int = 20) -> list:
    return fetch_nhl_player_stats(player_name, num_games)

def fetch_mlb_player_gamelogs(player_name: str, num_games: int = 30) -> list:
    """Holt historische MLB Game Logs via MLB StatsAPI."""
    cache_key = f"mlb_gl_{player_name}"
    if cache_key in _PLAYER_STATS_CACHE:
        return _PLAYER_STATS_CACHE[cache_key]
    try:
        import statsapi
        # Spieler ID suchen
        search = statsapi.lookup_player(player_name)
        if not search: return []
        from prop_hunter_mlb_pa import count as measured_count, native_id
        exact = {native_id(x.get("id")) for x in search if norm_name(x.get("fullName") or "") == norm_name(player_name)}
        exact.discard(None)
        if len(exact) != 1: return []
        pid = int(next(iter(exact)))
        # Game Logs der aktuellen Saison
        logs = statsapi.player_stat_data(pid, group="hitting", type="gameLog")
        result = []
        for g in (logs.get("stats", [{}])[0].get("splits", []))[:num_games]:
            try:
                s = g.get("stat", {})
                result.append({
                    "date": g.get("date", "")[:10],
                    "hits": measured_count(s.get("hits")),
                    "hr": measured_count(s.get("homeRuns")),
                    "tb": measured_count(s.get("totalBases")),
                    "rbi": measured_count(s.get("rbi")),
                    "sb": measured_count(s.get("stolenBases")),
                    "pa": measured_count(s.get("plateAppearances")),
                    "game_id": native_id((g.get("game") or {}).get("gamePk") or (g.get("game") or {}).get("id")),
                    "opponent": g.get("opponent", {}).get("name", ""),
                    "is_home": g.get("isHome", False),
                    "team": g.get("team", {}).get("abbreviation", ""),
                })
            except Exception:
                continue
        _PLAYER_STATS_CACHE[cache_key] = result
        return result
    except Exception as e:
        log.warning("MLB gamelogs error: %s", e)
        return []


def save_gamelogs_to_supabase(player: str, sport: str, games: list):
    """Speichert Game Logs in Supabase player_stats Tabelle."""
    sb = _get_sb()
    if not sb or not games: return
    rows = []
    for g in games:
        row = {"player": player, "sport": sport,
               "game_date": g.get("date"), "season": (YEAR_NBA if sport in ("NBA","WNBA") else YEAR_MLB)}
        row.update({k: v for k, v in g.items() if k not in ("date",)})
        rows.append(row)
    try:
        sb.table("player_stats").upsert(rows, on_conflict="player,sport,game_date").execute()
        log.info("Supabase: %d game logs gespeichert für %s", len(rows), player)
    except Exception as e:
        log.warning("Supabase player_stats error: %s", e)


def compute_player_features(games: list, line: float, stat_key: str) -> dict | None:
    """Berechnet ML-Features aus historischen Game Logs."""
    if len(games) < 5: return None
    import math
    vals = []
    for g in games[:15]:
        raw = g.get(stat_key)
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value >= 0:
            vals.append(value)
    if len(vals) < 5: return None
    l5  = vals[:5];  l10 = vals[:10]; l15 = vals[:15]
    hit_rate_l5  = sum(1 for v in l5  if v > line) / len(l5)
    hit_rate_l10 = sum(1 for v in l10 if v > line) / len(l10) if l10 else 0
    hit_rate_l15 = sum(1 for v in l15 if v > line) / len(l15) if l15 else 0
    avg_l5  = sum(l5)  / len(l5)
    avg_l10 = sum(l10) / len(l10) if l10 else avg_l5
    streak = 0
    for v in l5:
        if v > line: streak += 1
        else: break
    # Use the same validated, recent 15-game window for venue splits.
    valid_games = []
    for g in games[:15]:
        try:
            v = float(g.get(stat_key))
        except (TypeError, ValueError):
            continue
        if math.isfinite(v) and v >= 0:
            valid_games.append((g, v))
    home_vals = [v for g, v in valid_games if g.get("is_home") is True]
    away_vals = [v for g, v in valid_games if g.get("is_home") is False]
    home_hit_rate = sum(v > line for v in home_vals) / len(home_vals) if home_vals else hit_rate_l10
    away_hit_rate = sum(v > line for v in away_vals) / len(away_vals) if away_vals else hit_rate_l10
    location_adj = (home_hit_rate - away_hit_rate) if home_vals and away_vals else 0.0
    return {
        "hit_rate_l5": hit_rate_l5, "hit_rate_l10": hit_rate_l10,
        "hit_rate_l15": hit_rate_l15, "avg_l5": avg_l5, "avg_l10": avg_l10,
        "streak": streak, "home_hit_rate": home_hit_rate,
        "away_hit_rate": away_hit_rate,
        "location_adj": location_adj,
        "line_vs_avg": avg_l10 - line,
    }


def player_ml_probability(player: str, sport: str, market: str,
                           line: float, direction: str = "over") -> float | None:
    """
    Hauptfunktion: berechnet ML-Wahrscheinlichkeit für einen Player Prop.
    Gibt None zurück wenn zu wenig Daten.
    """
    # This legacy direct fallback uses only NBA endpoints (including fuzzy
    # NBA name lookup). WNBA may use its own measured DB form, never NBA data.
    if str(sport or "").strip().upper() == "WNBA":
        return None

    # Stat Key aus Markt ableiten
    STAT_MAP = {
        # MLB
        "hits": "hits", "home run": "hr", "total bases": "tb",
        "rbi": "rbi", "stolen base": "sb", "strikeout": "k_pitcher",
        # NBA/WNBA
        "points": "pts", "rebounds": "reb", "assists": "ast",
        "pra": "pra", "points+assists": "pa", "points+rebounds": "pr", "pa": "pa", "pr": "pr",
        "3pm": "fg3m", "3-pt": "fg3m", "blocks": "blk", "steals": "stl",
        "rebounds+assists": "ra",
        # NHL
        "shots on goal": "shots", "goals": "goals",
        "power play": "ppp", "nhl assists": "assists",
        "nhl points": "points",
    }
    stat_key = None
    market_lower = market.lower()
    for k, v in STAT_MAP.items():
        if k in market_lower:
            stat_key = v
            break
    if not stat_key: return None

    # Game Logs laden
    if sport == "NBA":
        # nba_api zuerst (direkter NBA.com), dann balldontlie als Fallback
        games = fetch_nba_api_gamelogs(player) or fetch_nba_player_gamelogs(player)
    elif sport == "MLB":
        games = fetch_mlb_player_gamelogs(player)
        if stat_key in {"hits", "hr", "tb", "rbi"}:
            from prop_hunter_mlb_pa import count as measured_count
            # This fallback is also used by live prediction. Never let a thin
            # or unknown PA window restore evidence rejected by DB enrichment.
            ordered = sorted(games, key=lambda row: str(row.get("date") or ""), reverse=True)
            measured, ids, days = [], set(), set()
            for row in ordered:
                if not row.get("game_id") or not row.get("date") or row["game_id"] in ids or row["date"] in days:
                    return None
                ids.add(row["game_id"])
                days.add(row["date"])
                pa = measured_count(row.get("pa"))
                if pa == 0:
                    continue
                if pa is None or measured_count(row.get(stat_key)) is None:
                    return None
                measured.append(row)
                if len(measured) == 15: break
            if len(measured) != 15: return None
            games = measured
    else:
        return None

    if len(games) < 5: return None

    # Features berechnen
    feats = compute_player_features(games, line, stat_key)
    if not feats: return None

    # Einfaches gewichtetes Modell (kein Training nötig — direkte Heuristik)
    # Gewichtung: L5 Hit Rate 40%, L10 Hit Rate 35%, L15 Hit Rate 15%, Streak 10%
    location_adj = feats.get("location_adj", 0)
    prob = (0.40 * feats["hit_rate_l5"] +
            0.35 * feats["hit_rate_l10"] +
            0.15 * feats["hit_rate_l15"] +
            0.10 * min(feats["streak"] / 5, 1.0))
    # location_adj already reflects home-vs-away split; apply conservatively.
    prob += location_adj * 0.15

    # Bonus/Malus für Linie vs Durchschnitt
    if feats["line_vs_avg"] > 3: prob += 0.05   # Average above line: conservative bonus
    if feats["line_vs_avg"] < -3: prob -= 0.05  # Average below line: conservative penalty

    prob = max(0.0, min(1.0, prob))
    if direction == "under":
        prob = 1 - prob

    # In Supabase speichern für Tracking
    sb = _get_sb()
    if sb:
        try:
            sb.table("ml_predictions").insert({
                "player": player, "sport": sport, "market": market,
                "line": line, "direction": direction,
                "ml_prob": round(prob, 3),
            }).execute()
        except Exception:
            pass

    log.info("Player ML [%s %s %s @%.1f]: %.1f%%", sport, player, market, line, prob*100)
    return round(prob, 3)

if __name__=="__main__":
    import argparse,sys
    parser=argparse.ArgumentParser(description=f"PROP HUNTER {PH_RUNTIME_VERSION}")
    parser.add_argument("--dry-run",action="store_true")
    parser.add_argument("--sport",choices=["mlb","nba","wnba","nfl","nhl","ncaab","ncaaf","euroleague"])
    parser.add_argument("-v","--verbose",action="store_true")
    parser.add_argument("--train-ml",action="store_true",help="train ML model from picks_history.json and exit")
    args=parser.parse_args()
    if args.train_ml:
        if args.verbose: setup_logging(logging.DEBUG)
        result = train_ml_model()
        if result:
            log.info("✅ ML Training fertig: n=%d AUC=%.3f", result["n_samples"], result["auc"])
        else:
            log.info("❌ ML Training nicht möglich (zu wenig Daten oder sklearn fehlt)")
        raise SystemExit(0)
    if args.verbose: setup_logging(logging.DEBUG)
    run(dry_run=args.dry_run,sport_filter=args.sport)

