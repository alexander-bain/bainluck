"""Guard tests for #15432: known_option_sync full-pool rotation & unreached wait visibility."""

from __future__ import annotations

import inspect
import logging
from contextlib import asynccontextmanager
from dataclasses import make_dataclass
from datetime import datetime, timedelta, timezone
from math import ceil
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.kalshi_api import KalshiEvent, KalshiMarket
from app.tasks import kalshi as kt


class _FakeRedisHash:
    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.ttls: dict[str, int] = {}

    def hmget(self, key: str, fields: list[str]) -> list[str | None]:
        bucket = self.hashes.get(key, {})
        return [bucket.get(f) for f in fields]

    def pipeline(self) -> _FakeRedisHash:
        return self

    def hset(self, key: str, mapping: dict[str, str]) -> int:
        bucket = self.hashes.setdefault(key, {})
        bucket.update({str(k): str(v) for k, v in mapping.items()})
        return len(mapping)

    def expire(self, key: str, ttl_s: int) -> bool:
        self.ttls[key] = ttl_s
        return True

    def execute(self) -> list[bool]:
        return [True]


class TestKnownOptionSyncRotation:
    @pytest.mark.asyncio
    async def test_full_pool_covered_without_repeats_before_last_event_checked_once(
        self, monkeypatch
    ):
        import app.tasks.redis_state as redis_state

        pool_size = 13
        max_events = 5
        runs_needed = ceil(pool_size / max_events)
        base_now = datetime.now(timezone.utc)
        Row = make_dataclass(
            "MarketRow", ["id", "external_id", "name", "volume_updated_at"]
        )
        rows = [
            Row(
                mid,
                f"KXPOOL-{mid}",
                f"Pool Market {mid}",
                base_now - timedelta(hours=pool_size - mid + 1),
            )
            for mid in range(1, pool_size + 1)
        ]

        class _MockSession:
            async def execute(self, stmt, params=None):
                res = MagicMock()
                res.fetchall.return_value = list(rows)
                return res

            async def commit(self):
                pass

            async def rollback(self):
                pass

        @asynccontextmanager
        async def _cm(**_kw):
            yield _MockSession()

        checked_order: list[int] = []

        class _Service:
            async def get_event(self, event_ticker: str, with_nested_markets: bool = True):
                mid = int(event_ticker.split("-")[-1])
                checked_order.append(mid)
                return {"event": {"event_ticker": event_ticker}}

            def _parse_event(self, raw):
                et = raw["event"]["event_ticker"]
                return KalshiEvent(
                    event_ticker=et,
                    title=et,
                    category="Sports",
                    mutually_exclusive=True,
                    markets=[
                        KalshiMarket(
                            ticker=f"{et}-OPT",
                            event_ticker=et,
                            title="Opt",
                            yes_sub_title="Opt",
                            status="active",
                            yes_bid=0.45,
                            yes_ask=0.47,
                            last_price=0.46,
                            volume=10,
                        )
                    ],
                )

        async def _noop_sync(*_args, **_kwargs):
            return {
                "created": 0,
                "created_priced": 0,
                "created_unpriced": 0,
                "withdrawn_skipped": 0,
                "existing_unchanged": 1,
            }

        fake_redis = _FakeRedisHash()
        monkeypatch.setattr(kt, "get_task_session", _cm)
        monkeypatch.setattr(kt, "_sync_added_options_for_event", _noop_sync)
        monkeypatch.setattr(redis_state, "get_redis_client", lambda **_kw: fake_redis)

        # Simulate more than 6 hours passing between runs (2h cadence * 4 -> >6h TTL window).
        fake_epoch = [base_now.timestamp()]
        monkeypatch.setattr(kt.time, "time", lambda: fake_epoch[0])
        monkeypatch.setattr(kt, "_LAST_OPTION_SYNC_STAMP", 0.0)

        service = _Service()
        for run_idx in range(runs_needed):
            await kt._sync_known_kalshi_event_options(
                service,
                max_events=max_events,
                deadline_s=30.0,
                sleep_s=0.0,
                now=base_now + timedelta(hours=8 * run_idx),
            )
            fake_epoch[0] += 8 * 3600

        # After ceil(pool_size / max_events) runs, every event is checked at least once,
        # and NO event is checked a second time before the last unchecked event (13) is checked once.
        assert set(checked_order) == set(range(1, pool_size + 1))
        first_seen_all = max(checked_order.index(mid) for mid in range(1, pool_size + 1))
        before_last_first_seen = checked_order[: first_seen_all + 1]
        assert len(before_last_first_seen) == pool_size
        assert len(set(before_last_first_seen)) == pool_size

        # Pass 4 wraps smoothly in oldest-checked order (items 3..7, since 1..2 wrapped in run 3).
        pass4_start = len(checked_order)
        await kt._sync_known_kalshi_event_options(
            service,
            max_events=max_events,
            deadline_s=30.0,
            sleep_s=0.0,
            now=base_now + timedelta(hours=8 * runs_needed),
        )
        assert checked_order[pass4_start:] == [3, 4, 5, 6, 7]


class TestSkippedWaitVisibility:
    def test_summarize_skipped_ages_computes_oldest_median_and_over_1d(self):
        now = datetime.now(timezone.utc)
        timestamps = [
            now - timedelta(hours=6),
            now - timedelta(hours=18),
            (now - timedelta(hours=30)).replace(tzinfo=None),  # naive UTC supported
            now - timedelta(hours=54),
            None,
        ]
        summary = kt._summarize_skipped_ages(timestamps, now=now)
        assert summary == {
            "oldest_age_h": 54.0,
            "median_age_h": 24.0,
            "older_than_1d": 2,
            "never_written": 1,
        }
        assert (
            kt._format_skipped_age_summary(summary)
            == "oldest=54.0h median=24.0h >1d=2 never_written=1"
        )

    def test_warn_helper_includes_wait_ages_when_timestamps_provided(self, caplog):
        now = datetime.now(timezone.utc)
        skipped_ts = [
            now - timedelta(hours=10),
            now - timedelta(hours=25),
            now - timedelta(hours=50),
        ]
        with caplog.at_level(logging.WARNING, logger=kt.logger.name):
            kt._warn_if_existing_events_skipped(
                3,
                total_known=10,
                reason="loop_deadline_hit",
                phase="poll_kalshi",
                skipped_timestamps=skipped_ts,
                now=now,
            )

        assert len(caplog.records) == 1
        msg = caplog.records[0].getMessage()
        assert "3/10" in msg
        assert "oldest=50.0h" in msg
        assert "median=25.0h" in msg
        assert ">1d=2" in msg

    @pytest.mark.asyncio
    async def test_known_option_sync_logs_wait_summary_on_info_and_warning_lines(
        self, monkeypatch, caplog
    ):
        now = datetime.now(timezone.utc)
        Row = make_dataclass(
            "MarketRow", ["id", "external_id", "name", "volume_updated_at"]
        )
        rows = [
            Row(1, "KXSYNC-1", "One", now - timedelta(hours=2)),
            Row(2, "KXSYNC-2", "Two", now - timedelta(hours=12)),
            Row(3, "KXSYNC-3", "Three", now - timedelta(hours=36)),
            Row(4, "KXSYNC-4", "Four", now - timedelta(hours=48)),
        ]

        class _MockSession:
            async def execute(self, stmt, params=None):
                res = MagicMock()
                res.fetchall.return_value = list(rows)
                return res

            async def commit(self):
                pass

            async def rollback(self):
                pass

        @asynccontextmanager
        async def _cm(**_kw):
            yield _MockSession()

        service = MagicMock()
        service.get_event = AsyncMock(return_value={"event": {"event_ticker": "KXSYNC-1"}})
        service._parse_event = MagicMock(return_value=None)

        monkeypatch.setattr(kt, "get_task_session", _cm)
        monkeypatch.setattr(kt, "_load_option_sync_checked_at", lambda _ids: {})
        monkeypatch.setattr(kt, "_mark_option_sync_checked", lambda _ids: None)

        with caplog.at_level(logging.INFO, logger=kt.logger.name):
            stats = await kt._sync_known_kalshi_event_options(
                service, max_events=1, deadline_s=30.0, sleep_s=0.0, now=now
            )

        assert stats["events_skipped"] == 3
        assert stats["skipped_oldest_age_h"] == 48.0
        assert stats["skipped_median_age_h"] == 36.0
        assert stats["skipped_older_than_1d"] == 2

        info_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.INFO]
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert any(
            "poll_kalshi_known_option_sync:" in m and "oldest=48.0h median=36.0h >1d=2" in m
            for m in info_msgs
        )
        assert any(
            "poll_kalshi_known_option_sync: stopped early" in m
            and "oldest=48.0h median=36.0h >1d=2" in m
            for m in warn_msgs
        )

    def test_poll_kalshi_markets_logs_unreached_wait_in_report_and_warning(self):
        src = inspect.getsource(kt._poll_kalshi_markets)
        assert 'stats["unreached_oldest_age_h"]' in src
        assert 'stats["unreached_median_age_h"]' in src
        assert 'stats["unreached_older_than_1d"]' in src
        assert "skipped_timestamps=_unreached_timestamps" in src
        assert "unreached wait: %s" in src
