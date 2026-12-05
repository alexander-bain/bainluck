"""#14652: Durable DNPL auto-rebind history and cross-process flap ledger.

PILLAR: TRUTH. SHIP: WebSocket worker startups after a Redis primary switch
automatically allocate and bind a new DNPL incarnation without attended CLI
intervention while persisting cooldown/rate-limit timestamps across restarts.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "dnpl_auto_rebind_14652"
down_revision: Union[str, None] = "guess_return_forecast_14564"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create dnpl_auto_rebind_events for durable flap limits and /api/health."""
    op.create_table(
        "dnpl_auto_rebind_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column(
            "bound_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("old_incarnation", sa.BigInteger(), nullable=False),
        sa.Column("new_incarnation", sa.BigInteger(), nullable=False),
        sa.Column("redis_run_id", sa.String(length=40), nullable=False),
        sa.Column("redis_master_replid", sa.String(length=40), nullable=False),
        sa.Column("outcome", sa.String(length=32), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_dnpl_auto_rebind_events"),
    )
    op.create_index(
        "ix_dnpl_auto_rebind_events_bound_at",
        "dnpl_auto_rebind_events",
        ["bound_at"],
    )


def downgrade() -> None:
    """Retain durable DNPL audit/history rows by default unless rolled back explicitly."""
    op.drop_index(
        "ix_dnpl_auto_rebind_events_bound_at",
        table_name="dnpl_auto_rebind_events",
    )
    op.drop_table("dnpl_auto_rebind_events")
