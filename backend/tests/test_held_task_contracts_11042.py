"""Offline contract check for the five tasks still held on the old model (#11042).

Decision 922 C (ruled Dec 30) keeps ``cu_v2``, ``audit_match``,
``oscars_category_preview``, ``oscars_movers_summary`` and ``radar_scout_report``
on the old model until each has had its own check. This file is the part of that
check a machine can do with no model and no production data:

1. The hold itself: exactly these five, released one at a time, gone on the
   shutdown date.
2. The request: what each held call site sends under the old model and under the
   replacement, read off the real call site with a stand-in client. Same words,
   same JSON mode; only the token-limit argument and the effort differ, and each
   shape is one a task already on the replacement sends.
3. The answer: what each call site does with a good answer, no answer, a refusal,
   an answer cut off at the token limit, and an answer of the wrong types. A
   non-answer is never read as an answer.
4. The cost: the same request reserves no more under the replacement.

What it cannot say is whether the replacement's answers are as good. That is a
question about meaning (a profile's stakes, an audit's verdict, a blurb's numbers)
and needs saved inputs, both models' answers and a person's or a calibrated
judge's read. Every stand-in below is invented.
"""

from __future__ import annotations

import ast
import asyncio
import functools
import inspect
import json
from datetime import datetime, time, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import llm, llm_models, llm_request
from app.services import probability_radar_service as radar_service
from app.services.llm_models import LEGACY_MODEL, REPLACEMENT_MODEL
from app.tasks import enrich_markets
from app.utils import probability_radar as radar

BACKEND = Path(__file__).resolve().parents[1]
HELD = ("cu_v2", "audit_match", "oscars_category_preview", "oscars_movers_summary", "radar_scout_report")
BOTH_MODELS = (LEGACY_MODEL, REPLACEMENT_MODEL)
#: The day the old model stops answering, read from the registry, and a day while the
#: holds still hold. Every request below is sent on that day, whatever the calendar says:
#: from the shutdown date on, a held task asks the replacement and there is no old shape.
SHUTDOWN = llm_models.MODELS[LEGACY_MODEL].shutdown
A_HELD_DAY = SHUTDOWN - timedelta(days=12)
JSON_MODE = {"type": "json_object"}


# --- stand-ins ----------------------------------------------------------------


def reply(content, *, finish="stop", refusal=None):
    """A provider answer as the SDK hands it back, with usage so the cost is known."""
    message = SimpleNamespace(content=content, refusal=refusal)
    usage = SimpleNamespace(prompt_tokens=400, completion_tokens=60, total_tokens=460)
    return SimpleNamespace(choices=[SimpleNamespace(message=message, finish_reason=finish)], usage=usage)


class StandIn:
    """Takes the place of the provider's client: records each request, answers from a script."""

    def __init__(self, answer):
        self.answer, self.sent = answer, []
        self.chat = SimpleNamespace(completions=self)

    def create(self, **request):
        self.sent.append(request)
        return self.answer

    def with_options(self, **_options):
        return self


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """No setting from the machine, no shared budget, no pause between retries."""
    import os

    for name in list(os.environ):
        if name.startswith(("LLM_MODEL", "LLM_EFFORT")) or name == "DISCOVER_LLM_MODEL":
            monkeypatch.delenv(name)
    llm_request.set_ledger(llm_request.MemoryBudgetLedger())
    monkeypatch.setattr(llm_request, "_sleep", lambda _seconds: None)
    monkeypatch.setattr(llm_models, "_today_utc", lambda: A_HELD_DAY)
    monkeypatch.setattr(llm_request, "_utc_now", lambda: datetime.combine(A_HELD_DAY, time(12), tzinfo=timezone.utc))
    yield
    llm_request.set_ledger(None)


def use(monkeypatch, task: str, model: str) -> None:
    """Put one task on ``model`` the way production would: its own override."""
    monkeypatch.setenv(f"LLM_MODEL_{task.upper()}", model)


def client_answering(monkeypatch, answer) -> StandIn:
    client = StandIn(answer)
    monkeypatch.setattr(llm, "_get_client", lambda: client)
    return client


NOMINEES = [
    {"name": "Fable Road", "probability": 0.412, "movement_24h": 0.025, "opening_probability": 0.30},
    {"name": "Quiet Harbor", "probability": 0.33, "movement_24h": -0.02, "opening_probability": 0.35},
]
MOVERS = [{"name": "Fable Road", "category_name": "Best Picture", "movement_24h": 0.025, "probability": 0.412}]
AUDIT_PROMPT = 'Are these the same market?\nAnswer JSON: {"same_market": true/false, "confidence": 0.0-1.0}'
GOOD_BLURB = "Fable Road leads at 41.2%. The race tightened over the day."


def _slider(guess: int, answer: int, topic: str) -> dict:
    return {"card_kind": "chance", "topic": topic, "guess_value": guess, "answer_value": answer,
            "abs_error": abs(guess - answer), "is_correct": abs(guess - answer) <= 10}


RADAR_SUMMARY = radar.build_summary(
    [_slider(70, 80, "Stars")] * 9 + [_slider(40, 60, "Stars")] * 3 + [_slider(30, 16, "Sports")] * 5, [], {}
)
GOOD_REPORT = "You get 75% right, and a coin flip gets 50%. Movies are your strong suit."


def cu_prompt() -> str:
    return enrich_markets._CU_V2_PROMPT.format(
        name="Will the Marlow Owls win the 2021 Summit Series?", category="sports", source="kalshi",
        resolution_date="2021-10-01", outcomes="- Yes: 37%\n- No: 63%",
        measure_vocabulary=", ".join(sorted(enrich_markets.CU_FRAME_MEASURES)),
    )


@functools.lru_cache(maxsize=1)
def call_sites() -> tuple[dict, ...]:
    """Every ``complete_chat`` call in the app and its scripts, with the shape it asks for."""
    sites = []
    for root in ("app", "scripts"):
        for path in sorted((BACKEND / root).rglob("*.py")):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if not isinstance(node, ast.Call) or not node.args or not isinstance(node.args[0], ast.Constant):
                    continue
                name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                if name not in ("complete_chat", "complete_chat_detailed") or node.args[0].value not in llm_models.TASKS:
                    continue
                keywords = {k.arg: k.value for k in node.keywords if k.arg}
                literal = {}
                for key in ("max_output_tokens", "temperature", "response_format", "max_retries"):
                    if key in keywords:
                        try:
                            literal[key] = ast.literal_eval(keywords[key])
                        except ValueError:
                            literal[key] = None
                sites.append({
                    "task": node.args[0].value, "file": str(path.relative_to(BACKEND)), "line": node.lineno,
                    "json": literal.get("response_format") == JSON_MODE, "arguments": sorted(keywords), **literal,
                })
    return tuple(sites)


def held_site(task: str, file: str) -> dict:
    (site,) = [s for s in call_sites() if s["task"] == task and s["file"] == file]
    return site


def ask(monkeypatch, task: str, model: str, answer=None) -> tuple[StandIn, object]:
    """Send one request for ``task`` under ``model`` through its real call site."""
    use(monkeypatch, task, model)
    if task == "oscars_category_preview":
        client = client_answering(monkeypatch, answer or reply(GOOD_BLURB))
        return client, llm.generate_oscars_category_preview("Best Picture", NOMINEES)
    if task == "oscars_movers_summary":
        client = client_answering(monkeypatch, answer or reply(GOOD_BLURB))
        return client, llm.generate_oscars_movers_summary(MOVERS)
    if task == "audit_match":
        client = client_answering(monkeypatch, answer or reply('{"same_market": false, "confidence": 0.9}'))
        return client, llm.audit_match(AUDIT_PROMPT)
    if task == "radar_scout_report":
        client = client_answering(monkeypatch, answer or reply(GOOD_REPORT))
        return client, radar_service._ask_model(radar.scout_prompt(RADAR_SUMMARY, number=1))
    # cu_v2 asks from inside a database task. Its arguments are read off that call
    # site, so this follows the task if the task changes.
    site = held_site("cu_v2", "app/tasks/enrich_markets.py")
    client = StandIn(answer or reply('{"topic": "sports"}'))
    result = llm_request.complete_chat_detailed(
        "cu_v2", client, max_output_tokens=site["max_output_tokens"], temperature=site["temperature"],
        job_budget=llm_request.JobBudget(enrich_markets.CU_V2_COST_CAP_USD),
        messages=[{"role": "user", "content": cu_prompt()}], response_format=site["response_format"],
    )
    return client, result


# --- 1. the hold ----------------------------------------------------------------


def test_exactly_these_five_tasks_are_held_on_the_old_model():
    held = {task for task in llm_models.TASKS if llm_models.default_model_for_task(task) == LEGACY_MODEL}
    assert held == set(HELD)
    assert {s["task"] for s in call_sites()} >= set(HELD), "a held task with no call site needs no hold"


@pytest.mark.parametrize("task", HELD)
def test_a_held_task_asks_the_old_model_until_the_shutdown_date_and_the_replacement_from_it(task):
    assert llm_models.MODELS[LEGACY_MODEL].replacement == REPLACEMENT_MODEL
    assert llm_models.resolve_model(task, today=SHUTDOWN - timedelta(days=1)) == LEGACY_MODEL
    assert llm_models.resolve_model(task, today=SHUTDOWN) == REPLACEMENT_MODEL
    assert llm_models.resolve_model(task) == LEGACY_MODEL, "the day these tests run on is a held day"


@pytest.mark.parametrize("task", HELD)
def test_one_setting_releases_one_task_and_no_other(monkeypatch, task):
    use(monkeypatch, task, REPLACEMENT_MODEL)
    assert llm_models.resolve_model(task, today=A_HELD_DAY) == REPLACEMENT_MODEL
    assert all(llm_models.resolve_model(other, today=A_HELD_DAY) == LEGACY_MODEL for other in HELD if other != task)


# --- 2. the request -------------------------------------------------------------

#: What each held call site asks for: output limit, temperature, JSON mode, roles.
EXPECTED = {
    "cu_v2": (500, 0.1, True, ["user"]),
    "audit_match": (300, 0, True, ["user"]),
    "oscars_category_preview": (150, 0.2, False, ["user"]),
    "oscars_movers_summary": (100, 0.2, False, ["user"]),
    "radar_scout_report": (180, 0.4, False, ["system", "user"]),
}


@pytest.mark.parametrize("task", HELD)
def test_each_model_is_sent_the_arguments_it_takes_and_nothing_else(monkeypatch, task):
    limit, temperature, json_mode, roles = EXPECTED[task]
    sent = {}
    for model in BOTH_MODELS:
        client, _ = ask(monkeypatch, task, model)
        (request,) = client.sent
        sent[model] = request
        assert [m["role"] for m in request["messages"]] == roles
        assert request.get("response_format") == (JSON_MODE if json_mode else None)
    old = {k: v for k, v in sent[LEGACY_MODEL].items() if k not in ("messages", "response_format")}
    new = {k: v for k, v in sent[REPLACEMENT_MODEL].items() if k not in ("messages", "response_format")}
    assert old == {"model": LEGACY_MODEL, "max_tokens": limit, "temperature": temperature}
    # The replacement takes its limit under another name and is told not to reason,
    # which is what lets it keep the temperature and spend the whole limit on the answer.
    assert new == {"model": REPLACEMENT_MODEL, "max_completion_tokens": limit, "reasoning_effort": "none",
                   "temperature": temperature}
    assert sent[LEGACY_MODEL]["messages"] == sent[REPLACEMENT_MODEL]["messages"], "the same words to both"


@pytest.mark.parametrize("site", [s for s in call_sites() if s["task"] in HELD], ids=lambda s: f"{s['task']}@{s['file']}")
def test_no_held_call_site_names_a_model_or_a_limit_of_its_own(site):
    """A call site that set these itself would send the old model's arguments to the new one."""
    assert not {"model", "max_tokens", "max_completion_tokens", "reasoning_effort", "model_override"} & set(site["arguments"])
    assert site["max_output_tokens"] and site["temperature"] is not None


def test_every_prompt_sent_in_json_mode_says_json():
    """JSON mode refuses a request whose messages never say "JSON", under either model."""
    for task in ("cu_v2", "audit_match"):
        assert EXPECTED[task][2]
    assert "json" in cu_prompt().lower()
    audit = (BACKEND / "app/tasks/matching_audit.py").read_text(encoding="utf-8")
    assert audit.count("llm.audit_match(prompt)") == audit.count("Answer JSON: {") == 6
    script = (BACKEND / "scripts/audit_matching_quality.py").read_text(encoding="utf-8")
    assert script.count("ask_llm_judge(prompt)") == 2
    assert script.count('Return a JSON object with key "judgments"') + script.count('Return JSON with key "judgments"') == 2


def test_each_held_request_has_a_shape_a_task_already_on_the_replacement_sends():
    """Not proof that the replacement accepts it, but the same shape is already in use there."""
    sites = call_sites()
    moved = {(s["json"], "max_retries" in s["arguments"]) for s in sites
             if llm_models.default_model_for_task(s["task"]) == REPLACEMENT_MODEL}
    for site in (s for s in sites if s["task"] in HELD):
        assert (site["json"], "max_retries" in site["arguments"]) in moved, site
    moved_tasks = {s["task"] for s in sites if llm_models.default_model_for_task(s["task"]) == REPLACEMENT_MODEL}
    assert {"discover_metadata", "event_taxonomy", "hooks", "golf_live_commentary"} <= moved_tasks


def test_both_call_sites_of_a_task_ask_in_the_same_mode():
    by_task: dict[str, set] = {}
    for site in call_sites():
        if site["task"] in HELD:
            by_task.setdefault(site["task"], set()).add((site["json"], site["temperature"]))
    assert by_task["cu_v2"] == {(True, 0.1)} and by_task["audit_match"] == {(True, 0)}
    assert all(len(modes) == 1 for modes in by_task.values())
    # The radar asks while a person waits on the page: one try, then the plain report.
    assert held_site("radar_scout_report", "app/services/probability_radar_service.py")["max_retries"] == 0


# --- 3. the answer --------------------------------------------------------------

NO_ANSWER = {
    "nothing": reply(None),
    "a refusal": reply(None, refusal="I can't help with that."),
    "empty": reply(""),
    "only spaces": reply("  \n "),
}


@pytest.mark.parametrize("model", BOTH_MODELS)
@pytest.mark.parametrize("task", ["oscars_category_preview", "oscars_movers_summary"])
def test_an_oscars_blurb_is_a_whole_answer_or_no_blurb(monkeypatch, task, model):
    assert ask(monkeypatch, task, model)[1] == GOOD_BLURB
    assert ask(monkeypatch, task, model, reply(f'"{GOOD_BLURB}"'))[1] == GOOD_BLURB
    for name, answer in NO_ANSWER.items():
        assert ask(monkeypatch, task, model, answer)[1] is None, name
    # Cut off at the token limit: it used to go to the page as written.
    cut_off = reply("Fable Road leads at 41.2% and the rest of the", finish="length")
    assert ask(monkeypatch, task, model, cut_off)[1] is None


@pytest.mark.parametrize("model", BOTH_MODELS)
def test_an_audit_verdict_is_typed_or_it_is_no_verdict(monkeypatch, model):
    def verdict(content, **kwargs):
        return ask(monkeypatch, "audit_match", model, reply(content, **kwargs))[1]

    assert verdict('{"same_market": false, "confidence": 0.9, "reason": "r"}') == {
        "same_market": False, "confidence": 0.9, "reason": "r"}
    # The exact strings are taken for what they say; "false" used to read as yes.
    assert verdict('{"same_market": "false", "confidence": "0.9"}') == {"same_market": False, "confidence": 0.9}
    assert verdict('{"correct_link": " TRUE ", "confidence": 1}') == {"correct_link": True, "confidence": 1.0}
    assert verdict('{"matches_key": "null", "confidence": 0}') == {"matches_key": "null", "confidence": 0.0}
    for name, answer in NO_ANSWER.items():
        assert ask(monkeypatch, "audit_match", model, answer)[1] is None, name
    for unreadable in (
        '{"same_market": fal',  # cut off
        "[1]",  # not an object: its readers call .get on it
        '{"same_market": "probably"}', '{"same_market": null}', '{"is_game_level": 1}',
        '{"same_market": false, "confidence": "high"}', '{"same_market": false, "confidence": 85}',
        '{"same_market": false, "confidence": true}', '{"same_market": false, "confidence": null}',
        '{"home_coverage_ok": true, "away_coverage_ok": "no"}',
    ):
        assert verdict(unreadable) is None, unreadable
    assert verdict('{"same_market": tr', finish="length") is None


def test_every_yes_or_no_field_the_audit_reads_is_typed():
    """The audit reads these with a default that means "nothing to report"."""
    source = (BACKEND / "app/tasks/matching_audit.py").read_text(encoding="utf-8")
    for key in llm._AUDIT_VERDICT_BOOLEANS:
        assert f'result.get("{key}"' in source, key
    assert source.count('result.get("confidence", 0)') >= 6
    with pytest.raises(ValueError, match="neither true nor false"):
        llm._typed_audit_verdict({"away_coverage_ok": "maybe"})
    with pytest.raises(ValueError, match="not a number from 0 to 1"):
        llm._typed_audit_verdict({"confidence": float("nan")})
    with pytest.raises(ValueError, match="not a JSON object"):
        llm._typed_audit_verdict([1])


@pytest.mark.parametrize("model", BOTH_MODELS)
def test_a_radar_report_passes_its_filter_or_the_plain_report_stays(monkeypatch, model):
    use(monkeypatch, "radar_scout_report", model)
    monkeypatch.setenv(radar_service.SCOUT_MODEL_ENV, "true")

    def report(answer):
        client_answering(monkeypatch, answer)
        return asyncio.run(radar_service.write_scout_report(RADAR_SUMMARY, number=1))

    assert report(reply(GOOD_REPORT)) == GOOD_REPORT
    for name, answer in NO_ANSWER.items():
        assert report(answer) is None, name
    assert report(reply("You get 75% right, and a coin flip gets 50%. Movies are your", finish="length")) is None
    assert report(reply("You get 76% right, and a coin flip gets 50%. Movies are your strong suit.")) is None
    assert report(reply("You get 75% right, and a coin flip gets 50%. Bet on movies.")) is None
    monkeypatch.delenv(radar_service.SCOUT_MODEL_ENV)
    client = client_answering(monkeypatch, reply(GOOD_REPORT))
    assert asyncio.run(radar_service.write_scout_report(RADAR_SUMMARY, number=1)) is None and client.sent == []


def test_a_content_understanding_profile_is_never_made_from_a_non_answer():
    """A reply with no content used to be read as ``{}`` and written over the market's profile."""
    answer = enrich_markets._cu_v2_answer
    profile = {"topic": "sports", "stakes": 2}
    assert answer(reply(json.dumps(profile))) == profile
    assert answer(reply(f"```json\n{json.dumps(profile)}\n```")) == profile
    for name, non_answer in NO_ANSWER.items():
        with pytest.raises(ValueError, match="returned no profile"):
            answer(non_answer)
    with pytest.raises(ValueError, match=r"no profile \(it refused\)"):
        answer(NO_ANSWER["a refusal"])
    for empty in ("{}", '{"error": "cannot classify"}', '{"topic": null}', '{"topic": " "}', '{"topic": 3}'):
        with pytest.raises(ValueError, match="has no topic"):
            answer(reply(empty))
    with pytest.raises(json.JSONDecodeError):
        answer(reply('{"topic": "sports", "stakes":', finish="length"))
    with pytest.raises(ValueError, match="must be a JSON object"):
        answer(reply('["sports"]'))


def test_the_content_understanding_task_reads_its_answer_through_that_check():
    task = inspect.getsource(enrich_markets.enrich_cu_v2_profiles)
    assert task.count("raw = _cu_v2_answer(response)") == 1
    assert 'or "{}"' not in task, "an empty reply must not become an empty profile"
    # The raise lands in the task's own handler: counted, logged, nothing written.
    read, write = task.index("raw = _cu_v2_answer(response)"), task.index("update(_FUTURES_MARKETS_CU_WRITE)")
    handler = task.index('stats["errors"] += 1')
    assert read < write < handler


# --- 4. the cost ----------------------------------------------------------------


@pytest.mark.parametrize("task", HELD)
def test_the_same_request_reserves_no_more_under_the_replacement(monkeypatch, task):
    limit = EXPECTED[task][0]
    client, _ = ask(monkeypatch, task, REPLACEMENT_MODEL)
    messages = client.sent[0]["messages"]
    old = llm_models.cost_upper_bound_usd(LEGACY_MODEL, messages, limit)
    new = llm_models.cost_upper_bound_usd(REPLACEMENT_MODEL, messages, limit)
    assert 0 < new <= old
    # With no reasoning asked for, the whole limit is the visible answer under both.
    assert llm_models.MODELS[REPLACEMENT_MODEL].reasoning_effort == "none"


def test_a_held_call_is_booked_against_the_budget_under_either_model(monkeypatch):
    for model in BOTH_MODELS:
        budget = llm_request.JobBudget(enrich_markets.CU_V2_COST_CAP_USD)
        use(monkeypatch, "cu_v2", model)
        site = held_site("cu_v2", "app/tasks/enrich_markets.py")
        result = llm_request.complete_chat_detailed(
            "cu_v2", StandIn(reply('{"topic": "sports"}')), max_output_tokens=site["max_output_tokens"],
            temperature=site["temperature"], job_budget=budget,
            messages=[{"role": "user", "content": cu_prompt()}], response_format=site["response_format"],
        )
        assert result.model == model and result.cost_usd is not None and 0 < budget.spent_usd < 0.01
