"""Search by the thing a market is about, not only by the words in its title (#13897, #14073).

Search finds a market by its title and, when the title matches leave room, by the
text of its options. The content-understanding work has since tied open markets to
the people, teams, companies, places, competitions and works they name (#13903).
This module turns those ties into Search rows: "rory mcilroy masters" reaches the
Masters board that lists him, and "fda" reaches a title that spells the agency out.

ONE CALLER. ``routes/search.py`` calls :func:`fill_page` once, after the page is
finished, and then :func:`fill_page_by_words` if a slot is still free. Both seat rows
through :func:`offer_rows`, so a row the page sends away gives its slot to the next.
The route then gives the whole page one order (``search_salience_rerank``), and each
row added here goes into it with how it was found (:attr:`EntityHit.provenance`): a
tied title may rise over a side market the words found. That order is the route's.
Nothing in this module moves a row the page holds.

THE READ (:func:`find_entity_markets`). One statement, four steps:

1. Every run of consecutive words in the query is tried as a name
   (:func:`names_to_try`), against ``entity_aliases.alias_norm``. Only an entity's own
   name or a name the catalog loader wrote counts: the older ``source_name`` rows
   carry other clubs' names (one holds "Texas" for Purdue).
2. An entity loaded with ``no_alias`` (a country whose only name belongs to a team
   row) has no name to find there, so it is found by the name it is shown with.
3. Only an entity with a public id counts, because only those can carry ties. A name
   inside a longer known name is not a second mention: "boston celtics" is the team,
   never the city and a word. Names side by side ("rory mcilroy us open") both count.
4. Their open markets come from ``market_metadata -> 'cu_entity_links'``. Every typed
   word is answered for: the tie answers for the name, and each of the other words
   must start a word of the market's title. A phrase people use for a competition
   ("march madness") is answered by the title's own wording for it ("College
   Basketball", "NCAA Tournament"): :data:`TOPIC_WORDINGS`.

THE BOUND. The statement runs in its own savepoint under its own
``statement_timeout`` (:data:`ENTITY_SEARCH_BUDGET_MS`), with the database's
just-in-time compiler off: compiling alone can cost more than the bound. Over it the
read is cancelled, the page keeps what it had, and the state says
``budget_exceeded``. Both settings are put back on every path.

🔴 IT NEEDS AN INDEX THAT DOES NOT EXIST YET: :data:`ENTITY_LINKS_INDEX_SQL`. Without
it the read is a scan of every open market, so it always hits the bound and adds
nothing. That is safe and useless. Building it is a hand-run step (gotcha #31).

THE ORDER, from #14073's reviews, and what each function promises:

* A market the page already holds is never moved by these functions, and never dropped
  or added twice. New rows only fill slots the page has left (:func:`append_entity_rows`).
* Among the new rows a title match comes before an option-only match, always, even
  when the title still has a blank ("above ___") in it (:func:`rank_hits`).
* Inside one group: the full competition before a conference, division or preseason
  slice of it, a main league before its cousin (NBA, then WNBA), a clean title
  before one with a blank, then market tier, volume and id. The order is total, so
  the same rows always come out the same way.
* When the search also names a topic by its nickname ("march madness"), the topic's own
  boards come before the rest of the sport, and one day's slice of it comes last
  (:func:`_topic_order`). A search with no such phrase is ordered as it was.
* A route may also hand in markets it found by words alone, for a name the registry does
  not hold (:func:`fill_page_by_words`). They rank after every tied market.

A SECOND, SMALLER READ (:func:`named_entities`) answers a different thing for a card
already on the page: which of the things tied to its options the search names, and under
which names, so the card can lead with that option (``search_matched_outcome``).
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import asdict, dataclass
from typing import Any, TypeVar

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.entity_registry import normalize_alias
from app.utils.db_cancellation import is_query_canceled
from app.utils.futures_liveness import ENTITY_LINKS_METADATA_KEY
from app.utils.market_label_normalization import rewrite_venue_league_vocabulary
from app.utils.search_winner_first import CHAMPION_BOARD_WORDINGS
from app.utils.search_instant_page import (
    _LEAGUE_FULL_PHRASES,
    _LEAGUE_SUPERSETS,
    _MATCHUP_CONNECTORS,
    _QUERY_PHRASE_ALIASES,
    _SCOPE_QUALIFIERS,
    _SEARCH_SCAFFOLDING,
    _SEARCH_TERM_SYNONYMS,
    _is_template_fragment,
)

logger = logging.getLogger(__name__)

T = TypeVar("T")

ENTITY_SEARCH_BUDGET_MS = 15
MAX_QUERY_WORDS = 8  # a longer query is a sentence, not a name and a topic
MAX_NAME_WORDS = 6
MAX_OTHER_WORDS = 3  # words of the query outside the name that a title must hold
MAX_ENTITIES = 8  # things read for one query, the longest names first
SPARE_ROWS = 10  # rows read past the free slots, for the ones the page refuses

# How a market was matched. The first two are title matches; the reviewers' rule is
# that neither may ever fall behind the third.
TITLE_MATCH = "title_match"  # the title holds the words that were typed
TITLE_ENTITY_MATCH = "title_entity_match"  # the title names the same thing another way
OPTION_ENTITY_MATCH = "option_entity_match"  # only one of the options names it
OPTION_WORD_MATCH = "option_word_match"  # an option holds the typed words; no tie was read
_PROVENANCE_ORDER = {
    TITLE_MATCH: 0,
    TITLE_ENTITY_MATCH: 1,
    OPTION_ENTITY_MATCH: 2,
    OPTION_WORD_MATCH: 3,
}

# What the read did. An empty answer says which kind of empty it is (gotcha #53).
STATE_FOUND = "found"
STATE_NO_ROOM = "no_room"  # the page was full, so nothing was read
STATE_NO_NAME = "nothing_to_look_up"  # no words that could be a name
STATE_UNKNOWN_NAME = "unknown_name"  # read, and the registry has no such name
STATE_NO_MARKET = "no_open_market"  # the thing is known, no open market left to add
STATE_BUDGET = "budget_exceeded"  # cancelled at the bound
STATE_FAILED = "failed"  # a real database error, logged

_LINKS = f"(m.market_metadata -> '{ENTITY_LINKS_METADATA_KEY}')"

#: Under 1 MB for 20,609 tied markets, and only open, tied rows are in it, so a market
#: without ties costs it nothing. ``fastupdate = off`` keeps a pending list out of the
#: read. Run by hand, never in a migration (gotcha #31).
ENTITY_LINKS_INDEX_NAME = "ix_fm_open_cu_entity_links"
ENTITY_LINKS_INDEX_SQL = (
    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {ENTITY_LINKS_INDEX_NAME} "
    f"ON futures_markets USING gin ((market_metadata -> '{ENTITY_LINKS_METADATA_KEY}') jsonb_path_ops) "
    "WITH (fastupdate = off) "
    f"WHERE status = 'open' AND (market_metadata -> '{ENTITY_LINKS_METADATA_KEY}') IS NOT NULL"
)

# The index serves this only while both read the ties by the same expression and both
# say `status = 'open'`. That the ties are not null follows from `@>`.
ENTITY_MARKETS_SQL = f"""
WITH wanted AS MATERIALIZED (
  SELECT w.name, w.shown, w.starts, w.ends, w.rest
  FROM jsonb_to_recordset(CAST(:wanted AS jsonb))
    AS w(name text, shown text, starts int, ends int, rest text[])
), named AS MATERIALIZED (
  SELECT a.entity_id, w.name, w.starts, w.ends, w.rest
  FROM wanted w JOIN entity_aliases a ON a.alias_norm = w.name
  WHERE a.alias_type = 'canonical' OR a.source LIKE :catalog_tag
  UNION
  SELECT e.id, w.name, w.starts, w.ends, w.rest
  FROM wanted w JOIN entities e ON e.canonical_name = w.shown
  WHERE e.entity_metadata ->> 'no_alias' = 'true'
), known AS MATERIALIZED (
  SELECT n.* FROM named n JOIN entities e ON e.id = n.entity_id
  WHERE e.external_ref IS NOT NULL
), meant AS MATERIALIZED (
  SELECT n.entity_id, n.name, n.rest FROM known n
  WHERE NOT EXISTS (
    SELECT 1 FROM known longer
    WHERE longer.starts <= n.starts AND longer.ends >= n.ends
      AND longer.ends - longer.starts > n.ends - n.starts
  )
  ORDER BY n.ends - n.starts DESC, n.entity_id, n.name
  LIMIT :max_entities
)
SELECT c.entity_id, c.name AS matched_name, k.id, k.name, k.external_id, k.market_tier, k.volume, k.in_title
FROM meant c LEFT JOIN LATERAL (
  SELECT m.id, m.name, m.external_id, m.market_tier, m.volume,
         {_LINKS} @> jsonb_build_object('title', jsonb_build_array(c.entity_id)) AS in_title
  FROM futures_markets m
  WHERE m.status = 'open'
    AND ({_LINKS} @> jsonb_build_object('title', jsonb_build_array(c.entity_id))
         OR {_LINKS} @> jsonb_build_object('options', jsonb_build_array(c.entity_id)))
    AND (m.resolution_date IS NULL OR m.resolution_date >= now())
    AND m.name ~* ALL (c.rest)
    AND m.id <> ALL (CAST(:held AS integer[]))
  ORDER BY in_title DESC, m.market_tier ASC NULLS LAST, m.volume DESC NULLS LAST, m.id
  LIMIT :per_entity
) k ON true
"""

#: The things a search names among a given set, each with its names. The first three
#: steps are :data:`ENTITY_MARKETS_SQL`'s own (a name inside a longer known name is not
#: a second mention), so the two reads agree on what a search names. It reads the alias
#: table by its two plain indexes and no market row, so it does not need the ties' index.
NAMED_ENTITIES_SQL = """
WITH wanted AS MATERIALIZED (
  SELECT w.name, w.shown, w.starts, w.ends
  FROM jsonb_to_recordset(CAST(:wanted AS jsonb))
    AS w(name text, shown text, starts int, ends int)
), named AS MATERIALIZED (
  SELECT a.entity_id, w.name, w.starts, w.ends
  FROM wanted w JOIN entity_aliases a ON a.alias_norm = w.name
  WHERE a.alias_type = 'canonical' OR a.source LIKE :catalog_tag
  UNION
  SELECT e.id, w.name, w.starts, w.ends
  FROM wanted w JOIN entities e ON e.canonical_name = w.shown
  WHERE e.entity_metadata ->> 'no_alias' = 'true'
), known AS MATERIALIZED (
  SELECT n.* FROM named n JOIN entities e ON e.id = n.entity_id
  WHERE e.external_ref IS NOT NULL
), meant AS MATERIALIZED (
  SELECT n.entity_id, n.name, n.ends - n.starts AS width FROM known n
  WHERE NOT EXISTS (
    SELECT 1 FROM known longer
    WHERE longer.starts <= n.starts AND longer.ends >= n.ends
      AND longer.ends - longer.starts > n.ends - n.starts
  )
  AND n.entity_id = ANY (CAST(:among AS integer[]))
  ORDER BY n.ends - n.starts DESC, n.entity_id, n.name
  LIMIT :max_entities
)
SELECT c.entity_id, c.name AS typed, e.canonical_name,
       ARRAY(
         SELECT a.alias_norm FROM entity_aliases a
         WHERE a.entity_id = c.entity_id
           AND (a.alias_type = 'canonical' OR a.source LIKE :catalog_tag)
       ) AS names
FROM meant c JOIN entities e ON e.id = c.entity_id
ORDER BY c.width DESC, c.entity_id, c.name
"""

#: What a venue calls a competition that people call something else, for the words of a
#: search that stand OUTSIDE a name: "stanford march madness" asks for Stanford in a
#: market titled "College Basketball Champion". Search's own phrase table, and three
#: wordings it leaves out because a search for the phrase alone finds its market another
#: way. Used only where a search also names a thing, so no search for a phrase alone
#: changes.
TOPIC_WORDINGS: dict[tuple[str, ...], tuple[tuple[str, ...], ...]] = {
    **_QUERY_PHRASE_ALIASES,
    **CHAMPION_BOARD_WORDINGS,
    ("oscars",): (("academy", "awards"),),
}
_LONGEST_TOPIC = max(map(len, TOPIC_WORDINGS))

#: "College basketball" is every market of the sport, and a search for March Madness means
#: the tournament: its champion, its field, its Final Four. A title that holds one of these
#: comes first, in this order. Whole words, so "ACC Championship" is not "champion".
_THE_TOURNAMENT = (("champion",), ("tournament",), ("final", "four"))
TOPIC_LEADS: dict[tuple[str, ...], tuple[tuple[str, ...], ...]] = {
    ("march", "madness"): _THE_TOURNAMENT,
    ("big", "dance"): _THE_TOURNAMENT,
    ("ncaa", "tournament"): _THE_TOURNAMENT,
    ("final", "four"): (("final", "four"), ("tournament",), ("champion",)),
}
_MONTHS = frozenset(
    "jan january feb february mar march apr april may jun june jul july aug august "
    "sep sept september oct october nov november dec december".split()
)
_ONE_DAY = re.compile(
    r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?\s+\d{1,2}\b", re.I
)

_SET_BOUND = text(
    "WITH before AS MATERIALIZED ("
    "SELECT current_setting('statement_timeout') AS bound, current_setting('jit') AS jit) "
    "SELECT bound, jit, set_config('statement_timeout', :budget, true), "
    "set_config('jit', 'off', true) FROM before"
)
_PUT_BACK = text(
    "SELECT set_config('statement_timeout', :bound, true), set_config('jit', :jit, true)"
)


@dataclass(frozen=True)
class NameTry:
    """One run of the query's words, read as a name."""

    name: str  # as the registry keys it
    shown: str  # as a catalog prints it, for an entity that has no alias row
    starts: int  # the first and the last of the query's words it takes
    ends: int
    rest: tuple[str, ...]  # patterns the title must hold for the other words


@dataclass(frozen=True)
class EntityHit:
    """An open market tied to the thing the query names."""

    market_id: int
    title: str
    entity_id: int
    provenance: str
    external_id: str = ""
    market_tier: int | None = None
    volume: float = 0.0


@dataclass(frozen=True)
class EntitySearch:
    """What the read found, best first, and which kind of empty an empty answer is."""

    state: str
    hits: tuple[EntityHit, ...] = ()
    elapsed_ms: float = 0.0

    @property
    def market_ids(self) -> list[int]:
        return [hit.market_id for hit in self.hits]


@dataclass(frozen=True)
class NamedEntity:
    """A thing the search names, with every name the registry holds for it."""

    entity_id: int
    typed: str  # the run of the search's words that names it, as the registry keys it
    names: frozenset[str]  # its names, keyed the same way


@dataclass(frozen=True)
class NamedEntities:
    """What :func:`named_entities` read, and which kind of empty an empty answer is."""

    state: str
    entities: tuple[NamedEntity, ...] = ()
    elapsed_ms: float = 0.0


def _is_filler(word: str) -> bool:
    # A lone letter is what "openai's" leaves behind, not a word to look for.
    lone_letter = len(word) == 1 and word.isalpha()
    return lone_letter or word in _SEARCH_SCAFFOLDING or word in _MATCHUP_CONNECTORS


def _title_pattern(word: str) -> str:
    """``word``, or the word Search already treats as the same, at the start of a word."""
    forms = [word]
    same = _SEARCH_TERM_SYNONYMS.get(word)
    if same:
        forms.append(same)
    return r"\m(" + "|".join(forms) + ")"


def topic_at(words: Sequence[str], at: int) -> tuple[int, tuple[tuple[str, ...], ...]] | None:
    """The topic phrase that starts at ``words[at]``: how many words, and its wordings."""
    for width in range(min(_LONGEST_TOPIC, len(words) - at), 0, -1):
        phrase = tuple(words[at : at + width])
        if phrase in TOPIC_WORDINGS:
            return width, (phrase, *TOPIC_WORDINGS[phrase])
    return None


def topic_alternatives(terms: Sequence[str]) -> list[tuple[list[str], int, int]]:
    """``terms`` with one topic phrase put in a venue's words: (terms, where it starts, ends).

    "stanford march madness" -> (["stanford", "college", "basketball"], 1, 3) and the
    same with "ncaa tournament". Empty for a search that holds no such phrase.
    """
    words = [term.lower() for term in terms]
    out: list[tuple[list[str], int, int]] = []
    for at in range(len(words)):
        found = topic_at(words, at)
        if found is None:
            continue
        width, wordings = found
        for wording in wordings[1:]:
            swapped = [*terms[:at], *wording, *terms[at + width :]]
            if all(swapped != other for other, _start, _end in out):
                out.append((swapped, at, at + len(wording)))
    return out


def _rest_patterns(others: Sequence[str]) -> tuple[str, ...]:
    """What a title must hold for the words outside the name, one pattern per word.

    A topic phrase is one pattern for all its words: the title holds the phrase, or all
    the words of one of the venue's wordings for it. ``~* ALL`` still reads "every one".
    """
    patterns: list[str] = []
    at = 0
    while at < len(others):
        found = topic_at(others, at)
        if found is None:
            patterns.append(_title_pattern(others[at]))
            at += 1
            continue
        width, wordings = found
        held = (
            "".join(f"(?=.*{_title_pattern(word)})" for word in wording) for wording in wordings
        )
        patterns.append("^(?:" + "|".join(held) + ")")
        at += width
    return tuple(patterns)


def _shown_form(words: Sequence[str]) -> str:
    return " ".join(
        word if i and word in ("and", "of", "the") else word[:1].upper() + word[1:]
        for i, word in enumerate(words)
    )


def names_to_try(query: str) -> tuple[NameTry, ...]:
    """Every run of the query's words that could be a name, longest first.

    Filler ("who will", "odds", "vs") is never a name by itself and never a word the
    title must hold, but it may stand inside a name ("bosnia and herzegovina").
    """
    words = normalize_alias(query).split()
    if not words or len(words) > MAX_QUERY_WORDS:
        return ()
    tries: list[NameTry] = []
    for size in range(min(len(words), MAX_NAME_WORDS), 0, -1):
        for start in range(len(words) - size + 1):
            name = words[start : start + size]
            if all(_is_filler(word) for word in name):
                continue
            others = [w for w in (*words[:start], *words[start + size :]) if not _is_filler(w)]
            if len(others) > MAX_OTHER_WORDS:
                continue
            tries.append(
                NameTry(
                    name=" ".join(name),
                    shown=_shown_form(name),
                    starts=start,
                    ends=start + size - 1,
                    rest=_rest_patterns(others),
                )
            )
    return tuple(tries)


def provenance_of(name: str, title: str, *, in_title: bool) -> str:
    """How a market tied to the entity called ``name`` was matched.

    The literal test is on whole words in a row, so "ford" is not found in "Stafford".
    """
    if f" {name} " in f" {normalize_alias(title)} ":
        return TITLE_MATCH
    return TITLE_ENTITY_MATCH if in_title else OPTION_ENTITY_MATCH


def _topic_order(title: str, query: str) -> tuple[bool, int]:
    """Where a title stands for a search that names a topic: (one day's slice, how far from the topic).

    "College Basketball (M): Top 5 Ranked Teams on Jan 11 AP Poll" is college basketball and
    is one week of it; forty such weeks would fill the page before the champion's board.
    (False, 0) for every title when the search names no topic, so those order as before.

    The words are read as the name read reads them (``normalize_alias``), so the same
    search ending in a question mark, a comma or a period is the same search here too.
    """
    words = normalize_alias(query).split()
    for at in range(len(words)):
        found = topic_at(words, at)
        if found is not None:
            break
    else:
        return False, 0
    leads = TOPIC_LEADS.get(tuple(words[at : at + found[0]]), ())
    beside = [*words[:at], *words[at + found[0] :]]
    low = title.lower()
    one_day = _ONE_DAY.search(low)
    # A month typed as a month. "Marlow" and "Maryland" begin with one and are not one.
    asked_for = one_day is not None and any(
        word in _MONTHS and word.startswith(one_day.group(1)) for word in beside
    )
    held = (
        rank
        for rank, lead in enumerate(leads)
        if all(re.search(rf"\b{re.escape(word)}\b", low) for word in lead)
    )
    return one_day is not None and not asked_for, next(held, len(leads))


def _narrower_scope(title: str, query: str) -> bool:
    """The title is a conference, division or preseason slice nobody asked for."""
    low = title.lower()
    return any(
        scope not in query and re.search(rf"\b{re.escape(scope)}\b", low)
        for scope in _SCOPE_QUALIFIERS
    )


def _cousin_league(hit: EntityHit, query: str) -> bool:
    """The market is the WNBA's (or another cousin's) and the query did not say so."""
    asked = set(query.split())
    title = rewrite_venue_league_vocabulary(hit.title).lower()
    ticker = hit.external_id.lower()
    for cousins in _LEAGUE_SUPERSETS.values():
        for league in cousins:
            if league in asked:
                continue
            if (
                re.search(rf"\b{league}\b", title)
                or ticker.startswith(f"kx{league}")
                or any(phrase in title for phrase in _LEAGUE_FULL_PHRASES.get(league, ()))
            ):
                return True
    return False


def rank_hits(query: str, hits: Iterable[EntityHit]) -> list[EntityHit]:
    """Best first, one row per market, in an order that depends on nothing but the rows."""
    low = " ".join(query.lower().split())

    def key(hit: EntityHit) -> tuple:
        return (
            _PROVENANCE_ORDER[hit.provenance],
            *_topic_order(hit.title, low),
            _narrower_scope(hit.title, low),
            _cousin_league(hit, low),
            _is_template_fragment(hit.title),
            hit.market_tier if hit.market_tier is not None else 99,
            -hit.volume,
            hit.market_id,
        )

    out: list[EntityHit] = []
    seen: set[int] = set()
    for hit in sorted(hits, key=key):
        if hit.market_id not in seen:
            seen.add(hit.market_id)
            out.append(hit)
    return out


def append_entity_rows(
    existing: Sequence[T],
    found: Iterable[T],
    hits: Sequence[EntityHit],
    *,
    page: int,
    admit: Callable[[T], bool] = lambda row: True,
    row_id: Callable[[T], Any] = lambda row: row.id,  # type: ignore[attr-defined]
) -> list[T]:
    """The page as it stands, then the entity rows, only as far as ``page`` has slots.

    ``existing`` is every row the page already holds and comes back whole, in its own
    order, at the front. ``found`` is the loaded rows for ``hits`` in any order; a row
    already held is not added again, whichever way it was matched. ``admit`` is the
    page's own say on a row (Search refuses a second copy of one market) and is asked
    only while there is a slot for the answer.
    """
    out = list(existing)
    held = {row_id(row) for row in out}
    by_id = {row_id(row): row for row in found}
    for hit in hits:
        if len(out) >= page:
            break
        row = by_id.get(hit.market_id)
        if row is None or hit.market_id in held or not admit(row):
            continue
        held.add(hit.market_id)
        out.append(row)
    return out


async def _aside(
    session: AsyncSession, work: Callable[[], Awaitable[T]]
) -> tuple[T | None, str | None]:
    """``work``'s answer, or the state that says why there is none.

    The savepoint is what makes a cancelled read cost only itself: rolling back to it
    leaves the caller's transaction and loaded rows alone, and puts back any setting
    changed inside it.
    """
    savepoint = await session.begin_nested()
    try:
        done = await work()
    except Exception as exc:  # noqa: BLE001 - told apart just below, never swallowed
        await savepoint.rollback()
        if is_query_canceled(exc):
            return None, STATE_BUDGET
        # The kind of error only: its text would carry what the reader typed.
        logger.error("entity search read failed (%s); the page is unchanged", type(exc).__name__)
        return None, STATE_FAILED
    await savepoint.commit()
    return done, None


async def find_entity_markets(
    session: AsyncSession,
    query: str,
    *,
    held: Iterable[int] = (),
    room: int,
    budget_ms: int = ENTITY_SEARCH_BUDGET_MS,
) -> EntitySearch:
    """Open markets tied to the thing ``query`` names, best first, inside ``budget_ms``.

    ``held`` is every market the page already has and ``room`` the slots it has left;
    a full page costs nothing. The caller loads the rows by id through its own
    statement, so its rules on which markets may be shown still decide.
    """
    if room <= 0:
        return EntitySearch(STATE_NO_ROOM)
    tries = names_to_try(query)
    if not tries:
        return EntitySearch(STATE_NO_NAME)
    params = {
        "wanted": json.dumps([asdict(t) for t in tries]),
        "catalog_tag": "cu13903:%",
        "max_entities": MAX_ENTITIES,
        "per_entity": room + SPARE_ROWS,
        "held": sorted(set(held)),
    }
    started = time.perf_counter()

    def spent() -> float:
        return round((time.perf_counter() - started) * 1000, 1)

    async def read() -> Sequence[Any]:
        # Never 0: Postgres reads that as "no limit".
        budget = {"budget": str(max(1, int(budget_ms)))}
        before = (await session.execute(_SET_BOUND, budget)).one()
        found = (await session.execute(text(ENTITY_MARKETS_SQL), params)).all()
        await session.execute(_PUT_BACK, {"bound": before.bound, "jit": before.jit})
        return found

    rows, stopped = await _aside(session, read)
    if stopped:
        return EntitySearch(stopped, elapsed_ms=spent())
    if not rows:
        return EntitySearch(STATE_UNKNOWN_NAME, elapsed_ms=spent())
    hits = rank_hits(
        query,
        [
            EntityHit(
                market_id=row.id,
                title=row.name or "",
                entity_id=row.entity_id,
                provenance=provenance_of(
                    row.matched_name, row.name or "", in_title=bool(row.in_title)
                ),
                external_id=row.external_id or "",
                market_tier=row.market_tier,
                volume=float(row.volume or 0),
            )
            for row in rows
            if row.id is not None
        ],
    )
    if not hits:
        return EntitySearch(STATE_NO_MARKET, elapsed_ms=spent())
    return EntitySearch(STATE_FOUND, tuple(hits[: room + SPARE_ROWS]), spent())


async def named_entities(
    session: AsyncSession,
    query: str,
    among: Iterable[int],
    *,
    budget_ms: int = ENTITY_SEARCH_BUDGET_MS,
) -> NamedEntities:
    """Which of the things ``among`` the search names, each with its names.

    For the card of a market already on the page: ``among`` is what the registry ties to
    its options, and the answer says which option the search means when it spells it
    another way (``app.utils.search_matched_outcome``). Nothing to look up costs nothing.
    Under the same bound and in the same kind of savepoint as :func:`find_entity_markets`;
    cut off or failed, the answer is empty and the page is what it was.
    """
    ids = sorted({int(entity_id) for entity_id in among})
    tries = names_to_try(query) if ids else ()
    if not tries:
        return NamedEntities(STATE_NO_NAME)
    params = {
        "wanted": json.dumps(
            [{"name": t.name, "shown": t.shown, "starts": t.starts, "ends": t.ends} for t in tries]
        ),
        "catalog_tag": "cu13903:%",
        "max_entities": MAX_ENTITIES,
        "among": ids,
    }
    started = time.perf_counter()

    def spent() -> float:
        return round((time.perf_counter() - started) * 1000, 1)

    async def read() -> Sequence[Any]:
        budget = {"budget": str(max(1, int(budget_ms)))}
        before = (await session.execute(_SET_BOUND, budget)).one()
        found = (await session.execute(text(NAMED_ENTITIES_SQL), params)).all()
        await session.execute(_PUT_BACK, {"bound": before.bound, "jit": before.jit})
        return found

    rows, stopped = await _aside(session, read)
    if stopped:
        return NamedEntities(stopped, elapsed_ms=spent())
    by_id: dict[int, NamedEntity] = {}
    for row in rows or ():
        # One thing may be named twice ("duke" and "blue devils"): the longer run stands.
        if row.entity_id not in by_id:
            names = {*(row.names or ()), normalize_alias(row.canonical_name or ""), row.typed}
            by_id[row.entity_id] = NamedEntity(row.entity_id, row.typed, frozenset(names - {""}))
    if not by_id:
        return NamedEntities(STATE_UNKNOWN_NAME, elapsed_ms=spent())
    return NamedEntities(STATE_FOUND, tuple(by_id.values()), spent())


async def offer_rows(
    existing: Sequence[T],
    found: Iterable[T],
    hits: Sequence[EntityHit],
    *,
    page: int,
    admit: Callable[[T], bool],
    settle: Callable[[list[T], list[T]], Awaitable[list[T]]] | None = None,
) -> list[T]:
    """:func:`append_entity_rows`, and a slot the page takes back goes to the next row.

    Some of a page's refusals can only be decided for rows it has agreed to seat: which
    prices are withheld, whether a row is a container's parent. ``settle(page so far,
    rows just offered)`` is that later say. It returns the offered rows it keeps: those
    before the first one it sends away, and it takes back whatever ``admit`` recorded
    for the rest.

    THE ROW SENT AWAY CHANGES WHAT CAME AFTER IT. While it was provisionally seated,
    ``admit`` judged every later row against it: its counterpart in a reviewed pair was
    turned down for it, and a row behind that one was let in on the strength of a page
    that no longer exists. So once ``settle`` sends a row away, every row that ranks
    after it is asked again, in rank order, as if it had never been asked. The rows
    before it stand: nothing they were judged against has changed. The page that
    results is the one reading the rows one at a time would give, in one round of the
    late checks more for each row sent away and not one per row.

    ``admit`` is how the page stops this early: a page out of time admits nobody.
    Nothing already on the page moves.
    """
    if settle is None:
        return append_entity_rows(existing, found, hits, page=page, admit=admit)
    out = list(existing)
    by_id = {row.id: row for row in found}  # type: ignore[attr-defined]
    listed = {row.id for row in out}  # type: ignore[attr-defined]
    waiting: list[T] = []
    for hit in hits:
        row = by_id.get(hit.market_id)
        if row is not None and row.id not in listed:  # type: ignore[attr-defined]
            listed.add(row.id)  # type: ignore[attr-defined]
            waiting.append(row)
    while len(out) < page and waiting:
        places: list[int] = []  # where in ``waiting`` each row offered this round stands
        read = 0
        while read < len(waiting) and len(out) + len(places) < page:
            if admit(waiting[read]):
                places.append(read)
            read += 1
        if not places:
            break
        offered = [waiting[at] for at in places]
        kept = await settle(list(out), offered)
        out.extend(kept)
        seated = {id(row) for row in kept}
        gone = next((at for at, row in zip(places, offered) if id(row) not in seated), None)
        if gone is None:
            waiting = waiting[read:]
        else:
            waiting = [row for row in waiting[gone + 1 :] if id(row) not in seated]
    return out


async def fill_page(
    session: AsyncSession,
    query: str,
    existing: Sequence[T],
    *,
    page: int,
    rows_by_id: Callable[[list[int]], Any],
    admit: Callable[[T], bool],
    settle: Callable[[list[T], list[T]], Awaitable[list[T]]] | None = None,
) -> tuple[list[T], EntitySearch]:
    """The page with its free slots filled, and what the read did. The one call a route makes.

    ``rows_by_id`` is the page's own statement for a list of market ids, so its rules on
    which markets may be shown still decide. Loading runs under the caller's own bound; if
    it is cut off, the page is what it was. ``settle`` is the page's later say on rows it
    seated (:func:`offer_rows`): a slot it takes back goes to the next row read.
    """
    found = await find_entity_markets(
        session, query, held=[row.id for row in existing], room=page - len(existing)  # type: ignore[attr-defined]
    )
    if not found.hits:
        return list(existing), found

    async def load() -> Sequence[T]:
        result = await session.execute(rows_by_id(found.market_ids))
        return result.scalars().unique().all()

    rows, stopped = await _aside(session, load)
    if stopped:
        return list(existing), EntitySearch(stopped, elapsed_ms=found.elapsed_ms)
    filled = await offer_rows(
        existing, rows or (), found.hits, page=page, admit=admit, settle=settle
    )
    return filled, found


async def fill_page_by_words(
    session: AsyncSession,
    query: str,
    existing: Sequence[T],
    hits: Iterable[EntityHit],
    *,
    page: int,
    rows_by_id: Callable[[list[int]], Any],
    admit: Callable[[T], bool],
    settle: Callable[[list[T], list[T]], Awaitable[list[T]]] | None = None,
) -> list[T]:
    """The page, then markets a route found by words alone, in the slots still free.

    For a thing the registry does not know by the name typed: the route reads the markets
    whose title says the topic and one of whose options holds the other words, and hands
    them here as ``hits``. The same promises as :func:`fill_page`: nothing the page holds
    moves, the order is :func:`rank_hits`, and a loading that is cut off leaves the page.
    """
    held = {row.id for row in existing}  # type: ignore[attr-defined]
    room = page - len(existing)
    ranked = [hit for hit in rank_hits(query, hits) if hit.market_id not in held]
    ranked = ranked[: max(room, 0) + SPARE_ROWS]
    if room <= 0 or not ranked:
        return list(existing)

    async def load() -> Sequence[T]:
        result = await session.execute(rows_by_id([hit.market_id for hit in ranked]))
        return result.scalars().unique().all()

    rows, stopped = await _aside(session, load)
    if stopped:
        return list(existing)
    return await offer_rows(existing, rows or (), ranked, page=page, admit=admit, settle=settle)
