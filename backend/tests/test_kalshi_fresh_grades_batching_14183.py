"""#14183 Call 92: batch explicit Kalshi yes/no grades per event, skip unchanged
settlements while preserving corrections + timestamps, and enforce verdict
reporting on `kalshi_fresh_grades`.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import importlib
import logging
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.models.models import FuturesMarket, FuturesOutcome, Sport
from app.routes.futures import _format_market_detail
from app.utils.task_verdict import (
    COMPLETE,
    ENFORCED_TASKS,
    FAILED,
    PARTIAL,
    verdict_for,
)
from tests import _kalshi_service_fake as kalshi_service_fake

bw = importlib.import_module("app.tasks.backfill_winners")


@compiles(JSONB, "sqlite")
def _compile_jsonb_for_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_for_sqlite(_type, _compiler, **_kw):
    return "JSON"


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, object] = {}

    def get(self, key: str):
        return self.store.get(key)

    def setex(self, key: str, ttl: int, value):
        self.store[key] = value

    def delete(self, key: str):
        self.store.pop(key, None)


class _SyncAsyncSession:
    def __init__(self, sync_session, *, fail_on_commit_call: set[int] | None = None):
        self._session = sync_session
        self.execute_log: list[str] = []
        self.commit_calls = 0
        self.rollback_calls = 0
        self._fail_on_commit_call = fail_on_commit_call or set()

    async def execute(self, stmt, params=None):
        self.execute_log.append(str(stmt))
        if params is not None:
            return self._session.execute(stmt, params)
        return self._session.execute(stmt)

    async def commit(self):
        self.commit_calls += 1
        if self.commit_calls in self._fail_on_commit_call:
            raise RuntimeError(f"injected commit error on call {self.commit_calls}")
        self._session.commit()

    async def rollback(self):
        self.rollback_calls += 1
        self._session.rollback()


class _SessionCM:
    def __init__(self, sessions: list[_SyncAsyncSession]):
        self._sessions = list(sessions)
        self._idx = 0

    def __call__(self, *args, **kwargs):
        return self

    async def __aenter__(self):
        sess = self._sessions[min(self._idx, len(self._sessions) - 1)]
        self._idx += 1
        return sess

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeKalshi:
    def __init__(self, answers: dict[str, object]):
        self._answers = answers
        self.asked: list[str] = []

    async def get_event(self, ticker: str):
        self.asked.append(ticker)
        ans = self._answers.get(ticker)
        if isinstance(ans, Exception):
            raise ans
        return ans

    async def close(self):
        return None


def _make_sync_db():
    engine = create_engine("sqlite:///:memory:", future=True)
    tables = [Sport.__table__, FuturesMarket.__table__, FuturesOutcome.__table__]
    for table in tables:
        table.create(bind=engine, checkfirst=True)
    SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)
    sess = SessionLocal()
    sport = Sport(
        key="basketball_nba",
        name="NBA",
        group="Basketball",
        active=True,
    )
    sess.add(sport)
    sess.flush()
    return engine, sess, sport


async def _run_kalshi_backfill(
    monkeypatch,
    *,
    sessions: list[_SyncAsyncSession],
    fresh: list[str],
    answers: dict[str, object],
    fast_lane_only: bool = True,
):
    async def _fake_select(session, limit_, cursor_, *, include_tail=True):
        return list(fresh), []

    async def _fake_longdated(session, limit_, cursor_):
        return []

    async def _fake_empty_list(*args, **kwargs):
        return []

    async def _fake_expiring(*args, **kwargs):
        return [], True

    rc = _FakeRedis()
    venue = _FakeKalshi(answers)
    monkeypatch.setattr(bw, "_select_kalshi_settlement_tickers", _fake_select)
    monkeypatch.setattr(bw, "_select_kalshi_early_settled_tickers", _fake_empty_list)
    monkeypatch.setattr(
        bw, "_select_kalshi_early_settled_longdated_tickers", _fake_longdated
    )
    monkeypatch.setattr(bw, "_select_kalshi_status_sync_tickers", _fake_empty_list)
    monkeypatch.setattr(bw, "_select_kalshi_retracted_open_tickers", _fake_empty_list)
    monkeypatch.setattr(bw, "_select_kalshi_expiring_ungraded_tickers", _fake_expiring)
    monkeypatch.setattr(bw, "get_task_session", _SessionCM(sessions))
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda *a, **k: rc)
    fake_service = kalshi_service_fake.install(monkeypatch, venue)

    with patch.object(bw, "tag_task_session", lambda *a, **k: None):
        stats = await bw._backfill_kalshi_winners(
            limit=500, fast_lane_only=fast_lane_only
        )
    kalshi_service_fake.assert_not_captured(fake_service)
    return stats


@pytest.mark.asyncio
async def test_explicit_yes_no_grades_batched_once_per_side(monkeypatch) -> None:
    engine, sync_sess, sport = _make_sync_db()
    try:
        mkt = FuturesMarket(
            sport_id=sport.id,
            source="kalshi",
            external_id="EVT-BATCH-1",
            name="Test Event",
            status="open",
        )
        sync_sess.add(mkt)
        sync_sess.flush()

        for i in range(1, 4):
            sync_sess.add(
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id=f"LEG-YES-{i}",
                    name=f"Yes {i}",
                    current_probability=0.60,
                    current_american_odds=-150,
                    is_winner=None,
                    resolution_source=None,
                )
            )
        for i in range(1, 5):
            sync_sess.add(
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id=f"LEG-NO-{i}",
                    name=f"No {i}",
                    current_probability=0.40,
                    current_american_odds=150,
                    is_winner=None,
                    resolution_source=None,
                )
            )
        sync_sess.commit()

        async_sess = _SyncAsyncSession(sync_sess)
        stats = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), async_sess],
            fresh=["EVT-BATCH-1"],
            answers={
                "EVT-BATCH-1": {
                    "markets": [
                        {"ticker": f"LEG-YES-{i}", "status": "finalized", "result": "yes"}
                        for i in range(1, 4)
                    ]
                    + [
                        {"ticker": f"LEG-NO-{i}", "status": "finalized", "result": "no"}
                        for i in range(1, 5)
                    ]
                }
            },
        )

        outcome_updates = [
            sql
            for sql in async_sess.execute_log
            if sql.lstrip().upper().startswith("UPDATE FUTURES_OUTCOMES")
        ]
        # 7 legs across YES and NO must batch into 2 UPDATE statements, never 7.
        assert len(outcome_updates) == 2
        assert stats["winners_set"] == 3
        assert stats["losers_set"] == 4
        assert stats["fresh_graded"] == 7
        assert stats["unchanged_skipped"] == 0
        assert stats["not_found"] == 0
        assert stats["terminal"] == "complete"

        rows = sync_sess.execute(
            select(FuturesOutcome).where(FuturesOutcome.market_id == mkt.id)
        ).scalars().all()
        by_ext = {r.external_id: r for r in rows}
        assert all(by_ext[f"LEG-YES-{i}"].is_winner is True for i in range(1, 4))
        assert all(by_ext[f"LEG-YES-{i}"].current_probability == 1.0 for i in range(1, 4))
        assert all(by_ext[f"LEG-NO-{i}"].is_winner is False for i in range(1, 5))
        assert all(by_ext[f"LEG-NO-{i}"].current_probability == 0.0 for i in range(1, 5))
        assert all(r.resolution_source == "api_settlement" for r in rows)
        assert all(r.current_american_odds is None for r in rows)
        assert all(r.price_changed_at is not None for r in rows)
    finally:
        sync_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_unchanged_settlements_skipped_without_timestamp_rewrites_and_not_found_distinguished(
    monkeypatch,
) -> None:
    engine, sync_sess, sport = _make_sync_db()
    sentinel_time = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
    try:
        mkt = FuturesMarket(
            sport_id=sport.id,
            source="kalshi",
            external_id="EVT-UNCHANGED",
            name="Unchanged Event",
            status="resolved",
        )
        sync_sess.add(mkt)
        sync_sess.flush()

        sync_sess.add_all(
            [
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id="LEG-Y",
                    name="Winner",
                    current_probability=1.0,
                    current_american_odds=None,
                    is_winner=True,
                    resolution_source="api_settlement",
                    last_updated=sentinel_time,
                    price_changed_at=sentinel_time,
                ),
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id="LEG-N",
                    name="Loser",
                    current_probability=0.0,
                    current_american_odds=None,
                    is_winner=False,
                    resolution_source="api_settlement",
                    last_updated=sentinel_time,
                    price_changed_at=sentinel_time,
                ),
            ]
        )
        sync_sess.commit()

        async_sess = _SyncAsyncSession(sync_sess)
        stats = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), async_sess],
            fresh=["EVT-UNCHANGED"],
            answers={
                "EVT-UNCHANGED": {
                    "markets": [
                        {"ticker": "LEG-Y", "status": "finalized", "result": "yes"},
                        {"ticker": "LEG-N", "status": "finalized", "result": "no"},
                        {"ticker": "LEG-MISSING", "status": "finalized", "result": "no"},
                    ]
                }
            },
        )

        assert stats["winners_set"] == 0
        assert stats["losers_set"] == 0
        assert stats["unchanged_skipped"] == 2
        assert stats["not_found"] == 1
        assert stats["terminal"] == "complete"

        rows = sync_sess.execute(
            select(FuturesOutcome).where(FuturesOutcome.market_id == mkt.id)
        ).scalars().all()
        for row in rows:
            assert row.last_updated.replace(tzinfo=timezone.utc) == sentinel_time
            assert row.price_changed_at.replace(tzinfo=timezone.utc) == sentinel_time
    finally:
        sync_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_corrections_preserve_or_advance_price_changed_at(monkeypatch) -> None:
    engine, sync_sess, sport = _make_sync_db()
    prior_stamp = datetime(2026, 10, 5, 8, 30, tzinfo=timezone.utc)
    try:
        mkt = FuturesMarket(
            sport_id=sport.id,
            source="kalshi",
            external_id="EVT-CORRECT",
            name="Correction Event",
            status="resolved",
        )
        sync_sess.add(mkt)
        sync_sess.flush()

        sync_sess.add_all(
            [
                # (a) Flipped winner whose price moves from 0.0 -> 1.0 (stamp advances).
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id="FLIP-WIN",
                    name="Flip Winner",
                    current_probability=0.0,
                    current_american_odds=None,
                    is_winner=False,
                    resolution_source="api_settlement",
                    last_updated=prior_stamp,
                    price_changed_at=prior_stamp,
                ),
                # (b) Soft source promoted to api_settlement at same 1.0 price (stamp preserved).
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id="PROMOTE-SRC",
                    name="Promote Source",
                    current_probability=1.0,
                    current_american_odds=None,
                    is_winner=True,
                    resolution_source="pass2_guess",
                    last_updated=prior_stamp,
                    price_changed_at=prior_stamp,
                ),
                # (c) Residual American odds cleared at same 0.0 price (stamp preserved).
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id="CLEAR-ODDS",
                    name="Clear Odds",
                    current_probability=0.0,
                    current_american_odds=-110,
                    is_winner=False,
                    resolution_source="api_settlement",
                    last_updated=prior_stamp,
                    price_changed_at=prior_stamp,
                ),
            ]
        )
        sync_sess.commit()

        async_sess = _SyncAsyncSession(sync_sess)
        stats = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), async_sess],
            fresh=["EVT-CORRECT"],
            answers={
                "EVT-CORRECT": {
                    "markets": [
                        {"ticker": "FLIP-WIN", "status": "finalized", "result": "yes"},
                        {"ticker": "PROMOTE-SRC", "status": "finalized", "result": "yes"},
                        {"ticker": "CLEAR-ODDS", "status": "finalized", "result": "no"},
                    ]
                }
            },
        )

        assert stats["winners_set"] == 2
        assert stats["losers_set"] == 1
        assert stats["terminal"] == "complete"

        by_ext = {
            r.external_id: r
            for r in sync_sess.execute(
                select(FuturesOutcome).where(FuturesOutcome.market_id == mkt.id)
            )
            .scalars()
            .all()
        }
        assert by_ext["FLIP-WIN"].is_winner is True
        assert by_ext["FLIP-WIN"].current_probability == 1.0
        assert by_ext["FLIP-WIN"].price_changed_at.replace(tzinfo=timezone.utc) > prior_stamp

        assert by_ext["PROMOTE-SRC"].resolution_source == "api_settlement"
        assert by_ext["PROMOTE-SRC"].price_changed_at.replace(tzinfo=timezone.utc) == prior_stamp

        assert by_ext["CLEAR-ODDS"].current_american_odds is None
        assert by_ext["CLEAR-ODDS"].price_changed_at.replace(tzinfo=timezone.utc) == prior_stamp
    finally:
        sync_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_task_verdict_enforces_kalshi_fresh_grades_reads_and_commits(
    monkeypatch,
) -> None:
    assert "kalshi_fresh_grades" in ENFORCED_TASKS

    engine, sync_sess, sport = _make_sync_db()
    try:
        m1 = FuturesMarket(
            sport_id=sport.id,
            source="kalshi",
            external_id="EVT-OK",
            name="Healthy Event",
            status="open",
        )
        m2 = FuturesMarket(
            sport_id=sport.id,
            source="kalshi",
            external_id="EVT-BAD",
            name="Bad Event",
            status="open",
        )
        sync_sess.add_all([m1, m2])
        sync_sess.flush()
        sync_sess.add_all(
            [
                FuturesOutcome(
                    market_id=m1.id,
                    external_id="OK-YES",
                    name="OK",
                    current_probability=0.5,
                ),
                FuturesOutcome(
                    market_id=m2.id,
                    external_id="BAD-YES",
                    name="BAD",
                    current_probability=0.5,
                ),
            ]
        )
        sync_sess.commit()

        # 1. Partial read failure -> terminal='partial', verdict PARTIAL.
        partial_stats = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), _SyncAsyncSession(sync_sess)],
            fresh=["EVT-OK", "EVT-BAD"],
            answers={
                "EVT-OK": {
                    "markets": [{"ticker": "OK-YES", "status": "finalized", "result": "yes"}]
                },
                "EVT-BAD": RuntimeError("kalshi timeout"),
            },
        )
        assert partial_stats["api_errors"] == 1
        assert partial_stats["terminal"] == "partial"
        v_partial = verdict_for("kalshi_fresh_grades", partial_stats)
        assert v_partial.verdict == PARTIAL
        assert v_partial.authoritative is True

        # 2. All reads failed -> terminal='failed', verdict FAILED.
        failed_stats = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), _SyncAsyncSession(sync_sess)],
            fresh=["EVT-BAD"],
            answers={"EVT-BAD": RuntimeError("kalshi 503")},
        )
        assert failed_stats["terminal"] == "failed"
        v_failed = verdict_for("kalshi_fresh_grades", failed_stats)
        assert v_failed.verdict == FAILED
        assert v_failed.authoritative is True

        # 3. Commit error -> rollback, zero writes credited, terminal='failed', verdict FAILED.
        commit_fail_sess = _SyncAsyncSession(sync_sess, fail_on_commit_call={1})
        commit_stats = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), commit_fail_sess],
            fresh=["EVT-BAD"],
            answers={
                "EVT-BAD": {
                    "markets": [{"ticker": "BAD-YES", "status": "finalized", "result": "yes"}]
                }
            },
        )
        assert commit_fail_sess.rollback_calls == 1
        assert commit_stats["commit_errors"] == 1
        assert commit_stats["winners_set"] == 0
        assert commit_stats["terminal"] == "failed"
        assert verdict_for("kalshi_fresh_grades", commit_stats).verdict == FAILED

        # 4. Empty queue -> terminal='complete', verdict COMPLETE.
        empty_stats = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess)],
            fresh=[],
            answers={},
        )
        assert empty_stats["terminal"] == "complete"
        assert verdict_for("kalshi_fresh_grades", empty_stats).verdict == COMPLETE
    finally:
        sync_sess.close()
        engine.dispose()


def test_early_settled_leg_on_open_market_detail_at_one_day_vs_stale_lag() -> None:
    """#14183 review (1): routes/futures.py serves 0.0 (not No recent probability) at 1 day lag,
    and withholds probability once lag exceeds OBSERVATION_LAG_DAYS (7d) behind active siblings."""
    base = datetime(2026, 10, 10, 12, 0, tzinfo=timezone.utc)

    def _make_detail_board(active_stamp: datetime):
        early_loser = SimpleNamespace(
            id=101,
            name="Dropped Candidate",
            external_id="LEG-EARLY-NO",
            current_probability=0.0,
            current_american_odds=None,
            rank=2,
            rank_change_24h=None,
            probability_change_24h=None,
            opening_probability=0.12,
            opening_american_odds=None,
            is_winner=False,
            resolution_source="api_settlement",
            last_updated=base,
            price_changed_at=base,
            team_id=None,
            yes_bid=0.0,
            yes_ask=1.0,
            last_price=0.0,
            volume_24h=0.0,
        )
        active_leader = SimpleNamespace(
            id=102,
            name="Active Contender",
            external_id="LEG-LIVE",
            current_probability=0.65,
            current_american_odds=-186,
            rank=1,
            rank_change_24h=None,
            probability_change_24h=None,
            opening_probability=0.55,
            opening_american_odds=None,
            is_winner=None,
            resolution_source=None,
            last_updated=active_stamp,
            price_changed_at=active_stamp,
            team_id=None,
            yes_bid=0.64,
            yes_ask=0.66,
            last_price=0.65,
            volume_24h=1500.0,
        )
        market = SimpleNamespace(
            id=990001,
            name="Primary Nominee",
            description=None,
            category="politics",
            source="kalshi",
            external_id="EVT-OPEN-EARLY",
            status="open",
            sport=None,
            sport_id=None,
            event_id=None,
            market_type=None,
            market_tier=1,
            llm_sport_category="politics",
            mutually_exclusive=True,
            commence_time=None,
            resolution_date=None,
            created_at=base,
            updated_at=active_stamp,
            group_id=None,
            canonical_market_key=None,
            hook_description=None,
            image_url=None,
            category_tags=[],
            market_metadata=None,
            outcomes=[active_leader, early_loser],
        )
        return _format_market_detail(market, None, set(), normalize_numbers=False)

    # At 1 day lag (< OBSERVATION_LAG_DAYS = 7d), early-settled leg keeps 0.0 (not withheld).
    day1 = _make_detail_board(base + timedelta(days=1))
    day1_early = next(o for o in day1["outcomes"] if o["id"] == 101)
    assert day1_early["probability"] == 0.0
    assert day1_early["is_winner"] is False
    assert day1_early["resolution_source"] == "api_settlement"

    # Past 7 days (8 days lag) without co-stamping, stale_observation_keys nulls probability
    # so open OutcomeRow renders "No recent probability".
    day8 = _make_detail_board(base + timedelta(days=8))
    day8_early = next(o for o in day8["outcomes"] if o["id"] == 101)
    assert day8_early["probability"] is None
    assert day8["prices_withheld"] == 1


@pytest.mark.asyncio
async def test_open_market_early_settled_leg_restamps_last_updated_until_terminal(
    monkeypatch,
) -> None:
    """#14183 review (1): while a market still has active legs, keep co-stamping early-settled
    legs' last_updated (freezing price_changed_at); once all venue legs are terminal, flip
    status to resolved and skip unchanged rows on subsequent passes."""
    engine, sync_sess, sport = _make_sync_db()
    prior_stamp = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
    try:
        mkt = FuturesMarket(
            sport_id=sport.id,
            source="kalshi",
            external_id="EVT-OPEN-MID",
            name="Mid-Flight Field",
            status="open",
        )
        sync_sess.add(mkt)
        sync_sess.flush()
        sync_sess.add_all(
            [
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id="LEG-EARLY-NO",
                    name="Out Early",
                    current_probability=0.0,
                    current_american_odds=None,
                    is_winner=False,
                    resolution_source="api_settlement",
                    last_updated=prior_stamp,
                    price_changed_at=prior_stamp,
                ),
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id="LEG-LIVE",
                    name="Still Trading",
                    current_probability=0.55,
                    current_american_odds=-122,
                    is_winner=None,
                    resolution_source=None,
                    last_updated=prior_stamp,
                    price_changed_at=prior_stamp,
                ),
            ]
        )
        sync_sess.commit()

        # Pass 1: venue has LEG-EARLY-NO finalized/no and LEG-LIVE still active -> not terminal.
        pass1 = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), _SyncAsyncSession(sync_sess)],
            fresh=["EVT-OPEN-MID"],
            answers={
                "EVT-OPEN-MID": {
                    "markets": [
                        {"ticker": "LEG-EARLY-NO", "status": "finalized", "result": "no"},
                        {"ticker": "LEG-LIVE", "status": "active", "result": ""},
                    ]
                }
            },
        )
        assert pass1["status_resolved"] == 0
        rows_p1 = {
            r.external_id: r
            for r in sync_sess.execute(
                select(FuturesOutcome).where(FuturesOutcome.market_id == mkt.id)
            )
            .scalars()
            .all()
        }
        assert rows_p1["LEG-EARLY-NO"].last_updated.replace(tzinfo=timezone.utc) > prior_stamp
        assert rows_p1["LEG-EARLY-NO"].price_changed_at.replace(tzinfo=timezone.utc) == prior_stamp

        frozen_mid_stamp = rows_p1["LEG-EARLY-NO"].last_updated.replace(tzinfo=timezone.utc)

        # Pass 2: venue finalizes remaining sibling -> all_terminal flips market to resolved.
        pass2 = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), _SyncAsyncSession(sync_sess)],
            fresh=["EVT-OPEN-MID"],
            answers={
                "EVT-OPEN-MID": {
                    "markets": [
                        {"ticker": "LEG-EARLY-NO", "status": "finalized", "result": "no"},
                        {"ticker": "LEG-LIVE", "status": "finalized", "result": "yes"},
                    ]
                }
            },
        )
        assert pass2["status_resolved"] == 1
        assert pass2["winners_set"] == 1

        # Pass 3: now all_terminal and unchanged -> skipped cleanly with timestamps frozen.
        rows_p2 = {
            r.external_id: r
            for r in sync_sess.execute(
                select(FuturesOutcome).where(FuturesOutcome.market_id == mkt.id)
            )
            .scalars()
            .all()
        }
        settled_stamp = rows_p2["LEG-EARLY-NO"].last_updated.replace(tzinfo=timezone.utc)
        assert settled_stamp >= frozen_mid_stamp

        pass3 = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), _SyncAsyncSession(sync_sess)],
            fresh=["EVT-OPEN-MID"],
            answers={
                "EVT-OPEN-MID": {
                    "markets": [
                        {"ticker": "LEG-EARLY-NO", "status": "finalized", "result": "no"},
                        {"ticker": "LEG-LIVE", "status": "finalized", "result": "yes"},
                    ]
                }
            },
        )
        assert pass3["unchanged_skipped"] == 2
        assert pass3["fresh_unchanged"] == 2
        assert pass3["fresh_graded"] == 0
        rows_p3 = {
            r.external_id: r
            for r in sync_sess.execute(
                select(FuturesOutcome).where(FuturesOutcome.market_id == mkt.id)
            )
            .scalars()
            .all()
        }
        assert rows_p3["LEG-EARLY-NO"].last_updated.replace(tzinfo=timezone.utc) == settled_stamp
    finally:
        sync_sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_fresh_unchanged_counted_logged_rolled_back_and_schema_unique(
    monkeypatch,
    caplog,
) -> None:
    """#14183 review (2, 4): print both graded and unchanged counts for just-settled band,
    roll back fresh_unchanged on commit failure, and prove unique (market_id, external_id)."""
    engine, sync_sess, sport = _make_sync_db()
    sentinel_time = datetime(2026, 10, 1, 12, 0, tzinfo=timezone.utc)
    try:
        mkt = FuturesMarket(
            sport_id=sport.id,
            source="kalshi",
            external_id="EVT-FRESH-UNCH",
            name="Fresh Unchanged Event",
            status="resolved",
        )
        sync_sess.add(mkt)
        sync_sess.flush()
        sync_sess.add_all(
            [
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id="FU-Y",
                    name="Winner",
                    current_probability=1.0,
                    current_american_odds=None,
                    is_winner=True,
                    resolution_source="api_settlement",
                    last_updated=sentinel_time,
                    price_changed_at=sentinel_time,
                ),
                FuturesOutcome(
                    market_id=mkt.id,
                    external_id="FU-N",
                    name="Loser",
                    current_probability=0.0,
                    current_american_odds=None,
                    is_winner=False,
                    resolution_source="api_settlement",
                    last_updated=sentinel_time,
                    price_changed_at=sentinel_time,
                ),
            ]
        )
        sync_sess.commit()

        caplog.set_level(logging.INFO, logger=bw.logger.name)
        stats = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), _SyncAsyncSession(sync_sess)],
            fresh=["EVT-FRESH-UNCH"],
            answers={
                "EVT-FRESH-UNCH": {
                    "markets": [
                        {"ticker": "FU-Y", "status": "finalized", "result": "yes"},
                        {"ticker": "FU-N", "status": "finalized", "result": "no"},
                    ]
                }
            },
        )
        assert stats["fresh_selected"] == 1
        assert stats["fresh_graded"] == 0
        assert stats["fresh_unchanged"] == 2
        assert any(
            "(just-settled band: 1 selected, 0 outcomes graded, 2 unchanged;"
            in rec.getMessage()
            for rec in caplog.records
        )

        # Commit error rolls back fresh_unchanged as well as fresh_graded.
        commit_fail_sess = _SyncAsyncSession(sync_sess, fail_on_commit_call={1})
        rollback_stats = await _run_kalshi_backfill(
            monkeypatch,
            sessions=[_SyncAsyncSession(sync_sess), commit_fail_sess],
            fresh=["EVT-FRESH-UNCH"],
            answers={
                "EVT-FRESH-UNCH": {
                    "markets": [
                        {"ticker": "FU-Y", "status": "finalized", "result": "yes"},
                        {"ticker": "FU-N", "status": "finalized", "result": "no"},
                    ]
                }
            },
        )
        assert rollback_stats["fresh_unchanged"] == 0
        assert rollback_stats["terminal"] == "failed"

        # UniqueConstraint("market_id", "external_id") prevents duplicate external_id rows in one event.
        sync_sess.add(
            FuturesOutcome(
                market_id=mkt.id,
                external_id="FU-Y",
                name="Duplicate Leg",
                current_probability=1.0,
            )
        )
        with pytest.raises(IntegrityError):
            sync_sess.flush()
        sync_sess.rollback()
    finally:
        sync_sess.close()
        engine.dispose()
