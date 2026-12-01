"""Real-PostgreSQL integration tests for #14164 watermarked snapshot collapse.

Runs in an isolated disposable schema per test against ``SEARCH_TEST_DATABASE_URL``
(wired in CI's ``isolated`` group and ``live-path-watchdog.yml``):
1. Futures bounded-slice walk uses ``ix_futures_odds_snapshots_captured_at``, does
   not repeat already-processed partitions, and catches newly-aged rows.
2. Odds bounded-slice walk uses ``ix_odds_snapshots_captured_at``, advances across
   partitions instead of returning the same 500 every night, and keeps ``#11286``
   whole-row run boundaries intact.
3. Done when #5 (Ruling 519): a real futures chart read (``get_probability_timeline``)
   and real calibration / game-odds queries return identical outputs before and
   after collapsing duplicate snapshots older than 48h.
4. Mid-pass ``SoftTimeLimitExceeded`` preserves the Redis watermark on the last
   completed partition, emits ``collapse_snapshots_alert``, suppresses heartbeat,
   and lets the next run resume without re-reading earlier partitions.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import asyncpg
import pytest
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.models.models import (
    Base,
    Event,
    FuturesMarket,
    FuturesOddsSnapshot,
    FuturesOutcome,
    OddsSnapshot,
    Sport,
)
from app.routes import futures as futures_route
from app.tasks import retention
from app.tasks.precompute_calibration import (
    kalshi_liquidity_exists_sql,
    kalshi_writer_bar_met_sql,
)
from app.utils.kalshi_archive_reader import ArchiveHistory

DB_URL = (
    os.environ.get("SEARCH_TEST_DATABASE_URL")
    or os.environ.get("TEST_DATABASE_URL")
)
UTC = timezone.utc

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(
        not DB_URL,
        reason=(
            "set SEARCH_TEST_DATABASE_URL / TEST_DATABASE_URL to run the "
            "#14164 real-Postgres retention contract"
        ),
    ),
]

_WANTED_TABLES = [
    Base.metadata.tables[name]
    for name in (
        "sports",
        "teams",
        "venues",
        "events",
        "odds_snapshots",
        "win_prob_snapshots",
        "futures_markets",
        "futures_outcomes",
        "futures_odds_snapshots",
    )
]


def _sa_asyncpg_url(url: str) -> str:
    if url.startswith("postgresql://"):
        return "postgresql+asyncpg://" + url[len("postgresql://") :]
    if url.startswith("postgres://"):
        return "postgresql+asyncpg://" + url[len("postgres://") :]
    return url


def _raw_pg_url(url: str) -> str:
    return _sa_asyncpg_url(url).replace("postgresql+asyncpg://", "postgresql://", 1)


@asynccontextmanager
async def _isolated_pg_schema():
    assert DB_URL
    sa_url = _sa_asyncpg_url(DB_URL)
    raw_url = _raw_pg_url(DB_URL)
    schema = f"ret_14164_{uuid.uuid4().hex[:12]}"

    conn = await asyncpg.connect(raw_url)
    try:
        await conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        await conn.execute(f"CREATE SCHEMA {schema}")
    finally:
        await conn.close()

    engine = create_async_engine(
        sa_url,
        pool_size=2,
        max_overflow=1,
        connect_args={"server_settings": {"search_path": schema}},
    )
    try:
        async with engine.begin() as sa_conn:
            await sa_conn.run_sync(
                lambda sync_conn: Base.metadata.create_all(sync_conn, tables=_WANTED_TABLES)
            )
            await sa_conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS idx_fos_outcome_captured "
                    "ON futures_odds_snapshots (outcome_id, captured_at)"
                )
            )
            await sa_conn.execute(
                text(
                    "CREATE INDEX IF NOT EXISTS ix_odds_snapshots_event_bookmaker_captured "
                    "ON odds_snapshots (event_id, bookmaker, captured_at)"
                )
            )
        yield async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    finally:
        await engine.dispose()
        drop_conn = await asyncpg.connect(raw_url)
        try:
            await drop_conn.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        finally:
            await drop_conn.close()


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, bytes] = {}

    def get(self, key: str):
        return self.store.get(key)

    def set(self, key: str, value: str):
        self.store[key] = value.encode() if isinstance(value, str) else value
        return True


def _wire_harness(monkeypatch, Session, *, hb_calls: list[tuple[str, str | None]] | None = None):
    from app.tasks import redis_state
    from app.utils import heartbeat as hb_mod

    redis = _FakeRedis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda: redis)

    @asynccontextmanager
    async def _pg_session(**_kw):
        async with Session() as s:
            try:
                yield s
                await s.commit()
            except Exception:
                await s.rollback()
                raise

    monkeypatch.setattr(retention, "get_task_session", _pg_session)

    async def _hb(env_var: str, *, fallback_env_var: str | None = None, **_kw):
        if hb_calls is not None:
            hb_calls.append((env_var, fallback_env_var))
        return True

    monkeypatch.setattr(hb_mod, "ping_heartbeat_async", _hb)
    return redis


def _collect_indexes(node) -> list[str]:
    names: list[str] = []
    if isinstance(node, dict):
        if "Index Name" in node:
            names.append(node["Index Name"])
        if "Plan" in node:
            names.extend(_collect_indexes(node["Plan"]))
        for child in node.get("Plans", ()):
            names.extend(_collect_indexes(child))
    elif isinstance(node, list):
        for item in node:
            names.extend(_collect_indexes(item))
    return names


async def test_futures_sliced_walk_uses_captured_at_index_and_resumes(monkeypatch):
    async with _isolated_pg_schema() as Session:
        hb_calls: list[tuple[str, str | None]] = []
        redis = _wire_harness(monkeypatch, Session, hb_calls=hb_calls)
        now = datetime.now(UTC).replace(second=0, microsecond=0)

        async with Session() as s:
            m = FuturesMarket(
                source="kalshi",
                external_id="KX-14164-FUT",
                name="Test Futures Market",
                status="open",
                mutually_exclusive=True,
            )
            s.add(m)
            await s.flush()
            outcomes = []
            for idx in range(3):
                o = FuturesOutcome(
                    market_id=m.id,
                    external_id=f"OUT-{idx}",
                    name=f"Outcome {idx}",
                    current_probability=0.30,
                )
                s.add(o)
                outcomes.append(o)
            await s.flush()

            # Stagger outcomes at -120h, -100h, -80h (3 identical readings each).
            for o, hours_ago in zip(outcomes, (120, 100, 80)):
                base = now - timedelta(hours=hours_ago)
                for step in range(3):
                    s.add(
                        FuturesOddsSnapshot(
                            outcome_id=o.id,
                            bookmaker="kalshi",
                            probability=0.30,
                            yes_bid=0.29,
                            yes_ask=0.31,
                            last_price=0.30,
                            captured_at=base + timedelta(minutes=5 * step),
                            reading_count=1,
                        )
                    )
            await s.commit()

        # Verify EXPLAIN uses `ix_futures_odds_snapshots_captured_at` (with seqscan off on 9-row table).
        async with Session() as s:
            await s.execute(text("SET LOCAL enable_seqscan = off"))
            probe_plan = (
                await s.execute(
                    text(
                        "EXPLAIN (FORMAT JSON) "
                        "SELECT captured_at FROM futures_odds_snapshots "
                        "WHERE captured_at >= :a AND captured_at < :b "
                        "ORDER BY captured_at ASC LIMIT 1"
                    ),
                    {"a": now - timedelta(days=10), "b": now - timedelta(hours=48)},
                )
            ).scalar()
            slice_plan = (
                await s.execute(
                    text(
                        "EXPLAIN (FORMAT JSON) "
                        "SELECT outcome_id, MAX(captured_at) AS last_aged "
                        "FROM futures_odds_snapshots "
                        "WHERE captured_at >= :a AND captured_at < :b "
                        "GROUP BY outcome_id "
                        "ORDER BY last_aged, outcome_id LIMIT 500"
                    ),
                    {"a": now - timedelta(hours=121), "b": now - timedelta(hours=115)},
                )
            ).scalar()
        assert "ix_futures_odds_snapshots_captured_at" in _collect_indexes(probe_plan)
        assert "ix_futures_odds_snapshots_captured_at" in _collect_indexes(slice_plan)

        # Pass 1 (limit=2): collapses outcomes[0] and outcomes[1] only.
        pass1 = await retention._collapse_snapshots_impl(
            min_age_hours=48, table="futures", limit=2
        )
        assert pass1["terminal"] == "complete"
        assert pass1["resumed_from"] == "floor:absent"
        assert pass1["partitions_selected"] == 2
        assert pass1["partitions_processed"] == 2
        assert pass1["rows_deleted"] == 4
        assert pass1["keepers_updated"] == 2
        assert pass1["caught_up"] is False
        assert pass1["watermark"]["outcome_id"] == outcomes[1].id
        assert len(hb_calls) == 1

        # Pass 2 (limit=2): advances to outcomes[2] without repeating outcomes[0..1].
        pass2 = await retention._collapse_snapshots_impl(
            min_age_hours=48, table="futures", limit=2
        )
        assert pass2["resumed_from"] == "redis"
        assert pass2["partitions_selected"] == 1
        assert pass2["rows_deleted"] == 2
        assert pass2["watermark"]["outcome_id"] == outcomes[2].id
        assert pass2["caught_up"] is True

        # Pass 3: caught up -> selects 0 partitions (does NOT re-pick keepers!).
        pass3 = await retention._collapse_snapshots_impl(
            min_age_hours=48, table="futures", limit=2
        )
        assert pass3["partitions_selected"] == 0
        assert pass3["rows_deleted"] == 0
        assert pass3["caught_up"] is True

        # Newly-aged consecutive readings inserted on outcomes[2] are picked up.
        async with Session() as s:
            for m_off in (0, 5):
                s.add(
                    FuturesOddsSnapshot(
                        outcome_id=outcomes[2].id,
                        bookmaker="kalshi",
                        probability=0.35,
                        yes_bid=0.34,
                        yes_ask=0.36,
                        last_price=0.35,
                        captured_at=now - timedelta(hours=50) + timedelta(minutes=m_off),
                        reading_count=1,
                    )
                )
            await s.commit()

        pass4 = await retention._collapse_snapshots_impl(
            min_age_hours=48, table="futures", limit=2
        )
        assert pass4["partitions_selected"] == 1
        assert pass4["rows_deleted"] == 1
        assert json.loads(redis.store[retention.FUTURES_WATERMARK_KEY])["outcome_id"] == outcomes[2].id


async def test_odds_sliced_walk_does_not_repeat_same_events(monkeypatch):
    async with _isolated_pg_schema() as Session:
        redis = _wire_harness(monkeypatch, Session)
        now = datetime.now(UTC).replace(second=0, microsecond=0)

        async with Session() as s:
            sport = Sport(key="basketball_nba", name="NBA")
            s.add(sport)
            await s.flush()
            events = []
            for idx in range(3):
                ev = Event(
                    sport_id=sport.id,
                    home_team_name=f"Home {idx}",
                    away_team_name=f"Away {idx}",
                    commence_time=now - timedelta(hours=60),
                    status="completed",
                )
                s.add(ev)
                events.append(ev)
            await s.flush()

            # e0 (-120h), e1 (-90h), e2 (-60h): each gets 3 identical rows + 1 moved spread (#11286)
            for ev, h_ago in zip(events, (120, 90, 60)):
                base = now - timedelta(hours=h_ago)
                for step, spread in ((0, -3.0), (5, -3.0), (10, -3.0), (15, -4.5)):
                    s.add(
                        OddsSnapshot(
                            event_id=ev.id,
                            bookmaker="draftkings",
                            home_moneyline=-150,
                            away_moneyline=130,
                            home_spread=spread,
                            home_spread_odds=-110,
                            away_spread_odds=-110,
                            over_under=220.5,
                            over_odds=-110,
                            under_odds=-110,
                            home_win_probability=0.58,
                            away_win_probability=0.42,
                            projected_home_score=111.5,
                            projected_away_score=108.5,
                            captured_at=base + timedelta(minutes=step),
                            reading_count=1,
                        )
                    )
            await s.commit()

        async with Session() as s:
            await s.execute(text("SET LOCAL enable_seqscan = off"))
            odds_plan = (
                await s.execute(
                    text(
                        "EXPLAIN (FORMAT JSON) "
                        "SELECT captured_at FROM odds_snapshots "
                        "WHERE captured_at >= :a AND captured_at < :b "
                        "ORDER BY captured_at ASC LIMIT 1"
                    ),
                    {"a": now - timedelta(days=10), "b": now - timedelta(hours=48)},
                )
            ).scalar()
        assert "ix_odds_snapshots_captured_at" in _collect_indexes(odds_plan)

        # Pass 1 (limit=2): reaches events[0..1], collapses 2 duplicate rows each -> 4 deleted.
        p1 = await retention._collapse_snapshots_impl(min_age_hours=48, table="odds", limit=2)
        assert p1["partitions_selected"] == 2
        assert p1["rows_deleted"] == 4
        assert p1["watermark"]["event_id"] == events[1].id

        # Pass 2 (limit=2): does NOT re-pick events[0..1]; reaches events[2] -> 2 deleted!
        p2 = await retention._collapse_snapshots_impl(min_age_hours=48, table="odds", limit=2)
        assert p2["resumed_from"] == "redis"
        assert p2["partitions_selected"] == 1
        assert p2["rows_deleted"] == 2
        assert p2["watermark"]["event_id"] == events[2].id
        assert p2["caught_up"] is True
        assert retention.ODDS_WATERMARK_KEY in redis.store

        # Verify #11286 spread move survived (2 surviving rows per event: -3.0 keeper + -4.5 row).
        async with Session() as s:
            rem = (
                await s.execute(
                    text(
                        "SELECT event_id, home_spread, reading_count "
                        "FROM odds_snapshots ORDER BY event_id, captured_at"
                    )
                )
            ).all()
        assert len(rem) == 6
        assert [float(r[1]) for r in rem] == [-3.0, -4.5] * 3
        assert [int(r[2]) for r in rem] == [3, 1] * 3


async def _read_chart(session: AsyncSession, market_id: int) -> dict:
    with (
        patch.object(futures_route, "_withheld_price_outcome_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_unsupported_opening_ids", AsyncMock(return_value=set())),
        patch.object(futures_route, "load_archive_history", AsyncMock(return_value=ArchiveHistory())),
        patch.object(
            futures_route,
            "_load_generic_venue_history",
            AsyncMock(return_value=futures_route._GenericVenueHistory()),
        ),
        patch.object(futures_route, "add_timeline_steps", AsyncMock()),
        patch.object(futures_route, "grammy_nominee_fields", AsyncMock(return_value={})),
    ):
        payload = await futures_route.get_probability_timeline(
            market_id=market_id,
            top=10,
            hours=168,
            db=session,
        )
    return {
        "timeline": payload["timeline"],
        "outcomes": payload["outcomes"],
        "actual_hours": payload["actual_hours"],
    }


async def _read_calibration_metrics(session: AsyncSession, market_id: int, event_id: int) -> dict:
    horizon_rows = (
        await session.execute(
            text("""
                SELECT fo.id AS outcome_id, horizon.probability AS horizon_prob
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                LEFT JOIN LATERAL (
                    SELECT fos.probability
                    FROM futures_odds_snapshots fos
                    WHERE fos.outcome_id = fo.id
                      AND fos.captured_at <= fm.resolution_date - INTERVAL '1 day'
                      AND fos.probability > 0 AND fos.probability < 1
                    ORDER BY fos.captured_at DESC
                    LIMIT 1
                ) horizon ON true
                WHERE fm.id = :mid
                ORDER BY fo.id
            """),
            {"mid": market_id},
        )
    ).mappings().all()

    opening_rows = (
        await session.execute(
            text(f"""
                SELECT fo.id AS outcome_id,
                       snap.probability AS opening_prob,
                       snap.captured_at AS opening_at,
                       {kalshi_liquidity_exists_sql('fm.source', 'fo.id')} AS has_liq,
                       {kalshi_writer_bar_met_sql('fm.source', 'fo.id')} AS has_spread
                FROM futures_outcomes fo
                JOIN futures_markets fm ON fm.id = fo.market_id
                LEFT JOIN LATERAL (
                    SELECT fos.probability, fos.captured_at
                    FROM futures_odds_snapshots fos
                    WHERE fos.outcome_id = fo.id
                      AND fos.probability > 0 AND fos.probability < 1
                    ORDER BY fos.captured_at ASC
                    LIMIT 1
                ) snap ON true
                WHERE fm.id = :mid
                ORDER BY fo.id
            """),
            {"mid": market_id},
        )
    ).mappings().all()

    odds_summary = (
        await session.execute(
            text("""
                SELECT
                    COUNT(DISTINCT (
                        bookmaker, home_moneyline, away_moneyline,
                        home_spread, over_under, projected_home_score,
                        projected_away_score, home_win_probability
                    )) AS distinct_states,
                    SUM(COALESCE(reading_count, 1)) AS total_readings,
                    MIN(captured_at) AS first_seen,
                    MAX(COALESCE(valid_until, captured_at)) AS last_confirmed,
                    (ARRAY_AGG(home_spread ORDER BY captured_at ASC, id ASC))[1] AS opening_spread,
                    (ARRAY_AGG(home_spread ORDER BY captured_at DESC, id DESC))[1] AS closing_spread,
                    (ARRAY_AGG(home_win_probability ORDER BY captured_at DESC, id DESC))[1] AS closing_prob
                FROM odds_snapshots
                WHERE event_id = :eid
            """),
            {"eid": event_id},
        )
    ).mappings().one()

    return {
        "horizon": [dict(r) for r in horizon_rows],
        "opening": [dict(r) for r in opening_rows],
        "odds_summary": dict(odds_summary),
    }


async def test_chart_and_calibration_reads_identical_before_and_after_collapse(monkeypatch):
    """Done when #5 (Ruling 519): chart & calibration reads match bit-for-bit after collapse."""
    async with _isolated_pg_schema() as Session:
        _wire_harness(monkeypatch, Session)
        now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)

        async with Session() as s:
            sport = Sport(key="basketball_nba", name="NBA")
            s.add(sport)
            await s.flush()
            ev = Event(
                sport_id=sport.id,
                home_team_name="Boston Celtics",
                away_team_name="New York Knicks",
                commence_time=now - timedelta(hours=72),
                status="completed",
            )
            s.add(ev)

            market = FuturesMarket(
                source="kalshi",
                external_id="KX-14164-CAL",
                name="Championship Winner",
                status="resolved",
                resolution_date=now - timedelta(hours=12),
                mutually_exclusive=True,
                volume=100000,
            )
            s.add(market)
            await s.flush()

            outcomes = []
            for idx, (name, prob, winner) in enumerate(
                [("Team A", 0.60, True), ("Team B", 0.30, False), ("Team C", 0.10, False)]
            ):
                o = FuturesOutcome(
                    market_id=market.id,
                    external_id=f"CAL-OUT-{idx}",
                    name=name,
                    current_probability=prob,
                    opening_probability=prob,
                    calibration_probability=prob,
                    is_winner=winner,
                    last_updated=now - timedelta(hours=12),
                )
                s.add(o)
                outcomes.append(o)
            await s.flush()

            # Intra-bucket identical runs at -96h and -72h (>48h old), plus a distinct move at -72h.
            for o, base_p, next_p in zip(
                outcomes, (0.55, 0.35, 0.10), (0.60, 0.28, 0.12)
            ):
                for m_off in (5, 20, 35, 50):
                    s.add(
                        FuturesOddsSnapshot(
                            outcome_id=o.id,
                            bookmaker="kalshi",
                            probability=base_p,
                            yes_bid=round(base_p - 0.01, 4),
                            yes_ask=round(base_p + 0.01, 4),
                            last_price=base_p,
                            captured_at=now - timedelta(hours=96) + timedelta(minutes=m_off),
                            reading_count=1,
                        )
                    )
                for m_off in (5, 20, 35):
                    s.add(
                        FuturesOddsSnapshot(
                            outcome_id=o.id,
                            bookmaker="kalshi",
                            probability=next_p,
                            yes_bid=round(next_p - 0.01, 4),
                            yes_ask=round(next_p + 0.01, 4),
                            last_price=next_p,
                            captured_at=now - timedelta(hours=72) + timedelta(minutes=m_off),
                            reading_count=1,
                        )
                    )

            # Game odds intra-hour duplicate readings >48h old
            for m_off in (5, 10, 15, 20):
                s.add(
                    OddsSnapshot(
                        event_id=ev.id,
                        bookmaker="fanduel",
                        home_moneyline=-140,
                        away_moneyline=120,
                        home_spread=-2.5,
                        home_spread_odds=-110,
                        away_spread_odds=-110,
                        over_under=215.5,
                        over_odds=-110,
                        under_odds=-110,
                        home_win_probability=0.57,
                        away_win_probability=0.43,
                        projected_home_score=109.0,
                        projected_away_score=106.5,
                        captured_at=now - timedelta(hours=80) + timedelta(minutes=m_off),
                        reading_count=1,
                    )
                )
            await s.commit()

        async with Session() as s:
            chart_before = await _read_chart(s, market.id)
            cal_before = await _read_calibration_metrics(s, market.id, ev.id)

        fut_res = await retention._collapse_snapshots_impl(
            min_age_hours=48, table="futures", limit=20
        )
        odds_res = await retention._collapse_snapshots_impl(
            min_age_hours=48, table="odds", limit=20
        )
        # 3 outcomes * (3 deleted at -96h + 2 deleted at -72h) = 15 deleted
        assert fut_res["terminal"] == "complete"
        assert fut_res["rows_deleted"] == 15
        assert fut_res["keepers_updated"] == 6
        assert odds_res["terminal"] == "complete"
        assert odds_res["rows_deleted"] == 3
        assert odds_res["keepers_updated"] == 1

        async with Session() as s:
            chart_after = await _read_chart(s, market.id)
            cal_after = await _read_calibration_metrics(s, market.id, ev.id)
            keeper = (
                await s.execute(
                    text(
                        "SELECT captured_at, valid_until, reading_count "
                        "FROM odds_snapshots WHERE event_id = :eid"
                    ),
                    {"eid": ev.id},
                )
            ).mappings().one()

        assert keeper["reading_count"] == 4
        assert keeper["valid_until"] == keeper["captured_at"] + timedelta(minutes=15)
        assert chart_after == chart_before
        assert cal_after["horizon"] == cal_before["horizon"]
        assert cal_after["opening"] == cal_before["opening"]
        assert cal_after["odds_summary"] == cal_before["odds_summary"]


async def test_restart_mid_pass_loses_at_most_one_partition_and_logs_alert(
    monkeypatch, caplog
):
    async with _isolated_pg_schema() as Session:
        hb_calls: list[tuple[str, str | None]] = []
        redis = _wire_harness(monkeypatch, Session, hb_calls=hb_calls)
        now = datetime.now(UTC).replace(second=0, microsecond=0)

        async with Session() as s:
            m = FuturesMarket(
                source="kalshi",
                external_id="KX-14164-RESUME",
                name="Resume Market",
                status="open",
                mutually_exclusive=True,
            )
            s.add(m)
            await s.flush()
            outcomes = []
            for idx, h_ago in enumerate((120, 100, 80)):
                o = FuturesOutcome(
                    market_id=m.id,
                    external_id=f"RES-{idx}",
                    name=f"Runner {idx}",
                    current_probability=0.25,
                )
                s.add(o)
                outcomes.append(o)
            await s.flush()
            for o, h_ago in zip(outcomes, (120, 100, 80)):
                base = now - timedelta(hours=h_ago)
                for step in range(2):
                    s.add(
                        FuturesOddsSnapshot(
                            outcome_id=o.id,
                            bookmaker="kalshi",
                            probability=0.25,
                            captured_at=base + timedelta(minutes=step * 5),
                            reading_count=1,
                        )
                    )
            await s.commit()

        orig_collapse = retention._collapse_partition_sql

        async def _timeout_on_second(session, cfg, part_id, cutoff):
            if part_id == outcomes[1].id:
                raise SoftTimeLimitExceeded()
            return await orig_collapse(session, cfg, part_id, cutoff)

        monkeypatch.setattr(retention, "_collapse_partition_sql", _timeout_on_second)
        caplog.set_level(logging.WARNING, logger=retention.__name__)

        with pytest.raises(SoftTimeLimitExceeded):
            await retention._collapse_snapshots_impl(
                min_age_hours=48, table="futures", limit=10
            )

        assert json.loads(redis.store[retention.FUTURES_WATERMARK_KEY])["outcome_id"] == outcomes[0].id
        assert hb_calls == []
        assert any("reason=soft_time_limit" in r.message for r in caplog.records)

        # Restore normal collapse and resume: should process ONLY outcomes[1] and outcomes[2].
        monkeypatch.setattr(retention, "_collapse_partition_sql", orig_collapse)
        resumed = await retention._collapse_snapshots_impl(
            min_age_hours=48, table="futures", limit=10
        )
        assert resumed["resumed_from"] == "redis"
        assert resumed["partitions_selected"] == 2
        assert resumed["partitions_processed"] == 2
        assert resumed["rows_deleted"] == 2
        assert resumed["terminal"] == "complete"
        assert len(hb_calls) == 1
