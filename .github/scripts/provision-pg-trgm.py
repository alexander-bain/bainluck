"""Provision the pg_trgm extension on the fresh integration database."""

from __future__ import annotations

import asyncio
import os

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine


async def provision():
    engine = create_async_engine(os.environ["SEARCH_TEST_DATABASE_URL"])
    try:
        async with engine.begin() as conn:
            await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    finally:
        await engine.dispose()


asyncio.run(provision())
