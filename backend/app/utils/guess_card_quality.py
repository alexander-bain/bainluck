"""Shared Oddly Fun card scoring. All model access comes from the caller."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Protocol, TypedDict

from app.utils.guess_daily import resolve_card_from_markets
from app.utils.guess_rodeo_rules import is_dealable, statement_faults

GUESS_DATA = Path(__file__).resolve().parents[2] / "data" / "guess"
CARD_FIELDS = (
    "kind",
    "prompt",
    "short",
    "context",
    "sub",
    "source",
    "market_id",
    "options",
    "roastHigh",
    "roastLow",
)
MARKET_FIELDS = (
    "name",
    "description",
    "rules",
    "commence_time",
    "resolution_date",
    "end_date",
    "close_time",
)
STATEMENT_KINDS = {"side", "four", "chance"}


class JudgeClient(Protocol):
    def judge(self, prompt: str, payload: Mapping[str, Any]) -> object:
        """Return the decoded JSON answers for one card."""


class InvalidJudgeResponse(ValueError):
    """The judge did not provide a well-formed answer to each question."""


@dataclass(frozen=True)
class Answer:
    yes: bool
    reason: str


@dataclass(frozen=True)
class JudgeRubric:
    version: str
    questions: Mapping[str, Mapping[str, str]]
    fixed_checks: Mapping[str, Mapping[str, str]]
    prompt: str


@dataclass(frozen=True)
class QuestionAgreement:
    gold_yes: int
    agreed_yes: int
    gold_no: int
    agreed_no: int
    missed_faults: int = 0
    incorrect_flags: int = 0
    missing: int = 0

    @property
    def agreement(self) -> float | None:
        total = self.gold_yes + self.gold_no
        return (self.agreed_yes + self.agreed_no) / total if total else None

    @property
    def trusted(self) -> bool:
        return (
            self.gold_yes >= 10
            and self.gold_no >= 10
            and 10 * self.agreed_yes >= 9 * self.gold_yes
            and 10 * self.agreed_no >= 9 * self.gold_no
        )


@dataclass(frozen=True)
class CardScore:
    card_id: str
    step: str
    fixed_failure: str | None
    fixed_checks: Mapping[str, bool | None]
    answers: Mapping[str, Answer] | None
    judge_error: str | None = None
    missing_markets: tuple[int, ...] = ()
    card: Mapping[str, Any] | None = None

    def passes(self, counted_questions: tuple[str, ...]) -> bool | None:
        if self.missing_markets:
            return None
        if False in self.fixed_checks.values():
            return False
        if not self.fixed_checks or None in self.fixed_checks.values():
            return None
        if not counted_questions:
            return True
        if self.answers is None:
            return None
        return all(self.answers[key].yes for key in counted_questions)


class PassRate(TypedDict):
    yes: int
    answered: int
    percent: float | None


@dataclass(frozen=True)
class SetScore:
    day: date
    rubric_version: str
    counted_questions: tuple[str, ...]
    cards: tuple[CardScore, ...]
    percent: float | None
    pass_rates: Mapping[str, PassRate]


def load_judge_rubric() -> JudgeRubric:
    """Load the two shared files once for a set, or once for a whole night."""
    rubric = json.loads(
        (GUESS_DATA / "card_quality_rubric.json").read_text(encoding="utf-8")
    )
    return JudgeRubric(
        version=rubric["version"],
        questions={question["id"]: question for question in rubric["questions"]},
        fixed_checks={check["id"]: check for check in rubric["fixed_checks"]},
        prompt=(GUESS_DATA / "card_quality_judge_prompt.txt").read_text(
            encoding="utf-8"
        ),
    )


def _fields(data: Mapping[str, Any], names: Iterable[str]) -> dict[str, Any]:
    return {name: data[name] for name in names if name in data}


def _market_evidence(detail: Mapping[str, Any]) -> dict[str, Any]:
    return {
        **_fields(detail, MARKET_FIELDS),
        "outcomes": [
            _fields(outcome, ("name", "rendered_percent", "last_updated"))
            for outcome in detail.get("outcomes") or ()
            if isinstance(outcome, Mapping)
        ],
    }


def _parse_answers(raw: object, questions: Mapping[str, Any]) -> dict[str, Answer]:
    if not isinstance(raw, Mapping) or raw.keys() != questions.keys():
        raise InvalidJudgeResponse("Expected an answer to every rubric question")
    answers = {}
    for key in questions:
        row = raw[key]
        if not isinstance(row, Mapping) or set(row) != {"yes", "reason"}:
            raise InvalidJudgeResponse("Expected yes and reason")
        if (
            not isinstance(row["yes"], bool)
            or not isinstance(row["reason"], str)
            or not row["reason"].strip()
        ):
            raise InvalidJudgeResponse("Expected a boolean and a reason")
        answers[key] = Answer(row["yes"], row["reason"].strip())
    return answers


def judge_card(
    client: JudgeClient,
    example: Mapping[str, Any],
    *,
    rubric: JudgeRubric | None = None,
) -> dict[str, Answer]:
    """Judge one example, including a gold case with caller-supplied dated evidence."""
    rubric = rubric or load_judge_rubric()
    payload = _fields(
        example, ("day", "as_of", "step", "resolved_answer", "markets", "facts")
    )
    payload["card"] = _fields(example["card"], CARD_FIELDS)
    payload["questions"] = rubric.questions
    return _parse_answers(client.judge(rubric.prompt, payload), rubric.questions)


def _written_example(
    card: Mapping[str, Any],
    *,
    step: str,
    day_seed: str,
    reference_time: datetime,
    market_ids: Sequence[int],
    market_details: Mapping[int, Mapping[str, Any]],
    facts: Sequence[Mapping[str, str]],
) -> tuple[dict[str, Any], Mapping[str, Any] | None, tuple[int, ...]]:
    try:
        resolved = resolve_card_from_markets(
            card, market_details, reference_time, day_seed=day_seed
        )
    except (KeyError, TypeError, ValueError):
        resolved = None
    resolved_card = resolved[0] if resolved else None
    missing = tuple(
        market_id
        for market_id in market_ids
        if not isinstance(market_details.get(market_id), Mapping)
    )
    return (
        {
            "day": day_seed,
            "as_of": reference_time.isoformat(),
            "step": step,
            "card": card,
            "resolved_answer": (
                _fields(resolved_card, ("answer", "options")) if resolved_card else None
            ),
            "markets": {
                str(market_id): _market_evidence(market_details[market_id])
                for market_id in market_ids
                if market_id not in missing
            },
            "facts": facts,
        },
        resolved_card,
        missing,
    )


def judge_written_card(
    card: Mapping[str, Any],
    client: JudgeClient,
    *,
    step: str,
    day: date,
    reference_time: datetime,
    market_details: Mapping[int, Mapping[str, Any]],
    rubric: JudgeRubric,
    facts: Sequence[Mapping[str, str]] = (),
) -> dict[str, Answer]:
    """Judge a mechanically valid candidate before the writer fills the set."""
    from app.utils.guess_daily_writer import _referenced_market_ids

    if reference_time.utcoffset() is None:
        raise ValueError("The reference time needs a timezone")
    example, resolved, missing = _written_example(
        card,
        step=step,
        day_seed=day.isoformat(),
        reference_time=reference_time,
        market_ids=_referenced_market_ids(card),
        market_details=market_details,
        facts=facts,
    )
    if missing or resolved is None:
        raise ValueError("The judge needs current market evidence and an answer")
    return judge_card(client, example, rubric=rubric)


def _fixed_checks(
    card: Mapping[str, Any],
    resolved: Mapping[str, Any] | None,
    markets: Mapping[str, Mapping[str, Any]],
    unique_subject: bool,
) -> dict[str, bool | None]:
    checks: dict[str, bool | None] = {"unique_subject": unique_subject}
    kind = card.get("kind")
    if kind in STATEMENT_KINDS:
        raw_source = card.get("source")
        source = raw_source if isinstance(raw_source, Mapping) else {}
        market = markets.get(str(source.get("market_id")), {})
        faults = statement_faults(
            card.get("prompt"),
            market_name=str(market.get("name") or ""),
            outcome_name=str(source.get("outcome_name") or ""),
        )
        checks["statement_form"] = not {"empty_prompt", "question_mark"}.intersection(
            faults
        )
    if kind == "chance":
        checks["slider_in_range"] = (
            is_dealable(resolved.get("answer")) if resolved else None
        )
    return checks


def _rate(values: Iterable[bool | None]) -> PassRate:
    answered = [value for value in values if value is not None]
    yes = sum(answered)
    return {
        "yes": yes,
        "answered": len(answered),
        "percent": 100 * yes / len(answered) if answered else None,
    }


def score_day(
    day_entry: Mapping[str, Any],
    client: JudgeClient,
    *,
    day: date,
    reference_time: datetime,
    market_details: Mapping[int, Mapping[str, Any]],
    calibration: Mapping[str, QuestionAgreement] | None = None,
    played_fingerprints: Iterable[str] = (),
    allowed_candidate_outcomes: Mapping[int, set[str]] | None = None,
    facts_by_card: Mapping[str, Sequence[Mapping[str, str]]] | None = None,
    rubric: JudgeRubric | None = None,
    prejudged: Mapping[str, Mapping[str, Answer]] | None = None,
) -> SetScore:
    """Score fifteen primaries, reusing answers from this rubric and snapshot if supplied."""
    # The writer can import the scoring functions without an import cycle.
    from app.utils.guess_daily_writer import (
        STEP_DESIRED_KINDS,
        _card_subject_keys,
        _referenced_market_ids,
        card_claim_fingerprint,
        template_content_fingerprint,
        validate_written_card,
    )

    if reference_time.utcoffset() is None:
        raise ValueError("The reference time needs a timezone")
    steps = day_entry.get("step_cards")
    if not isinstance(steps, Mapping) or any(
        not isinstance(steps.get(step), list) or len(steps[step]) != len(kinds)
        for step, kinds in STEP_DESIRED_KINDS.items()
    ):
        raise ValueError("Expected a complete Daily with five cards per step")

    rubric = rubric or load_judge_rubric()
    questions = rubric.questions
    known_answers = prejudged or {}
    calibrated = calibration or {}
    counted = tuple(
        key for key in questions if key in calibrated and calibrated[key].trusted
    )
    seen_fingerprints = set(played_fingerprints)
    seen_markets: set[int] = set()
    seen_subjects: set[str] = set()
    results: list[CardScore] = []
    day_seed = day.isoformat()
    facts = facts_by_card or {}

    for step in STEP_DESIRED_KINDS:
        for position, template in enumerate(steps[step], start=1):
            fallback_id = f"{step}-{position}"
            if not isinstance(template, Mapping):
                results.append(CardScore(fallback_id, step, "invalid_card", {}, None))
                continue
            card_id = str(template.get("id") or fallback_id)
            card = {**template, "id": card_id}
            reasons: list[str] = []
            try:
                market_ids = _referenced_market_ids(card)
                subjects = _card_subject_keys(card, market_details)
                unique_subject = not (subjects & seen_subjects)
                passed = validate_written_card(
                    card,
                    expected_step=step,
                    market_details=market_details,
                    reference_time=reference_time,
                    day_seed=day_seed,
                    played_fps=seen_fingerprints,
                    allowed_candidate_outcomes=allowed_candidate_outcomes,
                    used_market_ids=seen_markets,
                    used_subject_keys=seen_subjects,
                    reasons_out=reasons,
                )
                seen_subjects.update(subjects)
                if passed:
                    seen_fingerprints.update(
                        (
                            card_claim_fingerprint(card),
                            template_content_fingerprint(card),
                        )
                    )
                    seen_markets.update(market_ids)
            except (KeyError, TypeError, ValueError):
                results.append(CardScore(card_id, step, "invalid_card", {}, None))
                continue

            fixed_failure = (
                None if passed else next(iter(reasons), "fixed_check_failed")
            )
            example, resolved, missing = _written_example(
                card,
                step=step,
                day_seed=day_seed,
                reference_time=reference_time,
                market_ids=market_ids,
                market_details=market_details,
                facts=facts.get(card_id, ()),
            )
            fixed_checks = _fixed_checks(
                card, resolved, example["markets"], unique_subject
            )
            try:
                # A judge still rates a refused card without seeing the refusal.
                answers = known_answers.get(card_id)
                if answers is None:
                    answers = judge_card(client, example, rubric=rubric)
                elif answers.keys() != questions.keys():
                    raise InvalidJudgeResponse("Prejudged answers use another rubric")
                error = None
            except InvalidJudgeResponse:
                answers, error = None, "invalid_response"
            except Exception:
                answers, error = None, "client_error"
            results.append(
                CardScore(
                    card_id,
                    step,
                    fixed_failure,
                    fixed_checks,
                    answers,
                    error,
                    missing,
                    _fields(card, CARD_FIELDS),
                )
            )

    outcomes = [card.passes(counted) for card in results]
    percent = (
        100 * outcomes.count(True) / len(outcomes) if None not in outcomes else None
    )
    pass_rates = {"writer_door": _rate(card.fixed_failure is None for card in results)}
    for key in rubric.fixed_checks:
        pass_rates[key] = _rate(card.fixed_checks.get(key) for card in results)
    for key in questions:
        pass_rates[key] = _rate(
            card.answers[key].yes if card.answers else None for card in results
        )
    return SetScore(day, rubric.version, counted, tuple(results), percent, pass_rates)
