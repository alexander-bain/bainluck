"""Add guess_return_counts table for #14505 Piece 3 (569: A).

Revision ID: guess_return_counts_14505
Revises: label_allowed_cats_14562
Create Date: 2026-12-03 22:35:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "guess_return_counts_14505"
down_revision: Union[str, None] = "label_allowed_cats_14562"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create identifier-free guess_return_counts table keyed by (first_played_date, day_n, event)."""
    op.create_table(
        "guess_return_counts",
        sa.Column("first_played_date", sa.Date(), nullable=False),
        sa.Column("day_n", sa.Integer(), nullable=False),
        sa.Column("event", sa.String(length=64), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.CheckConstraint("day_n >= 0", name="ck_guess_return_counts_day_n_nonneg"),
        sa.CheckConstraint("count >= 0", name="ck_guess_return_counts_count_nonneg"),
        sa.PrimaryKeyConstraint(
            "first_played_date",
            "day_n",
            "event",
            name="pk_guess_return_counts",
        ),
    )


def downgrade() -> None:
    """Drop guess_return_counts table."""
    op.drop_table("guess_return_counts")
