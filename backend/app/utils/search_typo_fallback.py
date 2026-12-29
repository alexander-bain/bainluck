"""A blank Search page, one or two letters off a name we know (#14073, #1206).

``stanfrd``, ``march madnes``, ``wembanyma`` and ``mahommes`` each answered with an empty
page. Search already corrects a misspelled TEAM when its whole name is close to the typed
text and the team has games to show; a school typed without its mascot, a competition's
nickname and a person were never looked for.

WHEN IT RUNS. Only after Search has built its answer and that answer has nothing on it: no
team, no game, no market, no family, no concept. A search that found anything never reaches
this module, so it adds nothing to an ordinary search.

WHAT IT DOES. It proposes ONE corrected search, word by word:

* a run of two or three typed words that is within a letter or two of a competition's
  nickname Search knows (``march madnes`` -> ``march madness``) becomes that nickname.
  No database is asked. The nicknames are the ones Search already answers by a venue's
  wording (``cu_entity_search.TOPIC_WORDINGS``); a nickname of one word (``oscars``)
  is a known word in the next step;
* any other word of four letters or more is looked up among the words of team names and
  of the registry's names (``entity_aliases``). A word that IS one of those, or that an
  open market's title contains, is known and is never changed. An unknown word within one
  letter of a known one (two for a word of eight letters or more, and then only with the
  same first letter) becomes it. Between two candidates the nearer wins, then the one more
  names carry, then the alphabet, so the same typo is corrected the same way every day.

Search then answers the corrected text and says so (``did_you_mean``), unless that page is
empty too, in which case the first, empty answer stands.

THE BOUND. The look-up is one small statement per unknown word, in a savepoint, under a
statement timeout of ``LOOKUP_BOUND_MS``. A read that is cut off proposes nothing and costs
only itself. The registry's names are a few thousand short rows; with the optional index
(``NAMES_INDEX_SQL``, run by hand: gotcha #31) the read does not scan them.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterable, Optional, Sequence

#: Run by hand, outside a migration (CREATE INDEX CONCURRENTLY, gotcha #31). Optional:
#: without it the look-up scans ``entity_aliases``, which is a few thousand short rows.
NAMES_INDEX_SQL = (
    "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_entity_aliases_norm_trgm "
    "ON entity_aliases USING gin (alias_norm gin_trgm_ops)"
)

#: The statement timeout of one look-up, in milliseconds.
LOOKUP_BOUND_MS = 150
#: Names read per unknown word.
CANDIDATES = 200
#: pg_trgm's word similarity a name must reach to be read at all. Loose on purpose: the
#: letters decide (``pick_word``), this only keeps the read small.
WORD_SIMILARITY_FLOOR = 0.3
#: A longer search is a sentence, not a name with a slip in it.
MAX_WORDS = 6
#: A shorter word has too many neighbours one letter away ("nba", "mlb", "nhl").
MIN_WORD = 4
#: At most this many words of one search are looked up.
MAX_LOOKUPS = 3
#: From this length a word may be two letters off.
TWO_LETTERS_FROM = 8

_WORD = re.compile(r"[a-z0-9]+")


def words_of(text: str | None) -> list[str]:
    """The words of a search or a name, lower case, apostrophes closed up."""
    return _WORD.findall((text or "").casefold().replace("'", "").replace("\u2019", ""))


def letters_off(a: str, b: str, cap: int) -> int:
    """How many single slips turn ``a`` into ``b``: a letter missing, extra or wrong, or two
    neighbours swapped. Stops counting above ``cap`` and returns ``cap + 1``. Pure."""
    if a == b:
        return 0
    if abs(len(a) - len(b)) > cap:
        return cap + 1
    before: list[int] | None = None
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        new = [i] + [0] * len(b)
        for j, cb in enumerate(b, 1):
            new[j] = min(row[j] + 1, new[j - 1] + 1, row[j - 1] + (ca != cb))
            if before is not None and i > 1 and j > 1 and ca == b[j - 2] and a[i - 2] == cb:
                new[j] = min(new[j], before[j - 2] + 1)
        if min(new) > cap:
            return cap + 1
        before, row = row, new
    return row[-1] if row[-1] <= cap else cap + 1


def slips_allowed(word: str) -> int:
    """One letter for a short word, two from ``TWO_LETTERS_FROM`` letters. Pure."""
    return 2 if len(word) >= TWO_LETTERS_FROM else 1


def is_blank_page(payload: dict) -> bool:
    """Does this Search answer show a reader nothing at all? Pure.

    A page that shed a stage is not known to be empty, and one that already carries a
    correction has been answered by the older team rule.
    """
    if payload.get("degraded") or payload.get("did_you_mean"):
        return False
    shown = ("teams", "results", "futures", "futures_families", "event_concepts")
    return not any(payload.get(key) for key in shown)


def is_blank_but_for_a_correction(payload: dict) -> bool:
    """A page whose only content is the older rule's "did you mean". Pure.

    Search corrects a misspelled team to the team's own name and shows that team's games.
    Out of season there are none, and the page said "showing results for ..." above nothing.
    """
    if payload.get("degraded") or not isinstance(payload.get("did_you_mean"), str):
        return False
    shown = ("teams", "results", "futures", "futures_families", "event_concepts")
    return not any(payload.get(key) for key in shown)


def correct_nicknames(
    words: Sequence[str], nicknames: Iterable[Sequence[str]]
) -> tuple[list[str], set[int]]:
    """The words with any misspelled nickname put right, and the places that are settled.

    A place is settled when it is part of a nickname, typed right or corrected: it is not
    looked up afterwards. Longest nickname first, left to right, and a run is corrected
    only when it is within the slips its length allows and its FIRST word starts as the
    nickname's does. Pure.
    """
    out = list(words)
    settled: set[int] = set()
    ordered = sorted({tuple(n) for n in nicknames if n}, key=lambda n: (-len(n), n))
    for nickname in ordered:
        width = len(nickname)
        target = " ".join(nickname)
        for start in range(len(out) - width + 1):
            span = range(start, start + width)
            if settled & set(span):
                continue
            typed = " ".join(out[start : start + width])
            if typed != target:
                if width < 2 or typed[:1] != target[:1]:
                    continue
                if letters_off(typed, target, slips_allowed(target)) > slips_allowed(target):
                    continue
            out[start : start + width] = list(nickname)
            settled.update(span)
    return out, settled


def pick_word(word: str, names: Iterable[str]) -> Optional[str]:
    """The known word this one was meant to be, the word itself when it is known, or None.

    ``names`` are the names the look-up read. Pure.
    """
    carried = Counter(w for name in names for w in set(words_of(name)))
    if word in carried:
        return word
    allowed = slips_allowed(word)
    near: list[tuple[int, int, str]] = []
    for known, count in carried.items():
        if len(known) < MIN_WORD:
            continue
        off = letters_off(word, known, allowed)
        if off > allowed or (off == 2 and known[:1] != word[:1]):
            continue
        near.append((off, -count, known))
    return min(near)[2] if near else None


def corrected_search(
    typed: str | None,
    *,
    nicknames: Iterable[Sequence[str]],
    names_for: dict[str, Sequence[str]],
    in_a_title: Iterable[str] = (),
) -> Optional[str]:
    """The search to answer in place of ``typed``, or None. Pure.

    ``names_for`` holds, for each word that was looked up, the names read for it, and
    ``in_a_title`` the words an open market's title contains. A word that was not looked
    up is kept as typed.
    """
    words = words_of(typed)
    if not words or len(words) > MAX_WORDS:
        return None
    nicknames = [tuple(n) for n in nicknames]
    out, settled = correct_nicknames(words, nicknames)
    titled = set(in_a_title)
    # A nickname of one word ("oscars") is a known word like any name's.
    one_word = [n[0] for n in nicknames if len(n) == 1]
    for at, word in enumerate(out):
        if at in settled or word in titled or word not in names_for:
            continue
        meant = pick_word(word, [*names_for[word], *one_word])
        if meant is not None:
            out[at] = meant
    return " ".join(out) if out != words else None


def words_to_look_up(
    typed: str | None, *, nicknames: Iterable[Sequence[str]], skip: Iterable[str] = ()
) -> list[str]:
    """The words of this search worth one look-up each, in order. Pure.

    Not a word of a nickname (typed right or just corrected), not a number, not one of the
    words Search itself sets aside (``skip``: "who", "will", "odds", ...), and not shorter
    than ``MIN_WORD``.
    """
    words = words_of(typed)
    if not words or len(words) > MAX_WORDS:
        return []
    out, settled = correct_nicknames(words, nicknames)
    skipped = {s.casefold() for s in skip}
    picked: list[str] = []
    for at, word in enumerate(out):
        if at in settled or len(word) < MIN_WORD or word.isdigit() or word in skipped:
            continue
        if word not in picked:
            picked.append(word)
    return picked[:MAX_LOOKUPS]


#: One unknown word: the registry's names and the team names that hold a word like it,
#: nearest first, and whether any open market's title contains the word as typed. Always
#: at least one row (``name`` is NULL when no name is near), so "no name" and "no answer"
#: are never the same shape (gotcha #53).
#: ``%>`` is pg_trgm's "the right side is similar to a word of the left": the name is on
#: the left so a trigram index on it can serve the read. Its floor is set for the
#: statement's own savepoint (``WORD_FLOOR_SQL``), which is rolled back after the read.
NAMES_SQL = """
SELECT near.name, titled.in_title
FROM (
    SELECT EXISTS (
        SELECT 1 FROM futures_markets
        WHERE status = 'open' AND name ILIKE :contains
    ) AS in_title
) titled
LEFT JOIN LATERAL (
    SELECT name, max(sim) AS sim FROM (
        SELECT alias_norm AS name, word_similarity(:word, alias_norm) AS sim
        FROM entity_aliases
        WHERE alias_norm %> :word
        UNION ALL
        SELECT lower(name) AS name, word_similarity(:word, name) AS sim
        FROM teams
        WHERE name %> :word
    ) both_tables
    GROUP BY name
    ORDER BY max(sim) DESC, name
    LIMIT :limit
) near ON true
"""

#: The floor ``%>`` reads with. A constant of this module, never a caller's value.
WORD_FLOOR_SQL = f"SET LOCAL pg_trgm.word_similarity_threshold = {WORD_SIMILARITY_FLOOR}"


def like_contains(word: str) -> str:
    """``%word%`` with LIKE's own marks escaped. Words here are letters and digits only."""
    return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
