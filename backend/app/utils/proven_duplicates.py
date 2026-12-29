"""The read side of ``provenance:duplicate-of:`` — one predicate, one meaning.

#2263. The registry has been able to write this tag since queue 413 and, in the
words of its own docstring, *"the drain that consumes these tags is #1946 Item 8
and does not exist yet. A tag that outruns its consumer is still the right thing
to write."* This module is the consumer that arrived first, and it is
deliberately the cheap half: it does not drain anything, it declines to PRINT a
row that has been proven to duplicate another.

That split is the point. Deleting a row is irreversible and needs a repair rail
with its own gates; declining to render a second card for one game is reversible
by reverting one predicate, and it is the whole of what the user is complaining
about. A user does not care that two rows exist. They care that tonight's
Dodgers–Tigers game is printed twice, once with a probability and once blank.

## Why a string match and not a JSONB operator

The tag is ``provenance:duplicate-of:<canonical event id>`` — the canonical id
is IN the tag, so there is no single fixed value to test containment against and
``@>`` cannot express "carries any tag with this prefix". The alternatives are
``jsonb_array_elements_text`` in a lateral, which is Postgres-only and would take
the whole guard suite off SQLite, or a cast to text and a prefix match, which is
portable and which this codebase already does for exactly this reason
(``survivor_order()`` in ``feed_event_candidates`` casts
``win_probability_sources`` to ``String`` rather than reach for a JSON operator).

The prefix cannot collide. ``provenance:duplicate-of:`` is written by one
function, :func:`app.services.anchor_channel.duplicate_tag`, and every other tag
in the vocabulary is a fixed string with no free tail.

## What this does NOT do

It does not decide anything. Every judgement about whether two rows are one game
lives at the WRITE side, in ``event_registry._proven_duplicates``, where the
evidence is. This module trusts the tag completely and by design: a reader that
re-litigates the writer's finding is a second matching implementation, and two
matchers that disagree is the failure ruling 048 exists to end.

## The other half of the tag: FOLD, not just HIDE (#2693)

Suppressing the second card is only half of "one match, one card". The other
half is that the surviving card has to carry what the suppressed one was
holding, and on the population this tag was written for it usually was not the
empty row:

    ghosts carrying at least one market          110 / 172
    ghosts carrying MORE markets than their own
      canonical                                   63 / 172
    Andreeva/Potapova, 2026-09-07 QF              ghost 13 markets, canonical 0
    Cerundolo/Blockx,  2026-09-07 QF              ghost 17 markets, canonical 1

So :func:`not_a_proven_duplicate` on its own, applied to those two, does not
remove a duplicate card — it removes the only card with prices on it.
:func:`tagged_duplicate_of` is the reverse lookup that lets a reader fold the
duplicate's markets onto the canonical instead, and it is a READ: nothing is
merged, deleted or repointed, and reverting one predicate puts it all back.
That distinction is the one ``tennis_twin_pairs`` and
``repair_2878_tennis_twin_ghosts`` both draw, and it is why ruling 048 permits
this and would not permit an ``UPDATE futures_markets SET event_id``.

## Why the reverse lookup is an operator and not a LIKE

``not_a_proven_duplicate`` matches the PREFIX, has no fixed value to test, and
is a portable ``CAST … LIKE`` for that reason. The reverse lookup knows the
exact canonical id, so it can name the exact array element — and that turns out
to matter enormously, because it is the difference between an index and a table
scan. Measured on production 2026-09-07, same row, ``EXPLAIN (ANALYZE, BUFFERS)``
root node:

    events.event_tags @> '["provenance:duplicate-of:15304938"]'
        Bitmap Index Scan, ix_events_event_tags        5 blocks     0.06 ms
    CAST(event_tags AS text) LIKE '%"…:15304938"%'
        Seq Scan                                 105,540 blocks  8,296 ms

Four orders of magnitude, on a read that runs on every event page. The GIN index
``ix_events_event_tags (event_tags jsonb_path_ops)`` already exists, so this
needs no migration — it needs the operator the index can answer.

``@>`` is Postgres-only and this repo's guard suite executes against SQLite, so
the predicate is a compiled construct with two renderings rather than a choice
between "fast" and "testable". ``test_proven_duplicate_2263`` pins BOTH: that
SQLite returns the right rows, and that the Postgres rendering is still the one
the index can serve — a silent fall back to ``LIKE`` would keep every test green
and put an eight-second scan on the event page.

Quoting the element (``'%"<tag>"%'``) rather than the bare tag is load-bearing
in the portable arm: ``duplicate-of:1530`` is a prefix of
``duplicate-of:15304938``, and an unquoted LIKE would fold a completely
different match's markets onto the page.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional, Sequence

from sqlalchemy import Boolean, Integer, String, and_, func, literal, or_, select, union_all
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.expression import ColumnElement
from sqlalchemy.sql.visitors import InternalTraversal

from app.models.models import Event
from app.services.anchor_channel import DUPLICATE_TAG_PREFIX, duplicate_tag
from app.utils.authority_tennis_names import is_doubles_name
from app.utils.kalshi_occurrence_start import loaded_sport_key
from app.utils.name_normalization import strip_diacritics

#: The LIKE pattern matching any `provenance:duplicate-of:<id>` element inside
#: the serialised `event_tags` array.
_DUPLICATE_TAG_LIKE = f"%{DUPLICATE_TAG_PREFIX}%"


def not_a_proven_duplicate():
    """A predicate admitting every row NOT proven to duplicate another.

    Use it in any surface that renders one card per game. It is a plain
    ``WHERE`` clause, so it composes with whatever else the surface already
    filters on and costs no join.

    ``event_tags`` is nullable and the overwhelming majority of rows carry no
    tags at all, so the NULL arm is the common case and is stated first. A bare
    ``NOT LIKE`` would drop every untagged row on the floor — ``NULL NOT LIKE x``
    is NULL, not TRUE — which would empty every rail this is added to. That is
    the whole reason this is a function and not an expression pasted into four
    call sites.
    """
    return or_(
        Event.event_tags.is_(None),
        func.cast(Event.event_tags, String).notlike(_DUPLICATE_TAG_LIKE),
    )


def is_a_proven_duplicate():
    """The EXACT complement of :func:`not_a_proven_duplicate` — the rows it hides.

    Written for #5821's search bridge, and the reason it exists as a function
    rather than a ``not_()`` around its sibling is that the two must stay exact
    complements as the tag vocabulary moves. ``not_()`` would also be correct
    today; a second hand-rolled expression would not be, and this module already
    carries the scar of a predicate pasted into four call sites.

    ``NULL LIKE x`` is NULL rather than TRUE, so the LIKE arm alone would already
    exclude untagged rows. The ``IS NOT NULL`` arm is stated anyway because it is
    what makes this *visibly* the De Morgan mirror of the sibling above — a
    reader checking that the pair partitions the table should not have to
    remember Postgres' three-valued logic to do it.

    🔴 **It answers "which rows did the surface decline to print?", never "what
    should I print?"** Rendering these rows is printing the duplicate card again,
    which is the whole defect ``not_a_proven_duplicate`` exists to end. The only
    sanctioned use is to reach the canonical they name, via
    :func:`canonical_id_from_tags`.

    Unindexable by construction: the prefix LIKE cannot be served by
    ``ix_events_event_tags`` (see the module docstring's 4-orders-of-magnitude
    measurement). So it belongs only on a path that is ALREADY narrowed by a
    selective condition — in the search bridge, the reader's own recall arm — and
    never as the leading predicate of a scan.
    """
    return and_(
        Event.event_tags.is_not(None),
        func.cast(Event.event_tags, String).like(_DUPLICATE_TAG_LIKE),
    )


async def bridged_canonical_ids(
    db,
    recall_filter,
    *,
    limit: int,
    commence_cutoff: datetime | None = None,
) -> list[int]:
    """The canonical ids named by the proven duplicates ``recall_filter`` reaches.

    #5821. :func:`not_a_proven_duplicate` can only ever REMOVE a row the recall
    already reached, and when that row was the reader's ONLY match, suppressing
    the duplicate card leaves nothing at all — a fold that costs a way in. This
    is the walk back: *"whose page should the reader have been sent to?"*

    It answers in IDS and nothing else. It does not decide whether those rows are
    printable — the caller re-applies its own surface scope, so a canonical that
    is out of window, wrong sport or blank is refused exactly as it would be if
    the reader had reached it by name. The bridge can only offer a row the
    surface was already willing to print.

    ``recall_filter`` is the caller's OWN matching condition, passed in rather
    than rebuilt here, and that is load-bearing twice over: the reader's text is
    the selective leader this query needs (``is_a_proven_duplicate`` is a prefix
    LIKE and cannot be served by ``ix_events_event_tags``), and a second spelling
    of "what the reader matched" is the drift this module has already been
    repaired for once. ``Sport`` is deliberately not joined: every arm that
    references it is a league-token arm, and a caller holding one has no business
    bridging to a single fixture.

    #14216: ``commence_cutoff`` optionally bounds the ghost probe via
    ``ix_events_commence_time`` so non-trigram terms (such as 2-character ``AI``)
    do not force an all-time sequential scan of historical ``events`` rows. A
    proven duplicate shares an id-anchored fixture with its canonical and sits
    within days of it; omitting ``commence_cutoff`` keeps the unbounded query
    for direct callers.

    ``limit`` truncates in the safe direction only. The ids are deduped and the
    caller still scopes them, so a cut scan offers FEWER ways in, never a wrong
    one.
    """
    conditions = [recall_filter, is_a_proven_duplicate()]
    if commence_cutoff is not None:
        conditions.append(Event.commence_time >= commence_cutoff)
    rows = await db.execute(
        select(Event.event_tags).where(*conditions).limit(limit)
    )
    return sorted(
        {
            canonical
            for canonical in (
                canonical_id_from_tags(tags) for tags in rows.scalars().all()
            )
            if canonical is not None
        }
    )


def canonical_id_from_tags(event_tags) -> int | None:
    """The id this row's ``provenance:duplicate-of:<id>`` tag names, or ``None``.

    The IN-PYTHON counterpart to the SQL predicates above, for the one caller
    shape they cannot serve: a surface that has already loaded exactly one row
    and must decide what to print from it. A ``WHERE`` clause needs a list to
    filter; :func:`not_a_proven_duplicate` on a detail page would answer "do not
    print this" and leave the page with nothing, which is a 404 for a game that
    exists. This answers the question that page actually asks — *"which row
    should I have been given?"* — and costs no query at all.

    🔴 **It reads the tag; it does not decide the tag is right.** The whole
    warrant is upstream: ``reconcile_shared_fixture_ids`` writes this element
    only on an id-anchored correspondence (ruling 048 arm B — both rows already
    carry the same authority contest id), never on a name-and-time window. A
    caller that swaps rows on this is trusting that proof and nothing weaker.

    ONE HOP, DELIBERATELY. If the id returned is itself tagged, that is a
    matching defect — a row cannot be the duplicate of a duplicate — and
    chasing it would turn a two-row bug into an unbounded walk, with a cycle at
    the end of it. Measured on production 2026-09-16: of 258 tagged rows,
    **0 name a target that is itself tagged**, so the hop terminates on every
    row that exists today; a chain that appears later renders the middle row
    rather than hanging.

    Tolerant of every shape the drivers hand back, for the reason ``_tags_of``
    in ``reconcile_shared_fixture_ids`` is: asyncpg gives a real list and the
    guard suite's SQLite gives serialised text, and iterating that text would
    yield single CHARACTERS and quietly find no tag — a miss that reads exactly
    like a clean row. A malformed or non-numeric tail is ``None`` (print what
    you were given), never an exception on a read path.
    """
    if isinstance(event_tags, str):
        try:
            event_tags = json.loads(event_tags)
        except ValueError:
            return None
    if not isinstance(event_tags, (list, tuple)):
        return None
    for tag in event_tags:
        if not isinstance(tag, str) or not tag.startswith(DUPLICATE_TAG_PREFIX):
            continue
        tail = tag[len(DUPLICATE_TAG_PREFIX):]
        if tail.isdigit():
            return int(tail)
    return None


class _TaggedDuplicateOf(ColumnElement):
    """``events.event_tags`` carries ``provenance:duplicate-of:<canonical>``.

    One meaning, two renderings, chosen by the dialect at compile time — see the
    module docstring for the 4-orders-of-magnitude measurement that made the
    Postgres rendering non-negotiable and the SQLite one necessary anyway.
    """

    #: A WHERE-clause boolean, so `select().where()` composes with it.
    type = Boolean()
    #: The construct is immutable and its only state is the tag string, which is
    #: a bind value on both arms — so the compiled form is safely cacheable.
    inherit_cache = True

    def __init__(self, canonical_event_id: int):
        self.tag = duplicate_tag(canonical_event_id)


@compiles(_TaggedDuplicateOf, "postgresql")
def _tagged_duplicate_of_postgresql(element, compiler, **kw):
    """`@>` against the exact array element — answered by `ix_events_event_tags`."""
    return compiler.process(Event.event_tags.contains([element.tag]), **kw)


@compiles(_TaggedDuplicateOf)
def _tagged_duplicate_of_portable(element, compiler, **kw):
    """Everything else (the guard suite's SQLite): the quoted-element LIKE.

    The quotes are the whole correctness of this arm — see the module docstring.
    """
    return compiler.process(
        func.cast(Event.event_tags, String).like(f'%"{element.tag}"%'), **kw
    )


def tagged_duplicate_of(canonical_event_id: int):
    """A predicate selecting every row proven to duplicate ``canonical_event_id``.

    The reverse of :func:`not_a_proven_duplicate`: that one asks "should I print
    this row?", this one asks "whose content did I just decline to print?".
    """
    return _TaggedDuplicateOf(canonical_event_id)


class _GhostNamesCanonical(ColumnElement):
    """``ghost.event_tags`` names ``canonical.id`` — the COLUMN-to-COLUMN form.

    :class:`_TaggedDuplicateOf` answers "is this row a duplicate of event 1234?",
    with 1234 a Python int the caller already holds. This one answers the
    question a JOIN asks — "does THIS row name THAT row?" — where neither side is
    known until the planner runs. #6296 needed it: a market's game may be over
    because the row it hangs off is a proven duplicate of a row that IS over, and
    nothing in Python knows which canonical that is.

    🔴 THE POSTGRES ARM IS NOT AN OPTIMISATION, IT IS THE ONLY VIABLE FORM.
    ``_TaggedDuplicateOf``'s ``@>`` cannot serve this shape — there is no fixed
    tag value to contain, because the tag's tail is the other table's primary
    key. The portable spelling (a ``LIKE`` whose pattern is built by concatenating
    ``canonical.id``) is correct but unindexable, so the planner must test every
    row of ``events`` for every candidate market. Measured on production
    2026-09-15 03:5xZ, the /search futures pool filtered to ``name ILIKE
    '%Townsend%'`` (237,084 events):

        postgres arm (regex extract + primary-key lookup) ....    15 ms
        portable arm (LIKE over a concatenated id) .......... 2,895 ms
        portable arm, the pool's widest shape ............... TIMED OUT (>25 s)

    So the two arms are not interchangeable and the portable one exists only to
    keep the guard suite on SQLite, exactly as this module's other pair does.

    🔴 THE TWO ARMS DIFFER ON A ROW CARRYING TWO ``duplicate-of`` TAGS: the
    Postgres regex reads the FIRST, the portable LIKE matches ANY. Measured on
    production the same minute: **0 events carry more than one**, and a second
    tag would itself be a matching defect (a row cannot duplicate two different
    games). Stated rather than papered over, because a reader of the SQL would
    otherwise have to derive it.
    """

    #: A WHERE-clause boolean, so `select().where()` composes with it.
    type = Boolean()
    #: Two column expressions, both traversed below, so the cache key varies with
    #: the aliases this is built on. `inherit_cache` without the traversal would
    #: hand two different alias pairs the same compiled SQL.
    inherit_cache = True
    _traverse_internals = [
        ("ghost_tags", InternalTraversal.dp_clauseelement),
        ("canonical_id", InternalTraversal.dp_clauseelement),
    ]

    def __init__(self, ghost, canonical):
        self.ghost_tags = func.cast(ghost.event_tags, String)
        self.canonical_id = canonical.id


@compiles(_GhostNamesCanonical, "postgresql")
def _ghost_names_canonical_postgresql(element, compiler, **kw):
    """Extract the id the tag carries, then meet the canonical on its primary key."""
    return compiler.process(
        element.canonical_id
        == func.cast(
            func.substring(element.ghost_tags, f"{DUPLICATE_TAG_PREFIX}([0-9]+)"),
            Integer,
        ),
        **kw,
    )


@compiles(_GhostNamesCanonical)
def _ghost_names_canonical_portable(element, compiler, **kw):
    """Everything else (the guard suite's SQLite): the quoted-element LIKE.

    The quotes carry the same weight they carry in the sibling arm above:
    ``duplicate-of:1530`` is a prefix of ``duplicate-of:15304938``, so an
    unquoted pattern would let a settled event with a short id claim a ghost that
    names a completely different match.
    """
    return compiler.process(
        element.ghost_tags.like(
            literal(f'%"{DUPLICATE_TAG_PREFIX}')
            + func.cast(element.canonical_id, String)
            + literal('"%')
        ),
        **kw,
    )


def ghost_names_canonical(ghost, canonical):
    """``ghost`` carries ``provenance:duplicate-of:<canonical.id>``.

    A join condition between two aliases of ``events``: the row we decline to
    print, and the row it was proven to duplicate. Use it when the answer lives on
    the canonical and the surface only holds the ghost — #6296's played-game gate
    is the first caller.
    """
    return _GhostNamesCanonical(ghost, canonical)


async def folded_event_ids(
    db, canonical_event_id: int, absorbed: Sequence = ()
) -> list[int]:
    """``canonical_event_id`` plus every row tagged as a duplicate of it.

    ``absorbed`` — rows a serve-time fold dropped into this one
    (:func:`app.utils.serve_fold_absorbed.serve_fold_absorbed_rows`, #3391) —
    are appended after the tagged rows. Both kinds are rows the page declined
    to print; neither decides what is printed.

    The id set a surface should read CONTENT from when it renders one card for
    ``canonical_event_id``. The canonical is always first and always present, so
    a caller can use the result unconditionally and a lookup that finds nothing
    degrades to exactly today's behaviour rather than to an empty page.

    🔴 **Never use this to decide which row to PRINT.** That is
    :func:`not_a_proven_duplicate`, and the two must not be confused: printing
    every id in this list is printing the duplicate card again.

    Errors are not swallowed. This is one indexed lookup costing ~0.06 ms and 5
    blocks; if it fails, the database is failing and a bare ``except`` here
    would turn that into a page that silently loses its prices (gotcha #53).
    """
    rows = await db.execute(
        select(Event.id).where(tagged_duplicate_of(canonical_event_id))
    )
    ids = [canonical_event_id] + [
        eid for eid in rows.scalars().all() if eid != canonical_event_id
    ]
    return _with_absorbed(ids, absorbed)


def _with_absorbed(ids: list[int], absorbed: Sequence) -> list[int]:
    """``ids`` then each absorbed row's id not already in it, in the order given."""
    for row in absorbed:
        if row.id not in ids:
            ids.append(row.id)
    return ids


# ── Folding a TIME SERIES is not folding a market (#3810) ────────────────────
#
# `folded_event_ids` is enough for `futures_markets` because a market is
# self-describing: it names its own outcomes, so it means the same thing
# whichever row it is read from. A `win_prob_snapshots` row is not. It stores
# `home_win_probability` — a number whose meaning is supplied entirely by
# ITS OWN event row's `home_team_name`. Fold two rows that disagree about which
# player is "home" and the chart draws one player's curve as the other's:
# a confidently-plotted, exactly-inverted line. That is worse than the omission
# this issue exists to fix, so the series fold checks orientation and the market
# fold does not.
#
# Measured on production 2026-09-07 over all 12 tagged US Open pairs: orientation
# agrees 12/12 — the ghost says "Shelton", the canonical says "Ben Shelton", and
# the slots correspond in every pair. So this check is a no-op on today's
# population BY MEASUREMENT, not by hope; it is here for the pair that does not
# agree, which nothing else in the system would catch.


def _name_tokens(name: str | None) -> frozenset[str]:
    """Lowercased word tokens of a team/player name, diacritics folded, punctuation dropped.

    The fold is :func:`app.utils.name_normalization.strip_diacritics` — the one
    table #5878 established — and not a private rule, so this cannot drift away
    from the nine other places that fold a name.

    It is load-bearing, not tidiness. ``\\w`` is Unicode-aware in Python 3, so
    ``ć``, ``à`` and ``á`` are word characters and survive the punctuation pass:
    ``{jović}`` and ``{jovic}`` are DISJOINT sets, :func:`_same_side` is False,
    and :func:`orientation_agrees` declines a fold the data supports. Measured on
    production 2026-09-13 (authority/172, #5901): of 193 tagged duplicate pairs 7
    were refused, 5 of them purely by an accent — and ``Bondár``, ``Cinà`` and
    ``Jović`` are the ENTIRE non-ASCII tennis-name population (3 of 3,438
    distinct names over 30 days), so the unfolded predicate failed on 100% of the
    names that could reach it.

    Folding BEFORE casefolding rather than after: ``strip_diacritics`` expands
    ``ß`` → ``ss`` and ``ø`` → ``o`` from its own table, which NFD cannot
    decompose and which the punctuation pass would otherwise DELETE — and
    deleting a letter does not shorten a token, it splits one (#5878).

    This widens what matches, so read :func:`_same_side` for what still must not:
    the subset rule refuses ``Red Sox``/``White Sox``, and no accent appears in
    either, so nothing this fold does can reach that pair.
    """
    if not name:
        return frozenset()
    folded = strip_diacritics(name).casefold()
    return frozenset(t for t in re.sub(r"[^\w\s]", " ", folded).split() if t)


def _same_side(a: str | None, b: str | None) -> bool:
    """True when two spellings denote the same side of one fixture.

    Token subset in EITHER direction, because the two rows spell one player at
    different lengths — the Kalshi-ingested ghost carries ``Shelton`` where the
    canonical carries ``Ben Shelton``.

    Subset and not last-token equality: ``Red Sox`` and ``White Sox`` share a
    last token and are different teams, and this predicate decides whether to
    plot a curve under someone else's name.

    An empty or missing name matches nothing. `home_team_name` is NOT NULL in
    the model, but a blank string reaches here as the empty token set, and
    ``frozenset() <= anything`` is True — so the emptiness test is what stops a
    nameless row from matching both sides at once.
    """
    ta, tb = _name_tokens(a), _name_tokens(b)
    if not ta or not tb:
        return False
    # `issubset` rather than `<=`: identical for sets, but `<=` reads as a total
    # order (and CodeQL's `py/redundant-comparison` flags `x <= y or y <= x` as a
    # tautology on that reading). Subset is a PARTIAL order — `{red,sox}` and
    # `{white,sox}` are incomparable, which is exactly the case this must catch.
    return ta.issubset(tb) or tb.issubset(ta)


def orientation_agrees(
    canonical_home: str | None,
    canonical_away: str | None,
    other_home: str | None,
    other_away: str | None,
) -> bool:
    """True when ``other``'s home/away slots hold the same sides as the canonical's.

    Both directions are asserted, because "aligned" alone is safe against only
    one of the two failures. ``aligned`` rules out a straight swap; ``crossed``
    rules out the AMBIGUOUS pair — two sides whose names match each other as
    well as they match themselves (a Williams v Williams, a Red Sox v White Sox
    near-miss) — where "aligned" can be true by accident. A pair that is both
    aligned and crossed tells us the names cannot distinguish the sides, and the
    honest answer there is to refuse the fold, not to pick one.
    """
    aligned = _same_side(canonical_home, other_home) and _same_side(
        canonical_away, other_away
    )
    crossed = _same_side(canonical_home, other_away) or _same_side(
        canonical_away, other_home
    )
    return aligned and not crossed


def scores_are_swapped(
    canonical_home_score: int | None,
    canonical_away_score: int | None,
    other_home_score: int | None,
    other_away_score: int | None,
) -> bool:
    """True when both rows hold non-tied scores and the twin's sides are swapped (#15604)."""
    if (
        canonical_home_score is None
        or canonical_away_score is None
        or other_home_score is None
        or other_away_score is None
    ):
        return False
    if canonical_home_score == canonical_away_score:
        return False
    return (
        canonical_home_score == other_away_score
        and canonical_away_score == other_home_score
    )


def is_espn_source(source: object) -> bool:
    """True for ESPN-sourced series or ``win_probability_sources`` keys (#15604)."""
    if not isinstance(source, str):
        return False
    low = source.lower()
    return low == "espn" or low.startswith("espn_")


def strip_espn_sources(sources: object) -> object:
    """Return ``sources`` without ESPN-sourced entries for a score-swapped twin (#15604)."""
    if not isinstance(sources, dict):
        return sources
    if not any(is_espn_source(k) for k in sources):
        return sources
    return {k: v for k, v in sources.items() if not is_espn_source(k)}


async def swapped_score_twin_ids(
    db,
    canonical_event,
    candidate_ids: Sequence[int],
) -> set[int]:
    """Return the subset of ``candidate_ids`` (excluding canonical) whose score is swapped (#15604)."""
    canonical_id = getattr(canonical_event, "id", None)
    twin_ids = [int(eid) for eid in candidate_ids if eid != canonical_id]
    if not twin_ids:
        return set()
    c_home = getattr(canonical_event, "home_score", None)
    c_away = getattr(canonical_event, "away_score", None)
    if c_home is None or c_away is None or c_home == c_away:
        return set()
    rows = (
        await db.execute(
            select(Event.id, Event.home_score, Event.away_score).where(
                Event.id.in_(twin_ids)
            )
        )
    ).all()
    out: set[int] = set()
    for row in rows:
        if isinstance(row, (tuple, list)) or hasattr(row, "_mapping"):
            rid, r_home, r_away = row[0], row[1], row[2]
        else:
            rid = getattr(row, "id", None)
            r_home = getattr(row, "home_score", None)
            r_away = getattr(row, "away_score", None)
        if rid is not None and int(rid) != canonical_id and scores_are_swapped(c_home, c_away, r_home, r_away):
            out.add(int(rid))
    return out


def read_orientation_agrees(
    canonical_home: str | None,
    canonical_away: str | None,
    other_home: str | None,
    other_away: str | None,
    *,
    canonical_home_id: int | None = None,
    canonical_away_id: int | None = None,
    other_home_id: int | None = None,
    other_away_id: int | None = None,
) -> bool:
    """Read-side orientation check: team IDs before team names (Call 316).

    When all four team IDs are present and the canonical's two sides have
    distinct IDs:
    - same slots (home==home and away==away): fold (``True``), even when two
      sources spell a team differently (e.g. ``App State`` vs ``Appalachian St``);
    - crossed (home==away and away==home): refuse (``False``);
    - anything else (e.g. a duplicated team record where one or both IDs differ
      without crossing): fall back to :func:`orientation_agrees` (names).
    """
    if (
        canonical_home_id is not None
        and canonical_away_id is not None
        and other_home_id is not None
        and other_away_id is not None
        and canonical_home_id != canonical_away_id
    ):
        if (
            canonical_home_id == other_home_id
            and canonical_away_id == other_away_id
        ):
            return True
        if (
            canonical_home_id == other_away_id
            and canonical_away_id == other_home_id
        ):
            return False
    return orientation_agrees(canonical_home, canonical_away, other_home, other_away)


def read_sides_reversed(
    canonical_home: str | None,
    canonical_away: str | None,
    other_home: str | None,
    other_away: str | None,
    *,
    sport_key: str | None,
    canonical_home_id: int | None = None,
    canonical_away_id: int | None = None,
    other_home_id: int | None = None,
    other_away_id: int | None = None,
) -> bool:
    """True when ``other`` is proven to list the same two tennis players the other way round.

    #16534. A tennis match has no home side, so one venue may write "Stone v
    Marsh" and the other "Marsh v Stone". Such a labelled row has no page of its
    own, and :func:`read_orientation_agrees` refuses it, so its venue was on no
    page at all. Its readings can be turned round instead: 100% minus the chance.

    🔴 A WRONG ``True`` PRINTS ONE PLAYER'S CHANCE UNDER THE OTHER'S NAME, which
    is worse than leaving the row out. So BOTH names must be proven crossed, by
    the same rule that proves a row in the same order, and every doubt is
    ``False``, which is what the page did before: one name that does not match,
    two sides that cannot be told apart (two players of one surname, written by
    surname), a team id that stands in the same slot of both rows. Tennis
    singles only: elsewhere the home side is a fact and a reversed row may be
    another game, and a doubles row keeps a page of its own
    (:func:`app.utils.espn_tennis_anchor.kept_page_shows`).
    """
    if not is_tennis_key(sport_key):
        return False
    if any(
        is_doubles_name(name)
        for name in (canonical_home, canonical_away, other_home, other_away)
    ):
        return False
    if canonical_home_id is not None and canonical_home_id == other_home_id:
        return False
    if canonical_away_id is not None and canonical_away_id == other_away_id:
        return False
    return orientation_agrees(canonical_home, canonical_away, other_away, other_home)


def is_tennis_key(sport_key: str | None) -> bool:
    """``tennis_atp``, ``tennis_other``, a tournament's own key; never ``table_tennis``."""
    return isinstance(sport_key, str) and sport_key.startswith("tennis")


#: The readings a reversed row may hand over (#16534). For these three the writer
#: finds the side by the row's own NAMES, so the names that prove the row reversed
#: also say whose chance it is. ESPN's, a model's or a result's number is filed by
#: slot, and nothing here says whose slot, so it stays out.
TURNABLE_SOURCES = frozenset({"betting", "kalshi", "polymarket"})


#: The keys a stored venue reading may carry for :func:`_flipped_reading` to turn
#: it round (#7993 residual). `value` and `observed_value` are the home fighter's
#: chance; the other three say where and when it was read and hold for either
#: corner. Measured over every mma/boxing row of the last 120 days on production,
#: 2026-09-30 17:1xZ: these five are the only keys a `kalshi`, `polymarket` or
#: `betting` object carries. A key outside this set is a shape nobody has
#: checked, so the reading is refused rather than guessed at.
_FLIPPABLE_READING_KEYS = frozenset(
    {
        "value",
        "observed_value",
        "updated_at",
        "eligibility",
        "observed_basis",
        "price_read",
        "predictor_last_modified",
    }
)
_NON_ORIENTED_SOURCE_KEYS: frozenset[str] = frozenset(
    {
        "live_state_changed_at",
        "espn_not_started_at",
        "statpal_later_session_start",
        "deep_straggler_asked_at",
        "unstarted_recovery_asked_at",
        "espn_stopped_at",
    }
)
_ORIENTED_READING_KEYS = ("value", "observed_value")


def _flipped_chance(raw: Any) -> Optional[float]:
    """``1 - raw`` for a finite probability, else ``None``."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    if not math.isfinite(raw) or not 0.0 <= raw <= 1.0:
        return None
    return round(1.0 - float(raw), 10)


def _flipped_reading(name: str, reading: Any) -> tuple[bool, Any]:
    """One stored venue entry read from the OTHER corner. ``(ok, reading)``.

    A bare number or a `value`/`observed_value` pair is the home fighter's
    chance, so the other corner's is its complement. Both halves of the pair
    turn together, which keeps `observed_value == value` and so keeps the
    observation basis bound to the value it dates (`stored_observation_basis`).
    A `*_count` entry or top-level live clock (`live_state_changed_at`) is
    non-oriented bookkeeping and is kept as is. Anything else is refused.
    """
    if name.endswith("_count") or name in _NON_ORIENTED_SOURCE_KEYS:
        return True, reading
    if not isinstance(reading, dict):
        flipped = _flipped_chance(reading)
        return (flipped is not None), flipped
    if not reading.keys() <= _FLIPPABLE_READING_KEYS or "value" not in reading:
        return False, None
    out = dict(reading)
    for key in _ORIENTED_READING_KEYS:
        if key in reading:
            flipped = _flipped_chance(reading[key])
            if flipped is None:
                return False, None
            out[key] = flipped
    if "price_read" in reading:
        from app.utils.aggregation import stored_price_read

        # #12581: the exact upstream observation follows the same number onto
        # the other axis. Invalid age evidence cannot make a valid price vanish.
        read = stored_price_read(reading, reading["value"])
        out.pop("price_read", None)
        if read is not None:
            out["price_read"] = {**read, "value": _flipped_chance(read["value"])}
    return True, out


def flip_probability_sources(sources: Optional[dict]) -> tuple[bool, Optional[dict]]:
    """Turn a reversed twin's ``win_probability_sources`` dict round, or fail closed."""
    if not sources:
        return True, None
    if not isinstance(sources, dict):
        return False, None
    flipped = {}
    for name, reading in sources.items():
        ok, turned = _flipped_reading(str(name), reading)
        if not ok:
            return False, None
        flipped[name] = turned
    return True, flipped


def turned_sources(sources: object) -> dict | None:
    """A reversed row's price readings, read for the kept row's sides (#16534).

    Only for a row :func:`read_sides_reversed` proved. Reading by reading: one
    whose shape cannot be turned is left out alone, and so is every key outside
    :data:`TURNABLE_SOURCES`. ``None`` when nothing is left.
    """
    if not isinstance(sources, dict):
        return None
    out: dict[str, Any] = {}
    for name in sorted(TURNABLE_SOURCES & sources.keys()):
        ok, reading = _flipped_reading(name, sources[name])
        if ok:
            out[name] = reading
    if "betting" in out and "betting_book_count" in sources:
        out["betting_book_count"] = sources["betting_book_count"]
    return out or None


#: Which stored column holds the same fact about the OTHER side, for both chart
#: tables (`odds_snapshots`, `win_prob_snapshots`).
_OTHER_SIDE_COLUMN = {
    a: b
    for home, away in (
        ("home_moneyline", "away_moneyline"),
        ("home_spread_odds", "away_spread_odds"),
        ("home_win_probability", "away_win_probability"),
        ("projected_home_score", "projected_away_score"),
    )
    for a, b in ((home, away), (away, home))
}


class _TurnedPoint:
    """One stored chart point of a reversed row, read for the kept row's sides.

    A read-only view: the stored row stays as it is, so nothing can be written
    back (the reason :class:`FoldedBlendView` is a proxy too). A column that names
    a side and is not known here reads as missing, never as it stands.
    """

    __slots__ = ("_row",)

    def __init__(self, row: Any):
        self._row = row

    def __getattr__(self, name: str) -> Any:
        if name == "_row":
            raise AttributeError(name)
        if name == "home_spread":
            spread = self._row.home_spread
            return None if spread is None else -spread
        if name == "game_state":
            return _turned_state(self._row.game_state)
        if name in _OTHER_SIDE_COLUMN:
            return getattr(self._row, _OTHER_SIDE_COLUMN[name])
        if "home" in name or "away" in name:
            return None
        return getattr(self._row, name)


def _turned_state(state: Any) -> Any:
    """A point's note with every ``home_*`` and ``away_*`` key exchanged."""
    if not isinstance(state, dict):
        return state
    other = {"home": "away", "away": "home"}
    turned = {}
    for key, value in state.items():
        side, _, rest = str(key).partition("_")
        turned[f"{other[side]}_{rest}" if rest and side in other else key] = value
    return turned


def turned_series_rows(rows: Sequence, turned_ids: Any) -> Sequence:
    """``rows`` with each point of a reversed row read for the kept row's sides.

    ``turned_ids`` is :func:`turned_series_event_ids`' answer, so both names are
    proven. Every other point comes back as the same object in the same place,
    and without a reversed row ``rows`` itself comes back. A point of a source
    outside :data:`TURNABLE_SOURCES` is left out; `odds_snapshots` has no such
    column and holds sportsbooks only.
    """
    if not turned_ids:
        return rows
    out = []
    for row in rows:
        if row.event_id not in turned_ids:
            out.append(row)
        elif getattr(row, "source", "betting") in TURNABLE_SOURCES:
            out.append(_TurnedPoint(row))
    return out


def is_corner_flipped_absorbed(row: object) -> bool:
    """True when serve-time fold absorbed ``row`` with Home/Away reversed."""
    return bool(getattr(row, "_serve_fold_corner_flipped", False))


def oriented_series_event_ids(
    series_event_ids: Sequence[int], absorbed: Sequence = ()
) -> list[int]:
    """Filter corner-flipped absorbed ids out of oriented snapshot lookups."""
    flipped_ids = {
        row.id
        for row in absorbed
        if is_corner_flipped_absorbed(row)
        and getattr(row, "id", None) is not None
    }
    if not flipped_ids:
        return list(series_event_ids)
    return [eid for eid in series_event_ids if eid not in flipped_ids]


async def folded_series_event_ids(
    db, canonical_event_id: int, absorbed: Sequence = ()
) -> list[int]:
    """Ids safe to read an ORIENTED time series from for ``canonical_event_id``.

    ``absorbed`` rows (#3391) are appended WITHOUT :func:`orientation_agrees`:
    the serve-time fold that absorbed them already carries orientation in its
    own key, and a token-subset retest refuses ``LAFC`` / ``Los Angeles FC`` —
    see :mod:`app.utils.serve_fold_absorbed`.

    :func:`folded_event_ids` restricted to the rows whose home/away slots agree
    with the canonical's — see :func:`orientation_agrees`. The canonical is
    always first and always present, so an untagged event returns
    ``[canonical_event_id]`` and the caller compiles to exactly the read it had
    before this existed.

    One indexed lookup, same shape and cost as :func:`folded_event_ids` (the
    ``OR id =`` arm adds the canonical's own row so its names arrive in the same
    round trip). Errors are not swallowed, for the reason given there.
    """
    rows = (
        await db.execute(
            select(
                Event.id,
                Event.home_team_name,
                Event.away_team_name,
                Event.home_team_id,
                Event.away_team_id,
                Event.home_score,
                Event.away_score,
            ).where(
                or_(
                    Event.id == canonical_event_id,
                    tagged_duplicate_of(canonical_event_id),
                )
            )
        )
    ).all()

    canonical = next((r for r in rows if r[0] == canonical_event_id), None)
    if canonical is None:
        # The canonical itself did not come back (deleted mid-request). Say so
        # by returning the id anyway: the caller's query then finds nothing,
        # which is the truth, rather than folding ghosts onto a row that is gone.
        return [canonical_event_id]

    c_home_id = canonical[3] if len(canonical) > 3 else None
    c_away_id = canonical[4] if len(canonical) > 4 else None
    ids = [canonical_event_id] + [
        row[0]
        for row in rows
        if row[0] != canonical_event_id
        and read_orientation_agrees(
            canonical[1],
            canonical[2],
            row[1],
            row[2],
            canonical_home_id=c_home_id,
            canonical_away_id=c_away_id,
            other_home_id=row[3] if len(row) > 3 else None,
            other_away_id=row[4] if len(row) > 4 else None,
        )
    ]
    return _with_absorbed(ids, absorbed)


async def turned_series_event_ids(db, event) -> frozenset[int]:
    """``event``'s labelled rows that list its two players the other way round (#16534).

    Kept apart from :func:`folded_series_event_ids` on purpose: a caller that does
    not ask for this set can never read such a row as it stands, and one that does
    must turn every reading (:func:`turned_series_rows`). Empty, and without a
    lookup, for every sport but tennis. Errors are not swallowed, for the reason
    given in :func:`folded_event_ids`.
    """
    sport_key = loaded_sport_key(event)
    if not is_tennis_key(sport_key):
        return frozenset()
    rows = (
        await db.execute(
            select(
                Event.id,
                Event.home_team_name,
                Event.away_team_name,
                Event.home_team_id,
                Event.away_team_id,
            ).where(tagged_duplicate_of(event.id))
        )
    ).all()
    return frozenset(
        int(row[0])
        for row in rows
        if row[0] != event.id
        and read_sides_reversed(
            event.home_team_name,
            event.away_team_name,
            row[1],
            row[2],
            sport_key=sport_key,
            canonical_home_id=getattr(event, "home_team_id", None),
            canonical_away_id=getattr(event, "away_team_id", None),
            other_home_id=row[3] if len(row) > 3 else None,
            other_away_id=row[4] if len(row) > 4 else None,
        )
    )


def series_row_for_each_source(
    counts: dict[tuple[str, int], int], canonical_event_id: int
) -> dict[str, int]:
    """Pick ONE event row per source to draw that source's series from.

    ``counts`` maps ``(source, event_id)`` to how many snapshots that pair holds;
    the result maps each source to the single ``event_id`` whose readings should
    be plotted for it.

    One row per source, never a union, because the two rows' readings of the
    SAME source are two partial recordings of one price history, and
    concatenating them by timestamp interleaves a stray point into an otherwise
    clean line. Specimen: canonical 15305016 holds ``polymarket × 461`` while its
    ghost 15304989 holds ``polymarket × 1``; merging draws 462 points, one of
    which comes from somewhere else, and the defect it produces is a visible jag
    rather than an error.

    Richest wins, rather than "canonical wins", because the reason this fold
    exists is that the canonical is often the poorer row: on that same pair the
    ghost holds ``kalshi × 1,446`` and the canonical holds none. A rule that
    preferred the canonical would keep a 2-point stub over a 1,446-point curve
    the moment the canonical had any readings at all.

    Ties break to the canonical, then to the lowest id, so the chart a page draws
    does not depend on row order.
    """
    chosen: dict[str, int] = {}
    for source, event_id in sorted(counts):
        best = chosen.get(source)
        if best is None:
            chosen[source] = event_id
            continue
        rank = (counts[(source, event_id)], event_id == canonical_event_id, -event_id)
        best_rank = (counts[(source, best)], best == canonical_event_id, -best)
        if rank > best_rank:
            chosen[source] = event_id
    return chosen


def one_record_a_day(rows: Sequence, canonical_event_id: int, *, source: str) -> list:
    """``rows`` of a long past, each day of a source read from ONE record (#16831).

    :func:`series_row_for_each_source`, asked once a day (UTC). Asked once for a long
    past, it hands a source to the record that holds the most of it, and the days that
    only another record has go missing. Inside a day it is still one record, never a
    union, so nothing is interleaved.

    ``source`` names the column that says where a row was read.
    """

    def day(row: Any) -> tuple[str, date]:
        return getattr(row, source), row.captured_at.date()

    record = series_row_for_each_source(
        Counter((day(row), row.event_id) for row in rows), canonical_event_id
    )
    return [row for row in rows if record[day(row)] == row.event_id]


def latest_snapshot_for_each_bookmaker(snapshots, canonical_event_id: int) -> list:
    """One snapshot per bookmaker across the folded rows — the FRESHEST.

    `latest_odds_per_bookmaker_query` returns the latest row per
    ``(event, bookmaker)``, which is the right grouping for a PAGE of events and
    the wrong one for a folded pair: hand it two ids that both priced the fixture
    and Pinnacle comes back twice. That is not a cosmetic duplicate — the list
    feeds `aggregate_bookmaker_odds`, so a book present on both rows would be
    counted twice in the consensus and inflate the `bookmaker_count` the
    attribution mark prints ("Kalshi · Polymarket · 7 sportsbooks", D91).

    FRESHEST rather than `series_row_for_each_source`'s "richest", because these
    two pickers answer different questions. There the unit is a SERIES and the
    poorer row is a stub to be discarded whole; here the unit is one current
    price, and `captured_at` is the entire meaning of "latest" — the same key
    `latest_odds_per_bookmaker_query` already orders by WITHIN an event. Ties
    break to the canonical, then to the higher snapshot id, so a page does not
    depend on row order.

    🔴 **Orientation is the caller's job and it is not optional.** An
    `odds_snapshots` row stores `home_moneyline` / `home_win_probability` /
    `home_spread` — numbers whose meaning comes from ITS OWN event row's
    `home_team_name`, exactly like the `win_prob_snapshots` row in the section
    above. Fed ids from :func:`folded_event_ids` (the market fold, which does not
    check orientation, because a market names its own outcomes) this would print
    a crossed pair's prices with the two sides swapped: a confident, exactly
    inverted price rather than a missing one. Callers pass
    :func:`folded_series_event_ids`.
    """
    chosen: dict[str, object] = {}
    for snap in snapshots:
        bk = getattr(snap, "bookmaker", None)
        if not bk:
            continue
        ts = getattr(snap, "captured_at", None)
        cand_key = (
            ts is not None,
            ts,
            getattr(snap, "event_id", None) == canonical_event_id,
            getattr(snap, "id", None) or 0,
        )
        best = chosen.get(bk)
        if best is None:
            chosen[bk] = snap
            continue
        best_ts = getattr(best, "captured_at", None)
        best_key = (
            best_ts is not None,
            best_ts,
            getattr(best, "event_id", None) == canonical_event_id,
            getattr(best, "id", None) or 0,
        )
        if cand_key > best_key:
            chosen[bk] = snap
    # Bookmaker-ascending, which is the order the recursive walk already emits
    # for a single event — so an unfolded page's list is unchanged, element for
    # element, rather than merely equivalent as a set.
    return [chosen[book] for book in sorted(chosen)]


def group_latest_snapshots_by_event(
    snapshots,
    owner_by_event_id: dict[int, int],
) -> dict[int, list]:
    """Group snapshots by canonical owner id and pick one freshest row per bookmaker.

    Used by batch callers (events list cards, live three-way book extraction) so
    both list and event page run :func:`latest_snapshot_for_each_bookmaker`
    identically. Any snapshot whose ``event_id`` is absent from
    ``owner_by_event_id`` (for example an excluded corner-flipped twin) is
    ignored.
    """
    grouped: dict[int, list] = {}
    for snap in snapshots:
        snap_eid = getattr(snap, "event_id", None)
        if snap_eid is None:
            continue
        owner = owner_by_event_id.get(int(snap_eid))
        if owner is None:
            continue
        grouped.setdefault(owner, []).append(snap)
    return {
        owner: latest_snapshot_for_each_bookmaker(owner_snaps, owner)
        for owner, owner_snaps in grouped.items()
    }


# ── Folding a READING is not folding a SERIES (#3810 Fold A) ─────────────────
#
# The series fold above gave the CHART the ghost's rows. The hero number is a
# different read: `compute_aggregate_probability` does not look at
# `win_prob_snapshots` at all, it looks at the `win_probability_sources` JSONB
# on the row being rendered. So on a tagged pair the chart can now draw Kalshi
# while the big number above it still blends only what happened to land on the
# canonical — and on the 12 measured US Open pairs, 11 of them have Kalshi on
# the ghost and none on the canonical.
#
# Three user-visible things read this one dict, which is why the fold has to be
# applied to the dict rather than to the aggregate:
#
#   the hero number       `compute_aggregate_probability`
#   the confidence bars   `confidenceFromSources({sourceCount: keys.length})`  (#490)
#   the hero's age stamp  MAX(`updated_at`) across the sources
#
# Folding only the number would light three bars' worth of evidence into a
# two-bar hero and date it from the wrong set. They are one ship.


STALE_BETTING_OVERRIDE_AGE = timedelta(hours=72)


def _aware_source_timestamp(entry: Any) -> Optional[datetime]:
    """Parse an aware ``updated_at`` datetime from a source entry, or ``None``."""
    if not isinstance(entry, dict):
        return None
    raw = entry.get("updated_at")
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else None
    return None


def _positive_book_count(raw: Any) -> Optional[int]:
    if isinstance(raw, bool) or not isinstance(raw, int) or raw <= 0:
        return None
    return raw


def sync_twin_betting_book_count(
    merged: dict, twin_sources: Optional[dict]
) -> None:
    """Keep ``betting_book_count`` aligned with the twin supplying ``betting`` (#13496)."""
    count = _positive_book_count(
        twin_sources.get("betting_book_count")
        if isinstance(twin_sources, dict)
        else None
    )
    if count is not None:
        merged["betting_book_count"] = count
    else:
        merged.pop("betting_book_count", None)


def apply_scheduled_stale_betting_override(
    merged: dict,
    sorted_folded_rows: Sequence[tuple[int, dict | None]],
    *,
    event_status: Optional[str] = None,
    now: Optional[datetime] = None,
) -> Optional[int]:
    """Replace a scheduled >72h ``betting`` reading with a fresher twin's (#13496)."""
    if event_status != "scheduled":
        return None
    from app.utils.aggregation import parse_source_entry

    cur_val, _ = parse_source_entry(merged.get("betting"))
    cur_ts = _aware_source_timestamp(merged.get("betting"))
    if cur_val is None or cur_ts is None:
        return None
    ref_now = now if now is not None else datetime.now(timezone.utc)
    if ref_now - cur_ts <= STALE_BETTING_OVERRIDE_AGE:
        return None

    best_twin_id: Optional[int] = None
    best_twin_sources: Optional[dict] = None
    best_entry: Any = None
    best_ts = cur_ts
    for twin_id, twin_sources in sorted_folded_rows:
        if not isinstance(twin_sources, dict):
            continue
        entry = twin_sources.get("betting")
        cand_val, _ = parse_source_entry(entry)
        cand_ts = _aware_source_timestamp(entry)
        if cand_val is None or cand_ts is None:
            continue
        if cand_ts > best_ts:
            best_ts = cand_ts
            best_twin_id = twin_id
            best_twin_sources = twin_sources
            best_entry = entry

    if best_entry is None or best_twin_id is None:
        return None
    merged["betting"] = best_entry
    sync_twin_betting_book_count(merged, best_twin_sources)
    return best_twin_id


def merge_probability_sources(
    canonical_sources: dict | None,
    folded_rows: list[tuple[int, dict | None]],
    *,
    event_status: Optional[str] = None,
    now: Optional[datetime] = None,
) -> dict:
    """The canonical's own readings, plus any source only its folded twins hold.

    GAP-FILL — and deliberately NOT the "richest wins" rule
    :func:`series_row_for_each_source` uses. A series has a size, so two partial
    recordings of one source can be compared and the better one chosen. A
    point-in-time reading has no size: there is nothing to prefer a twin's copy
    ON. So the canonical's own reading always wins and a twin may only supply a
    source the canonical does not hold at all, which keeps this strictly
    ADDITIVE — no page that renders a correct number today can have that number
    replaced by this fold, only joined by a venue that was already ours.

    Exception (#13496): on a ``scheduled`` event whose canonical ``betting``
    reading carries an aware ``updated_at`` older than 72 hours, the freshest
    newer ``betting`` reading held by a folded twin supersedes it (alongside
    that twin's ``betting_book_count``), and any twin supplying ``betting``
    also supplies its ``betting_book_count`` so ``hero_sportsbook_count``
    and the attribution mark match the books behind the number.

    Only keys in ``SOURCE_WEIGHTS`` are folded. This column is a shared JSONB
    bag: it also carries ``statpal_plays`` and ``statpal_injuries`` as ARRAYS
    and ``_``-prefixed metadata. Those are content, not readings, and moving one
    row's play-by-play onto another row is a different question from blending
    its probability.

    "Does the canonical already hold it?" is decided by
    :func:`parse_source_entry`, never by key presence. A ``None`` write stores
    JSON ``null``, which is a PRESENT key carrying no reading — a fold that
    tested ``in`` would decline to fill the exact gap it exists for.

    Twins are consumed in ascending id order so that a hero, its confidence bars
    and its age stamp do not depend on the order the database returned rows in.
    """
    merged, _owners = merge_probability_sources_with_owners(
        0,
        canonical_sources,
        folded_rows,
        event_status=event_status,
        now=now,
    )
    return merged


def merge_probability_sources_with_owners(
    canonical_id: int,
    canonical_sources: dict | None,
    folded_rows: list[tuple[int, dict | None]],
    *,
    event_status: Optional[str] = None,
    now: Optional[datetime] = None,
) -> tuple[dict, dict[str, int]]:
    """The same gap-fill (and stale scheduled ``betting`` supersede), retaining owners."""
    from app.utils.aggregation import SOURCE_WEIGHTS, parse_source_entry

    merged = dict(canonical_sources or {})
    held = {k for k, v in merged.items() if parse_source_entry(v)[0] is not None}
    owners = {key: canonical_id for key in held if key in SOURCE_WEIGHTS}
    sorted_rows = sorted(folded_rows, key=lambda row: row[0])

    for twin_id, twin_sources in sorted_rows:
        for key, entry in (twin_sources or {}).items():
            if key in held or key not in SOURCE_WEIGHTS:
                continue
            if parse_source_entry(entry)[0] is None:
                continue
            merged[key] = entry
            held.add(key)
            owners[key] = twin_id
            if key == "betting":
                sync_twin_betting_book_count(merged, twin_sources)

    override_owner = apply_scheduled_stale_betting_override(
        merged,
        sorted_rows,
        event_status=event_status,
        now=now,
    )
    if override_owner is not None:
        owners["betting"] = override_owner
    return merged, owners


def merge_opening_line(
    canonical_home,
    canonical_away,
    folded_rows: list[tuple[int, object, object]],
) -> tuple:
    """The canonical's own opening line, or a twin's when it has none. #5853.

    ═══ WHY THE SOURCES FOLD DOES NOT ALREADY COVER THIS ═══

    :func:`merge_probability_sources` folds the JSONB bag, and on a LIVE card
    that bag is the number. On a SETTLED card it is not: the card prints
    "Pre-match · sportsbooks" from ``opening_odds``, which is served from the
    ``Event.opening_*`` COLUMNS and has never been in the bag. So the Bundesliga
    specimen this exists for — canonical 15310934 ``Mainz``, suppressed twin
    15297803 ``FSV Mainz 05`` holding ``opening_home_probability = 0.6937`` —
    is not reached by the fold that already shipped, and its card was the only
    one of nine on that rail printing no percentage at all (measured on
    production 2026-09-13 09:5xZ, ``GET /api/leagues/soccer_germany_bundesliga``:
    ``home_win_probability: null``, no ``opening_odds`` key, no ``current_odds``).

    ═══ THE RULE ═══

    GAP-FILL, the same doctrine as the sources fold and for the same reason: a
    page that prints a correct pair today can never have it replaced, only
    supplied where there was nothing. Three clauses carry that:

    * **Both halves must be absent** before anything is folded. A canonical
      holding a home probability keeps its own pair untouched. The stricter
      "both" — rather than the formatter's own gate, which only reads
      ``opening_away_probability`` when the home half is set — is what makes
      this provably additive: with either half present, the return is the
      canonical's own two values.
    * **A pair travels as a pair.** Taking the home from one row and the away
      from another states two rows' openings as one line; they are medians taken
      at different moments over different sportsbooks (#1841) and need not sum
      to 1. A twin supplies both of its values or neither.
    * **Only a twin whose own home half is set** can supply the pair, and twins
      are consumed in ascending id order, so a card cannot flicker between two
      twins' readings across two requests.

    Orientation is the caller's job and is already done: an opening line is a
    HOME probability, so folding one from a row that disagrees about which side
    is home prints one team's number under the other's name. Both batch callers
    filter on :func:`orientation_agrees` before a row reaches here — the same
    gate, for the same hazard, as the sources fold.
    """
    if canonical_home is not None or canonical_away is not None:
        return canonical_home, canonical_away

    for _twin_id, twin_home, twin_away in sorted(folded_rows, key=lambda row: row[0]):
        if twin_home is not None:
            return twin_home, twin_away
    return canonical_home, canonical_away


class FoldedBlendView:
    """``event`` with its folded ``win_probability_sources``, nothing else changed.

    🔴 The point of this class is that it CANNOT write. Acceptance 4 of #3810 is
    "read-side only": ruling 048 permits reading a ghost's content onto the page
    and does not permit ``UPDATE events SET win_probability_sources``. Assigning
    the merged dict onto the ORM row would be the obvious way to fold every
    reader at once, and it is exactly the thing that must not happen — the row
    is live in an async session, so a later flush would persist it (and gotcha
    #4 says JSONB ORM assignment is unreliable even when you DO want the write).
    A wrapper makes the read-only-ness structural rather than a convention a
    future editor has to know about.

    A proxy rather than a ``SimpleNamespace`` copy, because
    ``compute_aggregate_probability`` reaches for ``espn_win_prob_home`` and
    ``opening_home_probability`` through ``getattr(event, name, None)``: a
    hand-copied shim that missed one would not raise, it would silently drop the
    hero to its next fallback tier. Forwarding everything cannot miss a field.

    ``opening`` is the OPTIONAL second half, added by #5853. It is a
    ``(home, away)`` pair or ``None``, and when it is ``None`` — every caller
    that predates the opening fold — both attributes fall through ``__getattr__``
    to the row, so the view is byte-for-byte the one those callers had. See
    :func:`merge_opening_line` for why a pair and not two arguments.
    """

    def __init__(self, event, sources: dict | None, opening: tuple | None = None):
        self._event = event
        self.win_probability_sources = sources
        if opening is not None:
            # Set together or not at all: half an opening line is a home
            # probability with nothing to state it against.
            self.opening_home_probability, self.opening_away_probability = opening

    def __getattr__(self, name):
        # `_event` is set in `__init__`, so a lookup of it here means the object
        # is half-built (unpickling, a subclass that skipped `super().__init__`).
        # Raising rather than recursing turns that into an AttributeError
        # instead of a RecursionError.
        if name == "_event":
            raise AttributeError(name)
        return getattr(self._event, name)


async def folded_probability_sources(db, event, absorbed: Sequence = ()) -> dict:
    """``event``'s readings, plus any source only its suppressed twins hold.

    ``absorbed`` rows (#3391) join the tagged twins after them, orientation
    taken from the fold that absorbed them — the same readings, by the same
    additive merge, that the card already carries as ``merged_sources``.

    One indexed lookup against ``ix_events_event_tags`` — the same shape and
    cost as :func:`folded_event_ids` (~0.06 ms / 5 blocks). The canonical is
    deliberately NOT in the query: the caller already holds that row, so this
    reads only the tagged twins, and an untagged event pays one lookup that
    returns nothing and gets its own dict straight back.

    Orientation is checked for exactly the reason the series fold checks it, and
    the hazard is if anything sharper here. A ``win_probability_sources`` entry
    is a HOME win probability, a number whose meaning comes from its own row's
    ``home_team_name``; fold a twin that disagrees about which player is home
    and the hero prints one player's number under the other's name — a single
    confident percentage, with no curve shape for a reader to notice is wrong.

    Errors are not swallowed, for the reason given in :func:`folded_event_ids`.
    """
    sources, _revision = await folded_probability_sources_with_revision(
        db, event, absorbed
    )
    return sources


def _fold_row(row) -> tuple:
    """``(id, home, away, sources, rev, tagged, home_id, away_id, home_score, away_score)`` off one fold row.

    A production ``Row`` has all ten columns. The route rigs that answer this
    lookup by hand predate #9051 / Call 316 / #15604 and hand back narrower
    twin rows: those came from the tagged-only query, so they are tagged, and
    they carry no revision, which :func:`~app.utils.wps_revision.fold_revision_vector`
    turns into "no claim" for the whole vector, never into a zero.
    """
    rev = row[4] if len(row) > 4 else None
    tagged = bool(row[5]) if len(row) > 5 else True
    home_id = row[6] if len(row) > 6 else None
    away_id = row[7] if len(row) > 7 else None
    home_score = row[8] if len(row) > 8 else None
    away_score = row[9] if len(row) > 9 else None
    return (
        row[0],
        row[1],
        row[2],
        row[3],
        rev,
        tagged,
        home_id,
        away_id,
        home_score,
        away_score,
    )


async def folded_probability_sources_with_revision(
    db, event, absorbed: Sequence = ()
) -> tuple[dict, dict[str, int] | None]:
    """:func:`folded_probability_sources`, plus the fold's revision vector (#9051).

    The vector is ``{"<row_id>": win_probability_sources_rev}`` for the
    canonical, every orientation-agreeing twin and every absorbed row: every row
    whose bag this fold READ, whether or not it contributed a source. A twin
    whose only source was just removed contributes nothing to the new fold, and
    its bumped revision is what tells a client the old fold is stale.

    🔴 ONE STATEMENT, ONE SNAPSHOT (CERT-3625). The canonical is read HERE, with
    its twins and absorbed rows, not taken off the ORM row the caller loaded
    earlier. With two reads, a canonical and a twin removal committed between
    them served the canonical's OLD bag beside the twin's NEW one: a fold no
    instant of the database ever held, under a vector `{canonical: 0, twin: 1}`
    that a client would adopt as newer than `{0, 0}`. In one statement every
    bag and every revision come from the same snapshot, so the vector names a
    state that existed, and a later read's vector is at least as large in every
    component (``app/utils/wps_revision.py``).

    A row the statement does not return (deleted meanwhile, or a rig that does
    not answer it) keeps the bag the caller holds, exactly as before #9051, and
    the vector is ``None``: a fold that is not one snapshot makes no claim.
    Orientation and the tagged-then-absorbed order are unchanged.
    """
    merged, _owners, revision = await folded_probability_state(db, event, absorbed)
    return merged, revision


async def folded_probability_state(db, event, absorbed: Sequence = ()):
    """Raw policy bag, source owners and revisions from the same fold read."""
    canonical_sources, oriented, revision, turned_ids = await _read_fold(
        db, event, absorbed, bags=True,
    )
    merged, owners = merge_probability_sources_with_owners(
        event.id,
        canonical_sources,
        [(twin_id, sources) for twin_id, sources, _ in oriented],
        event_status=getattr(event, "status", None),
    )
    # A live preview lays its owner's pushed price on this page as it comes, and
    # a reversed row's price speaks for the other player. So such a row is never
    # named as an owner: `-id` is no row's id, every preview for that source is
    # refused, and the page waits for the stored number (#16534).
    owners = {
        k: -owner if owner in turned_ids else owner for k, owner in owners.items()
    }
    return merged, owners, revision


async def folded_revision_vector(
    db, event, absorbed: Sequence = ()
) -> dict[str, int] | None:
    """:func:`folded_probability_sources_with_revision`'s vector alone (#10090).

    The same one statement, rows, orientation, absorbed order and snapshot
    rule, without the price bags: a caller that needs only which rows the fold
    reads and at what revision (the history coverage prefix) never pays to read
    or merge them. Errors are not swallowed.
    """
    _canonical_sources, _oriented, revision, _turned = await _read_fold(
        db, event, absorbed, bags=False
    )
    return revision


async def _read_fold(db, event, absorbed: Sequence, *, bags: bool):
    """``(canonical bag, [(row_id, bag, rev)], vector, turned ids)`` from the
    fold's one statement. With ``bags=False`` the bag column is not selected and
    every bag read off the statement is ``None``. A bag of a row in ``turned ids``
    is already read for the kept row's sides (:func:`turned_sources`)."""
    from app.utils.wps_revision import fold_revision_vector

    absorbed_by_id = {row.id: row for row in absorbed if row.id != event.id}
    columns = [Event.id, Event.home_team_name, Event.away_team_name]
    if bags:
        columns.append(Event.win_probability_sources)
    rows = (
        await db.execute(
            select(
                *columns,
                Event.win_probability_sources_rev,
                tagged_duplicate_of(event.id).label("tagged"),
                Event.home_team_id,
                Event.away_team_id,
                Event.home_score,
                Event.away_score,
            ).where(
                or_(
                    Event.id == event.id,
                    tagged_duplicate_of(event.id),
                    Event.id.in_(sorted(absorbed_by_id)),
                )
            )
        )
    ).all()
    read = {}
    for row in rows:
        if not bags:
            row = (*row[:3], None, *row[3:])
        row_id, home, away, sources, rev, tagged, home_id, away_id, home_score, away_score = _fold_row(row)
        read[row_id] = (home, away, sources, rev, tagged, home_id, away_id, home_score, away_score)

    one_snapshot = event.id in read
    if one_snapshot:
        canonical_sources, canonical_rev = read[event.id][2], read[event.id][3]
        canonical_home_id = (
            read[event.id][5]
            if read[event.id][5] is not None
            else getattr(event, "home_team_id", None)
        )
        canonical_away_id = (
            read[event.id][6]
            if read[event.id][6] is not None
            else getattr(event, "away_team_id", None)
        )
        canonical_home_score = (
            read[event.id][7]
            if read[event.id][7] is not None
            else getattr(event, "home_score", None)
        )
        canonical_away_score = (
            read[event.id][8]
            if read[event.id][8] is not None
            else getattr(event, "away_score", None)
        )
    else:
        canonical_sources = event.win_probability_sources
        canonical_rev = None
        canonical_home_id = getattr(event, "home_team_id", None)
        canonical_away_id = getattr(event, "away_team_id", None)
        canonical_home_score = getattr(event, "home_score", None)
        canonical_away_score = getattr(event, "away_score", None)

    sport_key = loaded_sport_key(event)
    turned_ids: set[int] = set()
    oriented = []
    for row_id, (home, away, sources, rev, tagged, other_home_id, other_away_id, other_home_score, other_away_score) in read.items():
        if row_id == event.id or not tagged:
            continue
        sides = (event.home_team_name, event.away_team_name, home, away)
        side_ids = {
            "canonical_home_id": canonical_home_id,
            "canonical_away_id": canonical_away_id,
            "other_home_id": other_home_id,
            "other_away_id": other_away_id,
        }
        if read_orientation_agrees(*sides, **side_ids):
            if bags and scores_are_swapped(
                canonical_home_score,
                canonical_away_score,
                other_home_score,
                other_away_score,
            ):
                sources = strip_espn_sources(sources)
        elif read_sides_reversed(*sides, sport_key=sport_key, **side_ids):
            sources = turned_sources(sources)
            turned_ids.add(row_id)
        else:
            continue
        oriented.append((row_id, sources, rev))
    seen = {twin_id for twin_id, _, _ in oriented}
    for row_id in sorted(absorbed_by_id):
        if row_id in seen:
            continue
        absorbed_row = absorbed_by_id[row_id]
        if row_id in read:
            raw_bag, row_rev = read[row_id][2], read[row_id][3]
        else:
            one_snapshot = False
            raw_bag, row_rev = absorbed_row.win_probability_sources, None
        if bags and is_corner_flipped_absorbed(absorbed_row) and raw_bag:
            ok, turned = flip_probability_sources(raw_bag)
            raw_bag = turned if ok else None
        oriented.append((row_id, raw_bag, row_rev))

    revision = (
        fold_revision_vector(
            event.id, canonical_rev, [(twin_id, rev) for twin_id, _, rev in oriented]
        )
        if one_snapshot
        else None
    )
    return canonical_sources, oriented, revision, turned_ids


def _tag_elements(tags: object) -> list[str]:
    """``event_tags`` as a list of strings, whatever shape the driver handed back.

    JSONB arrives from asyncpg as a real ``list``, which is the production path
    and the first branch. The guard suite's SQLite renders the same column as
    the serialised text (that is the whole reason
    :class:`_TaggedDuplicateOf` carries a portable ``LIKE`` arm at all), so a
    ``str`` is decoded rather than iterated — iterating one would yield single
    CHARACTERS and match no tag, which is a batch that silently folds nothing
    while every Postgres test stays green.

    Anything else, and anything that fails to decode, is no tags. This is a
    read-side accelerator: an unparseable bag means the batch declines to fold
    that row and the surface prints exactly what it prints today.
    """
    if isinstance(tags, list):
        return [t for t in tags if isinstance(t, str)]
    if isinstance(tags, str):
        try:
            decoded = json.loads(tags)
        except ValueError:
            return []
        if isinstance(decoded, list):
            return [t for t in decoded if isinstance(t, str)]
    return []


#: How many `@>` arms may share one statement (#3937).
#:
#: `@>` is the ONLY form `ix_events_event_tags` can serve — it is a
#: `gin (event_tags jsonb_path_ops)` index, and `jsonb_path_ops` supports
#: containment and nothing else. The obvious one-arm alternative was measured on
#: production and is a SEQ SCAN: `event_tags ?| array[...]` took 2.18 s for 8
#: tags and 10.3 s for 500, against 3 ms and ~125 ms for the equivalent `OR` of
#: `@>` arms. So the width has to be managed rather than designed away.
#:
#: Measured on production 2026-09-08 (EXPLAIN ANALYZE, planning + execution):
#:
#:      10 arms    5 ms          100 arms   32 ms
#:      25 arms    6 ms          200 arms   31 ms
#:      50 arms    9 ms          500 arms  ~125 ms, and the planner stopped
#:                                         returning stable timings there
#:
#: CHUNKED RATHER THAN CAPPED. A cap would fold the first N events and silently
#: leave the rest on the divergent number — the exact shape of bug this ship
#: exists to remove, reintroduced as a "limit". Chunking folds every event
#: whatever the page size and only costs an extra round trip per 100.
_FOLD_BATCH_ARMS = 100


def _is_postgres_bind(db: Any) -> bool:
    """Return True when ``db`` wraps an active PostgreSQL engine or connection."""
    for candidate in (
        db,
        getattr(db, "_session", None),
        getattr(db, "base", None),
        getattr(db, "sync_session", None),
    ):
        bind = getattr(candidate, "bind", None) if candidate is not None else None
        dialect = getattr(bind, "dialect", None)
        if getattr(dialect, "name", None) == "postgresql":
            return True
    return False


async def _folded_twins_batch(db, events) -> tuple[dict, dict]:
    """``(canonicals, twins-by-canonical)`` for a page, in ONE lookup (#3937).

    The shared half of both batch folds: which suppressed row belongs to which
    canonical, and does its orientation agree. Split out by #5853 so that the
    sources fold and the opening-line fold cannot answer that question two ways
    — the attribution is the part with the hazard in it (a twin tagged against
    two canonicals on one page, an inverted pair), and a second copy of it is
    how two readings of one card start to drift.

    Twin rows carry everything either fold needs, so adding the opening columns
    costs no extra round trip: they are two more columns on a row the statement
    was already returning.

    A twin is ``(id, sources, opening home, opening away, turned)``. ``turned`` is
    True for a row that lists the two players the other way round (#16534): its
    numbers here are already the canonical's way round, its stored history is not.
    """
    canonicals = {int(event.id): event for event in events}
    if not canonicals:
        # `or_()` of nothing compiles to a constant-false WHERE, so this is a
        # round trip that cannot return a row. Skip it rather than pay it.
        return {}, {}

    by_tag = {duplicate_tag(cid): cid for cid in canonicals}

    ordered = sorted(canonicals)
    batch_columns = (
        Event.id,
        Event.home_team_name,
        Event.away_team_name,
        Event.win_probability_sources,
        Event.event_tags,
        Event.opening_home_probability,
        Event.opening_away_probability,
        Event.home_team_id,
        Event.away_team_id,
        Event.home_score,
        Event.away_score,
    )
    branches = [
        select(*batch_columns).where(
            or_(
                *(
                    tagged_duplicate_of(cid)
                    for cid in ordered[start : start + _FOLD_BATCH_ARMS]
                )
            )
        )
        for start in range(0, len(ordered), _FOLD_BATCH_ARMS)
    ]
    if _is_postgres_bind(db) and len(branches) > 1:
        # One round trip for the page, and every branch keeps its own BitmapOr.
        #
        # NOT a join against `unnest(tags)` (#16611, live Dec 14 to 23, 2026). The
        # planner does not know a joined tag and guesses that it matches 1% of
        # `events`, which prices the whole table about as low as the index. It read
        # the whole table in some runs and not in others: up to 1,790 lookups a day
        # were cancelled at their time limit and up to 1,116 more reached the slow
        # log, against none and 0 to 2 before. With the ids as constants the same
        # statistics say "a handful of rows", and the index wins by far.
        branches = [union_all(*branches)]
    rows: list[tuple] = []
    for statement in branches:
        rows.extend((await db.execute(statement)).all())

    folded: dict[int, list[tuple]] = {}
    seen_twin_ids: set[int] = set()
    for row in rows:
        twin_id, home, away, sources, tags, open_home, open_away = row[:7]
        twin_int = int(twin_id)
        if twin_int in seen_twin_ids:
            continue
        seen_twin_ids.add(twin_int)
        other_home_id = row[7] if len(row) > 7 else None
        other_away_id = row[8] if len(row) > 8 else None
        other_home_score = row[9] if len(row) > 9 else None
        other_away_score = row[10] if len(row) > 10 else None
        # One twin may be tagged against several canonicals on this page. Reading
        # ITS OWN tags is what attributes it to the right one: the `OR` above
        # tells us the row matched SOME arm, never which, and guessing would fold
        # a different match's venue onto the card.
        for tag in _tag_elements(tags):
            canonical_id = by_tag.get(tag)
            if canonical_id is None or canonical_id == twin_id:
                continue
            canonical = canonicals[canonical_id]
            sides = (canonical.home_team_name, canonical.away_team_name, home, away)
            side_ids = {
                "canonical_home_id": getattr(canonical, "home_team_id", None),
                "canonical_away_id": getattr(canonical, "away_team_id", None),
                "other_home_id": other_home_id,
                "other_away_id": other_away_id,
            }
            if not read_orientation_agrees(*sides, **side_ids):
                if read_sides_reversed(
                    *sides, sport_key=loaded_sport_key(canonical), **side_ids
                ):
                    # #16534: the row's two opening halves change places too.
                    folded.setdefault(canonical_id, []).append(
                        (twin_id, turned_sources(sources), open_away, open_home, True)
                    )
                continue
            twin_sources = (
                strip_espn_sources(sources)
                if scores_are_swapped(
                    getattr(canonical, "home_score", None),
                    getattr(canonical, "away_score", None),
                    other_home_score,
                    other_away_score,
                )
                else sources
            )
            folded.setdefault(canonical_id, []).append(
                (twin_id, twin_sources, open_home, open_away, False)
            )

    return canonicals, folded


async def folded_probability_sources_batch(db, events) -> dict[int, dict]:
    """:func:`folded_probability_sources` for a whole page, in ONE lookup (#3937).

    Same answer as calling the singular form per event — the batch is a cost
    change, not a semantics change, and ``test_the_batch_agrees_with_the_singular_fold``
    pins that equivalence rather than trusting it.

    The reason it has to exist rather than the hub just looping: a list surface
    renders up to ``MAX_BLEND_EVENTS`` fixtures, and a per-row fold is an N+1 —
    the same sizing that kept the hub and the list formatter OUT of #3810's
    Fold A and left #3903's one-number ship able to reopen. One ``OR`` of
    ``@>`` arms is a single BitmapOr over ``ix_events_event_tags``, so a page of
    400 costs one round trip instead of 400.

    Returns an entry for EVERY event passed, folded or not, so a caller can
    index the result unconditionally; an event with no twins gets its own
    ``win_probability_sources`` back. Errors are not swallowed, for the reason
    given in :func:`folded_event_ids`.
    """
    canonicals, folded = await _folded_twins_batch(db, events)
    return {
        canonical_id: merge_probability_sources(
            event.win_probability_sources,
            [
                (twin_id, sources)
                for twin_id, sources, *_ in folded.get(canonical_id, [])
            ],
            event_status=getattr(event, "status", None),
        )
        for canonical_id, event in canonicals.items()
    }


@dataclass(frozen=True)
class FoldedCardNumbers:
    """Both numbers one card can inherit from the row it suppresses. #5853."""

    win_probability_sources: dict
    """What :func:`merge_probability_sources` decided — the LIVE card's number."""

    opening: tuple
    """``(home, away)`` from :func:`merge_opening_line` — the SETTLED card's."""

    absorbed_ids: tuple[int, ...] = ()
    """Proven twins whose pregame history can fill a missing venue reading. Never
    a reversed row (#16534): its stored history stands the other way round."""


async def folded_card_numbers_batch(db, events) -> dict[int, FoldedCardNumbers]:
    """Both folds for a whole page, in the SAME lookup the sources fold pays.

    A card prints one of two pre-match numbers depending on where the fixture is
    in its life — the blend while it is live, the opening line once it is over —
    and a surface that folds only the first leaves the settled half of its own
    rail reading blank. That is #5853: the Bundesliga results rail served eight
    cards with a percentage and one with none, and the one had a suppressed twin
    holding the opening line the other eight print.

    Returns an entry for EVERY event passed, folded or not, exactly as
    :func:`folded_probability_sources_batch` does and for the same reason: an
    untwinned event gets its own two numbers back, so a caller indexes the
    result unconditionally and a miss degrades to today's card rather than to a
    blank one.

    Errors are not swallowed here either. A caller that would rather serve an
    unfolded rail than a 500 catches them at ITS OWN boundary, where it knows
    what the page is worth (``teams.py`` and ``league_futures.py`` both do).
    """
    canonicals, folded = await _folded_twins_batch(db, events)
    return {
        canonical_id: FoldedCardNumbers(
            win_probability_sources=merge_probability_sources(
                event.win_probability_sources,
                [
                    (twin_id, sources)
                    for twin_id, sources, *_ in folded.get(canonical_id, [])
                ],
                event_status=getattr(event, "status", None),
            ),
            opening=merge_opening_line(
                event.opening_home_probability,
                event.opening_away_probability,
                [
                    (twin_id, open_home, open_away)
                    for twin_id, _s, open_home, open_away, _turned in folded.get(
                        canonical_id, []
                    )
                ],
            ),
            absorbed_ids=tuple(
                sorted(twin[0] for twin in folded.get(canonical_id, []) if not twin[4])
            ),
        )
        for canonical_id, event in canonicals.items()
    }
