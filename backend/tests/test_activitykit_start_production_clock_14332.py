"""#14332 guards the fix's two untested lines.

1. The scheduled job calls ``dispatch_kickoff_starts`` with no ``now`` and no
   ``clock_fn``.  That branch is the only one production runs, so it gets its
   own test: a score written while the pass is reading must still start a card.
2. A pass that sends one start and refuses another must say "partial".
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest

from app.services.activitykit_apns import APNsResult
from app.services.activitykit_start_dispatch import dispatch_kickoff_starts
from app.services.push_audience import KickoffPlan, StartTarget
from tests.test_activitykit_start_push_13052 import (
    _T0,
    _dummy_sessions,
    _DummyDB,
    _FakeTransportPool,
    _MemoryDedup,
)


def _detail(event_id: int, observed_at: datetime) -> dict:
    return {
        "id": event_id,
        "home_team": "Boston Celtics",
        "away_team": "New York Knicks",
        "status": "live",
        "home_score": 4,
        "away_score": 2,
        "score_source": "espn",
        "score_observed_at": observed_at.isoformat(),
        "hero_probability": 0.62,
        "hero_probability_observed_at": observed_at.isoformat(),
    }


async def _jwt() -> str:
    return "hdr.pay.sig"


def _patches(targets):
    return (
        patch(
            "app.services.activitykit_start_dispatch.kickoff_plan",
            new=AsyncMock(
                return_value=KickoffPlan(start=targets, alert=[], next_after=None)
            ),
        ),
        patch(
            "app.services.activitykit_start_dispatch._active_device_ids_for_event",
            new=AsyncMock(return_value=set()),
        ),
    )


@pytest.mark.asyncio
async def test_production_call_shape_starts_a_card_when_a_score_lands_during_the_read():
    """No ``now``, no ``clock_fn``: exactly how ``app/tasks/activitykit_start.py`` calls it."""
    targets = [StartTarget(uuid4(), "production", True, "1.0.8", "11" * 32)]

    async def _finder(_db, _ts):
        return [9911], 1

    async def _reader(_db, event_id: int):
        # The read takes time, and a score is written while it runs: the
        # observation is stamped after the pass took its first clock.
        await asyncio.sleep(0.02)
        return _detail(event_id, datetime.now(timezone.utc))

    pool = _FakeTransportPool(
        outcomes_by_env={"production": [APNsResult("accepted", "apns_accepted")]}
    )
    dedup = _MemoryDedup()
    kickoff, active = _patches(targets)
    with kickoff, active:
        summary = await dispatch_kickoff_starts(
            _dummy_sessions(_DummyDB()),
            pool,
            _jwt,
            dedup,
            detail_reader=_reader,
            candidate_finder=_finder,
        )

    assert summary.rejected == 0
    assert summary.accepted == 1
    assert summary.as_dict()["terminal"] == "ok"
    assert len(dedup.claimed) == 1


@pytest.mark.asyncio
async def test_one_start_sent_and_one_refused_in_the_same_pass_is_partial():
    targets = [StartTarget(uuid4(), "production", True, "1.0.8", "22" * 32)]

    async def _finder(_db, _ts):
        return [9921, 9922], 2

    async def _reader(_db, event_id: int):
        if event_id == 9921:
            return _detail(event_id, _T0 + timedelta(seconds=5))  # refused
        return _detail(event_id, _T0 - timedelta(seconds=1))  # sent

    pool = _FakeTransportPool(
        outcomes_by_env={"production": [APNsResult("accepted", "apns_accepted")]}
    )
    dedup = _MemoryDedup()
    kickoff, active = _patches(targets)
    with kickoff, active:
        summary = await dispatch_kickoff_starts(
            _dummy_sessions(_DummyDB()),
            pool,
            _jwt,
            dedup,
            now=_T0,
            detail_reader=_reader,
            candidate_finder=_finder,
        )

    assert summary.rejected == 1
    assert summary.accepted == 1
    result = summary.as_dict()
    assert result["terminal"] == "partial"
    assert result["status"] == "partial"
    # Only the start that was sent holds a claim.
    assert len(dedup.claimed) == 1
