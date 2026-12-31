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
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import and_, case, func, or_, select, update as sa_update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.auth import get_current_user, get_optional_user
from app.models.models import (
    GuessCardRating,
    GuessCardUserRating,
    BugReport,
    GuessDailyEdition,
    GuessGroupEntry,
    GuessReturnCount,
    GuessReturnDailyGrade,
    GuessReturnModelRun,
    GuessReturnUserForecast,
    GuessRodeoCard,
    GuessUserAnswer,
    GuessUserGame,
    User,
)
from app.utils.guess_return_forecast import (
    ASK_ACCEPTED_VALUES,
    DEFAULT_SESSION_RULES,
    MAX_RETURN_FORECAST_COST_USD_PER_DAY,
    RETURN_FORECAST_SMALL_SAMPLE_THRESHOLD,
    SELF_FORECAST_VALUES,
    TOO_FEW_PLAYERS_LINE,
    build_settlement_line,
    compute_observed_return_bases,
    compute_session_return_forecast,
    normalize_rules,
    sanitize_basis_text,
)
from app.routes.admin_utils import (
    _admin_user_emails,
    _admin_user_ids,
    _check_admin_secret,
    admin_account_identity,
)
from app.routes.guess_sync import attach_board_entry_to_existing_daily_game
from app.services.database import get_db, get_db_rw
from app.services.durable_snapshots import read_snapshots
from app.utils import guess_bots
from app.utils.guess_bet_check import get_cached_bet_check_yes_pct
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
    load_five_card_days,
    make_entry_rename_key,
    score_answers,
    score_solo_answers,
    slice_public_board_page,
    summarize_guess_eval_window,
    summarize_user_game_stats,
    today_pt,
    validate_group_code,
    validate_nickname,
    verify_entry_rename_key,
    GuessEditionNotFoundError,
    GuessEditionUnavailableError,
    GuessEditionUnscheduledError,
    GuessInvalidGroupCodeError,
    GuessInvalidSubmissionError,
)
from app.utils.guess_examples import resolve_first_screen_examples
from app.utils.guess_rodeo_bank import (
    RodeoBankUnavailableError,
    load_served_rodeo_cards,
)
from app.utils.rate_limit import _get_async_rl_redis, _router_peer_ip

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/guess", tags=["guess"])

_CLIENT_WINDOW_S = 300
_CLIENT_LIMIT = 8
_RENAME_CLIENT_WINDOW_S = 300
_RENAME_CLIENT_LIMIT = 12
_GROUP_WINDOW_S = 60
_GROUP_LIMIT = 20
_RATE_WINDOW_S = 3600
_RATE_LIMIT = 60
_RATE_DEDUP_WINDOW_S = 86400
_SALT_TTL_S = 172800
_PUBLIC_BOARD_CACHE_TTL_S = 60
_PUBLIC_BOARD_CACHE_PREFIX = "guess_pub:board:v3:"
_EXAMPLES_CACHE_TTL_S = 600
_EXAMPLES_CACHE_PREFIX = "guess_pub:examples:v1:"
_ALL_TOPIC_TOTALS_CACHE_TTL_S = 300
_ALL_TOPIC_TOTALS_CACHE_PREFIX = "guess_pub:all_topic_totals:v2:"
_ALL_TOPIC_TOTALS_WINDOW_DAYS = 30
_LEADER_AND_FRIEND_WINDOW_DAYS = 90

# Process-local cache of `(day_key, salt, from_redis)` plus bounded in-memory
# fallbacks when Redis is unavailable (never logged or returned to clients).
_CACHED_SALT: tuple[str, str, bool] = ("", "", False)
_FALLBACK_SALTS: dict[str, str] = {}
_MEM_BUCKETS: dict[str, tuple[int, int]] = {}
_DAILY_CEILING_LOGGED_DAYS: set[date] = set()
_PUBLIC_BOARD_MEM_CACHE: dict[str, tuple[float, dict]] = {}
_EXAMPLES_MEM_CACHE: dict[str, tuple[float, dict]] = {}
_ALL_TOPIC_TOTALS_MEM_CACHE: dict[str, tuple[float, dict[str, dict[str, int]]]] = {}


def _reset_rate_limits_for_tests() -> None:
    """Clear in-memory fallback burst counters and salt caches between tests."""
    global _CACHED_SALT
    _CACHED_SALT = ("", "", False)
    _FALLBACK_SALTS.clear()
    _MEM_BUCKETS.clear()
    _DAILY_CEILING_LOGGED_DAYS.clear()
    _PUBLIC_BOARD_MEM_CACHE.clear()
    _EXAMPLES_MEM_CACHE.clear()
    _ALL_TOPIC_TOTALS_MEM_CACHE.clear()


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


async def _enforce_guess_rename_burst_limits(request: Request, group_code: str) -> None:
    now_s = int(time.time())
    salt = await _get_daily_rate_limit_salt(now_s)
    rename_count = await _hit_window(
        f"rn:{_ephemeral_client_bucket(request, salt)}",
        _RENAME_CLIENT_WINDOW_S,
        now_s,
    )
    if rename_count > _RENAME_CLIENT_LIMIT:
        raise HTTPException(
            status_code=429,
            detail="Too many name changes from here right now. Please try again in a few minutes.",
        )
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


class GuessEntryRenameRequest(BaseModel):
    """Stateless rename request authenticated by the server-derived entry key."""

    model_config = ConfigDict(extra="forbid")

    entry_key: str = Field(..., min_length=16, max_length=128)
    nickname: str = Field(..., min_length=1, max_length=32)


VALID_CARD_DOWN_REASONS: tuple[str, ...] = (
    "unknown_subject",
    "too_hard",
    "too_obvious",
    "confusing",
    "not_interesting",
)
_DOWN_REASON_COL_BY_NAME: dict[str, str] = {
    "unknown_subject": "down_unknown_subject",
    "too_hard": "down_too_hard",
    "too_obvious": "down_too_obvious",
    "confusing": "down_confusing",
    "not_interesting": "down_not_interesting",
}
_ALL_AGGREGATE_COUNT_COLS: tuple[str, ...] = (
    "card_up",
    "card_down",
    "roast_no",
    "roast_okay",
    "roast_good",
    "roast_funny",
    "roast_too_good",
    "down_unknown_subject",
    "down_too_hard",
    "down_too_obvious",
    "down_confusing",
    "down_not_interesting",
)
_RODEO_CARD_ID_RE = re.compile(r"^srv-(\d+)$")


class GuessCardRatingRequest(BaseModel):
    """Per-card thumbs, optional down-reason (#15020), and 5-face roast rating (#14482 Part 2, 581: C, 588: A)."""

    model_config = ConfigDict(extra="forbid")

    day: date
    card_id: str = Field(..., min_length=1, max_length=80)
    target: Literal["card", "roast"]
    vote: Literal["up", "down", "no", "okay", "good", "funny", "too_good"]
    reason: Optional[
        Literal["unknown_subject", "too_hard", "too_obvious", "confusing", "not_interesting"]
    ] = None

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
        if self.reason is not None and (self.target != "card" or self.vote != "down"):
            raise ValueError("Reason is only accepted for 'card' 'down' votes.")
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
    bucket: str, day_pt_val: date, card_id: str, target: str, vote: str = "1"
) -> bool:
    """Hold one vote per `(reader_bucket, day, card_id, target)` for 24h (zero PII)."""
    dedup_key = f"guess_rl:rate_once:{day_pt_val.isoformat()}:{bucket}:{card_id}:{target}"
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            claimed = await asyncio.wait_for(
                redis_cli.set(dedup_key, vote, nx=True, ex=_RATE_DEDUP_WINDOW_S),
                timeout=1.0,
            )
            return bool(claimed)
        except Exception:
            pass

    now_s = int(time.time())
    if len(_MEM_BUCKETS) > 2048:
        stale = [k for k, (exp, _) in _MEM_BUCKETS.items() if k.startswith("guess_rl:rate_") and exp <= now_s]
        for k in stale[:1024]:
            _MEM_BUCKETS.pop(k, None)
        if len(_MEM_BUCKETS) > 2048:
            _MEM_BUCKETS.clear()

    existing = _MEM_BUCKETS.get(dedup_key)
    if existing is not None and existing[0] > now_s:
        return False
    _MEM_BUCKETS[dedup_key] = (now_s + _RATE_DEDUP_WINDOW_S, 2 if vote == "down" else 1)
    return True


async def _prior_guest_vote_was_down(
    bucket: str, day_pt_val: date, card_id: str
) -> bool:
    """Return True if this guest's claimed 24h card vote was 'down'."""
    dedup_key = f"guess_rl:rate_once:{day_pt_val.isoformat()}:{bucket}:{card_id}:card"
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            raw = await asyncio.wait_for(redis_cli.get(dedup_key), timeout=1.0)
            if isinstance(raw, bytes):
                raw = raw.decode("utf-8", errors="ignore")
            return raw == "down"
        except Exception:
            pass

    now_s = int(time.time())
    existing = _MEM_BUCKETS.get(dedup_key)
    return existing is not None and existing[0] > now_s and existing[1] == 2


async def _claim_rate_reason_slot(
    bucket: str, day_pt_val: date, card_id: str, reason: str
) -> bool:
    """Hold one follow-up down-reason per `(reader_bucket, day, card_id)` for 24h."""
    reason_key = f"guess_rl:rate_reason:{day_pt_val.isoformat()}:{bucket}:{card_id}"
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            claimed = await asyncio.wait_for(
                redis_cli.set(reason_key, reason, nx=True, ex=_RATE_DEDUP_WINDOW_S),
                timeout=1.0,
            )
            return bool(claimed)
        except Exception:
            pass

    now_s = int(time.time())
    if len(_MEM_BUCKETS) > 2048:
        stale = [k for k, (exp, _) in _MEM_BUCKETS.items() if k.startswith("guess_rl:rate_") and exp <= now_s]
        for k in stale[:1024]:
            _MEM_BUCKETS.pop(k, None)
        if len(_MEM_BUCKETS) > 2048:
            _MEM_BUCKETS.clear()

    existing = _MEM_BUCKETS.get(reason_key)
    if existing is not None and existing[0] > now_s:
        return False
    _MEM_BUCKETS[reason_key] = (now_s + _RATE_DEDUP_WINDOW_S, 1)
    return True


async def _release_rate_reason_slot(
    bucket: str, day_pt_val: date, card_id: str
) -> None:
    """Release a claimed 24h guest reason slot when the DB write fails."""
    reason_key = f"guess_rl:rate_reason:{day_pt_val.isoformat()}:{bucket}:{card_id}"
    _MEM_BUCKETS.pop(reason_key, None)
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            await asyncio.wait_for(redis_cli.delete(reason_key), timeout=1.0)
        except Exception as exc:
            logger.warning("guess_rate_reason_slot_release_failed err=%s", type(exc).__name__)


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
    increment_vote: bool = True,
    down_reason: Optional[str] = None,
) -> None:
    cols_to_increment: list[str] = []
    if increment_vote:
        cols_to_increment.append(_RATING_COL_BY_KEY[(target, vote)])
    if down_reason is not None:
        cols_to_increment.append(_DOWN_REASON_COL_BY_NAME[down_reason])
    if not cols_to_increment:
        return

    try:
        bind = db.get_bind()
    except Exception:
        bind = None
    dialect_name = bind.dialect.name if bind is not None else ""

    if dialect_name == "postgresql":
        insert_vals = {
            "day_pt": day_pt_val,
            "card_id": card_id,
            **{c: (1 if c in cols_to_increment else 0) for c in _ALL_AGGREGATE_COUNT_COLS},
            "updated_at": now_utc,
        }
        update_set = {
            **{c: getattr(GuessCardRating, c) + 1 for c in cols_to_increment},
            "updated_at": now_utc,
        }
        stmt = (
            pg_insert(GuessCardRating)
            .values(**insert_vals)
            .on_conflict_do_update(
                index_elements=["day_pt", "card_id"],
                set_=update_set,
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
                **{c: (1 if c in cols_to_increment else 0) for c in _ALL_AGGREGATE_COUNT_COLS},
                updated_at=now_utc,
            )
        )
    else:
        for col_name in cols_to_increment:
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

    clean_cid = payload.card_id.strip()
    rodeo_match = _RODEO_CARD_ID_RE.match(clean_cid)
    if rodeo_match is not None:
        if payload.target == "roast":
            raise HTTPException(
                status_code=422, detail="Only slider cards show roast lines to rate."
            )
        today_pt_val = today_pt()
        if not (
            today_pt_val - timedelta(days=30)
            <= payload.day
            <= today_pt_val + timedelta(days=1)
        ):
            raise HTTPException(status_code=404, detail="Rodeo card not found for day.")
        rodeo_card_id = int(rodeo_match.group(1))
        rodeo_exists = await db.scalar(
            select(GuessRodeoCard.id).where(GuessRodeoCard.id == rodeo_card_id)
        )
        if rodeo_exists is None:
            raise HTTPException(status_code=404, detail="Rodeo card not found.")
    else:
        edition = await db.scalar(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt == payload.day)
        )
        if (
            edition is None
            or not isinstance(edition.pack_json, dict)
            or edition.pack_json.get("status") == "draft"
        ):
            raise HTTPException(status_code=404, detail="Daily edition not found.")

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
    increment_vote = True
    down_reason = payload.reason
    guest_vote_slot_claimed = False
    guest_reason_slot_claimed = False

    if current_user is not None:
        user_id = int(current_user.id)
        existing_row = (
            await db.execute(
                select(
                    GuessCardUserRating.id,
                    GuessCardUserRating.vote,
                    GuessCardUserRating.reason,
                ).where(
                    GuessCardUserRating.user_id == user_id,
                    GuessCardUserRating.day_pt == payload.day,
                    GuessCardUserRating.card_id == clean_cid,
                    GuessCardUserRating.target == payload.target,
                )
            )
        ).first()
        if existing_row is not None:
            if (
                down_reason is not None
                and existing_row.vote == "down"
                and existing_row.reason is None
            ):
                upd = await db.execute(
                    sa_update(GuessCardUserRating)
                    .where(
                        GuessCardUserRating.id == existing_row.id,
                        GuessCardUserRating.vote == "down",
                        GuessCardUserRating.reason.is_(None),
                    )
                    .values(reason=down_reason)
                )
                if int(getattr(upd, "rowcount", 0) or 0) == 0:
                    return {
                        "status": "already_recorded",
                        "day": payload.day.isoformat(),
                        "card_id": clean_cid,
                        "target": payload.target,
                        "vote": payload.vote,
                    }
                increment_vote = False
            else:
                return {
                    "status": "already_recorded",
                    "day": payload.day.isoformat(),
                    "card_id": clean_cid,
                    "target": payload.target,
                    "vote": payload.vote,
                }
        else:
            try:
                async with db.begin_nested():
                    db.add(
                        GuessCardUserRating(
                            user_id=user_id,
                            day_pt=payload.day,
                            card_id=clean_cid,
                            target=payload.target,
                            vote=payload.vote,
                            reason=down_reason,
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
        vote_claimed = await _claim_rate_vote_slot(
            reader_bucket, payload.day, clean_cid, payload.target, payload.vote
        )
        if vote_claimed:
            guest_vote_slot_claimed = True
            if down_reason is not None:
                guest_reason_slot_claimed = await _claim_rate_reason_slot(
                    reader_bucket, payload.day, clean_cid, down_reason
                )
                if not guest_reason_slot_claimed:
                    down_reason = None
        else:
            if down_reason is None or not await _prior_guest_vote_was_down(
                reader_bucket, payload.day, clean_cid
            ):
                return {
                    "status": "already_recorded",
                    "day": payload.day.isoformat(),
                    "card_id": clean_cid,
                    "target": payload.target,
                    "vote": payload.vote,
                }
            if not await _claim_rate_reason_slot(
                reader_bucket, payload.day, clean_cid, down_reason
            ):
                return {
                    "status": "already_recorded",
                    "day": payload.day.isoformat(),
                    "card_id": clean_cid,
                    "target": payload.target,
                    "vote": payload.vote,
                }
            guest_reason_slot_claimed = True
            increment_vote = False

    try:
        await _increment_aggregate_card_rating(
            db,
            day_pt_val=payload.day,
            card_id=clean_cid,
            target=payload.target,
            vote=payload.vote,
            now_utc=now_utc,
            increment_vote=increment_vote,
            down_reason=down_reason,
        )
        await db.commit()
    except Exception:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        if guest_vote_slot_claimed:
            await _release_rate_vote_slot(
                reader_bucket, payload.day, clean_cid, payload.target
            )
        if guest_reason_slot_claimed:
            await _release_rate_reason_slot(reader_bucket, payload.day, clean_cid)
        raise

    response_payload: dict[str, str] = {
        "status": "recorded",
        "day": payload.day.isoformat(),
        "card_id": clean_cid,
        "target": payload.target,
        "vote": payload.vote,
    }
    if down_reason is not None:
        response_payload["reason"] = down_reason
    return response_payload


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
        current_pt = today_pt()
        if day is None and edition.day_pt != current_pt:
            # First undated read can span Pacific midnight; keep explicit ?day= pinned.
            edition = await get_or_freeze_daily_edition(db, current_pt)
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

    return {
        "day": edition.day_pt.isoformat(),
        "today_day": current_pt.isoformat(),
        "is_today": edition.day_pt == current_pt,
        "edition_code": edition.edition_code,
        "frozen_at": edition.frozen_at.isoformat(),
        "bet_check_yes_pct": await get_cached_bet_check_yes_pct(redis_cli=_get_async_rl_redis()),
        "pack": attach_follow_targets_to_pack(edition.pack_json, edition.source_snapshot),
    }


@router.post("/solo/entries", status_code=200)
async def submit_solo_guess_entry(
    payload: GuessSoloEntrySubmission,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    """Accept and score a solo Step-1 (5 Easy cards) or full 15-card finish without identity."""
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

    return {
        "day": edition.day_pt.isoformat(),
        "edition_code": edition.edition_code,
        **scored,
    }


async def _load_all_topic_totals(
    db: AsyncSession,
    *,
    today: date,
) -> dict[str, dict[str, int]]:
    """Return bounded (last 30 PT days) Daily community topic totals, cached for 5m."""
    cutoff_day = today - timedelta(days=_ALL_TOPIC_TOTALS_WINDOW_DAYS - 1)
    cache_key = f"{today.isoformat()}:{cutoff_day.isoformat()}"
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            raw = await asyncio.wait_for(
                redis_cli.get(f"{_ALL_TOPIC_TOTALS_CACHE_PREFIX}{cache_key}"),
                timeout=1.0,
            )
            decoded = _decode_redis_str(raw)
            if decoded:
                parsed = json.loads(decoded)
                if isinstance(parsed, dict):
                    return parsed
        except Exception as exc:
            logger.warning("guess_stats_all_topic_totals_cache_read_failed err=%s", type(exc).__name__)

    bind = db.get_bind()
    dialect_name = getattr(getattr(bind, "dialect", None), "name", "")
    if dialect_name != "sqlite":
        cached = _ALL_TOPIC_TOTALS_MEM_CACHE.get(cache_key)
        if cached is not None:
            exp_mono, snapshot = cached
            if time.monotonic() < exp_mono:
                return snapshot
            _ALL_TOPIC_TOTALS_MEM_CACHE.pop(cache_key, None)

    # #15642 Slice 5 ("each topic against everyone"): community-wide Daily topic
    # totals over a bounded 30-day Pacific window (`all_accuracy` / `all_cards` in
    # `/me/stats`). Also counts distinct users per topic so `/me/stats` can exclude
    # the reader and require at least 5 other players before showing "all".
    topic_rows = (
        await db.execute(
            select(
                GuessUserAnswer.topic,
                func.count(GuessUserAnswer.id),
                func.sum(
                    case(
                        (
                            or_(
                                GuessUserAnswer.is_correct.is_(True),
                                and_(
                                    GuessUserAnswer.is_correct.is_(None),
                                    GuessUserAnswer.points > 0,
                                ),
                            ),
                            1,
                        ),
                        else_=0,
                    )
                ),
                func.count(func.distinct(GuessUserAnswer.user_id)),
            )
            .where(
                GuessUserAnswer.game_kind == "daily",
                GuessUserAnswer.day_pt >= cutoff_day,
            )
            .group_by(GuessUserAnswer.topic)
        )
    ).all()

    totals: dict[str, dict[str, int]] = {}
    for raw_topic, total_cards, total_hits, player_count in topic_rows:
        t_name = str(raw_topic or "Other").strip() or "Other"
        bucket = totals.setdefault(t_name, {"cards": 0, "hits": 0, "players": 0})
        bucket["cards"] += int(total_cards or 0)
        bucket["hits"] += int(total_hits or 0)
        bucket["players"] += int(player_count or 0)

    if redis_cli is not None:
        try:
            await asyncio.wait_for(
                redis_cli.set(
                    f"{_ALL_TOPIC_TOTALS_CACHE_PREFIX}{cache_key}",
                    json.dumps(totals, separators=(",", ":")),
                    ex=_ALL_TOPIC_TOTALS_CACHE_TTL_S,
                ),
                timeout=1.0,
            )
        except Exception as exc:
            logger.warning("guess_stats_all_topic_totals_cache_write_failed err=%s", type(exc).__name__)
    if dialect_name != "sqlite":
        if len(_ALL_TOPIC_TOTALS_MEM_CACHE) > 8:
            _ALL_TOPIC_TOTALS_MEM_CACHE.clear()
        _ALL_TOPIC_TOTALS_MEM_CACHE[cache_key] = (
            time.monotonic() + _ALL_TOPIC_TOTALS_CACHE_TTL_S,
            totals,
        )
    return totals


async def _load_bots_record(
    db: AsyncSession,
    games: list[GuessUserGame],
    editions_by_day: dict[date, dict],
) -> Optional[dict[str, int]]:
    """The player's days against the AI bots (#15273), or None when there are none or they can't be read."""
    # A "daily" row can hold only the first five cards. It counts once all fifteen are played, as the bots' do.
    by_identity = {
        guess_bots.snapshot_identity(row.day_pt.isoformat()): row
        for row in games
        if row.day_pt in editions_by_day and int(row.cards_count or 0) == guess_bots.CARDS
    }
    reads = await read_snapshots(
        db, by_identity, expected_version=guess_bots.SCHEMA_VERSION, max_age_s=float("inf")
    )
    if any(not read.ok and not read.missing for read in reads.values()):
        # Part of a record would be a wrong one.
        return None
    return guess_bots.record_against(
        (int(row.score or 0), reads[identity].envelope.payload, editions_by_day[row.day_pt])
        for identity, row in by_identity.items()
        if reads[identity].envelope is not None
    )


@router.get("/me/stats", status_code=200)
async def get_my_guess_stats(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return signed-in player's Pacific-day streak, best/average score, and topic accuracy."""
    uid = int(current_user.id)
    today = today_pt()
    try:
        daily_games = list(
            (
                await db.scalars(
                    select(GuessUserGame)
                    .where(
                        GuessUserGame.user_id == uid,
                        GuessUserGame.game_kind == "daily",
                    )
                    .order_by(GuessUserGame.day_pt.asc(), GuessUserGame.id.asc())
                )
            ).all()
        )
        answers = list(
            (
                await db.scalars(
                    select(GuessUserAnswer)
                    .where(
                        GuessUserAnswer.user_id == uid,
                        GuessUserAnswer.game_kind == "daily",
                    )
                    .order_by(GuessUserAnswer.answered_at.asc(), GuessUserAnswer.id.asc())
                )
            ).all()
        )
        five_card_days = await load_five_card_days(db, user_id=uid, today=today)
    except (OperationalError, ProgrammingError) as exc:
        err_text = str(exc)
        if "guess_user_games" in err_text or "guess_user_answers" in err_text:
            return {
                "available": False,
                "error": "table_missing",
                **summarize_user_game_stats([], [], today=today),
            }
        raise

    editions_by_day: dict[date, dict] = {}
    all_topic_totals: dict[str, dict[str, int]] = {}
    friend_entries: list[dict] = []
    bots_record: Optional[dict[str, int]] = None

    if daily_games:
        global_topic_totals = await _load_all_topic_totals(db, today=today)
        totals_cutoff = today - timedelta(days=_ALL_TOPIC_TOTALS_WINDOW_DAYS - 1)
        own_window_totals: dict[str, list[int]] = {}
        for ans in answers:
            if ans.day_pt is None or ans.day_pt < totals_cutoff:
                continue
            t_name = str(ans.topic or "Other").strip() or "Other"
            own_bucket = own_window_totals.setdefault(t_name, [0, 0])
            own_bucket[0] += 1
            is_hit = (
                bool(ans.is_correct)
                if ans.is_correct is not None
                else int(ans.points or 0) > 0
            )
            if is_hit:
                own_bucket[1] += 1
        for t_name, row in global_topic_totals.items():
            own_c, own_h = own_window_totals.get(t_name, [0, 0])
            other_c = max(0, int(row.get("cards") or 0) - own_c)
            other_h = max(0, int(row.get("hits") or 0) - own_h)
            other_p = max(0, int(row.get("players") or 0) - (1 if own_c > 0 else 0))
            all_topic_totals[t_name] = {
                "cards": other_c,
                "hits": other_h,
                "players": other_p,
            }

        recent_cutoff = today - timedelta(days=_LEADER_AND_FRIEND_WINDOW_DAYS - 1)
        recent_games = [row for row in daily_games if row.day_pt >= recent_cutoff]
        played_days = sorted({row.day_pt for row in recent_games})
        editions = (
            list(
                (
                    await db.scalars(
                        select(GuessDailyEdition).where(
                            GuessDailyEdition.day_pt.in_(played_days)
                        )
                    )
                ).all()
            )
            if played_days
            else []
        )
        for ed in editions:
            if isinstance(ed.pack_json, dict):
                editions_by_day[ed.day_pt] = ed.pack_json

        entry_ids = [
            int(row.board_entry_id)
            for row in recent_games
            if row.board_entry_id is not None
        ]
        if entry_ids:
            my_entries = list(
                (
                    await db.scalars(
                        select(GuessGroupEntry).where(
                            GuessGroupEntry.id.in_(entry_ids),
                            GuessGroupEntry.group_code != "",
                        )
                    )
                ).all()
            )
            game_score_by_entry = {
                int(row.board_entry_id): int(row.score or 0)
                for row in daily_games
                if row.board_entry_id is not None
            }
            group_context: dict[tuple[date, str], tuple[int, int]] = {}
            for my_entry in my_entries:
                group_context[(my_entry.day_pt, my_entry.group_code)] = (
                    int(my_entry.id),
                    game_score_by_entry.get(int(my_entry.id), 0),
                )
            if group_context:
                ctx_days = sorted({k[0] for k in group_context})
                ctx_codes = sorted({k[1] for k in group_context})
                sibling_rows = list(
                    (
                        await db.scalars(
                            select(GuessGroupEntry).where(
                                GuessGroupEntry.day_pt.in_(ctx_days),
                                GuessGroupEntry.group_code.in_(ctx_codes),
                                GuessGroupEntry.hidden_at.is_(None),
                            )
                        )
                    ).all()
                )
                for sib in sibling_rows:
                    ctx = group_context.get((sib.day_pt, sib.group_code))
                    if ctx is None or int(sib.id) == ctx[0]:
                        continue
                    pack = editions_by_day.get(sib.day_pt)
                    if not pack:
                        continue
                    try:
                        opp_scored = score_answers(pack, sib.answers, sib.step_times)
                    except GuessInvalidSubmissionError:
                        continue
                    friend_entries.append(
                        {
                            "day_pt": sib.day_pt,
                            "group_code": sib.group_code,
                            "nickname": sib.nickname,
                            "my_points": ctx[1],
                            "opp_points": int(opp_scored["points"]),
                        }
                    )

        bots_record = await _load_bots_record(db, recent_games, editions_by_day)

    return {
        "available": True,
        "error": None,
        **summarize_user_game_stats(
            daily_games,
            answers,
            today=today,
            editions_by_day=editions_by_day,
            all_topic_totals=all_topic_totals,
            friend_entries=friend_entries,
            five_card_days=five_card_days,
        ),
        "bots_record": bots_record,
    }


@router.get("/board")
async def get_public_guess_board(
    response: Response,
    day: Optional[date] = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=25, ge=1, le=100),
    entry_id: Optional[int] = Query(default=None),
    typed_names: bool = Query(default=False),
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
    if snapshot is not None and entry_id is not None:
        aliases = snapshot.get("_entry_id_aliases") or {}
        lookup_id = aliases.get(str(entry_id), entry_id)
        if not any(row["entry_id"] == lookup_id for row in snapshot["entries"]):
            # A read begun before submission can refill the cache after invalidation.
            visible_id = await db.scalar(
                select(GuessGroupEntry.id).where(
                    GuessGroupEntry.id == entry_id,
                    GuessGroupEntry.day_pt == target_day,
                    GuessGroupEntry.hidden_at.is_(None),
                )
            )
            if visible_id is not None:
                snapshot = None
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
        if (entry_id is not None or typed_names)
        else f"public, max-age={_PUBLIC_BOARD_CACHE_TTL_S}"
    )
    return slice_public_board_page(
        snapshot,
        page=page,
        page_size=page_size,
        entry_id=entry_id,
        include_typed_names=typed_names,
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


async def _attach_group_entry_to_existing_daily_game(
    db: AsyncSession,
    *,
    user_id: int,
    day_pt: date,
    board_entry_id: int,
    group_code: str,
) -> bool:
    """Best-effort attachment of the accepted group receipt to a saved Daily."""
    try:
        async with db.begin_nested():
            return await attach_board_entry_to_existing_daily_game(
                db,
                user_id=user_id,
                day_pt=day_pt,
                board_entry_id=board_entry_id,
                group_code=group_code,
            )
    except IntegrityError as exc:
        logger.warning("group/entries guess_user_games concurrent conflict: %s", exc)
    except (OperationalError, ProgrammingError) as exc:
        err_text = str(exc)
        if "guess_user_games" not in err_text and "guess_user_answers" not in err_text:
            raise
        logger.warning("group/entries guess_user_games unavailable: %s", exc)
    return False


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

    async def _existing_entry_response(entry: GuessGroupEntry) -> dict[str, Any]:
        entry_id = int(entry.id)
        # Equal picks and rounded times deduplicate the board. Only a
        # same-nickname retry may also fill the account's empty link.
        if current_user is not None and entry.nickname_lower == nickname.lower():
            if await _attach_group_entry_to_existing_daily_game(
                db,
                user_id=int(current_user.id),
                day_pt=edition.day_pt,
                board_entry_id=entry_id,
                group_code=clean_code,
            ):
                await db.commit()
                await _invalidate_public_board_cache(edition.day_pt.isoformat())
        response.status_code = 200
        board_payload = await build_group_board_payload(db, edition, clean_code)
        return {
            **board_payload,
            "entry_id": entry_id,
        }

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
            return await _existing_entry_response(existing)
        raise HTTPException(
            status_code=409,
            detail="That nickname already finished in this group today.",
        )

    same_game_rows = (
        await db.scalars(
            select(GuessGroupEntry)
            .where(
                GuessGroupEntry.day_pt == edition.day_pt,
                GuessGroupEntry.group_code == clean_code,
                GuessGroupEntry.hidden_at.is_(None),
            )
            .order_by(GuessGroupEntry.id.asc())
        )
    ).all()
    for prior in same_game_rows:
        if (
            list(prior.answers) == scored["answers"]
            and list(prior.step_times) == scored["step_times"]
        ):
            return await _existing_entry_response(prior)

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
    entry_id = int(entry.id)
    if current_user is not None:
        await _attach_group_entry_to_existing_daily_game(
            db,
            user_id=int(current_user.id),
            day_pt=edition.day_pt,
            board_entry_id=entry_id,
            group_code=clean_code,
        )
    await db.commit()
    await _invalidate_public_board_cache(edition.day_pt.isoformat())
    board_payload = await build_group_board_payload(db, edition, clean_code)
    entry_key = make_entry_rename_key(entry_id)
    out = {
        **board_payload,
        "entry_id": entry_id,
    }
    if entry_key:
        out["entry_key"] = entry_key
    return out


@router.patch("/groups/{group_code}/entries/{entry_id}")
async def rename_guess_group_entry(
    group_code: str,
    entry_id: int,
    payload: GuessEntryRenameRequest,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    """Rename one stored group-board entry using its stateless HMAC entry key."""
    try:
        clean_code = validate_group_code(group_code)
    except GuessInvalidGroupCodeError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if entry_id <= 0:
        raise HTTPException(status_code=404, detail="Board entry not found.")

    await _enforce_guess_rename_burst_limits(request, clean_code)

    nickname, refusal_msg = validate_nickname(payload.nickname)
    if refusal_msg or not nickname:
        return JSONResponse(
            status_code=422,
            content={
                "detail": refusal_msg or "Please pick another nickname.",
                "reason": "nickname_refused",
            },
        )

    if not verify_entry_rename_key(entry_id, payload.entry_key):
        raise HTTPException(status_code=403, detail="Invalid key for this board entry.")

    entry = await db.scalar(
        select(GuessGroupEntry).where(
            GuessGroupEntry.id == entry_id,
            GuessGroupEntry.group_code == clean_code,
            GuessGroupEntry.hidden_at.is_(None),
        )
    )
    if entry is None:
        raise HTTPException(status_code=404, detail="Board entry not found.")

    await _acquire_advisory_lock(
        db, GROUP_LOCK_NS, group_lock_key(entry.day_pt, clean_code)
    )

    collision = await db.scalar(
        select(GuessGroupEntry.id).where(
            GuessGroupEntry.day_pt == entry.day_pt,
            GuessGroupEntry.group_code == clean_code,
            GuessGroupEntry.nickname_lower == nickname.lower(),
            GuessGroupEntry.id != entry.id,
        )
    )
    if collision is not None:
        raise HTTPException(
            status_code=409,
            detail="That nickname already finished in this group today.",
        )

    try:
        edition = await get_or_freeze_daily_edition(db, entry.day_pt)
    except GuessEditionNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except GuessEditionUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    entry.nickname = nickname
    entry.nickname_lower = nickname.lower()
    await db.flush()
    await db.commit()
    await _invalidate_public_board_cache(entry.day_pt.isoformat())
    board_payload = await build_group_board_payload(db, edition, clean_code)
    return {
        **board_payload,
        "entry_id": int(entry.id),
    }


_REPORT_WINDOW_S = 3600
_REPORT_LIMIT = 5


async def _enforce_report_burst_limit(request: Request) -> None:
    now_s = int(time.time())
    salt = await _get_daily_rate_limit_salt(now_s)
    bucket = _ephemeral_client_bucket(request, salt)
    report_count = await _hit_window(f"rpt:{bucket}", _REPORT_WINDOW_S, now_s)
    if report_count > _REPORT_LIMIT:
        raise HTTPException(
            status_code=429,
            detail="Too many reports sent from here right now. Please try again later.",
        )


class ReportGuessEntryRequest(BaseModel):
    day: date
    group_code: Optional[str] = Field(default=None, max_length=24)
    reason: Optional[str] = Field(default=None, max_length=200)


@router.post("/entries/{entry_id}/report")
async def report_guess_entry(
    entry_id: int,
    body: ReportGuessEntryRequest,
    request: Request,
    db: AsyncSession = Depends(get_db_rw),
):
    """Hide a reported board entry at once (807: A, #15642) and log to admin BugReport."""
    await _enforce_report_burst_limit(request)

    clean_group: Optional[str] = None
    if body.group_code is not None and body.group_code.strip():
        try:
            clean_group = validate_group_code(body.group_code.strip())
        except GuessInvalidGroupCodeError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    entry = await db.scalar(
        select(GuessGroupEntry).where(GuessGroupEntry.id == entry_id)
    )
    if entry is None or entry.day_pt != body.day:
        raise HTTPException(status_code=404, detail="Entry not found on that board.")
    if clean_group is not None and entry.group_code != clean_group:
        raise HTTPException(status_code=404, detail="Entry not found on that board.")

    if entry.hidden_at is not None:
        return {
            "status": "reported",
            "entry_id": int(entry.id),
            "day": entry.day_pt.isoformat(),
        }

    entry.hidden_at = datetime.now(timezone.utc)
    clean_reason = (body.reason or "").strip()
    db.add(
        BugReport(
            category="guess_board_report",
            status="new",
            description=(
                f"Board entry {int(entry.id)} ({entry.day_pt.isoformat()}) reported"
                + (f": {clean_reason}" if clean_reason else "")
            ),
            app_state={
                "kind": "guess_board_name_report",
                "entry_id": int(entry.id),
                "day_pt": entry.day_pt.isoformat(),
                "reported_name": entry.nickname,
                "reason": clean_reason or None,
                "already_hidden": False,
            },
        )
    )
    await db.commit()
    await _invalidate_public_board_cache(entry.day_pt.isoformat())
    return {
        "status": "reported",
        "entry_id": int(entry.id),
        "day": entry.day_pt.isoformat(),
    }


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
    if entry.hidden_non_restorable:
        raise HTTPException(status_code=409, detail="Entry cannot be restored.")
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
                or_(
                    GuessGroupEntry.hidden_non_restorable.is_(None),
                    GuessGroupEntry.hidden_non_restorable.is_(False),
                ),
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

    return_grades_available = True
    return_grades_error: Optional[str] = None
    return_grades_rows: list[dict] = []
    latest_run_info: Optional[dict] = None
    model_behind_plain_14d = False
    signed_in_players_today = 0
    try:
        grade_rows = (
            await db.scalars(
                select(GuessReturnDailyGrade)
                .where(GuessReturnDailyGrade.day_pt <= target_end)
                .order_by(GuessReturnDailyGrade.day_pt.desc())
                .limit(14)
            )
        ).all()
        signed_in_players_today = int(
            await db.scalar(
                select(func.count(GuessReturnUserForecast.id)).where(
                    GuessReturnUserForecast.day_pt == target_end
                )
            )
            or 0
        )
        return_grades_rows = [
            {
                "day": g.day_pt.isoformat(),
                "n_graded": int(g.n_graded or 0),
                "actual_return_rate": g.actual_return_rate,
                "plain_rate_pct": int(g.plain_rate_pct) if g.plain_rate_pct is not None else None,
                "model_brier": g.model_brier,
                "plain_brier": g.plain_brier,
                "model_beats_plain": g.model_beats_plain,
                "trailing_14d_days": int(g.trailing_14d_days or 0),
                "trailing_14d_model_brier": g.trailing_14d_model_brier,
                "trailing_14d_plain_brier": g.trailing_14d_plain_brier,
                "model_behind_plain_14d": bool(g.model_behind_plain_14d),
            }
            for g in grade_rows
        ]
        if grade_rows:
            model_behind_plain_14d = bool(grade_rows[0].model_behind_plain_14d)
        run_row = await db.scalar(
            select(GuessReturnModelRun).order_by(GuessReturnModelRun.day_pt.desc()).limit(1)
        )
        if run_row is not None:
            latest_run_info = {
                "day": run_row.day_pt.isoformat(),
                "status": run_row.status,
                "model_name": run_row.model_name,
                "plain_rate_pct": (
                    int(run_row.plain_rate_pct) if run_row.plain_rate_pct is not None else None
                ),
                "estimated_cost_usd": float(run_row.estimated_cost_usd or 0.0),
                "cap_usd": float(run_row.cap_usd or MAX_RETURN_FORECAST_COST_USD_PER_DAY),
            }
    except (OperationalError, ProgrammingError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        return_grades_available = False
        if _is_missing_table_error(exc):
            return_grades_error = "table_missing"
        else:
            return_grades_error = "query_failed"
            logger.exception("eval-summary guess_return_forecast query failed: %s", exc)

    observed_bases_admin = await compute_observed_return_bases(db, as_of_day=today_pt())

    return {
        "authorized": True,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "ratings_available": ratings_available,
        "ratings_error": ratings_error,
        "signed_in_ratings_available": signed_in_ratings_available,
        "signed_in_ratings_error": signed_in_ratings_error,
        "return_forecast_available": return_grades_available,
        "return_forecast_error": return_grades_error,
        "return_forecast_grades": {
            "days": return_grades_rows,
            "latest_run": latest_run_info,
            "model_behind_plain_14d": model_behind_plain_14d,
            "daily_cap_usd": MAX_RETURN_FORECAST_COST_USD_PER_DAY,
            "signed_in_players_today": signed_in_players_today,
            "small_sample_threshold": RETURN_FORECAST_SMALL_SAMPLE_THRESHOLD,
            "observed_bases": observed_bases_admin,
        },
        **summary,
    }


async def _account_played_before_day(
    db: AsyncSession, *, user_id: int, day: date
) -> bool:
    """Return True if a signed-in user has prior /guess activity before `day` (Call 134)."""
    try:
        async with db.begin_nested():
            prior_rating = await db.scalar(
                select(GuessCardUserRating.id)
                .where(
                    GuessCardUserRating.user_id == user_id,
                    GuessCardUserRating.day_pt < day,
                )
                .limit(1)
            )
            if prior_rating is not None:
                return True
    except (OperationalError, ProgrammingError):
        # Optional table may not exist before migrations run.
        pass

    try:
        async with db.begin_nested():
            prior_play = await db.scalar(
                select(GuessUserGame.id)
                .where(
                    GuessUserGame.user_id == user_id,
                    GuessUserGame.game_kind == "daily",
                    GuessUserGame.day_pt < day,
                )
                .limit(1)
            )
            if prior_play is not None:
                return True
    except (OperationalError, ProgrammingError):
        # Optional table may not exist before migrations run.
        pass

    return False


@router.get("/return-forecast")
async def get_guess_return_forecast(
    current_user: Optional[User] = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
):
    """Serve first-session return-forecast rules and once-only first-return grade (Call 134, #14564)."""
    day = today_pt()
    rules = normalize_rules(DEFAULT_SESSION_RULES)
    try:
        run_row = await db.scalar(
            select(GuessReturnModelRun)
            .where(GuessReturnModelRun.day_pt <= day)
            .order_by(GuessReturnModelRun.day_pt.desc())
            .limit(1)
        )
        if run_row is not None and isinstance(run_row.rules_json, dict):
            rules = normalize_rules(run_row.rules_json)
        has_today_observed = (
            run_row is not None
            and run_row.day_pt == day
            and isinstance(run_row.rules_json, dict)
            and isinstance(run_row.rules_json.get("observed_bases"), dict)
        )
        if not has_today_observed:
            rules["observed_bases"] = await compute_observed_return_bases(db, as_of_day=day)
    except (OperationalError, ProgrammingError):
        return {
            "mode": "session",
            "stage": "first_session",
            "day": day.isoformat(),
            "base_pct": None,
            "basis": TOO_FEW_PLAYERS_LINE,
            "rules": rules,
            "self_forecast": None,
            "asks_accepted": [],
            "yesterday": None,
        }

    plain_eval = compute_session_return_forecast(rules, {})
    base_pct: Optional[int] = (
        int(plain_eval["pct"]) if plain_eval.get("pct") is not None else None
    )
    basis = sanitize_basis_text(plain_eval.get("basis"), TOO_FEW_PLAYERS_LINE)
    mode = "session"
    stage = "first_session"
    self_forecast: Optional[str] = None
    asks_accepted: list[str] = []
    yesterday_payload: Optional[dict] = None

    if current_user is not None:
        uid = int(current_user.id)
        try:
            first_row = await db.scalar(
                select(GuessReturnUserForecast)
                .where(
                    GuessReturnUserForecast.user_id == uid,
                    GuessReturnUserForecast.day_pt <= day,
                )
                .order_by(GuessReturnUserForecast.day_pt.asc())
                .limit(1)
            )
            if first_row is not None:
                mode = "account"
                if first_row.day_pt == day:
                    stage = "first_session"
                    base_pct = (
                        int(first_row.predicted_pct)
                        if first_row.predicted_pct is not None
                        else None
                    )
                    basis = sanitize_basis_text(first_row.basis_text, basis)
                    if first_row.self_forecast in SELF_FORECAST_VALUES:
                        self_forecast = first_row.self_forecast
                    if isinstance(first_row.asks_accepted, list):
                        asks_accepted = [
                            str(item)
                            for item in first_row.asks_accepted
                            if item in ASK_ACCEPTED_VALUES
                        ]
                else:
                    sig = first_row.signals_json if isinstance(first_row.signals_json, dict) else {}
                    if sig.get("grade_shown") or first_row.predicted_pct is None:
                        stage = "done"
                    else:
                        stage = "first_return"
                        returned = (
                            True
                            if first_row.day_pt == day - timedelta(days=1)
                            else bool(first_row.returned_next_day)
                        )
                        pred_pct = int(first_row.predicted_pct)
                        yesterday_payload = {
                            "day": first_row.day_pt.isoformat(),
                            "predicted_pct": pred_pct,
                            "returned": returned,
                            "line": build_settlement_line(pred_pct, returned),
                        }
            elif await _account_played_before_day(db, user_id=uid, day=day):
                mode = "account"
                stage = "done"
        except (OperationalError, ProgrammingError):
            yesterday_payload = None

    return {
        "mode": mode,
        "stage": stage,
        "day": day.isoformat(),
        "base_pct": base_pct,
        "basis": basis,
        "rules": rules,
        "self_forecast": self_forecast,
        "asks_accepted": asks_accepted,
        "yesterday": yesterday_payload,
    }


class ReturnForecastActivityIn(BaseModel):
    """Signed-in /guess first-session checkpoint and first-return grade acknowledgement (Call 134, 627: A)."""

    model_config = ConfigDict(extra="forbid")

    day_pt: Optional[date] = None
    stage: Literal["started", "easy_finished", "all_finished", "grade_shown", "signal_update"] = "started"
    self_forecast: Optional[Literal["yes", "maybe", "no"]] = None
    ask_accepted: Optional[Literal["challenge", "follow", "reminder", "account"]] = None


@router.post("/return-forecast/activity")
async def record_guess_return_activity(
    body: ReturnForecastActivityIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_rw),
):
    """Record first-session play or mark the one-time first-return grade as shown."""
    day = body.day_pt or today_pt()
    if abs((day - today_pt()).days) > 1:
        raise HTTPException(status_code=422, detail="day_pt out of range")
    now = datetime.now(timezone.utc)
    uid = int(current_user.id)
    out_pct: Optional[int] = None
    out_basis: Optional[str] = None
    out_self_forecast: Optional[str] = None
    out_asks_accepted: list[str] = []

    try:
        first_row = await db.scalar(
            select(GuessReturnUserForecast)
            .where(GuessReturnUserForecast.user_id == uid)
            .order_by(GuessReturnUserForecast.day_pt.asc())
            .limit(1)
        )
        run_row = await db.scalar(
            select(GuessReturnModelRun)
            .where(GuessReturnModelRun.day_pt <= day)
            .order_by(GuessReturnModelRun.day_pt.desc())
            .limit(1)
        )
        rules = normalize_rules(run_row.rules_json if run_row and isinstance(run_row.rules_json, dict) else None)
        has_today_observed = (
            run_row is not None
            and run_row.day_pt == day
            and isinstance(run_row.rules_json, dict)
            and isinstance(run_row.rules_json.get("observed_bases"), dict)
        )
        if not has_today_observed:
            rules["observed_bases"] = await compute_observed_return_bases(db, as_of_day=day)

        if first_row is None:
            if body.stage == "grade_shown" or await _account_played_before_day(db, user_id=uid, day=day):
                return {"recorded": False, "day": day.isoformat(), "stage": body.stage}
            sig: dict = {
                "stage": body.stage,
                "easy_finished": body.stage in ("easy_finished", "all_finished"),
                "all_finished": body.stage == "all_finished",
            }
            out_self_forecast = body.self_forecast
            if out_self_forecast is not None:
                for val in SELF_FORECAST_VALUES:
                    sig[f"self_{val}"] = val == out_self_forecast
            if body.ask_accepted is not None:
                out_asks_accepted = [body.ask_accepted]
                sig[f"ask_{body.ask_accepted}"] = True
            eval_res = compute_session_return_forecast(rules, sig)
            out_pct = int(eval_res["pct"]) if eval_res.get("pct") is not None else None
            out_basis = sanitize_basis_text(eval_res.get("basis"), TOO_FEW_PLAYERS_LINE)
            db.add(
                GuessReturnUserForecast(
                    day_pt=day,
                    user_id=uid,
                    predicted_pct=out_pct,
                    basis_text=out_basis,
                    signals_json=sig,
                    self_forecast=out_self_forecast,
                    asks_accepted=list(out_asks_accepted),
                    played_at=now,
                    created_at=now,
                )
            )
            await db.commit()
        elif first_row.day_pt == day:
            if body.stage != "grade_shown":
                sig = dict(first_row.signals_json) if isinstance(first_row.signals_json, dict) else {}
                if body.stage != "signal_update" or not sig.get("stage"):
                    sig["stage"] = body.stage
                sig["easy_finished"] = bool(sig.get("easy_finished")) or body.stage in (
                    "easy_finished",
                    "all_finished",
                )
                sig["all_finished"] = bool(sig.get("all_finished")) or body.stage == "all_finished"
                out_self_forecast = (
                    body.self_forecast
                    if body.self_forecast is not None
                    else (
                        first_row.self_forecast
                        if first_row.self_forecast in SELF_FORECAST_VALUES
                        else None
                    )
                )
                for val in SELF_FORECAST_VALUES:
                    sig[f"self_{val}"] = out_self_forecast == val
                existing_asks = (
                    list(first_row.asks_accepted)
                    if isinstance(first_row.asks_accepted, list)
                    else []
                )
                out_asks_accepted = [a for a in existing_asks if a in ASK_ACCEPTED_VALUES]
                if body.ask_accepted is not None and body.ask_accepted not in out_asks_accepted:
                    out_asks_accepted.append(body.ask_accepted)
                for ask in out_asks_accepted:
                    sig[f"ask_{ask}"] = True
                eval_res = compute_session_return_forecast(rules, sig)
                out_pct = int(eval_res["pct"]) if eval_res.get("pct") is not None else None
                out_basis = sanitize_basis_text(eval_res.get("basis"), TOO_FEW_PLAYERS_LINE)
                await db.execute(
                    sa_update(GuessReturnUserForecast)
                    .where(GuessReturnUserForecast.id == first_row.id)
                    .values(
                        played_at=first_row.played_at or now,
                        predicted_pct=out_pct,
                        basis_text=out_basis,
                        signals_json=sig,
                        self_forecast=out_self_forecast,
                        asks_accepted=list(out_asks_accepted),
                    )
                )
                await db.commit()
        else:
            sig = dict(first_row.signals_json) if isinstance(first_row.signals_json, dict) else {}
            update_vals: dict = {}
            if day == first_row.day_pt + timedelta(days=1) and first_row.returned_next_day is not True:
                update_vals["returned_next_day"] = True
                update_vals["settled_at"] = first_row.settled_at or now
            if body.stage == "grade_shown" and not sig.get("grade_shown"):
                sig["grade_shown"] = True
                update_vals["signals_json"] = sig
            if update_vals:
                await db.execute(
                    sa_update(GuessReturnUserForecast)
                    .where(GuessReturnUserForecast.id == first_row.id)
                    .values(**update_vals)
                )
                await db.commit()
    except (OperationalError, ProgrammingError):
        await db.rollback()
        return {"recorded": False}

    resp: dict = {"recorded": True, "day": day.isoformat(), "stage": body.stage}
    if out_basis is not None:
        resp["predicted_pct"] = out_pct
        resp["basis"] = out_basis
        resp["self_forecast"] = out_self_forecast
        resp["asks_accepted"] = out_asks_accepted
    return resp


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
    _check_admin_secret(None, request=request, allow_readonly=True)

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


@router.get("/rodeo/cards")
async def get_guess_rodeo_cards(
    response: Response,
    limit: int = Query(120, ge=1, le=200),
    include_all: bool = Query(False, alias="all"),
    db: AsyncSession = Depends(get_db),
):
    """Serve live-priced Stage 2 Rodeo cards (`5..95`) from ``guess_rodeo_cards`` (#14919, 671: A)."""
    try:
        payload = await load_served_rodeo_cards(db, limit=limit, include_all=include_all)
    except RodeoBankUnavailableError as exc:
        logger.info("GET /api/guess/rodeo/cards unavailable: %s", exc)
        return JSONResponse(
            status_code=503,
            content={"detail": "Rodeo card bank unavailable."},
            headers={"Cache-Control": "no-store"},
        )
    except (OperationalError, ProgrammingError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        logger.warning("GET /api/guess/rodeo/cards database failure: %s", exc)
        return JSONResponse(
            status_code=503,
            content={"detail": "Rodeo card bank unavailable."},
            headers={"Cache-Control": "no-store"},
        )

    response.headers["Cache-Control"] = "public, max-age=60"
    return payload


async def _get_cached_first_screen_examples(day_key: str) -> Optional[dict]:
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            raw = await asyncio.wait_for(
                redis_cli.get(f"{_EXAMPLES_CACHE_PREFIX}{day_key}"),
                timeout=1.0,
            )
            decoded = _decode_redis_str(raw)
            if decoded:
                parsed = json.loads(decoded)
                if isinstance(parsed, dict) and isinstance(parsed.get("examples"), list):
                    return parsed
        except Exception as exc:
            logger.warning("guess_first_screen_examples_cache_read_failed day=%s: %s", day_key, exc)
    cached = _EXAMPLES_MEM_CACHE.get(day_key)
    if cached is not None:
        exp_mono, payload = cached
        if time.monotonic() < exp_mono:
            return payload
        _EXAMPLES_MEM_CACHE.pop(day_key, None)
    return None


async def _store_cached_first_screen_examples(day_key: str, payload: dict) -> None:
    redis_cli = _get_async_rl_redis()
    if redis_cli is not None:
        try:
            await asyncio.wait_for(
                redis_cli.set(
                    f"{_EXAMPLES_CACHE_PREFIX}{day_key}",
                    json.dumps(payload, separators=(",", ":")),
                    ex=_EXAMPLES_CACHE_TTL_S,
                ),
                timeout=1.0,
            )
            return
        except Exception as exc:
            logger.warning("guess_first_screen_examples_cache_write_failed day=%s: %s", day_key, exc)
    _EXAMPLES_MEM_CACHE[day_key] = (time.monotonic() + _EXAMPLES_CACHE_TTL_S, payload)


@router.get("/examples")
async def get_guess_first_screen_examples(
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """Serve three live market probability examples for the Play first screen (#15061, 695: A)."""
    day_val = today_pt()
    day_key = day_val.isoformat()
    cached = await _get_cached_first_screen_examples(day_key)
    if cached is not None:
        response.headers["Cache-Control"] = f"public, max-age={_EXAMPLES_CACHE_TTL_S}"
        return cached

    read_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        examples = await resolve_first_screen_examples(db, today_pt=day_val)
    except (OperationalError, ProgrammingError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        logger.warning("GET /api/guess/examples database failure: %s", exc)
        response.headers["Cache-Control"] = "no-store"
        return {"examples": [], "read_at": read_at}

    payload = {"examples": examples, "read_at": read_at}
    await _store_cached_first_screen_examples(day_key, payload)
    response.headers["Cache-Control"] = f"public, max-age={_EXAMPLES_CACHE_TTL_S}"
    return payload


@router.get("/reminder-edition/{day_pt}")
async def get_guess_reminder_edition(
    day_pt: str,
    response: Response,
    slot: Optional[str] = Query(default=None),
    path: Optional[str] = Query(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Serve the saved read-only public reminder edition for one Pacific day (#15245 Child D)."""
    from app.services.oddly_fun_public_edition_store import (
        PublicEditionUnavailableError,
        normalize_edition_day,
        read_public_reminder_edition,
        resolve_public_reminder_slot,
    )

    day_str = normalize_edition_day(day_pt)
    if day_str is None:
        raise HTTPException(status_code=404, detail="Reminder edition not found")

    try:
        edition = await read_public_reminder_edition(
            db, day_str, raise_on_unavailable=True
        )
    except (OperationalError, ProgrammingError, PublicEditionUnavailableError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        logger.warning("GET /api/guess/reminder-edition database failure: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Reminder edition temporarily unavailable",
            headers={"Cache-Control": "no-store"},
        )

    if edition is None:
        raise HTTPException(status_code=404, detail="Reminder edition not found")

    if slot is not None:
        matched_slot = resolve_public_reminder_slot(edition, slot=slot, path=path)
        if matched_slot is None:
            raise HTTPException(status_code=404, detail="Reminder slot not found")
        response.headers["Cache-Control"] = "public, max-age=300"
        return {
            "day": edition.get("day", day_str),
            "day_pt": edition.get("day_pt", day_str),
            "edition_code": edition.get("edition_code"),
            "feed_as_of_utc": edition.get("feed_as_of_utc"),
            "dateline": edition.get("dateline"),
            "schema_version": edition.get("schema_version"),
            "slot": matched_slot,
        }

    response.headers["Cache-Control"] = "public, max-age=300"
    return edition
