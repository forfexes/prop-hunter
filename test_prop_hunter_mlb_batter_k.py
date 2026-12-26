"""Offline actual MLB pending-group routing and batting settlement for explicit K only."""
import os
import unittest
from unittest.mock import patch

import prop_hunter_mlb_pa as PA
import prop_hunter_results_mlb as R
import prop_hunter_settler as S
import prophunter_results as PR

_HTTP_GUARD = patch('requests.adapters.HTTPAdapter.send', side_effect=AssertionError('offline MLB K test -- HTTP forbidden'))

def setUpModule():
    _HTTP_GUARD.start()

def tearDownModule():
    _HTTP_GUARD.stop()

NAME="Test Batter"
GID="849803"
DAY="2024-10-27"

def pick(market):
    return dict(player_name=NAME, player=NAME, market=market, league="MLB",sport="MLB",
                status="pending",game_id=GID,date=DAY,direction="over",line=0.5,id=1)

def split(pa=4,k=0):
    return dict(date=DAY, game={"gamePk":int(GID)}, player={"id":656775},
                team={"abbreviation":"TB"}, opponent={"abbreviation":"MIL"},
                stat={"plateAppearances":pa,"strikeOuts":k})

class BatterStrikeouts(unittest.TestCase):
    def test_explicit_aliases_agree_in_routing_and_settlement(self):
        for market in ("Batter Strikeouts","batter_strikeouts","strikeouts_batter"):
            with self.subTest(market=market), patch.object(R,"select_pick_rows",return_value=[pick(market)]):
                self.assertEqual(R.pending_player_groups(),[(NAME,{"hitting"})])
                self.assertEqual(S.detect_stat(market),"strikeouts_batter")

    def test_pitcher_and_unqualified_do_not_become_batter(self):
        for market in ("Pitcher Strikeouts","Strikeouts","pitcher_strikeouts"):
            with self.subTest(market=market), patch.object(R,"select_pick_rows",return_value=[pick(market)]):
                self.assertEqual(R.pending_player_groups(),[(NAME,{"pitching"})])
                self.assertNotEqual(S.detect_stat(market),"strikeouts_batter")

    def test_no_period_combo_or_partial_alias_guess(self):
        for market in ("Batter Strikeouts 1st Inning","Batter Strikeouts First Inning",
                       "Batter Strikeouts + Hits","Batter Strikeouts Over 1.5 Under 4.5",
                       "Player strikeouts","K","batter","Batter Strikeouts Season"):
            with self.subTest(market=market):
                self.assertFalse(PA.explicit_batter_strikeouts(market))
                self.assertNotEqual(S.detect_stat(market),"strikeouts_batter")

    def test_authoritative_source_market_resolves_ordinary_display(self):
        for display in ("Strikeouts","Total Strikeouts","Batter Strikeouts Over 1.5","TB Batter Strikeouts Over 1.5"):
            p = dict(pick(display),source_market="batter_strikeouts")
            with self.subTest(display=display), patch.object(R,"select_pick_rows",return_value=[p]):
                self.assertEqual(PA.batter_k_scope(p),"batter")
                self.assertEqual(R.pending_player_groups(),[(NAME,{"hitting"})])
            row=R.parse_hitting(NAME,split(k=2),"2024")
            with patch.object(S,"load_picks",return_value=[p]), \
                 patch.object(S,"_load_relevant_gamelogs",return_value=[row]), \
                 patch.object(S,"learn_aliases",return_value={}),patch.object(S,"safe_json_write"), \
                 patch.object(S,"persist_settlements") as write:
                S.main()
            self.assertEqual(write.call_args.args[0][0]["stat_key"],"strikeouts_batter")

    def test_explicit_conflicting_or_unsupported_markets_never_fetch_or_grade(self):
        cases = [
            ("pitcher_strikeouts","Batter Strikeouts"),
            ("batter_strikeouts","Pitcher Strikeouts"),
            ("Strikeouts","Batter Strikeouts"),
            ("batter_strikeouts","Batter Strikeouts First Inning"),
            ("batter_strikeouts","Batter Strikeouts + Hits"),
            ("batter_strikeouts","Batter Hits"),
            ("batter_strikeouts","Hits"),
            ("batter_strikeouts","Home Runs"),
            ("batter_strikeouts","Walks"),
            ("batter_strikeouts","Hits Over 1.5"),
            ("batter_strikeouts","Batter Strikeouts Over 1.5 Under 4.5"),
            (None,"Batter Strikeouts Over 1.5"),
            (None,"Batter and Pitcher Strikeouts"),
        ]
        for source,display in cases:
            p=dict(pick(display),source_market=source)
            with self.subTest(source=source,display=display), \
                 patch.object(R,"select_pick_rows",return_value=[p]):
                self.assertEqual(PA.batter_k_scope(p),"blocked")
                self.assertEqual(R.pending_player_groups(),[])
            row=R.parse_hitting(NAME,split(k=2),"2024")
            with patch.object(S,"load_picks",return_value=[p]), \
                 patch.object(S,"_load_relevant_gamelogs",return_value=[row]), \
                 patch.object(S,"learn_aliases",return_value={}),patch.object(S,"safe_json_write"), \
                 patch.object(S,"persist_settlements") as write:
                S.main()
            self.assertEqual(write.call_args.args[0],[])
            rr=dict(pick_raw=p,league="MLB",result_raw=row,game_id=GID,result="win",actual_value=2)
            self.assertFalse(PR._mlb_pa_result_still_proven(rr))
            self.assertIsNone(PR._match_result(p,{},{}))
            self.assertIsNone(PR._match_actual_stat(p,{}))

    def test_actual_collector_directs_existing_fetch_to_hitting_only(self):
        with patch.dict(os.environ,{"PH_MLB_RESULTS_LOOKBACK_DAYS":"0","MLB_SEASON":"2024"}), \
             patch.object(R,"select_pick_rows",return_value=[pick("batter_strikeouts")]), \
             patch.object(R,"find_player",return_value={"id":656775,"fullName":NAME}), \
             patch.object(R,"fetch_gamelog",return_value=[split(k=2)]) as fetch, \
             patch.object(R,"safe_json_write"),patch.object(R,"upsert_rows") as save:
            R.main()
        self.assertEqual(len(fetch.call_args_list),2)
        self.assertTrue(all(call.args[1]=="hitting" for call in fetch.call_args_list))
        rows=save.call_args.args[1]
        self.assertEqual(len(rows),1)
        self.assertEqual(PA.evidence(rows[0]),("656775",GID,4))
        self.assertEqual(S.stat_value(rows[0],S.detect_stat("batter_strikeouts")),2)

    def test_actual_stat_value_measured_zero_and_missing_PA(self):
        stat=S.detect_stat("Batter Strikeouts")
        for pa,k,wanted in ((4,0,"loss"),(4,2,"win"),(0,0,"no_result"),(None,0,"no_result"),(4,None,"no_result"),(1,2,"no_result")):
            with self.subTest(pa=pa,k=k):
                row=R.parse_hitting(NAME,split(pa,k),"2024")
                self.assertEqual(S.result_for_value(S.stat_value(row,stat),.5,"over"),wanted)
        row=R.parse_hitting(NAME,split(),"2024")
        row["strikeouts_batter"]=2
        self.assertIsNone(S.stat_value(row,stat))
        self.assertIsNone(S.stat_value({"league":"MLB","strikeouts_batter":0},stat))
        row=R.parse_hitting(NAME,split(),"2024")
        row["raw"]["split"]["player"]["id"]=None
        self.assertIsNone(S.stat_value(row,stat))

    def test_actual_settler_grades_only_proven_batter_appearance(self):
        for pa,wins in ((4,"win"),(0,None),(None,None)):
            p=pick("batter_strikeouts")
            row=R.parse_hitting(NAME,split(pa,2),"2024")
            with self.subTest(pa=pa), \
                 patch.object(S,"load_picks",return_value=[p]), \
                 patch.object(S,"_load_relevant_gamelogs",return_value=[row]), \
                 patch.object(S,"learn_aliases",return_value={}), \
                 patch.object(S,"safe_json_write"),patch.object(S,"persist_settlements") as write:
                S.main()
            settled=write.call_args.args[0]
            if wins is None:
                self.assertEqual(settled,[])
            else:
                self.assertEqual(len(settled),1)
                self.assertEqual((settled[0]["result"],settled[0]["stat_key"],settled[0]["actual_value"]),
                                 (wins,"strikeouts_batter",2))

if __name__=="__main__":unittest.main()
