"""Stage 2 Rodeo bank maintenance and live-serve query logic (#14919, 671: A).

Separates:
1. ``refresh_guess_rodeo_cards_bank`` — background-only task that retires stale,
   started, settling-soon, or off-contract cards and writes new cards (max 40
   per run, one small LLM call per new card with the DB transaction closed
   before each call, up to 50 active cards per topic).
2. ``load_served_rodeo_cards`` — read-only route loader that reads every served
   card's integer percent from the SAME market-detail code as ``GET /api/futures/{id}``
   and enforces event-start / resolution-date retirement at serve time.
"""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta, timezone
import json
import logging
import math
import os
from pathlib import Path
import re
import time
from typing import Any, Callable, Mapping, Optional, Sequence

from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import func, or_, select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from sqlalchemy.orm.attributes import set_committed_value

from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOutcome,
    GuessCardRating,
    GuessDailyEdition,
    GuessRodeoCard,
    RankingGrade,
    User,
)
from app.services.llm_request import complete_chat_detailed
from app.utils.behavioral_taste_signals import BehavioralTasteProfile
from app.utils.daily_label_set import is_placeholder_card_text
from app.utils.derived_cu_review import rodeo_draft_id
from app.utils.label_batch_mixing import fold_great_answer
from app.utils.discover_llm_view import get_discover_llm_view
from app.utils.entity_verified_facts import make_outcome_fact_resolver
from app.utils.futures_price_screen import (
    MarketPriceScreen,
    dated_trade_points,
    withheld_price_outcome_ids_for_markets,
)
from app.utils.graded_card import rendered_percent as graded_rendered_percent
from app.utils.guess_daily import (
    MAX_OUTCOME_AGE,
    PT_TZ,
    SCHEDULE_PATH,
    _is_draft_edition,
    card_taste_rank_key,
)
from app.utils.guess_daily_writer import _extract_response_text
from app.utils.guess_rodeo_card_kinds import (
    CardEligibilityError,
    compute_everyone_but_favorite,
    compute_group_by_fact,
    compute_one_of_two,
    compute_sum_of_named,
    propose_derived_market_rodeo_specs,
)
from app.utils.guess_rodeo_rules import (
    RODEO_MARKET_SCAN_LIMIT,
    RODEO_MAX_NEW_CARDS_PER_RUN,
    RODEO_MAX_PERCENT,
    RODEO_MAX_PER_TOPIC,
    resolve_card_cluster,
    RODEO_MIN_LIVE_CARDS,
    RODEO_MIN_PERCENT,
    RODEO_MIN_PER_TOPIC,
    RODEO_STATEMENT_MAX_CHARS,
    RODEO_SUB_MAX_CHARS,
    RODEO_TOPICS,
    ground_rodeo_sub,
    is_dealable,
    is_disallowed_rodeo_subject,
    machine_sub_faults,
    rodeo_statement_grounding_faults,
    rodeo_sub_label_faults,
    rodeo_topic,
    statement_faults,
    statement_market_faults,
    writer_context_requirement_faults,
)
from app.utils.guess_sheet_v3_rules import rodeo_writer_sheet_v3_faults
from app.utils.guess_story_clusters import story_cluster
from app.utils.ladder_monotonicity import cumulative_outcome_ladder
from app.utils.league_classification import is_not_promoted_league
from app.utils.live_taste_model import is_live_taste_scoring_enabled
from app.utils.market_team_sport import market_event_slug, market_league_sport_key
from app.utils.owner_card_ratings import (
    OWNER_CARD_RATINGS_PATH,
    OWNER_POSITIVE_VERDICTS,
    is_owner_positive_verdict,
    load_owner_card_ratings_rows,
    owner_card_rating_for_statement,
    owner_statement_hash,
)

logger = logging.getLogger(__name__)

RODEO_REFRESH_WALL_BUDGET_S: float = 90.0
RODEO_REFRESH_SOFT_LIMIT_S: float = 120.0
RODEO_WRITER_CALL_TIMEOUT_S: float = 45.0
RODEO_REFRESH_SAVE_RESERVE_S: float = 10.0


def rodeo_latest_call_start_s(
    *,
    wall_budget_s: float = RODEO_REFRESH_WALL_BUDGET_S,
    soft_limit_s: float = RODEO_REFRESH_SOFT_LIMIT_S,
    call_timeout_s: float = RODEO_WRITER_CALL_TIMEOUT_S,
    save_reserve_s: float = RODEO_REFRESH_SAVE_RESERVE_S,
) -> float:
    """Latest elapsed seconds at which a Rodeo writer model call may start."""
    return min(wall_budget_s, max(0.0, soft_limit_s - call_timeout_s - save_reserve_s))
RODEO_NEXT_RUN_WINDOW: timedelta = timedelta(hours=2)
RODEO_WRITER_MAX_OUTPUT_TOKENS: int = 4096
DAILY_STOCK_TAG_SOURCE = "daily_stock"
DEFAULT_MACHINE_CARD_SOURCE = "machine"
PROPOSER_VERSION = 1
#: Owner ``"great"`` carries double the positive weight of ``"good"`` (or a player
#: thumbs-up = 1) in Call 309 writer feedback and picker preference/skip resistance,
#: separating standout cards from merely acceptable ones without erasing repeated
#: player thumbs-down (#15141 Call 319).
OWNER_GREAT_WEIGHT: int = 2
#: Named switch gating machine-written Rodeo cards on GET /api/guess/rodeo/cards (#14919, Decision 782 / Call 308).
RODEO_MACHINE_CARDS_CLEARED: bool = True


def _is_daily_stock_row(row: GuessRodeoCard) -> bool:
    return str((row.tags or {}).get("source") or "") == DAILY_STOCK_TAG_SOURCE


_RODEO_CARD_ID_RE = re.compile(r"^srv-(\d+)$")
_RODEO_GRADE_ITEM_KEY_RE = re.compile(r"^rodeo:srv-(\d+)(?::v(\d+))?$")
_USER_GRADER_RE = re.compile(r"^user:(\d+)$")
_GRADE_RETIRE_REASONS: dict[str, str] = {
    "neither": "drop",
    "dull": "dull",
    "interesting": "fix",
}


async def _db_scalars_all(db: Any, stmt: Any) -> list[Any]:
    if hasattr(db, "scalars"):
        return list((await db.scalars(stmt)).all())
    return list((await db.execute(stmt)).scalars().all())


async def _db_scalar(db: Any, stmt: Any) -> Any:
    if hasattr(db, "scalar"):
        return await db.scalar(stmt)
    return (await db.execute(stmt)).scalar_one_or_none()


def rodeo_card_item_key(card_id: int, version: int | None = 1) -> str:
    """Return canonical triage ``item_key`` with ``:v<n>`` suffix for rewritten versions."""
    ver = int(version or 1)
    if ver <= 1:
        return f"rodeo:srv-{int(card_id)}"
    return f"rodeo:srv-{int(card_id)}:v{ver}"


def _active_grade_block_reason(
    row: Any,
    *,
    card: GuessRodeoCard,
    graded_version: int | None,
) -> str | None:
    """Return ``drop``/``dull``/``fix`` if the grade currently blocks serving ``card``."""
    raw_grade = fold_great_answer(getattr(row, "grade", ""))
    if raw_grade in ("shareable", "keep"):
        return None
    reason = _GRADE_RETIRE_REASONS.get(raw_grade)
    if reason is None:
        return None
    if reason in ("drop", "dull"):
        return reason

    # Fix hides the card until rewritten (version bumped past graded version).
    card_ver = int(getattr(card, "version", None) or 1)
    if graded_version is not None:
        return "fix" if card_ver <= graded_version else None
    if card_ver <= 1:
        return "fix"
    card_updated = _as_utc(getattr(card, "updated_at", None))
    graded_at = _as_utc(getattr(row, "graded_at", None))
    if card_updated is not None and graded_at is not None and graded_at > card_updated:
        return "fix"
    return None


async def _load_grade_block_entries(
    db: AsyncSession,
    cards: Sequence[GuessRodeoCard],
) -> dict[int, tuple[str, datetime, int]]:
    """Return ``{card_id: (reason, graded_at, grade_row_id)}`` for latest owner triage blocks (#15868)."""
    cards_by_id = {
        int(card.id): card
        for card in cards
        if getattr(card, "id", None) is not None
    }
    if not cards_by_id:
        return {}

    stmt = select(RankingGrade).where(
        RankingGrade.surface == "label_triage",
        RankingGrade.expert.is_(True),
        RankingGrade.item_key.like("rodeo:srv-%"),
    )
    try:
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():
                grade_rows = await _db_scalars_all(db, stmt)
        else:
            grade_rows = await _db_scalars_all(db, stmt)
    except (OperationalError, ProgrammingError) as exc:
        msg = str(exc).lower()
        if "no such table" in msg or "does not exist" in msg or "undefinedtable" in msg:
            return {}
        raise

    if not grade_rows:
        return {}

    # Call 378 item 3 (#15878): only the owner's answers change what stays in play.
    # Query only owner account ids instead of scanning the entire users table.
    owner_ids: set[int] = set()
    try:
        u_stmt = select(User.id).where(func.lower(User.access_level) == "owner")
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():
                id_rows = await _db_scalars_all(db, u_stmt)
        else:
            id_rows = await _db_scalars_all(db, u_stmt)
        owner_ids = {int(uid) for uid in id_rows if uid is not None}
    except (OperationalError, ProgrammingError) as exc:
        msg = str(exc).lower()
        if "no such table" not in msg and "does not exist" not in msg and "undefinedtable" not in msg:
            raise

    by_card: dict[int, list[tuple[Any, int | None]]] = {}
    for row in grade_rows:
        if not bool(getattr(row, "expert", False)):
            continue
        grader_norm = " ".join(str(getattr(row, "grader", "") or "").split()).lower()
        user_match = _USER_GRADER_RE.match(grader_norm)
        if user_match is not None:
            if int(user_match.group(1)) not in owner_ids:
                continue
        elif not grader_norm:
            continue
        match = _RODEO_GRADE_ITEM_KEY_RE.match(str(getattr(row, "item_key", "") or "").strip())
        if not match:
            continue
        cid = int(match.group(1))
        if cid not in cards_by_id:
            continue
        graded_ver = int(match.group(2)) if match.group(2) is not None else None
        by_card.setdefault(cid, []).append((row, graded_ver))

    entries: dict[int, tuple[str, datetime, int]] = {}
    epoch_min = datetime.min.replace(tzinfo=timezone.utc)
    for cid, pairs in by_card.items():
        latest_row, latest_ver = max(
            pairs,
            key=lambda p: (
                _as_utc(getattr(p[0], "graded_at", None)) or epoch_min,
                int(getattr(p[0], "id", 0) or 0),
            ),
        )
        reason = _active_grade_block_reason(
            latest_row,
            card=cards_by_id[cid],
            graded_version=latest_ver,
        )
        if reason is not None:
            graded_at = _as_utc(getattr(latest_row, "graded_at", None)) or epoch_min
            grade_id = int(getattr(latest_row, "id", 0) or 0)
            entries[cid] = (reason, graded_at, grade_id)
    return entries


def _apply_grade_block_floor(
    pending_candidates: Sequence[tuple[int, str]],
    block_entries: Mapping[int, tuple[str, datetime, int]],
    *,
    total_count: int,
    topic_counts: Mapping[str, int],
) -> set[int]:
    """Return card ids whose ``dull``/``fix`` grades can act without breaking the floor.

    Drops already act unconditionally before counting ``total_count`` /
    ``topic_counts``. Dull and Fix act in chronological grade order only while
    keeping at least ``RODEO_MIN_LIVE_CARDS`` cards total and
    ``RODEO_MIN_PER_TOPIC`` cards in each topic (#15868).
    """
    remaining_total = int(total_count)
    remaining_by_topic: dict[str, int] = {
        t: int(topic_counts.get(t, 0)) for t in RODEO_TOPICS
    }
    ordered_pending: list[tuple[datetime, int, int, str]] = []
    for cid, topic in pending_candidates:
        entry = block_entries.get(int(cid))
        if entry is None:
            continue
        reason, graded_at, grade_id = entry
        if reason not in ("dull", "fix"):
            continue
        ordered_pending.append((graded_at, grade_id, int(cid), topic))
    ordered_pending.sort()

    acted_ids: set[int] = set()
    for _graded_at, _grade_id, cid, topic in ordered_pending:
        if remaining_total - 1 < RODEO_MIN_LIVE_CARDS:
            continue
        if remaining_by_topic.get(topic, 0) - 1 < RODEO_MIN_PER_TOPIC:
            continue
        acted_ids.add(cid)
        remaining_total -= 1
        remaining_by_topic[topic] = remaining_by_topic.get(topic, 0) - 1
    return acted_ids


async def _load_grade_retired_rodeo_cards(
    db: AsyncSession,
    cards: Sequence[GuessRodeoCard],
) -> dict[int, str]:
    """Return ``{card_id: reason}`` for Rodeo cards currently blocked by triage grades (#15868)."""
    entries = await _load_grade_block_entries(db, cards)
    return {cid: entry[0] for cid, entry in entries.items()}


async def _load_thumbs_down_retired_card_ids(
    db: AsyncSession,
    card_ids: Optional[Sequence[int]] = None,
) -> set[int]:
    """Return bank card ids whose stored player thumbs-down strictly outnumber thumbs-up (#14919, Call 308)."""
    stmt = (
        select(GuessCardRating.card_id)
        .group_by(GuessCardRating.card_id)
        .having(
            func.coalesce(func.sum(GuessCardRating.card_down), 0)
            > func.coalesce(func.sum(GuessCardRating.card_up), 0)
        )
    )
    if card_ids is not None:
        keys = [f"srv-{int(cid)}" for cid in card_ids]
        if not keys:
            return set()
        stmt = stmt.where(GuessCardRating.card_id.in_(keys))
    else:
        stmt = stmt.where(GuessCardRating.card_id.like("srv-%"))

    retired: set[int] = set()
    try:
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():
                rows = await _db_scalars_all(db, stmt)
        else:
            rows = await _db_scalars_all(db, stmt)
    except (OperationalError, ProgrammingError) as exc:
        msg = str(exc).lower()
        if "no such table" in msg or "does not exist" in msg or "undefinedtable" in msg:
            return set()
        raise
    for raw_cid in rows:
        m = _RODEO_CARD_ID_RE.match(str(raw_cid or ""))
        if m:
            retired.add(int(m.group(1)))
    return retired


FEEDBACK_SKIP_MIN_RATINGS: int = 3


async def _load_rodeo_player_rating_rows(
    db: AsyncSession,
) -> list[dict[str, Any]]:
    """Return cumulative player rating + reason counts per Rodeo card id ('srv-<id>')."""
    stmt = (
        select(
            GuessCardRating.card_id,
            func.coalesce(func.sum(GuessCardRating.card_up), 0).label("card_up"),
            func.coalesce(func.sum(GuessCardRating.card_down), 0).label("card_down"),
            func.coalesce(func.sum(GuessCardRating.down_unknown_subject), 0).label(
                "down_unknown_subject"
            ),
            func.coalesce(func.sum(GuessCardRating.down_too_hard), 0).label("down_too_hard"),
            func.coalesce(func.sum(GuessCardRating.down_too_obvious), 0).label(
                "down_too_obvious"
            ),
            func.coalesce(func.sum(GuessCardRating.down_confusing), 0).label("down_confusing"),
            func.coalesce(func.sum(GuessCardRating.down_not_interesting), 0).label(
                "down_not_interesting"
            ),
        )
        .where(GuessCardRating.card_id.like("srv-%"))
        .group_by(GuessCardRating.card_id)
    )
    try:
        if hasattr(db, "begin_nested"):
            async with db.begin_nested():
                rows = (await db.execute(stmt)).all()
        else:
            rows = (await db.execute(stmt)).all()
    except (OperationalError, ProgrammingError) as exc:
        msg = str(exc).lower()
        if "no such table" in msg or "does not exist" in msg or "undefinedtable" in msg:
            return []
        raise

    out: list[dict[str, Any]] = []
    for row in rows:
        raw_cid = row[0] if isinstance(row, tuple) else getattr(row, "card_id", "")
        m = _RODEO_CARD_ID_RE.match(str(raw_cid or ""))
        if not m:
            continue
        out.append(
            {
                "card_id": int(m.group(1)),
                "card_up": max(0, int((row[1] if isinstance(row, tuple) else row.card_up) or 0)),
                "card_down": max(
                    0, int((row[2] if isinstance(row, tuple) else row.card_down) or 0)
                ),
                "down_unknown_subject": max(
                    0,
                    int((row[3] if isinstance(row, tuple) else row.down_unknown_subject) or 0),
                ),
                "down_too_hard": max(
                    0, int((row[4] if isinstance(row, tuple) else row.down_too_hard) or 0)
                ),
                "down_too_obvious": max(
                    0, int((row[5] if isinstance(row, tuple) else row.down_too_obvious) or 0)
                ),
                "down_confusing": max(
                    0, int((row[6] if isinstance(row, tuple) else row.down_confusing) or 0)
                ),
                "down_not_interesting": max(
                    0,
                    int((row[7] if isinstance(row, tuple) else row.down_not_interesting) or 0),
                ),
            }
        )
    return out


def build_rodeo_feedback_context(
    existing_rows: Sequence[GuessRodeoCard],
    player_rows: Sequence[Mapping[str, Any]],
    owner_rows: Sequence[Mapping[str, Any]] = (),
    *,
    min_skip_ratings: int = FEEDBACK_SKIP_MIN_RATINGS,
) -> dict[str, Any]:
    """Build Call 309 nightly feedback summary + picker skip sets from stored & owner ratings."""
    cards_by_id: dict[int, GuessRodeoCard] = {}
    cards_by_hash: dict[str, GuessRodeoCard] = {}
    for row in existing_rows:
        rid = getattr(row, "id", None)
        if rid is not None:
            cards_by_id[int(rid)] = row
        h = owner_statement_hash(str(getattr(row, "prompt", "") or ""))
        if h:
            cards_by_hash.setdefault(h, row)

    def _new_acc(topic_disp: str, label_disp: str) -> dict[str, Any]:
        return {
            "topic": topic_disp,
            "label": label_disp,
            "up": 0,
            "raw_up": 0,
            "great": 0,
            "down": 0,
            "rating_count": 0,
            "boring": 0,
            "unknown": 0,
            "confusing": 0,
            "hard": 0,
        }

    buckets: dict[tuple[str, str, str], dict[str, Any]] = {}
    topic_owner_acc: dict[str, dict[str, int]] = {}

    def _record_card_feedback(
        row: GuessRodeoCard,
        *,
        up: int,
        raw_up: int,
        great: int,
        down: int,
        rating_count: int,
        boring: int = 0,
        unknown: int = 0,
        confusing: int = 0,
        hard: int = 0,
    ) -> None:
        topic_disp = str(getattr(row, "topic", "") or "").strip() or "unknown"
        topic_low = topic_disp.lower()
        row_tags = getattr(row, "tags", None) or {}
        for dim, raw_label in (
            ("kind", row_tags.get("archetype")),
            ("subject", row_tags.get("subtopic")),
        ):
            label_disp = str(raw_label or "").strip()
            if not label_disp:
                continue
            key = (topic_low, dim, label_disp.lower())
            acc = buckets.setdefault(key, _new_acc(topic_disp, label_disp))
            acc["up"] += up
            acc["raw_up"] += raw_up
            acc["great"] += great
            acc["down"] += down
            acc["rating_count"] += rating_count
            acc["boring"] += boring
            acc["unknown"] += unknown
            acc["confusing"] += confusing
            acc["hard"] += hard

    for pr in player_rows:
        cid = int(pr.get("card_id") or 0)
        card_row = cards_by_id.get(cid)
        if card_row is None:
            continue
        p_up = int(pr.get("card_up") or 0)
        p_down = int(pr.get("card_down") or 0)
        _record_card_feedback(
            card_row,
            up=p_up,
            raw_up=p_up,
            great=0,
            down=p_down,
            rating_count=p_up + p_down,
            boring=int(pr.get("down_not_interesting") or 0),
            unknown=int(pr.get("down_unknown_subject") or 0),
            confusing=int(pr.get("down_confusing") or 0),
            hard=int(pr.get("down_too_hard") or 0),
        )

    for orow in owner_rows:
        h = str(orow.get("h") or "").strip().lower()
        v = str(orow.get("v") or "").strip().lower()
        if v not in ("great", "good", "meh", "bad"):
            continue
        great = 1 if v == "great" else 0
        raw_up = 1 if v in OWNER_POSITIVE_VERDICTS else 0
        up = OWNER_GREAT_WEIGHT if v == "great" else (1 if v == "good" else 0)
        down = 1 if v in ("meh", "bad") else 0
        whys = {str(w).strip().lower() for w in (orow.get("why") or ())}
        boring = 1 if "boring" in whys else 0
        unknown = 1 if "subject" in whys else 0
        confusing = 1 if "confusing" in whys else 0
        hard = 1 if "hard" in whys else 0

        matched = cards_by_hash.get(h) if h else None
        if matched is not None:
            _record_card_feedback(
                matched,
                up=up,
                raw_up=raw_up,
                great=great,
                down=down,
                rating_count=1,
                boring=boring,
                unknown=unknown,
                confusing=confusing,
                hard=hard,
            )
        else:
            # Owner hashes without a matching card row have no kind/subject tags;
            # they only inform the topic-level prompt list and never trigger skips.
            t_disp = str(orow.get("topic") or "").strip()
            if t_disp:
                t_acc = topic_owner_acc.setdefault(
                    t_disp,
                    {
                        "up": 0,
                        "raw_up": 0,
                        "great": 0,
                        "down": 0,
                        "rating_count": 0,
                        "boring": 0,
                        "unknown": 0,
                        "confusing": 0,
                        "hard": 0,
                    },
                )
                t_acc["up"] += up
                t_acc["raw_up"] += raw_up
                t_acc["great"] += great
                t_acc["down"] += down
                t_acc["rating_count"] += 1
                t_acc["boring"] += boring
                t_acc["unknown"] += unknown
                t_acc["confusing"] += confusing
                t_acc["hard"] += hard

    skipped_kinds: set[tuple[str, str]] = set()
    skipped_subjects: set[tuple[str, str]] = set()
    skipped_buckets: list[dict[str, Any]] = []
    bucket_stats: dict[tuple[str, str, str], dict[str, int]] = {}
    lines_by_topic: dict[str, list[str]] = {}

    for (topic_low, dim, label_low), acc in sorted(
        buckets.items(),
        key=lambda kv: (
            kv[1]["topic"],
            -(kv[1]["up"] + kv[1]["down"]),
            -kv[1]["great"],
            kv[0][1],
            kv[1]["label"],
        ),
    ):
        total = acc["up"] + acc["down"]
        rating_count = acc["rating_count"]
        bucket_stats[(topic_low, dim, label_low)] = {
            "up": acc["up"],
            "raw_up": acc["raw_up"],
            "great": acc["great"],
            "down": acc["down"],
            "total": total,
            "rating_count": rating_count,
        }
        if rating_count >= min_skip_ratings and acc["down"] > acc["up"]:
            if dim == "kind":
                skipped_kinds.add((topic_low, label_low))
            elif dim == "subject":
                skipped_subjects.add((topic_low, label_low))
            skipped_buckets.append(
                {
                    "topic": acc["topic"],
                    "dimension": dim,
                    "label": acc["label"],
                    "up": acc["up"],
                    "down": acc["down"],
                    "total": rating_count,
                    "down_share": round(acc["down"] / total, 4) if total > 0 else 0.0,
                }
            )

        signals: list[str] = []
        if acc["boring"] > 0:
            signals.append(f"boring={acc['boring']}")
        if acc["unknown"] > 0:
            signals.append(f"unknown={acc['unknown']}")
        if acc["confusing"] > 0:
            signals.append(f"confusing={acc['confusing']}")
        if acc["hard"] > 0:
            signals.append(f"too_hard={acc['hard']}")
        if rating_count >= min_skip_ratings and acc["up"] > acc["down"]:
            if acc["great"] > 0:
                signals.append(f"great={acc['great']}")
            signals.append(f"liked={acc['raw_up']}/{rating_count}")
        elif rating_count >= min_skip_ratings and acc["down"] > acc["up"]:
            signals.append(f"disliked={acc['down']}/{rating_count}")

        if signals:
            lines_by_topic.setdefault(acc["topic"], []).append(
                f"{dim} '{acc['label']}' ({', '.join(signals)})"
            )

    for t_disp, t_acc in sorted(topic_owner_acc.items()):
        total = t_acc["rating_count"]
        if total <= 0:
            continue
        signals: list[str] = []
        for k, label in (
            ("boring", "boring"),
            ("unknown", "unknown"),
            ("confusing", "confusing"),
            ("hard", "too_hard"),
        ):
            if t_acc[k] > 0:
                signals.append(f"{label}={t_acc[k]}")
        if total >= min_skip_ratings and t_acc["up"] > t_acc["down"]:
            if t_acc["great"] > 0:
                signals.append(f"great={t_acc['great']}")
            signals.append(f"liked={t_acc['raw_up']}/{total}")
        elif total >= min_skip_ratings and t_acc["down"] > t_acc["up"]:
            signals.append(f"disliked={t_acc['down']}/{total}")
        if signals:
            lines_by_topic.setdefault(t_disp, []).append(
                f"topic ratings ({', '.join(signals)})"
            )

    summary_lines: list[str] = []
    for t_disp in sorted(lines_by_topic.keys()):
        items = "; ".join(lines_by_topic[t_disp][:6])
        summary_lines.append(f"- {t_disp}: {items}")

    return {
        "prompt_list": "\n".join(summary_lines[:16]),
        "skipped_kinds": skipped_kinds,
        "skipped_subjects": skipped_subjects,
        "skipped_buckets": skipped_buckets,
        "bucket_stats": bucket_stats,
    }


def _matched_skipped_bucket_keys(
    *,
    topic: str,
    tags: Mapping[str, Any],
    feedback_ctx: Mapping[str, Any],
) -> list[tuple[str, str, str]]:
    topic_low = str(topic or "").strip().lower()
    kind_low = str(tags.get("archetype") or "").strip().lower()
    subject_low = str(tags.get("subtopic") or "").strip().lower()
    matched: list[tuple[str, str, str]] = []
    if kind_low and (topic_low, kind_low) in (feedback_ctx.get("skipped_kinds") or ()):
        matched.append((topic_low, "kind", kind_low))
    if subject_low and (topic_low, subject_low) in (feedback_ctx.get("skipped_subjects") or ()):
        matched.append((topic_low, "subject", subject_low))
    return matched


def _candidate_down_share_key(
    *,
    topic: str,
    tags: Mapping[str, Any],
    feedback_ctx: Mapping[str, Any],
) -> tuple[float, float]:
    """Return (max_bucket_down_share, combined_down_share) for least-disliked ordering."""
    bucket_stats = feedback_ctx.get("bucket_stats") or {}
    topic_low = str(topic or "").strip().lower()
    shares: list[float] = []
    sum_down = 0
    sum_total = 0
    for dim, raw_label in (
        ("kind", tags.get("archetype")),
        ("subject", tags.get("subtopic")),
    ):
        label_low = str(raw_label or "").strip().lower()
        if not label_low:
            continue
        st = bucket_stats.get((topic_low, dim, label_low))
        if st and int(st.get("total") or 0) > 0:
            d = int(st["down"])
            t = int(st["total"])
            shares.append(d / t)
            sum_down += d
            sum_total += t
    max_share = max(shares) if shares else 0.0
    combined_share = (sum_down / sum_total) if sum_total > 0 else 0.0
    return (max_share, combined_share)


def _candidate_feedback_preference_key(
    *,
    topic: str,
    tags: Mapping[str, Any],
    feedback_ctx: Mapping[str, Any],
) -> tuple[float, float, int]:
    """Order least-disliked kinds/subjects ahead; when great exists, rank higher great counts first."""
    max_share, combined_share = _candidate_down_share_key(
        topic=topic, tags=tags, feedback_ctx=feedback_ctx
    )
    bucket_stats = feedback_ctx.get("bucket_stats") or {}
    topic_low = str(topic or "").strip().lower()
    sum_great = 0
    for dim, raw_label in (
        ("kind", tags.get("archetype")),
        ("subject", tags.get("subtopic")),
    ):
        label_low = str(raw_label or "").strip().lower()
        if not label_low:
            continue
        st = bucket_stats.get((topic_low, dim, label_low))
        if st:
            sum_great += int(st.get("great") or 0)
    return (max_share, combined_share, -sum_great)


def _is_passed_over_by_feedback(
    *,
    topic: str,
    tags: Mapping[str, Any],
    feedback_ctx: Mapping[str, Any],
) -> bool:
    return bool(
        _matched_skipped_bucket_keys(
            topic=topic,
            tags=tags,
            feedback_ctx=feedback_ctx,
        )
    )


async def _upsert_proposed_card(
    db: AsyncSession,
    *,
    existing_id: Any,
    unreached_kept_topics: dict[int, str],
    market_id: int,
    outcome_id: int,
    prompt: str,
    sub: str,
    topic: str,
    tags: dict[str, Any],
    active: bool,
    now: datetime,
) -> None:
    """Update a pre-proposer row in place or insert a new proposer row."""
    if existing_id is not None:
        unreached_kept_topics.pop(int(existing_id), None)
        target_row = await db.scalar(
            select(GuessRodeoCard).where(GuessRodeoCard.id == int(existing_id))
        )
        if target_row is not None:
            target_row.prompt = prompt
            target_row.sub = sub
            target_row.topic = topic
            target_row.tags = tags
            target_row.active = active
            target_row.version = int(target_row.version or 1) + 1
            target_row.updated_at = now
            return
    db.add(
        GuessRodeoCard(
            market_id=market_id,
            outcome_id=outcome_id,
            prompt=prompt,
            sub=sub,
            topic=topic,
            tags=tags,
            active=active,
            version=1,
            created_at=now,
            updated_at=now,
        )
    )

_TRAILING_PERIOD_ABBREV_RE = re.compile(r"\b(?:U\.S|U\.K|D\.C|St|Dr|Mr|Ms)\.$", re.I)
_SPACE_AND_TECH_STOCK_RE = re.compile(
    r"\b(?:moon|nasa|space|mars|orbit|rocket|starship|falcon|ai|openai|anthropic|llm|fusion|tech|robot|apple|iphone|computer|chip)\b",
    re.I,
)


class RodeoBankUnavailableError(RuntimeError):
    """Raised when no valid live Rodeo cards can be served cleanly."""


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _strip_trailing_period(text: str) -> str:
    cleaned = re.sub(r"\s+", " ", (text or "").strip())
    if cleaned.endswith(".") and not _TRAILING_PERIOD_ABBREV_RE.search(cleaned):
        return cleaned[:-1].rstrip()
    return cleaned


def _market_is_live_or_settling_soon(
    market: FuturesMarket,
    event: Optional[Event],
    *,
    now: datetime,
    buffer: timedelta,
) -> bool:
    """True when a game is already under way (from Event) or settles within ``buffer``.

    Always reads ``Event.commence_time`` / ``Event.status`` when ``market.event_id``
    is set (gotcha #14: ``FuturesMarket.commence_time`` on game props can lag hours
    past kickoff).
    """
    if getattr(market, "event_id", None) is not None:
        if event is None:
            return True
        if str(getattr(event, "status", "") or "").strip().lower() != "scheduled":
            return True
        ev_commence = _as_utc(getattr(event, "commence_time", None))
        if ev_commence is None or ev_commence <= now + buffer:
            return True

    res_dt = _as_utc(getattr(market, "resolution_date", None))
    if res_dt is not None and res_dt <= now + buffer:
        return True

    if str(getattr(market, "group_type", "") or "").strip().lower() == "game":
        # Gotcha #14: never trust FuturesMarket.commence_time when event_id is absent.
        if getattr(market, "event_id", None) is None:
            return True

    return False


def _market_row_whole_percent(
    row: Mapping[str, Any],
    *,
    withheld_ids: set[int],
    lone_id: Any,
) -> Optional[int]:
    """Whole percent for one market-route outcome row, matching ``formatProbabilityPercent`` (#14962).

    Uses ``row["rendered_percent"]`` when computed by the market route, and falls back to
    ``graded_card.rendered_percent(probability)`` when omitted on one-outcome or partial
    boards unless withheld, lone-quote-withheld, ``kalshi_no_bid``, unpriced, or ``<1%`` / ``>99%``.
    """
    oid = row.get("id")
    if oid is None or oid == lone_id or int(oid) in withheld_ids:
        return None
    if row.get("kalshi_no_bid"):
        return None

    rp = row.get("rendered_percent")
    if isinstance(rp, int) and not isinstance(rp, bool):
        return int(rp)

    raw_prob = row.get("probability")
    if raw_prob is None or isinstance(raw_prob, bool):
        return None
    try:
        prob = float(raw_prob)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(prob):
        return None

    pct = graded_rendered_percent(prob)
    if not isinstance(pct, int) or isinstance(pct, bool):
        return None
    if pct <= 0 and prob > 0.0:
        return None
    if pct >= 100 and prob < 1.0:
        return None
    return int(pct)


def _market_route_outcome_percents(
    market: FuturesMarket,
    outcomes: Sequence[FuturesOutcome],
    *,
    now: datetime,
    extra_withheld_ids: Optional[set[int]] = None,
) -> dict[int, int]:
    """Compute displayed integer percents using the market route's exact code (#14919, #14962).

    Withholds stale legs, withheld-price screen legs, lone quotes on 3+ outcome
    boards, ``kalshi_no_bid`` legs, scaled/complement ties, and ``<1%`` / ``>99%``.
    """
    if not outcomes:
        return {}

    from app.routes.futures import _format_market_detail  # noqa: PLC0415

    withheld_ids = MarketPriceScreen(
        extra_withheld_ids if extra_withheld_ids is not None else ()
    )
    trades = dated_trade_points(withheld_ids)
    for out in outcomes:
        if out.id in trades:
            continue  # The dated trade already passed the shared age check.
        updated = _as_utc(getattr(out, "last_updated", None))
        raw_prob = getattr(out, "current_probability", None)
        if updated is None or (now - updated) > MAX_OUTCOME_AGE or raw_prob is None:
            withheld_ids.add(int(out.id))

    set_committed_value(market, "outcomes", list(outcomes))
    detail = _format_market_detail(
        market,
        unsupported_price_outcome_ids=withheld_ids,
        # Using now can only withhold more (never less) and matches MAX_OUTCOME_AGE above.
        fleet_newest_observation=now,
    )
    lone_id = detail.get("lone_quote_withheld_outcome_id")
    percents: dict[int, int] = {}
    for row in detail.get("outcomes") or ():
        pct = _market_row_whole_percent(
            row, withheld_ids=withheld_ids, lone_id=lone_id
        )
        if pct is not None and is_dealable(pct):
            percents[int(row["id"])] = pct
    return percents


def _market_route_outcome_probabilities(
    market: FuturesMarket,
    outcomes: Sequence[FuturesOutcome],
    *,
    now: datetime,
    extra_withheld_ids: Optional[set[int]] = None,
) -> dict[int, float]:
    """Compute route-blended ``[0.0, 1.0]`` probabilities using ``_format_market_detail``.

    Mirrors ``_market_route_outcome_percents`` withholding so derived conditional
    cards (e.g. ``one_of_two``) use blended route probabilities rather than raw
    outcome rows.
    """
    if not outcomes:
        return {}

    from app.routes.futures import _format_market_detail  # noqa: PLC0415

    withheld_ids = MarketPriceScreen(
        extra_withheld_ids if extra_withheld_ids is not None else ()
    )
    trades = dated_trade_points(withheld_ids)
    for out in outcomes:
        if out.id in trades:
            continue
        updated = _as_utc(getattr(out, "last_updated", None))
        raw_prob = getattr(out, "current_probability", None)
        if updated is None or (now - updated) > MAX_OUTCOME_AGE or raw_prob is None:
            withheld_ids.add(int(out.id))

    set_committed_value(market, "outcomes", list(outcomes))
    detail = _format_market_detail(
        market,
        unsupported_price_outcome_ids=withheld_ids,
        fleet_newest_observation=now,
    )
    lone_id = detail.get("lone_quote_withheld_outcome_id")
    probs: dict[int, float] = {}
    for row in detail.get("outcomes") or ():
        oid = row.get("id")
        if oid is None:
            continue
        oid_int = int(oid)
        if oid_int in withheld_ids or (lone_id is not None and oid_int == int(lone_id)):
            continue
        if bool(row.get("kalshi_no_bid")):
            continue
        prob = row.get("probability")
        if isinstance(prob, bool) or prob is None:
            continue
        prob_f = float(prob)
        if math.isfinite(prob_f) and 0.0 <= prob_f <= 1.0:
            probs[oid_int] = prob_f
    return probs


def _select_market_outcome(
    market: FuturesMarket,
    outcomes: list[FuturesOutcome],
    *,
    now: datetime,
    extra_withheld_ids: Optional[set[int]] = None,
) -> Optional[tuple[FuturesOutcome, int]]:
    """Pick the dealable outcome and its market-route percent without inverting Yes/No."""
    percents = _market_route_outcome_percents(
        market, outcomes, now=now, extra_withheld_ids=extra_withheld_ids
    )
    if not percents:
        return None

    by_lower_name = {
        str(out.name or "").strip().lower(): out for out in outcomes
    }
    if "yes" in by_lower_name and "no" in by_lower_name:
        yes_out = by_lower_name["yes"]
        pct = percents.get(int(yes_out.id))
        if pct is None:
            return None
        return yes_out, pct

    for out in outcomes:
        pct = percents.get(int(out.id))
        if pct is not None:
            return out, pct
    return None


def _market_edition_year(market: FuturesMarket, *, now: datetime) -> Optional[str]:
    """Return the verified anchor year for `odds_api` rows when fresh (#14992)."""
    if (getattr(market, "source", "") or "").lower() != "odds_api":
        return None
    try:
        from app.utils.futures_verified_title import read_odds_api_edition  # noqa: PLC0415

        edition_read = read_odds_api_edition(
            getattr(market, "market_metadata", None),
            getattr(market, "external_id", None),
            now,
        )
        if isinstance(edition_read, tuple):
            return edition_read[0]
    except Exception:
        return None
    return None


def _is_cumulative_date_ladder(
    market: FuturesMarket, outcomes: Sequence[FuturesOutcome]
) -> bool:
    return bool(
        cumulative_outcome_ladder(
            [{"name": str(o.name or "")} for o in outcomes],
            dates=True,
            question=str(market.name or ""),
        )
    )


def _describe_market_kind(
    *,
    market: FuturesMarket,
    outcome_name: str,
    event: Optional[Event],
    is_cum_ladder: bool,
) -> str:
    mname = str(market.name or "")
    combined = f"{mname} {outcome_name}".lower()
    if re.search(r"\bnominees?\b|\bnominated\b", mname, re.I) and not re.search(
        r"\bwins?\b|\bwinner\b", mname, re.I
    ):
        return "nomination market (state only being nominated, NEVER winning)"
    if is_cum_ladder:
        return "cumulative date rung (outcome is a 'by <date>' deadline, NEVER 'on <date>')"
    if re.search(r"\b(?:at\s+least|before|by)\b|\b\d+\+\b", combined, re.I):
        return "threshold or deadline rung (preserve exact 'at least', 'before', or 'by' word)"
    if event is not None or str(getattr(market, "group_type", "") or "").lower() == "game":
        return "single game on a date (do not add playoff/final/championship unless named)"
    return "season, award, or dated futures market"


def _card_tags_from_profile(profile: dict[str, Any]) -> dict[str, Any]:
    tags: dict[str, Any] = {}
    for key in ("subtopic", "archetype", "audience_scope"):
        val = profile.get(key)
        if isinstance(val, str) and val.strip():
            tags[key] = val.strip()[:60]
    entities = profile.get("entities")
    if isinstance(entities, list) and entities:
        clean_entities = [str(e).strip()[:60] for e in entities if str(e).strip()][:5]
        if clean_entities:
            tags["entities"] = clean_entities
    return tags


def _load_daily_stock_chance_cards(
    schedule_path: Path = SCHEDULE_PATH,
    *,
    today_pt: Optional[date] = None,
) -> list[dict[str, Any]]:
    """Load unique Daily ``kind == 'chance'`` stock templates from ``daily_schedule.json`` (#15001).

    Only schedule days strictly before ``today_pt`` contribute to the Rodeo stock so
    cards from today or upcoming scheduled days are never surfaced before they finish.
    """
    if not schedule_path.exists():
        return []
    try:
        payload = json.loads(schedule_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        logger.warning("Could not load daily_schedule.json (%s): %s", schedule_path, exc)
        return []

    days = payload.get("days") if isinstance(payload, Mapping) else None
    if not isinstance(days, Mapping):
        return []

    cutoff_day = today_pt if today_pt is not None else datetime.now(PT_TZ).date()
    seen_keys: set[tuple[int, str]] = set()
    entries: list[dict[str, Any]] = []
    for day_key, day_obj in sorted(days.items()):
        try:
            day_date = date.fromisoformat(str(day_key).strip())
        except ValueError:
            continue
        if day_date >= cutoff_day:
            continue
        if not isinstance(day_obj, Mapping):
            continue
        for bucket in ("step_cards", "spares"):
            by_step = day_obj.get(bucket)
            if not isinstance(by_step, Mapping):
                continue
            for step in ("easy", "medium", "hard"):
                cards = by_step.get(step)
                if not isinstance(cards, Sequence) or isinstance(cards, (str, bytes)):
                    continue
                for card in cards:
                    if not isinstance(card, Mapping) or card.get("kind") != "chance":
                        continue
                    src = card.get("source")
                    if not isinstance(src, Mapping):
                        continue
                    mid = src.get("market_id")
                    oname = str(src.get("outcome_name") or "").strip()
                    if isinstance(mid, bool) or not isinstance(mid, int) or not oname:
                        continue
                    key = (int(mid), oname.lower())
                    if key in seen_keys:
                        continue
                    seen_keys.add(key)
                    entries.append(
                        {
                            "market_id": int(mid),
                            "outcome_name": oname,
                            "prompt": _strip_trailing_period(str(card.get("prompt") or "")),
                            "sub": re.sub(r"\s+", " ", str(card.get("context") or "").strip()),
                            "daily_topic": str(card.get("topic") or "").strip(),
                        }
                    )
    return entries


def _stock_rodeo_topic(daily_topic: str, prompt: str, market_name: str) -> str:
    """Map Daily stock topic + copy into one of the four ``RODEO_TOPICS`` buckets."""
    if daily_topic == "Sports":
        return "Sports"
    if daily_topic == "Stars":
        return "Screen and music"
    if _SPACE_AND_TECH_STOCK_RE.search(f"{prompt} {market_name}"):
        return "Space and tech"
    return "World and money"


def _match_outcome_by_name(
    outcomes: Sequence[FuturesOutcome],
    outcome_name: str,
) -> Optional[FuturesOutcome]:
    target = outcome_name.strip()
    if not target:
        return None
    for out in outcomes:
        if str(getattr(out, "name", "") or "").strip() == target:
            return out
    target_lower = target.lower()
    for out in outcomes:
        if str(getattr(out, "name", "") or "").strip().lower() == target_lower:
            return out
    return None


def _collect_market_ids_recursive(node: Any, out: set[int]) -> None:
    """Recursively collect integer `market_id` values from schedule/card structures (Call 378 #11)."""
    if isinstance(node, Mapping):
        raw_mid = node.get("market_id")
        if isinstance(raw_mid, int) and not isinstance(raw_mid, bool):
            out.add(int(raw_mid))
        for val in node.values():
            _collect_market_ids_recursive(val, out)
    elif isinstance(node, Sequence) and not isinstance(node, (str, bytes)):
        for item in node:
            _collect_market_ids_recursive(item, out)


async def _blocked_daily_market_ids_today_and_ahead(
    db: AsyncSession,
    *,
    today_pt: date,
    daily_edition: Optional[GuessDailyEdition],
) -> set[int]:
    """Every market behind today's Daily (written or stock) and any scheduled day ahead (Call 378 #11)."""
    from app.utils.guess_daily import load_daily_schedule, synthesize_daily_schedule_day

    blocked = _daily_edition_source_market_ids(daily_edition)

    ahead_editions = (
        await db.execute(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt >= today_pt)
        )
    ).scalars().all()
    for ed in ahead_editions:
        blocked |= _daily_edition_source_market_ids(ed)
        pack = getattr(ed, "pack_json", None)
        if isinstance(pack, Mapping):
            _collect_market_ids_recursive(pack.get("draft_day_entry"), blocked)

    sched = load_daily_schedule()
    days_map = sched.get("days") if isinstance(sched, Mapping) else None
    today_has_written = False
    if isinstance(days_map, Mapping):
        for day_str, entry in days_map.items():
            try:
                day_val = date.fromisoformat(str(day_str))
            except ValueError:
                continue
            if day_val < today_pt:
                continue
            if day_val == today_pt:
                today_has_written = True
            _collect_market_ids_recursive(entry, blocked)

    if not today_has_written and (daily_edition is None or _is_draft_edition(daily_edition)):
        stock_entry = synthesize_daily_schedule_day(today_pt, sched)
        _collect_market_ids_recursive(stock_entry, blocked)

    return blocked


def _daily_edition_source_market_ids(
    edition: Optional[GuessDailyEdition],
) -> set[int]:
    """Extract `market_id`s frozen in a non-draft Daily edition (#15001)."""
    if edition is None or _is_draft_edition(edition):
        return set()
    snapshot = getattr(edition, "source_snapshot", None)
    if not isinstance(snapshot, Sequence) or isinstance(snapshot, (str, bytes)):
        return set()
    market_ids: set[int] = set()
    for item in snapshot:
        if not isinstance(item, Mapping) or item.get("_writer_meta"):
            continue
        mid = item.get("market_id")
        if isinstance(mid, bool) or not isinstance(mid, int):
            continue
        market_ids.add(int(mid))
    return market_ids


def _daily_edition_source_pairs(
    edition: Optional[GuessDailyEdition],
) -> set[tuple[int, int]]:
    """Extract `(market_id, outcome_id)` pairs frozen in a non-draft Daily edition."""
    if edition is None or _is_draft_edition(edition):
        return set()
    snapshot = getattr(edition, "source_snapshot", None)
    if not isinstance(snapshot, Sequence) or isinstance(snapshot, (str, bytes)):
        return set()
    pairs: set[tuple[int, int]] = set()
    for item in snapshot:
        if not isinstance(item, Mapping) or item.get("_writer_meta"):
            continue
        mid = item.get("market_id")
        oid = item.get("outcome_id")
        if (
            isinstance(mid, bool)
            or isinstance(oid, bool)
            or not isinstance(mid, int)
            or not isinstance(oid, int)
        ):
            continue
        pairs.add((int(mid), int(oid)))
    return pairs


def _market_description_text(market: FuturesMarket, *, max_chars: int = 600) -> str:
    parts: list[str] = []
    raw_desc = getattr(market, "description", None)
    if isinstance(raw_desc, str) and raw_desc.strip():
        parts.append(re.sub(r"\s+", " ", raw_desc.strip()))
    meta = getattr(market, "market_metadata", None)
    if isinstance(meta, Mapping):
        for key in ("rules_primary", "rules_secondary", "rules", "subtitle", "yes_sub_title"):
            val = meta.get(key)
            if isinstance(val, str) and val.strip():
                clean_val = re.sub(r"\s+", " ", val.strip())
                if clean_val not in " ".join(parts):
                    parts.append(clean_val)
    combined = " ".join(parts).strip()
    if len(combined) > max_chars:
        return combined[: max_chars - 3].rstrip() + "..."
    return combined


def _handed_inputs_for_market(
    *,
    market: FuturesMarket,
    outcome_name: str,
    event: Optional[Event] = None,
    outcomes_count: Optional[int] = None,
) -> dict[str, Any]:
    from app.utils.guess_review_score_cards import extract_review_score_fact_lines

    res_dt = _as_utc(getattr(market, "resolution_date", None))
    ev_dt = _as_utc(getattr(event, "commence_time", None)) if event is not None else None
    fact_lines = extract_review_score_fact_lines(
        {"market_metadata": getattr(market, "market_metadata", None)}
    )
    handed: dict[str, Any] = {
        "market_name": str(getattr(market, "name", "") or ""),
        "outcome_name": str(outcome_name or ""),
        "description": _market_description_text(market),
        "resolution_date": res_dt,
        "commence_time": ev_dt,
        "field_size": outcomes_count if isinstance(outcomes_count, int) and outcomes_count >= 3 else None,
    }
    if fact_lines:
        handed["facts"] = " ".join(fact_lines)
    return handed


def _parse_writer_proposal(text: str) -> tuple[str, str, list[Any], bool, str]:
    cleaned = (text or "").strip()
    cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.I)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        data = json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, flags=re.S)
        if not match:
            raise
        data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("Rodeo card writer must return a JSON object")
    raw_skip = data.get("skip")
    is_skip = raw_skip is True or (isinstance(raw_skip, str) and raw_skip.strip().lower() == "true")
    skip_reason = re.sub(r"\s+", " ", str(data.get("skip_reason") or "").strip())
    if is_skip:
        return "", "", [], True, skip_reason or "writer_skipped_subject"
    prompt = _strip_trailing_period(str(data.get("prompt") or ""))
    sub = re.sub(r"\s+", " ", str(data.get("sub") or "").strip())
    raw_sources = data.get("sub_sources")
    sub_sources = list(raw_sources) if isinstance(raw_sources, list) else []
    return prompt, sub, sub_sources, False, ""


def _parse_writer_json(text: str) -> tuple[str, str]:
    prompt, sub, _, _, _ = _parse_writer_proposal(text)
    return prompt, sub


def _build_writer_prompt(
    *,
    market: FuturesMarket,
    outcome_name: str,
    topic: str,
    tags: dict[str, Any],
    now: datetime,
    event: Optional[Event] = None,
    is_cum_ladder: bool = False,
    outcomes_count: Optional[int] = None,
    feedback_summary: str = "",
) -> str:
    context = tags.get("subtopic") or topic
    market_kind = _describe_market_kind(
        market=market,
        outcome_name=outcome_name,
        event=event,
        is_cum_ladder=is_cum_ladder,
    )
    res_dt = _as_utc(getattr(market, "resolution_date", None))
    ev_dt = _as_utc(getattr(event, "commence_time", None)) if event is not None else None
    today_line = now.strftime("%B %-d, %Y")
    res_line = res_dt.strftime("%B %-d, %Y") if res_dt is not None else "not specified"
    game_start_line = (
        ev_dt.strftime("%B %-d, %Y %H:%M UTC") if ev_dt is not None else "none"
    )
    desc_text = _market_description_text(market) or "none"
    from app.utils.guess_review_score_cards import extract_review_score_fact_lines

    fact_lines = extract_review_score_fact_lines(
        {"market_metadata": getattr(market, "market_metadata", None)}
    )
    facts_line = " ".join(fact_lines) if fact_lines else "none"
    field_line = (
        f"{int(outcomes_count)} outcomes"
        if isinstance(outcomes_count, int) and outcomes_count >= 3
        else "two-way Yes/No"
    )
    return (
        "Propose one /guess Rodeo slider card for this market inside a single JSON response.\n"
        "Step 1 — SUBJECT CHECK FIRST:\n"
        "- Return `{\"skip\": true, \"skip_reason\": \"<brief reason>\"}` and write NOTHING else if:\n"
        "  (a) a casual fan would NOT recognize the person/subject by name, OR\n"
        "  (b) the subject is who wins an election/nomination, a war or attack, a ceasefire, a death, or a disaster.\n"
        "Step 2 — IF PLAYABLE, return compact JSON with keys `prompt`, `sub`, and `sub_sources`:\n"
        f"- `prompt` MUST be one plain sentence without a trailing period, <= {RODEO_STATEMENT_MAX_CHARS} chars, "
        "present or near-future tense, using the common name people know "
        "(e.g. 'The Kansas City Chiefs win Super Bowl LXI', 'Apple releases a foldable phone'). "
        "EXCEPTION: for a sequel review-score market whose `Facts:` supply the prior film's verified score `N` and scale, "
        "you may use the two-sentence form `'<Prior Film Title> scored N. What are the chances <Sequel Title> scores higher?'` "
        "(preferring the exact named film from `Facts:`, or `'The first film scored N. What are the chances the sequel scores higher?'` only when the verified score is for film 1) "
        "with `N` and the scale in `sub` grounded to `facts`.\n"
        f"- `sub` MUST be 1 or 2 short factual sentences (<= {RODEO_SUB_MAX_CHARS} chars total) giving who is involved, "
        "when it settles, or how the rule works. NEVER write a noun label like '... outcome', '... prediction', "
        "'... competition', '... results', or '... conflict'.\n"
        "- EVERY fact, number, year, and date in `sub` MUST come ONLY from the handed inputs below (`market`, "
        "`outcome`, `description`, `facts`, `resolution_date`, `game_start`, `field_size`), NEVER from memory.\n"
        "- `sub_sources` MUST name which handed input key (`market_name`, `outcome_name`, `description`, `facts`, "
        "`resolution_date`, `commence_time`, `field_size`) each sentence of `sub` rests on, e.g. "
        "`[{\"sentence\": 1, \"input\": \"description\"}]`.\n"
        "- Keep any date in the market or outcome name, and keep rung words ('at least', 'before', 'by').\n"
        "- Call 397 context rule: if the card is about a measured number and cannot be understood without it, `sub` MUST give a prior or current reading, its unit, and its date strictly from the handed inputs; if the card is about a band/range, `sub` MUST explain why its endpoints matter; if that required fact is absent from the handed inputs, return `{\"skip\": true}` instead of inventing a reading.\n"
        "- Keep every word that narrows the claim ('first', 'again', 'another', 'only', a named version or model, or a threshold).\n"
        "- No relative time words ('this season', 'next game', 'tonight', 'this week').\n"
        "- Never write 'wins' on a nomination market.\n"
        "- No question marks (except the verified sequel review-score form), no percentages or non-version decimals "
        "(keep a named model/software version like 'Opus 5.6' when in the market), no em/en dashes, no leading "
        "'Not:', no 'Name: label' colons, and no prediction-market/betting venue or jargon words.\n"
        + (
            "Recent player and owner feedback by topic and card kind (steer away from boring/unknown/confusing/too_hard; favor liked patterns):\n"
            f"{feedback_summary}\n"
            if feedback_summary.strip()
            else ""
        )
        + f"Today's date: {today_line}\n"
        f"Market kind: {market_kind}\n"
        f"Resolution date: {res_line}\n"
        f"Game start: {game_start_line}\n"
        f"Field size: {field_line}\n"
        f"Topic: {topic} ({context})\n"
        f"Market: {market.name}\n"
        f"Outcome: {outcome_name}\n"
        f"Description: {desc_text}\n"
        f"Facts: {facts_line}\n"
    )


def _is_parked_rodeo_card_row(row: GuessRodeoCard) -> bool:
    """Return True when a row is intentionally skipped or rejected with non-empty wording.

    Rows stored with ``<empty>`` / placeholder prompts from failed writes are NOT
    parked so later runs can retry writing them (Call 372).
    """
    row_tags = row.tags or {}
    if row_tags.get("skip_reason"):
        return True
    if row_tags.get("rejected_faults"):
        return not is_placeholder_card_text(getattr(row, "prompt", None))
    return False


def _is_owner_good_machine_row(row: GuessRodeoCard) -> bool:
    """Return True when ``row`` is an owner-rated ``'good'`` or ``'great'`` machine card."""
    if getattr(row, "market_id", None) is None or getattr(row, "outcome_id", None) is None:
        return False
    row_tags = row.tags or {}
    if row_tags.get("rejected_faults") or row_tags.get("skip_reason"):
        return False
    if _is_daily_stock_row(row):
        return False
    return is_owner_positive_verdict(owner_card_rating_for_statement(row.prompt))


def _is_not_promoted_market(market: FuturesMarket) -> bool:
    """True for a market about an AHL, Liiga or Mestis game (ruling 645, #14727).

    A market linked to its game carries the game's league. One not linked yet
    can still name its league in the venue's own id (``KXAHLGAME-...``).
    """
    if is_not_promoted_league(getattr(market.sport, "key", None)):
        return True
    return is_not_promoted_league(
        market_league_sport_key(
            market.source,
            market.external_id,
            market_event_slug(market.market_metadata),
        )
    )


def _rodeo_market_taste_rank_score(market: FuturesMarket) -> float:
    """Rank open Rodeo/Showdown candidate markets using taste + discover_llm profile."""
    from app.utils.live_taste_model import score_standalone_taste

    base = score_standalone_taste(
        str(market.name or ""),
        str(market.llm_sport_category or market.category or ""),
        volume_24h=float(market.volume_24h or 0.0),
    )
    raw_meta = market.market_metadata if isinstance(market.market_metadata, dict) else None
    profile = get_discover_llm_view(raw_meta) if raw_meta is not None else None
    if isinstance(profile, Mapping):
        base += 0.06 * (int(profile.get("salience_score") or 3) - 3)
        scope = str(profile.get("audience_scope") or "").lower()
        if scope == "broad":
            base += 0.05
        elif scope in ("niche", "local"):
            base -= 0.06
        if profile.get("junk_flags"):
            base -= 0.12
    return round(base, 4)


async def scan_rodeo_open_markets(
    db: AsyncSession,
    *,
    market_scan_limit: int = RODEO_MARKET_SCAN_LIMIT,
) -> list[FuturesMarket]:
    """Scan open non-crypto markets in Rodeo's exact volume/tier order, plus Great-flagged fun markets."""
    from app.utils.fun_flag import load_fun_flagged_market_ids

    markets = list(
        (
            await db.scalars(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.sport))
                .where(
                    FuturesMarket.status.in_(("open",)),
                    or_(
                        FuturesMarket.llm_sport_category.is_(None),
                        FuturesMarket.llm_sport_category != "crypto",
                    ),
                )
                .order_by(
                    FuturesMarket.volume_24h.desc().nullslast(),
                    FuturesMarket.market_tier.asc().nullslast(),
                    FuturesMarket.id.asc(),
                )
                .limit(market_scan_limit)
            )
        ).all()
    )
    fun_ids = await load_fun_flagged_market_ids(db)
    if fun_ids:
        seen_ids = {int(m.id) for m in markets}
        missing_fun_ids = fun_ids - seen_ids
        if missing_fun_ids:
            extra = (
                await db.scalars(
                    select(FuturesMarket)
                    .options(selectinload(FuturesMarket.sport))
                    .where(
                        FuturesMarket.id.in_(missing_fun_ids),
                        FuturesMarket.status.in_(("open",)),
                        or_(
                            FuturesMarket.llm_sport_category.is_(None),
                            FuturesMarket.llm_sport_category != "crypto",
                        ),
                    )
                    .order_by(FuturesMarket.id.asc())
                )
            ).all()
            markets.extend(extra)
    if is_live_taste_scoring_enabled():
        fun_set = fun_ids or set()
        markets.sort(
            key=lambda m: (
                0 if int(m.id) in fun_set else 1,
                -_rodeo_market_taste_rank_score(m),
            )
        )
    elif fun_ids:
        markets.sort(key=lambda m: (0 if int(m.id) in fun_ids else 1))
    return [m for m in markets if not _is_not_promoted_market(m)]


async def refresh_guess_rodeo_cards_bank(
    db: AsyncSession,
    *,
    now_utc: Optional[datetime] = None,
    client: Any = None,
    max_per_topic: int = RODEO_MAX_PER_TOPIC,
    min_per_topic: int = RODEO_MIN_PER_TOPIC,
    min_live_cards: int = RODEO_MIN_LIVE_CARDS,
    max_new_cards: int = RODEO_MAX_NEW_CARDS_PER_RUN,
    market_scan_limit: int = RODEO_MARKET_SCAN_LIMIT,
    wall_budget_s: float = RODEO_REFRESH_WALL_BUDGET_S,
    soft_limit_s: float = RODEO_REFRESH_SOFT_LIMIT_S,
    call_timeout_s: float = RODEO_WRITER_CALL_TIMEOUT_S,
    save_reserve_s: float = RODEO_REFRESH_SAVE_RESERVE_S,
    monotonic: Callable[[], float] = time.monotonic,
    stock_cards: Optional[Sequence[Mapping[str, Any]]] = None,
    schedule_path: Optional[Path] = None,
    owner_ratings_path: Optional[Path] = None,
    entity_metadata_by_outcome_id: Optional[Mapping[int, Mapping[str, Any]]] = None,
    group_fact_targets: Sequence[tuple[str, str, str]] = (),
    max_derived_per_run: int = 0,
) -> dict[str, Any]:
    """Maintain ``guess_rodeo_cards`` and write up to ``max_new_cards`` via small LLM calls."""
    started_mono = monotonic()
    now = _as_utc(now_utc) or datetime.now(timezone.utc)

    markets = await scan_rodeo_open_markets(db, market_scan_limit=market_scan_limit)

    existing_rows = (
        await db.scalars(select(GuessRodeoCard).order_by(GuessRodeoCard.id.asc()))
    ).all()
    existing_by_pair: dict[tuple[int, int], GuessRodeoCard] = {
        (int(row.market_id), int(row.outcome_id)): row
        for row in existing_rows
        if row.market_id is not None and row.outcome_id is not None
    }
    existing_derived_by_key: dict[str, GuessRodeoCard] = {}
    for row in existing_rows:
        r_kind = str(getattr(row, "card_kind", None) or "single_outcome").strip().lower()
        if r_kind in _DERIVED_SINGLE_MARKET_KINDS and row.market_id is not None:
            r_key = str(getattr(row, "card_key", None) or "").strip() or _derived_rodeo_card_key(
                int(row.market_id), r_kind, dict(getattr(row, "formula", None) or {})
            )
            existing_derived_by_key[r_key] = row
    owner_good_rows = [row for row in existing_rows if _is_owner_good_machine_row(row)]

    resolved_stock_cards = (
        list(stock_cards)
        if stock_cards is not None
        else _load_daily_stock_chance_cards(
            schedule_path=schedule_path or SCHEDULE_PATH,
            today_pt=now.astimezone(PT_TZ).date(),
        )
    )
    scanned_market_ids = {int(m.id) for m in markets}
    stock_market_ids = sorted(
        {
            int(c["market_id"])
            for c in resolved_stock_cards
            if isinstance(c.get("market_id"), int)
            and not isinstance(c.get("market_id"), bool)
        }
    )
    owner_good_market_ids = sorted(
        {int(row.market_id) for row in owner_good_rows if row.market_id is not None}
    )
    missing_extra_ids = sorted(
        {
            mid
            for mid in (*stock_market_ids, *owner_good_market_ids)
            if mid not in scanned_market_ids
        }
    )
    extra_markets: Sequence[FuturesMarket] = ()
    if missing_extra_ids:
        extra_markets = (
            await db.scalars(
                select(FuturesMarket)
                .options(selectinload(FuturesMarket.sport))
                .where(
                    FuturesMarket.id.in_(missing_extra_ids),
                    FuturesMarket.status.in_(("open",)),
                )
            )
        ).all()

    all_markets = list(markets) + list(extra_markets)
    markets_by_id = {int(m.id): m for m in all_markets}

    all_market_ids = [int(m.id) for m in all_markets]
    outcomes_by_market: dict[int, list[FuturesOutcome]] = {}
    if all_market_ids:
        all_outcomes = (
            await db.scalars(
                select(FuturesOutcome)
                .where(FuturesOutcome.market_id.in_(all_market_ids))
                .order_by(
                    FuturesOutcome.market_id.asc(),
                    FuturesOutcome.current_probability.desc().nullslast(),
                    FuturesOutcome.id.asc(),
                )
            )
        ).all()
        for out in all_outcomes:
            outcomes_by_market.setdefault(int(out.market_id), []).append(out)

    markets_with_outcomes: list[FuturesMarket] = []
    for market in all_markets:
        m_outcomes = outcomes_by_market.get(int(market.id))
        if m_outcomes:
            set_committed_value(market, "outcomes", m_outcomes)
            markets_with_outcomes.append(market)

    withheld_by_market = (
        await withheld_price_outcome_ids_for_markets(db, markets_with_outcomes)
        if markets_with_outcomes
        else {}
    )

    event_ids = sorted(
        {
            int(m.event_id)
            for m in all_markets
            if getattr(m, "event_id", None) is not None
        }
    )
    events_by_id: dict[int, Event] = {}
    if event_ids:
        ev_rows = (
            await db.scalars(select(Event).where(Event.id.in_(event_ids)))
        ).all()
        events_by_id = {int(ev.id): ev for ev in ev_rows}

    by_topic: dict[str, int] = {topic: 0 for topic in RODEO_TOPICS}
    keep_pairs: set[tuple[int, int]] = set()
    seen_groups: set[str] = set()
    seen_canonical_keys: set[str] = set()
    upserted = 0
    reactivated = 0
    owner_good_kept = 0
    owner_good_reactivated = 0
    owner_good_kept_market_ids: set[int] = set()
    drop_reason_by_market_id: dict[int, str] = {}
    drop_reason_by_pair: dict[tuple[int, int], str] = {}
    scan_drops_by_reason: Counter[str] = Counter()
    stock_cards_synced = 0
    new_by_topic: dict[str, list[dict[str, Any]]] = {t: [] for t in RODEO_TOPICS}
    feedback_fallback_by_topic: dict[str, list[dict[str, Any]]] = {t: [] for t in RODEO_TOPICS}
    unreached_kept_topics: dict[int, str] = {}

    def _kept_existing_count(target_topic: str) -> int:
        return by_topic[target_topic] + sum(
            1 for kt in unreached_kept_topics.values() if kt == target_topic
        )

    def _new_slot_candidates_count(target_topic: str) -> int:
        return sum(
            1
            for cand in new_by_topic[target_topic]
            if cand.get("existing_id") not in unreached_kept_topics
        )

    for stock_cand in resolved_stock_cards:
        raw_mid = stock_cand.get("market_id")
        if isinstance(raw_mid, bool) or not isinstance(raw_mid, int):
            continue
        market = markets_by_id.get(int(raw_mid))
        if market is None or str(getattr(market, "status", "") or "") != "open":
            continue
        outcomes = outcomes_by_market.get(int(market.id), [])
        if not outcomes:
            continue
        selected = _match_outcome_by_name(
            outcomes, str(stock_cand.get("outcome_name") or "")
        )
        if selected is None:
            continue

        event = (
            events_by_id.get(int(market.event_id))
            if getattr(market, "event_id", None) is not None
            else None
        )
        set_committed_value(market, "event", event)
        if _market_is_live_or_settling_soon(
            market, event, now=now, buffer=RODEO_NEXT_RUN_WINDOW
        ):
            continue
        if int(market.id) not in withheld_by_market:
            continue

        percents = _market_route_outcome_percents(
            market,
            outcomes,
            now=now,
            extra_withheld_ids=withheld_by_market[int(market.id)],
        )
        if percents.get(int(selected.id)) is None:
            continue

        stock_prompt = _strip_trailing_period(str(stock_cand.get("prompt") or ""))
        stock_sub = re.sub(r"\s+", " ", str(stock_cand.get("sub") or "").strip())
        is_cum_ladder = _is_cumulative_date_ladder(market, outcomes)
        ev_commence = getattr(event, "commence_time", None) if event is not None else None
        ed_year = _market_edition_year(market, now=now)
        if statement_faults(
            stock_prompt,
            stock_sub,
            market_name=str(market.name or ""),
            outcome_name=str(selected.name or ""),
        ) or statement_market_faults(
            stock_prompt,
            market_name=str(market.name or ""),
            outcome_name=str(selected.name or ""),
            resolution_date=getattr(market, "resolution_date", None),
            event_commence_time=ev_commence,
            edition_year=ed_year,
            is_cumulative_date_ladder=is_cum_ladder,
        ):
            continue

        pair = (int(market.id), int(selected.id))
        group_key = (market.group_id or "").strip()
        if pair in keep_pairs or (group_key and group_key in seen_groups):
            continue

        outcome_names = [out.name for out in outcomes]
        profile = get_discover_llm_view(
            market.market_metadata, outcome_names=outcome_names
        )
        daily_topic = str(stock_cand.get("daily_topic") or "").strip()
        topic = rodeo_topic(profile) or _stock_rodeo_topic(
            daily_topic, stock_prompt, str(market.name or "")
        )
        if by_topic[topic] >= max_per_topic:
            continue

        tags = _card_tags_from_profile(profile) if isinstance(profile, Mapping) else {}
        tags["source"] = DAILY_STOCK_TAG_SOURCE
        if daily_topic:
            tags["daily_topic"] = daily_topic[:40]

        if group_key:
            seen_groups.add(group_key)
        keep_pairs.add(pair)
        by_topic[topic] += 1
        stock_cards_synced += 1

        existing = existing_by_pair.get(pair)
        if existing is not None:
            copy_changed = (
                existing.prompt != stock_prompt or existing.sub != stock_sub
            )
            if (
                not existing.active
                or copy_changed
                or existing.topic != topic
                or existing.tags != tags
            ):
                existing.prompt = stock_prompt
                existing.sub = stock_sub
                existing.topic = topic
                existing.tags = tags
                if copy_changed:
                    existing.version = int(existing.version or 1) + 1
                if not existing.active:
                    reactivated += 1
                existing.active = True
                existing.updated_at = now
                upserted += 1
        else:
            card = GuessRodeoCard(
                market_id=pair[0],
                outcome_id=pair[1],
                prompt=stock_prompt,
                sub=stock_sub,
                topic=topic,
                tags=tags,
                active=True,
                version=1,
                created_at=now,
                updated_at=now,
            )
            db.add(card)
            existing_by_pair[pair] = card
            upserted += 1

    # Call 232: Settle owner-rated "good" machine rows BEFORE the market loop so no
    # sibling market, scan edge, quote/percent exit, or topic cap can switch one off;
    # only a market no longer in status "open" does.
    grade_block_entries = await _load_grade_block_entries(db, existing_rows)
    for pair in list(keep_pairs):
        row = existing_by_pair.get(pair)
        if row is not None and getattr(row, "id", None) is not None:
            rid = int(row.id)
            entry = grade_block_entries.get(rid)
            if entry is not None and (entry[0] == "drop" or not row.active):
                keep_pairs.discard(pair)
                row_topic = row.topic if row.topic in by_topic else RODEO_TOPICS[0]
                if by_topic[row_topic] > 0:
                    by_topic[row_topic] -= 1
    thumbs_down_retired_ids = await _load_thumbs_down_retired_card_ids(db)
    player_rating_rows = await _load_rodeo_player_rating_rows(db)
    owner_rating_rows = load_owner_card_ratings_rows(
        owner_ratings_path or OWNER_CARD_RATINGS_PATH
    )
    feedback_ctx = build_rodeo_feedback_context(
        existing_rows,
        player_rating_rows,
        owner_rating_rows,
    )
    feedback_passed_over_count = 0
    feedback_passed_over_by_topic: dict[str, int] = {t: 0 for t in RODEO_TOPICS}
    feedback_taken_back_by_topic: dict[str, int] = {t: 0 for t in RODEO_TOPICS}
    feedback_skipped_candidate_counts: dict[tuple[str, str, str], int] = {}
    feedback_fallback_seq = 0

    def _record_passed_over_candidate(cand: dict[str, Any]) -> None:
        nonlocal feedback_passed_over_count, feedback_fallback_seq
        c_topic = cand["topic"]
        c_tags = cand["tags"]
        feedback_passed_over_count += 1
        feedback_passed_over_by_topic[c_topic] += 1
        for bucket_key in _matched_skipped_bucket_keys(
            topic=c_topic, tags=c_tags, feedback_ctx=feedback_ctx
        ):
            feedback_skipped_candidate_counts[bucket_key] = (
                feedback_skipped_candidate_counts.get(bucket_key, 0) + 1
            )
        cand["_down_share_key"] = _candidate_feedback_preference_key(
            topic=c_topic, tags=c_tags, feedback_ctx=feedback_ctx
        )
        cand["_fb_seq"] = feedback_fallback_seq
        feedback_fallback_seq += 1
        feedback_fallback_by_topic[c_topic].append(cand)
    for row in owner_good_rows:
        market = markets_by_id.get(int(row.market_id))
        if market is None:
            continue
        pair = (int(row.market_id), int(row.outcome_id))
        if pair in keep_pairs:
            continue
        owner_entry = grade_block_entries.get(int(row.id))
        if owner_entry is not None and (owner_entry[0] == "drop" or not row.active):
            continue
        if not _is_daily_stock_row(row) and int(row.id) in thumbs_down_retired_ids:
            drop_reason_by_pair[pair] = "thumbs_down_outnumber_up"
            continue
        event = (
            events_by_id.get(int(market.event_id))
            if getattr(market, "event_id", None) is not None
            else None
        )
        set_committed_value(market, "event", event)
        if _market_is_live_or_settling_soon(
            market, event, now=now, buffer=RODEO_NEXT_RUN_WINDOW
        ):
            drop_reason_by_pair[pair] = "live_or_settling_soon"
            owner_good_kept_market_ids.add(int(row.market_id))
            continue
        group_key = (market.group_id or "").strip()
        canonical_key = (getattr(market, "canonical_market_key", None) or "").strip()
        if group_key:
            seen_groups.add(group_key)
        if canonical_key:
            seen_canonical_keys.add(canonical_key)
        keep_pairs.add(pair)
        owner_good_kept_market_ids.add(int(row.market_id))
        row_topic = row.topic if row.topic in by_topic else RODEO_TOPICS[0]
        by_topic[row_topic] += 1
        owner_good_kept += 1
        if not row.active:
            row.active = True
            row.updated_at = now
            reactivated += 1
            owner_good_reactivated += 1
            upserted += 1

    # Part 6: process markets that already hold an eligible card before uncarded
    # markets so an existing card holds its group/canonical key ahead of siblings.
    existing_card_market_ids = {
        int(row.market_id)
        for row in existing_rows
        if row.market_id is not None
        and row.outcome_id is not None
        and not (
            (row.tags or {}).get("rejected_faults")
            or (row.tags or {}).get("skip_reason")
            or is_placeholder_card_text(getattr(row, "prompt", None))
        )
    }
    existing_markets = [
        m for m in markets if int(m.id) in existing_card_market_ids
    ]
    uncarded_entries = [
        (idx, m)
        for idx, m in enumerate(markets)
        if int(m.id) not in existing_card_market_ids
    ]
    has_great = any(
        int(st.get("great") or 0) > 0
        for st in (feedback_ctx.get("bucket_stats") or {}).values()
    )
    great_run_cap = (
        0
        if max_new_cards <= 0
        else ((max_new_cards // 2) if max_new_cards >= 2 else 1)
    )
    uncarded_great_queue: list[tuple[tuple[float, float, int], int, FuturesMarket]] = []
    if has_great and great_run_cap > 0:
        def _uncarded_pref_key(m: FuturesMarket) -> tuple[float, float, int]:
            m_outcomes = outcomes_by_market.get(int(m.id), ())
            prof = get_discover_llm_view(
                m.market_metadata, outcome_names=[o.name for o in m_outcomes]
            )
            m_topic = rodeo_topic(prof)
            if not m_topic or not prof:
                return (0.0, 0.0, 0)
            return _candidate_feedback_preference_key(
                topic=m_topic,
                tags=_card_tags_from_profile(prof),
                feedback_ctx=feedback_ctx,
            )

        uncarded_great_queue = sorted(
            (
                (pref, idx, m)
                for idx, m in uncarded_entries
                if (pref := _uncarded_pref_key(m)) < (0.0, 0.0, 0)
            ),
            key=lambda item: (item[0], item[1]),
        )

    picker_state = {"great_promoted_new": 0}
    great_mids = {int(m.id) for _, _, m in uncarded_great_queue}
    non_great_entries = [
        (idx, m) for idx, m in uncarded_entries if int(m.id) not in great_mids
    ]
    earliest_non_great_idx = non_great_entries[0][0] if non_great_entries else None

    def _iter_ordered_markets():
        for m in existing_markets:
            yield m, False
        if not uncarded_great_queue:
            for _, m in uncarded_entries:
                yield m, False
            return
        yielded_mids: set[int] = set()
        for _pref, g_idx, g_m in uncarded_great_queue:
            if picker_state["great_promoted_new"] >= great_run_cap:
                break
            g_mid = int(g_m.id)
            if g_mid in yielded_mids:
                continue
            yielded_mids.add(g_mid)
            promoted = (
                earliest_non_great_idx is not None and g_idx > earliest_non_great_idx
            )
            yield g_m, promoted
        for _, m in uncarded_entries:
            m_mid = int(m.id)
            if m_mid not in yielded_mids:
                yielded_mids.add(m_mid)
                yield m, False

    for market, current_market_is_promoted in _iter_ordered_markets():
        mid = int(market.id)
        if mid in owner_good_kept_market_ids:
            continue
        outcomes = outcomes_by_market.get(mid, [])
        if not outcomes:
            drop_reason_by_market_id[mid] = "no_dealable_outcome"
            scan_drops_by_reason["no_outcomes"] += 1
            continue
        event = (
            events_by_id.get(int(market.event_id))
            if getattr(market, "event_id", None) is not None
            else None
        )
        set_committed_value(market, "event", event)
        if _market_is_live_or_settling_soon(
            market, event, now=now, buffer=RODEO_NEXT_RUN_WINDOW
        ):
            drop_reason_by_market_id[mid] = "live_or_settling_soon"
            scan_drops_by_reason["live_or_settling_soon"] += 1
            continue

        outcome_names = [out.name for out in outcomes]
        profile = get_discover_llm_view(
            market.market_metadata, outcome_names=outcome_names
        )
        if profile is None:
            drop_reason_by_market_id[mid] = "no_dealable_outcome"
            scan_drops_by_reason["missing_discover_llm"] += 1
            continue
        topic = rodeo_topic(profile)
        if topic is None:
            drop_reason_by_market_id[mid] = "no_dealable_outcome"
            scan_drops_by_reason["no_rodeo_topic"] += 1
            continue

        if mid not in withheld_by_market:
            drop_reason_by_market_id[mid] = "no_dealable_outcome"
            scan_drops_by_reason["no_withheld_percents"] += 1
            continue

        selection = _select_market_outcome(
            market,
            outcomes,
            now=now,
            extra_withheld_ids=withheld_by_market[mid],
        )
        if selection is None:
            drop_reason_by_market_id[mid] = "no_dealable_outcome"
            scan_drops_by_reason["no_dealable_outcome"] += 1
            continue
        selected, _ = selection

        if is_disallowed_rodeo_subject(
            str(market.name or ""),
            str(selected.name or ""),
            str(getattr(market, "description", "") or ""),
            category=f"{getattr(market, 'llm_sport_category', '') or ''} {getattr(market, 'category', '') or ''}",
        ):
            drop_reason_by_market_id[mid] = "fault"
            scan_drops_by_reason["disallowed_subject"] += 1
            continue

        group_key = (market.group_id or "").strip()
        canonical_key = (getattr(market, "canonical_market_key", None) or "").strip()
        if (group_key and group_key in seen_groups) or (
            canonical_key and canonical_key in seen_canonical_keys
        ):
            drop_reason_by_market_id[mid] = "group_or_key_taken"
            scan_drops_by_reason["group_or_key_taken"] += 1
            continue

        pair = (mid, int(selected.id))
        if pair in keep_pairs:
            continue
        existing = existing_by_pair.get(pair)
        tags = _card_tags_from_profile(profile)
        is_cum_ladder = _is_cumulative_date_ladder(market, outcomes)
        ev_commence = getattr(event, "commence_time", None) if event is not None else None
        ed_year = _market_edition_year(market, now=now)

        if existing is not None:
            existing_tags = existing.tags or {}
            if _is_parked_rodeo_card_row(existing):
                drop_reason_by_pair[pair] = "fault"
                scan_drops_by_reason["parked_existing"] += 1
                continue
            is_retryable_empty = bool(
                existing_tags.get("rejected_faults")
                and is_placeholder_card_text(getattr(existing, "prompt", None))
            )
            has_proposer_mark = bool(existing_tags.get("proposer_version")) and not is_retryable_empty
            is_daily_stock = _is_daily_stock_row(existing)
            existing_entry = grade_block_entries.get(int(existing.id))
            if existing_entry is not None and (
                existing_entry[0] == "drop" or not existing.active
            ):
                scan_drops_by_reason["grade_dropped"] += 1
                continue
            if not is_daily_stock and int(existing.id) in thumbs_down_retired_ids:
                drop_reason_by_pair[pair] = "thumbs_down_outnumber_up"
                scan_drops_by_reason["thumbs_down_outnumber_up"] += 1
                continue
            if is_daily_stock or has_proposer_mark:
                if (
                    statement_faults(
                        existing.prompt,
                        existing.sub,
                        market_name=str(market.name or ""),
                        outcome_name=str(selected.name or ""),
                    )
                    or statement_market_faults(
                        existing.prompt,
                        market_name=str(market.name or ""),
                        outcome_name=str(selected.name or ""),
                        resolution_date=getattr(market, "resolution_date", None),
                        event_commence_time=ev_commence,
                        edition_year=ed_year,
                        is_cumulative_date_ladder=is_cum_ladder,
                    )
                ):
                    drop_reason_by_pair[pair] = "fault"
                    scan_drops_by_reason["existing_statement_fault"] += 1
                    continue
                if _kept_existing_count(topic) >= max_per_topic:
                    drop_reason_by_pair[pair] = "topic_full"
                    scan_drops_by_reason["topic_full"] += 1
                    continue
                if group_key:
                    seen_groups.add(group_key)
                if canonical_key:
                    seen_canonical_keys.add(canonical_key)
                keep_pairs.add(pair)
                by_topic[topic] += 1
                synced_tags = (
                    {**tags, "proposer_version": existing_tags["proposer_version"]}
                    if has_proposer_mark
                    else tags
                )
                if (
                    not existing.active
                    or existing.topic != topic
                    or existing.tags != synced_tags
                ):
                    # Statement wording stays write-once; only active/topic/tags sync.
                    if not existing.active:
                        reactivated += 1
                    existing.topic = topic
                    existing.tags = synced_tags
                    existing.active = True
                    existing.updated_at = now
                    upserted += 1
                continue

            # Pre-proposer machine row: keep fault-free rows (switching inactive ones back
            # on) regardless of how full new_by_topic already is, while queuing them for an
            # in-place Call 179 re-proposal if budget allows. Faulty rows stay out of
            # keep_pairs so they deactivate if not re-proposed.
            is_fault_free = not statement_faults(
                existing.prompt,
                existing.sub,
                market_name=str(market.name or ""),
                outcome_name=str(selected.name or ""),
            ) and not statement_market_faults(
                existing.prompt,
                market_name=str(market.name or ""),
                outcome_name=str(selected.name or ""),
                resolution_date=getattr(market, "resolution_date", None),
                event_commence_time=ev_commence,
                edition_year=ed_year,
                is_cumulative_date_ladder=is_cum_ladder,
            )
            if is_fault_free:
                if _kept_existing_count(topic) >= max_per_topic:
                    drop_reason_by_pair[pair] = "topic_full"
                    scan_drops_by_reason["topic_full"] += 1
                    continue
                if group_key:
                    seen_groups.add(group_key)
                if canonical_key:
                    seen_canonical_keys.add(canonical_key)
                keep_pairs.add(pair)
                unreached_kept_topics[int(existing.id)] = topic
                if not existing.active:
                    existing.active = True
                    existing.topic = topic
                    existing.tags = tags
                    existing.updated_at = now
                    reactivated += 1
                    upserted += 1
            else:
                drop_reason_by_pair[pair] = "fault"
                if (
                    _kept_existing_count(topic) + _new_slot_candidates_count(topic)
                    >= max_per_topic
                ):
                    scan_drops_by_reason["topic_full"] += 1
                    continue
                matched_buckets = _matched_skipped_bucket_keys(
                    topic=topic, tags=tags, feedback_ctx=feedback_ctx
                )
                if matched_buckets:
                    scan_drops_by_reason["feedback_passed_over"] += 1
                    _record_passed_over_candidate(
                        {
                            "existing_id": int(existing.id),
                            "market": market,
                            "event": event,
                            "is_cum_ladder": is_cum_ladder,
                            "market_id": mid,
                            "outcome_id": int(selected.id),
                            "market_name": str(market.name or ""),
                            "outcome_name": str(selected.name or ""),
                            "outcomes_count": len(outcomes),
                            "topic": topic,
                            "tags": tags,
                        }
                    )
                    continue
                if group_key:
                    seen_groups.add(group_key)
                if canonical_key:
                    seen_canonical_keys.add(canonical_key)
            new_by_topic[topic].append(
                {
                    "existing_id": int(existing.id),
                    "market": market,
                    "event": event,
                    "is_cum_ladder": is_cum_ladder,
                    "market_id": mid,
                    "outcome_id": int(selected.id),
                    "market_name": str(market.name or ""),
                    "outcome_name": str(selected.name or ""),
                    "outcomes_count": len(outcomes),
                    "topic": topic,
                    "tags": tags,
                }
            )
            continue

        if (
            _kept_existing_count(topic) + _new_slot_candidates_count(topic)
            >= max_per_topic
        ):
            scan_drops_by_reason["topic_full"] += 1
            continue
        if _is_passed_over_by_feedback(
            topic=topic, tags=tags, feedback_ctx=feedback_ctx
        ):
            scan_drops_by_reason["feedback_passed_over"] += 1
            _record_passed_over_candidate(
                {
                    "market": market,
                    "event": event,
                    "is_cum_ladder": is_cum_ladder,
                    "market_id": mid,
                    "outcome_id": int(selected.id),
                    "market_name": str(market.name or ""),
                    "outcome_name": str(selected.name or ""),
                    "outcomes_count": len(outcomes),
                    "topic": topic,
                    "tags": tags,
                }
            )
            continue
        if group_key:
            seen_groups.add(group_key)
        if canonical_key:
            seen_canonical_keys.add(canonical_key)
        if current_market_is_promoted:
            picker_state["great_promoted_new"] += 1
        new_by_topic[topic].append(
            {
                "market": market,
                "event": event,
                "is_cum_ladder": is_cum_ladder,
                "market_id": mid,
                "outcome_id": int(selected.id),
                "market_name": str(market.name or ""),
                "outcome_name": str(selected.name or ""),
                "outcomes_count": len(outcomes),
                "topic": topic,
                "tags": tags,
            }
        )

    def _try_take_back_fallback(cand: dict[str, Any], floor_reason: str) -> bool:
        nonlocal feedback_passed_over_count
        fb_topic = cand["topic"]
        fb_group = (cand["market"].group_id or "").strip()
        fb_canonical = (
            getattr(cand["market"], "canonical_market_key", None) or ""
        ).strip()
        if (fb_group and fb_group in seen_groups) or (
            fb_canonical and fb_canonical in seen_canonical_keys
        ):
            return False
        if fb_group:
            seen_groups.add(fb_group)
        if fb_canonical:
            seen_canonical_keys.add(fb_canonical)
        new_by_topic[fb_topic].append(cand)
        feedback_taken_back_by_topic[fb_topic] += 1
        feedback_passed_over_count = max(0, feedback_passed_over_count - 1)
        if scan_drops_by_reason.get("feedback_passed_over", 0) > 0:
            scan_drops_by_reason["feedback_passed_over"] -= 1
            if scan_drops_by_reason["feedback_passed_over"] <= 0:
                scan_drops_by_reason.pop("feedback_passed_over", None)
        logger.warning(
            "Rodeo picker feedback floor top-up (%s) for topic=%s market_id=%s down_share=%s",
            floor_reason,
            fb_topic,
            cand["market_id"],
            cand.get("_down_share_key"),
        )
        return True

    topic_floor = min(min_per_topic, max_per_topic)
    taken_fallback_ids: set[int] = set()
    for fb_topic in RODEO_TOPICS:
        sorted_cands = sorted(
            feedback_fallback_by_topic[fb_topic],
            key=lambda c: (c["_down_share_key"], c["_fb_seq"]),
        )
        for cand in sorted_cands:
            if (
                _kept_existing_count(fb_topic) + _new_slot_candidates_count(fb_topic)
                >= topic_floor
            ):
                break
            if _try_take_back_fallback(cand, f"topic_floor:{topic_floor}"):
                taken_fallback_ids.add(id(cand))

    deck_floor = min(min_live_cards, max_per_topic * len(RODEO_TOPICS))
    planned_deck_total = sum(
        _kept_existing_count(t) + _new_slot_candidates_count(t) for t in RODEO_TOPICS
    )
    if planned_deck_total < deck_floor:
        remaining_fallbacks = [
            cand
            for t in RODEO_TOPICS
            for cand in feedback_fallback_by_topic[t]
            if id(cand) not in taken_fallback_ids
        ]
        remaining_fallbacks.sort(key=lambda c: (c["_down_share_key"], c["_fb_seq"]))
        for cand in remaining_fallbacks:
            if planned_deck_total >= deck_floor:
                break
            fb_topic = cand["topic"]
            if (
                _kept_existing_count(fb_topic) + _new_slot_candidates_count(fb_topic)
                >= max_per_topic
            ):
                continue
            if _try_take_back_fallback(cand, f"deck_floor:{deck_floor}"):
                taken_fallback_ids.add(id(cand))
                planned_deck_total += 1

    missing_deactivated_mids = sorted(
        {
            int(row.market_id)
            for pair, row in existing_by_pair.items()
            if row.active
            and pair not in keep_pairs
            and pair not in drop_reason_by_pair
            and int(row.market_id) not in drop_reason_by_market_id
            and int(row.market_id) not in markets_by_id
        }
    )
    open_unscanned_mids: set[int] = set()
    if missing_deactivated_mids:
        open_unscanned_mids = {
            int(mid_row)
            for mid_row in (
                await db.scalars(
                    select(FuturesMarket.id).where(
                        FuturesMarket.id.in_(missing_deactivated_mids),
                        FuturesMarket.status.in_(("open",)),
                    )
                )
            ).all()
        }

    floor_pending_candidates: list[tuple[int, str]] = []
    for pair in keep_pairs:
        kept_row = existing_by_pair.get(pair)
        if kept_row is None or getattr(kept_row, "id", None) is None:
            continue
        kept_topic = kept_row.topic if kept_row.topic in by_topic else RODEO_TOPICS[0]
        floor_pending_candidates.append((int(kept_row.id), kept_topic))
    floor_blocked_ids = _apply_grade_block_floor(
        floor_pending_candidates,
        grade_block_entries,
        total_count=len(keep_pairs),
        topic_counts=by_topic,
    )
    acted_grade_reasons: dict[int, str] = {
        cid: entry[0]
        for cid, entry in grade_block_entries.items()
        if entry[0] == "drop" or cid in floor_blocked_ids
    }
    if floor_blocked_ids:
        for pair in list(keep_pairs):
            kept_row = existing_by_pair.get(pair)
            if (
                kept_row is not None
                and getattr(kept_row, "id", None) is not None
                and int(kept_row.id) in floor_blocked_ids
            ):
                keep_pairs.discard(pair)
                row_topic = kept_row.topic if kept_row.topic in by_topic else RODEO_TOPICS[0]
                if by_topic[row_topic] > 0:
                    by_topic[row_topic] -= 1

    deactivated = 0
    thumbs_down_retired_this_run: list[int] = []
    deactivated_by_reason: dict[str, int] = {
        "fault": 0,
        "group_or_key_taken": 0,
        "not_scanned": 0,
        "no_dealable_outcome": 0,
        "live_or_settling_soon": 0,
        "topic_full": 0,
        "market_not_open": 0,
        "thumbs_down_outnumber_up": 0,
    }
    for pair, row in existing_by_pair.items():
        if row.active and pair not in keep_pairs:
            row.active = False
            grade_block_reason = acted_grade_reasons.get(int(row.id))
            if grade_block_reason != "fix":
                row.updated_at = now
            deactivated += 1
            if grade_block_reason is not None:
                continue
            mid = int(row.market_id)
            drop_reason = drop_reason_by_pair.get(pair) or drop_reason_by_market_id.get(
                mid
            )
            if drop_reason is None:
                if not _is_daily_stock_row(row) and int(row.id) in thumbs_down_retired_ids:
                    drop_reason = "thumbs_down_outnumber_up"
                elif mid in markets_by_id:
                    drop_reason = "no_dealable_outcome"
                elif mid in open_unscanned_mids:
                    drop_reason = "not_scanned"
                else:
                    drop_reason = "market_not_open"
            deactivated_by_reason[drop_reason] += 1
            if drop_reason == "thumbs_down_outnumber_up":
                thumbs_down_retired_this_run.append(int(row.id))

    # Close the read/maintenance transaction BEFORE calling any LLM.
    await db.commit()

    # Round-robin across the 4 topics so a bounded batch advances every topic.
    new_queue: list[dict[str, Any]] = []
    topic_cursors = {t: 0 for t in RODEO_TOPICS}
    queued_new_slots = {t: 0 for t in RODEO_TOPICS}
    while len(new_queue) < max_new_cards:
        progressed = False
        for topic in RODEO_TOPICS:
            idx = topic_cursors[topic]
            bucket = new_by_topic[topic]
            while idx < len(bucket):
                cand = bucket[idx]
                idx += 1
                needs_new_slot = cand.get("existing_id") not in unreached_kept_topics
                if (
                    needs_new_slot
                    and _kept_existing_count(topic) + queued_new_slots[topic]
                    >= max_per_topic
                ):
                    continue
                if needs_new_slot:
                    queued_new_slots[topic] += 1
                new_queue.append(cand)
                progressed = True
                break
            topic_cursors[topic] = idx
            if len(new_queue) >= max_new_cards:
                break
        if not progressed:
            break

    cards_written_new = 0
    llm_calls = 0
    llm_rejected = 0
    llm_skipped = 0
    llm_errors = 0
    budget_exhausted = False
    soft_limit_hit = False

    if client is not None and new_queue:
        latest_call_start_s = rodeo_latest_call_start_s(
            wall_budget_s=wall_budget_s,
            soft_limit_s=soft_limit_s,
            call_timeout_s=call_timeout_s,
            save_reserve_s=save_reserve_s,
        )
        for cand in new_queue:
            if (monotonic() - started_mono) >= latest_call_start_s:
                budget_exhausted = True
                break
            topic = cand["topic"]
            if by_topic[topic] >= max_per_topic:
                continue
            llm_calls += 1
            prompt_text = _build_writer_prompt(
                market=cand["market"],
                outcome_name=cand["outcome_name"],
                topic=topic,
                tags=cand["tags"],
                now=now,
                event=cand["event"],
                is_cum_ladder=cand["is_cum_ladder"],
                outcomes_count=cand.get("outcomes_count"),
                feedback_summary=feedback_ctx["prompt_list"],
            )
            try:
                result = complete_chat_detailed(
                    "guess_rodeo_writer",
                    client,
                    max_output_tokens=RODEO_WRITER_MAX_OUTPUT_TOKENS,
                    temperature=0.1,
                    messages=[{"role": "user", "content": prompt_text}],
                    response_format={"type": "json_object"},
                    timeout=call_timeout_s,
                    max_retries=0,
                )
                content = _extract_response_text(result.response) or "{}"
                card_prompt, card_sub, sub_sources, is_skip, skip_reason = _parse_writer_proposal(content)
            except SoftTimeLimitExceeded:
                soft_limit_hit = True
                logger.warning(
                    "Rodeo card writer hit Celery SoftTimeLimitExceeded after %s calls; ending partial",
                    llm_calls,
                )
                try:
                    await db.rollback()
                except Exception as rb_exc:
                    logger.debug("Rollback after SoftTimeLimitExceeded: %s", rb_exc)
                break
            except Exception as exc:
                llm_errors += 1
                logger.warning(
                    "Rodeo card writer failed for market=%s outcome=%s: %s",
                    cand["market_id"],
                    cand["outcome_id"],
                    exc,
                )
                try:
                    await db.rollback()
                except Exception as rb_exc:
                    logger.debug("Rollback after Rodeo card writer error: %s", rb_exc)
                continue

            existing_id = cand.get("existing_id")
            if is_skip:
                llm_skipped += 1
                await _upsert_proposed_card(
                    db,
                    existing_id=existing_id,
                    unreached_kept_topics=unreached_kept_topics,
                    market_id=cand["market_id"],
                    outcome_id=cand["outcome_id"],
                    prompt="<skipped>",
                    sub=skip_reason[:200],
                    topic=topic,
                    tags={
                        **cand["tags"],
                        "skip_reason": skip_reason[:120],
                        "proposer_version": PROPOSER_VERSION,
                    },
                    active=False,
                    now=now,
                )
                await db.commit()
                continue

            handed_inputs = _handed_inputs_for_market(
                market=cand["market"],
                outcome_name=cand["outcome_name"],
                event=cand["event"],
                outcomes_count=cand.get("outcomes_count"),
            )
            raw_sub_before_grounding = card_sub
            if not rodeo_sub_label_faults(card_sub):
                card_sub = ground_rodeo_sub(
                    card_sub,
                    sub_sources=sub_sources,
                    handed_inputs=handed_inputs,
                )

            sub_faults = machine_sub_faults(card_sub)
            if raw_sub_before_grounding.strip() and not card_sub.strip():
                sub_faults = ["ungrounded_sub", *[f for f in sub_faults if f != "empty_sub"]]

            ev = cand["event"]
            ev_commence = getattr(ev, "commence_time", None) if ev is not None else None
            fact_lines = (
                [str(handed_inputs["facts"])] if handed_inputs.get("facts") else ()
            )
            faults = (
                statement_faults(
                    card_prompt,
                    card_sub,
                    market_name=cand["market_name"],
                    outcome_name=cand["outcome_name"],
                )
                + statement_market_faults(
                    card_prompt,
                    market_name=cand["market_name"],
                    outcome_name=cand["outcome_name"],
                    resolution_date=getattr(cand["market"], "resolution_date", None),
                    event_commence_time=ev_commence,
                    edition_year=_market_edition_year(cand["market"], now=now),
                    is_cumulative_date_ladder=cand["is_cum_ladder"],
                    fact_texts=fact_lines,
                )
                + rodeo_statement_grounding_faults(
                    card_prompt,
                    card_sub,
                    market_name=cand["market_name"],
                    outcome_name=cand["outcome_name"],
                )
                + writer_context_requirement_faults(card_prompt, card_sub)
                + sub_faults
                + rodeo_writer_sheet_v3_faults(
                    card_prompt,
                    card_sub,
                    market_name=cand["market_name"],
                    outcome_name=cand["outcome_name"],
                    market_rules=getattr(cand["market"], "description", "") or "",
                )
            )
            from app.utils.guess_review_score_cards import (
                parse_review_sequel_prompt,
                validate_review_score_card,
            )

            if parse_review_sequel_prompt(card_prompt) is not None:
                rev_err = validate_review_score_card(
                    {
                        "kind": "chance",
                        "prompt": card_prompt,
                        "context": card_sub,
                        "source": {
                            "market_id": cand["market_id"],
                            "outcome_name": cand["outcome_name"],
                        },
                    },
                    market_details={
                        int(cand["market_id"]): {
                            "name": cand["market_name"],
                            "description": getattr(cand["market"], "description", None),
                            "market_metadata": getattr(cand["market"], "market_metadata", None),
                            "facts": fact_lines,
                        }
                    },
                )
                if rev_err:
                    faults.append(rev_err)
            if is_placeholder_card_text(card_prompt):
                llm_errors += 1
                logger.warning(
                    "Rodeo card writer returned empty/placeholder prompt for market=%s outcome=%s; leaving retryable",
                    cand["market_id"],
                    cand["outcome_id"],
                )
                continue

            if faults:
                llm_rejected += 1
                # Persist rejected wording as inactive with its fault codes so future runs skip
                # retrying the same failing market forever while leaving API/empty writes retryable.
                await _upsert_proposed_card(
                    db,
                    existing_id=existing_id,
                    unreached_kept_topics=unreached_kept_topics,
                    market_id=cand["market_id"],
                    outcome_id=cand["outcome_id"],
                    prompt=card_prompt[:120],
                    sub=card_sub[:200],
                    topic=topic,
                    tags={
                        **cand["tags"],
                        "rejected_faults": faults,
                        "proposer_version": PROPOSER_VERSION,
                    },
                    active=False,
                    now=now,
                )
                await db.commit()
                logger.debug(
                    "Rejected Rodeo card market=%s outcome=%s faults=%s prompt=%r",
                    cand["market_id"],
                    cand["outcome_id"],
                    faults,
                    card_prompt,
                )
                continue

            await _upsert_proposed_card(
                db,
                existing_id=existing_id,
                unreached_kept_topics=unreached_kept_topics,
                market_id=cand["market_id"],
                outcome_id=cand["outcome_id"],
                prompt=card_prompt,
                sub=card_sub,
                topic=topic,
                tags={**cand["tags"], "proposer_version": PROPOSER_VERSION},
                active=True,
                now=now,
            )
            await db.commit()
            by_topic[topic] += 1
            cards_written_new += 1
            upserted += 1

    for utopic in unreached_kept_topics.values():
        by_topic[utopic] += 1

    derived_cards_synced = await sync_derived_rodeo_cards_for_markets(
        db,
        markets=all_markets,
        outcomes_by_market=outcomes_by_market,
        withheld_by_market=withheld_by_market,
        events_by_id=events_by_id,
        existing_derived_by_key=existing_derived_by_key,
        by_topic=by_topic,
        max_per_topic=max_per_topic,
        max_derived_per_run=max_derived_per_run,
        now=now,
        entity_metadata_by_outcome_id=entity_metadata_by_outcome_id,
        group_fact_targets=group_fact_targets,
    )
    upserted += derived_cards_synced
    if derived_cards_synced:
        await db.commit()

    cards_active = sum(by_topic.values())
    if soft_limit_hit:
        terminal = "partial"
        reason = "soft_time_limit"
    elif budget_exhausted:
        terminal = "partial"
        reason = f"wall_budget:{int(wall_budget_s)}s"
    elif new_queue and client is None:
        terminal = "failed" if cards_active == 0 else "partial"
        reason = "llm_client_unavailable"
    elif llm_calls > 0 and cards_written_new == 0 and llm_errors > 0:
        terminal = "failed"
        reason = "writer_failed"
    elif llm_errors > 0:
        terminal = "partial"
        reason = f"llm_errors:{llm_errors}/{llm_calls}"
    else:
        terminal = "complete"
        reason = "ok"

    feedback_skipped_buckets = [
        {
            **entry,
            "candidates_passed_over": feedback_skipped_candidate_counts.get(
                (
                    entry["topic"].lower(),
                    entry["dimension"],
                    entry["label"].lower(),
                ),
                0,
            ),
        }
        for entry in (feedback_ctx.get("skipped_buckets") or ())
    ]

    return {
        "terminal": terminal,
        "reason": reason,
        "markets_scanned": len(markets),
        "cards_active": cards_active,
        "cards_upserted": upserted,
        "cards_reactivated": reactivated,
        "owner_good_kept": owner_good_kept,
        "owner_good_reactivated": owner_good_reactivated,
        "cards_written_new": cards_written_new,
        "derived_cards_synced": derived_cards_synced,
        "stock_cards_synced": stock_cards_synced,
        "cards_deactivated": deactivated,
        "cards_deactivated_by_reason": deactivated_by_reason,
        "scan_drops_by_reason": dict(sorted(scan_drops_by_reason.items())),
        "missing_discover_llm_count": int(scan_drops_by_reason.get("missing_discover_llm", 0)),
        "thumbs_down_retired_ids": sorted(thumbs_down_retired_this_run),
        "feedback_passed_over_count": feedback_passed_over_count,
        "feedback_passed_over_by_topic": feedback_passed_over_by_topic,
        "feedback_taken_back_by_topic": feedback_taken_back_by_topic,
        "feedback_skipped_buckets": feedback_skipped_buckets,
        "llm_calls": llm_calls,
        "llm_rejected": llm_rejected,
        "llm_skipped": llm_skipped,
        "llm_errors": llm_errors,
        "by_topic": by_topic,
    }


_DERIVED_SINGLE_MARKET_KINDS: frozenset[str] = frozenset(
    {
        "everyone_but_favorite",
        "sum_of_named_outcomes",
        "one_of_two",
        "group_by_fact",
    }
)
DERIVED_CU_TAG_SOURCE: str = "derived_cu"
# A private grade never releases a card. Only add IDs after an explicit
# owner handoff for the exact reviewed wording and formula (#16813).
OWNER_RELEASED_DERIVED_IDS: frozenset[str] = frozenset()


def _passes_derived_release(card: GuessRodeoCard, released_ids: frozenset[str]) -> bool:
    """Apply the release requirement even on the public all-cards view."""
    kind = getattr(card, "card_kind", None) or "single_outcome"
    if kind == "single_outcome":
        tags = getattr(card, "tags", None) or {}
        return isinstance(tags, Mapping) and tags.get("source") != DERIVED_CU_TAG_SOURCE
    if not released_ids or kind not in _DERIVED_SINGLE_MARKET_KINDS:
        return False
    try:
        draft_id = rodeo_draft_id(
            card_kind=kind,
            market_id=card.market_id,
            formula=card.formula,
            prompt=card.prompt,
            sub=card.sub,
        )
    except (TypeError, ValueError):
        return False
    return draft_id in released_ids


def _derived_rodeo_card_key(
    market_id: int, card_kind: str, formula: Mapping[str, Any]
) -> str:
    """Return a deterministic unique ``<= 128``-char ``card_key`` for a derived card."""
    mid = int(market_id)
    if card_kind == "everyone_but_favorite":
        fav_id = formula.get("favorite_outcome_id")
        return f"derived:ebf:{mid}:{fav_id}"[:128]
    if card_kind == "one_of_two":
        return f"derived:oot:{mid}:{formula.get('outcome_a_id')}:{formula.get('outcome_b_id')}"[:128]
    if card_kind == "sum_of_named_outcomes":
        ids = "-".join(str(x) for x in (formula.get("outcome_ids") or ()))
        return f"derived:sum:{mid}:{ids}"[:128]
    if card_kind == "group_by_fact":
        fk = re.sub(r"[^a-z0-9]+", "_", str(formula.get("fact_key") or "").lower()).strip("_")
        tv = re.sub(r"[^a-z0-9]+", "_", str(formula.get("target_value") or "").lower()).strip("_")
        return f"derived:grp:{mid}:{fk}:{tv}"[:128]
    return f"derived:{card_kind}:{mid}"[:128]


def _compute_live_rodeo_card_answer(
    card: GuessRodeoCard,
    market: FuturesMarket,
    outcomes: Sequence[FuturesOutcome],
    route_percents: Mapping[int, int],
    *,
    route_probabilities: Optional[Mapping[int, float]] = None,
    withheld_outcome_ids: frozenset[int] | set[int] = frozenset(),
    entity_metadata_by_outcome_id: Optional[Mapping[int, Mapping[str, Any]]] = None,
) -> Optional[int]:
    """Compute the live integer percent for either ``single_outcome`` or derived card kinds.

    Returns ``None`` if any required outcome is withheld, missing, unpriced, the
    saved favorite flipped on ``everyone_but_favorite``, or the card fails any
    derived eligibility/completeness invariant.
    """
    card_kind = str(getattr(card, "card_kind", None) or "single_outcome").strip().lower()
    if card_kind == "single_outcome":
        if getattr(card, "outcome_id", None) is None:
            return None
        return route_percents.get(int(card.outcome_id))

    if card_kind not in _DERIVED_SINGLE_MARKET_KINDS:
        return None

    formula = dict(getattr(card, "formula", None) or {})
    # Build a pure dict overlay carrying only live, non-withheld route percents
    # and route-blended probabilities (never raw outcome rows when provided).
    outcome_views: list[dict[str, Any]] = []
    for o in outcomes:
        oid = int(o.id)
        is_withheld = oid in withheld_outcome_ids
        rp = None if is_withheld else route_percents.get(oid)
        if is_withheld or rp is None:
            prob_val: Optional[float] = None
        elif route_probabilities is not None:
            prob_val = route_probabilities.get(oid)
        else:
            raw_prob = getattr(o, "current_probability", None)
            prob_val = float(raw_prob) if raw_prob is not None else None
        outcome_views.append(
            {
                "id": oid,
                "name": str(getattr(o, "name", None) or ""),
                "current_probability": prob_val,
                "rendered_percent": rp,
                "kalshi_no_bid": bool(getattr(o, "kalshi_no_bid", False)),
                "is_winner": getattr(o, "is_winner", None),
                "resolution_source": getattr(o, "resolution_source", None),
            }
        )

    market_view: dict[str, Any] = {
        "id": int(market.id),
        "name": str(getattr(market, "name", None) or ""),
        "status": str(getattr(market, "status", None) or "open"),
        "mutually_exclusive": getattr(market, "mutually_exclusive", None),
        "outcome_prices_are_independent": getattr(
            market, "outcome_prices_are_independent", None
        ),
        "market_shape": getattr(market, "market_shape", None),
        "market_type": getattr(market, "market_type", None),
        "description": getattr(market, "description", None),
        "outcomes": outcome_views,
    }

    try:
        if card_kind == "everyone_but_favorite":
            saved_fav_raw = formula.get("favorite_outcome_id")
            if saved_fav_raw is None or isinstance(saved_fav_raw, bool):
                return None
            saved_fav_id = int(saved_fav_raw)
            if saved_fav_id in withheld_outcome_ids:
                return None
            ans, live_fav_id, _live_fav_name = compute_everyone_but_favorite(market_view)
            if int(live_fav_id) != saved_fav_id:
                return None
            return int(ans)
        if card_kind == "sum_of_named_outcomes":
            raw_ids = formula.get("outcome_ids")
            if not isinstance(raw_ids, Sequence) or isinstance(raw_ids, (str, bytes)):
                return None
            ids = [int(x) for x in raw_ids]
            if any(oid in withheld_outcome_ids for oid in ids):
                return None
            return int(compute_sum_of_named(market_view, ids))
        if card_kind == "one_of_two":
            id_a_raw = formula.get("outcome_a_id")
            id_b_raw = formula.get("outcome_b_id")
            if id_a_raw is None or id_b_raw is None:
                return None
            id_a, id_b = int(id_a_raw), int(id_b_raw)
            if id_a in withheld_outcome_ids or id_b in withheld_outcome_ids:
                return None
            return int(compute_one_of_two(market_view, id_a, id_b))
        if card_kind == "group_by_fact":
            fact_key = str(formula.get("fact_key") or "").strip().lower()
            target_value = str(formula.get("target_value") or "").strip()
            if not fact_key or not target_value:
                return None
            meta_map: Mapping[int, Mapping[str, Any]] = {}
            if entity_metadata_by_outcome_id is not None:
                meta_map = entity_metadata_by_outcome_id
            elif isinstance(formula.get("entity_metadata_by_outcome_id"), Mapping):
                meta_map = {
                    int(k): v
                    for k, v in formula["entity_metadata_by_outcome_id"].items()
                    if isinstance(v, Mapping)
                }
            if not meta_map:
                return None
            resolver = make_outcome_fact_resolver(meta_map, for_full_field_sum=True)
            ans, _matched_ids, _unknown_share = compute_group_by_fact(
                market_view,
                fact_key=fact_key,
                target_value=target_value,
                resolver=resolver,
            )
            return int(ans)
    except (CardEligibilityError, TypeError, ValueError):
        return None
    return None


async def sync_derived_rodeo_cards_for_markets(
    db: AsyncSession,
    *,
    markets: Sequence[FuturesMarket],
    outcomes_by_market: Mapping[int, Sequence[FuturesOutcome]],
    withheld_by_market: Mapping[int, set[int]],
    events_by_id: Mapping[int, Event],
    existing_derived_by_key: dict[str, GuessRodeoCard],
    by_topic: dict[str, int],
    max_per_topic: int,
    max_derived_per_run: int,
    now: datetime,
    entity_metadata_by_outcome_id: Optional[Mapping[int, Mapping[str, Any]]] = None,
    group_fact_targets: Sequence[tuple[str, str, str]] = (),
) -> int:
    """Deterministically maintain and propose derived single-market Rodeo cards (0 LLM calls).

    Deactivates any existing active derived card whose market is closed, live, or
    whose live answer is withheld (e.g. flipped ``favorite_outcome_id``). Proposes
    and upserts up to ``max_derived_per_run`` new cards tagged ``source="derived_cu"``
    so they enter review alongside machine cards before public serving.
    """
    markets_by_id = {int(m.id): m for m in markets}
    route_percents_cache: dict[int, dict[int, int]] = {}
    route_probs_cache: dict[int, dict[int, float]] = {}

    def _route_views(market: FuturesMarket, outcomes: Sequence[FuturesOutcome]) -> tuple[dict[int, int], dict[int, float]]:
        mid = int(market.id)
        if mid not in route_percents_cache:
            withheld = withheld_by_market.get(mid, set())
            route_percents_cache[mid] = _market_route_outcome_percents(
                market, outcomes, now=now, extra_withheld_ids=withheld
            )
            route_probs_cache[mid] = _market_route_outcome_probabilities(
                market, outcomes, now=now, extra_withheld_ids=withheld
            )
        return route_percents_cache[mid], route_probs_cache[mid]

    # 1. Keep or deactivate existing derived rows.
    for row in existing_derived_by_key.values():
        if not row.active:
            continue
        mid = int(row.market_id) if row.market_id is not None else None
        market = markets_by_id.get(mid) if mid is not None else None
        outcomes = outcomes_by_market.get(mid, ()) if mid is not None else ()
        if market is None or not outcomes:
            row.active = False
            row.updated_at = now
            continue
        event = (
            events_by_id.get(int(market.event_id))
            if getattr(market, "event_id", None) is not None
            else None
        )
        if _market_is_live_or_settling_soon(market, event, now=now, buffer=timedelta(0)):
            row.active = False
            row.updated_at = now
            continue
        rp_map, prob_map = _route_views(market, outcomes)
        ans = _compute_live_rodeo_card_answer(
            row,
            market,
            outcomes,
            rp_map,
            route_probabilities=prob_map,
            withheld_outcome_ids=withheld_by_market.get(int(market.id), set()),
            entity_metadata_by_outcome_id=entity_metadata_by_outcome_id,
        )
        if ans is None:
            row.active = False
            row.updated_at = now
            continue
        topic_key = row.topic if row.topic in by_topic else RODEO_TOPICS[0]
        by_topic[topic_key] += 1

    if max_derived_per_run <= 0:
        return 0

    # 2. Propose new derived cards deterministically across open, non-live markets.
    fact_resolver = (
        make_outcome_fact_resolver(entity_metadata_by_outcome_id, for_full_field_sum=True)
        if entity_metadata_by_outcome_id
        else None
    )
    synced = 0
    for market in markets:
        if synced >= max_derived_per_run:
            break
        mid = int(market.id)
        outcomes = outcomes_by_market.get(mid, ())
        if not outcomes:
            continue
        event = (
            events_by_id.get(int(market.event_id))
            if getattr(market, "event_id", None) is not None
            else None
        )
        if _market_is_live_or_settling_soon(market, event, now=now, buffer=timedelta(0)):
            continue
        profile = get_discover_llm_view(
            getattr(market, "market_metadata", None),
            outcome_names=[o.name for o in outcomes],
        )
        topic = rodeo_topic(profile)
        if topic is None or by_topic.get(topic, 0) >= max_per_topic:
            continue

        rp_map, prob_map = _route_views(market, outcomes)
        withheld = withheld_by_market.get(mid, set())
        market_view = {
            "id": mid,
            "name": str(getattr(market, "name", None) or ""),
            "status": str(getattr(market, "status", None) or "open"),
            "mutually_exclusive": getattr(market, "mutually_exclusive", None),
            "outcome_prices_are_independent": getattr(
                market, "outcome_prices_are_independent", None
            ),
            "market_shape": getattr(market, "market_shape", None),
            "market_type": getattr(market, "market_type", None),
            "description": getattr(market, "description", None),
            "outcomes": [
                {
                    "id": int(o.id),
                    "name": str(getattr(o, "name", None) or ""),
                    "current_probability": None
                    if (int(o.id) in withheld or rp_map.get(int(o.id)) is None)
                    else prob_map.get(int(o.id)),
                    "rendered_percent": None if int(o.id) in withheld else rp_map.get(int(o.id)),
                    "kalshi_no_bid": bool(getattr(o, "kalshi_no_bid", False)),
                    "is_winner": getattr(o, "is_winner", None),
                    "resolution_source": getattr(o, "resolution_source", None),
                }
                for o in outcomes
            ],
        }
        market_outcome_ids = {int(o.id) for o in outcomes}
        local_meta = (
            {
                oid: meta
                for oid, meta in entity_metadata_by_outcome_id.items()
                if oid in market_outcome_ids
            }
            if entity_metadata_by_outcome_id
            else None
        )
        specs = propose_derived_market_rodeo_specs(
            market_view,
            fact_resolver=fact_resolver if local_meta else None,
            verified_facts_snapshot=local_meta,
            group_fact_targets=group_fact_targets if local_meta else (),
        )
        ev_commence = getattr(event, "commence_time", None) if event is not None else None
        edition_year = _market_edition_year(market, now=now)
        is_ladder = _is_cumulative_date_ladder(market, outcomes)
        base_tags = _card_tags_from_profile(profile) if isinstance(profile, Mapping) else {}
        base_tags["source"] = DERIVED_CU_TAG_SOURCE

        for spec in specs:
            if synced >= max_derived_per_run or by_topic.get(topic, 0) >= max_per_topic:
                break
            ckey = _derived_rodeo_card_key(mid, spec.card_kind, spec.formula)
            if ckey in existing_derived_by_key:
                continue
            if statement_faults(
                spec.default_prompt,
                spec.default_sub,
                market_name=str(market.name or ""),
                outcome_name="",
            ) or statement_market_faults(
                spec.default_prompt,
                market_name=str(market.name or ""),
                outcome_name="",
                resolution_date=getattr(market, "resolution_date", None),
                event_commence_time=ev_commence,
                edition_year=edition_year,
                is_cumulative_date_ladder=is_ladder,
            ):
                continue
            card = GuessRodeoCard(
                card_kind=spec.card_kind,
                market_id=mid,
                outcome_id=None,
                event_id=getattr(market, "event_id", None),
                formula=dict(spec.formula),
                card_key=ckey,
                prompt=spec.default_prompt[:120],
                sub=spec.default_sub[:200],
                topic=topic,
                tags={**base_tags, "card_kind": spec.card_kind},
                active=True,
                version=1,
                created_at=now,
                updated_at=now,
            )
            db.add(card)
            existing_derived_by_key[ckey] = card
            by_topic[topic] += 1
            synced += 1

    return synced


def _rank_rodeo_cards(
    cards: list[dict[str, Any]],
    *,
    limit: int,
    behavioral_profiles: Mapping[str, BehavioralTasteProfile] | None = None,
) -> list[dict[str, Any]]:
    """Rank eligible prompts before truncation, retaining volume/ID order on ties."""

    def rank(card: dict[str, Any]) -> tuple[int, float, float, float]:
        profile = None
        if behavioral_profiles is not None:
            key = rodeo_card_item_key(card["card_id"], card["version"])
            profile = behavioral_profiles.get(key)
        return card_taste_rank_key(
            {**card, "kind": "chance", "context": card["sub"]}, profile
        )

    ranked = sorted(cards, key=rank)
    if len(ranked) <= limit or limit < RODEO_MIN_LIVE_CARDS:
        return ranked[:limit]

    # An oversubscribed deck must keep enough of each topic to remain ready.
    counts = Counter(card["topic"] for card in ranked)
    reserved = {t: min(n, RODEO_MIN_PER_TOPIC) for t, n in counts.items()}
    free = limit - sum(reserved.values())
    deck = []
    for card in ranked:
        topic = card["topic"]
        if reserved[topic]:
            reserved[topic] -= 1
        elif free > 0:
            free -= 1
        else:
            continue
        deck.append(card)
    return deck


async def load_served_rodeo_cards(
    db: AsyncSession,
    *,
    now_utc: Optional[datetime] = None,
    limit: int = 120,
    include_all: bool = False,
    include_grade_retired: bool = False,
    include_waiting_reasons: bool = False,
    entity_metadata_by_outcome_id: Optional[Mapping[int, Mapping[str, Any]]] = None,
    showdown_recent_ids: Optional[set[int]] = None,
    behavioral_profiles: Mapping[str, BehavioralTasteProfile] | None = None,
) -> dict[str, Any]:
    """Load active Rodeo cards paired with market-route whole percents and live status.

    Optional aggregate profiles use the versioned ``rodeo_card_item_key`` of each card.
    """
    now = _as_utc(now_utc) or datetime.now(timezone.utc)
    enabled = os.getenv("RODEO_DERIVED_CU_LIVE_ENABLED", "").strip().lower() in {"1", "true"}
    released_ids = OWNER_RELEASED_DERIVED_IDS if enabled else frozenset()

    stmt = (
        select(GuessRodeoCard, FuturesMarket)
        .options(selectinload(FuturesMarket.sport))
        .join(FuturesMarket, FuturesMarket.id == GuessRodeoCard.market_id)
        .where(
            GuessRodeoCard.active.is_(True),
            FuturesMarket.status.in_(("open",)),
        )
    )
    # With releases off, reserve the limited scan for ordinary cards.
    if not released_ids:
        stmt = stmt.where(GuessRodeoCard.card_kind == "single_outcome")
    stmt = stmt.order_by(
        FuturesMarket.volume_24h.desc().nullslast(),
        GuessRodeoCard.id.asc(),
    ).limit(max(limit * 5, 500))
    rows = [
        (card, market)
        for card, market in (await db.execute(stmt)).all()
        if _passes_derived_release(card, released_ids)
    ]
    if not rows:
        raise RodeoBankUnavailableError("no_live_rodeo_cards")

    market_ids = sorted({int(market.id) for _, market in rows})
    outcomes_by_market: dict[int, list[FuturesOutcome]] = {}
    all_outcomes = await _db_scalars_all(
        db,
        select(FuturesOutcome)
        .where(FuturesOutcome.market_id.in_(market_ids))
        .order_by(
            FuturesOutcome.market_id.asc(),
            FuturesOutcome.current_probability.desc().nullslast(),
            FuturesOutcome.id.asc(),
        ),
    )
    for out in all_outcomes:
        outcomes_by_market.setdefault(int(out.market_id), []).append(out)

    markets_with_outcomes: list[FuturesMarket] = []
    seen_market_ids: set[int] = set()
    for _, market in rows:
        mid = int(market.id)
        if mid in seen_market_ids:
            continue
        seen_market_ids.add(mid)
        m_outcomes = outcomes_by_market.get(mid)
        if m_outcomes:
            set_committed_value(market, "outcomes", m_outcomes)
            markets_with_outcomes.append(market)

    withheld_by_market = (
        await withheld_price_outcome_ids_for_markets(db, markets_with_outcomes)
        if markets_with_outcomes
        else {}
    )

    event_ids = sorted(
        {int(m.event_id) for _, m in rows if getattr(m, "event_id", None) is not None}
    )
    events_by_id: dict[int, Event] = {}
    if event_ids:
        ev_rows = await _db_scalars_all(
            db, select(Event).where(Event.id.in_(event_ids))
        )
        events_by_id = {int(ev.id): ev for ev in ev_rows}

    route_percents_by_market: dict[int, dict[int, int]] = {}
    route_probs_by_market: dict[int, dict[int, float]] = {}
    today_pt = now.astimezone(PT_TZ).date()
    daily_edition = await _db_scalar(
        db, select(GuessDailyEdition).where(GuessDailyEdition.day_pt == today_pt)
    )
    blocked_daily_market_ids = await _blocked_daily_market_ids_today_and_ahead(
        db, today_pt=today_pt, daily_edition=daily_edition
    )
    thumbs_down_retired_ids = (
        await _load_thumbs_down_retired_card_ids(db, [int(card.id) for card, _ in rows])
        if not include_all
        else set()
    )
    floor_grade_entries = (
        await _load_grade_block_entries(db, [card for card, _ in rows])
        if not include_all and (not include_grade_retired or include_waiting_reasons)
        else {}
    )
    grade_block_entries = floor_grade_entries if not include_grade_retired else {}
    candidate_entries: list[tuple[int, str, dict[str, Any]]] = []
    base_by_topic: dict[str, int] = {topic: 0 for topic in RODEO_TOPICS}
    # Showdown needs the market name to recognize a board across venues.
    # Ordinary Rodeo responses keep the existing opaque keys.
    cluster_key = story_cluster if showdown_recent_ids is not None else resolve_card_cluster

    for card, market in rows:
        if card.topic not in RODEO_TOPICS:
            continue

        mid = int(market.id)
        if mid in blocked_daily_market_ids:
            continue
        card_source = str((card.tags or {}).get("source") or DEFAULT_MACHINE_CARD_SOURCE)
        if not include_all:
            grade_entry = grade_block_entries.get(int(card.id))
            if grade_entry is not None and grade_entry[0] == "drop":
                continue
            if card_source != DAILY_STOCK_TAG_SOURCE and int(card.id) in thumbs_down_retired_ids:
                continue
            # Call 189 (#14971): drop any card rated meh/bad; allow machine cards rated good even before global clearance.
            owner_verdict = owner_card_rating_for_statement(card.prompt)
            if owner_verdict in ("meh", "bad"):
                continue
            if (
                not RODEO_MACHINE_CARDS_CLEARED
                and card_source != DAILY_STOCK_TAG_SOURCE
                and not is_owner_positive_verdict(owner_verdict)
            ):
                continue
        outcomes = outcomes_by_market.get(mid, [])
        if not outcomes:
            continue

        event = (
            events_by_id.get(int(market.event_id))
            if getattr(market, "event_id", None) is not None
            else None
        )
        set_committed_value(market, "event", event)
        if _market_is_live_or_settling_soon(
            market, event, now=now, buffer=timedelta(0)
        ):
            continue

        card_kind = str(getattr(card, "card_kind", None) or "single_outcome").strip().lower()
        out_by_id = {int(o.id): o for o in outcomes}
        outcome: Optional[FuturesOutcome] = None
        if getattr(card, "outcome_id", None) is not None:
            outcome = out_by_id.get(int(card.outcome_id))
        if card_kind == "single_outcome" and outcome is None:
            continue
        if card_kind != "single_outcome" and card_kind not in _DERIVED_SINGLE_MARKET_KINDS:
            continue

        ev_commence = getattr(event, "commence_time", None) if event is not None else None
        outcome_name_for_check = str(outcome.name or "") if outcome is not None else ""
        if is_placeholder_card_text(card.prompt) or statement_faults(
            card.prompt,
            card.sub,
            market_name=str(market.name or ""),
            outcome_name=outcome_name_for_check,
        ) or statement_market_faults(
            card.prompt,
            market_name=str(market.name or ""),
            outcome_name=outcome_name_for_check,
            resolution_date=getattr(market, "resolution_date", None),
            event_commence_time=ev_commence,
            edition_year=_market_edition_year(market, now=now),
            is_cumulative_date_ladder=_is_cumulative_date_ladder(market, outcomes),
        ):
            continue

        if mid not in withheld_by_market:
            continue

        if mid not in route_percents_by_market:
            route_percents_by_market[mid] = _market_route_outcome_percents(
                market,
                outcomes,
                now=now,
                extra_withheld_ids=withheld_by_market[mid],
            )
        if card_kind != "single_outcome" and mid not in route_probs_by_market:
            route_probs_by_market[mid] = _market_route_outcome_probabilities(
                market,
                outcomes,
                now=now,
                extra_withheld_ids=withheld_by_market[mid],
            )
        pct = _compute_live_rodeo_card_answer(
            card,
            market,
            outcomes,
            route_percents_by_market[mid],
            route_probabilities=route_probs_by_market.get(mid)
            if card_kind != "single_outcome"
            else None,
            withheld_outcome_ids=withheld_by_market[mid],
            entity_metadata_by_outcome_id=entity_metadata_by_outcome_id,
        )
        if pct is None:
            continue

        base_by_topic[card.topic] += 1
        candidate_entries.append(
            (
                int(card.id),
                card.topic,
                {
                    "id": f"srv-{int(card.id)}",
                    "card_id": int(card.id),
                    "card_kind": card_kind,
                    "market_id": mid,
                    "outcome_id": int(outcome.id) if outcome is not None else None,
                    "topic": card.topic,
                    "cluster": cluster_key(
                        card,
                        market,
                        market_id=mid,
                        card_id=int(card.id),
                    ),
                    "prompt": card.prompt,
                    "sub": "" if is_placeholder_card_text(card.sub) else card.sub,
                    "answer": pct,
                    "source": card_source,
                    "tags": dict(card.tags or {}),
                    "version": int(card.version or 1),
                },
            )
        )

    waiting_behind_floor: dict[int, str] = {}
    retired_by_grade: dict[int, str] = {}
    floor_blocked_ids: set[int] = set()
    if floor_grade_entries and candidate_entries:
        if not include_grade_retired:
            floor_blocked_ids = _apply_grade_block_floor(
                [(cid, topic) for cid, topic, _ in candidate_entries],
                grade_block_entries,
                total_count=len(candidate_entries),
                topic_counts=base_by_topic,
            )
            if include_waiting_reasons:
                for cid, _topic, _ in candidate_entries:
                    entry = floor_grade_entries.get(int(cid))
                    if entry is not None and entry[0] in ("dull", "fix") and cid not in floor_blocked_ids:
                        waiting_behind_floor[int(cid)] = entry[0]
        elif include_waiting_reasons:
            live_candidates: list[tuple[int, str]] = []
            live_topic_counts: dict[str, int] = {t: 0 for t in RODEO_TOPICS}
            for cid, topic, _ in candidate_entries:
                entry = floor_grade_entries.get(int(cid))
                if entry is not None and entry[0] == "drop":
                    retired_by_grade[int(cid)] = "drop"
                    continue
                live_candidates.append((cid, topic))
                live_topic_counts[topic] += 1
            acted_ids = _apply_grade_block_floor(
                live_candidates,
                floor_grade_entries,
                total_count=len(live_candidates),
                topic_counts=live_topic_counts,
            )
            for cid in acted_ids:
                retired_by_grade[int(cid)] = floor_grade_entries[int(cid)][0]
            for cid, _topic in live_candidates:
                entry = floor_grade_entries.get(int(cid))
                if entry is not None and entry[0] in ("dull", "fix") and cid not in acted_ids:
                    waiting_behind_floor[int(cid)] = entry[0]
    cards = [
        payload for cid, _, payload in candidate_entries if cid not in floor_blocked_ids
    ]
    limit = max(1, limit)
    # Showdown and the review inbox have independent ordering policies.
    if (
        is_live_taste_scoring_enabled()
        and showdown_recent_ids is None
        and not (include_all or include_grade_retired or include_waiting_reasons)
    ):
        cards = _rank_rodeo_cards(
            cards, limit=limit, behavioral_profiles=behavioral_profiles
        )
    else:
        cards = cards[:limit]
    by_topic: dict[str, int] = {topic: 0 for topic in RODEO_TOPICS}
    for card in cards:
        by_topic[card["topic"]] += 1

    if not cards:
        raise RodeoBankUnavailableError("no_live_rodeo_cards")

    ready_for_switch = len(cards) >= RODEO_MIN_LIVE_CARDS and all(
        by_topic[t] >= RODEO_MIN_PER_TOPIC for t in RODEO_TOPICS
    )
    result: dict[str, Any] = {
        "cards": cards,
        "read_at": now.isoformat(),
        "count": len(cards),
        "by_topic": by_topic,
        "min_percent": RODEO_MIN_PERCENT,
        "max_percent": RODEO_MAX_PERCENT,
        "ready_for_switch": ready_for_switch,
    }
    if showdown_recent_ids:
        # Reuse even filtered rows. A retired card can also cool a board, but
        # only its identity is needed and it must never re-enter the deal.
        recent = {
            int(card.id): story_cluster(card, market, market_id=int(market.id), card_id=int(card.id))
            for card, market in rows
            if int(card.id) in showdown_recent_ids
        }
        missing = showdown_recent_ids - recent.keys()
        if missing:
            # At most two rounds per history, all missing IDs in a single read.
            identities = await db.execute(
                select(
                    GuessRodeoCard.id.label("card_id"),
                    GuessRodeoCard.market_id,
                    func.coalesce(GuessRodeoCard.event_id, FuturesMarket.event_id).label("event_id"),
                    FuturesMarket.group_id,
                    FuturesMarket.name.label("market_name"),
                    FuturesMarket.external_id,
                    FuturesMarket.market_metadata["event_title"].as_string().label("group_title"),
                    FuturesMarket.market_metadata["canonical_market_id"].as_string().label("canonical_market_id"),
                )
                .join(FuturesMarket, FuturesMarket.id == GuessRodeoCard.market_id)
                .where(GuessRodeoCard.id.in_(missing))
            )
            for row in identities.mappings():
                recent[row["card_id"]] = story_cluster(row, card_id=row["card_id"])
        result["recent_clusters"] = list(recent.values())
    if include_waiting_reasons:
        served_cids = {int(c["card_id"]) for c in cards if c.get("card_id") is not None}
        result["waiting_behind_floor"] = {
            cid: reason for cid, reason in waiting_behind_floor.items() if cid in served_cids
        }
        result["retired_by_grade"] = {
            cid: reason for cid, reason in retired_by_grade.items() if cid in served_cids
        }
    return result
