"""Digest /guess per-card ratings into writer-actionable signals (#15363 Gap 2).

Reads the JSON response from ``GET /api/guess/admin/quality`` (zero PII) and
summarizes thumbs-down feedback for completed PT days only:

- Thumbs-down counts by reason (``down_unknown_subject``, ``down_too_hard``,
  ``down_too_obvious``, ``down_confusing``, ``down_not_interesting``) plus any
  unattributed thumbs-down clicks.
- Counts grouped by ``topic``, ``kind``, and ``step``.
- Per-card entries identified strictly by ``(day, card_id)`` (never ``prompt``
  or subject text) and strictly for days strictly before ``as_of_day``.
- Any rate/share is suppressed (``None`` in structured output, withheld in
  rendered text) whenever ``card_up + card_down < 20``.
- Maps each thumbs-down reason to the corresponding rules and faults in
  ``backend/data/guess/writer_brief.md`` so downstream writer recipes can
  target the failing rule directly.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

from app.utils.guess_daily import today_pt

MIN_RATINGS_FOR_RATE = 20

DOWN_REASONS: tuple[str, ...] = (
    "down_unknown_subject",
    "down_too_hard",
    "down_too_obvious",
    "down_confusing",
    "down_not_interesting",
)


@dataclass(frozen=True)
class WriterRuleMapping:
    reason: str
    label: str
    writer_brief_sections: tuple[str, ...]
    writer_brief_faults: tuple[int, ...]
    recipe_action: str


DOWN_REASON_TO_WRITER_RULES: dict[str, WriterRuleMapping] = {
    "down_unknown_subject": WriterRuleMapping(
        reason="down_unknown_subject",
        label="Unknown subject",
        writer_brief_sections=("Who plays", "What makes a subject good"),
        writer_brief_faults=(6, 7),
        recipe_action=(
            "Drop niche players/tournaments/tickers and out-of-bounds subjects; "
            "require instant casual-American recognition without explanation."
        ),
    ),
    "down_too_hard": WriterRuleMapping(
        reason="down_too_hard",
        label="Too hard",
        writer_brief_sections=("The work (step 1: hunch test)", "Who plays"),
        writer_brief_faults=(6, 10),
        recipe_action=(
            "Avoid esoteric counts/slices and opaque specialist outcomes where "
            "a casual player has no grounded intuition."
        ),
    ),
    "down_too_obvious": WriterRuleMapping(
        reason="down_too_obvious",
        label="Too obvious",
        writer_brief_sections=("The work (step 1 & step 4)", "Voice"),
        writer_brief_faults=(1, 5, 8, 17),
        recipe_action=(
            "Reject markets with answers outside 5-95% or leader choices outside 5-95, "
            "and remove context/prompt clues that give away the favorite or answer."
        ),
    ),
    "down_confusing": WriterRuleMapping(
        reason="down_confusing",
        label="Confusing wording or rule",
        writer_brief_sections=("Voice", "Do not over-correct"),
        writer_brief_faults=(2, 3, 4, 11, 12, 13, 14, 15, 16, 18),
        recipe_action=(
            "Enforce declarative statements <= 90 chars with edition/season/version/"
            "weather-station precision, dated counts, plain wording, and sourced tie rules."
        ),
    ),
    "down_not_interesting": WriterRuleMapping(
        reason="down_not_interesting",
        label="Not interesting",
        writer_brief_sections=(
            "The work (step 1: 'hmm' test, step 2: day mix/caps, step 4: read-back)",
        ),
        writer_brief_faults=(9, 10),
        recipe_action=(
            "Cut shrug-worthy or repetitive topics; enforce daily sports/awards caps, "
            "no same-subject repeats in a day or consecutive days, and higher stakes."
        ),
    ),
}


def _nonneg_int(val: Any) -> int:
    try:
        return max(0, int(val or 0))
    except (TypeError, ValueError):
        return 0


def _parse_day(val: Any) -> Optional[date]:
    if isinstance(val, date):
        return val
    if isinstance(val, str):
        try:
            return date.fromisoformat(val[:10])
        except ValueError:
            return None
    return None


def _rate_if_enough(num: int, total: int, *, min_ratings: int) -> Optional[float]:
    if total < min_ratings or total <= 0:
        return None
    return round(num / total, 4)


def _new_bucket() -> dict[str, Any]:
    return {
        "up": 0,
        "down": 0,
        "total": 0,
        "down_rate": None,
        "reasons": {r: 0 for r in DOWN_REASONS},
        "unattributed_down": 0,
    }


def _add_card_to_bucket(bucket: dict[str, Any], card: Mapping[str, Any]) -> None:
    up = _nonneg_int(card.get("card_up"))
    down = _nonneg_int(card.get("card_down"))
    bucket["up"] += up
    bucket["down"] += down
    bucket["total"] += up + down
    reason_sum = 0
    for reason in DOWN_REASONS:
        cnt = _nonneg_int(card.get(reason))
        bucket["reasons"][reason] += cnt
        reason_sum += cnt
    if down > reason_sum:
        bucket["unattributed_down"] += down - reason_sum


def _finalize_bucket(bucket: dict[str, Any], *, min_ratings: int) -> dict[str, Any]:
    bucket["down_rate"] = _rate_if_enough(
        bucket["down"], bucket["total"], min_ratings=min_ratings
    )
    return bucket


def summarize_guess_quality_ratings(
    payload: Mapping[str, Any],
    *,
    as_of_day: Optional[date] = None,
    min_ratings: int = MIN_RATINGS_FOR_RATE,
) -> dict[str, Any]:
    """Summarize completed-day card ratings from ``GET /api/guess/admin/quality``.

    Only rows with ``day < cutoff`` are included so in-progress days are never
    counted. Never copies ``prompt`` or subject copy into the returned digest.
    """
    cutoff = as_of_day or today_pt()
    rows: Sequence[Mapping[str, Any]] = payload.get("rows") or ()

    overall = _new_bucket()
    by_topic: dict[str, dict[str, Any]] = {}
    by_kind: dict[str, dict[str, Any]] = {}
    by_step: dict[str, dict[str, Any]] = {}
    days_included: list[str] = []
    excluded_days: list[str] = []
    rated_cards: list[dict[str, Any]] = []
    down_cards: list[dict[str, Any]] = []

    for row in rows:
        day_str = str(row.get("day") or "")
        parsed_day = _parse_day(day_str)
        if parsed_day is None:
            continue
        if parsed_day >= cutoff:
            excluded_days.append(parsed_day.isoformat())
            continue

        iso_day = parsed_day.isoformat()
        days_included.append(iso_day)
        layer3 = row.get("layer3") or {}
        per_card: Sequence[Mapping[str, Any]] = layer3.get("per_card") or ()

        for card in per_card:
            cid = str(card.get("card_id") or "").strip()
            if not cid:
                continue
            topic = str(card.get("topic") or "unknown").strip() or "unknown"
            kind = str(card.get("kind") or "unknown").strip() or "unknown"
            step = str(card.get("step") or "unknown").strip() or "unknown"

            _add_card_to_bucket(overall, card)
            _add_card_to_bucket(by_topic.setdefault(topic, _new_bucket()), card)
            _add_card_to_bucket(by_kind.setdefault(kind, _new_bucket()), card)
            _add_card_to_bucket(by_step.setdefault(step, _new_bucket()), card)

            up = _nonneg_int(card.get("card_up"))
            down = _nonneg_int(card.get("card_down"))
            total = up + down
            if total > 0:
                reason_counts = {r: _nonneg_int(card.get(r)) for r in DOWN_REASONS}
                entry = {
                    "day": iso_day,
                    "card_id": cid,
                    "step": step,
                    "kind": kind,
                    "topic": topic,
                    "up": up,
                    "down": down,
                    "total": total,
                    "down_rate": _rate_if_enough(down, total, min_ratings=min_ratings),
                    "reasons": reason_counts,
                }
                rated_cards.append(entry)
                if down > 0:
                    down_cards.append(entry)

    _finalize_bucket(overall, min_ratings=min_ratings)
    for group in (by_topic, by_kind, by_step):
        for bucket in group.values():
            _finalize_bucket(bucket, min_ratings=min_ratings)

    days_included.sort()
    excluded_days.sort()
    rated_cards.sort(key=lambda item: (item["day"], item["card_id"]))
    down_cards.sort(key=lambda item: (-item["down"], item["day"], item["card_id"]))

    summary_raw = payload.get("summary")
    owner_grades = (
        summary_raw.get("owner_grades")
        if isinstance(summary_raw, Mapping)
        else None
    ) or payload.get("owner_grades")

    return {
        "as_of_day": cutoff.isoformat(),
        "min_ratings_for_rate": min_ratings,
        "completed_days": days_included,
        "excluded_days": excluded_days,
        "overall": overall,
        "owner_grades": dict(owner_grades) if isinstance(owner_grades, Mapping) else None,
        "by_reason": dict(overall["reasons"]),
        "by_topic": {k: by_topic[k] for k in sorted(by_topic)},
        "by_kind": {k: by_kind[k] for k in sorted(by_kind)},
        "by_step": {k: by_step[k] for k in sorted(by_step)},
        "rated_cards": rated_cards,
        "down_cards": down_cards,
    }


def _fmt_grade_cell(cell: Mapping[str, Any]) -> str:
    rated = int(cell.get("rated") or 0)
    great = int(cell.get("great") or 0)
    good_or_better = int(cell.get("good_or_better") or 0)
    if rated <= 0:
        return "0 rated"
    share_great = cell.get("share_great")
    share_gob = cell.get("share_good_or_better")
    great_pct = f"{float(share_great) * 100:.1f}%" if share_great is not None else "0.0%"
    gob_pct = f"{float(share_gob) * 100:.1f}%" if share_gob is not None else "0.0%"
    return (
        f"share great {great_pct} ({great}/{rated}), "
        f"good or better {gob_pct} ({good_or_better}/{rated})"
    )


def _fmt_bucket_rate(bucket: Mapping[str, Any], *, min_ratings: int) -> str:
    rate = bucket.get("down_rate")
    if rate is None:
        return f"rate withheld (<{min_ratings} ratings)"
    return f"{rate * 100:.1f}% down"


def format_reason_rule_mapping_markdown() -> list[str]:
    lines = [
        "| Thumbs-down reason | `writer_brief.md` section(s) | Fault #s | Recipe action |",
        "|---|---|---|---|",
    ]
    for reason in DOWN_REASONS:
        m = DOWN_REASON_TO_WRITER_RULES[reason]
        sections = ", ".join(m.writer_brief_sections)
        faults = ", ".join(f"#{n}" for n in m.writer_brief_faults)
        lines.append(f"| `{reason}` | {sections} | {faults} | {m.recipe_action} |")
    return lines


def format_digest_markdown(
    digest: Mapping[str, Any], *, include_rule_map: bool = True
) -> str:
    """Render a spoiler-free markdown digest ready for GitHub or recipe input."""
    min_n = int(digest.get("min_ratings_for_rate") or MIN_RATINGS_FOR_RATE)
    days = digest.get("completed_days") or []
    excluded = digest.get("excluded_days") or []
    overall = digest["overall"]

    lines: list[str] = []
    day_range = f"{days[0]}..{days[-1]} ({len(days)} completed days)" if days else "0 completed days"
    excluded_note = f"; excluded incomplete/future: {', '.join(excluded)}" if excluded else ""
    lines.append(
        f"**Completed days included (as of {digest['as_of_day']} PT):** {day_range}{excluded_note}"
    )
    lines.append(
        f"**Totals:** {overall['up']} up, {overall['down']} down "
        f"({overall['total']} ratings; {_fmt_bucket_rate(overall, min_ratings=min_n)})"
    )
    owner_grades = digest.get("owner_grades")
    if isinstance(owner_grades, Mapping):
        overall_grades = owner_grades.get("overall") or {}
        if int(overall_grades.get("rated") or 0) > 0:
            lines.append(
                f"**Owner grades (beside thumbs):** {_fmt_grade_cell(overall_grades)}"
            )
            by_game = owner_grades.get("by_game") or {}
            if isinstance(by_game, Mapping) and by_game:
                for game, cell in sorted(by_game.items()):
                    lines.append(f"- game `{game}`: {_fmt_grade_cell(cell)}")
            by_author = owner_grades.get("by_author") or {}
            if isinstance(by_author, Mapping) and by_author:
                for author, cell in sorted(by_author.items()):
                    lines.append(f"- author `{author}`: {_fmt_grade_cell(cell)}")
            by_ga = owner_grades.get("by_game_and_author") or {}
            if isinstance(by_ga, Mapping) and by_ga:
                for game, authors in sorted(by_ga.items()):
                    if isinstance(authors, Mapping):
                        for author, cell in sorted(authors.items()):
                            lines.append(
                                f"- `{game}` / `{author}`: {_fmt_grade_cell(cell)}"
                            )
    lines.append("")
    lines.append("**Thumbs-down by reason (counts):**")
    for reason in DOWN_REASONS:
        lines.append(f"- `{reason}`: {digest['by_reason'].get(reason, 0)}")
    if overall.get("unattributed_down", 0) > 0:
        lines.append(f"- unattributed `card_down`: {overall['unattributed_down']}")

    for title, key in (("topic", "by_topic"), ("kind", "by_kind"), ("step", "by_step")):
        lines.append("")
        lines.append(f"**By {title}:**")
        group = digest.get(key) or {}
        if not group:
            lines.append("- none")
            continue
        for name, bucket in group.items():
            lines.append(
                f"- `{name}`: {bucket['down']} down / {bucket['up']} up "
                f"({bucket['total']} ratings; {_fmt_bucket_rate(bucket, min_ratings=min_n)})"
            )

    lines.append("")
    lines.append("**Cards with thumbs-down (day + id only, completed days):**")
    down_cards = digest.get("down_cards") or []
    if not down_cards:
        lines.append("- none")
    else:
        for c in down_cards:
            active_reasons = [
                f"{r}={c['reasons'][r]}"
                for r in DOWN_REASONS
                if c["reasons"].get(r, 0) > 0
            ]
            reason_suffix = f" ({', '.join(active_reasons)})" if active_reasons else ""
            lines.append(
                f"- `{c['day']} {c['card_id']}` [{c['step']}/{c['kind']}/{c['topic']}]: "
                f"{c['down']} down, {c['up']} up ({c['total']} ratings; "
                f"{_fmt_bucket_rate(c, min_ratings=min_n)}){reason_suffix}"
            )

    if include_rule_map:
        lines.append("")
        lines.append("**Reason -> `backend/data/guess/writer_brief.md` mapping:**")
        lines.extend(format_reason_rule_mapping_markdown())

    return "\n".join(lines)


def _main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Digest /api/guess/admin/quality ratings.")
    parser.add_argument("--input", required=True, help="Path to saved quality JSON")
    parser.add_argument("--as-of", default=None, help="Override PT cutoff YYYY-MM-DD")
    parser.add_argument(
        "--min-ratings",
        type=int,
        default=MIN_RATINGS_FOR_RATE,
        help="Minimum ratings before printing any rate (default: 20)",
    )
    parser.add_argument(
        "--no-rule-map",
        action="store_true",
        help="Omit writer_brief rule mapping table",
    )
    args = parser.parse_args(argv)
    payload = json.loads(Path(args.input).read_text(encoding="utf-8"))
    cutoff = _parse_day(args.as_of) if args.as_of else None
    digest = summarize_guess_quality_ratings(
        payload, as_of_day=cutoff, min_ratings=args.min_ratings
    )
    print(format_digest_markdown(digest, include_rule_map=not args.no_rule_map))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
