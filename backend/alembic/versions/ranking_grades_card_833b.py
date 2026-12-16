"""#14083 (Decision 833: B): Save served_card_json on ranking_grades.

PILLAR: DISCOVER.
SHIP: every saved grade keeps the server's own copy of the card it served for that key.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ranking_grades_card_833b"
down_revision: Union[str, None] = "ranking_grades_great_826a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add nullable served_card_json JSONB column to ranking_grades."""
    op.add_column(
        "ranking_grades",
        sa.Column(
            "served_card_json",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    """Remove served_card_json from ranking_grades."""
    op.drop_column("ranking_grades", "served_card_json")
