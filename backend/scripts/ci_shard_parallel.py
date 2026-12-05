#!/usr/bin/env python3
"""Run backend test files 4-at-a-time inside a CI shard or PR gate (#14355, 553: A).

Uses Python's standard-library `ThreadPoolExecutor` over separate `pytest`
subprocesses so each worker gets an isolated `TMPDIR` and `-o cache_dir=...`
without adding any external test-runner dependency.

Tests that stress process-wide allocator RSS / memory measurement or cannot safely
share CPU/heap contention with sibling workers are listed explicitly in
`SERIAL_ONLY_TESTS` and run sequentially after the parallel worker pool finishes.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

SCRIPT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import ci_shard  # noqa: E402

DEFAULT_WORKERS = 4

# Explicitly named tests that must NOT execute concurrently beside sibling
# workers in the same container (e.g. allocator/VmRSS comparison benchmarks or
# sub-100ms socket-accept timing guards like #14813).
SERIAL_ONLY_TESTS: tuple[str, ...] = (
    "tests/test_pm_receiver_resident_glibc_10663.py",
    "tests/test_ws_catalog_heap_trim_11218.py",
    "tests/test_sse_shares_one_pubsub_connection_6515.py",
)


def split_parallel_and_serial(
    files: list[str],
    serial_only: tuple[str, ...] = SERIAL_ONLY_TESTS,
) -> tuple[list[str], list[str]]:
    """Partition `files` into `(parallel_files, serial_files)` while preserving determinism."""
    serial_set = set(serial_only)
    parallel = [f for f in files if f not in serial_set]
    serial = [f for f in files if f in serial_set]
    return parallel, serial


def lpt_buckets(
    files: list[str],
    workers: int,
    weights: dict[str, float],
) -> list[list[str]]:
    """Longest-processing-time-first greedy bin-packing across `workers` pytest calls."""
    if not files:
        return []
    count = max(1, min(workers, len(files)))
    ordered = sorted(files, key=lambda f: (-weights.get(f, ci_shard.DEFAULT_WEIGHT), f))
    bins: list[list[str]] = [[] for _ in range(count)]
    loads = [0.0] * count
    for path in ordered:
        idx = loads.index(min(loads))
        bins[idx].append(path)
        loads[idx] += weights.get(path, ci_shard.DEFAULT_WEIGHT)
    return [sorted(b) for b in bins if b]


def _run_bucket(label: str, bucket: list[str], extra_args: list[str]) -> tuple[str, list[str], int, float, str]:
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="bl_pytest_") as tmpdir:
        cache_dir = os.path.join(tmpdir, "pytest_cache")
        env = {
            **os.environ,
            "TMPDIR": tmpdir,
            "TEMP": tmpdir,
            "TMP": tmpdir,
        }
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            *bucket,
            "-q",
            "--durations=0",
            "-o",
            f"cache_dir={cache_dir}",
            *extra_args,
        ]
        proc = subprocess.run(
            cmd,
            cwd=BACKEND_DIR,
            env=env,
            capture_output=True,
            text=True,
        )
    elapsed = time.monotonic() - t0
    combined = (proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")
    return label, bucket, proc.returncode, elapsed, combined


def collect_shard_worker_plan(
    shards: int,
    workers: int,
    *,
    serial_only: tuple[str, ...] = SERIAL_ONLY_TESTS,
) -> list[str]:
    """Return every file assigned across all `shards` × `workers` buckets + serial tails.

    Used by guard tests to prove 4-at-a-time execution cannot drop or duplicate a file.
    """
    all_files = ci_shard.discover_test_files()
    bins = ci_shard.partition(all_files, shards)
    weights = ci_shard.load_durations()
    planned: list[str] = []
    for shard_files in bins:
        par, ser = split_parallel_and_serial(shard_files, serial_only=serial_only)
        buckets = lpt_buckets(par, workers, weights)
        for bucket in buckets:
            planned.extend(bucket)
        planned.extend(ser)
    return planned


def run_files_parallel(
    files: list[str],
    *,
    workers: int = DEFAULT_WORKERS,
    extra_args: list[str] | None = None,
    runner=_run_bucket,
) -> int:
    """Execute `files` across up to `workers` parallel pytest processes + serial-only tail."""
    if not files:
        print("ci_shard_parallel: error: 0 test files to run (fail-closed).", file=sys.stderr)
        return 1

    args_tail = list(extra_args or [])
    parallel_files, serial_files = split_parallel_and_serial(files)
    weights = ci_shard.load_durations()
    buckets = lpt_buckets(parallel_files, workers, weights)

    t0 = time.monotonic()
    print(
        f"ci_shard_parallel: {len(files)} files "
        f"({len(parallel_files)} parallel across {len(buckets)} workers, "
        f"{len(serial_files)} serial-only: {list(serial_files)})"
    )

    results: list[tuple[str, list[str], int, float, str]] = []
    if buckets:
        with ThreadPoolExecutor(max_workers=len(buckets)) as pool:
            futs = [
                pool.submit(runner, f"worker {idx}/{len(buckets)}", bucket, args_tail)
                for idx, bucket in enumerate(buckets, 1)
            ]
            for fut in futs:
                results.append(fut.result())

    for idx, sf in enumerate(serial_files, 1):
        results.append(runner(f"serial {idx}/{len(serial_files)}", [sf], args_tail))

    failed = 0
    worst_rc = 0
    for label, bucket, rc, elapsed, out in results:
        norm_rc = _normalize_returncode(rc)
        status = "PASS" if norm_rc == 0 else f"FAIL({rc})"
        print(f"\n=== ci_shard_parallel {label} [{status}, {elapsed:.2f}s, {len(bucket)} files] ===")
        if out:
            print(out.rstrip())
        if norm_rc != 0:
            failed += 1
            worst_rc = norm_rc if worst_rc == 0 else worst_rc

    wall = time.monotonic() - t0
    print(f"\nci_shard_parallel summary: files={len(files)} wall={wall:.2f}s failed_groups={failed}")
    return worst_rc


def _normalize_returncode(rc: int) -> int:
    """Return a strictly non-zero exit code for failures or killed signals (gotcha #54)."""
    if rc == 0:
        return 0
    return rc if rc > 0 else 128 + abs(rc)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shard", type=int, help="1-based shard index")
    parser.add_argument("--of", type=int, help="total shards")
    parser.add_argument("--files-json", help="JSON list of backend-relative test paths")
    parser.add_argument("--files", nargs="*", help="explicit backend-relative test paths")
    parser.add_argument("--workers", type=int, default=DEFAULT_WORKERS)
    args = parser.parse_args(argv)

    if args.files_json is not None:
        raw = json.loads(args.files_json)
        if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
            raise SystemExit("--files-json must be a JSON array of test paths")
        files = sorted(set(raw))
    elif args.files is not None:
        files = sorted(set(args.files))
    elif args.shard is not None and args.of is not None:
        all_files = ci_shard.discover_test_files()
        bins = ci_shard.partition(all_files, args.of)
        if args.shard < 1 or args.shard > len(bins):
            raise SystemExit(f"invalid --shard {args.shard} for --of {args.of}")
        files = bins[args.shard - 1]
        if not files:
            print(
                f"::error::shard {args.shard} of {args.of} resolved to ZERO test files",
                file=sys.stderr,
            )
            return 1
        print(f"shard {args.shard}/{args.of}: {len(files)} test files")
    else:
        raise SystemExit("provide either --shard/--of, --files-json, or --files")

    return run_files_parallel(files, workers=args.workers)


if __name__ == "__main__":
    raise SystemExit(main())
