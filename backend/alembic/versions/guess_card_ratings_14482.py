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
    """Create the aggregate guess_card_ratings table (zero PII)."""
    op.create_table(
        "guess_card_ratings",
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column("card_id", sa.String(length=80), nullable=False),
        sa.Column("card_up", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("card_down", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("roast_up", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("roast_down", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("day_pt", "card_id", name="pk_guess_card_ratings"),
    )


def downgrade() -> None:
    """Drop the guess_card_ratings table."""
    op.drop_table("guess_card_ratings")
