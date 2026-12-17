"""#15642 (Decision 809: B): Mark deleted accounts' board rows as non-restorable.

PILLAR: TRUTH.
SHIP: a deleted account's board names stay hidden and cannot be restored from
the admin hidden list.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "guess_non_restorable_809b"
down_revision: Union[str, None] = "apple_grant_removal_15370"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add nullable hidden_non_restorable flag to guess_group_entries."""
    with op.batch_alter_table("guess_group_entries") as batch_op:
        batch_op.add_column(
            sa.Column("hidden_non_restorable", sa.Boolean(), nullable=True)
        )


def downgrade() -> None:
    """Drop hidden_non_restorable from guess_group_entries."""
    with op.batch_alter_table("guess_group_entries") as batch_op:
        batch_op.drop_column("hidden_non_restorable")
