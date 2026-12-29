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

THE BOUND. A word is looked up by four small reads, each in its own savepoint under a
statement timeout of ``LOOKUP_BOUND_MS``, and each one fails alone (#16893):

* is the word in an open market's title (``TITLED_SQL``);
* the team names and the option names of open markets that hold a word like it
  (``NAMES_SQL``): both tables carry a trigram index in every database;
* the registry's names that BEGIN with the word's first letter and hold a word like it
  (``ALIAS_NAMES_BY_LETTER_SQL``): a range of the table's ordinary index on the name;
* the registry's names that hold a word like it anywhere (``ALIAS_NAMES_SQL``).
  ``entity_aliases`` has no trigram index unless ``NAMES_INDEX_SQL`` was run by hand
  (gotcha #31), and without one this read scans the table: a few thousand names when it
  was written, many times that since the registry was loaded.

One statement used to ask for all of it. In production it was cancelled at its bound
eight times in the nightly check of the night #16893 was filed, when seven misspelled
searches kept their empty page, and with it went what the other tables and the
nicknames already knew. On a registry of 200,000 made-up names the scan of the registry
alone takes more than twice the bound. Now a read that is cut off costs only itself. What
the others read still corrects the word, a nickname needs no read, and a read that was
cut off is not asked again for the next word of the same search.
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


def holds_word(word: str, names: Iterable[str]) -> bool:
    """One of these names carries the word itself, whole. Pure."""
    return any(word in words_of(name) for name in names)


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
    up is kept as typed. So is a word whose title read gave no answer: the caller puts it
    in ``in_a_title``, because it is not known to be in no title. A word whose name reads
    gave no answer has no names (``[]``) and can still be a one-word nickname.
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


#: Is the word, as typed, in an open market's title? One row, always.
TITLED_SQL = """
SELECT EXISTS (
    SELECT 1 FROM futures_markets
    WHERE status = 'open' AND name ILIKE :contains
) AS in_title
"""

#: The team names and the option names of open markets that hold a word like this one,
#: nearest first. Both tables carry a trigram index from their own migrations
#: (``ix_teams_name_trgm``, ``ix_open_futures_outcomes_name_trgm``), so the read never
#: scans either. ``open_futures_outcomes`` is read here for SPELLINGS only: a name that
#: went stale there proposes a search that Search then answers itself, and an empty
#: answer leaves the first one standing, so this read needs none of that copy's
#: reader guards (``app.utils.open_futures_outcomes``).
#: ``%>`` is pg_trgm's "the right side is similar to a word of the left": the name is on
#: the left so a trigram index on it can serve the read. Its floor is set for the read's
#: own savepoint (``READ_SETTINGS_SQL``), which is rolled back after the read.
NAMES_SQL = """
SELECT name FROM (
    SELECT lower(name) AS name, word_similarity(:word, name) AS sim
    FROM teams
    WHERE name %> :word
    UNION ALL
    SELECT lower(name) AS name, word_similarity(:word, name) AS sim
    FROM open_futures_outcomes
    WHERE name %> :word
) both_tables
GROUP BY name
ORDER BY max(sim) DESC, name
LIMIT :limit
"""

#: The registry's names that begin with the word's first letter and hold a word like it,
#: nearest first. A range of ``ix_entity_aliases_alias_norm``, the table's ordinary index
#: on the name, so it reads one letter's names and never the table: a name typed alone
#: ("gramys") is found here whether or not the read below can finish.
ALIAS_NAMES_BY_LETTER_SQL = """
SELECT alias_norm AS name
FROM entity_aliases
WHERE alias_norm >= :first AND alias_norm < :after AND alias_norm %> :word
GROUP BY alias_norm
ORDER BY max(word_similarity(:word, alias_norm)) DESC, alias_norm
LIMIT :limit
"""

#: The registry's names that hold a word like this one anywhere, nearest first. The only
#: read of the four that may have no index to use (``NAMES_INDEX_SQL``); it is asked last,
#: and not at all for a word the names above already hold.
ALIAS_NAMES_SQL = """
SELECT alias_norm AS name
FROM entity_aliases
WHERE alias_norm %> :word
GROUP BY alias_norm
ORDER BY max(word_similarity(:word, alias_norm)) DESC, alias_norm
LIMIT :limit
"""

#: The four reads of one word, in the order they are asked, by the name each is logged
#: under when it is shed, cut off or fails (``search_partial_part part=...``).
READ_TITLED = "typo_titles"
READ_NAMES = "typo_names"
READ_ALIAS_NAMES_BY_LETTER = "typo_alias_names_by_letter"
READ_ALIAS_NAMES = "typo_alias_names"

#: Set for each read's own savepoint and rolled back with it. Constants of this module,
#: never a caller's value.
#: * the floor ``%>`` reads with;
#: * a plan made for the word in hand. A prepared statement may be given one plan for
#:   every word, and for ``TITLED_SQL`` that plan walks every open market when the word
#:   is in none of them, which is the case for every misspelled word.
READ_SETTINGS_SQL = (
    f"SET LOCAL pg_trgm.word_similarity_threshold = {WORD_SIMILARITY_FLOOR}",
    "SET LOCAL plan_cache_mode = force_custom_plan",
)


def letter_range(word: str) -> tuple[str, str]:
    """The names that begin with this word's first letter: from it, up to what follows it.

    Words here are lower-case letters and digits (``words_of``). After "z" comes no letter,
    so its range ends at a run of them, which no name begins with.
    """
    first = word[:1]
    if first == "z":
        return first, "z" * 16
    if first == "9":
        return first, "a"
    return first, chr(ord(first) + 1)


def like_contains(word: str) -> str:
    """``%word%`` with LIKE's own marks escaped. Words here are letters and digits only."""
    return "%" + word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
