"""#14562 (604: A): add nullable users.label_allowed_categories JSONB column.

Revision ID: label_allowed_cats_14562
Revises: guess_card_ratings_14482
Create Date: 2026-12-03
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "label_allowed_cats_14562"
down_revision = "guess_card_ratings_14482"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "label_allowed_categories",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "label_allowed_categories")
