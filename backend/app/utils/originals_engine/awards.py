"""Build a visible board of possible nominations from explicit market titles."""

from __future__ import annotations

from collections import defaultdict
from itertools import combinations
import re

from .originals_identity import norm

_NOMINATION = re.compile(
    r'Will (?:“([^”]+)”|"([^"]+)") be nominated for (Best [^?]+?) at the ([^?]+ Awards)\??',
    re.IGNORECASE,
)
_EDITION = re.compile(r"\b(?:[12]\d{3}|[1-9]\d{0,2}(?:st|nd|rd|th))\b", re.IGNORECASE)


def nomination_boards(engine, members, readable):
    """Only group explicit titles. A possible nomination is not an award result."""
    editions = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for row, subject in members:
        if (
            row.get("category") != "entertainment"
            or row.get("type") != "market"
            or row.get("status") != "open"
            or subject.get("kind") != "creative_work"
            or subject.get("basis") != "screened seed surface"
            or subject.get("role") != "title"
            or not readable(row["name"])
            or not readable(subject["label"])
        ):
            continue
        match = _NOMINATION.fullmatch(row["name"])
        if not match:
            continue
        title = match[1] or match[2]
        category, edition = match[3], match[4]
        if norm(subject["label"]) != norm(title) or len(_EDITION.findall(edition)) != 1:
            continue
        if (
            not 2 <= len(norm(category).split()) <= 11
            or re.search(
                r"\b(?:or|unless|if|without|except|nominated|either|any)\b",
                category + " " + edition,
                re.I,
            )
            or len(re.findall(r"\bbest\b", category, re.I)) != 1
            or not norm(title)
        ):
            continue
        editions[edition][subject["qid"]][norm(category)].append((category, title, row))

    for edition, by_id in sorted(editions.items()):
        by_label = defaultdict(set)
        entries = {}
        for q, groups in sorted(by_id.items()):
            labels = {title for rows in groups.values() for _, title, _ in rows}
            for label in labels:
                by_label[norm(label)].add(q)
            if len(labels) != 1 or not 2 <= len(groups) <= 20:
                continue
            if any(len(items) != 1 for items in groups.values()):
                continue
            entries[q] = (next(iter(labels)), {k: v[0] for k, v in groups.items()})
        candidates = [
            q for q, (label, _) in entries.items() if len(by_label[norm(label)]) == 1
        ]
        if len(candidates) > 150:
            engine.held["large nomination board"] += 1
            continue
        # Intersect in both directions. Each row on either board is
        # backed by two distinct markets from the same edition.
        by_pair = defaultdict(list)
        for q in candidates:
            label, records = entries[q]
            if 3 <= len(records) <= 5:
                _work(engine, edition, q, label, [records[k] for k in sorted(records)])
            for a, b in combinations(sorted(records), 2):
                left, right = records[a], records[b]
                by_pair[a, b].append((label, q, left, right))
        for pair in sorted(by_pair):
            overlap = sorted(by_pair[pair], key=lambda t: norm(t[0]))
            if len(overlap) < 3:
                continue
            headings = {(a[0], b[0]) for _, _, a, b in overlap}
            if len(headings) != 1:
                continue
            a, b = headings.pop()
            title = f"{edition} · {a} and {b}"
            shown = overlap[:5]
            _board(
                engine,
                edition,
                title,
                "works",
                len(overlap),
                [q for _, q, _, _ in shown],
                [(label, left[2], right[2]) for label, _, left, right in shown],
            )
        for a, b in combinations(candidates, 2):
            left, left_rows = entries[a]
            right, right_rows = entries[b]
            common = sorted(left_rows.keys() & right_rows.keys())
            if len(common) < 3 or any(
                left_rows[c][0] != right_rows[c][0] for c in common
            ):
                continue
            title = f"{edition} · “{left}” and “{right}”"
            _board(
                engine,
                edition,
                title,
                "categories",
                len(common),
                [a, b],
                [
                    (left_rows[c][0], left_rows[c][2], right_rows[c][2])
                    for c in common[:5]
                ],
            )


def _board(engine, edition, title, axis, total, subjects, rows):
    records = [r for _, left, right in rows for r in (left, right)]
    if len({r["ref"] for r in records}) != 2 * len(rows):
        return
    other = "work" if axis == "categories" else "category"
    engine.emit(
        "nomination.shared_" + axis,
        f"{title} · How many {axis} do these possible nomination pairs cover?",
        f"{len(rows)} {axis}",
        " · ".join(label for label, _, _ in rows),
        records,
        f"count distinct displayed {axis} with an open nomination market for each {other} in the same edition",
        detail={
            "heading": title,
            "edition": edition,
            "subjects": subjects,
            "axis": axis,
            "pairs": [
                {"label": label, "left": left["ref"], "right": right["ref"]}
                for label, left, right in rows
            ],
            "available": total,
            "shown": len(rows),
        },
        why=f"Each row pairs two possible nominations, one for each {other}.",
    )


def _work(engine, edition, subject, label, rows):
    """Keep an entire small set together, independent of other works."""
    heading = f"{edition} · “{label}”"
    if len({r["ref"] for _, _, r in rows}) != len(rows):
        return
    engine.emit(
        "nomination.one_work",
        f"{heading} · How many possible nomination categories are on this board?",
        f"{len(rows)} categories",
        " · ".join(category for category, _, _ in rows),
        [r for _, _, r in rows],
        "count distinct displayed categories with a market about the same work and edition",
        detail={
            "heading": heading,
            "edition": edition,
            "subjects": [subject],
            "axis": "categories",
            "pairs": [
                {"label": category, "left": row["ref"]} for category, _, row in rows
            ],
            "available": len(rows),
            "shown": len(rows),
        },
        why="Follow one work across possible nominations in different categories.",
    )
