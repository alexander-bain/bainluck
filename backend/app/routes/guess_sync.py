"""Signed-in /guess cross-device game sync API routes (#15024, Decision 692: C).

Stores and reads finished Daily, Rodeo, and Showdown runs on the
authenticated player's account (`guess_user_games`, `guess_user_answers`),
preserving account-level isolation, idempotent save (`client_game_id`), and
Rule 2 carry-in on sign-in (account's existing Daily stays; device's board
entry row in `guess_group_entries` is never modified).
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import logging
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import delete as sa_delete, func, select, update as sa_update
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies.auth import get_current_user
from app.models.models import (
    Container,
    EventEdge,
    FuturesMarket,
    FuturesOutcome,
    GuessGroupEntry,
    GuessUserAnswer,
    GuessUserGame,
    User,
)
from app.services.database import get_db, get_db_rw
from app.utils.guess_daily import (
    FIVE_CARD_DAY_KIND,
    _acquire_advisory_lock,
    load_five_card_days,
    today_pt,
)
from app.utils.guess_calls_recap import (
    DEFAULT_LIMIT as RECAP_DEFAULT_LIMIT,
    DEFAULT_LOOKBACK_DAYS as RECAP_LOOKBACK_DAYS,
    MAX_LIMIT as RECAP_MAX_LIMIT,
    build_calls_recap,
)
from app.utils.guess_served_cards import (
    bank_card_number,
    bank_card_targets,
    with_bank_card_markets,
)

router = APIRouter(prefix="/api/guess/me", tags=["guess"])
logger = logging.getLogger(__name__)

_MIN_DAY_PT = date(2025, 1, 1)
_MAX_META_JSON_BYTES = 2000
_MAX_RUNS_PER_DAY = 200
_DAILY_ACCOUNT_LOCK_NS = 0x47555352  # GUSR
_MAX_CATEGORIES_SNAPSHOT_ITEMS = 24
_MAX_CATEGORIES_SNAPSHOT_ITEM_LEN = 64
_MAX_CATEGORIES_SNAPSHOT_BYTES = 1024
_SNAPSHOT_UNAVAILABLE_TOKEN = "snapshot:unavailable"
_SNAPSHOT_UNKNOWN_MARKET_TOKEN = "snapshot:unknown_market"


class GuessUserAnswerIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    card_index: int = Field(ge=0, le=200)
    card_id: str = Field(min_length=1, max_length=80)
    card_kind: str = Field(min_length=1, max_length=24)
    market_id: Optional[int] = Field(default=None, ge=1)
    outcome_id: Optional[int] = Field(default=None, ge=1)
    topic: str = Field(min_length=1, max_length=40)
    categories_snapshot: list[str] = Field(default_factory=list, max_length=32)
    guess_value: int = Field(ge=0, le=100)
    answer_value: int = Field(ge=0, le=100)
    abs_error: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    signed_bias: Optional[float] = Field(default=None, ge=-100.0, le=100.0)
    is_correct: Optional[bool] = None
    points: int = Field(default=0, ge=0, le=100000)
    answered_at: Optional[datetime] = None


class GuessUserGameSaveIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    game_kind: Literal["daily", "rodeo", "showdown"]
    day_pt: date
    client_game_id: str = Field(min_length=1, max_length=40)
    edition_code: Optional[str] = Field(default=None, max_length=16)
    board_entry_id: Optional[int] = Field(default=None, ge=1)
    score: int = Field(default=0, ge=0, le=1000000)
    correct_count: int = Field(default=0, ge=0, le=500)
    cards_count: int = Field(default=0, ge=0, le=500)
    avg_miss: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    step_times: list[float] = Field(default_factory=list, max_length=500)
    meta_json: dict[str, Any] = Field(default_factory=dict)
    completed_at: Optional[datetime] = None
    answers: list[GuessUserAnswerIn] = Field(default_factory=list, max_length=200)


class GuessFiveCardDayIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    day_pt: date


class GuessCarryInRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    games: list[GuessUserGameSaveIn] = Field(default_factory=list, max_length=50)


def _validate_day_pt(day_value: date) -> None:
    if day_value < _MIN_DAY_PT or day_value > today_pt() + timedelta(days=1):
        raise HTTPException(status_code=422, detail="day_pt out of range")


def _clean_client_game_id(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned:
        raise HTTPException(status_code=422, detail="client_game_id is required")
    return cleaned


def _validate_meta_json(meta: dict[str, Any]) -> None:
    try:
        encoded = json.dumps(
            meta or {}, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")
    except (TypeError, ValueError) as err:
        raise HTTPException(
            status_code=422, detail="meta_json must be JSON-serializable"
        ) from err
    if len(encoded) > _MAX_META_JSON_BYTES:
        raise HTTPException(
            status_code=422,
            detail=f"meta_json exceeds {_MAX_META_JSON_BYTES} byte limit",
        )


def _append_snapshot_token(
    tokens: list[str],
    seen: set[str],
    raw: Any,
    *,
    prefix: str,
) -> None:
    if not isinstance(raw, str):
        return
    clean = " ".join(raw.split()).strip()
    if not clean:
        return
    item = f"{prefix}:{clean}"[:_MAX_CATEGORIES_SNAPSHOT_ITEM_LEN]
    key = item.lower()
    if key in seen or len(tokens) >= _MAX_CATEGORIES_SNAPSHOT_ITEMS:
        return
    candidate = tokens + [item]
    if (
        len(
            json.dumps(candidate, separators=(",", ":"), ensure_ascii=False).encode(
                "utf-8"
            )
        )
        > _MAX_CATEGORIES_SNAPSHOT_BYTES
    ):
        return
    seen.add(key)
    tokens.append(item)


async def _build_server_categories_snapshots(
    db: AsyncSession,
    answers: list[GuessUserAnswerIn],
) -> list[list[str]]:
    """Derive subject categories_snapshot server-side from market/outcome/container records."""
    market_ids = sorted(
        {int(ans.market_id) for ans in answers if ans.market_id is not None}
    )
    if not market_ids:
        return [[] for _ in answers]
    outcome_ids = sorted(
        {int(ans.outcome_id) for ans in answers if ans.outcome_id is not None}
    )

    markets_by_id: dict[int, FuturesMarket] = {}
    market_lookup_failed = False
    outcome_lookup_failed = False
    container_lookup_failed = False
    failed_stages: list[str] = []
    try:
        async with db.begin_nested():
            m_rows = (
                await db.scalars(
                    select(FuturesMarket).where(FuturesMarket.id.in_(market_ids))
                )
            ).all()
            markets_by_id = {int(m.id): m for m in m_rows}
    except Exception as exc:
        markets_by_id = {}
        market_lookup_failed = True
        failed_stages.append(f"market:{type(exc).__name__}")

    outcomes_by_id: dict[int, FuturesOutcome] = {}
    if outcome_ids and markets_by_id and not market_lookup_failed:
        try:
            async with db.begin_nested():
                o_rows = (
                    await db.scalars(
                        select(FuturesOutcome).where(FuturesOutcome.id.in_(outcome_ids))
                    )
                ).all()
                outcomes_by_id = {int(o.id): o for o in o_rows}
        except Exception as exc:
            outcomes_by_id = {}
            outcome_lookup_failed = True
            failed_stages.append(f"outcome:{type(exc).__name__}")

    containers_by_market: dict[int, list[Container]] = {}
    if markets_by_id and not market_lookup_failed:
        try:
            async with db.begin_nested():
                c_rows = (
                    await db.execute(
                        select(EventEdge.child_id, Container)
                        .join(Container, EventEdge.parent_id == Container.id)
                        .where(
                            EventEdge.parent_type == "container",
                            EventEdge.child_type == "market",
                            EventEdge.child_id.in_(list(markets_by_id.keys())),
                            EventEdge.kind == "contains",
                        )
                        .order_by(Container.slug.asc(), Container.id.asc())
                    )
                ).all()
                for child_id, container in c_rows:
                    containers_by_market.setdefault(int(child_id), []).append(container)
        except Exception as exc:
            containers_by_market = {}
            container_lookup_failed = True
            failed_stages.append(f"container:{type(exc).__name__}")

    affected_unavailable = 0
    out: list[list[str]] = []
    for ans in answers:
        if ans.market_id is None:
            out.append([])
            continue
        if (
            market_lookup_failed
            or (outcome_lookup_failed and ans.outcome_id is not None)
            or container_lookup_failed
        ):
            affected_unavailable += 1
            out.append([_SNAPSHOT_UNAVAILABLE_TOKEN])
            continue
        market = markets_by_id.get(int(ans.market_id))
        if market is None:
            out.append([_SNAPSHOT_UNKNOWN_MARKET_TOKEN])
            continue
        tokens: list[str] = []
        seen: set[str] = set()
        _append_snapshot_token(tokens, seen, market.category, prefix="category")
        _append_snapshot_token(tokens, seen, market.llm_sport_category, prefix="sport")
        _append_snapshot_token(tokens, seen, market.llm_league, prefix="league")
        for tag in market.category_tags or ():
            _append_snapshot_token(tokens, seen, tag, prefix="tag")
        meta = (
            market.market_metadata if isinstance(market.market_metadata, dict) else {}
        )
        for key in ("event_concept", "event_concept_key", "concept_key"):
            _append_snapshot_token(tokens, seen, meta.get(key), prefix="concept")
        for key in ("hub_slug", "container_slug"):
            _append_snapshot_token(tokens, seen, meta.get(key), prefix="hub")
        for container in containers_by_market.get(int(market.id), ()):
            _append_snapshot_token(tokens, seen, container.slug, prefix="hub")
            if container.kind and container.slug:
                _append_snapshot_token(
                    tokens,
                    seen,
                    f"{container.kind}:{container.slug}",
                    prefix="concept",
                )
            _append_snapshot_token(
                tokens, seen, container.category, prefix="hub_category"
            )
        if ans.outcome_id is not None:
            outcome = outcomes_by_id.get(int(ans.outcome_id))
            if outcome is not None and int(outcome.market_id) == int(market.id):
                _append_snapshot_token(tokens, seen, outcome.name, prefix="outcome")
        out.append(tokens)
    if affected_unavailable > 0:
        logger.warning(
            "guess_sync categories_snapshot lookup failed (%s): affected_answers=%d",
            ",".join(failed_stages),
            affected_unavailable,
        )
    return out


def _validate_answers(answers: list[GuessUserAnswerIn]) -> None:
    seen_indices: set[int] = set()
    for ans in answers:
        if ans.card_index in seen_indices:
            raise HTTPException(
                status_code=422,
                detail=f"Duplicate card_index {ans.card_index} in answers",
            )
        seen_indices.add(ans.card_index)
        if (
            not ans.card_id.strip()
            or not ans.card_kind.strip()
            or not ans.topic.strip()
        ):
            raise HTTPException(status_code=422, detail="Blank answer metadata field")


def _serialize_answer(row: GuessUserAnswer) -> dict[str, Any]:
    return {
        "card_index": int(row.card_index),
        "card_id": row.card_id,
        "card_kind": row.card_kind,
        "market_id": int(row.market_id) if row.market_id is not None else None,
        "outcome_id": int(row.outcome_id) if row.outcome_id is not None else None,
        "topic": row.topic,
        "categories_snapshot": list(row.categories_snapshot or []),
        "guess_value": int(row.guess_value),
        "answer_value": int(row.answer_value),
        "abs_error": float(row.abs_error) if row.abs_error is not None else None,
        "signed_bias": float(row.signed_bias) if row.signed_bias is not None else None,
        "is_correct": row.is_correct,
        "points": int(row.points),
        "answered_at": row.answered_at.isoformat() if row.answered_at else None,
    }


def _serialize_game(
    game: GuessUserGame,
    answers: Optional[list[GuessUserAnswer]] = None,
) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": int(game.id),
        "game_kind": game.game_kind,
        "day_pt": game.day_pt.isoformat(),
        "client_game_id": game.client_game_id,
        "edition_code": game.edition_code,
        "board_entry_id": (
            int(game.board_entry_id) if game.board_entry_id is not None else None
        ),
        "score": int(game.score),
        "correct_count": int(game.correct_count),
        "cards_count": int(game.cards_count),
        "avg_miss": float(game.avg_miss) if game.avg_miss is not None else None,
        "step_times": list(game.step_times or []),
        "meta_json": dict(game.meta_json or {}),
        "completed_at": game.completed_at.isoformat() if game.completed_at else None,
    }
    if answers is not None:
        out["answers"] = [_serialize_answer(a) for a in answers]
    return out


async def _load_game_answers(
    db: AsyncSession,
    *,
    user_id: int,
    game_ids: list[int],
) -> dict[int, list[GuessUserAnswer]]:
    if not game_ids:
        return {}
    rows = (
        await db.scalars(
            select(GuessUserAnswer)
            .where(
                GuessUserAnswer.user_id == user_id,
                GuessUserAnswer.game_id.in_(game_ids),
            )
            .order_by(GuessUserAnswer.game_id.asc(), GuessUserAnswer.card_index.asc())
        )
    ).all()
    grouped: dict[int, list[GuessUserAnswer]] = {gid: [] for gid in game_ids}
    for row in rows:
        grouped.setdefault(int(row.game_id), []).append(row)
    return grouped


async def _find_existing_game(
    db: AsyncSession,
    *,
    user_id: int,
    game_kind: str,
    day_pt: date,
    client_game_id: str,
) -> Optional[tuple[str, GuessUserGame]]:
    by_client_id = await db.scalar(
        select(GuessUserGame).where(
            GuessUserGame.user_id == user_id,
            GuessUserGame.game_kind == game_kind,
            GuessUserGame.client_game_id == client_game_id,
        )
    )
    if by_client_id is not None:
        return ("already_saved", by_client_id)

    if game_kind == "daily":
        by_daily_day = await db.scalar(
            select(GuessUserGame).where(
                GuessUserGame.user_id == user_id,
                GuessUserGame.game_kind == "daily",
                GuessUserGame.day_pt == day_pt,
            )
        )
        if by_daily_day is not None:
            return ("kept_existing_daily", by_daily_day)

    return None


async def _resolve_safe_board_entry_id(
    db: AsyncSession,
    *,
    board_entry_id: Optional[int],
    day_pt: date,
) -> Optional[int]:
    if board_entry_id is None:
        return None
    found_id = await db.scalar(
        select(GuessGroupEntry.id).where(
            GuessGroupEntry.id == board_entry_id,
            GuessGroupEntry.day_pt == day_pt,
        )
    )
    return int(found_id) if found_id is not None else None


def _compute_daily_streak(days_played: set[date], *, anchor_day: date) -> int:
    if anchor_day in days_played:
        cursor = anchor_day
    elif (anchor_day - timedelta(days=1)) in days_played:
        cursor = anchor_day - timedelta(days=1)
    else:
        return 0
    streak = 0
    while cursor in days_played:
        streak += 1
        cursor -= timedelta(days=1)
    return streak


async def _board_entry_matches_raw_answers(
    db: AsyncSession,
    *,
    board_entry_id: Optional[int],
    day_pt: date,
    raw_answers: list[int],
) -> Optional[int]:
    """Return ``board_entry_id`` iff it exists on ``day_pt`` and its answers equal ``raw_answers``."""
    if board_entry_id is None or not raw_answers:
        return None
    entry_answers = await db.scalar(
        select(GuessGroupEntry.answers).where(
            GuessGroupEntry.id == board_entry_id,
            GuessGroupEntry.day_pt == day_pt,
        )
    )
    if not isinstance(entry_answers, list) or len(entry_answers) != len(raw_answers):
        return None
    for entry_val, saved_val in zip(entry_answers, raw_answers, strict=True):
        if isinstance(entry_val, bool) or not isinstance(entry_val, int):
            return None
        if entry_val != saved_val:
            return None
    return int(board_entry_id)


def _raw_answers_from_pairs(
    pairs: list[tuple[int, int]],
    meta_json: Optional[dict[str, Any]],
) -> list[int]:
    meta = meta_json if isinstance(meta_json, dict) else {}
    raw_overrides = meta.get("raw_guess_overrides")
    overrides = raw_overrides if isinstance(raw_overrides, dict) else {}
    out: list[int] = []
    for card_index, guess_value in pairs:
        override_val = overrides.get(str(int(card_index)))
        if isinstance(override_val, int) and not isinstance(override_val, bool):
            out.append(int(override_val))
        else:
            out.append(int(guess_value))
    return out


async def _board_entry_matches_saved_answers(
    db: AsyncSession,
    *,
    board_entry_id: Optional[int],
    day_pt: date,
    game: GuessUserGame,
) -> Optional[int]:
    """Return ``board_entry_id`` iff it exists on ``day_pt`` and its raw answers match ``game``."""
    if board_entry_id is None:
        return None
    saved_rows = (
        await db.execute(
            select(GuessUserAnswer.card_index, GuessUserAnswer.guess_value)
            .where(GuessUserAnswer.game_id == int(game.id))
            .order_by(GuessUserAnswer.card_index.asc())
        )
    ).all()
    if not saved_rows:
        return None
    raw_answers = _raw_answers_from_pairs(
        [(int(ci), int(gv)) for ci, gv in saved_rows],
        game.meta_json if isinstance(game.meta_json, dict) else None,
    )
    return await _board_entry_matches_raw_answers(
        db, board_entry_id=board_entry_id, day_pt=day_pt, raw_answers=raw_answers
    )


async def _fill_empty_board_entry_id(
    db: AsyncSession,
    *,
    existing_game: GuessUserGame,
    board_entry_id: Optional[int],
    day_pt: date,
) -> bool:
    """Fill ``board_entry_id`` on ``existing_game`` iff empty, same-day, and answers match (#15493)."""
    if (
        existing_game.board_entry_id is not None
        or board_entry_id is None
        or day_pt != existing_game.day_pt
    ):
        return False
    safe_board_entry_id = await _board_entry_matches_saved_answers(
        db,
        board_entry_id=board_entry_id,
        day_pt=existing_game.day_pt,
        game=existing_game,
    )
    if safe_board_entry_id is None:
        return False
    res = await db.execute(
        sa_update(GuessUserGame)
        .where(
            GuessUserGame.id == existing_game.id,
            GuessUserGame.board_entry_id.is_(None),
        )
        .values(board_entry_id=safe_board_entry_id)
    )
    if (res.rowcount or 0) > 0:
        existing_game.board_entry_id = safe_board_entry_id
        await db.flush()
        return True
    existing_game.board_entry_id = await db.scalar(
        select(GuessUserGame.board_entry_id).where(
            GuessUserGame.id == existing_game.id
        )
    )
    await db.flush()
    return False


async def _maybe_fill_empty_board_entry_id(
    db: AsyncSession,
    *,
    status_label: str,
    existing_game: GuessUserGame,
    payload: GuessUserGameSaveIn,
) -> None:
    """Fill ``board_entry_id`` on a re-save/carry-in iff empty and answers match (#15493)."""
    if status_label not in ("already_saved", "kept_existing_daily"):
        return
    await _fill_empty_board_entry_id(
        db,
        existing_game=existing_game,
        board_entry_id=payload.board_entry_id,
        day_pt=payload.day_pt,
    )


async def attach_board_entry_to_existing_daily_game(
    db: AsyncSession,
    *,
    user_id: int,
    day_pt: date,
    board_entry_id: int,
    group_code: str,
) -> bool:
    """Keep the group supplied by an accepted submission, never infer it from a public ID."""
    # A row lock alone cannot see an uncommitted first save. Wait for that
    # account's Daily writer before looking up the game, even on the first Add.
    await _acquire_advisory_lock(db, _DAILY_ACCOUNT_LOCK_NS, int(user_id))
    existing_game = await db.scalar(
        select(GuessUserGame)
        .where(
            GuessUserGame.user_id == int(user_id),
            GuessUserGame.game_kind == "daily",
            GuessUserGame.day_pt == day_pt,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if existing_game is None or existing_game.board_entry_id not in (None, board_entry_id):
        return False
    meta = dict(existing_game.meta_json or {})
    if existing_game.board_entry_id is not None and meta.get("group_code"):
        return False
    matched_id = await _board_entry_matches_saved_answers(
        db,
        board_entry_id=board_entry_id,
        day_pt=day_pt,
        game=existing_game,
    )
    if matched_id is None:
        return False

    meta["group_code"] = group_code
    try:
        _validate_meta_json(meta)
    except HTTPException:
        # A full metadata envelope must not break a successful group post
        # or discard existing fields. Keep the original ID-only behavior.
        if existing_game.board_entry_id is not None:
            return False
    else:
        existing_game.meta_json = meta
    existing_game.board_entry_id = matched_id
    await db.flush()
    return True


def _raw_answers_for_payload(payload: GuessUserGameSaveIn) -> list[int]:
    return _raw_answers_from_pairs(
        [
            (int(ans.card_index), int(ans.guess_value))
            for ans in sorted(payload.answers, key=lambda a: int(a.card_index))
        ],
        dict(payload.meta_json or {}),
    )


def _build_user_answer_rows(
    *,
    game_id: int,
    user_id: int,
    payload: GuessUserGameSaveIn,
    snapshots: list[list[str]],
    completed_at: datetime,
) -> list[GuessUserAnswer]:
    rows: list[GuessUserAnswer] = []
    for idx, ans in enumerate(payload.answers):
        ans_time = ans.answered_at or completed_at
        if ans_time.tzinfo is None:
            ans_time = ans_time.replace(tzinfo=timezone.utc)
        rows.append(
            GuessUserAnswer(
                game_id=game_id,
                user_id=user_id,
                game_kind=payload.game_kind,
                day_pt=payload.day_pt,
                card_index=int(ans.card_index),
                card_id=ans.card_id.strip(),
                card_kind=ans.card_kind.strip(),
                market_id=ans.market_id,
                outcome_id=ans.outcome_id,
                topic=ans.topic.strip(),
                categories_snapshot=snapshots[idx],
                guess_value=int(ans.guess_value),
                answer_value=int(ans.answer_value),
                abs_error=ans.abs_error,
                signed_bias=ans.signed_bias,
                is_correct=ans.is_correct,
                points=int(ans.points),
                answered_at=ans_time,
            )
        )
    return rows


async def _should_upgrade_existing_game(
    db: AsyncSession,
    *,
    existing_game: GuessUserGame,
    payload: GuessUserGameSaveIn,
) -> bool:
    """Upgrade an existing saved game only when the submission sends strictly more answer rows."""
    stored_answer_count = int(
        await db.scalar(
            select(func.count(GuessUserAnswer.id)).where(
                GuessUserAnswer.game_id == int(existing_game.id)
            )
        )
        or 0
    )
    return len(payload.answers) > stored_answer_count


async def _handle_existing_user_game(
    db: AsyncSession,
    *,
    user_id: int,
    status_label: str,
    existing_game: GuessUserGame,
    payload: GuessUserGameSaveIn,
) -> tuple[str, dict[str, Any]]:
    if not await _should_upgrade_existing_game(
        db, existing_game=existing_game, payload=payload
    ):
        await _maybe_fill_empty_board_entry_id(
            db, status_label=status_label, existing_game=existing_game, payload=payload
        )
        return (status_label, _serialize_game(existing_game))

    snapshots = await _build_server_categories_snapshots(db, payload.answers)
    now_utc = datetime.now(timezone.utc)
    completed_at = payload.completed_at or now_utc
    if completed_at.tzinfo is None:
        completed_at = completed_at.replace(tzinfo=timezone.utc)

    raw_answers = _raw_answers_for_payload(payload)
    safe_board_entry_id = (
        await _board_entry_matches_raw_answers(
            db,
            board_entry_id=payload.board_entry_id,
            day_pt=payload.day_pt,
            raw_answers=raw_answers,
        )
        if existing_game.board_entry_id is None
        else existing_game.board_entry_id
    )

    async with db.begin_nested():
        existing_game.edition_code = (
            payload.edition_code.strip() if payload.edition_code else existing_game.edition_code
        )
        existing_game.board_entry_id = safe_board_entry_id
        existing_game.score = int(payload.score)
        existing_game.correct_count = int(payload.correct_count)
        existing_game.cards_count = int(payload.cards_count)
        existing_game.avg_miss = payload.avg_miss
        existing_game.step_times = [float(x) for x in payload.step_times]
        existing_game.meta_json = dict(payload.meta_json or {})
        existing_game.completed_at = completed_at

        await db.execute(
            sa_delete(GuessUserAnswer).where(
                GuessUserAnswer.game_id == int(existing_game.id)
            )
        )
        for row in _build_user_answer_rows(
            game_id=int(existing_game.id),
            user_id=user_id,
            payload=payload,
            snapshots=snapshots,
            completed_at=completed_at,
        ):
            db.add(row)
        await db.flush()

    return ("saved", _serialize_game(existing_game))


async def _save_user_game(
    db: AsyncSession,
    *,
    user_id: int,
    payload: GuessUserGameSaveIn,
) -> tuple[str, dict[str, Any]]:
    _validate_day_pt(payload.day_pt)
    clean_client_id = _clean_client_game_id(payload.client_game_id)
    _validate_meta_json(payload.meta_json)
    _validate_answers(payload.answers)
    # #16675: a served Rodeo or Showdown card is saved under its card number. Its
    # market comes from the card bank, whatever the client put in the market field.
    payload = payload.model_copy(
        update={"answers": await with_bank_card_markets(db, payload.answers)}
    )

    # Use the same transaction lock as signed group submissions. One key per
    # account keeps multi-day carry-ins independent of their input order.
    if payload.game_kind == "daily":
        await _acquire_advisory_lock(db, _DAILY_ACCOUNT_LOCK_NS, int(user_id))

    existing = await _find_existing_game(
        db,
        user_id=user_id,
        game_kind=payload.game_kind,
        day_pt=payload.day_pt,
        client_game_id=clean_client_id,
    )
    if existing is not None:
        status_label, existing_game = existing
        return await _handle_existing_user_game(
            db,
            user_id=user_id,
            status_label=status_label,
            existing_game=existing_game,
            payload=payload,
        )

    if payload.game_kind in ("rodeo", "showdown"):
        existing_runs = await db.scalar(
            select(func.count(GuessUserGame.id)).where(
                GuessUserGame.user_id == user_id,
                GuessUserGame.day_pt == payload.day_pt,
                GuessUserGame.game_kind.in_(("rodeo", "showdown")),
            )
        )
        if (existing_runs or 0) >= _MAX_RUNS_PER_DAY:
            raise HTTPException(
                status_code=429,
                detail=f"Daily run limit of {_MAX_RUNS_PER_DAY} reached",
            )

    first_save_raw_answers = _raw_answers_for_payload(payload)
    safe_board_entry_id = await _board_entry_matches_raw_answers(
        db,
        board_entry_id=payload.board_entry_id,
        day_pt=payload.day_pt,
        raw_answers=first_save_raw_answers,
    )
    snapshots = await _build_server_categories_snapshots(db, payload.answers)
    now_utc = datetime.now(timezone.utc)
    completed_at = payload.completed_at or now_utc
    if completed_at.tzinfo is None:
        completed_at = completed_at.replace(tzinfo=timezone.utc)

    created_game: Optional[GuessUserGame] = None
    try:
        async with db.begin_nested():
            created_game = GuessUserGame(
                user_id=user_id,
                game_kind=payload.game_kind,
                day_pt=payload.day_pt,
                client_game_id=clean_client_id,
                edition_code=(
                    payload.edition_code.strip() if payload.edition_code else None
                ),
                board_entry_id=safe_board_entry_id,
                score=int(payload.score),
                correct_count=int(payload.correct_count),
                cards_count=int(payload.cards_count),
                avg_miss=payload.avg_miss,
                step_times=[float(x) for x in payload.step_times],
                meta_json=dict(payload.meta_json or {}),
                completed_at=completed_at,
            )
            db.add(created_game)
            await db.flush()

            for row in _build_user_answer_rows(
                game_id=int(created_game.id),
                user_id=user_id,
                payload=payload,
                snapshots=snapshots,
                completed_at=completed_at,
            ):
                db.add(row)
            await db.flush()
    except IntegrityError:
        existing_after_race = await _find_existing_game(
            db,
            user_id=user_id,
            game_kind=payload.game_kind,
            day_pt=payload.day_pt,
            client_game_id=clean_client_id,
        )
        if existing_after_race is not None:
            status_label, existing_game = existing_after_race
            return await _handle_existing_user_game(
                db,
                user_id=user_id,
                status_label=status_label,
                existing_game=existing_game,
                payload=payload,
            )
        raise HTTPException(status_code=409, detail="Game save conflict")

    assert created_game is not None
    return ("saved", _serialize_game(created_game))


@router.post("/games", status_code=200)
async def save_my_guess_game(
    body: GuessUserGameSaveIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_rw),
):
    """Idempotently save one finished Daily, Rodeo, or Showdown game for the signed-in user."""
    status_label, game_payload = await _save_user_game(
        db, user_id=int(current_user.id), payload=body
    )
    await db.commit()
    return {"status": status_label, "game": game_payload}


@router.post("/games/carry-in", status_code=200)
async def carry_in_my_guess_games(
    body: GuessCarryInRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_rw),
):
    """Carry in finished device games on sign-in without replacing existing account Dailies or altering board rows."""
    uid = int(current_user.id)
    results: list[dict[str, Any]] = []
    saved_count = 0
    already_saved_count = 0
    kept_existing_daily_count = 0

    for item in body.games:
        status_label, game_payload = await _save_user_game(
            db, user_id=uid, payload=item
        )
        if status_label == "saved":
            saved_count += 1
        elif status_label == "already_saved":
            already_saved_count += 1
        elif status_label == "kept_existing_daily":
            kept_existing_daily_count += 1
        results.append(
            {
                "status": status_label,
                "client_game_id": item.client_game_id.strip(),
                "game_kind": item.game_kind,
                "day_pt": item.day_pt.isoformat(),
                "game": game_payload,
            }
        )

    await db.commit()
    return {
        "saved_count": saved_count,
        "already_saved_count": already_saved_count,
        "kept_existing_daily_count": kept_existing_daily_count,
        "results": results,
    }


@router.post("/five-card-day", status_code=200)
async def save_my_five_card_day(
    body: GuessFiveCardDayIn,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_rw),
):
    """Count the first five Daily cards as playing that day, for the streak (570: A, #15273).

    Only the day is kept. The Daily itself stays open: the board, the score and
    ``daily_played`` still need all fifteen.
    """
    uid = int(current_user.id)
    today = today_pt()
    yesterday = today - timedelta(days=1)
    # Yesterday too, for a fifth card answered just before midnight.
    if body.day_pt not in (today, yesterday):
        raise HTTPException(status_code=422, detail="day_pt out of range")

    client_game_id = f"daily-five-{body.day_pt.isoformat()}"
    await _acquire_advisory_lock(db, _DAILY_ACCOUNT_LOCK_NS, uid)
    existing = await _find_existing_game(
        db,
        user_id=uid,
        game_kind=FIVE_CARD_DAY_KIND,
        day_pt=body.day_pt,
        client_game_id=client_game_id,
    )
    if existing is None:
        db.add(
            GuessUserGame(
                user_id=uid,
                game_kind=FIVE_CARD_DAY_KIND,
                day_pt=body.day_pt,
                client_game_id=client_game_id,
                cards_count=5,
                completed_at=datetime.now(timezone.utc),
            )
        )
    await db.commit()

    days = set(
        (
            await db.scalars(
                select(GuessUserGame.day_pt)
                .where(
                    GuessUserGame.user_id == uid,
                    GuessUserGame.game_kind.in_(("daily", FIVE_CARD_DAY_KIND)),
                )
                .distinct()
            )
        ).all()
    )
    return {
        "day_pt": body.day_pt.isoformat(),
        "streak": _compute_daily_streak(days, anchor_day=today),
    }


@router.get("/games", status_code=200)
async def get_my_guess_games(
    day: Optional[date] = Query(default=None),
    game_kind: Optional[Literal["daily", "rodeo", "showdown"]] = Query(default=None),
    include_answers: bool = Query(default=True),
    answers_for_game_id: Optional[int] = Query(default=None, ge=1),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Read the authenticated user's synced games for a day plus account Daily streak."""
    uid = int(current_user.id)
    anchor_today = today_pt()
    target_day = day or anchor_today

    # Read before the day's games: a save landing between the two reads is then added below, so the
    # count never holds a day that ``daily_played`` says is still open (#15310).
    daily_days = set(
        (
            await db.scalars(
                select(GuessUserGame.day_pt)
                .where(
                    GuessUserGame.user_id == uid,
                    GuessUserGame.game_kind == "daily",
                )
                .distinct()
            )
        ).all()
    )
    daily_days |= await load_five_card_days(db, user_id=uid, today=anchor_today)

    stmt = select(GuessUserGame).where(
        GuessUserGame.user_id == uid,
        GuessUserGame.day_pt == target_day,
        GuessUserGame.game_kind != FIVE_CARD_DAY_KIND,
    )
    if game_kind is not None:
        stmt = stmt.where(GuessUserGame.game_kind == game_kind)
    stmt = stmt.order_by(GuessUserGame.completed_at.asc(), GuessUserGame.id.asc())

    day_games = list((await db.scalars(stmt)).all())
    answer_game_ids = {
        int(game.id)
        for game in day_games
        if (include_answers and game.game_kind == "daily")
        or (answers_for_game_id is not None and int(game.id) == answers_for_game_id)
    }
    answers_by_game: dict[int, list[GuessUserAnswer]] = {}
    if answer_game_ids:
        answers_by_game = await _load_game_answers(
            db,
            user_id=uid,
            game_ids=sorted(answer_game_ids),
        )

    serialized_games = [
        _serialize_game(
            game,
            (
                answers_by_game.get(int(game.id), [])
                if int(game.id) in answer_game_ids
                else None
            ),
        )
        for game in day_games
    ]
    daily_game = next(
        (g for g in serialized_games if g["game_kind"] == "daily"),
        None,
    )
    if daily_game is not None:
        daily_days.add(target_day)

    return {
        "day_pt": target_day.isoformat(),
        "daily_played": daily_game is not None,
        "daily_game": daily_game,
        "games": serialized_games,
        "daily_days_played": len(daily_days),
        "daily_streak": _compute_daily_streak(daily_days, anchor_day=anchor_today),
    }


@router.get("/games/{game_id}", status_code=200)
async def get_my_guess_game_detail(
    game_id: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Read one synced game and its answers for the authenticated user."""
    uid = int(current_user.id)
    game = await db.scalar(
        select(GuessUserGame).where(
            GuessUserGame.id == game_id,
            GuessUserGame.user_id == uid,
        )
    )
    if game is None:
        raise HTTPException(status_code=404, detail="Game not found")
    answers_map = await _load_game_answers(db, user_id=uid, game_ids=[int(game.id)])
    return {"game": _serialize_game(game, answers_map.get(int(game.id), []))}


@router.get("/calls-recap", status_code=200)
async def get_my_calls_recap(
    limit: int = Query(default=RECAP_DEFAULT_LIMIT, ge=1, le=RECAP_MAX_LIMIT),
    days: int = Query(default=RECAP_LOOKBACK_DAYS, ge=1, le=30),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Return signed-in player's recent calls that meaningfully moved or settled."""
    uid = int(current_user.id)
    now_utc = datetime.now(timezone.utc)
    # Pad SQL day_pt floor by +1 day for PT/UTC offset; build_calls_recap enforces exact UTC cutoff.
    cutoff_day = today_pt() - timedelta(days=days + 1)
    try:
        answers = list(
            (
                await db.scalars(
                    select(GuessUserAnswer)
                    .where(
                        GuessUserAnswer.user_id == uid,
                        GuessUserAnswer.day_pt >= cutoff_day,
                    )
                    .order_by(GuessUserAnswer.answered_at.desc(), GuessUserAnswer.id.desc())
                )
            ).all()
        )
    except (OperationalError, ProgrammingError) as exc:
        err_text = str(exc)
        if "guess_user_answers" in err_text:
            return {
                "available": False,
                "generated_at": now_utc.isoformat(),
                "lookback_days": days,
                "min_swing_pp": 5,
                "checked_count": 0,
                "withheld_count": 0,
                "settled_count": 0,
                "moved_count": 0,
                "items": [],
            }
        raise

    if not answers:
        return build_calls_recap([], {}, {}, {}, now=now_utc, limit=limit, lookback_days=days)

    bank_nums = {
        n
        for ans in answers
        if (n := bank_card_number(ans.card_id)) is not None
    }
    bank_targets = await bank_card_targets(db, bank_nums) if bank_nums else {}

    market_ids: set[int] = set()
    for ans in answers:
        n = bank_card_number(ans.card_id)
        if n is not None and n in bank_targets:
            mid, _oid = bank_targets[n]
        else:
            mid = ans.market_id
            if n is not None and mid == n:
                mid = None
        if mid is not None and int(mid) > 0:
            market_ids.add(int(mid))

    markets_by_id: dict[int, FuturesMarket] = {}
    outcomes_by_id: dict[int, FuturesOutcome] = {}
    if market_ids:
        markets = list(
            (
                await db.scalars(
                    select(FuturesMarket).where(FuturesMarket.id.in_(sorted(market_ids)))
                )
            ).all()
        )
        markets_by_id = {int(m.id): m for m in markets}
        outcomes = list(
            (
                await db.scalars(
                    select(FuturesOutcome).where(FuturesOutcome.market_id.in_(sorted(market_ids)))
                )
            ).all()
        )
        outcomes_by_id = {int(o.id): o for o in outcomes}

    return build_calls_recap(
        answers,
        markets_by_id,
        outcomes_by_id,
        bank_targets,
        now=now_utc,
        limit=limit,
        lookback_days=days,
    )
