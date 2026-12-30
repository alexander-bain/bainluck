"""The MERGE rail's repoint step — the operation ``event_fk_inventory`` refuses to name.

WHY THIS IS A SEPARATE MODULE FROM ``event_fk_inventory``
--------------------------------------------------------

``event_fk_inventory.Disposition`` is deliberately ``Literal["SUBSTANCE", "POINTER"]``
with **no ``TRANSFER``**, and that absence is load-bearing for the PRUNE rail: ruling
048's whole harm requires a repoint, and ``SET event_id = :keep`` before a delete is
exactly how 5,142 / 540 / 2,097 rows of one game's data landed on another's
(#1779/#1798). A vocabulary that cannot spell the harmful operation cannot be extended
into it by a well-meaning patch, so the prune rail's inventory does not spell it.

The MERGE rail is a **different rail with a different contract**. It repoints on
purpose, on a pair that ``event_merge_invariant.assert_mergeable`` plus
``event_absorption_guard.assert_absorbable_now`` have proven to be the same game — an
id-anchored correspondence, not a name-and-time guess. That authorized operation needs
somewhere to live that is not the prune rail's vocabulary. This is that place. The two
modules share the *derivation* of which tables exist and share nothing else.

WHAT THIS FIXES (``C-DELETE-RAIL-PRE`` finding R4, merge half)
--------------------------------------------------------------

Three rails transferred-then-DELETEd against a **hand-listed tuple of eight** tables
while SQLAlchemy metadata declared **ten** FKs to ``events.id``. The two omissions
failed in opposite directions, and neither was visible in any response:

* ``game_moments.event_id`` is ``ON DELETE CASCADE`` — the loser's moments were
  **silently destroyed** by every merge, named in no response and counted in no total.
* ``ranking_judgments.event_id`` has **no** ``ON DELETE`` action — a merge whose loser
  held a human judgment **failed** with an FK violation.

The fix is not "add the two tables", because that is the same hand-list one commit
later. The list is **derived from the schema on every call** (see
``event_fk_tables``), so it cannot go short again.

THE COLLISION THE DERIVATION EXPOSES
------------------------------------

Two of the ten children carry a UNIQUE constraint that **includes ``event_id``**, so a
plain ``UPDATE ... SET event_id = :keep`` can violate it — and the merge rail's whole
population is pairs of rows describing the SAME game, which is precisely when both
sides hold a child with the same key:

* ``game_moments (event_id, dedupe_key)`` — newly repointed by this change.
  ``canonical_dedupe_key`` is the *source play's* identity (``m2:<source>:p<play id>``
  or a content digest); it is deliberately NOT event-scoped in its value, because the
  constraint carries ``event_id``. Two duplicate rows of one game that both ran the
  moments engine over the same provider feed therefore produce **byte-identical**
  keys. Colliding on merge is the expected case, not the rare one.
* ``odds_aggregated (event_id, period_start)`` — **already in the shipped eight**, so
  this rail could already raise ``IntegrityError`` today whenever both duplicates held
  an aggregate for the same period. Found while deriving the list; fixed here rather
  than left standing next to its identical twin.

Both are handled by a **pre-dedupe**, not an exception and not a refusal: repoint only
the rows the survivor has no equivalent of, then delete the redundant remainder. A
refusal would block the merge of exactly the duplicates this rail exists to clean up,
and both collision classes are redundant observations — the survivor already holds a
row for that same source play / that same period of that same game. Nothing is lost
that is not already present under the keeper.

The remainder is **deleted explicitly rather than left to the FK**, for both halves of
R4's lesson: ``odds_aggregated`` is ``NO ACTION`` so leaving it would fail the parent
DELETE, and ``game_moments`` is ``CASCADE`` so leaving it would vanish unnamed. Every
dropped row is counted and returned, because an effect nothing in the output mentions
is an effect nobody reviews.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import text as sa_text

from app.services.anchor_channel import duplicate_tag
from app.utils.event_fk_inventory import derive_event_child_tables

logger = logging.getLogger(__name__)

#: Children whose UNIQUE constraint INCLUDES ``event_id``, mapped to the OTHER columns
#: in that constraint. A repoint into an occupied key violates these, so they take the
#: pre-dedupe path below instead of a plain UPDATE.
#:
#: Restated rather than derived, and on purpose: the derivation answers "which tables"
#: (that is the part that drifted), while *which* unique key is the semantically right
#: one to dedupe on is a judgment about what the rows MEAN — that the survivor's copy
#: is the same observation, so the loser's is redundant. That judgment cannot be read
#: off a catalog. ``test_merge_rail_fk_repoint_r4.py`` asserts this dict stays in sync
#: with metadata in BOTH directions, so a new event-scoped unique constraint turns CI
#: red instead of turning merges into IntegrityErrors.
EVENT_SCOPED_UNIQUE_KEYS: dict[str, tuple[str, ...]] = {
    "game_moments": ("dedupe_key",),
    "odds_aggregated": ("period_start",),
    # #2927. `uq_event_participant_slot` is UNIQUE (event_id, side, position),
    # so two rows for one game — the twin case merges exist to fix — both hold
    # a `(home, 0)` and repointing the loser's onto the survivor raises
    # IntegrityError. Caught by this file's own sync test before it could:
    # the merge rail would have started failing the first time a merged event
    # had participants, which is the failure mode this dict exists to prevent.
    #
    # THE JUDGMENT, which is the part a catalog cannot supply: the survivor's
    # `(side, position)` slot and the loser's are the SAME slot in the same
    # fixture, so the loser's row is redundant and is dropped, named and
    # counted, exactly as `game_moments` is. Deduping on the slot rather than on
    # `entity_name` is deliberate — if the two rows disagree about WHO is in
    # that slot, that is a matching defect to file under #2693, and silently
    # keeping both would turn one singles fixture into a four-person side.
    "event_participants": ("side", "position"),
}


def event_fk_tables() -> tuple[str, ...]:
    """Every table whose ``event_id`` must repoint before its parent event is deleted.

    A **function, not a module constant**, and that is the whole point of R4. A
    module-level tuple evaluated at import time is still a snapshot — it just takes
    its snapshot by computation instead of by typing. ``Base.metadata`` is only
    complete once every model module has been imported, so an import-time constant in
    a task module can be short for exactly the reason the hand-written one was short:
    it froze before the thing it describes was finished. Evaluated at call time it
    cannot be.

    (There is no import cycle today — ``app.tasks.sports`` already imports
    ``app.models`` at module scope and ``models.py`` imports nothing from ``app.tasks``
    — so a constant would *work*. It would just be wrong in the way that stops being
    academic the first time a model lands in a module registered later.)

    Cheap enough to call per merge run (a walk over ~50 tables' foreign keys); callers
    still hoist it out of their per-pair loop, since metadata cannot change mid-run.
    """
    return derive_event_child_tables()


def sided_child_tables() -> tuple[str, ...]:
    """The children whose rows say something about the HOME or the AWAY club (#1798).

    A price, a score or a chance stored as ``home_*`` belongs to the other club once its
    row hangs under a game that lists the clubs the other way round. Read off the schema
    on every call, for the reason :func:`event_fk_tables` gives.
    """
    from app.services.database import Base

    def sided(column: str) -> bool:
        return column == "side" or bool({"home", "away"} & set(column.split("_")))

    return tuple(
        table
        for table in event_fk_tables()
        if any(sided(column.name) for column in Base.metadata.tables[table].columns)
    )


class ImmutableActivityBindingRefused(RuntimeError):
    """The event still owns an ActivityKit identity that cannot be retargeted."""


async def repoint_event_children(
    session, *, keep_id: int, orphan_id: int
) -> dict[str, dict[str, int]]:
    """Move every child row from ``orphan_id`` onto ``keep_id``.

    Call immediately before ``DELETE FROM events WHERE id = :orphan``, inside the same
    transaction, and only on a pair the merge invariants have already authorized. This
    function does **no** identity checking of its own — it is the mechanical half, and
    running it on an unproven pair is ruling 048's harm.

    Returns ``{"repointed": {table: n}, "dropped_as_duplicate": {table: n}}``, listing
    only non-zero tables. ``dropped_as_duplicate`` is the count the keeper already had
    an equivalent row for; it is returned so the caller can surface it, because both
    collision tables are ones whose loss would otherwise be invisible.

    ``markets`` IS NOT A COUNT, AND COVERS ONLY ONE TABLE (LINKLOSS-02). Every other
    child moved here is internal bookkeeping whose parent id nobody asks about after
    the merge. ``futures_markets.event_id`` is different in kind: it is the reason a
    Kalshi or Polymarket price appears on a game card, so a merge that moves 261 of
    them changes what 261 cards show — and with no record of the move, that is
    indistinguishable from outside from the matcher having dropped 261 links. It was
    indistinguishable on 2026-09-02. The rows are read BEFORE the update, because the
    previous event id does not survive it, and handed back for the caller to receipt
    AFTER its commit. Nothing is written here: a merge must not be able to fail on
    its own bookkeeping.
    """
    # Activity attributes carry the original event id, and registration CAS
    # rejects event changes. A merge cannot repoint that binding or cascade its
    # credential/state away. Refuse BEFORE any child write. Lock the parents here
    # as well: the combat merge caller does not use the absorption guard. The
    # orphan lock excludes concurrent FK registration inserts until commit.
    if "activitykit_registrations" in event_fk_tables():
        await session.execute(
            sa_text(
                "SELECT id FROM events WHERE id IN (:keep, :orphan) ORDER BY id FOR UPDATE"
            ),
            {"keep": keep_id, "orphan": orphan_id},
        )
        bound = await session.execute(
            sa_text(
                "SELECT activity_id FROM activitykit_registrations WHERE event_id = :orphan LIMIT 1 FOR UPDATE"
            ),
            {"orphan": orphan_id},
        )
        if bound.all():
            raise ImmutableActivityBindingRefused(
                "Event has an immutable ActivityKit binding"
            )

    if "activitykit_observations" in event_fk_tables():
        observed = await session.execute(
            sa_text(
                "SELECT event_id FROM activitykit_observations WHERE event_id = :orphan LIMIT 1 FOR UPDATE"
            ),
            {"orphan": orphan_id},
        )
        if observed.all():
            raise ImmutableActivityBindingRefused(
                "Event has an immutable ActivityKit observation"
            )

    repointed: dict[str, int] = {}
    dropped: dict[str, int] = {}
    markets: list[dict[str, Any]] = []

    for table in event_fk_tables():
        if table in {"activitykit_registrations", "activitykit_observations"}:
            continue
        if table == "futures_markets":
            markets = _rows(
                await session.execute(
                    sa_text(
                        "SELECT id, source, external_id, name FROM futures_markets "
                        "WHERE event_id = :orphan"
                    ),
                    {"orphan": orphan_id},
                ),
                orphan_id,
            )

        extra_key = EVENT_SCOPED_UNIQUE_KEYS.get(table)
        if extra_key is None:
            result = await session.execute(
                sa_text(
                    f"UPDATE {table} SET event_id = :keep WHERE event_id = :orphan"
                ),
                {"keep": keep_id, "orphan": orphan_id},
            )
            moved = _rowcount(result)
            if moved:
                repointed[table] = moved
            continue

        # Pre-dedupe. The NOT EXISTS reads the statement-level snapshot, so rows
        # moving in during this same UPDATE are invisible to it — which is safe here
        # because every mover comes from ``event_id = :orphan`` and the survivor side
        # is ``event_id = :keep``, and the orphan's own copy of the constraint already
        # guarantees no two movers share a key.
        predicate = " AND ".join(
            f"survivor.{col} IS NOT DISTINCT FROM child.{col}" for col in extra_key
        )
        result = await session.execute(
            sa_text(
                f"UPDATE {table} AS child SET event_id = :keep "
                f"WHERE child.event_id = :orphan AND NOT EXISTS ("
                f"  SELECT 1 FROM {table} AS survivor "
                f"  WHERE survivor.event_id = :keep AND {predicate}"
                f")"
            ),
            {"keep": keep_id, "orphan": orphan_id},
        )
        moved = _rowcount(result)
        if moved:
            repointed[table] = moved

        # Whatever is left collided. Delete it HERE, named and counted, rather than
        # letting ON DELETE CASCADE take it unmentioned (game_moments) or letting
        # NO ACTION fail the parent delete (odds_aggregated).
        result = await session.execute(
            sa_text(f"DELETE FROM {table} WHERE event_id = :orphan"),
            {"orphan": orphan_id},
        )
        removed = _rowcount(result)
        if removed:
            dropped[table] = removed

    repointed.update(
        await _repoint_duplicate_tags(session, keep_id=keep_id, orphan_id=orphan_id)
    )

    from app.services.finished_event_history import invalidate_finished_event_history

    await invalidate_finished_event_history(session, [orphan_id, keep_id])

    return {
        "repointed": repointed,
        "dropped_as_duplicate": dropped,
        "markets": markets,
    }


#: Pseudo-table keys in the ``repointed`` counts for the two tag moves below. They are
#: not tables, and are named so no reader of ``child_rows_repointed`` can take them for
#: one.
TAG_RETARGETED = "events.duplicate_of_tag:retargeted"
TAG_CLEARED_ON_KEEP = "events.duplicate_of_tag:cleared_on_survivor"


async def _repoint_duplicate_tags(
    session, *, keep_id: int, orphan_id: int
) -> dict[str, int]:
    """Move ``provenance:duplicate-of:<orphan>`` off the row about to be deleted. #8308.

    THE POINTER THAT IS NOT A FOREIGN KEY. ``not_a_proven_duplicate`` hides every row
    carrying ``duplicate-of:<N>`` from the one-card-per-game rails, and it cannot ask
    whether row N still exists — it is a plain ``WHERE`` with no join, on purpose. So a
    tag whose canonical is deleted hides its row FOREVER, and that row is usually the
    only one left for the game. Measured on production 2026-09-23 23:40Z: Blue Jays @
    Orioles game 2 (``15317724``) was live, 4–0, correct, and on no rail of
    ``/api/leagues/baseball_mlb`` because it carried ``duplicate-of:15317957`` and
    15317957 had been merged away. Every recent specimen was a doubleheader — a shared
    StatPal fixture id is how the tag is written and also how the merge pairs rows.

    ``reconcile_shared_fixture_ids`` refuses a dead canonical at WRITE time
    (``DEAD_CANONICAL``); nothing re-checked it when the canonical died later. The merge
    rail is the only place that knows both ids at the moment of death, so the fix lives
    here, beside the FK moves, and inherits the rail's transaction and its authorization.

    Two arms, and the first is the specimen's:

    * the SURVIVOR carries ``duplicate-of:<orphan>`` — the merge has just decided the
      tagged row is the game, so the claim that it duplicates the row it absorbed is
      false. The element is removed.
    * any OTHER row carries it — it still duplicates the game, whose id is now
      ``keep``. The element is rewritten to ``duplicate-of:<keep>`` (once; a row that
      already names ``keep`` just loses the stale element).

    Only the exact element is touched: ``-`` on a JSONB array removes string elements
    equal to the operand, and every other tag on the row is left as it was. Both
    statements are ``@>``-scoped, which ``ix_events_event_tags`` (GIN,
    ``jsonb_path_ops``) serves.
    """
    old_tag = duplicate_tag(orphan_id)
    new_tag = duplicate_tag(keep_id)
    moves: dict[str, int] = {}

    result = await session.execute(
        sa_text(
            "UPDATE events SET event_tags = event_tags - CAST(:old_tag AS text) "
            "WHERE id = :keep "
            "AND event_tags @> jsonb_build_array(CAST(:old_tag AS text))"
        ),
        {"keep": keep_id, "old_tag": old_tag},
    )
    if cleared := _rowcount(result):
        moves[TAG_CLEARED_ON_KEEP] = cleared

    result = await session.execute(
        sa_text(
            "UPDATE events SET event_tags = CASE "
            "WHEN event_tags @> jsonb_build_array(CAST(:new_tag AS text)) "
            "THEN event_tags - CAST(:old_tag AS text) "
            "ELSE (event_tags - CAST(:old_tag AS text)) "
            "|| jsonb_build_array(CAST(:new_tag AS text)) END "
            "WHERE id <> :keep AND id <> :orphan "
            "AND event_tags @> jsonb_build_array(CAST(:old_tag AS text))"
        ),
        {"keep": keep_id, "orphan": orphan_id, "old_tag": old_tag, "new_tag": new_tag},
    )
    if retargeted := _rowcount(result):
        moves[TAG_RETARGETED] = retargeted

    return moves


def _rows(result, orphan_id: int) -> list[dict[str, Any]]:
    """The pre-move market rows, tolerating a result that cannot supply them.

    Same posture as :func:`_rowcount` immediately below, and for the same
    reason: this runs one statement before a DELETE, and a merge must not fail
    because its *bookkeeping* could not read a row set. It is LOUD rather than
    silent, though — an empty list here means the census will under-report link
    moves, and gotcha #53 is precisely that a consumer reads that silence as
    "nothing happened".
    """
    try:
        return [
            {
                "id": r.id,
                "source": r.source,
                "external_id": r.external_id,
                "name": r.name,
            }
            for r in result.all()
        ]
    except Exception as exc:  # pragma: no cover - driver/mock without .all()
        logger.warning(
            "Could not read the markets on event %s before repointing them "
            "(%s) — their move will be missing from the link-loss census",
            orphan_id,
            type(exc).__name__,
        )
        return []


def _rowcount(result) -> int:
    """``rowcount`` off a result, tolerating drivers/mocks that do not supply one.

    A missing or non-integer rowcount reports zero rather than raising: this runs
    immediately before a DELETE, and a merge must not fail because its *bookkeeping*
    could not read a count. The counts are for the response, not for control flow —
    nothing above branches on them.
    """
    try:
        count = result.rowcount
    except Exception:  # pragma: no cover - driver/mock without rowcount
        return 0
    return count if isinstance(count, int) and count > 0 else 0
