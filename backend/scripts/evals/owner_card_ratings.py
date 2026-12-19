"""Offline taste scores and judge agreement from the owner's blind ratings."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.utils.guess_card_quality import Answer, PassRate, QuestionAgreement, _rate
from app.utils.guess_card_quality_reports import STATEMENT_DIGEST, statement_hash
from app.utils.owner_card_ratings import OWNER_CARD_RATINGS_PATH, OWNER_POSITIVE_VERDICTS

TASTE_REASONS = {
    "familiar_subject": "subject",
    "worth_guessing": "boring",
    "can_be_reasoned": "hard",
    "clear_on_one_read": "confusing",
}
MIN_OWNER_RATINGS = 10


@dataclass(frozen=True)
class OwnerRating:
    verdict: str
    topic: str
    reasons: frozenset[str]


@dataclass(frozen=True)
class OwnerGood:
    overall: PassRate
    by_topic: Mapping[str, PassRate]


@dataclass(frozen=True)
class OwnerQuestionAgreement(QuestionAgreement):
    owner_no: int
    agreed_no: int
    owner_yes: int
    agreed_yes: int


def owner_holdout_hashes(joined: Collection[str]) -> set[str]:
    return {digest for digest in joined if digest[0] in "abcdef"}


def load_owner_ratings(path: Path = OWNER_CARD_RATINGS_PATH) -> dict[str, OwnerRating]:
    source = json.loads(path.read_text(encoding="utf-8"))
    if source["version"] != "owner-card-ratings/v1":
        raise ValueError("Unknown owner ratings version")
    return ratings_by_hash(source["rows"])


def ratings_by_hash(rows: Iterable[Mapping[str, Any]]) -> dict[str, OwnerRating]:
    ratings: dict[str, OwnerRating] = {}
    for row in rows:
        digest, verdict, topic = row["h"], row["v"], row["topic"]
        if not STATEMENT_DIGEST.fullmatch(digest) or verdict not in (
            "great",
            "good",
            "meh",
            "bad",
        ):
            raise ValueError("Invalid owner rating")
        reasons = frozenset(row["why"])
        previous = ratings.get(digest)
        if previous is not None:
            if (previous.verdict, previous.topic) != (verdict, topic):
                raise ValueError("The owner's ratings for one statement disagree")
            reasons |= previous.reasons
        ratings[digest] = OwnerRating(verdict, topic, reasons)
    return ratings


def join_owner_cards(
    ratings: Mapping[str, OwnerRating], cards: Iterable[tuple[str, str]]
) -> dict[str, list[str]]:
    """Return archived card IDs by exact statement hash, without copying text."""
    matches: dict[str, set[str]] = defaultdict(set)
    for card_id, statement in cards:
        digest = statement_hash(statement)
        if digest in ratings:
            matches[digest].add(card_id)
    return {digest: sorted(matches[digest]) for digest in sorted(matches)}


def owner_good(
    hashes: Iterable[str], ratings: Mapping[str, OwnerRating]
) -> OwnerGood | None:
    matched = [ratings[digest] for digest in hashes if digest in ratings]
    if len(matched) < MIN_OWNER_RATINGS:
        return None
    topics: dict[str, list[bool]] = defaultdict(list)
    for rating in matched:
        topics[rating.topic].append(rating.verdict in OWNER_POSITIVE_VERDICTS)
    return OwnerGood(
        overall=_rate(rating.verdict in OWNER_POSITIVE_VERDICTS for rating in matched),
        by_topic={topic: _rate(topics[topic]) for topic in sorted(topics)},
    )


def owner_great(
    hashes: Iterable[str], ratings: Mapping[str, OwnerRating]
) -> OwnerGood | None:
    matched = [ratings[digest] for digest in hashes if digest in ratings]
    if len(matched) < MIN_OWNER_RATINGS:
        return None
    topics: dict[str, list[bool]] = defaultdict(list)
    for rating in matched:
        topics[rating.topic].append(rating.verdict == "great")
    return OwnerGood(
        overall=_rate(rating.verdict == "great" for rating in matched),
        by_topic={topic: _rate(topics[topic]) for topic in sorted(topics)},
    )


def ratings_have_great(ratings: Mapping[str, OwnerRating]) -> bool:
    return any(rating.verdict == "great" for rating in ratings.values())


def owner_rate_text(rate: PassRate) -> str:
    return f'{rate["percent"]:.1f}% ({rate["yes"]}/{rate["answered"]} rated good)'


def owner_great_rate_text(rate: PassRate) -> str:
    return f'{rate["percent"]:.1f}% ({rate["yes"]}/{rate["answered"]} rated great)'


def agreement_with_owner(
    judged: Mapping[str, Mapping[str, Answer] | None],
    *,
    ratings: Mapping[str, OwnerRating],
    joined: Collection[str],
) -> dict[str, OwnerQuestionAgreement]:
    """Compare only explicit owner labels on joined cards with judge answers."""
    pairs = [
        (ratings[digest], answers)
        for digest in set(joined) & ratings.keys()
        if (answers := judged.get(digest)) is not None
    ]
    report = {}
    for key, reason in TASTE_REASONS.items():
        compared = [
            (rating.verdict in OWNER_POSITIVE_VERDICTS, answers[key].yes)
            for rating, answers in pairs
            if key in answers
            and answers[key].yes is not None
            and (rating.verdict in OWNER_POSITIVE_VERDICTS or reason in rating.reasons)
        ]
        owner_yes = [actual for expected, actual in compared if expected]
        owner_no = [actual for expected, actual in compared if not expected]
        agreed_yes = owner_yes.count(True)
        agreed_no = owner_no.count(False)
        report[key] = OwnerQuestionAgreement(
            consensus_cards=len(compared),
            judge_matches=agreed_no + agreed_yes,
            owner_no=len(owner_no),
            agreed_no=agreed_no,
            owner_yes=len(owner_yes),
            agreed_yes=agreed_yes,
        )
    return report


def agreement_fraction(matched: int, compared: int) -> str:
    return (
        f"{matched}/{compared} ({100 * matched / compared:.1f}%)"
        if compared
        else "0/0 (no comparison)"
    )


def render_owner_agreement(report: Mapping[str, OwnerQuestionAgreement]) -> str:
    lines = [
        "| Question | Cards compared | Judge also fails | Judge also passes | Trusted |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for key, reading in report.items():
        no = agreement_fraction(reading.agreed_no, reading.owner_no)
        yes = agreement_fraction(reading.agreed_yes, reading.owner_yes)
        trusted = "Yes" if reading.trusted else "No"
        lines.append(
            f"| {key} | {reading.consensus_cards} | {no} | {yes} | {trusted} |"
        )
    return "\n".join(lines)
