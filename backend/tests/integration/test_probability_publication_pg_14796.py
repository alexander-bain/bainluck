"""#14796 real-PostgreSQL proof: pre-#12855 opening-tier row + withdrawal + horizon reader.

Pins Fable's #14796 specification (#issuecomment-7449445793):
* When a legacy ``opening``-tier row exists at ``rev=0`` and a later non-venue
  commit computes ``blend_probability=None`` under that same revision, the
  transaction advances ``events.win_probability_sources_rev`` to ``1`` and
  inserts a withdrawal row (``blend_probability=None``) at ``rev=1`` with zero
  ``ERROR`` logs.
* ``horizon_rows`` returns the earlier opening number at a horizon between the
  two rows, and returns ``None`` (no number) at every horizon after the
  withdrawal.
* Repeating the non-venue commit is idempotent at ``rev=1``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import logging

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.models.models import Event, ProbabilityPublication
from app.services.database import Base
from app.utils.nonvenue_live_push import write_nonvenue_probability
from app.utils.probability_publication import (
    BLEND_METHOD,
    COVERAGE_COMPLETE,
    RECORDING_FLAG,
    SCHEMA_VERSION,
    _reset_divergent_log_state_for_tests,
)
from app.utils.publication_reader import horizon_rows
from tests.integration.test_live_blend_concurrent_stamp_pg import (
    MARKER,
    _seed_event,
    needs_postgres,
    pg_engine as _pg_engine,
)

pg_engine = _pg_engine
pytestmark = needs_postgres


@pytest.fixture
async def engine(pg_engine, monkeypatch):
    _reset_divergent_log_state_for_tests()
    monkeypatch.setenv(RECORDING_FLAG, "true")
    async with pg_engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all, tables=[ProbabilityPublication.__table__]
        )
    yield pg_engine
    async with pg_engine.begin() as conn:
        await conn.execute(
            text(
                "DELETE FROM probability_publications WHERE event_id IN"
                " (SELECT e.id FROM events e JOIN sports s ON s.id = e.sport_id"
                " WHERE s.key LIKE :k)"
            ),
            {"k": f"{MARKER}%"},
        )
    _reset_divergent_log_state_for_tests()


def _sessions(engine):
    return async_sessionmaker(engine, expire_on_commit=False)


async def test_opening_row_followed_by_withdrawal_clears_subsequent_horizons_on_postgres(
    engine, caplog
):
    caplog.set_level(logging.ERROR, logger="app.utils.probability_publication")

    now = datetime.now(timezone.utc)
    start_time = now + timedelta(hours=3)
    opening_at = now - timedelta(hours=4)  # T - 7h (before T - 6h cutoff)

    event_id = await _seed_event(engine, {})
    async with engine.begin() as conn:
        await conn.execute(
            update(Event)
            .where(Event.id == event_id)
            .values(
                status="scheduled",
                commence_time=start_time,
                opening_home_probability=0.58,
                espn_win_prob_home=None,
            )
        )
        # Seed a legacy pre-#12855 Tier-3 ("opening") row recorded at T - 7h.
        await conn.execute(
            ProbabilityPublication.__table__.insert().values(
                event_id=event_id,
                rev=0,
                schema_version=SCHEMA_VERSION,
                sources={},
                event_status="scheduled",
                blend_inputs={"espn_win_prob_home": None, "opening_home_probability": 0.58},
                blend_probability=0.58,
                blend_tier="opening",
                blend_method=BLEND_METHOD,
                source_clocks={},
                removed_sources=[],
                observations=[{"source": "betting", "value": None, "removed": True, "rev": 0}],
                coverage=COVERAGE_COMPLETE,
                uncovered_keys=[],
                unobserved_bumps=0,
                prior_txn_row_write=False,
                queued_frame=None,
                queued_frame_matches=None,
                payload_sha256="legacy_pre_12855_opening_row",
                txn_started_at=opening_at,
                recorded_at=opening_at,
            )
        )

    # Committing a non-venue write at T - 3h sees blend=(None, None) vs kept opening 0.58:
    # must bump rev 0 -> 1, record a None withdrawal row at T - 3h, and log zero ERRORs.
    async with _sessions(engine)() as session:
        ev = await session.get(Event, event_id)
        await write_nonvenue_probability(session, ev, "betting", None)
        await session.commit()

    async with engine.connect() as conn:
        rev = (
            await conn.execute(
                select(Event.win_probability_sources_rev).where(Event.id == event_id)
            )
        ).scalar_one()
        pubs = (
            await conn.execute(
                select(ProbabilityPublication)
                .where(ProbabilityPublication.event_id == event_id)
                .order_by(ProbabilityPublication.rev)
            )
        ).mappings().all()

    assert rev == 1
    assert [r["rev"] for r in pubs] == [0, 1]
    assert float(pubs[0]["blend_probability"]) == pytest.approx(0.58)
    assert pubs[0]["blend_tier"] == "opening"
    assert pubs[1]["blend_probability"] is None
    assert pubs[1]["blend_tier"] is None
    assert pubs[1]["coverage"] == COVERAGE_COMPLETE
    assert not caplog.records

    # Horizon reader:
    # - T-24h is before the opening row -> None
    # - T-6h (now - 3h) represents a horizon BEFORE #12855 (between the opening
    #   row at T-7h and the withdrawal at T-3h), where reading 0.58 is right
    #   because that is what the event page showed then; horizons AFTER #12855
    #   and BEFORE today's withdrawal still read that older opening number until
    #   the withdrawal row lands.
    # - T-1h and start are AFTER the withdrawal -> row rev=1 with blend_probability=None
    async with _sessions(engine)() as session:
        h = await horizon_rows(session, event_id)

    assert h is not None
    assert h["horizons"]["t_minus_24h"] is None
    assert h["horizons"]["t_minus_6h"]["rev"] == 0
    assert h["horizons"]["t_minus_6h"]["blend_probability"] == pytest.approx(0.58)
    assert h["horizons"]["t_minus_1h"]["rev"] == 1
    assert h["horizons"]["t_minus_1h"]["blend_probability"] is None
    assert h["horizons"]["start"]["rev"] == 1
    assert h["horizons"]["start"]["blend_probability"] is None

    # Repeat commit is idempotent at rev=1: still 2 rows, rev=1, zero ERRORs.
    async with _sessions(engine)() as session:
        ev = await session.get(Event, event_id)
        await write_nonvenue_probability(session, ev, "betting", None)
        await session.commit()

    async with engine.connect() as conn:
        rev_after = (
            await conn.execute(
                select(Event.win_probability_sources_rev).where(Event.id == event_id)
            )
        ).scalar_one()
        revs_after = (
            await conn.execute(
                select(ProbabilityPublication.rev)
                .where(ProbabilityPublication.event_id == event_id)
                .order_by(ProbabilityPublication.rev)
            )
        ).scalars().all()
    assert rev_after == 1
    assert revs_after == [0, 1]
    assert not caplog.records
