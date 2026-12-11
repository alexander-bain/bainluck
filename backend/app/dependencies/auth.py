"""
FastAPI auth dependencies for Firebase token verification.

Two dependency variants:
- get_current_user: requires authentication (returns User or raises 401)
- get_optional_user: returns User if authenticated, None if not

Usage:
    @router.get("/protected")
    async def protected(user: User = Depends(get_current_user)):
        ...

    @router.get("/mixed")
    async def mixed(user: Optional[User] = Depends(get_optional_user)):
        if user:
            # personalized response
        else:
            # anonymous response
"""

import logging
from typing import Optional

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import User
from app.services.database import get_db_rw
from app.services.firebase_auth import verify_id_token

logger = logging.getLogger(__name__)

# Optional bearer token — doesn't fail if no token is provided
_bearer_scheme = HTTPBearer(auto_error=False)


async def resolve_active_user_by_firebase_uid(
    db: AsyncSession, firebase_uid: str
) -> Optional[User]:
    """Return the User for ``firebase_uid``, or ``None`` if missing or pending deletion."""
    result = await db.execute(
        select(User).where(User.firebase_uid == firebase_uid)
    )
    user = result.scalar_one_or_none()
    if user is None:
        return None
    if user.deletion_retry_at is not None:
        logger.info(
            "Rejecting token for account with deletion in progress: uid=%s",
            firebase_uid,
        )
        return None
    return user


async def _resolve_user(
    credentials: Optional[HTTPAuthorizationCredentials],
    db: AsyncSession,
) -> Optional[User]:
    """Verify token and resolve to User. Returns None if not authenticated."""
    if not credentials:
        return None

    claims = verify_id_token(credentials.credentials)
    if not claims:
        return None

    firebase_uid = claims.get("uid")
    if not firebase_uid:
        return None

    # SECURITY (Queue #252 Item 2): do NOT auto-create a User from a token that
    # has no matching DB row. The old "safety net" resurrected DELETED accounts —
    # a user could DELETE /me and their still-valid 30-day session token would
    # silently re-create the account on the next request, so deletion never
    # revoked anything. It also minted a User from *any* valid-looking claim.
    # A token with no user now resolves to None -> 401. Legitimate sign-ins
    # create the User row synchronously in /google, /apple and
    # /google-access-token, so no real user depends on this path; if a client's
    # registration genuinely failed, re-authenticating recreates the row.
    user = await resolve_active_user_by_firebase_uid(db, firebase_uid)
    if user is None:
        logger.info(
            "Rejecting token with no active matching User row "
            "(deleted, pending deletion, or unregistered): uid=%s",
            firebase_uid,
        )
        return None

    return user


async def get_current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    db: AsyncSession = Depends(get_db_rw),
) -> User:
    """Require authentication. Returns the User or raises 401."""
    user = await _resolve_user(credentials, db)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def get_optional_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    db: AsyncSession = Depends(get_db_rw),
) -> Optional[User]:
    """Optional authentication. Returns User if authenticated, None otherwise."""
    return await _resolve_user(credentials, db)


async def get_deletion_uid(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
) -> str:
    """Verify the caller's token independently of the local User row (#15370).

    A completed deletion must still answer idempotently when the row is gone,
    without ever creating a user record.
    """
    claims = verify_id_token(credentials.credentials) if credentials else None
    if not claims or not claims.get("uid"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return claims["uid"]
