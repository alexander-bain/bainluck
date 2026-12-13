"""#14074 — fast ``venue_voided_event_ids`` without JSONB blob transfer or correlated EXISTS."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy import create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session

from app.models.models import Base, Event, FuturesMarket, FuturesOutcome, Sport
from app.utils.venue_settlement_reader import _is_postgres_session, venue_voided_event_ids


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


class _PostgresShapeCaptureSession:
    """Mimic a PostgreSQL-bound AsyncSession to capture compiled SQL statements."""

    def __init__(self, result_sets):
        self.bind = SimpleNamespace(dialect=postgresql.dialect())
        self._result_sets = list(result_sets)
        self.statements = []

    async def execute(self, statement, *args, **kwargs):
        sql = str(
            statement.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": True},
            )
        )
        self.statements.append(sql)
        rows = self._result_sets.pop(0) if self._result_sets else []
        return SimpleNamespace(all=lambda r=rows: r)


def test_postgres_venue_voided_avoids_raw_jsonb_projection_and_correlated_exists():
    db = _PostgresShapeCaptureSession(
        result_sets=[
            [(101, 10, True, "kalshi", "Bout M1")],
            [],
        ]
    )
    out = asyncio.run(venue_voided_event_ids(db, [10]))
    assert out == {10}
    assert len(db.statements) == 2

    market_sql, winner_sql = db.statements
    assert "EXISTS" not in market_sql
    assert "EXISTS" not in winner_sql
    assert "jsonb_typeof" in market_sql
    assert "market_metadata" in market_sql
    # Raw ``futures_markets.market_metadata`` must NOT appear as a bare projected column.
    select_list = market_sql.split(" FROM ", 1)[0]
    assert not any(
        col.strip() == "futures_markets.market_metadata"
        for col in select_list.replace("SELECT ", "", 1).split(",")
    )


def test_is_postgres_session_safe_on_async_mock_without_warning(recwarn):
    mock_db = AsyncMock()
    assert _is_postgres_session(mock_db) is False
    assert [w for w in recwarn if issubclass(w.category, RuntimeWarning)] == []


def test_flat_winner_join_matches_arm1_and_arm2_parity():
    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)
    now = datetime.now(timezone.utc)
    with Session(eng) as s:
        s.add(Sport(id=1, key="mma", name="MMA", group="Combat"))
        for eid in (1, 2, 3):
            s.add(
                Event(
                    id=eid,
                    sport_id=1,
                    home_team_name="Alpha",
                    away_team_name="Beta",
                    commence_time=now,
                    status="suspended",
                )
            )
        # Event 1: all voided, no winner -> voided
        s.add(
            FuturesMarket(
                id=11,
                event_id=1,
                source="kalshi",
                external_id="k11",
                sport_id=1,
                name="Bout",
                category="x",
                market_metadata={"venue_voided": True},
            )
        )
        # Event 2: Completed Match graded No, prop ungraded -> voided
        s.add(
            FuturesMarket(
                id=21,
                event_id=2,
                source="polymarket",
                external_id="p21",
                sport_id=1,
                name="Open: Completed Match: Alpha vs Beta",
                category="x",
                market_metadata={},
            )
        )
        s.add(
            FuturesOutcome(
                id=211,
                market_id=21,
                external_id="o211",
                name="No",
                is_winner=True,
                resolution_source="clob_authoritative",
            )
        )
        s.add(
            FuturesMarket(
                id=22,
                event_id=2,
                source="polymarket",
                external_id="p22",
                sport_id=1,
                name="Open: Alpha vs Beta",
                category="x",
                market_metadata={},
            )
        )
        # Event 3: Completed Match No + another market graded winner -> refused
        s.add(
            FuturesMarket(
                id=31,
                event_id=3,
                source="polymarket",
                external_id="p31",
                sport_id=1,
                name="Open: Completed Match: Alpha vs Beta",
                category="x",
                market_metadata={},
            )
        )
        s.add(
            FuturesOutcome(
                id=311,
                market_id=31,
                external_id="o311",
                name="No",
                is_winner=True,
                resolution_source="clob_authoritative",
            )
        )
        s.add(
            FuturesMarket(
                id=32,
                event_id=3,
                source="polymarket",
                external_id="p32",
                sport_id=1,
                name="Open: Alpha vs Beta",
                category="x",
                market_metadata={},
            )
        )
        s.add(
            FuturesOutcome(
                id=321,
                market_id=32,
                external_id="o321",
                name="Alpha",
                is_winner=True,
                resolution_source="clob_authoritative",
            )
        )
        s.commit()

        class _SyncWrap:
            def __init__(self, inner):
                self._s = inner

            async def execute(self, stmt, *args, **kwargs):
                return self._s.execute(stmt, *args)

        assert asyncio.run(venue_voided_event_ids(_SyncWrap(s), [1, 2, 3])) == {1, 2}
