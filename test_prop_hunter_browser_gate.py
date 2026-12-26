"""Offline actual gather entrypoint regression; never import live runner globals."""
import ast
import os
from pathlib import Path
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

TREE = ast.parse(Path(__file__).with_name("prophunter_core_1391.py").read_text(encoding="utf-8"))
TARGETS = {"gather", "gather_propcruncher_fallback"}
NODES = [node for node in TREE.body if isinstance(node,ast.FunctionDef) and node.name in TARGETS]
assert len(NODES) == len(TARGETS)
MODULE = compile(ast.Module(body=NODES,type_ignores=[]),"offline_gather","exec")

def runner(enabled, *, browser_rows=None, snapshots=None, pickem=None):
    marker = SimpleNamespace(player="Offline Player",market="points")
    log = Mock()
    ns = dict(os=os,PLAYWRIGHT=enabled,log=log,
              load_cache=Mock(return_value={}),_all_keys_dead=lambda:True,SPORTS={},
              ODDSPAPI_KEY="",SPORTSGAMEODDS_KEY="",BALLDONTLIE_KEY="",
              fetch_propcruncher_as_props=Mock(return_value=browser_rows or []),
              fetch_prizepicks_props=Mock(return_value=pickem or []),
              fetch_underdog_props=Mock(return_value=[]),
              fetch_snapshot_props=Mock(return_value=snapshots or []),
              Prop=SimpleNamespace)
    for name in ("enrich_propsmadness","enrich_propcruncher","enrich_injuries","enrich_matchup",
                 "enrich_commence","enrich_fpp_nhl","enrich_bdl_props","enrich_datastreak",
                 "enrich_oddspedia","enrich_statz","enrich_gamelogs_fairprob","_late_enrich"):
        ns[name]=Mock(side_effect=lambda props:props)
    exec(MODULE,ns)
    return ns,marker

class TestDisabledBrowser(unittest.TestCase):
    def test_intentionally_disabled_keeps_pickem_fallback(self):
        marker=SimpleNamespace(player="Offline Player",market="points")
        ns,_=runner(False,pickem=[marker])
        with patch.dict(os.environ,{"PH_BROWSER_ENABLED":"0","PH_STATZ_ENABLED":"0"},clear=False):
            self.assertEqual(ns["gather"]("NBA"),[marker])
        ns["fetch_propcruncher_as_props"].assert_not_called()
        self.assertEqual([call.args for call in ns["fetch_prizepicks_props"].call_args_list],[("NBA",),("WNBA",)])
        ns["fetch_underdog_props"].assert_called_once_with("NBA")
        self.assertIn(("ProCruncher browser fallback skipped: %s","browser_disabled"),
                      [call.args for call in ns["log"].info.call_args_list])
        self.assertNotIn(("ProCruncher Fallback aktiviert",),
                         [call.args for call in ns["log"].info.call_args_list])
    def test_requested_but_dependency_unavailable_keeps_snapshot(self):
        marker=SimpleNamespace(player="Snapshot Player",market="rebounds")
        ns,_=runner(False,snapshots=[marker])
        with patch.dict(os.environ,{"PH_BROWSER_ENABLED":"1","PH_STATZ_ENABLED":"0"},clear=False):
            self.assertEqual(ns["gather"]("NBA"),[marker])
        ns["fetch_propcruncher_as_props"].assert_not_called()
        self.assertEqual([call.args for call in ns["fetch_prizepicks_props"].call_args_list],[("NBA",),("WNBA",)])
        ns["fetch_snapshot_props"].assert_called_once_with("NBA")
        self.assertIn(("ProCruncher browser fallback skipped: %s","playwright_unavailable"),
                      [call.args for call in ns["log"].info.call_args_list])
    def test_explicit_optin_preserves_synthetic_source_flags(self):
        raw=dict(player="Offline Player",market="points",odds=2.0,line=10.5,
                 sport="NBA",direction="over",grade="S",emoji="B")
        ns,_=runner(True,browser_rows=[raw])
        with patch.dict(os.environ,{"PH_BROWSER_ENABLED":"1","PH_STATZ_ENABLED":"0"},clear=False):
            result=ns["gather"]("NBA")
        ns["fetch_propcruncher_as_props"].assert_called_once_with("NBA")
        ns["fetch_prizepicks_props"].assert_not_called()
        self.assertEqual(len(result),1)
        self.assertEqual(result[0].features,{"pc_grade":"S","odds_observed":False,
                                            "price_type":"synthetic","source":"propcruncher"})
        self.assertIn(("ProCruncher Fallback aktiviert",),
                      [call.args for call in ns["log"].info.call_args_list])
    def test_disabled_all_sports_one_reason(self):
        ns,_=runner(False)
        with patch.dict(os.environ,{"PH_BROWSER_ENABLED":"0"},clear=False):
            self.assertEqual(ns["gather_propcruncher_fallback"](),[])
        ns["fetch_propcruncher_as_props"].assert_not_called()
        self.assertEqual(ns["log"].info.call_count,1)

if __name__=="__main__":
    unittest.main()
