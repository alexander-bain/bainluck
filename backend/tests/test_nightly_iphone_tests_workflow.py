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

HALF_PATH = REPO_ROOT / "tools" / "nightly_iphone_half.py"
_HALF_SPEC = importlib.util.spec_from_file_location("nightly_iphone_half", HALF_PATH)
assert _HALF_SPEC is not None and _HALF_SPEC.loader is not None
HALF = importlib.util.module_from_spec(_HALF_SPEC)
_HALF_SPEC.loader.exec_module(HALF)
IPHONE_TESTS = REPO_ROOT / "ios" / "Bain Luck" / "BainLuckTests"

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
    # The only selection is the night's half, which the script makes from the Swift files (#14412).
    assert non_comment.count("-only-testing") == 1 and "-only-testing:$name" in non_comment
    assert "-skip-testing" not in non_comment
    assert "xcrun simctl create" in non_comment
    assert "xcrun simctl delete" in non_comment
    assert "trap cleanup EXIT" in non_comment
    assert "watch_iphone_receipt.py" in non_comment
    assert "MIN_TESTS=7800" in non_comment and "MIN_TESTS=3900" in non_comment
    assert '--min-tests "$MIN_TESTS"' in non_comment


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
  build-for-testing) echo "building"; exit "${STUB_BUILD_EXIT:-0}" ;;
  test-without-building)
    if [[ -n "${STUB_REFUSES_A_LIST:-}" && "$*" == *-only-testing* ]]; then
      echo "xcodebuild: error: unknown test"; exit 64
    fi
    cat "$STUB_DIR/tests.txt"; exit "${STUB_TEST_EXIT:-0}" ;;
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
             "NIGHTLY_IPHONE_OUT": str(out), "NIGHTLY_IPHONE_HALF": "all", **env},
    )
    calls = stubs / "calls.txt"
    return proc, out, calls.read_text() if calls.exists() else ""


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
        "Test Case '-[BainLuckTests.EarlyTests testTwo]' failed (0.300 seconds).\n"
        + "Test Case '-[BainLuckTests.QuickTests testMany]' started.\n"
        "Test Case '-[BainLuckTests.QuickTests testMany]' passed (0.001 seconds).\n" * 60
        + "Test Case 'LateTests.testThree()' started.\n"
        "Test Case 'LateTests.testThree()' failed (0.400 seconds).\n"
        "Test Case '-[BainLuckTests.LastTests testFour]' started.\n"
    )
    proc, _, _ = _run_script(tmp_path, log, STUB_TEST_EXIT="65")
    assert proc.returncode != 0
    summary = proc.stdout.splitlines()
    assert [x.split()[1] for x in summary if x.startswith("  failed  ")] == [
        "EarlyTests.testTwo",
        "LateTests.testThree",
    ]
    assert "Still running when the log ended: LastTests.testFour" in summary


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


def _swift(folder, **files):
    folder.mkdir(exist_ok=True)
    for name, body in files.items():
        (folder / f"{name}.swift").write_text(body)
    return folder


def _class(name, tests, base="XCTestCase"):
    body = "".join(f"    func test{n}() throws {{}}\n" for n in range(tests))
    return f"import XCTest\n\n@MainActor\nfinal class {name}: {base} {{\n{body}}}\n"


def _a_few_classes(tmp_path):
    return _swift(
        tmp_path / "BainLuckTests",
        Apple=_class("AppleTests", 6),
        Berry=_class("BerryTests", 2) + "extension BerryTests {\n    func testLater() async {}\n}\n",
        Citrus=(
            "/// class NotOneTests: XCTestCase\nclass CitrusTests: XCTestCase {\n    func testA() {}\n}\n"
            "final class DateTests: CitrusTests {\n}\n"
            "struct Helper {\n    func testShape() {}\n}\n"
        ),
        Mac=(
            "#if os(macOS)\n" + _class("MacOnlyTests", 9) + "#else\n" + _class("PhoneTests", 1) + "#endif\n"
            "#if canImport(UIKit)\nimport UIKit\n#else\n" + _class("NoPhoneTests", 9) + "#endif\n"
        ),
        Quince=_class("QuinceTests", 5),
        Support="import XCTest\n\nfinal class Spy: NSObject {\n    func testDouble() {}\n}\n",
    )


def test_two_nights_run_every_iphone_test_class_once(tmp_path):
    folder = _a_few_classes(tmp_path)
    classes, unread = HALF.read_classes(folder)
    assert classes == {
        "AppleTests": 6, "BerryTests": 3, "CitrusTests": 1, "DateTests": 1, "PhoneTests": 1, "QuinceTests": 5,
    }
    assert unread == []
    even, odd = (HALF.tonight(folder, "", day) for day in (358, 359))
    assert even[0]["half"] == 1 and odd[0]["half"] == 2
    assert even[1] and odd[1]
    assert even[1] + odd[1] == sorted(classes), "together: every class, each one once"
    assert HALF.tonight(folder, "", 2)[1] == even[1] and HALF.tonight(folder, "", 1)[1] == odd[1]
    # No half is much longer than the other, so both fit into a night.
    assert max(sum(classes[c] for c in half) for half in (even[1], odd[1])) <= 9


@pytest.mark.parametrize("name", ["AardvarkTests", "BlueberryTests", "ZucchiniTests"])
def test_a_class_added_later_lands_in_one_of_the_halves(tmp_path, name):
    folder = _a_few_classes(tmp_path)
    _swift(folder, New=_class(name, 2))
    halves = [HALF.tonight(folder, "", day)[1] for day in (2, 3)]
    assert [name in half for half in halves].count(True) == 1


def test_a_class_the_script_cannot_read_is_named_in_the_log(tmp_path):
    folder = _a_few_classes(tmp_path)
    _swift(folder, Odd="enum Box {\n    final class HiddenTests: XCTestCase {\n        func testA() {}\n    }\n}\n")
    part, names = HALF.tonight(folder, "", 2)
    assert "In neither half, because this script cannot read them: HiddenTests." in part["text"]
    assert "HiddenTests" not in names


def test_every_iphone_test_class_of_this_repo_can_be_read():
    if not IPHONE_TESTS.is_dir():
        pytest.skip("this checkout has no iPhone tests")
    classes, unread = HALF.read_classes(IPHONE_TESTS)
    assert unread == [], "write a test class at the top level, or no night runs it"
    assert len(classes) > 1000 and sum(classes.values()) > 7800


_HALF_LOG = (
    "Test Case '-[BainLuckTests.AppleTests test0]' started.\n"
    "Test Case '-[BainLuckTests.AppleTests test0]' passed (0.002 seconds).\n"
    "Test Suite 'Selected tests' passed at 2020-01-02 03:04:05.000.\n"
    "\t Executed {tests} tests, with 0 failures (0 unexpected) in 41.502 (42.000) seconds\n"
    "** TEST EXECUTE SUCCEEDED **\n"
)


@pytest.mark.parametrize(
    "half,said,ran,left_out",
    [("1", "first", "AppleTests", "QuinceTests"), ("2", "second", "QuinceTests", "AppleTests")],
)
def test_a_half_night_runs_its_classes_and_never_reads_as_a_whole_one(tmp_path, half, said, ran, left_out):
    folder = _a_few_classes(tmp_path)
    proc, out, calls = _run_script(
        tmp_path, _HALF_LOG.format(tests=3901), NIGHTLY_IPHONE_HALF=half, NIGHTLY_IPHONE_TESTS_DIR=str(folder)
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    (line,) = [x for x in calls.splitlines() if x.startswith("xcodebuild test-without-building")]
    assert f"-only-testing:BainLuckTests/{ran} " in line and left_out not in line
    size = line.count("-only-testing:")
    note = f"This night: the {said} half of the test classes, {size} of 6 "
    assert note in proc.stdout and note in (out / "slowest-classes.txt").read_text()
    receipt = json.loads((out / "receipt.json").read_text())
    assert receipt["verdict"] == "HALF PASS"
    assert (receipt["part"]["half"], receipt["part"]["classes"], receipt["part"]["of_classes"]) == (int(half), size, 6)
    assert "not the whole" in proc.stdout


def test_a_half_night_with_too_few_tests_is_not_paid(tmp_path):
    folder = _a_few_classes(tmp_path)
    proc, out, _ = _run_script(
        tmp_path, _HALF_LOG.format(tests=3899), NIGHTLY_IPHONE_HALF="1", NIGHTLY_IPHONE_TESTS_DIR=str(folder)
    )
    assert proc.returncode != 0
    assert json.loads((out / "receipt.json").read_text())["verdict"] == "UNPAID"


def test_a_night_picks_its_half_by_the_date(tmp_path):
    folder = _a_few_classes(tmp_path)
    before = time.gmtime().tm_yday
    proc, _, _ = _run_script(
        tmp_path, _HALF_LOG.format(tests=4000), NIGHTLY_IPHONE_HALF="", NIGHTLY_IPHONE_TESTS_DIR=str(folder)
    )
    halves = {"first" if day % 2 == 0 else "second" for day in (before, time.gmtime().tm_yday)}
    assert any(f"This night: the {half} half" in proc.stdout for half in halves)


_WHOLE_LOG = _HALF_LOG.format(tests=7801).replace("Selected tests", "All tests")


@pytest.mark.parametrize("missing", ["no-such-folder", "empty"])
def test_a_night_without_a_list_of_classes_runs_them_all_and_says_so(tmp_path, missing):
    (tmp_path / "empty").mkdir()
    proc, out, calls = _run_script(
        tmp_path, _WHOLE_LOG, NIGHTLY_IPHONE_HALF="", NIGHTLY_IPHONE_TESTS_DIR=str(tmp_path / missing)
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "-only-testing" not in calls
    assert "This night: all test classes (no two halves of classes in" in proc.stdout
    receipt = json.loads((out / "receipt.json").read_text())
    assert receipt["verdict"] == "PASS" and "part" not in receipt


def test_a_list_that_xcode_refuses_does_not_cost_the_night(tmp_path):
    folder = _a_few_classes(tmp_path)
    proc, out, calls = _run_script(
        tmp_path, _WHOLE_LOG, STUB_REFUSES_A_LIST="1", NIGHTLY_IPHONE_HALF="1", NIGHTLY_IPHONE_TESTS_DIR=str(folder)
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    runs = [x for x in calls.splitlines() if x.startswith("xcodebuild test-without-building")]
    assert ["-only-testing" in x for x in runs] == [True, False]
    assert "This night: all test classes (no test of the half started, exit code 64)." in proc.stdout
    assert "unknown test" in (out / "tests-half.log").read_text()
    assert json.loads((out / "receipt.json").read_text())["verdict"] == "PASS"


def test_a_wrong_setting_stops_before_the_build(tmp_path):
    proc, _, calls = _run_script(tmp_path, NIGHTLY_IPHONE_HALF="3")
    assert proc.returncode == 2 and "is 1, 2 or all" in proc.stderr
    assert calls == ""


def _half_receipt(half, failed, **more):
    span = {"from": "AppleTests", "to": "GroupTests"} if half == 1 else {"from": "HubTests", "to": "WinTests"}
    return {
        "exit_code": 65, "verdict": "UNPAID", "tests": 5190, "failed": len(failed), "timed_out": 0,
        "min_tests": 3900, "below_min_tests": False, "failed_tests": failed, "timed_out_tests": [],
        "part": {"half": half, "classes": 509, "of_classes": 1093, **span}, **more,
    }


def _issue_text(receipt, day, *earlier):
    return ISSUE_FORMATTER.format_issue_comment(
        receipt, run_date=f"2026-06-{day}", sha="abc1234", run_url="https://example.invalid/runs/1", prior_bodies=earlier
    )


def test_a_half_night_is_held_against_its_own_half_and_not_the_night_before():
    first = _issue_text(_half_receipt(1, ["AppleTests.testOld", "BerryTests.testMended"]), 14)
    assert first.splitlines()[:2] == [
        "Jun 14, first half of the suite (509 of 1,093 classes): 5,190 run, 2 failed, 0 timed out",
        "first night of this half",
    ]
    assert "The other half of the suite runs on the next night." in first

    second = _issue_text(_half_receipt(2, ["QuinceTests.testOther"]), 15, first)
    assert second.splitlines()[1] == "first night of this half"
    assert "Now passing" not in second, "the first half did not run tonight"

    third = _issue_text(_half_receipt(1, ["AppleTests.testOld", "CitrusTests.testNew"]), 16, first, second)
    assert third.splitlines()[1] == "1 new, 1 now pass"
    assert "- `CitrusTests.testNew`" in third and "- `BerryTests.testMended`" in third
    assert "QuinceTests" not in third

    whole = {**_half_receipt(1, ["AppleTests.testOld"]), "min_tests": 7800, "tests": 10355}
    del whole["part"]
    assert _issue_text(whole, 17, first, second).splitlines()[:2] == [
        "Jun 17: 10,355 run, 1 failed, 0 timed out", "first night"
    ]


def test_a_half_night_after_whole_ones_looks_only_at_its_own_classes():
    whole = {**_half_receipt(1, ["AppleTests.testOld", "QuinceTests.testOther"]), "min_tests": 7800}
    del whole["part"]
    before = _issue_text(whole, 14)
    tonight = _issue_text(_half_receipt(2, []), 15, before)
    assert tonight.splitlines()[1] == "0 new, 1 now pass"
    assert "- `QuinceTests.testOther`" in tonight and "AppleTests" not in tonight


def test_a_night_stopped_by_its_own_limit_calls_nothing_mended():
    first = _issue_text(_half_receipt(1, ["GroupTests.testLate"]), 14)
    cut = _issue_text(_half_receipt(1, ["AppleTests.testNew"], exit_code=124), 16, first)
    assert cut.splitlines()[1] == "1 new (incomplete run; unexecuted tests not counted as now passing)"
    assert "Now passing" not in cut
    assert "Stopped at its own time limit, so not every test ran." in cut
    after = _issue_text(_half_receipt(1, ["GroupTests.testLate"]), 18, first, cut)
    assert after.splitlines()[1] == "0 new, 0 now pass", "a cut night is no measure for the next one"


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
