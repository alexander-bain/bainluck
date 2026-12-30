"""One entity per reference: UNIQUE on entities (kind, external_ref).

PILLAR: MATCHING. SHIP: the verified entity catalog (#13903) can be loaded into
the registry, so Search, Instant Answers and entity pages can name who and what
a market is about. This index is what makes that load safe to run twice.

#13903, step 2 of the production outline (the loader is step 1, merged in
#16708). ``entities.external_ref`` is the registry's anchor for a thing that has
one: ``person:<sport>:<name>`` for a seeded athlete, ``wikidata:Q…`` for a public
item, ``bl:<kind>:<scope>:<name>`` for an entity of our own. Nothing in the
database stops two rows from carrying the same anchor today: the seeds keep them
apart with a set in memory, which two runs at once do not share.

The catalog loader writes ``INSERT … ON CONFLICT (kind, external_ref) WHERE
external_ref IS NOT NULL DO NOTHING``. Postgres refuses that statement until
this index exists, so a real load cannot run before this migration: by design.

PARTIAL, because most rows have no anchor. A team folded in from ``teams`` has
``external_ref`` NULL, and a row need not have an anchor; two rows may not share
one. The existing loose index ``ix_entities_external_ref`` stays: look-ups by
ref alone (a promotion's "does another row hold this public id") use it.

═══ PRECONDITION: THIS MIGRATION FAILS IF TWO ROWS SHARE AN ANCHOR ═══

``CREATE UNIQUE INDEX`` over a duplicated pair raises. The release then stops at
``scripts/assert_migrations_applied.py`` and **the site does not deploy** until
it is fixed. So before this is merged, this read must return 0 on production::

    SELECT count(*) AS shared_anchors FROM (
        SELECT kind, external_ref FROM entities
        WHERE external_ref IS NOT NULL
        GROUP BY kind, external_ref HAVING count(*) > 1
    ) t;

``upgrade()`` asks the same question itself, under the lock, and raises with the
count and the first few pairs instead of leaving Postgres to name one key.
**Not measured yet**: the author has no production read. Whoever merges this
runs the read first (it is the owner's line, or a lane's allowlisted read), and
posts the number. If it is not 0, the duplicates are joined first
(``canonicalize_entities`` joins same-name copies inside one sport family), and
this file waits.

═══ LOCK: ONE TABLE, ONE ACQUISITION, NO CONCURRENTLY ═══

Gotcha #31: never ``CREATE INDEX CONCURRENTLY`` in Alembic. A plain build runs
inside the migration's transaction, so a failed attempt leaves nothing behind
and the revision is not stamped. ``LOCK TABLE entities IN SHARE MODE`` is taken
first, with the shared lock timeout: it is the mode the build itself needs, so
there is no upgrade to deadlock on, the pre-check and the build see the same
rows, and readers (every name look-up) are never blocked. Writers to
``entities`` (the seeds, a promotion) wait for the build. The build is one pass
over ``entities``; its row count is part of the pre-check to post.

Revision ID: uq_entity_kind_ref_13903
Revises: dnpl_auto_rebind_14652
Create Date: 2026-12-25

If this file sits out of tree while another migration lands, re-point
``down_revision`` at the single head before it is merged
(``tests/test_alembic_single_head.py`` fails in CI until it is).
"""

import os
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from app.utils.migration_lock_budget import resolve_settings

# revision identifiers, used by Alembic.
revision: str = "uq_entity_kind_ref_13903"
down_revision: Union[str, None] = "dnpl_auto_rebind_14652"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLE_NAME = "entities"
INDEX_NAME = "uq_entities_kind_external_ref"

SHARED_COUNT_SQL = sa.text("""
    SELECT count(*) FROM (
        SELECT kind, external_ref FROM entities
        WHERE external_ref IS NOT NULL
        GROUP BY kind, external_ref HAVING count(*) > 1
    ) t
    """)
SHARED_SAMPLE_SQL = sa.text("""
    SELECT kind, external_ref, count(*) AS n
    FROM entities
    WHERE external_ref IS NOT NULL
    GROUP BY kind, external_ref
    HAVING count(*) > 1
    ORDER BY n DESC, kind, external_ref
    LIMIT 10
    """)


def _take_the_table_lock() -> None:
    """The one lock this migration takes, before anything else.

    SHARE is what ``CREATE INDEX`` needs: writers wait, readers do not. Taking
    it first makes the pre-check an answer about the rows the index is built
    over. The timeout comes from the shared budget, so it cannot drift from
    what ``alembic/env.py`` arms and ``ALEMBIC_LOCK_TIMEOUT_MS`` still rules.
    """
    lock_timeout_ms = resolve_settings(os.environ).lock_timeout_ms
    op.execute(f"SET LOCAL lock_timeout = '{int(lock_timeout_ms)}ms'")
    op.execute(f"LOCK TABLE {TABLE_NAME} IN SHARE MODE")


def upgrade() -> None:
    _take_the_table_lock()
    bind = op.get_bind()

    shared = int(bind.execute(SHARED_COUNT_SQL).scalar() or 0)
    if shared:
        sample = ", ".join(
            f"{row[0]} {row[1]} ({row[2]} rows)" for row in bind.execute(SHARED_SAMPLE_SQL).all()
        )
        raise RuntimeError(
            f"entities: {shared} (kind, external_ref) pair(s) are carried by more than "
            f"one row, so the unique index cannot be created. Join the copies first "
            f"(canonicalize_entities joins same-name copies inside one sport family), "
            f"then release again. Worst: {sample}"
        )

    op.create_index(
        INDEX_NAME,
        TABLE_NAME,
        ["kind", "external_ref"],
        unique=True,
        postgresql_where=sa.text("external_ref IS NOT NULL"),
    )


def downgrade() -> None:
    # Dropping the index stops the catalog loader (its ON CONFLICT needs it); it
    # removes no row. One statement, one lock, taken by the drop itself.
    op.drop_index(INDEX_NAME, table_name=TABLE_NAME)
