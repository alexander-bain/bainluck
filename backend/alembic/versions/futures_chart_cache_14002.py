"""Add futures_chart_cache table for #14002 Order #3 (Ruling 517: A).

Revision ID: futures_chart_cache_14002
Revises: cu_fact_labels_13900
Create Date: 2026-12-01 00:00:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "futures_chart_cache_14002"
down_revision: Union[str, None] = "cu_fact_labels_13900"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the futures_chart_cache table and its LRU index."""
    op.create_table(
        "futures_chart_cache",
        sa.Column(
            "market_id",
            sa.BigInteger(),
            sa.ForeignKey("futures_markets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("scope_key", sa.String(length=48), nullable=False),
        sa.Column(
            "schema_version",
            sa.SmallInteger(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column("market_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("window_cutoff", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "fill_status",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'pending'"),
        ),
        sa.Column("fill_cursor_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "fill_fail_streak",
            sa.SmallInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("last_fill_error", sa.Text(), nullable=True),
        sa.Column("watermark_captured_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tail_from", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "row_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("rows_zlib", sa.LargeBinary(), nullable=False),
        sa.Column("carry_state_zlib", sa.LargeBinary(), nullable=True),
        sa.Column("built_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_read_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "dirty",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        sa.Column(
            "row_version",
            sa.BigInteger(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("fold_sig_text", sa.String(length=128), nullable=True),
        sa.PrimaryKeyConstraint("market_id", "scope_key", name="pk_futures_chart_cache"),
    )
    op.create_index(
        "ix_futures_chart_cache_last_read",
        "futures_chart_cache",
        ["last_read_at"],
        unique=False,
    )


def downgrade() -> None:
    """Drop the futures_chart_cache table and index."""
    op.drop_index(
        "ix_futures_chart_cache_last_read",
        table_name="futures_chart_cache",
    )
    op.drop_table("futures_chart_cache")
