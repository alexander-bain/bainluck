"""Explicit operator network budgets; never live producer or SQL lock budgets."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass

from app.services.dnpl_authority import AuthorityStore


@dataclass(frozen=True)
class OperatorBudgets:
    io_ms: int = 150
    preview_ms: int = 1000

    def __post_init__(self):
        if type(self.io_ms) is not int or not 1 <= self.io_ms <= 5000:
            raise ValueError("operator I/O budget must be 1..5000 milliseconds")
        if (
            type(self.preview_ms) is not int
            or not self.io_ms <= self.preview_ms <= 30000
        ):
            raise ValueError("preview budget must cover I/O and be at most 30000ms")

    @property
    def io_s(self):
        return self.io_ms / 1000

    @property
    def preview_s(self):
        return self.preview_ms / 1000


class OperatorAuthorityStore(AuthorityStore):
    """Recovery transactions may include laptop connection/round-trip latency.

    The inherited SQL statement/lock limits stay unchanged. The normal store's
    150ms constructor limit stays intact, and producer sampling delegates to a normal store with its original bound.
    """

    def __init__(self, sessions, budgets: OperatorBudgets):
        super().__init__(sessions)
        self.budget_s = budgets.io_s

    async def read_for_producer(self):
        return await AuthorityStore(self.sessions).read_for_producer()


@asynccontextmanager
async def open_operator_clients(
    db_url: str,
    redis_url: str,
    budgets: OperatorBudgets,
    *,
    timeout_floor_s: float = 1.0,
    read_only: bool = False,
):
    """Open a bounded, warmed single-connection Postgres pool and Redis client.

    Uses a single pooled connection (`pool_size=1, max_overflow=0`) plus a read-only
    `SELECT 1` warm-up so connection handshake latency happens once up front and
    connection-level `statement_timeout` tracks `budgets.io_ms` instead of cancelling
    `BEGIN;` at 150 ms. Guarded `AuthorityStore` CAS writes retain their `SET LOCAL`
    100 ms limits.
    """
    from redis.asyncio import Redis
    from redis.backoff import NoBackoff
    from redis.retry import Retry
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    import sqlalchemy.ext.asyncio as sa

    url = make_url(db_url)
    if url.get_backend_name() not in ("postgres", "postgresql"):
        raise ValueError("PostgreSQL required")
    server_settings = {
        "statement_timeout": str(budgets.io_ms),
        "lock_timeout": "150",
    }
    if read_only:
        server_settings = {"default_transaction_read_only": "on", **server_settings}
    connect_timeout_s = max(timeout_floor_s, budgets.io_s)
    engine = sa.create_async_engine(
        url.set(drivername="postgresql+asyncpg"),
        pool_size=1,
        max_overflow=0,
        pool_pre_ping=True,
        connect_args={
            "timeout": connect_timeout_s,
            "server_settings": server_settings,
        },
    )
    client = None
    try:
        async with asyncio.timeout(connect_timeout_s):
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        client = Redis.from_url(
            redis_url,
            decode_responses=True,
            socket_timeout=budgets.io_s,
            socket_connect_timeout=budgets.io_s,
            retry=Retry(NoBackoff(), 0),
        )
        yield engine, client
    finally:
        try:
            if client is not None:
                await client.aclose()
        finally:
            await engine.dispose()
