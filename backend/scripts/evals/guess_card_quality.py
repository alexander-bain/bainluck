"""Gold cards, reference bar and offline display for the shared card eval."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from datetime import date
from pathlib import Path
from statistics import fmean
from typing import Any

from app.utils.guess_daily import load_daily_schedule
from app.utils.guess_card_quality import (
    Answer,
    CardScore,
    InvalidJudgeResponse,
    JudgeClient,
    QuestionAgreement,
    SetScore,
    judge_card,
    load_judge_rubric,
    score_day,
)

__all__ = [
    "Answer",
    "CardScore",
    "InvalidJudgeResponse",
    "JudgeClient",
    "QuestionAgreement",
    "SetScore",
    "agreement_by_question",
    "hand_written_bar",
    "judge_card",
    "load_gold",
    "load_hand_written_days",
    "render_score",
    "score_day",
]

ARTIFACTS = Path(__file__).with_name("guess_cards")


def render_score(score: SetScore) -> str:
    """Show the set number and the results that tell the writer what to improve."""
    rubric = load_judge_rubric()
    labels = {"writer_door": "Nightly writer checks"}
    labels.update(
        (row["id"], row["question"])
        for row in (*rubric.fixed_checks.values(), *rubric.questions.values())
    )
    percent = f"{score.percent:.1f}%" if score.percent is not None else "incomplete"
    lines = [f"Set score {percent}"]
    refusals = Counter(
        card.fixed_failure for card in score.cards if card.fixed_failure is not None
    )
    for key, counts in score.pass_rates.items():
        rate = counts["percent"]
        reading = (
            f'{counts["yes"]}/{counts["answered"]} ({rate:.1f}%)'
            if rate is not None
            else "No answers"
        )
        if key in rubric.questions and key not in score.counted_questions:
            reading += " (calibration only)"
        if key == "writer_door" and refusals:
            reading += " · Refused " + ", ".join(
                f"{count} {reason}" for reason, count in sorted(refusals.items())
            )
        lines.append(f"{labels[key]}  {reading}")
    return "\n".join(lines)


def load_gold() -> dict[str, Any]:
    """Load the past reference days and released writer reviews."""
    manifest = json.loads((ARTIFACTS / "gold.json").read_text(encoding="utf-8"))
    cutoff = date.fromisoformat(manifest["archive_before_pt"])
    groups = (
        manifest["hand_written"]["days"],
        manifest["hand_written_edits"]["pairs"],
        manifest["writer_review"]["cases"],
        manifest["owner_ratings"]["cases"],
    )
    for group in groups:
        for entry in group:
            if date.fromisoformat(entry["day"]) >= cutoff:
                raise ValueError(f"{entry['day']} is outside the gold archive")
    retired = manifest["retired_writer_review"]
    retired_day = date.fromisoformat(retired["day"])
    if retired["status"] != "retired" or retired_day > cutoff:
        raise ValueError("The retired writer batch is outside the gold archive")
    if any(entry["day"] != retired["day"] for entry in retired["cases"]):
        raise ValueError("A card in the retired batch has the wrong day")
    return manifest


def load_hand_written_days(
    *, schedule_path: Path | None = None
) -> dict[date, dict[str, Any]]:
    """Read the past reference sets and verify their card text against the manifest."""
    references = load_gold()["hand_written"]
    backend = Path(__file__).resolve().parents[2]
    path = (
        schedule_path
        if schedule_path is not None
        else backend.parent / references["source"]
    )
    schedule = load_daily_schedule(path)["days"]
    days = {}
    for ref in references["days"]:
        day = date.fromisoformat(ref["day"])
        entry = schedule[day.isoformat()]
        cards = json.dumps(entry["step_cards"], sort_keys=True, separators=(",", ":"))
        if hashlib.sha256(cards.encode("utf-8")).hexdigest() != ref["sha256"]:
            raise ValueError(
                f"Hand-written cards changed for {day}; use the pinned schedule"
            )
        days[day] = entry
    return days


def hand_written_bar(scores: Iterable[SetScore]) -> float | None:
    """Average the reference days scored with the same rubric and counted questions."""
    reference_days = load_gold()["hand_written"]["days"]
    by_day = {score.day: score for score in scores}
    rubric_version = load_judge_rubric().version
    bar_values = []
    counted = None
    for ref in reference_days:
        score = by_day.get(date.fromisoformat(ref["day"]))
        if (
            score is None
            or score.percent is None
            or score.rubric_version != rubric_version
        ):
            return None
        if counted is not None and score.counted_questions != counted:
            return None
        counted = score.counted_questions
        bar_values.append(score.percent)
    return fmean(bar_values) if bar_values else None


def agreement_by_question(
    held_out_labels: Mapping[str, Mapping[str, bool]],
    judged: Mapping[str, Mapping[str, Answer] | None],
) -> dict[str, QuestionAgreement]:
    """Compare only the questions that a reviewer labeled on held-out cards."""
    report = {}
    for key in load_judge_rubric().questions:
        pairs = []
        for example_id, expected in held_out_labels.items():
            if key in expected:
                answers = judged.get(example_id)
                actual = (
                    answers[key].yes if answers is not None and key in answers else None
                )
                pairs.append((expected[key], actual))
        report[key] = QuestionAgreement(
            gold_yes=sum(expected for expected, _ in pairs),
            agreed_yes=sum(expected and actual is True for expected, actual in pairs),
            gold_no=sum(not expected for expected, _ in pairs),
            agreed_no=sum(
                not expected and actual is False for expected, actual in pairs
            ),
            missed_faults=sum(
                not expected and actual is True for expected, actual in pairs
            ),
            incorrect_flags=sum(
                expected and actual is False for expected, actual in pairs
            ),
            missing=sum(actual is None for _, actual in pairs),
        )
    return report
