"""Preparation and upload cannot reset the 90m gate or consume an hour silently."""

import contextlib
import io
import json
import os
import subprocess
import sys
from pathlib import Path
import tempfile
import unittest

from tools import watch_ui_stage as stage

ROOT = Path(__file__).resolve().parents[2]


class StageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def prepare(self):
        self.assertEqual(stage.admission(self.root, "prepare", 100), 1800)
        path = self.root / "global-deadline.json"
        data = json.loads(path.read_text())
        data["stages"]["prepare"] = 0
        path.write_text(json.dumps(data))

    def test_upload_time_counts_and_global_deadline_cannot_reset(self):
        self.prepare()
        self.assertEqual(stage.admission(self.root, "execute", 700), 4800)
        with self.assertRaisesRegex(ValueError, "reset"):
            stage.admission(self.root, "prepare", 701)
        with self.assertRaisesRegex(ValueError, "admission"):
            stage.admission(self.root, "execute", 1901)
        with self.assertRaisesRegex(ValueError, "exhausted"):
            stage.admission(self.root, "execute", 5501)

    def test_failed_missing_or_repeated_preparation_cannot_start_execution(self):
        with self.assertRaises(OSError):
            stage.admission(self.root, "execute", 100)
        stage.admission(self.root, "prepare", 100)
        with self.assertRaisesRegex(ValueError, "successful"):
            stage.admission(self.root, "execute", 150)
        path = self.root / "global-deadline.json"
        data = json.loads(path.read_text())
        data["stages"] = {"prepare": 0, "execute": 1}
        path.write_text(json.dumps(data))
        with self.assertRaisesRegex(ValueError, "repeated"):
            stage.admission(self.root, "execute", 150)

    def test_consumer_has_no_build_or_package_operations_and_keeps_test_limits(self):
        source = (ROOT / "tools/watch-ui-journey.sh").read_text()
        for forbidden in [
            "-resolvePackageDependencies",
            "-clonedSourcePackagesDirPath",
            "build-for-testing",
            "xcodebuild build ",
            "-scheme ",
        ]:
            self.assertNotIn(forbidden, source)
        for required in [
            '-xctestrun "$XCTESTRUN"',
            "-test-timeouts-enabled YES",
            "-default-test-execution-time-allowance 300",
            "-maximum-test-execution-time-allowance 540",
        ]:
            self.assertIn(required, source)
        workflow = (ROOT / ".github/workflows/watch-mvp.yml").read_text()
        matrix = workflow.split("  watch-ui-journey:")[1].split("  watch-ui-complete:")[
            0
        ]
        self.assertIn("needs: watch-ui-products", matrix)
        self.assertLess(
            matrix.index("watch_ui_stage.py prepare"),
            matrix.index("name: watch-ui-preparation-"),
        )
        self.assertLess(
            matrix.index("name: watch-ui-preparation-"),
            matrix.index("watch_ui_stage.py execute"),
        )
        self.assertIn("if: always()", matrix)
        self.assertIn("timeout-minutes: 105", matrix)


class VisibleReasonTests(unittest.TestCase):
    """#13575: a red Watch job said "exit code 1" and kept the reason in a package."""

    CASE = "Test Case '-[SampleUITests.CornerTests testCornerOpensTheGame]'"
    CHECK = (
        "/work/CornerTests.swift:88: error: -[SampleUITests.CornerTests "
        "testCornerOpensTheGame] : XCTAssertTrue failed - the corner never drew"
    )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def stage_log(self, code, *lines):
        """One real stage whose gate writes ``lines`` to tests.log and exits ``code``."""
        gate = (
            "import sys; from pathlib import Path\n"
            "Path(sys.argv[1]).write_text(sys.argv[2])\n"
            "print('gate said this last'); sys.exit(int(sys.argv[3]))"
        )
        command = [sys.executable, "-c", gate, str(self.root / "tests.log"), "\n".join(lines), str(code)]
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(stage.run(self.root, "products", command), code)
        return said.getvalue()

    def test_a_failing_stage_names_its_failed_test_and_keeps_the_rest_in_the_package(self):
        said = self.stage_log(
            1, self.CASE + " started.", self.CHECK, self.CASE + " failed (12.345 seconds).", self.CHECK
        )
        self.assertEqual(
            said.splitlines()[:2],
            ["stage-products: exit code 1, 1 failed test(s)", "  failed  CornerTests.testCornerOpensTheGame"],
        )
        # The job log is public: no path, no target, no check's text, no gate log.
        for kept_back in ("/work", ".swift", "SampleUITests", "XCTAssert", "never drew", "gate said", str(self.root)):
            self.assertNotIn(kept_back, said)
        self.assertIn(self.CHECK, (self.root / "tests.log").read_text())
        self.assertEqual(json.loads((self.root / "receipt.json").read_text())["exit_code"], 1)

    def test_a_long_failure_is_bounded(self):
        cases = [f"Test Case 'CornerTests.test{i}()' failed (0.1 seconds)." for i in range(200)]
        said = self.stage_log(1, *cases)
        self.assertIn("200 failed test(s)", said)
        self.assertIn("  failed  CornerTests.test39\n  and 160 more\n", said)
        self.assertNotIn("test40", said)

    def test_a_passing_stage_prints_nothing(self):
        self.assertEqual(self.stage_log(0, self.CASE + " passed (1.0 seconds)."), "")

    def test_a_stage_that_never_ran_says_why(self):
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(stage.run(self.root, "execute", [sys.executable, "-c", ""]), 1)
        self.assertEqual(said.getvalue(), "stage-execute did not run: FileNotFoundError\n")


class ExecutionGuardTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        stage.admission(self.root, "prepare", 100)
        path = self.root / "global-deadline.json"
        state = json.loads(path.read_text())
        state["stages"]["prepare"] = 0
        path.write_text(json.dumps(state))

    def test_guard_covers_inner_budget_and_shutdown_without_resetting_global(self):
        original = (self.root / "global-deadline.json").read_bytes()
        for now in (100, 135, 700, 780.392925333, 1899.9, 1900):
            with self.subTest(now=now):
                remaining = 5400 - (now - 100)
                minutes = stage.execution_timeout(self.root, now)
                self.assertGreaterEqual(minutes * 60, remaining + 35)
                self.assertLess(minutes * 60, remaining + 35 + 60)
                self.assertLessEqual(minutes, 91)
                record = json.loads(
                    (self.root / "execution-step-guard.json").read_text()
                )
                self.assertEqual(record["remaining_seconds"], remaining)
                self.assertEqual(record["timeout_minutes"], minutes)
                self.assertEqual(
                    (self.root / "global-deadline.json").read_bytes(), original
                )

    def test_insufficient_reserve_and_expired_budget_cannot_emit_timeout(self):
        for now in (1900.01, 4600, 4700):
            with self.subTest(now=now), self.assertRaises(ValueError):
                stage.execution_timeout(self.root, now)
        self.assertFalse((self.root / "execution-step-guard.json").exists())

    def test_failed_or_repeated_preparation_is_not_bypassed(self):
        path = self.root / "global-deadline.json"
        for stages in ({"prepare": 1}, {"prepare": 0, "execute": 124}):
            state = json.loads(path.read_text())
            state["stages"] = stages
            path.write_text(json.dumps(state))
            with self.assertRaises(ValueError):
                stage.execution_timeout(self.root, 700)

    def test_failed_cancelled_skipped_step_overrides_a_late_pass_and_retains_it(self):
        for outcome in ("failure", "cancelled", "skipped"):
            prior = {"sha": "exact-source", "verdict": "PASS", "cases": 42}
            receipt = self.root / "receipt.json"
            receipt.write_text(json.dumps(prior))
            stage.preserve_execution_failure(self.root, outcome)
            result = json.loads(receipt.read_text())
            self.assertEqual(result["verdict"], "UNPAID")
            self.assertEqual(result["reason"], "Execution step outcome: " + outcome)
            self.assertEqual(result["sha"], "exact-source")
            self.assertEqual(
                json.loads(
                    (self.root / "execution-step-prior-receipt.json").read_text()
                ),
                prior,
            )

    def test_success_does_not_create_or_promote_a_receipt(self):
        stage.preserve_execution_failure(self.root, "success")
        receipt = self.root / "receipt.json"
        self.assertFalse(receipt.exists())
        raw = '{"verdict":"UNPAID","reason":"DEADLINE"}'
        receipt.write_text(raw)
        stage.preserve_execution_failure(self.root, "success")
        self.assertEqual(receipt.read_text(), raw)

    def test_missing_malformed_or_nonobject_receipt_remains_unpaid(self):
        receipt = self.root / "receipt.json"
        for raw in (None, "not json", "[]"):
            if raw is None:
                receipt.unlink(missing_ok=True)
            else:
                receipt.write_text(raw)
            stage.preserve_execution_failure(self.root, "failure")
            self.assertEqual(json.loads(receipt.read_text())["verdict"], "UNPAID")

    def test_unknown_step_outcome_fails_closed(self):
        with self.assertRaises(ValueError):
            stage.preserve_execution_failure(self.root, "unexpected")

    def test_workflow_places_guard_and_failure_receipt_before_evidence(self):
        text = (ROOT / ".github/workflows/watch-mvp.yml").read_text()
        job = text.split("  watch-ui-journey:")[1].split("  watch-ui-complete:")[0]
        self.assertLess(job.index("execution-timeout"), job.index("id: execute_cases"))
        self.assertIn(
            "timeout-minutes: ${{ fromJSON(steps.execute_budget.outputs.minutes) }}",
            job,
        )
        self.assertLess(
            job.index("execution-receipt"),
            job.index("name: Preserve UI journey evidence"),
        )
        self.assertIn("EXECUTION_OUTCOME: ${{ steps.execute_cases.outcome }}", job)
        self.assertIn(
            "if: always()",
            job.split("name: Keep failed or interrupted execution receipts unpaid")[
                1
            ].split("name: Preserve UI journey evidence")[0],
        )

    def test_aggregate_rejects_failed_job_even_if_a_receipt_was_written_late(self):
        text = (ROOT / ".github/workflows/watch-mvp.yml").read_text()
        aggregate = text.split("  watch-ui-complete:")[1].split("  companion-archive:")[
            0
        ]
        self.assertLess(
            aggregate.index('test "$JOURNEY_RESULT" = success'),
            aggregate.index("watch_ui_shards.py aggregate"),
        )
        for outcome in ("failure", "cancelled", "skipped", "success"):
            result = subprocess.run(
                ["bash", "-c", 'test "$JOURNEY_RESULT" = success'],
                env={"JOURNEY_RESULT": outcome},
                timeout=5,
            )
            self.assertEqual(result.returncode == 0, outcome == "success")


class RestartBoundaryTests(unittest.TestCase):
    phases = (
        "post-install shutdown of only this run disposable Watch",
        "post-install boot of only this run disposable Watch",
        "post-install boot readiness of only this run disposable Watch",
        "post-install Watch ready; verify installed containers",
    )
    commands = (
        ["simctl", "shutdown", "owned-watch"],
        ["simctl", "boot", "owned-watch"],
        ["simctl", "bootstatus", "owned-watch", "-b"],
        ["simctl", "get_app_container", "owned-phone", "com.bainluck.Bain-Luck", "app"],
        [
            "simctl",
            "get_app_container",
            "owned-watch",
            "com.bainluck.Bain-Luck.watchkitapp",
            "app",
        ],
    )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def run_restart(self, failing=""):
        # Execute the real restart and prepared-state block, with no real Apple
        # executable reachable through its xcrun name. Test both old/new phase
        # layouts so the historical coarse boundary is a meaningful RED control.
        source = (ROOT / "tools/watch-ui-journey.sh").read_text()
        shutdown = source.index('xcrun simctl shutdown "$TEST_UDID"')
        start = source.rfind("\nPHASE=", 0, shutdown) + 1
        end = source.index("\nSTATE\n", shutdown) + len("\nSTATE\n")
        block = source[start:end]
        directory = self.root / (failing or "success")
        directory.mkdir()
        output = directory / "output"
        output.mkdir()
        binaries = directory / "bin"
        binaries.mkdir()
        fake = binaries / "xcrun"
        fake.write_text(
            "#!" + sys.executable + "\n"
            "import json, os, sys\n"
            "from pathlib import Path\n"
            "out = Path(os.environ['OUT'])\n"
            "argv = sys.argv[1:]\n"
            "phase = json.loads((out / 'phase.json').read_text())['phase']\n"
            "with (out / 'calls.jsonl').open('a') as stream:\n"
            "    stream.write(json.dumps({'argv': argv, 'phase': phase}) + '\\n')\n"
            "if len(argv) < 2 or argv[0] != 'simctl': sys.exit(99)\n"
            "if argv[1] not in ('shutdown', 'boot', 'bootstatus', 'get_app_container'): sys.exit(99)\n"
            "if argv[1] == os.environ.get('FAIL_COMMAND'): sys.exit(47)\n"
            "if argv[1] == 'get_app_container': print('/installed/' + argv[2] + '.app')\n"
        )
        fake.chmod(0o755)
        environment = dict(
            os.environ,
            PATH=str(binaries) + os.pathsep + os.environ["PATH"],
            ROOT=str(ROOT),
            OUT=str(output),
            TEST_UDID="owned-watch",
            PHONE_UDID="owned-phone",
            FAIL_COMMAND=failing,
            RUN="owned-run",
            DERIVED="verified-products",
            RESULT="owned-result.xcresult",
            SHA="a" * 40,
            XCTESTRUN="verified-products/Watch.xctestrun",
        )
        result = subprocess.run(
            ["bash", "-c", "set -euo pipefail\n" + block],
            cwd=directory,
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
        )
        calls = [
            json.loads(line)
            for line in (output / "calls.jsonl").read_text().splitlines()
        ]
        phases = [
            json.loads(line)["phase"]
            for line in (output / "phases.jsonl").read_text().splitlines()
        ]
        return result, output, calls, phases

    def test_success_keeps_exact_owned_commands_order_and_ready_boundary(self):
        result, output, calls, phases = self.run_restart()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual([call["argv"] for call in calls], list(self.commands))
        self.assertEqual(
            [call["phase"] for call in calls],
            [*self.phases[:3], self.phases[3], self.phases[3]],
        )
        self.assertEqual(phases, list(self.phases))
        lifecycle = (output / "install-lifecycle.txt").read_text()
        self.assertEqual(lifecycle.count("boot-ready"), 1)
        self.assertIn("/installed/owned-phone.app", lifecycle)
        self.assertIn("/installed/owned-watch.app", lifecycle)
        prepared = json.loads((output / "prepared.json").read_text())
        self.assertEqual(prepared["watch"], "owned-watch")
        self.assertEqual(prepared["phone"], "owned-phone")
        self.assertEqual(prepared["sha"], "a" * 40)
        self.assertEqual(prepared["xctestrun"], "verified-products/Watch.xctestrun")

    def test_each_failure_propagates_without_retry_later_command_or_ready_claim(self):
        for index, failing in enumerate(("shutdown", "boot", "bootstatus")):
            with self.subTest(failing=failing):
                result, output, calls, phases = self.run_restart(failing)
                self.assertEqual(result.returncode, 47, result.stderr)
                self.assertEqual(
                    [call["argv"] for call in calls], list(self.commands[: index + 1])
                )
                self.assertEqual(
                    [call["phase"] for call in calls], list(self.phases[: index + 1])
                )
                self.assertEqual(phases, list(self.phases[: index + 1]))
                self.assertEqual(
                    json.loads((output / "phase.json").read_text())["phase"],
                    self.phases[index],
                )
                self.assertFalse((output / "prepared.json").exists())
                self.assertFalse((output / "install-lifecycle.txt").exists())


class SignalTests(unittest.TestCase):
    def test_stage_entrypoint_installs_bounded_supervisor_interrupt_path(self):
        import signal

        previous = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGINT)}
        try:
            stage.install_signal_handlers()
            handler = signal.getsignal(signal.SIGTERM)
            with self.assertRaises(stage.Interrupted):
                handler(signal.SIGTERM, None)
            self.assertEqual(signal.getsignal(signal.SIGTERM), signal.SIG_IGN)
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)


if __name__ == "__main__":
    unittest.main()
