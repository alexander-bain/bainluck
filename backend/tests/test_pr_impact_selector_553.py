"""Planted proofs and runner guarantees for #14355 (551: A + 553: A)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
SELECTOR_PATH = REPO_ROOT / "tools" / "release" / "pr_impact_tests.py"
PARALLEL_PATH = BACKEND_DIR / "scripts" / "ci_shard_parallel.py"
CI_SHARD_PATH = BACKEND_DIR / "scripts" / "ci_shard.py"
RELEASE_REQUIRED_SH = REPO_ROOT / ".github" / "scripts" / "heroku-release-required.sh"
CHANGE_SCOPE_SH = REPO_ROOT / ".github" / "scripts" / "ci-change-scope.sh"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


pr_impact = _load("pr_impact_tests_under_test", SELECTOR_PATH)
ci_shard_parallel = _load("ci_shard_parallel_under_test", PARALLEL_PATH)
ci_shard = _load("ci_shard_under_test", CI_SHARD_PATH)


@pytest.fixture(scope="module")
def real_index():
    """The import graph of the real repository, read once for this file.

    Reading it parses every Python file under backend/. Each real-repo question
    below used to read it again, eight times in all, which made this one file
    take about five minutes of the ten that `fast-gate` has.
    """
    return pr_impact._build_dependency_index(REPO_ROOT)


def _plant_repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / ".github").mkdir(parents=True)
    (root / ".github" / "ci-fast-gate-housekeeping-tests.txt").write_text("", encoding="utf-8")
    (root / "backend" / "app" / "services").mkdir(parents=True)
    (root / "backend" / "app" / "routes").mkdir(parents=True)
    (root / "backend" / "app" / "models").mkdir(parents=True)
    (root / "backend" / "tests").mkdir(parents=True)
    (root / "backend" / "tests" / "test_startup.py").write_text("def test_ok(): pass\n", encoding="utf-8")
    (root / "backend" / "app" / "services" / "widget_alpha.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "backend" / "app" / "services" / "unplaced_orphan.py").write_text("X = 2\n", encoding="utf-8")
    (root / "backend" / "app" / "routes" / "alpha_routes.py").write_text(
        "from app.services import widget_alpha\n", encoding="utf-8"
    )
    (root / "backend" / "tests" / "helper_widget.py").write_text(
        "from app.routes import alpha_routes\n", encoding="utf-8"
    )
    (root / "backend" / "tests" / "test_widget_alpha.py").write_text(
        "import helper_widget\n\ndef test_alpha(): pass\n", encoding="utf-8"
    )
    (root / "backend" / "tests" / "test_unrelated_beta.py").write_text(
        "def test_beta(): pass\n", encoding="utf-8"
    )
    (root / "backend" / "tests" / "conftest.py").write_text("", encoding="utf-8")
    (root / "backend" / "app" / "models" / "models.py").write_text("", encoding="utf-8")
    return root


def test_planted_module_change_selects_tests_that_use_it(tmp_path):
    root = _plant_repo(tmp_path)
    out = pr_impact.analyze_pr_impact(root, ["backend/app/services/widget_alpha.py"], scope="full")
    assert out["pr_mode"] == "subset"
    assert out["run_db_groups"] is False
    assert out["pr_tests"] == ["tests/test_startup.py", "tests/test_widget_alpha.py"]
    assert "tests/test_unrelated_beta.py" not in out["pr_tests"]


def test_direct_edited_test_file_is_selected(tmp_path):
    root = _plant_repo(tmp_path)
    out = pr_impact.analyze_pr_impact(root, ["backend/tests/test_unrelated_beta.py"], scope="full")
    assert out["pr_mode"] == "subset"
    assert out["pr_tests"] == ["tests/test_startup.py", "tests/test_unrelated_beta.py"]


def test_unplaced_file_github_requirements_and_conftest_fail_closed_to_full_pr(tmp_path):
    root = _plant_repo(tmp_path)
    for path in (
        "backend/app/services/unplaced_orphan.py",
        ".github/workflows/ci.yml",
        "backend/requirements.txt",
        "backend/tests/conftest.py",
    ):
        out = pr_impact.analyze_pr_impact(root, [path], scope="full")
        assert out["pr_mode"] == "full_pr", (path, out)


def test_models_or_migration_requires_all_database_groups_before_merge(tmp_path):
    root = _plant_repo(tmp_path)
    for path in ("backend/app/models/models.py", "backend/alembic/versions/001_init.py"):
        out = pr_impact.analyze_pr_impact(root, [path], scope="full")
        assert out["pr_mode"] == "full_pr"
        assert out["run_db_groups"] is True


def test_db_group_manifest_or_runner_change_requires_all_database_groups_before_merge(tmp_path):
    root = _plant_repo(tmp_path)
    for path in (
        ".github/ci-postgres-groups.json",
        ".github/scripts/provision-pg-trgm.py",
        ".github/scripts/run-pg-junit-gate.sh",
    ):
        out = pr_impact.analyze_pr_impact(root, [path], scope="full")
        assert out["pr_mode"] == "full_pr", (path, out)
        assert out["run_db_groups"] is True, (path, out)

    unrelated = pr_impact.analyze_pr_impact(root, [".github/workflows/ci.yml"], scope="full")
    assert unrelated["pr_mode"] == "full_pr"
    assert unrelated["run_db_groups"] is False


def test_native_ios_only_skips_shards_while_mixed_falls_back_to_full(tmp_path):
    repo = tmp_path / "gitrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "master"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    (repo / ".github").mkdir()
    (repo / ".github" / "ci-cross-tier-paths.txt").write_text("frontend/lib/marketShape.ts\n", encoding="utf-8")
    (repo / "README.md").write_text("seed\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "seed"], cwd=repo, check=True)
    base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    (repo / "ios" / "App.swift").parent.mkdir(parents=True)
    (repo / "ios" / "App.swift").write_text("// swift\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "ios"], cwd=repo, check=True)
    ios_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    scope_ios = subprocess.check_output(["bash", str(CHANGE_SCOPE_SH), base, ios_head], cwd=repo, text=True).strip()
    assert scope_ios == "native"

    (repo / "backend" / "app.py").parent.mkdir(parents=True)
    (repo / "backend" / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "mixed"], cwd=repo, check=True)
    mixed_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    scope_mixed = subprocess.check_output(["bash", str(CHANGE_SCOPE_SH), base, mixed_head], cwd=repo, text=True).strip()
    assert scope_mixed == "full"


def test_heroku_release_required_skips_backend_tests_only_and_releases_on_app_move(tmp_path):
    repo = tmp_path / "relrepo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "master"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.email", "t@t.t"], cwd=repo, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=repo, check=True)
    (repo / "backend" / "app").mkdir(parents=True)
    (repo / "backend" / "tests").mkdir(parents=True)
    (repo / "backend" / "app" / "served.py").write_text("A = 1\n" * 40, encoding="utf-8")
    (repo / "backend" / "tests" / "test_a.py").write_text("def test_a(): pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "seed"], cwd=repo, check=True)
    c0 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()

    (repo / "backend" / "tests" / "test_a.py").write_text("def test_a(): assert 1\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "tests-only"], cwd=repo, check=True)
    c1 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    assert subprocess.check_output(["bash", str(RELEASE_REQUIRED_SH), c0, c1], cwd=repo, text=True).strip() == "false"

    subprocess.run(["git", "mv", "backend/app/served.py", "backend/tests/served.py"], cwd=repo, check=True)
    subprocess.run(["git", "commit", "-qm", "move-out-of-app"], cwd=repo, check=True)
    c2 = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()
    assert subprocess.check_output(["bash", str(RELEASE_REQUIRED_SH), c1, c2], cwd=repo, text=True).strip() == "true"


def test_parallel_runner_covers_all_eight_shards_four_workers_without_drop_or_duplicate():
    ci = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    shards = ci["jobs"]["backend-tests"]["strategy"]["matrix"]["shard"]
    assert shards == list(range(1, 9))
    planned = ci_shard_parallel.collect_shard_worker_plan(len(shards), 4)
    expected = ci_shard.discover_test_files()
    assert len(planned) == len(set(planned)), "duplicate file across workers/shards"
    assert set(planned) == set(expected), f"diff: {set(planned) ^ set(expected)}"
    for name in ci_shard_parallel.SERIAL_ONLY_TESTS:
        assert (BACKEND_DIR / name).is_file(), f"missing named serial-only test: {name}"


def test_parallel_runner_never_swallows_worker_failure_or_signal_kill():
    for bad_rc in (1, 2, -9, -15):
        seen = []

        def fake_runner(label, bucket, extra_args, _bad=bad_rc):
            seen.append((label, tuple(bucket)))
            rc = _bad if label.startswith("worker 2/") else 0
            return label, bucket, rc, 0.01, f"rc={rc}"

        files = [f"tests/test_fake_{i}.py" for i in range(6)]
        rc = ci_shard_parallel.run_files_parallel(files, workers=4, runner=fake_runner)
        assert rc != 0, f"swallowed worker failure rc={bad_rc}"
        assert sorted(f for _, b in seen for f in b) == sorted(files)


def test_parallel_runner_executes_serial_only_tests_after_parallel_workers():
    order: list[str] = []

    def fake_runner(label, bucket, extra_args):
        order.append(label)
        return label, bucket, 0, 0.01, "ok"

    serial_target = ci_shard_parallel.SERIAL_ONLY_TESTS[0]
    files = ["tests/test_alpha.py", serial_target, "tests/test_beta.py"]
    rc = ci_shard_parallel.run_files_parallel(files, workers=4, runner=fake_runner)
    assert rc == 0
    assert order[-1].startswith("serial "), order


def test_changed_pg_test_alongside_unit_tested_route_stays_subset_with_db_groups(tmp_path):
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci-fast-gate-housekeeping-tests.txt").write_text("")
    app_dir = tmp_path / "backend" / "app" / "routes"
    tests_dir = tmp_path / "backend" / "tests" / "integration"
    app_dir.mkdir(parents=True)
    tests_dir.mkdir(parents=True)
    (tmp_path / "backend" / "tests" / "test_startup.py").write_text("def test_s(): pass\n")
    (app_dir / "example_route.py").write_text("VALUE = 1\n")
    (tmp_path / "backend" / "tests" / "test_example_route.py").write_text(
        "from app.routes import example_route\ndef test_unit(): assert example_route.VALUE == 1\n"
    )
    (tests_dir / "test_example_route_pg.py").write_text(
        "import pytest\npytestmark = pytest.mark.integration\nfrom app.routes import example_route\ndef test_pg(): assert example_route.VALUE == 1\n"
    )

    out = pr_impact.analyze_pr_impact(
        tmp_path,
        [
            "backend/app/routes/example_route.py",
            "backend/tests/test_example_route.py",
            "backend/tests/integration/test_example_route_pg.py",
        ],
        scope="full",
    )
    assert out["pr_mode"] == "subset"
    assert out["run_db_groups"] is True
    assert out["pr_tests"] == ["tests/test_example_route.py", "tests/test_startup.py"]


def test_package_init_reexports_do_not_fan_out_to_unrelated_siblings(tmp_path):
    root = _plant_repo(tmp_path)
    (root / "backend" / "app" / "routes" / "__init__.py").write_text(
        "from . import cal, feed\n", encoding="utf-8"
    )
    (root / "backend" / "app" / "routes" / "cal.py").write_text("X = 1\n", encoding="utf-8")
    (root / "backend" / "app" / "routes" / "feed.py").write_text("Y = 2\n", encoding="utf-8")
    (root / "backend" / "tests" / "test_cal.py").write_text(
        "from app.routes import cal\ndef test_c(): assert cal.X == 1\n", encoding="utf-8"
    )
    (root / "backend" / "tests" / "test_feed_sibling.py").write_text(
        "from app.routes import feed\ndef test_f(): assert feed.Y == 2\n", encoding="utf-8"
    )

    out = pr_impact.analyze_pr_impact(root, ["backend/app/routes/cal.py"], scope="full")
    assert out["pr_mode"] == "subset"
    assert out["pr_tests"] == ["tests/test_cal.py", "tests/test_startup.py"]


def test_parallel_runner_fails_closed_on_empty_file_list():
    import subprocess
    import sys
    import yaml

    assert ci_shard_parallel.run_files_parallel([], workers=4) == 1
    proc = subprocess.run(
        [sys.executable, "scripts/ci_shard_parallel.py", "--files-json", "[]"],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
    )
    assert proc.returncode != 0
    assert "0 test files to run" in proc.stderr

    wf = yaml.safe_load((REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    assert "format('ci-push-master-{0}', github.sha)" in wf["concurrency"]["group"]
    for jn in ("change-scope", "fast-gate"):
        assert wf["jobs"][jn]["outputs"]["superseded"] == "${{ steps.head_check.outputs.superseded }}"
        assert any("ci-master-superseded.sh" in str(s.get("run", "")) for s in wf["jobs"][jn]["steps"])
    deploy_if = wf["jobs"]["deploy-after-full"]["if"]
    assert "needs.change-scope.outputs.superseded != 'true'" in deploy_if
    assert "needs.fast-gate.outputs.superseded != 'true'" in deploy_if


def test_forced_full_rule_covers_every_class_on_real_repo():
    """Every forced-full path class must fall back to full_pr on the real repo."""
    forced_paths = (
        ".github/workflows/ci.yml",
        ".claude/approvals.yml",
        ".Codex/handoff/QUEUE.md",
        "backend/requirements.txt",
        "backend/tests/conftest.py",
        "Procfile",
        "runtime.txt",
        "app.json",
        "backend/app/main.py",
        "backend/app/database.py",
        "backend/app/celery_app.py",
        "backend/app/config/league_configs.py",
        "backend/app/tasks/__init__.py",
        "backend/scripts/ci_shard.py",
        "backend/scripts/ci_shard_parallel.py",
    )
    for path in forced_paths:
        out = pr_impact.analyze_pr_impact(REPO_ROOT, [path], scope="full")
        assert out["pr_mode"] == "full_pr", (path, out)
        assert out["pr_tests"] == [], (path, out)


def test_doc_and_claude_paths_consult_graph_on_real_repo(real_index):
    """Docs referenced by tests select them; .claude/ fails closed; unreferenced docs stay none."""
    charter_out = pr_impact.analyze_pr_impact(
        REPO_ROOT,
        ["docs/audits/latency/lat-p099-cold-path-charter.md"],
        scope="full",
        _index=real_index,
    )
    assert charter_out["pr_mode"] == "subset", charter_out
    assert "tests/test_cold_path_charter.py" in charter_out["pr_tests"], charter_out

    for path in (".claude/approvals.yml", ".Codex/handoff/QUEUE.md"):
        forced_out = pr_impact.analyze_pr_impact(REPO_ROOT, [path], scope="full")
        assert forced_out["pr_mode"] == "full_pr", (path, forced_out)
        assert forced_out["pr_tests"] == [], (path, forced_out)

    for root_doc in ("CLAUDE.md", "AGENTS.md"):
        root_doc_out = pr_impact.analyze_pr_impact(
            REPO_ROOT, [root_doc], scope="full", _index=real_index
        )
        assert root_doc_out["pr_mode"] == "subset", (root_doc, root_doc_out)
        assert "tests/test_claude_md_size.py" in root_doc_out["pr_tests"], (root_doc, root_doc_out)

    unreferenced_path = "/".join(("docs", "unreferenced", "absent-553")) + "." + "md"
    unreferenced_doc_out = pr_impact.analyze_pr_impact(
        REPO_ROOT,
        [unreferenced_path],
        scope="full",
        _index=real_index,
    )
    assert unreferenced_doc_out["pr_mode"] == "none", unreferenced_doc_out
    assert unreferenced_doc_out["pr_tests"] == [], unreferenced_doc_out


def test_indexed_closure_matches_reference_matcher_on_multihop_and_prefix_imports():
    """O(E) reverse-index BFS must match `_matches_changed_module` identically, fast."""
    import time

    mod_deps = {
        "app.tasks.backfill_winners": {"app.utils.task_verdict"},
        "app.utils.task_verdict": set(),
        "scripts.ci_helper": {"app.tasks.backfill_winners"},
        "tests.helpers.chain_a": {"app.tasks.backfill_winners.run_phase"},
        "tests.helpers.chain_b": {"helpers.chain_a", "ci_helper"},
        "tests.test_direct": {"app.utils.task_verdict"},
        "tests.test_via_helper": {"tests.helpers.chain_b"},
        "tests.test_via_prefix": {"app.tasks.backfill_winners.sub"},
        "tests.test_via_test_chain": {"test_direct.helper"},
        "tests.test_unrelated": {"app.routes.feed"},
    }
    # Add 250 chained synthetic test helpers/modules to catch quadratic regression.
    prev = "tests.helpers.chain_b"
    for i in range(250):
        nxt = f"tests.helpers.hop_{i}"
        mod_deps[nxt] = {prev}
        prev = nxt
    mod_deps["tests.test_deep_hop"] = {prev}
    for i in range(250):
        mod_deps[f"tests.test_fanout_{i}"] = {"tests.helpers.hop_10"}

    mod_to_repo_path = {
        "app.tasks.backfill_winners": "backend/app/tasks/backfill_winners.py",
        "app.utils.task_verdict": "backend/app/utils/task_verdict.py",
        "scripts.ci_helper": "backend/scripts/ci_helper.py",
    }
    rev_test_deps, rev_caller_deps = pr_impact._build_reverse_indices(mod_deps, mod_to_repo_path)

    target = "app.utils.task_verdict"
    ref_direct = {
        mod
        for mod, refs in mod_deps.items()
        if not mod.startswith("tests.") and pr_impact._matches_changed_module(refs, target)
    }
    idx_direct = set()
    for key in pr_impact._module_lookup_keys(target):
        idx_direct.update(rev_caller_deps.get(key, ()))
    assert idx_direct == ref_direct == {"app.tasks.backfill_winners"}

    seeds = {target, *idx_direct}
    ref_affected = set(seeds)
    while True:
        nxt = set(ref_affected)
        for mod, refs in mod_deps.items():
            if mod.startswith("tests.") and any(
                pr_impact._matches_changed_module(refs, t) for t in ref_affected
            ):
                nxt.add(mod)
        if nxt == ref_affected:
            break
        ref_affected = nxt

    t0 = time.perf_counter()
    idx_affected = pr_impact._propagate_test_closure(seeds, mod_deps, rev_test_deps)
    elapsed = time.perf_counter() - t0
    assert idx_affected == ref_affected
    assert "tests.test_deep_hop" in idx_affected
    assert "tests.test_via_helper" in idx_affected
    assert "tests.test_via_test_chain" in idx_affected
    assert "tests.test_unrelated" not in idx_affected
    assert elapsed < 0.5, f"closure regressed to {elapsed:.3f}s"


def test_hub_fanout_and_forced_full_keep_db_groups_when_any_changed_file_hits_pg(tmp_path):
    """#14681: early full_pr fallback must never drop run_db_groups for a PG-tested module."""
    root = _plant_repo(tmp_path)
    (root / "backend" / "app" / "services" / "no_pg_service.py").write_text("Z = 3\n", encoding="utf-8")
    (root / "backend" / "app" / "routes" / "no_pg_route.py").write_text(
        "from app.services import no_pg_service\n", encoding="utf-8"
    )
    (root / "backend" / "app" / "routes" / "hub_route.py").write_text("HUB = 1\n", encoding="utf-8")
    for idx in range(pr_impact.MAX_APP_FANOUT + 5):
        (root / "backend" / "app" / "services" / f"caller_{idx}.py").write_text(
            "from app.routes import hub_route\n", encoding="utf-8"
        )
    pg_dir = root / "backend" / "tests" / "integration"
    pg_dir.mkdir(parents=True)
    (pg_dir / "test_widget_pg.py").write_text(
        "import pytest\npytestmark = pytest.mark.integration\nfrom app.routes import alpha_routes\n",
        encoding="utf-8",
    )

    clean_out = pr_impact.analyze_pr_impact(root, ["backend/app/services/no_pg_service.py"], scope="full")
    assert clean_out["run_db_groups"] is False

    hub_with_pg = pr_impact.analyze_pr_impact(
        root,
        ["backend/app/routes/hub_route.py", "backend/app/services/widget_alpha.py"],
        scope="full",
    )
    assert hub_with_pg["pr_mode"] == "full_pr"
    assert hub_with_pg["run_db_groups"] is True

    forced_with_pg = pr_impact.analyze_pr_impact(
        root,
        [".github/workflows/ci.yml", "backend/app/services/widget_alpha.py"],
        scope="full",
    )
    assert forced_with_pg["pr_mode"] == "full_pr"
    assert forced_with_pg["run_db_groups"] is True


def test_real_repo_venue_poll_and_14551_set_trigger_db_groups_while_non_pg_does_not(real_index):
    """#14681 both-sides guard on the real repository graph."""
    poll_only = pr_impact.analyze_pr_impact(
        REPO_ROOT, ["backend/app/tasks/venue_poll_30s.py"], scope="full", _index=real_index
    )
    assert poll_only["run_db_groups"] is True

    multi_14551 = pr_impact.analyze_pr_impact(
        REPO_ROOT,
        [
            "backend/app/routes/events.py",
            "backend/app/tasks/venue_poll_30s.py",
            "backend/tests/integration/test_futures_price_refresh_writes_pg.py",
            "/".join(("frontend", "components", "DuringPlayerPropsMatrix.tsx")),
        ],
        scope="full",
        _index=real_index,
    )
    assert multi_14551["pr_mode"] == "full_pr"
    assert multi_14551["run_db_groups"] is True

    non_pg_only = pr_impact.analyze_pr_impact(
        REPO_ROOT, ["backend/app/services/pexels_service.py"], scope="full", _index=real_index
    )
    assert non_pg_only["run_db_groups"] is False


def test_script_changes_under_backend_or_root_scripts_include_outbound_tag_guard(tmp_path, real_index):
    """Any change under backend/scripts/ or scripts/ must run test_agent_origin_outbound_tag.py
    even when AST dependency placement selects a bounded PR subset (#14855 follow-up)."""
    root = _plant_repo(tmp_path)
    (root / "backend" / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "backend" / "scripts" / "sample_probe.py").write_text("VALUE = 1\n", encoding="utf-8")
    (root / "backend" / "tests" / "test_sample_probe.py").write_text(
        "from scripts import sample_probe\n", encoding="utf-8"
    )
    (root / "backend" / "tests" / "test_agent_origin_outbound_tag.py").write_text(
        "def test_ok():\n    pass\n", encoding="utf-8"
    )

    backend_script_subset = pr_impact.analyze_pr_impact(
        root, ["backend/scripts/sample_probe.py"], scope="full"
    )
    assert backend_script_subset["pr_mode"] == "subset"
    assert "tests/test_sample_probe.py" in backend_script_subset["pr_tests"]
    assert "tests/test_agent_origin_outbound_tag.py" in backend_script_subset["pr_tests"]

    # Non-script backend edits must NOT pull test_agent_origin_outbound_tag.py into subset.
    app_subset = pr_impact.analyze_pr_impact(
        root, ["backend/app/services/widget_alpha.py"], scope="full"
    )
    assert "tests/test_agent_origin_outbound_tag.py" not in app_subset["pr_tests"]

    # #14855 exact file regression on the real repository graph.
    real_14855 = pr_impact.analyze_pr_impact(
        REPO_ROOT,
        [
            "backend/scripts/plan_2288_polymarket_mlb_props.py",
            "backend/tests/test_plan_2288_polymarket_mlb_props.py",
        ],
        scope="full",
        _index=real_index,
    )
    assert real_14855["pr_mode"] == "subset"
    assert "tests/test_plan_2288_polymarket_mlb_props.py" in real_14855["pr_tests"]
    assert "tests/test_agent_origin_outbound_tag.py" in real_14855["pr_tests"]

    # Root scripts/ (if unplaced -> full_pr, which runs all shards incl. outbound tag;
    # and if placed via path reference -> subset still includes outbound tag).
    (root / "scripts" / "root_probe.py").write_text("X = 1\n", encoding="utf-8")
    root_script_out = pr_impact.analyze_pr_impact(root, ["scripts/root_probe.py"], scope="full")
    assert root_script_out["pr_mode"] == "full_pr"
