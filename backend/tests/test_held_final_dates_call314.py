"""Tests for held game/final deadline dates on Discover futures cards (Call 314)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from app.utils import held_final_dates as hfd
from app.utils.feed_reasons import (
    generate_futures_context_summary,
    generate_futures_headline,
    generate_futures_reason,
)
from app.utils.futures_highlights import compute_futures_highlight

NOW = datetime(2025, 1, 15, 12, 0, tzinfo=timezone.utc)


def test_effective_copy_resolution_date_prefers_earlier_held_date():
    venue_dt = NOW + timedelta(days=20)
    final_dt = NOW + timedelta(days=2)
    later_dt = NOW + timedelta(days=25)

    assert hfd.effective_copy_resolution_date(venue_dt, final_dt) == final_dt
    assert hfd.effective_copy_resolution_date(venue_dt, later_dt) == venue_dt
    assert hfd.effective_copy_resolution_date(None, final_dt) == final_dt
    assert hfd.effective_copy_resolution_date(venue_dt, None) == venue_dt


def test_two_days_before_final_uses_two_days_copy_instead_of_month():
    venue_dt = NOW + timedelta(days=20)
    final_dt = NOW + timedelta(days=1, hours=18)
    effective = hfd.effective_copy_resolution_date(venue_dt, final_dt)

    outcomes = [
        {"name": "Team A", "probability": 0.60, "probability_change_24h": None},
        {"name": "Team B", "probability": 0.40, "probability_change_24h": None},
    ]
    hl_with_final = compute_futures_highlight(
        market_tier=1,
        sport_category="basketball",
        resolution_date=effective,
        outcomes=outcomes,
        source_count=1,
        now=NOW,
        market_name="NBA: 2026 NBA Cup Winner",
    )
    assert "resolving_soon_2d" in hl_with_final.reasons
    assert "resolving_soon_30d" not in hl_with_final.reasons

    reason_with_final = generate_futures_reason(
        highlight_reasons=hl_with_final.reasons,
        market_name="NBA: 2026 NBA Cup Winner",
        leader_name="Team A",
        leader_probability=0.60,
        rendered_leader_percent=60,
        rendered_runner_up_percent=40,
        source_count=1,
        now=NOW,
    )
    headline_with_final = generate_futures_headline(
        highlight_reasons=hl_with_final.reasons,
        market_name="NBA: 2026 NBA Cup Winner",
        leader_name="Team A",
        leader_probability=0.60,
        rendered_leader_percent=60,
        rendered_runner_up_percent=40,
        source_count=1,
    )
    context_with_final = generate_futures_context_summary(
        headline=headline_with_final,
        highlight_reasons=hl_with_final.reasons,
        market_name="NBA: 2026 NBA Cup Winner",
        leader_name="Team A",
        leader_probability=0.60,
        rendered_leader_percent=60,
        rendered_runner_up_percent=40,
        source_count=1,
    )
    assert "resolving within two days" in reason_with_final.lower()
    assert "resolves within two days" in context_with_final.lower()
    assert "within a month" not in reason_with_final.lower()
    assert "within a month" not in context_with_final.lower()


@pytest.mark.asyncio
async def test_load_held_final_dates_resolves_direct_container_and_nba_cup_final():
    hfd._reset_cache_for_tests()
    final_dt = datetime(2025, 1, 17, 1, 0, tzinfo=timezone.utc)
    direct_dt = datetime(2025, 1, 16, 20, 0, tzinfo=timezone.utc)
    cup_dt = datetime(2025, 1, 17, 2, 0, tzinfo=timezone.utc)

    class _FakeDB:
        async def execute(self, stmt):
            sql = str(stmt)
            if "FROM events JOIN sports" in sql:
                return SimpleNamespace(all=lambda: [(cup_dt,)])
            if "FROM events" in sql:
                return SimpleNamespace(all=lambda: [(701, direct_dt)])
            if "FROM event_edges" in sql:
                return SimpleNamespace(all=lambda: [(2, final_dt)])
            if "FROM container_provider_anchors" in sql:
                return SimpleNamespace(all=lambda: [])
            return SimpleNamespace(all=lambda: [])

    markets = [
        SimpleNamespace(
            id=1,
            name="Player assists",
            source="kalshi",
            external_id="KX-1",
            event_id=701,
            market_metadata=None,
        ),
        SimpleNamespace(
            id=2,
            name="Tournament Winner",
            source="polymarket",
            external_id="poly-2",
            event_id=None,
            market_metadata=None,
        ),
        SimpleNamespace(
            id=59249431,
            name="NBA: 2026 NBA Cup Winner",
            source="polymarket",
            external_id="877683",
            event_id=None,
            market_metadata=None,
        ),
    ]

    dates = await hfd.load_held_final_dates(_FakeDB(), markets)
    assert dates == {1: direct_dt, 2: final_dt, 59249431: cup_dt}


@pytest.mark.asyncio
async def test_load_held_final_dates_tolerates_non_sql_db_double():
    class _FailingDB:
        async def execute(self, _stmt):
            raise RuntimeError("non-sql test double")

    markets = [
        SimpleNamespace(id=10, name="Some future", source="polymarket", external_id="10", event_id=99)
    ]
    assert await hfd.load_held_final_dates(_FailingDB(), markets) == {}
