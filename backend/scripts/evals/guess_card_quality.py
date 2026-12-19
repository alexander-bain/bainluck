"""Gold cards, reference bar and offline display for the shared card eval."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Collection, Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from statistics import fmean
from typing import Any, Literal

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
from app.utils.guess_card_quality_reports import pass_rate_text, scored_statement_hashes
from scripts.evals.owner_card_ratings import (
    OwnerQuestionAgreement,
    OwnerRating,
    agreement_fraction,
    agreement_with_owner,
    load_owner_ratings,
    owner_good,
    owner_great,
    owner_great_rate_text,
    owner_holdout_hashes,
    owner_rate_text,
    ratings_have_great,
)

__all__ = [
    "Answer",
    "CardScore",
    "InvalidJudgeResponse",
    "JudgeClient",
    "QuestionAgreement",
    "SetScore",
    "agreement_by_question",
    "agreement_from_gold",
    "gold_partition",
    "hand_written_bar",
    "judge_card",
    "load_gold",
    "load_hand_written_days",
    "owner_agreement_from_gold",
    "render_agreement",
    "render_score",
    "score_day",
]

ARTIFACTS = Path(__file__).with_name("guess_cards")
GoldLabel = bool | Literal["Cannot tell"]
GoldLabels = Mapping[str, Mapping[str, GoldLabel]]


@dataclass(frozen=True)
class LabelAgreement:
    compared: int
    agreed: int
    cannot_tell: int = 0
    missing_judge: int = 0


@dataclass(frozen=True)
class GoldQuestionAgreement:
    fable_checker: LabelAgreement
    judge_fable: LabelAgreement
    judge_checker: LabelAgreement
    held_out_consensus: QuestionAgreement
    held_out_missing_judge: int
    odd_one_out: tuple[str, ...]


def gold_partition(card_id: str) -> Literal["tune", "held_out"]:
    """Assign the stable day/card ID to one partition, including all its revisions."""
    return "tune" if hashlib.sha256(card_id.encode()).digest()[0] < 64 else "held_out"


def render_score(
    score: SetScore, *, owner_ratings: Mapping[str, OwnerRating] | None = None
) -> str:
    """Show the set number and the results that tell the writer what to improve."""
    rubric = load_judge_rubric()
    labels = {"writer_door": "Nightly writer checks"}
    labels.update(
        (row["id"], row["question"])
        for row in (*rubric.fixed_checks.values(), *rubric.questions.values())
    )
    percent = f"{score.percent:.1f}%" if score.percent is not None else "incomplete"
    lines = []
    ratings = load_owner_ratings() if owner_ratings is None else owner_ratings
    hashes = scored_statement_hashes(score)
    owner = owner_good(hashes, ratings)
    if owner:
        lines.append(f"owner good {owner_rate_text(owner.overall)}")
        lines.extend(
            f"  {topic}  {owner_rate_text(rate)}"
            for topic, rate in owner.by_topic.items()
        )
        if ratings_have_great(ratings):
            great = owner_great(hashes, ratings)
            if great:
                lines.append(f"owner great {owner_great_rate_text(great.overall)}")
                lines.extend(
                    f"  {topic}  {owner_great_rate_text(rate)}"
                    for topic, rate in great.by_topic.items()
                )
    lines.append(f"Set score {percent}")
    refusals = Counter(
        card.fixed_failure for card in score.cards if card.fixed_failure is not None
    )
    for key, counts in score.pass_rates.items():
        reading = pass_rate_text(counts)
        if key in rubric.reported_only:
            reading += " (reported only)"
        elif key in rubric.questions and key not in score.counted_questions:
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
    split = manifest["split"]["cards"]
    if any(gold_partition(card_id) != part for card_id, part in split.items()):
        raise ValueError("Gold split disagrees with the card IDs")
    if manifest["checker_review"]["labels"].keys() - split.keys():
        raise ValueError("A Checker card is absent from the gold split")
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
        days[day] = deepcopy(entry)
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


def _judge_agreement(
    labels: Mapping[str, GoldLabel], answers: Mapping[str, bool]
) -> LabelAgreement:
    definite = {
        card: label for card, label in labels.items() if isinstance(label, bool)
    }
    shared = definite.keys() & answers.keys()
    return LabelAgreement(
        compared=len(shared),
        agreed=sum(definite[card] == answers[card] for card in shared),
        cannot_tell=len(labels) - len(definite),
        missing_judge=len(definite) - len(shared),
    )


def agreement_by_question(
    fable: GoldLabels,
    checker: GoldLabels,
    judged: Mapping[str, Mapping[str, Answer] | None],
    *,
    held_out: Collection[str],
) -> dict[str, GoldQuestionAgreement]:
    """Compare both readers and count judge trust on held-out yes/no consensus."""
    report = {}
    for key in load_judge_rubric().questions:
        left = {card: labels[key] for card, labels in fable.items() if key in labels}
        right = {card: labels[key] for card, labels in checker.items() if key in labels}
        answers = {
            card: verdicts[key].yes
            for card, verdicts in judged.items()
            if verdicts is not None
            and key in verdicts
            and verdicts[key].yes is not None
        }
        shared = left.keys() & right.keys()
        consensus = {
            card
            for card in shared
            if isinstance(left[card], bool) and left[card] == right[card]
        }
        eligible = consensus.intersection(held_out)
        report[key] = GoldQuestionAgreement(
            fable_checker=LabelAgreement(
                compared=len(shared),
                agreed=sum(left[card] == right[card] for card in shared),
                cannot_tell=sum(
                    "Cannot tell" in (left[card], right[card]) for card in shared
                ),
            ),
            judge_fable=_judge_agreement(left, answers),
            judge_checker=_judge_agreement(right, answers),
            held_out_consensus=QuestionAgreement(
                consensus_cards=len(eligible),
                judge_matches=sum(answers.get(card) is left[card] for card in eligible),
            ),
            held_out_missing_judge=len(eligible - answers.keys()),
            odd_one_out=tuple(
                sorted(
                    card
                    for card in consensus & answers.keys()
                    if answers[card] != left[card]
                )
            ),
        )
    return report


def agreement_from_gold(
    judged: Mapping[str, Mapping[str, Answer] | None],
) -> dict[str, GoldQuestionAgreement]:
    """Join archived labels to results keyed by day/card ID or day/card ID/before."""
    gold = load_gold()
    split = gold["split"]["cards"]
    fable = {
        f"{card['day']}/{card['id']}": card["expected"]
        for group in ("writer_review", "retired_writer_review")
        for card in gold[group]["cases"]
    }
    held_out = {card for card, part in split.items() if part == "held_out"}
    for revision in gold["hand_written_edits"]["pairs"]:
        before, after = revision["before"], revision["after"]
        card = f"{revision['day']}/{before['card']['id']}"
        fable[f"{card}/before"] = before["expected"]
        if card in held_out:
            held_out.add(f"{card}/before")
        if after is not None:
            fable[card] = after["expected"]
    return agreement_by_question(
        fable, gold["checker_review"]["labels"], judged, held_out=held_out
    )


def owner_agreement_from_gold(
    judged: Mapping[str, Mapping[str, Answer] | None],
) -> dict[str, OwnerQuestionAgreement]:
    """Compare supplied judge answers on the owner's held-out statement hashes."""
    return agreement_with_owner(
        judged,
        ratings=load_owner_ratings(),
        joined=owner_holdout_hashes(load_gold()["owner_ratings"]["joined"].keys()),
    )


def _label_reading(reading: LabelAgreement) -> str:
    parts = [agreement_fraction(reading.agreed, reading.compared)]
    if reading.cannot_tell:
        parts.append(f"{reading.cannot_tell} Cannot tell")
    if reading.missing_judge:
        parts.append(f"{reading.missing_judge} missing judge")
    return ", ".join(parts)


def render_agreement(report: Mapping[str, GoldQuestionAgreement]) -> str:
    lines = [
        "| Question | Fable and Checker | Judge and Fable | Judge and Checker | Judge and both on held-out consensus |",
        "| --- | --- | --- | --- | --- |",
    ]
    untrusted = []
    odd = []
    for key, row in report.items():
        consensus = row.held_out_consensus
        lines.append(
            "| "
            + " | ".join(
                (
                    key,
                    _label_reading(row.fable_checker),
                    _label_reading(row.judge_fable),
                    _label_reading(row.judge_checker),
                    _label_reading(
                        LabelAgreement(
                            consensus.consensus_cards,
                            consensus.judge_matches,
                            missing_judge=row.held_out_missing_judge,
                        )
                    ),
                )
            )
            + " |"
        )
        if not consensus.trusted:
            untrusted.append(key)
        if row.odd_one_out:
            odd.append(f"- {key} · {', '.join(row.odd_one_out)}")
    lines.extend(("", "Questions still untrusted", "", ", ".join(untrusted) or "None"))
    lines.extend(
        (
            "",
            "Cards where the judge disagrees with both readers",
            "",
            *(odd or ["None"]),
        )
    )
    return "\n".join(lines)
