"""Sign in with Apple grants belonging to this app (#15370, 749: A).

No provider response, secret key, private key, or raw token is ever logged.
Reads four owner-configured environment variables when live:
  - APPLE_GRANT_ENCRYPTION_KEY
  - APPLE_TEAM_ID
  - APPLE_KEY_ID
  - APPLE_SIGNING_PRIVATE_KEY
"""

import asyncio
import json
import os
import time

import httpx
import jwt
from cryptography.fernet import Fernet
from fastapi import HTTPException

from app.services import firebase_auth

APPLE = "https://appleid.apple.com"

REQUIRED_ENV_SETTINGS = (
    "APPLE_GRANT_ENCRYPTION_KEY",
    "APPLE_TEAM_ID",
    "APPLE_KEY_ID",
    "APPLE_SIGNING_PRIVATE_KEY",
)


class AppleGrantNotConfiguredError(RuntimeError):
    """Raised when owner-managed Apple grant credentials are missing or invalid."""


def is_configured() -> bool:
    """Return True when all four server Apple-grant settings are present."""
    return all(bool(os.environ.get(name)) for name in REQUIRED_ENV_SETTINGS)


def _cipher() -> Fernet:
    key = os.environ.get("APPLE_GRANT_ENCRYPTION_KEY")
    if not key:
        raise AppleGrantNotConfiguredError("APPLE_GRANT_ENCRYPTION_KEY is not configured")
    try:
        return Fernet(key.encode())
    except ValueError:
        raise AppleGrantNotConfiguredError("APPLE_GRANT_ENCRYPTION_KEY is invalid") from None


def _client_secret(client_id: str) -> str:
    team_id = os.environ.get("APPLE_TEAM_ID")
    key_id = os.environ.get("APPLE_KEY_ID")
    private_key = os.environ.get("APPLE_SIGNING_PRIVATE_KEY")
    if not team_id or not key_id or not private_key:
        raise AppleGrantNotConfiguredError("Apple signing credentials are not configured")
    now = int(time.time())
    return jwt.encode(
        {
            "iss": team_id,
            "iat": now,
            "exp": now + 300,
            "aud": APPLE,
            "sub": client_id,
        },
        private_key.replace("\\n", "\n"),
        algorithm="ES256",
        headers={"kid": key_id},
    )


async def _post(endpoint: str, client_id: str, fields: dict[str, str]) -> httpx.Response:
    try:
        secret = _client_secret(client_id)
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.post(
                f"{APPLE}/auth/{endpoint}",
                data={
                    "client_id": client_id,
                    "client_secret": secret,
                    **fields,
                },
            )
        if endpoint == "token" and response.status_code == 400:
            payload = response.json()
            if payload.get("error") == "invalid_grant":
                raise HTTPException(409, "apple_authorization_required")
        response.raise_for_status()
        return response
    except HTTPException:
        raise
    except AppleGrantNotConfiguredError:
        raise
    except (httpx.HTTPError, KeyError, ValueError, jwt.PyJWTError):
        raise HTTPException(503, "Apple is unavailable. Try again.") from None


async def capture(
    code: str,
    client_id: str,
    *,
    subject: str | None,
    email: str | None,
) -> str:
    """Exchange an authorization code and bind it to the authenticated account."""
    cipher = _cipher()
    try:
        response = await _post(
            "token",
            client_id,
            {"grant_type": "authorization_code", "code": code},
        )
    except AppleGrantNotConfiguredError:
        raise
    try:
        data = response.json()
    except Exception:
        raise HTTPException(503, "Apple is unavailable. Try again.") from None
    if not isinstance(data, dict):
        raise HTTPException(503, "Apple is unavailable. Try again.")
    try:
        claims = await asyncio.to_thread(
            firebase_auth.verify_apple_id_token,
            data.get("id_token", ""),
            client_id,
            raise_on_jwks_error=True,
        )
    except firebase_auth.AppleSigningKeysUnavailableError:
        raise HTTPException(503, "Apple is unavailable. Try again.") from None
    if not claims or not claims.get("sub"):
        raise HTTPException(403, "Apple could not confirm this account.")
    if subject:
        matches = claims["sub"] == subject
    else:
        # Older native accounts did not retain the Apple subject. The verified email
        # in Apple's signed response must match our existing account, relay included.
        verified = claims.get("email_verified") in (True, "true")
        matches = (
            verified
            and bool(email)
            and (claims.get("email") or "").casefold() == email.casefold()
        )
    if not matches:
        raise HTTPException(403, "Use the Apple account you used with Bain Luck.")
    token = data.get("refresh_token")
    if not token:
        raise HTTPException(503, "Apple did not return a token. Try again.")
    return cipher.encrypt(json.dumps([client_id, token]).encode()).decode()


async def revoke(encrypted_grant: str) -> None:
    """Decrypt a stored refresh grant and revoke it at Apple."""
    client_id, token = json.loads(_cipher().decrypt(encrypted_grant.encode()))
    await _post("revoke", client_id, {"token": token, "token_type_hint": "refresh_token"})


def delete_firebase_user(uid: str) -> None:
    """Delete the account's Firebase Auth identity; idempotent when already gone."""
    from firebase_admin import auth

    if not firebase_auth._init_firebase():
        raise RuntimeError("Firebase Admin is unavailable")
    try:
        auth.delete_user(uid)
    except auth.UserNotFoundError:
        # A prior attempt may have succeeded before its transaction committed.
        return
