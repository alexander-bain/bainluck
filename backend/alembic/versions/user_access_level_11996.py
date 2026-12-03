"""#11996 (537: A): add users.access_level for stored account privilege tiers.

Revision ID: user_access_level_11996
Revises: futures_chart_cache_14002
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op

revision = "user_access_level_11996"
down_revision = "futures_chart_cache_14002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "access_level",
            sa.String(length=16),
            nullable=False,
            server_default="reader",
        ),
    )
    op.execute("UPDATE users SET access_level = 'owner' WHERE id = 364")


def downgrade() -> None:
    op.drop_column("users", "access_level")
