"""Use title-only wording prepared offline. Neither a writer nor a search log is needed here."""

from __future__ import annotations

import gzip
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

from app.utils.search_checked_market import MAX_CHECKED_CHARS, CheckedMarket

from .normalize import compatible, normal
from .scope import Calendar, Cut, Scope, fold
from .words import TALK, family, tokens, transform

_FILE = Path(__file__).resolve().parents[3] / "data/search/title_wording_v1.jsonl.gz"
_SHA256 = "c186c13ce92e51296e93413a09f356344ec6dd5ea59b0557465abb9f4d3ae587"


def _scope(row: list) -> Scope:
    # For an indexed phrase only a count unit is needed from the remaining
    # text, to equate e.g. an integer minimum with the corresponding half cut.
    unit, dates, window, span, rate, cuts, valid = row
    return Scope(
        unit,
        tuple(Calendar(*date) for date in dates),
        window,
        span,
        rate,
        tuple(
            Cut(Decimal(n), sign, measure, relation)
            for n, sign, measure, relation in cuts
        ),
        valid,
    )


def _distance(
    forms: list[list[int]],
    requested: set[int],
    edges: set[tuple[int, int]],
    matches: dict[int, bool],
    query: Scope,
    scopes: tuple[Scope, ...],
) -> tuple[int, int, int] | None:
    """How well the nearest compatible wording fits, if all words are supported."""
    best = None
    missing = requested.copy()
    for scope_id, *seq in forms:
        if scope_id not in matches:
            matches[scope_id] = compatible(query, scopes[scope_id])
        if not matches[scope_id]:
            continue
        terms = set(seq)
        missing.difference_update(terms)
        cost = (
            len(requested - terms),
            len(terms - requested),
            len(edges.difference(zip(seq, seq[1:]))),
        )
        if best is None or cost < best:
            best = cost
    return None if missing else best


class WordingIndex:
    """Immutable after construction. Decode only rows that can cover the request."""

    def __init__(self, data: bytes):
        # First line contains shared vocabulary, scopes and inverted lists.
        # Each later line is [market ID, exact title, title scope, same, other].
        # Each wording is a scope ID followed by the ordered term IDs.
        header, *rows = gzip.decompress(data).splitlines()
        index = json.loads(header)
        if index["format"] != 1 or not rows:
            raise ValueError("Unknown or empty title wording index")
        self._rows = rows
        self._words = {term: i for i, term in enumerate(index["words"])}
        self._postings = index["postings"]
        self._scopes = tuple(map(_scope, index["scopes"]))
        self._aliases = index["aliases"]
        keys = sorted(self._aliases, key=lambda name: (-len(name), name))
        self._matcher = (
            re.compile(r"(?<!\w)(?:" + "|".join(map(re.escape, keys)) + r")(?!\w)")
            if keys
            else None
        )

    def __call__(self, text: str) -> tuple[CheckedMarket, ...]:
        if len(text) > MAX_CHECKED_CHARS:
            return ()
        value = fold(text)
        if self._matcher:
            value = self._matcher.sub(lambda m: self._aliases[m[0]], value)
        query = normal(value, datetime.now(timezone.utc).year)
        if not query.valid:
            return ()
        sequence = []
        for term in tokens(transform(query.rest)):
            if term in TALK:
                continue
            word = self._words.get(family(term))
            if word is None:
                return ()
            sequence.append(word)
        if not sequence:
            return ()

        # A passing market must cover every requested word somewhere in its
        # positive forms. The route checks open titles outside this file
        # separately, before reading the promoted response cache.
        requested = set(sequence)
        lists = sorted((self._postings[w] for w in requested), key=len)
        candidates = set(lists[0]).intersection(*lists[1:])
        edges = set(zip(sequence, sequence[1:]))
        matches: dict[int, bool] = {}
        winner = None
        for offset in candidates:
            mid, title, scope, same, other = json.loads(self._rows[offset])
            if not compatible(query, self._scopes[scope]):
                continue
            yes = _distance(same, requested, edges, matches, query, self._scopes)
            if yes is None:
                continue
            no = _distance(other, requested, edges, matches, query, self._scopes)
            if no is not None and no < yes:
                # It cannot win, but its positive coverage still vetoes a rival.
                return ()
            # Ambiguity vetoes both. A market supported only by combining
            # fragments can veto a rival, but can never win on its own.
            if winner is not None or yes[0]:
                return ()
            winner = CheckedMarket(mid, title)
        return (winner,) if winner is not None else ()


def load_lookup() -> WordingIndex:
    data = _FILE.read_bytes()
    if sha256(data).hexdigest() != _SHA256:
        raise ValueError("Title wording index checksum mismatch")
    return WordingIndex(data)
