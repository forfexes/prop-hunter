import hashlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

import prop_hunter_gamelog_retention as R
import prop_hunter_retention_guard as G

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)
PROJ = "proj-abc"


def d(text):
    return hashlib.sha256(text.encode()).hexdigest()


def proof(ids=(1, 2, 3), **over):
    base = dict(source_project=PROJ, integrity_check="ok",
                verified_at=(NOW - timedelta(days=1)).isoformat(),
                entries={i: {"digest": d(f"p{i}"), "version": 1} for i in ids})
    base.update(over)
    return base


def live(ids=(1, 2, 3)):
    return {i: d(f"p{i}") for i in ids}


def verdict(ids=(1, 2, 3), p=None, project=PROJ, digests=None):
    return G.deletion_verdict(list(ids), proof() if p is None else p, project,
                              live() if digests is None else digests, now=NOW)


def test_allowed_only_with_exact_project_per_id_digests_fresh():
    assert verdict() == {"allowed": True, "reasons": []}
    assert verdict(p=proof(entries={str(i): {"digest": d(f"p{i}"), "version": 1} for i in (1, 2, 3)}))["allowed"]


def test_wrong_or_missing_source_project():
    assert not verdict(project="other-proj")["allowed"]
    assert not verdict(p=proof(source_project="other-proj"))["allowed"]
    assert not verdict(p=proof(source_project=""))["allowed"]
    assert not verdict(project="")["allowed"]
    assert not verdict(project=None)["allowed"]


def test_count_and_max_id_are_not_evidence_sparse_proof_blocked():
    sparse = proof(ids=(1, 3), verified_rows=999, max_id=10_000)  # id 2 missing
    out = verdict(p=sparse)
    assert not out["allowed"] and any("not in archive" in r for r in out["reasons"])
    unrelated = proof(ids=(901, 902, 903), verified_rows=3, max_id=903)
    assert not verdict(p=unrelated)["allowed"]
    assert not verdict(p=proof(entries={}))["allowed"]
    assert not verdict(p=proof(entries=None))["allowed"]


def _one(**entry):
    base = {"digest": d("p1"), "version": 1}
    base.update(entry)
    return base


def _v1(entry):
    return G.deletion_verdict([1], proof(ids=(), entries={1: entry}), PROJ, {1: d("p1")}, now=NOW)


def test_version_must_be_positive_int_not_bool():
    assert _v1(_one())["allowed"]
    assert _v1(_one(version=7))["allowed"]
    missing = {"digest": d("p1")}
    assert not _v1(missing)["allowed"]
    for bad in (0, -1, True, False, 1.0, "1", None, [1]):
        assert not _v1(_one(version=bad))["allowed"], bad


def test_ambiguous_int_and_string_keys_blocked():
    both = proof(ids=(), entries={1: _one(), "1": _one()})
    out = G.deletion_verdict([1], both, PROJ, {1: d("p1")}, now=NOW)
    assert not out["allowed"] and any("ambiguous" in r for r in out["reasons"])
    out = G.deletion_verdict([1], proof(ids=(), entries={1: _one()}), PROJ,
                             {1: d("p1"), "1": d("p1")}, now=NOW)
    assert not out["allowed"] and any("ambiguous" in r for r in out["reasons"])


def test_digest_must_fullmatch_no_trailing_newline_or_case_or_length():
    good = d("p1")
    for bad in (good + "\n", good.upper(), good[:-1], good + "0", " " + good, ""):
        assert not _v1(_one(digest=bad))["allowed"], repr(bad)
        assert not G.deletion_verdict([1], proof(ids=(), entries={1: _one()}), PROJ,
                                      {1: bad}, now=NOW)["allowed"], repr(bad)


def test_corrected_payload_blocks():
    changed = live()
    changed[2] = d("p2-corrected")
    out = verdict(digests=changed)
    assert not out["allowed"] and any("changed since archive" in r for r in out["reasons"])


def test_missing_or_invalid_digests_block():
    assert not verdict(digests={1: live()[1], 2: live()[2]})["allowed"]       # no live digest for 3
    assert not verdict(digests={})["allowed"]
    bad = proof(entries={1: {"digest": "x"}, 2: {"digest": d("p2")}, 3: {"digest": d("p3")}})
    assert not verdict(p=bad)["allowed"]
    assert not verdict(p=proof(entries={1: "nope", 2: None, 3: 5}))["allowed"]
    assert not G.deletion_verdict([1, 2, 3], proof(), PROJ, None, now=NOW)["allowed"]


def test_stale_future_integrity_and_malformed_time():
    for over in (dict(verified_at=(NOW - timedelta(days=30)).isoformat()),
                 dict(verified_at=(NOW + timedelta(days=2)).isoformat()),
                 dict(verified_at="garbage"), dict(verified_at=None),
                 dict(integrity_check="failed"), dict(integrity_check=None)):
        assert not verdict(p=proof(**over))["allowed"], over


def test_no_proof_no_candidates_bad_ids_duplicates_batch(monkeypatch):
    assert not G.deletion_verdict([1], None, PROJ, live(), now=NOW)["allowed"]
    assert not G.deletion_verdict([], proof(), PROJ, live(), now=NOW)["allowed"]
    for bad in ([0], [-1], ["1"], [True], [1.0]):
        assert not G.deletion_verdict(bad, proof(), PROJ, live(), now=NOW)["allowed"], bad
    assert not verdict(ids=(1, 1, 2))["allowed"]
    monkeypatch.setenv("PH_RETENTION_MAX_DELETE", "2")
    assert not verdict()["allowed"]


def test_no_deletion_code_path_exists():
    import inspect
    src = inspect.getsource(R) + inspect.getsource(G)
    for word in (".delete(", "DELETE FROM", "drop table", "truncate"):
        assert word.lower() not in src.lower().replace("deletion_verdict", ""), word


def test_capacity_levels_invalid_and_unknown():
    assert G.capacity_status(10, 100)["level"] == "ok"
    assert G.capacity_status(80, 100)["level"] == "warn"
    assert G.capacity_status(101, 100)["level"] == "exceeded"
    assert G.capacity_status(1, 0)["level"] == "invalid"
    for bad in (None, -1, "5", True):
        assert G.capacity_status(bad, 100)["level"] == "unknown", bad


def _client(count=None, boom=None):
    c = Mock()
    ex = c.table.return_value.select.return_value.limit.return_value.execute
    if boom:
        ex.side_effect = boom
    else:
        ex.return_value = SimpleNamespace(count=count, data=[])
    return c


def test_count_rows_is_single_count_only_request():
    c = _client(count=42)
    with patch.object(R, "supabase_client", return_value=c):
        assert R.count_rows() == 42
    c.table.return_value.select.assert_called_once_with("id", count="exact")
    c.table.return_value.select.return_value.limit.assert_called_once_with(1)


def test_count_rows_fails_closed():
    with patch.object(R, "supabase_client", return_value=None):
        assert R.count_rows() is None
    with patch.object(R, "supabase_client", return_value=_client(boom=RuntimeError("exceed_egress_quota"))):
        assert R.count_rows() is None
    with patch.object(R, "supabase_client", return_value=_client(count=None)):
        assert R.count_rows() is None


def test_main_apply_runs_capacity_check_without_scan_or_delete(capsys, monkeypatch):
    monkeypatch.setenv("PH_GAMELOG_CAPACITY_ROWS", "100")
    c = _client(count=150)
    with patch("sys.argv", ["x", "--apply"]), patch.object(R, "supabase_client", return_value=c), \
         patch.object(R, "fetch_meta", side_effect=AssertionError("full scan")):
        R.main()
    assert "::error::gamelog capacity exceeded" in capsys.readouterr().out
    assert not c.table.return_value.delete.called


def test_main_strict_exits_nonzero_on_unknown_or_exceeded(monkeypatch):
    monkeypatch.setenv("PH_CAPACITY_STRICT", "1")
    with patch("sys.argv", ["x", "--apply"]), patch.object(R, "supabase_client", return_value=None):
        with pytest.raises(SystemExit) as e:
            R.main()
    assert e.value.code == 2


def test_workflows_do_not_run_feature_builder_in_results_but_in_maintenance():
    results = open(".github/workflows/prophunter_results.yml", encoding="utf-8").read()
    maintenance = open(".github/workflows/prop_hunter_maintenance.yml", encoding="utf-8").read()
    assert "python prop_hunter_feature_builder.py" not in results
    assert "python prop_hunter_feature_builder.py" in maintenance
