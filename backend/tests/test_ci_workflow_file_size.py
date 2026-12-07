"""GitHub refuses a workflow file over ~512,000 bytes, silently.

Measured twice: #11305's ci.yml at 512,135 bytes and #10090 attempt190's at
513,260 each got a "workflow file issue" run with zero jobs and NO CI run on
the pull request at all, while 511,542 ran (and #13212 hit 514,322 on
Nov 20, 2026 with the same silent 0-job failure). Nothing reddens; the CI row is
simply absent, which notice 28 reads as a STOP only if someone looks.

This guard fails above 508,000 bytes (4,000 bytes of headroom before GitHub's
512,000-byte cliff) so any branch pushing ci.yml near the limit turns red
locally before push.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
JUNIT_GATE_SCRIPT = REPO_ROOT / ".github" / "scripts" / "run-pg-junit-gate.sh"

GITHUB_REFUSES_ABOVE = 512_000
CI_YML_MAX_BYTES = 508_000


def test_ci_workflow_stays_under_githubs_file_size_limit():
    size = CI_YML.stat().st_size
    assert size <= CI_YML_MAX_BYTES, (
        f"ci.yml is {size:,} bytes (limit {CI_YML_MAX_BYTES:,}; GitHub refuses "
        f"above ~{GITHUB_REFUSES_ABOVE:,} with zero CI jobs). Move inline steps "
        "into .github/scripts/."
    )


def _run_pg_junit_gate(tmp_path: Path, tag: str, *gate_args: str, pytest_args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            "bash",
            str(JUNIT_GATE_SCRIPT),
            "--label",
            "#sample",
            "--junit",
            str(tmp_path / f"{tag}.xml"),
            "--log",
            str(tmp_path / f"{tag}.txt"),
            *gate_args,
            "--",
            *pytest_args,
        ],
        capture_output=True,
        text=True,
    )


def test_run_pg_junit_gate_script_enforces_count_skip_and_grep(tmp_path):
    """Guard every refusal promised in the header of .github/scripts/run-pg-junit-gate.sh."""
    good_test = tmp_path / "test_sample_ok.py"
    good_test.write_text(
        "def test_one():\n"
        "    print('\\n#SAMPLE PASS')\n"
        "    assert True\n\n"
        "def test_two():\n"
        "    assert 1 + 1 == 2\n",
        encoding="utf-8",
    )
    skip_test = tmp_path / "test_sample_skip.py"
    skip_test.write_text(
        "import pytest\n\n"
        "@pytest.mark.skip(reason='skipped')\n"
        "def test_skipped():\n"
        "    assert True\n",
        encoding="utf-8",
    )
    empty_test = tmp_path / "test_sample_empty.py"
    empty_test.write_text("# intentionally no tests collected\n", encoding="utf-8")
    fail_test = tmp_path / "test_sample_fail.py"
    fail_test.write_text("def test_boom():\n    assert False\n", encoding="utf-8")

    # 1. All passing with exact expected count + required grep + --require-file passes
    ok = _run_pg_junit_gate(
        tmp_path,
        "ok",
        "--expected",
        "2",
        "--require-grep",
        "^#SAMPLE PASS",
        "--require-file",
        "test_sample_ok",
        pytest_args=[str(good_test), "-s", "-p", "no:cacheprovider"],
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert "#sample GREEN on all 2 tests" in ok.stdout

    # 2. Wrong expected count fails closed
    wrong_count = _run_pg_junit_gate(
        tmp_path,
        "wrong_count",
        "--expected",
        "3",
        pytest_args=[str(good_test), "-p", "no:cacheprovider"],
    )
    assert wrong_count.returncode != 0
    assert "expected 3" in (wrong_count.stdout + wrong_count.stderr)

    # 3. Every test skipped fails closed
    skipped = _run_pg_junit_gate(
        tmp_path,
        "skipped",
        "--expected",
        "1",
        pytest_args=[str(skip_test), "-p", "no:cacheprovider"],
    )
    assert skipped.returncode != 0
    assert "SKIPPED 1 test(s)" in (skipped.stdout + skipped.stderr)

    # 4. Nothing collected fails closed
    zero = _run_pg_junit_gate(
        tmp_path,
        "zero",
        "--min-tests",
        "1",
        pytest_args=[str(empty_test), "-p", "no:cacheprovider"],
    )
    assert zero.returncode != 0
    assert "collected ZERO tests" in (zero.stdout + zero.stderr)

    # 5. One failing test fails closed
    failed = _run_pg_junit_gate(
        tmp_path,
        "failed",
        "--expected",
        "1",
        pytest_args=[str(fail_test), "-p", "no:cacheprovider"],
    )
    assert failed.returncode != 0
    assert "RED: 1 failed" in (failed.stdout + failed.stderr)

    # 6a. Nonexistent path (pytest exit 4) fails closed
    missing_path = _run_pg_junit_gate(
        tmp_path,
        "missing_path",
        "--expected",
        "1",
        pytest_args=[str(tmp_path / "does_not_exist.py"), "-p", "no:cacheprovider"],
    )
    assert missing_path.returncode != 0
    assert "PYTEST EXIT CODE: 4" in (missing_path.stdout + missing_path.stderr)

    # 6b. Pytest exit outside (0, 1) after collecting/passing tests fails as harness error
    harness_dir = tmp_path / "harness_exit"
    harness_dir.mkdir()
    (harness_dir / "conftest.py").write_text(
        "def pytest_sessionfinish(session, exitstatus):\n"
        "    session.exitstatus = 3\n",
        encoding="utf-8",
    )
    (harness_dir / "test_inner_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    harness_err = _run_pg_junit_gate(
        tmp_path,
        "harness_err",
        "--expected",
        "1",
        pytest_args=[str(harness_dir / "test_inner_ok.py"), "--rootdir", str(harness_dir), "-p", "no:cacheprovider"],
    )
    assert harness_err.returncode != 0
    assert "pytest exit 3 is a harness story" in (harness_err.stdout + harness_err.stderr)

    # 7. --require-file naming a file with no executed cases fails closed
    missing_file = _run_pg_junit_gate(
        tmp_path,
        "missing_file",
        "--min-tests",
        "2",
        "--require-file",
        "test_sample_ok",
        "--require-file",
        "test_absent_file",
        pytest_args=[str(good_test), "-p", "no:cacheprovider"],
    )
    assert missing_file.returncode != 0
    assert "test_absent_file" in (missing_file.stdout + missing_file.stderr)
    assert "requires at least 2 cases" in (missing_file.stdout + missing_file.stderr)
