"""Call 393 (#15843): dedicated 6h game-markets refresh arm in `futures_price_refresh`.

Pins Rules 1-6:
- Collects today..+2 Daily sets (schedule + DB editions) and active Rodeo cards.
- Runs as its own priority arm (`_ARM_GAME_MARKET`) on its own clock/bound (200)
  without sharing counters with other arms (hot list 34).
- Orders stalest-first and logs/reports loudly when capped.
- Isolates single-market exceptions on both Kalshi and Polymarket (hot list 42).
- Reports game markets no longer served by the venue by ID in the summary.
- Reports `game_market_stale_over_12h` unconditionally in the task summary.
"""

from __future__ import annotations

from datetime import date, timedelta
import json
import logging

import pytest

from app.tasks import futures_price_refresh as fpr
from app.utils.feed_served_markets import SERVED_FRESH, ServedSignal
from tests.test_futures_price_refresh import _RunHarness, _brazil_class_row


def _poly_game_row(mid: int, *, external_id: str | None = None, poly_eid: str | None = None):
    return (
        mid,
        "polymarket",
        external_id or f"0xgm{mid}",
        None,
        poly_eid if poly_eid is not None else str(90000 + mid),
        None,
    )


def _kalshi_game_row(mid: int, *, ticker: str | None = None):
    return (
        mid,
        "kalshi",
        ticker or f"KXGMTEST-{mid}",
        None,
        None,
        None,
    )


class _GameMarketHarness(_RunHarness):
    """Drive `_refresh_stale_futures_prices` with synthetic Daily/Rodeo & venue mocks."""

    def __init__(
        self,
        *,
        game_rows=(),
        schedule_days=None,
        edition_rows=(),
        rodeo_rows=(),
        served_ids=(),
        class_rows=(),
        stale_over_12h=0,
        today_pt=date(2025, 1, 15),
        attempt_skips_fn=None,
    ):
        signal = ServedSignal(
            state=SERVED_FRESH if served_ids else "empty",
            ids=list(served_ids),
            shapes=1 if served_ids else 0,
        )
        super().__init__(signal=signal, class_rows=list(class_rows))
        self.game_rows = list(game_rows)
        self.schedule_days = schedule_days or {}
        self.edition_rows = list(edition_rows)
        self.rodeo_rows = list(rodeo_rows)
        self.stale_over_12h = stale_over_12h
        self.today_pt = today_pt
        self.attempt_skips_fn = attempt_skips_fn
        self.game_scan_params: list[dict] = []
        self.marks: dict[tuple[int, ...], int] = {}
        self.kalshi_prices_by_ticker: dict[str, object] = {}
        self.kalshi_errors_by_ticker: dict[str, Exception] = {}
        self.poly_batches_seen: list[list[str]] = []
        self.poly_raw_by_eid: dict[str, object] = {}
        self.poly_batch_raises: dict[tuple[str, ...], Exception] = {}
        self.threshold_rows: list[tuple] = []

    def _attempt_skips(self, ids):
        if self.attempt_skips_fn is not None:
            return self.attempt_skips_fn(ids)
        return super()._attempt_skips(ids)

    def _mark(self, ids, ttl_seconds):
        self.marks[tuple(ids)] = ttl_seconds

    class _Session(_RunHarness._Session):
        async def execute(self, statement, params=None):
            sql = str(statement)
            if "FROM guess_daily_editions" in sql:
                return _RunHarness._Result(self.outer.edition_rows)
            if "FROM guess_rodeo_cards" in sql:
                return _RunHarness._Result(self.outer.rodeo_rows)
            if statement is fpr._GAME_MARKET_CANDIDATE_SQL:
                self.outer.game_scan_params.append(dict(params or {}))
                wanted = set((params or {}).get("market_ids") or ())
                return _RunHarness._Result(
                    [row for row in self.outer.game_rows if row[0] in wanted]
                )
            if statement is fpr._GAME_MARKET_STALE_CENSUS_SQL:
                return _RunHarness._Result(scalar=self.outer.stale_over_12h)
            if statement is fpr._SERVED_CANDIDATE_SQL:
                wanted = set((params or {}).get("market_ids") or ())
                return _RunHarness._Result(
                    [row for row in self.outer.game_rows if row[0] in wanted]
                )
            if statement is fpr._THRESHOLD_LABEL_CANDIDATE_SQL:
                return _RunHarness._Result(self.outer.threshold_rows)
            if "SELECT id, external_id FROM futures_outcomes" in sql:
                return _RunHarness._Result(
                    [
                        (11, "0xabc"),
                        (12, "KXGOOD-2-YES"),
                        (13, "KXOK-3-YES"),
                        (14, "KXOK-9102-YES"),
                        (15, "KXRETRY-9101-YES"),
                    ]
                )
            return await super().execute(statement, params)

    async def run(self, monkeypatch, *, use_real_poly_fetcher=False, **refresh_kwargs):
        import os

        from app.utils import guess_daily

        monkeypatch.setattr(
            guess_daily,
            "load_daily_schedule",
            lambda path=None: {"days": self.schedule_days},
        )

        # Pin PT "today" by wrapping _collect_game_market_ids default today_pt.
        real_collect = fpr._collect_game_market_ids

        async def _collect_for_today(session, *, today_pt=None, stats=None):
            return await real_collect(
                session, today_pt=today_pt or self.today_pt, stats=stats
            )

        monkeypatch.setattr(fpr, "_collect_game_market_ids", _collect_for_today)

        # Configure Kalshi fake when needed.
        if self.kalshi_prices_by_ticker or self.kalshi_errors_by_ticker:
            monkeypatch.setenv("KALSHI_API_KEY", os.environ.get("KALSHI_API_KEY") or "test-key")
            import app.services.kalshi_api as kapi

            class _FakeKalshiService:
                pass

            monkeypatch.setattr(kapi, "KalshiAPIService", _FakeKalshiService)

            async def _fake_fetch_kalshi(service, external_id, *, windows=None, labels=None):
                if external_id in self.kalshi_errors_by_ticker:
                    raise self.kalshi_errors_by_ticker[external_id]
                return self.kalshi_prices_by_ticker.get(external_id)

            monkeypatch.setattr(fpr, "_fetch_kalshi_prices", _fake_fetch_kalshi)
            monkeypatch.setattr(
                fpr,
                "_scan_kalshi_frozen_certain",
                lambda session, mids: _async_return({}),
            )

        stats = await super().run(monkeypatch, **refresh_kwargs)
        return stats


async def _async_return(value):
    return value


class TestCall393ContractAndCollection:
    def test_clock_fits_under_6h_rule_1_and_bound_is_200(self):
        assert fpr.GAME_MARKET_REFRESH_MINUTES <= 360
        assert fpr.GAME_MARKET_LIMIT == 200
        assert fpr.GAME_MARKET_STALE_REPORT_HOURS == 12

    def test_shown_futures_refresh_keeps_game_market_on_hourly_pass_only(self):
        import inspect
        from app.tasks import refresh_shown_futures_prices

        src = inspect.getsource(refresh_shown_futures_prices)
        assert "game_market_limit=0" in src

    @pytest.mark.asyncio
    async def test_collects_daily_today_plus_2_and_active_rodeo_only(self, monkeypatch):
        from app.utils import guess_daily

        anchor = date(2025, 1, 15)
        d_prev = (anchor - timedelta(days=1)).isoformat()
        d_0 = anchor.isoformat()
        d_1 = (anchor + timedelta(days=1)).isoformat()
        d_2 = (anchor + timedelta(days=2)).isoformat()
        d_3 = (anchor + timedelta(days=3)).isoformat()

        schedule_days = {
            d_prev: {  # yesterday: excluded
                "step_cards": {"easy": [{"id": "e1", "source": {"market_id": 1001}}]},
            },
            d_0: {  # today: included
                "step_cards": {
                    "easy": [
                        {"id": "e1", "source": {"market_id": 2001}},
                        {
                            "id": "e2",
                            "options": [{"market_id": 2002}, {"market_id": 2003}],
                        },
                    ]
                },
                "spares": {"medium": [{"id": "sm1", "source": {"market_id": 2004}}]},
            },
            d_1: {  # tomorrow: included
                "step_cards": {"hard": [{"id": "h1", "source": {"market_id": 2005}}]},
            },
            d_2: {  # +2 days: included
                "step_cards": {"easy": [{"id": "e1", "source": {"market_id": 2006}}]},
            },
            d_3: {  # +3 days: excluded
                "step_cards": {"easy": [{"id": "e1", "source": {"market_id": 3001}}]},
            },
        }
        monkeypatch.setattr(
            guess_daily,
            "load_daily_schedule",
            lambda path=None: {"days": schedule_days},
        )

        # DB editions (today frozen + tomorrow draft, with _writer_meta and bool ignored)
        edition_rows = [
            (
                json.dumps({"cards": [{"id": "e1", "market_id": 2007}]}),
                json.dumps([{"_writer_meta": True, "market_id": 9999}, {"card_id": "e1", "market_id": 2008}]),
            ),
            (
                json.dumps(
                    {
                        "status": "draft",
                        "draft_day_entry": {
                            "step_cards": {"easy": [{"id": "e1", "source": {"market_id": 2009}}]}
                        },
                    }
                ),
                json.dumps([]),
            ),
        ]
        # Active rodeo rows (plus bool True edge case & nested formula market_id)
        rodeo_rows = [
            (4001, {}),
            (True, {"market_id": 4002}),
        ]

        class _Session:
            async def execute(self, statement, params=None):
                sql = str(statement)
                if "FROM guess_daily_editions" in sql:
                    assert params["start_day"] == anchor
                    assert params["end_day"] == anchor + timedelta(days=2)
                    return _RunHarness._Result(edition_rows)
                if "FROM guess_rodeo_cards" in sql:
                    return _RunHarness._Result(rodeo_rows)
                raise AssertionError(f"unexpected SQL: {sql}")

        ids, daily_cnt, rodeo_cnt = await fpr._collect_game_market_ids(
            _Session(), today_pt=anchor
        )
        assert daily_cnt == 9
        assert rodeo_cnt == 2
        assert ids == [2001, 2002, 2003, 2004, 2005, 2006, 2007, 2008, 2009, 4001, 4002]


class TestCall393ArmBehaviour:
    @pytest.mark.asyncio
    async def test_tomorrow_tierless_market_refreshed_and_non_game_left_alone(self, monkeypatch):
        tomorrow = (date(2025, 1, 15) + timedelta(days=1)).isoformat()
        schedule_days = {
            tomorrow: {
                "step_cards": {"easy": [{"id": "e1", "source": {"market_id": 5001}}]}
            }
        }
        harness = _GameMarketHarness(
            game_rows=[_poly_game_row(5001)],
            schedule_days=schedule_days,
            stale_over_12h=0,
        )
        stats = await harness.run(monkeypatch, kalshi_budget=0, polymarket_budget=0, threshold_label_per_run=0)

        assert stats["game_market_known"] == 1
        assert stats["game_market_daily_known"] == 1
        assert stats["game_market_rodeo_known"] == 0
        assert stats["game_market_candidates"] == 1
        assert stats["game_market_attempted"] == 1
        assert stats["game_market_priced"] == 1
        assert stats["game_market_stale_over_12h"] == 0
        assert stats["terminal"] == "complete"
        assert harness.marks.get((5001,)) == fpr.GAME_MARKET_REFRESH_MINUTES * 60

        # Market not in any game is never queried by this arm.
        empty_harness = _GameMarketHarness(
            game_rows=[_poly_game_row(5999)],
            schedule_days={},
            rodeo_rows=[],
        )
        empty_stats = await empty_harness.run(
            monkeypatch, kalshi_budget=0, polymarket_budget=0, threshold_label_per_run=0
        )
        assert empty_harness.game_scan_params == []
        assert empty_stats["game_market_known"] == 0
        assert empty_stats["game_market_candidates"] == 0
        assert empty_stats["game_market_attempted"] == 0

    @pytest.mark.asyncio
    async def test_bound_takes_stalest_first_and_logs_loudly(self, monkeypatch, caplog):
        # Rows come back from _GAME_MARKET_CANDIDATE_SQL in stalest-first order:
        # 6005 (stalest), 6004, 6003, 6002, 6001 (freshest stale).
        rows = [_poly_game_row(mid) for mid in (6005, 6004, 6003, 6002, 6001)]
        harness = _GameMarketHarness(
            game_rows=rows,
            rodeo_rows=[(mid, {}) for mid in (6001, 6002, 6003, 6004, 6005)],
        )
        with caplog.at_level(logging.WARNING, logger="app.tasks.futures_price_refresh"):
            stats = await harness.run(
                monkeypatch,
                kalshi_budget=0,
                polymarket_budget=0,
                threshold_label_per_run=0,
                game_market_limit=3,
            )

        assert stats["game_market_pool"] == 5
        assert stats["game_market_pool_capped"] is True
        assert stats["game_market_overflow"] == 2
        assert stats["game_market_candidates"] == 3
        assert stats["game_market_priced"] == 3
        assert harness.marks.get((6005, 6004, 6003)) == fpr.GAME_MARKET_REFRESH_MINUTES * 60
        assert any("exceeded bound 3" in rec.message for rec in caplog.records)

    @pytest.mark.asyncio
    async def test_shares_no_counter_with_class_or_threshold_label(self, monkeypatch):
        # Served takes 7001; game_market takes 7002 even with tiny class & label budgets.
        rows = [_poly_game_row(7001), _poly_game_row(7002)]
        harness = _GameMarketHarness(
            game_rows=rows,
            served_ids=[7001],
            rodeo_rows=[(7001, {}), (7002, {})],
        )
        harness.threshold_rows = [(7099, "kalshi", "KXTHR-1", 10, None, None)]
        stats = await harness.run(
            monkeypatch,
            kalshi_budget=0,
            polymarket_budget=0,
            threshold_label_per_run=1,
        )

        assert stats["served_candidates"] == 1
        assert stats["game_market_candidates"] == 1
        assert stats["game_market_priced"] == 1
        assert stats["threshold_label_candidates"] == 1
        assert stats["markets_attempted"] == 2  # 7001 (served) + 7002 (game) + 0 kalshi key

    @pytest.mark.asyncio
    async def test_one_bad_kalshi_market_raising_does_not_stop_sibling(self, monkeypatch):
        rows = [_kalshi_game_row(8001, ticker="KXBAD-1"), _kalshi_game_row(8002, ticker="KXGOOD-2")]
        harness = _GameMarketHarness(
            game_rows=rows,
            rodeo_rows=[(8001, {}), (8002, {})],
        )
        harness.kalshi_errors_by_ticker["KXBAD-1"] = RuntimeError("venue 500")
        harness.kalshi_prices_by_ticker["KXGOOD-2"] = [
            {
                "external_id": "KXGOOD-2-YES",
                "probability": 0.44,
                "yes_bid": 0.43,
                "yes_ask": 0.45,
                "last_price": 0.44,
                "volume": 100.0,
            }
        ]
        stats = await harness.run(monkeypatch, kalshi_budget=0, polymarket_budget=0, threshold_label_per_run=0)

        assert stats["game_market_attempted"] == 2
        assert stats["game_market_errors"] == 1
        assert stats["game_market_priced"] == 1
        assert stats["snapshots_written"] >= 1
        assert stats["terminal"] == "partial"

    @pytest.mark.asyncio
    async def test_one_bad_polymarket_event_raising_does_not_stop_sibling_in_same_chunk(
        self, monkeypatch
    ):
        rows = [
            _poly_game_row(8101, poly_eid="eid_bad"),
            _poly_game_row(8102, poly_eid="eid_good"),
        ]

        # Simulate batch-level raise when chunk contains eid_bad, then succeed on single [eid_good].
        async def _flaky_poly(service, event_ids, stats=None, refuted_out=None, book_refused_out=None):
            if "eid_bad" in event_ids:
                raise RuntimeError("bad poly event payload")
            return (
                {
                    "eid_good": [
                        {
                            "external_id": "0xabc",
                            "probability": 0.55,
                            "yes_bid": 0.54,
                            "yes_ask": 0.56,
                            "last_price": 0.55,
                        }
                    ]
                },
                {"eid_good": []},
            )

        # Run with real fallback path by patching _fetch_polymarket_prices inside harness subclass:
        class _PolyFailHarness(_GameMarketHarness):
            async def run(self, mp, **kw):
                import contextlib
                from app.services import polymarket_api

                session = self._Session(self)

                @contextlib.asynccontextmanager
                async def _fake_session(**_b):
                    yield session

                mp.setattr("app.tasks.base.get_task_session", _fake_session)
                mp.setattr("app.utils.tournament_register.registered_market_ids", lambda: set())
                mp.setattr("app.utils.feed_served_markets.served_signal", lambda: self.signal)
                mp.setattr("app.utils.category_served_markets.category_served_market_ids", self._category_served)
                mp.setattr(fpr, "_load_attempt_skips", lambda ids: set())
                mp.setattr(fpr, "_mark_attempted", self._mark)
                from app.utils import guess_daily
                mp.setattr(guess_daily, "load_daily_schedule", lambda path=None: {"days": {}})

                class _Svc:
                    async def close(self):
                        return None

                mp.setattr(polymarket_api, "PolymarketAPIService", lambda: _Svc())
                mp.setattr(fpr, "_fetch_polymarket_prices", _flaky_poly)
                return await fpr._refresh_stale_futures_prices(**kw)

        h2 = _PolyFailHarness(
            game_rows=rows,
            rodeo_rows=[(8101, {}), (8102, {})],
        )
        stats = await h2.run(
            monkeypatch, kalshi_budget=0, polymarket_budget=0, threshold_label_per_run=0
        )
        assert stats["game_market_attempted"] == 2
        assert stats["game_market_errors"] == 1
        assert stats["game_market_priced"] == 1
        assert stats["game_market_not_served"] == 0  # errored sibling is error, not silent not_found
        assert stats["terminal"] == "partial"

    @pytest.mark.asyncio
    async def test_venue_not_serving_game_market_is_reported_by_id_in_summary(
        self, monkeypatch, caplog
    ):
        rows = [
            _kalshi_game_row(9001, ticker="KXGONE-1"),
            _kalshi_game_row(9002, ticker="KXSETTLED-2"),
            _kalshi_game_row(9003, ticker="KXOK-3"),
        ]
        harness = _GameMarketHarness(
            game_rows=rows,
            rodeo_rows=[(9001, {}), (9002, {}), (9003, {})],
        )
        harness.kalshi_prices_by_ticker["KXGONE-1"] = None
        harness.kalshi_prices_by_ticker["KXSETTLED-2"] = fpr.VENUE_SETTLED
        harness.kalshi_prices_by_ticker["KXOK-3"] = [
            {
                "external_id": "KXOK-3-YES",
                "probability": 0.61,
                "yes_bid": 0.60,
                "yes_ask": 0.62,
                "last_price": 0.61,
                "volume": 50.0,
            }
        ]
        with caplog.at_level(logging.WARNING, logger="app.tasks.futures_price_refresh"):
            stats = await harness.run(
                monkeypatch, kalshi_budget=0, polymarket_budget=0, threshold_label_per_run=0
            )

        assert stats["game_market_not_served_ids"] == [9001, 9002]
        assert stats["game_market_not_served"] == 2
        assert stats["game_market_priced"] == 1
        assert any("9001" in rec.message for rec in caplog.records)
        assert any("9002" in rec.message for rec in caplog.records)

    @pytest.mark.asyncio
    async def test_zero_game_market_priced_with_candidates_is_partial_even_when_other_arm_writes(
        self, monkeypatch
    ):
        from app.utils.task_verdict import PARTIAL, verdict_for

        game_row = _kalshi_game_row(9051, ticker="KXGMMISS-9051")
        harness = _GameMarketHarness(
            game_rows=[game_row],
            rodeo_rows=[(9051, {})],
            class_rows=_brazil_class_row(),
        )
        # Game market has no served price (`None`), zero errors, while class arm writes.
        harness.kalshi_prices_by_ticker["KXGMMISS-9051"] = None

        stats = await harness.run(
            monkeypatch, kalshi_budget=0, polymarket_budget=5, threshold_label_per_run=0
        )
        assert stats["snapshots_written"] >= 1
        assert stats["errors"] == []
        assert stats["game_market_candidates"] == 1
        assert stats["game_market_priced"] == 0
        assert stats["terminal"] == "partial"
        verdict = verdict_for("futures_price_refresh", stats)
        assert verdict.verdict == PARTIAL
        assert not verdict.is_green

    @pytest.mark.asyncio
    async def test_failed_game_market_uses_short_retry_marker_and_is_priced_within_six_hours(
        self, monkeypatch
    ):
        assert 1 <= fpr.GAME_MARKET_RETRY_MINUTES <= 60
        assert fpr.GAME_MARKET_RETRY_MINUTES < fpr.GAME_MARKET_REFRESH_MINUTES

        failing = _kalshi_game_row(9101, ticker="KXRETRY-9101")
        healthy = _kalshi_game_row(9102, ticker="KXOK-9102")
        clock_s = [4 * 3600]  # Start at 4h after previous price (due > 3h)
        marker_expires_at: dict[int, int] = {}

        def _fake_load_skips(ids):
            return {mid for mid in ids if marker_expires_at.get(mid, -1) > clock_s[0]}

        def _fake_mark(ids, ttl_seconds):
            for mid in ids:
                marker_expires_at[mid] = clock_s[0] + ttl_seconds

        # Run 1 (t = 4h): failing market raises, healthy market prices.
        h1 = _GameMarketHarness(
            game_rows=[failing, healthy],
            rodeo_rows=[(9101, {}), (9102, {})],
            attempt_skips_fn=_fake_load_skips,
        )
        h1._mark = _fake_mark
        h1.kalshi_errors_by_ticker["KXRETRY-9101"] = RuntimeError("transient 503")
        h1.kalshi_prices_by_ticker["KXOK-9102"] = [
            {
                "external_id": "KXOK-9102-YES",
                "probability": 0.55,
                "yes_bid": 0.54,
                "yes_ask": 0.56,
                "last_price": 0.55,
                "volume": 20.0,
            }
        ]
        stats1 = await h1.run(
            monkeypatch, kalshi_budget=0, polymarket_budget=0, threshold_label_per_run=0
        )
        assert stats1["game_market_attempted"] == 2
        assert stats1["game_market_priced"] == 1
        assert marker_expires_at[9101] == 4 * 3600 + fpr.GAME_MARKET_RETRY_MINUTES * 60
        assert marker_expires_at[9102] == 4 * 3600 + fpr.GAME_MARKET_REFRESH_MINUTES * 60

        # Run 2 (t = 5h, still inside 6h ceiling): failing market's short marker
        # has expired so it is re-attempted and priced; healthy 3h marker stays skipped.
        clock_s[0] = 5 * 3600
        h2 = _GameMarketHarness(
            game_rows=[failing, healthy],
            rodeo_rows=[(9101, {}), (9102, {})],
            attempt_skips_fn=_fake_load_skips,
        )
        h2._mark = _fake_mark
        h2.kalshi_prices_by_ticker["KXRETRY-9101"] = [
            {
                "external_id": "KXRETRY-9101-YES",
                "probability": 0.48,
                "yes_bid": 0.47,
                "yes_ask": 0.49,
                "last_price": 0.48,
                "volume": 20.0,
            }
        ]
        stats2 = await h2.run(
            monkeypatch, kalshi_budget=0, polymarket_budget=0, threshold_label_per_run=0
        )
        assert clock_s[0] < 6 * 3600
        assert h2.game_scan_params[0]["stale_minutes"] == fpr.GAME_MARKET_REFRESH_MINUTES
        assert stats2["game_market_candidates"] == 1
        assert stats2["game_market_attempted"] == 1
        assert stats2["game_market_priced"] == 1
        assert marker_expires_at[9101] == 5 * 3600 + fpr.GAME_MARKET_REFRESH_MINUTES * 60
        assert stats2["terminal"] == "complete"

    def test_sql_restricts_pool_to_kalshi_polymarket_and_non_winner_outcomes(self):
        cand_sql = str(fpr._GAME_MARKET_CANDIDATE_SQL)
        census_sql = str(fpr._GAME_MARKET_STALE_CENSUS_SQL)
        assert "fm.source IN ('kalshi', 'polymarket')" in cand_sql
        assert "fm.source IN ('kalshi', 'polymarket')" in census_sql
        assert "fo_nw.is_winner IS NOT TRUE" in cand_sql
        assert "futures_odds_snapshots" not in census_sql
        assert "MAX(COALESCE(fo_p.last_updated" in census_sql
