"""#15370 (Decision 749: A): Keep Apple grant material and a restartable deletion state.

PILLAR: TRUTH.
SHIP: deleting an account ends the Apple sign-in link and removes the provider
sign-in identity instead of leaving the Apple grant active.

Migration alone — four nullable columns on users plus a partial index for
pending retries; no route, service, task, or client changes in this revision.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "apple_grant_removal_15370"
down_revision: Union[str, None] = "guess_showdown_rounds_15350"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Add nullable Apple-grant / retry columns and partial retry index on users."""
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("apple_linked", sa.Boolean(), nullable=True))
        batch_op.add_column(sa.Column("apple_subject", sa.String(length=255), nullable=True))
        batch_op.add_column(
            sa.Column(
                "apple_grants",
                sa.JSON().with_variant(
                    postgresql.JSONB(astext_type=sa.Text()), "postgresql"
                ),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column("deletion_retry_at", sa.DateTime(timezone=True), nullable=True)
        )

    op.create_index(
        "ix_users_pending_deletion",
        "users",
        ["deletion_retry_at"],
        postgresql_where=sa.text("deletion_retry_at IS NOT NULL"),
        sqlite_where=sa.text("deletion_retry_at IS NOT NULL"),
    )


def downgrade() -> None:
    """Drop partial retry index and the four nullable columns from users."""
    op.drop_index("ix_users_pending_deletion", table_name="users")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_column("deletion_retry_at")
        batch_op.drop_column("apple_grants")
        batch_op.drop_column("apple_subject")
        batch_op.drop_column("apple_linked")
