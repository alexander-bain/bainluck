"""#15020 (Decision 691: A): Add down_too_hard counter on guess_card_ratings.

PILLAR: DISCOVER.
SHIP: Players who thumb down a card can pick "Too hard to guess" (in place of
"Too obvious"), and admins/evals see down_too_hard beside each card's thumbs.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "guess_card_rate_too_hard_691a"
down_revision: Union[str, None] = "guess_user_games_answers_15024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add down_too_hard counter column to guess_card_ratings."""
    with op.batch_alter_table("guess_card_ratings") as batch_op:
        batch_op.add_column(
            sa.Column(
                "down_too_hard",
                sa.Integer(),
                nullable=False,
                server_default="0",
            )
        )


def downgrade() -> None:
    """Drop down_too_hard column from guess_card_ratings."""
    with op.batch_alter_table("guess_card_ratings") as batch_op:
        batch_op.drop_column("down_too_hard")
