"""#15350 (Decision 745: A, Call 272): Add guess_showdown_rounds and guess_showdown_seats.

PILLAR: DISCOVER (with TRUTH for round scoring).
SHIP: A player finishes ten Showdown cards, sends a link in any chat, and up to
six friends play the same ten cards with frozen answers and Pure Luck draws;
everyone who has submitted their ten sees the shared result and can trigger one
rematch.

Migration alone — no route, task, or client changes in this revision.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "guess_showdown_rounds_15350"
down_revision: Union[str, None] = "guess_card_rate_too_hard_691a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create guess_showdown_rounds and guess_showdown_seats tables."""
    op.create_table(
        "guess_showdown_rounds",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("round_code", sa.String(length=16), nullable=False),
        sa.Column(
            "parent_round_id",
            sa.Integer(),
            sa.ForeignKey("guess_showdown_rounds.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("create_key_hash", sa.String(length=64), nullable=True),
        sa.Column(
            "cards_json",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "luck_guesses",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_guess_showdown_rounds"),
    )
    op.create_index(
        "uq_guess_showdown_rounds_round_code",
        "guess_showdown_rounds",
        ["round_code"],
        unique=True,
    )
    op.create_index(
        "uq_guess_showdown_rounds_parent_round_id",
        "guess_showdown_rounds",
        ["parent_round_id"],
        unique=True,
        postgresql_where=sa.text("parent_round_id IS NOT NULL"),
        sqlite_where=sa.text("parent_round_id IS NOT NULL"),
    )
    op.create_index(
        "uq_guess_showdown_rounds_create_key_hash",
        "guess_showdown_rounds",
        ["create_key_hash"],
        unique=True,
        postgresql_where=sa.text("create_key_hash IS NOT NULL"),
        sqlite_where=sa.text("create_key_hash IS NOT NULL"),
    )
    op.create_index(
        "ix_guess_showdown_rounds_expires_at",
        "guess_showdown_rounds",
        ["expires_at"],
    )
    op.create_index(
        "ix_guess_showdown_rounds_last_submitted_at",
        "guess_showdown_rounds",
        ["last_submitted_at"],
        postgresql_where=sa.text("last_submitted_at IS NOT NULL"),
        sqlite_where=sa.text("last_submitted_at IS NOT NULL"),
    )

    op.create_table(
        "guess_showdown_seats",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "round_id",
            sa.Integer(),
            sa.ForeignKey("guess_showdown_rounds.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("seat_number", sa.SmallInteger(), nullable=False),
        sa.Column("nickname", sa.String(length=12), nullable=False),
        sa.Column(
            "guesses_json",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "submitted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("hidden_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_guess_showdown_seats"),
        sa.UniqueConstraint(
            "round_id", "seat_number", name="uq_guess_showdown_seats_round_seat"
        ),
        sa.UniqueConstraint(
            "round_id", "token_hash", name="uq_guess_showdown_seats_round_token"
        ),
        sa.CheckConstraint(
            "seat_number >= 1 AND seat_number <= 6",
            name="ck_guess_showdown_seats_seat_number_range",
        ),
    )


def downgrade() -> None:
    """Drop guess_showdown_seats and guess_showdown_rounds tables."""
    op.drop_table("guess_showdown_seats")

    op.drop_index(
        "ix_guess_showdown_rounds_last_submitted_at",
        table_name="guess_showdown_rounds",
    )
    op.drop_index(
        "ix_guess_showdown_rounds_expires_at",
        table_name="guess_showdown_rounds",
    )
    op.drop_index(
        "uq_guess_showdown_rounds_create_key_hash",
        table_name="guess_showdown_rounds",
    )
    op.drop_index(
        "uq_guess_showdown_rounds_parent_round_id",
        table_name="guess_showdown_rounds",
    )
    op.drop_index(
        "uq_guess_showdown_rounds_round_code",
        table_name="guess_showdown_rounds",
    )
    op.drop_table("guess_showdown_rounds")
