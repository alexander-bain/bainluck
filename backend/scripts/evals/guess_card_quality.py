"""Canonical eval for guess-card-quality (#14971). The caller supplies the judge."""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from statistics import fmean
from typing import Any, Protocol

from app.utils.guess_daily import load_daily_schedule, resolve_card_from_markets
from app.utils.guess_daily_writer import (
    STEP_DESIRED_KINDS,
    _card_subject_keys,
    _referenced_market_ids,
    card_claim_fingerprint,
    template_content_fingerprint,
    validate_written_card,
)
from app.utils.guess_rodeo_rules import is_dealable, statement_faults

ARTIFACTS = Path(__file__).with_name("guess_cards")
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
MARKET_FIELDS = ("name", "description", "rules", "resolution_date", "close_time")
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


@dataclass(frozen=True)
class SetScore:
    day: date
    rubric_version: str
    counted_questions: tuple[str, ...]
    cards: tuple[CardScore, ...]
    percent: float | None
    pass_rates: Mapping[str, Mapping[str, int | float | None]]


def _read_json(name: str) -> dict[str, Any]:
    return json.loads((ARTIFACTS / name).read_text(encoding="utf-8"))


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


def judge_card(client: JudgeClient, example: Mapping[str, Any]) -> dict[str, Answer]:
    """Judge one example, including a gold case with caller-supplied dated evidence."""
    rubric = _read_json("rubric.json")
    prompt = (ARTIFACTS / "judge_prompt.txt").read_text(encoding="utf-8")
    return _ask_judge(client, example, rubric["questions"], prompt)


def _ask_judge(
    client: JudgeClient,
    example: Mapping[str, Any],
    questions: Sequence[Mapping[str, str]],
    prompt: str,
) -> dict[str, Answer]:
    by_id = {question["id"]: question for question in questions}
    payload = _fields(
        example, ("day", "as_of", "step", "resolved_answer", "markets", "facts")
    )
    payload["card"] = _fields(example["card"], CARD_FIELDS)
    payload["questions"] = by_id
    return _parse_answers(client.judge(prompt, payload), by_id)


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


def _rate(values: Iterable[bool | None]) -> dict[str, int | float | None]:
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
) -> SetScore:
    """Score all fifteen primaries against the captured markets and calibrated rubric."""
    if reference_time.utcoffset() is None:
        raise ValueError("The reference time needs a timezone")
    steps = day_entry.get("step_cards")
    if not isinstance(steps, Mapping) or any(
        not isinstance(steps.get(step), list) or len(steps[step]) != len(kinds)
        for step, kinds in STEP_DESIRED_KINDS.items()
    ):
        raise ValueError("Expected a complete Daily with five cards per step")

    rubric = _read_json("rubric.json")
    questions = rubric["questions"]
    prompt = (ARTIFACTS / "judge_prompt.txt").read_text(encoding="utf-8")
    calibrated = calibration or {}
    counted = tuple(
        row["id"]
        for row in questions
        if row["id"] in calibrated and calibrated[row["id"]].trusted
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
            # The judge still rates a refused card without seeing the refusal.
            try:
                resolved = resolve_card_from_markets(
                    card, market_details, reference_time, day_seed=day_seed
                )
            except (KeyError, TypeError, ValueError):
                resolved = None
            resolved_card = resolved[0] if resolved else None
            missing = tuple(
                mid
                for mid in market_ids
                if not isinstance(market_details.get(mid), Mapping)
            )
            markets = {
                str(mid): _market_evidence(market_details[mid])
                for mid in market_ids
                if mid not in missing
            }
            fixed_checks = _fixed_checks(card, resolved_card, markets, unique_subject)
            example = {
                "day": day_seed,
                "as_of": reference_time.isoformat(),
                "step": step,
                "card": card,
                "resolved_answer": (
                    _fields(resolved_card, ("answer", "options"))
                    if resolved_card
                    else None
                ),
                "markets": markets,
                "facts": facts.get(card_id, ()),
            }
            try:
                answers = _ask_judge(client, example, questions, prompt)
                error = None
            except InvalidJudgeResponse:
                answers, error = None, "invalid_response"
            except Exception:
                answers, error = None, "client_error"
            results.append(
                CardScore(
                    card_id, step, fixed_failure, fixed_checks, answers, error, missing
                )
            )

    outcomes = [card.passes(counted) for card in results]
    percent = (
        100 * outcomes.count(True) / len(outcomes) if None not in outcomes else None
    )
    pass_rates = {"writer_door": _rate(card.fixed_failure is None for card in results)}
    for row in rubric["fixed_checks"]:
        key = row["id"]
        pass_rates[key] = _rate(card.fixed_checks.get(key) for card in results)
    for row in questions:
        key = row["id"]
        pass_rates[key] = _rate(
            card.answers[key].yes if card.answers else None for card in results
        )
    return SetScore(
        day, rubric["version"], counted, tuple(results), percent, pass_rates
    )


def render_score(score: SetScore) -> str:
    """Show the set number and the results that tell the writer what to improve."""
    rubric = _read_json("rubric.json")
    labels = {"writer_door": "Nightly writer checks"}
    labels.update(
        (row["id"], row["question"])
        for row in (*rubric["fixed_checks"], *rubric["questions"])
    )
    judge_ids = {row["id"] for row in rubric["questions"]}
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
        if key in judge_ids and key not in score.counted_questions:
            reading += " (calibration only)"
        if key == "writer_door" and refusals:
            reading += " · Refused " + ", ".join(
                f"{count} {reason}" for reason, count in sorted(refusals.items())
            )
        lines.append(f"{labels[key]}  {reading}")
    return "\n".join(lines)


def load_gold() -> dict[str, Any]:
    """Load the past reference days and released writer reviews."""
    manifest = _read_json("gold.json")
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
    rubric_version = _read_json("rubric.json")["version"]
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
    for row in _read_json("rubric.json")["questions"]:
        key = row["id"]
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
