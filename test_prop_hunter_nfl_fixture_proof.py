from copy import deepcopy
from datetime import date
import prop_hunter_results_nfl as nfl
import prop_hunter_settler as settler
from prop_hunter_nfl_proof_repair import plan_proof_repairs

NAMES = {"AAA": "Alpha City Comets", "HHH": "Beta Bay Bears", "CCC": "Gamma Coast Crows"}
SCHED = {"game_id": "2026_16_AAA_HHH", "season": 2026, "week": 16, "game_type": "REG",
         "gameday": "2026-12-25", "gametime": "16:30", "away_team": "AAA", "home_team": "HHH",
         "away_score": 20, "home_score": 17}
PICK = {"pick_key": "p1", "player_name": "Example Player", "league": "NFL", "date": "2026-12-25",
        "market": "passing_yards Over 200.5", "game_id": "721370596", "sent_date": "2026-12-25",
        "commence_time": "2026-12-25T21:30:00+00:00", "game": "Alpha City Comets @ Beta Bay Bears"}

def meta(**kw):
    return nfl._completed_schedule({**SCHED, **kw}, date(2026, 12, 30))

def row(team="AAA", pid="00-0000001", **kw):
    m = meta()
    raw = {"player_id": pid, "game_id": m["game_id"], "team": team, "fixture_completed_schedule": m,
           **nfl.fixture_proof(m, team, NAMES, 2026)}
    base = {"sport": "AMERICAN_FOOTBALL", "league": "NFL", "source": "nflreadpy", "game_id": m["game_id"],
            "source_game_id": m["game_id"], "game_date": "2026-12-25", "player_name": "Example Player",
            "normalized_name": "example player", "team": team, "opponent": "HHH" if team == "AAA" else "AAA",
            "passing_yards": 191.0, "raw": raw}
    base.update(kw)
    return base

def bind(pick, rows):
    return settler.find_gamelog(pick, rows, aliases={}, log_index=settler.build_log_index(rows))

def _lookup_doc(**kw):
    teams = {f"T{chr(65 + i // 26)}{chr(65 + i % 26)}": f"City {i} Team {i}" for i in range(32)}
    doc = {"source_url": "https://example.org/reviewed", "blob_sha": "a" * 40, "reviewed_by": "reviewer", "season": 2026, "teams": teams}
    doc.update(kw)
    return doc

def test_team_lookup_file_is_complete_reviewed_or_empty(tmp_path):
    import json
    def load(doc):
        f = tmp_path / "lookup.json"; f.write_text(json.dumps(doc)); return nfl.reviewed_team_names(str(f))
    good = _lookup_doc()
    assert load(good) == good["teams"]
    assert nfl.reviewed_team_names(str(tmp_path / "missing.json")) == {}
    for bad in (_lookup_doc(blob_sha="zz"), _lookup_doc(source_url="http://x"), _lookup_doc(reviewed_by=""), _lookup_doc(season="2026"),
                _lookup_doc(teams=dict(list(good["teams"].items())[:31]))):
        assert load(bad) == {}
    dup = dict(good["teams"]); dup["TAA"] = dup["TAB"]
    assert load(_lookup_doc(teams=dup)) == {}
    lower = dict(good["teams"]); lower["taa"] = lower.pop("TAA")
    assert load(_lookup_doc(teams=lower)) == {}

def test_shipped_lookup_is_the_exact_reviewed_32_row_set():
    import json
    doc = json.load(open(nfl.TEAM_LOOKUP_FILE, encoding="utf-8"))
    assert doc["blob_sha"] == "2b7ae7ae0b05b6c3f71b9ca60ca9dd4e0995f830" and doc["source_rows"] == 36
    assert doc["source_url"] == "https://github.com/nflverse/nflverse-pbp/blob/master/teams_colors_logos.csv"
    names = nfl.reviewed_team_names()
    assert set(names) == set("ARI ATL BAL BUF CAR CHI CIN CLE DAL DEN DET GB HOU IND JAX KC LA LAC LV MIA MIN NE NO "
                             "NYG NYJ PHI PIT SEA SF TB TEN WAS".split())
    assert len(names) == len(set(names.values())) == 32
    assert names["LA"] == "Los Angeles Rams" and names["LAC"] == "Los Angeles Chargers"
    assert names["LV"] == "Las Vegas Raiders" and names["WAS"] == "Washington Commanders"
    assert not {"LAR", "OAK", "SD", "STL"} & set(names)
    assert set(doc["excluded_historical_aliases"]) == {"LAR", "OAK", "SD", "STL"}

def test_rams_native_game_id_with_la_binds_and_lar_does_not():
    names = nfl.reviewed_team_names()
    sched = dict(SCHED, game_id="2026_16_LA_SEA", away_team="LA", home_team="SEA")
    m = nfl._completed_schedule(sched, date(2026, 12, 30))
    raw = {"player_id": "00-0000001", "game_id": m["game_id"], "team": "LA", "fixture_completed_schedule": m,
           **nfl.fixture_proof(m, "LA", names, 2026)}
    r = {"league": "NFL", "source": "nflreadpy", "game_id": m["game_id"], "source_game_id": m["game_id"],
         "game_date": "2026-12-25", "player_name": "Example Player", "normalized_name": "example player",
         "team": "LA", "opponent": "SEA", "passing_yards": -3.0, "raw": raw}
    pick = dict(PICK, game="Los Angeles Rams @ Seattle Seahawks")
    assert bind(pick, [r]) is r  # negative yards are measured action
    assert nfl.fixture_proof(m, "LAR", names, 2026) == {}
    assert nfl._completed_schedule(dict(sched, game_id="2026_16_LAR_SEA", away_team="LAR"), date(2026, 12, 30)) is not None
    lar = nfl._completed_schedule(dict(sched, game_id="2026_16_LAR_SEA", away_team="LAR"), date(2026, 12, 30))
    assert nfl.fixture_proof(lar, "LAR", names, 2026) == {}

def test_proof_requires_all_observations():
    m = meta()
    assert nfl.fixture_proof(m, "AAA", NAMES, 2026)["fixture_home_away"]["home"] == ["Beta Bay Bears", "HHH"]
    assert nfl.fixture_proof(m, "AAA", {}, 2026) == {}
    assert nfl.fixture_proof(m, "AAA", {"AAA": NAMES["AAA"]}, 2026) == {}
    assert nfl.fixture_proof(m, "CCC", NAMES, 2026) == {}
    assert nfl.fixture_proof(meta(gametime=None), "AAA", NAMES, 2026) == {}
    assert nfl.fixture_proof(dict(m, home_score=True), "AAA", NAMES, 2026) == {}

def test_bookmaker_id_pick_binds_only_with_complete_proof():
    r = row()
    assert bind(PICK, [r]) is r
    assert settler.result_for_value(settler.stat_value(r, "passing_yards"), 200.5, "over") == "loss"
    old = deepcopy(r)
    for k in nfl.PROOF_KEYS:
        old["raw"].pop(k)
    assert bind(PICK, [old]) is None

def test_ordering_kickoff_names_and_team_gates():
    assert bind(dict(PICK, game="Beta Bay Bears @ Alpha City Comets"), [row()]) is None
    assert bind(dict(PICK, game="HHH @ AAA"), [row()]) is None  # exact native abbreviations stay ordered
    assert bind(dict(PICK, game="Alpha City @ Beta Bay"), [row()]) is None
    assert bind(dict(PICK, game="Alpha City Comets @ Gamma Coast Crows"), [row()]) is None
    assert bind(dict(PICK, commence_time="2026-12-25T22:30:00+00:00"), [row()]) is None
    assert bind(dict(PICK, commence_time=None), [row()]) is None
    assert bind(dict(PICK, league="NBA"), [row()]) is None
    assert bind(PICK, [row(team="CCC")]) is None
    assert bind(dict(PICK, player_name="Other Player"), [row()]) is None

def test_flags_scores_and_ids_must_agree():
    for mut in (lambda r: r["raw"].update(fixture_final=False),
                lambda r: r["raw"].update(fixture_athlete_name_unique=False),
                lambda r: r["raw"].update(fixture_proof_version="x"),
                lambda r: r["raw"].update(start_time_utc="2026-12-25T22:30:00+00:00"),
                lambda r: r["raw"].update(player_id="bad"),
                lambda r: r["raw"]["fixture_completed_schedule"].update(home_score=None),
                lambda r: r["raw"]["fixture_home_away"].update(away=["Alpha City Comets", "ZZZ"]),
                lambda r: r.update(source="espn_summary"),
                lambda r: r.update(source_game_id="2026_16_HHH_AAA")):
        r = row(); mut(r)
        assert bind(PICK, [r]) is None
    assert bind(dict(PICK, official_player_id="00-0000002"), [row()]) is None
    assert bind(dict(PICK, official_player_id="00-0000001"), [row()]) is not None

def test_two_native_athletes_for_same_name_stay_open():
    assert bind(PICK, [row(), row(pid="00-0000002")]) is None

def test_lookup_season_is_enforced():
    old = nfl._completed_schedule(dict(SCHED, game_id="2025_16_AAA_HHH", season=2025, gameday="2025-12-25"),
                                  date(2026, 12, 30))
    assert old is not None and nfl.fixture_proof(old, "AAA", NAMES, 2026) == {}
    assert nfl.fixture_proof(old, "AAA", NAMES, 2025) != {}  # only the lookup's own season matches
    assert nfl.fixture_proof(meta(), "AAA", NAMES, None) == {}
    assert nfl.fixture_proof(meta(), "AAA", NAMES, "2026") == {}
    season, names = nfl.reviewed_team_lookup()
    assert season == 2026 and len(names) == 32 and nfl.reviewed_team_lookup("/nonexistent.json") == (None, {})

class _Frame:
    def __init__(self, rows): self.rows = rows
    def iterrows(self): return iter(enumerate(self.rows))

def _collect(player_rows, monkeypatch, lookup=(2026, NAMES)):
    import sys, types
    mod = types.SimpleNamespace(load_schedules=lambda seasons=None: _Frame([SCHED]),
                                load_player_stats=lambda seasons=None: _Frame(player_rows))
    monkeypatch.setitem(sys.modules, "nflreadpy", mod)
    monkeypatch.setattr(nfl, "reviewed_team_lookup", lambda path=None: lookup)
    return nfl.nflreadpy_weekly([2026], ["Example Player"])

def _stat_row(pid, **kw):
    return {"player_id": pid, "player_display_name": "Example Player", "season": 2026, "week": 16,
            "season_type": "REG", "team": "AAA", "opponent_team": "HHH", "game_id": "2026_16_AAA_HHH",
            "passing_yards": 191.0, **kw}

def test_collector_sets_unique_flag_only_for_one_native_athlete(monkeypatch):
    rows = _collect([_stat_row("00-0000001")], monkeypatch)
    assert len(rows) == 1
    raw = rows[0]["raw"]
    assert raw["fixture_athlete_name_unique"] is True and raw["player_id"] == "00-0000001"
    assert raw["fixture_proof_version"] == "nfl_v1" and raw["start_time_utc"] == "2026-12-25T21:30:00+00:00"
    # two native ids for the same game/name: neither row is emitted, so no flag exists anywhere
    assert _collect([_stat_row("00-0000001"), _stat_row("00-0000002")], monkeypatch) == []
    # an invalid native id is never a proof subject
    assert _collect([_stat_row("bad")], monkeypatch) == []
    # no reviewed lookup: rows stay, without any proof fields
    plain = _collect([_stat_row("00-0000001")], monkeypatch, lookup=(None, {}))
    assert len(plain) == 1 and "fixture_proof_version" not in plain[0]["raw"]

def test_collector_does_not_drop_adverse_participation_before_conflict_check(monkeypatch):
    active = _stat_row("00-0000001")
    unrelated = _stat_row("00-0000002", player_display_name="Other Player")
    assert len(_collect([active, unrelated], monkeypatch)) == 1
    for adverse in ({"did_not_play": True}, {"participated": False}):
        for pid in ("00-0000001", "00-0000002"):
            inactive = _stat_row(pid, **adverse)
            assert _collect([inactive], monkeypatch) == []
            assert _collect([active, inactive], monkeypatch) == []
            assert _collect([inactive, active], monkeypatch) == []
    assert len(_collect([active, dict(active)], monkeypatch)) == 1
    assert len(_collect([dict(active, participated=True, did_not_play=False)], monkeypatch)) == 1


def test_zero_or_bare_row_is_not_participation():
    assert bind(dict(PICK, market="passing_yards Under 10.5"), [row(passing_yards=0.0)]) is None
    assert bind(PICK, [row(passing_yards=None)]) is None
    assert bind(dict(PICK, market="rushing_yards Under 0.5"), [row(passing_yards=None, rushing_yards=-2.0)]) is not None
    assert bind(dict(PICK, market="rushing_yards Under 0.5"), [row(passing_yards=0.0, rushing_yards=0.0, rushing_attempts=1.0)]) is not None
    assert bind(PICK, [row(passing_yards=float("nan"))]) is None
    assert bind(PICK, [row(passing_yards=0.0, targets=True)]) is None
    active = row(passing_yards=0.0, targets=3.0)
    assert bind(dict(PICK, market="passing_yards Under 10.5"), [active]) is active

def _pair(pid="00-0000001"):
    fresh = row(pid=pid)
    stored = deepcopy(fresh)
    for k in nfl.PROOF_KEYS:
        stored["raw"].pop(k)
    stored["raw"]["fixture_completed_schedule"].pop("start_time_utc")
    return stored, fresh

def test_repair_plan_is_additive():
    stored, fresh = _pair()
    out = plan_proof_repairs([stored], [fresh])
    assert len(out["plans"]) == 1 and not out["conflicts"]
    plan = out["plans"][0]
    assert plan["key"][-1] == "00-0000001"
    assert plan["raw_after"]["fixture_proof_version"] == "nfl_v1"
    keep = lambda raw: {k: v for k, v in raw.items() if k not in nfl.PROOF_KEYS and k != "fixture_completed_schedule"}
    assert keep(plan["raw_after"]) == keep(stored["raw"])
    assert "start_time_utc" not in stored["raw"]
    assert plan_proof_repairs([fresh], [fresh]) == {"plans": [], "conflicts": [], "no_fresh_observation": 0,
                                                    "already_proven": 1}

def test_already_proven_needs_same_native_athlete_and_identical_data():
    stored, fresh = _pair()
    proven = deepcopy(fresh)
    assert plan_proof_repairs([proven], [fresh])["already_proven"] == 1
    other_athlete = deepcopy(proven); other_athlete["raw"]["player_id"] = "00-0000002"
    changed_value = deepcopy(proven); changed_value["passing_yards"] = 250.0
    other_kickoff = deepcopy(proven); other_kickoff["raw"]["fixture_completed_schedule"]["start_time_utc"] = "2026-12-25T20:00:00+00:00"
    extra_raw = deepcopy(proven); extra_raw["raw"]["extra"] = 1
    other_team = deepcopy(proven); other_team["team"] = "HHH"
    for bad in (other_athlete, changed_value, other_kickoff, extra_raw, other_team):
        res = plan_proof_repairs([bad], [fresh])
        assert res["already_proven"] == 0 and not res["plans"] and res["conflicts"], bad

def test_repair_blocks_values_athlete_duplicates_in_both_orders():
    stored, fresh = _pair()
    changed = deepcopy(stored); changed["passing_yards"] = 250.0
    assert plan_proof_repairs([changed], [fresh])["conflicts"][0]["fields"] == ["passing_yards"]
    assert plan_proof_repairs([stored], [fresh, deepcopy(fresh)])["conflicts"][0]["fields"] == ["duplicate"]
    assert plan_proof_repairs([stored, deepcopy(stored)], [fresh])["conflicts"][0]["fields"] == ["duplicate"]
    other = row(pid="00-0000002")
    for order in ([fresh, other], [other, fresh]):
        res = plan_proof_repairs([stored], order)
        assert not res["plans"] and res["conflicts"][0]["fields"] == ["duplicate"]
    athlete = deepcopy(stored); athlete["raw"]["player_id"] = "00-0000002"
    assert plan_proof_repairs([athlete], [fresh])["conflicts"]
    no_pid = deepcopy(stored); no_pid["raw"].pop("player_id")
    assert plan_proof_repairs([no_pid], [fresh])["conflicts"][0]["fields"] == ["not_native"]
    assert plan_proof_repairs([stored], [])["no_fresh_observation"] == 1

def test_repair_never_overwrites_or_ignores_missing_counter_evidence():
    stored, fresh = _pair()
    partial = deepcopy(stored); partial["raw"]["start_time_utc"] = "2026-12-25T20:00:00+00:00"
    res = plan_proof_repairs([partial], [fresh])
    assert not res["plans"] and res["conflicts"][0]["fields"] == ["existing_proof"]
    old_kickoff = deepcopy(stored); old_kickoff["raw"]["fixture_completed_schedule"]["start_time_utc"] = "2026-12-25T20:00:00+00:00"
    assert plan_proof_repairs([old_kickoff], [fresh])["conflicts"]
    no_new_key = deepcopy(fresh); no_new_key["raw"].pop("team")
    assert plan_proof_repairs([stored], [no_new_key])["conflicts"]
    missing_col = deepcopy(fresh); missing_col.pop("passing_yards")
    assert plan_proof_repairs([stored], [missing_col])["conflicts"]
    unproven = deepcopy(fresh)
    for k in nfl.PROOF_KEYS:
        unproven["raw"].pop(k)
    res = plan_proof_repairs([stored], [unproven])
    assert not res["plans"] and res["conflicts"][0]["fields"] == ["fresh_without_proof"]


def test_betrivers_reviewed_jets_game_requires_native_fixture_and_measured_player(monkeypatch):
    monkeypatch.setattr(settler, "_pick_ready_for_settlement", lambda _: True)
    event = "1028825152"
    kickoff = "2026-12-27T18:00:00+00:00"
    raw = dict(game="NE Patriots @ NY Jets", bookmaker="betrivers", source="betrivers_direct",
               commence_time=kickoff, source_event_id=event)
    ticket = dict(id=2481, _source_tables=["prop_hunter_picks"], result="pending", status="pending",
                  dedup_key="mason taylor|receiving_yards over 19.5|19.5|over", odds=1.76, stake=1,
                  league="NFL", sport="NFL", player="Mason Taylor", player_name="Mason Taylor",
                  pick_type="single", market="receiving_yards Over 19.5", side="over", direction="over",
                  line=19.5, prop_line=19.5, source="betrivers_direct", bookmaker="betrivers",
                  game_id=event, event_id=event, source_game_id=event, date="2026-12-27", sent_date="2026-12-27",
                  raw=raw, features=dict(raw, home_team="NY Jets", away_team="NE Patriots", odds_observed=True))
    schedule = dict(SCHED, game_id="2026_16_NE_NYJ", away_team="NE", home_team="NYJ",
                    away_score=0, home_score=34, gameday="2026-12-27", gametime="13:00")
    meta = nfl._completed_schedule(schedule, date(2026, 12, 30))
    receipt = dict(player_id="00-0040736", team="NYJ", game_id=meta["game_id"],
                   player_display_name="Mason Taylor", receiving_yards=15, fixture_completed_schedule=meta,
                   **nfl.fixture_proof(meta, "NYJ", nfl.reviewed_team_names(), 2026))
    game = dict(league="NFL", source="nflreadpy", game_id=meta["game_id"], source_game_id=meta["game_id"],
                game_date="2026-12-27", team="NYJ", opponent="NE", player_name="Mason Taylor",
                normalized_name="mason taylor", targets=3, receptions=2, receiving_yards=15, raw=receipt)
    assert bind(ticket,[game]) is game
    assert settler.result_for_value(settler.stat_value(game,"receiving_yards"),19.5,"over") == "loss"
    for changes in (dict(source="other"),dict(game="NY Jets @ NE Patriots"),dict(event_id="other"),
                    dict(raw=dict(raw,game="NE Patriots @ NY Giants")),dict(quote_invalidated=True),
                    dict(features=dict(ticket["features"],away_team="NY Jets")),dict(line=20.5)):
        assert bind(dict(ticket,**changes),[game]) is None
    for changes in (dict(receiving_yards=None), dict(receiving_yards=16), dict(opponent="NYG"),
                    dict(raw=dict(receipt,player_id="00-0000001")),dict(raw=dict(receipt,fixture_final=False)),
                    dict(raw=dict(receipt,fixture_completed_schedule=dict(meta,home_score=0))),
                    dict(raw=dict(receipt,start_time_utc="2026-12-27T19:00:00+00:00"))):
        assert bind(ticket,[dict(game,**changes)]) is None
    assert bind(ticket,[game,deepcopy(game)]) is None
