"""#15024 (688, promises 4a & 3b): Add guess_user_games and guess_user_answers tables.

Credits Builder E's #14590 (Daily plays, streak, topic accuracy, and board linkage),
expanded into one unified schema for signed-in answers across Daily, Rodeo, and
Showdown plus derived Rodeo handicap and category acumen.

PILLAR: DISCOVER.
SHIP: Signed-in players keep their runs, Rodeo handicap, and per-category acumen
across all three games with zero guest storage.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "guess_user_games_answers_15024"
down_revision: Union[str, None] = "guess_card_rate_reasons_15020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create guess_user_games and guess_user_answers tables and indexes."""
    op.create_table(
        "guess_user_games",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("game_kind", sa.String(length=16), nullable=False),
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column("client_game_id", sa.String(length=40), nullable=True),
        sa.Column("edition_code", sa.String(length=16), nullable=True),
        sa.Column(
            "board_entry_id",
            sa.Integer(),
            sa.ForeignKey("guess_group_entries.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "score",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "correct_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "cards_count",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column("avg_miss", sa.Float(), nullable=True),
        sa.Column(
            "step_times",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column(
            "meta_json",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "completed_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_guess_user_games"),
    )
    op.create_index(
        "uq_guess_user_games_user_day_daily",
        "guess_user_games",
        ["user_id", "day_pt"],
        unique=True,
        postgresql_where=sa.text("game_kind = 'daily'"),
        sqlite_where=sa.text("game_kind = 'daily'"),
    )
    op.create_index(
        "uq_guess_user_games_user_kind_client_id",
        "guess_user_games",
        ["user_id", "game_kind", "client_game_id"],
        unique=True,
        postgresql_where=sa.text("client_game_id IS NOT NULL"),
        sqlite_where=sa.text("client_game_id IS NOT NULL"),
    )
    op.create_index(
        "ix_guess_user_games_user_kind_completed",
        "guess_user_games",
        ["user_id", "game_kind", "completed_at"],
    )
    op.create_index(
        "ix_guess_user_games_board_entry_id",
        "guess_user_games",
        ["board_entry_id"],
        postgresql_where=sa.text("board_entry_id IS NOT NULL"),
        sqlite_where=sa.text("board_entry_id IS NOT NULL"),
    )

    op.create_table(
        "guess_user_answers",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "game_id",
            sa.Integer(),
            sa.ForeignKey("guess_user_games.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("game_kind", sa.String(length=16), nullable=False),
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column("card_index", sa.SmallInteger(), nullable=False),
        sa.Column("card_id", sa.String(length=80), nullable=False),
        sa.Column("card_kind", sa.String(length=24), nullable=False),
        sa.Column("market_id", sa.Integer(), nullable=True),
        sa.Column("outcome_id", sa.Integer(), nullable=True),
        sa.Column("topic", sa.String(length=40), nullable=False),
        sa.Column(
            "categories_snapshot",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql"),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
        sa.Column("guess_value", sa.Integer(), nullable=False),
        sa.Column("answer_value", sa.Integer(), nullable=False),
        sa.Column("abs_error", sa.Float(), nullable=True),
        sa.Column("signed_bias", sa.Float(), nullable=True),
        sa.Column("is_correct", sa.Boolean(), nullable=True),
        sa.Column(
            "points",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("0"),
        ),
        sa.Column(
            "answered_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_guess_user_answers"),
        sa.UniqueConstraint("game_id", "card_index", name="uq_guess_user_answers_game_card"),
    )
    op.create_index(
        "ix_guess_user_answers_user_kind_answered",
        "guess_user_answers",
        ["user_id", "game_kind", "answered_at"],
    )
    op.create_index(
        "ix_guess_user_answers_user_answered",
        "guess_user_answers",
        ["user_id", "answered_at"],
    )
    op.create_index(
        "ix_guess_user_answers_market_id",
        "guess_user_answers",
        ["market_id"],
        postgresql_where=sa.text("market_id IS NOT NULL"),
        sqlite_where=sa.text("market_id IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop guess_user_answers and guess_user_games tables."""
    op.drop_index("ix_guess_user_answers_market_id", table_name="guess_user_answers")
    op.drop_index("ix_guess_user_answers_user_answered", table_name="guess_user_answers")
    op.drop_index("ix_guess_user_answers_user_kind_answered", table_name="guess_user_answers")
    op.drop_table("guess_user_answers")

    op.drop_index("ix_guess_user_games_board_entry_id", table_name="guess_user_games")
    op.drop_index("ix_guess_user_games_user_kind_completed", table_name="guess_user_games")
    op.drop_index("uq_guess_user_games_user_kind_client_id", table_name="guess_user_games")
    op.drop_index("uq_guess_user_games_user_day_daily", table_name="guess_user_games")
    op.drop_table("guess_user_games")
