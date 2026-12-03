"""Add guess_card_ratings table for #14482 Part 2 (#14495 Layer 3).

Revision ID: guess_card_ratings_14482
Revises: futures_chart_cache_14002
Create Date: 2026-12-03 22:15:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "guess_card_ratings_14482"
down_revision: Union[str, None] = "futures_chart_cache_14002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the guess_card_ratings table (nullable user_id per Ruling 581: C)."""
    op.create_table(
        "guess_card_ratings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column("card_id", sa.String(length=80), nullable=False),
        sa.Column("target", sa.String(length=16), nullable=False),
        sa.Column("vote", sa.String(length=8), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_guess_card_ratings"),
    )
    op.create_index("ix_guess_card_ratings_day_card", "guess_card_ratings", ["day_pt", "card_id"])
    op.create_index("ix_guess_card_ratings_user_day", "guess_card_ratings", ["user_id", "day_pt"])
    op.create_index(
        "uq_guess_card_ratings_user_card_target",
        "guess_card_ratings",
        ["day_pt", "card_id", "target", "user_id"],
        unique=True,
        postgresql_where=sa.text("user_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop the guess_card_ratings table."""
    op.drop_index("uq_guess_card_ratings_user_card_target", table_name="guess_card_ratings")
    op.drop_index("ix_guess_card_ratings_user_day", table_name="guess_card_ratings")
    op.drop_index("ix_guess_card_ratings_day_card", table_name="guess_card_ratings")
    op.drop_table("guess_card_ratings")
