"""
Firebase Auth initialization and token verification.

Initializes Firebase Admin SDK for verifying ID tokens from the frontend.
Auth is optional — if Firebase is not configured, all auth-dependent
endpoints return 401 and the app works in anonymous-only mode.
"""

import json
import logging
import os
from typing import List, Optional, Union

logger = logging.getLogger(__name__)

_firebase_initialized = False


def _init_firebase() -> bool:
    """Initialize Firebase Admin SDK. Returns True if successful."""
    global _firebase_initialized
    if _firebase_initialized:
        return True

    try:
        import firebase_admin
        from firebase_admin import credentials

        # Option 1: Full service account JSON from env var
        sa_json = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON")
        if sa_json:
            cred = credentials.Certificate(json.loads(sa_json))
            firebase_admin.initialize_app(cred)
            _firebase_initialized = True
            logger.info("Firebase Admin SDK initialized with service account")
            return True

        # Option 2: Just the project ID (sufficient for token verification)
        project_id = os.getenv("FIREBASE_PROJECT_ID")
        if project_id:
            # Use Application Default Credentials or no credentials
            # verify_id_token only needs the project ID to check the audience claim
            firebase_admin.initialize_app(options={"projectId": project_id})
            _firebase_initialized = True
            logger.info(f"Firebase Admin SDK initialized with project ID: {project_id}")
            return True

        logger.info("Firebase not configured — auth endpoints will return 401")
        return False

    except Exception as e:
        logger.error(f"Failed to initialize Firebase Admin SDK: {e}")
        return False


def verify_id_token(id_token: str, allow_session_token: bool = True) -> Optional[dict]:
    """
    Verify a Firebase ID token and return the decoded claims.

    Also accepts backend-issued session tokens (for Safari ITP fallback) when
    ``allow_session_token`` is True (the default, used by the Bearer-auth
    ``get_current_user`` path).

    SECURITY (Queue #255 Item 1): sign-in / user-creation paths pass
    ``allow_session_token=False`` so a backend-issued session token can NEVER
    enter a create path. A backend session token is a stateless 30-day JWT with
    no server-side revocation; if it were accepted at ``/api/auth/google`` it
    would let an old token from a since-deleted account re-create (resurrect)
    that account, defeating account deletion. Only a genuine provider-issued
    (Firebase) ID token may mint/refresh a User row.

    Returns None if verification fails or Firebase is not configured.
    Claims include: uid, email, name, picture, email_verified, etc.
    """
    if not _init_firebase():
        return None

    # Try Firebase ID token first
    try:
        from firebase_admin import auth

        if allow_session_token:
            return auth.verify_id_token(id_token)
        return auth.verify_id_token(id_token, check_revoked=True)
    except Exception:
        pass  # Fall through to session token check

    # Try backend-issued session token (Safari ITP fallback) — never on
    # user-creation paths (allow_session_token=False).
    if allow_session_token:
        session_claims = verify_session_token(id_token)
        if session_claims:
            logger.debug(f"Verified backend session token for uid={session_claims.get('uid')}")
            return session_claims

    logger.warning("Token verification failed: neither Firebase ID token nor backend session token")
    return None


def get_or_create_firebase_user(email: str, display_name: Optional[str] = None, photo_url: Optional[str] = None) -> Optional[str]:
    """
    Look up a Firebase user by email, or create one if not found.
    Returns the Firebase UID, or None if Firebase is not configured.
    """
    if not _init_firebase():
        return None

    try:
        from firebase_admin import auth

        try:
            user_record = auth.get_user_by_email(email)
            return user_record.uid
        except auth.UserNotFoundError:
            user_record = auth.create_user(
                email=email,
                display_name=display_name,
                photo_url=photo_url,
            )
            logger.info(f"Created Firebase user: {user_record.uid}")
            return user_record.uid
    except Exception as e:
        logger.warning(f"Failed to get/create Firebase user: {e}")
        return None


def create_custom_token(uid: str) -> Optional[str]:
    """
    Create a Firebase custom token for the given UID.
    Requires Firebase Admin SDK initialized with a service account.
    Returns None if not available.
    """
    if not _init_firebase():
        return None

    try:
        from firebase_admin import auth

        custom_token = auth.create_custom_token(uid)
        # create_custom_token returns bytes in some SDK versions
        if isinstance(custom_token, bytes):
            return custom_token.decode("utf-8")
        return custom_token
    except Exception as e:
        logger.warning(f"Failed to create custom token: {e}")
        return None


DEFAULT_SESSION_TOKEN_TTL_SECONDS = 2592000  # 30 days


def _session_token_ttl_seconds() -> int:
    """TTL for backend-issued session tokens.

    Env-configurable via SESSION_TOKEN_TTL_SECONDS (Queue #252 Item 2b) so the
    30-day default can be dialed down without a deploy. Full jti + refresh-token
    rotation (#216) is the durable follow-up; until a refresh flow ships,
    shortening this logs Safari-ITP/Apple users out on expiry.
    """
    raw = os.getenv("SESSION_TOKEN_TTL_SECONDS", "").strip()
    if raw:
        try:
            parsed = int(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            logger.warning("Invalid SESSION_TOKEN_TTL_SECONDS=%r; using default", raw)
    return DEFAULT_SESSION_TOKEN_TTL_SECONDS


def create_session_token(uid: str, email: Optional[str] = None,
                         name: Optional[str] = None,
                         picture: Optional[str] = None,
                         ttl_seconds: Optional[int] = None) -> Optional[str]:
    """
    Create a backend-signed session token for Safari ITP fallback.

    When Safari blocks identitytoolkit.googleapis.com entirely, neither
    signInWithCredential nor signInWithCustomToken works. This token
    serves as a direct-use Bearer token that our verify_id_token() can
    validate alongside normal Firebase ID tokens.

    Uses PyJWT with HS256 signed by a hash of the service account key.
    ``ttl_seconds`` defaults to the env-configurable session TTL.
    """
    import hashlib
    import time

    signing_key = _get_session_signing_key()
    if not signing_key:
        return None

    if ttl_seconds is None:
        ttl_seconds = _session_token_ttl_seconds()

    try:
        import jwt  # PyJWT

        now = int(time.time())
        payload = {
            "uid": uid,
            "email": email,
            "name": name,
            "picture": picture,
            "iss": "bainluck-backend",
            "iat": now,
            "exp": now + ttl_seconds,
        }
        return jwt.encode(payload, signing_key, algorithm="HS256")
    except Exception as e:
        logger.warning(f"Failed to create session token: {e}")
        return None


def verify_session_token(token: str) -> Optional[dict]:
    """
    Verify a backend-issued session token.
    Returns claims dict (uid, email, name, picture) or None.
    """
    signing_key = _get_session_signing_key()
    if not signing_key:
        return None

    try:
        import jwt  # PyJWT

        payload = jwt.decode(token, signing_key, algorithms=["HS256"],
                             options={"require": ["uid", "exp", "iss"]})
        if payload.get("iss") != "bainluck-backend":
            return None
        return payload
    except Exception:
        return None


def _get_session_signing_key() -> Optional[str]:
    """
    Derive a signing key for session tokens.
    Uses ADMIN_SECRET if available, otherwise derives from service account.
    """
    import hashlib

    # Prefer ADMIN_SECRET (simple, already exists)
    admin_secret = os.getenv("ADMIN_SECRET")
    if admin_secret:
        return hashlib.sha256(f"bainluck-session:{admin_secret}".encode()).hexdigest()

    # Fallback: derive from service account JSON
    sa_json = os.getenv("FIREBASE_SERVICE_ACCOUNT_JSON")
    if sa_json:
        return hashlib.sha256(f"bainluck-session:{sa_json[:64]}".encode()).hexdigest()

    return None


def is_configured() -> bool:
    """Check if Firebase Auth is configured and initialized."""
    return _init_firebase()


# --- Apple Sign-In JWT verification ---

_apple_jwks_client = None


class AppleSigningKeysUnavailableError(RuntimeError):
    """Raised when Apple's JWKS signing keys cannot be fetched."""


def verify_apple_id_token(
    id_token: str,
    client_id: Union[str, List[str]],
    *,
    raise_on_jwks_error: bool = False,
) -> Optional[dict]:
    """
    Verify an Apple id_token JWT against Apple's JWKS endpoint.

    Apple Sign-In issues RS256-signed JWTs. We verify them by fetching
    Apple's public keys from their JWKS endpoint and validating the
    signature, audience (our Services ID or iOS bundle ID), and issuer.

    Args:
        id_token: The Apple-issued JWT to verify.
        client_id: A single audience string or list of valid audience strings.
                   PyJWT accepts both forms for the ``audience`` parameter.

    Returns decoded claims dict (sub, email, etc.) or None on failure.
    """
    global _apple_jwks_client
    from urllib.error import URLError
    import jwt as pyjwt

    try:
        if _apple_jwks_client is None:
            _apple_jwks_client = pyjwt.PyJWKClient(
                "https://appleid.apple.com/auth/keys", cache_keys=True
            )

        try:
            signing_key = _apple_jwks_client.get_signing_key_from_jwt(id_token)
        except (pyjwt.PyJWKClientConnectionError, URLError, TimeoutError, OSError) as e:
            logger.warning(f"Apple signing keys fetch failed: {e}")
            if raise_on_jwks_error:
                raise AppleSigningKeysUnavailableError(str(e)) from e
            return None

        decoded = pyjwt.decode(
            id_token,
            signing_key.key,
            algorithms=["RS256"],
            audience=client_id,
            issuer="https://appleid.apple.com",
        )
        return decoded
    except AppleSigningKeysUnavailableError:
        raise
    except Exception as e:
        logger.warning(f"Apple id_token verification failed: {e}")
        return None
