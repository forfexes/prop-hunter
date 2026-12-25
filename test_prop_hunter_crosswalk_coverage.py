"""Synthetic, network-free tests of independent supplied crosswalk consistency."""
from copy import deepcopy
import io
import json
import unittest
from unittest.mock import patch
import prop_hunter_crosswalk_coverage as m

NOW="2026-12-25T12:00:00Z"
START="2026-12-25T15:00:00Z"
OBS="2026-12-25T11:00:00Z"
ISSUED="2026-12-25T10:55:00Z"


def base():
    scope=dict(source="draftkings_direct",bookmaker="draftkings",sport="NBA")
    independent=dict(evidence_namespace="independent-export",evidence_verified=True)
    row=dict(scope,snapshot_id="private-snapshot",source_event_id="private-native-fixture",
        raw={"player_id":"private-native-player","type":"private-native-contract"},
        home_team="Private Home",away_team="Private Away",commence_time=START,player_name="Private Athlete",
        market_key="points",selection="private selection",direction="over",line=2.5,odds_decimal=2.0,
        snapshot_ts=OBS,odds_observed=True)
    fixture=dict(scope,**independent,evidence_kind="fixture_crosswalk",evidence_id="private-fx-proof",
        source_event_id=row["source_event_id"],source_home_team=row["home_team"],source_away_team=row["away_team"],
        source_start=START,official_namespace="independent-official",official_event_id="private-official-fixture",
        official_home_team_id="private-official-home-id",official_away_team_id="private-official-away-id",
        official_home_team="Official Home",official_away_team="Official Away",official_start=START,
        official_status="scheduled")
    athlete=dict(scope,**independent,evidence_kind="athlete_crosswalk",evidence_id="private-athlete-proof",
        source_event_id=row["source_event_id"],source_athlete_id=row["raw"]["player_id"],
        source_player_name=row["player_name"],official_namespace=fixture["official_namespace"],
        official_event_id=fixture["official_event_id"],official_athlete_id="private-official-athlete",
        official_player_name="Official Athlete",official_team_id=fixture["official_home_team_id"],
        official_opponent_id=fixture["official_away_team_id"])
    market=dict(scope,**independent,evidence_kind="market_contract",evidence_id="private-market-proof",
        source_market_id=row["raw"]["type"],source_market_group_id="private-provider-group",
        market_original="private original market",market_key=row["market_key"],official_stat="points",
        direction="over",period="full_game",overtime_policy="included")
    receipt=dict(scope,evidence_namespace=scope["source"],evidence_kind="issued_outcome_receipt",evidence_verified=True,
        evidence_id="private-receipt-proof",snapshot_id=row["snapshot_id"],source_event_id=row["source_event_id"],
        source_athlete_id=row["raw"]["player_id"],source_market_id=row["raw"]["type"],
        source_market_group_id=market["source_market_group_id"],market_original=market["market_original"],
        source_quote_id="private-native-quote",selection=row["selection"],direction="over",line=2.5,odds_decimal=2.0,
        source_start=START,observed_at=OBS,issued_at=ISSUED,odds_observed=True)
    return {"snapshots":[row],"fixture_links":[fixture],"athlete_links":[athlete],
            "market_links":[market],"quote_receipts":[receipt]}


def group(payload,now=NOW):
    return m.report(payload,now=now)["groups"][0]


class PuzzleTests(unittest.TestCase):
    def test_all_consistency_stages_but_no_authenticity_or_publication_claim(self):
        payload=base();result=m.report(payload,now=NOW);g=result["groups"][0]
        self.assertEqual(g["consistent"],dict(fixture=1,athlete=1,market=1,receipt=1))
        self.assertEqual(g["all_evidence_consistent"],1)
        self.assertEqual(g["current_window_consistent"],1)
        self.assertEqual(result["evidence_authenticity"],"not_independently_verified")
        self.assertEqual(result["source_authorization"],"not_assessed")
        self.assertEqual(result["publication_eligibility"],"not_assessed")
        dumped=json.dumps(result)
        for private in ("private-", "Private Athlete","Official Athlete","private selection","private original market"):
            self.assertNotIn(private,dumped)
        self.assertIsNone(payload["snapshots"][0].get("game_id"))

    def test_existing_historical_columns_alone_never_create_crosswalk(self):
        x=base()
        row=x["snapshots"][0];row["game_id"]="private-official-fixture"
        row["player_id"]="private-official-athlete";row["event_id"]=row["source_event_id"]
        g=group({"snapshots":[row]})
        self.assertEqual(g["all_evidence_consistent"],0)
        self.assertEqual(g["missing"],dict(fixture=1,athlete=1,market=1,receipt=1))
        self.assertEqual(g["stage_reasons"]["fixture"],{"missing_evidence":1})
        y=base();del y["snapshots"][0]["raw"]["player_id"]
        self.assertEqual(group(y)["stage_reasons"]["athlete"],{"missing_native_key":1})

    def test_conflicting_fixture_copies_not_order_dependent(self):
        for reverse in (False,True):
            x=base();bad=deepcopy(x["fixture_links"][0]);bad["source_start"]="2026-12-25T14:00:00Z"
            x["fixture_links"].append(bad)
            if reverse:x["fixture_links"].reverse()
            g=group(x)
            self.assertEqual(g["stage_reasons"]["fixture"],{"conflicting_evidence":1})
            self.assertEqual(g["all_evidence_consistent"],0)
        x=base();x["fixture_links"].append(deepcopy(x["fixture_links"][0]))
        self.assertEqual(group(x)["all_evidence_consistent"],1)

    def test_crosswalk_must_not_conflict_across_fixture_membership_or_equivalent_ids(self):
        x=base();a=deepcopy(x["athlete_links"][0])
        a["source_event_id"]="different-fixture";a["official_event_id"]="different-official-fixture"
        a["official_athlete_id"]="different-official-athlete";x["athlete_links"].append(a)
        self.assertEqual(group(x)["stage_reasons"]["athlete"],{"conflicting_evidence":1})
        x=base();f=deepcopy(x["fixture_links"][0]);f["source_event_id"]="different-native"
        x["fixture_links"].append(f)
        self.assertEqual(group(x)["stage_reasons"]["fixture"],{"conflicting_evidence":1})

    def test_wrong_scope_names_membership_and_market_fail_independently(self):
        x=base();x["fixture_links"][0]["source_home_team"]="Private Away"
        self.assertEqual(group(x)["stage_reasons"]["fixture"],{"ordered_team_conflict":1})
        x=base();x["athlete_links"][0]["official_team_id"]="wrong"
        self.assertEqual(group(x)["stage_reasons"]["athlete"],{"athlete_team_membership_unproved":1})
        x=base();x["market_links"][0]["official_stat"]="rebounds"
        self.assertEqual(group(x)["stage_reasons"]["market"],{"market_semantics_unproved":1})
        x=base();x["market_links"][0]["evidence_namespace"]="draftkings"
        self.assertEqual(group(x)["stage_reasons"]["market"],{"missing_independent_market_proof":1})
        x=base();x["snapshots"][0]["game_id"]="wrong-canonical-existing"
        self.assertEqual(group(x)["stage_reasons"]["fixture"],{"existing_official_fixture_conflict":1})

    def test_native_receipt_mismatch_and_stale_are_distinct(self):
        x=base();x["quote_receipts"][0]["source_market_group_id"]="wrong group"
        self.assertEqual(group(x)["stage_reasons"]["receipt"],{"receipt_market_group_conflict":1})
        x=base();x["quote_receipts"][0]["line"]=3.5
        self.assertEqual(group(x)["stage_reasons"]["receipt"],{"receipt_selection_conflict":1})
        x=base();x["quote_receipts"][0]["observed_at"]="2026-12-25T11:05:00Z"
        self.assertEqual(group(x)["stage_reasons"]["receipt"],{"receipt_observation_clock_conflict":1})
        x=base();x["snapshots"][0]["snapshot_ts"]="2026-12-24T11:00:00Z"
        x["quote_receipts"][0]["observed_at"]="2026-12-24T11:00:00Z"
        x["quote_receipts"][0]["issued_at"]="2026-12-24T10:55:00Z"
        g=group(x);self.assertEqual(g["all_evidence_consistent"],1)
        self.assertEqual(g["current_window_consistent"],0)
        self.assertEqual(g["current_window_reasons"],{"stale_receipt":1})
        g=group(base(),"2026-12-26T00:00:00Z")
        self.assertEqual(g["all_evidence_consistent"],1)
        self.assertEqual(g["current_window_reasons"],{"fixture_no_longer_pregame":1})
        x=base();x["fixture_links"][0]["official_status"]="final"
        self.assertEqual(group(x)["current_window_consistent"],0)

    def test_quote_id_conflict_and_snapshot_duplicates(self):
        x=base();r=deepcopy(x["quote_receipts"][0]);r["snapshot_id"]="other-snapshot"
        r["direction"]="under";x["quote_receipts"].append(r)
        self.assertEqual(group(x)["stage_reasons"]["receipt"],{"conflicting_evidence":1})
        x=base();x["snapshots"].append(deepcopy(x["snapshots"][0]))
        g=group(x);self.assertEqual(g["rows"],2)
        self.assertEqual(g["evaluated_rows"],1);self.assertEqual(g["duplicate_snapshot_copies"],1)
        self.assertEqual(g["all_evidence_consistent"],1)
        x["snapshots"][1]["line"]=3.5
        self.assertEqual(group(x)["stage_reasons"]["receipt"],{"conflicting_snapshot_identity":1})

    def test_cli_no_raw_rows_output_and_bad_input_redaction(self):
        out=io.StringIO();err=io.StringIO()
        with patch("sys.stdin",io.StringIO(json.dumps(base()))),patch("sys.stdout",out),patch("sys.stderr",err):
            self.assertEqual(m.main(["--now",NOW]),0)
        self.assertNotIn("private-",out.getvalue())
        self.assertEqual(json.loads(out.getvalue())["input_rows"],1)
        with patch("sys.stdin",io.StringIO("private malformed JSON")),patch("sys.stdout",io.StringIO()),patch("sys.stderr",err):
            self.assertEqual(m.main(["--now",NOW]),2)
        self.assertNotIn("private malformed JSON",err.getvalue())
        with self.assertRaises(ValueError):
            m.report(base(),now="2026-12-25")

if __name__=="__main__":
    unittest.main()
