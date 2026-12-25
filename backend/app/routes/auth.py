"""
Authentication routes.

Handles Firebase ID token verification, user creation/lookup,
and profile management.
"""

import asyncio
from datetime import datetime, timedelta, timezone
import logging
import os
import secrets
from typing import Any, Optional

from fastapi import APIRouter, Body, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import bindparam, case, delete as sa_delete, func, select, update as sa_update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.dependencies.auth import get_current_user, get_deletion_uid
from app.routes import friends_round
from app.services import (
    apple_account_grant,
    friends_round_service,
    probability_radar_service,
    taste_arena_service,
)
from app.services.apple_account_grant import AppleGrantNotConfiguredError
from app.models.activitykit import ActivityKitRegistration
from app.models.push_device import PushDevice
from app.models.models import (
    BugReport,
    DeviceToken,
    DiscoverInteraction,
    DurableStateSnapshot,
    GuessCardUserRating,
    GuessGroupEntry,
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
from app.services.database import get_db, get_db_rw
from app.services.firebase_auth import verify_id_token, is_configured, get_or_create_firebase_user, create_custom_token, verify_apple_id_token

logger = logging.getLogger(__name__)

router = APIRouter()
# A labeled invite link is a way in, so what it opens is mounted here (#16556).
router.include_router(friends_round.router)


# --- Account deletion: what "and all associated data" means ---------------
#
# Every column in the schema that points at ``users.id`` appears in exactly one
# of the two lists below, and `test_account_deletion_678.py` fails if a new one
# is added to the models without being placed here. That guard is the point:
# the failure mode this endpoint had is silent — a table nobody remembered
# either blocks the delete with a foreign key or keeps a person's rows after
# their account is gone.

#: Rows that ARE the user's own data. Ordered children-first so the foreign
#: keys that have no ON DELETE CASCADE (user_favorites, device_tokens,
#: oscars_pool_members) are gone before the user row is removed.
_ACCOUNT_OWNED_ROWS = [
    # Account-owned push credentials; delivery state cascades from this identity.
    (ActivityKitRegistration, ActivityKitRegistration.user_id),
    (UserPreference, UserPreference.user_id),
    (UserPin, UserPin.user_id),
    (UserFavorite, UserFavorite.user_id),
    (DeviceToken, DeviceToken.user_id),
    # 177-A: a signed-in phone's pins and push tokens; its phone-owned
    # ActivityKit registrations cascade from the row.
    (PushDevice, PushDevice.user_id),
    (OscarsPoolMember, OscarsPoolMember.user_id),
    (UserPrediction, UserPrediction.user_id),
    (UserSeenMarket, UserSeenMarket.user_id),
    (DiscoverInteraction, DiscoverInteraction.user_id),
    # 581: C / 588: A — signed-in per-card/roast rating rows; aggregate totals remain in guess_card_ratings.
    (GuessCardUserRating, GuessCardUserRating.user_id),
    # 609: A (#14564) — signed-in daily return forecasts and settlement rows.
    (GuessReturnUserForecast, GuessReturnUserForecast.user_id),
    # #15024 (688) — signed-in per-card answers and finished games (children first).
    (GuessUserAnswer, GuessUserAnswer.user_id),
    (GuessUserGame, GuessUserGame.user_id),
]

#: Rows that belong to something other than the account and would damage
#: another user or Alex's operational record if they vanished — a challenge
#: other people joined, a filed bug, the search-quality corpus. The row stays;
#: every field that identifies the person is blanked.
#:
#: "Identifies the person" is wider than ``user_id``, and getting that wrong is
#: how a row survives de-identification still pointing at someone:
#:
#: * ``bug_reports.user_email`` is the profile address copied out at submission
#:   time — a direct identifier that clearing ``user_id`` leaves untouched;
#: * ``session_id`` (``creator_session_id`` on a challenge) is the device's
#:   persistent anonymous identity, which the app stores in `UserDefaults` and
#:   reuses forever. Left in place it re-links these rows to the installation
#:   AND to everything that installation does next. The client rotates its
#:   session identity on a successful deletion for the same reason; both halves
#:   are needed, because this one cannot reach rows the account never owned.
#:
#: ``prediction_challenges.friend_session_id`` is deliberately NOT blanked: it
#: identifies the OTHER participant, and erasing it would delete a third
#: party's data in the name of protecting this one.
_ACCOUNT_DEIDENTIFIED_ROWS = [
    (
        PredictionChallenge,
        PredictionChallenge.creator_user_id,
        {"creator_user_id": None, "creator_session_id": None},
    ),
    (
        BugReport,
        BugReport.user_id,
        {"user_id": None, "user_email": None, "session_id": None},
    ),
    (SearchQueryLog, SearchQueryLog.user_id, {"user_id": None, "session_id": None}),
]


# --- Request/Response schemas ---

class GoogleAuthRequest(BaseModel):
    """Request body for Google sign-in."""
    id_token: str


class GoogleAccessTokenRequest(BaseModel):
    """Request body for Google access token exchange."""
    access_token: str


class AppleAuthRequest(BaseModel):
    """Request body for Apple Sign-In."""
    id_token: str              # Apple-issued JWT
    authorization_code: Optional[str] = None
    first_name: Optional[str] = None  # Only sent on first authorization
    last_name: Optional[str] = None   # Only sent on first authorization


class DeletionRequest(BaseModel):
    """Request body for account deletion with optional Apple authorization code."""
    authorization_code: Optional[str] = None
    manual_if_missing: bool = False


class UserProfileResponse(BaseModel):
    """User profile returned to frontend."""
    id: int
    email: Optional[str]
    display_name: Optional[str]
    photo_url: Optional[str]
    onboarding_completed: bool
    created_at: str

    class Config:
        from_attributes = True


class UpdateProfileRequest(BaseModel):
    """Request body for profile updates."""
    display_name: Optional[str] = None


# --- Google access-token audience validation (Queue 282 / C78) ---
#
# The confused-deputy fix. Google's userinfo endpoint accepts an access token
# minted for ANY Google OAuth client, so verifying a token with userinfo alone
# lets a token issued to a third party's app mint a Bain Luck session. Before any
# Firebase/DB/token side effect we introspect the token server-side (tokeninfo,
# which — unlike userinfo — returns the client binding aud/azp) and require the
# audience to belong to one of our own OAuth clients.
#
# Preferred source of truth is the server-owned GOOGLE_OAUTH_CLIENT_IDS allowlist
# (comma-separated web + iOS client IDs). When that is unset we fall back to a
# deploy-safe default: accept only client IDs from our own Google Cloud project
# (the project-number prefix below, sourced from the committed
# ios/.../GoogleService-Info.plist CLIENT_ID). That still rejects every
# cross-project (confused-deputy) token while keeping sign-in working before the
# allowlist is configured. A request-supplied client ID is NEVER trusted.
_GOOGLE_PROJECT_CLIENT_PREFIX = "899260594814-"
_GOOGLE_CLIENT_ID_SUFFIX = ".apps.googleusercontent.com"
_GOOGLE_HTTP_TIMEOUT = 8.0  # seconds; bounds each Google introspection call


def _google_oauth_client_allowlist() -> set[str]:
    """Server-owned set of accepted Google OAuth client IDs (may be empty)."""
    raw = os.getenv("GOOGLE_OAUTH_CLIENT_IDS", "")
    return {part.strip() for part in raw.split(",") if part.strip()}


def _google_client_id_trusted(client_id: Optional[str]) -> bool:
    """True only when ``client_id`` is one of our own OAuth clients.

    Uses the explicit allowlist when configured; otherwise falls back to the
    same-project prefix default. Never accepts a missing/empty client id.
    """
    if not client_id or not isinstance(client_id, str):
        return False
    allowlist = _google_oauth_client_allowlist()
    if allowlist:
        return client_id in allowlist
    return client_id.startswith(_GOOGLE_PROJECT_CLIENT_PREFIX) and client_id.endswith(
        _GOOGLE_CLIENT_ID_SUFFIX
    )


def _google_audience_ok(aud: Optional[str], azp: Optional[str]) -> bool:
    """Validate the introspected client binding.

    The token's audience (``aud``) must be one of our clients, and when the
    authorized party (``azp``) is present it must be one of ours too — an
    ``azp`` naming a different client is a mismatch even if ``aud`` is ours.
    """
    if not _google_client_id_trusted(aud):
        return False
    if azp and not _google_client_id_trusted(azp):
        return False
    return True


def _google_email_verified(userinfo: dict) -> bool:
    """Whether Google reports the profile email as verified.

    v3 userinfo returns ``email_verified`` as a bool; tolerate the string form.
    """
    val = userinfo.get("email_verified")
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in {"1", "true", "yes"}
    return False


# --- Provider profile fields are fitted to their own columns (#7047) ------
#
# A provider's profile strings are unbounded; ours are ``VARCHAR(n)``. On
# 2026-09-18 a real Google sign-in handed Postgres a 1,343-character
# googleusercontent avatar URL for a ``VARCHAR(512)`` column, the INSERT raised
# ``StringDataRightTruncation``, and the phone showed "Server error (500).
# Please try again." twice. An avatar is cosmetic; it must never be able to
# fail authentication.
#
# So every provider-controlled string is fitted to its column BEFORE it reaches
# the session, and the two kinds of field are fitted differently because the
# right answer differs:
#
# * A URL has no valid prefix. Truncating a signed googleusercontent URL
#   produces a broken image, so an oversize URL is DROPPED and the client falls
#   back to initials — a missing avatar, not a failed sign-in.
# * A display name does have a valid prefix, so an oversize one is truncated:
#   the reader keeps (most of) their own name on screen.
# * Identity is never shortened. A truncated email or uid is a DIFFERENT
#   account, so an oversize one is refused at the door instead of stored.
#
# The limits are read off the model, not typed here, so widening a column (the
# durable follow-up for the avatar, which needs a migration) relaxes these
# automatically and can never leave the two numbers disagreeing.
_DISPLAY_NAME_MAX = User.__table__.c.display_name.type.length
_PHOTO_URL_MAX = User.__table__.c.photo_url.type.length
_EMAIL_MAX = User.__table__.c.email.type.length
_FIREBASE_UID_MAX = User.__table__.c.firebase_uid.type.length


def _fit_display_name(name: Optional[str]) -> Optional[str]:
    """Truncate a provider display name to the column width."""
    if not name or _DISPLAY_NAME_MAX is None:
        return name
    return name[:_DISPLAY_NAME_MAX]


def _fit_photo_url(url: Optional[str]) -> Optional[str]:
    """Drop a provider photo URL that does not fit the column.

    A prefix of a URL is not a URL, so the only honest options are the whole
    thing or nothing.
    """
    if not url or _PHOTO_URL_MAX is None:
        return url
    if len(url) > _PHOTO_URL_MAX:
        logger.warning(
            "Profile photo URL dropped: %d chars exceeds the %d-char column",
            len(url),
            _PHOTO_URL_MAX,
        )
        return None
    return url


def _identity_fits(email: Optional[str], firebase_uid: Optional[str] = None) -> bool:
    """Whether the identity strings fit their columns without being shortened."""
    if email and _EMAIL_MAX is not None and len(email) > _EMAIL_MAX:
        return False
    if (
        firebase_uid
        and _FIREBASE_UID_MAX is not None
        and len(firebase_uid) > _FIREBASE_UID_MAX
    ):
        return False
    return True


def _reject_unstorable_identity(
    email: Optional[str], firebase_uid: Optional[str] = None
) -> None:
    """Refuse an identity we could only store by changing it."""
    if not _identity_fits(email, firebase_uid):
        logger.warning("Sign-in refused: identity does not fit the account columns")
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Account identity is too long to store",
        )


# --- Endpoints ---

@router.get("/status")
async def auth_status():
    """Check if authentication is configured."""
    providers = []
    if is_configured():
        providers.append("google")
    if os.getenv("APPLE_SERVICES_ID"):
        providers.append("apple")
    return {
        "auth_configured": is_configured(),
        "providers": providers,
    }


@router.get("/health")
async def auth_health():
    """Deep health check: verify Firebase SDK can actually create tokens."""
    from app.services.firebase_auth import _init_firebase, create_custom_token

    checks = {
        "firebase_init": False,
        "custom_token": False,
        "apple_configured": bool(os.getenv("APPLE_SERVICES_ID")),
        "apple_bundle_id": os.getenv("APPLE_BUNDLE_ID", "com.bainluck.Bain-Luck"),
    }

    try:
        checks["firebase_init"] = _init_firebase()
    except Exception as e:
        checks["firebase_init_error"] = str(e)

    if checks["firebase_init"]:
        token = create_custom_token("healthcheck-test-uid")
        checks["custom_token"] = token is not None
        if not token:
            checks["custom_token_error"] = "create_custom_token returned None"

    checks["healthy"] = checks["firebase_init"] and checks["custom_token"]
    return checks


@router.post("/google", response_model=UserProfileResponse)
async def google_sign_in(
    body: GoogleAuthRequest,
    db: AsyncSession = Depends(get_db_rw),
):
    """
    Verify a Firebase ID token from Google Sign-In and return the user profile.
    Creates a new user if this is the first sign-in.

    SECURITY (Queue #255 Item 1): ``allow_session_token=False`` so ONLY a genuine
    Firebase ID token reaches this create path. A backend-issued session token
    (Safari ITP fallback) must never mint/resurrect a User here — otherwise an old
    token from a since-deleted account could re-create it on the next sign-in.
    """
    claims = verify_id_token(body.id_token, allow_session_token=False)
    if not claims:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
        )

    firebase_uid = claims.get("uid")
    email = claims.get("email")
    # Fitted to their columns before any write — an oversize avatar URL or name
    # must not become a 500 on a working sign-in (#7047).
    name = _fit_display_name(claims.get("name"))
    picture = _fit_photo_url(claims.get("picture"))

    if not firebase_uid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Token missing uid claim",
        )

    _reject_unstorable_identity(email, firebase_uid)

    # Look up or create user
    result = await db.execute(
        select(User)
        .options(selectinload(User.preferences))
        .where(User.firebase_uid == firebase_uid)
        .with_for_update(of=User)
    )
    user = result.scalar_one_or_none()

    if user and user.deletion_retry_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account deletion is in progress.",
        )

    if user:
        # Update profile fields from Google on each sign-in
        if email:
            user.email = email
        if name and not user.display_name:
            user.display_name = name
        if picture:
            user.photo_url = picture
    else:
        # Create new user
        user = User(
            firebase_uid=firebase_uid,
            apple_linked=False,
            email=email,
            display_name=name,
            photo_url=picture,
        )
        db.add(user)
        await db.flush()  # Get the user.id
        await db.refresh(user)  # Load server_default values (created_at)

        # Create empty preferences
        prefs = UserPreference(user_id=user.id)
        db.add(prefs)
        user.preferences = prefs

    apple_ids = ((claims.get("firebase") or {}).get("identities") or {}).get("apple.com") or []
    if apple_ids:
        if user.apple_subject and user.apple_subject != apple_ids[0]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Apple account does not match.",
            )
        user.apple_subject = apple_ids[0]
        user.apple_linked = True

    onboarding_completed = bool(user.preferences and user.preferences.onboarding_completed)

    logger.info(f"User signed in: uid={firebase_uid}, email={email}")

    return UserProfileResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        photo_url=user.photo_url,
        onboarding_completed=onboarding_completed,
        created_at=user.created_at.isoformat(),
    )


@router.post("/google-access-token")
async def google_access_token_sign_in(
    body: GoogleAccessTokenRequest,
    db: AsyncSession = Depends(get_db_rw),
):
    """
    Exchange a Google access token for a Firebase custom token.

    This is a fallback for browsers where signInWithCredential fails
    (e.g., Safari with ITP blocking Identity Platform requests).

    Flow: verify access token with Google → get/create Firebase user →
    create custom token → frontend calls signInWithCustomToken.
    """
    import httpx

    access_token = body.access_token

    # === Step 1: introspect the access token audience BEFORE any side effect ===
    # (Queue 282 / C78 confused-deputy fix). tokeninfo returns the client binding
    # (aud/azp); userinfo does not. Reject a token that was not minted for one of
    # our own OAuth clients before touching Firebase, the database, or any token
    # mint. Never log the raw token or the introspection payload.
    try:
        async with httpx.AsyncClient(timeout=_GOOGLE_HTTP_TIMEOUT) as client:
            tok_resp = await client.get(
                "https://oauth2.googleapis.com/tokeninfo",
                params={"access_token": access_token},
            )
    except httpx.HTTPError:
        # Transport failure reaching Google — retryable, no side effect taken.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify Google token",
        )

    if tok_resp.status_code != 200:
        # Non-2xx from tokeninfo means the token is invalid/expired/revoked.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google access token",
        )

    try:
        tokeninfo = tok_resp.json()
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google access token",
        )

    if not isinstance(tokeninfo, dict) or tokeninfo.get("error") or tokeninfo.get(
        "error_description"
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google access token",
        )

    if not _google_audience_ok(tokeninfo.get("aud"), tokeninfo.get("azp")):
        # Do not leak the offending client id — just refuse the confused deputy.
        logger.warning(
            "Google access-token rejected: audience not in server allowlist"
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google token audience not recognized",
        )

    # === Step 2: fetch the profile and require a verified email ===
    try:
        async with httpx.AsyncClient(timeout=_GOOGLE_HTTP_TIMEOUT) as client:
            resp = await client.get(
                "https://www.googleapis.com/oauth2/v3/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except httpx.HTTPError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not verify Google token",
        )

    if resp.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google access token",
        )

    try:
        userinfo = resp.json()
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google access token",
        )
    if not isinstance(userinfo, dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google access token",
        )

    email = userinfo.get("email")
    # Fitted to their columns before Firebase, the token mint or the INSERT —
    # this is the path that 500'd on a 1,343-char avatar URL (#7047).
    name = _fit_display_name(userinfo.get("name"))
    picture = _fit_photo_url(userinfo.get("picture"))

    if not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Google token missing email",
        )

    # Email is account identity here — only trust Google's verified signal.
    if not _google_email_verified(userinfo):
        logger.warning("Google access-token rejected: email not verified")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Google email not verified",
        )

    # Identity is checked before Firebase so a token we could never store does
    # not mint a Firebase user on its way to failing (#7047).
    _reject_unstorable_identity(email)

    # Get or create Firebase user (uses email lookup to match existing accounts)
    firebase_uid = get_or_create_firebase_user(email, name, picture)
    if not firebase_uid:
        logger.error("Google auth: get_or_create_firebase_user returned None for email=%s", email)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Firebase not configured or user creation failed",
        )

    # Create custom token for frontend signInWithCustomToken
    custom_token = create_custom_token(firebase_uid)
    if not custom_token:
        logger.error("Google auth: create_custom_token returned None for uid=%s", firebase_uid)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create custom token (service account may not be configured)",
        )

    # Upsert user in our database
    result = await db.execute(
        select(User)
        .options(selectinload(User.preferences))
        .where(User.firebase_uid == firebase_uid)
        .with_for_update(of=User)
    )
    user = result.scalar_one_or_none()

    if user and user.deletion_retry_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account deletion is in progress.",
        )

    if user:
        if email:
            user.email = email
        if name and not user.display_name:
            user.display_name = name
        if picture:
            user.photo_url = picture
    else:
        user = User(
            firebase_uid=firebase_uid,
            apple_linked=False,
            email=email,
            display_name=name,
            photo_url=picture,
        )
        db.add(user)
        await db.flush()
        await db.refresh(user)  # Load server_default values (created_at)

        prefs = UserPreference(user_id=user.id)
        db.add(prefs)
        user.preferences = prefs

    onboarding_completed = bool(user.preferences and user.preferences.onboarding_completed)

    logger.info(f"Access token exchange: uid={firebase_uid}, email={email}, new_user={user.id is not None}")

    # Also create a backend session token for Safari ITP fallback.
    # When signInWithCustomToken also fails (because Safari blocks
    # identitytoolkit.googleapis.com entirely), the frontend needs a token
    # it can use directly for API calls without going through Firebase client SDK.
    from app.services.firebase_auth import create_session_token
    fallback_id_token = create_session_token(
        uid=firebase_uid, email=email, name=name, picture=picture
    )
    if not fallback_id_token:
        logger.error("Google auth: create_session_token returned None for uid=%s", firebase_uid)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create session token",
        )

    return {
        "custom_token": custom_token,
        "id_token": fallback_id_token,
        "uid": firebase_uid,
        "email": email,
        "name": name,
        "picture": picture,
        "expires_in": 2592000,
        "user": {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "photo_url": user.photo_url,
            "onboarding_completed": onboarding_completed,
            "created_at": user.created_at.isoformat() if user.created_at else None,
        },
    }


@router.post("/apple")
async def apple_sign_in(
    body: AppleAuthRequest,
    db: AsyncSession = Depends(get_db_rw),
):
    """
    Verify an Apple id_token and exchange for Firebase credentials.

    Flow: Apple JS SDK popup → id_token → verify against Apple JWKS →
    get/create Firebase user → create custom token + session token.

    Apple only sends the user's name on the FIRST authorization. After that,
    only `sub` and `email` are in the JWT. The frontend must pass
    first_name/last_name from the initial response.
    """
    apple_services_id = os.getenv("APPLE_SERVICES_ID")
    if not apple_services_id:
        raise HTTPException(
            status_code=status.HTTP_501_NOT_IMPLEMENTED,
            detail="Apple Sign-In not configured",
        )

    # Accept both web Services ID and iOS bundle ID as valid audiences
    apple_bundle_id = os.getenv("APPLE_BUNDLE_ID", "com.bainluck.Bain-Luck")
    valid_audiences = [apple_services_id, apple_bundle_id]

    # Verify the Apple id_token JWT
    logger.info("Apple auth: verifying id_token with audiences=%s", valid_audiences)
    claims = verify_apple_id_token(body.id_token, valid_audiences)
    if not claims:
        logger.warning("Apple auth: id_token verification failed for audiences=%s", valid_audiences)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired Apple id_token",
        )

    email = claims.get("email")
    apple_sub = claims.get("sub")

    if not email:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Apple token missing email claim",
        )

    # Build display name from first auth data (only available once), fitted to
    # its column — the name is request-supplied here, so it is unbounded (#7047).
    display_name = None
    if body.first_name or body.last_name:
        parts = [p for p in [body.first_name, body.last_name] if p]
        display_name = _fit_display_name(" ".join(parts)) if parts else None

    _reject_unstorable_identity(email)

    # Get or create Firebase user (uses email lookup to match existing accounts)
    logger.info("Apple auth: getting/creating Firebase user for email=%s", email)
    firebase_uid = get_or_create_firebase_user(email, display_name, None)
    if not firebase_uid:
        logger.error("Apple auth: get_or_create_firebase_user returned None for email=%s", email)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Firebase not configured or user creation failed",
        )

    # Create custom token for frontend signInWithCustomToken
    custom_token = create_custom_token(firebase_uid)
    if not custom_token:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create custom token (service account may not be configured)",
        )

    # Upsert user in our database
    result = await db.execute(
        select(User)
        .options(selectinload(User.preferences))
        .where(User.firebase_uid == firebase_uid)
        .with_for_update(of=User)
    )
    user = result.scalar_one_or_none()

    if user and user.deletion_retry_at:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Account deletion is in progress.",
        )

    if user:
        if email:
            user.email = email
        if display_name and not user.display_name:
            user.display_name = display_name
    else:
        user = User(
            firebase_uid=firebase_uid,
            apple_linked=False,
            email=email,
            display_name=display_name,
            photo_url=None,  # Apple doesn't provide profile photos
        )
        db.add(user)
        await db.flush()
        await db.refresh(user)  # Load server_default values (created_at)

        prefs = UserPreference(user_id=user.id)
        db.add(prefs)
        user.preferences = prefs

    if not apple_sub or (user.apple_subject and user.apple_subject != apple_sub):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Apple account does not match.",
        )
    user.apple_subject = apple_sub
    user.apple_linked = True
    if body.authorization_code:
        audience = claims.get("aud") or apple_bundle_id
        try:
            grant = await apple_account_grant.capture(
                body.authorization_code,
                audience,
                subject=apple_sub,
                email=None,
            )
            user.apple_grants = {**(user.apple_grants or {}), audience: grant}
        except AppleGrantNotConfiguredError:
            logger.warning(
                "Apple sign-in grant capture skipped: server Apple grant settings not configured"
            )

    onboarding_completed = bool(user.preferences and user.preferences.onboarding_completed)

    is_new = user.id is not None  # always true after flush, but log for tracing
    logger.info(f"Apple sign-in: uid={firebase_uid}, email={email}, apple_sub={apple_sub}, new_user={is_new}")

    # Create backend session token for Safari ITP fallback
    from app.services.firebase_auth import create_session_token
    fallback_id_token = create_session_token(
        uid=firebase_uid, email=email, name=display_name, picture=None
    )
    if not fallback_id_token:
        logger.error("Apple auth: create_session_token returned None for uid=%s", firebase_uid)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to create session token",
        )

    return {
        "custom_token": custom_token,
        "id_token": fallback_id_token,
        "uid": firebase_uid,
        "email": email,
        "name": display_name,
        "picture": None,
        "expires_in": 2592000,
        "user": {
            "id": user.id,
            "email": user.email,
            "display_name": user.display_name,
            "photo_url": user.photo_url,
            "onboarding_completed": onboarding_completed,
            "created_at": user.created_at.isoformat() if user.created_at else None,
        },
    }


@router.get("/me", response_model=UserProfileResponse)
async def get_profile(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Get the current user's profile."""
    # Load preferences relationship
    result = await db.execute(
        select(User)
        .options(selectinload(User.preferences))
        .where(User.id == user.id)
    )
    user = result.scalar_one()

    onboarding_completed = bool(user.preferences and user.preferences.onboarding_completed)

    return UserProfileResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        photo_url=user.photo_url,
        onboarding_completed=onboarding_completed,
        created_at=user.created_at.isoformat(),
    )


@router.patch("/me", response_model=UserProfileResponse)
async def update_profile(
    body: UpdateProfileRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_rw),
):
    """Update the current user's profile."""
    if body.display_name is not None:
        # Request-supplied and therefore unbounded; same column, same rule as
        # the sign-in paths (#7047).
        user.display_name = _fit_display_name(body.display_name)

    # Re-fetch with preferences
    result = await db.execute(
        select(User)
        .options(selectinload(User.preferences))
        .where(User.id == user.id)
    )
    user = result.scalar_one()

    onboarding_completed = bool(user.preferences and user.preferences.onboarding_completed)

    return UserProfileResponse(
        id=user.id,
        email=user.email,
        display_name=user.display_name,
        photo_url=user.photo_url,
        onboarding_completed=onboarding_completed,
        created_at=user.created_at.isoformat(),
    )


async def erase_account_rows(user: User, db: AsyncSession) -> dict[str, str]:
    """Permanently delete the user's owned rows, de-identify retained rows, and drop the user row.

    App Store Guideline 5.1.1(v): the account and the data associated with it
    must actually go, not be deactivated.

    This does NOT go through ``db.delete(user)``. ``User.favorites``,
    ``.preferences`` and ``.pins`` declare no delete cascade, so the ORM's
    delete cascade NULLs a NOT NULL ``user_id`` and the request 500s; and
    ``device_tokens`` / ``oscars_pool_members`` / ``prediction_challenges``
    hold a NO ACTION foreign key the ORM never sees, which blocks the DELETE at
    the database. Measured on real Postgres: an account carrying preferences, a
    pin or a device token — which is every signed-in iOS account — could not be
    deleted at all. Every row is therefore removed with Core, children first
    (gotcha #5), and the user row last.
    """
    from app.utils import cu_label_inbox as inbox

    user_id = user.id

    # 808: A (#15642) — hide board rows this account typed before its games are erased.
    board_entry_ids = [
        int(eid)
        for eid in (
            await db.execute(
                select(GuessUserGame.board_entry_id).where(
                    GuessUserGame.user_id == user_id,
                    GuessUserGame.board_entry_id.is_not(None),
                )
            )
        ).scalars().all()
    ]
    if board_entry_ids:
        hidden_days = [
            d.isoformat()
            for d in (
                await db.execute(
                    select(GuessGroupEntry.day_pt)
                    .where(
                        GuessGroupEntry.id.in_(board_entry_ids),
                        GuessGroupEntry.hidden_at.is_(None),
                    )
                    .distinct()
                )
            ).scalars().all()
            if d is not None
        ]
        now_utc = datetime.now(timezone.utc)
        await db.execute(
            sa_update(GuessGroupEntry)
            .where(GuessGroupEntry.id.in_(board_entry_ids))
            .values(
                hidden_at=func.coalesce(GuessGroupEntry.hidden_at, now_utc),
                hidden_non_restorable=True,
            )
        )
        from app.routes.guess import _invalidate_public_board_cache

        for day_str in hidden_days:
            await _invalidate_public_board_cache(day_str)

    # The user's own data: removed outright.
    for model, column in _ACCOUNT_OWNED_ROWS:
        await db.execute(sa_delete(model).where(column == user_id))

    # The private inbox and its payment history use a namespaced identity, not a FK.
    # So do Arena play, friends-and-family rounds (#16556) and the radar (#16662).
    await db.execute(
        sa_delete(DurableStateSnapshot).where(
            DurableStateSnapshot.identity.in_(
                (
                    f"{inbox.ROOT}{user_id}",
                    taste_arena_service.profile_identity(user_id),
                    friends_round_service.identity(user_id),
                    probability_radar_service.identity(user_id),
                )
            )
        )
    )

    # Shared or operational artifacts that outlive the account: the row stays,
    # every link back to the person is erased.
    for model, column, blanked in _ACCOUNT_DEIDENTIFIED_ROWS:
        await db.execute(
            sa_update(model).where(column == user_id).values(**blanked)
        )
    # #14679 follow-up: helper ranking grades store `"user:<uid>"` as a plain string
    # grader identifier (no FK to users.id). Replace with a fresh random per-deletion
    # name so each deleted helper's answers stay distinct and countable with zero link
    # back to the account or user_id. Strip typed searches and free text from
    # both inbox surfaces while retaining the anonymized votes.
    anon_grader = f"deleted:{secrets.token_hex(6)}"
    await db.execute(
        sa_update(RankingGrade)
        .where(RankingGrade.grader == f"user:{user_id}")
        .values(
            grader=anon_grader,
            note=case(
                (RankingGrade.surface.in_((inbox.SURFACE, inbox.PASS)), None),
                else_=RankingGrade.note,
            ),
        )
    )
    # #16556: every Arena and round pick also holds the account number, and a round
    # holds the link it came by, whose label can be somebody's name. The votes stay.
    # The number becomes one that no account can have, the same for all of this
    # person's picks, so they still count as one person nobody can be traced to.
    stand_in = 10_000_000_000 + secrets.randbelow(80_000_000_000)
    await db.execute(
        sa_update(RankingGrade)
        .where(
            RankingGrade.surface == taste_arena_service.TASTE_ARENA_SURFACE,
            RankingGrade.served_card_json["user_id"].astext == str(user_id),
        )
        .values(
            grader=anon_grader,
            served_card_json=RankingGrade.served_card_json.op("-")("invite_id").op("||")(
                bindparam(
                    "arena_stand_in",
                    {"user_id": stand_in, "grader_id": stand_in},
                    type_=JSONB,
                )
            ),
        )
    )

    # The ORM object is now stale. `expunge` RAISES on an instance that is not
    # in this session, and whether it is depends on FastAPI handing
    # `get_current_user` and this handler the same cached session — true today,
    # but a 500 on "delete my account" is not a thing to leave resting on that.
    if user in db:
        db.expunge(user)
    await db.execute(sa_delete(User).where(User.id == user_id))

    logger.info("User account deleted: id=%d", user_id)
    return {"status": "deleted"}


DELETION_RETRY_MAX_AGE = timedelta(hours=24)
DELETION_STUCK_ALERT_AGE = timedelta(hours=1)
_DELETION_STARTED_AT_PREF_KEY = "_deletion_started_at"


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _deletion_started_at_from_fields(
    email_preferences: Optional[dict],
    deletion_retry_at: Optional[datetime],
    fallback: datetime,
) -> datetime:
    prefs = email_preferences if isinstance(email_preferences, dict) else {}
    raw = prefs.get(_DELETION_STARTED_AT_PREF_KEY)
    if isinstance(raw, str) and raw:
        try:
            return _ensure_utc(datetime.fromisoformat(raw))
        except ValueError:
            pass
    if deletion_retry_at is not None:
        return _ensure_utc(deletion_retry_at)
    return _ensure_utc(fallback)


def _stamp_deletion_started_at(user: User, started_at: datetime) -> None:
    prefs = dict(user.email_preferences) if isinstance(user.email_preferences, dict) else {}
    if not isinstance(prefs.get(_DELETION_STARTED_AT_PREF_KEY), str) or not prefs.get(
        _DELETION_STARTED_AT_PREF_KEY
    ):
        prefs[_DELETION_STARTED_AT_PREF_KEY] = _ensure_utc(started_at).isoformat()
        user.email_preferences = prefs


async def _locked_user(db: AsyncSession, user_id: int) -> Optional[User]:
    result = await db.execute(
        select(User)
        .where(User.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


async def finish_deletion(db: AsyncSession, user_id: int) -> None:
    """Complete a committed deletion intent: Apple revoke, Firebase delete, local erase."""
    user = await _locked_user(db, user_id)
    if user is None or user.deletion_retry_at is None:
        return
    if user.apple_grants:
        for grant in user.apple_grants.values():
            await apple_account_grant.revoke(grant)
        user.apple_grants = None
        await db.commit()
        user = await _locked_user(db, user_id)
        if user is None:
            return
    if user.firebase_uid:
        await asyncio.to_thread(apple_account_grant.delete_firebase_user, user.firebase_uid)
    await erase_account_rows(user, db)
    await db.commit()


@router.delete("/me")
async def delete_account(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_rw),
    body: Optional[DeletionRequest] = Body(default=None),
):
    """Permanently delete account data, revoke stored Apple grants, and remove Firebase identity."""
    user_id = user.id
    user = await _locked_user(db, user_id)
    if user is None:
        return {"status": "deleted"}

    # Older DELETE /me clients cannot show a second authorization sheet. When no
    # token was retained, Apple's documented fallback still requires erasure.
    # Direct Python callers omit `body` and receive FastAPI's `Body(...)` marker.
    req_body = body if isinstance(body, DeletionRequest) else None
    legacy_help = req_body is None and not user.apple_grants and user.apple_linked is not False
    if user.deletion_retry_at is None:
        req = req_body or DeletionRequest(manual_if_missing=True)
        if not user.apple_grants and (user.apple_linked is not False or req.authorization_code):
            if req.authorization_code:
                audience = os.getenv("APPLE_BUNDLE_ID", "com.bainluck.Bain-Luck")
                try:
                    grant = await apple_account_grant.capture(
                        req.authorization_code,
                        audience,
                        subject=user.apple_subject,
                        email=user.email,
                    )
                except AppleGrantNotConfiguredError:
                    raise HTTPException(
                        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                        detail="Apple is unavailable. Try again.",
                    ) from None
                user.apple_grants = {audience: grant}
            elif not req.manual_if_missing:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="apple_authorization_required",
                )
        now = datetime.now(timezone.utc)
        user.deletion_retry_at = now
        _stamp_deletion_started_at(user, now)
        await db.commit()

    try:
        await finish_deletion(db, user_id)
    except Exception as exc:
        await db.rollback()
        logger.warning(
            "Provider account deletion deferred (%s); queued for background retry",
            type(exc).__name__,
        )
        # A worker can resume even if the person loses the session or closes the app.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="deletion_pending",
        ) from None

    if legacy_help:
        return {
            "status": "deleted",
            "apple_access_help": "https://support.apple.com/en-us/102571",
        }
    return {"status": "deleted"}


@router.post("/me/deletion")
async def retryable_deletion(
    body: DeletionRequest,
    uid: str = Depends(get_deletion_uid),
    db: AsyncSession = Depends(get_db_rw),
):
    """Idempotent account-deletion endpoint supporting retries after row erasure."""
    user = await db.scalar(select(User).where(User.firebase_uid == uid))
    if user is None:
        return {"status": "deleted"}
    return await delete_account(user=user, db=db, body=body)


async def retry_pending_deletions(now: Optional[datetime] = None) -> dict[str, Any]:
    """Bounded worker pass completing deferred Apple/Firebase deletions (#15370)."""
    from app.tasks.base import get_task_session

    current = _ensure_utc(now) if now is not None else datetime.now(timezone.utc)
    async with get_task_session() as db:
        ids = list(
            await db.scalars(
                select(User.id)
                .where(User.deletion_retry_at <= current)
                .order_by(User.deletion_retry_at, User.id)
                .limit(25)
            )
        )

    finished = 0
    failed = 0
    expired_erased = 0
    for user_id in ids:
        async with get_task_session() as db:
            try:
                await finish_deletion(db, user_id)
                finished += 1
            except Exception as exc:
                try:
                    await db.rollback()
                    user = await _locked_user(db, user_id)
                    if user is None:
                        finished += 1
                        continue
                    started_at = _deletion_started_at_from_fields(
                        user.email_preferences, user.deletion_retry_at, current
                    )
                    if current - started_at >= DELETION_RETRY_MAX_AGE:
                        # Call 279 bound: drop the stored grant and erase our rows after 24h
                        # so an unreachable provider cannot hold an account half-deleted forever.
                        # Count expiries separately from `finished` so terminal never reports complete.
                        user.apple_grants = None
                        await erase_account_rows(user, db)
                        await db.commit()
                        expired_erased += 1
                        logger.error(
                            "Provider account deletion exceeded 24h retry bound (%s); "
                            "erased local account rows and dropped stored grant",
                            type(exc).__name__,
                        )
                    else:
                        _stamp_deletion_started_at(user, started_at)
                        user.deletion_retry_at = current + timedelta(minutes=10)
                        await db.commit()
                        failed += 1
                        logger.warning(
                            "Provider account deletion will be retried (%s)",
                            type(exc).__name__,
                        )
                except Exception as recovery_exc:
                    failed += 1
                    logger.error(
                        "Provider account deletion recovery failed (%s)",
                        type(recovery_exc).__name__,
                    )
                    try:
                        await db.rollback()
                        user = await _locked_user(db, user_id)
                        if user is not None:
                            started_at = _deletion_started_at_from_fields(
                                user.email_preferences, user.deletion_retry_at, current
                            )
                            _stamp_deletion_started_at(user, started_at)
                            user.deletion_retry_at = current + timedelta(minutes=10)
                            await db.commit()
                    except Exception:
                        try:
                            await db.rollback()
                        except Exception as rb_exc:
                            logger.error(
                                "Provider account deletion rollback failed (%s)",
                                type(rb_exc).__name__,
                            )

    async with get_task_session() as db:
        remaining = (
            await db.execute(
                select(User.deletion_retry_at, User.email_preferences).where(
                    User.deletion_retry_at.is_not(None)
                )
            )
        ).all()

    pending = len(remaining)
    stuck_over_1h = sum(
        1
        for retry_at, email_prefs in remaining
        if current - _deletion_started_at_from_fields(email_prefs, retry_at, current)
        >= DELETION_STUCK_ALERT_AGE
    )
    if stuck_over_1h > 0:
        logger.error(
            "Provider account deletion stuck: %d pending deletion(s) older than 1h "
            "(pending=%d finished=%d failed=%d expired_erased=%d)",
            stuck_over_1h,
            pending,
            finished,
            failed,
            expired_erased,
        )

    if failed == 0 and stuck_over_1h == 0 and expired_erased == 0:
        terminal = "complete"
    elif finished > 0:
        terminal = "partial"
    else:
        terminal = "failed"

    return {
        "terminal": terminal,
        "pending": pending,
        "due": len(ids),
        "finished": finished,
        "failed": failed,
        "expired_erased": expired_erased,
        "stuck_over_1h": stuck_over_1h,
    }
