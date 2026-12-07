"""Saved before-and-after verdicts over the same invented archive."""

import json

import pytest

from scripts.evals import guess_card_judge_comparison, guess_card_quality
from scripts.evals.guess_card_judge_comparison import read_judge_run, render_comparison
from scripts.evals.owner_card_ratings import OwnerRating


def test_comparison_keeps_tune_cards_and_abstentions_out(tmp_path, monkeypatch):
    good, bad, tune = "a" * 16, "f" * 16, "1" * 16
    question = "familiar_subject"
    labels = {
        "split": {"cards": {"checker-keep": "held_out", "checker-tune": "tune"}},
        "checker_review": {
            "labels": {
                "checker-keep": {question: True},
                "checker-tune": {question: False},
            }
        },
        "owner_ratings": {"joined": {key: ["fake"] for key in (good, bad, tune)}},
    }
    ratings = {
        good: OwnerRating("good", "Sports", frozenset()),
        bad: OwnerRating("bad", "Sports", frozenset({"subject"})),
        tune: OwnerRating("good", "Sports", frozenset()),
    }
    monkeypatch.setattr(guess_card_quality, "load_owner_ratings", lambda: ratings)
    monkeypatch.setattr(guess_card_quality, "load_gold", lambda: labels)
    monkeypatch.setattr(guess_card_judge_comparison, "load_gold", lambda: labels)

    def saved(version, good_vote, bad_vote, checker_vote):
        def vote(yes):
            return {question: {"yes": yes, "reason": "Fixture verdict"}}

        data = {
            "rubric_version": f"guess-card-quality/{version}",
            "owner": {good: vote(good_vote), bad: vote(bad_vote), tune: vote(True)},
            "checker": {
                "checker-keep": vote(checker_vote),
                "checker-tune": vote(False),
            },
        }
        path = tmp_path / f"{version}.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        return read_judge_run(path, version=data["rubric_version"])

    before = saved("v2", False, True, False)
    after = saved("v3", True, None, True)
    report = render_comparison(before, after)
    assert (
        "| familiar_subject | 0/1 (0.0%) | 0/0 (no comparison) | 0/1 (0.0%) | 1/1 (100.0%) |"
        in report
    )
    assert "| familiar_subject | 0/1 (0.0%) | 1/1 (100.0%) |" in report
    assert "| subject_has_a_cue | 0/0 (no comparison) | 0/0 (no comparison) |" in report


def test_comparison_flags_a_file_from_the_wrong_rubric(tmp_path):
    path = tmp_path / "v3.json"
    path.write_text(
        json.dumps({"rubric_version": "guess-card-quality/v3"}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="Expected the saved"):
        read_judge_run(path, version="guess-card-quality/v2")
