import ast,re,typing
from datetime import datetime,timezone,timedelta
from pathlib import Path
src=Path(__file__).with_name('prop_hunter_settler.py').read_text()
m=ast.parse(src)
names={'unsupported_interception_market','detect_stat','side_of_pick','line_of_pick','result_for_value','_date_only','_pick_commence_dt','_pick_ready_for_settlement','_reviewed_george_dnd','main','persist_settlements','_nba_accumulator_legs'}
class Fixed(datetime):
 @classmethod
 def now(cls, tz=None): return datetime(2026,12,19,tzinfo=timezone.utc)
def _assert_case(pick, expect):
 out=[]
 env=dict(vars(typing),os=__import__('types').SimpleNamespace(getenv=lambda *a:None),datetime=Fixed,timezone=timezone,timedelta=timedelta,re=re,norm_name=lambda x:x.lower(),to_float=float,norm_market=lambda x:str(x).lower(),MARKET_STAT_MAP={'blocks':'blocks'},load_picks=lambda:[pick],_load_relevant_gamelogs=lambda x:[],learn_aliases=lambda x:{},build_log_index=lambda x:{},find_gamelog=lambda *a,**k:None,_espn_fallback_gamelog=lambda *a:None,pick_id=lambda p:p['id'],hash_key=lambda *a:repr(a),now_iso=lambda:'verified',OUT='mock',safe_json_write=lambda _, batch:out.extend(batch),persist_settlements=out.extend,log=lambda *_:None)
 exec(compile(ast.Module(body=[n for n in m.body if isinstance(n,ast.FunctionDef) and n.name in names],type_ignores=[]),'tested-entry','exec'),env)
 recorded=[]
 class DB:
  def table(self, name):
   assert name == 'prop_hunter_results'
   return self
  def upsert(self, batch, **kwargs):
   assert kwargs == {'on_conflict':'result_id'}
   recorded.extend(batch)
   return self
  def execute(self): return None
 env.update(supabase_client=DB,mark_source_pick_settled=lambda *args: recorded.append(args))
 env['main']()
 if out: assert recorded == [out[0],(pick,'void')]
 else: assert recorded == []
 assert len(out)==expect,out
 if out: assert out[0]['result']=='void' and out[0]['actual_value'] is None and out[0]['game_id']=='0022600368',out
def test_reviewed_george_dnd():
    p=dict(id=2284,sent_date='2026-12-16',dedup_key='paul george|blocks under 1.5|1.5|under',league='NBA',pick_type='single',player_name='Paul George',status='pending',game_id='1028754357',market='blocks Under 1.5',line=1.5,side='under',raw=dict(game='Washington Wizards @ Boston Celtics',source_event_id='1028754357',commence_time='2026-12-17T00:00:00Z'))
    _assert_case(p,1)
    for mut in [dict(sent_date='2026-12-17'),dict(dedup_key='wrong'),dict(game='Wrong Game'),dict(id=2285),dict(game_id='different'),dict(league='WNBA'),dict(player_name='Someone Else'),dict(pick_type='builder'),dict(legs=[1]),dict(line=0.5),dict(side='over'),dict(raw=dict(p['raw'],game='Wrong Game')),dict(raw=dict(p['raw'],commence_time='2026-12-18T00:00:00Z'))]:_assert_case(p|mut,0)

if __name__ == "__main__":
    test_reviewed_george_dnd()
    print("14 cases PASS")


def test_reviewed_dnd_reporter_uses_only_original_message():
    import sys
    from types import SimpleNamespace
    src = Path(__file__).with_name("prophunter_results.py").read_text()
    names = {"_norm", "_to_float", "_result_status", "_profit_for", "_reviewed_george_card_proof",
             "_merge_single", "_status_icon", "_decorate_card", "_card_visual_text", "_edit_card_settlement"}
    result_raw = {"league": "NBA", "player_name": "Paul George", "game_id": "0022600368",
                  "source": "official_nba_final_book", "participation": "DND"}
    p = {"dedup_key": "paul george|blocks under 1.5|1.5|under", "date": "2026-12-16",
         "player": "Paul George", "market": "blocks Under 1.5"}
    pick_raw = dict(p)
    result = dict(result="void", result_raw=result_raw, pick_raw=pick_raw, game_id="0022600368", actual_value=None)
    calls = []
    m = ast.parse(src)
    ctx = dict(vars(typing), re=re, CLOSED={"void"}, _settlement_ready_time=lambda _: True,
               _decorate_single=lambda *a: False, _decorate_combo=lambda *a: False,
               _skip_unproven_historical_caption=lambda *a: False, _nfl_nhl_card_leagues=lambda _: False,
               _edit_message=lambda *a, **k: calls.append((a, k)), _card_pick=lambda *a: p)
    exec(compile(ast.Module(body=[n for n in m.body if isinstance(n, ast.FunctionDef) and n.name in names],
                            type_ignores=[]), "reporter-entry", "exec"), ctx)
    old = sys.modules.get("prop_hunter_settler")
    sys.modules["prop_hunter_settler"] = SimpleNamespace(_reviewed_george_dnd=lambda value: result_raw if value == pick_raw else None)
    try:
        assert ctx["_merge_single"](p, result)
        card = dict(text="Paul George\nBlocks Under 1.5", message_id=3244, media_type="photo",
                    image_pick={"image_template_version": "existing"}, chat_id="-1003861013124", pick_keys=[p["dedup_key"]])
        rendered = ctx["_card_visual_text"](card, [p], [])
        assert rendered.endswith("Nicht eingesetzt · Void · 0.00u")
        ctx["_edit_card_settlement"](card, rendered, p, set())
        assert calls == [((3244, rendered, "-1003861013124"), {"image_pick": card["image_pick"]})]
        assert ctx["_card_visual_text"](dict(card, message_id=3245), [p], []) is None
        assert ctx["_card_visual_text"](dict(card, chat_id="-999"), [p], []) is None
        ctx["_edit_card_settlement"](dict(card, chat_id="-999"), rendered, p, set())
        assert len(calls) == 1
        assert ctx["_card_visual_text"](dict(card, image_pick=None), [p], []) is None
        assert ctx["_merge_single"](p, dict(result, result_raw=dict(result_raw, source="unverified")))
        assert ctx["_card_visual_text"](card, [p], []) is None
    finally:
        if old is None:
            sys.modules.pop("prop_hunter_settler", None)
        else:
            sys.modules["prop_hunter_settler"] = old
