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

SET_LABELS = ("Teacher", "Student", "Student with the candidate brief")


def render_table(reports: Sequence[SetReport]) -> str:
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
        ["Measure", *SET_LABELS],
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
    for question in sorted({key for report in reports for key in report.pass_rates}):
        cells = []
        for group in columns:
            yes, answered = pooled_counts(group, question)
            cells.append(
                f"{yes}/{answered} ({100 * yes / answered:.1f}%)"
                if answered
                else "No answers"
            )
        rows.append([question, *cells])
    table = "\n".join("| " + " | ".join(row) + " |" for row in rows)
    return f"{first_day} through {last_day} PT · {reports[0].rubric_version}\n\n{table}"


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "logs", nargs="*", help="Saved log files or - for standard input"
    )
    args = parser.parse_args(argv)
    try:
        with fileinput.FileInput(args.logs or ("-",), encoding="utf-8") as lines:
            table = render_table(read_set_reports(lines))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(table)


if __name__ == "__main__":
    main()
