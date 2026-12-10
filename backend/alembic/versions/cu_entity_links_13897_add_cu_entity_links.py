"""Add CU entity links (Call 288, #13897).

Revision ID: cu_entity_links_13897
Revises: apple_grant_removal_15370
"""

import sqlalchemy as sa
from alembic import op

revision = "cu_entity_links_13897"
down_revision = "apple_grant_removal_15370"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("entities", sa.Column("wikidata_id", sa.String(32), nullable=True))
    op.create_index(
        op.f("ix_entities_wikidata_id"), "entities", ["wikidata_id"], unique=True
    )
    op.create_table(
        "market_entities",
        sa.Column("market_id", sa.Integer(), nullable=False),
        sa.Column("entity_id", sa.Integer(), nullable=False),
        sa.Column("rule", sa.Text(), nullable=False),
        sa.Column("confidence", sa.Numeric(precision=3, scale=2), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(["entity_id"], ["entities.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["market_id"], ["futures_markets.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("market_id", "entity_id"),
    )
    op.create_index(
        "ix_market_entities_entity_market",
        "market_entities",
        ["entity_id", "market_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_market_entities_entity_market", table_name="market_entities")
    op.drop_table("market_entities")
    op.drop_index(op.f("ix_entities_wikidata_id"), table_name="entities")
    op.drop_column("entities", "wikidata_id")
