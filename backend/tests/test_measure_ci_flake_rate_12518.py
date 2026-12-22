"""#12518 — per-shard chance-failure rates from CI runs and ALL their attempts.

Synthetic runs only (no network). Every planted case has a healthy sibling that
must stay healthy (gotcha #43), and the counts tie out to the job population.
"""

from __future__ import annotations

import datetime as dt
import json

import pytest

import scripts.measure_ci_flake_rate as m

SHARD = "backend-tests (3)"
OTHER = "backend-tests (4)"
CANARY = "flaky-canary"


def _run(run_id: int, sha: str, attempt: int = 1) -> dict:
    return {
        "id": run_id,
        "head_sha": sha,
        "run_attempt": attempt,
        "created_at": f"t{run_id}",
    }


def _job(
    run_id: int, name: str, conclusion: str, attempt: int = 1, minute: int = 0
) -> dict:
    return {
        "name": name,
        "run_id": run_id,
        "run_attempt": attempt,
        "conclusion": conclusion,
        "started_at": f"2020-01-01T00:{attempt:02d}:{minute:02d}Z",
    }


def _row(result: dict, name: str) -> dict:
    return next(r for r in result["jobs"] if r["job"] == name)


def test_rerun_that_passes_is_a_chance_failure_and_sibling_is_clean():
    runs = [_run(1, "a", attempt=2)]
    jobs = {
        1: [
            _job(1, SHARD, "failure", attempt=1),
            _job(1, SHARD, "success", attempt=2),
            _job(1, OTHER, "success", attempt=1),
        ]
    }
    out = m.flake_rates(runs, jobs)
    shard, other = _row(out, SHARD), _row(out, OTHER)
    assert (
        shard["job_runs"],
        shard["first_attempt_failures"],
        shard["chance_failures"],
    ) == (1, 1, 1)
    assert (shard["persistent_failures"], shard["rerun_attempts"]) == (0, 1)
    assert (
        other["job_runs"],
        other["chance_failures"],
        other["first_attempt_failures"],
    ) == (1, 0, 0)
    assert out["runs_with_a_chance_failure"] == 1
    assert out["runs_rerun"] == 1


def test_a_later_run_on_the_same_commit_also_proves_chance():
    runs = [_run(1, "a"), _run(2, "a")]
    jobs = {
        1: [_job(1, SHARD, "failure", minute=1)],
        2: [_job(2, SHARD, "success", minute=9)],
    }
    out = m.flake_rates(runs, jobs)
    assert _row(out, SHARD)["chance_failures"] == 1
    assert out["runs_with_a_chance_failure"] == 1


def test_a_failure_that_never_passes_is_persistent_not_chance():
    runs = [_run(1, "a", attempt=2), _run(2, "b")]
    jobs = {
        1: [_job(1, SHARD, "failure", 1), _job(1, SHARD, "failure", 2)],
        # A different commit's green never clears commit "a".
        2: [_job(2, SHARD, "success")],
    }
    out = m.flake_rates(runs, jobs)
    row = _row(out, SHARD)
    assert (row["chance_failures"], row["persistent_failures"], row["job_runs"]) == (
        0,
        1,
        2,
    )
    assert out["runs_with_a_chance_failure"] == 0


def test_timed_out_counts_as_red_and_skipped_or_cancelled_never_count():
    runs = [_run(1, "a", attempt=2)]
    jobs = {
        1: [
            _job(1, SHARD, "timed_out", 1),
            _job(1, SHARD, "success", 2),
            _job(1, OTHER, "skipped", 1),
            _job(1, "deploy-after-full", "cancelled", 1),
        ]
    }
    out = m.flake_rates(runs, jobs)
    assert _row(out, SHARD)["chance_failures"] == 1
    assert {r["job"] for r in out["jobs"]} == {SHARD}


def test_passed_then_failed_is_kept_apart_from_both_other_buckets():
    runs = [_run(1, "a", attempt=2)]
    jobs = {1: [_job(1, SHARD, "success", 1), _job(1, SHARD, "failure", 2)]}
    row = _row(m.flake_rates(runs, jobs), SHARD)
    assert (
        row["chance_failures"],
        row["persistent_failures"],
        row["passed_then_failed"],
    ) == (0, 0, 1)


def test_the_canary_is_counted_per_job_but_never_in_the_headline():
    runs = [_run(1, "a", attempt=2)]
    jobs = {1: [_job(1, CANARY, "failure", 1), _job(1, CANARY, "success", 2)]}
    out = m.flake_rates(runs, jobs)
    assert _row(out, CANARY)["chance_failures"] == 1
    assert _row(out, CANARY)["in_headline"] is False
    assert out["runs_with_a_chance_failure"] == 0


def test_rates_have_wilson_bounds_and_an_underpowered_floor():
    n = m.MIN_JOB_RUNS
    runs = [_run(i, f"s{i}", attempt=2 if i < 3 else 1) for i in range(n)]
    jobs = {
        i: (
            [_job(i, SHARD, "failure", 1), _job(i, SHARD, "success", 2)]
            if i < 3
            else [_job(i, SHARD, "success", 1)]
        )
        for i in range(n)
    }
    out = m.flake_rates(runs, jobs)
    rate = _row(out, SHARD)["chance_failure"]
    assert rate["status"] == "MEASURED"
    assert rate["rate_pct"] == pytest.approx(100 * 3 / n, abs=0.05)
    low, high = rate["wilson95_pct"]
    assert low < rate["rate_pct"] < high
    assert out["headline"]["status"] == "MEASURED"

    thin = m.flake_rates(runs[: n - 1], {i: jobs[i] for i in range(n - 1)})
    assert _row(thin, SHARD)["chance_failure"]["status"] == "UNDERPOWERED"


def test_counts_tie_out_and_rows_sort_worst_first():
    runs = [_run(1, "a", attempt=2), _run(2, "b")]
    jobs = {
        1: [
            _job(1, SHARD, "failure", 1),
            _job(1, SHARD, "success", 2),
            _job(1, OTHER, "success", 1),
        ],
        2: [_job(2, SHARD, "success"), _job(2, OTHER, "failure")],
    }
    out = m.flake_rates(runs, jobs)
    assert [r["job"] for r in out["jobs"]] == [SHARD, OTHER]
    for row in out["jobs"]:
        failed = (
            row["chance_failures"]
            + row["persistent_failures"]
            + row["passed_then_failed"]
        )
        assert failed <= row["job_runs"]
    assert out["runs"] == 2


def test_an_empty_window_is_underpowered_not_zero_percent():
    out = m.flake_rates([], {})
    assert out["runs"] == 0
    assert out["headline"] == {
        "rate_pct": None,
        "wilson95_pct": None,
        "status": "UNDERPOWERED",
    }


# ── reading GitHub, through a fake `get` ────────────────────────────────────


def _fake_github(runs: list[dict], jobs: dict[int, list[dict]]):
    calls: list[str] = []

    def get(path: str):
        calls.append(path)
        if "/runs?" in path:
            # Serve every run once, on the most recent day's query only.
            first = not any("/runs?" in c for c in calls[:-1])
            return {"workflow_runs": runs if first else []}
        run_id = int(path.split("/runs/")[1].split("/")[0])
        return {"jobs": [{**j, "id": k} for k, j in enumerate(jobs[run_id])]}

    return get, calls


def test_measure_reads_master_pushes_and_writes_an_aggregate_receipt():
    runs = [_run(1, "a", attempt=2)]
    jobs = {1: [_job(1, SHARD, "failure", 1), _job(1, SHARD, "success", 2)]}
    get, calls = _fake_github(runs, jobs)
    now = dt.datetime(2020, 2, 3, 4, 5, tzinfo=dt.timezone.utc)
    receipt = m.measure(get, now=now, days=3)
    assert all(
        "branch=master&event=push&status=completed" in c for c in calls if "/runs?" in c
    )
    assert sum("/runs?" in c for c in calls) == 3  # one query per day
    assert any(c.endswith("/runs/1/jobs?filter=all&per_page=100&page=1") for c in calls)
    assert receipt["measured_at"] == "2020-02-03T04:05:00Z"
    assert receipt["runs_with_a_chance_failure"] == 1
    text = json.dumps(receipt)
    assert '"head_sha"' not in text and "started_at" not in text
    assert "backend-tests (3)" in m.render_markdown(receipt)


def test_include_prs_drops_the_branch_and_event_filter():
    get, calls = _fake_github([], {})
    receipt = m.measure(
        get, now=dt.datetime(2020, 2, 3, tzinfo=dt.timezone.utc), days=1, branch=""
    )
    (query,) = [c for c in calls if "/runs?" in c]
    assert "branch=" not in query and "event=" not in query
    assert (receipt["branch"], receipt["event"]) == ("all", "all")


def test_json_out_never_overwrites(tmp_path, monkeypatch):
    out = tmp_path / "receipt.json"
    out.write_text("earlier")
    get, _ = _fake_github([_run(1, "a")], {1: [_job(1, SHARD, "success")]})
    monkeypatch.setattr(m, "gh_cli_get", get)
    with pytest.raises(FileExistsError):
        m.main(["--days", "1", "--json-out", str(out)])
    assert out.read_text() == "earlier"


def test_a_capped_read_says_it_covers_fewer_days_than_asked():
    runs = [_run(i, f"s{i}") for i in range(5)]
    jobs = {i: [_job(i, SHARD, "success")] for i in range(5)}
    now = dt.datetime(2020, 2, 3, tzinfo=dt.timezone.utc)

    get, _ = _fake_github(runs, jobs)
    capped = m.measure(get, now=now, days=1, max_runs=3)
    assert capped["truncated_at_max_runs"] is True
    assert capped["runs"] == 3
    assert "capped at 3 newest runs" in m.render_markdown(capped)

    get, _ = _fake_github(runs, jobs)
    whole = m.measure(get, now=now, days=1, max_runs=5)
    assert whole["truncated_at_max_runs"] is False
    assert whole["runs"] == 5
    assert "capped" not in m.render_markdown(whole)


def _github_with_inclusive_days(runs: list[dict]):
    """A fake that filters by the query's ``created=lo..hi``, both ends inclusive.

    That is GitHub's rule, so a run created exactly on a day boundary comes back
    from both of the days that share it.
    """
    queries: list[str] = []

    def get(path: str):
        if "/runs?" in path:
            queries.append(path)
            lo, hi = path.split("created=")[1].split("&")[0].split("..")
            return {"workflow_runs": [r for r in runs if lo <= r["created_at"] <= hi]}
        run_id = int(path.split("/runs/")[1].split("/")[0])
        return {"jobs": [_job(run_id, SHARD, "success")]}

    return get, queries


def test_the_cap_counts_distinct_runs_when_days_share_a_boundary():
    now = dt.datetime(2020, 2, 10, tzinfo=dt.UTC)
    runs = [
        {**_run(i, f"s{i}"), "created_at": m._iso(now - dt.timedelta(days=i))}
        for i in (1, 2, 3)
    ]

    # Runs 1 and 2 fill three ROWS after two days; run 3 is still unread.
    get, queries = _github_with_inclusive_days(runs)
    capped = m.measure(get, now=now, days=4, max_runs=2)
    assert capped["truncated_at_max_runs"] is True
    assert capped["runs"] == 2
    assert capped["first_run_created_at"] == runs[1]["created_at"]
    assert capped["last_run_created_at"] == runs[0]["created_at"]
    assert "capped at 2 newest runs" in m.render_markdown(capped)
    assert len(queries) == 3  # the extra distinct run is found, then reading stops

    # A cap that fits all three is complete, and each run is counted once.
    get, queries = _github_with_inclusive_days(runs)
    whole = m.measure(get, now=now, days=4, max_runs=3)
    assert whole["truncated_at_max_runs"] is False
    assert whole["runs"] == 3
    assert len(queries) == 4
