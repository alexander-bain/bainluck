"""Add return forecast tables for #14564 (606: A, 609: A).

Revision ID: guess_return_forecast_14564
Revises: funnel_step_counters_14566
Create Date: 2026-12-03 22:25:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "guess_return_forecast_14564"
down_revision: Union[str, None] = "funnel_step_counters_14566"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Create guess_return_model_runs, guess_return_user_forecasts, and guess_return_daily_grades."""
    json_type = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), "postgresql")

    op.create_table(
        "guess_return_model_runs",
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("model_name", sa.String(length=80), nullable=False),
        sa.Column("plain_rate_pct", sa.Integer(), nullable=False, server_default=sa.text("25")),
        sa.Column("rules_json", json_type, nullable=False),
        sa.Column("prompt_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("completion_tokens", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("estimated_cost_usd", sa.Float(), nullable=False, server_default=sa.text("0.0")),
        sa.Column("cap_usd", sa.Float(), nullable=False, server_default=sa.text("0.5")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("day_pt", name="pk_guess_return_model_runs"),
    )
    op.create_table(
        "guess_return_user_forecasts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("predicted_pct", sa.Integer(), nullable=False),
        sa.Column("basis_text", sa.String(length=240), nullable=False),
        sa.Column("signals_json", json_type, nullable=False),
        sa.Column("self_forecast", sa.String(length=16), nullable=True),
        sa.Column("asks_accepted", json_type, nullable=False, server_default=sa.text("'[]'")),
        sa.Column("returned_next_day", sa.Boolean(), nullable=True),
        sa.Column("played_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_guess_return_user_forecasts"),
        sa.UniqueConstraint(
            "day_pt",
            "user_id",
            name="uq_guess_return_user_forecasts_day_user",
        ),
    )
    op.create_index(
        "ix_guess_return_user_forecasts_user_day",
        "guess_return_user_forecasts",
        ["user_id", "day_pt"],
    )
    op.create_table(
        "guess_return_daily_grades",
        sa.Column("day_pt", sa.Date(), nullable=False),
        sa.Column("n_graded", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("actual_return_rate", sa.Float(), nullable=True),
        sa.Column("plain_rate_pct", sa.Integer(), nullable=False, server_default=sa.text("25")),
        sa.Column("model_brier", sa.Float(), nullable=True),
        sa.Column("plain_brier", sa.Float(), nullable=True),
        sa.Column("model_beats_plain", sa.Boolean(), nullable=True),
        sa.Column("trailing_14d_model_brier", sa.Float(), nullable=True),
        sa.Column("trailing_14d_plain_brier", sa.Float(), nullable=True),
        sa.Column("trailing_14d_days", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column(
            "model_behind_plain_14d",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
        sa.Column(
            "graded_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.PrimaryKeyConstraint("day_pt", name="pk_guess_return_daily_grades"),
    )


def downgrade() -> None:
    """Drop return forecast tables."""
    op.drop_table("guess_return_daily_grades")
    op.drop_index(
        "ix_guess_return_user_forecasts_user_day",
        table_name="guess_return_user_forecasts",
    )
    op.drop_table("guess_return_user_forecasts")
    op.drop_table("guess_return_model_runs")
