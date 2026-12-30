"""Link-shared Showdown round routes (#15350, Calls 272 & 273, Decision 745: A).

Server deals 10 Rodeo cards (`5..95`) and 10 Pure Luck draws (`0..100`) at round
creation. Answers, Pure Luck draws, and submitted guesses are strictly withheld
on create, create replay, and GET until the caller holds a submitted seat token
for that round. All responses set ``Cache-Control: no-store``, and no raw token
or game payload is logged.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import random
import secrets
import time
from typing import Any, Mapping, Optional, Sequence

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, literal, or_, select
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.models.models import GuessShowdownRound, GuessShowdownSeat
from app.routes.admin_utils import admin_account_identity
from app.services.database import get_db, get_db_rw
from app.utils.guess_daily import validate_nickname
from app.utils.guess_rodeo_bank import (
    RodeoBankUnavailableError,
    load_served_rodeo_cards,
)
from app.utils.guess_rodeo_rules import (
    RODEO_MAX_PER_TOPIC,
    RODEO_TOPICS,
    spread_deal,
)
from app.utils.guess_story_clusters import story_cluster
from app.utils.showdown_card_memory import (
    RECENT_CLUSTER_CARDS,
    clean_card_ids,
    split_by_memory,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/guess/showdown", tags=["guess-showdown"])

SHOWDOWN_CARDS_PER_ROUND = 10
SHOWDOWN_MAX_SEATS = 6
SHOWDOWN_PLAY_WINDOW_DAYS = 7
SHOWDOWN_RETENTION_DAYS = 30
SHOWDOWN_DAILY_ROUND_CAP = 5_000
SHOWDOWN_SWEEP_BATCH_SIZE = 6_000
#: A round is dealt from the whole bank, up to 50 cards in each topic. With 120, the
#: least traded cards of a full bank were never dealt to anyone (#15481).
SHOWDOWN_BANK_CARDS = RODEO_MAX_PER_TOPIC * len(RODEO_TOPICS)
#: Earlier rounds of a rematch chain that count as seen: enough to cover the bank.
SHOWDOWN_CHAIN_ROUNDS = SHOWDOWN_BANK_CARDS // SHOWDOWN_CARDS_PER_ROUND
#: Cards kept per seat for the round's rematch, and for how long (#16428).
SHOWDOWN_SEEN_KEPT = SHOWDOWN_BANK_CARDS
SHOWDOWN_SEEN_TTL_SECONDS = SHOWDOWN_PLAY_WINDOW_DAYS * 24 * 3600

_SYSTEM_RNG = random.SystemRandom()

_TOPIC_EMOJIS: dict[str, str] = {
    "Sports": "🏆",
    "Stars": "🎬",
    "Odd stuff": "🎲",
}


class ShowdownRoundCreateIn(BaseModel):
    create_key: Optional[str] = Field(default=None, max_length=128)
    # Card ids this device has been dealt, most recent last. Typed loosely on
    # purpose: a list we cannot read must never cost anyone the round.
    seen_card_ids: Any = None


class ShowdownRematchIn(BaseModel):
    seen_card_ids: Any = None


class ShowdownEntryCreateIn(BaseModel):
    nickname: Optional[str] = Field(default=None, max_length=32)
    guesses: list[Any]
    seat_token: Optional[str] = Field(default=None, min_length=16, max_length=128)
    seen_card_ids: Any = None


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _no_store_json(
    status_code: int,
    content: Any,
    *,
    headers: Optional[dict[str, str]] = None,
) -> JSONResponse:
    merged = {"Cache-Control": "no-store"}
    if headers:
        merged.update(headers)
    return JSONResponse(status_code=status_code, content=content, headers=merged)


def _round_within_retention(round_row: GuessShowdownRound, now: datetime) -> bool:
    last_sub = _as_utc(round_row.last_submitted_at)
    if last_sub is not None:
        return now < last_sub + timedelta(days=SHOWDOWN_RETENTION_DAYS)
    expires_at = _as_utc(round_row.expires_at)
    if expires_at is None:
        return False
    return now < expires_at + timedelta(days=SHOWDOWN_PLAY_WINDOW_DAYS)


def _round_play_open(round_row: GuessShowdownRound, now: datetime) -> bool:
    expires_at = _as_utc(round_row.expires_at)
    return expires_at is not None and now < expires_at


async def _enforce_showdown_windows(
    request: Request,
    *,
    bucket_checks: Sequence[tuple[str, int, int, str]] = (),
    global_checks: Sequence[tuple[str, int, int, str]] = (),
) -> None:
    """Enforce per-bucket / per-round rate windows via guess._hit_window (#15350)."""
    from app.routes.guess import (
        _ephemeral_client_bucket,
        _get_daily_rate_limit_salt,
        _hit_window,
    )

    now_s = int(time.time())
    if bucket_checks:
        salt = await _get_daily_rate_limit_salt(now_s)
        bucket = _ephemeral_client_bucket(request, salt)
        for prefix, window_s, limit, detail in bucket_checks:
            count = await _hit_window(f"{prefix}:{bucket}", window_s, now_s)
            if count > limit:
                retry_after = max(1, window_s - (now_s % window_s))
                raise HTTPException(
                    status_code=429,
                    detail=detail,
                    headers={"Retry-After": str(retry_after)},
                )
    for key, window_s, limit, detail in global_checks:
        count = await _hit_window(key, window_s, now_s)
        if count > limit:
            retry_after = max(1, window_s - (now_s % window_s))
            raise HTTPException(
                status_code=429,
                detail=detail,
                headers={"Retry-After": str(retry_after)},
            )


async def _consume_daily_round_budget(now: datetime) -> None:
    """Enforce the single service-wide daily cap across new rounds and rematches.

    Refuses allocation when Redis is unavailable so no unbounded round is made
    and callers fall back to local play (#15350 Finding 7).
    """
    from app.routes.guess import _get_async_rl_redis

    redis_cli = _get_async_rl_redis()
    if redis_cli is None:
        raise HTTPException(
            status_code=503,
            detail="Showdown link rounds are temporarily unavailable.",
        )

    day_key = now.strftime("%Y-%m-%d")
    redis_key = f"guess:showdown:daily_rounds:{day_key}"
    try:
        count = int(await asyncio.wait_for(redis_cli.incr(redis_key), timeout=1.0))
        if count == 1:
            await asyncio.wait_for(redis_cli.expire(redis_key, 48 * 3600), timeout=1.0)
    except Exception as exc:
        logger.warning("Showdown daily round cap check failed: %s", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Showdown link rounds are temporarily unavailable.",
        ) from exc

    if count > SHOWDOWN_DAILY_ROUND_CAP:
        tomorrow = (now + timedelta(days=1)).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        retry_after = max(60, int((tomorrow - now).total_seconds()))
        raise HTTPException(
            status_code=429,
            detail="Daily Showdown round limit reached. Please play locally or try again tomorrow.",
            headers={"Retry-After": str(retry_after)},
        )


def _snapshot_card(card: Mapping[str, Any]) -> dict[str, Any]:
    tags = card.get("tags")
    emoji = ""
    if isinstance(tags, Mapping):
        emoji = str(tags.get("emoji") or "").strip()
    if not emoji:
        emoji = _TOPIC_EMOJIS.get(str(card.get("topic") or ""), "🎯")
    return {
        "id": str(card["id"]),
        "card_id": int(card["card_id"]),
        "prompt": str(card["prompt"]),
        "sub": str(card.get("sub") or ""),
        "topic": str(card["topic"]),
        "cluster": story_cluster(card, card_id=int(card["card_id"])),
        "emoji": emoji,
        "answer": int(card["answer"]),
    }


def _select_round_cards(
    served_cards: Sequence[Mapping[str, Any]],
    *,
    histories: Sequence[Sequence[int]] = (),
    recent_clusters: Sequence[str] = (),
) -> list[dict[str, Any]]:
    """Prefer fresh stories, then unseen cards, then the longest-unseen (#16428)."""
    eligible = [
        c
        for c in served_cards
        if isinstance(c.get("answer"), int)
        and not isinstance(c.get("answer"), bool)
        and 5 <= int(c["answer"]) <= 95
    ]
    if len(eligible) < SHOWDOWN_CARDS_PER_ROUND:
        raise RodeoBankUnavailableError("insufficient_rodeo_cards")

    _SYSTEM_RNG.shuffle(eligible)
    fresh, fallback = split_by_memory(
        eligible, histories, need=SHOWDOWN_CARDS_PER_ROUND, recent_clusters=recent_clusters
    )
    from app.utils.live_taste_model import (
        is_live_taste_scoring_enabled,
        score_standalone_taste,
    )

    if is_live_taste_scoring_enabled() and len(fresh) > 1:
        fresh = sorted(
            fresh,
            key=lambda c: -min(
                4,
                int(
                    score_standalone_taste(
                        f"{c.get('prompt', '')} {c.get('sub', '')}".strip(),
                        str(c.get("topic") or ""),
                    )
                    * 5.0
                ),
            ),
        )
    chosen = spread_deal(fresh, fallback)[:SHOWDOWN_CARDS_PER_ROUND]

    return [_snapshot_card(c) for c in chosen]


async def _deal_round(
    db: AsyncSession,
    now: datetime,
    histories: Sequence[Sequence[int]],
    chain_clusters: Sequence[str] = (),
) -> list[dict[str, Any]]:
    recent_ids = {cid for history in histories for cid in history[-RECENT_CLUSTER_CARDS:]}
    served = await load_served_rodeo_cards(
        db, now_utc=now, limit=SHOWDOWN_BANK_CARDS, showdown_recent_ids=recent_ids
    )
    return _select_round_cards(
        served["cards"],
        histories=histories,
        recent_clusters=[*chain_clusters, *served.get("recent_clusters", ())],
    )


def _draw_luck_guesses() -> list[int]:
    return [_SYSTEM_RNG.randint(0, 100) for _ in range(SHOWDOWN_CARDS_PER_ROUND)]


def _validate_guesses(raw_guesses: Sequence[Any]) -> list[int]:
    if len(raw_guesses) != SHOWDOWN_CARDS_PER_ROUND:
        raise HTTPException(
            status_code=422,
            detail=f"Expected exactly {SHOWDOWN_CARDS_PER_ROUND} guesses.",
        )
    cleaned: list[int] = []
    for idx, val in enumerate(raw_guesses):
        if isinstance(val, bool) or not isinstance(val, int) or not (0 <= val <= 100):
            raise HTTPException(
                status_code=422,
                detail=f"Guess at index {idx} must be an integer between 0 and 100.",
            )
        cleaned.append(int(val))
    return cleaned


def _score_round_743a(
    cards: Sequence[Mapping[str, Any]],
    luck_guesses: Sequence[int],
    seats: Sequence[GuessShowdownSeat],
) -> dict[str, Any]:
    """Score submitted seats under Decision 743: A (most cards won, then smallest total miss)."""
    answers = [int(card["answer"]) for card in cards]
    seat_wins: dict[int, int] = {int(s.seat_number): 0 for s in seats}
    seat_misses: dict[int, int] = {
        int(s.seat_number): sum(
            abs(int(g) - ans) for g, ans in zip(s.guesses_json, answers, strict=True)
        )
        for s in seats
    }

    if seats:
        for card_idx, ans in enumerate(answers):
            per_seat_err = {
                int(s.seat_number): abs(int(s.guesses_json[card_idx]) - ans)
                for s in seats
            }
            best_err = min(per_seat_err.values())
            for seat_num, err in per_seat_err.items():
                if err == best_err:
                    seat_wins[seat_num] += 1

    rankings = sorted(
        (
            {
                "seat_number": int(s.seat_number),
                "nickname": "Hidden" if s.hidden_at is not None else s.nickname,
                "cards_won": seat_wins[int(s.seat_number)],
                "total_miss": seat_misses[int(s.seat_number)],
            }
            for s in seats
        ),
        key=lambda row: (-row["cards_won"], row["total_miss"], row["seat_number"]),
    )

    winner_seats: list[int] = []
    is_tie = False
    if rankings:
        top = rankings[0]
        winner_seats = [
            r["seat_number"]
            for r in rankings
            if r["cards_won"] == top["cards_won"] and r["total_miss"] == top["total_miss"]
        ]
        is_tie = len(winner_seats) > 1

    luck_total_miss = sum(
        abs(int(g) - ans) for g, ans in zip(luck_guesses, answers, strict=True)
    )
    return {
        "rankings": rankings,
        "winner_seat_numbers": winner_seats,
        "is_tie": is_tie,
        "pure_luck": {
            "total_miss": luck_total_miss,
        },
    }


def _public_card_view(card: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "id": card["id"],
        "card_id": card["card_id"],
        "prompt": card["prompt"],
        "sub": card.get("sub") or "",
        "topic": card["topic"],
        "emoji": card.get("emoji") or "🎯",
    }


def _public_round_create_payload(round_row: GuessShowdownRound) -> dict[str, Any]:
    return {
        "round_code": round_row.round_code,
        "share_path": f"/guess/showdown/r/{round_row.round_code}",
        "cards": [_public_card_view(card) for card in round_row.cards_json],
        "created_at": _as_utc(round_row.created_at).isoformat(),
        "expires_at": _as_utc(round_row.expires_at).isoformat(),
    }


def _serialize_round_view(
    round_row: GuessShowdownRound,
    seats: Sequence[GuessShowdownSeat],
    *,
    viewer_seat: Optional[GuessShowdownSeat],
    rematch_round_code: Optional[str],
) -> dict[str, Any]:
    base: dict[str, Any] = {
        "round_code": round_row.round_code,
        "share_path": f"/guess/showdown/r/{round_row.round_code}",
        "created_at": _as_utc(round_row.created_at).isoformat(),
        "expires_at": _as_utc(round_row.expires_at).isoformat(),
        "seat_count": len(seats),
        "seats_remaining": max(0, SHOWDOWN_MAX_SEATS - len(seats)),
    }
    if viewer_seat is None:
        base["cards"] = [_public_card_view(c) for c in round_row.cards_json]
        base["seats"] = [
            {
                "seat_number": int(s.seat_number),
                "nickname": "Hidden" if s.hidden_at is not None else s.nickname,
                "submitted_at": _as_utc(s.submitted_at).isoformat(),
            }
            for s in seats
        ]
        return base

    base["viewer_seat"] = int(viewer_seat.seat_number)
    base["cards"] = list(round_row.cards_json)
    base["luck_guesses"] = list(round_row.luck_guesses)
    base["seats"] = [
        {
            "seat_number": int(s.seat_number),
            "nickname": "Hidden" if s.hidden_at is not None else s.nickname,
            "guesses": list(s.guesses_json),
            "submitted_at": _as_utc(s.submitted_at).isoformat(),
        }
        for s in seats
    ]
    base["result"] = _score_round_743a(
        round_row.cards_json, round_row.luck_guesses, seats
    )
    base["rematch_round_code"] = rematch_round_code
    return base


async def _load_round_seats(
    db: AsyncSession, round_id: int
) -> list[GuessShowdownSeat]:
    rows = (
        await db.scalars(
            select(GuessShowdownSeat)
            .where(GuessShowdownSeat.round_id == round_id)
            .order_by(GuessShowdownSeat.seat_number.asc())
        )
    ).all()
    return list(rows)


async def _find_rematch_code(db: AsyncSession, round_id: int) -> Optional[str]:
    return await db.scalar(
        select(GuessShowdownRound.round_code).where(
            GuessShowdownRound.parent_round_id == round_id
        )
    )


async def _chain_memory(db: AsyncSession, round_id: int) -> tuple[list[int], list[str]]:
    """Keep old IDs and recent stories even when cards have left the bank."""
    chain = (
        select(
            GuessShowdownRound.id.label("id"),
            GuessShowdownRound.parent_round_id.label("parent_id"),
            literal(0).label("back"),
        )
        .where(GuessShowdownRound.id == round_id)
        .cte("showdown_chain", recursive=True)
    )
    earlier = aliased(GuessShowdownRound)
    chain = chain.union_all(
        select(earlier.id, earlier.parent_round_id, chain.c.back + 1)
        .join(chain, earlier.id == chain.c.parent_id)
        .where(chain.c.back < SHOWDOWN_CHAIN_ROUNDS - 1)
    )
    rounds = (
        await db.scalars(
            select(GuessShowdownRound.cards_json)
            .join(chain, chain.c.id == GuessShowdownRound.id)
            .order_by(chain.c.back.desc())
        )
    ).all()
    dealt = [c for cards in rounds for c in cards if "card_id" in c]
    return [int(c["card_id"]) for c in dealt], [
        story_cluster(c, card_id=int(c["card_id"])) for c in dealt[-RECENT_CLUSTER_CARDS:]
    ]


def _seen_key(round_id: int) -> str:
    return f"guess:showdown:seen:{round_id}"


async def _keep_seen_cards(round_id: int, seat_number: int, raw: Any) -> None:
    """Hold a seat's seen cards for a week, so a rematch is fair to it too (#16428).

    Card numbers only, filed under the round and seat: no name, token, account
    or device. Losing them costs a possible repeat, so every failure is quiet.
    """
    from app.routes.guess import _get_async_rl_redis

    seen = clean_card_ids(raw, limit=SHOWDOWN_SEEN_KEPT)
    redis_cli = _get_async_rl_redis() if seen else None
    if redis_cli is None:
        return
    key = _seen_key(round_id)
    try:
        await asyncio.wait_for(
            redis_cli.hset(key, str(seat_number), json.dumps(seen)), timeout=1.0
        )
        await asyncio.wait_for(
            redis_cli.expire(key, SHOWDOWN_SEEN_TTL_SECONDS), timeout=1.0
        )
    except Exception as exc:  # noqa: BLE001 - the seat is already saved
        logger.warning("Showdown seen cards not kept: %s", type(exc).__name__)


async def _kept_seen_cards(round_id: int) -> list[list[int]]:
    """What each seat of a round had seen when it played. Empty when unknown."""
    from app.routes.guess import _get_async_rl_redis

    redis_cli = _get_async_rl_redis()
    if redis_cli is None:
        return []
    try:
        stored = await asyncio.wait_for(
            redis_cli.hvals(_seen_key(round_id)), timeout=1.0
        )
    except Exception as exc:  # noqa: BLE001 - a rematch never waits on this
        logger.warning("Showdown seen cards not read: %s", type(exc).__name__)
        return []
    histories: list[list[int]] = []
    for value in stored:
        try:
            histories.append(clean_card_ids(json.loads(value)))
        except (TypeError, ValueError):
            continue
    return histories


async def _generate_unique_round_code(db: AsyncSession) -> str:
    for _ in range(5):
        candidate = secrets.token_urlsafe(9)[:12]
        exists = await db.scalar(
            select(GuessShowdownRound.id).where(
                GuessShowdownRound.round_code == candidate
            )
        )
        if exists is None:
            return candidate
    raise HTTPException(status_code=503, detail="Could not allocate round code.")


@router.post("/rounds")
async def create_showdown_round(
    request: Request,
    payload: Optional[ShowdownRoundCreateIn] = None,
    x_showdown_create_key: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Deal a fresh 10-card Showdown round and Pure Luck draws at game start (Call 273)."""
    now = datetime.now(timezone.utc)
    raw_create_key = (
        (payload.create_key if payload and payload.create_key else None)
        or x_showdown_create_key
    )
    create_key_hash = _sha256_hex(raw_create_key.strip()) if raw_create_key and raw_create_key.strip() else None

    if create_key_hash is not None:
        existing = await db.scalar(
            select(GuessShowdownRound).where(
                GuessShowdownRound.create_key_hash == create_key_hash
            )
        )
        if existing is not None:
            return _no_store_json(200, _public_round_create_payload(existing))

    try:
        await _enforce_showdown_windows(
            request,
            bucket_checks=[
                (
                    "sd_c_10m",
                    600,
                    10,
                    "Too many Showdown rounds created right now. Please try again in a few minutes.",
                ),
                (
                    "sd_c_day",
                    86400,
                    30,
                    "You have reached today's Showdown round limit. Please try again tomorrow.",
                ),
            ],
        )
        await _consume_daily_round_budget(now)
    except HTTPException as exc:
        return _no_store_json(
            exc.status_code,
            {"detail": exc.detail},
            headers=dict(exc.headers or {}),
        )

    try:
        cards_json = await _deal_round(
            db, now, [clean_card_ids(payload.seen_card_ids if payload else None)]
        )
    except RodeoBankUnavailableError:
        return _no_store_json(
            503, {"detail": "Showdown card bank is temporarily unavailable."}
        )

    luck_guesses = _draw_luck_guesses()
    round_code = await _generate_unique_round_code(db)
    expires_at = now + timedelta(days=SHOWDOWN_PLAY_WINDOW_DAYS)

    row = GuessShowdownRound(
        round_code=round_code,
        parent_round_id=None,
        create_key_hash=create_key_hash,
        cards_json=cards_json,
        luck_guesses=luck_guesses,
        created_at=now,
        expires_at=expires_at,
        last_submitted_at=None,
    )
    db.add(row)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        if create_key_hash is not None:
            existing = await db.scalar(
                select(GuessShowdownRound).where(
                    GuessShowdownRound.create_key_hash == create_key_hash
                )
            )
            if existing is not None:
                return _no_store_json(200, _public_round_create_payload(existing))
        raise

    return _no_store_json(201, _public_round_create_payload(row))


@router.get("/rounds/{round_code}")
async def get_showdown_round(
    round_code: str,
    request: Request,
    x_showdown_seat_token: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db),
):
    """Read a Showdown round; withhold answers, draws, and guesses from unsubmitted callers."""
    try:
        await _enforce_showdown_windows(
            request,
            bucket_checks=[
                (
                    "sd_r_1m",
                    60,
                    60,
                    "Too many Showdown reads right now. Please try again in a minute.",
                ),
            ],
        )
    except HTTPException as exc:
        return _no_store_json(
            exc.status_code,
            {"detail": exc.detail},
            headers=dict(exc.headers or {}),
        )
    now = datetime.now(timezone.utc)
    round_row = await db.scalar(
        select(GuessShowdownRound).where(GuessShowdownRound.round_code == round_code)
    )
    if round_row is None or not _round_within_retention(round_row, now):
        return _no_store_json(404, {"detail": "Showdown round not found."})

    seats = await _load_round_seats(db, int(round_row.id))
    viewer_seat: Optional[GuessShowdownSeat] = None
    if x_showdown_seat_token and x_showdown_seat_token.strip():
        tok_hash = _sha256_hex(x_showdown_seat_token.strip())
        for seat in seats:
            if secrets.compare_digest(seat.token_hash, tok_hash):
                viewer_seat = seat
                break

    if viewer_seat is None and not _round_play_open(round_row, now):
        return _no_store_json(410, {"detail": "This Showdown round has expired."})

    rematch_code = (
        await _find_rematch_code(db, int(round_row.id))
        if viewer_seat is not None
        else None
    )
    return _no_store_json(
        200,
        _serialize_round_view(
            round_row,
            seats,
            viewer_seat=viewer_seat,
            rematch_round_code=rematch_code,
        ),
    )


@router.post("/rounds/{round_code}/entries")
async def submit_showdown_entry(
    round_code: str,
    request: Request,
    payload: ShowdownEntryCreateIn,
    x_showdown_seat_token: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Submit a player's 10 guesses for a seat, with atomic lock and idempotent replay."""
    try:
        await _enforce_showdown_windows(
            request,
            bucket_checks=[
                (
                    "sd_e_5m",
                    300,
                    15,
                    "Too many Showdown submissions right now. Please try again in a few minutes.",
                ),
            ],
            global_checks=[
                (
                    f"sd_e_round:{round_code}",
                    60,
                    5,
                    "This Showdown round is busy right now. Please try again in a minute.",
                ),
            ],
        )
    except HTTPException as exc:
        return _no_store_json(
            exc.status_code,
            {"detail": exc.detail},
            headers=dict(exc.headers or {}),
        )
    now = datetime.now(timezone.utc)
    guesses = _validate_guesses(payload.guesses)

    nickname, refusal_msg = validate_nickname(payload.nickname or "")
    if refusal_msg or not nickname:
        return _no_store_json(
            422,
            {
                "detail": refusal_msg or "Please pick another nickname.",
                "reason": "nickname_refused",
            },
        )

    raw_token = (
        (payload.seat_token.strip() if payload.seat_token else None)
        or (x_showdown_seat_token.strip() if x_showdown_seat_token else None)
    )
    if not raw_token or len(raw_token) < 16:
        return _no_store_json(
            422,
            {
                "detail": "A valid seat_token is required to submit guesses.",
                "reason": "seat_token_required",
            },
        )
    token_hash = _sha256_hex(raw_token)

    stmt = select(GuessShowdownRound).where(GuessShowdownRound.round_code == round_code)
    if db.bind is not None and db.bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()
    round_row = await db.scalar(stmt)

    if round_row is None or not _round_within_retention(round_row, now):
        return _no_store_json(404, {"detail": "Showdown round not found."})

    existing_seat = await db.scalar(
        select(GuessShowdownSeat).where(
            GuessShowdownSeat.round_id == round_row.id,
            GuessShowdownSeat.token_hash == token_hash,
        )
    )
    if existing_seat is not None:
        if (
            list(existing_seat.guesses_json) == guesses
            and existing_seat.nickname == nickname
        ):
            seats = await _load_round_seats(db, int(round_row.id))
            rematch_code = await _find_rematch_code(db, int(round_row.id))
            return _no_store_json(
                200,
                _serialize_round_view(
                    round_row,
                    seats,
                    viewer_seat=existing_seat,
                    rematch_round_code=rematch_code,
                ),
            )
        return _no_store_json(
            409,
            {
                "detail": "This seat has already submitted guesses for this round.",
                "reason": "seat_already_submitted",
            },
        )

    if not _round_play_open(round_row, now):
        return _no_store_json(410, {"detail": "This Showdown round has expired."})

    current_count = int(
        await db.scalar(
            select(func.count(GuessShowdownSeat.id)).where(
                GuessShowdownSeat.round_id == round_row.id
            )
        )
        or 0
    )
    if current_count >= SHOWDOWN_MAX_SEATS:
        return _no_store_json(
            409,
            {
                "detail": "This Showdown round already has 6 players.",
                "reason": "round_full",
            },
        )

    seat = GuessShowdownSeat(
        round_id=int(round_row.id),
        seat_number=current_count + 1,
        nickname=nickname,
        guesses_json=guesses,
        token_hash=token_hash,
        submitted_at=now,
    )
    db.add(seat)
    round_row.last_submitted_at = now
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return _no_store_json(
            409,
            {
                "detail": "Seat could not be claimed; please retry.",
                "reason": "seat_not_claimed",
            },
        )

    await _keep_seen_cards(
        int(round_row.id), int(seat.seat_number), payload.seen_card_ids
    )
    seats = await _load_round_seats(db, int(round_row.id))
    rematch_code = await _find_rematch_code(db, int(round_row.id))
    return _no_store_json(
        200,
        _serialize_round_view(
            round_row,
            seats,
            viewer_seat=seat,
            rematch_round_code=rematch_code,
        ),
    )


@router.post("/rounds/{round_code}/rematch")
async def create_showdown_rematch(
    round_code: str,
    request: Request,
    payload: ShowdownRematchIn | None = None,
    x_showdown_seat_token: Optional[str] = Header(default=None),
    db: AsyncSession = Depends(get_db_rw),
):
    """Create or return the single rematch round for a submitted seat."""
    now = datetime.now(timezone.utc)
    round_row = await db.scalar(
        select(GuessShowdownRound).where(GuessShowdownRound.round_code == round_code)
    )
    if round_row is None or not _round_within_retention(round_row, now):
        return _no_store_json(404, {"detail": "Showdown round not found."})

    if not x_showdown_seat_token or not x_showdown_seat_token.strip():
        return _no_store_json(
            403, {"detail": "A submitted seat token is required to start a rematch."}
        )
    tok_hash = _sha256_hex(x_showdown_seat_token.strip())
    caller_seat = await db.scalar(
        select(GuessShowdownSeat).where(
            GuessShowdownSeat.round_id == round_row.id,
            GuessShowdownSeat.token_hash == tok_hash,
        )
    )
    if caller_seat is None:
        return _no_store_json(
            403, {"detail": "A submitted seat token is required to start a rematch."}
        )

    existing_child = await db.scalar(
        select(GuessShowdownRound).where(
            GuessShowdownRound.parent_round_id == round_row.id
        )
    )
    if existing_child is not None:
        return _no_store_json(
            200,
            {
                "round_code": existing_child.round_code,
                "share_path": f"/guess/showdown/r/{existing_child.round_code}",
                "parent_round_code": round_row.round_code,
                "created_at": _as_utc(existing_child.created_at).isoformat(),
                "expires_at": _as_utc(existing_child.expires_at).isoformat(),
            },
        )

    try:
        await _enforce_showdown_windows(
            request,
            bucket_checks=[
                (
                    "sd_rm_10m",
                    600,
                    10,
                    "Too many Showdown rematches right now. Please try again in a few minutes.",
                ),
            ],
        )
        await _consume_daily_round_budget(now)
    except HTTPException as exc:
        return _no_store_json(
            exc.status_code,
            {"detail": exc.detail},
            headers=dict(exc.headers or {}),
        )

    chain_ids, chain_clusters = await _chain_memory(db, int(round_row.id))
    histories = [
        chain_ids,
        clean_card_ids(payload.seen_card_ids if payload else None),
        *await _kept_seen_cards(int(round_row.id)),
    ]
    try:
        cards_json = await _deal_round(db, now, histories, chain_clusters)
    except RodeoBankUnavailableError:
        return _no_store_json(
            503, {"detail": "Showdown card bank is temporarily unavailable."}
        )

    child = GuessShowdownRound(
        round_code=await _generate_unique_round_code(db),
        parent_round_id=int(round_row.id),
        create_key_hash=None,
        cards_json=cards_json,
        luck_guesses=_draw_luck_guesses(),
        created_at=now,
        expires_at=now + timedelta(days=SHOWDOWN_PLAY_WINDOW_DAYS),
        last_submitted_at=None,
    )
    db.add(child)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        existing_child = await db.scalar(
            select(GuessShowdownRound).where(
                GuessShowdownRound.parent_round_id == round_row.id
            )
        )
        if existing_child is not None:
            return _no_store_json(
                200,
                {
                    "round_code": existing_child.round_code,
                    "share_path": f"/guess/showdown/r/{existing_child.round_code}",
                    "parent_round_code": round_row.round_code,
                    "created_at": _as_utc(existing_child.created_at).isoformat(),
                    "expires_at": _as_utc(existing_child.expires_at).isoformat(),
                },
            )
        raise

    return _no_store_json(
        201,
        {
            "round_code": child.round_code,
            "share_path": f"/guess/showdown/r/{child.round_code}",
            "parent_round_code": round_row.round_code,
            "created_at": _as_utc(child.created_at).isoformat(),
            "expires_at": _as_utc(child.expires_at).isoformat(),
        },
    )


async def sweep_expired_showdown_rounds(
    db: AsyncSession,
    *,
    now_utc: Optional[datetime] = None,
    batch_size: int = SHOWDOWN_SWEEP_BATCH_SIZE,
) -> dict[str, int]:
    """Purge Showdown rounds past 30d post-last-submission or 7d past unplayed expiry."""
    now = _as_utc(now_utc) or datetime.now(timezone.utc)
    played_cutoff = now - timedelta(days=SHOWDOWN_RETENTION_DAYS)
    unplayed_cutoff = now - timedelta(days=SHOWDOWN_PLAY_WINDOW_DAYS)

    scalars_fn = getattr(db, "scalars", None)
    if not callable(scalars_fn):
        return {"deleted_showdown_rounds": 0}
    try:
        expired_ids = (
            await scalars_fn(
                select(GuessShowdownRound.id)
                .where(
                    or_(
                        (GuessShowdownRound.last_submitted_at.is_not(None))
                        & (GuessShowdownRound.last_submitted_at <= played_cutoff),
                        (GuessShowdownRound.last_submitted_at.is_(None))
                        & (GuessShowdownRound.expires_at <= unplayed_cutoff),
                    )
                )
                .order_by(GuessShowdownRound.id.asc())
                .limit(batch_size)
            )
        ).all()
    except (OperationalError, ProgrammingError) as exc:
        rollback_fn = getattr(db, "rollback", None)
        if callable(rollback_fn):
            await rollback_fn()
        logger.warning(
            "sweep_expired_showdown_rounds skipped (table unavailable): %s",
            type(exc).__name__,
        )
        return {"deleted_showdown_rounds": 0}

    if not expired_ids:
        return {"deleted_showdown_rounds": 0}

    id_list = [int(rid) for rid in expired_ids]
    await db.execute(
        delete(GuessShowdownSeat).where(GuessShowdownSeat.round_id.in_(id_list))
    )
    deleted = await db.execute(
        delete(GuessShowdownRound).where(GuessShowdownRound.id.in_(id_list))
    )
    await db.commit()
    return {"deleted_showdown_rounds": int(deleted.rowcount or len(id_list))}


@router.get("/admin/finished-rounds", dependencies=[Depends(admin_account_identity)])
async def get_finished_showdown_rounds_stats(
    request: Request,
    limit: int = 500,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Read-only summary of finished Showdown link rounds for chance-model checks (Call 378 #8, 823: A).

    Returns ONLY per-round seat count, Pure Luck seat label, cards won per seat,
    and miss per card — never nicknames, round codes, or card words.
    """
    from app.routes.admin_utils import _check_admin_secret

    _check_admin_secret(None, request=request, allow_readonly=True)
    safe_limit = max(1, min(1000, int(limit)))
    rounds = (
        await db.execute(
            select(GuessShowdownRound)
            .where(GuessShowdownRound.last_submitted_at.is_not(None))
            .order_by(GuessShowdownRound.id.desc())
            .limit(safe_limit)
        )
    ).scalars().all()
    if not rounds:
        return {"count": 0, "rounds": []}

    round_ids = [int(r.id) for r in rounds]
    seats_rows = (
        await db.execute(
            select(GuessShowdownSeat)
            .where(GuessShowdownSeat.round_id.in_(round_ids))
            .order_by(GuessShowdownSeat.round_id.asc(), GuessShowdownSeat.seat_number.asc())
        )
    ).scalars().all()
    seats_by_round: dict[int, list[GuessShowdownSeat]] = {}
    for s in seats_rows:
        seats_by_round.setdefault(int(s.round_id), []).append(s)

    rounds_out: list[dict[str, Any]] = []
    for rnd in rounds:
        seats = seats_by_round.get(int(rnd.id), [])
        if not seats:
            continue
        cards = rnd.cards_json or []
        luck_guesses = rnd.luck_guesses or []
        if not cards or len(cards) != len(luck_guesses):
            continue
        answers = [int(c["answer"]) for c in cards]
        num_cards = len(answers)

        finished_seats = [s for s in seats if len(s.guesses_json or ()) == num_cards]

        competitors: dict[str, Sequence[int]] = {"pure_luck": luck_guesses}
        for s in finished_seats:
            competitors[str(int(s.seat_number))] = s.guesses_json

        wins: dict[str, int] = {k: 0 for k in competitors}
        for idx, ans in enumerate(answers):
            errs = {k: abs(int(g[idx]) - ans) for k, g in competitors.items()}
            best = min(errs.values())
            for k, err in errs.items():
                if err == best:
                    wins[k] += 1

        misses: dict[str, list[int]] = {}
        miss_per_card: dict[str, float] = {}
        for k, g in competitors.items():
            card_misses = [abs(int(val) - ans) for val, ans in zip(g, answers, strict=True)]
            misses[k] = card_misses
            miss_per_card[k] = round(sum(card_misses) / num_cards, 2)

        human_misses = [v for k, v in miss_per_card.items() if k != "pure_luck"]
        rounds_out.append(
            {
                "seats_joined": len(seats),
                "seats_count": len(finished_seats),
                "pure_luck_seat": "pure_luck",
                "cards_won_per_seat": wins,
                "misses": misses,
                "miss_per_card": miss_per_card,
                "pure_luck_miss_per_card": miss_per_card["pure_luck"],
                "human_miss_per_card": round(sum(human_misses) / len(human_misses), 2)
                if human_misses
                else None,
            }
        )

    return {"count": len(rounds_out), "rounds": rounds_out}
