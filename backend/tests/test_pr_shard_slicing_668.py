"""Tests for #668 Item 3: PR-only backend-tests shard slicing + 19-failure replay."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
SELECTOR_PATH = REPO_ROOT / "tools" / "release" / "pr_impact_tests.py"
PARALLEL_PATH = BACKEND_DIR / "scripts" / "ci_shard_parallel.py"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pr_impact = _load("pr_impact_tests_668", SELECTOR_PATH)
ci_shard_parallel = _load("ci_shard_parallel_668", PARALLEL_PATH)

from tests.test_ci_matrix_required_contexts import (  # noqa: E402
    GUARD,
    MARKER,
    RUNS,
    _evaluate,
)


def _plant_large_repo(tmp_path: Path, n_tests: int) -> Path:
    root = tmp_path / "repo"
    (root / ".github").mkdir(parents=True)
    (root / ".github" / "ci-fast-gate-housekeeping-tests.txt").write_text("", encoding="utf-8")
    (root / "backend" / "app" / "services").mkdir(parents=True)
    (root / "backend" / "tests").mkdir(parents=True)
    (root / "backend" / "tests" / "test_startup.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    (root / "backend" / "app" / "services" / "widget_alpha.py").write_text("X = 1\n", encoding="utf-8")
    for idx in range(n_tests):
        (root / "backend" / "tests" / f"test_alpha_{idx:04d}.py").write_text(
            "from app.services import widget_alpha\n\ndef test_a(): pass\n", encoding="utf-8"
        )
    return root


def test_sliced_mode_packs_closure_into_disjoint_bins_under_8_shards(tmp_path):
    root = _plant_large_repo(tmp_path, 260)
    out = pr_impact.analyze_pr_impact(root, ["backend/app/services/widget_alpha.py"], scope="full")
    assert out["pr_mode"] == "sliced"
    assert out["pr_tests"] == []
    assert out["run_db_groups"] is False
    shards = out["pr_shards"]
    bins = out["pr_shard_bins"]
    assert isinstance(shards, int) and 1 <= shards < 8
    assert isinstance(bins, list) and len(bins) == shards
    flat = [item for bucket in bins for item in bucket]
    assert len(flat) == len(set(flat)) == 261
    assert "tests/test_startup.py" in set(flat)
    for idx in range(260):
        assert f"tests/test_alpha_{idx:04d}.py" in set(flat)


def test_sliced_mode_falls_back_to_full_pr_when_8_shards_needed(tmp_path):
    root = _plant_large_repo(tmp_path, 300)
    scripts_dir = root / "backend" / "scripts"
    scripts_dir.mkdir(parents=True)
    # Give every impacted test high relative weight so LPT slicing exceeds 7 shards -> full_pr.
    files = {f"tests/test_alpha_{idx:04d}.py": 10.0 for idx in range(300)}
    (scripts_dir / "ci_shard_durations.json").write_text(
        json.dumps({"default_weight": 2.0, "files": files}), encoding="utf-8"
    )
    out = pr_impact.analyze_pr_impact(root, ["backend/app/services/widget_alpha.py"], scope="full")
    assert out["pr_mode"] == "full_pr"
    assert out["pr_shards"] == 8
    assert out["pr_shard_bins"] == []


def test_tasks_init_github_models_migrations_and_shard_tools_stay_full_pr():
    for path in (
        ".github/workflows/ci.yml",
        "backend/app/tasks/__init__.py",
        "backend/app/models/models.py",
        "backend/alembic/versions/999_test.py",
        "backend/scripts/ci_shard.py",
        "backend/scripts/ci_shard_parallel.py",
        "tools/release/pr_impact_tests.py",
    ):
        out = pr_impact.analyze_pr_impact(REPO_ROOT, [path], scope="full")
        assert out["pr_mode"] == "full_pr", (path, out)
        assert out["pr_shards"] == 8, (path, out)


def test_ci_shard_parallel_plan_mode_executes_sliced_on_pr_and_fails_closed(tmp_path, monkeypatch):
    plan = tmp_path / "pr-shard-plan.json"
    plan.write_text(
        json.dumps(
            {
                "mode": "sliced",
                "shards": 2,
                "bins": [["tests/test_a.py"], ["tests/test_b.py", "tests/test_startup.py"]],
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("CI", "true")
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    files1, label1 = ci_shard_parallel.resolve_shard_files(1, 8, plan_path=plan)
    files2, _ = ci_shard_parallel.resolve_shard_files(2, 8, plan_path=plan)
    assert label1 == "sliced PR shard 1/2"
    assert files1 == ["tests/test_a.py"]
    assert files2 == ["tests/test_b.py", "tests/test_startup.py"]
    with pytest.raises(SystemExit):
        ci_shard_parallel.resolve_shard_files(3, 8, plan_path=plan)

    # Master / compose push MUST refuse a sliced plan if one ever appeared.
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    with pytest.raises(SystemExit):
        ci_shard_parallel.resolve_shard_files(1, 8, plan_path=plan)

    # Pull request MUST fail closed if the plan file is missing.
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    with pytest.raises(SystemExit):
        ci_shard_parallel.resolve_shard_files(1, 8, plan_path=tmp_path / "missing.json")

    # Malformed / empty bin fails closed.
    plan.write_text(json.dumps({"mode": "sliced", "shards": 1, "bins": [[]]}), encoding="utf-8")
    with pytest.raises(SystemExit):
        ci_shard_parallel.resolve_shard_files(1, 8, plan_path=plan)


def test_workflow_defers_inactive_sliced_pr_shards_and_runs_full_suite_on_master():
    ci = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    steps = ci["jobs"]["backend-tests"]["steps"]

    for shard in (1, 2, 3):
        ran = [
            s.get("name") or s.get("uses")
            for s in steps
            if _evaluate(
                s.get("if"),
                "full",
                event_name="pull_request",
                pr_mode="sliced",
                shard=shard,
                pr_shards="3",
            )
        ]
        assert any("Run tests" in name for name in ran), (shard, ran)
        assert not any(s.get("if") == MARKER and name in ran for s in steps for name in [s.get("name")])

    for shard in (4, 5, 6, 7, 8):
        ran = [
            s.get("name") or s.get("uses")
            for s in steps
            if _evaluate(
                s.get("if"),
                "full",
                event_name="pull_request",
                pr_mode="sliced",
                shard=shard,
                pr_shards="3",
            )
        ]
        assert len(ran) == 1 and ran[0].startswith("Frontend-only, live-path, or bounded PR candidate"), (shard, ran)

    # On master/compose push, every shard 1..8 runs the full canonical partition regardless of pr_mode.
    for shard in range(1, 9):
        push_ran = [
            s.get("name") or s.get("uses")
            for s in steps
            if _evaluate(s.get("if"), "full", event_name="push", pr_mode="sliced", shard=shard, pr_shards="2")
        ]
        assert push_ran == [
            s.get("name") or s.get("uses") for s in steps if s.get("if") == RUNS
        ], shard
        assert not any(s.get("name") == GUARD for s in steps if s in push_ran)

    # Also ensure fast-gate wired provision-redislite.sh without mutating backend-tests.
    fast_runs = "\n".join(str(s.get("run", "")) for s in ci["jobs"]["fast-gate"]["steps"])
    assert "bash .github/scripts/provision-redislite.sh" in fast_runs
    assert (REPO_ROOT / ".github" / "scripts" / "provision-redislite.sh").is_file()


# All 19 backend-tests shard failure records observed across PRs #14767..#14877 (Item 3 audit).
HISTORICAL_19_SHARD_FAILURES: tuple[tuple[int, str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        14836,
        "bf32bd90",
        (
            "backend/app/routes/calibration.py",
            "backend/app/tasks/__init__.py",
            "backend/app/utils/typeahead_beat_budget.py",
            "backend/tests/test_calibration_examples_fallback_and_prewarm_11527.py",
            "backend/tests/test_tasks_wiring.py",
            "backend/tests/test_typeahead_beat_budget.py",
        ),
        (
            "tests/integration/test_route_calibration.py",
            "tests/test_typeahead_beat_budget.py",
        ),
    ),
    (
        14832,
        "663f7fb0..c01cd9cd",
        (
            "backend/app/routes/events.py",
            "backend/tests/test_related_futures_cold_speed_14811.py",
        ),
        (
            "tests/integration/test_route_related_futures_series_leg_lost_9919.py",
            "tests/integration/test_route_related_futures_live_print_9938.py",
            "tests/integration/test_route_related_futures_settled_before_kickoff_9042.py",
            "tests/integration/test_route_related_futures_withheld_prices_9008.py",
            "tests/integration/test_route_related_futures_series_or_group_10825.py",
            "tests/test_market_preview_10090.py",
        ),
    ),
    (
        14831,
        "34b31f25",
        (
            ".github/ci-postgres-groups.json",
            ".github/workflows/ci.yml",
            ".github/workflows/live-path-watchdog.yml",
            "backend/app/tasks/kalshi_ws.py",
            "backend/app/tasks/polymarket_ws.py",
            "backend/app/utils/futures_rank.py",
            "backend/tests/integration/test_ws_skipped_rerank_drain_pg_14829.py",
            "backend/tests/test_ws_kalshi_linked_first_10640.py",
            "backend/tests/test_ws_rerank_and_pm_price_skip_locked_14775.py",
        ),
        (
            "tests/test_ws_kalshi_linked_first_10640.py",
            "tests/test_kalshi_ask_ceiling_lock_timeout_14651.py",
        ),
    ),
    (
        14823,
        "6770e174",
        (
            "backend/app/utils/venue_club_spellings.py",
            "backend/tests/test_wncaab_alias_twin_fold_13142.py",
        ),
        (
            "tests/test_the_npb_league_page_stops_drawing_two_cards_8100.py",
            "tests/test_wbb_college_state_twin_guard_13142.py",
        ),
    ),
    (
        14806,
        "4afdd0d5",
        (
            ".github/ci-native-backend-readers.txt",
            "backend/scripts/generate_native_server_fixtures.py",
            "backend/tests/test_native_server_fixture_parity.py",
        ),
        ("tests/test_sse_shares_one_pubsub_connection_6515.py",),
    ),
    (
        14805,
        "a6dca6a6",
        (
            "backend/app/tasks/calibration_paired_publication.py",
            "backend/app/tasks/precompute_calibration.py",
            "backend/app/utils/calibration_coverage_bridge.py",
            "backend/tests/evals/fixtures/calibration_fingerprint_derived_map.json",
            "backend/tests/test_calibration_unit_forces_a_custom_plan_5085.py",
            "backend/tests/test_server_price_copy_guard_14671.py",
            "backend/tests/test_server_venue_copy_guard_14671.py",
        ),
        ("tests/test_calibration_unit_forces_a_custom_plan_5085.py",),
    ),
    (
        14799,
        "725757e1..77a401f1",
        (
            "backend/app/routes/health.py",
            "backend/app/tasks/live_blend_refresh.py",
            "backend/app/utils/dnpl_authority_registry.py",
            "backend/tests/test_blend_preview_canary_fence_10090.py",
            "backend/tests/test_blend_preview_display_before_persist_195.py",
            "backend/tests/test_preview_authority_stopped_backoff_14652.py",
        ),
        (
            # Both test files failed twice across 725757e1 and 77a401f1 (4 shard failures total).
            "tests/test_blend_preview_display_before_persist_195.py",
            "tests/test_blend_preview_canary_fence_10090.py",
        ),
    ),
    (
        14789,
        "a848b57a",
        (
            "backend/app/config/win_prob_sources.py",
            "backend/app/tasks/precompute_calibration.py",
            "backend/app/utils/registered_futures_pairs.py",
            "backend/tests/evals/fixtures/calibration_fingerprint_derived_map.json",
            "backend/tests/integration/test_route_admin_taxonomy.py",
            "backend/tests/test_calibration_liquidity_filter.py",
            "backend/tests/test_server_venue_copy_guard_14671.py",
        ),
        ("tests/integration/test_route_admin_taxonomy.py",),
    ),
    (
        14785,
        "7746c617",
        (
            "backend/app/tasks/precompute_calibration.py",
            "backend/tests/evals/fixtures/calibration_fingerprint_derived_map.json",
            "backend/tests/test_server_price_copy_guard_14671.py",
            "backend/tests/test_server_question_copy_guard_14671.py",
        ),
        ("tests/test_server_question_copy_guard_14671.py",),
    ),
)


def test_replay_covers_all_19_historical_shard_failures_on_real_repo():
    """Every real failure among the 19 historical shard failures is covered by the PR plan."""
    index = pr_impact._build_dependency_index(REPO_ROOT)
    assert not index[3], "unexpected AST parse error while indexing repo"

    sliced_prs: dict[int, dict[str, object]] = {}
    for pr_num, sha, changed, failed_files in HISTORICAL_19_SHARD_FAILURES:
        plan = pr_impact.analyze_pr_impact(REPO_ROOT, list(changed), scope="full", _index=index)
        mode = plan["pr_mode"]
        if mode == "sliced":
            sliced_prs[pr_num] = plan
            planned_files = {item for bucket in plan["pr_shard_bins"] for item in bucket}  # type: ignore[attr-defined]
            for failing in failed_files:
                assert failing in planned_files, (pr_num, sha, failing, plan["pr_shards"])
        elif mode == "subset":
            planned_files = set(plan["pr_tests"])  # type: ignore[arg-type]
            for failing in failed_files:
                assert failing in planned_files, (pr_num, sha, failing)
        else:
            assert mode == "full_pr" and plan["pr_shards"] == 8, (pr_num, sha, plan)

    # Confirm our sliced PRs (#14823, #14799) actually save shards while keeping 100% recall.
    assert 14823 in sliced_prs and 1 <= int(sliced_prs[14823]["pr_shards"]) <= 2  # type: ignore[arg-type]
    assert 14799 in sliced_prs and 1 <= int(sliced_prs[14799]["pr_shards"]) <= 3  # type: ignore[arg-type]


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, *sys.argv[1:]]))
