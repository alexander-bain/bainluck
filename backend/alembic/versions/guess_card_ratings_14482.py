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
    """Create guess_card_ratings (aggregate totals) and guess_card_user_ratings (581: C, 588: A)."""
    op.create_table(
        "guess_card_ratings",
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column("card_id", sa.String(length=80), nullable=False),
        sa.Column("card_up", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("card_down", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("roast_no", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("roast_okay", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("roast_good", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("roast_funny", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("roast_too_good", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("day_pt", "card_id", name="pk_guess_card_ratings"),
    )
    op.create_table(
        "guess_card_user_ratings",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column("card_id", sa.String(length=80), nullable=False),
        sa.Column("target", sa.String(length=16), nullable=False),
        sa.Column("vote", sa.String(length=16), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_guess_card_user_ratings"),
        sa.UniqueConstraint(
            "user_id",
            "day_pt",
            "card_id",
            "target",
            name="uq_guess_card_user_ratings_user_day_card_target",
        ),
    )
    op.create_index("ix_guess_card_user_ratings_day_card", "guess_card_user_ratings", ["day_pt", "card_id"])
    op.create_index("ix_guess_card_user_ratings_user_day", "guess_card_user_ratings", ["user_id", "day_pt"])


def downgrade() -> None:
    """Drop guess_card_user_ratings and guess_card_ratings tables."""
    op.drop_index("ix_guess_card_user_ratings_user_day", table_name="guess_card_user_ratings")
    op.drop_index("ix_guess_card_user_ratings_day_card", table_name="guess_card_user_ratings")
    op.drop_table("guess_card_user_ratings")
    op.drop_table("guess_card_ratings")
