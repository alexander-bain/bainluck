"""Guard tests for #15343: newly added Kalshi options & loud skipped-event warnings."""

from __future__ import annotations

import ast
import inspect
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.services import kalshi_api as ka
from app.services.kalshi_api import KalshiEvent, KalshiMarket
from app.tasks import kalshi as kt


FIXED_NOW = datetime(2025, 6, 15, 12, 0, tzinfo=timezone.utc)


def _mk_leg(
    event_ticker: str,
    suffix: str,
    name: str,
    *,
    status: str = "active",
    yes_bid: float | None = 0.45,
    yes_ask: float | None = 0.47,
    last_price: float | None = 0.46,
) -> KalshiMarket:
    return KalshiMarket(
        ticker=f"{event_ticker}-{suffix}",
        event_ticker=event_ticker,
        title=name,
        yes_sub_title=name,
        status=status,
        yes_bid=yes_bid,
        yes_ask=yes_ask,
        last_price=last_price,
        volume=100,
    )


class _CompileOnlyResult:
    def __init__(self, scalar_val=None, rows=()):
        self._scalar = scalar_val
        self._rows = list(rows)

    def fetchall(self):
        return list(self._rows)

    def scalar_one_or_none(self):
        return self._scalar


class _FakeOptionSyncSession:
    """Tracks SQL statements and compiles INSERTs against Postgres without a DB."""

    def __init__(self, initial_existing: list[str], next_id_start: int = 100):
        self.existing = list(initial_existing)
        self.next_id = next_id_start
        self.executed: list[tuple[str, str]] = []
        self.committed = 0
        self.rolled_back = 0

    async def execute(self, stmt, params=None):
        sql = str(
            stmt.compile(
                dialect=postgresql.dialect(),
                compile_kwargs={"literal_binds": False},
            )
        )
        upper = sql.lstrip().upper()
        if upper.startswith("SELECT"):
            self.executed.append(("SELECT", sql))
            return _CompileOnlyResult(rows=[(tk,) for tk in self.existing])
        if upper.startswith("INSERT INTO FUTURES_OUTCOMES"):
            assert "ON CONFLICT" in upper and "DO NOTHING" in upper, sql
            self.executed.append(("INSERT_OUTCOME", sql))
            new_id = self.next_id
            self.next_id += 1
            compiled_params = stmt.compile().params
            ext_id = compiled_params.get("external_id")
            if ext_id and ext_id not in self.existing:
                self.existing.append(ext_id)
            return _CompileOnlyResult(scalar_val=new_id)
        if upper.startswith("INSERT INTO FUTURES_ODDS_SNAPSHOTS"):
            self.executed.append(("INSERT_SNAPSHOT", sql))
            return _CompileOnlyResult(scalar_val=1)
        raise AssertionError(f"Unexpected statement in additive option sync: {sql}")

    async def commit(self):
        self.committed += 1

    async def rollback(self):
        self.rolled_back += 1


class TestAdditiveOptionSync:
    @pytest.mark.asyncio
    async def test_second_read_with_one_more_option_inserts_only_the_new_row(self):
        et = "KXHEISMANTEST-27"
        session = _FakeOptionSyncSession([f"{et}-JSMIT", f"{et}-DMENS"])
        legs = [
            _mk_leg(et, "JSMIT", "Jeremiah Smith", yes_bid=0.60, yes_ask=0.62, last_price=0.61),
            _mk_leg(et, "DMENS", "Darian Mensah", yes_bid=0.10, yes_ask=0.12, last_price=0.11),
            _mk_leg(et, "GLOP", "Gio Lopez", yes_bid=0.0, yes_ask=0.01, last_price=0.01),
        ]

        first = await kt._sync_added_options_for_event(
            session, 189, "Heisman Trophy Winner", legs, now=FIXED_NOW
        )
        assert first == {
            "created": 1,
            "created_priced": 1,
            "created_unpriced": 0,
            "withdrawn_skipped": 0,
            "existing_unchanged": 2,
        }
        assert [kind for kind, _ in session.executed] == [
            "SELECT",
            "INSERT_OUTCOME",
            "INSERT_SNAPSHOT",
        ]
        assert not any(
            "UPDATE" in sql.upper() for _, sql in session.executed
        ), "existing option rows must never be modified"

        # A follow-up pass with the same three options writes nothing.
        session.executed.clear()
        second = await kt._sync_added_options_for_event(
            session, 189, "Heisman Trophy Winner", legs, now=FIXED_NOW
        )
        assert second["created"] == 0
        assert second["existing_unchanged"] == 3
        assert [kind for kind, _ in session.executed] == ["SELECT"]

    @pytest.mark.asyncio
    async def test_unpriced_and_withdrawn_new_options(self):
        et = "KXAWARDTEST-27"
        session = _FakeOptionSyncSession([f"{et}-ONE"])
        legs = [
            _mk_leg(et, "ONE", "Player One"),
            _mk_leg(
                et,
                "TWO",
                "Player Two",
                yes_bid=None,
                yes_ask=None,
                last_price=None,
            ),
            _mk_leg(
                et,
                "THREE",
                "Player Three",
                status="inactive",
                yes_bid=0.20,
                yes_ask=0.22,
                last_price=0.21,
            ),
        ]

        res = await kt._sync_added_options_for_event(
            session, 65536420, "All-Tournament Team", legs, now=FIXED_NOW
        )
        assert res["created"] == 1
        assert res["created_unpriced"] == 1
        assert res["created_priced"] == 0
        assert res["withdrawn_skipped"] == 1
        assert [kind for kind, _ in session.executed] == ["SELECT", "INSERT_OUTCOME"]


class TestKnownEventOptionSyncAndLoudWarnings:
    def test_warn_helper_logs_skipped_count_when_nonzero(self, caplog):
        with caplog.at_level(logging.WARNING, logger=kt.logger.name):
            assert kt._warn_if_existing_events_skipped(0, total_known=10, reason="none") == 0
            assert not caplog.records

            assert (
                kt._warn_if_existing_events_skipped(
                    42, total_known=100, reason="loop_deadline_hit", phase="poll_kalshi"
                )
                == 42
            )
            assert len(caplog.records) == 1
            msg = caplog.records[0].getMessage()
            assert "42/100" in msg and "loop_deadline_hit" in msg

    @pytest.mark.asyncio
    async def test_known_option_sync_skips_processed_and_warns_when_capped(
        self, monkeypatch, caplog
    ):
        from dataclasses import make_dataclass

        Row = make_dataclass("MarketRow", ["id", "external_id", "name"])
        fake_rows = [
            Row(1, "KXALREADY-1", "Already Processed"),
            Row(2, "KXHEISMAN-27", "Heisman Trophy Winner"),
            Row(3, "KXNBA-27", "NBA Champion"),
            Row(4, "KXNHL-27", "Stanley Cup"),
        ]

        class _MockSelectSession:
            async def execute(self, stmt, params=None):
                return _CompileOnlyResult(rows=fake_rows)

            async def commit(self):
                pass

            async def rollback(self):
                pass

        @asynccontextmanager
        async def _cm(**_kw):
            yield _MockSelectSession()

        synced_calls: list[tuple[int, str]] = []

        async def _fake_sync_event(session, market_id, title, markets, **_kw):
            synced_calls.append((market_id, title))
            return {
                "created": 1,
                "created_priced": 1,
                "created_unpriced": 0,
                "withdrawn_skipped": 0,
                "existing_unchanged": 10,
            }

        service = MagicMock()
        service.get_event = AsyncMock(
            return_value={"event": {"event_ticker": "KXHEISMAN-27", "title": "Heisman"}}
        )
        service._parse_event = MagicMock(
            return_value=KalshiEvent(
                event_ticker="KXHEISMAN-27",
                title="Heisman Trophy Winner",
                category="Sports",
                mutually_exclusive=True,
                markets=[_mk_leg("KXHEISMAN-27", "GLOP", "Gio Lopez")],
            )
        )

        monkeypatch.setattr(kt, "get_task_session", _cm)
        monkeypatch.setattr(kt, "_load_option_sync_checked_at", lambda _ids: {})
        marked: list[int] = []
        monkeypatch.setattr(kt, "_mark_option_sync_checked", lambda ids: marked.extend(ids))
        monkeypatch.setattr(kt, "_sync_added_options_for_event", _fake_sync_event)

        with caplog.at_level(logging.WARNING, logger=kt.logger.name):
            stats = await kt._sync_known_kalshi_event_options(
                service,
                already_processed_tickers={"KXALREADY-1"},
                max_events=1,
                deadline_s=30.0,
                sleep_s=0.0,
            )

        assert synced_calls == [(2, "Heisman Trophy Winner")]
        assert marked == [2]
        assert stats["eligible_events"] == 3
        assert stats["events_checked"] == 1
        assert stats["events_skipped"] == 2
        assert stats["options_created"] == 1
        assert any("2/3" in r.getMessage() for r in caplog.records), caplog.records

    def test_poll_kalshi_wiring_records_unreached_and_calls_option_sync(self):
        src = inspect.getsource(kt._poll_kalshi_markets)
        tree = ast.parse(src)
        calls = {
            node.func.id
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        }
        assert "_warn_if_existing_events_skipped" in calls
        assert "_sync_known_kalshi_event_options" in calls
        assert 'stats["unreached_existing"] = _unreached_existing' in src

    def test_mark_option_sync_checked_warns_with_count_and_no_address(
        self, monkeypatch, caplog
    ):
        import app.tasks.redis_state as redis_state

        def _boom(**_kwargs):
            raise ConnectionError("redis://:secret@10.2.3.4:6379/0 refused")

        monkeypatch.setattr(redis_state, "get_redis_client", _boom)

        with caplog.at_level(logging.WARNING, logger=kt.logger.name):
            kt._mark_option_sync_checked([101, 102, 103])

        assert len(caplog.records) == 1
        rec = caplog.records[0]
        assert rec.levelno == logging.WARNING
        msg = rec.getMessage()
        assert "3" in msg
        assert "ConnectionError" in msg
        for leaked in ("redis://", "10.2.3.4", "6379", "secret", "refused"):
            assert leaked not in msg

    @pytest.mark.asyncio
    async def test_known_option_sync_pass_completes_when_mark_fails(
        self, monkeypatch, caplog
    ):
        from dataclasses import make_dataclass
        import app.tasks.redis_state as redis_state

        Row = make_dataclass("MarketRow", ["id", "external_id", "name"])
        fake_rows = [Row(7, "KXHEISMAN-27", "Heisman Trophy Winner")]

        class _MockSession:
            async def execute(self, stmt, params=None):
                return _CompileOnlyResult(rows=fake_rows)

            async def commit(self):
                pass

            async def rollback(self):
                pass

        @asynccontextmanager
        async def _cm(**_kw):
            yield _MockSession()

        service = MagicMock()
        service.get_event = AsyncMock(
            return_value={"event": {"event_ticker": "KXHEISMAN-27", "title": "Heisman"}}
        )
        service._parse_event = MagicMock(
            return_value=KalshiEvent(
                event_ticker="KXHEISMAN-27",
                title="Heisman Trophy Winner",
                category="Sports",
                mutually_exclusive=True,
                markets=[_mk_leg("KXHEISMAN-27", "GLOP", "Gio Lopez")],
            )
        )

        async def _fake_sync(session, market_id, title, markets, **_kw):
            return {
                "created": 1,
                "created_priced": 1,
                "created_unpriced": 0,
                "withdrawn_skipped": 0,
                "existing_unchanged": 5,
            }

        monkeypatch.setattr(kt, "get_task_session", _cm)
        monkeypatch.setattr(kt, "_sync_added_options_for_event", _fake_sync)
        monkeypatch.setattr(
            redis_state,
            "get_redis_client",
            lambda **_kw: (_ for _ in ()).throw(
                ConnectionError("redis://:secret@10.2.3.4:6379/0 refused")
            ),
        )

        with caplog.at_level(logging.WARNING, logger=kt.logger.name):
            stats = await kt._sync_known_kalshi_event_options(
                service, max_events=5, deadline_s=30.0, sleep_s=0.0
            )

        assert stats["events_checked"] == 1
        assert stats["options_created"] == 1
        assert stats["events_skipped"] == 0
        warn_msgs = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warn_msgs) == 1
        assert "1 event(s)" in warn_msgs[0]
        assert "10.2.3.4" not in warn_msgs[0] and "redis://" not in warn_msgs[0]


class TestWeekendSeriesRescueCoverage:
    def test_heisman_and_nba_cup_all_tournament_series_on_rescue_and_floor(self):
        for series in ("KXHEISMAN", "KXNBACUP1STTEAM"):
            assert series in ka._SPORTS_SERIES_TICKERS
            assert series in ka._RESCUE_SERIES_TICKERS
            assert series in ka._ALWAYS_FETCH_SERIES
            assert not any(tok in series for tok in ka._HEAVY_TOKENS)

        events = [
            MagicMock(event_ticker="KXFED-27"),
            MagicMock(event_ticker="KXHEISMAN-27"),
            MagicMock(event_ticker="KXNBACUP1STTEAM-26"),
        ]
        ordered = [e.event_ticker for e in kt._floor_series_first(events)]
        assert ordered == ["KXHEISMAN-27", "KXNBACUP1STTEAM-26", "KXFED-27"]
