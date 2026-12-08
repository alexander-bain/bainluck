"""Call 230 calibration with invented cards and a stand-in judge."""

import json
from datetime import date
from types import SimpleNamespace

import pytest

from app.utils.guess_card_quality import (
    Answer,
    InvalidJudgeResponse,
    load_judge_rubric,
    parse_fan_count_answer,
    uses_fan_count,
)
from scripts.evals import guess_daily_eval_runner as runner

LINES = {
    "familiar_subject": 66,
    "can_be_reasoned": 60,
    "worth_guessing": 55,
    "clear_on_one_read": 58,
    "subject_has_a_cue": 41,
    "number_has_a_stake": 46,
}


def test_v4_count_schema_covers_six_questions_and_checks_bounds():
    rubric = load_judge_rubric()
    counted = {
        key for key, question in rubric.questions.items() if uses_fan_count(question)
    }
    assert counted == LINES.keys()
    assert all(
        rubric.questions[key]["question"].startswith("Of 100 casual fans, how many")
        for key in counted
    )
    assert rubric.allow_not_judged
    for count in (0, 100):
        assert parse_fan_count_answer(
            {"fan_count": count, "reason": " A reason. "}
        ) == Answer(None, "A reason.", count)


@pytest.mark.parametrize("bad", [-1, 101, True, 50.0, "50", None])
def test_fan_count_rejects_non_integers_and_out_of_range_values(bad):
    with pytest.raises(InvalidJudgeResponse):
        parse_fan_count_answer({"fan_count": bad, "reason": "Fixture."})


def test_taste_line_requires_both_labels_and_counts_missing_good_scores():
    assert runner._fit_taste_line([(True, 55), (False, None)]) is None
    assert runner._fit_taste_line([(False, 55)]) is None
    assert runner._fit_taste_line([(True, None), (False, 55)]) is None
    assert runner._fit_taste_line([(True, 0), (False, 1)]) == 0


def test_agreement_fits_tuning_only_and_reports_held_out_cards(tmp_path, monkeypatch):
    monkeypatch.setattr(
        runner, "_load_archived_card_indexes", lambda *args, **kwargs: ({}, {})
    )
    rows, scores = [], {}

    def add(part, verdict, sample_scores, reasons=()):
        number = len(rows)
        statement = f"Fictional club {number} wins the cup"
        scores[statement] = sample_scores
        rows.append(
            {
                "h": f"{part}{number:015x}",
                "v": verdict,
                "why": list(reasons),
                "card": {"kind": "side", "prompt": statement},
            }
        )

    # A line above 70 loses the nine Good scores the owner wants to keep.
    for value in [20] + [70] * 9:
        add("0", "good", dict.fromkeys(LINES, value))
    add(
        "0",
        "bad",
        {key: line - 1 for key, line in LINES.items()},
        ("subject", "hard", "boring", "confusing"),
    )
    add("a", "good", LINES | {"subject_has_a_cue": 0, "number_has_a_stake": 0})
    add("b", "good", LINES | {"familiar_subject": 65})
    add("c", "meh", LINES | {"subject_has_a_cue": 40}, ("subject",))
    add("d", "bad", LINES | {"clear_on_one_read": 57}, ("obvious",))
    add("e", "bad", LINES | {"worth_guessing": 54}, ("boring",))

    ratings = tmp_path / "synthetic_ratings.json"
    ratings.write_text(json.dumps({"rows": rows}), encoding="utf-8")
    gold = {
        "writer_review": {
            "cases": [
                {
                    "id": "test-rule",
                    "day": "2025-06-10",
                    "card": {"kind": "side", "prompt": "An invented checker card"},
                    "expected": {"keeps_the_guess": False, "facts_true_that_day": True},
                }
            ]
        }
    }
    calls = []

    def judge(**kwargs):
        payload = json.loads(kwargs["messages"][-1]["content"])
        if payload["card"]["prompt"] in scores:
            assert payload["markets"] == []
            assert set(payload["questions"]) == LINES.keys()
            answers = {
                key: {"fan_count": value, "reason": "Invented judgment."}
                for key, value in scores[payload["card"]["prompt"]].items()
            }
        else:
            answers = {
                "keeps_the_guess": {"yes": False, "reason": "Fixture gives a hint."},
                "facts_true_that_day": {
                    "yes": None,
                    "reason": "Fixture has no evidence.",
                },
            }
        calls.append(payload)
        return SimpleNamespace(
            stop_reason="end_turn",
            content=[SimpleNamespace(type="text", text=json.dumps(answers))],
            usage=SimpleNamespace(input_tokens=300, output_tokens=80),
        )

    client = SimpleNamespace(messages=SimpleNamespace(create=judge))
    run = dict(
        client=client, call_day=date(2025, 6, 15), ratings_path=ratings, gold=gold
    )
    rc, report, output = runner.run_agreement_mode(**run)
    assert rc == 0
    assert report["owner_thresholds"] == LINES
    assert report["owner_tuning"]["familiar_subject"]["agreed_pass"] == 9
    held = report["owner_held_out"]
    assert (
        held["familiar_subject"]["agreed_fail"],
        held["familiar_subject"]["gold_fail"],
    ) == (0, 1)
    assert (
        held["worth_guessing"]["agreed_fail"],
        held["worth_guessing"]["gold_fail"],
    ) == (1, 1)
    assert held["can_be_reasoned"]["gold_fail"] == 0
    assert held["subject_has_a_cue"]["agreed_fail"] == 1
    assert held["number_has_a_stake"]["agreed_fail"] == 0
    assert held["number_has_a_stake"]["gold_fail"] == 1
    whole = report["owner_whole_card"]
    assert (whole["agreed_fail"], whole["gold_fail"]) == (2, 3)
    assert (whole["agreed_pass"], whole["gold_pass"]) == (1, 2)
    assert report["checker"]["keeps_the_guess"]["agreed_fail"] == 1
    assert report["checker"]["facts_true_that_day"]["not_judged"] == 1
    assert report["calls"] == len(rows) + 1 == len(calls)
    assert report["input_tokens"] == len(calls) * 300
    assert report["output_tokens"] == len(calls) * 80
    assert "owner[subject_has_a_cue] line=41 reason=subject" in output
    assert "owner[number_has_a_stake] line=46 reason=boring" in output
    assert "owner[whole_card] held_out: marks_caught=2/3 good_kept=1/2" in output
    assert "checker[facts_true_that_day]: suppressed judged=0/1" in output
    assert "$" not in output and "%" not in output
    assert "pass_specificity" not in json.dumps(report)

    calls.clear()
    rc, limited, output = runner.run_agreement_mode(**run, max_tokens=1)
    assert rc == 1 and limited["stopped"] == "token_cap"
    assert not calls
    assert "stopped=token_cap" in output
