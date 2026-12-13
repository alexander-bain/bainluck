"""Regression tests for /api/feed filtered candidate-pool CTE union (#14074).

Measured on production 2026-12-13: ``GET /api/feed?sport=basketball&limit=50``
elapsed ``4,138.51 ms`` with ``futures.candidate_queries = 3,093.87 ms`` because
``sport_filter`` (and ``static_tag_filter``) still ran all 8 pool SELECTs sequentially
across ``futures_markets`` instead of reusing the single ``MATERIALIZED`` CTE union
already used for ``category_filter``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession

from app.routes import feed as feed_mod

FIXED_NOW = datetime(2026, 12, 13, 18, 0, 0, tzinfo=timezone.utc)


def _compile_pg(stmt) -> str:
    return str(
        stmt.compile(
            dialect=postgresql.dialect(),
            compile_kwargs={"literal_binds": True},
        )
    ).lower()


class _FakeResult:
    def __init__(self, rows):
        self._rows = list(rows)

    def all(self):
        return list(self._rows)

    def scalars(self):
        return SimpleNamespace(all=lambda: list(self._rows))


class _RecordingAsyncSession(AsyncSession):
    def __init__(self, replies: list[list]):
        self._replies = list(replies)
        self.statements: list = []

    async def execute(self, statement, *args, **kwargs):
        self.statements.append(statement)
        rows = self._replies.pop(0) if self._replies else []
        return _FakeResult(rows)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sport_filter", "static_tag_filter", "expected_stage"),
    [
        ("basketball", None, "pool_filtered_union"),
        (None, ["nba"], "pool_filtered_union"),
        ("basketball", ["nba"], "pool_filtered_union"),
    ],
)
async def test_compute_ordered_candidate_ids_fuses_sport_and_tag_pools_into_one_cte(
    monkeypatch,
    sport_filter,
    static_tag_filter,
    expected_stage,
):
    monkeypatch.setattr(
        feed_mod,
        "_external_curator_recall_market_ids",
        AsyncMock(return_value=[]),
    )
    timings: list[str] = []
    db = _RecordingAsyncSession(replies=[[(0, 501), (1, 502), (3, 501), (7, 503)]])

    market_ids, pool_counts, curator_ids = await feed_mod._compute_ordered_candidate_ids(
        db,
        FIXED_NOW,
        sport_filter=sport_filter,
        static_tag_filter=static_tag_filter,
        mark_timing=timings.append,
    )

    assert len(db.statements) == 1
    sql = _compile_pg(db.statements[0])
    assert "with cat_base as materialized" in sql
    assert expected_stage in timings
    assert market_ids == [501, 502, 503]
    assert curator_ids == []
    assert pool_counts["sports"] == 1
    assert pool_counts["sports_postseason"] == 1
    assert pool_counts["nonsports_volume"] == 1
    assert pool_counts["nonsports_timely"] == 1
    assert pool_counts["deduped"] == 3


@pytest.mark.asyncio
async def test_unfiltered_discover_keeps_separate_pool_queries_for_index_order_limits(
    monkeypatch,
):
    monkeypatch.setattr(
        feed_mod,
        "_external_curator_recall_market_ids",
        AsyncMock(return_value=[]),
    )
    timings: list[str] = []
    db = _RecordingAsyncSession(replies=[[11], [12], [], [], [], [], [], []])

    market_ids, _pool_counts, _curator_ids = await feed_mod._compute_ordered_candidate_ids(
        db,
        FIXED_NOW,
        sport_filter=None,
        static_tag_filter=None,
        category_filter=None,
        mark_timing=timings.append,
    )

    assert len(db.statements) == 8
    assert "pool_sports" in timings
    assert "pool_filtered_union" not in timings
    assert market_ids == [11, 12]
