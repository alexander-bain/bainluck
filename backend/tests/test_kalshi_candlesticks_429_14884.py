"""Regression tests for #14884: Kalshi candlesticks 429 retry, pacing, batching, and fail-loud."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.services import kalshi_api as kalshi_api_mod
from app.tasks import kalshi_cliff as drain
from tests.test_kalshi_cliff_drain import _Row, _install_fakes


class _FakeHttpResponse:
    def __init__(
        self,
        status_code: int,
        payload: dict | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}
        self._request = httpx.Request(
            "GET", "https://api.elections.kalshi.com/trade-api/v2/markets/candlesticks"
        )

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise httpx.HTTPStatusError(
                f"HTTP {self.status_code}",
                request=self._request,
                response=httpx.Response(
                    self.status_code, headers=self.headers, request=self._request
                ),
            )

    def json(self) -> dict:
        return self._payload


@pytest.mark.asyncio
async def test_get_market_candlesticks_honors_retry_after_then_succeeds(monkeypatch):
    sleeps: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(kalshi_api_mod._asyncio, "sleep", _fake_sleep)
    service = kalshi_api_mod.KalshiAPIService(api_key="test")
    calls = 0

    async def _fake_get(url, params=None):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _FakeHttpResponse(429, headers={"Retry-After": "2.5"})
        return _FakeHttpResponse(
            200,
            payload={
                "markets": [
                    {
                        "market_ticker": "KX-1",
                        "candlesticks": [
                            {
                                "end_period_ts": 1_750_000_000,
                                "price": {"close_dollars": "0.6100"},
                            }
                        ],
                    }
                ]
            },
        )

    service.client.get = _fake_get
    try:
        out = await service.get_market_candlesticks("KX-1")
    finally:
        await service.close()

    assert calls == 2
    assert sleeps == [2.5]
    assert out == [{"t": 1_750_000_000, "yes_price": pytest.approx(0.61)}]


@pytest.mark.asyncio
async def test_candlesticks_429_without_retry_after_uses_exponential_backoff(monkeypatch):
    sleeps: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(kalshi_api_mod._asyncio, "sleep", _fake_sleep)
    service = kalshi_api_mod.KalshiAPIService(api_key="test")
    calls = 0

    async def _fake_get(url, params=None):
        nonlocal calls
        calls += 1
        if calls <= 2:
            return _FakeHttpResponse(429)
        return _FakeHttpResponse(
            200,
            payload={
                "markets": [
                    {
                        "market_ticker": "KX-A",
                        "candlesticks": [
                            {
                                "end_period_ts": 1_750_000_100,
                                "price": {"close_dollars": "0.4200"},
                            }
                        ],
                    }
                ]
            },
        )

    service.client.get = _fake_get
    try:
        out = await service.get_market_candlesticks_batch(["KX-A"])
    finally:
        await service.close()

    assert calls == 3
    assert sleeps == [1.0, 2.0]
    assert out == {"KX-A": [{"t": 1_750_000_100, "yes_price": pytest.approx(0.42)}]}


@pytest.mark.asyncio
async def test_candlesticks_429_exhaustion_and_deadline_raise_instead_of_empty(
    monkeypatch,
):
    sleeps: list[float] = []

    async def _fake_sleep(delay: float) -> None:
        sleeps.append(delay)

    monkeypatch.setattr(kalshi_api_mod._asyncio, "sleep", _fake_sleep)
    service = kalshi_api_mod.KalshiAPIService(api_key="test")

    async def _always_429(url, params=None):
        return _FakeHttpResponse(429, headers={"Retry-After": "1"})

    service.client.get = _always_429
    try:
        with pytest.raises(httpx.HTTPStatusError) as exc_info:
            await service.get_market_candlesticks("KX-FAIL", max_retries=2)
        assert exc_info.value.response.status_code == 429
        assert sleeps == [1.0, 1.0]

        sleeps.clear()
        with pytest.raises(httpx.HTTPStatusError):
            await service.get_market_candlesticks_batch(["KX-FAIL"], max_retries=1)
        assert sleeps == [1.0]

        sleeps.clear()
        monkeypatch.setattr(kalshi_api_mod._time, "monotonic", lambda: 100.0)
        with pytest.raises(httpx.HTTPStatusError):
            await service.get_markets_candlesticks_raw(
                ["KX-FAIL"], max_retries=3, deadline=100.5
            )
        assert sleeps == []
    finally:
        await service.close()


@pytest.mark.asyncio
async def test_cliff_drain_freezes_watermark_and_does_not_mark_empty_on_429(
    monkeypatch,
):
    now = datetime.now(timezone.utc)
    req = httpx.Request(
        "GET", "https://api.elections.kalshi.com/trade-api/v2/markets/candlesticks"
    )
    err_429 = httpx.HTTPStatusError(
        "429", request=req, response=httpx.Response(429, request=req)
    )

    at_risk = [
        _Row(501, "KX-OK-1", now - timedelta(days=5)),
        _Row(502, "KX-429-2", now - timedelta(days=4)),
        _Row(503, "KX-NEVER-SKIP-3", now - timedelta(days=3)),
    ]
    fakes = _install_fakes(
        monkeypatch,
        rows=[],
        at_risk_rows=at_risk,
        candles_by_ticker={"KX-OK-1": [{"t": 1_750_000_000, "yes_price": 0.45}]},
        markets={},
    )
    original_get = fakes["service"].get_market_candlesticks

    async def _raise_on_second(ticker, **kwargs):
        if ticker == "KX-429-2":
            raise err_429
        return await original_get(ticker, **kwargs)

    fakes["service"].get_market_candlesticks = _raise_on_second

    res = await drain.run_cliff_drain(limit=10, at_risk_limit=10)

    assert res["run"]["at_risk_with_history"] == 1
    assert res["run"]["fetch_errors"] >= 1
    assert res["run"]["empty_present"] == 0
    assert res["run"]["empty_unprobed"] == 0
    assert fakes["state"]["at_risk_cursor_id"] == 501


@pytest.mark.asyncio
async def test_cliff_drain_batches_live_candlesticks_and_honors_pacing(monkeypatch):
    assert drain.LIVE_PACING_S >= 0.25

    now = datetime.now(timezone.utc)
    # 5 live-tier rows resolved within 5 hours of each other fit in <= 2 batches
    # (vs 5 singular calls).
    rows = [
        _Row(600 + i, f"KX-BATCH-{i}", now - timedelta(days=10) + timedelta(hours=i))
        for i in range(5)
    ]
    fakes = _install_fakes(
        monkeypatch,
        rows=rows,
        at_risk_rows=[],
        candles_by_ticker={},
        markets={},
    )
    batch_calls: list[list[str]] = []

    async def _batch(tickers, period_interval=60, start_ts=None, end_ts=None):
        batch_calls.append(list(tickers))
        return {
            t: [{"t": int((now - timedelta(days=11)).timestamp()), "yes_price": 0.55}]
            for t in tickers
        }

    fakes["service"].get_market_candlesticks_batch = _batch
    res = await drain.run_cliff_drain(limit=10, at_risk_limit=0)

    assert res["run"]["live_tier_with_history"] == 5
    assert res["run"]["fetch_errors"] == 0
    assert len(batch_calls) < 5
    assert [t for grp in batch_calls for t in grp] == [f"KX-BATCH-{i}" for i in range(5)]
    assert fakes["state"]["cursor_id"] == 604
