"""Offline helpers for the same model as the nightly server comparison."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path
import re
import sys
import unicodedata
from typing import Iterable, Mapping, Sequence

# The standalone offline command is also run outside the backend.
if str(Path(__file__).resolve().parents[2] / "backend") not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))

from app.utils.fun_rank import (  # noqa: E402,F401
    FIELDS,
    GRADES,
    MARGIN,
    MIN_EVALUATION,
    MIN_SUBJECTS,
    VARIANTS,
    Features,
    Market,
    Model,
    dot,
    embedding,
    fingerprint,
    fit,
    normalized,
    practice,
    preferences,
    sigmoid,
)


def uncertain(
    model: Model,
    rows: Iterable[Market],
    limit: int = 60,
    *,
    answered: Mapping[str, set[str]] | None = None,
) -> list[list[str]]:
    """Find distinct pairs nearest a fifty-fifty preference without all-pairs search."""
    if limit < 1:
        raise ValueError("Invalid pair budget")
    values = [
        (dot(model.weights, r.vector(model.variant, model.fields)), r.key, r)
        for r in rows
    ]
    if len({k for _, k, _ in values}) != len(values):
        raise ValueError("Duplicate key")
    values.sort(key=lambda v: (v[0], v[1]))
    # Index the sorted positions by exclusion reason. A long run of variants
    # must not consume all six neighbors or require a full scan per market.
    positions = {key: i for i, (_, key, _) in enumerate(values)}
    tokens = []
    excluded: dict[str, int] = defaultdict(int)
    for i, (_, _, row) in enumerate(values):
        identities = row.identities()
        if subject := _subject_key(row.subject):
            identities.add("subject:" + subject)
        tokens.append(identities)
        for identity in identities:
            excluded[identity] |= 1 << i

    candidates = []
    later = (1 << len(values)) - 1
    for j, (score, a, _) in enumerate(values):
        later &= ~(1 << j)
        eligible = later
        for identity in tokens[j]:
            eligible &= ~excluded[identity]
        for key in answered.get(a, ()) if answered else ():
            if key in positions:
                eligible &= ~(1 << positions[key])
        for _ in range(6):
            if not eligible:
                break
            # The lowest remaining bit is the nearest eligible higher index.
            bit = eligible & -eligible
            eligible ^= bit
            other, b, _ = values[bit.bit_length() - 1]
            candidates.append((other - score, a, b))
    taken = set()
    result = []
    for _, a, b in sorted(candidates):
        if a in taken or b in taken:
            continue
        result.append([a, b])
        taken.update((a, b))
        if len(result) >= limit:
            break
    return result


# Unicode DerivedCoreProperties.txt, Default_Ignorable_Code_Point, plus
# BRAILLE PATTERN BLANK. Remove before composing so marks still attach.
_IGNORABLE = re.compile(
    r"[\u00ad\u034f\u061c\u115f-\u1160\u17b4-\u17b5\u180b-\u180f"
    r"\u200b-\u200f\u202a-\u202e\u2060-\u206f\u2800\u3164"
    r"\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufff8\U0001bca0-\U0001bca3"
    r"\U0001d173-\U0001d17a\U000e0000-\U000e0fff]"
)


def _visible_text(value: str) -> str:
    visible = "".join(
        ch
        for ch in _IGNORABLE.sub("", value)
        if ch.isspace() or unicodedata.category(ch) not in {"Cf", "Cc"}
    )
    return " ".join(unicodedata.normalize("NFKC", visible).casefold().split())


def _subject_key(value: object) -> str:
    """Count visible subject identities without changing the source records."""
    if not isinstance(value, str):
        return ""
    text = _visible_text(value)
    # A mark alone cannot identify a subject. Keep diacritics on actual names.
    return (
        text
        if any(ch.isalnum() or unicodedata.category(ch).startswith("S") for ch in text)
        else ""
    )


def totals(
    ordered: Sequence[str], grades: Mapping[str, str], subjects: Mapping[str, str]
) -> dict[str, int]:
    if (
        len(ordered) < 20
        or set(ordered) != set(grades)
        or len(ordered) != len(grades)
        or not set(grades.values()) <= GRADES
        or not all(practice(k) for k in grades)
    ):
        raise ValueError("Incomplete or unsafe evaluation")
    top = ordered[:20]
    distinct_subjects = {name for k in top if (name := _subject_key(subjects.get(k)))}
    return dict(
        great_20=sum(grades[k] == "great" for k in top),
        great_or_keep_20=sum(grades[k] in {"great", "keep"} for k in top),
        subjects_20=len(distinct_subjects),
        great=sum(v == "great" for v in grades.values()),
        judgments=len(grades),
    )


def wins(old: Mapping[str, int], new: Mapping[str, int]) -> bool:
    return (
        old["judgments"] == new["judgments"] >= MIN_EVALUATION
        and old["great"] == new["great"]
        and new["great_20"] >= old["great_20"] + MARGIN
        and new["great_or_keep_20"] >= old["great_or_keep_20"]
        and new["subjects_20"] >= max(MIN_SUBJECTS, old["subjects_20"])
    )


def format_counts(
    rows: Iterable[dict], themes: Mapping[str, str]
) -> dict[str, dict[str, int]]:
    """Measure how presentation helps each family, keeping weak-member evidence apart."""
    result = defaultdict(Counter)
    for note in preferences(rows)[1]:
        tags = {themes.get(k) for k in note["members"]}
        family = (
            "pair"
            if len(note["members"]) == 2
            else next(iter(tags)) if len(tags) == 1 and None not in tags else None
        )
        if not family:
            continue
        counts = result[family]
        counts[note["preference"]] += 1
        counts["attempts"] += 1
        counts["with_omission"] += int(bool(note["omitted"]))
    return {k: dict(v) for k, v in sorted(result.items())}
