"""Offline lock: until the data/Telegram jobs are unlocked, NO workflow that holds live secrets starts from
`push` (any branch, including main), `pull_request` or via a `workflow_run` chain from such a start.

Only the `push` trigger of those workflows is removed. schedule / workflow_dispatch / workflow_run, jobs,
steps, permissions and the existing `if: github.ref == 'refs/heads/main'` protections are unchanged.
Offline QA workflows (no secrets) keep every trigger. The event matrix is simulated from the workflow files
as they exist in the pushed commit (GitHub semantics), for the YAML-only change, the #151 change set and a
worst case in which every file of the repository changed.

UNLOCK: restore `push` for the intended workflows and adjust EXPECTED_LIVE accordingly.
No network, no DB, no Telegram."""
from pathlib import Path
import glob
import re
import yaml
def load(p):
    t=open(p).read(); d=yaml.safe_load(t); on=d.get(True,d.get("on"))
    if isinstance(on,str): on={on:None}
    elif isinstance(on,list): on={n:None for n in on}
    return t,d,on or {}
def gmatch(pat,path):
    rx=re.escape(pat).replace(r"\*\*",".*").replace(r"\*","[^/]*")
    return re.fullmatch(rx,path) is not None
def live(t): return sorted(s for s in set(re.findall(r"secrets\.([A-Z0-9_]+)",t))-{"GITHUB_TOKEN"})
def triggers(path,event,branch,changed,base=None):
    t,d,on=load(path)
    if event=="push":
        if "push" not in on: return False
        p=on["push"] or {}
        br=p.get("branches")
        if br is not None and not any(gmatch(b,branch) for b in br): return False
        if p.get("tags") is not None and br is None: return False
        pa=p.get("paths")
        if pa is not None:
            pos=[x for x in pa if not x.startswith("!")]
            return any(gmatch(x,c) for x in pos for c in changed)
        return True
    if event=="pull_request":
        if "pull_request" not in on: return False
        p=on["pull_request"] or {}
        br=p.get("branches")
        if br is not None and not any(gmatch(b,base) for b in br): return False
        pa=p.get("paths")
        if pa is not None: return any(gmatch(x,c) for x in pa for c in changed)
        return True

import subprocess
import pytest

EXPECTED_LIVE = {"asset_coverage_audit.yml": ["schedule", "workflow_dispatch"], "prop_hunter_ahl_data.yml": ["schedule", "workflow_dispatch"], "prop_hunter_backfill_365.yml": ["workflow_dispatch"], "prop_hunter_card_backlog_migrate.yml": ["workflow_dispatch"], "prop_hunter_card_migration_probe.yml": ["workflow_dispatch"], "prop_hunter_card_only_migrate.yml": ["workflow_dispatch"], "prop_hunter_daily_control.yml": ["schedule", "workflow_dispatch"], "prop_hunter_diagnostic.yml": ["workflow_dispatch"], "prop_hunter_euroleague_data.yml": ["schedule", "workflow_dispatch"], "prop_hunter_exact_original_media.yml": ["workflow_dispatch"], "prop_hunter_feature_rebuild.yml": ["workflow_dispatch"], "prop_hunter_github_watcher.yml": ["schedule", "workflow_dispatch"], "prop_hunter_maintenance.yml": ["schedule", "workflow_dispatch"], "prop_hunter_nba_alternative_sources.yml": ["schedule", "workflow_dispatch"], "prop_hunter_nba_premium_telegram_smoke.yml": ["workflow_dispatch"], "prop_hunter_nba_usage.yml": ["schedule", "workflow_dispatch"], "prop_hunter_nba_usage_mirror_qa.yml": ["schedule", "workflow_dispatch"], "prop_hunter_nhl_goalie_import.yml": ["workflow_dispatch"], "prop_hunter_original_replay.yml": ["workflow_dispatch"], "prop_hunter_provider_sample_readonly.yml": ["workflow_dispatch"], "prop_hunter_secondary_preflight.yml": ["workflow_dispatch"], "prop_hunter_shadow_data.yml": ["schedule", "workflow_dispatch"], "prop_hunter_shl_data.yml": ["schedule", "workflow_dispatch"], "prop_hunter_snapshot_reconcile.yml": ["workflow_dispatch", "workflow_run"], "prop_hunter_snapshot_transfer.yml": ["workflow_dispatch"], "prop_hunter_swiss_nl_data.yml": ["schedule", "workflow_dispatch"], "prophunter.yml": ["schedule", "workflow_dispatch"], "prophunter_dedup_telegram.yml": ["workflow_dispatch"], "prophunter_results.yml": ["schedule", "workflow_dispatch"], "prophunter_tg_delete.yml": ["workflow_dispatch"]}
EXPECTED_OFFLINE = {"prop_hunter_workflow_push_lock_qa.yml": ["pull_request"], "card_style_lock.yml": ["pull_request", "push", "workflow_dispatch"], "combo-odds-hardtest.yml": ["push", "workflow_dispatch"], "nba_owner_original_bridge_qa.yml": ["push", "workflow_dispatch"], "nba_premium_only_guard.yml": ["pull_request", "push", "workflow_dispatch"], "nba_user_single_original_qa.yml": ["push", "workflow_dispatch"], "nfl_nhl_template_isolation_qa.yml": ["push", "workflow_dispatch"], "owner_originals_visual_reference_export.yml": ["push", "workflow_dispatch"], "premium_joint_formula_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_22bet_multileague.yml": ["push", "workflow_dispatch"], "prop_hunter_22bet_probe.yml": ["push", "workflow_dispatch"], "prop_hunter_all_sports_original_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_approve_owner_originals.yml": ["push", "workflow_dispatch"], "prop_hunter_ball_exclusives_sandbox.yml": ["workflow_dispatch"], "prop_hunter_borderless_single_test.yml": ["push", "workflow_dispatch"], "prop_hunter_card_inventory.yml": ["push", "workflow_dispatch"], "prop_hunter_centered_single_visual_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_clean_originals.yml": ["push", "workflow_dispatch"], "prop_hunter_delivery_recovery_probe.yml": ["push", "workflow_dispatch"], "prop_hunter_dual_supabase_integrity.yml": ["push", "workflow_dispatch"], "prop_hunter_egress_qa.yml": ["pull_request"], "prop_hunter_fixture_kickoff_qa.yml": ["pull_request", "push", "workflow_dispatch"], "prop_hunter_floating_crest_master_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_formula_merge_qa.yml": ["pull_request", "push"], "prop_hunter_hockey_assets_fast_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_ml_validation.yml": ["push", "workflow_dispatch"], "prop_hunter_nba_combo_leg_evidence_qa.yml": ["pull_request"], "prop_hunter_nba_master_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_nba_premium_v2_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_nba_source_key_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_nfl_backfill_qa.yml": ["pull_request"], "prop_hunter_nfl_offline_qa.yml": ["pull_request", "push", "workflow_dispatch"], "prop_hunter_nhl_offline_qa.yml": ["pull_request", "push"], "prop_hunter_original_market_identity_fast_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_outdoor_context_qa.yml": ["pull_request", "push"], "prop_hunter_owner_artwork_audit.yml": ["push", "workflow_dispatch"], "prop_hunter_owner_builder_2_to_10_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_premium_compatibility_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_real_photo_visual_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_recent_runs_audit.yml": ["push", "workflow_dispatch"], "prop_hunter_sandbox_hardtest.yml": ["push", "workflow_dispatch"], "prop_hunter_settlement_original_integrity_qa.yml": ["pull_request", "push", "workflow_dispatch"], "prop_hunter_shl_probe.yml": ["push", "workflow_dispatch"], "prop_hunter_single_ladder_qa.yml": ["pull_request"], "prop_hunter_snapshot_dedupe_qa.yml": ["pull_request", "push", "workflow_dispatch"], "prop_hunter_stake_unit_qa.yml": ["push", "workflow_dispatch"], "prop_hunter_swiss_nl_media_probe.yml": ["push", "workflow_dispatch"], "prop_hunter_swiss_nl_probe.yml": ["push", "workflow_dispatch"], "prop_hunter_telegram_integrity_check.yml": ["push", "workflow_dispatch"], "prop_hunter_template_test.yml": ["push", "workflow_dispatch"], "prophunter_matchup_probe.yml": ["workflow_dispatch"], "qa_nhl_blocks_fallback.yml": ["pull_request", "push"]}

ALL_WORKFLOWS = sorted(glob.glob(".github/workflows/*.yml"))
TD_151 = ["prop_hunter_combo_prices.py", "prop_hunter_feature_builder.py", "prop_hunter_nfl_espn.py", "prop_hunter_results_nfl.py",
          "prop_hunter_settler.py", "prop_hunter_settler_extras.py", "prop_hunter_td_parse.py", "prophunter_core_1391.py",
          "prophunter_results.py", ".github/workflows/prop_hunter_nfl_offline_qa.yml"]
CHANGE_SETS = {"yaml_only": [p for p in ALL_WORKFLOWS], "pr151": TD_151,
               "worst_case_everything": [p for p in glob.glob("**/*", recursive=True)] + ["prop_hunter_feature_builder.py"]}
EVENTS = (("push", "draft/any-branch", None), ("push", "main", None), ("pull_request", None, "main"))


def uses_live_secrets(text):
    return bool(set(re.findall(r"secrets\.([A-Z0-9_]+)", text)) - {"GITHUB_TOKEN"})


def test_every_live_secret_workflow_lost_exactly_the_push_trigger():
    seen = {p.split("/")[-1] for p in ALL_WORKFLOWS}
    for name, expected in EXPECTED_LIVE.items():
        if name not in seen:
            continue
        _, _, on = load(".github/workflows/" + name)
        assert sorted(on) == expected, (name, sorted(on), expected)
        assert "push" not in on


@pytest.mark.parametrize("path", ALL_WORKFLOWS)
def test_no_workflow_with_live_secrets_has_push_or_pull_request(path):
    text, doc, on = load(path)
    if uses_live_secrets(text):
        assert not ({"push", "pull_request", "pull_request_target"} & set(on)), path


def test_offline_qa_workflows_keep_all_their_triggers():
    seen = {p.split("/")[-1] for p in ALL_WORKFLOWS}
    for name, expected in EXPECTED_OFFLINE.items():
        if name in seen:
            text, _, on = load(".github/workflows/" + name)
            if not uses_live_secrets(text):
                assert sorted(on) == expected, (name, sorted(on), expected)


def test_snapshot_dedupe_pr_is_scoped_and_offline_only():
    path = ".github/workflows/prop_hunter_snapshot_dedupe_qa.yml"
    text, doc, on = load(path)
    assert not uses_live_secrets(text)
    assert doc.get("permissions") == {"contents": "read"}
    pr = on.get("pull_request")
    assert pr and pr.get("branches") == ["main"]
    assert "prop_hunter_hard_test.py" in pr.get("paths", [])
    assert "prop_hunter_combo_prices.py" in pr.get("paths", [])
    assert triggers(path, "pull_request", None, ["prop_hunter_hard_test.py"], "main")
    assert not triggers(path, "pull_request", None, ["prop_hunter_hard_test.py"], "other")
    assert not triggers(path, "pull_request", None, ["README.md"], "main")
    assert "python prop_hunter_hard_test.py" in text
    assert "python prop_hunter_daily_control.py --check" in text
    for forbidden in ("--apply", "--fix", "git push", "secrets.",
                      "prop_hunter_gamelog_retention.py", "prop_hunter_snapshot_retention.py"):
        assert forbidden not in text, forbidden


@pytest.mark.parametrize("changed_name", sorted(CHANGE_SETS))
@pytest.mark.parametrize("event,branch,base", EVENTS)
def test_matrix_no_live_workflow_starts(changed_name, event, branch, base):
    changed = CHANGE_SETS[changed_name]
    started = set()
    for path in ALL_WORKFLOWS:
        if triggers(path, event, branch, changed, base):
            started.add(path)
            assert not uses_live_secrets(load(path)[0]), f"{path} starts on {event}/{branch or base} ({changed_name})"
    # workflow_run followers: nothing they follow may have started
    names = {load(p)[1].get("name"): p for p in ALL_WORKFLOWS}
    for path in ALL_WORKFLOWS:
        run = load(path)[2].get("workflow_run")
        for followed in (run or {}).get("workflows", []):
            assert names.get(followed) not in started, f"{path} follows {followed}"


def test_workflow_run_followers_only_follow_non_push_workflows():
    names = {load(p)[1].get("name"): p for p in ALL_WORKFLOWS}
    for path in ALL_WORKFLOWS:
        run = load(path)[2].get("workflow_run")
        for followed in (run or {}).get("workflows", []):
            if uses_live_secrets(load(path)[0]):
                on = load(names[followed])[2]
                assert not ({"push", "pull_request"} & set(on)), f"{path} follows {followed}"


def test_existing_main_only_job_protections_are_untouched():
    for name in ("prophunter.yml", "prophunter_results.yml", "prop_hunter_nhl_goalie_import.yml"):
        text = Path(".github/workflows/" + name).read_text()
        assert "github.ref == 'refs/heads/main'" in text, name


def test_nba_fixture_kickoff_pr_is_scoped_and_offline_only():
    path = ".github/workflows/prop_hunter_fixture_kickoff_qa.yml"
    text, doc, on = load(path)
    assert not uses_live_secrets(text)
    assert doc.get("permissions") == {"contents": "read"}
    pr = on.get("pull_request")
    assert pr and pr.get("branches") == ["main"]
    assert "prophunter_core_1391.py" in pr.get("paths", [])
    assert "test_prop_hunter_fixture_kickoff_guard.py" in pr.get("paths", [])
