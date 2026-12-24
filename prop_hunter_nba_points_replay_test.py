import sqlite3
import unittest
from copy import deepcopy
from prop_hunter_history_sqlite import create_schema, import_batch
from prop_hunter_nba_points_replay import nba_points_l15_replay

class ReplayTests(unittest.TestCase):
    def setUp(self):
        self.rows = []
        self.fixtures = []
        for i in range(1,17):
            gid=f"002260{i:04d}"
            day=f"2026-12-{i:02d}"
            # deliberately synthetic but mirrors exact producer shape
            self.fixtures.append(dict(provider="nba_official_boxscore", season="2026-27",
                athlete_id="100", game_id=gid, game_date=day, status="final", 
                seconds=1200 if i>1 else 18, participation="played", points=i-1))
            self.rows.append(dict(id=i,sport="BASKETBALL",league="NBA", season="2026-27",
                game_id=gid, source_game_id=gid, game_date=day, normalized_name="player",
                source="nba_api", points=i-1, minutes=20 if i>1 else 0,
                raw=dict(Player_ID=100,Game_ID=gid,GAME_DATE=day,PTS=i-1,MIN=20 if i>1 else 0)))
        # Latest event is DNP, missed by real producer by design.
        self.fixtures[-1].update(seconds=0,participation="dnp",points=None)
        self.rows.pop()
        self.schedule=[dict(provider="nba_official_schedule", **{k:f[k] for k in
             ("season","athlete_id","game_id","game_date","status")}) for f in self.fixtures]
    def replay(self, rows=None, fixtures=None, schedule=None, **kw):
        db=sqlite3.connect(":memory:")
        try:
            create_schema(db)
            import_batch(db,"source-A",self.rows if rows is None else rows)
            args=dict(before="2026-12-17", athlete_id="100", complete_from="2026-12-01",
                      schedule=self.schedule if schedule is None else schedule,
                      fixtures=self.fixtures if fixtures is None else fixtures)
            args.update(kw)
            return nba_points_l15_replay(db,"source-A","2026-27","player",**args)
        finally:
            db.close()
    def test_parity_and_short_play_zero(self):
        self.assertEqual(self.replay(), [(r["game_id"],r["points"]) for r in reversed(self.rows)])
        self.assertEqual(self.replay()[-1],(self.rows[0]["game_id"],0))
    def test_all_archive_identity_participation_and_measurement_conflicts(self):
        changes=[
            {"source":"espn_summary"}, {"source_game_id":"0022609999"},
            {"points":None}, {"points":-1}, {"points":1.5}, {"points":True},
            {"points":0}, {"minutes":0}, {"raw":{}},
        ]
        for change in changes:
            with self.subTest(change=change):
                rows=deepcopy(self.rows);rows[-1].update(change)
                self.assertEqual(self.replay(rows=rows),[])
        for change in [
            {"Player_ID":101},{"PLAYER_ID":101},{"Game_ID":"0022609999"},
            {"GAME_ID":"0022609999"},{"GAME_DATE":"2026-12-14"},
            {"PTS":None},{"PTS":True},{"PTS":-1},{"PTS":1.5},{"MIN":None}]:
            with self.subTest(raw_change=change):
                rows=deepcopy(self.rows);rows[-1]["raw"].update(change)
                self.assertEqual(self.replay(rows=rows),[])
    def test_fixture_evidence_invalid(self):
        for change in [
            {"provider":"other"},{"athlete_id":"101"},{"status":"scheduled"},
            {"seconds":0},{"seconds":True},{"seconds":-1},{"seconds":1.5},
            {"points":None},{"points":True},{"points":-1},{"points":1.5},
            {"points":13},{"seconds":1},{"participation":"unknown"},
            {"participation":"dnp"},{"season":"2025-26"}]:
            with self.subTest(change=change):
                f=deepcopy(self.fixtures);f[-2].update(change)
                self.assertEqual(self.replay(fixtures=f),[])
    def test_dnp_requires_explicit_evidence(self):
        for change in [{"seconds":1},{"points":0},{"participation":"unknown"}]:
            f=deepcopy(self.fixtures);f[-1].update(change)
            self.assertEqual(self.replay(fixtures=f),[])
    def test_missing_fixture_or_schedule_or_archive(self):
        self.assertEqual(self.replay(fixtures=self.fixtures[:-1]),[])
        self.assertEqual(self.replay(schedule=self.schedule[:-1]),[])
        self.assertEqual(self.replay(rows=self.rows[1:]),[])
    def test_ambiguous_prior_day_and_duplicate_fixture(self):
        fixtures=deepcopy(self.fixtures);fixtures[-1]["game_date"]=fixtures[-2]["game_date"]
        schedule=deepcopy(self.schedule);schedule[-1]["game_date"]=schedule[-2]["game_date"]
        self.assertEqual(self.replay(fixtures=fixtures,schedule=schedule),[])
        self.assertEqual(self.replay(fixtures=self.fixtures+[self.fixtures[0]]),[])
    def test_cutoff_and_no_previous_season(self):
        self.assertEqual(self.replay(before="2026-12-16"),[])
        self.assertEqual(self.replay(complete_from="2026-12-02"),[])
        rows=deepcopy(self.rows); rows[0]["season"]="2025-26"
        self.assertEqual(self.replay(rows=rows),[])
    def test_extra_unknown_played_archive_row(self):
        extra=dict(self.rows[-1], id=99, game_id="0022600999",
                   source_game_id="0022600999", game_date="2026-12-16")
        self.assertEqual(self.replay(rows=self.rows+[extra]),[])
    def test_no_same_day_or_duplicate_archive_row(self):
        extra=dict(self.rows[-1], id=99,game_id="0022600999",source_game_id="0022600999")
        self.assertEqual(self.replay(rows=self.rows+[extra]),[])
    def test_malformed_slice_containers_fail_closed(self):
        db = sqlite3.connect(":memory:")
        try:
            create_schema(db)
            import_batch(db, "source-A", self.rows)
            args = dict(before="2026-12-17", athlete_id="100", complete_from="2026-12-01",
                        schedule=self.schedule, fixtures=self.fixtures)
            for field in ("schedule", "fixtures"):
                for malformed in (None, {}, 42):
                    with self.subTest(field=field, malformed=malformed):
                        self.assertEqual(nba_points_l15_replay(
                            db, "source-A", "2026-27", "player",
                            **{**args, field: malformed}), [])
        finally:
            db.close()

    def test_exact_float_integer_points_are_not_fractional(self):
        rows=deepcopy(self.rows)
        rows[0]["raw"]["PTS"]=0.0;rows[0]["points"]=0.0
        self.assertEqual(len(self.replay(rows=rows)),15)

if __name__=="__main__":
    unittest.main()

