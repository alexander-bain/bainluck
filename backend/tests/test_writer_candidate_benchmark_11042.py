"""The offline writer benchmark (#11042): a person first, then a calibrated judge.

Everything here is synthetic: invented markets, invented grades, and stand-in clients
that answer from memory. No test reaches a model, a database or the network, and the
module's one way to a live model refuses to open under a test run.
"""

from __future__ import annotations

import ast
import dataclasses
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services import llm_models, llm_request
from scripts.evals import writer_candidate_benchmark as bench

BACKEND = Path(__file__).resolve().parents[1]
MODULE = BACKEND / "scripts" / "evals" / "writer_candidate_benchmark.py"
FROZEN_AT = datetime(2021, 1, 5, 12, 0, tzinfo=timezone.utc)

GULLS = "Will the Harbor Gulls win the 2021 Coastal Series?"
OWLS = "Will the Marlow Owls reach the 2021 Summit Series?"


def rodeo_input(market_id: int = 9001, name: str = GULLS) -> dict:
    return {
        "market_id": market_id,
        "name": name,
        "description": "Resolves Yes if the team named in the title wins the 2021 title.",
        "resolution_date": "2021-06-30T00:00:00+00:00",
        "source": "kalshi",
        "venue_id": f"KXCUP-{market_id}",
        "outcome_name": "Yes",
        "outcome_id": market_id + 1,
        "rendered_percent": 37,
        "topic": "sports",
        "outcome_count": 2,
    }


def lines_input(market_id: int = 7001, name: str = OWLS) -> dict:
    return {
        "data": {
            "id": market_id,
            "name": name,
            "sport_name": "baseball",
            "market_type": "binary",
            "resolution_date": "2021-10-01",
            "top_outcomes": [
                {"name": "Yes", "rendered_percent": 37},
                {"name": "No", "rendered_percent": 63},
            ],
        },
        "headline": None,
        "context_summary": None,
        "reason": None,
    }


def rodeo_answer(statement: str, sub: str = "This settles by June 30, 2021.") -> str:
    return json.dumps({"prompt": statement, "sub": sub, "sub_sources": ["resolution_date"]})


GOOD_RODEO = rodeo_answer("The Harbor Gulls win the 2021 Coastal Series")
GOOD_LINES = json.dumps({"name_line": "Marlow Owls to reach the 2021 Summit Series", "second_line": ""})


class StandInClients:
    """Both providers' clients, answering from a function and recording every request."""

    def __init__(self, answer, *, usage: bool = True):
        self.answer = answer
        self.usage = usage
        self.sent: list[dict] = []
        self.anthropic = SimpleNamespace(messages=SimpleNamespace(create=self._anthropic))
        self.openai = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=self._openai)))

    def both(self) -> dict:
        return {"anthropic": self.anthropic, "openai": self.openai}

    def _anthropic(self, **payload):
        self.sent.append(payload)
        text = self.answer(payload)
        usage = SimpleNamespace(input_tokens=400, output_tokens=60) if self.usage else None
        return SimpleNamespace(content=[SimpleNamespace(text=text)], usage=usage)

    def _openai(self, **payload):
        self.sent.append(payload)
        text = self.answer(payload)
        usage = SimpleNamespace(prompt_tokens=400, completion_tokens=60) if self.usage else None
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=text))], usage=usage)


@pytest.fixture
def budget(tmp_path):
    with bench.capped_spend(tmp_path) as job:
        yield job


def run(task, inputs, clients, budget, **kwargs):
    return bench.run_writers(
        task, inputs, bench.candidates_for(task), clients=clients.both(), budget=budget,
        frozen_at=FROZEN_AT, **kwargs,
    )


# --- grades -------------------------------------------------------------------


@pytest.mark.parametrize(
    "grade, folded",
    [("great", "great"), ("Keep", "keep"), ("fix", "reject"), ("dull", "reject"), ("drop", "reject"),
     ("shareable", "keep"), ("neither", "reject")],
)
def test_a_persons_five_grades_fold_to_great_keep_or_reject(grade, folded):
    assert bench.three_way(grade) == folded


def test_an_unknown_grade_is_refused_not_guessed():
    with pytest.raises(ValueError):
        bench.three_way("maybe")


# --- a person first: calibration ----------------------------------------------


def spec(task: str = bench.RODEO_TASK, label: str = "opus", effort=None) -> bench.JudgeSpec:
    """A judge for the tests: by default the one that writes no candidate's cards."""
    return bench.judge_spec(task, label, effort)


ANOTHER_WRITER = "a-writer-that-judges-nothing"


def by_others(keys) -> bench.Authors:
    """Every card at these places was written by a model that is nobody's judge."""
    return bench.Authors(by_key={key: frozenset({ANOTHER_WRITER}) for key in keys})


def authors_for(tmp_path, *batch_paths, model=ANOTHER_WRITER) -> list[str]:
    """Private authorship files for these batch files, as the calibrate command reads them."""
    files = []
    for path in batch_paths:
        batch_id = json.loads(Path(path).read_text())["batch_id"]
        file = Path(tmp_path) / f"authors-{batch_id}.json"
        file.write_text(json.dumps({"batch_id": batch_id, "models": {"either side": model}}))
        files.append(str(file))
    return files


def graded(use: int, reject: int) -> dict[str, str]:
    grades = {f"u{i:03d}": ("great" if i % 4 == 0 else "keep") for i in range(use)}
    grades.update({f"r{i:03d}": ("fix", "dull", "drop")[i % 3] for i in range(reject)})
    return grades


def judge_like(human: dict[str, str], *, wrong: tuple[str, ...] = ()) -> dict[str, str]:
    flip = {"great": "drop", "keep": "drop", "fix": "keep", "dull": "keep", "drop": "keep"}
    return {key: (flip[grade] if key in wrong else grade) for key, grade in human.items()}


def test_a_judge_that_agrees_with_the_person_is_calibrated():
    human = graded(40, 30)
    result = bench.calibrate(human, judge_like(human, wrong=("u001", "r001")), spec(), authors=by_others(human))
    assert result.calibrated and result.reasons == ()
    assert result.cards == 70
    assert result.use_agreement == pytest.approx(68 / 70)
    assert result.reject_recall == pytest.approx(29 / 30)
    assert result.confusion["reject"]["reject"] == 29


def test_great_against_keep_is_reported_but_is_not_what_the_bar_measures():
    human = graded(40, 30)
    judged = {k: ("keep" if g == "great" else g) for k, g in human.items()}
    result = bench.calibrate(human, judged, spec(), authors=by_others(human))
    assert result.calibrated
    assert result.use_agreement == 1.0
    assert result.three_way_agreement == pytest.approx(60 / 70)


@pytest.mark.parametrize(
    "human, judged, reason",
    [
        (graded(15, 15), None, "only 30 cards"),
        (graded(60, 4), None, "to reject"),
        (graded(4, 60), None, "to use"),
        (graded(40, 30), "every third wrong", "lower bound"),
        (graded(40, 30), "waves every card through", "rejects 0.00 of the cards the person rejected"),
        (graded(40, 30), "ten missing", "10 graded cards have no judge grade"),
    ],
)
def test_a_judge_short_of_the_bar_is_not_calibrated_and_says_why(human, judged, reason):
    if judged is None:
        answers = judge_like(human)
    elif judged == "every third wrong":
        answers = judge_like(human, wrong=tuple(sorted(human)[::3]))
    elif judged == "waves every card through":
        answers = {key: "keep" for key in human}
    else:
        answers = {key: grade for key, grade in judge_like(human).items() if key not in sorted(human)[:10]}
    result = bench.calibrate(human, answers, spec(), authors=by_others(human))
    assert not result.calibrated
    assert any(reason in line for line in result.reasons), result.reasons


def test_a_calibration_read_back_from_a_file_has_the_bar_applied_again():
    human = graded(40, 30)
    failed = bench.calibrate(human, {key: "keep" for key in human}, spec(), authors=by_others(human))
    payload = json.loads(json.dumps(failed.to_json()))
    payload["reasons"], payload["calibrated"], payload["reject_recall"] = [], True, 1.0
    reread = bench.Calibration.from_json(payload)
    assert not reread.calibrated
    assert reread.fingerprint == failed.fingerprint

    passed = bench.calibrate(human, judge_like(human), spec(), authors=by_others(human))
    assert bench.Calibration.from_json(json.loads(json.dumps(passed.to_json()))) == passed

    partial = {key: grade for key, grade in judge_like(human).items() if key not in ("u000", "r000")}
    unfinished = bench.calibrate(human, partial, spec(), authors=by_others(human))
    reread = bench.Calibration.from_json(json.loads(json.dumps(unfinished.to_json())))
    assert reread == unfinished and not reread.calibrated and reread.ungraded_by_judge == 2


def passing_calibration(judge: bench.JudgeSpec) -> bench.Calibration:
    human = graded(40, 30)
    return bench.calibrate(human, judge_like(human), judge, authors=by_others(human))


def test_only_this_judges_own_passing_calibration_is_accepted():
    judge = spec()
    assert bench.require_calibrated(passing_calibration(judge), judge).calibrated
    with pytest.raises(bench.UncalibratedJudge, match="no calibration"):
        bench.require_calibrated(None, judge)
    human = graded(40, 30)
    with pytest.raises(bench.UncalibratedJudge, match="did not reach the bar"):
        bench.require_calibrated(bench.calibrate(human, {k: "keep" for k in human}, judge, authors=by_others(human)), judge)


@pytest.mark.parametrize(
    "other",
    [
        lambda: spec(label="sonnet"),
        lambda: spec(effort="low"),
        lambda: spec(task=bench.CARD_LINES_TASK),
        lambda: bench.JudgeSpec(**{**spec().__dict__, "prompt_digest": "0" * 16}),
    ],
    ids=["model", "effort", "writer", "instructions"],
)
def test_a_calibration_for_another_judge_does_not_carry_over(other):
    with pytest.raises(bench.UncalibratedJudge, match="another judge"):
        bench.require_calibrated(passing_calibration(spec()), other())


def test_a_calibration_made_against_a_looser_bar_does_not_count():
    human = graded(12, 12)
    loose = bench.CalibrationBar(min_cards=10, min_per_side=5, min_use_agreement_low=0.5, min_reject_recall=0.5)
    lenient = bench.calibrate(human, judge_like(human), spec(), loose, authors=by_others(human))
    assert lenient.calibrated
    with pytest.raises(bench.UncalibratedJudge, match="another bar"):
        bench.require_calibrated(lenient, spec())


def test_a_judge_is_named_with_an_explicit_effort_so_no_task_default_can_change_it():
    assert spec().effort == bench.JUDGE_DEFAULT_EFFORT == "high"
    assert spec(effort="low").effort == "low"
    assert spec(label="replacement").effort is None
    with pytest.raises(bench.BenchmarkRefused, match="unsupported Anthropic effort"):
        spec(effort="enormous")
    with pytest.raises(bench.BenchmarkRefused, match="only supported for Anthropic"):
        spec(label="replacement", effort="low")
    with pytest.raises(bench.BenchmarkRefused, match="no judge"):
        spec(label="somebody")
    with pytest.raises(bench.BenchmarkRefused, match="not replayed here"):
        spec(task="guess_daily_writer")


def test_new_instructions_or_a_new_answer_limit_make_a_new_judge(monkeypatch):
    before = spec()
    monkeypatch.setattr(bench, "JUDGE_MAX_OUTPUT_TOKENS", bench.JUDGE_MAX_OUTPUT_TOKENS + 1)
    assert spec().prompt_digest != before.prompt_digest
    monkeypatch.undo()
    monkeypatch.setattr(bench, "JUDGE_INSTRUCTIONS", bench.JUDGE_INSTRUCTIONS + " Be kind.")
    with pytest.raises(bench.UncalibratedJudge, match="another judge"):
        bench.require_calibrated(passing_calibration(before), spec())


def test_only_the_named_graders_rows_count(tmp_path):
    export = tmp_path / "grades.json"
    export.write_text(json.dumps({"grades": [
        {"slate_id": "b", "item_key": "k1", "grade": "keep", "grader": "owner"},
        {"slate_id": "b", "item_key": "k1", "grade": "drop", "grader": "helper"},
        {"slate_id": "b", "item_key": "k2", "answer": "Dull", "grader": "owner"},
        {"slate_id": "b", "item_key": "k2", "answer": "great", "grader": "owner"},
        {"slate_id": "b", "item_key": "k3", "grade": "skip", "grader": "owner"},
        {"slate_id": "b", "item_key": "", "grade": "keep", "grader": "owner"},
        {"item_key": "k4", "grade": "keep", "grader": "owner"},
        {"slate_id": "", "item_key": "k5", "grade": "keep", "grader": "owner"},
        {"slate_id": "another", "item_key": "k1", "grade": "drop", "grader": "owner"},
    ]}))
    assert bench.load_person_grades(export, grader="owner") == {
        "b/k1": "keep", "b/k2": "great", "another/k1": "drop",
    }
    with pytest.raises(ValueError):
        bench.load_person_grades(export, grader=" ")


def test_the_judge_sees_the_card_a_person_saw_and_never_its_key():
    item = bench.RodeoWriter().card_item(rodeo_input(), {"prompt": "A statement", "sub": "A second line."})
    item["item_key"] = "wb-rodeo-007"
    system, user = bench.judge_messages(item, bench.RODEO_TASK)
    assert system["content"] == bench.JUDGE_INSTRUCTIONS
    shown = json.loads(user["content"])
    assert set(shown) == {"kind", "card"} and shown["kind"] == bench.JUDGE_CARD_KINDS[bench.RODEO_TASK]
    assert shown["card"]["headline"] == "A statement" and shown["card"]["title"] == "A second line."
    assert "wb-rodeo-007" not in user["content"]


def test_the_judge_is_asked_the_same_way_when_measured_and_when_it_scores():
    """The committed Rodeo batches carry an older grading prompt than today's builder writes."""
    committed = json.loads((BACKEND / "data" / "guess" / "rodeo_h2h_eval_batch.json").read_text())["items"][0]
    rebuilt = {**committed, "prompt": "Great, keep, fix, dull, or drop this game card?", "item_key": "wb-rodeo-001"}
    assert committed["prompt"] != rebuilt["prompt"]
    assert bench.judge_messages(committed, bench.RODEO_TASK) == bench.judge_messages(rebuilt, bench.RODEO_TASK)
    assert bench.card_digest(committed) == bench.card_digest(rebuilt)
    assert bench.judge_messages(committed, bench.RODEO_TASK) != bench.judge_messages(committed, bench.CARD_LINES_TASK)
    changed = {**committed, "card": {**committed["card"], "what_to_check": ["Something else"]}}
    assert bench.card_digest(changed) != bench.card_digest(committed)
    assert spec().prompt_digest != spec(task=bench.CARD_LINES_TASK).prompt_digest


@pytest.mark.parametrize("raw", ["keep", '{"grade": "superb"}', '{"verdict": "keep"}', ""])
def test_a_judge_answer_that_is_not_one_of_the_five_grades_is_unreadable(raw):
    with pytest.raises(ValueError):
        bench.parse_judge_grade(raw)
    assert bench.parse_judge_grade('Here: {"grade": "dull"}') == "dull"


def test_the_judge_grades_each_card_once_and_one_bad_answer_does_not_end_the_run(budget):
    items = {f"k{i}": bench.RodeoWriter().card_item(rodeo_input(), {"prompt": f"Statement {i}", "sub": "S."})
             for i in range(5)}

    def answer(payload):
        text = payload["messages"][0]["content"]
        if "Statement 1" in text:
            return "no json here"
        if "Statement 3" in text:
            raise RuntimeError("the provider hung up")
        return '{"grade": "keep"}'

    clients = StandInClients(answer)
    known = {bench.card_digest(items["k0"]): "great"}
    out = bench.judge_items(items, spec=spec(), client=clients.anthropic, budget=budget, known=known, authors=by_others(items))
    assert out["grades"] == {"k0": "great", "k2": "keep", "k4": "keep"}
    assert out["by_card"] == {bench.card_digest(items[k]): g for k, g in out["grades"].items()}
    assert out["unreadable"] == ["k1", "k3"]
    assert len(clients.sent) == 4 and out["stopped"] == ""
    sent = clients.sent[0]
    assert sent["model"] == llm_models.CLAUDE_OPUS_MODEL
    assert sent["system"] == bench.JUDGE_INSTRUCTIONS and sent["max_tokens"] == bench.JUDGE_MAX_OUTPUT_TOKENS
    assert sent["output_config"] == {"effort": "high"}


def another_model_answers(monkeypatch):
    real = bench.complete_chat_detailed

    def swapped(task, client, **kwargs):
        result = real(task, client, **kwargs)
        return llm_request.ChatResult(response=result.response, model=llm_models.REPLACEMENT_MODEL, cost_usd=result.cost_usd)

    monkeypatch.setattr(bench, "complete_chat_detailed", swapped)


def test_an_answer_from_a_model_the_registry_swapped_in_is_never_taken_for_the_judges(budget, monkeypatch):
    another_model_answers(monkeypatch)
    items = {"k0": bench.RodeoWriter().card_item(rodeo_input(), {"prompt": "A statement", "sub": "S."})}
    clients = StandInClients(lambda payload: '{"grade": "keep"}')
    out = bench.judge_items(items, spec=spec(), client=clients.anthropic, budget=budget, authors=by_others(items))
    assert out["grades"] == {} and "instead of the judge" in out["stopped"]


def test_an_answer_from_a_model_the_registry_swapped_in_is_never_taken_for_the_candidates(budget, monkeypatch):
    another_model_answers(monkeypatch)
    results = run(bench.RODEO_TASK, [rodeo_input()], StandInClients(lambda payload: GOOD_RODEO), budget)
    assert results["rows"]["9001/sonnet"]["status"] == "error"
    assert "instead" in results["rows"]["9001/sonnet"]["detail"]
    assert results["rows"]["9001/replacement"]["status"] == "written"


# --- deterministic checks on the words a reader sees --------------------------


@pytest.mark.parametrize(
    "text, fault",
    [
        ("A smart bet on the Gulls", "betting_word:bet"),
        ("Bettors like the Gulls", "betting_word:bettors"),
        ("The wager everyone is talking about", "betting_word:wager"),
        ("Gambling on a late run", "betting_word:gambling"),
        ("The payout would be large", "betting_word:payout"),
        ("A three-team parlay", "betting_word:parlay"),
        ("The money line favors the Gulls", "betting_word:money line"),
        ("Sportsbooks have the Gulls ahead", "betting_word:sportsbooks"),
        ("The Gulls are +250 to win", "price_format:+250"),
        ("The Gulls sit at -140.", "price_format:-140"),
        ("The Gulls sit at \u2212140", "price_format:\u2212140"),
        ("The question of the Gulls' season", "market_called_a_question:question"),
        ("One query: can the Gulls win", "market_called_a_question:query"),
    ],
)
def test_a_betting_word_a_price_format_or_a_market_called_a_question_is_a_fault(text, fault):
    assert bench.reader_text_faults([text], source_text=GULLS) == [fault]


@pytest.mark.parametrize(
    "text, source",
    [
        ("The Gulls win the 2021 Coastal Series", GULLS),
        ("The odds favor the Gulls", GULLS),
        ("A best-of-seven series from 2020-2021", GULLS),
        ("Up 1,200 points since March", GULLS),
        ("Temperatures reach -4 in the final", GULLS),
        ("A state legalizes sports betting in 2021", "Will the state legalize sports betting in 2021?"),
        ("The BET Awards name a host", "Who hosts the BET Awards?"),
        ("The BET Awards name a host", GULLS),
        ("Ballot question 3 passes", "Will ballot question 3 pass?"),
    ],
)
def test_ordinary_words_and_the_markets_own_wording_are_not_faults(text, source):
    assert bench.reader_text_faults([text], source_text=source) == []


def test_a_word_from_the_markets_name_does_not_excuse_a_different_banned_word():
    source = "Will the state legalize sports betting in 2021?"
    assert bench.reader_text_faults(["A wager on sports betting"], source_text=source) == ["betting_word:wager"]


HANDED = [("Marlow Owls", 41.0), ("Tessaly Herons", 33.0), ("Quill Otters", 26.0)]
YES_NO = [("Yes", 37.0), ("No", 63.0)]
NO_HIGH, YES_HIGH = YES_NO, [("Yes", 63.0), ("No", 37.0)]


@pytest.mark.parametrize(
    "text, faults",
    [
        ("Marlow Owls lead at 41%.", ["percent_restated:41"]),
        ("Marlow Owls lead at 41 percent, Tessaly Herons trail at 33%.", ["percent_restated:33", "percent_restated:41"]),
        ("Tessaly Herons sit at 41%.", ["percent_restated:41"]),
        ("Marlow Owls at 41 pct", ["percent_restated:41"]),
        ("Marlow Owls at 41 per cent", ["percent_restated:41"]),
        ("Marlow Owls at 41\uFF05", ["percent_restated:41"]),
        ("Marlow Owls lead at 42%.", ["percent_not_handed:42"]),
        ("Marlow Owls lead at 41.5%.", ["percent_not_handed:41.5"]),
        ("Roughly a 40% chance for the field.", ["percent_not_handed:40"]),
        ("Up 11 points since Feb 18.", []),
        ("Marlow Owls lead the field into the 2021 Summit Series.", []),
    ],
)
def test_a_line_never_restates_a_percent_the_card_shows(text, faults):
    assert bench.reader_text_faults([text], handed=HANDED) == faults


#: Every wording the Checker raised over eight rounds, and what each was once read as.
#: Each let a contradicting line through under some pattern, or was a true line a
#: pattern refused. None is read any more: with a card percent in it, it is refused.
TEAM_WORDINGS = [
    "{a} rose to {x}% while {b} slipped to {y}%",
    "{a} rose to {x}% after beating {b}.",
    "{a} at {x}% lead {b}",
    "{a} slipped to {x}% behind {b}",
    "{a} fell to {x}% as {b} climbed",
    "{x}% for {a} after {b} lost",
    "{x}% back {a}, ahead of {b}",
    "{b} trail {a}, who hold {x}%",
    "{a} lead {b} at {x}%",
    "{a} over {b} at {x}%",
    "{a} beat {b} to reach {x}%",
    "{a} now trail {b} by a wide margin at {x}%",
    "After {a} lost, it's {x}% for {b}.",
    "{a} lead the field, with {x}% for {b}",
    "It's {x}% for {b}, not {a}.",
    "With {a} fading, {b} climbed to {x}%",
    "{a} fell as {b} climbed to {x}%",
    "Behind {a}, {b} sit at {x}%",
    "{a}' rivals {b} rose to {x}%",
    "{a} vs {b} at {x}%",
    "{a} and {b} at {x}%",
    "{a} or {b}: one of them is at {x}%",
    "Whoever meets {a} sits at {x}%.",
    "'{a}' rose to {x}%.",
    "They sit at {x}%.",
]
BINARY_WORDINGS = [
    "{a} rose to {x}% while {b} fell to {y}%.",
    "{a} at {x}%, {b} at {y}%",
    "{a} at {x}% and {b} at {y}%",
    "{a}: {x}%, {b}: {y}%",
    "{a} {x}%, {b} {y}%",
    "{a} rose to {x}%.",
    "{a}: {x}%",
    "{x}% for {a}",
    "{a} ({x}%) gained ground.",
    "{a}, now at {x}%, gained ground.",
    "{a}\u2019s share rose to {x}%.",
    "{a}'s share rose to {x}%.",
    "Support for {a} is up this week, reaching {x}%.",
    "Support for '{a}' rose to {x}%.",
    "Support for \u201c{a}\u201d rose to {x}%.",
    "Support for {lower} rose to {x}%.",
    "Now at {x}%.",
    "Up to {x}% this week.",
    "There is no change at {x}%.",
    "The Owls' chance of advancing shows no change at {x}%.",
    "The Owls have seen no movement from {x}%.",
    "The Owls' chances show no movement at {x}%.",
    "The Owls' chance is unchanged at {x}%.",
    "No change at {x}%.",
    "The chance they fall short is {x}%.",
]


@pytest.mark.parametrize("wording", TEAM_WORDINGS)
def test_no_wording_puts_a_card_percent_in_a_line_on_a_board_of_teams(wording):
    for (a, a_pct), (b, b_pct) in [(x, y) for x in HANDED for y in HANDED if x != y]:
        for x in (a_pct, b_pct):
            y = b_pct if x == a_pct else a_pct
            line = wording.format(a=a, b=b, x=int(x), y=int(y))
            faults = bench.reader_text_faults([line], handed=HANDED)
            assert faults and all(f.startswith("percent_restated:") for f in faults), line
            assert f"percent_restated:{int(x)}" in faults


@pytest.mark.parametrize("board", [NO_HIGH, YES_HIGH], ids=["no high", "yes high"])
@pytest.mark.parametrize("wording", BINARY_WORDINGS)
def test_no_wording_puts_a_card_percent_in_a_line_on_a_yes_no_card(board, wording):
    for a, b in (("Yes", "No"), ("No", "Yes")):
        for x in (37, 63):
            line = wording.format(a=a, b=b, lower=a.lower(), x=x, y=100 - x)
            faults = bench.reader_text_faults([line], handed=board)
            assert faults and all(f.startswith("percent_restated:") for f in faults), line
            assert f"percent_restated:{x}" in faults


def test_a_percent_from_the_markets_own_wording_may_be_repeated_unless_the_card_shows_it_too():
    source = "Will inflation exceed 3.5% in 2021?"
    assert bench.reader_text_faults(["Inflation tops 3.5% in 2021"], source_text=source, handed=YES_NO) == []
    assert bench.reader_text_faults(["Inflation tops 3% in 2021"], source_text=source, handed=YES_NO) == [
        "percent_not_handed:3"
    ]
    # the title's figure is also the No percent: nothing can say which one a line means
    title = "Will turnout stay above 63%?"
    assert bench.reader_text_faults(["Turnout stays above 63%"], source_text=title, handed=[("Yes", 21.0)]) == []
    assert bench.reader_text_faults(["Turnout stays above 63%"], source_text=title, handed=YES_NO) == [
        "percent_restated:63"
    ]
    assert bench.reader_text_faults(["No sits at 63%"], source_text=title, handed=YES_HIGH) == ["percent_restated:63"]


WRITTEN_AS_A_PERCENT = [
    "{x}%", "{x} %", "{x}\u00a0%", "{x}\uFF05", "{x} percent", "{x}-percent", "{x}\u2011percent", "{x}\u2013percent",
    "{x} -percent", "{x}percent", "{x} per cent", "{x} per-cent", "{x}-per-cent", "{x} pct", "{x}-pct", "{x} p.c.",
    "{x} in 100", "{x} in a hundred", "{x} out of 100", "{x}/100", "{x} PERCENT",
]


@pytest.mark.parametrize("written", WRITTEN_AS_A_PERCENT)
def test_a_percent_is_read_however_it_is_joined_to_its_sign_or_word(written):
    """The Checker's case: "a 63-percent chance" passed beside Yes 37%, and "a 12-percent chance" came from nowhere."""
    for x, fault in ((63, "percent_restated:63"), (37, "percent_restated:37"), (12, "percent_not_handed:12")):
        line = f"The Owls have a {written.format(x=x)} chance of advancing."
        assert bench.reader_text_faults([line], handed=YES_NO) == [fault], line
    assert bench.percents_in(f"over {written.format(x=50)} of their games") == {50.0}


@pytest.mark.parametrize(
    "line", ["Up 63 points since Feb 18.", "Game 63 of the season.", "Settles June 30, 2021.", "63 games in, the race is open."]
)
def test_a_number_that_is_not_written_as_a_percent_is_not_read_as_one(line):
    assert bench.reader_text_faults([line], handed=YES_NO) == []


@pytest.mark.parametrize("rows", ["yes alone, rendered", "yes alone, probability", "both rows"])
@pytest.mark.parametrize("yes", [37, 63])
@pytest.mark.parametrize("figure", ["the other side's", "invented"])
@pytest.mark.parametrize("hyphen", ["-", "\u2011"], ids=["hyphen", "nonbreaking hyphen"])
def test_a_hyphenated_percent_never_reaches_the_judge_or_the_blind_batch(budget, hyphen, figure, yes, rows):
    if rows == "both rows":
        frozen = lines_input()
        frozen["data"]["top_outcomes"] = [
            {"name": "Yes", "rendered_percent": yes}, {"name": "No", "rendered_percent": 100 - yes},
        ]
    else:
        frozen = yes_only(yes, "rendered_percent" if rows.endswith("rendered") else "probability")
    x = 100 - yes if figure == "the other side's" else 12
    line = f"The Owls have a {x}{hyphen}percent chance of advancing."
    results, judged, scores = through_the_writer(budget, frozen, line)
    assert results["rows"]["7001/sonnet"]["faults"] == [
        f"percent_restated:{x}" if figure == "the other side's" else "percent_not_handed:12"
    ]
    never_shown(results, judged, scores, line, 7001)


SHARE_TITLE = "Will the Marlow Owls win over 50% of their games?"
FAITHFUL, UNIT_LOST = "Marlow Owls to win over 50% of their games", "Marlow Owls to win over 50 games"


def share_input(yes: int, market_id: int = 7001) -> dict:
    frozen = lines_input(market_id, SHARE_TITLE)
    frozen["data"]["top_outcomes"] = [{"name": "Yes", "rendered_percent": yes}, {"name": "No", "rendered_percent": 100 - yes}]
    return frozen


@pytest.mark.parametrize("loses_the_unit", ["sonnet", "everyone else"])
def test_a_name_line_keeps_the_titles_percent_as_a_percent(budget, loses_the_unit):
    """The Checker's case at 37/63: "over 50 games" passed for "over 50% of their games". The writer's own
    guard checks the number survives; nothing checked it was still a percent."""

    def answer(payload):
        sonnet = payload["model"] == llm_models.CLAUDE_SONNET_MODEL
        return json.dumps({"name_line": UNIT_LOST if sonnet == (loses_the_unit == "sonnet") else FAITHFUL,
                           "second_line": ""})

    results = run(bench.CARD_LINES_TASK, [share_input(37)], StandInClients(answer), budget)
    for row in results["rows"].values():
        lost = (row["label"] == "sonnet") == (loses_the_unit == "sonnet")
        assert (row["status"], row["faults"]) == (("rejected", ["title_percent_lost:50"]) if lost else ("written", []))
    for written in ("50-percent", "50 per cent", "50 pct"):
        kept = bench.CardLinesWriter().check(
            json.dumps({"name_line": f"Marlow Owls to win over {written} of their games", "second_line": ""}),
            share_input(37), FROZEN_AT,
        )
        assert not [fault for fault in kept.faults if fault.startswith("title_percent_lost")]

    judge = spec(task=bench.CARD_LINES_TASK)
    judged = []

    def grade(item):
        judged.append(item["card"]["title"])
        return "keep"

    scores = bench.score_writers(results, judge=grade, spec=judge, calibration=passing_calibration(judge))
    assert judged == [FAITHFUL]
    assert ("sonnet" in scores) == (loses_the_unit != "sonnet")


def test_an_input_whose_title_percent_is_also_a_card_percent_is_left_out_for_every_candidate(budget):
    """The Checker's case at 50/50: the faithful title was refused and the one that lost its unit was scored."""
    writer = bench.CardLinesWriter()
    assert writer.ineligible(share_input(37)) == "" and writer.ineligible(lines_input()) == ""
    assert "50%" in writer.ineligible(share_input(50))
    assert bench.RodeoWriter().ineligible(rodeo_input()) == ""

    # alone: nobody is asked, whichever name line a candidate would have written
    silent = StandInClients(never_answers)
    results = run(bench.CARD_LINES_TASK, [share_input(50)], silent, budget)
    assert silent.sent == [] and results["stopped"] == ""
    assert {row["status"] for row in results["rows"].values()} == {"ineligible"}
    assert list(results["ineligible"]) == ["7001"] and "50%" in results["ineligible"]["7001"]
    assert all(tally["asked"] == 0 and tally["passed_checks"] == 0 for tally in bench.summarize(results).values())
    judge = spec(task=bench.CARD_LINES_TASK)
    assert bench.score_writers(results, judge=never_asked, spec=judge, calibration=passing_calibration(judge)) == {}
    with pytest.raises(bench.BenchmarkRefused, match="no input has a usable card"):
        bench.build_pair_manifest(results, challenger="sonnet")

    # beside an input that can be written: one pair, and the other counted as left out on both sides
    def answer(payload):
        lead = "set to reach" if payload["model"] == llm_models.CLAUDE_SONNET_MODEL else "to reach"
        return json.dumps({"name_line": f"Marlow Owls {lead} the 2021 Summit Series", "second_line": ""})

    clients = StandInClients(answer)
    results = run(bench.CARD_LINES_TASK, [share_input(50, 7002), lines_input()], clients, budget)
    candidates = bench.candidates_for(bench.CARD_LINES_TASK)
    assert len(clients.sent) == len(candidates)
    assert all(SHARE_TITLE not in sent["messages"][0]["content"] for sent in clients.sent)
    assert all(tally["asked"] == 1 and tally["statuses"]["ineligible"] == 1 for tally in bench.summarize(results).values())
    public, private = bench.build_pair_manifest(results, challenger="sonnet")
    assert private["pairs"] == 1 and private["left_out"] == {"default:ineligible": 1, "challenger:ineligible": 1}
    assert "50" not in json.dumps([item["card"]["title"] for item in public["items"]])


@pytest.mark.parametrize("name_line", [SHARE_TITLE, FAITHFUL, UNIT_LOST, "Will the Marlow Owls win over 50 games?"])
def test_a_card_stored_for_an_input_that_is_ineligible_is_never_scored_or_paired(budget, name_line):
    """Results from before the rule: whichever name line was stored as good, the input is out for everyone."""
    stored = json.loads(json.dumps(run(
        bench.CARD_LINES_TASK, [share_input(37)],
        StandInClients(lambda payload: json.dumps({"name_line": FAITHFUL, "second_line": ""})), budget,
    )))
    stored["frozen"] = [share_input(50)]
    for row in stored["rows"].values():
        row.update(status="written", faults=[], fields={"name_line": name_line, "second_line": ""},
                   raw=json.dumps({"name_line": name_line, "second_line": ""}))
    assert {row["status"] for row in bench.rechecked(stored)["rows"].values()} == {"ineligible"}
    judge = spec(task=bench.CARD_LINES_TASK)
    assert bench.score_writers(stored, judge=never_asked, spec=judge, calibration=passing_calibration(judge)) == {}
    with pytest.raises(bench.BenchmarkRefused, match="no input has a usable card"):
        bench.build_pair_manifest(stored, challenger="sonnet")
    silent = StandInClients(never_answers)
    again = run(bench.CARD_LINES_TASK, [share_input(50)], silent, budget, reuse=stored["rows"])
    assert silent.sent == [] and {row["status"] for row in again["rows"].values()} == {"ineligible"}


@pytest.mark.parametrize("faithful", ["sonnet", "everyone else"])
def test_at_fifty_fifty_neither_the_faithful_title_nor_the_one_that_lost_its_unit_is_scored(budget, faithful):
    """Both writer orders: on the board where the title's percent is a card percent, nobody's card counts."""
    stored = json.loads(json.dumps(run(
        bench.CARD_LINES_TASK, [share_input(37)],
        StandInClients(lambda payload: json.dumps({"name_line": FAITHFUL, "second_line": ""})), budget,
    )))
    stored["frozen"] = [share_input(50)]
    for row in stored["rows"].values():
        name_line = FAITHFUL if (row["label"] == "sonnet") == (faithful == "sonnet") else UNIT_LOST
        answer = {"name_line": name_line, "second_line": ""}
        row.update(status="written", faults=[], fields=answer, raw=json.dumps(answer))
    # the checks alone would refuse the faithful title and pass the other: that was the fault
    writer = bench.CardLinesWriter()
    kept = writer.check(json.dumps({"name_line": FAITHFUL, "second_line": ""}), share_input(50), FROZEN_AT)
    lost = writer.check(json.dumps({"name_line": UNIT_LOST, "second_line": ""}), share_input(50), FROZEN_AT)
    assert list(kept.faults) == ["percent_restated:50"] and list(lost.faults) == ["title_percent_lost:50"]
    judge = spec(task=bench.CARD_LINES_TASK)
    assert bench.score_writers(stored, judge=never_asked, spec=judge, calibration=passing_calibration(judge)) == {}
    for challenger in ("sonnet", "default-low"):
        with pytest.raises(bench.BenchmarkRefused, match="no input has a usable card"):
            bench.build_pair_manifest(stored, challenger=challenger)


def yes_only(yes: int, form: str) -> dict:
    frozen = lines_input()
    row = {"name": "Yes", "rendered_percent": yes} if form == "rendered_percent" else {"name": "Yes", "probability": yes / 100}
    frozen["data"]["top_outcomes"] = [row]
    return frozen


@pytest.mark.parametrize("form", ["rendered_percent", "probability"])
@pytest.mark.parametrize("yes", [37, 63])
def test_the_discover_writer_is_checked_against_the_rows_its_card_shows(yes, form):
    """A Yes/No card handed only its Yes row still shows No at the remainder."""
    frozen = yes_only(yes, form)
    writer = bench.CardLinesWriter()
    shown = writer.card_item(frozen, {"name_line": "A line", "second_line": ""})["card"]["preview_rows"]
    assert [(row["label"], row["percent"]) for row in shown] == [("Yes", yes), ("No", 100 - yes)]
    assert writer.handed(frozen) == [("Yes", float(yes)), ("No", float(100 - yes))]
    both = lines_input()
    both["data"]["top_outcomes"] = [{"name": "Yes", "rendered_percent": yes}, {"name": "No", "rendered_percent": 100 - yes}]
    assert writer.handed(both) == writer.handed(frozen)


def test_a_percent_handed_to_the_writer_but_not_on_the_card_is_not_restated_either():
    frozen = field_input()
    frozen["data"]["top_outcomes"] = [
        {"name": name, "rendered_percent": pct}
        for name, pct in (("Harbor Gulls", 31), ("Quill Otters", 26), ("Tessaly Herons", 17), ("Marlow Owls", 14),
                          ("Cinder Rams", 9))
    ]
    handed = bench.CardLinesWriter().handed(frozen)
    assert handed[-1] == ("Cinder Rams", 9.0) and len(handed) == 5
    assert bench.reader_text_faults(["Cinder Rams rose to 9%."], handed=handed) == ["percent_restated:9"]


def field_input(market_id: int = 7101) -> dict:
    return {
        "data": {
            "id": market_id,
            "name": "Who wins the 2021 Summit Series?",
            "sport_name": "baseball",
            "market_type": "multi",
            "resolution_date": "2021-10-01",
            "top_outcomes": [{"name": name, "rendered_percent": int(pct)} for name, pct in HANDED],
        },
        "headline": None,
        "context_summary": None,
        "reason": None,
    }


PLAIN_LINE = "Settles when the Summit Series field is set."


def through_the_writer(budget, frozen, line, plain=PLAIN_LINE, title="Marlow Owls to reach the 2021 Summit Series"):
    """The Sonnet stand-in writes ``line``; every other candidate writes a line with no percent."""

    def answer(payload):
        second = line if payload["model"] == llm_models.CLAUDE_SONNET_MODEL else plain
        return json.dumps({"name_line": title, "second_line": second})

    results = run(bench.CARD_LINES_TASK, [frozen], StandInClients(answer), budget)
    judge = spec(task=bench.CARD_LINES_TASK)
    judged = []

    def grade(item):
        judged.append(item["card"]["headline"])
        return "keep"

    scores = bench.score_writers(results, judge=grade, spec=judge, calibration=passing_calibration(judge))
    return results, judged, scores


def never_shown(results, judged, scores, line, input_id):
    assert results["rows"][f"{input_id}/sonnet"]["status"] == "rejected"
    assert results["rows"][f"{input_id}/default"]["status"] == "written"
    assert judged == [PLAIN_LINE] and "sonnet" not in scores
    with pytest.raises(bench.BenchmarkRefused, match="no input has a usable card"):
        bench.build_pair_manifest(results, challenger="sonnet")
    public, private = bench.build_pair_manifest(results, challenger="default-low")
    assert private["pairs"] == 1 and line not in json.dumps(public, ensure_ascii=False)
    assert {item["card"]["headline"] for item in public["items"]} == {PLAIN_LINE}


@pytest.mark.parametrize(
    "line, faults",
    [
        ("Marlow Owls rose to 33% while Tessaly Herons slipped to 41%", ["percent_restated:33", "percent_restated:41"]),
        ("Marlow Owls rose to 33% after beating Tessaly Herons.", ["percent_restated:33"]),
        ("Marlow Owls lead Tessaly Herons at 41%.", ["percent_restated:41"]),
        ("After Marlow Owls lost, it's 41% for Tessaly Herons.", ["percent_restated:41"]),
        ("Whoever meets the Marlow Owls sits at 41%.", ["percent_restated:41"]),
        ("Marlow Owls rose to 41% after beating Tessaly Herons.", ["percent_restated:41"]),
    ],
    ids=["swapped", "one wrong figure", "ambiguous", "handed to the second outcome", "about the opponent", "true"],
)
def test_a_team_line_with_a_card_percent_never_reaches_the_judge_or_the_blind_batch(budget, line, faults):
    results, judged, scores = through_the_writer(budget, field_input(), line, title="Who wins the 2021 Summit Series?")
    assert results["rows"]["7101/sonnet"]["faults"] == faults
    never_shown(results, judged, scores, line, 7101)


BINARY_LINES = [
    "Yes rose to {x}% while No fell to {y}%.",
    "No ({x}%) gained ground.",
    "No rose to {x}%.",
    "{x}% for No",
    "Support for \u2018no\u2019 rose to {x}%.",
    "The Owls' chance of advancing shows no change at {x}%.",
    "The Owls have seen no movement from {x}%.",
    "The Owls' chances show no movement at {x}%.",
    "No change at {x}%.",
    "The chance they fall short is {x}%.",
]


@pytest.mark.parametrize("rows", ["yes alone, rendered", "yes alone, probability", "both rows"])
@pytest.mark.parametrize("yes", [37, 63])
@pytest.mark.parametrize("wording", BINARY_LINES)
def test_a_yes_no_line_with_either_card_percent_never_reaches_the_judge_or_the_blind_batch(budget, wording, yes, rows):
    """The Checker's cases, in both directions: the Yes figure and the No figure are refused alike."""
    if rows == "both rows":
        frozen = lines_input()
        frozen["data"]["top_outcomes"] = [
            {"name": "Yes", "rendered_percent": yes}, {"name": "No", "rendered_percent": 100 - yes},
        ]
    else:
        frozen = yes_only(yes, "rendered_percent" if rows.endswith("rendered") else "probability")
    for x in (yes, 100 - yes):
        line = wording.format(x=x, y=100 - x)
        results, judged, scores = through_the_writer(budget, frozen, line)
        faults = results["rows"]["7001/sonnet"]["faults"]
        assert f"percent_restated:{x}" in faults and all(f.startswith("percent_restated:") for f in faults)
        never_shown(results, judged, scores, line, 7001)
        public, _ = bench.build_pair_manifest(results, challenger="default-low")
        assert {(r["label"], r["percent"]) for i in public["items"] for r in i["card"]["preview_rows"]} == {
            ("Yes", yes), ("No", 100 - yes)
        }


# --- a stored verdict is never trusted: the stored answer is checked again -----


def accepted_by_older_rules(budget) -> tuple[dict, str]:
    """Results in which a line restating the card's percents was stored as a good card, as older rules left it."""
    restated = "Yes rose to 63% while No fell to 37%."
    title = "Marlow Owls to reach the 2021 Summit Series"

    def answer(payload):
        line = restated if payload["model"] == llm_models.CLAUDE_SONNET_MODEL else PLAIN_LINE
        return json.dumps({"name_line": title, "second_line": line})

    results = json.loads(json.dumps(run(bench.CARD_LINES_TASK, [lines_input()], StandInClients(answer), budget)))
    row = results["rows"]["7001/sonnet"]
    assert row["status"] == "rejected" and json.loads(row["raw"])["second_line"] == restated
    row.update(status="written", faults=[], detail="", fields={"name_line": title, "second_line": restated})
    return results, restated


def never_answers(payload):
    pytest.fail("an answer already stored was paid for again")


def test_an_earlier_answer_is_kept_but_checked_again_by_todays_rules(budget):
    """The Checker's note: reusing an earlier accepted swap with the same prompt skipped validation."""
    earlier, swapped = accepted_by_older_rules(budget)
    silent = StandInClients(never_answers)
    again = run(bench.CARD_LINES_TASK, [lines_input()], silent, budget, reuse=earlier["rows"])
    assert silent.sent == []
    row = again["rows"]["7001/sonnet"]
    assert row["status"] == "rejected"
    assert row["faults"] == ["percent_restated:37", "percent_restated:63"]
    assert row["cost_usd"] == earlier["rows"]["7001/sonnet"]["cost_usd"]
    assert again["rows"]["7001/default"] == earlier["rows"]["7001/default"]
    assert bench.summarize(again)["sonnet"]["passed_checks"] == 0


def test_a_stored_good_verdict_is_checked_again_before_it_is_scored_or_paired(budget):
    stale, swapped = accepted_by_older_rules(budget)
    judge = spec(task=bench.CARD_LINES_TASK)
    judged = []

    def grade(item):
        judged.append(item["card"]["headline"])
        return "keep"

    scores = bench.score_writers(stale, judge=grade, spec=judge, calibration=passing_calibration(judge))
    assert swapped not in judged and "sonnet" not in scores and scores["default"]["judged"] == 1
    with pytest.raises(bench.BenchmarkRefused, match="no input has a usable card"):
        bench.build_pair_manifest(stale, challenger="sonnet")
    public, private = bench.build_pair_manifest(stale, challenger="default-low")
    assert swapped not in json.dumps(public) and private["pairs"] == 1


def test_a_row_with_no_stored_answer_is_asked_again_and_is_never_scored_or_paired(budget):
    """A verdict that cannot be checked again is no verdict: results from before answers were kept."""
    earlier = json.loads(json.dumps(
        run(bench.CARD_LINES_TASK, [lines_input()], StandInClients(lambda payload: GOOD_LINES), budget)
    ))
    del earlier["rows"]["7001/sonnet"]["raw"]
    asked = StandInClients(lambda payload: GOOD_LINES)
    again = run(bench.CARD_LINES_TASK, [lines_input()], asked, budget, reuse=earlier["rows"])
    assert [p["model"] for p in asked.sent] == [llm_models.CLAUDE_SONNET_MODEL]
    assert again["rows"]["7001/sonnet"]["status"] == "written" and again["rows"]["7001/sonnet"]["raw"] == GOOD_LINES

    judge = spec(task=bench.CARD_LINES_TASK)
    scores = bench.score_writers(earlier, judge=lambda item: "keep", spec=judge, calibration=passing_calibration(judge))
    assert "sonnet" not in scores and scores["default"]["judged"] == 1
    with pytest.raises(bench.BenchmarkRefused, match="no input has a usable card"):
        bench.build_pair_manifest(earlier, challenger="sonnet")
    assert bench.build_pair_manifest(earlier, challenger="default-low")[1]["left_out"] == {}
    assert bench.rechecked(earlier)["rows"]["7001/sonnet"]["status"] == "unchecked"


# --- one input per market -----------------------------------------------------


def test_two_inputs_with_one_id_are_refused_before_anything_is_asked(tmp_path, budget):
    """The Checker's case: a repeated id left one row for two inputs, paid twice and paired twice."""
    clients = StandInClients(lambda payload: GOOD_LINES)
    twice = [lines_input(), lines_input()]
    with pytest.raises(bench.BenchmarkRefused, match="share the id 7001"):
        run(bench.CARD_LINES_TASK, twice, clients, budget)
    assert clients.sent == []
    with pytest.raises(bench.BenchmarkRefused, match="share the id 9001"):
        run(bench.RODEO_TASK, [rodeo_input(), {**rodeo_input(), "outcome_name": "No"}], clients, budget)
    assert clients.sent == []

    frozen = tmp_path / "frozen.json"
    frozen.write_text(json.dumps({"task": bench.CARD_LINES_TASK, "frozen_at": "2021-01-05T12:00:00Z", "inputs": twice}))
    task, frozen_at, inputs = bench.load_frozen_inputs(frozen)
    with pytest.raises(bench.BenchmarkRefused, match="share the id 7001"):
        bench.run_writers(task, inputs, bench.candidates_for(task), clients=clients.both(), budget=budget,
                          frozen_at=frozen_at)
    assert clients.sent == []


def test_results_that_carry_a_repeated_id_are_not_scored_or_paired(budget):
    results = run(bench.CARD_LINES_TASK, [lines_input()], StandInClients(lambda payload: GOOD_LINES), budget)
    doubled = {**results, "frozen": [*results["frozen"], *results["frozen"]]}
    judge = spec(task=bench.CARD_LINES_TASK)
    with pytest.raises(bench.BenchmarkRefused, match="share the id 7001"):
        bench.score_writers(doubled, judge=never_asked, spec=judge, calibration=passing_calibration(judge))
    with pytest.raises(bench.BenchmarkRefused, match="share the id 7001"):
        bench.build_pair_manifest(doubled, challenger="sonnet")


def test_distinct_inputs_each_keep_their_own_answers_and_their_own_pair(budget):
    inputs = [lines_input(7002, "Will the Tessaly Herons reach the 2021 Summit Series?"), lines_input()]

    def answer(payload):
        club = "Tessaly Herons" if "Tessaly Herons" in payload["messages"][0]["content"] else "Marlow Owls"
        lead = "set to reach" if payload["model"] == llm_models.CLAUDE_SONNET_MODEL else "to reach"
        return json.dumps({"name_line": f"{club} {lead} the 2021 Summit Series", "second_line": ""})

    clients = StandInClients(answer)
    results = run(bench.CARD_LINES_TASK, inputs, clients, budget)
    candidates = bench.candidates_for(bench.CARD_LINES_TASK)
    assert len(clients.sent) == len(results["rows"]) == 2 * len(candidates)
    assert all(tally["asked"] == 2 for tally in bench.summarize(results).values())
    public, private = bench.build_pair_manifest(results, challenger="sonnet")
    assert private["pairs"] == 2
    assert sorted(item["card"]["title"] for item in public["items"]) == [
        "Marlow Owls set to reach the 2021 Summit Series", "Marlow Owls to reach the 2021 Summit Series",
        "Tessaly Herons set to reach the 2021 Summit Series", "Tessaly Herons to reach the 2021 Summit Series",
    ]


# --- candidates ---------------------------------------------------------------


@pytest.mark.parametrize("task", [bench.RODEO_TASK, bench.CARD_LINES_TASK])
def test_candidates_are_todays_default_then_lower_efforts_and_cheaper_models(task):
    got = bench.candidates_for(task)
    default = llm_models.default_model_for_task(task)
    assert got[0] == bench.Candidate("default") and got[0].is_default
    assert bench.candidate_model(task, got[0]) == default
    lower = [c for c in got if c.model is None and c.effort]
    assert llm_models.MODELS[default].effort == "max"
    assert [(c.label, c.effort) for c in lower] == [
        ("default-high", "high"), ("default-medium", "medium"), ("default-low", "low"),
    ]
    assert all(c.effort in llm_models.VALID_ANTHROPIC_EFFORTS for c in lower)
    by_label = {c.label: c.model for c in got if c.model}
    assert by_label["sonnet"] == llm_models.CLAUDE_SONNET_MODEL
    assert by_label["replacement"] == llm_models.REPLACEMENT_MODEL
    assert all(model in llm_models.MODELS and model != default for model in by_label.values())
    assert len({c.label for c in got}) == len(got)


@pytest.mark.parametrize("own, lower", [("high", ["medium", "low"]), ("medium", ["low"]), ("low", []), (None, [])])
def test_only_efforts_below_the_defaults_own_are_offered(monkeypatch, own, lower):
    default = llm_models.default_model_for_task(bench.RODEO_TASK)
    monkeypatch.setitem(llm_models.MODELS, default, dataclasses.replace(llm_models.MODELS[default], effort=own))
    got = bench.candidates_for(bench.RODEO_TASK)
    assert [c.effort for c in got if c.model is None and c.effort] == lower


def test_the_haiku_model_is_a_candidate_once_the_registry_records_it(monkeypatch):
    monkeypatch.delattr(llm_models, "CLAUDE_HAIKU_MODEL", raising=False)
    assert "haiku" not in {c.label for c in bench.candidates_for(bench.RODEO_TASK)}
    assert "haiku" not in bench.judge_models()
    monkeypatch.setattr(llm_models, "CLAUDE_HAIKU_MODEL", llm_models.CLAUDE_OPUS_MODEL, raising=False)
    assert bench.Candidate("haiku", model=llm_models.CLAUDE_OPUS_MODEL) in bench.candidates_for(bench.RODEO_TASK)
    assert bench.judge_models()["haiku"] == llm_models.CLAUDE_OPUS_MODEL
    monkeypatch.setattr(llm_models, "CLAUDE_HAIKU_MODEL", "a-model-the-registry-does-not-price", raising=False)
    assert "haiku" not in {c.label for c in bench.candidates_for(bench.RODEO_TASK)}


def test_the_daily_writer_is_not_replayed_here():
    with pytest.raises(bench.BenchmarkRefused, match="guess_daily_eval_runner"):
        bench.writer_for("guess_daily_writer")


def test_the_benchmark_changes_no_writer_default(budget):
    before = {task: llm_models.resolve_model(task) for task in llm_models.TASKS}
    table = dict(llm_models._TASK_DEFAULT_MODEL)
    run(bench.RODEO_TASK, [rodeo_input()], StandInClients(lambda payload: GOOD_RODEO), budget)
    run(bench.CARD_LINES_TASK, [lines_input()], StandInClients(lambda payload: GOOD_LINES), budget)
    assert {task: llm_models.resolve_model(task) for task in llm_models.TASKS} == before
    assert llm_models._TASK_DEFAULT_MODEL == table
    source = MODULE.read_text()
    assert "_TASK_DEFAULT_MODEL" not in source and "os.environ[f\"LLM_MODEL" not in source


# --- running candidates -------------------------------------------------------


def test_every_candidate_writes_every_input_through_the_writers_own_request(budget):
    clients = StandInClients(lambda payload: GOOD_RODEO)
    inputs = [rodeo_input(9002, "Will the Quill Otters win the 2021 Coastal Series?"), rodeo_input(9001)]
    results = run(bench.RODEO_TASK, inputs, clients, budget)
    candidates = bench.candidates_for(bench.RODEO_TASK)
    assert list(results["rows"]) == [f"{mid}/{c.label}" for mid in (9001, 9002) for c in candidates]
    assert [bench.RodeoWriter().input_id(f) for f in results["frozen"]] == [9001, 9002]
    assert len(clients.sent) == 2 * len(candidates)

    by_label = dict(zip([c.label for c in candidates], clients.sent))
    default = llm_models.default_model_for_task(bench.RODEO_TASK)
    assert by_label["default"]["model"] == default
    assert by_label["default"]["output_config"] == {"effort": llm_models.MODELS[default].effort}
    assert by_label["default-low"]["model"] == default
    assert by_label["default-low"]["output_config"] == {"effort": "low"}
    assert by_label["sonnet"]["model"] == llm_models.CLAUDE_SONNET_MODEL
    assert by_label["replacement"]["model"] == llm_models.REPLACEMENT_MODEL
    assert by_label["replacement"]["response_format"] == {"type": "json_object"}
    prompts = {(p.get("messages") or [{}])[0]["content"] for p in clients.sent[: len(candidates)]}
    assert len(prompts) == 1 and "Harbor Gulls" in prompts.pop()
    assert "January 5, 2021" in clients.sent[0]["messages"][0]["content"]

    row = results["rows"]["9001/default"]
    assert row["status"] == "written" and row["faults"] == []
    assert row["fields"]["prompt"] == "The Harbor Gulls win the 2021 Coastal Series"
    assert row["cost_usd"] > 0 and row["model"] == default


def test_the_rodeo_check_runs_every_rule_family_production_runs_on_a_new_card():
    """The harness follows production's gate call for call; this fails when that gate gains a family."""
    bank = (BACKEND / "app" / "utils" / "guess_rodeo_bank.py").read_text()
    start = bank.index("            faults = (\n                statement_faults(")
    gate = bank[start : bank.index("            if faults:\n                llm_rejected += 1", start)]
    called = set(re.findall(r"\b(\w+_faults|validate_review_score_card|is_placeholder_card_text)\b", gate))
    assert called == {
        "statement_faults", "statement_market_faults", "rodeo_statement_grounding_faults",
        "writer_context_requirement_faults", "sub_faults", "rodeo_writer_sheet_v3_faults",
        "validate_review_score_card", "is_placeholder_card_text",
    }
    check = ast.get_source_segment(MODULE.read_text(), next(
        n for n in ast.walk(ast.parse(MODULE.read_text()))
        if isinstance(n, ast.ClassDef) and n.name == "RodeoWriter"
    ))
    for name in called | {"ground_rodeo_sub", "rodeo_sub_label_faults", "machine_sub_faults", "_market_edition_year",
                          "_handed_inputs_for_market", "_parse_writer_proposal"}:
        assert name in check, name


def test_production_rules_still_apply_to_every_candidate():
    writer = bench.RodeoWriter()
    city = rodeo_input(9005, "Will the Harbor City Gulls win the 2021 Coastal Cup?")
    refused = writer.check(rodeo_answer("The Harbor City Gulls win the 2021 Coastal Cup"), city, FROZEN_AT)
    assert refused.status == "rejected" and refused.faults == ("R13:team_result",)
    labelled = writer.check(rodeo_answer("The Harbor Gulls win the 2021 Coastal Series", "Coastal Series outcome"),
                            rodeo_input(), FROZEN_AT)
    assert labelled.status == "rejected" and labelled.faults
    skipped = writer.check(json.dumps({"skip": True, "skip_reason": "not a known subject"}), rodeo_input(), FROZEN_AT)
    assert (skipped.status, skipped.detail, skipped.faults) == ("skipped", "not a known subject", ())


@pytest.mark.parametrize(
    "statement, sub, faults",
    [
        ("The Harbor Gulls win the 2021 Coastal Series as a popular bet", None, ("betting_word:bet",)),
        ("The Harbor Gulls win the 2021 Coastal Series", "Bettors settle this by June 30, 2021.", ("betting_word:bettors",)),
        ("The Harbor Gulls answer every question and win the 2021 Coastal Series", None,
         ("market_called_a_question:question",)),
        ("The Harbor Gulls win the 2021 Coastal Series", "", ("empty_sub",)),
        ("The Harbor Gulls win the 2021 Coastal Series", "Coastal Series final", ("sub_not_sentence",)),
    ],
)
def test_a_rodeo_answer_is_held_to_the_shared_checks_and_the_second_line_rules(statement, sub, faults):
    answer = rodeo_answer(statement) if sub is None else rodeo_answer(statement, sub)
    got = bench.RodeoWriter().check(answer, rodeo_input(), FROZEN_AT)
    assert (got.status, got.faults) == ("rejected", faults)


def test_every_answer_is_checked_as_of_the_frozen_moment(budget, monkeypatch):
    from app.utils import guess_rodeo_bank

    seen = []
    monkeypatch.setattr(guess_rodeo_bank, "_market_edition_year", lambda market, now: seen.append(now))
    results = run(bench.RODEO_TASK, [rodeo_input()], StandInClients(lambda payload: GOOD_RODEO), budget)
    assert seen and set(seen) == {FROZEN_AT}
    # and again wherever a stored answer is checked a second time, also read back from a file
    stored = json.loads(json.dumps(results))
    for check_again in (
        lambda: run(bench.RODEO_TASK, [rodeo_input()], StandInClients(never_answers), budget, reuse=stored["rows"]),
        lambda: bench.rechecked(stored),
    ):
        seen.clear()
        check_again()
        assert seen and set(seen) == {FROZEN_AT}


def test_a_row_that_carries_a_fault_is_never_counted_as_passing(budget):
    results = run(bench.RODEO_TASK, [rodeo_input()], StandInClients(lambda payload: GOOD_RODEO), budget)
    assert bench.summarize(results)["default"]["passed_checks"] == 1
    results["rows"]["9001/default"]["faults"] = ["betting_word:bet"]
    assert bench.summarize(results)["default"]["passed_checks"] == 0


def test_a_statement_the_owner_already_graded_is_left_out_of_a_blind_set(monkeypatch):
    writer = bench.RodeoWriter()
    assert writer.check(GOOD_RODEO, rodeo_input(), FROZEN_AT).status == "written"
    monkeypatch.setattr(writer._h2h, "is_owner_rated_statement", lambda statement: True)
    seen = writer.check(GOOD_RODEO, rodeo_input(), FROZEN_AT)
    assert (seen.status, seen.faults) == ("rejected", ("already_owner_rated",))


def test_a_statement_about_another_market_or_outcome_is_not_grounded(budget):
    """Production's own gate passes a well-formed statement about the wrong team."""
    otters = rodeo_input(9002, "Will the Quill Otters win the 2021 Coastal Series?")
    writer = bench.RodeoWriter()
    wrong_club = writer.check(GOOD_RODEO, otters, FROZEN_AT)
    assert wrong_club.status == "rejected"
    assert set(wrong_club.faults) == {
        "not_grounded:missing_name:Quill", "not_grounded:missing_name:Otters",
    }
    wrong_year = writer.check(rodeo_answer("The Quill Otters win the 2022 Coastal Series"), otters, FROZEN_AT)
    assert wrong_year.status == "rejected"  # the writer's own rules already catch an invented year
    short = rodeo_answer("The Otters win the 2021 Coastal Series", "The Quill Otters must win the 2021 final.")
    assert writer.check(short, otters, FROZEN_AT).status == "written"

    field = {**rodeo_input(9003, "Who wins the 2021 Coastal Series?"), "outcome_name": "Tessaly Herons",
             "outcome_count": 6}
    assert writer.check(rodeo_answer("The Tessaly Herons win the 2021 Coastal Series"), field, FROZEN_AT).status == "written"
    other_outcome = writer.check(GOOD_RODEO, field, FROZEN_AT)
    assert other_outcome.status == "rejected"
    assert "not_grounded:missing_name:Herons" in other_outcome.faults


def test_the_discover_card_writer_runs_through_its_own_prompt_and_truth_guard(budget):
    def answer(payload):
        if payload["model"] == llm_models.CLAUDE_SONNET_MODEL:
            return json.dumps({"name_line": "Marlow Owls to reach the 2022 Summit Series", "second_line": ""})
        if payload["model"] == llm_models.REPLACEMENT_MODEL:
            return json.dumps({
                "name_line": "Marlow Owls to reach the 2021 Summit Series",
                "second_line": "A popular bet at 40% this week.",
            })
        return GOOD_LINES

    clients = StandInClients(answer)
    results = run(bench.CARD_LINES_TASK, [lines_input()], clients, budget)
    assert "Original market title: " + OWLS in clients.sent[0]["messages"][0]["content"]
    assert "response_format" not in clients.sent[0]
    assert results["rows"]["7001/default"]["status"] == "written"
    assert results["rows"]["7001/default"]["fields"] == json.loads(GOOD_LINES)
    wrong_year = results["rows"]["7001/sonnet"]
    assert wrong_year["status"] == "rejected" and wrong_year["faults"]
    leaked = results["rows"]["7001/replacement"]
    assert leaked["status"] == "rejected"
    assert {"betting_word:bet", "percent_not_handed:40"} <= set(leaked["faults"])


def test_an_answer_that_cannot_be_read_is_a_rejection(budget):
    results = run(bench.CARD_LINES_TASK, [lines_input()], StandInClients(lambda payload: "I would rather not"), budget)
    assert {row["status"] for row in results["rows"].values()} == {"rejected"}
    assert all(row["faults"][0].startswith("parse_error") for row in results["rows"].values())


def test_one_failed_request_does_not_end_the_run(budget):
    def answer(payload):
        if payload["model"] == llm_models.CLAUDE_SONNET_MODEL:
            raise RuntimeError("the provider hung up")
        return GOOD_RODEO

    results = run(bench.RODEO_TASK, [rodeo_input()], StandInClients(answer), budget)
    failed = dict(results["rows"]["9001/sonnet"])
    assert len(failed.pop("prompt_digest")) == 16
    assert failed == {
        "input_id": 9001, "label": "sonnet", "model": llm_models.CLAUDE_SONNET_MODEL, "effort": None,
        "status": "error", "detail": "RuntimeError",
    }
    assert results["rows"]["9001/replacement"]["status"] == "written"
    assert results["stopped"] == ""


def test_a_provider_with_no_client_is_recorded_as_not_run(budget):
    clients = StandInClients(lambda payload: GOOD_RODEO)
    results = bench.run_writers(
        bench.RODEO_TASK, [rodeo_input()], bench.candidates_for(bench.RODEO_TASK),
        clients={"anthropic": clients.anthropic}, budget=budget, frozen_at=FROZEN_AT,
    )
    assert results["rows"]["9001/replacement"]["status"] == "not_run"
    assert results["rows"]["9001/replacement"]["detail"] == "no openai client"
    assert results["rows"]["9001/sonnet"]["status"] == "written"


def test_answers_from_an_earlier_run_are_kept_and_not_paid_for_again(budget):
    first = StandInClients(lambda payload: GOOD_RODEO)
    earlier = run(bench.RODEO_TASK, [rodeo_input()], first, budget)
    earlier["rows"]["9001/sonnet"] = {**earlier["rows"]["9001/sonnet"], "status": "error"}
    second = StandInClients(lambda payload: rodeo_answer("The Harbor Gulls lift the 2021 Coastal Series"))
    again = run(bench.RODEO_TASK, [rodeo_input()], second, budget, reuse=earlier["rows"])
    assert [p["model"] for p in second.sent] == [llm_models.CLAUDE_SONNET_MODEL]
    assert again["rows"]["9001/default"] == earlier["rows"]["9001/default"]
    assert again["rows"]["9001/sonnet"]["fields"]["prompt"].startswith("The Harbor Gulls lift")
    assert again["inputs_digest"] == earlier["inputs_digest"]


@pytest.mark.parametrize("changed", ["model", "effort", "prompt_digest"])
def test_an_earlier_answer_is_reused_only_for_the_same_model_effort_and_prompt(budget, changed):
    """A label is a name: "default" after a default switch, or after a prompt change, is another writer."""
    earlier = run(bench.RODEO_TASK, [rodeo_input()], StandInClients(lambda payload: GOOD_RODEO), budget)
    stale = {key: dict(row) for key, row in earlier["rows"].items()}
    stale["9001/default"][changed] = "something else"
    second = StandInClients(lambda payload: rodeo_answer("The Harbor Gulls lift the 2021 Coastal Series"))
    again = run(bench.RODEO_TASK, [rodeo_input()], second, budget, reuse=stale)
    assert len(second.sent) == 1 and second.sent[0]["model"] == llm_models.default_model_for_task(bench.RODEO_TASK)
    assert again["rows"]["9001/default"]["fields"]["prompt"].startswith("The Harbor Gulls lift")
    assert again["rows"]["9001/default"][changed] == earlier["rows"]["9001/default"][changed]
    assert again["rows"]["9001/sonnet"] == earlier["rows"]["9001/sonnet"]


def test_the_summary_counts_what_each_candidate_was_asked_and_what_passed(budget):
    def answer(payload):
        return GOOD_RODEO if "Gulls" in payload["messages"][0]["content"] else "nothing"

    inputs = [rodeo_input(), rodeo_input(9002, "Will the Quill Otters win the 2021 Coastal Series?")]
    summary = bench.summarize(run(bench.RODEO_TASK, inputs, StandInClients(answer), budget))
    assert set(summary) == {c.label for c in bench.candidates_for(bench.RODEO_TASK)}
    for tally in summary.values():
        assert (tally["asked"], tally["passed_checks"]) == (2, 1)
        assert tally["statuses"] == {"written": 1, "rejected": 1}
        assert tally["faults"] == {"parse_error": 1}
        assert tally["cost_usd"] > 0 and tally["cost_unknown"] == 0


# --- spending -----------------------------------------------------------------


@pytest.mark.parametrize("limit", [1.01, 5, 0, -1])
def test_no_option_raises_the_cap_past_one_dollar(tmp_path, limit):
    with pytest.raises(bench.BenchmarkRefused, match="at most 1.00"):
        with bench.capped_spend(tmp_path, limit):
            pytest.fail("the run started")
    assert bench.HARD_CAP_USD == 1.00


def test_the_cap_stops_the_run_before_a_request_it_cannot_cover(tmp_path):
    clients = StandInClients(lambda payload: GOOD_RODEO)
    with bench.capped_spend(tmp_path, 0.05) as small:
        results = run(bench.RODEO_TASK, [rodeo_input()], clients, small)
    assert clients.sent == []
    assert {row["status"] for row in results["rows"].values()} == {"not_run"}
    assert "LLMBudgetExceeded" in results["stopped"]
    assert bench.spent_so_far(tmp_path) == 0.0


def test_a_run_that_has_room_for_some_requests_sends_only_those(tmp_path):
    clients = StandInClients(lambda payload: GOOD_RODEO)
    candidates = [c for c in bench.candidates_for(bench.RODEO_TASK) if c.label in ("sonnet", "default")]
    ceiling = llm_models.cost_upper_bound_usd(
        llm_models.CLAUDE_SONNET_MODEL, [{"role": "user", "content": bench.RodeoWriter().prompt(rodeo_input(), FROZEN_AT)}],
        bench.RodeoWriter()._bank.RODEO_WRITER_MAX_OUTPUT_TOKENS,
    )
    assert ceiling < 0.19, "the fixture assumes the default costs more to reserve than the Sonnet model"
    with bench.capped_spend(tmp_path, round(ceiling + 0.01, 4)) as small:
        results = bench.run_writers(
            bench.RODEO_TASK, [rodeo_input()], list(reversed(candidates)), clients=clients.both(), budget=small,
            frozen_at=FROZEN_AT,
        )
    assert [p["model"] for p in clients.sent] == [llm_models.CLAUDE_SONNET_MODEL]
    assert results["rows"]["9001/sonnet"]["status"] == "written"
    assert results["rows"]["9001/default"]["status"] == "not_run"


def test_what_a_directory_has_spent_counts_against_every_later_run(tmp_path):
    clients = StandInClients(lambda payload: GOOD_RODEO)
    with bench.capped_spend(tmp_path) as first:
        run(bench.RODEO_TASK, [rodeo_input()], clients, first)
    spent = bench.spent_so_far(tmp_path)
    assert 0 < spent < 1.0
    with bench.capped_spend(tmp_path) as second:
        assert second._limit == llm_request._to_micros(round(1.0 - spent, 6))
    assert bench.spent_so_far(tmp_path) == spent

    (tmp_path / "spend.json").write_text(json.dumps({"spent_usd": 1.0}))
    with pytest.raises(bench.BenchmarkRefused, match="spent its cap"):
        with bench.capped_spend(tmp_path):
            pytest.fail("the run started")
    with pytest.raises(bench.BenchmarkRefused, match="spent its cap"):
        with bench.capped_spend(tmp_path, 0.5):
            pytest.fail("the run started")


def test_two_runs_cannot_spend_in_one_directory_at_once(tmp_path):
    with bench.capped_spend(tmp_path):
        with pytest.raises(bench.BenchmarkRefused, match="another run is spending"):
            with bench.capped_spend(tmp_path):
                pytest.fail("a second run started")
        assert (tmp_path / "spend.lock").exists()
    assert not (tmp_path / "spend.lock").exists()
    with bench.capped_spend(tmp_path):
        pass
    (tmp_path / "spend.json").write_text(json.dumps({"spent_usd": 1.0}))
    with pytest.raises(bench.BenchmarkRefused, match="spent its cap"):
        with bench.capped_spend(tmp_path):
            pytest.fail("the run started")
    assert not (tmp_path / "spend.lock").exists()


def test_spending_is_recorded_even_when_the_run_fails(tmp_path):
    clients = StandInClients(lambda payload: GOOD_RODEO)
    with pytest.raises(KeyboardInterrupt):
        with bench.capped_spend(tmp_path) as job:
            run(bench.RODEO_TASK, [rodeo_input()], clients, job)
            raise KeyboardInterrupt
    assert bench.spent_so_far(tmp_path) > 0


def test_an_answer_with_no_usage_stops_the_run_and_is_counted_at_its_upper_bound(tmp_path):
    clients = StandInClients(lambda payload: GOOD_RODEO, usage=False)
    with bench.capped_spend(tmp_path) as job:
        results = run(bench.RODEO_TASK, [rodeo_input()], clients, job)
    assert len(clients.sent) == 1
    assert results["rows"]["9001/default"]["cost_usd"] is None
    assert "cost is unknown" in results["stopped"]
    assert {row["status"] for key, row in results["rows"].items() if key != "9001/default"} == {"not_run"}
    assert bench.spent_so_far(tmp_path) > 0.15
    assert bench.summarize(results)["default"]["cost_unknown"] == 1


def test_the_run_uses_a_ledger_of_its_own_and_puts_everything_back(tmp_path, monkeypatch):
    shared = llm_request.MemoryBudgetLedger()
    llm_request.set_ledger(shared)
    monkeypatch.setenv(llm_request.DAILY_BUDGET_ENV, "123")
    monkeypatch.delenv(llm_request.CARD_WRITER_BUDGET_ENV, raising=False)
    try:
        with bench.capped_spend(tmp_path) as job:
            assert llm_request._ledger is not shared
            run(bench.RODEO_TASK, [rodeo_input()], StandInClients(lambda payload: GOOD_RODEO), job)
        assert llm_request._ledger is shared
        assert shared.totals == {} and shared.card_writer_totals == {} and shared.tasks == {}
        assert os.environ[llm_request.DAILY_BUDGET_ENV] == "123"
        assert llm_request.CARD_WRITER_BUDGET_ENV not in os.environ
    finally:
        llm_request.set_ledger(None)


# --- no live model from a test, from CI, or by accident -----------------------


def test_no_model_is_asked_without_live_under_ci_or_from_a_test():
    with pytest.raises(bench.LiveCallsDisabled, match="--live"):
        bench.assert_live_allowed(False, {})
    for name in ("CI", "GITHUB_ACTIONS"):
        with pytest.raises(bench.LiveCallsDisabled, match="under CI"):
            bench.assert_live_allowed(True, {name: "true"})
    with pytest.raises(bench.LiveCallsDisabled, match="test run"):
        bench.assert_live_allowed(True, {"PYTEST_CURRENT_TEST": "x"})
    bench.assert_live_allowed(True, {})


def test_the_one_way_to_a_live_model_is_shut_in_this_test_run(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-value")
    with pytest.raises(bench.LiveCallsDisabled):  # whatever the surroundings: hosted CI or a laptop
        bench._build_clients(True)
    monkeypatch.delenv("CI", raising=False)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    with pytest.raises(bench.LiveCallsDisabled, match="test run"):
        bench._build_clients(True)
    with pytest.raises(bench.LiveCallsDisabled, match="--live"):
        bench._build_clients(False)
    for name in ("CI", "GITHUB_ACTIONS"):
        monkeypatch.setenv(name, "true")
        with pytest.raises(bench.LiveCallsDisabled, match="under CI"):
            bench._build_clients(True)
        monkeypatch.delenv(name)


def test_both_protections_hold_together_and_each_alone():
    both = {"CI": "true", "PYTEST_CURRENT_TEST": "x"}
    with pytest.raises(bench.LiveCallsDisabled, match="under CI"):
        bench.assert_live_allowed(True, both)
    with pytest.raises(bench.LiveCallsDisabled, match="test run"):
        bench.assert_live_allowed(True, {"PYTEST_CURRENT_TEST": "x"})
    with pytest.raises(bench.LiveCallsDisabled, match="under CI"):
        bench.assert_live_allowed(True, {"GITHUB_ACTIONS": "1"})
    for off in ("", "false", "0"):
        bench.assert_live_allowed(True, {"CI": off, "GITHUB_ACTIONS": off})


def test_provider_clients_are_made_in_one_place_and_every_request_goes_through_the_request_layer():
    tree = ast.parse(MODULE.read_text())
    makers = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            for inner in ast.walk(node):
                if isinstance(inner, (ast.Import, ast.ImportFrom)):
                    names = {a.name.split(".")[0] for a in inner.names} | {(getattr(inner, "module", "") or "").split(".")[0]}
                    if names & {"anthropic", "openai"}:
                        makers[node.name] = makers.get(node.name, 0) + 1
    assert makers == {"_build_clients": 2}
    top_level = {
        (getattr(n, "module", None) or a.name).split(".")[0]
        for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names
    }
    assert not top_level & {"anthropic", "openai", "httpx", "requests", "urllib", "sqlalchemy", "psycopg2", "asyncpg"}
    callers = [
        n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)
        and any(isinstance(c, ast.Call) and getattr(c.func, "id", "") == "_build_clients" for c in ast.walk(n))
    ]
    assert sorted(callers) == ["_judge_client", "cmd_run"]
    raw_sends = [
        n for n in ast.walk(tree)
        if isinstance(n, ast.Attribute) and n.attr == "create" and isinstance(n.value, ast.Attribute)
    ]
    assert raw_sends == []


def test_results_never_go_inside_the_repository(tmp_path):
    for inside in (bench.REPO_ROOT, BACKEND / "data" / "guess", BACKEND / "scripts" / "evals" / "out"):
        with pytest.raises(bench.OutputInsideRepository):
            bench.private_dir(inside)
    assert not (BACKEND / "scripts" / "evals" / "out").exists()
    assert bench.private_dir(tmp_path / "bench") == (tmp_path / "bench").resolve()


# --- scoring writers: only a calibrated judge ---------------------------------


def results_for_scoring(budget) -> dict:
    def answer(payload):
        if payload["model"] == llm_models.REPLACEMENT_MODEL:
            return "nothing"
        return GOOD_RODEO

    return run(bench.RODEO_TASK, [rodeo_input()], StandInClients(answer), budget)


def never_asked(item):
    raise AssertionError("an uncalibrated judge was asked to grade a card")


def test_an_uncalibrated_judge_is_refused_before_it_is_asked_anything(budget):
    results = results_for_scoring(budget)
    judge = spec()
    human = graded(40, 30)
    cases = {
        "no calibration": None,
        "did not reach the bar": bench.calibrate(human, {k: "keep" for k in human}, judge, authors=by_others(human)),
        "another judge": passing_calibration(spec(label="sonnet")),
    }
    for message, calibration in cases.items():
        with pytest.raises(bench.UncalibratedJudge, match=message):
            bench.score_writers(results, judge=never_asked, spec=judge, calibration=calibration)


def test_a_judge_calibrated_on_another_writers_cards_may_not_score_these(budget):
    results = results_for_scoring(budget)
    lines_judge = spec(task=bench.CARD_LINES_TASK)
    with pytest.raises(bench.UncalibratedJudge, match="calibrated on discover_card_lines cards"):
        bench.score_writers(results, judge=never_asked, spec=lines_judge, calibration=passing_calibration(lines_judge))


def distinct_results_for_scoring(budget) -> dict:
    """Each candidate writes its own wording, except the replacement model, which writes nothing usable."""
    verbs = iter(("win", "lift", "take", "claim", "capture", "secure", "clinch"))

    def answer(payload):
        if payload["model"] == llm_models.REPLACEMENT_MODEL:
            return "nothing"
        return rodeo_answer(f"The Harbor Gulls {next(verbs)} the 2021 Coastal Series")

    return run(bench.RODEO_TASK, [rodeo_input()], StandInClients(answer), budget)


def test_a_calibrated_judge_grades_only_the_cards_that_passed_the_checks(budget):
    results = distinct_results_for_scoring(budget)
    judge = spec()
    seen = []

    def grade(item):
        seen.append(item)
        return "great" if len(seen) == 1 else "dull"

    scores = bench.score_writers(results, judge=grade, spec=judge, calibration=passing_calibration(judge))
    assert "replacement" not in scores
    assert len(seen) == len(scores) == len(bench.candidates_for(bench.RODEO_TASK)) - 1
    assert seen[0]["card"]["headline"] == "The Harbor Gulls win the 2021 Coastal Series"
    assert scores["default"] == {
        "judged": 1, "great": 1, "keep": 0, "reject": 0, "not_judged": 0, "own_writing": 0, "use_rate": 1.0,
        "use_rate_interval": scores["default"]["use_rate_interval"],
    }
    assert scores["sonnet"]["reject"] == 1 and scores["sonnet"]["use_rate"] == 0.0


def test_candidates_that_wrote_the_same_card_share_one_judgment(budget):
    results = results_for_scoring(budget)  # every usable candidate wrote the same words
    judge = spec()
    asked = []

    def grade(item):
        asked.append(item)
        return "keep"

    scores = bench.score_writers(results, judge=grade, spec=judge, calibration=passing_calibration(judge))
    assert len(asked) == 1
    assert all(tally["judged"] == 1 and tally["keep"] == 1 for tally in scores.values())


@pytest.mark.parametrize("first", ["unreadable", "stopped"])
def test_candidates_that_wrote_the_same_card_share_a_failure_too(budget, first):
    results = results_for_scoring(budget)  # every usable candidate wrote the same words
    judge = spec()
    asked = []

    def grade(item):
        asked.append(item)
        if len(asked) == 1:
            if first == "stopped":
                raise bench.JudgeStopped
            raise ValueError("judge_answer_not_json")
        return "keep"  # a second ask would cover the twins and leave the first candidate out

    scores = bench.score_writers(results, judge=grade, spec=judge, calibration=passing_calibration(judge))
    assert len(asked) == 1
    assert len(scores) == len(bench.candidates_for(bench.RODEO_TASK)) - 1
    assert all(tally["judged"] == 0 and tally["not_judged"] == 1 for tally in scores.values())


def test_once_the_judge_has_stopped_no_other_card_is_asked_about(budget):
    results = distinct_results_for_scoring(budget)
    judge = spec()
    asked = []

    def grade(item):
        asked.append(item)
        if len(asked) == 2:
            raise bench.JudgeStopped
        return "keep"

    scores = bench.score_writers(results, judge=grade, spec=judge, calibration=passing_calibration(judge))
    assert len(asked) == 2
    assert sum(t["judged"] for t in scores.values()) == 1
    assert sum(t["not_judged"] for t in scores.values()) == len(scores) - 1


def test_a_judge_that_must_stop_leaves_the_rest_unjudged(budget):
    results = distinct_results_for_scoring(budget)
    judge = spec()
    asked = []

    def grade(item):
        asked.append(item)
        if len(asked) > 1:
            raise bench.JudgeStopped
        return "keep"

    scores = bench.score_writers(results, judge=grade, spec=judge, calibration=passing_calibration(judge))
    assert scores["default"]["judged"] == 1
    assert sum(t["not_judged"] for t in scores.values()) == len(scores) - 1
    assert scores["sonnet"]["use_rate"] is None


# --- a person again: the blind pair manifest ----------------------------------


def paired_results(budget, task=bench.RODEO_TASK, count: int = 6) -> dict:
    clubs = ["Harbor Gulls", "Quill Otters", "Tessaly Herons", "Marlow Owls",
             "Pine Hollow Badgers", "Cinder Rams"][:count]

    def answer(payload):
        text = payload["messages"][0]["content"]
        club = next(c for c in clubs if c in text)
        cheaper = payload["model"] != llm_models.default_model_for_task(task) or "output_config" not in payload
        if task == bench.RODEO_TASK:
            if club == "Cinder Rams" and payload["model"] == llm_models.CLAUDE_SONNET_MODEL:
                return "nothing"
            verb = "lift" if cheaper else "win"
            return rodeo_answer(f"The {club} {verb} the 2021 Coastal Series")
        lead = "set to reach" if cheaper else "to reach"
        return json.dumps({"name_line": f"{club} {lead} the 2021 Summit Series", "second_line": ""})

    if task == bench.RODEO_TASK:
        inputs = [rodeo_input(9001 + i, f"Will the {club} win the 2021 Coastal Series?") for i, club in enumerate(clubs)]
    else:
        inputs = [lines_input(7001 + i, f"Will the {club} reach the 2021 Summit Series?") for i, club in enumerate(clubs)]
    return run(task, inputs, StandInClients(answer), budget)


@pytest.mark.parametrize(
    "task, committed, prefix",
    [
        (bench.RODEO_TASK, "rodeo_h2h_eval_part2_batch.json", "wb-rodeo"),
        (bench.CARD_LINES_TASK, "discover_card_lines_eval_batch.json", "wb-lines"),
    ],
)
def test_the_manifest_is_a_blind_batch_in_the_format_the_label_page_reads(budget, task, committed, prefix):
    results = paired_results(budget, task)
    public, private = bench.build_pair_manifest(results, challenger="sonnet")
    reference = json.loads((BACKEND / "data" / "guess" / committed).read_text())["items"][0]

    assert set(public) == {"batch_id", "items"} and public["batch_id"].startswith(f"label-{prefix}-pair-")
    assert [item["item_key"] for item in public["items"]] == [
        f"{prefix}-{n:03d}" for n in range(1, len(public["items"]) + 1)
    ]
    for item in public["items"]:
        assert set(item) == set(reference)
        assert set(item["card"]) == set(reference["card"])
        assert item["kind"] == reference["kind"] == "keep_fix_drop"
        # The Rodeo builder has since added "Great" to the prompt the committed batch carries.
        assert item["prompt"].lower().endswith(reference["prompt"].lower())

    expected_pairs = 5 if task == bench.RODEO_TASK else 6
    assert private["pairs"] == expected_pairs and len(public["items"]) == 2 * expected_pairs
    assert set(private["items"]) == {item["item_key"] for item in public["items"]}
    sides = [row["writer"] for row in private["items"].values()]
    assert sorted(set(sides)) == ["default", "sonnet"] and sides.count("default") == sides.count("sonnet")
    per_market = {}
    for row in private["items"].values():
        per_market.setdefault(row["market_id"], set()).add(row["writer"])
    assert all(both == {"default", "sonnet"} for both in per_market.values())
    if task == bench.RODEO_TASK:
        assert private["left_out"] == {"challenger:rejected": 1}


def test_nothing_a_grader_sees_says_which_writer_wrote_a_card(budget):
    results = paired_results(budget)
    public, private = bench.build_pair_manifest(results, challenger="sonnet")
    shown = json.dumps(public).lower()
    for word in ("default", "challenger", "sonnet", "current", llm_models.CLAUDE_SONNET_MODEL,
                 llm_models.default_model_for_task(bench.RODEO_TASK), "writer", "model", "effort"):
        assert word.lower() not in shown, word
    order = [private["items"][item["item_key"]]["writer"] for item in public["items"]]
    assert order != sorted(order) and order != sorted(order, reverse=True)


def test_the_same_results_give_the_same_manifest_and_another_seed_another_order(budget):
    results = paired_results(budget)
    first = bench.build_pair_manifest(results, challenger="sonnet")
    again = bench.build_pair_manifest(json.loads(json.dumps(results)), challenger="sonnet")
    assert json.dumps(first, sort_keys=True) == json.dumps(again, sort_keys=True)
    assert first[1]["seed"] == bench.default_seed(results, "sonnet")
    other = bench.build_pair_manifest(results, challenger="sonnet", seed=first[1]["seed"] + 1)
    assert [i["card"] for i in other[0]["items"]] != [i["card"] for i in first[0]["items"]]
    assert other[0]["batch_id"] != first[0]["batch_id"]
    assert bench.build_pair_manifest(results, challenger="default-low")[0]["batch_id"] != first[0]["batch_id"]


def test_a_manifest_needs_a_real_challenger_and_at_least_one_whole_pair(budget):
    results = paired_results(budget, count=1)
    with pytest.raises(bench.BenchmarkRefused, match="name another candidate"):
        bench.build_pair_manifest(results, challenger="default")
    with pytest.raises(bench.BenchmarkRefused, match="no input has a usable card"):
        bench.build_pair_manifest(results, challenger="nobody")
    results["rows"]["9001/default"]["raw"] = "not an answer"
    with pytest.raises(bench.BenchmarkRefused, match="no input has a usable card"):
        bench.build_pair_manifest(results, challenger="sonnet")


# --- a judge never grades its own writing -------------------------------------


def test_the_judge_asked_by_default_writes_no_candidates_cards():
    """Both commands name this judge when none is given, so it must be able to score every candidate."""
    judges = bench.judge_models()
    for task in (bench.RODEO_TASK, bench.CARD_LINES_TASK):
        writers = {bench.candidate_model(task, c) for c in bench.candidates_for(task)}
        assert judges[bench.DEFAULT_JUDGE] not in writers
        assert writers & set(judges.values()), "the other judges do write candidates' cards, which is why this matters"
    parser_defaults = [
        line for line in Path(bench.__file__).read_text().splitlines() if 'add_argument("--judge"' in line
    ]
    assert len(parser_defaults) == 2 and all("default=DEFAULT_JUDGE" in line for line in parser_defaults)


def cards(count: int, start: int = 0) -> dict[str, dict]:
    return {
        f"batch/k{i:03d}": bench.RodeoWriter().card_item(rodeo_input(), {"prompt": f"Statement {i}", "sub": "S."})
        for i in range(start, start + count)
    }


def test_a_judge_is_never_sent_a_card_its_own_model_wrote_or_one_nobody_can_place(budget):
    judge = spec(label="sonnet")
    items = cards(5)
    authors = bench.Authors(by_key={
        "batch/k000": frozenset({judge.model}),
        "batch/k001": frozenset({ANOTHER_WRITER}),
        "batch/k002": frozenset({ANOTHER_WRITER, judge.model}),  # either side may have written it
        "batch/k003": frozenset({None}),  # no model wrote it
    })  # k004 is on no record
    clients = StandInClients(lambda payload: '{"grade": "keep"}')
    saved = {bench.card_digest(items["batch/k000"]): "great"}  # a grade it once gave its own card
    out = bench.judge_items(items, spec=judge, client=clients.anthropic, budget=budget, authors=authors, known=saved)
    assert len(clients.sent) == 2
    assert out["grades"] == {"batch/k001": "keep", "batch/k003": "keep"}
    assert out["left_out"] == {"own_writing": 2, "author_unknown": 1}
    assert not any("Statement 0" in sent["messages"][0]["content"] for sent in clients.sent)


def test_a_card_that_sits_at_two_places_is_the_judges_own_if_its_model_wrote_either(budget):
    judge = spec(label="sonnet")
    one = bench.RodeoWriter().card_item(rodeo_input(), {"prompt": "The same statement", "sub": "S."})
    items = {"first/k1": one, "second/k1": dict(one), "second/k2": cards(1)["batch/k000"]}
    authors = bench.Authors(by_batch={"first": frozenset({ANOTHER_WRITER}), "second": frozenset({ANOTHER_WRITER})},
                            by_key={"second/k1": frozenset({judge.model})})
    clients = StandInClients(lambda payload: '{"grade": "keep"}')
    out = bench.judge_items(items, spec=judge, client=clients.anthropic, budget=budget, authors=authors)
    assert set(out["grades"]) == {"second/k2"} and out["left_out"]["own_writing"] == 1


def test_calibration_counts_only_cards_the_judge_did_not_write():
    """The Checker's case: 40 agreeing cards qualified a judge when 20 of them were its own."""
    judge = spec(label="sonnet")
    human = graded(20, 20)
    agrees = judge_like(human)
    own = {key for n, key in enumerate(sorted(human)) if n % 2}
    mixed = bench.Authors(by_key={key: frozenset({judge.model if key in own else ANOTHER_WRITER}) for key in human})

    result = bench.calibrate(human, agrees, judge, authors=mixed)
    assert (result.cards, result.own_writing, result.author_unknown) == (20, 20, 0)
    assert not result.calibrated and result.use_agreement == 1.0
    assert any("only 20 cards" in r and "20 the judge's own model wrote" in r for r in result.reasons)
    assert bench.calibrate(human, agrees, judge, authors=by_others(human)).calibrated
    # the same cards and grades qualify a judge that wrote none of them
    assert bench.calibrate(human, agrees, spec(), authors=mixed).calibrated

    nobody_knows = bench.calibrate(human, agrees, judge, authors=bench.Authors())
    assert (nobody_knows.cards, nobody_knows.author_unknown) == (0, 40) and not nobody_knows.calibrated
    restored = bench.Calibration.from_json(json.loads(json.dumps(result.to_json())))
    assert restored == result and restored.fingerprint != bench.calibrate(human, agrees, judge, authors=by_others(human)).fingerprint
    # a file from before authorship was checked may hold the judge's own cards: it is no calibration
    passing = bench.calibrate(human, agrees, judge, authors=by_others(human)).to_json()
    for missing in ("own_writing", "author_unknown"):
        older = {key: value for key, value in passing.items() if key != missing}
        with pytest.raises(bench.UncalibratedJudge, match="does not record whose cards"):
            bench.Calibration.from_json(older)


def test_a_batch_level_record_keeps_a_judge_off_the_whole_batch_it_wrote_half_of():
    judge = spec(label="sonnet")
    human = {f"label-rodeo-pair-v1/{key}": grade for key, grade in graded(20, 20).items()}
    agrees = judge_like(human)
    for models, counted in (({judge.model, ANOTHER_WRITER}, 0), ({ANOTHER_WRITER, None}, 40)):
        authors = bench.Authors(by_batch={"label-rodeo-pair-v1": frozenset(models)})
        assert bench.calibrate(human, agrees, judge, authors=authors).cards == counted


def test_authorship_comes_from_private_files_and_a_side_with_no_model_is_refused(tmp_path):
    def write(name, payload):
        path = tmp_path / name
        path.write_text(json.dumps(payload))
        return path

    whole = write("a.json", {"batch_id": "label-rodeo-pair-v1", "models": {"current": "model-one", "challenger": "model-two"}})
    keyed = write("b.json", {
        "batch_id": "label-card-lines-pair-v1", "models": {"today": None, "writer": "model-three"},
        "items": {"cl2l-001": {"variant": "today"}, "cl2l-002": {"writer": "writer"}},
    })
    authors = bench.load_authors([whole, keyed])
    assert authors.of("label-rodeo-pair-v1/rh2h-007") == frozenset({"model-one", "model-two"})
    assert authors.of("label-card-lines-pair-v1/cl2l-001") == frozenset({None})
    assert authors.of("label-card-lines-pair-v1/cl2l-002") == frozenset({"model-three"})
    assert authors.of("label-card-lines-pair-v1/cl2l-003") == frozenset({None, "model-three"})
    assert authors.of("label-some-other-batch/k1") is None

    for payload, message in (
        ({"batch_id": "label-x", "models": {}}, "the model that wrote each side"),
        ({"batch_id": "", "models": {"a": "m"}}, "the model that wrote each side"),
        ({"batch_id": "label-x", "items": {"k": {"writer": "a"}}}, "the model that wrote each side"),
        ({"batch_id": "label-x", "models": {"a": "m"}, "items": {"k": {"writer": "b"}}}, "names no model for the side 'b'"),
    ):
        with pytest.raises(bench.BenchmarkRefused, match=message):
            bench.load_authors([write("bad.json", payload)])
    with pytest.raises(bench.BenchmarkRefused, match="once"):
        bench.load_authors([whole, whole])


def test_the_private_key_file_says_who_wrote_each_side_and_the_blind_batch_does_not(tmp_path, budget):
    results = paired_results(budget, bench.CARD_LINES_TASK)
    public, private = bench.build_pair_manifest(results, challenger="sonnet")
    default_model = llm_models.default_model_for_task(bench.CARD_LINES_TASK)
    assert private["models"] == {"default": default_model, "sonnet": llm_models.CLAUDE_SONNET_MODEL}
    shown = json.dumps(public)
    for hidden in (default_model, llm_models.CLAUDE_SONNET_MODEL, "sonnet", "default", "writer", "model"):
        assert hidden not in shown
    path = tmp_path / "key_map.private.json"
    path.write_text(json.dumps(private))
    authors = bench.load_authors([path])
    written = {authors.of(f"{public['batch_id']}/{item['item_key']}") for item in public["items"]}
    assert written == {frozenset({default_model}), frozenset({llm_models.CLAUDE_SONNET_MODEL})}
    for key, row in private["items"].items():
        assert authors.of(f"{public['batch_id']}/{key}") == frozenset({private["models"][row["writer"]]})


TWENTY = [
    "Harbor Gulls", "Quill Otters", "Tessaly Herons", "Marlow Owls", "Pine Hollow Badgers", "Cinder Rams",
    "Alder Creek Finches", "Brindle Wolves", "Copper Vale Lynx", "Dunmore Stags", "Elm Reach Kestrels",
    "Fallow Moor Hares", "Garnet Bay Terns", "Hollin Ridge Foxes", "Ivel Marsh Herons", "Juniper Fell Ravens",
    "Kestrel Point Seals", "Larkhill Martens", "Mossgate Otters", "Nettlecombe Swifts",
]


def test_a_judge_cannot_qualify_on_a_blind_batch_half_written_by_its_own_model(tmp_path, budget, capsys):
    """The Checker's run: twenty inputs, the default and Sonnet writers, a Sonnet judge that agrees on all forty."""

    def answer(payload):
        club = next(c for c in TWENTY if c in payload["messages"][0]["content"])
        lead = "set to reach" if payload["model"] == llm_models.CLAUDE_SONNET_MODEL else "to reach"
        return json.dumps({"name_line": f"{club} {lead} the 2021 Summit Series", "second_line": ""})

    inputs = [lines_input(7001 + i, f"Will the {club} reach the 2021 Summit Series?") for i, club in enumerate(TWENTY)]
    results = run(bench.CARD_LINES_TASK, inputs, StandInClients(answer), budget)
    public, private = bench.build_pair_manifest(results, challenger="sonnet")
    batch_path, key_path = tmp_path / "blind_batch.json", tmp_path / "key_map.private.json"
    batch_path.write_text(json.dumps(public))
    key_path.write_text(json.dumps(private))
    items = bench.load_label_items([batch_path], task=bench.CARD_LINES_TASK)
    authors = bench.load_authors([key_path])
    assert len({bench.card_digest(item) for item in items.values()}) == 40
    human = {key: ("keep" if n % 2 else "drop") for n, key in enumerate(sorted(items))}

    sonnet = spec(task=bench.CARD_LINES_TASK, label="sonnet")
    agreeing = StandInClients(lambda payload: json.dumps({"grade": human[next(
        key for key, item in items.items()
        if item["card"]["title"] == json.loads(payload["messages"][0]["content"])["card"]["title"]
    )]}))
    judged = bench.judge_items(items, spec=sonnet, client=agreeing.anthropic, budget=budget, authors=authors)
    assert len(agreeing.sent) == 20 and judged["left_out"] == {"own_writing": 20, "author_unknown": 0}
    assert not any("set to reach" in sent["messages"][0]["content"] for sent in agreeing.sent)
    result = bench.calibrate(human, judged["grades"], sonnet, authors=authors)
    assert (result.cards, result.own_writing, result.calibrated) == (20, 20, False)
    # a judge handed grades for its own cards anyway still cannot count them
    result = bench.calibrate(human, human, sonnet, authors=authors)
    assert (result.cards, result.own_writing, result.calibrated) == (20, 20, False)

    opus = spec(task=bench.CARD_LINES_TASK)
    result = bench.calibrate(human, human, opus, authors=authors)
    assert (result.cards, result.own_writing, result.calibrated) == (40, 0, True)

    # and through the command, from saved grades for all forty cards
    export = tmp_path / "grades.json"
    export.write_text(json.dumps({"grades": [
        {"slate_id": public["batch_id"], "item_key": key.split("/")[1], "grade": grade, "grader": "owner"}
        for key, grade in human.items()
    ]}))
    out = tmp_path / "bench"
    out.mkdir()
    by_card = {bench.card_digest(items[key]): grade for key, grade in human.items()}
    for judge in (sonnet, opus):
        (out / f"judged-discover_card_lines-{judge.label}.json").write_text(
            json.dumps({"spec": judge.__dict__, "by_card": by_card})
        )
    argv = ["calibrate", "--task", bench.CARD_LINES_TASK, "--items", str(batch_path), "--grades", str(export),
            "--owner-grader", "owner", "--authors", str(key_path), "--out-dir", str(out)]
    assert bench.main([*argv, "--judge", "sonnet"]) == 1
    printed = capsys.readouterr().out
    assert "20 its own model wrote" in printed and "NOT calibrated" in printed
    saved = json.loads((out / "calibration-discover_card_lines-sonnet.json").read_text())
    assert (saved["cards"], saved["own_writing"], saved["calibrated"]) == (20, 20, False)
    assert bench.main(argv) == 0, "with no judge named, the one that wrote none of the cards is asked"
    assert json.loads((out / "calibration-discover_card_lines-opus.json").read_text())["cards"] == 40


FORTY = [f"{first} {second}" for first in ("Amberfield", "Birchwater", "Cobaltmoor", "Dapplegate", "Emberwick")
         for second in ("Larks", "Voles", "Newts", "Pikes", "Wrens", "Stoats", "Moths", "Shrews")]


def test_a_card_is_the_judges_own_before_the_person_has_reached_its_other_copy(tmp_path, budget, capsys):
    """The Checker's run: forty inputs, one identical line, graded to 79 positions and then to all 80.

    The shared card sits at two places, one written by the judge's model. With that
    copy still ungraded, the judge used to be sent the other copy and qualify on 40
    cards; one more grade then took it back to 39. Both runs must count 39.
    """
    shared_club = FORTY[5]

    def answer(payload):
        club = next(c for c in FORTY if c in payload["messages"][0]["content"])
        own_lead = payload["model"] == llm_models.CLAUDE_SONNET_MODEL and club != shared_club
        return json.dumps({"name_line": f"{club} {'set to reach' if own_lead else 'to reach'} the 2021 Summit Series",
                           "second_line": ""})

    inputs = [lines_input(7001 + i, f"Will the {club} reach the 2021 Summit Series?") for i, club in enumerate(FORTY)]
    two_writers = [c for c in bench.candidates_for(bench.CARD_LINES_TASK) if c.label in ("default", "sonnet")]
    results = bench.run_writers(bench.CARD_LINES_TASK, inputs, two_writers, clients=StandInClients(answer).both(),
                                budget=budget, frozen_at=FROZEN_AT)
    assert results["stopped"] == ""
    public, private = bench.build_pair_manifest(results, challenger="sonnet", seed=0)
    batch_path, key_path = tmp_path / "blind_batch.json", tmp_path / "key_map.private.json"
    batch_path.write_text(json.dumps(public))
    key_path.write_text(json.dumps(private))
    items = bench.load_label_items([batch_path], task=bench.CARD_LINES_TASK)
    authors = bench.load_authors([key_path])
    shown = {key: bench.card_digest(item) for key, item in items.items()}
    assert len(items) == 80 and len(set(shown.values())) == 79
    copies = sorted(key for key, card in shown.items() if list(shown.values()).count(card) == 2)
    assert len(copies) == 2
    by_sonnet = next(key for key in copies if private["items"][key.split("/")[1]]["writer"] == "sonnet")
    by_default = next(key for key in copies if key != by_sonnet)
    use = {card: n % 2 == 0 for n, card in enumerate(sorted(set(shown.values())))}  # balanced, the same on both copies
    everything = {key: ("keep" if use[card] else "drop") for key, card in shown.items()}
    partial = {key: grade for key, grade in everything.items() if key != by_sonnet}
    assert len(partial) == 79

    sonnet, opus = spec(task=bench.CARD_LINES_TASK, label="sonnet"), spec(task=bench.CARD_LINES_TASK)
    by_title = {item["card"]["title"]: everything[key] for key, item in items.items()}
    for human in (partial, everything):
        agreeing = StandInClients(lambda payload: json.dumps(
            {"grade": by_title[json.loads(payload["messages"][0]["content"])["card"]["title"]]}
        ))
        judged = bench.judge_items(items, spec=sonnet, client=agreeing.anthropic, budget=budget, authors=authors, only=human)
        assert len(agreeing.sent) == 39 and by_default not in judged["grades"]
        assert not any(shared_club in sent["messages"][0]["content"] for sent in agreeing.sent)
        assert judged["left_out"] == {"own_writing": 40, "author_unknown": 0}
        result = bench.calibrate(human, judged["grades"], sonnet, authors=authors, shown=shown)
        assert (result.cards, result.own_writing, result.calibrated) == (39, 40, False), len(human)
        # nor with grades for every card pressed on it
        result = bench.calibrate(human, everything, sonnet, authors=authors, shown=shown)
        assert (result.cards, result.own_writing, result.calibrated) == (39, 40, False), len(human)
        with pytest.raises(bench.UncalibratedJudge, match="only 39 cards"):
            bench.require_calibrated(result, sonnet)
        independent = bench.calibrate(human, everything, opus, authors=authors, shown=shown)
        assert (independent.cards, independent.own_writing, independent.calibrated) == (79, 0, True)

    # and through the command, from saved grades for every card
    out = tmp_path / "bench"
    out.mkdir()
    by_card = {shown[key]: grade for key, grade in everything.items()}
    (out / "judged-discover_card_lines-sonnet.json").write_text(json.dumps({"spec": sonnet.__dict__, "by_card": by_card}))
    (out / "results.json").write_text(json.dumps(results))
    for name, human in (("partial", partial), ("everything", everything)):
        export = tmp_path / f"{name}-grades.json"
        export.write_text(json.dumps({"grades": [
            {"slate_id": public["batch_id"], "item_key": key.split("/")[1], "grade": grade, "grader": "owner"}
            for key, grade in human.items()
        ]}))
        code = bench.main(["calibrate", "--task", bench.CARD_LINES_TASK, "--items", str(batch_path), "--grades",
                           str(export), "--owner-grader", "owner", "--authors", str(key_path), "--judge", "sonnet",
                           "--out-dir", str(out)])
        saved = json.loads((out / "calibration-discover_card_lines-sonnet.json").read_text())
        assert code == 1 and (saved["cards"], saved["own_writing"], saved["calibrated"]) == (39, 40, False), name
        capsys.readouterr()
        assert bench.main(["score", "--judge", "sonnet", "--out-dir", str(out), "--live"]) == 2
        assert "did not reach the bar" in capsys.readouterr().err


def test_a_copy_at_an_ungraded_place_decides_whose_card_it_is():
    judge = spec(label="sonnet")
    human = {"batch/k1": "keep", "batch/k2": "drop"}
    shown = {"batch/k1": "card one", "batch/k2": "card two", "batch/k9": "card one"}  # k9: a second copy, not graded
    authors = bench.Authors(by_key={
        "batch/k1": frozenset({ANOTHER_WRITER}), "batch/k2": frozenset({ANOTHER_WRITER}),
        "batch/k9": frozenset({judge.model}),
    })
    loose = bench.CalibrationBar(min_cards=1, min_per_side=0, min_use_agreement_low=0.0, min_reject_recall=0.0)
    result = bench.calibrate(human, human, judge, loose, authors=authors, shown=shown)
    assert (result.cards, result.own_writing) == (1, 1) and result.confusion["reject"]["reject"] == 1
    # an ungraded copy nobody recorded an author for leaves the card unplaced
    unknown = bench.Authors(by_key={key: models for key, models in authors.by_key.items() if key != "batch/k9"})
    result = bench.calibrate(human, human, judge, loose, authors=unknown, shown=shown)
    assert (result.cards, result.own_writing, result.author_unknown) == (1, 0, 1)
    # with only the graded places in hand the card looks like someone else's: that was the fault
    graded_only = {key: shown[key] for key in human}
    assert bench.calibrate(human, human, judge, loose, authors=authors, shown=graded_only).cards == 2


def test_the_calibrate_command_needs_to_be_told_who_wrote_the_cards(tmp_path, capsys):
    argv, _ = write_calibration_inputs(tmp_path, judge_agrees=True)
    start = argv.index("--authors")
    with pytest.raises(SystemExit):
        bench.main(argv[:start] + argv[start + 2:])
    assert "--authors" in capsys.readouterr().err
    nobody = tmp_path / "nobody.json"
    nobody.write_text(json.dumps({"batch_id": "label-some-other-batch", "models": {"a": ANOTHER_WRITER}}))
    argv[start + 1] = str(nobody)
    assert bench.main(argv) == 1
    assert "70 of unknown authorship" in capsys.readouterr().out


@pytest.mark.parametrize(
    "label, own",
    [("sonnet", {"sonnet"}), ("strongest", {"default", "default-high", "default-medium", "default-low"}),
     ("haiku", {"haiku"}), ("opus", set())],
)
def test_a_judge_does_not_score_the_candidates_its_own_model_wrote(budget, label, own):
    """The Checker's case: seven distinct cards, and each judge scored its own model's."""
    results = distinct_results_for_scoring(budget)  # every candidate but the replacement model writes its own card
    judge = spec(label=label)
    wrote = {row["label"]: row["fields"]["prompt"] for row in results["rows"].values() if row["status"] == "written"}
    seen = []

    def grade(item):
        seen.append(item["card"]["headline"])
        return "keep"

    scores = bench.score_writers(results, judge=grade, spec=judge, calibration=passing_calibration(judge))
    assert sorted(seen) == sorted(statement for name, statement in wrote.items() if name not in own)
    for name, tally in scores.items():
        if name in own:
            assert (tally["judged"], tally["own_writing"], tally["use_rate"]) == (0, 1, None)
        else:
            assert (tally["judged"], tally["own_writing"], tally["use_rate"]) == (1, 0, 1.0)
    assert set(scores) == set(wrote)


def test_a_card_the_judges_model_also_wrote_is_not_scored_for_anyone(budget):
    """Identical cards share one outcome, and for the judge's own card that outcome is no judgment."""

    def answer(payload):
        verb = "claim" if payload["model"] == llm_models.CLAUDE_HAIKU_MODEL else "win"
        return rodeo_answer(f"The Harbor Gulls {verb} the 2021 Coastal Series")

    results = run(bench.RODEO_TASK, [rodeo_input()], StandInClients(answer), budget)
    judge = spec(label="sonnet")
    seen = []

    def grade(item):
        seen.append(item["card"]["headline"])
        return "keep"

    scores = bench.score_writers(results, judge=grade, spec=judge, calibration=passing_calibration(judge))
    assert seen == ["The Harbor Gulls claim the 2021 Coastal Series"]
    assert scores["haiku"]["judged"] == 1
    assert all(tally["own_writing"] == 1 and tally["judged"] == 0 for name, tally in scores.items() if name != "haiku")


# --- one card is one row, however many places it sits at ----------------------


def repeated_default(inputs: int, wrong_challengers: tuple[int, int] = (0, 0)):
    """Two batches against the same default: each default card sits in both, each challenger card in one.

    Returns (person's grades, judge's grades, shown) keyed by place. Half of each
    writer's cards are to use, half to reject. ``wrong_challengers`` is how many
    challenger cards the judge gets wrong on (use, reject).
    """
    human, judged, shown = {}, {}, {}
    wrong_use, wrong_reject = wrong_challengers
    for n in range(inputs):
        grade = "keep" if n % 2 == 0 else "drop"
        for batch, challenger in (("one", "low"), ("two", "medium")):
            for writer in ("default", challenger):
                place, card = f"{batch}/{writer}-{n:02d}", f"card-{writer}-{n:02d}"
                human[place], shown[place] = grade, card
                wrong = False
                if writer != "default":
                    if grade == "keep" and wrong_use:
                        wrong, wrong_use = True, wrong_use - 1
                    elif grade == "drop" and wrong_reject:
                        wrong, wrong_reject = True, wrong_reject - 1
                judged[place] = ({"keep": "drop", "drop": "keep"}[grade]) if wrong else grade
    return human, judged, shown


def test_a_default_card_that_sits_in_two_batches_is_counted_once():
    """The Checker's case: 12 inputs, two challengers, 48 places, 36 distinct cards."""
    human, judged, shown = repeated_default(12)
    assert len(human) == 48 and len(set(shown.values())) == 36
    result = bench.calibrate(human, judged, spec(), shown=shown, authors=by_others(human))
    assert (result.positions, result.cards, result.repeated_cards, result.inconsistent_repeats) == (48, 36, 12, 0)
    assert result.use_agreement == 1.0
    assert not result.calibrated and any("only 36 cards" in reason for reason in result.reasons)
    by_place = bench.calibrate(human, judged, spec(), authors=by_others(human))
    assert by_place.cards == 48, "without the cards' digests every place is its own card"


def test_repeats_cannot_lift_agreement_over_the_bar():
    """20 inputs: 80 places, 60 distinct cards, the judge wrong on 13 challenger cards."""
    human, judged, shown = repeated_default(20, wrong_challengers=(7, 6))
    result = bench.calibrate(human, judged, spec(), shown=shown, authors=by_others(human))
    assert (result.positions, result.cards) == (80, 60)
    assert result.use_agreement == pytest.approx(47 / 60)
    assert result.use_agreement_low == pytest.approx(0.664, abs=0.001)
    assert result.reject_recall == pytest.approx(24 / 30) and result.reject_recall >= 0.70
    assert not result.calibrated and any("lower bound of 0.66" in reason for reason in result.reasons)

    by_place = bench.calibrate(human, judged, spec(), authors=by_others(human))
    assert by_place.use_agreement == pytest.approx(67 / 80) and by_place.use_agreement_low > 0.74
    assert by_place.calibrated, "counted by place, the same grades would have passed"


def test_a_card_the_person_graded_both_ways_is_left_out_and_reported():
    human, judged, shown = repeated_default(30)
    for n in (0, 2, 4):
        human[f"two/default-{n:02d}"] = "drop"  # graded keep in batch one
    human["two/default-06"] = "great"  # great and keep are both use: still one consistent card
    result = bench.calibrate(human, judged, spec(), shown=shown, authors=by_others(human))
    assert (result.positions, result.repeated_cards, result.inconsistent_repeats) == (120, 30, 3)
    assert result.cards == 90 - 3
    assert result.confusion["great"]["keep"] == 1
    assert result.ungraded_by_judge == 0


def test_two_judge_grades_for_one_card_count_as_none():
    human, judged, shown = repeated_default(30)
    judged["two/default-00"] = "drop"
    result = bench.calibrate(human, judged, spec(), shown=shown, authors=by_others(human))
    assert result.ungraded_by_judge == 1 and result.cards == 89
    assert not result.calibrated


def test_the_calibrate_command_counts_a_shared_default_once(tmp_path, budget, capsys):
    """Two manifests against the same default, through the real builder and the command."""
    clubs = CLUBS_ONE + CLUBS_TWO
    lead = {"low": "poised to reach", "medium": "on track to reach"}

    def answer(payload):
        club = next(c for c in clubs if c in payload["messages"][0]["content"])
        effort = (payload.get("output_config") or {}).get("effort")
        return json.dumps({"name_line": f"{club} {lead.get(effort, 'to reach')} the 2021 Summit Series",
                           "second_line": ""})

    inputs = [lines_input(7001 + i, f"Will the {club} reach the 2021 Summit Series?") for i, club in enumerate(clubs)]
    results = run(bench.CARD_LINES_TASK, inputs, StandInClients(answer), budget)
    out = tmp_path / "bench"
    out.mkdir()
    paths, rows, by_card = [], [], {}
    for challenger in ("default-low", "default-medium"):
        batch = bench.build_pair_manifest(results, challenger=challenger)[0]
        path = tmp_path / f"{challenger}.json"
        path.write_text(json.dumps(batch))
        paths.append(str(path))
        for item in batch["items"]:
            grade = "keep" if int(bench.card_digest(item), 16) % 2 else "drop"  # the same card, the same grade
            rows.append({"slate_id": batch["batch_id"], "item_key": item["item_key"], "grade": grade, "grader": "owner"})
            by_card[bench.card_digest(item)] = grade
    assert len(rows) == 48 and len(by_card) == 36
    export = tmp_path / "grades.json"
    export.write_text(json.dumps({"grades": rows}))
    judge = spec(task=bench.CARD_LINES_TASK)
    (out / "judged-discover_card_lines-opus.json").write_text(json.dumps({"spec": judge.__dict__, "by_card": by_card}))

    code = bench.main(["calibrate", "--task", bench.CARD_LINES_TASK, "--items", *paths, "--grades", str(export),
                       "--authors", *authors_for(tmp_path, *paths),
                       "--owner-grader", "owner", "--judge", "opus", "--out-dir", str(out)])
    saved = json.loads((out / "calibration-discover_card_lines-opus.json").read_text())
    assert code == 1 and saved["calibrated"] is False
    assert (saved["positions"], saved["cards"], saved["repeated_cards"]) == (48, 36, 12)
    assert saved["use_agreement"] == 1.0
    printed = capsys.readouterr().out
    assert "distinct cards graded by both: 36 (at 48 places)" in printed and "more than once: 12" in printed
    reread = bench.Calibration.from_json(saved)
    assert (reread.positions, reread.repeated_cards, reread.inconsistent_repeats) == (48, 12, 0)
    with pytest.raises(bench.UncalibratedJudge, match="only 36 cards"):
        bench.score_writers(results, judge=never_asked, spec=judge, calibration=reread)


def test_the_same_card_under_two_keys_is_asked_once_whether_or_not_the_answer_can_be_read(budget):
    writer = bench.RodeoWriter()
    readable = writer.card_item(rodeo_input(), {"prompt": "A clear statement", "sub": "S."})
    garbled = writer.card_item(rodeo_input(), {"prompt": "A garbled statement", "sub": "S."})
    dropped = writer.card_item(rodeo_input(), {"prompt": "A dropped statement", "sub": "S."})
    items = {"a/1": readable, "a/2": garbled, "a/3": dropped,
             "b/1": dict(readable), "b/2": dict(garbled), "b/3": dict(dropped)}

    def answer(payload):
        text = payload["messages"][0]["content"]
        if "dropped" in text:
            raise RuntimeError("the provider hung up")
        return "no json" if "garbled" in text else '{"grade": "keep"}'

    clients = StandInClients(answer)
    out = bench.judge_items(items, spec=spec(), client=clients.anthropic, budget=budget, authors=by_others(items))
    assert len(clients.sent) == 3
    assert out["grades"] == {"a/1": "keep", "b/1": "keep"}
    assert out["unreadable"] == ["a/2", "a/3", "b/2", "b/3"]
    assert list(out["by_card"]) == [bench.card_digest(readable)]


# --- grades belong to a batch, and a judge's grade to the very card it saw -----

CLUBS_ONE = ["Harbor Gulls", "Quill Otters", "Tessaly Herons", "Marlow Owls", "Pine Hollow Badgers", "Cinder Rams"]
CLUBS_TWO = ["Alder Creek Finches", "Brindle Wolves", "Copper Vale Lynx", "Dunmore Stags", "Elm Reach Kestrels",
             "Fallow Hares"]


def lines_batch(budget, clubs, seed=None) -> dict:
    """A blind Discover card-lines batch of two cards per club, from stand-in writers."""

    def answer(payload):
        club = next(c for c in clubs if c in payload["messages"][0]["content"])
        lead = "set to reach" if payload["model"] == llm_models.CLAUDE_SONNET_MODEL else "to reach"
        return json.dumps({"name_line": f"{club} {lead} the 2021 Summit Series", "second_line": ""})

    inputs = [lines_input(7001 + i, f"Will the {club} reach the 2021 Summit Series?") for i, club in enumerate(clubs)]
    results = run(bench.CARD_LINES_TASK, inputs, StandInClients(answer), budget)
    return bench.build_pair_manifest(results, challenger="sonnet", seed=seed)[0]


def save_batch(tmp_path, name: str, batch: dict, *, flips: tuple[int, ...] = ()):
    """Write a batch and a person's balanced grades for it; return (items by key, grades by key)."""
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(batch))
    keys = [item["item_key"] for item in batch["items"]]
    human = {key: ("keep" if (n % 2 == 0) != (n in flips) else "drop") for n, key in enumerate(keys)}
    export = tmp_path / f"{name}-grades.json"
    export.write_text(json.dumps({"grades": [
        {"slate_id": batch["batch_id"], "item_key": key, "grade": grade, "grader": "owner"}
        for key, grade in human.items()
    ]}))
    return path, export, human


def test_two_batches_share_every_position_key_and_no_card(budget):
    one, two = lines_batch(budget, CLUBS_ONE), lines_batch(budget, CLUBS_TWO)
    assert one["batch_id"] != two["batch_id"]
    assert [i["item_key"] for i in one["items"]] == [i["item_key"] for i in two["items"]]
    assert not {bench.card_digest(i) for i in one["items"]} & {bench.card_digest(i) for i in two["items"]}


def test_a_judge_grade_saved_for_one_batch_is_never_reused_for_another_batchs_cards(tmp_path, budget):
    """The Checker's case: same judge, same directory, same keys, no card in common."""
    one, two = lines_batch(budget, CLUBS_ONE), lines_batch(budget, CLUBS_TWO)
    path_one, _, _ = save_batch(tmp_path, "one", one)
    path_two, _, human_two = save_batch(tmp_path, "two", two, flips=(0, 1))
    judge = spec(task=bench.CARD_LINES_TASK)

    agrees = StandInClients(lambda payload: '{"grade": "keep"}')
    first = bench.judge_items(bench.load_label_items([path_one], task=bench.CARD_LINES_TASK), spec=judge, client=agrees.anthropic, budget=budget, authors=by_others(bench.load_label_items([path_one], task=bench.CARD_LINES_TASK)))
    assert len(agrees.sent) == len(one["items"]) == 12

    grades_two = {f"{two['batch_id']}/{key}": grade for key, grade in human_two.items()}
    items_two = bench.load_label_items([path_two], task=bench.CARD_LINES_TASK)

    def inverse(payload):
        shown = json.loads(payload["messages"][0]["content"])["card"]["title"]
        key = next(k for k, item in items_two.items() if item["card"]["title"] == shown)
        return json.dumps({"grade": "drop" if grades_two[key] == "keep" else "keep"})

    disagrees = StandInClients(inverse)
    second = bench.judge_items(items_two, spec=judge, client=disagrees.anthropic, budget=budget, known=first["by_card"], authors=by_others(items_two))
    assert len(disagrees.sent) == 12, "every card of the second batch is new to the judge"
    assert all(second["grades"][key] != grade for key, grade in grades_two.items())
    loose = bench.CalibrationBar(min_cards=10, min_per_side=4)
    result = bench.calibrate(grades_two, second["grades"], judge, loose, authors=by_others(grades_two))
    assert not result.calibrated and result.use_agreement == 0.0


def test_the_calibrate_command_ignores_saved_grades_for_cards_it_is_not_shown(tmp_path, budget, capsys):
    one, two = lines_batch(budget, CLUBS_ONE), lines_batch(budget, CLUBS_TWO)
    path_one, export_one, human_one = save_batch(tmp_path, "one", one)
    path_two, export_two, _ = save_batch(tmp_path, "two", two)
    out = tmp_path / "bench"
    out.mkdir()
    judge = spec(task=bench.CARD_LINES_TASK)
    saved = {bench.card_digest(item): human_one[item["item_key"]] for item in one["items"]}
    judged_path = out / "judged-discover_card_lines-opus.json"
    judged_path.write_text(json.dumps({"spec": judge.__dict__, "by_card": saved, "grades": {}}))

    def calibrate(items, export):
        code = bench.main(["calibrate", "--task", bench.CARD_LINES_TASK, "--items", str(items), "--grades",
                           str(export), "--authors", *authors_for(tmp_path, items),
                           "--owner-grader", "owner", "--judge", "opus", "--out-dir", str(out)])
        return code, json.loads((out / "calibration-discover_card_lines-opus.json").read_text())

    code, same_batch = calibrate(path_one, export_one)
    assert same_batch["cards"] == 12 and same_batch["use_agreement"] == 1.0
    code, other_batch = calibrate(path_two, export_two)
    assert code == 1 and other_batch["cards"] == 0 and other_batch["ungraded_by_judge"] == 12
    assert other_batch["grades_digest"] != same_batch["grades_digest"]


def test_a_persons_grades_for_one_batch_never_count_for_another(tmp_path, budget):
    """Same grader, same keys: the export for batch one says nothing about batch two."""
    one, two = lines_batch(budget, CLUBS_ONE), lines_batch(budget, CLUBS_TWO)
    path_one, export_one, human_one = save_batch(tmp_path, "one", one)
    path_two, _, _ = save_batch(tmp_path, "two", two)
    grades = bench.load_person_grades(export_one, grader="owner")
    assert set(grades) == {f"{one['batch_id']}/{key}" for key in human_one}
    assert not set(grades) & set(bench.load_label_items([path_two], task=bench.CARD_LINES_TASK))
    assert set(grades) <= set(bench.load_label_items([path_one, path_two], task=bench.CARD_LINES_TASK))

    out = tmp_path / "bench"
    assert bench.main(["calibrate", "--task", bench.CARD_LINES_TASK, "--items", str(path_two), "--grades",
                       str(export_one), "--authors", *authors_for(tmp_path, path_two),
                       "--owner-grader", "owner", "--judge", "opus", "--out-dir", str(out)]) == 1
    saved = json.loads((out / "calibration-discover_card_lines-opus.json").read_text())
    assert saved["cards"] == 0 and saved["ungraded_by_judge"] == 0


def test_the_same_cards_in_another_order_keep_the_judges_grades_and_drop_the_persons(tmp_path, budget):
    first = lines_batch(budget, CLUBS_ONE, seed=11)
    again = lines_batch(budget, CLUBS_ONE, seed=12)
    assert first["batch_id"] != again["batch_id"]
    assert [i["card"] for i in first["items"]] != [i["card"] for i in again["items"]]
    assert sorted(bench.card_digest(i) for i in first["items"]) == sorted(bench.card_digest(i) for i in again["items"])
    path_first, export_first, _ = save_batch(tmp_path, "first", first)
    path_again, _, _ = save_batch(tmp_path, "again", again)
    judge = spec(task=bench.CARD_LINES_TASK)

    def by_title(payload):
        title = json.loads(payload["messages"][0]["content"])["card"]["title"]
        return json.dumps({"grade": "great" if "set to reach" in title else "dull"})

    asked = StandInClients(by_title)
    saved = bench.judge_items(bench.load_label_items([path_first], task=bench.CARD_LINES_TASK), spec=judge, client=asked.anthropic, budget=budget, authors=by_others(bench.load_label_items([path_first], task=bench.CARD_LINES_TASK)))
    silent = StandInClients(lambda payload: pytest.fail("a card the judge already graded was paid for again"))
    items_again = bench.load_label_items([path_again], task=bench.CARD_LINES_TASK)
    resumed = bench.judge_items(items_again, spec=judge, client=silent.anthropic, budget=budget, known=saved["by_card"], authors=by_others(items_again))
    assert silent.sent == [] and len(resumed["grades"]) == 12
    for key, item in items_again.items():
        assert resumed["grades"][key] == ("great" if "set to reach" in item["card"]["title"] else "dull")
    assert not set(bench.load_person_grades(export_first, grader="owner")) & set(items_again)


def test_one_changed_word_on_one_card_makes_a_new_batch_and_a_new_card(budget):
    results = paired_results(budget, bench.CARD_LINES_TASK)
    before = bench.build_pair_manifest(results, challenger="sonnet", seed=7)[0]
    changed = json.loads(json.dumps(results))
    answer = {**changed["rows"]["7001/sonnet"]["fields"], "second_line": "A new line."}
    changed["rows"]["7001/sonnet"]["raw"] = json.dumps(answer)
    after = bench.build_pair_manifest(changed, challenger="sonnet", seed=7)[0]
    assert after["batch_id"] != before["batch_id"]
    assert [i["item_key"] for i in after["items"]] == [i["item_key"] for i in before["items"]]
    differing = [a for a, b in zip(after["items"], before["items"]) if bench.card_digest(a) != bench.card_digest(b)]
    assert len(differing) == 1 and differing[0]["card"]["headline"] == "A new line."


# --- a judge is measured on one writer's cards at a time ----------------------


def rodeo_batch(budget, clubs) -> dict:
    def answer(payload):
        club = next(c for c in clubs if c in payload["messages"][0]["content"])
        verb = "lift" if payload["model"] == llm_models.CLAUDE_SONNET_MODEL else "win"
        return rodeo_answer(f"The {club} {verb} the 2021 Coastal Series")

    inputs = [rodeo_input(9001 + i, f"Will the {club} win the 2021 Coastal Series?") for i, club in enumerate(clubs)]
    results = run(bench.RODEO_TASK, inputs, StandInClients(answer), budget)
    return bench.build_pair_manifest(results, challenger="sonnet")[0]


TEN = (CLUBS_ONE + CLUBS_TWO)[:10]


def test_a_batch_of_another_writers_cards_is_refused_not_counted(tmp_path, budget):
    """The Checker's case: ten pairs per writer; neither 20-card batch may lend its cards to the other."""
    lines, rodeo = lines_batch(budget, TEN), rodeo_batch(budget, TEN)
    assert len(lines["items"]) == len(rodeo["items"]) == 20
    path_lines, export_lines, _ = save_batch(tmp_path, "lines", lines)
    path_rodeo, export_rodeo, _ = save_batch(tmp_path, "rodeo", rodeo)

    assert len(bench.load_label_items([path_lines], task=bench.CARD_LINES_TASK)) == 20
    assert len(bench.load_label_items([path_rodeo], task=bench.RODEO_TASK)) == 20
    for paths, task in (
        ([path_lines, path_rodeo], bench.CARD_LINES_TASK),
        ([path_lines, path_rodeo], bench.RODEO_TASK),
        ([path_rodeo], bench.CARD_LINES_TASK),
        ([path_lines], bench.RODEO_TASK),
    ):
        with pytest.raises(bench.BenchmarkRefused, match=f"not a batch of {task} cards"):
            bench.load_label_items(paths, task=task)


def test_the_calibrate_command_cannot_qualify_a_judge_on_another_writers_cards(tmp_path, budget, capsys):
    lines, rodeo = lines_batch(budget, TEN), rodeo_batch(budget, TEN)
    path_lines, _, human_lines = save_batch(tmp_path, "lines", lines)
    path_rodeo, _, human_rodeo = save_batch(tmp_path, "rodeo", rodeo)
    export = tmp_path / "both-grades.json"
    export.write_text(json.dumps({"grades": [
        {"slate_id": batch["batch_id"], "item_key": key, "grade": grade, "grader": "owner"}
        for batch, human in ((lines, human_lines), (rodeo, human_rodeo)) for key, grade in human.items()
    ]}))
    out = tmp_path / "bench"
    out.mkdir()
    agreeing = {
        bench.card_digest(item): human[item["item_key"]]
        for batch, human in ((lines, human_lines), (rodeo, human_rodeo)) for item in batch["items"]
    }
    for task in (bench.CARD_LINES_TASK, bench.RODEO_TASK):
        judge = spec(task=task)
        (out / f"judged-{task}-opus.json").write_text(json.dumps({"spec": judge.__dict__, "by_card": agreeing}))

    def calibrate(task, *paths):
        code = bench.main(["calibrate", "--task", task, "--items", *map(str, paths), "--grades", str(export),
                           "--authors", *authors_for(tmp_path, *paths),
                           "--owner-grader", "owner", "--judge", "opus", "--out-dir", str(out)])
        return code, capsys.readouterr()

    for task, own, other in ((bench.CARD_LINES_TASK, path_lines, path_rodeo), (bench.RODEO_TASK, path_rodeo, path_lines)):
        code, printed = calibrate(task, own, other)
        assert code == 2 and "not a batch of" in printed.err, "40 cards across two writers must not pass"
        code, printed = calibrate(task, other)
        assert code == 2 and "not a batch of" in printed.err, "zero cards of the requested writer must not pass"
        assert not (out / f"calibration-{task}-opus.json").exists()
        code, printed = calibrate(task, own)
        saved = json.loads((out / f"calibration-{task}-opus.json").read_text())
        assert code == 1 and saved["cards"] == 20 and saved["calibrated"] is False


def test_the_committed_blind_batches_belong_to_the_writer_they_were_made_for():
    guess = BACKEND / "data" / "guess"
    rodeo = [guess / "rodeo_h2h_eval_batch.json", guess / "rodeo_h2h_eval_part2_batch.json"]
    lines = [guess / "discover_card_lines_eval_batch.json"]
    assert len(bench.load_label_items(rodeo, task=bench.RODEO_TASK)) == 94
    assert len(bench.load_label_items(lines, task=bench.CARD_LINES_TASK)) == 80
    with pytest.raises(bench.BenchmarkRefused):
        bench.load_label_items(rodeo, task=bench.CARD_LINES_TASK)
    with pytest.raises(bench.BenchmarkRefused):
        bench.load_label_items(lines, task=bench.RODEO_TASK)


def test_a_batch_whose_id_and_cards_disagree_is_refused(tmp_path, budget):
    lines, rodeo = lines_batch(budget, CLUBS_ONE), rodeo_batch(budget, CLUBS_ONE)
    renamed = tmp_path / "renamed.json"
    renamed.write_text(json.dumps({**rodeo, "batch_id": lines["batch_id"]}))
    with pytest.raises(bench.BenchmarkRefused, match="not a batch of"):
        bench.load_label_items([renamed], task=bench.CARD_LINES_TASK)
    with pytest.raises(bench.BenchmarkRefused, match="not a batch of"):
        bench.load_label_items([renamed], task=bench.RODEO_TASK)
    one_stray = tmp_path / "stray.json"
    one_stray.write_text(json.dumps({**lines, "items": [*lines["items"][:-1], rodeo["items"][0]]}))
    with pytest.raises(bench.BenchmarkRefused, match="not a batch of"):
        bench.load_label_items([one_stray], task=bench.CARD_LINES_TASK)


def test_a_batch_file_needs_an_id_and_two_files_may_not_share_one(tmp_path, budget):
    batch = lines_batch(budget, CLUBS_ONE)
    for name, payload in (("none", {**batch, "batch_id": ""}), ("a", batch), ("b", batch)):
        (tmp_path / f"{name}.json").write_text(json.dumps(payload))
    with pytest.raises(ValueError, match="batch id"):
        bench.load_label_items([tmp_path / "none.json"], task=bench.CARD_LINES_TASK)
    with pytest.raises(ValueError, match="repeated batch id"):
        bench.load_label_items([tmp_path / "a.json", tmp_path / "b.json"], task=bench.CARD_LINES_TASK)


# --- the commands -------------------------------------------------------------


def write_calibration_inputs(tmp_path, *, judge_agrees: bool):
    items = {}
    for i in range(70):
        item = bench.RodeoWriter().card_item(rodeo_input(), {"prompt": f"Statement {i}", "sub": "S."})
        items[f"rh-{i:03d}"] = {**item, "item_key": f"rh-{i:03d}"}
    batch = tmp_path / "batch.json"
    batch.write_text(json.dumps({"batch_id": "label-rodeo-pair-test", "items": list(items.values())}))
    human = {key: ("keep" if n < 40 else "drop") for n, key in enumerate(sorted(items))}
    grades = tmp_path / "grades.json"
    grades.write_text(json.dumps({"grades": [
        {"slate_id": "label-rodeo-pair-test", "item_key": key, "grade": grade, "grader": "owner"} for key, grade in human.items()
    ]}))
    out = tmp_path / "bench"
    out.mkdir(exist_ok=True)
    judged = human if judge_agrees else {key: "keep" for key in human}
    (out / "judged-guess_rodeo_writer-opus.json").write_text(json.dumps({
        "spec": spec().__dict__, "by_card": {bench.card_digest(items[key]): grade for key, grade in judged.items()},
        "grades": {}, "unreadable": [], "stopped": "",
    }))
    return ["calibrate", "--task", bench.RODEO_TASK, "--items", str(batch), "--grades", str(grades),
            "--authors", *authors_for(tmp_path, batch),
            "--owner-grader", "owner", "--judge", "opus", "--out-dir", str(out)], out


def test_calibrate_reads_saved_judge_grades_and_asks_nobody_without_live(tmp_path, capsys):
    argv, out = write_calibration_inputs(tmp_path, judge_agrees=True)
    assert bench.main(argv) == 0
    saved = json.loads((out / "calibration-guess_rodeo_writer-opus.json").read_text())
    assert saved["calibrated"] is True and saved["cards"] == 70
    assert "calibrated" in capsys.readouterr().out
    assert not (out / "spend.json").exists()


def test_calibrate_exits_non_zero_for_a_judge_short_of_the_bar(tmp_path, capsys):
    argv, out = write_calibration_inputs(tmp_path, judge_agrees=False)
    assert bench.main(argv) == 1
    assert "NOT calibrated" in capsys.readouterr().out
    assert json.loads((out / "calibration-guess_rodeo_writer-opus.json").read_text())["calibrated"] is False


def test_judge_grades_saved_for_another_judge_are_not_used(tmp_path):
    argv, out = write_calibration_inputs(tmp_path, judge_agrees=True)
    argv[argv.index("opus")] = "sonnet"
    (out / "judged-guess_rodeo_writer-opus.json").rename(out / "judged-guess_rodeo_writer-sonnet.json")
    assert bench.main(argv) == 1
    assert json.loads((out / "calibration-guess_rodeo_writer-sonnet.json").read_text())["cards"] == 0


def test_score_refuses_without_a_passing_calibration_before_it_looks_for_a_key(tmp_path, budget, capsys, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    argv, out = write_calibration_inputs(tmp_path, judge_agrees=False)
    (out / "results.json").write_text(json.dumps(results_for_scoring(budget)))
    assert bench.main(["score", "--judge", "opus", "--out-dir", str(out), "--live"]) == 2
    assert "no calibration" in capsys.readouterr().err
    assert bench.main(argv) == 1
    assert bench.main(["score", "--judge", "opus", "--out-dir", str(out), "--live"]) == 2
    assert "did not reach the bar" in capsys.readouterr().err
    assert not (out / "scores-opus.json").exists()


@pytest.mark.parametrize(
    "ci, reason",
    [({}, "test run"), ({"CI": "true"}, "under CI"), ({"GITHUB_ACTIONS": "true"}, "under CI"),
     ({"CI": "true", "GITHUB_ACTIONS": "true"}, "under CI")],
    ids=["a test run alone", "CI", "GitHub Actions", "both"],
)
def test_run_and_score_ask_nobody_from_a_test_even_with_live(tmp_path, budget, capsys, monkeypatch, ci, reason):
    """Hosted CI sets its own variables: the refusal names CI there and the test run elsewhere."""
    for name in ("CI", "GITHUB_ACTIONS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in ci.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-value")
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-real-value")
    frozen = tmp_path / "frozen.json"
    frozen.write_text(json.dumps({
        "task": bench.RODEO_TASK, "frozen_at": "2021-01-05T12:00:00Z", "inputs": [rodeo_input()],
    }))
    out = tmp_path / "bench"
    assert bench.main(["run", "--inputs", str(frozen), "--out-dir", str(out)]) == 2
    assert "--live" in capsys.readouterr().err
    assert bench.main(["run", "--inputs", str(frozen), "--out-dir", str(out), "--live"]) == 2
    assert reason in capsys.readouterr().err
    assert not (out / "results.json").exists()
    assert bench.main(["run", "--inputs", str(frozen), "--out-dir", str(BACKEND / "data"), "--live"]) == 2
    assert "inside the repository" in capsys.readouterr().err

    argv, out = write_calibration_inputs(tmp_path, judge_agrees=True)
    assert bench.main(argv) == 0
    (out / "results.json").write_text(json.dumps(results_for_scoring(budget)))
    assert bench.main(["score", "--judge", "opus", "--out-dir", str(out), "--live"]) == 2
    assert reason in capsys.readouterr().err
    assert not (out / "scores-opus.json").exists() and not (out / "spend.json").exists()
    assert bench.main([*argv, "--live"]) == 2
    assert reason in capsys.readouterr().err


def test_manifest_writes_the_blind_batch_and_the_private_key_map_side_by_side(tmp_path, budget, capsys):
    out = tmp_path / "bench"
    out.mkdir()
    (out / "results.json").write_text(json.dumps(paired_results(budget)))
    assert bench.main(["manifest", "--challenger", "sonnet", "--out-dir", str(out)]) == 0
    assert "5 pairs, 10 blind cards" in capsys.readouterr().out
    public = json.loads((out / "blind_batch.json").read_text())
    private = json.loads((out / "key_map.private.json").read_text())
    assert private["batch_id"] == public["batch_id"] and len(private["items"]) == len(public["items"]) == 10
    first = (out / "blind_batch.json").read_bytes()
    assert bench.main(["manifest", "--challenger", "sonnet", "--out-dir", str(out)]) == 0
    assert (out / "blind_batch.json").read_bytes() == first


def test_frozen_inputs_need_a_task_a_dated_moment_and_at_least_one_input(tmp_path):
    path = tmp_path / "frozen.json"
    path.write_text(json.dumps({"task": bench.RODEO_TASK, "frozen_at": "2021-01-05T12:00:00", "inputs": [rodeo_input()]}))
    with pytest.raises(ValueError, match="time zone"):
        bench.load_frozen_inputs(path)
    path.write_text(json.dumps({"task": bench.RODEO_TASK, "frozen_at": "2021-01-05T12:00:00Z", "inputs": []}))
    with pytest.raises(ValueError, match="no frozen inputs"):
        bench.load_frozen_inputs(path)
    path.write_text(json.dumps({"task": bench.RODEO_TASK, "frozen_at": "2021-01-05T12:00:00Z", "inputs": [rodeo_input()]}))
    task, frozen_at, inputs = bench.load_frozen_inputs(path)
    assert (task, frozen_at, len(inputs)) == (bench.RODEO_TASK, FROZEN_AT, 1)
