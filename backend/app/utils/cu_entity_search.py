"""Search by the thing a market is about, not only by the words in its title (#13897, #14073).

Search finds a market by its title and, when the title matches leave room, by the
text of its options. The content-understanding work has since tied open markets to
the people, teams, companies, places, competitions and works they name (#13903).
This module turns those ties into Search rows: "rory mcilroy masters" reaches the
Masters board that lists him, and "fda" reaches a title that spells the agency out.

NOTHING CALLS THIS YET. The route joins it with one call to :func:`fill_page`, in its
own change. Until then no reader sees a difference.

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
   must start a word of the market's title.

THE BOUND. The statement runs in its own savepoint under its own
``statement_timeout`` (:data:`ENTITY_SEARCH_BUDGET_MS`), with the database's
just-in-time compiler off: compiling alone can cost more than the bound. Over it the
read is cancelled, the page keeps what it had, and the state says
``budget_exceeded``. Both settings are put back on every path.

🔴 IT NEEDS AN INDEX THAT DOES NOT EXIST YET: :data:`ENTITY_LINKS_INDEX_SQL`. Without
it the read is a scan of every open market, so it always hits the bound and adds
nothing. That is safe and useless. Building it is a hand-run step (gotcha #31).

THE ORDER, from #14073's reviews, and what each function promises:

* A market the page already holds is never moved, dropped or added twice. New rows
  only fill slots the page has left (:func:`append_entity_rows`).
* Among the new rows a title match comes before an option-only match, always, even
  when the title still has a blank ("above ___") in it (:func:`rank_hits`).
* Inside one group: the full competition before a conference, division or preseason
  slice of it, a main league before its cousin (NBA, then WNBA), a clean title
  before one with a blank, then market tier, volume and id. The order is total, so
  the same rows always come out the same way.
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
from app.utils.search_instant_page import (
    _LEAGUE_FULL_PHRASES,
    _LEAGUE_SUPERSETS,
    _MATCHUP_CONNECTORS,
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
_PROVENANCE_ORDER = {TITLE_MATCH: 0, TITLE_ENTITY_MATCH: 1, OPTION_ENTITY_MATCH: 2}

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
                    rest=tuple(_title_pattern(word) for word in others),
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


async def fill_page(
    session: AsyncSession,
    query: str,
    existing: Sequence[T],
    *,
    page: int,
    rows_by_id: Callable[[list[int]], Any],
    admit: Callable[[T], bool],
) -> tuple[list[T], EntitySearch]:
    """The page with its free slots filled, and what the read did. The one call a route makes.

    ``rows_by_id`` is the page's own statement for a list of market ids, so its rules on
    which markets may be shown still decide. Loading runs under the caller's own bound; if
    it is cut off, the page is what it was.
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
    return append_entity_rows(existing, rows or (), found.hits, page=page, admit=admit), found
