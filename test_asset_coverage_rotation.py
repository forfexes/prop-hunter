"""Daily image QA scans every name over time without repeating one fixed sample."""
import unittest
from unittest.mock import patch
import json
import os
import requests
import asset_coverage_audit as audit
from asset_coverage_audit import select_batch


class CoverageRotation(unittest.TestCase):
    def test_fixed_priority_and_daily_progress(self):
        items = list(range(55))
        first, meta = select_batch(items, 10, rotate=True, anchor=2, ordinal=0)
        second, meta2 = select_batch(items, 10, rotate=True, anchor=2, ordinal=1)
        self.assertEqual(first[:2], [0, 1])
        self.assertEqual(second[:2], [0, 1])
        self.assertEqual(first[2:], list(range(2, 10)))
        self.assertEqual(second[2:], list(range(10, 18)))
        self.assertEqual(meta["mode"], "daily_rotation")
        self.assertEqual(meta["slices"], meta2["slices"])

    def test_all_names_eventually_scanned(self):
        items = list(range(55))
        covered = set()
        for day in range(12):
            selected, meta = select_batch(items, 10, rotate=True, anchor=2, ordinal=day)
            self.assertEqual(len(selected), len(set(selected)))
            covered.update(selected)
        self.assertEqual(covered, set(items))

    def test_priority_mode_backwards_compatible(self):
        selected, meta = select_batch(list(range(12)), 5)
        self.assertEqual(selected, [0, 1, 2, 3, 4])
        self.assertEqual(meta["mode"], "priority")

    def test_empty_and_small_rosters(self):
        self.assertEqual(select_batch([], 10, rotate=True)[0], [])
        self.assertEqual(select_batch([1, 2, 3], 10, rotate=True)[0], [1, 2, 3])



class AuditTransport(unittest.TestCase):
    @staticmethod
    def response(code, rows=None):
        res = requests.Response()
        res.status_code = code
        res.url = "https://example.invalid/rest/v1/test"
        res._content = json.dumps(rows if rows is not None else []).encode()
        return res

    def test_permanent_denial_stops_actual_audit_entrypoint(self):
        for code in (401, 402, 403):
            with self.subTest(code=code), patch.dict(os.environ, {
                "SUPABASE_URL": "https://example.invalid",
                "SUPABASE_SERVICE_ROLE_KEY": "synthetic",
            }), patch("sys.argv", ["asset_coverage_audit.py", "--bot", "prop"]), \
                 patch.object(audit.SESSION, "get", return_value=self.response(code)) as get, \
                 patch.object(audit.time, "sleep") as sleep:
                with self.assertRaises(requests.HTTPError) as err:
                    audit.main()
                self.assertEqual(err.exception.response.status_code, code)
                self.assertEqual(get.call_count, 1)
                sleep.assert_not_called()

    def test_later_page_denial_is_not_retried_or_accepted(self):
        for table, rows in (("prop_hunter_player_gamelogs", [{"player_name": "Synthetic"}] * audit.PAGE),
                            ("prop_hunter_prop_snapshots", [{"snapshot_id": str(i)} for i in range(audit.PAGE)])):
            with self.subTest(table=table), patch.object(audit.SESSION, "get", side_effect=[
                self.response(200, rows), self.response(402)
            ]) as get, patch.object(audit.time, "sleep") as sleep:
                with self.assertRaises(requests.HTTPError):
                    list(audit.endpoint("https://example.invalid", "synthetic", table, "player_name"))
                self.assertEqual(get.call_count, 2)
                sleep.assert_not_called()

    def test_transient_status_retries_unchanged(self):
        for code in (429, 500, 502, 503, 504):
            with self.subTest(code=code), patch.object(audit.SESSION, "get", side_effect=[
                self.response(code), self.response(200, [{"player_name": "Synthetic"}])
            ]) as get, patch.object(audit.time, "sleep") as sleep:
                self.assertEqual(list(audit.endpoint("https://example.invalid", "synthetic",
                                                    "prop_hunter_player_gamelogs", "player_name")),
                                 [{"player_name": "Synthetic"}])
                self.assertEqual(get.call_count, 2)
                sleep.assert_called_once_with(2)




class AuditReferenceQuality(unittest.TestCase):
    def test_visible_alpha_geometry_not_an_entirely_blank_image(self):
        from PIL import Image
        invisible = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        visible = invisible.copy()
        visible.putpixel((32, 32), (200, 30, 10, 255))
        opaque = Image.new("RGB", (64, 64), (200, 30, 10))
        self.assertFalse(audit.visible_image(invisible))
        self.assertFalse(audit.visible_image(invisible, transparent=True))
        self.assertTrue(audit.visible_image(visible, transparent=True))
        self.assertTrue(audit.visible_image(opaque))
        self.assertFalse(audit.visible_image(opaque, transparent=True))
        self.assertFalse(audit.visible_image(Image.new("RGBA", (20, 64), (1, 2, 3, 128))))

    def test_actual_prop_audit_schema_roles_duplicates_and_bad_image_are_distinct(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import Mock
        from PIL import Image
        base = {"sport":"BASKETBALL", "league":"NBA"}
        def r(name, **fields):
            return dict(base, player_name=name, **fields)
        data = {
            "prop_hunter_player_gamelogs": [
                r("Player Alpha", team="Boston Celtics", opponent="New York Knicks"),
                r("Player Bravo", team="unknown", opponent=None),
            ],
            "prop_hunter_player_features": [r("Player Alpha"), r("Player Bravo")],
            "prop_hunter_picks": [r("Player Charlie", team=None, opponent="Phoenix Suns")],
            "prop_picks": [r("Player Delta", team="Los Angeles Lakers")],
            "prop_hunter_prop_snapshots": [
                r("Player Alpha", team=None, opponent=None, home_team="Boston Celtics", away_team="New York Knicks"),
                r("Player Alpha", team="Boston Celtics", opponent="New York Knicks",
                  home_team="BOSTON CELTICS", away_team="New York Knicks"),
                r("Player Bravo", team="home", opponent="NHL", home_team="Los Angeles Lakers", away_team=""),
                {"sport":"NFL","league":"NBA","player_name":"Player Conflict","team":"Boston Celtics",
                 "home_team":"Atlanta Hawks","away_team":"Chicago Bulls"},
                r("Player Alpha", team="Boston Celtics", opponent="Boston Celtics",
                  home_team="Boston Celtics", away_team="BOSTON CELTICS"),
            ],
        }
        projections = {
            "prop_hunter_player_gamelogs": "sport,league,player_name,team,opponent",
            "prop_hunter_player_features": "sport,league,player_name",
            "prop_hunter_picks": "sport,league,player_name,player,team,opponent",
            "prop_picks": "sport,league,player_name,player,team",
            "prop_hunter_prop_snapshots": "sport,league,player_name,team,opponent,home_team,away_team",
        }
        endpoint_calls = []
        def rows(url, key, table, columns):
            self.assertEqual(columns, projections[table])
            expected = "secondary" if table == "prop_hunter_prop_snapshots" else "primary"
            self.assertEqual(url, "https://" + expected + ".invalid")
            self.assertEqual(key, "synthetic-" + expected)
            endpoint_calls.append(table)
            return iter(data[table])
        invisible = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        visible = invisible.copy()
        visible.putpixel((32, 32), (200, 30, 10, 255))
        card = SimpleNamespace(
            player_photo=Mock(side_effect=lambda name, league: invisible if name=="Player Alpha" else visible),
            team_logo=Mock(side_effect=lambda name, league: invisible if name=="Phoenix Suns" else visible),
        )
        with TemporaryDirectory() as directory:
            path = Path(directory)/"audit.json"
            with patch.dict(os.environ, {
                "SUPABASE_URL":"https://primary.invalid","SUPABASE_SERVICE_ROLE_KEY":"synthetic-primary",
                "SUPABASE_SECONDARY_URL":"https://secondary.invalid",
                "SUPABASE_SECONDARY_SERVICE_ROLE_KEY":"synthetic-secondary",
            }), patch("sys.argv", ["asset_coverage_audit.py","--bot","prop","--max-photos","500","--max-teams","500"]), \
                patch.dict("sys.modules", {"prop_hunter_image_cards":card}), \
                patch.object(audit,"endpoint",side_effect=rows), patch.object(audit,"OUT",path), \
                patch("requests.adapters.HTTPAdapter.send",side_effect=AssertionError("offline audit test -- network forbidden")):
                self.assertEqual(audit.main(),0)
            report=json.loads(path.read_text())
        self.assertEqual(endpoint_calls,list(projections))
        self.assertEqual(report["data_counts"],{k:len(v) for k,v in data.items()})
        # Every role occurrence has exactly one classification; the schema
        # omissions and valid event-team duplicates are not bad team labels.
        expected = {"inventory_reference":13,"malformed_value":2,"missing_value":3,
                    "schema_not_projected":5,"optional_snapshot_player_team_unlinked":2,
                    "duplicate_in_row":5,"league_label":1,"missing_projected_key":1}
        self.assertEqual(report["team_reference_summary"],expected)
        self.assertEqual(sum(expected.values()),32)
        self.assertEqual(report["team_reference_breakdown"]["prop_hunter_player_features"],
                         {"team":{"schema_not_projected":2},"opponent":{"schema_not_projected":2}})
        self.assertEqual(report["team_reference_breakdown"]["prop_picks"]["opponent"],{"schema_not_projected":1})
        flags=report["quality_flags"]
        self.assertEqual(flags["invalid_team"],2)
        self.assertEqual(flags["missing_team_reference"],3)
        self.assertEqual(flags["missing_projected_team_key"],1)
        self.assertEqual(flags["league_label_not_team"],1)
        self.assertEqual(flags["same_team_opponent_reference"],1)
        self.assertEqual(flags["same_snapshot_home_away_reference"],1)
        # Normalized event/home/team roles represent the same four genuine NBA
        # identities, not a second generic-BASKETBALL variant. Explicit
        # NFL-vs-NBA conflict rows remain unverified and never call the provider.
        self.assertEqual(report["unique_team_variants"],7)
        self.assertEqual(report["crest_checked"],7)
        names=[c.args[0] for c in card.team_logo.call_args_list]
        self.assertCountEqual(names,["Boston Celtics","New York Knicks","Phoenix Suns","Los Angeles Lakers"])
        self.assertEqual(report["verified_crests"],3)
        self.assertEqual(report["crest_failures_by_reason"]["image_invalid_size_or_alpha"],1)
        self.assertEqual(report["crest_failures_by_reason"]["league_sport_conflict:NFL/NBA"],3)
        self.assertEqual(report["photo_failures_by_reason"]["image_invalid_size_or_alpha"],1)
        self.assertEqual(report["telegram"],"DISABLED")
        self.assertEqual(report["writes"],"NONE")

if __name__ == "__main__":
    unittest.main()
