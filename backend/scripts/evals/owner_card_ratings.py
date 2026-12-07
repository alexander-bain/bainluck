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

OWNER_RATINGS_FILE = Path(__file__).with_name("guess_cards") / "owner_card_ratings.json"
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


def load_owner_ratings(path: Path = OWNER_RATINGS_FILE) -> dict[str, OwnerRating]:
    source = json.loads(path.read_text(encoding="utf-8"))
    if source["version"] != "owner-card-ratings/v1":
        raise ValueError("Unknown owner ratings version")
    return ratings_by_hash(source["rows"])


def ratings_by_hash(rows: Iterable[Mapping[str, Any]]) -> dict[str, OwnerRating]:
    ratings: dict[str, OwnerRating] = {}
    for row in rows:
        digest, verdict, topic = row["h"], row["v"], row["topic"]
        if not STATEMENT_DIGEST.fullmatch(digest) or verdict not in (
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
        topics[rating.topic].append(rating.verdict == "good")
    return OwnerGood(
        overall=_rate(rating.verdict == "good" for rating in matched),
        by_topic={topic: _rate(topics[topic]) for topic in sorted(topics)},
    )


def owner_rate_text(rate: PassRate) -> str:
    return f'{rate["percent"]:.1f}% ({rate["yes"]}/{rate["answered"]} rated good)'


def agreement_with_owner(
    judged: Mapping[str, Mapping[str, Answer] | None],
    *,
    ratings: Mapping[str, OwnerRating],
    joined: Collection[str],
) -> dict[str, QuestionAgreement]:
    """Compare only explicit owner labels on joined cards with judge answers."""
    pairs = [
        (ratings[digest], answers)
        for digest in set(joined) & ratings.keys()
        if (answers := judged.get(digest)) is not None
    ]
    report = {}
    for key, reason in TASTE_REASONS.items():
        compared = [
            (rating.verdict == "good", answers[key].yes)
            for rating, answers in pairs
            if key in answers and (rating.verdict == "good" or reason in rating.reasons)
        ]
        report[key] = QuestionAgreement(
            consensus_cards=len(compared),
            judge_matches=sum(expected == answer for expected, answer in compared),
        )
    return report


def render_owner_agreement(report: Mapping[str, QuestionAgreement]) -> str:
    lines = [
        "| Question | Cards compared | Agreements with the judge | Trusted |",
        "| --- | ---: | ---: | --- |",
    ]
    for key, reading in report.items():
        count, matches = reading.consensus_cards, reading.judge_matches
        percent = f" ({100 * matches / count:.1f}%)" if count else ""
        trusted = "Yes" if reading.trusted else "No"
        lines.append(f"| {key} | {count} | {matches}{percent} | {trusted} |")
    return "\n".join(lines)
