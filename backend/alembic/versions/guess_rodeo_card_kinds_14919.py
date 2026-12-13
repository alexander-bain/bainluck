"""#14919 Piece 2(a): Add card_kind, event_id, formula, card_key to guess_rodeo_cards.

PILLAR: DISCOVER.
SHIP: The Rodeo deck stores formulaic non-probabilistic definitions for six card
kinds (sum_of_outcomes, one_of_two, group_by_fact, then_and_now, tonights_games,
and single_outcome) so served cards read live numbers without stored probabilities
or player state.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "guess_rodeo_card_kinds_14919"
down_revision: Union[str, None] = "guess_rodeo_cards_14919"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Extend guess_rodeo_cards with card_kind, event_id, formula, and card_key."""
    json_type = sa.JSON().with_variant(
        postgresql.JSONB(astext_type=sa.Text()), "postgresql"
    )

    with op.batch_alter_table("guess_rodeo_cards") as batch_op:
        batch_op.alter_column("market_id", existing_type=sa.Integer(), nullable=True)
        batch_op.alter_column("outcome_id", existing_type=sa.Integer(), nullable=True)
        batch_op.add_column(
            sa.Column(
                "card_kind",
                sa.String(length=32),
                nullable=False,
                server_default=sa.text("'single_outcome'"),
            )
        )
        batch_op.add_column(
            sa.Column(
                "event_id",
                sa.Integer(),
                sa.ForeignKey(
                    "events.id",
                    ondelete="CASCADE",
                    name="fk_guess_rodeo_cards_event_id",
                ),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column(
                "formula",
                json_type,
                nullable=False,
                server_default=sa.text("'{}'"),
            )
        )
        batch_op.add_column(
            sa.Column("card_key", sa.String(length=128), nullable=True)
        )
        batch_op.drop_constraint(
            "uq_guess_rodeo_cards_market_outcome", type_="unique"
        )
        batch_op.create_unique_constraint(
            "uq_guess_rodeo_cards_card_key", ["card_key"]
        )
        batch_op.create_check_constraint(
            "ck_guess_rodeo_cards_target",
            "market_id IS NOT NULL OR event_id IS NOT NULL",
        )

    op.execute(
        sa.text(
            "UPDATE guess_rodeo_cards "
            "SET card_key = 'single:' || market_id || ':' || outcome_id "
            "WHERE card_key IS NULL AND market_id IS NOT NULL AND outcome_id IS NOT NULL"
        )
    )

    op.create_index(
        "uq_guess_rodeo_cards_single_market_outcome",
        "guess_rodeo_cards",
        ["market_id", "outcome_id"],
        unique=True,
        postgresql_where=sa.text("card_kind = 'single_outcome'"),
        sqlite_where=sa.text("card_kind = 'single_outcome'"),
    )
    op.create_index(
        "ix_guess_rodeo_cards_event_id",
        "guess_rodeo_cards",
        ["event_id"],
    )
    op.create_index(
        "ix_guess_rodeo_cards_active_kind",
        "guess_rodeo_cards",
        ["active", "card_kind"],
    )


def downgrade() -> None:
    """Restore guess_rodeo_cards to single-outcome columns and uniqueness."""
    op.drop_index(
        "ix_guess_rodeo_cards_active_kind",
        table_name="guess_rodeo_cards",
    )
    op.drop_index(
        "ix_guess_rodeo_cards_event_id",
        table_name="guess_rodeo_cards",
    )
    op.drop_index(
        "uq_guess_rodeo_cards_single_market_outcome",
        table_name="guess_rodeo_cards",
    )
    op.execute(
        sa.text(
            "DELETE FROM guess_rodeo_cards "
            "WHERE card_kind != 'single_outcome' OR market_id IS NULL OR outcome_id IS NULL"
        )
    )

    with op.batch_alter_table("guess_rodeo_cards") as batch_op:
        batch_op.drop_constraint("ck_guess_rodeo_cards_target", type_="check")
        batch_op.drop_constraint("uq_guess_rodeo_cards_card_key", type_="unique")
        batch_op.drop_constraint("fk_guess_rodeo_cards_event_id", type_="foreignkey")
        batch_op.drop_column("card_key")
        batch_op.drop_column("formula")
        batch_op.drop_column("event_id")
        batch_op.drop_column("card_kind")
        batch_op.alter_column("outcome_id", existing_type=sa.Integer(), nullable=False)
        batch_op.alter_column("market_id", existing_type=sa.Integer(), nullable=False)
        batch_op.create_unique_constraint(
            "uq_guess_rodeo_cards_market_outcome", ["market_id", "outcome_id"]
        )
