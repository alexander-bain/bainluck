"""Contract tests for the nightly hosted full iPhone suite proposal."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOW_PATH = REPO_ROOT / ".github" / "workflows" / "nightly-iphone-tests.yml"
SCRIPT_PATH = REPO_ROOT / "tools" / "nightly-iphone-tests.sh"
ISSUE_FORMATTER_PATH = REPO_ROOT / "tools" / "nightly_iphone_issue.py"

_SPEC = importlib.util.spec_from_file_location("nightly_iphone_issue", ISSUE_FORMATTER_PATH)
assert _SPEC is not None and _SPEC.loader is not None
ISSUE_FORMATTER = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ISSUE_FORMATTER)

STEP_PATH = REPO_ROOT / "tools" / "nightly_iphone_step.py"
_STEP_SPEC = importlib.util.spec_from_file_location("nightly_iphone_step", STEP_PATH)
assert _STEP_SPEC is not None and _STEP_SPEC.loader is not None
STEP = importlib.util.module_from_spec(_STEP_SPEC)
_STEP_SPEC.loader.exec_module(STEP)


def test_nightly_iphone_workflow_triggers_only_on_schedule_and_dispatch():
    wf = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    on = wf.get("on", wf.get(True))
    assert set(on) == {"schedule", "workflow_dispatch"}
    assert "pull_request" not in on
    assert "push" not in on
    assert isinstance(on["schedule"], list) and len(on["schedule"]) == 1
    assert "cron" in on["schedule"][0]

    assert wf["concurrency"] == {
        "group": "nightly-iphone-tests",
        "cancel-in-progress": False,
    }
    assert wf["permissions"] == {"contents": "read", "issues": "write"}

    job = wf["jobs"]["iphone-full-suite"]
    assert job["runs-on"] == "xcode-27"
    assert job["timeout-minutes"] <= 120
    wf_text = WORKFLOW_PATH.read_text(encoding="utf-8")
    assert "$0.00" in wf_text
    assert "2:30 AM PT in winter, 3:30 AM in summer" in wf_text
    assert "5:00 AM PT" in wf_text
    assert "24-61 minutes" in wf_text
    run_blobs = "\n".join(s.get("run", "") for s in job["steps"])
    assert "tools/nightly-iphone-tests.sh" in run_blobs
    assert "tools/nightly_iphone_issue.py" in run_blobs
    assert "Failed check: nightly iPhone test suite (" in run_blobs
    assert "Flaky:" not in run_blobs
    assert "Rig:" not in run_blobs
    upload_step = next(
        s for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact")
    )
    assert upload_step.get("if") == "always()"


def test_nightly_iphone_runner_script_runs_whole_scheme_with_cleanup():
    text = SCRIPT_PATH.read_text(encoding="utf-8")
    proc = subprocess.run(["bash", "-n", str(SCRIPT_PATH)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr

    non_comment = "\n".join(
        line for line in text.splitlines() if not line.lstrip().startswith("#")
    )
    assert "-scheme BainLuckTests" in non_comment
    assert "-only-testing" not in non_comment
    assert "-skip-testing" not in non_comment
    assert "xcrun simctl create" in non_comment
    assert "xcrun simctl delete" in non_comment
    assert "trap cleanup EXIT" in non_comment
    assert "watch_iphone_receipt.py" in non_comment
    assert "--min-tests 7800" in non_comment
    assert "--min-tests 1\n" not in non_comment


def test_the_script_ends_itself_before_the_hosted_job_is_cancelled():
    """#14412: every scheduled night from Nov 30 on was cancelled at the job's limit,
    so nobody got a result. The script's own limit leaves 8 minutes for the rest."""
    job = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))["jobs"]["iphone-full-suite"]
    text = SCRIPT_PATH.read_text(encoding="utf-8")
    budget = int(text.split('BUDGET_SECONDS="${NIGHTLY_IPHONE_BUDGET_SECONDS:-')[1].split("}")[0])
    assert budget <= (job["timeout-minutes"] - 8) * 60
    for long_step in ("xcodebuild build-for-testing", "xcodebuild test-without-building"):
        (line,) = [x for x in text.splitlines() if long_step in x]
        assert line.strip().startswith("step "), line


_STUBS = {
    "xcrun": """#!/bin/bash
case "$*" in
  "simctl list --json") cat "$STUB_DIR/simulators.json" ;;
  *--show-sdk-version*) echo 27.2 ;;
  "simctl create"*) echo SIM-1 ;;
esac
echo "xcrun $*" >> "$STUB_DIR/calls.txt"
""",
    "xcodebuild": """#!/bin/bash
echo "xcodebuild $*" >> "$STUB_DIR/calls.txt"
case "$1" in
  build-for-testing) echo "${STUB_BUILD_SAYS:-building}"; exit "${STUB_BUILD_EXIT:-0}" ;;
  test-without-building) cat "$STUB_DIR/tests.txt"; exit "${STUB_TEST_EXIT:-0}" ;;
esac
""",
}


def _run_script(tmp_path, tests_log="", **env):
    stubs = tmp_path / "bin"
    stubs.mkdir()
    for name, body in _STUBS.items():
        (stubs / name).write_text(body)
        (stubs / name).chmod(0o755)
    runtime = "com.apple.CoreSimulator.SimRuntime.iOS-27-2"
    (stubs / "simulators.json").write_text(json.dumps({
        "runtimes": [{"identifier": runtime, "version": "27.2", "isAvailable": True}],
        "devices": {runtime: [{"deviceTypeIdentifier": "iPhone-17", "isAvailable": True}]},
    }))
    (stubs / "tests.txt").write_text(tests_log)
    out = tmp_path / "out"
    proc = subprocess.run(
        ["bash", str(SCRIPT_PATH)], capture_output=True, text=True, timeout=120,
        env={**os.environ, "PATH": f"{stubs}:{os.environ['PATH']}", "STUB_DIR": str(stubs),
             "NIGHTLY_IPHONE_OUT": str(out), **env},
    )
    return proc, out, (stubs / "calls.txt").read_text()


def test_a_whole_night_builds_once_runs_every_test_and_prints_the_slowest_classes(tmp_path):
    log = (
        "Test Case '-[BainLuckTests.QuickTests testOne]' started.\n"
        "Test Case '-[BainLuckTests.QuickTests testOne]' passed (0.002 seconds).\n"
        "Test Case '-[BainLuckTests.SlowTests testTwo]' started.\n"
        "Test Case '-[BainLuckTests.SlowTests testTwo]' passed (41.500 seconds).\n"
        "Test Suite 'All tests' passed at 2020-01-02 03:04:05.000.\n"
        "\t Executed 7801 tests, with 0 failures (0 unexpected) in 41.502 (42.000) seconds\n"
        "** TEST EXECUTE SUCCEEDED **\n"
    )
    proc, out, calls = _run_script(tmp_path, log)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert calls.count("xcodebuild build-for-testing") == 1
    assert calls.count("xcodebuild test-without-building") == 1
    assert "simctl delete SIM-1" in calls
    assert json.loads((out / "receipt.json").read_text())["verdict"] == "PASS"
    assert "2 tests finished in 0.7 minutes of test time" in proc.stdout
    assert proc.stdout.index("SlowTests") < proc.stdout.index("QuickTests")


def test_a_red_night_names_every_failed_test_in_the_job_log(tmp_path):
    """The first night that ended in time printed "8 failed" and no name: the names were
    only in the uploaded file, which not every reader of the log can open (#14412)."""
    log = (
        "Test Case '-[BainLuckTests.QuickTests testOne]' started.\n"
        "Test Case '-[BainLuckTests.QuickTests testOne]' passed (0.002 seconds).\n"
        "Test Case '-[BainLuckTests.EarlyTests testTwo]' started.\n"
        "/work/ios/EarlyTests.swift:12: error: -[BainLuckTests.EarlyTests testTwo] : XCTAssertTrue failed - a made-up reason\n"
        "Test Case '-[BainLuckTests.EarlyTests testTwo]' failed (0.300 seconds).\n"
        + "Test Case '-[BainLuckTests.QuickTests testMany]' started.\n"
        "Test Case '-[BainLuckTests.QuickTests testMany]' passed (0.001 seconds).\n" * 60
        + "Test Case 'LateTests.testThree()' started.\n"
        "Test Case 'LateTests.testThree()' failed (0.400 seconds).\n"
        "Test Case '-[BainLuckTests.LastTests testFour]' started.\n"
    )
    proc, out, _ = _run_script(tmp_path, log, STUB_TEST_EXIT="65")
    assert proc.returncode != 0
    summary = proc.stdout.splitlines()
    assert [x.split()[1] for x in summary if x.startswith("  failed  ")] == [
        "EarlyTests.testTwo",
        "LateTests.testThree",
    ]
    assert "Still running when the log ended: LastTests.testFour" in summary
    # The job log is public: no path, no target, no check's text. The saved file has it all.
    for kept_back in ("/work", "BainLuckTests.EarlyTests", "XCTAssertTrue", "made-up reason"):
        assert kept_back not in proc.stdout + proc.stderr
        assert kept_back in (out / "tests.log").read_text()


def test_a_broken_build_names_its_files_and_lines_only(tmp_path):
    says = (
        "/work/ios/Bain Luck/CardView.swift:41:9: error: cannot find 'secretName' in scope\n"
        "/work/ios/Bain Luck/CardView.swift:41:9: error: cannot find 'secretName' in scope\n"
        "/work/ios/Bain Luck/RowView.swift:7:1: error: expected declaration\n"
        "** TEST BUILD FAILED **"
    )
    proc, out, _ = _run_script(tmp_path, STUB_BUILD_EXIT="65", STUB_BUILD_SAYS=says)
    summary = proc.stdout.splitlines()
    at = summary.index("The build did not finish: 2 compile error(s).")
    assert summary[at + 1 : at + 3] == ["  error  CardView.swift:41", "  error  RowView.swift:7"]
    for kept_back in ("/work", "secretName", "expected declaration"):
        assert kept_back not in proc.stdout + proc.stderr
        assert kept_back in (out / "build.log").read_text()


@pytest.mark.parametrize(
    "env,exit_code",
    [({"NIGHTLY_IPHONE_BUDGET_SECONDS": "0"}, 124), ({"STUB_BUILD_EXIT": "65"}, 65)],
)
def test_a_night_that_runs_out_or_cannot_build_still_leaves_a_receipt(tmp_path, env, exit_code):
    proc, out, calls = _run_script(tmp_path, **env)
    assert proc.returncode != 0
    assert "test-without-building" not in calls
    receipt = json.loads((out / "receipt.json").read_text())
    assert receipt["verdict"] == "UNPAID" and receipt["exit_code"] == exit_code
    assert f"exit code {exit_code}" in proc.stdout


def test_a_step_past_its_time_is_stopped_and_its_log_names_the_running_test(tmp_path):
    log = tmp_path / "tests.log"
    child = (
        "import time\n"
        "print(\"Test Case '-[BainLuckTests.FirstTests testDone]' started.\")\n"
        "print(\"Test Case '-[BainLuckTests.FirstTests testDone]' failed (1.250 seconds).\")\n"
        "print(\"Test Case '-[BainLuckTests.StuckTests testForever]' started.\", flush=True)\n"
        "time.sleep(600)\n"
    )
    ready = time.monotonic()
    assert STEP.run_step([sys.executable, "-c", child], log, 5, grace_seconds=0.5) == 124
    assert time.monotonic() - ready < 60
    said = "\n".join(STEP.describe(log.read_text()))
    assert "1 tests finished" in said and "1 failed" in said
    assert "Still running when the log ended: StuckTests.testForever" in said


def test_a_night_stopped_by_its_own_limit_calls_nothing_mended():
    """Past the floor and still cut short: the tests it never reached are not mended (#14412)."""

    def night(day, failed, exit_code, *earlier):
        receipt = {
            "exit_code": exit_code, "tests": 9000, "failed": len(failed), "timed_out": 0,
            "min_tests": 7800, "below_min_tests": False, "failed_tests": failed, "timed_out_tests": [],
        }
        return ISSUE_FORMATTER.format_issue_comment(
            receipt, run_date=f"2026-06-{day}", sha="abc1234", run_url="https://example.invalid/runs/1", prior_bodies=earlier
        )

    first = night(14, ["WinTests.testLate"], 65)
    cut = night(15, ["AppleTests.testNew"], 124, first)
    assert cut.splitlines()[1] == "1 new (incomplete run; unexecuted tests not counted as now passing)"
    assert "Now passing" not in cut
    assert "Stopped at its own time limit, so not every test ran." in cut
    after = night(16, ["WinTests.testLate"], 65, first, cut)
    assert after.splitlines()[1] == "0 new, 0 now pass", "a cut night is no measure for the next one"


def test_nightly_iphone_issue_formatter_tracks_first_night_diffs_and_incomplete_runs():
    night1_receipt = {
        "sha": "aaa1111",
        "exit_code": 65,
        "verdict": "UNPAID",
        "tests": 8763,
        "passed": 8759,
        "failed": 3,
        "timed_out": 1,
        "min_tests": 7800,
        "below_min_tests": False,
        "failed_tests": [
            "AlphaTests.testOld1",
            "BetaTests.testOld2",
            "GammaTests.testFixedA",
        ],
        "timed_out_tests": ["ThemeCollectionReaderTests.testFixedTimeout"],
    }
    night1_md = ISSUE_FORMATTER.format_issue_comment(
        night1_receipt,
        run_date="2026-06-15",
        sha="aaa1111",
        run_url="https://example.invalid/runs/1",
        prior_bodies=(),
    )
    n1_lines = night1_md.splitlines()
    assert n1_lines[0] == "Jun 15: 8,763 run, 3 failed, 1 timed out"
    assert n1_lines[1] == "first night"
    assert "<details>" in night1_md
    assert "- `AlphaTests.testOld1`" in night1_md
    assert "- `ThemeCollectionReaderTests.testFixedTimeout` (timed out)" in night1_md

    night2_receipt = {
        "sha": "bbb2222",
        "exit_code": 65,
        "verdict": "UNPAID",
        "tests": 8800,
        "passed": 8795,
        "failed": 5,
        "timed_out": 0,
        "min_tests": 7800,
        "below_min_tests": False,
        "failed_tests": [
            "AlphaTests.testOld1",
            "BetaTests.testOld2",
            "DeltaTests.testNew1",
            "EpsilonTests.testNew2",
            "ZetaTests.testNew3",
        ],
        "timed_out_tests": [],
    }
    night2_md = ISSUE_FORMATTER.format_issue_comment(
        night2_receipt,
        run_date="2026-06-16",
        sha="bbb2222",
        run_url="https://example.invalid/runs/2",
        prior_bodies=[night1_md],
    )
    n2_lines = night2_md.splitlines()
    assert n2_lines[0] == "Jun 16: 8,800 run, 5 failed, 0 timed out"
    assert n2_lines[1] == "3 new, 2 now pass"
    assert "**New failures:**" in night2_md
    assert "- `DeltaTests.testNew1`" in night2_md
    assert "**Now passing:**" in night2_md
    assert "- `GammaTests.testFixedA`" in night2_md
    assert "- `ThemeCollectionReaderTests.testFixedTimeout`" in night2_md

    # Early crash (<7800 tests) reports floor breach and never becomes baseline for Night 3.
    early_crash_receipt = {
        "sha": "ccc3333",
        "exit_code": 65,
        "verdict": "UNPAID",
        "tests": 500,
        "passed": 498,
        "failed": 2,
        "timed_out": 0,
        "min_tests": 7800,
        "below_min_tests": True,
        "min_tests_reason": "Executed 500 tests, below minimum floor of 7800",
        "failed_tests": ["AlphaTests.testOld1", "CrashTests.testEarlyCrash"],
        "timed_out_tests": [],
    }
    crash_md = ISSUE_FORMATTER.format_issue_comment(
        early_crash_receipt,
        run_date="2026-06-17",
        sha="ccc3333",
        run_url="https://example.invalid/runs/3",
        prior_bodies=[night1_md, night2_md],
    )
    crash_lines = crash_md.splitlines()
    assert crash_lines[0] == "Jun 17: 500 run (below 7,800 floor), 2 failed, 0 timed out"
    assert crash_lines[1].startswith("1 new (incomplete run below 7,800 floor")
    assert "**Now passing:**" not in crash_md
    assert "Executed 500 tests, below minimum floor of 7800" in crash_md

    night4_md = ISSUE_FORMATTER.format_issue_comment(
        night2_receipt,
        run_date="2026-06-18",
        sha="ddd4444",
        run_url="https://example.invalid/runs/4",
        prior_bodies=[night1_md, night2_md, crash_md],
    )
    assert night4_md.splitlines()[1] == "0 new, 0 now pass"
