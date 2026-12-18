import contextlib
import io
import json
import os
from datetime import date
import unittest
from unittest.mock import patch

import prop_hunter_nhl_goalie_import as m


def event(i, **kw):
    goalie=dict(playerId=8480001, name={"default":"E. Goalie"}, position="G",
                toi="60:00", saves=kw.get("saves",30), goalsAgainst=kw.get("goalsAgainst",2))
    goalie.update(kw)
    goalie.setdefault("shotsAgainst",goalie["saves"]+goalie["goalsAgainst"])
    return dict(id=2026020450+i, gameDate="2026-12-06", gameState="OFF", season=20262027,
                awayTeam={"abbrev":"COL"}, homeTeam={"abbrev":"NYI"}, playerByGameStats={
                  "awayTeam":{"goalies":[goalie]},
                  "homeTeam":{"goalies":[dict(goalie,playerId=8480002,toi="00:00")]}})


def existing(i, native=8480001, value=None, **kw):
    base = dict(id=i, game_id=f"202602045{i}", game_date="2026-12-06", team="COL",
                toi="60:00", goalie_saves=value, normalized_name="e. goalie", raw={"player_id":native})
    return dict(base, **kw)


class Response:
    def __init__(self, data, status=200):
        self.status_code=status
        self.data=data

    def json(self):
        return self.data


class FakeSession:
    def __init__(self, games, rows=(), fail_insert=False):
        self.games=games
        self.rows=list(rows)
        self.calls=[]
        self.fail_insert=fail_insert

    def __enter__(self):
        return self

    def __exit__(self,*args):
        pass

    def get(self,url, **kwargs):
        self.calls.append(("NHL",url,None,None))
        if "/schedule/" in url:
            return Response({"gameWeek":[{"date":"2026-12-06","games":self.games}]})
        if "/roster/COL/20262027" in url:
            return Response({"goalies":[{"id":8480001,"firstName":{"default":"Exact"},
                                           "lastName":{"default":"Goalie"}}]})
        if "/gamecenter/" in url:
            gid=int(url.split("/")[-2])
            return Response(next(g for g in self.games if g["id"]==gid))
        raise AssertionError(url)

    def request(self, method, url, headers, params, json, **kwargs):
        assert url.endswith("/rest/v1/prop_hunter_player_gamelogs")
        self.calls.append((method,headers.get("Prefer"),params,json))
        assert "redirect" not in kwargs or kwargs["allow_redirects"] is False
        if method=="GET":
            ids=params["game_id"].removeprefix("in.(").removesuffix(")").split(",")
            return Response([row for row in self.rows if row["game_id"] in ids])
        if method=="POST":
            assert headers["Prefer"]=="resolution=ignore-duplicates,return=representation"
            assert params=={"on_conflict":m.CONFLICT}
            if self.fail_insert:
                return Response([],403)
            added = [dict(r,id=100+i) for i,r in enumerate(json)]
            self.rows.extend(added)
            return Response(added,201)
        if method=="PATCH":
            assert params["goalie_saves"]=="is.null"
            assert params["league"]=="eq.NHL"
            assert set(json)=={"goalie_saves"}
            changed=[]
            for row in self.rows:
                if (f"eq.{row['id']}"==params["id"] and row["goalie_saves"] is None and
                        f"eq.{row['game_id']}"==params["game_id"] and
                        f"eq.{row['team']}"==params["team"] and
                        f"eq.{row['game_date']}"==params["game_date"]):
                    row.update(json); changed.append(row)
            return Response(changed)
        raise AssertionError(method)


class FixedDatetime:
    @classmethod
    def now(cls, timezone):
        return cls()

    def date(self):
        return date(2026,12,7)


class IsolatedTest(unittest.TestCase):
    def entry(self, fake, flags=()):
        with patch.dict(os.environ, {"SUPABASE_URL":"https://qa-test.supabase.co", "SUPABASE_KEY":"mock-private"}), \
             patch.object(m.requests,"Session",return_value=fake), patch.object(m,"datetime",FixedDatetime), \
             contextlib.redirect_stdout(io.StringIO()) as out:
            code=m.main(list(flags))
        return code,json.loads(out.getvalue())

    def test_entry_default_never_writes(self):
        f=FakeSession([event(1,saves=12)])
        code,stats=self.entry(f)
        self.assertEqual(code,0)
        self.assertFalse(stats["apply"])
        self.assertEqual(stats["planned_inserts"],1)
        self.assertEqual([cmd[0] for cmd in f.calls if cmd[0] in {"PATCH","POST"}],[])

    def test_entry_apply_exact_safe_writes_and_recheck(self):
        f=FakeSession([event(1, saves=26, shotsAgainst=29,goalsAgainst=3),event(2,saves=0,shotsAgainst=0,goalsAgainst=0),
                       event(3,saves=22),event(4,saves=29),event(5,saves=18),
                       event(6,saves=0,toi="0:00")],
                      [existing(1),existing(3,value=22),existing(4,value=31),existing(5,native=None)])
        code,stats=self.entry(f,("--apply",))
        self.assertEqual(code,0)
        for k,v in {"inserted":1,"filled_existing":1,"already_verified":1,
                    "conflicts_skipped":1,"ambiguous_skipped":1,"bench_skipped":7,
                    "verified_after_write":2}.items():
            self.assertEqual(stats[k],v,k)
        by_id={r["game_id"]:r["goalie_saves"] for r in f.rows}
        self.assertEqual(by_id,{"2026020451":26,"2026020452":0,"2026020453":22,
                                "2026020454":31,"2026020455":None})
        self.assertEqual([call[0] for call in f.calls].count("NHL"),8)
        self.assertEqual(next(r for r in f.rows if r["game_id"]=="2026020452")["normalized_name"], "exact goalie")

    def test_never_overwrites_conflict_or_fills_wrong_toi(self):
        f=FakeSession([event(1,saves=26),event(2,saves=21)],
                      [existing(1,value=27),existing(2,toi="59:00")])
        code,stats=self.entry(f,("--apply",))
        self.assertEqual(code,0)
        self.assertEqual(stats["conflicts_skipped"],1)
        self.assertEqual(stats["ambiguous_skipped"],1)
        self.assertEqual([cmd[0] for cmd in f.calls if cmd[0] in {"PATCH","POST"}],[])

    def test_host_check_blocks_other_projects_or_scheme_before_any_request(self):
        f=FakeSession([])
        for url in ("http://bad.supabase.co","https://example.com","https://a.supabase.co/external"):
            with self.assertRaises(RuntimeError):
                m.PostgREST(url,"mock",f)
        self.assertEqual(f.calls, [])

    def test_duplicate_native_id_or_contradictory_derived_value(self):
        f=FakeSession([event(1,saves=27), event(2,saves=28,shotsAgainst=30,goalsAgainst=4)],
                      [existing(1,value=27),existing(1,value=27,normalized_name="full goalie")])
        code,stats=self.entry(f,("--apply",))
        self.assertEqual(code,0)
        self.assertEqual(stats["ambiguous_skipped"],1)
        self.assertEqual(stats["unverified_skipped"],1)
        self.assertEqual([cmd[0] for cmd in f.calls if cmd[0] in {"PATCH","POST"}],[])

    def test_write_failure_reports_http_status_and_no_verified_receipt(self):
        f=FakeSession([event(1,saves=35)],fail_insert=True)
        with self.assertRaisesRegex(RuntimeError,"HTTP 403"):
            self.entry(f,("--apply",))
        self.assertEqual(f.rows,[])

    def test_final_boxscore_two_teams_with_exact_roster_names(self):
        g=event(1,saves=27,goalsAgainst=1,saveShotsAgainst="27/28",toi="65:00")
        home=g["playerByGameStats"]["homeTeam"]["goalies"]
        home[0].update(name={"default":"B. Goalie"},saves=35,goalsAgainst=1,
                       shotsAgainst=36,saveShotsAgainst="35/36",toi="65:00")
        home.append(dict(home[0],toi="00:00",playerId=8480999))
        f=FakeSession([g])
        native_get=f.get

        def fetch(url, **kwargs):
            if "/roster/NYI/" in url:
                return Response({"goalies":[]})
            if url.endswith("/player/8480002/landing"):
                return Response({"playerId":8480002,"position":"G",
                                 "firstName":{"default":"Better"},"lastName":{"default":"Goalie"}})
            return native_get(url,**kwargs)

        with patch.object(f,"get",side_effect=fetch):
            code,stats=self.entry(f,("--apply",))
        self.assertEqual(code,0)
        self.assertEqual(stats["verified_after_write"],2)
        self.assertEqual([(r["normalized_name"],r["goalie_saves"]) for r in f.rows],
                         [("exact goalie",27),("better goalie",35)])
        self.assertEqual(stats["bench_skipped"],1)

    def test_source_errors_are_broken_down_by_cause(self):
        g=event(1,saves=27,goalsAgainst=1,saveShotsAgainst="27/28",toi="65:00")
        f=FakeSession([g])
        native_get=f.get

        def fetch(url, **kwargs):
            if "/roster/" in url:
                return Response({}, status=307)
            if "/landing" in url:
                return Response({}, status=404)
            return native_get(url,**kwargs)

        with patch.object(f,"get",side_effect=fetch):
            _,stats=self.entry(f,())
        self.assertGreaterEqual(stats["source_errors_roster"],1)
        self.assertEqual(stats["source_errors"],
                         sum(v for k,v in stats.items() if k.startswith("source_errors_")))


    def test_dated_backfill_reads_all_games_for_target_day(self):
        f=FakeSession([event(i) for i in range(1, 13)])
        native_get=f.get
        def fetch(url, **kwargs):
            if "/schedule/" in url:
                self.assertTrue(url.endswith("/2026-12-06"))
                return Response({"gameWeek":[{"date":"2026-12-06","games":f.games},
                                             {"date":"2026-12-07","games":[event(99)]}]})
            return native_get(url, **kwargs)
        with patch.object(f,"get",side_effect=fetch):
            code,stats=self.entry(f,("--game-date","2026-12-06"))
        self.assertEqual(code,0)
        self.assertEqual(stats["game_date"],"2026-12-06")
        self.assertEqual(stats["scheduled_final_games"],12)
        self.assertEqual(stats["games_deferred"],0)
        self.assertEqual(stats["boxscores_read"],12)
        self.assertEqual(stats["planned_inserts"],12)
        self.assertEqual([c[0] for c in f.calls if c[0] in {"PATCH","POST"}],[])

    def test_dated_backfill_rejects_today_before_network(self):
        f=FakeSession([])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            self.entry(f,("--game-date","2026-12-07","--apply"))
        self.assertEqual(f.calls,[])

    def test_target_day_over_budget_fails_before_database_writes(self):
        f=FakeSession([event(i) for i in range(1, 18)])
        with self.assertRaisesRegex(RuntimeError,"fixture budget"):
            self.entry(f,("--game-date","2026-12-06","--apply"))
        self.assertEqual([c[0] for c in f.calls if c[0] in {"GET","POST","PATCH"}],[])
