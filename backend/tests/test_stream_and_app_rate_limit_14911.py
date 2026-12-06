"""#14911 (Decision 669 Option A): isolated SSE stream bucket + general app ceilings.

Verifies:
  1. SSE stream connects (`GET /api/markets/stream`, `GET /api/events/{id}/stream`)
     draw their own bounded `stream:{key}` allowance (`120/minute`), leaving the
     general anonymous/authenticated budget untouched, on both the async Redis
     hot path and the in-memory `limits` fallback.
  2. General allowances enforce `180/minute` per client IP (`_ANON_MAX`) and
     `240/minute` per verified user UID (`_AUTH_MAX`).
  3. Ceilings remain strict limits (429 + Retry-After) rather than exemptions,
     and paths outside the two SSE connect patterns stay on the general bucket.
  4. A measured 106-req/min native launch/tab-flip peak (85 general requests +
     21 stream opens, plus 14 `/api/feed/price-cards` requests) finishes with
     zero 429s both signed out and signed in.
"""

from __future__ import annotations

from collections import defaultdict

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from app.utils import rate_limit as rl_mod


@pytest.fixture
def make_client(monkeypatch):
    """Build a minimal app behind RateLimitMiddleware using either Redis or memory."""

    def _make(redis: bool, principal: str = "anonymous"):
        monkeypatch.setattr(rl_mod, "_trusted_ips", lambda: set())
        monkeypatch.setattr(
            rl_mod,
            "_resolve_trusted_uid",
            lambda token: "verified-user" if token == "valid" else None,
        )
        if principal == "trusted":
            monkeypatch.setattr(rl_mod, "_trusted_ips", lambda: {"192.0.2.1"})
            monkeypatch.setattr(rl_mod, "_router_peer_ip", lambda _req: "192.0.2.1")

        calls: dict[str, int] = defaultdict(int)
        if redis:
            monkeypatch.setattr(rl_mod, "_get_async_rl_redis", lambda: object())

            async def _hit(_client, key: str, _now: int) -> int:
                calls[key] += 1
                return calls[key]

            monkeypatch.setattr(rl_mod, "_redis_fixed_window_hit", _hit)
        else:
            from limits.storage import MemoryStorage
            from limits.strategies import FixedWindowRateLimiter

            limiter = FixedWindowRateLimiter(MemoryStorage())
            monkeypatch.setattr(rl_mod, "_get_async_rl_redis", lambda: None)
            monkeypatch.setattr(rl_mod, "_get_rate_limiter", lambda: limiter)

        app = FastAPI()
        app.add_middleware(rl_mod.RateLimitMiddleware)

        async def _ok():
            return {"ok": True}

        for path in (
            "/api/markets/stream",
            "/api/markets/stream/extra",
            "/api/events/{event_id}/stream",
            "/api/events/{event_id}/stream/extra",
            "/api/feed",
            "/api/feed/price-cards",
            "/api/me/teams/search",
            "/api/events/search",
            "/api/guess/today",
            "/api/predictions/stats",
            "/api/notifications/register",
        ):
            app.add_api_route(path, _ok, methods=["GET", "POST"])

        headers = (
            {"Authorization": "Bearer valid"}
            if principal == "authenticated"
            else {}
        )
        return TestClient(app, headers=headers), calls

    return _make


def _assert_429(response):
    assert response.status_code == 429
    retry_after = int(response.headers["Retry-After"])
    assert retry_after > 0
    assert response.json()["retry_after"] == retry_after


def test_shipped_decision_669_option_a_constants():
    """Decision 669 Option A constants stay explicit and paired."""
    assert rl_mod.ANON_RATE_LIMIT == "180/minute"
    assert rl_mod._ANON_MAX == 180
    assert rl_mod.AUTH_RATE_LIMIT == "240/minute"
    assert rl_mod._AUTH_MAX == 240
    assert rl_mod.STREAM_RATE_LIMIT == "120/minute"
    assert rl_mod._STREAM_MAX == 120


@pytest.mark.parametrize("redis", [False, True])
@pytest.mark.parametrize("principal", ["anonymous", "authenticated"])
def test_stream_connects_use_dedicated_bucket_and_refuse_at_120(
    make_client, redis, principal
):
    """Opening/reopening SSE streams stops at 120/min and spares general quota."""
    client, calls = make_client(redis, principal)

    for idx in range(120):
        path = (
            f"/api/markets/stream?ids={idx + 1}"
            if idx % 2 == 0
            else f"/api/events/{idx + 1}/stream"
        )
        assert client.get(path).status_code == 200

    # 121st stream connect hits the 120/minute stream ceiling.
    _assert_429(client.get("/api/markets/stream?ids=999"))
    _assert_429(client.get("/api/events/999/stream"))

    # General budget was untouched by the 120 stream opens.
    general_ceiling = 240 if principal == "authenticated" else 180
    for _ in range(general_ceiling):
        assert client.get("/api/feed").status_code == 200
    _assert_429(client.get("/api/feed"))

    if redis:
        base_key = "user:verified-user" if principal == "authenticated" else "testclient"
        assert calls[f"stream:{base_key}"] == 122
        assert calls[base_key] == general_ceiling + 1


@pytest.mark.parametrize("redis", [False, True])
def test_non_stream_paths_do_not_inherit_stream_bucket(make_client, redis):
    """POSTs, extra subpaths, and zero event IDs stay on the general bucket."""
    client, calls = make_client(redis, "anonymous")

    for path in (
        "/api/events/0/stream",
        "/api/events/123/stream/extra",
        "/api/markets/stream/extra",
    ):
        assert client.get(path).status_code == 200
    assert client.post("/api/markets/stream").status_code == 200

    if redis:
        assert calls.get("stream:testclient", 0) == 0
        assert calls["testclient"] == 4


@pytest.mark.parametrize("redis", [False, True])
@pytest.mark.parametrize("principal", ["anonymous", "authenticated"])
def test_general_ceilings_refuse_after_180_anon_and_240_auth(
    make_client, redis, principal
):
    """General traffic permits 180/min per IP and 240/min per verified user."""
    client, calls = make_client(redis, principal)
    expected_max = 240 if principal == "authenticated" else 180

    for _ in range(expected_max):
        assert client.get("/api/feed").status_code == 200
    _assert_429(client.get("/api/feed"))

    # Exhausting general traffic leaves SSE stream connects open up to their own ceiling.
    assert client.get("/api/markets/stream?ids=1").status_code == 200
    assert client.get("/api/events/42/stream").status_code == 200

    if redis:
        base_key = "user:verified-user" if principal == "authenticated" else "testclient"
        assert calls[base_key] == expected_max + 1
        assert calls[f"stream:{base_key}"] == 2


@pytest.mark.parametrize("redis", [False, True])
@pytest.mark.parametrize("principal", ["anonymous", "authenticated"])
def test_measured_106_req_min_app_peak_completes_with_zero_refusals(
    make_client, redis, principal
):
    """Guard: 85 general + 21 stream requests (+ 14 price-cards) finish with zero 429s."""
    client, calls = make_client(redis, principal)

    general_routes = (
        ("GET", "/api/feed"),
        ("GET", "/api/me/teams/search?q=lakers"),
        ("GET", "/api/events/search?q=nba"),
        ("GET", "/api/guess/today"),
        ("GET", "/api/predictions/stats"),
        ("POST", "/api/notifications/register"),
    )
    statuses: list[int] = []
    for idx in range(85):
        method, path = general_routes[idx % len(general_routes)]
        resp = client.get(path) if method == "GET" else client.post(path)
        statuses.append(resp.status_code)

    for idx in range(21):
        path = (
            f"/api/markets/stream?ids={idx + 1}"
            if idx % 2 == 0
            else f"/api/events/{idx + 1}/stream"
        )
        statuses.append(client.get(path).status_code)

    for _ in range(14):
        statuses.append(client.get("/api/feed/price-cards").status_code)

    assert len(statuses) == 120
    assert 429 not in statuses
    assert set(statuses) == {200}

    if redis:
        base_key = "user:verified-user" if principal == "authenticated" else "testclient"
        assert calls[base_key] == 85
        assert calls[f"stream:{base_key}"] == 21
        assert calls[f"fresh-feed-price:{base_key}"] == 14
