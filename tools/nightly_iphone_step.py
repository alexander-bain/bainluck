"""One bounded step of the nightly iPhone run, and what its log says (#14412).

A hosted job that reaches its own limit is cancelled, and a cancelled job files no
result: every scheduled night from Nov 30 on ended that way. So each step here ends
itself first, with exit code 124, and the time a night took is printed in its job log.
"""

import argparse
from collections import defaultdict
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from watch_ui_deadline import _stop

DEADLINE = 124
SLOWEST = 25
CASE = re.compile(
    r"^Test Case '-?\[?(?:\w+\.)?(\w+)[ .](\w+)\]?(?:\(\))?' "
    r"(started|passed|failed|skipped)(?: \(([\d.]+) seconds\))?",
    re.MULTILINE,
)
# A compiler's error line: the file's name and line, without its folder or the text.
COMPILE_ERROR = re.compile(r"^(?:.*/)?([^/:\n]+):(\d+)(?::\d+)?: (?:fatal )?error: ", re.MULTILINE)
ERRORS_SHOWN = 40


def run_step(command, log, seconds, grace_seconds=15):
    """Run ``command`` into ``log``; after ``seconds`` stop it and return 124."""
    with open(log, "w") as out:
        if seconds <= 0:
            out.write("Not started: the night's time was already spent.\n")
            return DEADLINE
        process = subprocess.Popen(
            command, stdout=out, stderr=subprocess.STDOUT, start_new_session=True
        )
        try:
            code = process.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            _stop(process, grace_seconds)
            return DEADLINE
    return code if code >= 0 else 128 - code


def describe(log):
    """How far the tests got, which failed, what was running at the end, and the slowest classes."""
    counts, spent, running = defaultdict(int), defaultdict(lambda: [0, 0.0]), None
    failed = []
    for owner, case, state, seconds in CASE.findall(log):
        if state == "started":
            running = f"{owner}.{case}"
            continue
        running = None
        counts[state] += 1
        if state == "failed":
            failed.append(f"{owner}.{case}")
        spent[owner][0] += 1
        spent[owner][1] += float(seconds or 0)
    total = sum(seconds for _, seconds in spent.values())
    lines = [
        f"{sum(counts.values())} tests finished in {total / 60:.1f} minutes of test time: "
        + ", ".join(f"{counts[k]} {k}" for k in ("passed", "failed", "skipped")),
    ]
    lines.extend(f"  failed  {name}" for name in dict.fromkeys(failed))
    if running:
        lines.append(f"Still running when the log ended: {running}")
    if spent:
        lines.append(f"Slowest {min(SLOWEST, len(spent))} of {len(spent)} test classes:")
    for owner, (cases, seconds) in sorted(spent.items(), key=lambda x: -x[1][1])[:SLOWEST]:
        lines.append(f"  {seconds:8.1f} s  {cases:4d} tests  {owner}")
    return lines


def describe_build(log):
    """Where a broken build broke. The job log is public, so it names files and lines only."""
    places = list(dict.fromkeys(f"{name}:{line}" for name, line in COMPILE_ERROR.findall(log)))
    lines = [f"The build did not finish: {len(places)} compile error(s)."]
    lines.extend(f"  error  {place}" for place in places[:ERRORS_SHOWN])
    if len(places) > ERRORS_SHOWN:
        lines.append(f"  and {len(places) - ERRORS_SHOWN} more")
    return [*lines, "The whole log is in this job's saved results (build.log)."]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--seconds", type=float)
    parser.add_argument("--describe", action="store_true")
    parser.add_argument("--describe-build", action="store_true")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.describe:
        print("\n".join(describe(args.log.read_text(errors="replace"))))
        return
    if args.describe_build:
        print("\n".join(describe_build(args.log.read_text(errors="replace"))))
        return
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    raise SystemExit(run_step(command, args.log, args.seconds))


if __name__ == "__main__":
    main()
