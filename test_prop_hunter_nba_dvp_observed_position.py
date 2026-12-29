"""Offline regressions: HTML fixtures are synthetic; no network or source marker assumed."""
import unittest
from datetime import date
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path
import json
from prop_hunter_nba_dvp_scraper import parse_page, collect, POSITIONS, TEAM_CODES
from prop_hunter_nba_context_sources import DVP_POSITION_BASIS, observed_dvp
from prop_hunter_nba_live_context import attach_verified_nba_context

DAY=date(2026,12,29)

def html(position=None, table_position=None, shift=0, season="2026-2027"):
    cols="<th>POS</th>" if position is not None else ""
    attr=f' data-position="{table_position}"' if table_position is not None else ""
    position_cell=f"<td>{position}</td>" if position is not None else ""
    rows="".join(f"<tr><td>{team} Example</td>{position_cell}<td>15</td><td>{24.5+shift}</td><td>8.2</td><td>5.4</td><td>2.5</td></tr>" for team in sorted(TEAM_CODES))
    return (f"<html><h1>FanDuel NBA Defense Vs. Position | {season}</h1>"
            f"<table{attr}><thead><tr><th>TEAM</th>{cols}<th>GP</th><th>PTS</th><th>REB</th><th>AST</th><th>3PM</th></tr></thead><tbody>{rows}</tbody></table></html>")

class PositionEvidenceTests(unittest.TestCase):
    def test_generic_table_cannot_assign_any_position(self):
        for position in POSITIONS:
            with self.subTest(position=position), self.assertRaises(ValueError):
                parse_page(html(),position=position,day=DAY)
    def test_wrong_and_ambiguous_positions_rejected(self):
        for body in (html("SG"),html("PG/SG"),html("PG","SG"),html(table_position="SG"),html("PG",season="2025-2026")):
            with self.subTest(body=body[:100]), self.assertRaises(ValueError):
                parse_page(body,position="PG",day=DAY)
    def test_explicit_position_controls(self):
        for body in (html("PG"),html(table_position="PG"),html("PG","PG")):
            with self.subTest(body=body[:100]):
                rows=parse_page(body,position="PG",day=DAY)
                self.assertEqual(len(rows),120)
                self.assertEqual({row["position"] for row in rows},{"PG"})
    def test_same_values_across_positions_fail(self):
        class Session:
            def get(self,url,params,headers,timeout):
                return SimpleNamespace(text=html(params["position"]),raise_for_status=lambda:None)
        with self.assertRaises(ValueError):
            collect(day=DAY,session=Session(),delay_seconds=0)
    def test_collect_marks_only_validated_output(self):
        class Session:
            def get(self,url,params,headers,timeout):
                pos=params["position"]
                return SimpleNamespace(text=html(pos,shift=POSITIONS.index(pos)),raise_for_status=lambda:None)
        data=collect(day=DAY,session=Session(),delay_seconds=0)
        self.assertEqual(len(data["rows"]),600)
        self.assertEqual(data["position_basis"],DVP_POSITION_BASIS)
        self.assertIs(data["model_ready"],False)
        self.assertTrue(all(r["position_basis"]==DVP_POSITION_BASIS and r["model_ready"] is False for r in data["rows"]))

class ContextTests(unittest.TestCase):
    def attach(self,market="Rebounds Over 5.5",season="2026-27",doc_season="2026-27",row_basis=DVP_POSITION_BASIS,doc_basis=DVP_POSITION_BASIS,position_key="verified_position"):
        p=SimpleNamespace(sport="NBA",home="Boston Celtics",away="Atlanta Hawks",market=market,probability=.6,odds=1.85,features={"player_team":"Boston Celtics",position_key:"PG","fair_prob":.62})
        rows=[dict(source="fantasypros_dvp",opponent_team="ATL",position="PG",stat=stat,allowed_per_game=8.2,games=15,season=season,observed_on=DAY.isoformat(),position_basis=row_basis) for stat in ("points","rebounds","assists","threes")]
        with patch.object(Path,"read_text",return_value=json.dumps(dict(season=doc_season,position_basis=doc_basis,rows=rows))):
            attach_verified_nba_context([p],now=DAY)
        self.assertEqual((p.probability,p.odds,p.features["fair_prob"]),(.6,1.85,.62))
        return p.features.get("nba_dvp_position_evidence")
    def test_current_single_controls(self):
        # Raw Prop.market labels from core_1391:300–318, 2488, before
        # _market_with_line appends display side and line.
        for label,stat in (("Points","points"),("Rebounds","rebounds"),("Assists","assists"),("3PM","threes"),("Points Over 5.5","points"),("Rebounds Over 5.5","rebounds"),("Assists Under 4.5","assists"),("3-Pointers Made Over 2.5","threes"),("Three Pointers Made Under 2.5","threes"),("Threes Made Over 2.5","threes"),("3–Pointers Made Over 2.5","threes"),("3PM Over 2.5","threes")):
            with self.subTest(label=label):
                got=self.attach(market=label)
                self.assertEqual(got["stat"],stat)
                self.assertIs(got["model_ready"],False)
    def test_unproven_context_rejected(self):
        for kw in (dict(season="2020-99"),dict(doc_season="2025-26"),dict(row_basis=None),dict(doc_basis=None),dict(position_key="position"),dict(market="Points + Rebounds + Assists Over 25.5"),dict(market="Fantasy Points Over 25"),dict(market="First Quarter Points Over 4.5"),dict(market="PR"),dict(market="PA"),dict(market="PRA"),dict(market="Rebounds+Assists"),dict(market="Double Double"),dict(market="Blocks"),dict(market="Steals"),dict(market="Triple Double"),dict(market="PR Over 30"),dict(market="PA Over 30"),dict(market="PRA Over 30"),dict(market="Points Over NaN"),dict(market="Points Over -1"),dict(market="Points Over"),dict(market="Points/Rebounds Over 20")):
            with self.subTest(kw=kw):
                self.assertIsNone(self.attach(**kw))
    def test_preexisting_legacy_evidence_is_not_retained(self):
        p=SimpleNamespace(sport="NBA",home="Boston Celtics",away="Atlanta Hawks",market="Rebounds Over 5.5",probability=.6,odds=1.85,features={"player_team":"Boston Celtics","position":"PG","fair_prob":.62,"nba_dvp_position_evidence":{"position":"PG"}})
        with patch.object(Path,"read_text",side_effect=FileNotFoundError):
            attach_verified_nba_context([p],now=DAY)
        self.assertNotIn("nba_dvp_position_evidence",p.features)
        self.assertEqual((p.probability,p.odds,p.features["fair_prob"]),(.6,1.85,.62))
    def test_non_nba_prior_evidence_untouched(self):
        p=SimpleNamespace(sport="WNBA",features={"nba_dvp_position_evidence":{"position":"PG"},"fair_prob":.62})
        before=dict(p.features)
        attach_verified_nba_context([p],now=DAY)
        self.assertEqual(p.features,before)
    def test_october_boundary(self):
        row=dict(source="fantasypros_dvp",opponent_team="ATL",position="PG",stat="points",allowed_per_game=5.5,games=15,season="2025-26",observed_on="2026-09-30")
        self.assertIsNotNone(observed_dvp(row,as_of="2026-09-30"))
        self.assertIsNone(observed_dvp(row,as_of="2026-10-01"))
        self.assertIsNone(observed_dvp(row,as_of="2026-10-02"))
        self.assertIsNone(observed_dvp(dict(row,season="2026-27"),as_of="2026-10-02"))
        self.assertIsNotNone(observed_dvp(dict(row,season="2026-27",observed_on="2026-10-01"),as_of="2026-10-02"))

if __name__=="__main__":
    unittest.main()
