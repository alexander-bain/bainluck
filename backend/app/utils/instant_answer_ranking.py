"""Pure shadow reranker for a bounded page of already-admitted search hits.

Callers supply trusted entity names and canonical event/ladder keys. Lexical
similarity never merges entities. Each family contributes at most one immediate answer.
"""

from __future__ import annotations

import math
import unicodedata
from dataclasses import dataclass
from datetime import datetime

# Whole nicknames, not substring replacements. Other aliases can travel on
# the individual hit, e.g. verified person and city names from the result set.
_SHORT = {
    "niners": "san francisco 49ers",
    "dubs": "golden state warriors",
    "wolves": "minnesota timberwolves",
    "bama": "alabama crimson tide",
    "ucl": "uefa champions league",
    "wemby": "victor wembanyama",
    "gta 6": "grand theft auto vi",
    "gta vi": "grand theft auto vi",
    "fed cut": "federal reserve rate cut",
    "oscars": "academy awards",
}


@dataclass(frozen=True)
class Candidate:
    key: str
    name: str
    status: str
    volume: float
    sources: int
    entities: tuple[str, ...] = ()
    event: str = ""
    twin: str = ""
    expires: datetime | None = None
    year: int | None = None


def _words(s):
    text = unicodedata.normalize("NFKD", s.casefold())
    return "".join(
        c if c.isalnum() else " " for c in text if not unicodedata.combining(c)
    ).split()


def _one_edit(a, b):
    """Levenshtein at most one with O(length) work and no matrix."""
    if abs(len(a) - len(b)) > 1 or not a.isalpha() or not b.isalpha():
        return False
    if len(a) > len(b):
        a, b = b, a
    for i, ch in enumerate(a):
        if ch != b[i]:
            return a[i + int(len(a) == len(b)) :] == b[i + 1 :]
    return True


def _match(terms, c) -> tuple[int, int, int, int] | None:
    names = [_words(v) for v in c.entities]
    title = _words(c.name)
    words = set(title).union(*names)
    entity = set().union(*names)
    strength = []
    for i, t in enumerate(terms):
        if t in words:
            strength.append(4 if t in entity else 3)
        elif (
            i == len(terms) - 1
            and 3 <= len(t) <= 4
            and not t.isdigit()
            and any(v.startswith(t) for v in entity)
        ):
            strength.append(2)
        elif 5 <= len(t) <= 32 and any(_one_edit(t, v) for v in entity if len(v) >= 5):
            strength.append(1)
        else:
            return None
    return min(strength), int(terms == title), int(terms in names), sum(strength)


def _active(c, now):
    if c.expires is not None and c.expires.utcoffset() is None:
        raise ValueError("expiry must have an offset")
    return c.status.casefold() in {
        "active",
        "open",
        "live",
        "in_play",
        "scheduled",
    } and (c.expires is None or c.expires > now)


def rank_instant_answers(query: str, candidates, *, now: datetime):
    """Return the retained hits in order. An empty list means no answer.

    Year intent is explicit. Expiry is checked at the supplied search clock.
    Only known open inventory receives the active boost.
    """
    if now.utcoffset() is None:
        raise ValueError("search clock must have an offset")
    tokens = _words(query)
    if not tokens or len(tokens) > 16 or any(len(t) > 64 for t in tokens):
        return []
    years = {
        int(t)
        for t in tokens
        if len(t) == 4 and t.isdecimal() and 1900 <= int(t) <= now.year + 20
    }
    if len(years) > 1:
        return []
    year = next(iter(years), None)
    terms = [t for t in tokens if t != str(year)] if year else tokens
    if not terms:
        return []
    expanded = []
    i = 0
    while i < len(terms):
        pair = " ".join(terms[i : i + 2])
        if i + 1 < len(terms) and pair in _SHORT:
            expanded.extend(_SHORT[pair].split())
            i += 2
        else:
            expanded.extend(_SHORT.get(terms[i], terms[i]).split())
            i += 1
    candidates = list(candidates)
    seen = set()
    ranked = []
    for c in candidates:
        if (
            not c.key
            or c.key in seen
            or not math.isfinite(c.volume)
            or c.volume < 0
            or type(c.sources) is not int
            or c.sources < 0
        ):
            raise ValueError("ambiguous hit or invalid salience")
        seen.add(c.key)
        if year and (
            c.year != year if c.year is not None else str(year) not in _words(c.name)
        ):
            continue
        score = _match(terms, c)
        if expanded != terms:
            alias_score = _match(expanded, c)
            if alias_score is not None and (score is None or alias_score > score):
                score = alias_score
        if score is None:
            continue
        salience = math.log1p(c.volume) + 0.7 * math.log1p(c.sources)
        ranked.append(((int(_active(c, now)), *score, salience), c))
    # Stable sort so a source permutation cannot change a tie.
    ranked.sort(key=lambda v: v[1].key)
    ranked.sort(key=lambda v: v[0], reverse=True)
    # Close both kinds of duplicate edges before choosing representatives.
    # A cross-venue twin can connect otherwise distinct event families.
    parents = {}

    def root(k):
        parents.setdefault(k, k)
        while parents[k] != k:
            parents[k] = parents[parents[k]]
            k = parents[k]
        return k

    for c in candidates:
        for kind, value in (("event", c.event), ("twin", c.twin)):
            if value and value.strip():
                parents[root((kind, value))] = root(("key", c.key))
    heads, used = [], set()
    for score, c in ranked:
        group = root(("key", c.key))
        if group in used:
            continue
        heads.append(c)
        used.add(group)
    return heads
