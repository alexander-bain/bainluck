"""#9670 / #10703: distribute real-DB work without losing a gate or provisioning.

These are offline workflow checks, not claims that hosted integration passed.
The manifest is an explicit assignment of execution units, not a test allowlist:
every unit in the workflow must appear once, and every entry must execute once.
"""
from __future__ import annotations

import ast
import copy
import json
import os
from pathlib import Path
import re
import subprocess
from collections import Counter

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/ci.yml"
MANIFEST = ROOT / ".github/ci-postgres-groups.json"
TAIL_PROVISIONER = "#10703 shared tail — provision pg_trgm on the fresh database"
# Decide 55-A: the shared tail's first step installs the pinned retry-once
# plugin. It touches no database and runs no test, so the provisioning order
# below is read without it.
RETRY_PLUGIN = "#55-A shared tail — provision the pinned retry-once plugin"
MIDDLE_PROVISIONER = "#10717 shared middle — provision pg_trgm on the fresh database"
SECOND_MIDDLE_PROVISIONER = MIDDLE_PROVISIONER.replace("shared middle ", "shared middle 2 ")
SHARED_2_PROVISIONER = "#10717 shared 2 — provision pg_trgm on the fresh database"
SHARED_2_BOUNDARY = "Search finished games newest-day first over the card leader (real Postgres)"
ISOLATED_2_BOUNDARY = "#7594 canonical ownership — provision the disposable database"
SECOND_MIDDLE_BOUNDARY = "#6073 the re-date declines a row that moved under it (real Postgres)"
MIDDLE_FIRST_GATE = "#8466 a Polymarket leg resolves on its own date, and a re-ingest repairs it (real Postgres)"
TAIL_FIRST_GATE = "#2927 container assembly writes and re-writes (real Postgres)"
OFFLOADED_FIRST = "#10024 'dodgers world series' reaches the World Series board, not No results (real Postgres)"
OFFLOADED_LAST = "#11007 an undecided Polymarket leg stops reading as settled and Lost, and the undo round-trips (real Postgres)"


def _offloaded_suffix(worker):
    """The one reviewed reset boundary, never an arbitrary regrouping exception."""
    chain = [s for s in worker["steps"] if s.get("if") in (
        "matrix.group == 'shared'", "matrix.group == 'shared-2'",
        "matrix.group == 'shared-middle'",
        "matrix.group == 'shared-middle-2'", "matrix.group == 'shared-tail'",
        "matrix.group == 'shared-suffix'",
    )]
    names = [s["name"] for s in chain]
    first, last = names.index(OFFLOADED_FIRST), names.index(OFFLOADED_LAST)
    suffix = chain[first:last + 1]
    assert len(suffix) == 35
    assert all(s["if"] == "matrix.group == 'shared-suffix'" for s in suffix)
    return {s["name"] for s in suffix}


PROVISION_PG_TRGM_SCRIPT = ROOT / ".github/scripts/provision-pg-trgm.py"
PROVISION_PG_TRGM_CMD = "python ../.github/scripts/provision-pg-trgm.py"


def _validate_tail_provisioner(step, source_override: str | None = None):
    """Check the fresh database baseline and error propagation, not script bytes."""
    run = step["run"].strip()
    if run == PROVISION_PG_TRGM_CMD:
        script_text = (
            source_override if source_override is not None else PROVISION_PG_TRGM_SCRIPT.read_text()
        )
    else:
        lines = step["run"].splitlines()
        heredoc = re.fullmatch(r"python(?:3)? - <<'([A-Z_]+)'", lines[0])
        assert heredoc and lines[-1] == heredoc.group(1)
        script_text = "\n".join(lines[1:-1])
    tree = ast.parse(script_text)
    provision = next(node for node in tree.body
                     if isinstance(node, ast.AsyncFunctionDef) and node.name == "provision")
    calls = [node for node in ast.walk(provision) if isinstance(node, ast.Call)]
    engine = next(node for node in calls if ast.unparse(node.func) == "create_async_engine")
    assert ast.unparse(engine.args[0]) == "os.environ['SEARCH_TEST_DATABASE_URL']"
    transaction = next(node for node in ast.walk(provision) if isinstance(node, ast.AsyncWith))
    assert ast.unparse(transaction.items[0].context_expr) == "engine.begin()"
    write = next(node.value for node in ast.walk(transaction)
                 if isinstance(node, ast.Await) and isinstance(node.value, ast.Call))
    assert ast.unparse(write.func) == "conn.execute"
    assert ast.unparse(write.args[0].func) == "text"
    assert write.args[0].args[0].value == "CREATE EXTENSION IF NOT EXISTS pg_trgm"
    cleanup = next(node for node in ast.walk(provision) if isinstance(node, ast.Try))
    assert not cleanup.handlers and not cleanup.orelse
    assert any(isinstance(node, ast.Await) and ast.unparse(node.value) == "engine.dispose()"
               for statement in cleanup.finalbody for node in ast.walk(statement))
    assert any(isinstance(node, ast.Expr) and ast.unparse(node.value) == "asyncio.run(provision())"
               for node in tree.body)


def _validate_fresh_tail(worker, fixture_source, provisioner_source: str | None = None):
    offloaded = _offloaded_suffix(worker)
    tail = [
        step for step in worker["steps"]
        if step.get("if") == "matrix.group == 'shared-tail'" and step.get("name") != RETRY_PLUGIN
    ]
    assert [step["name"] for step in tail[:2]] == [TAIL_PROVISIONER, TAIL_FIRST_GATE]
    original_shared = [
        step["name"] for step in worker["steps"]
        if step.get("if") in ("matrix.group == 'shared'", "matrix.group == 'shared-2'", "matrix.group == 'shared-middle'", "matrix.group == 'shared-middle-2'", "matrix.group == 'shared-tail'")
        and step.get("name") not in (TAIL_PROVISIONER, MIDDLE_PROVISIONER, SECOND_MIDDLE_PROVISIONER, SHARED_2_PROVISIONER, RETRY_PLUGIN)
        and step.get("name") not in offloaded
    ]
    prefix = [
        step["name"] for step in worker["steps"]
        if step.get("if") in ("matrix.group == 'shared'", "matrix.group == 'shared-2'", "matrix.group == 'shared-middle'", "matrix.group == 'shared-middle-2'")
        and step.get("name") not in (MIDDLE_PROVISIONER, SECOND_MIDDLE_PROVISIONER, SHARED_2_PROVISIONER)
        and step.get("name") not in offloaded
    ]
    boundary = original_shared.index(TAIL_FIRST_GATE)
    assert prefix == original_shared[:boundary]
    assert [step["name"] for step in tail[1:]] == original_shared[boundary:]
    _validate_tail_provisioner(tail[0], provisioner_source)
    fixture = next(
        node for node in ast.parse(fixture_source).body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "pg_session"
    )
    calls = {
        ast.unparse(node.args[0]): node.lineno for node in ast.walk(fixture)
        if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("run_sync")
        and node.args
    }
    yielded = next(node.lineno for node in ast.walk(fixture) if isinstance(node, ast.Yield))
    assert calls["Base.metadata.drop_all"] < calls["Base.metadata.create_all"] < yielded
    assert "import app.models.models" in ast.unparse(fixture)
    assert "DROP TABLE IF EXISTS container_corrections" in ast.unparse(fixture)


def _tail_fixture_source():
    return (ROOT / "backend/tests/integration/test_container_assembly_real_postgres.py").read_text()


def test_fresh_tail_provisions_the_extension_before_its_full_schema_reset():
    jobs, _ = _inputs()
    _validate_fresh_tail(jobs["database-integration"], _tail_fixture_source())


@pytest.mark.parametrize(
    "mutation", ["wrong_group", "late_provisioner", "missing_reset", "missing_extension",
                 "split_tail", "wrong_url", "swallowed_error"]
)
def test_fresh_tail_guard_rejects_broken_provisioning(mutation):
    jobs, _ = _inputs()
    worker = jobs["database-integration"]
    steps = worker["steps"]
    provisioner = next(s for s in steps if s.get("name") == TAIL_PROVISIONER)
    source = _tail_fixture_source()
    provisioner_source = (
        PROVISION_PG_TRGM_SCRIPT.read_text()
        if provisioner["run"].strip() == PROVISION_PG_TRGM_CMD
        else provisioner["run"]
    )
    if mutation == "wrong_group":
        provisioner["if"] = "matrix.group == 'shared'"
    elif mutation == "late_provisioner":
        steps.remove(provisioner)
        first = next(i for i, s in enumerate(steps) if s.get("name") == TAIL_FIRST_GATE)
        steps.insert(first + 1, provisioner)
    elif mutation == "missing_reset":
        source = source.replace("await conn.run_sync(Base.metadata.drop_all)", "pass")
    elif mutation == "missing_extension":
        provisioner_source = provisioner_source.replace("CREATE EXTENSION IF NOT EXISTS pg_trgm", "SELECT 1")
    elif mutation == "split_tail":
        next(s for s in steps if s.get("name", "").startswith("#9653 "))["if"] = "matrix.group == 'shared'"
    elif mutation == "wrong_url":
        provisioner_source = provisioner_source.replace("SEARCH_TEST_DATABASE_URL", "OTHER_DATABASE_URL")
    else:
        provisioner_source = provisioner_source.replace(
            "    finally:", "    except Exception:\n        pass\n    finally:"
        )
    if provisioner["run"].strip() != PROVISION_PG_TRGM_CMD:
        provisioner["run"] = provisioner_source
        provisioner_source = None
    with pytest.raises((AssertionError, KeyError)):
        _validate_fresh_tail(worker, source, provisioner_source=provisioner_source)


REUSE_GUARD = "needs.change-scope.outputs.reuse != 'true'"
REUSE_SUFFIX = " && " + REUSE_GUARD
RECEIPT = "Reused exact-commit test evidence"


def _normalize_failure_continuation(worker):
    """Validate the exact continuation wrapper before the original reuse grammar."""
    normalized = copy.deepcopy(worker)
    steps = normalized["steps"]
    summaries = [s for s in steps if s.get("id") == "database_integration_summary"]
    assert len(summaries) == 1 and steps[-1] is summaries[0]
    summary = summaries[0]
    assert set(summary) == {"id", "name", "if", "continue-on-error", "env", "run"}
    assert summary.get("name") == "Summarize database integration failures"
    assert summary.get("if") == "${{ !cancelled() }}"
    assert summary.get("continue-on-error") is True
    assert summary.get("env") == {
        "STEP_RESULTS": "${{ toJSON(steps) }}",
        "INTEGRATION_GROUP": "${{ matrix.group }}",
    }
    assert "GITHUB_STEP_SUMMARY" in summary["run"]
    assert all(token not in summary["run"] for token in (
        "pytest", "tests/", "GITHUB_ENV", "DATABASE_URL", "REDIS_URL",
    )), "diagnostic summary cannot conceal an execution unit"
    steps.pop()
    for step in steps:
        match = re.fullmatch(r"\$\{\{ !cancelled\(\) && \((.+)\) \}\}", step.get("if", ""))
        assert match, "missing or widened failure-continuation guard"
        assert not step.get("continue-on-error", False), "test failures must still fail the job"
        step["if"] = match.group(1)
    return normalized


def _normalize_reuse_worker(worker):
    """Validate the entire raw reuse boundary before reading original group rules.

    Strip only the reviewed exact suffix. Existing assignment, chain, reset,
    consumer and mutation assertions below continue to see their original
    conditions; the receipt is never an execution unit.
    """
    normalized = copy.deepcopy(worker)
    steps = normalized["steps"]
    assert len(steps) >= 5
    assert sum(step.get("name") == RECEIPT for step in steps) == 1
    assert steps[0].get("name") == RECEIPT
    receipt = steps[0]
    assert receipt.get("if") == "needs.change-scope.outputs.reuse == 'true'"
    assert "uses" not in receipt
    command = receipt["run"]
    assert all(forbidden not in command for forbidden in (
        "tests/", "pytest", "GITHUB_ENV", "DATABASE_URL", "REDIS_URL", "postgres:", "postgresql", "redis://"
    )), "receipt cannot execute tests or write database/runtime environment"
    assert [step.get("uses", step.get("name")) for step in steps[:5]] == [
        RECEIPT, "actions/checkout@v6", "actions/setup-python@v7", "Install dependencies",
        "Verify the gate is actually armed",
    ]
    assert all(step.get("if") == REUSE_GUARD for step in steps[1:5])
    for step in steps[5:]:
        condition = step.get("if", "")
        assert condition.endswith(REUSE_SUFFIX), "each unit/provisioner requires exact reuse conjunct"
        original = condition[:-len(REUSE_SUFFIX)]
        assert original in [f"matrix.group == '{group}'" for group in worker["strategy"]["matrix"]["group"]], "no widened or different unit condition"
        step["if"] = original
    return normalized


def _inputs():
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    jobs["database-integration"] = _normalize_reuse_worker(
        _normalize_failure_continuation(jobs["database-integration"]))
    return jobs, json.loads(MANIFEST.read_text())


def _offloaded_fixture_source():
    return (ROOT / "backend/tests/integration/test_search_team_plus_competition_pg_10024.py").read_text()


def _validate_offloaded_reset(worker, source):
    offloaded = _offloaded_suffix(worker)
    selected = [s for s in worker["steps"] if s.get("name") in offloaded]
    assert "tests/integration/test_search_team_plus_competition_pg_10024.py" in selected[0]["run"]
    tree = ast.parse(source)
    fixture = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "maker")
    register = next(n.lineno for n in fixture.body if isinstance(n, ast.Import)
                    and any(a.name == "app.models.models" for a in n.names))
    calls = [n for n in ast.walk(fixture) if isinstance(n, ast.Call)]
    engine = next(n for n in calls if ast.unparse(n.func) == "create_async_engine")
    assert ast.unparse(engine.args[0]) == "DB_URL"
    binding = next(n for n in tree.body if isinstance(n, ast.Assign)
                   and any(isinstance(t, ast.Name) and t.id == "DB_URL" for t in n.targets))
    assert ast.unparse(binding.value) == "os.environ.get('SEARCH_TEST_DATABASE_URL')"
    reset_calls = [n for n in calls if ast.unparse(n.func) == "conn.run_sync" and n.args]
    for call in reset_calls:
        if ast.unparse(call.args[0]) in ("Base.metadata.drop_all", "Base.metadata.create_all"):
            assert len(call.args) == 1 and not call.keywords, "full metadata reset required"
    reset = {ast.unparse(n.args[0]): n.lineno for n in reset_calls}
    extension = next(n.lineno for n in calls if ast.unparse(n.func) == "text"
                     and n.args and isinstance(n.args[0], ast.Constant)
                     and n.args[0].value == "CREATE EXTENSION IF NOT EXISTS pg_trgm")
    yielded = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Yield))
    assert register < extension < reset["Base.metadata.drop_all"] < reset["Base.metadata.create_all"] < yielded
    route = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "search")
    assert "maker" in [a.arg for a in route.args.args]


def test_offloaded_chain_starts_with_a_full_registered_schema_and_extension_reset():
    jobs, _ = _inputs()
    _validate_offloaded_reset(jobs["database-integration"], _offloaded_fixture_source())


@pytest.mark.parametrize("mutation", ["split_chain", "missing_unit", "missing_reset",
                                     "missing_extension", "missing_registration", "wrong_url",
                                     "limited_drop", "limited_create"])
def test_offloaded_boundary_refuses_unsafe_assignment_or_fixture(mutation):
    jobs, _ = _inputs()
    worker = jobs["database-integration"]
    source = _offloaded_fixture_source()
    if mutation == "split_chain":
        next(s for s in worker["steps"] if s.get("name", "").startswith("#9947 "))["if"] = "matrix.group == 'shared-tail'"
    elif mutation == "missing_unit":
        worker["steps"] = [s for s in worker["steps"] if not s.get("name", "").startswith("#9947 ")]
    elif mutation == "missing_reset":
        source = source.replace("await conn.run_sync(Base.metadata.drop_all)", "pass")
    elif mutation == "missing_extension":
        source = source.replace("CREATE EXTENSION IF NOT EXISTS pg_trgm", "SELECT 1")
    elif mutation == "missing_registration":
        source = source.replace("import app.models.models", "import os")
    elif mutation in ("limited_drop", "limited_create"):
        operation = "drop_all" if mutation == "limited_drop" else "create_all"
        source = source.replace(f"conn.run_sync(Base.metadata.{operation})",
                                f"conn.run_sync(Base.metadata.{operation}, tables=[])")
    else:
        source = source.replace('os.environ.get("SEARCH_TEST_DATABASE_URL")', 'os.environ.get("OTHER_DATABASE_URL")')
    with pytest.raises((AssertionError, KeyError, StopIteration)):
        _validate_offloaded_reset(worker, source)


def _validate_assignments(worker, manifest):
    groups = worker["strategy"]["matrix"]["group"]
    assert set(groups) == set(manifest)
    assert len(groups) == len(set(groups))
    steps = worker["steps"][5:]
    names = [s["name"] for s in steps]
    expected = [name for group in groups for name in manifest[group]]
    assert len(expected) == len(set(expected)), "duplicate assignment"
    assert Counter(names) == Counter(expected), "missing or extra execution unit"
    assert len(names) == len(set(names)), "duplicate execution unit"
    for group in groups:
        selected = [s["name"] for s in steps if s.get("if") == f"matrix.group == '{group}'"]
        assert selected == manifest[group], "assignment/order changed or unit would not run"


def test_each_execution_unit_runs_once_in_manifest_order():
    jobs, manifest = _inputs()
    _validate_assignments(jobs["database-integration"], manifest)


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "unassigned", "unknown_group"])
def test_incomplete_or_duplicate_dispatch_is_rejected(mutation):
    jobs, manifest = _inputs()
    worker = jobs["database-integration"]
    if mutation == "missing":
        worker["steps"].pop()
    elif mutation == "duplicate":
        manifest["shared"].append(manifest["isolated"][0])
    elif mutation == "unassigned":
        worker["steps"][5].pop("if")
    else:
        worker["steps"][5]["if"] = "matrix.group == 'typo'"
    with pytest.raises(AssertionError):
        _validate_assignments(worker, manifest)


def test_common_setup_services_and_intentional_scope_skip():
    jobs, _ = _inputs()
    worker = jobs["database-integration"]
    assert worker["needs"] == "change-scope"
    # #10708: skipped on a pure-ios/ PR too; native-backend-readers covers it.
    # #412: D: skipped on draft PRs too (runs on ready_for_review and after).
    assert worker["if"] == "needs.change-scope.outputs.scope != 'frontend' && needs.change-scope.outputs.scope != 'native' && needs.change-scope.outputs.live != 'true' && !(github.event_name == 'pull_request' && (github.event.pull_request.draft || needs.change-scope.outputs.run_db_groups != 'true')) && !(github.event_name == 'push' && github.ref == 'refs/heads/master' && needs.change-scope.outputs.superseded == 'true')"
    assert worker["strategy"]["fail-fast"] is False
    assert worker["strategy"]["matrix"]["group"] == ["shared", "shared-2", "shared-middle", "shared-middle-2", "shared-tail", "isolated", "isolated-2", "shared-suffix", "shared-tail-2", "shared-tail-3"]
    assert worker["services"]["postgres"]["image"] == "ghcr.io/alexander-bain/bainluck/postgres:15"
    assert worker["services"]["postgres"]["env"]["POSTGRES_DB"] == "bl_searchtest"
    assert worker["services"]["redis"]["ports"] == ["56379:6379"]
    assert "REDIS_URL" not in worker["env"]  # Only named history steps use Redis.
    assert worker["env"]["DATABASE_URL"] == worker["env"]["SEARCH_TEST_DATABASE_URL"]
    assert worker["defaults"]["run"]["working-directory"] == "backend"
    assert [s.get("uses", s.get("name")) for s in worker["steps"][:5]] == [
        RECEIPT, "actions/checkout@v6", "actions/setup-python@v7", "Install dependencies",
        "Verify the gate is actually armed",
    ]
    assert all(s.get("if") == REUSE_GUARD for s in worker["steps"][1:5])


def test_disposable_consumers_keep_their_provisioner_on_the_same_runner():
    jobs, _ = _inputs()
    steps = jobs["database-integration"]["steps"]
    # Generic history is deliberately one chain: all three consumers use its
    # nonce, scratch Postgres, and Redis. WS suspended uses WS slate's DB.
    chains = [
        ("bl_blend_deadlock_837", ["test_live_blend_stamp_deadlock_pg_837.py",
          "test_kalshi_price_lock_budget_pg_10661.py",
          "test_kalshi_live_beside_inflight_nonlive_10090_pg.py"]),
        ("bl_movement_accept_4079", ["test_numeric_movement_fields_4079_amended_real_postgres.py"]),
        ("bl_timeline_route_7284", ["test_the_timeline_route_loads_on_a_real_session_7284.py"]),
        ("bl_generic_history_7351", ["test_generic_market_history_7351_real_pg_redis.py",
          "test_supported_history_survives_display_selection_8000_real_pg_redis.py",
          "test_phone_history_detail_7547_real_pg_redis.py"]),
        ("bl_nascar_print_7548", ["test_polymarket_trade_print_7548_real_pg.py"]),
        ("bl_canonical_own_7594", ["test_7594_canonical_ownership_pg.py"]),
        ("bl_delay_contract_7617", ["test_a_delay_is_not_silence_pg_7617.py",
          "test_a_withdrawn_listing_is_not_a_start_pg_8755.py",
          "test_a_venue_stamp_later_session_pg_9588.py",
          "test_espn_pass_survives_one_failed_statement_pg_8796.py",
          "test_espn_pass_releases_rows_pg_9049.py",
          "test_settled_box_pass_survives_one_refused_box_pg_9713.py",
          "test_certain_postseason_playoff_pg_9602.py",
          "test_live_box_pass_survives_one_failed_write_pg_8913.py",
          "test_live_box_pass_reaches_every_fetchable_game_pg_9067.py"]),
        ("bl_evidence_collapse_7878", ["test_winprob_evidence_collapse_pg_7878.py"]),
        ("bl_ws_slate_837", ["test_ws_slate_age_floor_pg_837.py",
          "test_ws_slate_suspended_open_market_pg_9484.py"]),
    ]
    for database, consumers in chains:
        provisions = [(i, s) for i, s in enumerate(steps)
                      if f'DB = "{database}"' in s.get("run", "")]
        assert len(provisions) == 1
        provision_index, provision = provisions[0]
        assert '"$GITHUB_ENV"' in provision["run"]
        for consumer in consumers:
            matches = [(i, s) for i, s in enumerate(steps)
                       if f"tests/integration/{consumer}" in s.get("run", "")]
            assert len(matches) == 1
            index, step = matches[0]
            assert provision_index < index
            assert provision["if"] == step["if"]
            assert provision["if"] in ("matrix.group == 'isolated'", "matrix.group == 'isolated-2'")


def _env_group_splits(steps):
    """Steps reading a `$GITHUB_ENV` variable that no earlier step in their group wrote.

    The curated chain list above is exactly what missed #8755 and five more: they
    reuse the #7617 database through its variable (two of them through a fixture
    imported from #8796), never naming the database, so the split ran them on a
    runner without it and every one skipped. Derived here instead: the variables
    each provisioner writes, and every consumer whose step, test file, or the
    `tests.integration` modules that file imports mention one.
    """
    provisioners = {}
    for i, step in enumerate(steps):
        run = step.get("run", "")
        if "$GITHUB_ENV" in run:
            for var in set(re.findall(r'"([A-Z][A-Z0-9_]*)=', run)) | set(
                    re.findall(r'echo\s+"?([A-Z][A-Z0-9_]*)=', run)):
                provisioners.setdefault(var, []).append((i, step.get("if")))
    assert "DELAY_CONTRACT_DATABASE_URL" in provisioners  # the scan still sees the #7617 write
    splits = []
    for i, step in enumerate(steps):
        text = step.get("run", "")
        for rel in re.findall(r"tests/integration/[\w./-]+\.py", step.get("run", "")):
            source = (ROOT / "backend" / rel).read_text()
            text += source
            for module in re.findall(r"from tests\.integration\.(\w+) import", source):
                text += (ROOT / "backend/tests/integration" / f"{module}.py").read_text()
        for var, writers in provisioners.items():
            if var in text and not any(w <= i and group == step.get("if") for w, group in writers):
                splits.append((step.get("name"), var))
    return splits


def test_every_env_consumer_runs_after_its_provisioner_in_the_same_group():
    jobs, _ = _inputs()
    assert _env_group_splits(jobs["database-integration"]["steps"]) == []


def test_env_split_guard_catches_the_8755_split():
    """Mutant: #8755 back in `shared`, as first offered — the guard must name it."""
    jobs, _ = _inputs()
    steps = jobs["database-integration"]["steps"]
    step = next(s for s in steps if s.get("name", "").startswith("#8755 "))
    step["if"] = "matrix.group == 'shared'"
    assert _env_group_splits(steps) == [(step["name"], "DELAY_CONTRACT_DATABASE_URL")]


def test_required_aggregate_runs_after_failure_and_deploy_still_depends_on_it():
    jobs, _ = _inputs()
    aggregate = jobs["search-recall"]
    assert "strategy" not in aggregate and "name" not in aggregate
    assert aggregate["needs"] == ["change-scope", "database-integration", "backend-tests"]
    assert aggregate["if"] == (
        "${{ !cancelled() && !contains(github.event.pull_request.labels.*.name, 'eval-candidate') "
        "&& needs.change-scope.outputs.scope != 'frontend' && needs.change-scope.outputs.scope != 'native' "
        "&& needs.change-scope.outputs.live != 'true' && !(github.event_name == 'pull_request' && "
        "(github.event.pull_request.draft || needs.change-scope.outputs.run_db_groups != 'true')) && "
        "!(github.event_name == 'push' && "
        "github.ref == 'refs/heads/master' && (needs.backend-tests.result == 'cancelled' || "
        "needs.database-integration.result == 'cancelled' || needs.backend-tests.result == 'skipped' || "
        "needs.change-scope.outputs.superseded == 'true')) }}"
    )
    # Fable, Wed Nov 18 (+ Ruling 394b): deploy-after-full depends on every integration group
    # directly (a matrix need is met only when all groups succeed).
    assert "database-integration" in jobs["deploy-after-full"]["needs"]
    assert "search-recall" not in jobs["deploy-after-full"]["needs"]
    assert "needs.database-integration.result == 'success'" in jobs["deploy-after-full"]["if"]
    assert "continue-on-error" not in aggregate
    assert "continue-on-error" not in jobs["database-integration"]
    step = aggregate["steps"][0]
    assert step["env"] == {
        "SCOPE_RESULT": "${{ needs.change-scope.result }}",
        "INTEGRATION_RESULT": "${{ needs.database-integration.result }}",
    }
    assert "if" not in step and "continue-on-error" not in step


@pytest.mark.parametrize("scope_result", ["success", "failure", "cancelled", "skipped", ""])
@pytest.mark.parametrize("integration_result", ["success", "failure", "cancelled", "skipped", ""])
def test_actual_aggregate_command_only_accepts_completed_success(scope_result, integration_result):
    jobs, _ = _inputs()
    command = jobs["search-recall"]["steps"][0]["run"]
    result = subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", command],
        env={**os.environ, "SCOPE_RESULT": scope_result, "INTEGRATION_RESULT": integration_result},
        capture_output=True, text=True, check=False,
    )
    assert (result.returncode == 0) == (scope_result == integration_result == "success")


def _validate_fresh_middle(worker, fixture_source):
    offloaded = _offloaded_suffix(worker)
    chain = [s for s in worker["steps"]
             if s.get("if") in ("matrix.group == 'shared'", "matrix.group == 'shared-2'", "matrix.group == 'shared-middle'", "matrix.group == 'shared-middle-2'")
             and s.get("name") not in (SHARED_2_PROVISIONER, MIDDLE_PROVISIONER, SECOND_MIDDLE_PROVISIONER) and s.get("name") not in offloaded]
    prefix = [s["name"] for s in worker["steps"] if s.get("if") in ("matrix.group == 'shared'", "matrix.group == 'shared-2'") and s.get("name") != SHARED_2_PROVISIONER and s.get("name") not in offloaded]
    middle = [s for s in worker["steps"] if s.get("if") in ("matrix.group == 'shared-middle'", "matrix.group == 'shared-middle-2'") and s.get("name") != SECOND_MIDDLE_PROVISIONER]
    boundary = next(i for i, s in enumerate(chain) if s["name"] == MIDDLE_FIRST_GATE)
    assert prefix == [s["name"] for s in chain[:boundary]]
    assert [s["name"] for s in middle[:2]] == [MIDDLE_PROVISIONER, MIDDLE_FIRST_GATE]
    assert [s["name"] for s in middle[1:]] == [s["name"] for s in chain[boundary:]]
    _validate_tail_provisioner(middle[0])
    fixture = next(n for n in ast.parse(fixture_source).body
                   if isinstance(n, ast.AsyncFunctionDef) and n.name == "pg_engine")
    calls = {ast.unparse(n.args[0]): n.lineno for n in ast.walk(fixture)
             if isinstance(n, ast.Call) and ast.unparse(n.func).endswith("run_sync") and n.args}
    yielded = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Yield))
    assert calls["Base.metadata.drop_all"] < calls["Base.metadata.create_all"] < yielded
    assert "import app.models.models" in ast.unparse(fixture)


def _middle_fixture_source():
    return (ROOT / "backend/tests/integration/test_polymarket_leg_resolution_date_8466_pg.py").read_text()


def test_middle_runner_starts_with_extension_and_full_registered_schema_reset():
    jobs, _ = _inputs()
    _validate_fresh_middle(jobs["database-integration"], _middle_fixture_source())


@pytest.mark.parametrize("mutation", ["missing_reset", "missing_extension", "wrong_url", "late_provisioner", "split_suffix"])
def test_middle_guard_rejects_broken_fresh_database_boundary(mutation):
    jobs, _ = _inputs()
    worker = jobs["database-integration"]
    source = _middle_fixture_source()
    provisioner = next(s for s in worker["steps"] if s.get("name") == MIDDLE_PROVISIONER)
    if mutation == "missing_reset":
        source = source.replace("await conn.run_sync(Base.metadata.drop_all)", "pass")
    elif mutation == "missing_extension":
        provisioner["run"] = provisioner["run"].replace("CREATE EXTENSION IF NOT EXISTS pg_trgm", "SELECT 1")
    elif mutation == "wrong_url":
        provisioner["run"] = provisioner["run"].replace("SEARCH_TEST_DATABASE_URL", "WRONG_DATABASE_URL")
    elif mutation == "late_provisioner":
        worker["steps"].remove(provisioner)
        index = next(i for i, s in enumerate(worker["steps"]) if s.get("name") == MIDDLE_FIRST_GATE)
        worker["steps"].insert(index + 1, provisioner)
    else:
        next(s for s in worker["steps"] if s.get("name", "").startswith("#8935 "))["if"] = "matrix.group == 'shared'"
    with pytest.raises((AssertionError, KeyError)):
        _validate_fresh_middle(worker, source)


@pytest.mark.parametrize("mutation", [
    "unit_missing_conjunct", "unit_or_conjunct", "unit_inverted_conjunct", "unit_scope_conjunct",
    "unit_widened_prefix", "receipt_missing", "receipt_duplicated", "receipt_moved",
    "receipt_inverted", "receipt_tests", "receipt_pytest", "receipt_env_write", "receipt_database_url", "receipt_literal_database_url",
    "setup_missing_guard",
])
def test_reuse_representation_refuses_lost_or_widened_guards(mutation):
    worker = _normalize_failure_continuation(
        yaml.safe_load(WORKFLOW.read_text())["jobs"]["database-integration"])
    unit = next(step for step in worker["steps"] if step.get("if") == "matrix.group == 'isolated'" + REUSE_SUFFIX)
    if mutation == "unit_missing_conjunct":
        unit["if"] = unit["if"].removesuffix(REUSE_SUFFIX)
    elif mutation == "unit_or_conjunct":
        unit["if"] = unit["if"].replace(REUSE_SUFFIX, " || " + REUSE_GUARD)
    elif mutation == "unit_inverted_conjunct":
        unit["if"] = unit["if"].replace("reuse != 'true'", "reuse == 'true'")
    elif mutation == "unit_scope_conjunct":
        unit["if"] = unit["if"].replace("outputs.reuse", "outputs.scope")
    elif mutation == "unit_widened_prefix":
        unit["if"] = unit["if"].replace("matrix.group == 'isolated'", "matrix.group == 'isolated' || true")
    elif mutation == "receipt_missing":
        worker["steps"].pop(0)
    elif mutation == "receipt_duplicated":
        worker["steps"].insert(1, copy.deepcopy(worker["steps"][0]))
    elif mutation == "receipt_moved":
        worker["steps"].insert(1, worker["steps"].pop(0))
    elif mutation == "receipt_inverted":
        worker["steps"][0]["if"] = REUSE_GUARD
    elif mutation == "receipt_tests":
        worker["steps"][0]["run"] = "python tests/integration/example.py"
    elif mutation == "receipt_pytest":
        worker["steps"][0]["run"] = "python -m pytest"
    elif mutation == "receipt_env_write":
        worker["steps"][0]["run"] = 'echo "X=1" >> "$GITHUB_ENV"'
    elif mutation == "receipt_database_url":
        worker["steps"][0]["run"] = 'echo "$DATABASE_URL"'
    elif mutation == "receipt_literal_database_url":
        worker["steps"][0]["run"] = 'echo "postgresql+asyncpg://localhost/test"'
    else:
        worker["steps"][1].pop("if")
    with pytest.raises(AssertionError):
        _normalize_reuse_worker(worker)


@pytest.mark.parametrize("mutation", ["missing_guard", "widened_guard", "missing_summary", "hidden_test"])
def test_failure_continuation_refuses_missing_guards_or_hidden_tests(mutation):
    worker = yaml.safe_load(WORKFLOW.read_text())["jobs"]["database-integration"]
    unit = next(step for step in worker["steps"] if "pytest" in step.get("run", ""))
    if mutation == "missing_guard":
        unit["if"] = re.fullmatch(r"\$\{\{ !cancelled\(\) && \((.+)\) \}\}", unit["if"]).group(1)
    elif mutation == "widened_guard":
        unit["if"] = unit["if"].replace("!cancelled() &&", "!cancelled() ||", 1)
    elif mutation == "missing_summary":
        worker["steps"].pop()
    else:
        worker["steps"][-1]["run"] += "\npython -m pytest tests/hidden.py\n"
    with pytest.raises(AssertionError):
        _normalize_failure_continuation(worker)


def test_receipt_values_are_environment_data_never_interpolated_shell():
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    for name in ("backend-tests", "database-integration", "shard-completeness", "frontend-build"):
        receipt = next(step for step in jobs[name]["steps"] if step.get("name") == RECEIPT)
        assert receipt["name"] == RECEIPT
        assert "${{" not in receipt["run"]
        assert receipt["env"] == {
            "REUSE_RUN": "${{ needs.change-scope.outputs.reuse_run }}",
            "REUSE_ATTEMPT": "${{ needs.change-scope.outputs.reuse_attempt }}",
            "REUSE_HEAD": "${{ needs.change-scope.outputs.reuse_head }}",
            "REUSE_BASE": "${{ needs.change-scope.outputs.reuse_base }}",
        }


# Fable, Wed Nov 18: shared-tail took 20-24 minutes, 3-6 more than any backend shard,
# so it splits in two at a full schema reset. Everything from #4586 on runs on its own
# runner, in the same order, after the same pg_trgm provisioning and 55-A plugin.
SECOND_TAIL_BOUNDARY = "#4586 restore compare-and-swap (real Postgres)"
SECOND_TAIL_PLUGIN = RETRY_PLUGIN.replace("shared tail ", "shared tail 2 ")
SECOND_TAIL_PROVISIONER = TAIL_PROVISIONER.replace("shared tail ", "shared tail 2 ")
SECOND_TAIL_UPLOAD = "#12252 shared tail 2 — upload this attempt's 55-A retries for the flake sentinel"


def _second_tail_fixture_source():
    return (ROOT / "backend/tests/integration/test_restore_4586_manifest_cas_pg.py").read_text()


def _validate_second_tail(worker, fixture_source):
    steps = worker["steps"]
    names = [s.get("name") for s in steps]
    first = [s for s in steps if s.get("if") == "matrix.group == 'shared-tail'"]
    second = [s for s in steps if s.get("if") == "matrix.group == 'shared-tail-2'"]
    assert [s["name"] for s in second[:3]] == [SECOND_TAIL_PLUGIN, SECOND_TAIL_PROVISIONER, SECOND_TAIL_BOUNDARY]
    assert second[-1]["name"] == SECOND_TAIL_UPLOAD
    # The same plugin bytes and the same provisioner as the first tail runner.
    assert second[0]["run"] == next(s for s in first if s["name"] == RETRY_PLUGIN)["run"]
    assert second[1]["run"] == next(s for s in first if s["name"] == TAIL_PROVISIONER)["run"]
    _validate_tail_provisioner(second[1])
    # One chain cut in two: every test step of the second runner comes after every test step
    # of the first, in the original file order, so neither runner's order changed.
    setup = {RETRY_PLUGIN, TAIL_PROVISIONER, SECOND_TAIL_PLUGIN, SECOND_TAIL_PROVISIONER, SECOND_TAIL_UPLOAD,
             "#12252 shared tail — upload this attempt's 55-A retries for the flake sentinel"}

    def tests(group_steps):
        return [names.index(s["name"]) for s in group_steps if s["name"] not in setup]
    a, b = tests(first), tests(second)
    assert a and b and max(a) < min(b)
    assert names[min(b)] == SECOND_TAIL_BOUNDARY
    # Nothing between the two halves belongs to the tail chain at all.
    between = [s for s in steps[max(a) + 1:min(b)] if "shared-tail" in str(s.get("if"))]
    assert [s["name"] for s in between] == [SECOND_TAIL_PLUGIN, SECOND_TAIL_PROVISIONER]
    assert "tests/integration/test_restore_4586_manifest_cas_pg.py" in second[2]["run"]
    # The boundary file starts each test from the full registered schema: it registers every
    # model, drops the two backup tables that are not in Base.metadata, then drop_all and
    # create_all (no table subset) before the test gets the engine.
    tree = ast.parse(fixture_source)
    fixture = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "pg_engine")
    register = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Import)
                    and any(a.name == "app.models.models" for a in n.names))
    resets = {ast.unparse(n.args[0]): n for n in ast.walk(fixture) if isinstance(n, ast.Call)
              and ast.unparse(n.func).endswith("run_sync") and n.args}
    drop, create = resets["Base.metadata.drop_all"], resets["Base.metadata.create_all"]
    assert not drop.keywords and not create.keywords and len(drop.args) == len(create.args) == 1
    yielded = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Yield))
    assert register < drop.lineno < create.lineno < yielded
    engine = next(n for n in ast.walk(fixture) if isinstance(n, ast.Call)
                  and ast.unparse(n.func) == "create_async_engine")
    assert ast.unparse(engine.args[0]) == "DB_URL"
    assert 'os.environ.get("SEARCH_TEST_DATABASE_URL")' in fixture_source


def test_the_second_tail_runner_starts_at_a_full_reset_and_keeps_the_chain_order():
    jobs, _ = _inputs()
    _validate_second_tail(jobs["database-integration"], _second_tail_fixture_source())


@pytest.mark.parametrize("mutation", ["early_step_moved", "late_step_back", "no_provisioner", "no_plugin",
                                     "different_plugin", "missing_reset", "limited_create", "reset_after_yield",
                                     "missing_registration", "boundary_moved"])
def test_the_second_tail_boundary_refuses_unsafe_assignment_or_fixture(mutation):
    jobs, _ = _inputs()
    worker = jobs["database-integration"]
    source = _second_tail_fixture_source()
    steps = worker["steps"]
    by = {s.get("name"): s for s in steps}
    if mutation == "early_step_moved":    # a step before the reset joins the second runner
        by["#4482 a task's query budget survives the pool (real Postgres)"]["if"] = "matrix.group == 'shared-tail-2'"
    elif mutation == "late_step_back":    # a step after the reset stays on the first runner
        by["#678 account deletion actually deletes (real Postgres)"]["if"] = "matrix.group == 'shared-tail'"
    elif mutation == "no_provisioner":
        worker["steps"] = [s for s in steps if s.get("name") != SECOND_TAIL_PROVISIONER]
    elif mutation == "no_plugin":
        worker["steps"] = [s for s in steps if s.get("name") != SECOND_TAIL_PLUGIN]
    elif mutation == "different_plugin":
        by[SECOND_TAIL_PLUGIN]["run"] = "bash ../.github/scripts/other-plugin.sh"
    elif mutation == "missing_reset":
        source = source.replace("await conn.run_sync(Base.metadata.drop_all)", "pass")
    elif mutation == "limited_create":
        source = source.replace("conn.run_sync(Base.metadata.create_all)",
                                "conn.run_sync(Base.metadata.create_all, tables=[])")
    elif mutation == "reset_after_yield":
        source = source.replace("    yield engine\n", "    yield engine\n    async with engine.begin() as conn:\n"
                                "        await conn.run_sync(Base.metadata.drop_all)\n", 1)
        source = source.replace("        await conn.run_sync(Base.metadata.drop_all)\n        await conn.run_sync"
                                "(Base.metadata.create_all)\n", "        await conn.run_sync(Base.metadata.create_all)\n", 1)
    elif mutation == "missing_registration":
        source = source.replace("import app.models.models", "import os")
    else:                                  # the second runner starts one step later
        by[SECOND_TAIL_BOUNDARY]["if"] = "matrix.group == 'shared-tail'"
    with pytest.raises((AssertionError, KeyError, StopIteration, ValueError)):
        _validate_second_tail(worker, source)


THIRD_TAIL_BOUNDARY = "#1927 a negative rank term never excludes, at the route (real Postgres)"
THIRD_TAIL_PLUGIN = RETRY_PLUGIN.replace("shared tail ", "shared tail 3 ")
THIRD_TAIL_PROVISIONER = TAIL_PROVISIONER.replace("shared tail ", "shared tail 3 ")
THIRD_TAIL_UPLOAD = "#12252 shared tail 3 — upload this attempt's 55-A retries for the flake sentinel"


def _third_tail_fixture_source():
    return (ROOT / "backend/tests/integration/test_feed_negative_rank_keeps_discover_eligibility_1927a_pg.py").read_text()


def _validate_third_tail(worker, fixture_source):
    steps = worker["steps"]
    names = [s.get("name") for s in steps]
    second = [s for s in steps if s.get("if") == "matrix.group == 'shared-tail-2'"]
    third = [s for s in steps if s.get("if") == "matrix.group == 'shared-tail-3'"]
    assert [s["name"] for s in third[:3]] == [THIRD_TAIL_PLUGIN, THIRD_TAIL_PROVISIONER, THIRD_TAIL_BOUNDARY]
    assert third[-1]["name"] == THIRD_TAIL_UPLOAD
    assert third[0]["run"] == next(s for s in second if s["name"] == SECOND_TAIL_PLUGIN)["run"]
    assert third[1]["run"] == next(s for s in second if s["name"] == SECOND_TAIL_PROVISIONER)["run"]
    _validate_tail_provisioner(third[1])
    setup = {
        SECOND_TAIL_PLUGIN, SECOND_TAIL_PROVISIONER, SECOND_TAIL_UPLOAD,
        THIRD_TAIL_PLUGIN, THIRD_TAIL_PROVISIONER, THIRD_TAIL_UPLOAD,
    }

    def tests(group_steps):
        return [names.index(s["name"]) for s in group_steps if s["name"] not in setup]
    b, c = tests(second), tests(third)
    assert b and c and max(b) < min(c)
    assert names[min(c)] == THIRD_TAIL_BOUNDARY
    between = [s for s in steps[max(b) + 1:min(c)] if "shared-tail" in str(s.get("if"))]
    assert [s["name"] for s in between] == [THIRD_TAIL_PLUGIN, THIRD_TAIL_PROVISIONER]
    assert "tests/integration/test_feed_negative_rank_keeps_discover_eligibility_1927a_pg.py" in third[2]["run"]
    tree = ast.parse(fixture_source)
    fixture = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "pg")
    register = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Import)
                    and any(a.name == "app.models.models" for a in n.names))
    resets = {ast.unparse(n.args[0]): n for n in ast.walk(fixture) if isinstance(n, ast.Call)
              and ast.unparse(n.func).endswith("run_sync") and n.args}
    drop, create = resets["Base.metadata.drop_all"], resets["Base.metadata.create_all"]
    assert not drop.keywords and not create.keywords and len(drop.args) == len(create.args) == 1
    yielded = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Yield))
    assert register < drop.lineno < create.lineno < yielded
    engine = next(n for n in ast.walk(fixture) if isinstance(n, ast.Call)
                  and ast.unparse(n.func) == "create_async_engine")
    assert ast.unparse(engine.args[0]) == "DB_URL"
    assert 'os.environ.get("SEARCH_TEST_DATABASE_URL")' in fixture_source


def test_the_third_tail_runner_starts_at_a_full_reset_and_keeps_the_chain_order():
    jobs, _ = _inputs()
    _validate_third_tail(jobs["database-integration"], _third_tail_fixture_source())


@pytest.mark.parametrize("mutation", ["early_step_moved", "late_step_back", "no_provisioner", "no_plugin",
                                     "different_plugin", "missing_reset", "limited_create", "reset_after_yield",
                                     "missing_registration", "boundary_moved"])
def test_the_third_tail_boundary_refuses_unsafe_assignment_or_fixture(mutation):
    jobs, _ = _inputs()
    worker = jobs["database-integration"]
    source = _third_tail_fixture_source()
    steps = worker["steps"]
    by = {s.get("name"): s for s in steps}
    if mutation == "early_step_moved":
        by["#6975 twin id sub-resources resolve like the detail route (real Postgres)"]["if"] = "matrix.group == 'shared-tail-3'"
    elif mutation == "late_step_back":
        by["#1927 swipes rank and never hide a sport, at the route (real Postgres)"]["if"] = "matrix.group == 'shared-tail-2'"
    elif mutation == "no_provisioner":
        worker["steps"] = [s for s in steps if s.get("name") != THIRD_TAIL_PROVISIONER]
    elif mutation == "no_plugin":
        worker["steps"] = [s for s in steps if s.get("name") != THIRD_TAIL_PLUGIN]
    elif mutation == "different_plugin":
        by[THIRD_TAIL_PLUGIN]["run"] = "bash ../.github/scripts/other-plugin.sh"
    elif mutation == "missing_reset":
        source = source.replace("await conn.run_sync(Base.metadata.drop_all)", "pass")
    elif mutation == "limited_create":
        source = source.replace("conn.run_sync(Base.metadata.create_all)",
                                "conn.run_sync(Base.metadata.create_all, tables=[])")
    elif mutation == "reset_after_yield":
        source = source.replace("    try:\n        yield maker\n", "    try:\n        yield maker\n        async with engine.begin() as conn:\n"
                                "            await conn.run_sync(Base.metadata.drop_all)\n", 1)
        source = source.replace("        await conn.run_sync(Base.metadata.drop_all)\n        await conn.run_sync"
                                "(Base.metadata.create_all)\n", "        await conn.run_sync(Base.metadata.create_all)\n", 1)
    elif mutation == "missing_registration":
        source = source.replace("import app.models.models", "import os")
    else:
        by[THIRD_TAIL_BOUNDARY]["if"] = "matrix.group == 'shared-tail-2'"
    with pytest.raises((AssertionError, KeyError, StopIteration, ValueError)):
        _validate_third_tail(worker, source)


def _second_middle_fixture_source():
    return (ROOT / "backend/tests/integration/test_polymarket_redate_atomicity_6073_pg.py").read_text()


def _validate_second_middle(worker, fixture_source):
    steps = worker["steps"]
    names = [s.get("name") for s in steps]
    first = [s for s in steps if s.get("if") == "matrix.group == 'shared-middle'"]
    second = [s for s in steps if s.get("if") == "matrix.group == 'shared-middle-2'"]
    assert [s["name"] for s in second[:2]] == [SECOND_MIDDLE_PROVISIONER, SECOND_MIDDLE_BOUNDARY]
    assert second[0]["run"] == next(s for s in first if s["name"] == MIDDLE_PROVISIONER)["run"]
    _validate_tail_provisioner(second[0])
    setup = {MIDDLE_PROVISIONER, SECOND_MIDDLE_PROVISIONER}
    a = [names.index(s["name"]) for s in first if s["name"] not in setup]
    b = [names.index(s["name"]) for s in second if s["name"] not in setup]
    assert a and b and max(a) < min(b)
    assert names[min(b)] == SECOND_MIDDLE_BOUNDARY
    between = [s for s in steps[max(a) + 1:min(b)] if "shared-middle" in str(s.get("if"))]
    assert [s["name"] for s in between] == [SECOND_MIDDLE_PROVISIONER]
    assert "tests/integration/test_polymarket_redate_atomicity_6073_pg.py" in second[1]["run"]
    tree = ast.parse(fixture_source)
    fixture = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "pg_engine")
    register = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Import)
                    and any(a.name == "app.models.models" for a in n.names))
    resets = {ast.unparse(n.args[0]): n for n in ast.walk(fixture) if isinstance(n, ast.Call)
              and ast.unparse(n.func).endswith("run_sync") and n.args}
    drop, create = resets["Base.metadata.drop_all"], resets["Base.metadata.create_all"]
    assert not drop.keywords and not create.keywords and len(drop.args) == len(create.args) == 1
    yielded = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Yield))
    assert register < drop.lineno < create.lineno < yielded
    engine = next(n for n in ast.walk(fixture) if isinstance(n, ast.Call)
                  and ast.unparse(n.func) == "create_async_engine")
    assert ast.unparse(engine.args[0]) == "DB_URL"
    assert 'os.environ.get("SEARCH_TEST_DATABASE_URL")' in fixture_source


def test_the_second_middle_runner_starts_at_a_full_reset_and_keeps_the_chain_order():
    jobs, _ = _inputs()
    _validate_second_middle(jobs["database-integration"], _second_middle_fixture_source())


@pytest.mark.parametrize("mutation", ["early_step_moved", "no_provisioner", "missing_reset", "boundary_moved"])
def test_the_second_middle_boundary_refuses_unsafe_assignment_or_fixture(mutation):
    jobs, _ = _inputs()
    worker = jobs["database-integration"]
    source = _second_middle_fixture_source()
    steps = worker["steps"]
    by = {s.get("name"): s for s in steps}
    if mutation == "early_step_moved":
        by["#5789 the #5621 repair cannot select a real game (real Postgres)"]["if"] = "matrix.group == 'shared-middle-2'"
    elif mutation == "no_provisioner":
        worker["steps"] = [s for s in steps if s.get("name") != SECOND_MIDDLE_PROVISIONER]
    elif mutation == "missing_reset":
        source = source.replace("await conn.run_sync(Base.metadata.drop_all)", "pass")
    else:
        by[SECOND_MIDDLE_BOUNDARY]["if"] = "matrix.group == 'shared-middle'"
    with pytest.raises((AssertionError, KeyError, StopIteration, ValueError)):
        _validate_second_middle(worker, source)


def _shared_2_fixture_source():
    return (ROOT / "backend/tests/integration/test_search_settled_day_over_lead_club_pg_9040.py").read_text()


def _validate_shared_2(worker, fixture_source, provisioner_source: str | None = None):
    steps = worker["steps"]
    names = [s.get("name") for s in steps]
    first = [s for s in steps if s.get("if") == "matrix.group == 'shared'"]
    second = [s for s in steps if s.get("if") == "matrix.group == 'shared-2'"]
    assert [s["name"] for s in second[:2]] == [SHARED_2_PROVISIONER, SHARED_2_BOUNDARY]
    _validate_tail_provisioner(second[0], provisioner_source)
    setup = {SHARED_2_PROVISIONER}
    a = [names.index(s["name"]) for s in first if s["name"] not in setup]
    b = [names.index(s["name"]) for s in second if s["name"] not in setup]
    assert a and b and max(a) < min(b)
    assert names[min(b)] == SHARED_2_BOUNDARY
    between = [s for s in steps[max(a) + 1:min(b)] if s.get("if") in ("matrix.group == 'shared'", "matrix.group == 'shared-2'")]
    assert [s["name"] for s in between] == [SHARED_2_PROVISIONER]
    assert "tests/integration/test_search_settled_day_over_lead_club_pg_9040.py" in second[1]["run"]
    tree = ast.parse(fixture_source)
    fixture = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef) and n.name == "maker")
    register = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Import)
                    and any(a.name == "app.models.models" for a in n.names))
    resets = {ast.unparse(n.args[0]): n for n in ast.walk(fixture) if isinstance(n, ast.Call)
              and ast.unparse(n.func).endswith("run_sync") and n.args}
    drop, create = resets["Base.metadata.drop_all"], resets["Base.metadata.create_all"]
    assert not drop.keywords and not create.keywords and len(drop.args) == len(create.args) == 1
    yielded = next(n.lineno for n in ast.walk(fixture) if isinstance(n, ast.Yield))
    assert register < drop.lineno < create.lineno < yielded
    engine = next(n for n in ast.walk(fixture) if isinstance(n, ast.Call)
                  and ast.unparse(n.func) == "create_async_engine")
    assert ast.unparse(engine.args[0]) == "DB_URL"
    assert 'os.environ.get("SEARCH_TEST_DATABASE_URL")' in fixture_source


def test_shared_2_runner_starts_at_a_full_reset_and_keeps_the_chain_order():
    jobs, _ = _inputs()
    _validate_shared_2(jobs["database-integration"], _shared_2_fixture_source())


@pytest.mark.parametrize(
    "mutation",
    ["early_step_moved", "late_step_back", "no_provisioner", "missing_extension", "missing_reset", "boundary_moved"],
)
def test_shared_2_boundary_refuses_unsafe_assignment_or_fixture(mutation):
    jobs, _ = _inputs()
    worker = jobs["database-integration"]
    source = _shared_2_fixture_source()
    provisioner_source = None
    steps = worker["steps"]
    by = {s.get("name"): s for s in steps}
    if mutation == "early_step_moved":
        by["Search club-schedule date order (real Postgres)"]["if"] = "matrix.group == 'shared-2'"
    elif mutation == "late_step_back":
        by["Search today's final right behind the next game (real Postgres)"]["if"] = "matrix.group == 'shared'"
    elif mutation == "no_provisioner":
        worker["steps"] = [s for s in steps if s.get("name") != SHARED_2_PROVISIONER]
    elif mutation == "missing_extension":
        provisioner_source = PROVISION_PG_TRGM_SCRIPT.read_text().replace("CREATE EXTENSION IF NOT EXISTS pg_trgm", "SELECT 1")
    elif mutation == "missing_reset":
        source = source.replace("await conn.run_sync(Base.metadata.drop_all)", "pass")
    else:
        by[SHARED_2_BOUNDARY]["if"] = "matrix.group == 'shared'"
    with pytest.raises((AssertionError, KeyError, StopIteration, ValueError)):
        _validate_shared_2(worker, source, provisioner_source=provisioner_source)


def _validate_isolated_2(worker):
    steps = worker["steps"]
    names = [s.get("name") for s in steps]
    first = [s for s in steps if s.get("if") == "matrix.group == 'isolated'"]
    second = [s for s in steps if s.get("if") == "matrix.group == 'isolated-2'"]
    assert first and second
    assert second[0]["name"] == ISOLATED_2_BOUNDARY
    assert 'DB = "bl_canonical_own_7594"' in second[0]["run"]
    a = [names.index(s["name"]) for s in first]
    b = [names.index(s["name"]) for s in second]
    assert max(a) < min(b)
    assert names[min(b)] == ISOLATED_2_BOUNDARY
    between = [
        s for s in steps[max(a) + 1 : min(b)]
        if s.get("if") in ("matrix.group == 'isolated'", "matrix.group == 'isolated-2'")
    ]
    assert between == []
    assert _env_group_splits(steps) == []


def test_isolated_2_runner_keeps_the_chain_order_and_disposable_chains():
    jobs, _ = _inputs()
    _validate_isolated_2(jobs["database-integration"])


@pytest.mark.parametrize("mutation", ["early_step_moved", "late_step_back", "boundary_moved"])
def test_isolated_2_boundary_refuses_unsafe_assignment(mutation):
    jobs, _ = _inputs()
    worker = jobs["database-integration"]
    by = {s.get("name"): s for s in worker["steps"]}
    if mutation == "early_step_moved":
        by["#7548 a ~$45 trade print is not a championship probability"]["if"] = "matrix.group == 'isolated-2'"
    elif mutation == "late_step_back":
        by["#7594 the take-back cannot empty a fixture, and the beat takes back the twin (real Postgres)"]["if"] = "matrix.group == 'isolated'"
    else:
        by[ISOLATED_2_BOUNDARY]["if"] = "matrix.group == 'isolated'"
    with pytest.raises((AssertionError, KeyError, StopIteration, ValueError)):
        _validate_isolated_2(worker)
