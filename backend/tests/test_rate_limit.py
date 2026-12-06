"""
Tests for the API rate limiting middleware.

Verifies:
  - Anonymous requests are rate-limited at 60/minute per IP
  - Authenticated requests get 120/minute per user
  - Admin endpoints are CEILED at 300/minute per admin token, never exempt
  - 429 responses include Retry-After header and JSON body
  - Different IPs / users have independent buckets
"""

import base64
import json
import time

import pytest

from app.utils.rate_limit import (
    RateLimitMiddleware,
    _extract_uid_from_token,
    _get_client_ip,
    _is_exempt,
    ANON_RATE_LIMIT,
    AUTH_RATE_LIMIT,
)


# ---------------------------------------------------------------------------
# Unit tests for helper functions
# ---------------------------------------------------------------------------


class TestGetClientIp:
    """Tests for _get_client_ip."""

    def _make_request(self, headers: list, client=None):
        from starlette.requests import Request
        scope = {
            "type": "http",
            "method": "GET",
            "path": "/",
            "headers": headers,
        }
        if client is not None:
            scope["client"] = client
        return Request(scope)

    def test_x_forwarded_for_single(self):
        """Uses the first IP from X-Forwarded-For."""
        request = self._make_request([(b"x-forwarded-for", b"1.2.3.4")])
        assert _get_client_ip(request) == "1.2.3.4"

    def test_x_forwarded_for_chain(self):
        """Uses only the first (client) IP from a proxy chain."""
        request = self._make_request([(b"x-forwarded-for", b"1.2.3.4, 10.0.0.1, 10.0.0.2")])
        assert _get_client_ip(request) == "1.2.3.4"

    def test_fallback_to_client_host(self):
        """Falls back to request.client.host when no X-Forwarded-For."""
        request = self._make_request([], client=("192.168.1.1", 12345))
        assert _get_client_ip(request) == "192.168.1.1"

    def test_no_client_info(self):
        """Returns 'unknown' when no client info is available."""
        request = self._make_request([])
        assert _get_client_ip(request) == "unknown"


class TestExtractUid:
    """Tests for _extract_uid_from_token."""

    def _make_jwt(self, payload: dict) -> str:
        """Build a fake JWT (header.payload.signature) with the given payload."""
        header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256"}).encode()).rstrip(b"=").decode()
        body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
        sig = base64.urlsafe_b64encode(b"fakesig").rstrip(b"=").decode()
        return f"{header}.{body}.{sig}"

    def test_extract_uid(self):
        token = self._make_jwt({"uid": "user123", "email": "a@b.com"})
        assert _extract_uid_from_token(token) == "user123"

    def test_extract_sub_fallback(self):
        token = self._make_jwt({"sub": "sub456"})
        assert _extract_uid_from_token(token) == "sub456"

    def test_uid_preferred_over_sub(self):
        token = self._make_jwt({"uid": "user123", "sub": "sub456"})
        assert _extract_uid_from_token(token) == "user123"

    def test_no_uid_or_sub(self):
        token = self._make_jwt({"email": "a@b.com"})
        assert _extract_uid_from_token(token) is None

    def test_invalid_token(self):
        assert _extract_uid_from_token("not-a-jwt") is None

    def test_empty_token(self):
        assert _extract_uid_from_token("") is None


class TestTrustedUidResolver:
    """Queue 303: the bucket key must come from a VERIFIED identity only.

    Covers Item 0's required cases at the resolver layer: malformed, unsigned/
    forged, expired, wrong-issuer, valid session token, and the narrow revert
    path. No network — session tokens are signed/verified locally via HS256.
    """

    def _make_jwt(self, payload: dict) -> str:
        header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256"}).encode()).rstrip(b"=").decode()
        body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
        sig = base64.urlsafe_b64encode(b"fakesig").rstrip(b"=").decode()
        return f"{header}.{body}.{sig}"

    def _with_signing_key(self, monkeypatch):
        # ADMIN_SECRET derives the session-token signing key (no network).
        monkeypatch.setenv("ADMIN_SECRET", "queue303-test-secret")

    def test_valid_session_token_resolves_uid(self, monkeypatch):
        """A properly-signed backend session token is trusted → its uid keys the
        authenticated bucket."""
        from app.services.firebase_auth import create_session_token
        from app.utils.rate_limit import _resolve_trusted_uid

        self._with_signing_key(monkeypatch)
        token = create_session_token("real-user-1", email="a@b.com")
        assert token is not None
        assert _resolve_trusted_uid(token) == "real-user-1"

    def test_forged_unsigned_token_is_not_trusted(self, monkeypatch):
        """A three-part token with a valid-looking payload but a bogus signature
        resolves to None (falls to the anonymous IP bucket)."""
        from app.utils.rate_limit import _resolve_trusted_uid

        self._with_signing_key(monkeypatch)
        forged = self._make_jwt({"uid": "attacker", "iss": "bainluck-backend"})
        assert _resolve_trusted_uid(forged) is None

    def test_malformed_token_is_not_trusted(self, monkeypatch):
        from app.utils.rate_limit import _resolve_trusted_uid

        self._with_signing_key(monkeypatch)
        assert _resolve_trusted_uid("not-a-jwt") is None
        assert _resolve_trusted_uid("") is None

    def test_expired_session_token_is_not_trusted(self, monkeypatch):
        """An expired but correctly-signed session token is rejected."""
        from app.services.firebase_auth import create_session_token
        from app.utils.rate_limit import _resolve_trusted_uid

        self._with_signing_key(monkeypatch)
        expired = create_session_token("real-user-2", ttl_seconds=-10)
        assert expired is not None
        assert _resolve_trusted_uid(expired) is None

    def test_wrong_issuer_token_is_not_trusted(self, monkeypatch):
        """A token signed with the right key but the wrong issuer (≈ wrong
        audience) is rejected."""
        import time as _time
        import jwt as pyjwt
        from app.services.firebase_auth import _get_session_signing_key
        from app.utils.rate_limit import _resolve_trusted_uid

        self._with_signing_key(monkeypatch)
        key = _get_session_signing_key()
        now = int(_time.time())
        bad = pyjwt.encode(
            {"uid": "u", "iss": "evil-issuer", "iat": now, "exp": now + 600},
            key,
            algorithm="HS256",
        )
        assert _resolve_trusted_uid(bad) is None

    def test_wrong_signing_key_is_not_trusted(self, monkeypatch):
        """A token signed with a different key than the server's is rejected."""
        import time as _time
        import jwt as pyjwt
        from app.utils.rate_limit import _resolve_trusted_uid

        self._with_signing_key(monkeypatch)
        now = int(_time.time())
        bad = pyjwt.encode(
            {"uid": "u", "iss": "bainluck-backend", "iat": now, "exp": now + 600},
            "some-other-key",
            algorithm="HS256",
        )
        assert _resolve_trusted_uid(bad) is None

    def test_revert_path_restores_unverified_decode(self, monkeypatch):
        """The narrow revert env var re-enables the legacy unverified decode."""
        from app.utils.rate_limit import _resolve_trusted_uid

        forged = self._make_jwt({"uid": "attacker"})
        assert _resolve_trusted_uid(forged) is None  # default: not trusted
        monkeypatch.setenv("RATE_LIMIT_TRUST_UNVERIFIED_TOKENS", "1")
        assert _resolve_trusted_uid(forged) == "attacker"  # revert path

    def test_resolver_hot_path_cost_is_cheap(self, monkeypatch):
        """Item 2: measure the added hot-path cost with a LOCAL fake authority
        (no network). The plumbing must add negligible per-request overhead."""
        import time as _time
        import app.utils.rate_limit as rl_mod

        calls = {"n": 0}

        def _fake_authority(token):
            calls["n"] += 1
            return "u" if token else None

        monkeypatch.setattr(rl_mod, "_trusted_uid_resolver", _fake_authority)
        start = _time.perf_counter()
        for _ in range(10000):
            rl_mod._resolve_trusted_uid("tok")
        elapsed = _time.perf_counter() - start
        assert calls["n"] == 10000
        # Generous bound (CI jitter): 10k resolutions well under a second means
        # per-request overhead is microseconds.
        assert elapsed < 1.0, f"resolver overhead too high: {elapsed:.3f}s / 10k"


class TestIsExempt:
    """Tests for _is_exempt."""

    def test_admin_NOT_exempt(self):
        """Queue 315 Item 1: /api/admin lost its exemption and must never regain it.

        This assertion is inverted from what it said before, deliberately. An auth
        gate bounds who may call an endpoint, never how often — so "already gated
        by _check_admin_secret" was never a reason to skip the limiter, and a
        leaked token bought unmetered access to every admin read including
        db-query. Admin requests are now CEILED (see TestAdminRateLimitBucket),
        not exempted.
        """
        assert _is_exempt("/api/admin/something") is False
        assert _is_exempt("/api/admin") is False

    def test_docs_exempt(self):
        assert _is_exempt("/docs") is True

    def test_openapi_exempt(self):
        assert _is_exempt("/openapi.json") is True

    def test_health_exempt(self):
        assert _is_exempt("/health") is True

    def test_feed_not_exempt(self):
        assert _is_exempt("/api/feed") is False

    def test_events_not_exempt(self):
        assert _is_exempt("/api/events/123") is False


# ---------------------------------------------------------------------------
# Integration tests using the actual middleware with in-memory storage
# ---------------------------------------------------------------------------

@pytest.fixture(autouse=True)
def _reset_rate_limiter_state():
    """Reset the rate limiter singleton between tests.

    THE CEILING STRINGS ARE RESTORED TOO, and that half is not optional.
    `_make_test_app` lowers `ANON_RATE_LIMIT` to `5/minute` and `AUTH_RATE_LIMIT`
    to `10/minute`, and `_make_cors_app` lowers `ANON_RATE_LIMIT` to `2/minute`,
    all by assigning the MODULE GLOBAL. `ADMIN_RATE_LIMIT` was already saved and
    restored here; these two were not, so this file left its lowered anon ceiling
    behind for the whole worker. The real default is `60/minute`, so every later
    test in the same worker that makes a sixth request from one address then gets
    a `429` — and it reads as that test's bug rather than as this file's leak.

    That is not hypothetical, and it is the SECOND time this class has reddened
    CI in one day. On 2026-09-08 `test_rate_limit_trusted_ip_d70.py` leaked the
    same global and broke `test_returning_visitor_live_ceiling_4013.py`; that
    file was fixed (`c1731b5c`) and grew the guard class this file now also
    carries. This file kept leaking. Adding ANY new test file anywhere in the
    repo re-packs `ci_shard.py`'s LPT-greedy split, and on 2026-09-09 four new
    files from #4066 put THIS file next to `test_rate_limit_trusted_ip_d70.py`
    in shard 1 for the first time; d70's own restore then captured this file's
    `3/minute` as its "pristine" value and d70's guard fired, accusing d70.
    Reproduced in 2.9s with exactly two files, and it reproduces identically on
    the commit BEFORE #4066 landed, so #4066 re-packed the shards but did not
    cause this:

        pytest tests/test_rate_limit.py tests/test_rate_limit_trusted_ip_d70.py

    A leak that only fires on a re-pack is worse than a red: it accuses a
    stranger.
    """
    import app.utils.rate_limit as rl_mod
    old_limiter = rl_mod._rate_limiter
    old_anon = rl_mod._anon_limit
    old_auth = rl_mod._auth_limit
    old_resolver = rl_mod._trusted_uid_resolver
    old_admin = rl_mod._admin_limit
    old_admin_rate = rl_mod.ADMIN_RATE_LIMIT
    old_admin_max = rl_mod._ADMIN_MAX
    old_anon_rate = rl_mod.ANON_RATE_LIMIT
    old_auth_rate = rl_mod.AUTH_RATE_LIMIT
    # Force fresh singletons each test
    rl_mod._rate_limiter = None
    rl_mod._anon_limit = None
    rl_mod._auth_limit = None
    rl_mod._admin_limit = None
    yield
    rl_mod._rate_limiter = old_limiter
    rl_mod._anon_limit = old_anon
    rl_mod._auth_limit = old_auth
    rl_mod._admin_limit = old_admin
    rl_mod.ADMIN_RATE_LIMIT = old_admin_rate
    rl_mod._ADMIN_MAX = old_admin_max
    rl_mod.ANON_RATE_LIMIT = old_anon_rate
    rl_mod.AUTH_RATE_LIMIT = old_auth_rate
    rl_mod._trusted_uid_resolver = old_resolver


def _trust_test_tokens(monkeypatch):
    """Install a LOCAL fake trusted authority: treat the test's forged JWTs as
    verified by decoding their uid. Stands in for a real local verifier
    (session-token HS256) without network. Used by tests that exercise the
    authenticated-bucket behavior; the middleware no longer trusts unverified
    tokens by default (Queue 303)."""
    import app.utils.rate_limit as rl_mod
    monkeypatch.setattr(
        rl_mod, "_trusted_uid_resolver", rl_mod._extract_uid_from_token
    )


def _make_test_app(anon_limit: str = "5/minute", auth_limit: str = "10/minute"):
    """
    Build a minimal FastAPI app with RateLimitMiddleware for testing.

    Uses small limits so tests don't need 60+ requests.
    """
    import app.utils.rate_limit as rl_mod
    # Override limits for testing
    rl_mod.ANON_RATE_LIMIT = anon_limit
    rl_mod.AUTH_RATE_LIMIT = auth_limit

    from fastapi import FastAPI
    app = FastAPI()
    app.add_middleware(RateLimitMiddleware)

    @app.get("/api/feed")
    async def feed():
        return {"ok": True}

    @app.get("/api/admin/status")
    async def admin_status():
        return {"admin": True}

    @app.get("/api/events/1")
    async def event_detail():
        return {"event": 1}

    return app


def _make_jwt(payload: dict) -> str:
    header = base64.urlsafe_b64encode(json.dumps({"alg": "HS256"}).encode()).rstrip(b"=").decode()
    body = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    sig = base64.urlsafe_b64encode(b"fakesig").rstrip(b"=").decode()
    return f"{header}.{body}.{sig}"


class TestRateLimitFailFast:
    """#1197 (r259): a slow/churning Redis op must never block the request — the
    async check is hard-bounded by wait_for and fails OPEN within the budget."""

    def test_slow_redis_fails_open_within_budget(self, monkeypatch):
        import asyncio
        import time as _time
        from starlette.testclient import TestClient
        import app.utils.rate_limit as rl_mod

        rl_mod._RL_CHECK_TIMEOUT = 0.2

        class _SlowAsyncRedis:
            async def incr(self, *a, **k):
                await asyncio.sleep(3)  # simulate a churning Redis round-trip
                return 1

            async def expire(self, *a, **k):
                return True

        monkeypatch.setattr(rl_mod, "_get_async_rl_redis", lambda: _SlowAsyncRedis())
        app = _make_test_app()
        client = TestClient(app)

        start = _time.perf_counter()
        resp = client.get("/api/feed")
        elapsed = _time.perf_counter() - start
        # Fails OPEN (request allowed) and returns fast — NOT after the 3s sleep.
        assert resp.status_code == 200
        assert elapsed < 2.0, f"rate-limit check did not fail-fast: {elapsed:.2f}s"

    def test_async_redis_path_enforces_limit(self, monkeypatch):
        from starlette.testclient import TestClient
        import app.utils.rate_limit as rl_mod

        rl_mod._RL_CHECK_TIMEOUT = 0.6
        rl_mod._ANON_MAX = 3

        counter = {"n": 0}

        class _CountingAsyncRedis:
            async def incr(self, *a, **k):
                counter["n"] += 1
                return counter["n"]

            async def expire(self, *a, **k):
                return True

        monkeypatch.setattr(rl_mod, "_get_async_rl_redis", lambda: _CountingAsyncRedis())
        app = _make_test_app()
        client = TestClient(app)

        for i in range(3):
            assert client.get("/api/feed").status_code == 200, f"req {i+1}"
        # 4th exceeds the (patched) max of 3 → 429.
        resp = client.get("/api/feed")
        assert resp.status_code == 429
        assert "Rate limit exceeded" in resp.json()["detail"]
        rl_mod._ANON_MAX = 180  # restore


class TestRateLimitMiddleware:
    """Integration tests for the rate limit middleware."""

    def test_anonymous_rate_limit_enforced(self):
        """Anonymous requests are limited (5/minute in test config)."""
        from starlette.testclient import TestClient
        app = _make_test_app(anon_limit="5/minute")
        client = TestClient(app)

        # First 5 requests should succeed
        for i in range(5):
            resp = client.get("/api/feed")
            assert resp.status_code == 200, f"Request {i+1} should succeed"

        # 6th request should be rate limited
        resp = client.get("/api/feed")
        assert resp.status_code == 429
        body = resp.json()
        assert "Rate limit exceeded" in body["detail"]
        assert "retry_after" in body
        assert "Retry-After" in resp.headers

    def test_admin_requests_reach_the_limiter(self):
        """Admin requests are COUNTED now — the limiter must be consulted.

        The inverse of the old `test_admin_exemption_does_not_touch_limiter`. If
        this ever goes back to False, the exemption has been reinstated and the
        ceiling is decoration.
        """
        import app.utils.rate_limit as rl_mod
        from starlette.testclient import TestClient

        class TrackingLimiter:
            called = False

            def hit(self, *args, **kwargs):
                self.called = True
                return True

        limiter = TrackingLimiter()
        rl_mod._rate_limiter = limiter

        app = _make_test_app(anon_limit="1/minute")
        client = TestClient(app)

        resp = client.get("/api/admin/status")
        assert resp.status_code == 200
        assert limiter.called is True

    def test_authenticated_gets_higher_limit(self, monkeypatch):
        """Authenticated users get a higher rate limit than anonymous."""
        from starlette.testclient import TestClient
        _trust_test_tokens(monkeypatch)
        app = _make_test_app(anon_limit="3/minute", auth_limit="6/minute")
        client = TestClient(app)

        token = _make_jwt({"uid": "testuser1"})
        headers = {"Authorization": f"Bearer {token}"}

        # Authenticated user can make 6 requests
        for i in range(6):
            resp = client.get("/api/feed", headers=headers)
            assert resp.status_code == 200, f"Auth request {i+1} should succeed"

        # 7th should be limited
        resp = client.get("/api/feed", headers=headers)
        assert resp.status_code == 429

    def test_different_users_independent_buckets(self, monkeypatch):
        """Different authenticated users have independent rate limits."""
        from starlette.testclient import TestClient
        _trust_test_tokens(monkeypatch)
        app = _make_test_app(anon_limit="2/minute", auth_limit="3/minute")
        client = TestClient(app)

        token_a = _make_jwt({"uid": "user_a"})
        token_b = _make_jwt({"uid": "user_b"})

        # User A uses up their limit
        for _ in range(3):
            resp = client.get("/api/feed", headers={"Authorization": f"Bearer {token_a}"})
            assert resp.status_code == 200

        resp = client.get("/api/feed", headers={"Authorization": f"Bearer {token_a}"})
        assert resp.status_code == 429

        # User B should still have full quota
        for _ in range(3):
            resp = client.get("/api/feed", headers={"Authorization": f"Bearer {token_b}"})
            assert resp.status_code == 200

    def test_authenticated_user_bucket_independent_from_same_ip_anonymous_bucket(self, monkeypatch):
        """Authenticated and anonymous traffic from one IP do not share quota."""
        from starlette.testclient import TestClient

        _trust_test_tokens(monkeypatch)
        app = _make_test_app(anon_limit="2/minute", auth_limit="2/minute")
        client = TestClient(app)
        ip_headers = {"X-Forwarded-For": "10.0.0.50"}
        auth_headers = {
            **ip_headers,
            "Authorization": f"Bearer {_make_jwt({'uid': 'same-ip-user'})}",
        }

        for _ in range(2):
            resp = client.get("/api/feed", headers=ip_headers)
            assert resp.status_code == 200

        assert client.get("/api/feed", headers=ip_headers).status_code == 429

        for _ in range(2):
            resp = client.get("/api/feed", headers=auth_headers)
            assert resp.status_code == 200

        assert client.get("/api/feed", headers=auth_headers).status_code == 429

    def test_different_ips_independent_buckets(self):
        """Different IPs have independent rate limits."""
        from starlette.testclient import TestClient
        app = _make_test_app(anon_limit="2/minute")
        client = TestClient(app)

        # IP 1 uses up its limit
        for _ in range(2):
            resp = client.get("/api/feed", headers={"X-Forwarded-For": "10.0.0.1"})
            assert resp.status_code == 200

        resp = client.get("/api/feed", headers={"X-Forwarded-For": "10.0.0.1"})
        assert resp.status_code == 429

        # IP 2 should still have full quota
        for _ in range(2):
            resp = client.get("/api/feed", headers={"X-Forwarded-For": "10.0.0.2"})
            assert resp.status_code == 200

    def test_invalid_bearer_token_uses_ip_bucket(self):
        """Malformed bearer tokens do not bypass anonymous IP limits."""
        from starlette.testclient import TestClient

        app = _make_test_app(anon_limit="2/minute", auth_limit="10/minute")
        client = TestClient(app)
        headers = {
            "Authorization": "Bearer not-a-jwt",
            "X-Forwarded-For": "10.0.0.60",
        }

        for _ in range(2):
            resp = client.get("/api/feed", headers=headers)
            assert resp.status_code == 200

        resp = client.get("/api/feed", headers=headers)
        assert resp.status_code == 429

    def test_forged_token_rotating_uid_cannot_rotate_buckets(self):
        """Queue 303 core fix: an attacker forging tokens with a fresh uid per
        request must NOT mint a new authenticated bucket each time. With the
        default (verifying) resolver, every forged token falls to the single
        anonymous IP bucket, so rotation cannot escape the anon limit."""
        from starlette.testclient import TestClient

        # No _trust_test_tokens here — default resolver rejects unsigned tokens.
        app = _make_test_app(anon_limit="3/minute", auth_limit="120/minute")
        client = TestClient(app)
        ip = {"X-Forwarded-For": "10.0.0.111"}

        # 3 requests, each with a DIFFERENT forged uid — all key by IP.
        for i in range(3):
            headers = {**ip, "Authorization": f"Bearer {_make_jwt({'uid': f'forged-{i}'})}"}
            assert client.get("/api/feed", headers=headers).status_code == 200, f"req {i+1}"

        # 4th rotated-uid forged token is throttled by the anon IP bucket, NOT
        # granted a fresh 120/min authenticated bucket.
        headers = {**ip, "Authorization": f"Bearer {_make_jwt({'uid': 'forged-3'})}"}
        assert client.get("/api/feed", headers=headers).status_code == 429

    def test_verified_token_gets_user_bucket_with_local_authority(self, monkeypatch):
        """A token accepted by a local trusted authority keys its own user bucket,
        independent of the shared anonymous IP bucket."""
        from starlette.testclient import TestClient

        _trust_test_tokens(monkeypatch)
        app = _make_test_app(anon_limit="1/minute", auth_limit="4/minute")
        client = TestClient(app)
        auth = {"Authorization": f"Bearer {_make_jwt({'uid': 'trusted-user'})}"}

        # Trusted user gets the larger bucket even though anon is 1/minute.
        for i in range(4):
            assert client.get("/api/feed", headers=auth).status_code == 200, f"req {i+1}"
        assert client.get("/api/feed", headers=auth).status_code == 429

    def test_429_response_format(self):
        """429 response has correct JSON body and Retry-After header."""
        from starlette.testclient import TestClient
        app = _make_test_app(anon_limit="1/minute")
        client = TestClient(app)

        # Use up the limit
        client.get("/api/feed")

        # Trigger 429
        resp = client.get("/api/feed")
        assert resp.status_code == 429

        # Check JSON body
        body = resp.json()
        assert "detail" in body
        assert "retry_after" in body
        assert isinstance(body["retry_after"], int)
        assert body["retry_after"] >= 1

        # Check Retry-After header
        assert "Retry-After" in resp.headers
        assert int(resp.headers["Retry-After"]) >= 1

    def test_rate_limit_applies_across_endpoints(self):
        """Rate limit is per key (IP/user), not per endpoint."""
        from starlette.testclient import TestClient
        app = _make_test_app(anon_limit="3/minute")
        client = TestClient(app)

        # Mix requests across endpoints — all count toward the same bucket
        client.get("/api/feed", headers={"X-Forwarded-For": "10.0.0.99"})
        client.get("/api/events/1", headers={"X-Forwarded-For": "10.0.0.99"})
        client.get("/api/feed", headers={"X-Forwarded-For": "10.0.0.99"})

        # 4th request should be rate limited regardless of path
        resp = client.get("/api/events/1", headers={"X-Forwarded-For": "10.0.0.99"})
        assert resp.status_code == 429

    def test_rate_limit_fail_open_when_storage_raises(self):
        """Storage errors fail open so Redis outages do not block traffic."""
        import app.utils.rate_limit as rl_mod
        from starlette.testclient import TestClient

        class FailingLimiter:
            def hit(self, *args, **kwargs):
                raise RuntimeError("storage unavailable")

        rl_mod._rate_limiter = FailingLimiter()

        app = _make_test_app(anon_limit="1/minute")
        client = TestClient(app)

        for _ in range(3):
            resp = client.get("/api/feed", headers={"X-Forwarded-For": "10.0.0.70"})
            assert resp.status_code == 200

    def test_fixed_window_resets_after_boundary(self):
        """A fixed-window limit blocks bursts, then permits after reset."""
        from starlette.testclient import TestClient

        app = _make_test_app(anon_limit="2/second")
        client = TestClient(app)
        headers = {"X-Forwarded-For": "10.0.0.80"}

        assert client.get("/api/feed", headers=headers).status_code == 200
        assert client.get("/api/events/1", headers=headers).status_code == 200
        assert client.get("/api/feed", headers=headers).status_code == 429

        time.sleep(1.1)

        assert client.get("/api/feed", headers=headers).status_code == 200


# ---------------------------------------------------------------------------
# Queue 302 (#1525 Shape C): CORS-visible throttling
# ---------------------------------------------------------------------------
# A rate-limit 429 is emitted by RateLimitMiddleware WITHOUT calling the inner
# app, so it never reaches the route. CORSMiddleware must therefore be OUTERMOST
# (wrap RateLimitMiddleware) or the 429 carries no Access-Control-Allow-Origin
# and the browser sees an opaque ERR_FAILED ("Failed to load feed") instead of a
# readable 429 with Retry-After. These tests pin both the real main.py ordering
# and the observable cross-origin contract of the throttle response.

def _make_cors_app(anon_limit: str = "2/minute"):
    """Mirror main.py's middleware order: RateLimitMiddleware inner, CORSMiddleware
    OUTERMOST (added last). Only https://bainluck.com and the vercel regex are
    allowed origins."""
    import app.utils.rate_limit as rl_mod
    rl_mod.ANON_RATE_LIMIT = anon_limit

    from fastapi import FastAPI
    from fastapi.middleware.cors import CORSMiddleware

    app = FastAPI()
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["https://bainluck.com"],
        allow_origin_regex=r"https://bainluck.*\.vercel\.app",
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.get("/api/feed")
    async def feed():
        return {"ok": True}

    return app


class TestThrottleCorsContract:
    """Queue 302 / #1525 Shape C: throttle responses are CORS-valid for allowed
    origins and never reflect disallowed ones."""

    def test_main_app_registers_cors_as_outermost_middleware(self):
        """The deployed app must keep CORS outside RateLimitMiddleware, else a 429
        loses its CORS headers. Guards against a future reorder in main.py."""
        from app.main import app as main_app
        from fastapi.middleware.cors import CORSMiddleware

        order = [m.cls for m in main_app.user_middleware]  # index 0 == outermost
        assert order[0] is CORSMiddleware, (
            f"CORSMiddleware must be the OUTERMOST middleware; got order "
            f"{[c.__name__ for c in order]}"
        )
        cors_i = order.index(CORSMiddleware)
        rl_i = order.index(RateLimitMiddleware)
        assert cors_i < rl_i, "CORSMiddleware must wrap RateLimitMiddleware"

    def test_allowed_origin_429_is_cors_readable(self, monkeypatch):
        """An allowed-origin 429 carries Access-Control-Allow-Origin == the origin,
        so the browser can read the status and Retry-After (not ERR_FAILED)."""
        import app.utils.rate_limit as rl_mod
        from starlette.testclient import TestClient

        monkeypatch.setattr(rl_mod, "_get_async_rl_redis", lambda: None)
        client = TestClient(_make_cors_app(anon_limit="1/minute"))
        headers = {"Origin": "https://bainluck.com", "X-Forwarded-For": "203.0.113.1"}

        assert client.get("/api/feed", headers=headers).status_code == 200
        resp = client.get("/api/feed", headers=headers)
        assert resp.status_code == 429
        assert resp.headers.get("access-control-allow-origin") == "https://bainluck.com"
        assert "Retry-After" in resp.headers
        assert int(resp.headers["Retry-After"]) >= 1

    def test_disallowed_origin_429_is_not_reflected(self, monkeypatch):
        """A disallowed origin must NOT be reflected on the 429 — the allowlist is
        unchanged by the ordering fix."""
        import app.utils.rate_limit as rl_mod
        from starlette.testclient import TestClient

        monkeypatch.setattr(rl_mod, "_get_async_rl_redis", lambda: None)
        client = TestClient(_make_cors_app(anon_limit="1/minute"))
        headers = {"Origin": "https://evil.example", "X-Forwarded-For": "203.0.113.2"}

        assert client.get("/api/feed", headers=headers).status_code == 200
        resp = client.get("/api/feed", headers=headers)
        assert resp.status_code == 429
        # No allow-origin, and certainly not the attacker's origin.
        assert resp.headers.get("access-control-allow-origin") != "https://evil.example"

    def test_preflight_options_does_not_consume_rate_budget(self, monkeypatch):
        """With CORS outermost, an OPTIONS preflight is answered by CORS before the
        limiter runs, so it does not count against the request budget."""
        import app.utils.rate_limit as rl_mod
        from starlette.testclient import TestClient

        monkeypatch.setattr(rl_mod, "_get_async_rl_redis", lambda: None)
        client = TestClient(_make_cors_app(anon_limit="2/minute"))
        pf_headers = {
            "Origin": "https://bainluck.com",
            "Access-Control-Request-Method": "GET",
            "X-Forwarded-For": "203.0.113.3",
        }
        get_headers = {"Origin": "https://bainluck.com", "X-Forwarded-For": "203.0.113.3"}

        # Two preflights that would exhaust a 2/minute budget if counted.
        assert client.options("/api/feed", headers=pf_headers).status_code == 200
        assert client.options("/api/feed", headers=pf_headers).status_code == 200
        # Both real GETs still succeed — preflights consumed nothing.
        assert client.get("/api/feed", headers=get_headers).status_code == 200
        assert client.get("/api/feed", headers=get_headers).status_code == 200

    def test_429_body_exposes_typed_retry_after_without_leaking_identity(self, monkeypatch):
        """The throttle body gives L2-241 a typed retry_after matching the header and
        leaks no internal limiter identity (bucket key / IP / user id / token)."""
        import app.utils.rate_limit as rl_mod
        from starlette.testclient import TestClient

        monkeypatch.setattr(rl_mod, "_get_async_rl_redis", lambda: None)
        client = TestClient(_make_cors_app(anon_limit="1/minute"))
        headers = {"Origin": "https://bainluck.com", "X-Forwarded-For": "203.0.113.44"}

        client.get("/api/feed", headers=headers)
        resp = client.get("/api/feed", headers=headers)
        assert resp.status_code == 429
        body = resp.json()
        assert isinstance(body["retry_after"], int) and body["retry_after"] >= 1
        assert str(body["retry_after"]) == resp.headers["Retry-After"]
        for leaked in ("bucket_key", "client_ip", "user_id", "token"):
            assert leaked not in body, f"429 body leaked internal identity: {leaked}"
        # The keying IP must not appear anywhere in the serialized body.
        assert "203.0.113.44" not in json.dumps(body)


# ---------------------------------------------------------------------------
# Queue 315 Item 1 — the admin bucket
# ---------------------------------------------------------------------------

class TestAdminRateLimitBucket:
    """`/api/admin` is CEILED, not exempt.

    Every test here asserts BOTH directions (gotcha #43): the ceiling is high
    enough that real admin traffic is not throttled, AND low enough that it
    actually stops. A gate proved only in the failing direction can be inverted
    without anyone noticing — and one proved only in the passing direction is
    indistinguishable from the exemption it replaced.
    """

    ADMIN_TOKEN = "test-admin-token-value"

    def _app(self, monkeypatch, admin_rate="5/minute", anon_limit="2/minute"):
        import app.utils.rate_limit as rl_mod
        monkeypatch.setenv("ADMIN_TOKEN", self.ADMIN_TOKEN)
        monkeypatch.setattr(rl_mod, "_get_async_rl_redis", lambda: None)
        rl_mod.ADMIN_RATE_LIMIT = admin_rate
        rl_mod._admin_limit = None
        return _make_test_app(anon_limit=anon_limit)

    def _hdrs(self, token=None, ip="203.0.113.90"):
        h = {"X-Forwarded-For": ip}
        if token:
            h["Authorization"] = f"Bearer {token}"
        return h

    def test_admin_token_gets_the_admin_ceiling_not_the_anon_bucket(self, monkeypatch):
        """5 admin calls succeed under a 2/minute ANON limit — proof the request
        landed in the admin bucket and not the IP bucket (P2's failure mode)."""
        from starlette.testclient import TestClient
        client = TestClient(self._app(monkeypatch, admin_rate="5/minute", anon_limit="2/minute"))

        for i in range(5):
            resp = client.get("/api/admin/status", headers=self._hdrs(self.ADMIN_TOKEN))
            assert resp.status_code == 200, f"admin request {i + 1} was throttled early"

    def test_the_request_after_the_ceiling_is_429(self, monkeypatch):
        """...and the 6th is refused. Ceiling, not exemption."""
        from starlette.testclient import TestClient
        client = TestClient(self._app(monkeypatch, admin_rate="5/minute"))

        for _ in range(5):
            assert client.get(
                "/api/admin/status", headers=self._hdrs(self.ADMIN_TOKEN)
            ).status_code == 200
        resp = client.get("/api/admin/status", headers=self._hdrs(self.ADMIN_TOKEN))
        assert resp.status_code == 429
        assert "Retry-After" in resp.headers

    def test_bucket_key_is_a_hash_and_never_contains_the_token(self):
        """`rl:` keys are plaintext in the Redis keyspace and show up in SCAN
        output. Keying on the raw secret would copy the live admin credential
        into an unencrypted store."""
        from app.utils.rate_limit import _admin_bucket_key
        import os

        os.environ["ADMIN_TOKEN"] = self.ADMIN_TOKEN
        try:
            key = _admin_bucket_key(self.ADMIN_TOKEN)
        finally:
            os.environ.pop("ADMIN_TOKEN", None)

        assert key is not None
        assert key.startswith("admin:")
        assert self.ADMIN_TOKEN not in key

    def test_non_admin_bearer_on_an_admin_path_gets_no_admin_bucket(self, monkeypatch):
        """A wrong token on an admin path falls back to the anon IP bucket."""
        from starlette.testclient import TestClient
        client = TestClient(self._app(monkeypatch, admin_rate="50/minute", anon_limit="2/minute"))

        hdrs = self._hdrs("not-the-admin-token", ip="203.0.113.91")
        assert client.get("/api/admin/status", headers=hdrs).status_code == 200
        assert client.get("/api/admin/status", headers=hdrs).status_code == 200
        assert client.get("/api/admin/status", headers=hdrs).status_code == 429

    def test_rotating_forged_tokens_cannot_mint_admin_buckets(self, monkeypatch):
        """Queue 303's bypass in a new coat: if every presented bearer got its own
        hashed bucket, an attacker could rotate the value and never be limited."""
        from starlette.testclient import TestClient
        client = TestClient(self._app(monkeypatch, admin_rate="50/minute", anon_limit="3/minute"))

        codes = [
            client.get(
                "/api/admin/status",
                headers=self._hdrs(f"forged-token-{i}", ip="203.0.113.92"),
            ).status_code
            for i in range(5)
        ]
        assert 429 in codes, f"rotating tokens escaped the limiter entirely: {codes}"

    def test_no_admin_bucket_when_no_admin_token_is_configured(self, monkeypatch):
        from app.utils.rate_limit import _admin_bucket_key
        monkeypatch.delenv("ADMIN_TOKEN", raising=False)
        monkeypatch.delenv("ADMIN_SECRET", raising=False)
        assert _admin_bucket_key("anything") is None

    def test_admin_prefix_is_not_in_the_exempt_tuple(self):
        """A structural guard: re-adding the prefix is the one-line regression
        that would silently undo this whole item."""
        from app.utils.rate_limit import _EXEMPT_PREFIXES
        assert not any(p.startswith("/api/admin") for p in _EXEMPT_PREFIXES)


# ---------------------------------------------------------------------------
# The guard for the class of bug the `_reset_rate_limiter_state` restore closes.
# ---------------------------------------------------------------------------

class TestThisFileLeavesTheCeilingsAsItFoundThem:
    """`test_rate_limit_trusted_ip_d70.py` carries the identical guard, and it is
    here for the identical reason: this file lowers the module's ceiling globals
    to make throttling observable in a handful of requests, and a lowered ceiling
    that outlives the file fails a STRANGER later in the same worker.

    The bare `ANON_RATE_LIMIT` / `AUTH_RATE_LIMIT` names are bound at import time.
    pytest imports every test module during collection, before it runs a single
    test body, so they are the genuine module defaults and not something an
    earlier case left behind. `rl_mod.<name>` is the live value.
    """

    def test_the_anon_and_auth_ceilings_are_the_module_defaults(self):
        import app.utils.rate_limit as rl_mod

        live = (rl_mod.ANON_RATE_LIMIT, rl_mod.AUTH_RATE_LIMIT)
        pristine = (ANON_RATE_LIMIT, AUTH_RATE_LIMIT)
        assert live == pristine, (
            "this file leaked its lowered ceilings into the rest of the run. "
            f"expected {pristine}, found {live}. Whatever runs next in this "
            "worker will start failing on 429s that belong to this file — see "
            "the `_reset_rate_limiter_state` docstring for the CI red it caused."
        )

    def test_the_parsed_singletons_were_dropped_so_the_strings_are_believed(self):
        """Restoring the strings is not enough on its own: the limiter caches a
        PARSED limit per bucket, so a stale singleton would keep serving the
        lowered ceiling even with the right string in place."""
        import app.utils.rate_limit as rl_mod

        assert rl_mod._anon_limit is None
        assert rl_mod._auth_limit is None
