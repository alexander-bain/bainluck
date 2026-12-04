"""Daily /guess challenge and group-board API routes (#12619, 443: A).

Privacy & product guarantees:
- Persists ONLY `(day_pt, group_code, nickname, answers, step_times)`. Zero
  accounts, device IDs, IP addresses, or client-submitted scores stored.
- Server resolves & freezes each PT day's pack once from open markets, swaps
  closed/unpriced cards for that day's spare, and never fabricates numbers.
- Public board (`/api/guess/board`) serves one paged snapshot across visible games
  with zero `group_code` fields and a 60-second shared cache, plus admin `hidden_at` hiding.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.auth import get_current_user, get_optional_user
from app.models.models import (
    GuessCardRating,
    GuessCardUserRating,
    GuessDailyEdition,
    GuessGroupEntry,
    GuessReturnCount,
    GuessUserPlay,
    User,
)
from app.routes.admin_utils import (
    _admin_user_emails,
    _admin_user_ids,
    _check_admin_secret,
    admin_account_identity,
)
from app.services.database import get_db, get_db_rw
from app.utils.guess_daily import (
    GROUP_LOCK_NS,
    MAX_DAILY_ENTRIES,
    MAX_GROUP_ENTRIES,
    _acquire_advisory_lock,
    attach_follow_targets_to_pack,
    build_group_board_payload,
    build_public_board_snapshot,
    get_or_freeze_daily_edition,
    group_lock_key,
    score_answers,
    score_solo_answers,
    slice_public_board_page,
    summarize_guess_eval_window,
    summarize_user_play_stats,
    today_pt,
    upsert_signed_in_user_play,
    validate_group_code,
    validate_nickname,
    GuessEditionNotFoundError,
    GuessEditionUnavailableError,
    GuessEditionUnscheduledError,
    GuessInvalidGroupCodeError,
    GuessInvalidSubmissionError,
)
from app.utils.rate_limit import _get_async_rl_redis, _router_peer_ip

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/guess", tags=["guess"])

_CLIENT_WINDOW_S = 300
_CLIENT_LIMIT = 8
_GROUP_WINDOW_S = 60
_GROUP_LIMIT = 20
_RATE_WINDOW_S = 3600
_RATE_LIMIT = 60
_RATE_DEDUP_WINDOW_S = 86400
_SALT_TTL_S = 172800
_PUBLIC_BOARD_CACHE_TTL_S = 60
_PUBLIC_BOARD_CACHE_PREFIX = "guess_pub:board:v1:"

# Process-local cache of `(day_key, salt, from_redis)` plus bounded in-memory
# fallbacks when Redis is unavailable (never logged or returned to clients).
_CACHED_SALT: tuple[str, str, bool] = ("", "", False)
_FALLBACK_SALTS: dict[str, str] = {}
_MEM_BUCKETS: dict[str, tuple[int, int]] = {}
_DAILY_CEILING_LOGGED_DAYS: set[date] = set()
_PUBLIC_BOARD_MEM_CACHE: dict[str, tuple[float, dict]] = {}


def _reset_rate_limits_for_tests() -> None:
    """Clear in-memory fallback burst counters and salt caches between tests."""
    global _CACHED_SALT
    _CACHED_SALT = ("", "", False)
    _FALLBACK_SALTS.clear()
    _MEM_BUCKETS.clear()
    _DAILY_CEILING_LOGGED_DAYS.clear()
    _PUBLIC_BOARD_MEM_CACHE.clear()


async def _get_cached_public_board(day_key: str) -> Optional[dict]:
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            raw = await asyncio.wait_for(
                redis_cli.get(f"{_PUBLIC_BOARD_CACHE_PREFIX}{day_key}"),
                timeout=1.0,
            )
            decoded = _decode_redis_str(raw)
            if decoded:
                parsed = json.loads(decoded)
                if isinstance(parsed, dict):
                    return parsed
        except Exception:
            # Best-effort Redis cache read; fall back to in-process cache on error.
            pass
    cached = _PUBLIC_BOARD_MEM_CACHE.get(day_key)
    if cached is not None:
        exp_mono, snapshot = cached
        if time.monotonic() < exp_mono:
            return snapshot
        _PUBLIC_BOARD_MEM_CACHE.pop(day_key, None)
    return None


async def _store_cached_public_board(day_key: str, snapshot: dict) -> None:
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            await asyncio.wait_for(
                redis_cli.set(
                    f"{_PUBLIC_BOARD_CACHE_PREFIX}{day_key}",
                    json.dumps(snapshot, separators=(",", ":")),
                    ex=_PUBLIC_BOARD_CACHE_TTL_S,
                ),
                timeout=1.0,
            )
            return
        except Exception:
            # Best-effort Redis cache write; fall back to bounded in-process cache.
            pass
    if len(_PUBLIC_BOARD_MEM_CACHE) > 16:
        _PUBLIC_BOARD_MEM_CACHE.clear()
    _PUBLIC_BOARD_MEM_CACHE[day_key] = (
        time.monotonic() + _PUBLIC_BOARD_CACHE_TTL_S,
        snapshot,
    )


async def _invalidate_public_board_cache(day_key: str) -> None:
    _PUBLIC_BOARD_MEM_CACHE.pop(day_key, None)
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            await asyncio.wait_for(
                redis_cli.delete(f"{_PUBLIC_BOARD_CACHE_PREFIX}{day_key}"),
                timeout=1.0,
            )
        except Exception:
            # Best-effort Redis cache invalidation; entries expire automatically within 60s.
            pass


def _decode_redis_str(raw: object) -> Optional[str]:
    if isinstance(raw, (bytes, bytearray)):
        text = raw.decode("utf-8", errors="replace").strip()
        return text or None
    if isinstance(raw, str):
        text = raw.strip()
        return text or None
    return None


async def _get_daily_rate_limit_salt(now_s: int) -> str:
    """Return one random rate-limit salt shared across dynos and rotated daily."""
    global _CACHED_SALT
    day_key = today_pt(datetime.fromtimestamp(now_s, tz=timezone.utc)).isoformat()
    cached_day, cached_salt, cached_from_redis = _CACHED_SALT
    if cached_from_redis and cached_day == day_key and cached_salt:
        return cached_salt

    salt_key = f"guess_rl:salt:{day_key}"
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            existing = _decode_redis_str(
                await asyncio.wait_for(redis_cli.get(salt_key), timeout=1.0)
            )
            if existing:
                _CACHED_SALT = (day_key, existing, True)
                return existing
            candidate = secrets.token_hex(16)
            created = await asyncio.wait_for(
                redis_cli.set(salt_key, candidate, nx=True, ex=_SALT_TTL_S),
                timeout=1.0,
            )
            if created:
                _CACHED_SALT = (day_key, candidate, True)
                return candidate
            winner = _decode_redis_str(
                await asyncio.wait_for(redis_cli.get(salt_key), timeout=1.0)
            )
            if winner:
                _CACHED_SALT = (day_key, winner, True)
                return winner
        except Exception:
            pass

    if day_key not in _FALLBACK_SALTS:
        _FALLBACK_SALTS.clear()
        _FALLBACK_SALTS[day_key] = secrets.token_hex(16)
    salt = _FALLBACK_SALTS[day_key]
    _CACHED_SALT = (day_key, salt, False)
    return salt


def _ephemeral_client_bucket(request: Request, salt: str) -> str:
    """Hash only the router-appended peer address so callers cannot forge hops."""
    raw = _router_peer_ip(request)
    return hashlib.sha256(f"{salt}:{raw}".encode("utf-8")).hexdigest()[:24]


async def _hit_window(key: str, window_s: int, now_s: int) -> int:
    bucket = now_s // window_s
    full_key = f"guess_rl:{key}:{bucket}"

    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            count = await asyncio.wait_for(redis_cli.incr(full_key), timeout=1.0)
            if int(count) == 1:
                await asyncio.wait_for(redis_cli.expire(full_key, window_s + 5), timeout=1.0)
            return int(count)
        except Exception:
            pass

    if len(_MEM_BUCKETS) > 2048:
        stale = [k for k, (b, _) in _MEM_BUCKETS.items() if k.endswith(f":{b}") and now_s // window_s > b + 2]
        for k in stale[:1024]:
            _MEM_BUCKETS.pop(k, None)
        if len(_MEM_BUCKETS) > 2048:
            _MEM_BUCKETS.clear()

    prev_bucket, prev_count = _MEM_BUCKETS.get(full_key, (bucket, 0))
    next_count = (prev_count + 1) if prev_bucket == bucket else 1
    _MEM_BUCKETS[full_key] = (bucket, next_count)
    return next_count


async def _enforce_guess_client_burst_limit(request: Request) -> None:
    now_s = int(time.time())
    salt = await _get_daily_rate_limit_salt(now_s)
    client_count = await _hit_window(
        f"c:{_ephemeral_client_bucket(request, salt)}", _CLIENT_WINDOW_S, now_s
    )
    if client_count > _CLIENT_LIMIT:
        raise HTTPException(
            status_code=429,
            detail="Too many games sent from here right now. Please try again in a few minutes.",
        )


async def _enforce_guess_burst_limits(request: Request, group_code: str) -> None:
    await _enforce_guess_client_burst_limit(request)
    now_s = int(time.time())
    group_count = await _hit_window(f"g:{group_code}", _GROUP_WINDOW_S, now_s)
    if group_count > _GROUP_LIMIT:
        raise HTTPException(
            status_code=429,
            detail="This group board is busy right now. Please try again in a minute.",
        )


async def _log_daily_ceiling_once(day_pt_val: date) -> None:
    day_str = day_pt_val.isoformat()
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            first_today = await asyncio.wait_for(
                redis_cli.set(
                    f"guess_rl:daily_cap_logged:{day_str}",
                    "1",
                    nx=True,
                    ex=_SALT_TTL_S,
                ),
                timeout=1.0,
            )
            if not first_today:
                return
            _DAILY_CEILING_LOGGED_DAYS.add(day_pt_val)
            logger.error(
                "Guess daily entry ceiling reached for %s PT (%d entries); refusing new games until tomorrow.",
                day_str,
                MAX_DAILY_ENTRIES,
            )
            return
        except Exception:
            pass

    if day_pt_val in _DAILY_CEILING_LOGGED_DAYS:
        return
    if len(_DAILY_CEILING_LOGGED_DAYS) > 64:
        _DAILY_CEILING_LOGGED_DAYS.clear()
    _DAILY_CEILING_LOGGED_DAYS.add(day_pt_val)
    logger.error(
        "Guess daily entry ceiling reached for %s PT (%d entries); refusing new games until tomorrow.",
        day_str,
        MAX_DAILY_ENTRIES,
    )


class GuessEntrySubmission(BaseModel):
    """Strict payload accepting ONLY answers and step times — never client scores."""

    model_config = ConfigDict(extra="forbid")

    day: Optional[date] = None
    nickname: str = Field(..., min_length=1, max_length=32)
    answers: list[int] = Field(..., min_length=15, max_length=15)
    step_times: list[int] = Field(..., min_length=3, max_length=3)


class GuessCardRatingRequest(BaseModel):
    """Per-card thumbs and 5-face roast rating (#14482 Part 2, 581: C, 588: A)."""

    model_config = ConfigDict(extra="forbid")

    day: date
    card_id: str = Field(..., min_length=1, max_length=80)
    target: Literal["card", "roast"]
    vote: Literal["up", "down", "no", "okay", "good", "funny", "too_good"]

    @model_validator(mode="after")
    def _validate_vote_for_target(self) -> "GuessCardRatingRequest":
        if self.target == "card" and self.vote not in ("up", "down"):
            raise ValueError("Card ratings only accept 'up' or 'down'.")
        if self.target == "roast" and self.vote not in (
            "no",
            "okay",
            "good",
            "funny",
            "too_good",
        ):
            raise ValueError(
                "Roast ratings only accept 'no', 'okay', 'good', 'funny', or 'too_good'."
            )
        return self


_RATING_COL_BY_KEY: dict[tuple[str, str], str] = {
    ("card", "up"): "card_up",
    ("card", "down"): "card_down",
    ("roast", "no"): "roast_no",
    ("roast", "okay"): "roast_okay",
    ("roast", "good"): "roast_good",
    ("roast", "funny"): "roast_funny",
    ("roast", "too_good"): "roast_too_good",
}


async def _enforce_rate_burst_limit(request: Request) -> str:
    now_s = int(time.time())
    salt = await _get_daily_rate_limit_salt(now_s)
    bucket = _ephemeral_client_bucket(request, salt)
    client_count = await _hit_window(f"rate:{bucket}", _RATE_WINDOW_S, now_s)
    if client_count > _RATE_LIMIT:
        raise HTTPException(
            status_code=429,
            detail="Too many ratings sent from here right now. Please try again later.",
        )
    return bucket


async def _claim_rate_vote_slot(
    bucket: str, day_pt_val: date, card_id: str, target: str
) -> bool:
    """Hold one vote per `(reader_bucket, day, card_id, target)` for 24h (zero PII)."""
    dedup_key = f"guess_rl:rate_once:{day_pt_val.isoformat()}:{bucket}:{card_id}:{target}"
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            claimed = await asyncio.wait_for(
                redis_cli.set(dedup_key, "1", nx=True, ex=_RATE_DEDUP_WINDOW_S),
                timeout=1.0,
            )
            return bool(claimed)
        except Exception:
            pass

    now_s = int(time.time())
    if len(_MEM_BUCKETS) > 2048:
        stale = [k for k, (exp, _) in _MEM_BUCKETS.items() if k.startswith("guess_rl:rate_once:") and exp <= now_s]
        for k in stale[:1024]:
            _MEM_BUCKETS.pop(k, None)
        if len(_MEM_BUCKETS) > 2048:
            _MEM_BUCKETS.clear()

    existing = _MEM_BUCKETS.get(dedup_key)
    if existing is not None and existing[0] > now_s:
        return False
    _MEM_BUCKETS[dedup_key] = (now_s + _RATE_DEDUP_WINDOW_S, 1)
    return True


async def _release_rate_vote_slot(
    bucket: str, day_pt_val: date, card_id: str, target: str
) -> None:
    """Release a claimed 24h guest vote slot when the DB write fails."""
    dedup_key = f"guess_rl:rate_once:{day_pt_val.isoformat()}:{bucket}:{card_id}:{target}"
    _MEM_BUCKETS.pop(dedup_key, None)
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            await asyncio.wait_for(redis_cli.delete(dedup_key), timeout=1.0)
        except Exception as exc:
            # Best-effort cleanup during an already-failing request; local fallback is cleared.
            logger.warning("guess_rate_slot_release_failed err=%s", type(exc).__name__)


async def _increment_aggregate_card_rating(
    db: AsyncSession,
    *,
    day_pt_val: date,
    card_id: str,
    target: str,
    vote: str,
    now_utc: datetime,
) -> None:
    col_name = _RATING_COL_BY_KEY[(target, vote)]
    try:
        bind = db.get_bind()
    except Exception:
        bind = None
    dialect_name = bind.dialect.name if bind is not None else ""

    if dialect_name == "postgresql":
        insert_vals = {
            "day_pt": day_pt_val,
            "card_id": card_id,
            "card_up": 1 if col_name == "card_up" else 0,
            "card_down": 1 if col_name == "card_down" else 0,
            "roast_no": 1 if col_name == "roast_no" else 0,
            "roast_okay": 1 if col_name == "roast_okay" else 0,
            "roast_good": 1 if col_name == "roast_good" else 0,
            "roast_funny": 1 if col_name == "roast_funny" else 0,
            "roast_too_good": 1 if col_name == "roast_too_good" else 0,
            "updated_at": now_utc,
        }
        col_attr = getattr(GuessCardRating, col_name)
        stmt = (
            pg_insert(GuessCardRating)
            .values(**insert_vals)
            .on_conflict_do_update(
                index_elements=["day_pt", "card_id"],
                set_={
                    col_name: col_attr + 1,
                    "updated_at": now_utc,
                },
            )
        )
        await db.execute(stmt)
        return

    existing_row = await db.scalar(
        select(GuessCardRating).where(
            GuessCardRating.day_pt == day_pt_val,
            GuessCardRating.card_id == card_id,
        )
    )
    if existing_row is None:
        db.add(
            GuessCardRating(
                day_pt=day_pt_val,
                card_id=card_id,
                card_up=1 if col_name == "card_up" else 0,
                card_down=1 if col_name == "card_down" else 0,
                roast_no=1 if col_name == "roast_no" else 0,
                roast_okay=1 if col_name == "roast_okay" else 0,
                roast_good=1 if col_name == "roast_good" else 0,
                roast_funny=1 if col_name == "roast_funny" else 0,
                roast_too_good=1 if col_name == "roast_too_good" else 0,
                updated_at=now_utc,
            )
        )
    else:
        setattr(existing_row, col_name, int(getattr(existing_row, col_name) or 0) + 1)
        existing_row.updated_at = now_utc


@router.post("/rate")
async def rate_guess_card(
    payload: GuessCardRatingRequest,
    request: Request,
    current_user: Optional[User] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db_rw),
):
    """Record one card/roast rating: per-account row + aggregate total when signed in, aggregate-only for guests."""
    reader_bucket = await _enforce_rate_burst_limit(request)

    edition = await db.scalar(
        select(GuessDailyEdition).where(GuessDailyEdition.day_pt == payload.day)
    )
    if (
        edition is None
        or not isinstance(edition.pack_json, dict)
        or edition.pack_json.get("status") == "draft"
    ):
        raise HTTPException(status_code=404, detail="Daily edition not found.")

    clean_cid = payload.card_id.strip()
    matched_card = next(
        (
            c
            for c in (edition.pack_json.get("cards") or ())
            if isinstance(c, dict) and str(c.get("id") or "") == clean_cid
        ),
        None,
    )
    if matched_card is None:
        raise HTTPException(status_code=404, detail="Card not found in edition.")

    if payload.target == "roast" and matched_card.get("kind") not in ("chance", "count", "duo"):
        raise HTTPException(
            status_code=422, detail="Only slider cards show roast lines to rate."
        )

    now_utc = datetime.now(timezone.utc)
    guest_slot_claimed = False
    if current_user is not None:
        user_id = int(current_user.id)
        existing_id = await db.scalar(
            select(GuessCardUserRating.id).where(
                GuessCardUserRating.user_id == user_id,
                GuessCardUserRating.day_pt == payload.day,
                GuessCardUserRating.card_id == clean_cid,
                GuessCardUserRating.target == payload.target,
            )
        )
        if existing_id is not None:
            return {
                "status": "already_recorded",
                "day": payload.day.isoformat(),
                "card_id": clean_cid,
                "target": payload.target,
                "vote": payload.vote,
            }
        try:
            async with db.begin_nested():
                db.add(
                    GuessCardUserRating(
                        user_id=user_id,
                        day_pt=payload.day,
                        card_id=clean_cid,
                        target=payload.target,
                        vote=payload.vote,
                        created_at=now_utc,
                    )
                )
        except IntegrityError:
            return {
                "status": "already_recorded",
                "day": payload.day.isoformat(),
                "card_id": clean_cid,
                "target": payload.target,
                "vote": payload.vote,
            }
    else:
        if not await _claim_rate_vote_slot(reader_bucket, payload.day, clean_cid, payload.target):
            return {
                "status": "already_recorded",
                "day": payload.day.isoformat(),
                "card_id": clean_cid,
                "target": payload.target,
                "vote": payload.vote,
            }
        guest_slot_claimed = True

    try:
        await _increment_aggregate_card_rating(
            db,
            day_pt_val=payload.day,
            card_id=clean_cid,
            target=payload.target,
            vote=payload.vote,
            now_utc=now_utc,
        )
        await db.commit()
    except Exception:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        if guest_slot_claimed:
            await _release_rate_vote_slot(reader_bucket, payload.day, clean_cid, payload.target)
        raise

    return {
        "status": "recorded",
        "day": payload.day.isoformat(),
        "card_id": clean_cid,
        "target": payload.target,
        "vote": payload.vote,
    }


class GuessSoloEntrySubmission(BaseModel):
    """Strict payload for solo finishes (5 Easy cards or all 15 cards) with zero identity."""

    model_config = ConfigDict(extra="forbid")

    day: Optional[date] = None
    answers: list[int] = Field(..., min_length=5, max_length=15)
    step_times: list[int] = Field(..., min_length=1, max_length=3)


@router.get("/today")
async def get_today_guess_pack(
    day: Optional[date] = Query(default=None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Return today's (or an active retained day's) frozen 15-card edition."""
    try:
        edition = await get_or_freeze_daily_edition(db, day)
    except GuessEditionUnscheduledError:
        return JSONResponse(
            status_code=503,
            content={
                "detail": "No new cards today. Here is the latest set.",
                "reason": "unscheduled",
            },
        )
    except GuessEditionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GuessEditionUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    current_pt = today_pt()
    return {
        "day": edition.day_pt.isoformat(),
        "today_day": current_pt.isoformat(),
        "is_today": edition.day_pt == current_pt,
        "edition_code": edition.edition_code,
        "frozen_at": edition.frozen_at.isoformat(),
        "pack": attach_follow_targets_to_pack(edition.pack_json, edition.source_snapshot),
    }


@router.post("/solo/entries", status_code=200)
async def submit_solo_guess_entry(
    payload: GuessSoloEntrySubmission,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
    current_user: Optional[User] = Depends(get_optional_user),
):
    """Accept and score a solo Step-1 (5 Easy cards) or full 15-card finish."""
    await _enforce_guess_client_burst_limit(request)

    try:
        edition = await get_or_freeze_daily_edition(db, payload.day)
        scored = score_solo_answers(edition.pack_json, payload.answers, payload.step_times)
    except GuessEditionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GuessEditionUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GuessInvalidSubmissionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if current_user is not None:
        try:
            async with db.begin_nested():
                await upsert_signed_in_user_play(
                    db,
                    user_id=int(current_user.id),
                    edition=edition,
                    answers=payload.answers,
                    step_times=payload.step_times,
                )
            await db.commit()
        except (OperationalError, ProgrammingError) as exc:
            if "guess_user_plays" not in str(exc):
                raise
            logger.warning("solo/entries guess_user_plays pending migration: %s", exc)

    return {
        "day": edition.day_pt.isoformat(),
        "edition_code": edition.edition_code,
        **scored,
    }


@router.post("/me/plays", status_code=200)
async def save_my_guess_play(
    payload: GuessSoloEntrySubmission,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_rw),
):
    """Save and server-score one signed-in player's daily /guess answers (#14505 Piece 4)."""
    await _enforce_guess_client_burst_limit(request)

    try:
        edition = await get_or_freeze_daily_edition(db, payload.day)
        scored_play, stats = await upsert_signed_in_user_play(
            db,
            user_id=int(current_user.id),
            edition=edition,
            answers=payload.answers,
            step_times=payload.step_times,
        )
        await db.commit()
    except GuessEditionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GuessEditionUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GuessInvalidSubmissionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except (OperationalError, ProgrammingError) as exc:
        if "guess_user_plays" in str(exc):
            raise HTTPException(
                status_code=503,
                detail="Signed-in play history is waiting for its database migration.",
            ) from exc
        raise

    return {
        "day": edition.day_pt.isoformat(),
        "edition_code": edition.edition_code,
        **scored_play,
        "stats": stats,
    }


@router.get("/me/stats", status_code=200)
async def get_my_guess_stats(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return signed-in player's Pacific-day streak, best score, and topic accuracy."""
    try:
        plays = list(
            (
                await db.scalars(
                    select(GuessUserPlay)
                    .where(GuessUserPlay.user_id == int(current_user.id))
                    .order_by(GuessUserPlay.day_pt.asc())
                )
            ).all()
        )
    except (OperationalError, ProgrammingError) as exc:
        if "guess_user_plays" in str(exc):
            return {
                "available": False,
                "error": "table_missing",
                **summarize_user_play_stats([], today=today_pt()),
            }
        raise

    return {
        "available": True,
        "error": None,
        **summarize_user_play_stats(plays, today=today_pt()),
    }


@router.get("/board")
async def get_public_guess_board(
    response: Response,
    day: Optional[date] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    entry_id: Optional[int] = Query(default=None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Return one PT day's paged public board across visible games (1-min cached)."""
    today = today_pt()
    target_day = day or today
    if target_day > today:
        raise HTTPException(
            status_code=404,
            detail=f"Edition day {target_day} is outside the active window.",
        )

    day_key = target_day.isoformat()
    snapshot = await _get_cached_public_board(day_key)
    if snapshot is not None and snapshot.get("_not_found"):
        raise HTTPException(
            status_code=404,
            detail=str(snapshot.get("detail") or f"No edition stored for {target_day}."),
        )
    if snapshot is None:
        try:
            edition = await get_or_freeze_daily_edition(db, target_day)
        except GuessEditionUnscheduledError:
            return JSONResponse(
                status_code=503,
                content={
                    "detail": "No new cards today. Here is the latest set.",
                    "reason": "unscheduled",
                },
            )
        except GuessEditionNotFoundError as exc:
            if target_day < today:
                await _store_cached_public_board(
                    day_key,
                    {"_not_found": True, "detail": str(exc)},
                )
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except GuessEditionUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

        snapshot = await build_public_board_snapshot(db, edition)
        await _store_cached_public_board(day_key, snapshot)

    response.headers["Cache-Control"] = (
        "private, no-store"
        if entry_id is not None
        else f"public, max-age={_PUBLIC_BOARD_CACHE_TTL_S}"
    )
    return slice_public_board_page(
        snapshot,
        page=page,
        page_size=page_size,
        entry_id=entry_id,
    )


@router.get("/groups/{group_code}")
async def get_guess_group_board(
    group_code: str,
    day: Optional[date] = Query(default=None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Return stored finished entries for one group link on an active PT day."""
    try:
        clean_code = validate_group_code(group_code)
        edition = await get_or_freeze_daily_edition(db, day)
    except GuessInvalidGroupCodeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except GuessEditionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GuessEditionUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return await build_group_board_payload(db, edition, clean_code)


@router.post("/groups/{group_code}/entries", status_code=201)
async def submit_guess_group_entry(
    group_code: str,
    payload: GuessEntrySubmission,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db_rw),
    current_user: Optional[User] = Depends(get_optional_user),
):
    """Save one finished game on a group board; computes scores purely on the server."""
    try:
        clean_code = validate_group_code(group_code)
    except GuessInvalidGroupCodeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    nickname, refusal_msg = validate_nickname(payload.nickname)
    if refusal_msg or not nickname:
        return JSONResponse(
            status_code=422,
            content={
                "detail": refusal_msg or "Please pick another nickname.",
                "reason": "nickname_refused",
            },
        )

    await _enforce_guess_burst_limits(request, clean_code)

    try:
        edition = await get_or_freeze_daily_edition(db, payload.day)
        scored = score_answers(edition.pack_json, payload.answers, payload.step_times)
    except GuessEditionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GuessEditionUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except GuessInvalidSubmissionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    await _acquire_advisory_lock(
        db, GROUP_LOCK_NS, group_lock_key(edition.day_pt, clean_code)
    )

    existing = await db.scalar(
        select(GuessGroupEntry).where(
            GuessGroupEntry.day_pt == edition.day_pt,
            GuessGroupEntry.group_code == clean_code,
            GuessGroupEntry.nickname_lower == nickname.lower(),
        )
    )
    if existing is not None:
        if (
            existing.hidden_at is None
            and list(existing.answers) == scored["answers"]
            and list(existing.step_times) == scored["step_times"]
        ):
            response.status_code = 200
            return await build_group_board_payload(db, edition, clean_code)
        raise HTTPException(
            status_code=409,
            detail="That nickname already finished in this group today.",
        )

    entry_count = await db.scalar(
        select(func.count(GuessGroupEntry.id)).where(
            GuessGroupEntry.day_pt == edition.day_pt,
            GuessGroupEntry.group_code == clean_code,
        )
    )
    if int(entry_count or 0) >= MAX_GROUP_ENTRIES:
        raise HTTPException(
            status_code=429,
            detail="This group board already has 30 finished games for today.",
        )

    daily_count = await db.scalar(
        select(func.count(GuessGroupEntry.id)).where(
            GuessGroupEntry.day_pt == edition.day_pt,
        )
    )
    if int(daily_count or 0) >= MAX_DAILY_ENTRIES:
        await _log_daily_ceiling_once(edition.day_pt)
        raise HTTPException(
            status_code=429,
            detail="Today's shared boards are full right now. Please try again tomorrow.",
        )

    entry = GuessGroupEntry(
        day_pt=edition.day_pt,
        group_code=clean_code,
        nickname=nickname,
        nickname_lower=nickname.lower(),
        answers=scored["answers"],
        step_times=scored["step_times"],
    )
    db.add(entry)
    await db.flush()
    if current_user is not None:
        try:
            async with db.begin_nested():
                await upsert_signed_in_user_play(
                    db,
                    user_id=int(current_user.id),
                    edition=edition,
                    answers=scored["answers"],
                    step_times=scored["step_times"],
                    board_entry_id=int(entry.id),
                )
        except (OperationalError, ProgrammingError) as exc:
            if "guess_user_plays" not in str(exc):
                raise
            logger.warning("group/entries guess_user_plays pending migration: %s", exc)
    await db.commit()
    await _invalidate_public_board_cache(edition.day_pt.isoformat())
    return await build_group_board_payload(db, edition, clean_code)


@router.post(
    "/admin/entries/{entry_id}/hide",
    dependencies=[Depends(admin_account_identity)],
)
async def hide_guess_entry(
    entry_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    """Hide one stored entry by setting `hidden_at` (never deleting rows)."""
    _check_admin_secret(None, request=request)
    entry = await db.scalar(
        select(GuessGroupEntry).where(GuessGroupEntry.id == entry_id)
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="Entry not found.")
    if entry.hidden_at is None:
        entry.hidden_at = datetime.now(timezone.utc)
        await db.commit()
    await _invalidate_public_board_cache(entry.day_pt.isoformat())
    return {
        "status": "hidden",
        "entry_id": int(entry.id),
        "day": entry.day_pt.isoformat(),
        "hidden_at": entry.hidden_at.isoformat(),
    }


@router.post(
    "/admin/entries/{entry_id}/unhide",
    dependencies=[Depends(admin_account_identity)],
)
async def unhide_guess_entry(
    entry_id: int,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    """Put a hidden board entry back by clearing `hidden_at`."""
    _check_admin_secret(None, request=request)
    entry = await db.scalar(
        select(GuessGroupEntry).where(GuessGroupEntry.id == entry_id)
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="Entry not found.")
    if entry.hidden_at is not None:
        entry.hidden_at = None
        await db.commit()
    await _invalidate_public_board_cache(entry.day_pt.isoformat())
    return {
        "status": "visible",
        "entry_id": int(entry.id),
        "day": entry.day_pt.isoformat(),
    }


@router.get(
    "/admin/hidden",
    dependencies=[Depends(admin_account_identity)],
)
async def list_hidden_guess_entries(
    request: Request,
    day: Optional[date] = Query(default=None),
    group_code: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db_rw),
):
    """List hidden board entries for an admin so an entry can be put back."""
    _check_admin_secret(None, request=request)
    clean_group: Optional[str] = None
    if group_code is not None and group_code.strip():
        try:
            clean_group = validate_group_code(group_code.strip())
        except GuessInvalidGroupCodeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    target_day = day or today_pt()
    rows = (
        await db.scalars(
            select(GuessGroupEntry)
            .where(
                GuessGroupEntry.day_pt == target_day,
                GuessGroupEntry.hidden_at.is_not(None),
            )
            .order_by(GuessGroupEntry.hidden_at.desc(), GuessGroupEntry.id.desc())
        )
    ).all()

    edition = await db.scalar(
        select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
    )
    entries_out: list[dict] = []
    for row in rows:
        points = 0
        total_time_seconds = 0
        if edition is not None:
            scored = score_answers(edition.pack_json, row.answers, row.step_times)
            points = int(scored["points"])
            total_time_seconds = int(scored["total_time_seconds"])
        entries_out.append(
            {
                "entry_id": int(row.id),
                "nickname": row.nickname,
                "points": points,
                "total_time_seconds": total_time_seconds,
                "hidden_at": row.hidden_at.isoformat() if row.hidden_at else None,
                "in_group": bool(clean_group and row.group_code == clean_group),
            }
        )

    return {
        "authorized": True,
        "day": target_day.isoformat(),
        "entries": entries_out,
    }


def _is_missing_table_error(exc: Exception) -> bool:
    orig = getattr(exc, "orig", exc)
    pgcode = str(getattr(orig, "pgcode", "") or getattr(exc, "pgcode", "") or "")
    if pgcode == "42P01":
        return True
    msg = f"{orig} {exc}".lower()
    return (
        "no such table" in msg
        or "does not exist" in msg
        or "undefinedtable" in msg
        or "undefined table" in msg
    )


@router.get(
    "/admin/eval-summary",
    dependencies=[Depends(admin_account_identity)],
)
async def get_guess_admin_eval_summary(
    request: Request,
    days: int = Query(default=7, ge=1, le=30),
    end_day: Optional[date] = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Read-only aggregate /guess eval counts over existing tables (#14082, #12619).

    Returns daily finished-game/board counts, percentage-slider accuracy share,
    step time medians, and conservative same-nickname next-day floor — never
    nicknames, group codes, raw answers, or individual scores.
    """
    if "secret" in request.query_params:
        raise HTTPException(
            status_code=403,
            detail="Query-string secret is not accepted; use Authorization: Bearer header.",
        )
    _check_admin_secret(None, request=request)
    target_end = end_day or today_pt()
    start_day = target_end - timedelta(days=days - 1)

    editions = (
        await db.scalars(
            select(GuessDailyEdition).where(
                GuessDailyEdition.day_pt >= start_day,
                GuessDailyEdition.day_pt <= target_end,
            )
        )
    ).all()
    editions_by_day = {
        ed.day_pt: ed.pack_json
        for ed in editions
        if isinstance(ed.pack_json, dict) and ed.pack_json.get("status") != "draft"
    }

    entries = (
        await db.scalars(
            select(GuessGroupEntry).where(
                GuessGroupEntry.day_pt >= start_day,
                GuessGroupEntry.day_pt <= target_end,
                GuessGroupEntry.hidden_at.is_(None),
            )
        )
    ).all()

    ratings_available = True
    ratings_error: Optional[str] = None
    try:
        rating_rows = (
            await db.scalars(
                select(GuessCardRating).where(
                    GuessCardRating.day_pt >= start_day,
                    GuessCardRating.day_pt <= target_end,
                )
            )
        ).all()
    except (OperationalError, ProgrammingError) as exc:
        # Allow callers (including rolling-deploy reads & isolated tests) before migration finishes,
        # while reporting unavailability explicitly instead of masquerading as zeros.
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        rating_rows = ()
        ratings_available = False
        if _is_missing_table_error(exc):
            ratings_error = "table_missing"
            logger.warning("eval-summary guess_card_ratings unavailable (table_missing): %s", exc)
        else:
            ratings_error = "query_failed"
            logger.exception("eval-summary guess_card_ratings query failed: %s", exc)

    signed_in_level_counts = {"owner": 0, "helper": 0, "other": 0}
    signed_in_ratings_available = True
    signed_in_ratings_error: Optional[str] = None
    try:
        user_rating_rows = (
            await db.scalars(
                select(GuessCardUserRating).where(
                    GuessCardUserRating.day_pt >= start_day,
                    GuessCardUserRating.day_pt <= target_end,
                )
            )
        ).all()
        user_ids = sorted(
            {
                int(r.user_id)
                for r in user_rating_rows
                if getattr(r, "user_id", None) is not None
            }
        )
        users_by_id: dict[int, User] = {}
        if user_ids:
            u_rows = (await db.scalars(select(User).where(User.id.in_(user_ids)))).all()
            users_by_id = {int(u.id): u for u in u_rows}
        owner_ids = _admin_user_ids()
        owner_emails = _admin_user_emails()
        for r_row in user_rating_rows:
            uid = getattr(r_row, "user_id", None)
            u_row = users_by_id.get(int(uid)) if uid is not None else None
            lvl = str(getattr(u_row, "access_level", "") or "").strip().lower()
            is_owner = (
                (int(uid) in owner_ids if uid is not None else False)
                or str(getattr(u_row, "email", "") or "").strip().lower() in owner_emails
                or lvl == "owner"
            )
            if is_owner:
                signed_in_level_counts["owner"] += 1
            elif lvl in ("labeler", "helper"):
                signed_in_level_counts["helper"] += 1
            else:
                signed_in_level_counts["other"] += 1
    except (OperationalError, ProgrammingError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        signed_in_level_counts = {"owner": 0, "helper": 0, "other": 0}
        signed_in_ratings_available = False
        if _is_missing_table_error(exc):
            signed_in_ratings_error = "table_missing"
            logger.warning(
                "eval-summary guess_card_user_ratings unavailable (table_missing): %s", exc
            )
        else:
            signed_in_ratings_error = "query_failed"
            logger.exception("eval-summary guess_card_user_ratings query failed: %s", exc)

    summary = summarize_guess_eval_window(
        editions_by_day,
        entries,
        end_day=target_end,
        days=days,
        ratings=rating_rows,
        signed_in_level_counts=signed_in_level_counts,
    )
    return {
        "authorized": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ratings_available": ratings_available,
        "ratings_error": ratings_error,
        "signed_in_ratings_available": signed_in_ratings_available,
        "signed_in_ratings_error": signed_in_ratings_error,
        **summary,
    }


_RETURN_PING_MIN_DATE = date(2025, 1, 1)
_RETURN_PING_FORBIDDEN_HEADERS = frozenset(
    {
        "authorization",
        "cookie",
        "x-user-id",
        "x-device-id",
        "x-install-id",
        "x-client-id",
        "x-session-id",
        "x-firebase-uid",
        "x-idfa",
        "x-idfv",
        "x-account-id",
        "x-player-id",
    }
)


class GuessReturnPingRequest(BaseModel):
    """Strict identifier-free Day-N return ping payload matching iOS DailyGameReturnPing12619 (#14505, 569: A)."""

    model_config = ConfigDict(extra="forbid")

    first_played_date: date
    day_n: int = Field(..., ge=0, le=3650, strict=True)
    event: Literal["daily_game_played"]


def _build_return_count_pg_upsert(
    *,
    first_played_date: date,
    day_n: int,
    event: str,
    now_utc: datetime,
):
    return (
        pg_insert(GuessReturnCount)
        .values(
            first_played_date=first_played_date,
            day_n=day_n,
            event=event,
            count=1,
            updated_at=now_utc,
        )
        .on_conflict_do_update(
            index_elements=["first_played_date", "day_n", "event"],
            set_={
                "count": GuessReturnCount.count + 1,
                "updated_at": now_utc,
            },
        )
    )


async def _increment_return_count(
    db: AsyncSession,
    *,
    first_played_date: date,
    day_n: int,
    event: str,
    now_utc: datetime,
) -> None:
    try:
        bind = db.get_bind()
    except Exception:
        bind = None
    dialect_name = bind.dialect.name if bind is not None else ""

    if dialect_name == "postgresql":
        await db.execute(
            _build_return_count_pg_upsert(
                first_played_date=first_played_date,
                day_n=day_n,
                event=event,
                now_utc=now_utc,
            )
        )
        return

    existing_row = await db.scalar(
        select(GuessReturnCount).where(
            GuessReturnCount.first_played_date == first_played_date,
            GuessReturnCount.day_n == day_n,
            GuessReturnCount.event == event,
        )
    )
    if existing_row is None:
        db.add(
            GuessReturnCount(
                first_played_date=first_played_date,
                day_n=day_n,
                event=event,
                count=1,
                updated_at=now_utc,
            )
        )
    else:
        existing_row.count = int(existing_row.count or 0) + 1
        existing_row.updated_at = now_utc


@router.post("/return-ping", status_code=200)
async def record_guess_return_ping(
    payload: GuessReturnPingRequest,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    """Increment the anonymous `(first_played_date, day_n, event)` return counter (#14505 Piece 3, 569: A)."""
    if request.query_params:
        raise HTTPException(
            status_code=422,
            detail="Query parameters are not allowed on return-ping.",
        )
    for header_name, header_val in request.headers.items():
        if header_name.lower() in _RETURN_PING_FORBIDDEN_HEADERS and str(header_val).strip():
            raise HTTPException(
                status_code=422,
                detail="Person- or device-identifying headers are not accepted on return-ping.",
            )

    today = today_pt()
    max_date = today + timedelta(days=1)
    if payload.first_played_date < _RETURN_PING_MIN_DATE or payload.first_played_date > max_date:
        raise HTTPException(
            status_code=422,
            detail="first_played_date is outside the valid window.",
        )

    expected_day_n = (today - payload.first_played_date).days
    if abs(payload.day_n - expected_day_n) > 1:
        raise HTTPException(
            status_code=422,
            detail="day_n must match today (Pacific) minus first_played_date, give or take one day.",
        )

    await _increment_return_count(
        db,
        first_played_date=payload.first_played_date,
        day_n=payload.day_n,
        event=payload.event,
        now_utc=datetime.now(timezone.utc),
    )
    await db.commit()
    return {"ok": True}


@router.get(
    "/admin/return-counts",
    dependencies=[Depends(admin_account_identity)],
)
async def get_guess_admin_return_counts(
    request: Request,
    days: int = Query(default=30, ge=1, le=365),
    end_day: Optional[date] = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Read-only aggregate Day-N return counts for admins (#14505 Piece 3, 569: A)."""
    if "secret" in request.query_params:
        raise HTTPException(
            status_code=403,
            detail="Query-string secret is not accepted; use Authorization: Bearer header.",
        )
    _check_admin_secret(None, request=request)

    target_end = end_day or today_pt()
    start_day = target_end - timedelta(days=days - 1)
    available = True
    error: Optional[str] = None
    rows_out: list[dict] = []
    total_count = 0

    try:
        db_rows = (
            await db.scalars(
                select(GuessReturnCount)
                .where(
                    GuessReturnCount.first_played_date >= start_day,
                    GuessReturnCount.first_played_date <= target_end,
                )
                .order_by(
                    GuessReturnCount.first_played_date.desc(),
                    GuessReturnCount.day_n.asc(),
                    GuessReturnCount.event.asc(),
                )
            )
        ).all()
        for row in db_rows:
            cnt = int(row.count or 0)
            total_count += cnt
            rows_out.append(
                {
                    "first_played_date": row.first_played_date.isoformat(),
                    "day_n": int(row.day_n),
                    "event": row.event,
                    "count": cnt,
                    "updated_at": row.updated_at.isoformat() if row.updated_at else None,
                }
            )
    except (OperationalError, ProgrammingError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        available = False
        if _is_missing_table_error(exc):
            error = "table_missing"
            logger.warning("admin return-counts guess_return_counts unavailable (table_missing): %s", exc)
        else:
            error = "query_failed"
            logger.exception("admin return-counts guess_return_counts query failed: %s", exc)

    return {
        "authorized": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "start_day": start_day.isoformat(),
        "end_day": target_end.isoformat(),
        "days": days,
        "available": available,
        "error": error,
        "total_count": total_count,
        "rows": rows_out,
    }
