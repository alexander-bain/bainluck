"""Decision 668 / Call 170 guard tests for frontend-only CI and deploy skipping."""

from __future__ import annotations

import subprocess
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
CODEQL_YML = REPO_ROOT / ".github" / "workflows" / "codeql.yml"
HEROKU_RELEASE_SH = REPO_ROOT / ".github" / "scripts" / "heroku-release-required.sh"


def test_golden_baseline_floor_skips_frontend_and_native_only_prs():
    ci_wf = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    cond = ci_wf["jobs"]["golden-baseline-floor"]["if"]
    assert "needs.change-scope.outputs.scope != 'frontend'" in cond
    assert "needs.change-scope.outputs.scope != 'native'" in cond
    assert "pull_request" in cond


def test_fast_gate_skips_python_setup_and_housekeeping_only_on_frontend_prs():
    ci_wf = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))
    steps = ci_wf["jobs"]["fast-gate"]["steps"]
    expected_if = (
        "github.event_name != 'pull_request' || "
        "needs.change-scope.outputs.scope != 'frontend' || "
        "needs.change-scope.outputs.live == 'true'"
    )
    gated_steps = [
        next(s for s in steps if str(s.get("uses", "")).startswith("actions/checkout")),
        next(s for s in steps if s.get("name") == "Check call keywords across backend/app (#13281)"),
        next(s for s in steps if s.get("name") == "Post-deploy smoke rollback stand-in 500 dry-run (#13283)"),
        next(s for s in steps if str(s.get("uses", "")).startswith("actions/setup-python")),
        next(s for s in steps if s.get("name") == "Install dependencies"),
        next(s for s in steps if "run_fast_gate_housekeeping.py" in str(s.get("run", ""))),
    ]
    for step in gated_steps:
        assert step.get("if") == expected_if

    head_check = next(s for s in steps if s.get("id") == "head_check")
    assert "if" not in head_check


def test_codeql_python_pr_scope_step_only_skips_clean_frontend_prs():
    codeql_wf = yaml.safe_load(CODEQL_YML.read_text(encoding="utf-8"))
    job = codeql_wf["jobs"]["analyze"]
    assert job["strategy"]["matrix"]["language"] == ["python", "javascript-typescript"]

    steps = job["steps"]
    scope_step = next(
        s for s in steps if s.get("id") == "pr_scope"
    )
    assert "github.event_name == 'pull_request'" in scope_step["if"]
    assert "matrix.language == 'python'" in scope_step["if"]
    assert "GITHUB_OUTPUT" in scope_step["run"]
    assert "frontend/" in scope_step["run"]
    assert ".py" in scope_step["run"]

    for step_name in ("Initialize CodeQL", "Autobuild", "Perform CodeQL Analysis"):
        step = next(s for s in steps if s.get("name") == step_name)
        assert step.get("if") == "steps.pr_scope.outputs.run_scan != 'false'"

    # Push/schedule receipts and baseline wait remain unconditional on pr_scope.
    record_step = next(
        s for s in steps if s.get("name") == "Record CodeQL checkout provenance"
    )
    assert "pr_scope" not in record_step["if"]


def _init_repo(tmp_path: Path) -> tuple[str, str]:
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=tmp_path, check=True)
    fe_dir = "frontend"
    (tmp_path / "backend" / "app").mkdir(parents=True)
    (tmp_path / fe_dir / "app").mkdir(parents=True)
    (tmp_path / "backend" / "app" / "served.py").write_text("v1\n", encoding="utf-8")
    (tmp_path / fe_dir / "app" / "page.tsx").write_text("v1\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=tmp_path, check=True)
    base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    return base, fe_dir


def test_heroku_release_required_proof_fails_closed_for_backend_renames_and_unresolved(tmp_path: Path):
    base, fe_dir = _init_repo(tmp_path)

    # 1. Pure frontend/ edit -> false (server deploy safely skipped).
    (tmp_path / fe_dir / "app" / "page.tsx").write_text("v2\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "frontend-only"], cwd=tmp_path, check=True)
    head_fe = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    out_fe = subprocess.check_output(
        ["bash", str(HEROKU_RELEASE_SH), base, head_fe, "resolved"],
        cwd=tmp_path,
        text=True,
    ).strip()
    assert out_fe == "false"

    # Unresolved base fails closed -> true even for a frontend-only diff.
    out_unresolved = subprocess.check_output(
        ["bash", str(HEROKU_RELEASE_SH), base, head_fe, "unresolved"],
        cwd=tmp_path,
        text=True,
    ).strip()
    assert out_unresolved == "true"

    # 2. Moving/renaming backend/app/served.py -> frontend/app/served.py must fail closed (`true`)
    # because `--no-renames` surfaces the deleted backend path.
    subprocess.run(
        ["git", "mv", "backend/app/served.py", f"{fe_dir}/app/served.py"],
        cwd=tmp_path,
        check=True,
    )
    subprocess.run(["git", "commit", "-q", "-m", "rename backend into frontend"], cwd=tmp_path, check=True)
    head_rename = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    out_rename = subprocess.check_output(
        ["bash", str(HEROKU_RELEASE_SH), base, head_rename, "resolved"],
        cwd=tmp_path,
        text=True,
    ).strip()
    assert out_rename == "true"
