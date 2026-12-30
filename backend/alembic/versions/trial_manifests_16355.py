"""#16355 — research_trial_manifests: write-once immutable pre-offer manifests.

PILLAR: DISCOVER · TRUTH.
SHIP: research-trial pre-offer manifests move into a dedicated, append-only,
DB-enforced immutable PostgreSQL table with SHA-256 content digests, unique
``trial_key``, DB-stamped ``frozen_at``, explicit live-vs-historical provenance
CHECK constraint, and separate ``public_metadata`` vs ``sealed_payload`` JSONB
columns so unsealed reads never even fetch sealed ground truth.

ADDITIVE ONLY:
- Creates ``research_trial_manifests`` (empty at migration time).
- Creates plain btree indexes inside the migration transaction (no
  ``CREATE INDEX CONCURRENTLY`` per gotcha #31 — the table is newly created and
  empty, so index builds are instant and roll back cleanly on failure).
- Adds ``BEFORE UPDATE OR DELETE`` row-level trigger and ``BEFORE TRUNCATE``
  statement-level trigger rejecting any mutation with SQLSTATE ``55000``.
- Zero drops, zero alterations to any existing table.

ROLLBACK (before live sealed manifests are written):
    alembic downgrade uq_entity_kind_ref_13903
Once live sealed manifests exist in production, dropping this table is
destructive and requires explicit owner approval.

Revision ID: trial_manifests_16355
Revises: uq_entity_kind_ref_13903
Create Date: 2026-12-29
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.utils.trial_manifest_contract import (
    CREATE_ROW_IMMUTABILITY_FN_SQL,
    CREATE_ROW_IMMUTABILITY_TRIGGER_SQL,
    CREATE_TRUNCATE_IMMUTABILITY_FN_SQL,
    CREATE_TRUNCATE_IMMUTABILITY_TRIGGER_SQL,
    DROP_ROW_IMMUTABILITY_FN_SQL,
    DROP_ROW_IMMUTABILITY_TRIGGER_SQL,
    DROP_TRUNCATE_IMMUTABILITY_FN_SQL,
    DROP_TRUNCATE_IMMUTABILITY_TRIGGER_SQL,
    SHA256_PATTERN,
    TABLE_NAME,
    TRIAL_KEY_PATTERN,
)

# revision identifiers, used by Alembic (<= 32 chars, gotcha #1).
revision: str = "trial_manifests_16355"
down_revision: Union[str, None] = "uq_entity_kind_ref_13903"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        TABLE_NAME,
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column("trial_key", sa.String(length=120), nullable=False),
        sa.Column("batch_id", sa.String(length=120), nullable=False),
        sa.Column("snapshot_id", sa.String(length=120), nullable=False),
        sa.Column("schema_version", sa.String(length=40), nullable=False),
        sa.Column("manifest_sha256", sa.String(length=64), nullable=False),
        sa.Column("item_count", sa.Integer(), nullable=False),
        sa.Column(
            "is_historical_backfill",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "public_metadata",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "sealed_payload",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
        ),
        sa.Column(
            "frozen_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("historical_frozen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_by",
            sa.String(length=80),
            nullable=False,
            server_default="system",
        ),
        sa.UniqueConstraint("trial_key", name="uq_research_trial_manifests_trial_key"),
        sa.CheckConstraint(
            f"trial_key ~ '{TRIAL_KEY_PATTERN}'",
            name="ck_rtm_trial_key_fmt",
        ),
        sa.CheckConstraint(
            f"manifest_sha256 ~ '{SHA256_PATTERN}'",
            name="ck_rtm_sha256_hex",
        ),
        sa.CheckConstraint(
            "item_count >= 1",
            name="ck_rtm_item_count_pos",
        ),
        sa.CheckConstraint(
            "(is_historical_backfill = false AND historical_frozen_at IS NULL) "
            "OR (is_historical_backfill = true AND historical_frozen_at IS NOT NULL)",
            name="ck_rtm_historical_provenance",
        ),
    )
    # Plain btree index on the newly created empty table (no CONCURRENTLY, gotcha #31).
    op.create_index(
        "ix_research_trial_manifests_batch_frozen",
        TABLE_NAME,
        ["batch_id", sa.text("frozen_at DESC")],
        unique=False,
    )
    op.execute(CREATE_ROW_IMMUTABILITY_FN_SQL)
    op.execute(DROP_ROW_IMMUTABILITY_TRIGGER_SQL)
    op.execute(CREATE_ROW_IMMUTABILITY_TRIGGER_SQL)
    op.execute(CREATE_TRUNCATE_IMMUTABILITY_FN_SQL)
    op.execute(DROP_TRUNCATE_IMMUTABILITY_TRIGGER_SQL)
    op.execute(CREATE_TRUNCATE_IMMUTABILITY_TRIGGER_SQL)


def downgrade() -> None:
    op.execute(DROP_TRUNCATE_IMMUTABILITY_TRIGGER_SQL)
    op.execute(DROP_TRUNCATE_IMMUTABILITY_FN_SQL)
    op.execute(DROP_ROW_IMMUTABILITY_TRIGGER_SQL)
    op.execute(DROP_ROW_IMMUTABILITY_FN_SQL)
    op.drop_index("ix_research_trial_manifests_batch_frozen", table_name=TABLE_NAME)
    op.drop_table(TABLE_NAME)
