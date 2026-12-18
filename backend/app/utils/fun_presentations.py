"""Make a play format from a common action, retaining each member's own terms.

This is a preference ballot. It never resolves a game or claims that these are
all options. It does not infer which event will occur first from marginal chances.
"""

from __future__ import annotations
import hashlib
import re
from collections import defaultdict
from typing import Sequence, Protocol, TypeVar


class Item(Protocol):
    @property
    def key(self) -> str:
        """Stable market identifier used to exclude answered groups."""

    @property
    def topic(self) -> str:
        """Catalog topic, or an empty string if unknown."""

    def proposition(self) -> bool:
        """True if one proposition could have a single chance."""

    @property
    def title(self) -> str:
        """Full proposition with its own terms and dates."""


T = TypeVar("T", bound=Item)


# A family describes the shared event. Its members may have different terms.
def family(m: Item) -> str:
    t = m.title.casefold().strip()
    if re.search(
        r"^(?:who|which|what|when|how|where)\b|\b(?:versus|or)\b|\bvs\.?\s", t
    ):
        return ""
    if m.topic in {"entertainment", "film", "movies", "culture"} and re.search(
        r"\b(?:delayed|postponed|pushed back)\b", t
    ):
        return "delays"
    if m.topic in {"entertainment", "people", "culture"} and re.search(
        r".+\s(?:and|&)\s.+\bengaged\b", t
    ):
        return "engagements"
    if re.search(r"\b(?:conjecture|hypothesis|theorem)\b", t) and re.search(
        r"\b(?:solv\w*|prov\w*|proof|resolv\w*)\b", t
    ):
        if re.search(r"\b(?:ai|artificial intelligence)\b", t) and not re.search(
            r"\b(?:without|excluding|no)\s+(?:an? )?ai\b", t
        ):
            return "ai_math"
        return "math"
    # Discover other repeated action templates across distinct subjects.
    match = re.search(
        r"^will (.{2,85}?) ((?:win|break|release|become|reach|join|launch|pass|appear in|be nominated for)\s+.{4,90})",
        t,
    )
    if not match or not m.topic:
        return ""
    action = re.split(r"\b(?:by|before|during|after)\b", match[2], maxsplit=1)[0]
    words = re.findall(r"[a-z]{3,}", action)
    return m.topic + ":" + " ".join(words) if len(words) >= 2 else ""


def _signature(t: str, legacy: bool = False) -> str:
    # Multiple deadlines and numeric ladders for one proposition are not a lineup.
    stem = re.split(
        r"\b(?:by|before|during|after|in\s+\d{4})\b", t.lower(), maxsplit=1
    )[0]
    if not legacy:
        # Preserve names like "June Bay". A month standing alone is a
        # deadline only at the end, not in the middle of a subject.
        stem = re.split(
            r"\b(?:until|beyond|past|through|no later than|as of|prior to)\b|"
            r"\b(?:in\s+)?(?:january|february|march|april|may|june|july|august|"
            r"september|october|november|december|spring|summer|fall|autumn|winter)"
            r"\b(?:\s+\d{1,4})?[?.!\s]*$",
            stem,
            maxsplit=1,
        )[0]
    return " ".join(re.findall(r"[^\W\d_]+", stem))


def lineups(
    day: str, rows: Sequence[T], previous: set[tuple[str, ...]], legacy: bool = False
) -> list[tuple[T, ...]]:
    pools: dict[str, dict[str, T]] = defaultdict(dict)

    def rank(k: str) -> bytes:
        return hashlib.sha256((day + "|set|" + k).encode()).digest()

    for m in sorted(rows, key=lambda x: rank(x.key)):
        if not legacy and (not m.proposition() or len(m.title.split()) < 3):
            continue
        f = family(m)
        sig = _signature(m.title, legacy)
        if f and sig:
            pools[f].setdefault(sig, m)
    out = []
    for f in sorted(pools, key=rank):
        ordered = list(pools[f].values())
        if len(ordered) < 3:
            continue
        for j in range(len(ordered)):
            members = tuple((ordered[j:] + ordered[:j])[:4])
            if tuple(sorted(m.key for m in members)) not in previous:
                out.append(members)
                break
    return out
