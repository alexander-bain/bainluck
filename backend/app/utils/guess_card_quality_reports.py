"""Nightly card eval log records, promotion rule and weekly prompt inputs."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.utils.guess_card_quality import (
    GUESS_DATA,
    Answer,
    JudgeRubric,
    PassRate,
    SetScore,
    load_judge_rubric,
    pass_rate,
)

SET_NAMES = ("teacher", "student", "student_candidate")
CARD_LINE = "guess_card_eval_card"
SET_LINE = "guess_card_eval_set"
_LOG_START = re.compile(r"(?:^|\s)(guess_card_eval_card|guess_card_eval_set) ")
WRITER_BRIEF = GUESS_DATA / "writer_brief.md"
STATEMENT_DIGEST = re.compile(r"[0-9a-f]{16}")


@dataclass(frozen=True)
class SetReport:
    set_name: str
    day: date
    brief_revision: str
    rubric_version: str
    counted_questions: tuple[str, ...]
    card_count: int
    percent: float | None
    pass_rates: Mapping[str, PassRate]
    subject_variety: Answer | None = None
    statement_hashes: tuple[str, ...] = ()


def statement_hash(statement: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", " ", statement.lower()).strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def scored_statement_hashes(score: SetScore) -> tuple[str, ...]:
    hashes = []
    for scored in score.cards:
        prompt = (scored.card or {}).get("prompt")
        if isinstance(prompt, str) and prompt.strip():
            hashes.append(statement_hash(prompt))
    return tuple(hashes)


def _log_line(prefix: str, record: dict[str, Any]) -> str:
    return (
        prefix
        + " "
        + json.dumps(
            record,
            ensure_ascii=True,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        )
    )


def score_log_lines(
    set_name: str,
    score: SetScore,
    *,
    brief_revision: str,
    subject_variety: Answer | None = None,
) -> Iterator[str]:
    """Yield one record per card and then the set record for the same PT day."""
    if not set_name.strip() or not brief_revision.strip():
        raise ValueError("Supply a set name and its revision")
    meta = {
        "set_name": set_name,
        "day": score.day.isoformat(),
        "brief_revision": brief_revision,
        "rubric_version": score.rubric_version,
    }
    for card in score.cards:
        row = {
            **meta,
            "card_id": card.card_id,
            "step": card.step,
            "fixed_checks": card.fixed_checks,
            "writer_door_refusal": card.fixed_failure,
            "pass": card.passes(score.counted_questions),
            "answers": (
                {key: answer.as_record() for key, answer in card.answers.items()}
                if card.answers is not None
                else None
            ),
            "judge_error": card.judge_error,
            "missing_markets": card.missing_markets,
        }
        if (
            set_name == "student"
            and card.card
            and any(answer.yes is False for answer in (card.answers or {}).values())
        ):
            row["card"] = card.card
        yield _log_line(CARD_LINE, row)
    yield _log_line(
        SET_LINE,
        {
            **meta,
            "counted_questions": score.counted_questions,
            "card_count": len(score.cards),
            "percent": score.percent,
            "pass_rates": score.pass_rates,
            "subject_variety": subject_variety.as_record() if subject_variety else None,
            "statement_hashes": scored_statement_hashes(score),
        },
    )


def _records(lines: Iterable[str], prefix: str) -> Iterator[dict[str, Any]]:
    for index, line in enumerate(lines, start=1):
        match = _LOG_START.search(line)
        if match is None or match[1] != prefix:
            continue
        try:
            row = json.loads(line[match.end() :])
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid {prefix} JSON on line {index}") from exc
        if not isinstance(row, dict):
            raise ValueError(f"Expected a {prefix} object on line {index}")
        yield row


def _read_set(row: dict[str, Any]) -> SetReport:
    count = row["card_count"]
    percent = row["percent"]
    counted = row["counted_questions"]
    if (
        not isinstance(row["set_name"], str)
        or not row["set_name"].strip()
        or not isinstance(row["brief_revision"], str)
        or not row["brief_revision"].strip()
        or not isinstance(row["rubric_version"], str)
        or type(count) is not int
        or count <= 0
        or (
            percent is not None
            and (type(percent) not in (int, float) or not 0 <= percent <= 100)
        )
        or not isinstance(counted, list)
        or not all(isinstance(key, str) for key in counted)
    ):
        raise ValueError("Invalid set fields")
    rates: dict[str, PassRate] = {}
    for key, rate in row["pass_rates"].items():
        yes, answered = rate["yes"], rate["answered"]
        total = rate.get("total")
        if (
            type(yes) is not int
            or type(answered) is not int
            or not 0 <= yes <= answered <= count
            or (
                total is not None
                and (type(total) is not int or not answered <= total <= count)
            )
        ):
            raise ValueError("Invalid pass counts")
        rates[key] = pass_rate(yes, answered, total=total)
    if not rates or any(key not in rates for key in counted):
        raise ValueError("Missing pass counts")
    variety = row.get("subject_variety")
    if variety is not None and (
        not isinstance(variety, dict)
        or variety.keys() != {"yes", "reason"}
        or not isinstance(variety["yes"], bool)
        or not isinstance(variety["reason"], str)
    ):
        raise ValueError("Invalid subject variety judgment")
    hashes = row.get("statement_hashes", [])
    if (
        not isinstance(hashes, list)
        or len(hashes) > count
        or any(
            not isinstance(digest, str) or not STATEMENT_DIGEST.fullmatch(digest)
            for digest in hashes
        )
    ):
        raise ValueError("Invalid statement hashes")
    return SetReport(
        set_name=row["set_name"],
        day=date.fromisoformat(row["day"]),
        brief_revision=row["brief_revision"],
        rubric_version=row["rubric_version"],
        counted_questions=tuple(counted),
        card_count=count,
        percent=percent,
        pass_rates=rates,
        subject_variety=Answer(**variety) if variety is not None else None,
        statement_hashes=tuple(hashes),
    )


def read_set_reports(lines: Iterable[str]) -> list[SetReport]:
    """Read set records from saved logs and flag conflicting reruns."""
    reports: dict[tuple[date, str], SetReport] = {}
    for row in _records(lines, SET_LINE):
        try:
            report = _read_set(row)
        except (AttributeError, KeyError, TypeError, ValueError) as exc:
            raise ValueError("Invalid card eval set record") from exc
        key = (report.day, report.set_name)
        if key in reports and reports[key] != report:
            raise ValueError(
                f"Conflicting card eval reports for {report.day} {report.set_name}"
            )
        reports[key] = report
    return [reports[key] for key in sorted(reports)]


def pooled_counts(reports: Iterable[SetReport], key: str) -> tuple[int, int]:
    rates = [report.pass_rates[key] for report in reports if key in report.pass_rates]
    return sum(rate["yes"] for rate in rates), sum(rate["answered"] for rate in rates)


def pooled_pass_rate(reports: Sequence[SetReport], key: str) -> PassRate:
    yes, answered = pooled_counts(reports, key)
    totals = [
        r.pass_rates[key]["total"]
        for r in reports
        if "total" in r.pass_rates.get(key, {})
    ]
    return pass_rate(yes, answered, total=sum(totals) if totals else None)


def judged_coverage_text(rate: PassRate) -> str | None:
    total = rate.get("total")
    if total is None:
        return None
    answered = rate["answered"]
    percent = 100 * answered / total if total else 0
    return f"{answered}/{total} judged ({percent:.1f}%)"


def pass_rate_text(rate: PassRate) -> str:
    percent = rate["percent"]
    coverage = judged_coverage_text(rate)
    if percent is None:
        return f"No rate · {coverage}" if coverage else "No answers"
    result = f'{rate["yes"]}/{rate["answered"]} ({percent:.1f}%)'
    return f"{result} · {coverage}" if coverage else result


def should_promote_candidate(
    reports: Iterable[SetReport], *, rubric: JudgeRubric | None = None
) -> bool:
    """Check a three-night window for the same current and candidate briefs."""
    relevant = [report for report in reports if report.set_name in SET_NAMES[1:]]
    days = sorted({report.day for report in relevant})
    if len(relevant) != 6 or len(days) != 3 or days[-1] - days[0] != timedelta(days=2):
        return False

    current, candidate = (
        sorted(
            (report for report in relevant if report.set_name == name),
            key=lambda r: r.day,
        )
        for name in SET_NAMES[1:]
    )
    if [report.day for report in current] != days or [
        report.day for report in candidate
    ] != days:
        return False

    current_briefs = {r.brief_revision for r in current}
    candidate_briefs = {r.brief_revision for r in candidate}
    if (
        len(current_briefs) != 1
        or len(candidate_briefs) != 1
        or not current_briefs.isdisjoint(candidate_briefs)
        or len({r.card_count for r in relevant}) != 1
        or len({r.counted_questions for r in relevant}) != 1
    ):
        return False
    if any(
        old.percent is None or new.percent is None or new.percent <= old.percent
        for old, new in zip(current, candidate, strict=True)
    ):
        return False

    rubric = rubric or load_judge_rubric()
    for report in relevant:
        if report.rubric_version != rubric.version:
            return False
        complete_field = "total" if rubric.allow_not_judged else "answered"
        if any(
            report.pass_rates.get(key, {}).get(complete_field) != report.card_count
            for key in rubric.questions
        ):
            return False

    for key in rubric.questions:
        old_rate = pooled_pass_rate(current, key)
        new_rate = pooled_pass_rate(candidate, key)
        if old_rate["percent"] is None or new_rate["percent"] is None:
            return False
        if (
            new_rate["yes"] * old_rate["answered"]
            < old_rate["yes"] * new_rate["answered"]
        ):
            return False
    return True


def load_weekly_brief_prompt() -> str:
    return (GUESS_DATA / "writer_brief_weekly_prompt.txt").read_text(encoding="utf-8")


def build_weekly_brief_payload(
    lines: Iterable[str], *, week_ending: date, brief_path: Path = WRITER_BRIEF
) -> dict[str, Any]:
    """Collect the current student's judged failures from seven PT dates."""
    start = week_ending - timedelta(days=6)
    cards: dict[tuple[date, str], dict[str, Any]] = {}
    for row in _records(lines, CARD_LINE):
        if row["set_name"] != "student":
            continue
        day = date.fromisoformat(row["day"])
        if not start <= day <= week_ending:
            continue
        key = (day, row["card_id"])
        if key in cards and cards[key] != row:
            raise ValueError(
                f"Conflicting student card logs for {day} {row['card_id']}"
            )
        cards[key] = row

    failures = []
    for key in sorted(cards):
        row = cards[key]
        if row["missing_markets"]:
            continue
        reasons = {
            question: answer["reason"]
            for question, answer in (row["answers"] or {}).items()
            if answer.get("yes") is False
        }
        if reasons:
            failures.append(
                {
                    "day": row["day"],
                    "card_id": row["card_id"],
                    "brief_revision": row["brief_revision"],
                    "card": row["card"],
                    "judge_reasons": reasons,
                }
            )
    return {
        "week_start": start.isoformat(),
        "week_end": week_ending.isoformat(),
        "current_brief": brief_path.read_text(encoding="utf-8"),
        "failed_cards": failures,
    }
