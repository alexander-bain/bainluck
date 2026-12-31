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
import sys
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
    assert audit.count("llm.audit_match(prompt, decides=") == audit.count("Answer JSON: {") == 6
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
    with pytest.raises(ValueError, match=r"did not finish its profile \(stopped: length\)"):
        answer(reply('{"topic": "sports", "stakes":', finish="length"))
    with pytest.raises(json.JSONDecodeError):
        answer(reply('{"topic": "sports", "stakes":'))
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


# --- 3b. an answer the model did not finish, and a field of the wrong type ----------

#: Every stated reason a reply can end for other than the model finishing it.
UNFINISHED = ("length", "content_filter", "tool_calls", "function_call")
WHOLE_VERDICT = '{"same_market": false, "confidence": 0.9, "reason": "r"}'
WHOLE_PROFILE = '{"topic": "sports", "entities": [], "hook_facts": []}'


@pytest.mark.parametrize("reason", UNFINISHED)
@pytest.mark.parametrize("model", BOTH_MODELS)
def test_a_reply_the_model_did_not_finish_is_no_answer_however_whole_it_looks(monkeypatch, model, reason):
    """The Checker's cases: a blurb stopped by a content filter was published, a whole
    verdict marked "length" reached findings, and the radar took a well-formed report
    marked "length". The stop reason decides, not the shape of the text."""
    for task in ("oscars_category_preview", "oscars_movers_summary"):
        assert ask(monkeypatch, task, model, reply(GOOD_BLURB, finish=reason))[1] is None
        assert ask(monkeypatch, task, model, reply(GOOD_BLURB, finish="stop"))[1] == GOOD_BLURB
    assert ask(monkeypatch, "audit_match", model, reply(WHOLE_VERDICT, finish=reason))[1] is None
    assert ask(monkeypatch, "audit_match", model, reply(WHOLE_VERDICT, finish="stop"))[1] is not None
    assert ask(monkeypatch, "radar_scout_report", model, reply(GOOD_REPORT, finish=reason))[1] is None
    assert ask(monkeypatch, "radar_scout_report", model, reply(GOOD_REPORT, finish="stop"))[1] == GOOD_REPORT
    with pytest.raises(ValueError, match=f"did not finish its profile \\(stopped: {reason}\\)"):
        enrich_markets._cu_v2_answer(reply(WHOLE_PROFILE, finish=reason))
    assert enrich_markets._cu_v2_answer(reply(WHOLE_PROFILE, finish="stop"))["topic"] == "sports"


def test_a_reply_that_states_no_stop_reason_is_read_as_finished():
    """Older stand-ins and some SDK objects carry none; that is not a reason to refuse."""
    bare = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="Whole."))])
    assert llm_request.finished_text(bare) == "Whole."
    assert llm_request.finished_text(reply("Whole.", finish=None)) == "Whole."
    assert llm_request.finished_text(reply(None)) is None
    assert llm_request.finished_text(reply(["not", "text"])) is None


@pytest.mark.parametrize("field", ["entities", "hook_facts"])
@pytest.mark.parametrize("value", [True, 1, "marlow owls", {"name": "marlow owls"}])
def test_a_profile_whose_list_is_not_a_list_is_not_a_profile(field, value):
    """The Checker's case: ``entities: true`` was written, marked fresh, and broke the
    numbered Search read of every market beside it."""
    with pytest.raises(ValueError, match=f"{field} is not a list"):
        enrich_markets._cu_v2_answer(reply(json.dumps({"topic": "sports", field: value})))
    for fine in ([], [{"name": "marlow owls", "type": "team"}], None):
        assert enrich_markets._cu_v2_answer(reply(json.dumps({"topic": "sports", field: fine})))[field] == fine
    assert field not in enrich_markets._cu_v2_answer(reply('{"topic": "sports"}'))


@pytest.mark.parametrize("field", ["subtopic", "geography", "story_key", "temporal", "recurrence", "arc"])
@pytest.mark.parametrize("value", [True, 7, ["elections"], {"is": "elections"}])
def test_a_profile_whose_text_is_not_text_is_not_a_profile(field, value):
    with pytest.raises(ValueError, match=f"{field} is not text"):
        enrich_markets._cu_v2_answer(reply(json.dumps({"topic": "politics", field: value})))
    for fine in ("elections", None):
        assert enrich_markets._cu_v2_answer(reply(json.dumps({"topic": "politics", field: fine})))[field] == fine


def test_every_profile_field_is_checked_cleaned_or_coerced_before_anyone_reads_it():
    """Each field the writer stores is typed here, cleaned on the way in, or coerced where it is read."""
    task = inspect.getsource(enrich_markets.enrich_cu_v2_profiles)
    stored = set(__import__("re").findall(r'raw\.get\("([a-z_]+)"', task))
    typed = {"topic", *enrich_markets._CU_V2_LIST_FIELDS, *enrich_markets._CU_V2_TEXT_FIELDS}
    cleaned = {"frame", "junk_flags", "series_key", "event_date"}  # sanitize_cu_frame, cu_junk_flags, _cu_series_key, cu_unlinked_event_date
    coerced_on_read = {"stakes", "breadth", "oddity"}  # coerce_v2_rating
    unread_number = {"confidence"}  # stored for the record; no reader compares it
    assert stored == typed | cleaned | coerced_on_read | unread_number
    from app.utils.discover_llm_view import coerce_v2_rating

    assert [coerce_v2_rating(v) for v in ("3", 9, [1], None, "high")] == [3, 5, None, None, None]


def test_the_audit_script_reads_only_a_finished_object(monkeypatch, capsys):
    import importlib.util

    spec = importlib.util.spec_from_file_location("audit_script", BACKEND / "scripts/audit_matching_quality.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    whole = '{"judgments": [{"item_number": 1, "verdict": "clear"}]}'
    for model in BOTH_MODELS:
        use(monkeypatch, "audit_match", model)
        client = client_answering(monkeypatch, reply(whole))
        assert script.ask_llm_judge("Return JSON") == json.loads(whole)
        assert client.sent[0]["response_format"] == JSON_MODE
        for reason in UNFINISHED:
            client_answering(monkeypatch, reply(whole, finish=reason))
            assert script.ask_llm_judge("Return JSON") is None, reason
        for answer in (*NO_ANSWER.values(), reply("[1]"), reply('{"judgments": [')):
            client_answering(monkeypatch, answer)
            assert script.ask_llm_judge("Return JSON") is None
    assert "stopped: length" in capsys.readouterr().out


def _audit_script():
    import importlib.util

    spec = importlib.util.spec_from_file_location("audit_script", BACKEND / "scripts/audit_matching_quality.py")
    script = importlib.util.module_from_spec(spec)
    sys.modules["audit_script"] = script  # its dataclasses look their module up
    spec.loader.exec_module(script)
    return script


LABEL_ANSWER = {"judgments": [{"item_number": 1, "verdict": "misleading", "reason": "Vague", "suggestion": None}]}
TEAM_ANSWER = {"judgments": [{"item_number": 1, "verdict": "incorrect", "issue": "wrong_team", "reason": "Rival"}]}


def _audit_run(monkeypatch, tmp_path, capsys, label, team, *flags):
    """One offline ``--compare --save`` run of the script over one invented item."""
    script = _audit_script()
    future = {"clean_label": "Cup", "market_name": "River Cup", "outcome_name": "Marlow Owls", "source": "s",
              "_team": "Marlow Owls", "_side": "home", "display_category": "Title"}

    def detail(event, report, verbose, skip_llm):
        if not skip_llm:
            script.check_label_clarity_llm([future], "sport", report, verbose)
            script.check_team_matching_llm([future], "Marlow Owls", "Tarn Foxes", "sport", report, verbose)

    replies = iter((label, team))
    monkeypatch.setattr(script, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(script, "find_audit_event", lambda _id: {"id": 1})
    monkeypatch.setattr(script, "audit_event_detail", detail)
    monkeypatch.setattr(script, "ask_llm_judge", lambda _prompt: next(replies))
    monkeypatch.setattr(script.time, "sleep", lambda _s: None)
    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    monkeypatch.setattr(sys, "argv", ["audit", "--skip-grid", "--compare", "--save", *flags])
    script.main()
    return capsys.readouterr().out, json.loads((tmp_path / "latest.json").read_text())


@pytest.mark.parametrize("label, team, lost", [
    (LABEL_ANSWER, None, 1),
    (None, None, 2),
    ({"judgments": None}, {"judgments": []}, 2),
    ({"judgments": [{"item_number": "1", "verdict": "misleading"}]}, TEAM_ANSWER, 1),
    ({"judgments": [{"item_number": True, "verdict": "misleading"}]}, TEAM_ANSWER, 1),
    ({"judgments": [{"item_number": 1, "verdict": "mislabeled"}]}, TEAM_ANSWER, 1),
    ({"judgments": LABEL_ANSWER["judgments"] * 2}, TEAM_ANSWER, 1),
    ({"judgments": ["1"]}, TEAM_ANSWER, 1),
])
def test_an_audit_check_that_did_not_finish_fixes_nothing(monkeypatch, tmp_path, capsys, label, team, lost):
    """The Checker's case: a cut-short check read as fixed and became the next baseline."""
    _, first = _audit_run(monkeypatch, tmp_path, capsys, LABEL_ANSWER, TEAM_ANSWER)
    assert first["health_score"] == 87 and first["summary"]["total"] == 2 and first["unchecked"] == {"grid": "skipped"}

    said, kept = _audit_run(monkeypatch, tmp_path, capsys, label, team)
    assert kept == first and "Baseline NOT saved" in said
    assert "FIXED" not in said and f"NOT RECHECKED: {lost}" in said and "partial:" in said

    said, _ = _audit_run(monkeypatch, tmp_path, capsys, LABEL_ANSWER, TEAM_ANSWER)
    assert "NEW findings" not in said and "Persistent: 2" in said


def test_a_finished_clean_audit_still_says_fixed(monkeypatch, tmp_path, capsys):
    _audit_run(monkeypatch, tmp_path, capsys, LABEL_ANSWER, TEAM_ANSWER)
    clean = ({"judgments": [{"item_number": 1, "verdict": "clear"}]}, {"judgments": [{"item_number": 1, "verdict": "correct"}]})
    said, saved = _audit_run(monkeypatch, tmp_path, capsys, *clean)
    assert "FIXED since last run: 2" in said and saved["health_score"] == 100


def test_a_run_that_skips_the_judge_says_so(monkeypatch, tmp_path, capsys):
    _audit_run(monkeypatch, tmp_path, capsys, LABEL_ANSWER, TEAM_ANSWER)
    said, saved = _audit_run(monkeypatch, tmp_path, capsys, None, None, "--skip-llm")
    assert "FIXED" not in said and "NOT RECHECKED: 2" in said and saved["unchecked"] == {"grid": "skipped", "label_clarity": "skipped", "team_matching": "skipped"}
    said, _ = _audit_run(monkeypatch, tmp_path, capsys, LABEL_ANSWER, TEAM_ANSWER)
    assert "NEW findings" not in said and "Not comparable: 2" in said


def test_a_failed_read_clears_nothing(monkeypatch, tmp_path, capsys):
    """The Checker's case: the related-futures read timed out and both findings read as fixed."""
    script = _audit_script()
    event = {"id": 321, "home_team": "Marlow Owls", "away_team": "Tarn Foxes", "sport": "pell", "status": "scheduled",
             "home_team_logo": "x", "away_team_logo": "x"}
    future = {"clean_label": "Cup", "market_name": "River Cup", "outcome_name": "Marlow Owls", "source": "s", "display_category": "Title"}
    state = {"down": False, "team": TEAM_ANSWER}

    def read(path, params=None):
        if path.endswith("/related-futures"):
            if state["down"]:
                raise TimeoutError("offline")
            return {"home_team_futures": [dict(future)], "away_team_futures": []}
        return event if path == "/api/events/321" else {"items": []}

    monkeypatch.setattr(script, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(script, "api_get", read)
    for quiet in ("check_hero_probability_sanity", "check_missing_team_data"):
        monkeypatch.setattr(script, quiet, lambda *_a: None)
    monkeypatch.setattr(script, "ask_llm_judge", lambda prompt: LABEL_ANSWER if "label clarity" in prompt else state["team"])
    monkeypatch.setattr(script.time, "sleep", lambda _s: None)
    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    monkeypatch.setattr(sys, "argv", ["audit", "--event-id", "321", "--skip-grid", "--compare", "--save"])

    def run():
        script.main()
        return capsys.readouterr().out, json.loads((tmp_path / "latest.json").read_text())

    _, first = run()
    assert first["health_score"] == 87
    state["down"] = True
    said, kept = run()
    assert kept == first and "FIXED" not in said and "NOT RECHECKED: 2" in said and "partial:" in said
    state["down"] = False
    said, _ = run()
    assert "NEW findings" not in said and "Persistent: 2" in said

    # "Uncertain" is an answer the prompt offers. It clears nothing.
    before = json.loads((tmp_path / "latest.json").read_text())
    state["team"] = {"judgments": [{"item_number": 1, "verdict": "uncertain"}]}
    said, kept = run()
    assert kept == before and "FIXED" not in said and "NOT RECHECKED: 1" in said and "1 undecided" in said
    state["team"] = {"judgments": [{"item_number": 1, "verdict": "correct"}]}
    said, _ = run()
    assert "FIXED since last run: 1" in said


def _feed_run(monkeypatch, tmp_path, capsys):
    """Offline ``--compare --save`` runs over one invented event and the feed it may be in."""
    script = _audit_script()
    monkeypatch.setattr(script, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(script, "check_missing_team_data", lambda *_a: None)

    def run(event_id, feed_items, *, home="Marlow Owls", detail=0.50):
        event = {"id": event_id, "home_team": home, "away_team": "Tarn Foxes", "sport": "pell", "status": "scheduled",
                 "current_odds": {"home_probability": detail, "away_probability": 0.50}}
        rest = {"home_team_futures": [], "away_team_futures": []}
        monkeypatch.setattr(script, "api_get", lambda path, params=None: (
            rest if path.endswith("/related-futures") else {"items": feed_items} if path == "/api/feed" else event))
        monkeypatch.setattr(sys, "argv", ["audit", "--event-id", str(event_id), "--skip-grid", "--skip-llm", "--compare", "--save"])
        script.main()
        return capsys.readouterr().out, json.loads((tmp_path / "latest.json").read_text())

    return run


def _in_feed(event_id, home):
    return {"data": {"id": event_id, "current_odds": {"home_probability": home}}}


@pytest.mark.parametrize("feed", [
    [_in_feed(i, 0.72) for i in range(1000, 1100)],  # a full feed without the event
    [],
    [_in_feed(321, None)],
    [{"data": {"id": 321}}],
])
def test_an_event_the_feed_does_not_show_clears_nothing(monkeypatch, tmp_path, capsys, feed):
    """The Checker's case: the event left the feed, and its mismatch read as fixed at 100."""
    run = _feed_run(monkeypatch, tmp_path, capsys)
    _, first = run(321, [_in_feed(321, 0.72)])
    assert [f["check"] for f in first["findings"]] == ["feed_detail_mismatch"]

    said, kept = run(321, feed)
    assert kept == first and "Baseline NOT saved" in said and "partial:" in said
    assert "FIXED" not in said and "NOT RECHECKED: 1" in said and "from last run" not in said

    said, _ = run(321, [_in_feed(321, 0.72)])
    assert "NEW findings" not in said and "Persistent: 1" in said
    said, saved = run(321, [_in_feed(321, 0.50)])
    assert "FIXED since last run: 1" in said and saved["health_score"] == 100


def test_an_event_outside_the_feed_can_still_start_a_baseline(monkeypatch, tmp_path, capsys):
    run = _feed_run(monkeypatch, tmp_path, capsys)
    _, saved = run(321, [])
    assert saved["unchecked"]["feed_detail_mismatch"] == "unavailable"
    said, _ = run(321, [_in_feed(321, 0.72)])
    assert "NEW findings" not in said and "Not comparable: 1" in said


def test_the_same_kind_of_finding_on_another_event_is_not_persistent(monkeypatch, tmp_path, capsys):
    """The Checker's case: another event with the same kind of mismatch read as unchanged."""
    run = _feed_run(monkeypatch, tmp_path, capsys)
    run(321, [_in_feed(321, 0.72)])
    said, saved = run(654, [_in_feed(654, 0.72)], home="Pell Badgers")
    assert "Persistent" not in said and "FIXED" not in said and "NEW findings" not in said
    assert "NOT RECHECKED: 1" in said and "Not comparable: 1" in said and "from last run" not in said
    assert saved["event_id"] == 654
    said, _ = run(654, [_in_feed(654, 0.72)], home="Pell Badgers")
    assert "Persistent: 1" in said


def test_another_events_run_becomes_the_baseline_though_the_feed_lacks_it(monkeypatch, tmp_path, capsys):
    run = _feed_run(monkeypatch, tmp_path, capsys)
    run(321, [_in_feed(321, 0.72)])
    _, saved = run(654, [])
    assert saved["event_id"] == 654


def test_a_missing_side_does_not_repair_the_sum(monkeypatch, tmp_path, capsys):
    run = _feed_run(monkeypatch, tmp_path, capsys)
    _, first = run(321, [_in_feed(321, 0.90)], detail=0.90)
    assert [f["check"] for f in first["findings"]] == ["hero_probability_sum"]
    said, kept = run(321, [_in_feed(321, 0.90)], detail=None)
    assert kept == first and "FIXED" not in said and "NOT RECHECKED: 1" in said


@pytest.mark.parametrize("empty", [{}, {"teams": []}, {"teams": [{"name": "Marlow Owls"}], "columns": []}])
def test_an_empty_grid_clears_nothing(monkeypatch, empty):
    script = _audit_script()
    old = script.AuditReport(grid_league="pell")
    old.add(script.AuditFinding("grid_fill_rate", "critical", "grid", "y", {"column": "Cup"}))
    monkeypatch.setattr(script, "api_get", lambda *_a: empty)
    now = script.AuditReport(grid_league="pell")
    script.audit_championship_grid("golf", now, False)
    said = now.summary(baseline=old.to_json())
    assert "FIXED" not in said and "NOT RECHECKED: 1" in said and "incomplete" in now.unchecked.values()


def _team_run(monkeypatch, tmp_path, capsys):
    """Offline ``--compare --save`` runs over listed team items and one verdict for each."""
    script = _audit_script()
    monkeypatch.setattr(script, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(script, "find_audit_event", lambda _id: {"id": 321})
    monkeypatch.setattr(script.time, "sleep", lambda _s: None)
    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    monkeypatch.setattr(sys, "argv", ["audit", "--skip-grid", "--compare", "--save"])

    def run(items, verdict_of):
        def judge(prompt):
            asked = [line.split("Outcome: ")[1] for line in prompt.splitlines() if "Outcome: " in line]
            return {"judgments": [{"item_number": n, "verdict": verdict_of(name), "issue": None, "reason": "r"}
                                  for n, name in enumerate(asked, 1)]}

        rows = [{"_team": "Marlow Owls", "_side": "home", "market_name": "River Cup", "outcome_name": name, "source": "s"}
                for name in items]
        monkeypatch.setattr(script, "ask_llm_judge", judge)
        monkeypatch.setattr(script, "audit_event_detail", lambda _e, report, verbose, _s: script.check_team_matching_llm(
            rows, "Marlow Owls", "Tarn Foxes", "pell", report, verbose))
        script.main()
        return capsys.readouterr().out, json.loads((tmp_path / "latest.json").read_text())

    return run


def test_a_first_decision_is_not_a_new_fault(monkeypatch, tmp_path, capsys):
    """The Checker's case: uncertain, then incorrect, read as a new finding and a drop."""
    run = _team_run(monkeypatch, tmp_path, capsys)
    _, saved = run(["Ada"], lambda _n: "uncertain")
    assert len(saved["undecided"]) == 1 and saved["health_score"] == 100
    said, saved = run(["Ada"], lambda _n: "incorrect")
    assert "NEW findings" not in said and "Not comparable: 1" in said and "from last run" not in said
    assert saved["health_score"] == 90

    said, kept = run(["Ada"], lambda _n: "uncertain")
    assert kept == saved and "NOT RECHECKED: 1" in said and "FIXED" not in said
    said, _ = run(["Ada"], lambda _n: "incorrect")
    assert "Persistent: 1" in said
    said, _ = run(["Ada"], lambda _n: "correct")
    assert "FIXED since last run: 1" in said
    said, _ = run(["Ada"], lambda _n: "incorrect")
    assert "NEW findings: 1" in said  # decided both times, so this one is new


def test_an_item_past_the_limit_was_not_looked_at(monkeypatch, tmp_path, capsys):
    """The Checker's case: the flagged item moved to place 51 and read as fixed, then as new."""
    run = _team_run(monkeypatch, tmp_path, capsys)
    names = [f"Player {n:02d}" for n in range(1, 52)]
    swapped = [*names[:49], names[50], names[49]]

    def only_the_fiftieth(name):
        return "incorrect" if name == "Player 50" else "correct"

    said, first = run(names, only_the_fiftieth)
    assert first["health_score"] == 90 and len(first["unasked"]) == 1 and "1 past the limit" in said
    said, kept = run(swapped, only_the_fiftieth)
    assert kept == first and "FIXED" not in said and "NOT RECHECKED: 1" in said and "from last run" not in said
    said, _ = run(names, only_the_fiftieth)
    assert "NEW findings" not in said and "Persistent: 1" in said
    # The other way round: an item first reached now is not a new fault either.
    said, _ = run(swapped[:50], lambda name: "incorrect" if name == "Player 51" else "correct")
    assert "NEW findings" not in said and "Not comparable: 1" in said


@pytest.mark.parametrize("ids", [True, False])
@pytest.mark.parametrize("first, second", [("s1", "s2"), ("s2", "s1"), ("s1", "s1")])
def test_a_skipped_twin_does_not_hold_back_a_decision(monkeypatch, tmp_path, capsys, first, second, ids):
    """The Checker's case: one outcome from two sources, one inside the limit and one past it."""
    script = _audit_script()
    monkeypatch.setattr(script, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(script.time, "sleep", lambda _s: None)
    monkeypatch.setattr(script, "check_missing_team_data", lambda *_a: None)
    monkeypatch.setattr(script, "check_label_clarity_llm", lambda *_a: None)
    monkeypatch.setattr(script, "check_cross_source_display_dupes", lambda *_a: None)
    monkeypatch.setattr(script, "check_duplicate_display_labels", lambda *_a: None)
    monkeypatch.setenv("OPENAI_API_KEY", "offline")
    monkeypatch.setattr(sys, "argv", ["audit", "--event-id", "321", "--skip-grid", "--compare", "--save"])
    rows = [{"market_name": f"Cup {n}", "outcome_name": f"Ash {n}", "source": "s1", "outcome_id": n} for n in range(49)]
    rows += [{"market_name": "Spring Cup Winner", "outcome_name": "Cedar", "source": s, "outcome_id": n}
             for n, s in ((101, first), (102, second))]
    if not ids:
        for row in rows:
            del row["outcome_id"]
    event = {"id": 321, "home_team": "Marlow Owls", "away_team": "Tarn Foxes", "sport": "pell", "status": "scheduled",
             "current_odds": {"home_probability": 0.50, "away_probability": 0.50}}

    def judge(prompt):
        asked = [line.split("Outcome: ")[1] for line in prompt.splitlines() if "Outcome: " in line]
        return {"judgments": [{"item_number": n, "verdict": "incorrect" if name == "Cedar" else "correct", "issue": None, "reason": "r"}
                              for n, name in enumerate(asked, 1)]}

    def run(feed):
        monkeypatch.setattr(script, "ask_llm_judge", judge)
        monkeypatch.setattr(script, "api_get", lambda path, params=None: (
            {"home_team_futures": [dict(r) for r in rows], "away_team_futures": []} if path.endswith("/related-futures")
            else {"items": [_in_feed(321, feed)]} if path == "/api/feed" else event))
        script.main()
        return capsys.readouterr().out, json.loads((tmp_path / "latest.json").read_text())["health_score"]

    _, clean = run(0.50)
    said, worse = run(0.72)
    assert worse == clean - 10 and "NEW findings: 1" in said and "Baseline saved" in said
    said, same = run(0.72)
    assert same == worse and "NEW findings" not in said and "Persistent: 2" in said
    said, healed = run(0.50)
    assert healed == clean and "FIXED since last run: 1" in said


def test_two_sources_of_one_outcome_are_counted_as_the_score_counts_them():
    script = _audit_script()
    report = script.AuditReport(event_id=321)
    for source in ("s1", "s2"):
        report.add(script.AuditFinding("team_matching", "critical", "related_futures", "x",
                                       {"team": "Marlow Owls", "market": "River Cup", "outcome": "Cedar", "source": source}))
    assert report.health_score == 80 and len(report.finding_fingerprints) == 2
    ids = script.AuditReport(event_id=321)
    for outcome_id in (5, 6):  # two markets of one source under the same words
        ids.add(script.AuditFinding("team_matching", "critical", "related_futures", "x",
                                    {"team": "Marlow Owls", "market": "River Cup", "source": "s1", "outcome_id": outcome_id}))
    assert len(ids.finding_fingerprints) == 2


def test_two_faults_of_one_check_are_two_findings():
    """The score charges each, so the comparison has to tell them apart too."""
    script = _audit_script()
    matchups = script.AuditReport()
    script.check_matchup_probability_sums(
        [{"merge_group": "matchup", "source": "s", "market_id": m, "probability": 0.9} for m in (1, 1, 2, 2)], matchups)
    teams = script.AuditReport()
    script.check_grid_team_identity(
        {"teams": [{"name": f"Owls {i}", "team_id": i, "logo_url": "x", "record": "1-0"} for i in (1, 1, 2, 2)]}, "nba", teams)
    rounds = script.AuditReport()
    cells = {k: {"merged_probability": p} for k, p in (("a", 0.2), ("b", 0.4), ("c", 0.6))}
    script.check_grid_monotonicity(
        {"teams": [{"name": "Owls", "cells": cells}], "columns": [{"key": k, "label": k} for k in "abc"]}, rounds)
    for report in (matchups, teams, rounds):
        assert len(report.findings) == 2 == len(report.finding_fingerprints), report.findings


def test_a_baseline_from_before_the_finer_identity_is_not_compared_on_it():
    script = _audit_script()

    def report(details):
        made = script.AuditReport(event_id=321)
        made.add(script.AuditFinding("team_matching", "critical", "related_futures", "x", details))
        made.add(script.AuditFinding("hero_probability_sum", "critical", "event_detail", "y"))
        return made

    words = {"team": "Marlow Owls", "market": "River Cup", "outcome": "Cedar"}
    old = report(words).to_json()
    del old["identity_version"]
    said = report({**words, "source": "s1", "outcome_id": 5}).summary(baseline=old)
    assert "FIXED" not in said and "NEW findings" not in said
    assert "NOT RECHECKED: 1" in said and "Not comparable: 1" in said and "Persistent: 1" in said


def test_two_outcomes_of_one_market_are_two_items(monkeypatch, tmp_path, capsys):
    run = _team_run(monkeypatch, tmp_path, capsys)
    run(["Ada", "Bo"], lambda name: "incorrect" if name == "Ada" else "correct")
    said, _ = run(["Ada", "Bo"], lambda name: "incorrect" if name == "Bo" else "correct")
    assert "FIXED since last run: 1" in said and "NEW findings: 1" in said and "Persistent" not in said


def test_two_clean_events_have_no_score_change_between_them(monkeypatch, tmp_path, capsys):
    run = _feed_run(monkeypatch, tmp_path, capsys)
    run(321, [_in_feed(321, 0.50)])
    said, _ = run(654, [_in_feed(654, 0.50)])
    assert "from last run" not in said
    said, _ = run(654, [_in_feed(654, 0.50)])
    assert "from last run" in said


def test_another_event_is_not_the_last_one_repaired():
    script = _audit_script()
    old = script.AuditReport(event_id=1, grid_league="pell")
    found = script.AuditFinding("team_matching", "critical", "related_futures", "x", {"team": "Marlow Owls"})
    grid = script.AuditFinding("grid_fill_rate", "critical", "grid", "y", {"column": "Cup"})
    old.add(found)
    old.add(grid)
    said = script.AuditReport(event_id=2, grid_league="pell").summary(baseline=old.to_json())
    assert "FIXED since last run: 1" in said and "NOT RECHECKED: 1" in said


AUDIT_DECISIONS = [
    ("same_market",), ("matches_key", "confidence"), ("correct_link",),
    ("is_game_level", "confidence"), ("home_coverage_ok", "away_coverage_ok"), ("team_name", "confidence"),
]


@pytest.mark.parametrize("decides", AUDIT_DECISIONS)
def test_a_reply_without_the_decision_is_no_verdict(monkeypatch, decides):
    whole = {"same_market": True, "matches_key": None, "correct_link": True, "is_game_level": False,
             "home_coverage_ok": True, "away_coverage_ok": True, "team_name": None, "confidence": 0.3}
    use(monkeypatch, "audit_match", REPLACEMENT_MODEL)
    client_answering(monkeypatch, reply(json.dumps(whole)))
    assert llm.audit_match(AUDIT_PROMPT, decides=decides) == whole  # an offered null is a decision
    for missing in decides:
        client_answering(monkeypatch, reply(json.dumps({k: v for k, v in whole.items() if k != missing} | {"reason": "unsure"})))
        assert llm.audit_match(AUDIT_PROMPT, decides=decides) is None, missing
    client_answering(monkeypatch, reply('{"reason": "insufficient information", "confidence": 0.3}'))
    assert llm.audit_match(AUDIT_PROMPT, decides=decides) is None


def test_every_audit_phase_names_the_decision_its_prompt_asks_for():
    import re

    source = (BACKEND / "app/tasks/matching_audit.py").read_text(encoding="utf-8")
    phases = source.split("Answer JSON: ")[1:]
    assert len(phases) == len(AUDIT_DECISIONS)
    for phase, decides in zip(phases, AUDIT_DECISIONS, strict=True):
        asked, after = phase.split("llm.audit_match(prompt, decides=", 1)
        assert after.startswith("(" + ", ".join(f'"{k}"' for k in decides) + ("," if len(decides) == 1 else "") + ")")
        assert all(f'\\"{key}\\"' in asked for key in decides)
        # Everything the finding compares is one of them.
        condition = re.search(r"\n +if .*result\.get.*:|\n +\w+ = result\.get.*\n +if .*:", after)[0]
        assert set(re.findall(r'result\.get\("(\w+)"', condition)) <= set(decides)


def test_a_server_audit_counts_what_was_answered():
    from app.tasks import matching_audit

    assert matching_audit._audit_status(2, 0) == "no_verdicts"
    assert matching_audit._audit_status(2, 1) == matching_audit._audit_status(0, 0) == "success"
    source = inspect.getsource(matching_audit)
    assert source.count("asked += 1") == source.count("answered += 1") == source.count("llm.audit_match(prompt, decides=") == 6
    assert source.count('"status": _audit_status(asked, answered)') == 3


@pytest.mark.parametrize("field", ["entities", "hook_facts"])
@pytest.mark.parametrize("value", [True, 1, 2.5])
def test_a_stored_profile_with_a_broken_list_does_not_break_its_readers(field, value):
    """A profile stored before the writer checked: one bad row must not take its neighbours' read with it."""
    from app.utils.discover_llm_view import v2_profile_as_v1_shape

    broken = {"schema_version": 2, "topic": "sports", "stakes": 2, "breadth": 2,
              "entities": [{"name": "marlow owls"}], "hook_facts": [{"type": "stat", "text": "A fact."}], field: value}
    view = v2_profile_as_v1_shape(broken)
    assert view["topic"] == "sports"
    assert view["entities"] == ([] if field == "entities" else ["marlow owls"])
    assert view["why_interesting"] == ("" if field == "hook_facts" else "A fact.")


AUDIT_TEXT_FIELDS = ("pattern_category", "reason", "suggested_rule", "matches_key", "team_a", "team_b", "team_name")


@pytest.mark.parametrize("field", AUDIT_TEXT_FIELDS)
def test_an_audit_verdict_whose_text_is_not_text_is_no_verdict(monkeypatch, field):
    """The Checker's case: a one-element list for ``pattern_category`` reached the report
    and failed there as an unhashable key, for all six kinds of finding."""
    def verdict(value):
        content = json.dumps({"same_market": False, "confidence": 0.9, field: value})
        return ask(monkeypatch, "audit_match", REPLACEMENT_MODEL, reply(content))[1]

    for not_text in (["dated_bucket"], {"id": "dated_bucket"}, 7, True):
        assert verdict(not_text) is None, not_text
    assert verdict("dated_bucket")[field] == "dated_bucket"
    assert verdict(None)[field] is None


def test_every_text_field_the_audit_reads_is_typed():
    source = (BACKEND / "app/tasks/matching_audit.py").read_text(encoding="utf-8")
    read = set(__import__("re").findall(r'result\.get\("([a-z_]+)"', source))
    assert read == set(llm._AUDIT_VERDICT_BOOLEANS) | set(llm._AUDIT_VERDICT_TEXT) | {"confidence"}
    assert set(AUDIT_TEXT_FIELDS) == set(llm._AUDIT_VERDICT_TEXT)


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
