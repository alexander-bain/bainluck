"""Unit tests for #15370 provider deletion without live Apple/Firebase settings or Postgres."""

from __future__ import annotations

import contextlib
from datetime import datetime, timedelta, timezone
import logging
from unittest.mock import AsyncMock, MagicMock, patch
from urllib.parse import parse_qs

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import HTTPException
import httpx
from httpx import ASGITransport, AsyncClient
import jwt
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker


from app.dependencies.auth import get_deletion_uid
from app.models.models import (
    BugReport,
    DeviceToken,
    DiscoverInteraction,
    DurableStateSnapshot,
    GuessCardUserRating,
    GuessReturnUserForecast,
    GuessUserAnswer,
    GuessUserGame,
    OscarsPoolMember,
    PredictionChallenge,
    RankingGrade,
    SearchQueryLog,
    User,
    UserFavorite,
    UserPin,
    UserPrediction,
    UserPreference,
    UserSeenMarket,
)
from app.models.activitykit import ActivityKitRegistration
from app.models.push_device import PushDevice
from app.routes import auth as routes
from app.services import apple_account_grant as grants
from app.services.database import get_db_rw


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(_type, _compiler, **_kw):
    return "JSON"


@compiles(ARRAY, "sqlite")
def _compile_array_sqlite(_type, _compiler, **_kw):
    return "JSON"


_ALL_TABLES = [
    User.__table__,
    UserPreference.__table__,
    ActivityKitRegistration.__table__,
    PushDevice.__table__,
    UserPin.__table__,
    UserFavorite.__table__,
    DeviceToken.__table__,
    OscarsPoolMember.__table__,
    UserPrediction.__table__,
    UserSeenMarket.__table__,
    DiscoverInteraction.__table__,
    GuessCardUserRating.__table__,
    GuessReturnUserForecast.__table__,
    GuessUserGame.__table__,
    GuessUserAnswer.__table__,
    PredictionChallenge.__table__,
    BugReport.__table__,
    SearchQueryLog.__table__,
    RankingGrade.__table__,
    DurableStateSnapshot.__table__,
]


class _SyncSessionAsyncAdapter:
    """Wrap synchronous SQLite Session as AsyncSession for #15370 unit tests."""

    def __init__(self, session):
        self._s = session

    def __contains__(self, obj):
        return obj in self._s

    def add(self, obj):
        self._s.add(obj)

    def expunge(self, obj):
        self._s.expunge(obj)

    async def flush(self):
        self._s.flush()

    async def refresh(self, obj):
        self._s.refresh(obj)

    async def execute(self, stmt, params=None):
        return self._s.execute(stmt, params or {})

    async def scalar(self, stmt):
        return self._s.scalar(stmt)

    async def scalars(self, stmt):
        return self._s.scalars(stmt)

    async def commit(self):
        self._s.commit()

    async def rollback(self):
        self._s.rollback()


def _make_sqlite_sessions():
    engine = create_engine("sqlite:///:memory:")
    for tbl in _ALL_TABLES:
        tbl.create(engine, checkfirst=True)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    @contextlib.asynccontextmanager
    async def _cm(**_kw):
        with factory() as s:
            yield _SyncSessionAsyncAdapter(s)

    return engine, factory, _cm


def test_is_configured_and_missing_env_raises_without_leaking(monkeypatch):
    for name in grants.REQUIRED_ENV_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    assert grants.is_configured() is False

    with pytest.raises(grants.AppleGrantNotConfiguredError):
        grants._cipher()
    with pytest.raises(grants.AppleGrantNotConfiguredError):
        grants._client_secret("com.bainluck.Bain-Luck")

    signing_key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setenv("APPLE_GRANT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("APPLE_TEAM_ID", "TEAM123")
    monkeypatch.setenv("APPLE_KEY_ID", "KEY123")
    monkeypatch.setenv(
        "APPLE_SIGNING_PRIVATE_KEY",
        signing_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    )
    assert grants.is_configured() is True


@pytest.mark.asyncio
async def test_apple_rest_transport_invalid_grant_and_roundtrip(monkeypatch):
    signing_key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setenv("APPLE_GRANT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("APPLE_TEAM_ID", "test-team")
    monkeypatch.setenv("APPLE_KEY_ID", "test-key")
    monkeypatch.setenv(
        "APPLE_SIGNING_PRIVATE_KEY",
        signing_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    )

    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        claims = jwt.decode(
            form["client_secret"][0],
            signing_key.public_key(),
            algorithms=["ES256"],
            audience=grants.APPLE,
        )
        assert claims["sub"] == "com.bainluck.Bain-Luck"
        seen.append(request.url.path)
        if form.get("code") == ["expired-code"]:
            return httpx.Response(400, json={"error": "invalid_grant"})
        if request.url.path == "/auth/token":
            return httpx.Response(200, json={"id_token": "tok", "refresh_token": "ref-1"})
        return httpx.Response(200, json={})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        grants.httpx,
        "AsyncClient",
        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw),
    )
    monkeypatch.setattr(
        grants.firebase_auth,
        "verify_apple_id_token",
        lambda _tok, _aud, raise_on_jwks_error=False: {
            "sub": "apple-sub-1",
            "email_verified": True,
            "email": "u@x.invalid",
        },
    )

    with pytest.raises(HTTPException) as exc:
        await grants.capture("expired-code", "com.bainluck.Bain-Luck", subject="apple-sub-1", email=None)
    assert exc.value.status_code == 409
    assert exc.value.detail == "apple_authorization_required"

    sealed = await grants.capture("ok-code", "com.bainluck.Bain-Luck", subject=None, email="u@x.invalid")
    assert "ref-1" not in sealed
    await grants.revoke(sealed)
    assert seen == ["/auth/token", "/auth/token", "/auth/revoke"]


@pytest.mark.asyncio
async def test_apple_signin_skips_grant_capture_when_env_unset_and_warns(monkeypatch, caplog):
    for name in grants.REQUIRED_ENV_SETTINGS:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APPLE_SERVICES_ID", "com.bainluck.web")
    monkeypatch.setenv("APPLE_BUNDLE_ID", "com.bainluck.Bain-Luck")
    monkeypatch.setattr(
        routes,
        "verify_apple_id_token",
        lambda _t, _a: {"sub": "sub-1", "aud": "com.bainluck.Bain-Luck", "email": "a@b.invalid"},
    )
    monkeypatch.setattr(routes, "get_or_create_firebase_user", lambda *_a: "uid-apple-1")
    monkeypatch.setattr(routes, "create_custom_token", lambda _u: "custom-tok")
    monkeypatch.setattr("app.services.firebase_auth.create_session_token", lambda **_kw: "sess-tok")

    _, factory, _ = _make_sqlite_sessions()
    with factory() as s:
        with caplog.at_level(logging.WARNING, logger=routes.logger.name):
            out = await routes.apple_sign_in(
                routes.AppleAuthRequest(id_token="id-1", authorization_code="auth-code-1"),
                _SyncSessionAsyncAdapter(s),
            )
            s.commit()
        user = s.scalar(select(User).where(User.firebase_uid == "uid-apple-1"))
        assert user is not None
        assert user.apple_linked is True
        assert user.apple_subject == "sub-1"
        assert user.apple_grants is None
        assert out["uid"] == "uid-apple-1"
        assert any("skipped" in r.getMessage() for r in caplog.records)


@pytest.mark.asyncio
async def test_delete_and_retry_worker_recover_when_provider_recovers(monkeypatch, caplog):
    from firebase_admin import auth as fb_auth

    _, factory, cm = _make_sqlite_sessions()
    with factory() as s:
        u = User(
            firebase_uid="uid-retry-1",
            email="r@example.invalid",
            apple_linked=True,
            apple_subject="sub-r",
            apple_grants={"native": "sealed"},
            created_at=datetime.now(timezone.utc),
        )
        s.add(u)
        s.commit()
        uid = u.id

    revoke_calls = AsyncMock(side_effect=[RuntimeError("network timeout http://secret"), None])
    monkeypatch.setattr(grants, "revoke", revoke_calls)
    monkeypatch.setattr("app.services.firebase_auth._init_firebase", lambda: True)
    fb_del = MagicMock(side_effect=[fb_auth.UserNotFoundError("already gone")])
    monkeypatch.setattr(fb_auth, "delete_user", fb_del)
    monkeypatch.setattr("app.tasks.base.get_task_session", cm)

    with factory() as s:
        u = s.scalar(select(User).where(User.id == uid))
        with caplog.at_level(logging.WARNING, logger=routes.logger.name):
            with pytest.raises(HTTPException) as exc:
                await routes.delete_account(user=u, db=_SyncSessionAsyncAdapter(s))
        assert exc.value.status_code == 503
        assert exc.value.detail == "deletion_pending"
        assert "http://secret" not in " ".join(r.getMessage() for r in caplog.records)

    with factory() as s:
        u = s.scalar(select(User).where(User.id == uid))
        assert u.deletion_retry_at is not None
        assert u.apple_grants == {"native": "sealed"}
        u.deletion_retry_at = datetime.now(timezone.utc) - timedelta(seconds=10)
        s.commit()

    await routes.retry_pending_deletions()

    with factory() as s:
        assert s.scalar(select(User).where(User.id == uid)) is None

    # Idempotent retry route once user row is already erased:
    from app.main import app

    async def _db_override():
        async with cm() as db:
            yield db

    app.dependency_overrides[get_deletion_uid] = lambda: "uid-retry-1"
    app.dependency_overrides[get_db_rw] = _db_override
    try:
        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                resp = await client.post("/api/auth/me/deletion", json={"manual_if_missing": False})
                assert resp.status_code == 200
                assert resp.json() == {"status": "deleted"}
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_direct_delete_account_omitted_body_handles_fastapi_sentinel(monkeypatch):
    from firebase_admin import auth as fb_auth

    _, factory, _ = _make_sqlite_sessions()
    with factory() as s:
        u = User(
            firebase_uid="uid-direct-1",
            email="d@example.invalid",
            apple_linked=False,
            created_at=datetime.now(timezone.utc),
        )
        s.add(u)
        s.commit()

        monkeypatch.setattr("app.services.firebase_auth._init_firebase", lambda: True)
        fb_del = MagicMock()
        monkeypatch.setattr(fb_auth, "delete_user", fb_del)

        out = await routes.delete_account(user=u, db=_SyncSessionAsyncAdapter(s))
        assert out == {"status": "deleted"}
        fb_del.assert_called_once_with("uid-direct-1")
        assert s.scalar(select(User).where(User.firebase_uid == "uid-direct-1")) is None


@pytest.mark.asyncio
async def test_pending_deletion_logs_error_past_1h_and_forces_local_erasure_past_24h(
    monkeypatch, caplog
):
    from app.utils.task_verdict import COMPLETE, ENFORCED_TASKS, FAILED, verdict_for

    assert "retry_provider_account_deletions" in ENFORCED_TASKS

    _, factory, cm = _make_sqlite_sessions()
    monkeypatch.setattr("app.tasks.base.get_task_session", cm)
    monkeypatch.setattr(grants, "revoke", AsyncMock(side_effect=RuntimeError("apple down")))
    monkeypatch.setattr(grants, "delete_firebase_user", MagicMock(side_effect=RuntimeError("firebase down")))

    t0 = datetime.now(timezone.utc)
    with factory() as s:
        u = User(
            firebase_uid="uid-stuck-24h",
            email="stuck@example.invalid",
            apple_linked=True,
            apple_subject="sub-stuck",
            apple_grants={"native": "sealed-secret"},
            created_at=t0,
        )
        s.add(u)
        s.flush()
        s.add(UserPreference(user_id=u.id, home_location="SF"))
        s.commit()
        uid = u.id

        with pytest.raises(HTTPException) as exc:
            await routes.delete_account(
                user=u,
                db=_SyncSessionAsyncAdapter(s),
                body=routes.DeletionRequest(manual_if_missing=False),
            )
        assert exc.value.status_code == 503

    with factory() as s:
        u = s.scalar(select(User).where(User.id == uid))
        assert u is not None
        assert "_deletion_started_at" in (u.email_preferences or {})
        started_at = datetime.fromisoformat(u.email_preferences["_deletion_started_at"])
        # Move both started_at and retry deadline past 1h (and < 24h).
        u.email_preferences = {"_deletion_started_at": (t0 - timedelta(hours=1, minutes=5)).isoformat()}
        u.deletion_retry_at = t0 - timedelta(minutes=1)
        s.commit()

    caplog.clear()
    with caplog.at_level(logging.ERROR, logger=routes.logger.name):
        summary_1h = await routes.retry_pending_deletions(now=t0)

    assert summary_1h["pending"] == 1
    assert summary_1h["finished"] == 0
    assert summary_1h["failed"] == 1
    assert summary_1h["expired_erased"] == 0
    assert summary_1h["stuck_over_1h"] == 1
    assert summary_1h["terminal"] == "failed"
    assert any(
        r.levelno == logging.ERROR and "older than 1h" in r.getMessage()
        for r in caplog.records
    )
    verdict_1h = verdict_for("retry_provider_account_deletions", summary_1h)
    assert verdict_1h.verdict == FAILED
    assert verdict_1h.blocks_success is True

    # Verify original start timestamp stayed pinned across retries, rows still kept < 24h.
    with factory() as s:
        u = s.scalar(select(User).where(User.id == uid))
        assert u is not None
        assert u.apple_grants == {"native": "sealed-secret"}
        assert started_at is not None
        # Advance clock past the 24h bound from original start.
        after_24h = t0 + timedelta(hours=23)
        u.deletion_retry_at = after_24h - timedelta(seconds=5)
        s.commit()

    caplog.clear()
    with caplog.at_level(logging.ERROR, logger=routes.logger.name):
        summary_24h = await routes.retry_pending_deletions(now=after_24h)

    assert summary_24h["pending"] == 0
    assert summary_24h["finished"] == 0
    assert summary_24h["failed"] == 0
    assert summary_24h["expired_erased"] == 1
    assert summary_24h["stuck_over_1h"] == 0
    assert summary_24h["terminal"] == "failed"
    verdict_24h = verdict_for("retry_provider_account_deletions", summary_24h)
    assert verdict_24h.verdict == FAILED
    assert verdict_24h.is_green is False
    assert any(
        r.levelno == logging.ERROR and "24h retry bound" in r.getMessage()
        for r in caplog.records
    )

    with factory() as s:
        assert s.scalar(select(User).where(User.id == uid)) is None
        assert s.scalar(select(UserPreference).where(UserPreference.user_id == uid)) is None

    # Clean pass with empty queue reports GREEN verdict.
    summary_empty = await routes.retry_pending_deletions(now=after_24h)
    assert summary_empty["terminal"] == "complete"
    verdict_empty = verdict_for("retry_provider_account_deletions", summary_empty)
    assert verdict_empty.verdict == COMPLETE
    assert verdict_empty.is_green is True


@pytest.mark.asyncio
async def test_retry_pending_deletions_isolates_failed_24h_recovery_per_account(
    monkeypatch, caplog
):
    _, factory, cm = _make_sqlite_sessions()
    monkeypatch.setattr("app.tasks.base.get_task_session", cm)
    monkeypatch.setattr(
        routes,
        "finish_deletion",
        AsyncMock(side_effect=RuntimeError("provider unreachable")),
    )

    now = datetime.now(timezone.utc)
    started_25h_ago = now - timedelta(hours=25)
    with factory() as s:
        u1 = User(
            firebase_uid="uid-25h-broken",
            email="broken25@example.invalid",
            apple_linked=True,
            apple_subject="sub-b25",
            apple_grants={"native": "sealed-1"},
            deletion_retry_at=now - timedelta(minutes=2),
            email_preferences={"_deletion_started_at": started_25h_ago.isoformat()},
            created_at=started_25h_ago,
        )
        u2 = User(
            firebase_uid="uid-25h-healthy",
            email="healthy25@example.invalid",
            apple_linked=True,
            apple_subject="sub-h25",
            apple_grants={"native": "sealed-2"},
            deletion_retry_at=now - timedelta(minutes=1),
            email_preferences={"_deletion_started_at": started_25h_ago.isoformat()},
            created_at=started_25h_ago,
        )
        s.add_all([u1, u2])
        s.commit()
        uid1, uid2 = u1.id, u2.id

    real_erase = routes.erase_account_rows

    async def _erase_fail_first(user, db):
        if user.id == uid1:
            raise RuntimeError("fk constraint blocked")
        return await real_erase(user, db)

    monkeypatch.setattr(routes, "erase_account_rows", _erase_fail_first)

    with caplog.at_level(logging.ERROR, logger=routes.logger.name):
        summary = await routes.retry_pending_deletions(now=now)

    assert summary["due"] == 2
    assert summary["finished"] == 0
    assert summary["expired_erased"] == 1
    assert summary["failed"] == 1
    assert summary["terminal"] == "failed"
    assert any(
        r.levelno == logging.ERROR and "recovery failed" in r.getMessage()
        for r in caplog.records
    )

    with factory() as s:
        assert s.scalar(select(User).where(User.id == uid2)) is None
        u1_after = s.scalar(select(User).where(User.id == uid1))
        assert u1_after is not None
        retry_at = u1_after.deletion_retry_at
        if retry_at.tzinfo is None:
            retry_at = retry_at.replace(tzinfo=timezone.utc)
        assert retry_at > now


@pytest.mark.asyncio
async def test_deletion_in_progress_rejects_ordinary_requests_while_retry_route_works(
    monkeypatch,
):
    """#15370 follow-up (a): once deletion starts, other devices sign out while retry works."""
    import httpx
    from fastapi import HTTPException
    from fastapi.security import HTTPAuthorizationCredentials

    from app.dependencies import auth as auth_deps
    from app.main import app
    from app.services.database import get_db_rw

    engine, factory, _ = _make_sqlite_sessions()
    now = datetime.now(timezone.utc)
    with factory() as s:
        s.add(
            User(
                firebase_uid="uid-deleting",
                email="del@x.invalid",
                access_level="user",
                deletion_retry_at=now,
            )
        )
        s.commit()

    sess = factory()
    async_db = _SyncSessionAsyncAdapter(sess)

    async def _override_rw():
        yield async_db

    monkeypatch.setattr(auth_deps, "verify_id_token", lambda tok: {"uid": "uid-deleting"})
    monkeypatch.setattr(grants, "delete_firebase_user", lambda uid: None)
    monkeypatch.setattr(grants, "revoke", AsyncMock(return_value=None))
    app.dependency_overrides[get_db_rw] = _override_rw
    try:
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials="tok-deleting")
        assert await auth_deps.get_optional_user(creds, async_db) is None
        with pytest.raises(HTTPException) as exc_info:
            await auth_deps.get_current_user(creds, async_db)
        assert exc_info.value.status_code == 401

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            r_me = await client.get(
                "/api/auth/me",
                headers={"Authorization": "Bearer tok-deleting"},
            )
            assert r_me.status_code == 401

            r_retry = await client.post(
                "/api/auth/me/deletion",
                headers={"Authorization": "Bearer tok-deleting"},
                json={},
            )
            assert r_retry.status_code == 200
            assert r_retry.json()["status"] == "deleted"
    finally:
        app.dependency_overrides.clear()
        sess.close()
        engine.dispose()


@pytest.mark.asyncio
async def test_apple_jwks_fetch_failure_returns_503_apple_unavailable(monkeypatch):
    """#15370 follow-up (b): Apple signing key fetch failure answers 503, never 403."""
    import jwt as pyjwt
    from cryptography.fernet import Fernet
    from fastapi import HTTPException

    from app.services import firebase_auth

    monkeypatch.setenv("APPLE_GRANT_ENCRYPTION_KEY", Fernet.generate_key().decode())

    class _FakeResp:
        def json(self):
            return {"id_token": "hdr.payload.sig", "refresh_token": "rtok"}

    class _BrokenJWKS:
        def get_signing_key_from_jwt(self, _tok):
            raise pyjwt.PyJWKClientConnectionError("network timeout")

    monkeypatch.setattr(grants, "_post", AsyncMock(return_value=_FakeResp()))
    monkeypatch.setattr(firebase_auth, "_apple_jwks_client", _BrokenJWKS())

    with pytest.raises(HTTPException) as exc_info:
        await grants.capture(
            "auth-code",
            "com.bainluck.Bain-Luck",
            subject="apple-sub-1",
            email="u@x.invalid",
        )
    assert exc_info.value.status_code == 503
    assert "Apple is unavailable" in str(exc_info.value.detail)


@pytest.mark.asyncio
async def test_apple_jwks_unreadable_reply_returns_503_and_bad_token_returns_403(monkeypatch):
    """#15370 follow-up: unreadable JWKS reply -> 503; verified key + bad token -> 403."""
    import json
    from types import SimpleNamespace
    from cryptography.fernet import Fernet
    from fastapi import HTTPException

    from app.services import firebase_auth

    monkeypatch.setenv("APPLE_GRANT_ENCRYPTION_KEY", Fernet.generate_key().decode())

    class _FakeResp:
        def json(self):
            return {"id_token": "hdr.payload.sig", "refresh_token": "rtok"}

    class _UnreadableJWKS:
        def get_signing_key_from_jwt(self, _tok):
            raise json.JSONDecodeError("Expecting value", "<html>bad gateway</html>", 0)

    monkeypatch.setattr(grants, "_post", AsyncMock(return_value=_FakeResp()))
    monkeypatch.setattr(firebase_auth, "_apple_jwks_client", _UnreadableJWKS())

    with pytest.raises(HTTPException) as exc_info:
        await grants.capture(
            "auth-code",
            "com.bainluck.Bain-Luck",
            subject="apple-sub-1",
            email="u@x.invalid",
        )
    assert exc_info.value.status_code == 503
    assert "Apple is unavailable" in str(exc_info.value.detail)

    class _ReadableKeyJWKS:
        def get_signing_key_from_jwt(self, _tok):
            return SimpleNamespace(key="not-a-valid-key-for-this-token")

    monkeypatch.setattr(firebase_auth, "_apple_jwks_client", _ReadableKeyJWKS())

    with pytest.raises(HTTPException) as exc_mismatch:
        await grants.capture(
            "auth-code",
            "com.bainluck.Bain-Luck",
            subject="apple-sub-1",
            email="u@x.invalid",
        )
    assert exc_mismatch.value.status_code == 403


@pytest.mark.asyncio
async def test_pending_deletion_rejected_by_admin_utils_resolvers_15370(monkeypatch):
    """#15370 follow-up: admin/access/ownership resolvers share pending-deletion refusal."""
    from types import SimpleNamespace

    from app.routes import admin_utils

    engine, factory, _ = _make_sqlite_sessions()
    now = datetime.now(timezone.utc)
    with factory() as s:
        s.add(
            User(
                firebase_uid="uid-admin-deleting",
                email="admin-del@x.invalid",
                access_level="admin",
                deletion_retry_at=now,
            )
        )
        s.add(
            User(
                firebase_uid="uid-admin-active",
                email="admin-live@x.invalid",
                access_level="admin",
                deletion_retry_at=None,
            )
        )
        s.commit()

    sess = factory()
    async_db = _SyncSessionAsyncAdapter(sess)
    monkeypatch.setenv("ADMIN_USER_EMAILS", "admin-del@x.invalid,admin-live@x.invalid")

    def _req(tok):
        return SimpleNamespace(
            headers={"authorization": f"Bearer {tok}"},
            method="GET",
            url=SimpleNamespace(path="/api/admin/dashboard", query=""),
            state=SimpleNamespace(),
        )

    monkeypatch.setattr(
        "app.services.firebase_auth.verify_id_token",
        lambda tok: {"uid": tok},
    )
    try:
        # Pending deletion account is rejected by all three resolvers.
        assert await admin_utils._check_admin_auth(None, _req("uid-admin-deleting"), async_db) is False
        assert await admin_utils._resolve_account_identity(_req("uid-admin-deleting"), db=async_db) is None
        assert await admin_utils.resolve_bearer_user_email(_req("uid-admin-deleting"), db=async_db) is None

        # Active account is accepted by all three resolvers.
        assert await admin_utils._check_admin_auth(None, _req("uid-admin-active"), async_db) is True
        ident = await admin_utils._resolve_account_identity(_req("uid-admin-active"), db=async_db)
        assert ident is not None and ident[1] == "admin-live@x.invalid"
        assert await admin_utils.resolve_bearer_user_email(_req("uid-admin-active"), db=async_db) == "admin-live@x.invalid"
    finally:
        sess.close()
        engine.dispose()
@pytest.mark.asyncio
async def test_apple_token_response_unreadable_json_returns_503(monkeypatch):
    """#15370: unreadable / non-object Apple auth token reply answers 503."""
    import json
    from cryptography.fernet import Fernet
    from fastapi import HTTPException

    monkeypatch.setenv("APPLE_GRANT_ENCRYPTION_KEY", Fernet.generate_key().decode())

    class _NonJsonResp:
        def json(self):
            raise json.JSONDecodeError("Expecting value", "<html>bad gateway</html>", 0)

    monkeypatch.setattr(grants, "_post", AsyncMock(return_value=_NonJsonResp()))
    with pytest.raises(HTTPException) as exc_non_json:
        await grants.capture(
            "auth-code",
            "com.bainluck.Bain-Luck",
            subject="apple-sub-1",
            email="u@x.invalid",
        )
    assert exc_non_json.value.status_code == 503
    assert "Apple is unavailable" in str(exc_non_json.value.detail)

    class _ListJsonResp:
        def json(self):
            return ["unexpected"]

    monkeypatch.setattr(grants, "_post", AsyncMock(return_value=_ListJsonResp()))
    with pytest.raises(HTTPException) as exc_non_dict:
        await grants.capture(
            "auth-code",
            "com.bainluck.Bain-Luck",
            subject="apple-sub-1",
            email="u@x.invalid",
        )
    assert exc_non_dict.value.status_code == 503
    assert "Apple is unavailable" in str(exc_non_dict.value.detail)
