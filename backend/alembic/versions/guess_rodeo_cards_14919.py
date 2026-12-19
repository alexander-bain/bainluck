"""#14919 Stage 2: Create guess_rodeo_cards table (Decision 671: A).

PILLAR: DISCOVER.
SHIP: The Rodeo deck stores vetted card wording, topic, and tags backed by
open market outcomes so served cards read live probabilities without storing
answers or player state.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "guess_rodeo_cards_14919"
down_revision: Union[str, None] = "guess_return_forecast_14564"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create the guess_rodeo_cards table and its topic/market lookup indexes."""
    json_type = sa.JSON().with_variant(
        postgresql.JSONB(astext_type=sa.Text()), "postgresql"
    )

    op.create_table(
        "guess_rodeo_cards",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column(
            "market_id",
            sa.Integer(),
            sa.ForeignKey("futures_markets.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "outcome_id",
            sa.Integer(),
            sa.ForeignKey("futures_outcomes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("prompt", sa.String(length=120), nullable=False),
        sa.Column(
            "sub",
            sa.String(length=200),
            nullable=False,
            server_default=sa.text("''"),
        ),
        sa.Column("topic", sa.String(length=32), nullable=False),
        sa.Column(
            "tags",
            json_type,
            nullable=False,
            server_default=sa.text("'{}'"),
        ),
        sa.Column(
            "active",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("true"),
        ),
        sa.Column(
            "version",
            sa.Integer(),
            nullable=False,
            server_default=sa.text("1"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_guess_rodeo_cards"),
        sa.UniqueConstraint(
            "market_id",
            "outcome_id",
            name="uq_guess_rodeo_cards_market_outcome",
        ),
    )
    op.create_index(
        "ix_guess_rodeo_cards_active_topic",
        "guess_rodeo_cards",
        ["active", "topic"],
    )
    op.create_index(
        "ix_guess_rodeo_cards_market_id",
        "guess_rodeo_cards",
        ["market_id"],
    )


def downgrade() -> None:
    """Drop guess_rodeo_cards indexes and table."""
    op.drop_index(
        "ix_guess_rodeo_cards_market_id",
        table_name="guess_rodeo_cards",
    )
    op.drop_index(
        "ix_guess_rodeo_cards_active_topic",
        table_name="guess_rodeo_cards",
    )
    op.drop_table("guess_rodeo_cards")
