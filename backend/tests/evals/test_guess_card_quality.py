"""Stand-in judge and fixed writer door for the Oddly Fun eval (#14971)."""

import json
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.utils import guess_daily
from app.utils.guess_card_quality import (
    Answer,
    judge_written_card,
    load_judge_rubric,
    uses_fan_count,
)
from app.utils.guess_card_quality_reports import (
    build_weekly_brief_payload,
    load_weekly_brief_prompt,
    read_set_reports,
    score_log_lines,
    should_promote_candidate,
)
from app.utils.guess_daily_writer import card_claim_fingerprint
from scripts.evals.guess_card_quality import (
    LabelAgreement,
    QuestionAgreement,
    agreement_by_question,
    agreement_from_gold,
    gold_partition,
    hand_written_bar,
    judge_card,
    load_gold,
    load_hand_written_days,
    render_agreement,
    render_score,
    score_day,
)
from scripts.evals.guess_cards_report import main as report_main

DAY = date(2024, 7, 4)
AS_OF = datetime(2024, 7, 4, 12, tzinfo=timezone.utc)
TRUSTED = QuestionAgreement(consensus_cards=20, judge_matches=18)


@pytest.fixture
def example_day():
    # Invented teams and outcomes. Nothing from a served Daily goes in this fixture.
    teams = (
        "Juniper",
        "Willow",
        "Hemlock",
        "Maple",
        "Birch",
        "Dogwood",
        "Aspen",
        "Spruce",
        "Balsam",
        "Redwood",
        "Chestnut",
        "Cypress",
        "Sequoia",
        "Magnolia",
        "Acacia",
    )
    steps = {"easy": [], "medium": [], "hard": []}
    markets = {}
    for step_number, (step, kind) in enumerate(
        (("easy", "side"), ("medium", "four"), ("hard", "chance"))
    ):
        for index in range(5):
            market_id = step_number * 5 + index + 1
            team = teams[market_id - 1]
            card = {
                "id": f"made-up-{market_id}",
                "kind": kind,
                "topic": "Sports",
                "prompt": f"{team} wins the cup",
                "short": f"{team} wins the cup",
                "context": "Two teams meet in the final.",
                "emoji": "🏆",
                "extras": ["⭐", "🎉"],
                "source": {"market_id": market_id, "outcome_name": "Yes"},
                "roastHigh": f"{{n}}, {{g}} on {team} is a lot for one game.",
                "roastLow": f"{{n}}, {{g}} barely gives {team} a chance.",
                "fixture_provenance": "stand-in",
            }
            steps[step].append(card)
            markets[market_id] = {
                "id": market_id,
                "name": f"Will {team} win the cup?",
                "description": f"Two teams meet in the final for the {team} cup, settled on one game.",
                "status": "open",
                "representation": "verified_title",
                "outcomes": [
                    {
                        "id": market_id * 10,
                        "name": "Yes",
                        "probability": 0.65,
                        "rendered_percent": 65,
                        "last_updated": (AS_OF - timedelta(hours=1)).isoformat(),
                    },
                ],
            }
    return {"step_cards": steps}, markets


class StandIn:
    def __init__(self, *, no=None, fail=None, abstain=None):
        self.no = no or {}
        self.fail = fail or {}
        self.abstain = abstain or {}
        self.calls = []

    def judge(self, prompt, payload):
        index = len(self.calls)
        self.calls.append((prompt, payload))
        answers = {
            key: (
                {"fan_count": 0 if key == self.no.get(index) else 100}
                if uses_fan_count(question)
                else {"yes": key != self.no.get(index)}
            )
            | {"reason": "A fixture judgment."}
            for key, question in payload["questions"].items()
        }
        if index in self.abstain:
            answers[self.abstain[index]] = {
                "yes": None,
                "reason": "Evidence is missing.",
            }
        if self.fail.get(index) == "missing":
            answers.pop("keeps_the_guess")
        elif self.fail.get(index) == "string":
            answers["keeps_the_guess"]["yes"] = "no"
        elif self.fail.get(index) == "exception":
            raise ConnectionError("Stand-in failed")
        return answers


def score(example_day, judge, **kwargs):
    day_entry, markets = example_day
    return score_day(
        day_entry,
        judge,
        day=DAY,
        reference_time=AS_OF,
        market_details=markets,
        **kwargs,
    )


def test_scores_the_whole_set_with_card_words_and_dated_evidence(example_day):
    judge = StandIn()
    notes = [{"fact": "The final is a single game.", "source": "fixture rules"}]
    inputs = {"recorded_fact": "The final is a single game."}
    example_day[1][1]["rules_line"] = "This final is decided in one game."
    example_day[1][1]["close_time"] = AS_OF.isoformat()
    result = score(
        example_day,
        judge,
        facts_by_card={"made-up-1": notes},
        writer_inputs_by_card={"made-up-1": inputs},
    )

    assert result.percent == 100
    assert result.rubric_version == "guess-card-quality/v4"
    assert len(result.cards) == len(judge.calls) == 15
    assert all(card.passes(result.counted_questions) for card in result.cards)
    prompt, payload = judge.calls[0]
    assert "null for Not judged" in prompt
    assert payload["as_of"] == AS_OF.isoformat()
    assert payload["resolved_answer"]["answer"] == 65
    assert set(payload["markets"]) == {"1"}
    assert payload["facts"] == notes
    assert payload["writer_inputs"] == inputs
    assert payload["machine_written"] is True
    assert payload["markets"]["1"]["rules_line"] == "This final is decided in one game."
    assert payload["markets"]["1"]["close_time"] == AS_OF.isoformat()
    assert "fixture_provenance" not in payload["card"]
    assert set(result.cards[0].answers) == set(payload["questions"])
    assert all(
        set(question)
        == {"id", "question", "definition", "refusal_reason"}
        | ({"answer_type"} if uses_fan_count(question) else set())
        for question in payload["questions"].values()
    )
    assert "statement_form" not in payload["questions"]
    assert len(payload["questions"]) == 12
    assert result.cards[0].answers["familiar_subject"].fan_count == 100
    assert "familiar_subject" not in result.pass_rates
    assert {
        "names_the_edition",
        "can_be_reasoned",
        "worth_guessing",
        "clear_on_one_read",
        "subject_has_a_cue",
        "number_has_a_stake",
    } <= payload["questions"].keys()
    assert result.pass_rates["statement_form"] == {
        "yes": 15,
        "answered": 15,
        "percent": 100,
    }
    assert result.pass_rates["slider_in_range"] == {
        "yes": 5,
        "answered": 5,
        "percent": 100,
    }


def test_writer_door_refusal_stays_in_report_without_costing_a_pass(example_day):
    example_day[0]["step_cards"]["easy"][0]["context"] = "Most expect a close game."
    judge = StandIn(no={1: "facts_true_that_day"})
    result = score(example_day, judge, calibration={"facts_true_that_day": TRUSTED})

    assert len(judge.calls) == 15
    assert result.cards[0].fixed_failure == "context_gives_away_lean"
    assert result.cards[0].answers["keeps_the_guess"].yes
    assert result.cards[0].passes(result.counted_questions)
    assert result.cards[1].fixed_failure is None
    assert not result.cards[1].answers["facts_true_that_day"].yes
    assert result.percent == pytest.approx(100 * 14 / 15)
    assert (
        "Nightly writer checks  14/15 (93.3%) · Refused 1 context_gives_away_lean"
        in (render_score(result, owner_ratings={}).splitlines())
    )
    assert result.pass_rates["facts_true_that_day"]["percent"] == pytest.approx(
        100 * 14 / 15
    )


def test_untrusted_judge_answers_are_reported_without_counting(example_day):
    judge = StandIn(no={0: "facts_true_that_day", 1: "keeps_the_guess"})
    calibrated = {
        "facts_true_that_day": TRUSTED,
        "keeps_the_guess": replace(TRUSTED, consensus_cards=19),
    }
    result = score(example_day, judge, calibration=calibrated)

    assert result.counted_questions == ("facts_true_that_day",)
    assert not result.cards[1].answers["keeps_the_guess"].yes
    assert result.pass_rates["keeps_the_guess"]["yes"] == 14
    assert result.percent == pytest.approx(100 * 14 / 15)


@pytest.mark.parametrize(
    "agreement",
    [
        QuestionAgreement(consensus_cards=19, judge_matches=19),
        QuestionAgreement(consensus_cards=20, judge_matches=17),
        QuestionAgreement(consensus_cards=21, judge_matches=18),
        QuestionAgreement(consensus_cards=20, judge_matches=21),
    ],
)
def test_trust_requires_twenty_consensus_cards_and_ninety_percent(agreement):
    assert not agreement.trusted
    assert TRUSTED.trusted


def test_statement_slider_and_subject_rules_report_their_own_answers(example_day):
    day_entry, markets = example_day
    easy = day_entry["step_cards"]["easy"]
    easy[0]["prompt"] = "Will Juniper win the cup?"
    easy[1]["prompt"] = easy[1]["short"] = "Willow Falcons win the cup"
    markets[2]["name"] = "Will Willow Falcons win the cup?"
    easy[2]["prompt"] = easy[2]["short"] = easy[1]["prompt"]
    markets[3]["name"] = markets[2]["name"]
    easy[3]["prompt"] = easy[3]["short"] = "Willow Wolves win the cup"
    markets[4]["name"] = "Will Willow Wolves win the cup?"
    markets[11]["outcomes"][0].update(probability=0.96, rendered_percent=96)

    result = score(example_day, StandIn())

    assert result.cards[0].fixed_checks["statement_form"] is False
    assert result.cards[2].fixed_checks["unique_subject"] is False
    assert result.cards[3].fixed_checks["unique_subject"] is True
    assert result.cards[10].fixed_checks["slider_in_range"] is False
    assert result.pass_rates["statement_form"]["yes"] == 14
    assert result.pass_rates["unique_subject"]["yes"] == 14
    assert result.pass_rates["slider_in_range"]["yes"] == 4
    assert result.counted_questions == ()
    assert result.percent == 80
    rendered = render_score(result, owner_ratings={}).splitlines()
    assert rendered[0] == "Set score 80.0%"
    assert "Is the slider's answer between 5 and 95?  4/5 (80.0%)" in rendered
    assert (
        "Does the line under the card leave the guess open, without stating current odds, a forecast, the favored choice, or a fact that settles the outcome?  15/15 (100.0%) · 15/15 judged (100.0%) (calibration only)"
        in rendered
    )


def test_reuses_the_writers_day_and_history_repeat_checks(example_day):
    day_entry, markets = example_day
    easy = day_entry["step_cards"]["easy"]
    easy[0]["prompt"] = easy[0]["short"] = "Juniper Hawks win the cup"
    markets[1]["name"] = "Will Juniper Hawks win the cup?"
    easy[1]["source"]["market_id"] = easy[0]["source"]["market_id"]
    easy[2]["prompt"] = easy[2]["short"] = easy[0]["prompt"]
    markets[3]["name"] = markets[1]["name"]
    already_played = card_claim_fingerprint(easy[3])
    result = score(example_day, StandIn(), played_fingerprints={already_played})

    assert [card.fixed_failure for card in result.cards[:5]] == [
        None,
        "duplicate_day_market",
        "duplicate_day_subject",
        "already_played_card",
        None,
    ]
    assert result.cards[1].fixed_checks["unique_subject"] is False
    assert result.cards[2].fixed_checks["unique_subject"] is False
    assert result.cards[3].passes(result.counted_questions)
    assert result.percent == pytest.approx(100 * 13 / 15)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ("missing", "invalid_response"),
        ("string", "invalid_response"),
        ("exception", "client_error"),
    ],
)
def test_missing_judge_answer_keeps_other_receipts_and_withholds_score(
    example_day, failure, expected
):
    result = score(
        example_day,
        StandIn(fail={0: failure}),
        calibration={"keeps_the_guess": TRUSTED},
    )

    assert result.percent is None
    assert result.cards[0].judge_error == expected
    assert result.cards[0].answers is None
    assert len(result.cards) == 15
    assert all(card.passes(result.counted_questions) for card in result.cards[1:])


def test_missing_market_evidence_is_not_a_low_quality_score(example_day):
    example_day[1].pop(1)
    result = score(example_day, StandIn())

    assert result.percent is None
    assert result.cards[0].missing_markets == (1,)
    assert all(card.passes(result.counted_questions) for card in result.cards[1:])


def test_partial_set_cannot_pass_the_eval(example_day):
    example_day[0]["step_cards"]["hard"].pop()
    judge = StandIn()
    with pytest.raises(ValueError, match="complete Daily"):
        score(example_day, judge)
    assert judge.calls == []


def test_gold_loads_only_seven_past_hand_written_sets_and_their_bar(example_day):
    days = load_hand_written_days()
    assert len(days) == 7
    assert (
        sum(
            len(cards)
            for entry in days.values()
            for cards in entry["step_cards"].values()
        )
        == 105
    )
    result = score(example_day, StandIn())
    baseline = [
        replace(result, day=day, percent=80 if index == 0 else 90)
        for index, day in enumerate(days)
    ]
    assert hand_written_bar(baseline) == pytest.approx((80 + 6 * 90) / 7)
    assert hand_written_bar(baseline[1:]) is None
    assert (
        hand_written_bar([*baseline[:-1], replace(baseline[-1], rubric_version="old")])
        is None
    )
    assert (
        hand_written_bar(
            [
                *baseline[:-1],
                replace(baseline[-1], counted_questions=("useful_context",)),
            ]
        )
        is None
    )


def test_changed_schedule_text_does_not_move_the_gold_baseline(tmp_path):
    days = {day.isoformat(): entry for day, entry in load_hand_written_days().items()}
    first = next(iter(days.values()))
    actual = first["step_cards"]["easy"][0]["context"]
    first["step_cards"]["easy"][0]["context"] = "Changed for this fixture."
    path = tmp_path / "schedule.json"
    path.write_text(json.dumps({"days": days}), encoding="utf-8")

    with pytest.raises(ValueError, match="use the pinned schedule"):
        load_hand_written_days(schedule_path=path)
    first_pinned = next(iter(load_hand_written_days().values()))
    assert first_pinned["step_cards"]["easy"][0]["context"] == actual


def test_agreement_exposes_disagreement_abstentions_and_missing_judgments(example_day):
    key = "keeps_the_guess"
    result = score(example_day, StandIn(no={1: key}))
    fable = {
        "made-up-1": {key: False},
        "made-up-2": {key: True},
        "made-up-3": {key: False},
        "made-up-4": {key: True},
        "not-scored": {key: False},
        "unknown": {key: "Cannot tell"},
    }
    checker = {**fable, "made-up-3": {key: "Cannot tell"}}
    report = agreement_by_question(
        fable,
        checker,
        {card.card_id: card.answers for card in result.cards},
        held_out={"made-up-1", "made-up-2", "made-up-3", "not-scored", "unknown"},
    )

    comparison = report[key]
    assert comparison.fable_checker == LabelAgreement(6, 5, cannot_tell=2)
    assert comparison.judge_fable == LabelAgreement(
        4, 1, cannot_tell=1, missing_judge=1
    )
    assert comparison.judge_checker == LabelAgreement(
        3, 1, cannot_tell=2, missing_judge=1
    )
    assert comparison.held_out_consensus == QuestionAgreement(3, 0)
    assert comparison.odd_one_out == ("made-up-1", "made-up-2")
    assert report["familiar_subject"].held_out_consensus.agreement is None
    rendered = render_agreement(report)
    assert "5/6 (83.3%), 2 Cannot tell" in rendered
    assert "Questions still untrusted" in rendered
    assert "- keeps_the_guess · made-up-1, made-up-2" in rendered


def test_tune_answers_do_not_make_the_judge_trusted():
    key = "familiar_subject"
    label = {f"case-{i}": {key: True} for i in range(23)}
    verdict = {card: {key: Answer(True, "Fixture answer")} for card in label}
    held_out = {f"case-{i}" for i in range(19)}
    report = agreement_by_question(label, label, verdict, held_out=held_out)[key]

    assert report.judge_checker.agreed == 23
    assert report.held_out_consensus == QuestionAgreement(19, 19)
    assert not report.held_out_consensus.trusted
    held_out.add("case-19")
    verdict.pop("case-19")
    report = agreement_by_question(label, label, verdict, held_out=held_out)[key]
    assert report.held_out_consensus == QuestionAgreement(20, 19)
    assert report.held_out_consensus.trusted


def test_archived_labels_and_copy_pairs_are_available_for_blind_grading():
    gold = load_gold()
    cases = gold["writer_review"]["cases"]
    assert len(cases) == 15
    assert sum(not case["expected"]["keeps_the_guess"] for case in cases) == 13
    assert all(fault["reason"] for case in cases for fault in case["faults"])
    retired = gold["retired_writer_review"]
    assert retired["status"] == "retired"
    assert len(retired["cases"]) == 12
    assert retired["withheld_count"] == 1
    assert all(case["id"] != "w_m_bcf51bab5f51" for case in retired["cases"])
    for case in [*cases, *retired["cases"]]:
        labels = case["expected"] | case["fixed_expected"]
        for fault in case["faults"]:
            assert fault["rubric_ids"]
            assert all(labels[rubric_id] is False for rubric_id in fault["rubric_ids"])
    assert any(case["expected"].get("can_be_reasoned") is False for case in cases)
    assert any(case["expected"].get("worth_guessing") is False for case in cases)
    pairs = gold["hand_written_edits"]["pairs"]
    assert sum(pair["after"] is not None for pair in pairs) == 12
    assert sum(pair["after"] is None for pair in pairs) == 2

    judge = StandIn()
    pair = next(pair for pair in pairs if pair["after"])
    for side in ("before", "after"):
        assert judge_card(judge, {**pair[side], "day": pair["day"]})
    assert len(judge.calls) == 2
    for _, payload in judge.calls:
        assert "expected" not in payload
        assert "review_reason" not in payload
        assert "id" not in payload["card"]


def test_offline_and_nightly_read_one_shared_rubric_per_set(example_day, monkeypatch):
    original = Path.read_text
    reads = []

    def read_file(path, *args, **kwargs):
        if path.name in {"card_quality_rubric.json", "card_quality_judge_prompt.txt"}:
            reads.append(path)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_file)
    judge = StandIn()
    result = score(example_day, judge)
    assert result.percent == 100
    assert len(judge.calls) == 15
    assert [path.name for path in reads] == [
        "card_quality_rubric.json",
        "card_quality_judge_prompt.txt",
    ]
    assert all(path.parent.parts[-2:] == ("data", "guess") for path in reads)


def test_nightly_reuses_the_answer_for_a_candidate_card(example_day):
    entry, markets = example_day
    markets[1]["description"] = "This is the cup final."
    markets[1]["end_date"] = "2024-07-05T12:00:00Z"
    first = entry["step_cards"]["easy"][0]
    rubric = load_judge_rubric()
    judge = StandIn(no={0: "facts_true_that_day"})
    answers = judge_written_card(
        first,
        judge,
        step="easy",
        day=DAY,
        reference_time=AS_OF,
        market_details=markets,
        rubric=rubric,
    )
    evidence = judge.calls[0][1]["markets"]["1"]
    assert evidence["description"] == "This is the cup final."
    assert evidence["end_date"] == "2024-07-05T12:00:00Z"

    result = score(
        example_day,
        judge,
        rubric=rubric,
        prejudged={first["id"]: answers},
        calibration={"facts_true_that_day": TRUSTED},
    )
    assert len(judge.calls) == 15
    assert result.cards[0].answers == answers
    assert result.percent == pytest.approx(100 * 14 / 15)
    assert all(card.answers for card in result.cards)


def test_card_judge_refuses_a_candidate_without_market_evidence(example_day):
    judge = StandIn()
    first = example_day[0]["step_cards"]["easy"][0]

    with pytest.raises(ValueError, match="current market evidence"):
        judge_written_card(
            first,
            judge,
            step="easy",
            day=DAY,
            reference_time=AS_OF,
            market_details={},
            rubric=load_judge_rubric(),
        )
    assert judge.calls == []


def test_reports_keep_answers_reasons_and_incomplete_sets(
    example_day, tmp_path, capsys
):
    trusted = {"keeps_the_guess": TRUSTED}
    scored = score(example_day, StandIn(), calibration=trusted)
    incomplete = score(
        example_day,
        StandIn(no={0: "keeps_the_guess"}, fail={1: "exception"}),
        calibration=trusted,
    )
    failed = incomplete.cards[0]
    reason = 'A clue gives it away.\nA quoted "line".'
    failed = replace(
        failed, answers={**failed.answers, "keeps_the_guess": Answer(False, reason)}
    )
    incomplete = replace(incomplete, cards=(failed, *incomplete.cards[1:]))
    student = list(score_log_lines("student", incomplete, brief_revision="base"))
    teacher = list(score_log_lines("teacher", scored, brief_revision="base"))
    tomorrow = list(
        score_log_lines(
            "teacher",
            replace(scored, day=DAY + timedelta(days=1)),
            brief_revision="base",
        )
    )
    assert len(student) == 16 and all(len(line.splitlines()) == 1 for line in student)
    assert all(line.startswith("guess_card_eval_card ") for line in student[:-1])
    assert student[-1].startswith("guess_card_eval_set ")
    card_row = json.loads(student[0].split(" ", 1)[1])
    assert card_row["answers"]["keeps_the_guess"] == {"yes": False, "reason": reason}
    assert card_row["answers"]["clear_on_one_read"] == {
        "fan_count": 100,
        "reason": "A fixture judgment.",
    }
    assert (card_row["set_name"], card_row["day"], card_row["card_id"]) == (
        "student",
        DAY.isoformat(),
        failed.card_id,
    )
    assert json.loads(student[1].split(" ", 1)[1])["judge_error"] == "client_error"
    parsed = read_set_reports([*teacher, *student, *tomorrow, student[-1]])
    assert len(parsed) == 3
    assert parsed[0].percent is None
    assert parsed[0].pass_rates["keeps_the_guess"]["answered"] == 14

    logs = tmp_path / "saved.log"
    lines = [*teacher, *student, *tomorrow]
    logs.write_text(
        "unrelated log\n" + "\n".join(f"worker INFO {line}" for line in lines),
        encoding="utf-8",
    )
    report_main(["--nightly-summary", str(logs)])
    table = capsys.readouterr().out
    assert "| Measure | Teacher | Student | Student with the candidate brief |" in table
    assert "| Nights reported | 2/2 | 1/2 | 0/2 |" in table
    assert "| Set number (mean) | 100.0% (2/2 scored) | No score | No score |" in table
    assert (
        "| keeps_the_guess | 30/30 (100.0%) · 30/30 judged (100.0%)"
        " | 13/14 (92.9%) · 14/15 judged (93.3%) | No answers |"
    ) in table


def test_reader_refuses_conflicting_reruns_and_bad_counts(example_day):
    scored = score(example_day, StandIn())
    last = list(score_log_lines("student", scored, brief_revision="base"))[-1]
    rerun = list(
        score_log_lines("student", replace(scored, percent=0), brief_revision="base")
    )[-1]
    with pytest.raises(ValueError, match="Conflicting card eval reports"):
        read_set_reports([last, rerun])
    marker, raw = last.split(" ", 1)
    invalid = json.loads(raw)
    invalid["pass_rates"]["keeps_the_guess"]["answered"] = 0
    with pytest.raises(ValueError, match="Invalid card eval set record"):
        read_set_reports([f"{marker} {json.dumps(invalid)}"])


@pytest.fixture
def binary_rubric():
    rubric = load_judge_rubric()
    return replace(
        rubric,
        version="guess-card-quality/v3",
        questions={
            key: {
                field: value
                for field, value in question.items()
                if field != "answer_type"
            }
            for key, question in rubric.questions.items()
        },
    )


@pytest.fixture
def paired_nights(example_day, binary_rubric):
    calibration = {"facts_true_that_day": TRUSTED}
    lines = []
    for offset in range(3):
        student_no = {0: "facts_true_that_day", 1: "facts_true_that_day"}
        candidate_no = {0: "facts_true_that_day"}
        if offset == 2:
            student_no.update({2: "keeps_the_guess", 3: "keeps_the_guess"})
        else:
            candidate_no[1] = "keeps_the_guess"
        for name, refusals, revision in (
            ("student", student_no, "base"),
            ("student_candidate", candidate_no, "candidate"),
        ):
            scored = score(
                example_day,
                StandIn(no=refusals),
                calibration=calibration,
                rubric=binary_rubric,
            )
            night = replace(scored, day=DAY + timedelta(days=offset))
            lines.extend(score_log_lines(name, night, brief_revision=revision))
    return read_set_reports(lines)


def test_promotion_compares_the_fluctuating_question_over_all_three_nights(
    paired_nights,
    binary_rubric,
):
    student, candidate = paired_nights[:2]
    key = "keeps_the_guess"
    assert student.pass_rates[key]["yes"] > candidate.pass_rates[key]["yes"]
    assert should_promote_candidate(reversed(paired_nights), rubric=binary_rubric)

    last = paired_nights[-1]
    # One more giveaway would leave the counted score higher each night,
    # but the question's pooled rate would now be below the baseline.
    rates = last.pass_rates | {
        key: {"yes": 14, "answered": 15, "percent": 100 * 14 / 15}
    }
    assert not should_promote_candidate(
        [*paired_nights[:-1], replace(last, pass_rates=rates)], rubric=binary_rubric
    )


@pytest.mark.parametrize(
    "fault",
    (
        "tie",
        "no score",
        "missing set",
        "gap",
        "new brief",
        "new rubric",
        "missing answer",
    ),
)
def test_promotion_requires_three_comparable_complete_nights(
    paired_nights, fault, binary_rubric
):
    last = paired_nights[-1]
    if fault == "tie":
        paired_nights[-1] = replace(last, percent=paired_nights[-2].percent)
    elif fault == "no score":
        paired_nights[-1] = replace(last, percent=None)
    elif fault == "missing set":
        paired_nights.pop()
    elif fault == "gap":
        paired_nights[-2:] = [
            replace(r, day=r.day + timedelta(days=1)) for r in paired_nights[-2:]
        ]
    elif fault == "new brief":
        paired_nights[-1] = replace(last, brief_revision="edited")
    elif fault == "new rubric":
        paired_nights[-1] = replace(last, rubric_version="another version")
    elif fault == "missing answer":
        rates = last.pass_rates | {
            "worth_guessing": {"yes": 14, "answered": 14, "percent": 100}
        }
        paired_nights[-1] = replace(last, pass_rates=rates)

    assert not should_promote_candidate(paired_nights, rubric=binary_rubric)


def test_weekly_prompt_has_only_the_weeks_student_failures(example_day, tmp_path):
    failed = score(example_day, StandIn(no={0: "keeps_the_guess"}))
    passed = score(example_day, StandIn())
    entry, markets = example_day
    without_first = {key: value for key, value in markets.items() if key != 1}
    missing_evidence = score(
        (entry, without_first), StandIn(no={0: "facts_true_that_day"})
    )
    starts = DAY - timedelta(days=6)
    lines = []
    for name, result, day in (
        ("student", failed, starts - timedelta(days=1)),
        ("student", passed, starts),
        ("student", missing_evidence, starts + timedelta(days=1)),
        ("student_candidate", failed, DAY),
        ("teacher", failed, DAY),
        ("student", failed, DAY),
        ("student", failed, DAY + timedelta(days=1)),
    ):
        lines.extend(
            score_log_lines(name, replace(result, day=day), brief_revision="brief")
        )
    path = tmp_path / "writer_brief.md"
    path.write_text("Use subjects a casual fan knows.", encoding="utf-8")

    prompt = load_weekly_brief_prompt()
    assert "at most three edits" in prompt and '"fault"' in prompt
    payload = build_weekly_brief_payload(
        [*lines, *lines], week_ending=DAY, brief_path=path
    )
    assert payload["week_start"] == starts.isoformat()
    assert payload["week_end"] == DAY.isoformat()
    assert payload["current_brief"] == "Use subjects a casual fan knows."
    assert len(payload["failed_cards"]) == 1
    (card,) = payload["failed_cards"]
    assert card["card"]["prompt"] == "Juniper wins the cup"
    assert card["card_id"] == "made-up-1"
    assert card["judge_reasons"] == {"keeps_the_guess": "A fixture judgment."}


@pytest.fixture
def archive_clock(monkeypatch):
    archive_time = datetime(2026, 12, 7, 20, tzinfo=timezone.utc)

    class ArchivedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return (
                archive_time.astimezone(tz) if tz else archive_time.replace(tzinfo=None)
            )

    monkeypatch.setattr(guess_daily, "datetime", ArchivedClock)


def test_checker_labels_match_the_archived_card_ids_and_the_fixed_split(archive_clock):
    gold = load_gold()
    checker = gold["checker_review"]["labels"]
    assert len(checker) == 56
    assert set(gold["checker_review"]["sources"]) == {
        "machine_written",
        "2026-12-03",
        "2026-12-04",
    }
    assert sum(card.startswith("2026-12-03/") for card in checker) == 15
    assert sum(card.startswith("2026-12-04/") for card in checker) == 15
    assert sum("/w_" in card for card in checker) == 26
    assert (
        sum(
            label == "Cannot tell" for row in checker.values() for label in row.values()
        )
        == 85
    )
    question_ids = load_judge_rubric().questions.keys() - {
        "subject_has_a_cue",
        "number_has_a_stake",
    }
    assert all(row.keys() == question_ids for row in checker.values())
    assert checker["2026-12-03/h5"]["matches_the_outcome"] == "Cannot tell"
    assert checker["2026-12-04/e2"]["facts_true_that_day"] is False

    split = gold["split"]["cards"]
    covered = {
        f"{day}/{card['id']}"
        for day, entry in load_hand_written_days().items()
        for cards in entry["step_cards"].values()
        for card in cards
    }
    for group in ("writer_review", "retired_writer_review", "owner_ratings"):
        covered.update(f"{card['day']}/{card['id']}" for card in gold[group]["cases"])
    covered.update(
        f"{pair['day']}/{pair['before']['card']['id']}"
        for pair in gold["hand_written_edits"]["pairs"]
    )
    assert set(split) == covered
    assert set(split.values()) == {"tune", "held_out"}
    assert not any("w_m_bcf51bab5f51" in card for card in split)
    assert all(gold_partition(card) == part for card, part in split.items())


def test_gold_report_joins_machine_and_revised_hand_written_labels(archive_clock):
    machine = "2026-12-05/w_e_07de51575cb4"
    revised = "2026-12-03/h5"
    report = agreement_from_gold(
        {
            machine: {"keeps_the_guess": Answer(True, "Fixture answer")},
            revised: {"facts_true_that_day": Answer(False, "Fixture answer")},
        }
    )
    assert machine in report["keeps_the_guess"].odd_one_out
    assert revised in report["facts_true_that_day"].odd_one_out
    assert f"{revised}/before" not in report["facts_true_that_day"].odd_one_out


def test_scoreboard_compares_each_level_and_each_hand_written_day(
    example_day, tmp_path, capsys
):
    scored = score(example_day, StandIn())
    lower = score(example_day, StandIn(no={0: "keeps_the_guess"}))
    lines = []
    for index, set_name in enumerate(
        (
            "hand_written",
            "hand_written",
            "claude-fable-5-2:max",
            "claude-fable-5-2:high",
            "claude-opus-5-5",
            "claude-sonnet-5-5",
        )
    ):
        day = DAY + timedelta(days=min(index, 2))
        night = replace(lower if index == 5 else scored, day=day)
        variety = (
            Answer(False, "Two cards cover the same fictional club.")
            if index == 2
            else None
        )
        lines.extend(
            score_log_lines(
                set_name, night, brief_revision="sample", subject_variety=variety
            )
        )
    logs = tmp_path / "scoreboard.log"
    logs.write_text("\n".join(lines), encoding="utf-8")
    report_main([str(logs)], owner_ratings={})
    table = capsys.readouterr().out
    assert "| Dimension |" in table
    assert "2024-07-04 Hand-written | 2024-07-05 Hand-written |" in table
    assert table.splitlines()[2].count("2024-07-06 claude-") == 4
    assert "| keeps_the_guess |" in table and "14/15 (93.3%)" in table
    assert "| slider_in_range | 5/5 (100.0%)" in table

    report_main(["--dimensions", str(logs)], owner_ratings={})
    breakdown = capsys.readouterr().out
    assert breakdown.count("- slider_in_range · 100.0% · 5 cards") == 6
    assert "- keeps_the_guess · 93.3% · 15 cards" in breakdown
    assert (
        "- Subject variety · No · Two cards cover the same fictional club." in breakdown
    )


@pytest.mark.parametrize(("abstentions", "percent"), [(3, 100), (4, None)])
def test_v3_prints_judged_coverage_and_suppresses_small_samples(
    example_day, abstentions, percent
):
    question = "facts_true_that_day"
    judge = StandIn(abstain=dict.fromkeys(range(abstentions), question))
    result = score(example_day, judge, calibration={question: TRUSTED})
    assert result.cards[0].answers[question] == Answer(None, "Evidence is missing.")
    assert result.cards[0].judge_error is None
    assert result.cards[0].passes(result.counted_questions) is None
    assert result.percent is None
    answered = 15 - abstentions
    reading = {"yes": answered, "answered": answered, "total": 15, "percent": percent}
    assert result.pass_rates[question] == reading
    logs = score_log_lines("teacher", result, brief_revision="fixture-v3")
    (report,) = read_set_reports(logs)
    assert report.pass_rates[question] == reading
    coverage = f"{answered}/15 judged ({answered / 15:.1%})"
    line = next(
        row
        for row in render_score(result, owner_ratings={}).splitlines()
        if row.startswith("Is the card free of factual claims")
    )
    assert coverage in line
    assert ("No rate" in line) == (percent is None)


def test_v3_suitability_is_reported_even_when_calibrated(example_day):
    question = "suitable_subject"
    result = score(
        example_day, StandIn(no={0: question}), calibration={question: TRUSTED}
    )
    assert result.counted_questions == ()
    assert result.percent == 100
    assert result.pass_rates[question]["yes"] == 14
    line = next(
        row
        for row in render_score(result, owner_ratings={}).splitlines()
        if row.startswith("Is this a subject for a fun game")
    )
    assert line.endswith("(reported only)")


@pytest.mark.parametrize(
    ("outcome", "siblings", "title", "passes"),
    [
        ("15+", ["15+", "20+", "25+"], "How many points are scored?", False),
        ("10-14", ["5-9", "10-14", "15+"], "How many points are scored?", False),
        ("3rd", ["1st", "2nd", "3rd"], "Where does the runner finish?", False),
        ("Yes", ["Yes", "No"], "Will the runner finish second?", False),
        (
            "At least 15",
            ["At least 15", "Fewer than 15"],
            "How many points are scored?",
            True,
        ),
        ("Yes", ["Yes", "No"], "Will the runner finish the race?", True),
    ],
)
def test_v3_fixed_rung_check_reads_market_siblings(
    example_day, outcome, siblings, title, passes
):
    entry, markets = example_day
    entry["step_cards"]["easy"][0]["source"]["outcome_name"] = outcome
    base = markets[1]["outcomes"][0]
    markets[1]["name"] = title
    markets[1]["outcomes"] = [
        {**base, "id": 10 + index, "name": name} for index, name in enumerate(siblings)
    ]
    result = score(example_day, StandIn())
    assert result.cards[0].fixed_checks["not_a_ladder_rung"] is passes
