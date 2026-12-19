import ast,re,typing
from datetime import datetime,timezone,timedelta
from pathlib import Path
src=Path(__file__).with_name('prop_hunter_settler.py').read_text()
m=ast.parse(src)
names={'detect_stat','side_of_pick','line_of_pick','result_for_value','_date_only','_pick_commence_dt','_pick_ready_for_settlement','_reviewed_george_dnd','main','persist_settlements','_nba_accumulator_legs'}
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
