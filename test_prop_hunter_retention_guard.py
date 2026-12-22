from datetime import datetime, timedelta, timezone

import prop_hunter_retention_guard as G

NOW = datetime(2026, 12, 22, 12, 0, tzinfo=timezone.utc)


def proof(**over):
    base = dict(source="proj-ref", verified_rows=100, max_id=500, integrity_check="ok",
                verified_at=(NOW - timedelta(days=1)).isoformat())
    base.update(over)
    return base


def test_allowed_only_with_fresh_covering_valid_proof():
    verdict = G.deletion_verdict([1, 2, 3], proof(), now=NOW)
    assert verdict == {"allowed": True, "reasons": []}


def test_blocked_without_proof_or_candidates():
    assert not G.deletion_verdict([1], None, now=NOW)["allowed"]
    assert not G.deletion_verdict([], proof(), now=NOW)["allowed"]


def test_blocked_on_every_weakness():
    cases = [
        proof(integrity_check="failed"), proof(verified_rows=2), proof(max_id=2),
        proof(source=""), proof(verified_at=(NOW - timedelta(days=30)).isoformat()),
        proof(verified_at=(NOW + timedelta(days=2)).isoformat()), proof(verified_at="garbage"),
        proof(verified_rows="100"), proof(max_id=None),
    ]
    for item in cases:
        assert not G.deletion_verdict([1, 2, 3], item, now=NOW)["allowed"], item


def test_batch_limit_and_bad_ids(monkeypatch):
    monkeypatch.setenv("PH_RETENTION_MAX_DELETE", "2")
    assert not G.deletion_verdict([1, 2, 3], proof(), now=NOW)["allowed"]
    assert not G.deletion_verdict([1, "2"], proof(), now=NOW)["allowed"]
    assert not G.deletion_verdict([0], proof(), now=NOW)["allowed"]


def test_capacity_levels_and_invalid_limit():
    assert G.capacity_status(10, 100)["level"] == "ok"
    assert G.capacity_status(80, 100)["level"] == "warn"
    assert G.capacity_status(101, 100)["level"] == "exceeded"
    assert G.capacity_status(1, 0)["level"] == "invalid"


def test_workflows_do_not_run_feature_builder_in_results_but_in_maintenance():
    results = open(".github/workflows/prophunter_results.yml", encoding="utf-8").read()
    maintenance = open(".github/workflows/prop_hunter_maintenance.yml", encoding="utf-8").read()
    assert "python prop_hunter_feature_builder.py" not in results
    assert "python prop_hunter_feature_builder.py" in maintenance
