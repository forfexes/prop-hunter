"""Entirely offline inventory tests; synthetic records only, never live odds."""
import io
import json
import unittest
from unittest.mock import patch

from prop_hunter_combo_prices import mark_direct_snapshot_quote
import prop_hunter_receipt_coverage as audit

NOW="2026-12-25T12:00:00+00:00"
EARLIER="2026-12-25T11:00:00+00:00"
KICKOFF="2026-12-25T15:00:00+00:00"


def sample(**changes):
    row=dict(source="draftkings_direct",bookmaker="draftkings",sport="NBA",league="NBA",
        source_event_id="fixture-only-test",event_id="event-only-test",player_name="Secret Test Athlete",
        player_id=None,home_team="Private Team A",away_team="Private Team B",commence_time=KICKOFF,
        market_key="points",market="points",selection="Never echo selection",direction="over",
        line=2.5,odds_decimal=2.0,odds_observed=True,snapshot_id="snapshot-only-test",
        raw={"player_id":"athlete-only-test","type":"type-only-test"},
        card_eligible=False,settlement_supported=False)
    row.update(changes)
    return row


class CoverageTests(unittest.TestCase):
    def test_puzzle_fields_and_actual_gate_are_separate(self):
        observed=mark_direct_snapshot_quote(sample(),EARLIER)
        context=sample(odds_observed=True)
        result=audit.report([observed,context],now=NOW)
        group=result["groups"][0]
        self.assertEqual(group["rows"],2)
        self.assertEqual(group["columns"]["raw.player_id"],dict(present=2,provided=2,valid_shape=2,missing_or_empty=0,malformed=0))
        self.assertEqual(group["columns"]["player_id"]["provided"],0)
        self.assertEqual(group["columns"]["snapshot_ts"]["provided"],1)
        self.assertEqual(group["columns"]["raw.direct_response_receipt_v1"]["provided"],1)
        self.assertEqual(group["snapshot_receipt_gate_pass"],1)
        self.assertEqual(group["snapshot_gate_rejection_reasons"],{"missing_or_unrecognized_source_receipt":1})
        self.assertEqual(group["card_eligible_flag"],dict(true=0,false=2,unknown=0))
        self.assertEqual(group["settlement_supported_flag"],dict(true=0,false=2,unknown=0))
        self.assertEqual(result["publication_eligibility"],"not_assessed")
        self.assertEqual(result["source_authorization"],"not_assessed")
        dump=json.dumps(result)
        for private in ("Secret Test Athlete","Private Team A","Never echo selection","fixture-only-test",
                        "event-only-test","athlete-only-test","type-only-test","snapshot-only-test"):
            self.assertNotIn(private,dump)

    def test_historical_row_is_not_current_receipt_or_card(self):
        old=sample(source="22bet_linefeed",bookmaker="22bet",sport="NFL",league="NFL",
            market_key="anytime_td",direction="yes",snapshot_ts="2026-12-21T00:00:00Z",
            commence_time="2026-12-21T12:00:00Z")
        group=audit.report([old],now=NOW)["groups"][0]
        self.assertEqual(group["snapshot_receipt_gate_pass"],0)
        self.assertEqual(group["snapshot_gate_rejection_reasons"],{"not_pregame":1})
        self.assertEqual(group["columns"]["snapshot_ts"]["valid_shape"],1)
        self.assertEqual(group["columns"]["raw.type"]["valid_shape"],1)
        self.assertEqual(group["card_eligible_flag"]["false"],1)

    def test_binary_stale_future_unsupported_proof_and_malformed(self):
        binary=sample(direction="yes")
        stale=mark_direct_snapshot_quote(sample(),"2026-12-24T11:00:00Z")
        future=mark_direct_snapshot_quote(sample(),"2026-12-25T13:00:00Z")
        malformed=sample(odds_decimal=True)
        direction_object=sample(direction={"do_not_echo":"opaque"})
        tampered=mark_direct_snapshot_quote(sample(),EARLIER)
        tampered["source_event_id"]="other fixture"
        group=audit.report([binary,stale,future,malformed,direction_object,tampered],now=NOW)["groups"][0]
        self.assertEqual(group["snapshot_receipt_gate_pass"],0)
        self.assertEqual(group["snapshot_gate_rejection_reasons"],{
             "direction_outside_snapshot_gate":2,"stale_observation":1,
             "illegal_observation_time":1,"invalid_price_or_line":1,
             "missing_or_unrecognized_source_receipt":1})
        self.assertEqual(group["columns"]["odds_decimal"]["malformed"],1)

    def test_stored_true_flags_are_not_admission_and_unknown_names_are_redacted(self):
        bad=sample(source="private source text",bookmaker="private book details",sport="private sport",
            market_key="private market",card_eligible=True,settlement_supported=True)
        res=audit.report([bad,None,{}],now=NOW)
        self.assertEqual(res["input_rows"],3)
        self.assertEqual(res["malformed_rows"],1)
        group=res["groups"][0]
        self.assertEqual(group["source"],"unknown")
        self.assertEqual(group["bookmaker"],"unknown")
        self.assertEqual(group["sport"],"unknown")
        self.assertEqual(group["market"],"unknown")
        self.assertEqual(group["card_eligible_flag"],dict(true=1,false=0,unknown=1))
        self.assertEqual(group["settlement_supported_flag"],dict(true=1,false=0,unknown=1))
        self.assertNotIn("private source text",json.dumps(res))
        self.assertEqual(res["publication_eligibility"],"not_assessed")

    def test_cli_has_explicit_clock_and_never_echoes_input(self):
        out=io.StringIO();err=io.StringIO()
        with patch("sys.stdin",io.StringIO(json.dumps([sample()]))),patch("sys.stdout",out),patch("sys.stderr",err):
            self.assertEqual(audit.main(["--now",NOW]),0)
        self.assertEqual(json.loads(out.getvalue())["input_rows"],1)
        self.assertNotIn("Secret Test Athlete",out.getvalue())
        out=io.StringIO();err=io.StringIO()
        with patch("sys.stdin",io.StringIO("secret broken JSON")),patch("sys.stdout",out),patch("sys.stderr",err):
            self.assertEqual(audit.main(["--now",NOW]),2)
        self.assertNotIn("secret broken JSON",err.getvalue())
        self.assertEqual(out.getvalue(),"")
        with self.assertRaises(ValueError):
            audit.report([],now="2026-12-25")
        with self.assertRaises(ValueError):
            audit.report({},now=NOW)

if __name__=="__main__":
    unittest.main()
