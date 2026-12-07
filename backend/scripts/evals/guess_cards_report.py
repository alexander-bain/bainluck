"""Read saved nightly eval logs with python3 -m scripts.evals.guess_cards_report."""

from __future__ import annotations

import argparse
import fileinput
from collections.abc import Sequence
from statistics import fmean

from app.utils.guess_card_quality_reports import (
    SET_NAMES,
    SetReport,
    pooled_counts,
    read_set_reports,
)

SET_LABELS = dict(
    zip(
        SET_NAMES,
        ("Teacher", "Student", "Student with the candidate brief"),
        strict=True,
    )
)
SET_LABELS["hand_written"] = "Hand-written"


def _set_label(report: SetReport) -> str:
    return f"{report.day} {SET_LABELS.get(report.set_name, report.set_name)}"


def _rate_cell(yes: int, answered: int) -> str:
    return (
        f"{yes}/{answered} ({100 * yes / answered:.1f}%)" if answered else "No answers"
    )


def _markdown(rows: Sequence[Sequence[str]]) -> str:
    return "\n".join(
        "| "
        + " | ".join(" ".join(cell.splitlines()).replace("|", r"\|") for cell in row)
        + " |"
        for row in rows
    )


def _dimension_rows(columns: Sequence[Sequence[SetReport]]) -> list[list[str]]:
    questions = sorted(
        {key for group in columns for report in group for key in report.pass_rates}
    )
    return [
        [key, *(_rate_cell(*pooled_counts(group, key)) for group in columns)]
        for key in questions
    ]


def render_dimensions(reports: Sequence[SetReport]) -> str:
    """Show a rate and its sample size on a separate line for each set dimension."""
    if not reports:
        raise ValueError("No card eval set records found")
    blocks = []
    for report in reports:
        lines = [_set_label(report)]
        for key, reading in report.pass_rates.items():
            percent, count = reading["percent"], reading["answered"]
            rate = f"{percent:.1f}%" if percent is not None else "No score"
            lines.append(f"- {key} · {rate} · {count} cards")
        if report.subject_variety is not None:
            verdict = "Yes" if report.subject_variety.yes else "No"
            lines.append(
                f"- Subject variety · {verdict} · {report.subject_variety.reason}"
            )
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def render_table(reports: Sequence[SetReport]) -> str:
    """Compare individual writer levels and hand-written days by dimension."""
    if not reports:
        raise ValueError("No card eval set records found")
    if len({r.rubric_version for r in reports}) != 1:
        raise ValueError("Choose logs with the same rubric")
    rows = [
        ["Dimension", *(_set_label(report) for report in reports)],
        ["---"] * (len(reports) + 1),
        *_dimension_rows([[report] for report in reports]),
    ]
    return f"{reports[0].rubric_version} · PT days\n\n{_markdown(rows)}"


def render_nightly_summary(reports: Sequence[SetReport]) -> str:
    reports = [report for report in reports if report.set_name in SET_NAMES]
    if not reports:
        raise ValueError("No card eval set records found")
    if len({(r.rubric_version, r.counted_questions) for r in reports}) != 1:
        raise ValueError("Choose logs with the same rubric and counted questions")

    columns = [[r for r in reports if r.set_name == name] for name in SET_NAMES]
    numbers = [[r.percent for r in group if r.percent is not None] for group in columns]
    first_day = min(r.day for r in reports)
    last_day = max(r.day for r in reports)
    days = (last_day - first_day).days + 1
    rows = [
        ["Measure", *(SET_LABELS[name] for name in SET_NAMES)],
        ["---"] * 4,
        ["Nights reported", *(f"{len(group)}/{days}" for group in columns)],
        [
            "Set number (mean)",
            *(
                (
                    f"{fmean(values):.1f}% ({len(values)}/{len(group)} scored)"
                    if values
                    else "No score"
                )
                for group, values in zip(columns, numbers, strict=True)
            ),
        ],
    ]
    rows.extend(_dimension_rows(columns))
    return f"{first_day} through {last_day} PT · {reports[0].rubric_version}\n\n{_markdown(rows)}"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "logs", nargs="*", help="Saved log files or - for standard input"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dimensions", action="store_true", help="One line per dimension per set"
    )
    mode.add_argument(
        "--nightly-summary",
        action="store_true",
        help="Pool the teacher and student runs",
    )
    args = parser.parse_args(argv)
    try:
        with fileinput.FileInput(args.logs or ("-",), encoding="utf-8") as lines:
            reports = read_set_reports(lines)
        if args.dimensions:
            report = render_dimensions(reports)
        elif args.nightly_summary:
            report = render_nightly_summary(reports)
        else:
            report = render_table(reports)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(report)


if __name__ == "__main__":
    main()
