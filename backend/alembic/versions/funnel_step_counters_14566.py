"""Add funnel_step_counters aggregate counter table for #14566 (Rulings 608: A, 617: A).

Revision ID: funnel_step_counters_14566
Revises: guess_return_counts_14505
Create Date: 2026-12-03 22:38:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "funnel_step_counters_14566"
down_revision: Union[str, None] = "guess_return_counts_14505"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create aggregate-only funnel_step_counters table (no user/device/IP/request rows)."""
    op.create_table(
        "funnel_step_counters",
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column("door", sa.String(length=8), nullable=False),
        sa.Column("step", sa.String(length=48), nullable=False),
        sa.Column("app_version", sa.String(length=32), nullable=False),
        sa.Column(
            "campaign",
            sa.String(length=16),
            nullable=False,
            server_default=sa.text("'none'"),
        ),
        sa.Column("count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint(
            "day_pt",
            "door",
            "step",
            "app_version",
            "campaign",
            name="pk_funnel_step_counters",
        ),
    )


def downgrade() -> None:
    """Drop funnel_step_counters table."""
    op.drop_table("funnel_step_counters")
