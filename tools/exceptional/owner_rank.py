"""Offline owner inbox model. No player or product-flag path calls this module.

Binary Great labels and decisive comparisons teach different losses. A preference
for an entire group never becomes a vote for its individual members. Every market
that contributed to a fit is excluded from a future comparison of two models.
"""

from __future__ import annotations

import hashlib
import itertools
import math
import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from typing import Iterable, Mapping, Sequence

FIELDS = (
    "familiarity",
    "surprise",
    "conversation",
    "intuition",
    "stakes",
    "novelty",
    "curiosity",
    "specificity",
)
GRADES = {"great", "keep", "dull", "fix", "drop"}
VARIANTS = ("text", "traits", "joint", "context", "chance")
MIN_EVALUATION = 100
MARGIN = 2
MIN_SUBJECTS = 16
Features = dict[str, float]


def fingerprint(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def practice(key: str) -> bool:
    return bool(
        isinstance(key, str)
        and re.fullmatch(r"fun:[a-z0-9_-]+:[a-zA-Z0-9_.:-]+", key)
        and fingerprint(key)[0] not in "0123"
    )


def normalized(text: str) -> str:
    return " ".join(re.findall(r"\w+", unicodedata.normalize("NFKC", text).casefold()))


def embedding(text: str) -> Features:
    """Signed hashing of word, phrase and character features. No fitted vocabulary."""
    words = normalized(text).split()
    if not words:
        return {}
    tokens = ["w:" + w for w in words] + [
        "b:" + a + " " + b for a, b in zip(words, words[1:])
    ]
    chars = ["s:" + word[i : i + 4] for word in words for i in range(len(word) - 3)]
    result: Features = defaultdict(float)
    for term in sorted(set(tokens + chars)):
        ident = int(fingerprint(term)[:8], 16)
        result[str(ident % 8192)] += (1 if ident & 8192 else -1) * (
            0.5 if term.startswith("s:") else 1
        )
    length = math.sqrt(sum(x * x for x in result.values())) or 1
    return {k: v / length for k, v in result.items() if v}


@dataclass(frozen=True)
class Market:
    key: str
    title: str
    subject: str
    traits: Mapping[str, int]
    outcomes: tuple[str, ...] = ()
    chance: float | None = None
    rules: str = ""
    family: str = ""

    def __post_init__(self):
        if not practice(self.key) or not normalized(self.title):
            raise ValueError("Invalid practice record")
        if set(self.traits) - set(FIELDS) or any(
            type(x) is not int or x not in (0, 1) for x in self.traits.values()
        ):
            raise ValueError("Invalid trait")
        if self.chance is not None and (
            type(self.chance) not in (float, int) or not 0 < self.chance < 1
        ):
            raise ValueError("Invalid chance")

    def identities(self) -> set[str]:
        # Identity, exact title and any verified underlying event travel together.
        out = {"key:" + self.key, "title:" + normalized(self.title)}
        if self.family:
            out.add("family:" + self.family)
        return out

    def vector(self, variant: str, fields: Sequence[str]) -> Features:
        if variant not in VARIANTS:
            raise ValueError("Unknown model")
        v: Features = {}
        if variant != "traits":
            v.update({"t" + k: 2.5 * x for k, x in embedding(self.title).items()})
        if variant != "text":
            if set(self.traits) != set(fields) or not fields:
                raise ValueError("Need the same admitted fields")
            for k in fields:
                v[k] = self.traits[k] - 0.5
            for a, b in itertools.combinations(fields, 2):
                v[a + "+" + b] = v[a] * v[b]
        if variant in ("context", "chance"):
            for prefix, t in [("o", " ".join(self.outcomes)), ("r", self.rules)]:
                v.update({prefix + k: 1.25 * x for k, x in embedding(t).items()})
        if variant == "chance":
            if self.chance is None:
                raise ValueError("Need an explicit chance")
            v.update({"p": self.chance - 0.5, "edge": abs(self.chance - 0.5) - 0.25})
        return v


def sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-40.0, min(40.0, z))))


def dot(w: Mapping[str, float], v: Features) -> float:
    return sum(w.get(k, 0.0) * x for k, x in v.items())


@dataclass(frozen=True)
class Model:
    variant: str
    fields: tuple[str, ...]
    weights: Features
    seen: frozenset[str]

    def score(self, market: Market) -> float:
        return sigmoid(
            self.weights["intercept"]
            + dot(self.weights, market.vector(self.variant, self.fields))
        )

    def order(self, catalog: Iterable[Market], *, fresh: bool = True) -> list[str]:
        rows = list(catalog)
        if len(set(x.key for x in rows)) != len(rows):
            raise ValueError("Duplicate catalog key")
        if fresh and any(x.identities() & self.seen for x in rows):
            raise ValueError("Previously used market or event")
        return [
            x.key
            for x in sorted(rows, key=lambda x: (-self.score(x), fingerprint(x.key)))
        ]


def preferences(rows: Iterable[dict]) -> tuple[list[tuple[str, str]], list[dict]]:
    """Return preferred/other keys and separate format notes. Drop repeat checks."""
    pairs = []
    formats = []
    seen = set()
    for row in rows:
        item = row["item_key"]
        if not item or item in seen:
            raise ValueError("Repeated comparison ID")
        seen.add(item)
        left, right = row["left_keys"], row["right_keys"]
        if not all(
            isinstance(s, list)
            and 1 <= len(s) <= 5
            and all(practice(k) for k in s)
            and len(s) == len(set(s))
            for s in (left, right)
        ):
            raise ValueError("Malformed comparison")
        answer = row["answer"]
        if answer not in {"left", "right", "both", "neither"}:
            raise ValueError("Invalid choice")
        omit = row.get("comparison_omit")
        if row.get("repeat_of") is not None:
            continue
        if row["kind"] == "market":
            if len(left) != 1 or len(right) != 1 or left == right or omit is not None:
                raise ValueError("Expected two separate markets")
            if answer in {"left", "right"}:
                pairs.append(
                    (left[0], right[0]) if answer == "left" else (right[0], left[0])
                )
        elif row["kind"] == "presentation":
            single, group = sorted((left, right), key=len)
            if len(single) != 1 or single[0] not in group or len(group) < 2:
                raise ValueError("Missing common anchor")
            if omit is not None and (
                type(omit) is not int or len(group) < 3 or not 1 <= omit <= len(group)
            ):
                raise ValueError("Invalid member")
            selected = "left" if left == group else "right"
            formats.append(
                dict(
                    members=group,
                    anchor=single[0],
                    omitted=group[omit - 1] if omit else None,
                    preference=(
                        answer
                        if answer in {"both", "neither"}
                        else "group" if answer == selected else "single"
                    ),
                )
            )
        else:
            raise ValueError("Invalid kind")
    return sorted(pairs), formats


def fit(
    catalog: Mapping[str, Market],
    grades: Mapping[str, str],
    rows: Iterable[dict] = (),
    *,
    variant: str = "joint",
) -> Model:
    """L2-regularized logistic regression with an additional pairwise logistic loss."""
    if not grades or not set(grades.values()) <= GRADES or variant not in VARIANTS:
        raise ValueError("Invalid training grades")
    pairs, _ = preferences(rows)
    used = set(grades) | {k for pair in pairs for k in pair}
    if any(k not in catalog or k != catalog[k].key or not practice(k) for k in used):
        raise ValueError("Unresolved comparison or grade")
    fields = tuple(k for k in FIELDS if k in catalog[min(used)].traits)
    vectors = {k: catalog[k].vector(variant, fields) for k in sorted(used)}
    seen = frozenset(i for k in used for i in catalog[k].identities())
    examples = [
        ({**vectors[k], "intercept": 1.0}, float(grades[k] == "great"))
        for k in sorted(grades)
    ]
    for a, b in pairs:
        if catalog[a].identities() & catalog[b].identities():
            continue
        v = dict(vectors[a])
        for k, x in vectors[b].items():
            v[k] = v.get(k, 0.0) - x
        examples.append((v, 1.0))
    n = len(examples)
    w: Features = {
        "intercept": math.log(
            (1 + list(grades.values()).count("great"))
            / (1 + sum(x != "great" for x in grades.values()))
        )
    }
    for _ in range(60):
        grad: Features = defaultdict(float)
        for v, y in examples:
            delta = y - sigmoid(dot(w, v))
            for k, x in v.items():
                grad[k] += delta * x
        for k, g in grad.items():
            penalty = 0.0 if k == "intercept" else 0.04 * w.get(k, 0.0)
            w[k] = w.get(k, 0.0) + 0.35 * (g / n - penalty)
    return Model(variant, fields, w, seen)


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
