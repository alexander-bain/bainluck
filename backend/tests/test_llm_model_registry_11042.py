"""#11042 — every backend LLM call gets its model, request shape and price from one place.

OpenAI shuts ``gpt-4o-mini`` down on 2027-01-14. Before this, 24 call sites
hard-coded it and the CU v2 cost cap multiplied by its prices inline. These tests
pin the three rules in ``app.services.llm_models``:

* the call sites cannot name a model or a token limit themselves. The model
  literal guard scans both ``backend/app`` and ``backend/scripts`` recursively;
* with no config var set, every task asks its registered default. Since 2026-12-30
  (Decision 922 C) that is the replacement, in a reasoning-model request shape, for
  24 tasks; five named tasks are held on the old model until their checks are done,
  and it stays recorded so a config var can put any task back on it until its
  shutdown date;
* an unknown model refuses and a response with no usage has an unknown cost,
  which stops the CU v2 batch instead of counting as free.

No test makes a network call. Dates are passed in, never read from the clock.
"""

from __future__ import annotations

import ast
import json
import pathlib
import re
from contextlib import asynccontextmanager, contextmanager
from datetime import date
from types import SimpleNamespace

import pytest

from app.services import llm_models
from app.services.llm_models import (
    CLAUDE_OPUS_MODEL,
    CLAUDE_SONNET_MODEL,
    LEGACY_MODEL,
    MODELS,
    REPLACEMENT_MODEL,
    STRONGEST_MODEL,
    TASKS,
    UnsupportedModelError,
    chat_request_kwargs,
    default_model_for_task,
    estimate_cost_usd,
    resolve_model,
)
from app.tasks.enrich_markets import DISCOVER_LLM_METADATA_KEY, enrich_cu_v2_profiles
from tests.test_cu_frame_grounding import (
    T_CLARK,
    _FakeResult,
    _FakeSession,
    _llm_payload,
)

APP = pathlib.Path(__file__).resolve().parents[1] / "app"
REGISTRY = APP / "services" / "llm_models.py"
FACTORY_NOTES = APP.parents[1] / "scripts" / "factory" / "notes.py"
BEFORE_SHUTDOWN = date(2026, 12, 1)
SHUTDOWN = date(2027, 1, 14)

_ENV = ("LLM_MODEL", "DISCOVER_LLM_MODEL", *(f"LLM_MODEL_{t.upper()}" for t in TASKS))


@pytest.fixture(autouse=True)
def _clean_model_env(monkeypatch):
    for name in _ENV:
        monkeypatch.delenv(name, raising=False)


# --------------------------------------------------------------------------
# Static guard: call sites cannot choose a model, and the inventory is complete
# --------------------------------------------------------------------------

_FORBIDDEN_KWARGS = {"model", "max_tokens", "max_completion_tokens", "reasoning_effort"}
_MODEL_ID = re.compile(r"(gpt-\d[\w.\-]*|o\d(-mini|-pro)?|chatgpt-[\w.\-]+|claude-[\w.\-]+)")
# Scripts also carry CLI examples, serialized payloads, and f-string fragments.
# Match embedded model IDs there, but leave SQL aliases such as o2.id alone.
_SCRIPT_MODEL_ID = re.compile(
    r"\b(?:(?:gpt|chatgpt|claude|gemini|deepseek|mistral|llama|"
    r"text-embedding|dall-e|whisper|o\d+)-[\w.-]+|o\d+(?=$|['\"]))",
    re.IGNORECASE,
)
# Production calls use the request layer with a literal registered task.
REQUEST_LAYER = APP / "services" / "llm_request.py"
# The one-off Rodeo comparison needs both provider clients and a fixed
# challenger. It checks its own run budget. Keep this exact path separate
# from the product task inventory and check its two calls independently.
RODEO_COMPARISON = APP.parent / "scripts" / "rodeo_head_to_head_800.py"
_ENTRY_POINTS = {"complete_chat", "complete_chat_detailed"}


def _app_files():
    return sorted(p for p in APP.rglob("*.py") if p != REGISTRY)


def _script_files() -> list[pathlib.Path]:
    return sorted(p for p in (APP.parent / "scripts").rglob("*.py") if p != RODEO_COMPARISON)


def _is_completion_call(node: ast.AST) -> bool:
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)):
        return False
    chain = ast.unparse(node.func)
    return node.func.attr == "create" and (
        "completions" in chain or "responses" in chain or "messages" in chain
    )


def _entry_task(node: ast.AST) -> str | None:
    """The literal first argument of a request-layer call, else None."""
    if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
        return node.args[0].value
    return None


def test_one_off_comparison_is_limited_to_the_two_writers():
    if not RODEO_COMPARISON.exists():
        return  # Removing the comparison also removes the exception.
    tree = ast.parse(RODEO_COMPARISON.read_text())
    calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)]
    assert sorted(ast.unparse(c.func) for c in calls if _is_completion_call(c)) == [
        "anth_client.messages.create",
        "oai_client.chat.completions.create",
    ]
    assert [_entry_task(c) for c in calls if ast.unparse(c.func) == "chat_request_kwargs"] == [
        "guess_rodeo_writer"
    ]
    assert any(
        isinstance(node, ast.If) and ast.unparse(node.test) == "total_spend_usd >= max_usd"
        for node in ast.walk(tree)
    )


def _completion_sites():
    """(path, line, task-or-None, forbidden kwargs) for every request-layer call.

    A raw ``.create`` outside the request layer is reported with task None, so
    it fails the same assertion as an unregistered task.
    """
    sites = []
    for path in [*_app_files(), *_script_files()]:
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else (
                node.func.attr if isinstance(node.func, ast.Attribute) else None
            )
            if name in _ENTRY_POINTS and path != REQUEST_LAYER:
                task = _entry_task(node)
            elif _is_completion_call(node) and path != REQUEST_LAYER:
                task = None
            else:
                continue
            forbidden = sorted(k.arg for k in node.keywords if k.arg in _FORBIDDEN_KWARGS)
            sites.append((str(path.relative_to(APP.parent)), node.lineno, task, tuple(forbidden)))
    return sorted(set(sites))


def test_every_completion_call_goes_through_the_request_layer():
    sites = _completion_sites()
    # A working scripts walk must not mask a broken app walk, or vice versa.
    assert sum(path.startswith("app/") for path, *_ in sites) >= 23, sites
    assert sum(path.startswith("scripts/") for path, *_ in sites) >= 5, sites
    offenders = [s for s in sites if s[2] is None or s[3]]
    assert offenders == [], (
        "completion calls must be complete_chat(<registered task literal>, client, ...) and pass "
        f"no model/token-limit kwargs themselves: {offenders}"
    )


def test_only_the_request_layer_sends_a_completion():
    tree = ast.parse(REQUEST_LAYER.read_text())
    # One OpenAI chat.completions.create site + one Anthropic messages.create site.
    assert sum(1 for n in ast.walk(tree) if _is_completion_call(n)) == 2
    callers = [
        (str(p.relative_to(APP.parent)), n.lineno)
        for p in [*_app_files(), *_script_files()] if p != REQUEST_LAYER
        for n in ast.walk(ast.parse(p.read_text()))
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "chat_request_kwargs"
    ]
    assert callers == [], f"request kwargs are built only inside complete_chat: {callers}"


def test_the_task_inventory_matches_the_call_sites_both_ways():
    used = {task for _, _, task, _ in _completion_sites()}
    # The master-only publisher uses the registry without loading the web app.
    used.update(
        _entry_task(node)
        for node in ast.walk(ast.parse(FACTORY_NOTES.read_text()))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        and node.func.id == "chat_request_kwargs"
    )
    assert used - set(TASKS) == set(), "call site names an unregistered task"
    assert set(TASKS) - used == set(), "registry lists a task no call site uses"


def test_no_model_id_literal_outside_the_registry():
    hits = []
    for path in [*_app_files(), FACTORY_NOTES, *_script_files()]:
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if node.value in MODELS or _MODEL_ID.fullmatch(node.value):
                    hits.append((str(path.relative_to(APP.parents[1])), node.lineno, node.value))
                elif path.is_relative_to(APP.parent / "scripts"):
                    match = _SCRIPT_MODEL_ID.search(node.value)
                    if match:
                        hits.append((str(path.relative_to(APP.parents[1])), node.lineno, match[0]))
    assert hits == [], f"model ids belong in app/services/llm_models.py only: {hits}"


def test_guard_checks_nested_scripts_and_model_ids_inside_strings(tmp_path, monkeypatch):
    module = __import__(__name__, fromlist=["APP"])
    monkeypatch.setattr(module, "APP", tmp_path / "backend" / "app")
    script = tmp_path / "backend" / "scripts" / "nested" / "example.py"
    script.parent.mkdir(parents=True)
    script.write_text(
        "# gpt-99-fiction is a comment\n"
        "model = resolve_model('cu_v2')\n"
        "sql = 'SELECT o2.id FROM items o2 WHERE o2.id IS NOT NULL'\n"
    )
    test_no_model_id_literal_outside_the_registry()
    script.write_text(f"client.chat.completions.create(model={LEGACY_MODEL!r})\n")
    assert _completion_sites() == [("scripts/nested/example.py", 1, None, ("model",))]
    with pytest.raises(AssertionError, match=r"scripts/nested/example\.py"):
        test_no_model_id_literal_outside_the_registry()
    copy = script.with_name(RODEO_COMPARISON.name)
    copy.write_bytes(script.read_bytes())
    assert copy in _script_files()
    assert any(site[0] == f"scripts/nested/{copy.name}" for site in _completion_sites())
    copy.unlink()
    for model in (LEGACY_MODEL, "gpt-image-99", "claude-future-99", "o9-mini-2099"):
        script.write_text(f"payload = '{{\"model\": \"{model}\"}}'\n")
        with pytest.raises(AssertionError, match=r"scripts/nested/example\.py"):
            test_no_model_id_literal_outside_the_registry()


def test_direct_openai_clients_have_a_finite_timeout():
    missing = []
    for path in _app_files():
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Call)
                and ast.unparse(node.func) in {"OpenAI", "openai.OpenAI"}
                and not any(k.arg == "timeout" for k in node.keywords)
            ):
                missing.append((str(path.relative_to(APP.parent)), node.lineno))
    assert missing == []


def test_the_static_guard_bites_on_a_hard_coded_call(tmp_path, monkeypatch):
    """Strawman: the old shape, verbatim, must be reported by both guards."""
    bad = tmp_path / "app" / "bad.py"
    bad.parent.mkdir()
    bad.write_text(
        "def f(client):\n"
        "    return client.chat.completions.create(\n"
        '        model="gpt-4o-mini", messages=[], max_tokens=10, temperature=0,\n'
        "    )\n"
    )
    monkeypatch.setattr(__import__(__name__, fromlist=["APP"]), "APP", bad.parent)
    sites = _completion_sites()
    assert sites == [("app/bad.py", 2, None, ("max_tokens", "model"))]
    with pytest.raises(AssertionError):
        test_no_model_id_literal_outside_the_registry()


# --------------------------------------------------------------------------
# Selection: unchanged by default, task-scoped when configured, fails closed
# --------------------------------------------------------------------------


def test_with_no_config_every_task_asks_its_registered_default_in_that_models_shape():
    for task in TASKS:
        expected_model = default_model_for_task(task)
        spec = MODELS[expected_model]
        limit = (
            {"max_completion_tokens": 50, "reasoning_effort": "none"} if spec.reasoning else {"max_tokens": 50}
        )
        expected = {"model": expected_model, **limit}
        if spec.supports_sampling:
            expected["temperature"] = 0
        if spec.effort is not None:
            expected["output_config"] = {"effort": spec.effort}
        assert chat_request_kwargs(task, max_output_tokens=50, temperature=0, today=BEFORE_SHUTDOWN) == expected
    assert default_model_for_task("fun_scout_sets") == CLAUDE_SONNET_MODEL
    assert default_model_for_task("guess_rodeo_writer") == STRONGEST_MODEL
    assert CLAUDE_OPUS_MODEL in MODELS


def test_replacement_gets_a_non_reasoning_reasoning_model_request(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", REPLACEMENT_MODEL)
    kwargs = chat_request_kwargs("cu_v2", max_output_tokens=500, temperature=0.1, today=BEFORE_SHUTDOWN)
    assert kwargs == {
        "model": REPLACEMENT_MODEL,
        "max_completion_tokens": 500,
        "reasoning_effort": "none",
        "temperature": 0.1,
    }
    assert "max_tokens" not in kwargs


def test_a_reasoning_effort_other_than_none_drops_sampling(monkeypatch):
    spec = MODELS[REPLACEMENT_MODEL]
    monkeypatch.setitem(
        llm_models.MODELS, REPLACEMENT_MODEL,
        llm_models.ModelSpec(**{**spec.__dict__, "reasoning_effort": "low"}),
    )
    monkeypatch.setenv("LLM_MODEL", REPLACEMENT_MODEL)
    kwargs = chat_request_kwargs("hooks", max_output_tokens=150, temperature=0.7, today=BEFORE_SHUTDOWN)
    assert "temperature" not in kwargs and kwargs["reasoning_effort"] == "low"


def test_override_precedence_task_then_family_then_global(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", REPLACEMENT_MODEL)
    monkeypatch.setenv("DISCOVER_LLM_MODEL", LEGACY_MODEL)
    assert resolve_model("cu_v2", today=BEFORE_SHUTDOWN) == LEGACY_MODEL  # family beats global
    assert resolve_model("hooks", today=BEFORE_SHUTDOWN) == REPLACEMENT_MODEL  # not in the family
    monkeypatch.setenv("LLM_MODEL_CU_V2", REPLACEMENT_MODEL)
    assert resolve_model("cu_v2", today=BEFORE_SHUTDOWN) == REPLACEMENT_MODEL  # task beats family
    assert resolve_model("discover_eval", today=BEFORE_SHUTDOWN) == LEGACY_MODEL


def test_an_unrecorded_model_or_task_refuses(monkeypatch):
    with pytest.raises(UnsupportedModelError):
        resolve_model("not_a_task", today=BEFORE_SHUTDOWN)
    monkeypatch.setenv("LLM_MODEL_HOOKS", "gpt-6-lunaa")
    with pytest.raises(UnsupportedModelError):
        chat_request_kwargs("hooks", max_output_tokens=10, temperature=0, today=BEFORE_SHUTDOWN)


def test_a_shut_down_model_is_never_requested_on_or_after_its_date(monkeypatch):
    eve = date(2027, 1, 13)
    assert resolve_model("classify", today=eve) == REPLACEMENT_MODEL  # no longer anyone's default
    monkeypatch.setenv("LLM_MODEL_CLASSIFY", LEGACY_MODEL)  # the rollback, for one task
    assert resolve_model("classify", today=eve) == LEGACY_MODEL
    assert resolve_model("hooks", today=eve) == REPLACEMENT_MODEL
    assert resolve_model("classify", today=SHUTDOWN) == REPLACEMENT_MODEL  # a pin does not survive the date
    monkeypatch.delenv("LLM_MODEL_CLASSIFY")
    monkeypatch.setenv("LLM_MODEL", LEGACY_MODEL)  # the rollback, for every task of that family
    assert resolve_model("classify", today=eve) == LEGACY_MODEL
    assert resolve_model("classify", today=SHUTDOWN) == REPLACEMENT_MODEL


HELD_ON_THE_OLD_MODEL = {
    "cu_v2",
    "audit_match",
    "oscars_category_preview",
    "oscars_movers_summary",
    "radar_scout_report",
}


def test_five_tasks_are_held_on_the_old_model_and_every_other_one_asks_the_replacement(monkeypatch):
    """Decision 922 C (ruled 2026-12-30): 24 tasks move to the replacement by default
    and five named tasks stay on the old model until their checks are done. The old
    model stays recorded, with its date and its replacement, so a variable can put any
    task back on it until the date."""
    others = {t for t in TASKS if MODELS[default_model_for_task(t)].provider != "anthropic"}
    held = {t for t in others if default_model_for_task(t) == LEGACY_MODEL}
    moved = others - held
    assert held == HELD_ON_THE_OLD_MODEL
    assert (len(TASKS), len(TASKS) - len(others), len(held), len(moved)) == (34, 5, 5, 24)
    new_shape = {"model": REPLACEMENT_MODEL, "max_completion_tokens": 50, "reasoning_effort": "none", "temperature": 0.2}
    old_shape = {"model": LEGACY_MODEL, "max_tokens": 50, "temperature": 0.2}

    def asked(task, day):
        return chat_request_kwargs(task, max_output_tokens=50, temperature=0.2, today=day)

    for day in (BEFORE_SHUTDOWN, date(2027, 1, 13), SHUTDOWN, date(2027, 6, 1)):
        for task in sorted(moved):
            assert default_model_for_task(task) == REPLACEMENT_MODEL
            assert asked(task, day) == new_shape, (task, day)
        for task in sorted(held):
            # Nothing holds past the shutdown date: the date check moves the five too.
            assert asked(task, day) == (old_shape if day < SHUTDOWN else new_shape), (task, day)
    legacy = MODELS[LEGACY_MODEL]
    assert (legacy.shutdown, legacy.replacement) == (SHUTDOWN, REPLACEMENT_MODEL)
    assert (legacy.input_per_m, legacy.output_per_m) == (0.15, 0.60)
    assert MODELS[REPLACEMENT_MODEL].shutdown is None
    # The rollback, one moved task at a time, takes the old request shape with it.
    monkeypatch.setenv("LLM_MODEL_HOOKS", LEGACY_MODEL)
    assert asked("hooks", BEFORE_SHUTDOWN) == old_shape
    assert resolve_model("classify", today=BEFORE_SHUTDOWN) == REPLACEMENT_MODEL
    # On and after the date the same variable asks the replacement, in its shape.
    for day in (SHUTDOWN, date(2027, 6, 1)):
        assert asked("hooks", day) == new_shape


@pytest.mark.parametrize("task", sorted(HELD_ON_THE_OLD_MODEL))
def test_a_held_task_is_released_by_its_own_variable_and_no_other_task_moves(monkeypatch, task):
    """The owner's switch for one held group is one config line (805 A)."""
    monkeypatch.setenv(f"LLM_MODEL_{task.upper()}", REPLACEMENT_MODEL)
    assert chat_request_kwargs(task, max_output_tokens=50, temperature=0.2, today=BEFORE_SHUTDOWN) == {
        "model": REPLACEMENT_MODEL,
        "max_completion_tokens": 50,
        "reasoning_effort": "none",
        "temperature": 0.2,
    }
    for other in HELD_ON_THE_OLD_MODEL - {task}:
        assert resolve_model(other, today=BEFORE_SHUTDOWN) == LEGACY_MODEL


def test_the_rollback_for_every_task_leaves_the_claude_tasks_alone(monkeypatch):
    monkeypatch.setenv("LLM_MODEL", LEGACY_MODEL)
    for task in TASKS:
        default = default_model_for_task(task)
        expected = default if MODELS[default].provider == "anthropic" else LEGACY_MODEL
        assert resolve_model(task, today=BEFORE_SHUTDOWN) == expected, task


def test_on_the_shutdown_day_every_task_has_a_live_model_with_a_price():
    """The day the old model ends, no feature may still ask for it."""
    for task in TASKS:
        spec = MODELS[resolve_model(task, today=SHUTDOWN)]
        assert spec.shutdown is None or spec.shutdown > SHUTDOWN, (task, spec.model)
        assert spec.input_per_m > 0 and spec.output_per_m > 0, (task, spec.model)
        request = chat_request_kwargs(task, max_output_tokens=50, temperature=0, today=SHUTDOWN)
        assert request["model"] == spec.model
        limit = "max_completion_tokens" if spec.reasoning else "max_tokens"
        assert request[limit] == 50, (task, request)


@pytest.mark.parametrize("day, model, limit", [
    (BEFORE_SHUTDOWN, LEGACY_MODEL, "max_tokens"),
    (SHUTDOWN, REPLACEMENT_MODEL, "max_completion_tokens"),
])
def test_the_hand_run_proposer_follows_the_list_by_date_too(monkeypatch, day, model, limit):
    """It posts to the provider by itself, and used to name the old model for good."""
    from app.utils import sibling_family_proposer as proposer

    sent = []

    @contextmanager
    def urlopen(request, timeout):
        sent.append(json.loads(request.data))
        yield SimpleNamespace(read=lambda: b'{"choices": [{"message": {"content": "{}"}}]}')

    monkeypatch.setattr(llm_models, "_today_utc", lambda: day)
    monkeypatch.setattr(proposer.urllib.request, "urlopen", urlopen)
    proposer._call_openai_json("Which two markets?", api_key="test")
    (request,) = sent
    assert request["model"] == model
    assert {k for k in request if k.startswith("max_")} == {limit}
    assert request[limit] == proposer.DEFAULT_MAX_OUTPUT_TOKENS


def test_only_known_files_post_to_the_provider_by_themselves():
    """A plain web request is invisible to the call-site guards, so each one is named here."""
    root = APP.parents[1]
    found = {
        path.relative_to(root).as_posix()
        for folder in ("backend/app", "backend/scripts", "scripts", "tools")
        for path in (root / folder).rglob("*.py")
        if "tests" not in path.parts and "chat/completions" in path.read_text(errors="ignore")
    }
    assert found == {
        "backend/app/utils/sibling_family_proposer.py",
        "scripts/factory/notes.py",
    }


def test_every_retiring_model_names_a_live_replacement():
    for spec in MODELS.values():
        if spec.shutdown is None:
            continue
        repl = MODELS.get(spec.replacement)
        assert repl is not None, spec.model
        assert repl.shutdown is None or repl.shutdown > spec.shutdown


# --------------------------------------------------------------------------
# Accounting: model-aware, and unknown is never zero
# --------------------------------------------------------------------------


class _Usage:
    def __init__(self, prompt_tokens, completion_tokens):
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens


def test_cost_uses_the_answering_models_rates():
    assert estimate_cost_usd(LEGACY_MODEL, _Usage(1_000_000, 1_000_000)) == pytest.approx(0.75)
    assert estimate_cost_usd(REPLACEMENT_MODEL, _Usage(1_000_000, 1_000_000)) == pytest.approx(0.60)
    assert estimate_cost_usd(LEGACY_MODEL, _Usage(900, 260)) == pytest.approx((900 * 0.15 + 260 * 0.60) / 1e6)


@pytest.mark.parametrize("usage", [None, _Usage(None, 10), _Usage(10, None), _Usage(-1, 10), _Usage("9", 1)])
def test_missing_or_malformed_usage_is_unknown_not_free(usage):
    assert estimate_cost_usd(LEGACY_MODEL, usage) is None


def test_an_unpriced_model_has_unknown_cost():
    assert estimate_cost_usd("gpt-9-unpriced", _Usage(10, 10)) is None


# --------------------------------------------------------------------------
# The CU v2 writer end to end: provenance, request shape, unknown-cost stop
# --------------------------------------------------------------------------


class _RecordingClient:
    """``contents``: one answer per call, cycling; the default is a valid profile."""

    def __init__(self, usage, contents=None):
        self.calls = []
        outer = self
        answers = list(contents or [json.dumps(_llm_payload())])

        class _Completions:
            def create(self, **kwargs):
                content = answers[len(outer.calls) % len(answers)]
                outer.calls.append(kwargs)
                return type("R", (), {
                    "choices": [type("C", (), {
                        "message": type("M", (), {"content": content})()
                    })()],
                    "usage": usage,
                })()

        self.chat = type("Chat", (), {"completions": _Completions()})()


@pytest.mark.parametrize(
    "day,pinned",
    [(BEFORE_SHUTDOWN, None), (BEFORE_SHUTDOWN, LEGACY_MODEL), (SHUTDOWN, LEGACY_MODEL), (SHUTDOWN, None)],
)
def test_five_scripts_follow_the_registry_and_book_their_own_tasks(monkeypatch, day, pinned):
    from types import SimpleNamespace

    if pinned:
        monkeypatch.setenv("LLM_MODEL", pinned)

    from app.services import llm, llm_request
    from scripts import (
        audit_matching_quality,
        enrich_feed_markets,
        enrich_ground_truth as sheet,
        extract_social_ground_truth,
        run_image_enrichment,
    )

    monkeypatch.setattr(llm_request, "_utc_now", lambda: SimpleNamespace(date=lambda: day))
    ledger = llm_request.MemoryBudgetLedger()
    llm_request.set_ledger(ledger)
    client = _RecordingClient(
        SimpleNamespace(prompt_tokens=10, completion_tokens=10),
        ['"First"', '"Second"', '{"match":true}', '', '{"category":"weather"}'],
    )
    monkeypatch.setattr(llm, "_get_client", lambda: client)
    assert enrich_feed_markets._write_hook(client, "Hook one") == "First"
    assert run_image_enrichment._write_hook(client, "Hook two") == "Second"
    assert audit_matching_quality.ask_llm_judge("Compare") == {"match": True}
    extract_social_ground_truth.extract_rows([{"caption": "No market here."}])

    # One made-up row. Neither Sheets nor a provider is contacted.
    rows = [[""] * 8 + ["LLM Category"], ["", "", "Rain at Fern Lake?"]]
    writes = []
    monkeypatch.setattr(sheet, "_get_sheets_service", object)
    monkeypatch.setattr(sheet, "_read_sheet", lambda _: rows)
    monkeypatch.setattr(sheet, "_write_row", lambda _, n, values: writes.append((n, values[0])))
    monkeypatch.setattr(sheet, "time", SimpleNamespace(sleep=lambda _: None))
    sheet.enrich_rows()
    assert writes == [(2, "weather")]

    tasks = ["hooks", "hooks", "audit_match", "social_ground_truth", "enrich_ground_truth"]
    assert {task for (_, task), spend in ledger.tasks.items() if spend > 0} == set(tasks)
    assert len(client.calls) == 5
    for call, task, limit in zip(client.calls, tasks, (150, 50, 800, 4000, 300)):
        # Before the date: the old model where it is pinned, and for the held audit task.
        old = day < SHUTDOWN and (pinned == LEGACY_MODEL or task in HELD_ON_THE_OLD_MODEL)
        expected = LEGACY_MODEL if old else REPLACEMENT_MODEL
        assert call["model"] == expected, task
        if expected == LEGACY_MODEL:
            assert call["max_tokens"] == limit and "max_completion_tokens" not in call
        else:
            assert call["max_completion_tokens"] == limit and "max_tokens" not in call
            assert call["reasoning_effort"] == "none"


def test_social_cli_override_must_be_registered_and_priced(monkeypatch):
    from app.services import llm
    from scripts.extract_social_ground_truth import extract_rows

    client = _RecordingClient(None, [""])
    monkeypatch.setattr(llm, "_get_client", lambda: client)
    posts = [{"caption": "A fictional post."}]
    with pytest.raises(UnsupportedModelError):
        extract_rows(posts, model="made-up-model")
    assert client.calls == []
    extract_rows(posts, model=REPLACEMENT_MODEL, max_tokens=80)
    assert client.calls[0]["model"] == REPLACEMENT_MODEL
    assert client.calls[0]["max_completion_tokens"] == 80


def test_social_extraction_cannot_silently_skip_a_missing_ledger(monkeypatch):
    from app.services import llm, llm_request
    from scripts.extract_social_ground_truth import extract_rows

    def unavailable(*args):
        raise ConnectionError("offline")

    ledger = llm_request.MemoryBudgetLedger()
    monkeypatch.setattr(ledger, "reserve", unavailable)
    llm_request.set_ledger(ledger)
    client = _RecordingClient(None)
    monkeypatch.setattr(llm, "_get_client", lambda: client)
    with pytest.raises(llm_request.LLMBudgetUnavailable):
        extract_rows([{"caption": "A fictional post."}])
    assert client.calls == []


@asynccontextmanager
async def _cm(session):
    yield session


def _install(monkeypatch, *, usage, rows=1, contents=None):
    read_rows = [{
        "id": 1234 + i, "name": T_CLARK, "source": "kalshi", "status": "open",
        "category": "basketball", "resolution_date": None, "market_metadata": {},
        "outcomes": [{"name": "Yes", "prob": 0.4, "move": 0.0}],
    } for i in range(rows)]
    write_session = _FakeSession()
    sessions = iter([_FakeSession([_FakeResult(read_rows)]), write_session, _FakeSession()])
    monkeypatch.setattr("app.tasks.enrich_markets.get_task_session", lambda: _cm(next(sessions)))
    client = _RecordingClient(usage, contents)
    monkeypatch.setattr("app.services.llm._get_client", lambda: client)

    async def no_aliases(session, names, **kw):
        return {}

    async def no_sleep(_s):
        return None

    monkeypatch.setattr("app.services.entity_registry.resolve_aliases", no_aliases)
    from datetime import datetime, timezone
    from app.services import llm_request

    monkeypatch.setattr("app.tasks.enrich_markets.asyncio.sleep", no_sleep)
    monkeypatch.setattr(llm_models, "_today_utc", lambda: BEFORE_SHUTDOWN)
    monkeypatch.setattr(
        llm_request,
        "_utc_now",
        lambda: datetime(
            BEFORE_SHUTDOWN.year,
            BEFORE_SHUTDOWN.month,
            BEFORE_SHUTDOWN.day,
            12,
            0,
            tzinfo=timezone.utc,
        ),
    )
    return client, write_session


def _profiles(write_session):
    out = []
    for stmt, _ in write_session.executed:
        try:
            md = stmt.compile().params.get("cu_profile_patch")
        except Exception:
            continue
        if isinstance(md, dict) and DISCOVER_LLM_METADATA_KEY in md:
            out.append(md[DISCOVER_LLM_METADATA_KEY])
    return out


async def test_cu_v2_default_records_the_legacy_model_and_its_cost(monkeypatch):
    client, write_session = _install(monkeypatch, usage=_Usage(900, 260))
    stats = await enrich_cu_v2_profiles(limit=1)
    assert client.calls[0]["model"] == LEGACY_MODEL and client.calls[0]["max_tokens"] == 500
    assert [p["model"] for p in _profiles(write_session)] == [LEGACY_MODEL]
    assert stats["estimated_cost_usd"] == pytest.approx((900 * 0.15 + 260 * 0.60) / 1e6)
    assert stats["cost_unknown_responses"] == 0


@pytest.mark.parametrize("day", [date(2027, 1, 13), SHUTDOWN], ids=["last-day", "shutdown-day"])
async def test_the_real_callers_of_the_five_held_tasks_ask_the_old_model_until_the_date(monkeypatch, day):
    """Decision 922 C, through the code that makes each request: the CU writer, the
    matching-audit judge, both Oscars writers and the Radar scout report. With nothing
    set, each asks the old model in its old shape on the last day and the replacement
    in its own shape on the shutdown date. The hooks writer, which is not held, asks
    the replacement on both days."""
    from datetime import datetime, timezone

    from app.services import llm, llm_request, probability_radar_service

    client, _ = _install(monkeypatch, usage=_Usage(900, 260), contents=[
        json.dumps(_llm_payload()), '{"match": true}', "A two-way race.", "One mover rose.",
        "Calm numbers. Nothing moved.", "A hook.",
    ])
    monkeypatch.setattr(llm_models, "_today_utc", lambda: day)
    monkeypatch.setattr(llm_request, "_utc_now", lambda: datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc))
    ledger = llm_request.MemoryBudgetLedger()
    llm_request.set_ledger(ledger)

    await enrich_cu_v2_profiles(limit=1)
    assert llm.audit_match("Compare two invented rows.") == {"match": True}
    nominee = {"name": "Film A", "probability": 0.6, "movement_24h": 0.02}
    assert llm.generate_oscars_category_preview("Best Invented Film", [nominee, {**nominee, "name": "Film B"}])
    assert llm.generate_oscars_movers_summary([{**nominee, "category_name": "Best Invented Film"}])
    assert probability_radar_service._ask_model([{"role": "user", "content": "Three invented numbers."}])
    from scripts import enrich_feed_markets

    assert enrich_feed_markets._write_hook(client, "An invented hook prompt") == "A hook."

    held = ["cu_v2", "audit_match", "oscars_category_preview", "oscars_movers_summary", "radar_scout_report"]
    assert set(held) == HELD_ON_THE_OLD_MODEL and len(client.calls) == len(held) + 1
    for task, call, limit in zip(held, client.calls, (500, 300, 150, 100, 180)):
        if day < SHUTDOWN:
            assert call["model"] == LEGACY_MODEL and call["max_tokens"] == limit, task
            assert "max_completion_tokens" not in call and "reasoning_effort" not in call, task
        else:
            assert call["model"] == REPLACEMENT_MODEL and call["max_completion_tokens"] == limit, task
            assert call["reasoning_effort"] == "none" and "max_tokens" not in call, task
    moved = client.calls[-1]
    assert moved["model"] == REPLACEMENT_MODEL and moved["max_completion_tokens"] == 150
    booked = {task for (_, task), spend in ledger.tasks.items() if spend > 0}
    assert booked == {*held, "hooks"}


async def test_cu_v2_on_the_replacement_records_it_and_prices_it(monkeypatch):
    monkeypatch.setenv("LLM_MODEL_CU_V2", REPLACEMENT_MODEL)
    client, write_session = _install(monkeypatch, usage=_Usage(900, 260))
    stats = await enrich_cu_v2_profiles(limit=1)
    call = client.calls[0]
    assert call["model"] == REPLACEMENT_MODEL
    assert call["max_completion_tokens"] == 500 and call["reasoning_effort"] == "none"
    assert "max_tokens" not in call
    assert call["response_format"] == {"type": "json_object"}
    assert [p["model"] for p in _profiles(write_session)] == [REPLACEMENT_MODEL]
    assert stats["estimated_cost_usd"] == pytest.approx((900 * 0.10 + 260 * 0.50) / 1e6)


async def test_cu_v2_stops_after_a_response_with_unknown_cost(monkeypatch):
    client, write_session = _install(monkeypatch, usage=None, rows=3)
    stats = await enrich_cu_v2_profiles(limit=3)
    assert len(client.calls) == 1, "unknown cost must stop the batch, not count as $0"
    assert stats["cost_unknown_responses"] == 1
    assert stats["estimated_cost_usd"] == 0.0
    assert len(_profiles(write_session)) == 1  # the answer already paid for is kept


async def test_cu_v2_with_known_cost_processes_every_item(monkeypatch):
    """Control for the stop test: same three rows, usage present, all three called."""
    client, _ = _install(monkeypatch, usage=_Usage(900, 260), rows=3)
    stats = await enrich_cu_v2_profiles(limit=3)
    assert len(client.calls) == 3
    assert stats["cost_unknown_responses"] == 0


# CERT-4125's counterexamples: the answer's content is read AFTER it is paid for.
_MALFORMED = "not json at all"


async def test_cu_v2_malformed_answers_with_no_usage_still_stop_the_batch(monkeypatch):
    client, write_session = _install(monkeypatch, usage=None, rows=3, contents=[_MALFORMED])
    stats = await enrich_cu_v2_profiles(limit=3)
    assert len(client.calls) == 1
    assert stats["cost_unknown_responses"] == 1 and stats["errors"] == 1
    assert _profiles(write_session) == []


async def test_cu_v2_first_answer_malformed_with_no_usage_stops_before_the_second(monkeypatch):
    client, write_session = _install(
        monkeypatch, usage=None, rows=3, contents=[_MALFORMED, json.dumps(_llm_payload())]
    )
    stats = await enrich_cu_v2_profiles(limit=3)
    assert len(client.calls) == 1
    assert stats["cost_unknown_responses"] == 1


async def test_cu_v2_a_malformed_answer_with_known_usage_is_still_paid_for(monkeypatch):
    client, _ = _install(monkeypatch, usage=_Usage(900, 260), rows=1, contents=[_MALFORMED])
    stats = await enrich_cu_v2_profiles(limit=1)
    assert len(client.calls) == 1 and stats["errors"] == 1
    assert stats["estimated_cost_usd"] == pytest.approx((900 * 0.15 + 260 * 0.60) / 1e6)
    assert (stats["input_tokens"], stats["output_tokens"]) == (900, 260)


@pytest.mark.parametrize("usage", [_Usage(900, None), _Usage(None, 260)])
async def test_cu_v2_incomplete_usage_stops_the_batch(monkeypatch, usage):
    client, write_session = _install(monkeypatch, usage=usage, rows=3)
    stats = await enrich_cu_v2_profiles(limit=3)
    assert len(client.calls) == 1
    assert stats["cost_unknown_responses"] == 1 and stats["estimated_cost_usd"] == 0.0
    assert len(_profiles(write_session)) == 1
