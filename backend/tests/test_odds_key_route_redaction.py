"""Regression tests: Odds API query keys never leak and debug routes require admin auth."""

from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.routes import events, futures, health
from app.services.odds_api import OddsAPIService

PLANTED_KEY = "PLANTED_ODDS_SECRET_KEY_TEST_ONLY"
ADMIN_TOKEN = "test-admin-token-0123456789abcdef"


def _make_401_error(url: str) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", url)
    response = httpx.Response(401, request=request)
    try:
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        return exc
    raise AssertionError("expected HTTPStatusError")


def _mock_odds_service_with_401() -> OddsAPIService:
    svc = OddsAPIService(api_key=PLANTED_KEY)
    err_url = f"https://api.the-odds-api.com/v4/sports/?apiKey={PLANTED_KEY}"
    resp = httpx.Response(401, request=httpx.Request("GET", err_url))
    svc.client = MagicMock()
    svc.client.get = AsyncMock(return_value=resp)
    svc.client.aclose = AsyncMock()
    return svc


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "call",
    [
        lambda s: s.get_sports(),
        lambda s: s.get_odds("basketball_nba"),
        lambda s: s.get_events("basketball_nba"),
        lambda s: s.get_scores("basketball_nba"),
        lambda s: s.get_event_odds("basketball_nba", "evt1"),
        lambda s: s.get_futures_odds("basketball_nba_championship"),
    ],
)
async def test_odds_api_service_redacts_api_key_from_http_status_error(call):
    svc = _mock_odds_service_with_401()
    with pytest.raises(httpx.HTTPStatusError) as exc_info:
        await call(svc)
    assert PLANTED_KEY not in str(exc_info.value)
    assert "apiKey=***" in str(exc_info.value)


def _build_app() -> FastAPI:
    app = FastAPI()
    app.include_router(health.router)
    app.include_router(events.router, prefix="/api/events")
    app.include_router(futures.router, prefix="/api/futures")
    return app


@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("GET", "/health/api-test"),
        ("GET", "/api/events/discover"),
        ("POST", "/api/events/discover"),
        ("GET", "/api/events/debug/api-bookmakers/basketball_nba"),
        ("GET", "/api/events/live-odds/basketball_nba"),
        ("GET", "/api/futures/available"),
        ("GET", "/api/futures/live/basketball_nba"),
    ],
)
def test_odds_debug_routes_reject_unauthenticated_callers(monkeypatch, method, path):
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_TOKEN)
    client = TestClient(_build_app())
    with patch("app.services.odds_api.OddsAPIService") as mock_cls:
        resp = client.request(method, path)
    assert resp.status_code == 403
    mock_cls.assert_not_called()


@pytest.mark.parametrize(
    ("path", "svc_cls_target"),
    [
        ("/health/api-test", "app.routes.health.OddsAPIService"),
        ("/api/events/debug/api-bookmakers/basketball_nba", "app.routes.events.OddsAPIService"),
        ("/api/futures/available", "app.routes.futures.OddsAPIService"),
        ("/api/futures/live/basketball_nba", "app.routes.futures.OddsAPIService"),
    ],
)
def test_authorized_error_responses_never_echo_planted_key(monkeypatch, path, svc_cls_target):
    monkeypatch.setenv("ADMIN_TOKEN", ADMIN_TOKEN)
    leaking_err = _make_401_error(
        f"https://api.the-odds-api.com/v4/sports/?apiKey={PLANTED_KEY}"
    )
    assert PLANTED_KEY in str(leaking_err)

    svc = MagicMock()
    svc.get_odds = AsyncMock(side_effect=leaking_err)
    svc.get_sports_with_outrights = AsyncMock(side_effect=leaking_err)
    svc.get_futures_odds = AsyncMock(side_effect=leaking_err)
    svc.close = AsyncMock()

    client = TestClient(_build_app())
    with patch(svc_cls_target, return_value=svc):
        resp = client.get(path, headers={"Authorization": f"Bearer {ADMIN_TOKEN}"})

    assert PLANTED_KEY not in resp.text
    assert "HTTPStatusError" in resp.text


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["../other", "nba?x=1", "nba/extra", "", "nba#frag"])
async def test_odds_api_service_rejects_unsafe_path_segments(bad):
    svc = _mock_odds_service_with_401()
    with pytest.raises(ValueError, match="Invalid sport_key"):
        await svc.get_odds(bad)
    svc.client.get.assert_not_called()
