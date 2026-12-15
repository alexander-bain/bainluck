"""Account deletion with real database transactions and offline identity providers (#15370)."""

from datetime import datetime, timezone
import os
from unittest.mock import AsyncMock, Mock
from uuid import uuid4

from fastapi import HTTPException
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.models.models import Base, DurableStateSnapshot, RankingGrade, User
from app.routes import auth as routes

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def sessions():
    url = os.environ.get("SEARCH_TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires the disposable integration database")
    engine = create_async_engine(url)
    models = [User, RankingGrade, DurableStateSnapshot]
    models += [m for m, _ in routes._ACCOUNT_OWNED_ROWS]
    models += [m for m, _, _ in routes._ACCOUNT_DEIDENTIFIED_ROWS]
    tables = {m.__table__ for m in models}
    pending = list(tables)
    while pending:
        for fk in pending.pop().foreign_keys:
            parent = fk.column.table
            if parent not in tables:
                tables.add(parent)
                pending.append(parent)
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all, tables=list(tables), checkfirst=True
        )
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def new_account(session, apple=None):
    user = User(
        firebase_uid=uuid4().hex,
        email="example" + uuid4().hex + "@example.invalid",
    )
    user.apple_linked = apple
    if apple:
        user.apple_subject = "player-one"
    session.add(user)
    await session.commit()
    return user


async def test_deletion_removes_firebase_identity(sessions, monkeypatch):
    from firebase_admin import auth

    from app.services import firebase_auth

    monkeypatch.setattr(firebase_auth, "_init_firebase", lambda: True)
    delete_user = Mock()
    monkeypatch.setattr(auth, "delete_user", delete_user)
    async with sessions() as db:
        user = await new_account(db, apple=False)
        uid = user.firebase_uid
        assert await routes.delete_account(user=user, db=db) == {"status": "deleted"}
        await db.commit()
        delete_user.assert_called_once_with(uid)
        assert await db.scalar(select(User.id).where(User.firebase_uid == uid)) is None


async def test_apple_failure_keeps_grant_and_retry_resumes_after_provider_loss(
    sessions, monkeypatch
):
    from firebase_admin import auth

    from app.services import apple_account_grant as grants, firebase_auth

    revoke = AsyncMock(side_effect=[TimeoutError(), None])
    monkeypatch.setattr(grants, "revoke", revoke)
    monkeypatch.setattr(firebase_auth, "_init_firebase", lambda: True)
    firebase = Mock(side_effect=[TimeoutError(), auth.UserNotFoundError("already removed")])
    monkeypatch.setattr(auth, "delete_user", firebase)

    async with sessions() as db:
        user = await new_account(db, apple=True)
        uid = user.firebase_uid
        user.apple_grants = {"native": "sealed-fixture"}
        await db.commit()
        with pytest.raises(HTTPException, match="deletion_pending"):
            await routes.delete_account(user=user, db=db)
        firebase.assert_not_called()

    async with sessions() as db:
        user = await db.scalar(select(User).where(User.firebase_uid == uid))
        assert user.deletion_retry_at and user.apple_grants
        with pytest.raises(HTTPException, match="deletion_pending"):
            await routes.delete_account(user=user, db=db)
    async with sessions() as db:
        user = await db.scalar(select(User).where(User.firebase_uid == uid))
        assert user.deletion_retry_at and not user.apple_grants
        await routes.finish_deletion(db, user.id)
        assert await db.scalar(select(User.id).where(User.firebase_uid == uid)) is None
        # A valid session that lost its success reply receives the same result.
        assert await routes.retryable_deletion(routes.DeletionRequest(), uid, db) == {
            "status": "deleted"
        }
    assert revoke.await_count == 2
    assert firebase.call_count == 2


@pytest.mark.parametrize("known", [None, True])
async def test_missing_grant_offers_reauth_and_allows_manual_legacy_cleanup(
    sessions, monkeypatch, known
):
    from app.services import apple_account_grant as grants

    firebase = Mock()
    monkeypatch.setattr(grants, "delete_firebase_user", firebase)
    async with sessions() as db:
        user = await new_account(db, apple=known)
        with pytest.raises(HTTPException, match="apple_authorization_required"):
            await routes.retryable_deletion(
                routes.DeletionRequest(), user.firebase_uid, db
            )
        firebase.assert_not_called()
        assert user.deletion_retry_at is None
        result = await routes.delete_account(
            user=user,
            db=db,
            body=routes.DeletionRequest(manual_if_missing=True),
        )
        assert result == {"status": "deleted"}
        firebase.assert_called_once()


async def test_code_is_bound_to_account_and_encrypted_before_revoke(
    sessions, monkeypatch
):
    from cryptography.fernet import Fernet

    from app.services import apple_account_grant as grants

    monkeypatch.setenv("APPLE_GRANT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    monkeypatch.setenv("APPLE_BUNDLE_ID", "unit.test")
    response = Mock()
    response.json.return_value = {
        "id_token": "signed-fixture",
        "refresh_token": "example-refresh",
    }
    post = AsyncMock(return_value=response)
    monkeypatch.setattr(grants, "_post", post)
    firebase = Mock()
    monkeypatch.setattr(grants, "delete_firebase_user", firebase)
    async with sessions() as db:
        user = await new_account(db, apple=True)
        request = routes.DeletionRequest(authorization_code="fresh-code")
        verifier = Mock(
            return_value={
                "sub": "a-different-player",
                "email": user.email,
                "email_verified": True,
            }
        )
        monkeypatch.setattr(grants.firebase_auth, "verify_apple_id_token", verifier)
        with pytest.raises(HTTPException) as error:
            await routes.delete_account(user=user, db=db, body=request)
        assert error.value.status_code == 403
        assert not user.deletion_retry_at
        firebase.assert_not_called()
        verifier.assert_called_with(
            "signed-fixture", "unit.test", raise_on_jwks_error=True
        )
        verifier.return_value = {"sub": "player-one"}
        assert await routes.delete_account(user=user, db=db, body=request) == {
            "status": "deleted"
        }
        post.assert_awaited_with(
            "revoke",
            "unit.test",
            {"token": "example-refresh", "token_type_hint": "refresh_token"},
        )


async def test_legacy_binding_requires_verified_email(monkeypatch):
    from cryptography.fernet import Fernet

    from app.services import apple_account_grant as grants

    monkeypatch.setenv("APPLE_GRANT_ENCRYPTION_KEY", Fernet.generate_key().decode())
    response = Mock()
    response.json.return_value = {
        "refresh_token": "example-refresh",
        "id_token": "signed-fixture",
    }
    monkeypatch.setattr(grants, "_post", AsyncMock(return_value=response))
    verifier = Mock()
    monkeypatch.setattr(grants.firebase_auth, "verify_apple_id_token", verifier)
    for verified, mail in [(False, "same"), (True, "different")]:
        verifier.return_value = {
            "sub": "apple-user",
            "email_verified": verified,
            "email": mail,
        }
        with pytest.raises(HTTPException) as error:
            await grants.capture("fresh", "native", subject=None, email="same")
        assert error.value.status_code == 403
    verifier.return_value = {
        "sub": "apple-user",
        "email_verified": "true",
        "email": "same",
    }
    encrypted = await grants.capture("fresh", "native", subject=None, email="same")
    assert "example-refresh" not in encrypted
    assert "apple-user" not in encrypted


async def test_concurrent_requests_remove_one_identity(sessions, monkeypatch):
    import asyncio

    from app.services import apple_account_grant as grants

    firebase = Mock()
    monkeypatch.setattr(grants, "delete_firebase_user", firebase)
    async with sessions() as db:
        uid = (await new_account(db, apple=False)).firebase_uid

    async def delete():
        async with sessions() as db:
            return await routes.retryable_deletion(routes.DeletionRequest(), uid, db)

    assert await asyncio.gather(delete(), delete()) == [{"status": "deleted"}] * 2
    firebase.assert_called_once_with(uid)


async def test_apple_rest_requests_use_the_matching_client_and_form_fields(monkeypatch):
    from urllib.parse import parse_qs

    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    import httpx
    import jwt

    from app.services import apple_account_grant as grants

    signing_key = ec.generate_private_key(ec.SECP256R1())
    monkeypatch.setenv("APPLE_TEAM_ID", "test-team")
    monkeypatch.setenv("APPLE_KEY_ID", "test-key-id")
    monkeypatch.setenv(
        "APPLE_SIGNING_PRIVATE_KEY",
        signing_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode(),
    )

    requests = []

    def handle(request):
        form = parse_qs(request.content.decode())
        claims = jwt.decode(
            form["client_secret"][0],
            signing_key.public_key(),
            algorithms=["ES256"],
            audience=grants.APPLE,
        )
        assert form["client_id"] == ["native"] and claims["sub"] == "native"
        assert claims["iss"] == "test-team"
        requests.append((request.url.path, form))
        return httpx.Response(200, json={})

    client_type = httpx.AsyncClient
    monkeypatch.setattr(
        grants.httpx,
        "AsyncClient",
        lambda **kwargs: client_type(transport=httpx.MockTransport(handle), **kwargs),
    )
    await grants._post(
        "token", "native", {"grant_type": "authorization_code", "code": "fresh"}
    )
    await grants._post(
        "revoke", "native", {"token_type_hint": "refresh_token", "token": "stored"}
    )
    assert [path for path, _ in requests] == ["/auth/token", "/auth/revoke"]
    assert requests[0][1]["code"] == ["fresh"]
    assert requests[1][1]["token"] == ["stored"]


async def test_old_client_without_an_apple_grant_can_still_delete(
    sessions, monkeypatch
):
    from app.services import apple_account_grant as grants

    firebase = Mock()
    monkeypatch.setattr(grants, "delete_firebase_user", firebase)
    async with sessions() as db:
        user = await new_account(db)
        uid = user.firebase_uid
        result = await routes.delete_account(user=user, db=db)
        assert result["status"] == "deleted"
        assert result["apple_access_help"].startswith("https://support.apple.com/")
        assert await db.scalar(select(User.id).where(User.firebase_uid == uid)) is None
        firebase.assert_called_once_with(uid)


async def test_native_signin_keeps_grant_for_later_deletion(sessions, monkeypatch):
    from app.services import apple_account_grant as grants, firebase_auth

    uid = uuid4().hex
    monkeypatch.setenv("APPLE_SERVICES_ID", "test-web")
    monkeypatch.setenv("APPLE_BUNDLE_ID", "test-native")
    claims = {"sub": uid, "aud": "test-native", "email": uid + "@example.invalid"}
    monkeypatch.setattr(routes, "verify_apple_id_token", lambda token, audiences: claims)
    monkeypatch.setattr(routes, "get_or_create_firebase_user", lambda *args: uid)
    monkeypatch.setattr(routes, "create_custom_token", lambda user_id: "custom-fixture")
    monkeypatch.setattr(
        firebase_auth, "create_session_token", lambda **kwargs: "session-fixture"
    )
    capture = AsyncMock(return_value="sealed-grant")
    monkeypatch.setattr(grants, "capture", capture)
    async with sessions() as db:
        await routes.apple_sign_in(
            routes.AppleAuthRequest(
                id_token="signed-fixture", authorization_code="new-code"
            ),
            db,
        )
        await db.commit()
    async with sessions() as db:
        user = await db.scalar(select(User).where(User.firebase_uid == uid))
        assert user.apple_subject == uid and user.apple_linked
        assert user.apple_grants == {"test-native": "sealed-grant"}
        capture.assert_awaited_once_with(
            "new-code", "test-native", subject=uid, email=None
        )


async def test_worker_completes_pending_request_without_the_original_session(
    sessions, monkeypatch
):
    from app.services import apple_account_grant as grants
    from app.tasks import base

    removed = Mock()
    monkeypatch.setattr(grants, "delete_firebase_user", removed)
    monkeypatch.setattr(base, "get_task_session", sessions)
    async with sessions() as db:
        user = await new_account(db, apple=False)
        uid = user.firebase_uid
        user.deletion_retry_at = datetime.now(timezone.utc)
        await db.commit()
    await routes.retry_pending_deletions()
    async with sessions() as db:
        assert await db.scalar(select(User.id).where(User.firebase_uid == uid)) is None
    removed.assert_called_once_with(uid)
