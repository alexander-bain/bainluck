"""#15020 (Decision 686: A): Add down-reason counters on guess_card_ratings and reason on guess_card_user_ratings.

PILLAR: DISCOVER.
SHIP: Players who thumb down a card can pick one of four quick reasons
(unknown_subject, too_obvious, confusing, not_interesting), and admins/evals
see those counts beside each card's thumbs.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "guess_card_rate_reasons_15020"
down_revision: Union[str, None] = "guess_rodeo_card_kinds_14919"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add four reason counters on guess_card_ratings and nullable reason on guess_card_user_ratings."""
    with op.batch_alter_table("guess_card_ratings") as batch_op:
        batch_op.add_column(
            sa.Column(
                "down_unknown_subject",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch_op.add_column(
            sa.Column(
                "down_too_obvious",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch_op.add_column(
            sa.Column(
                "down_confusing",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )
        batch_op.add_column(
            sa.Column(
                "down_not_interesting",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )

    with op.batch_alter_table("guess_card_user_ratings") as batch_op:
        batch_op.add_column(
            sa.Column("reason", sa.String(length=32), nullable=True)
        )


def downgrade() -> None:
    """Drop down-reason columns from guess_card_user_ratings and guess_card_ratings."""
    with op.batch_alter_table("guess_card_user_ratings") as batch_op:
        batch_op.drop_column("reason")

    with op.batch_alter_table("guess_card_ratings") as batch_op:
        batch_op.drop_column("down_not_interesting")
        batch_op.drop_column("down_confusing")
        batch_op.drop_column("down_too_obvious")
        batch_op.drop_column("down_unknown_subject")
