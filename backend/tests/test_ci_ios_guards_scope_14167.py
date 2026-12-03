"""#14167: any PR changing ios/ runs frontend/__tests__/ios/ in hosted checks.

Pure ios/ PRs (scope == 'native') already execute `npx jest --ci __tests__/ios/`
inside `native-backend-readers`. Mixed PRs (e.g. ios/ + backend/tests/, like #14437)
have scope != 'native' and has_frontend == 'false', so both `native-backend-readers`
and `frontend-build` skip. `fast-gate` now runs `npx jest --ci __tests__/ios/` whenever
`has_ios == 'true'` on a non-native, non-frontend-build PR without running the full
Next.js website build.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
CI_PATH = REPO / ".github" / "workflows" / "ci.yml"
IMPACT_SCRIPT = REPO / "tools" / "release" / "pr_impact_tests.py"
IOS_GUARD_CMD_RE = re.compile(r"npx jest --ci __tests__/ios/\s*$")


def _ci_jobs() -> dict:
    return yaml.safe_load(CI_PATH.read_text(encoding="utf-8"))["jobs"]


def _eval_pr_condition(expr: str, outputs: dict[str, str], *, event_name: str = "pull_request") -> bool:
    """Evaluate a simple ci.yml `if:` expression over change-scope outputs."""
    rendered = expr
    rendered = rendered.replace("github.event_name", repr(event_name))
    for key, val in outputs.items():
        rendered = rendered.replace(f"needs.change-scope.outputs.{key}", repr(val))
    rendered = rendered.replace(" && ", " and ").replace(" || ", " or ")
    assert "${{" not in rendered and "needs." not in rendered and "github." not in rendered, rendered
    return bool(eval(rendered, {"__builtins__": {}}, {}))  # noqa: S307


def test_pure_ios_pr_selects_native_and_runs_ios_guard_suites(tmp_path: Path) -> None:
    """An ios/-only PR chooses scope=native and runs frontend/__tests__/ios/ in native-backend-readers."""
    subprocess.run(["git", "init", "-q", "-b", "master"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "t@example.com"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "t"], cwd=tmp_path, check=True)
    swift = tmp_path / "ios/Bain Luck/Bain Luck/Views/DiscoverView.swift"
    swift.parent.mkdir(parents=True, exist_ok=True)
    swift.write_text("struct DiscoverView {}\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "base"], cwd=tmp_path, check=True)
    base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    swift.write_text("struct DiscoverView { let x = 1 }\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "ios edit"], cwd=tmp_path, check=True)
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()

    res = subprocess.run(
        [sys.executable, str(IMPACT_SCRIPT), "--base", base, "--head", head, "--scope", "native", "--root", str(tmp_path), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    impact = json.loads(res.stdout)
    assert impact["has_ios"] is True
    assert impact["has_frontend"] is False

    # Mixed ios/ + backend/ PR triggers fast-gate iOS guards step without frontend-build.
    mixed_be = tmp_path / "backend/tests/test_example.py"
    mixed_be.parent.mkdir(parents=True, exist_ok=True)
    mixed_be.write_text("def test_ok():\n    pass\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "add backend test"], cwd=tmp_path, check=True)
    mixed_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=tmp_path, text=True).strip()
    mixed_res = subprocess.run(
        [sys.executable, str(IMPACT_SCRIPT), "--base", base, "--head", mixed_head, "--scope", "full", "--root", str(tmp_path), "--json"],
        capture_output=True,
        text=True,
        check=True,
    )
    mixed_impact = json.loads(mixed_res.stdout)
    assert mixed_impact["has_ios"] is True
    assert mixed_impact["has_frontend"] is False

    jobs = _ci_jobs()
    native_job = jobs["native-backend-readers"]
    outputs = {
        "live": "false",
        "scope": "native",
        "has_frontend": "false",
        "has_ios": "true",
    }
    assert _eval_pr_condition("needs.change-scope.outputs.scope == 'native' && needs.change-scope.outputs.live != 'true'", outputs)
    run_step = next(s for s in native_job["steps"] if "jest" in str(s.get("run", "")))
    assert IOS_GUARD_CMD_RE.search(run_step["run"])

    # fast-gate mixed-ios step must NOT duplicate the run when scope == native.
    fg_step = next(s for s in jobs["fast-gate"]["steps"] if "14167" in str(s.get("name", "")) and "Run" in str(s.get("name", "")))
    assert _eval_pr_condition(fg_step["if"], outputs) is False


def test_mixed_ios_and_backend_pr_runs_ios_guards_without_full_website_build() -> None:
    """A mixed ios/ + backend/ PR skips native-backend-readers and frontend-build, so fast-gate runs __tests__/ios/."""
    jobs = _ci_jobs()
    setup_step = next(s for s in jobs["fast-gate"]["steps"] if s.get("name") == "Setup Node for mixed ios/ guard suites (#14167)")
    run_step = next(s for s in jobs["fast-gate"]["steps"] if s.get("name") == "Run the iOS guard suites for mixed ios/ PRs (#14167)")
    assert setup_step["if"] == run_step["if"]
    assert run_step["working-directory"] == "frontend"
    assert "npm ci" in run_step["run"]
    assert IOS_GUARD_CMD_RE.search(run_step["run"])
    assert "npm run build" not in run_step["run"]
    assert "continue-on-error" not in run_step and "--passWithNoTests" not in run_step["run"]

    mixed_outputs = {
        "live": "false",
        "scope": "full",
        "has_frontend": "false",
        "has_ios": "true",
    }
    assert _eval_pr_condition(run_step["if"], mixed_outputs) is True

    # Non-ios backend PR never pays Node/Jest setup.
    backend_outputs = {
        "live": "false",
        "scope": "full",
        "has_frontend": "false",
        "has_ios": "false",
    }
    assert _eval_pr_condition(run_step["if"], backend_outputs) is False

    # Frontend+ios PR already runs jest in frontend-build (which runs the full suite).
    mixed_fe_outputs = {
        "live": "false",
        "scope": "full",
        "has_frontend": "true",
        "has_ios": "true",
    }
    assert _eval_pr_condition(run_step["if"], mixed_fe_outputs) is False
