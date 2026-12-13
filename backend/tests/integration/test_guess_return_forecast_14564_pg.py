"""#14564 — nightly return forecast + morning grade on real PostgreSQL without #14583/#14590 tables.

Verifies Fable's savepoint fix: on real Postgres, missing optional tables
(`guess_user_plays`, `funnel_step_counters`) must be caught inside `db.begin_nested()`
savepoints rather than aborting the outer transaction and breaking subsequent queries.
"""

from __future__ import annotations

import os
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import text

from app.utils import guess_return_forecast as _rf_mod
from app.utils.guess_return_forecast import (
    run_morning_return_forecast_grade,
    run_nightly_return_forecast,
)

DB_URL = os.environ.get("SEARCH_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL to run the #14564 real-Postgres savepoint gate "
            "(CI job: search-recall)"
        ),
    ),
]

_TABLES = [
    "sports",
    "venues",
    "teams",
    "events",
    "futures_markets",
    "users",
    "user_favorites",
    "user_pins",
    "user_predictions",
    "guess_group_entries",
    "guess_card_ratings",
    "guess_card_user_ratings",
    "guess_return_model_runs",
    "guess_return_user_forecasts",
    "guess_return_daily_grades",
]


@pytest.fixture(autouse=True)
def _freeze_clock(monkeypatch):
    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            base = datetime(2026, 12, 4, 20, 0, 0, tzinfo=timezone.utc)
            return base.astimezone(tz) if tz is not None else base.replace(tzinfo=None)

    monkeypatch.setattr(_rf_mod, "datetime", _FrozenDatetime)


async def test_nightly_and_morning_forecast_survive_missing_optional_tables_on_postgres():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    import app.models.models  # noqa: F401
    from app.models.models import GuessReturnModelRun
    from app.services.database import Base

    engine = create_async_engine(DB_URL)
    tables = [Base.metadata.tables[name] for name in _TABLES]
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all, tables=tables, checkfirst=True)
        await conn.execute(text("DROP TABLE IF EXISTS guess_user_plays"))
        await conn.execute(text("DROP TABLE IF EXISTS funnel_step_counters"))

    maker = async_sessionmaker(engine, expire_on_commit=False)
    try:
        target_day = date(2026, 12, 4)
        now = datetime(2026, 12, 4, 3, 15, tzinfo=timezone.utc)
        async with maker() as db:
            night_res = await run_nightly_return_forecast(
                db,
                target_day=target_day,
                reference_time=now,
                client=None,
            )
            assert night_res["terminal"] == "complete"
            run_row = await db.get(GuessReturnModelRun, target_day)
            assert run_row is not None

            morning_res = await run_morning_return_forecast_grade(
                db,
                graded_day=target_day,
                reference_time=datetime(2026, 12, 5, 15, 15, tzinfo=timezone.utc),
            )
            assert morning_res["terminal"] == "no_work"
            assert morning_res["reason"] == "no_forecasts"
            assert morning_res["n_graded"] == 0
    finally:
        await engine.dispose()
