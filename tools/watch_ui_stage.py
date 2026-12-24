"""One 3000s deadline across preparation, evidence upload and UI execution."""

import argparse
import json
import math
import re
import signal
from pathlib import Path
import time

try:
    from .watch_ui_deadline import Interrupted, MAX_SECONDS, _write, run_gate
except ImportError:
    from watch_ui_deadline import Interrupted, MAX_SECONDS, _write, run_gate

# Retained e356 setup consumed 2213.570s including successful compilation.
# With compilation removed, allow at most 30m for infrastructure preparation,
# leaving at least 60m for unchanged cases; upload time also consumes that 90m.
# Run 44157478340 (readings): on a slow hosted runner each new simulator took
# 7.5 min to boot (corner, same run: 3.5 min), and 20m ended preparation 3 min
# before the cases. The longest shard (widgets) executes in about 36 min.
PREPARATION_SECONDS = 30 * 60
MIN_EXECUTION_SECONDS = 60 * 60

# xcodebuild's line for a failed case: the class and the test, without its target.
FAILED_CASE = re.compile(r"Test Case '-?\[?(?:\w+\.)?(\w+)[ .](\w+)\]?(?:\(\))?' failed")
FAILED_CASES_SHOWN = 40


def admission(output, stage, now):
    path = output / "global-deadline.json"
    if stage in {"prepare", "products"}:
        if path.exists():
            raise ValueError("A stage cannot reset an existing gate deadline")
        state = {
            "started_monotonic": now,
            "budget_seconds": MAX_SECONDS,
            "stages": {},
            "started_utc": time.time(),
        }
        _write(path, state)
    else:
        state = json.loads(path.read_text())
        if state.get("stages", {}).get("prepare") != 0:
            raise ValueError("Execution requires successful preparation")
        if "execute" in state["stages"]:
            raise ValueError("An execution stage cannot be repeated")
    if state.get("budget_seconds") != MAX_SECONDS:
        raise ValueError("Unexpected global deadline budget")
    remaining = MAX_SECONDS - (now - state["started_monotonic"])
    if remaining <= 0 or remaining > MAX_SECONDS:
        raise ValueError("Global gate deadline exhausted or invalid")
    if stage == "execute" and remaining < MIN_EXECUTION_SECONDS:
        raise ValueError(
            "Preparation/upload exceeded 30m admission; insufficient full-shard reserve"
        )
    return min(remaining, PREPARATION_SECONDS) if stage == "prepare" else remaining


def execution_timeout(output, now):
    # The runner guard allows the unchanged inner budget and both 15s signal
    # grace periods plus the 5s reap. It does not grant more test time.
    seconds = admission(output, "execute", now)
    minutes = math.ceil((seconds + 35) / 60)
    _write(
        output / "execution-step-guard.json",
        {
            "remaining_seconds": seconds,
            "shutdown_seconds": 35,
            "timeout_minutes": minutes,
            "sampled_monotonic": now,
            "sampled_utc": time.time(),
        },
    )
    return minutes


def preserve_execution_failure(output, outcome):
    if outcome == "success":
        return  # Only the existing full-suite validator can write PASS.
    if outcome not in {"failure", "cancelled", "skipped"}:
        raise ValueError("Unknown execution step outcome")
    output.mkdir(parents=True, exist_ok=True)
    receipt = output / "receipt.json"
    prior = {}
    if receipt.exists():
        try:
            prior = json.loads(receipt.read_text())
            if not isinstance(prior, dict):
                prior = {}
        except (ValueError, OSError):
            pass
    _write(output / "execution-step-prior-receipt.json", prior)
    _write(
        receipt,
        {**prior, "verdict": "UNPAID", "reason": "Execution step outcome: " + outcome},
    )


def explain_failure(output, stage, code):
    """Say in the job log which tests failed, and nothing else (#13575).

    A gate writes everything to files inside a saved package, so a red job read
    only "exit code 1" and 17 nights failed with no visible reason. The job log is
    public, so it names the stage, the exit code and each failed class and test.
    What a check said, where, and the gate's own log stay in the package.
    """
    try:
        log = (output / "tests.log").read_text(errors="replace")
    except OSError:
        log = ""
    failed = list(dict.fromkeys(f"{owner}.{case}" for owner, case in FAILED_CASE.findall(log)))
    print(f"stage-{stage}: exit code {code}, {len(failed)} failed test(s)")
    for name in failed[:FAILED_CASES_SHOWN]:
        print(f"  failed  {name}")
    if len(failed) > FAILED_CASES_SHOWN:
        print(f"  and {len(failed) - FAILED_CASES_SHOWN} more")
    print("What each check said is in this job's saved package (tests.log).", flush=True)


def run(output, stage, command):
    output.mkdir(parents=True, exist_ok=True)
    try:
        seconds = admission(output, stage, time.monotonic())
        stage_dir = output / ("stage-" + stage)
        code = run_gate(command, stage_dir, seconds=seconds)
        state = json.loads((output / "global-deadline.json").read_text())
        state["stages"][stage] = code
        state["elapsed_seconds"] = time.monotonic() - state["started_monotonic"]
        _write(output / "global-deadline.json", state)
        if code:
            _write(
                output / "receipt.json",
                {
                    "verdict": "UNPAID",
                    "reason": "Stage failed: " + stage,
                    "exit_code": code,
                },
            )
            explain_failure(output, stage, code)
        return code
    except (OSError, ValueError, KeyError) as error:
        # Our own sentences are safe to print; a file error would name a path.
        reason = str(error) if isinstance(error, ValueError) else type(error).__name__
        print(f"stage-{stage} did not run: {reason}", flush=True)
        _write(
            output / "receipt.json",
            {"verdict": "UNPAID", "reason": str(error), "stage": stage},
        )
        return 1


def install_signal_handlers():
    def interrupted(signum, _frame):
        signal.signal(signum, signal.SIG_IGN)
        raise Interrupted(signum)

    for signum in (signal.SIGTERM, signal.SIGINT):
        signal.signal(signum, interrupted)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "stage",
        choices=[
            "prepare",
            "execute",
            "products",
            "phase",
            "execution-timeout",
            "execution-receipt",
        ],
    )
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--phase")
    parser.add_argument(
        "--step-outcome", choices=["success", "failure", "cancelled", "skipped"]
    )
    args, command = parser.parse_known_args()
    if command and command[0] == "--":
        command = command[1:]
    if args.stage == "execution-timeout":
        print("minutes=" + str(execution_timeout(args.output_dir, time.monotonic())))
        return
    if args.stage == "execution-receipt":
        preserve_execution_failure(args.output_dir, args.step_outcome)
        return
    if args.stage == "phase":
        args.output_dir.mkdir(parents=True, exist_ok=True)
        record = {
            "phase": args.phase,
            "monotonic": time.monotonic(),
            "utc": time.time(),
        }
        _write(args.output_dir / "phase.json", record)
        with (args.output_dir / "phases.jsonl").open("a") as stream:
            stream.write(json.dumps(record) + "\n")
        return
    install_signal_handlers()
    raise SystemExit(run(args.output_dir, args.stage, command))


if __name__ == "__main__":
    main()
