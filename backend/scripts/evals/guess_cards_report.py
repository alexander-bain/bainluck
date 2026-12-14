"""Read saved nightly eval logs with python3 -m scripts.evals.guess_cards_report."""

from __future__ import annotations

import argparse
import fileinput
from collections.abc import Mapping, Sequence
from statistics import fmean

from app.utils.guess_card_quality_reports import (
    SET_NAMES,
    SetReport,
    judged_coverage_text,
    pass_rate_text,
    pooled_pass_rate,
    read_set_reports,
)
from scripts.evals.owner_card_ratings import (
    OwnerRating,
    load_owner_ratings,
    owner_good,
    owner_great,
    owner_great_rate_text,
    owner_rate_text,
    ratings_have_great,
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
        [key, *(pass_rate_text(pooled_pass_rate(group, key)) for group in columns)]
        for key in questions
    ]


def render_dimensions(
    reports: Sequence[SetReport],
    *,
    owner_ratings: Mapping[str, OwnerRating] | None = None,
) -> str:
    """Show a rate and its sample size on a separate line for each set dimension."""
    if not reports:
        raise ValueError("No card eval set records found")
    ratings = load_owner_ratings() if owner_ratings is None else owner_ratings
    blocks = []
    for report in reports:
        lines = [_set_label(report)]
        owner = owner_good(report.statement_hashes, ratings)
        if owner:
            lines.append(f"- owner good · {owner_rate_text(owner.overall)}")
            lines.extend(
                f"- owner good · {topic} · {owner_rate_text(rate)}"
                for topic, rate in owner.by_topic.items()
            )
            if ratings_have_great(ratings):
                great = owner_great(report.statement_hashes, ratings)
                if great:
                    lines.append(f"- owner great · {owner_great_rate_text(great.overall)}")
                    lines.extend(
                        f"- owner great · {topic} · {owner_great_rate_text(rate)}"
                        for topic, rate in great.by_topic.items()
                    )
        for key, reading in report.pass_rates.items():
            percent, count = reading["percent"], reading["answered"]
            rate = f"{percent:.1f}%" if percent is not None else "No score"
            coverage = judged_coverage_text(reading)
            note = f" · {coverage}" if coverage else ""
            lines.append(f"- {key} · {rate} · {count} cards{note}")
        if report.subject_variety is not None:
            verdict = "Yes" if report.subject_variety.yes else "No"
            lines.append(
                f"- Subject variety · {verdict} · {report.subject_variety.reason}"
            )
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def render_table(
    reports: Sequence[SetReport],
    *,
    owner_ratings: Mapping[str, OwnerRating] | None = None,
) -> str:
    """Compare individual writer levels and hand-written days by dimension."""
    if not reports:
        raise ValueError("No card eval set records found")
    if len({r.rubric_version for r in reports}) != 1:
        raise ValueError("Choose logs with the same rubric")
    ratings = load_owner_ratings() if owner_ratings is None else owner_ratings
    rows = [
        ["Dimension", *(_set_label(report) for report in reports)],
        ["---"] * (len(reports) + 1),
    ]
    owner = [owner_good(report.statement_hashes, ratings) for report in reports]
    if any(owner):
        rows.append(
            [
                "owner good",
                *(owner_rate_text(row.overall) if row else "—" for row in owner),
            ]
        )
        topics = sorted({topic for row in owner if row for topic in row.by_topic})
        for topic in topics:
            rows.append(
                [
                    f"owner good · {topic}",
                    *(
                        (
                            owner_rate_text(row.by_topic[topic])
                            if row and topic in row.by_topic
                            else "—"
                        )
                        for row in owner
                    ),
                ]
            )
        if ratings_have_great(ratings):
            great_rows = [owner_great(report.statement_hashes, ratings) for report in reports]
            if any(great_rows):
                rows.append(
                    [
                        "owner great",
                        *(owner_great_rate_text(row.overall) if row else "—" for row in great_rows),
                    ]
                )
                for topic in topics:
                    rows.append(
                        [
                            f"owner great · {topic}",
                            *(
                                (
                                    owner_great_rate_text(row.by_topic[topic])
                                    if row and topic in row.by_topic
                                    else "—"
                                )
                                for row in great_rows
                            ),
                        ]
                    )
    rows.extend(_dimension_rows([[report] for report in reports]))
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


def main(
    argv: Sequence[str] | None = None,
    *,
    owner_ratings: Mapping[str, OwnerRating] | None = None,
) -> None:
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
        if args.nightly_summary:
            report = render_nightly_summary(reports)
        else:
            renderer = render_dimensions if args.dimensions else render_table
            report = renderer(reports, owner_ratings=owner_ratings)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(report)


if __name__ == "__main__":
    main()
