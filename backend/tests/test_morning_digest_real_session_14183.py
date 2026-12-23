"""#14183: the morning summary was never sent, and a green test said it was fine.

The digest loads a fixed list of columns. A line added later read one more column,
`resolution_date`, that was not on the list. On a real database session that read
starts a query outside the awaited call, so every run ended in an error before
anything was sent. The older test hands the function plain made-up objects, which
have every attribute, so it could not see this.

These tests use the real models and a real `AsyncSession` on an in-memory
database. The production driver refuses a query that starts outside an awaited
call; `_refuse_unawaited_reads` gives the in-memory one the same rule.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import InvalidRequestError, MissingGreenlet
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from sqlalchemy.util.concurrency import in_greenlet

import app.tasks.morning_digest as digest
from app.models.models import DeviceToken, FuturesMarket, FuturesOutcome, Sport, User

NOW = datetime(2020, 6, 1, 14, 5, tzinfo=timezone.utc)
DEADLINE = datetime(2020, 9, 1, tzinfo=timezone.utc)
MARKET_ID = 501


@compiles(JSONB, "sqlite")
def _compile_jsonb_for_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_for_sqlite(_type, _compiler, **_kw):
    return "JSON"


class _FixedClock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)


class _Scores:
    """The cached Discover scores: one market, one score."""

    def mget(self, keys):
        return [json.dumps({"score": 80.0}) for _ in keys]


def _refuse_unawaited_reads(*_args):
    if not in_greenlet():
        raise MissingGreenlet("a database read started outside the awaited call")


@pytest.fixture
async def session(monkeypatch):
    engine = create_engine("sqlite://", poolclass=StaticPool)
    for model in (Sport, FuturesMarket, FuturesOutcome, User, DeviceToken):
        model.__table__.create(bind=engine)
    with Session(engine) as seed:
        seed.add(
            FuturesMarket(
                id=MARKET_ID,
                source="kalshi",
                external_id="MADE-UP-BRIDGE",
                name="Will the harbor bridge open this summer?",
                market_type="binary",
                llm_sport_category="politics",
                status="open",
                volume_24h=1000,
                resolution_date=DEADLINE,
                outcomes=[
                    FuturesOutcome(
                        name="Yes", external_id="y", current_probability=0.62
                    ),
                    FuturesOutcome(
                        name="No", external_id="n", current_probability=0.38
                    ),
                ],
            )
        )
        for user_id, wants_it in ((1, True), (2, False)):
            seed.add(User(id=user_id, push_preferences={"morning_digest": wants_it}))
            seed.add(
                DeviceToken(
                    device_token=f"device-{user_id}",
                    platform="ios",
                    token_kind="fcm",
                    user_id=user_id,
                    is_active=True,
                )
            )
        seed.commit()
    event.listen(engine, "before_cursor_execute", _refuse_unawaited_reads)
    monkeypatch.setattr(digest, "datetime", _FixedClock)
    async with AsyncSession(expire_on_commit=False) as db:
        db.sync_session.bind = engine
        yield db
    engine.dispose()


async def test_an_open_market_becomes_a_candidate_with_its_end_date(session):
    (candidate,) = await digest._gather_digest_candidates(session, _Scores())

    assert candidate.market_id == MARKET_ID
    assert (candidate.leader_name, candidate.leader_prob) == ("Yes", 0.62)
    assert candidate.resolution_date.replace(tzinfo=timezone.utc) == DEADLINE


async def test_the_person_who_asked_for_it_gets_the_summary(session, monkeypatch):
    """The whole job, end to end: one push, to the one person who opted in."""

    @asynccontextmanager
    async def _task_session():
        yield session

    sent: list[dict] = []
    monkeypatch.setattr("app.tasks.base.get_task_session", _task_session)
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda: _Scores())
    monkeypatch.setattr(
        "app.tasks.push_notifications._send_fcm_message", lambda **kw: sent.append(kw)
    )
    monkeypatch.setattr(
        "app.utils.measurement.emit_ga4_event", AsyncMock(return_value=True)
    )

    summary = await digest._run_morning_digest()

    assert (summary["status"], summary["sent"], summary["failed"]) == ("ok", 1, 0)
    assert [message["token"] for message in sent] == ["device-1"]
    assert sent[0]["body"] == "Yes 62% — Will the harbor bridge open this summer?"


async def test_a_column_that_is_not_on_the_list_fails_by_its_own_name(
    session, monkeypatch
):
    """The next reader of an unlisted column gets an error that names it, on the
    market and on its outcomes, in place of a failed read with no name."""
    loaded: list[object] = []

    def _keep(row, _context):
        loaded.append(row)

    for model in (FuturesMarket, FuturesOutcome):
        event.listen(model, "load", _keep)
    try:
        await digest._gather_digest_candidates(session, _Scores())
    finally:
        for model in (FuturesMarket, FuturesOutcome):
            event.remove(model, "load", _keep)

    market = next(row for row in loaded if isinstance(row, FuturesMarket))
    outcome = next(row for row in loaded if isinstance(row, FuturesOutcome))
    with pytest.raises(InvalidRequestError, match="FuturesMarket.description"):
        _ = market.description
    with pytest.raises(InvalidRequestError, match="FuturesOutcome.is_winner"):
        _ = outcome.is_winner
