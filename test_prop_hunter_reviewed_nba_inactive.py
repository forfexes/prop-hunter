"""Offline regression of the exact production settler entry point; no external calls."""
import ast
import re
import sys
import typing
from datetime import datetime, timezone, timedelta
from pathlib import Path
from types import SimpleNamespace
import pytest

TREE = ast.parse(Path(__file__).with_name("prop_hunter_settler.py").read_text())
NAMES = {"unsupported_interception_market", "detect_stat", "side_of_pick", "line_of_pick", "result_for_value",
         "_date_only", "_pick_commence_dt", "_pick_ready_for_settlement",
         "_reviewed_george_dnd", "main", "persist_settlements", "mark_source_pick_settled",
         "_nba_accumulator_legs"}
class Fixed(datetime):
    @classmethod
    def now(cls, tz=None): return datetime(2026,12,27,tzinfo=timezone.utc)

def num(x, default=None):
    try: return float(x)
    except (ValueError,TypeError): return default

@pytest.fixture(params=[
    (2437, "Tyler Herro", "points", 17.5, "34976406", "Milwaukee Bucks @ San Antonio Spurs",
     "2026-12-22T01:00:00+00:00", "0022600417", "MILSAS", "Inactive"),
    (2439, "Darius Garland", "assists", 6.5, "34975441", "Denver Nuggets @ Los Angeles Clippers",
     "2026-12-22T03:30:00+00:00", "0022600419", "DENLAC", "Inactive (rest)"),
])
def subject(request):
    i,name,stat,line,event,game,start,nba,book,participation = request.param
    return dict(id=i, date="2026-12-21", sent_date="2026-12-21", pick_type="single", sport="NBA",
                league="NBA", player_name=name, market=f"{stat} Over {line}", line=line,
                dedup_key=f"{name.lower()}|{stat} over {line}|{line}|over",side="over",status="pending",
                source_game_id=event,event_id=event,game_id=event,_source_table="prop_hunter_picks",
                _source_tables=["prop_hunter_picks"],odds=1.77,stake=1.0,
                raw=dict(source_event_id=event,game=game,commence_time=start)), nba, book, participation

def run(pick, monkeypatch, fail_upsert=False):
    out, db = [], []
    monkeypatch.setitem(sys.modules,"prop_hunter_mlb_pa",SimpleNamespace(
        explicit_batter_strikeouts=lambda _:False, batter_k_scope=lambda _:None))
    class DB:
        def table(self, name):
            self.name, self.filters = name, []
            return self
        def upsert(self, batch, **kwargs):
            assert self.name == "prop_hunter_results" and kwargs == {"on_conflict":"result_id"}
            self.pending = ("upsert",batch)
            return self
        def update(self,payload):
            assert self.name == "prop_hunter_picks"
            self.pending = ("update",payload)
            return self
        def eq(self,k,v):
            self.filters.append((k,v))
            return self
        def execute(self):
            if fail_upsert and self.pending[0]=="upsert": raise RuntimeError("offline write failure")
            db.append((*self.pending,self.filters))
    env = dict(vars(typing), os=SimpleNamespace(getenv=lambda *a:None), datetime=Fixed,
               timezone=timezone,timedelta=timedelta,re=re,norm_name=lambda x:x.lower(),
               to_float=num,norm_market=lambda x:str(x).lower(),MARKET_STAT_MAP={
                   "points":"points","assists":"assists","blocks":"blocks"},load_picks=lambda:[pick],
               _load_relevant_gamelogs=lambda _:[],learn_aliases=lambda _: {},
               build_log_index=lambda _: {},find_gamelog=lambda *a,**k:None,
               pick_id=lambda p:p["id"],hash_key=lambda *a:repr(a),now_iso=lambda:"verified",
               OUT="mock",safe_json_write=lambda _,batch:out.extend(batch),log=lambda *_:None,
               supabase_client=DB,warn=lambda *_:None)
    exec(compile(ast.Module(body=[n for n in TREE.body if isinstance(n,ast.FunctionDef)
                                  and n.name in NAMES],type_ignores=[]),"settler-entry","exec"),env)
    if fail_upsert:
        with pytest.raises(RuntimeError,match="offline write failure"): env["main"]()
    else: env["main"]()
    return out,db

def test_exact_reviewed_original(subject,monkeypatch):
    p,nba,book,participation=subject
    out,db=run(p,monkeypatch)
    assert len(out)==1
    row=out[0]
    assert row["result"]=="void" and row["actual_value"] is None and row["game_id"]==nba
    assert row["result_raw"]=={"league":"NBA","player_name":p["player_name"],"game_id":nba,
                              "source":"official_nba_final_book","participation":participation,
                              "official_url":f"https://statsdmz.nba.com/pdfs/20261221/20261221_{book}_book.pdf"}
    assert db==[("upsert",[row],[]),("update",{"result":"void","status":"void","profit":0.0,"profit_units":0.0},
                                    [("id",p["id"]),("date",p["date"]),("sent_date",p["date"]),
                                     ("dedup_key",p["dedup_key"]),("source_game_id",p["source_game_id"]),
                                     ("event_id",p["event_id"]),("game_id",p["game_id"]),
                                     ("status","pending"),("result","pending")])]
    _,failed=run(p,monkeypatch,fail_upsert=True)
    assert failed==[]

def test_no_cross_ticket_or_missing_stat_dnp(subject,monkeypatch):
    p,*_=subject
    for changes in [dict(id=999),dict(date="2026-12-20"),dict(sent_date="2026-12-20"),
                    dict(dedup_key="wrong"),dict(pick_type="combo"),dict(legs=[1]),
                    dict(leg_details=[1]),dict(sport="WNBA"),dict(league="WNBA"),
                    dict(player="someone else"),dict(player_name="someone else"),
                    dict(source_game_id="wrong"),dict(event_id="wrong"),dict(game_id="wrong"),
                    dict(game="wrong @ game"),dict(line=1.5),dict(side="under"),
                    dict(direction="under"),dict(market="Other Over 17.5"),dict(quote_invalidated=True),
                    dict(settlement_invalidated=True),dict(_reporter_only=True),dict(odds=1.78),dict(stake=2),
                    dict(stake=True),dict(_source_table="prop_picks"),dict(_source_tables=["prop_hunter_picks","prop_picks"]),
                    dict(commence_time="2026-12-21T00:00:00Z"),
                    dict(raw=dict(p["raw"],quote_invalidated=True)),dict(quality_invalidated=True),
                    dict(features=dict(quality_invalidated=True)),dict(features=dict(source_event_id="wrong")),
                    dict(features=dict(commence_time="2026-12-22T04:30:00+00:00")),dict(prop_line=1.5),dict(selection="other"),
                    dict(raw=dict(p["raw"],source_event_id="wrong")),
                    dict(raw=dict(p["raw"],game="wrong @ game")),
                    dict(raw=dict(p["raw"],commence_time="2026-12-21T00:00:00Z"))]:
        out,db=run(p|changes,monkeypatch)
        assert not out and not db,changes
