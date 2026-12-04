"""Add guess_user_plays table for signed-in /guess streaks and stats (#14505 Piece 4).

Revision ID: guess_user_plays_14505
Revises: guess_return_counts_14505
Create Date: 2026-12-03 23:10:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "guess_user_plays_14505"
down_revision: Union[str, None] = "guess_return_counts_14505"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create guess_user_plays table."""
    op.create_table(
        "guess_user_plays",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column(
            "answers",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "step_times",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column(
            "correct_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "topic_breakdown",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "board_entry_id",
            sa.Integer(),
            sa.ForeignKey("guess_group_entries.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "completed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_guess_user_plays"),
        sa.UniqueConstraint("user_id", "day_pt", name="uq_guess_user_plays_user_day"),
    )
    op.create_index("ix_guess_user_plays_user_day", "guess_user_plays", ["user_id", "day_pt"])
    op.create_index(
        "ix_guess_user_plays_day_board_entry",
        "guess_user_plays",
        ["day_pt", "board_entry_id"],
    )


def downgrade() -> None:
    """Drop guess_user_plays table."""
    op.drop_index("ix_guess_user_plays_day_board_entry", table_name="guess_user_plays")
    op.drop_index("ix_guess_user_plays_user_day", table_name="guess_user_plays")
    op.drop_table("guess_user_plays")
