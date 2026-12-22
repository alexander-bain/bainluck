#!/usr/bin/env python3
"""#12518 — measure how often a master CI run fails by chance, per shard.

A CHANCE FAILURE is a job that concluded ``failure`` (or ``timed_out``) on a
commit and later concluded ``success`` on the SAME commit — a re-run attempt of
that run, or a later run on that head. The code did not change, so the failure
was not the code's. This is the same evidence `flake_sentinel.py` (#12252)
files tests from, and it reuses that file's `failed_then_passed`; the sentinel
names TESTS, this counts JOBS, which is the number `/evals` is missing.

Per job (each `backend-tests (N)` / `database-integration (…)` shard is its own
row), over completed master push runs in the window:

  job_runs                one per (run, job) that reached success or failure
  first_attempt_failures  attempt 1 failed
  chance_failures         failed, later passed on the same commit
  persistent_failures     failed, never passed on that commit in the window
  passed_then_failed      green earlier on the commit, red after, never green again
  rerun_attempts          attempts numbered 2 or higher
  chance_failure_rate     chance_failures / job_runs, Wilson 95% interval,
                          UNDERPOWERED below MIN_JOB_RUNS

The headline is per RUN: the share of master runs in which at least one job
failed by chance, i.e. a person would have had to press re-run for a reason
that was not their code. `flaky-canary` is excluded from the headline: it runs
the quarantined tests on purpose and is not a required job.

READ-ONLY. Transport is the `gh` CLI (`gh api`), so no token passes through
this process; `--token-env` uses the sentinel's `Api` with a token from the
named environment variable instead. Output is aggregate only: job names,
counts, rates, window bounds and run counts — no test names, no logs.

  python3 scripts/measure_ci_flake_rate.py --days 14 --json-out receipt.json
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
from collections import defaultdict
from typing import Any, Callable, Iterable

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from app.utils.grouping_licences import wilson95_interval  # noqa: E402
from scripts.flake_sentinel import REPO, WORKFLOW, failed_then_passed  # noqa: E402

DEFAULT_DAYS = 14
DEFAULT_BRANCH = "master"
MIN_JOB_RUNS = 30
MIN_RUNS = 30
MAX_RUNS = 1500
HEADLINE_EXCLUDED_JOBS: frozenset[str] = frozenset({"flaky-canary"})
_FAILED = frozenset({"failure", "timed_out"})
_COUNTED = _FAILED | {"success"}


# ---------------------------------------------------------------------------
# Pure logic (unit-tested without the network)
# ---------------------------------------------------------------------------


def _normalized(job: dict) -> dict:
    """A job attempt with ``timed_out`` read as ``failure`` (both are red)."""
    if job.get("conclusion") == "timed_out":
        return {**job, "conclusion": "failure"}
    return job


def _rate(k: int, n: int, floor: int) -> dict:
    low, high = wilson95_interval(k, n)
    return {
        "rate_pct": round(100.0 * k / n, 1) if n else None,
        "wilson95_pct": [low, high] if n else None,
        "status": "MEASURED" if n >= floor else "UNDERPOWERED",
    }


def flake_rates(
    runs: list[dict],
    jobs_by_run: dict[int, list[dict]],
    *,
    min_job_runs: int = MIN_JOB_RUNS,
    min_runs: int = MIN_RUNS,
    excluded_from_headline: Iterable[str] = HEADLINE_EXCLUDED_JOBS,
) -> dict:
    """Per-job and per-run chance-failure rates from runs and ALL their attempts.

    ``jobs_by_run`` maps run id → every job attempt of that run (GitHub's
    ``jobs?filter=all``), each with ``name``, ``run_id``, ``run_attempt``,
    ``conclusion`` and ``started_at``.
    """
    excluded = frozenset(excluded_from_headline)
    sha_of = {int(r["id"]): r["head_sha"] for r in runs}
    jobs_by_sha: dict[str, list[dict]] = defaultdict(list)
    for run_id, jobs in jobs_by_run.items():
        if int(run_id) not in sha_of:
            continue
        jobs_by_sha[sha_of[int(run_id)]].extend(
            _normalized(j) for j in jobs if j.get("conclusion") in _COUNTED
        )

    chance: set[tuple[int, str]] = set()
    for jobs in jobs_by_sha.values():
        for j in failed_then_passed(jobs):
            chance.add((int(j["run_id"]), j["name"]))

    # Every (run, job) pair that reached a verdict, and what its attempts did.
    attempts: dict[tuple[int, str], list[dict]] = defaultdict(list)
    for jobs in jobs_by_sha.values():
        for j in jobs:
            attempts[(int(j["run_id"]), j["name"])].append(j)
    passed_on_sha: set[tuple[str, str]] = {
        (sha_of[int(j["run_id"])], j["name"])
        for jobs in jobs_by_sha.values()
        for j in jobs
        if j["conclusion"] == "success"
    }

    per_job: dict[str, dict[str, int]] = defaultdict(
        lambda: {
            "job_runs": 0,
            "first_attempt_failures": 0,
            "chance_failures": 0,
            "persistent_failures": 0,
            "passed_then_failed": 0,
            "rerun_attempts": 0,
        }
    )
    runs_with_chance: set[int] = set()
    runs_counted: set[int] = set()
    for (run_id, name), job_attempts in attempts.items():
        row = per_job[name]
        row["job_runs"] += 1
        runs_counted.add(run_id)
        first = min(job_attempts, key=lambda j: int(j.get("run_attempt") or 1))
        if int(first.get("run_attempt") or 1) == 1 and first["conclusion"] == "failure":
            row["first_attempt_failures"] += 1
        row["rerun_attempts"] += sum(
            1 for j in job_attempts if int(j.get("run_attempt") or 1) > 1
        )
        failed = any(j["conclusion"] == "failure" for j in job_attempts)
        if (run_id, name) in chance:
            row["chance_failures"] += 1
            if name not in excluded:
                runs_with_chance.add(run_id)
        elif failed and (sha_of[run_id], name) not in passed_on_sha:
            row["persistent_failures"] += 1
        elif failed:
            # Green earlier on this commit, red after, never green again: the
            # same code both ways, but not the sentinel's fail-then-pass.
            row["passed_then_failed"] += 1

    jobs_out = []
    for name in sorted(per_job):
        row = per_job[name]
        jobs_out.append(
            {
                "job": name,
                **row,
                "chance_failure": _rate(
                    row["chance_failures"], row["job_runs"], min_job_runs
                ),
                "in_headline": name not in excluded,
            }
        )
    jobs_out.sort(key=lambda r: (-r["chance_failures"], r["job"]))

    n_runs = len(runs_counted)
    rerun_runs = sum(
        1
        for r in runs
        if int(r["id"]) in runs_counted and int(r.get("run_attempt") or 1) > 1
    )
    return {
        "runs": n_runs,
        "runs_with_a_chance_failure": len(runs_with_chance),
        "headline": _rate(len(runs_with_chance), n_runs, min_runs),
        "runs_rerun": rerun_runs,
        "rerun": _rate(rerun_runs, n_runs, min_runs),
        "excluded_from_headline": sorted(excluded),
        "jobs": jobs_out,
    }


# ---------------------------------------------------------------------------
# Reading GitHub (read-only)
# ---------------------------------------------------------------------------


def gh_cli_get(path: str) -> Any:
    """One read through the `gh` CLI; the token never enters this process."""
    out = subprocess.run(
        ["gh", "api", "-H", "Accept: application/vnd.github+json", path.lstrip("/")],
        check=True,
        capture_output=True,
        text=True,
        timeout=120,
    ).stdout
    return json.loads(out or "null")


def _iso(t: dt.datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def list_master_runs(
    get: Callable[[str], Any], now: dt.datetime, days: int, branch: str, max_runs: int
) -> list[dict]:
    """Completed push runs of ci.yml on ``branch``, one query per day.

    An empty ``branch`` reads every completed run of the workflow (pull-request
    runs included), which is where most re-runs happen.

    ``created=lo..hi`` includes both ends, so a run on a shared day boundary
    comes back twice. ``max_runs`` counts distinct runs, never rows.
    """
    scope = f"branch={branch}&event=push&" if branch else ""
    runs: dict[int, dict] = {}
    for d in range(days):
        hi, lo = now - dt.timedelta(days=d), now - dt.timedelta(days=d + 1)
        page = 1
        while True:
            body = get(
                f"/repos/{REPO}/actions/workflows/{WORKFLOW}/runs?{scope}"
                f"status=completed&created={_iso(lo)}..{_iso(hi)}&per_page=100&page={page}"
            )
            batch = (body or {}).get("workflow_runs", [])
            for r in batch:
                runs.setdefault(r["id"], r)
            if len(batch) < 100:
                break
            page += 1
        if len(runs) >= max_runs:
            break
    newest = sorted(
        runs.values(), key=lambda r: r.get("created_at") or "", reverse=True
    )
    return newest[:max_runs]


def jobs_for_run(get: Callable[[str], Any], run_id: int) -> list[dict]:
    jobs: list[dict] = []
    page = 1
    while True:
        body = get(
            f"/repos/{REPO}/actions/runs/{run_id}/jobs?filter=all&per_page=100&page={page}"
        )
        batch = (body or {}).get("jobs", [])
        jobs.extend(
            {
                "name": j.get("name"),
                "run_id": j.get("run_id", run_id),
                "run_attempt": j.get("run_attempt") or 1,
                "conclusion": j.get("conclusion"),
                "started_at": j.get("started_at") or "",
            }
            for j in batch
        )
        if len(batch) < 100:
            break
        page += 1
    return jobs


def measure(
    get: Callable[[str], Any],
    *,
    now: dt.datetime,
    days: int = DEFAULT_DAYS,
    branch: str = DEFAULT_BRANCH,
    max_runs: int = MAX_RUNS,
) -> dict:
    listed = list_master_runs(get, now, days, branch, max_runs + 1)
    # The cap keeps the NEWEST runs, so a capped read covers fewer days than
    # asked; say so instead of labelling it with the requested window.
    truncated = len(listed) > max_runs
    runs = listed[:max_runs]
    jobs_by_run = {int(r["id"]): jobs_for_run(get, int(r["id"])) for r in runs}
    created = sorted(r.get("created_at") or "" for r in runs)
    return {
        "measure": "ci_chance_failure_rate",
        "issue": 12518,
        "measured_at": _iso(now),
        "workflow": WORKFLOW,
        "branch": branch or "all",
        "event": "push" if branch else "all",
        "window_days": days,
        "truncated_at_max_runs": truncated,
        "max_runs": max_runs,
        "first_run_created_at": created[0] if created else None,
        "last_run_created_at": created[-1] if created else None,
        "definition": (
            "a job that failed or timed out and later succeeded on the same "
            "commit (re-run attempt or later run); headline = share of runs "
            "with at least one such job"
        ),
        **flake_rates(runs, jobs_by_run),
    }


def render_markdown(receipt: dict, top: int = 12) -> str:
    h = receipt["headline"]
    lines = [
        f"**CI chance-failure rate** · `{receipt['workflow']}` on `{receipt['branch']}` "
        f"· {receipt['window_days']} days to {receipt['measured_at']}",
        "",
        f"- Runs covered: {receipt['first_run_created_at']} → {receipt['last_run_created_at']}"
        + (
            f" (**capped at {receipt['max_runs']} newest runs**: fewer days than asked)"
            if receipt.get("truncated_at_max_runs")
            else ""
        ),
        f"- Runs: {receipt['runs']}; with ≥1 chance failure: "
        f"{receipt['runs_with_a_chance_failure']} "
        f"({h['rate_pct']}%, Wilson 95% {h['wilson95_pct']}, {h['status']})",
        f"- Runs re-run at least once: {receipt['runs_rerun']} "
        f"({receipt['rerun']['rate_pct']}%, {receipt['rerun']['status']})",
        f"- Excluded from the headline: {', '.join(receipt['excluded_from_headline']) or 'none'}",
        "",
        "| job | job runs | chance | persistent | rate | Wilson 95% | status |",
        "|---|---:|---:|---:|---:|---|---|",
    ]
    for r in receipt["jobs"][:top]:
        c = r["chance_failure"]
        lines.append(
            f"| {r['job']} | {r['job_runs']} | {r['chance_failures']} | "
            f"{r['persistent_failures']} | {c['rate_pct']}% | {c['wilson95_pct']} | {c['status']} |"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--days", type=int, default=DEFAULT_DAYS)
    ap.add_argument("--branch", default=DEFAULT_BRANCH)
    ap.add_argument("--max-runs", type=int, default=MAX_RUNS)
    ap.add_argument(
        "--include-prs",
        action="store_true",
        help="every branch and event, not master pushes",
    )
    ap.add_argument("--json-out", help="write the receipt here (refuses to overwrite)")
    ap.add_argument(
        "--token-env", help="read through the sentinel Api with this env var's token"
    )
    args = ap.parse_args(argv)
    if args.days < 1 or args.max_runs < 1:
        ap.error("--days and --max-runs must be positive")

    if args.token_env:
        from scripts.flake_sentinel import Api

        token = os.environ.get(args.token_env, "")
        if not token:
            print(f"{args.token_env} unset — nothing read", file=sys.stderr)
            return 2
        get: Callable[[str], Any] = Api(token).get
    else:
        get = gh_cli_get

    receipt = measure(
        get,
        now=dt.datetime.now(dt.timezone.utc),
        days=args.days,
        branch="" if args.include_prs else args.branch,
        max_runs=args.max_runs,
    )
    if args.json_out:
        with open(args.json_out, "x") as fh:
            fh.write(json.dumps(receipt, indent=2, sort_keys=True) + "\n")
    print(render_markdown(receipt))
    return 0 if receipt["runs"] else 2


if __name__ == "__main__":
    sys.exit(main())
