"""A matrix job's legs must always EXPAND, or its required contexts are never created.

`backend-tests (1)`..`(4)` are required status checks on master. GitHub creates
those per-leg contexts only when the matrix expands; a matrix job skipped at JOB
level records a single bare `backend-tests` check instead, and the four required
names never exist. Absent is not failed: CI reads `completed/success`, every
merge notice passes, and the PR sits MERGEABLE/BLOCKED with nothing red
(ux/1464, 2026-09-23 — every frontend-only PR, #8253 and #8261 among them; a
rebase cannot help because change-scope reads only the file set).

So #5007's frontend-only saving lives on the STEPS: the legs expand, report
`success`, and do no work. These tests hold both halves: the contexts exist, and
the saving is still real.

A non-matrix job skipped at job level is fine: its single `skipped` context
satisfies branch protection (`shard-completeness`, `search-recall` on
`ef81eafb9b`, read 2026-09-23).

#10708 (Alex 77: A) adds a third scope, `native` (a pure-ios/ pull request):
the legs expand and do no work exactly as for `frontend`, except that each leg
reports the `native-backend-readers` job's result, so a red native reader is a
red required context.
"""

from __future__ import annotations

import copy
import os
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI = Path(
    os.environ.get("CI_WORKFLOW_PATH") or REPO_ROOT / ".github" / "workflows" / "ci.yml"
)

SCOPE_RUNS = (
    "needs.change-scope.outputs.scope != 'frontend' && needs.change-scope.outputs.scope != 'native'"
)
REUSE = "needs.change-scope.outputs.reuse != 'true'"
LIVE = "needs.change-scope.outputs.live != 'true'"
# #412: D — heavy CI jobs skip draft PRs at job level; drafts cannot merge and
# required per-leg matrix contexts do not exist until ready_for_review expands them
# (fail-closed: a race to un-draft without ready_for_review stays BLOCKED).
NOT_DRAFT = "!(github.event_name == 'pull_request' && github.event.pull_request.draft)"
NOT_SUPERSEDED_CHANGE_SCOPE = (
    "!(github.event_name == 'push' && github.ref == 'refs/heads/master' "
    "&& needs.change-scope.outputs.superseded == 'true')"
)
NOT_SUPERSEDED_FAST_GATE = (
    "!(github.event_name == 'push' && github.ref == 'refs/heads/master' "
    "&& needs.fast-gate.outputs.superseded == 'true')"
)
NOT_SUPERSEDED_ANY = (
    "!(github.event_name == 'push' && github.ref == 'refs/heads/master' "
    "&& (needs.change-scope.outputs.superseded == 'true' || needs.fast-gate.outputs.superseded == 'true'))"
)
NOT_SUPERSEDED_SEARCH_RECALL = (
    "!(github.event_name == 'push' && github.ref == 'refs/heads/master' "
    "&& (needs.change-scope.outputs.superseded == 'true' || needs.backend-tests.result == 'skipped' || needs.backend-tests.result == 'cancelled' || needs.database-integration.result == 'cancelled'))"
)
# 75-A + 553: A: only explicitly labelled eval inputs or bounded/non-DB PRs skip this runner.
SEARCH_RECALL = (
    "${{ !cancelled() && "
    "!contains(github.event.pull_request.labels.*.name, 'eval-candidate') && "
    f"{SCOPE_RUNS} && {LIVE} && "
    "!(github.event_name == 'pull_request' && (github.event.pull_request.draft || needs.change-scope.outputs.run_db_groups != 'true')) && "
    "!(github.event_name == 'push' && github.ref == 'refs/heads/master' && "
    "(needs.backend-tests.result == 'cancelled' || needs.database-integration.result == 'cancelled' || needs.backend-tests.result == 'skipped' || needs.change-scope.outputs.superseded == 'true')) }}"
)
FULL_PR_OR_PUSH = (
    "(github.event_name != 'pull_request' || needs.change-scope.outputs.pr_mode == 'full_pr' || "
    "(needs.change-scope.outputs.pr_mode == 'sliced' && matrix.shard <= needs.change-scope.outputs.pr_shards))"
)
RUNS = f"{SCOPE_RUNS} && {REUSE} && {LIVE} && {FULL_PR_OR_PUSH}"
REUSED = "needs.change-scope.outputs.reuse == 'true'"
COMPOSE_RECORD = (
    RUNS
    + " && github.event_name == 'push' && startsWith(github.ref, 'refs/heads/integrator/compose-')"
)
GUARD = "Require this run's change-scope attempt"
LIVE_ONLY = "needs.change-scope.outputs.live == 'true'"
MARKER = (
    "needs.change-scope.outputs.scope == 'frontend' || needs.change-scope.outputs.live == 'true' "
    "|| (github.event_name == 'pull_request' && needs.change-scope.outputs.scope != 'native' && "
    "!(needs.change-scope.outputs.pr_mode == 'full_pr' || "
    "(needs.change-scope.outputs.pr_mode == 'sliced' && matrix.shard <= needs.change-scope.outputs.pr_shards)))"
)
NATIVE = "needs.change-scope.outputs.scope == 'native' && needs.change-scope.outputs.live != 'true'"
NATIVE_STEP = "Native candidate — the full shard is replaced by native-backend-readers"
WEB_READERS_FAIL = "needs.website-backend-readers.result != 'success' && needs.website-backend-readers.result != 'skipped'"
WEB_READERS_STEP = "Verify cross-tier website reader tests (#15349)"
JOB_IF = f"${{{{ !cancelled() && needs.fast-gate.result == 'success' && {NOT_DRAFT} && {NOT_SUPERSEDED_FAST_GATE} }}}}"


def _jobs() -> dict:
    return yaml.safe_load(CI.read_text())["jobs"]


def _evaluate(
    cond: str | None,
    scope,
    reuse="",
    live=False,
    *,
    event_name: str = "push",
    pr_mode: str = "full_pr",
    shard: int = 1,
    pr_shards: str = "",
) -> bool:
    """The conditions this job uses, evaluated for a change-scope output.

    An unset output reads as '' in GitHub expressions. Anything else is refused
    rather than guessed, so a new condition shape fails here instead of passing.
    """
    value = "" if scope is None else scope
    sliced_active = pr_mode == "sliced" and pr_shards.isdigit() and shard <= int(pr_shards)
    full_or_push = event_name != "pull_request" or pr_mode == "full_pr" or sliced_active
    if cond is None:
        return True
    if cond.strip() == LIVE_ONLY:
        return live
    if cond.strip() == RUNS:
        return value not in ("frontend", "native") and reuse != "true" and not live and full_or_push
    if cond.strip() == REUSED:
        return reuse == "true"
    if cond.strip() == COMPOSE_RECORD:
        return False  # These shape cases model a lane PR or regular push, not a compose push.
    if cond.strip() == MARKER:
        return (
            value == "frontend"
            or live
            or (event_name == "pull_request" and value != "native" and not (pr_mode == "full_pr" or sliced_active))
        )
    if cond.strip() == NATIVE:
        return value == "native" and not live
    if cond.strip() == WEB_READERS_FAIL:
        return False
    raise AssertionError(f"unrecognised backend-tests step condition: {cond!r}")


def test_no_required_matrix_job_is_skipped_at_job_level_by_change_scope():
    # #9670 database-integration is covered by the stable search-recall aggregate.
    # Its worker names are not required contexts; aggregate failure/skip behavior
    # is exercised in test_ci_postgres_groups.py.
    offenders = [
        name
        for name, job in _jobs().items()
        if name != "database-integration"
        and (job.get("strategy") or {}).get("matrix")
        and ("change-scope" in str(job.get("if", "")) or "scope" in str(job.get("if", "")))
    ]
    assert not offenders, (
        f"{offenders} skip a MATRIX job at job level on change-scope. A job-level skip never "
        "expands the matrix, so its per-leg contexts (e.g. `backend-tests (1)`) are never "
        "created, and those are required on master: every frontend-only PR goes BLOCKED with "
        "CI green. Put the condition on each step instead (see the backend-tests header)."
    )


def _validate_backend_partition(jobs):
    job = jobs["backend-tests"]
    shards = job["strategy"]["matrix"]["shard"]
    assert shards == list(range(1, 9)), "eight unique nonempty backend contexts (required by master)"
    assert set(range(1, 9)) <= set(shards), "required contexts must remain"
    assert job["strategy"]["fail-fast"] is False
    assert "continue-on-error" not in job
    assert all("continue-on-error" not in step for step in job["steps"])
    verifier = jobs["shard-completeness"]["steps"][-1]["run"]
    assert verifier == "python scripts/ci_shard.py --verify --of 8"
    command = next(
        s["run"] for s in job["steps"] if s.get("name", "").startswith("Run tests")
    )
    assert "--of ${{ strategy.job-total }}" in command
    assert "ci_shard_parallel.py" in command
    assert "backend-tests" in jobs["deploy-after-full"]["needs"]
    assert "deploy" not in jobs


def test_backend_tests_keeps_required_contexts_and_checks_the_actual_partition():
    _validate_backend_partition(_jobs())


@pytest.mark.parametrize(
    "mutation",
    ["omitted", "duplicate", "wrong_verifier", "waived_failure", "lost_dependency"],
)
def test_backend_partition_guard_rejects_lost_work_or_failed_matrix_bypass(mutation):
    jobs = _jobs()
    job = jobs["backend-tests"]
    if mutation == "omitted":
        job["strategy"]["matrix"]["shard"].pop()
    elif mutation == "duplicate":
        job["strategy"]["matrix"]["shard"][-1] = 7
    elif mutation == "wrong_verifier":
        jobs["shard-completeness"]["steps"][-1][
            "run"
        ] = "python scripts/ci_shard.py --verify --of 4"
    elif mutation == "waived_failure":
        job["continue-on-error"] = True
    else:
        jobs["deploy-after-full"]["needs"].remove("backend-tests")
    with pytest.raises(AssertionError):
        _validate_backend_partition(jobs)


def test_every_backend_tests_step_carries_one_of_the_two_scope_conditions():
    steps = _jobs()["backend-tests"]["steps"]
    for step in steps:
        label = step.get("name") or step.get("uses")
        if label == GUARD:
            assert step.get("if") == LIVE_ONLY and step.get("working-directory") == "."
            continue
        if label == NATIVE_STEP:
            assert step.get("if") == NATIVE and step.get("working-directory") == "."
            assert "native-backend-readers.result" in str(step.get("env"))
            assert "exit 1" in step["run"]
            continue
        if label == WEB_READERS_STEP:
            assert step.get("if") == WEB_READERS_FAIL and step.get("working-directory") == "."
            assert "website-backend-readers.result" in str(step.get("env"))
            assert "exit 1" in step["run"]
            continue
        assert step.get("if") in (RUNS, MARKER, REUSED, COMPOSE_RECORD), (
            f"backend-tests step {label!r} has condition {step.get('if')!r}. Every step must "
            f"carry `{RUNS}` (real work) or be the frontend marker; an unconditioned step "
            "runs on a frontend-only candidate with no checkout and spends #5007's saving."
        )
    assert (
        sum(s.get("if") == MARKER for s in steps) == 1
    ), "exactly one frontend marker step"


def test_the_marker_step_needs_no_checkout():
    marker = next(s for s in _jobs()["backend-tests"]["steps"] if s.get("if") == MARKER)
    # The job default is `working-directory: backend`, which does not exist before checkout.
    assert marker.get("working-directory") == ".", marker
    assert "uses" not in marker, marker


@pytest.mark.parametrize("scope", ["frontend", "native", "full", "", None])
def test_a_frontend_scope_runs_only_the_marker_and_anything_else_runs_everything(scope):
    steps = _jobs()["backend-tests"]["steps"]
    ran = [
        s.get("name") or s.get("uses") for s in steps if _evaluate(s.get("if"), scope)
    ]
    real = [s.get("name") or s.get("uses") for s in steps if s.get("if") == RUNS]
    if scope == "frontend":
        assert len(ran) == 1 and ran[0].startswith("Frontend-only, live-path, or bounded PR candidate"), ran
    elif scope == "native":
        assert ran == [NATIVE_STEP], ran
    else:
        assert ran == real, (scope, ran)
        assert any("Run tests" in r for r in ran)
    # 553: A: bounded PRs also run only the marker step so all 8 required contexts emit cleanly.
    if scope != "native":
        pr_bounded = [
            s.get("name") or s.get("uses")
            for s in steps
            if _evaluate(s.get("if"), scope, event_name="pull_request", pr_mode="subset")
        ]
        assert len(pr_bounded) == 1 and pr_bounded[0].startswith("Frontend-only, live-path, or bounded PR candidate")


def test_deploy_still_waits_on_the_sibling_gates_that_skip_on_frontend():
    jobs = _jobs()
    # Fable, Wed Nov 18 (+ Ruling 394b): deploy-after-full waits on every database integration
    # group itself and requires `needs.database-integration.result == 'success'` when full-wait
    # applies; fast deploy on merge waits on quick gates while full suite runs beside it.
    assert {"backend-tests", "shard-completeness", "database-integration"} <= set(
        jobs["deploy-after-full"]["needs"]
    )
    assert "needs.database-integration.result == 'success'" in jobs["deploy-after-full"]["if"]
    for name in ("shard-completeness", "search-recall"):
        job = jobs[name]
        assert not (job.get("strategy") or {}).get(
            "matrix"
        ), f"{name} became a matrix job; a job-level skip would then drop its required contexts"
        expected = (
            SEARCH_RECALL
            if name == "search-recall"
            else (
                f"{SCOPE_RUNS} && {LIVE} && "
                "!(github.event_name == 'pull_request' && (github.event.pull_request.draft || needs.change-scope.outputs.pr_mode != 'full_pr'))"
                f" && {NOT_SUPERSEDED_CHANGE_SCOPE}"
            )
        )
        assert job.get("if") == expected, (name, job.get("if"))


@pytest.mark.parametrize("reuse", ["true", "false", "", None])
def test_reuse_never_removes_matrix_contexts_and_missing_decision_runs_tests(reuse):
    jobs = _jobs()
    # #10708: the one job-level condition replaces the implicit success() that a
    # skipped `native-backend-readers` need would fail; it never reads the scope.
    assert jobs["backend-tests"]["if"] == JOB_IF
    assert jobs["backend-tests"]["needs"] == [
        "change-scope",
        "fast-gate",
        "native-backend-readers",
        "website-backend-readers",
    ]
    for scope in ("full", "", None):
        ran = [
            s
            for s in jobs["backend-tests"]["steps"]
            if _evaluate(s.get("if"), scope, reuse)
        ]
        assert bool(any("Run tests" in s.get("name", "") for s in ran)) == (
            reuse != "true"
        )
        assert bool(any(s.get("if") == REUSED for s in ran)) == (reuse == "true")
    assert jobs["frontend-build"]["if"] == (
        f"{LIVE} && needs.change-scope.outputs.scope != 'native' && "
        "!(github.event_name == 'pull_request' && (github.event.pull_request.draft || (needs.change-scope.outputs.scope != 'frontend' && needs.change-scope.outputs.has_frontend != 'true' && needs.change-scope.outputs.needs_frontend_build != 'true'))) && "
        f"{NOT_SUPERSEDED_ANY}"
    )
    assert jobs["frontend-build"]["needs"] == ["change-scope", "fast-gate"]
    assert len(jobs["database-integration"]["strategy"]["matrix"]["group"]) == 10  # + shared-2 + isolated-2 (#668)

@pytest.mark.parametrize("scope", ["frontend", "native", "full", "", None])
def test_a_live_candidate_defers_all_full_shard_steps_but_keeps_contexts(scope):
    job = _jobs()["backend-tests"]
    assert "fast-gate" in job["needs"]
    ran = [s for s in job["steps"] if _evaluate(s.get("if"), scope, live=True)]
    assert len(ran) == 2 and ran[0].get("name") == GUARD and ran[1].get("if") == MARKER


def _validate_backend_shard_aggregate(jobs: dict) -> None:
    """Assert required `search-recall` gates every backend shard even on shard 9..16 failure."""
    aggregate = jobs["search-recall"]
    assert "strategy" not in aggregate and "name" not in aggregate
    assert "backend-tests" in aggregate.get("needs", ())
    assert "!cancelled()" in str(aggregate.get("if", ""))
    assert "continue-on-error" not in aggregate
    assert "continue-on-error" not in jobs["backend-tests"]
    step = next(
        s for s in aggregate["steps"] if s.get("name") == "Every backend test shard passed"
    )
    assert "if" not in step and "continue-on-error" not in step
    assert step["env"] == {
        "SCOPE_RESULT": "${{ needs.change-scope.result }}",
        "BACKEND_RESULT": "${{ needs.backend-tests.result }}",
    }
    assert "exit 1" in step["run"]


def test_required_aggregate_gates_every_backend_shard_after_failure():
    _validate_backend_shard_aggregate(_jobs())


@pytest.mark.parametrize("scope_result", ["success", "failure", "cancelled", "skipped", ""])
@pytest.mark.parametrize("backend_result", ["success", "failure", "cancelled", "skipped", ""])
def test_actual_backend_aggregate_command_only_accepts_completed_success(scope_result, backend_result):
    step = next(
        s
        for s in _jobs()["search-recall"]["steps"]
        if s.get("name") == "Every backend test shard passed"
    )
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
        env={**os.environ, "SCOPE_RESULT": scope_result, "BACKEND_RESULT": backend_result},
        capture_output=True,
        text=True,
        check=False,
    )
    assert (result.returncode == 0) == (scope_result == backend_result == "success")


@pytest.mark.parametrize(
    "mutation",
    [
        "lost_backend_need",
        "removed_step",
        "missing_cancelled",
        "waived_failure",
        "conditional_step",
    ],
)
def test_backend_aggregate_guard_rejects_removed_or_bypassed_gate(mutation):
    jobs = copy.deepcopy(_jobs())
    aggregate = jobs["search-recall"]
    if mutation == "lost_backend_need":
        aggregate["needs"].remove("backend-tests")
        with pytest.raises(AssertionError):
            _validate_backend_shard_aggregate(jobs)
    elif mutation == "removed_step":
        aggregate["steps"] = [
            s for s in aggregate["steps"] if s.get("name") != "Every backend test shard passed"
        ]
        with pytest.raises(StopIteration):
            _validate_backend_shard_aggregate(jobs)
    elif mutation == "missing_cancelled":
        aggregate["if"] = (
            "needs.change-scope.outputs.scope != 'frontend' && "
            "needs.change-scope.outputs.scope != 'native' && "
            "needs.change-scope.outputs.live != 'true'"
        )
        with pytest.raises(AssertionError):
            _validate_backend_shard_aggregate(jobs)
    elif mutation == "waived_failure":
        aggregate["continue-on-error"] = True
        with pytest.raises(AssertionError):
            _validate_backend_shard_aggregate(jobs)
    else:
        step = next(
            s for s in aggregate["steps"] if s.get("name") == "Every backend test shard passed"
        )
        step["if"] = "success()"
        with pytest.raises(AssertionError):
            _validate_backend_shard_aggregate(jobs)
