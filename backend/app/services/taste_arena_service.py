"""Taste Arena & Clover companion backend service.

Play First, Judge Second:
- Serves paired Card A vs Card B duels from open FuturesMarkets (with a clean
  fallback deck when the DB is sparse or empty) WITHOUT revealing probabilities.
- Grades turns into ``ranking_grades`` (``surface="taste_arena_duel"``).
- Persists per-user Clover companion state, streaks, wallet balances, and
  payout records in ``durable_state_snapshots`` via ``DurableEnvelope``
  (``taste-arena-profile:{uid}`` and ``taste-arena-config:global``).
- Generates a crisp, 1-sentence dry wire-service quip from Gemini 3.5 Flash Lite
  (bounded ``<= 1.5s`` via ``x-goog-api-key`` header, never echoed) with an
  instant deterministic fallback bank when offline/missing/timed out.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import random
import secrets
from collections import Counter, OrderedDict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    Event,
    FuturesMarket,
    FuturesOutcome,
    RankingGrade,
    User,
)
from app.services.durable_snapshots import (
    PUBLISH_STATUS_DURABLE,
    STATUS_CAS_MISS,
    publish_cas_snapshot,
    publish_cas_snapshot_in_txn,
    publish_snapshot,
    read_snapshot,
)
from app.utils.durable_state import DurableEnvelope, generation_for
from app.utils.ranking_grade_card import build_ranking_grade, snapshot_card_or_marker

logger = logging.getLogger(__name__)

_CAS_MAX_RETRIES = 4
_MAX_SERVED_DUELS = 20
_MAX_PAYOUT_IDEM_KEYS = 200
_USER_LOCKS: dict[int, asyncio.Lock] = {}
_CONFIG_LOCK = asyncio.Lock()


class DurableWriteError(RuntimeError):
    """Raised when durable state cannot be read or persisted safely."""


def _get_user_lock(user_id: int) -> asyncio.Lock:
    uid = int(user_id)
    lock = _USER_LOCKS.get(uid)
    if lock is None:
        lock = asyncio.Lock()
        _USER_LOCKS[uid] = lock
    return lock


def _next_generation(expected_generation: Optional[int], now: datetime) -> int:
    stamp_gen = generation_for(now)
    if expected_generation is None:
        return stamp_gen
    return max(stamp_gen, int(expected_generation) + 1)

PT = ZoneInfo("America/Los_Angeles")

TASTE_ARENA_SURFACE = "taste_arena_duel"
PROFILE_SCHEMA_VERSION = "taste-arena-profile/v1"
CONFIG_SCHEMA_VERSION = "taste-arena-config/v1"
CONFIG_IDENTITY = "taste-arena-config:global"
PROFILE_MAX_AGE_S = 365 * 86400 * 5

DEFAULT_HELPER_RATE_CENTS = 25
DEFAULT_OWNER_RATE_CENTS = 0
MIN_RATE_CENTS = 0
MAX_RATE_CENTS = 500

VALID_VERDICTS: tuple[str, ...] = (
    "a_better",
    "b_better",
    "both_great",
    "both_dull",
)
VALID_ISSUE_TAGS: frozenset[str] = frozenset(
    {
        "confusing_wording",
        "too_niche",
        "too_obvious",
        "forced_pairing",
        "stale_odds",
    }
)

# Mapped onto Postgres ck_ranking_grades_grade:
# ('shareable', 'interesting', 'neither', 'dull', 'great')
VERDICT_TO_RANKING_GRADE: dict[str, str] = {
    "a_better": "interesting",
    "b_better": "interesting",
    "both_great": "great",
    "both_dull": "dull",
}

CLOVER_STAGES: tuple[dict[str, Any], ...] = (
    {"stage": 1, "name": "Sprout Scout", "min_xp": 0, "next_xp": 120},
    {"stage": 2, "name": "Clover Kit", "min_xp": 120, "next_xp": 320},
    {"stage": 3, "name": "Line Hound", "min_xp": 320, "next_xp": 650},
    {"stage": 4, "name": "Odds Whisperer", "min_xp": 650, "next_xp": 1100},
    {"stage": 5, "name": "Golden Oracle", "min_xp": 1100, "next_xp": None},
)

GEMINI_MODEL = "gemini-3.5-flash-lite"
GEMINI_ENDPOINT = (
    f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_MODEL}:generateContent"
)
GEMINI_TIMEOUT_S = 1.5

# Bounded process-local pending duel cache so probabilities never leave the
# server prior to POST /turn. Multi-dyno callers also fall back to DB lookup
# (or the deterministic fallback deck) when a duel id isn't in local memory.
_MAX_PENDING_DUELS = 500
_PENDING_DUELS: OrderedDict[str, dict[str, Any]] = OrderedDict()

# Fallback cards keep Taste Arena genuinely playable even on a sparse local DB.
_FALLBACK_CARDS: tuple[dict[str, Any], ...] = (
    {
        "id": 900001,
        "title": "Next US Fed rate cut before July?",
        "category": "Economics",
        "date_line": "Resolves Jun 30",
        "kind": "binary",
        "options": [
            {"label": "Yes", "pct": 62},
            {"label": "No", "pct": 38},
        ],
    },
    {
        "id": 900002,
        "title": "Any NFL team finishes the regular season 17-0?",
        "category": "Sports",
        "date_line": "Season long",
        "kind": "binary",
        "options": [
            {"label": "Yes", "pct": 6},
            {"label": "No", "pct": 94},
        ],
    },
    {
        "id": 900003,
        "title": "Who wins NBA Sixth Man of the Year?",
        "category": "Sports",
        "date_line": "Awards night",
        "kind": "multi",
        "options": [
            {"label": "Naz Reid", "pct": 34},
            {"label": "Payton Pritchard", "pct": 28},
            {"label": "Malik Monk", "pct": 19},
            {"label": "Ty Jerome", "pct": 11},
        ],
    },
    {
        "id": 900004,
        "title": "New York hits 90°F before May 15?",
        "category": "Weather",
        "date_line": "Spring watch",
        "kind": "binary",
        "options": [
            {"label": "Yes", "pct": 29},
            {"label": "No", "pct": 71},
        ],
    },
    {
        "id": 900005,
        "title": "Which film leads Best Picture odds next month?",
        "category": "Entertainment",
        "date_line": "Awards season",
        "kind": "multi",
        "options": [
            {"label": "The Brutalist II", "pct": 39},
            {"label": "Night Freight", "pct": 24},
            {"label": "Harbor Lights", "pct": 21},
            {"label": "Paper Kingdom", "pct": 16},
        ],
    },
    {
        "id": 900006,
        "title": "First commercial supersonic passenger flight clears FAA review this year?",
        "category": "Tech",
        "date_line": "Year-end",
        "kind": "binary",
        "options": [
            {"label": "Yes", "pct": 18},
            {"label": "No", "pct": 82},
        ],
    },
    {
        "id": 900007,
        "title": "Who wins the Masters this spring?",
        "category": "Golf",
        "date_line": "Augusta · Apr",
        "kind": "multi",
        "options": [
            {"label": "Scottie Scheffler", "pct": 23},
            {"label": "Rory McIlroy", "pct": 14},
            {"label": "Xander Schauffele", "pct": 9},
            {"label": "Bryson DeChambeau", "pct": 8},
        ],
    },
    {
        "id": 900008,
        "title": "Will a top-4 seed get swept in Round 1 of the NBA playoffs?",
        "category": "Sports",
        "date_line": "Playoffs · Apr",
        "kind": "binary",
        "options": [
            {"label": "Yes", "pct": 31},
            {"label": "No", "pct": 69},
        ],
    },
)
_FALLBACK_BY_ID: dict[int, dict[str, Any]] = {c["id"]: c for c in _FALLBACK_CARDS}

_DETERMINISTIC_QUIPS: dict[str, tuple[str, ...]] = {
    "spot_on": (
        "Dead center — the market barely moved past your read.",
        "Clover takes notes: your radar is tuned to the decimal.",
        "Surgical guess. Even the ticker stayed quiet.",
        "Within spitting distance of consensus. Clean work.",
    ),
    "plot_twist": (
        "Bold swing — the crowd lives in a different postcode.",
        "Plot twist logged. The field saw something wilder than you did.",
        "Big gap on the board. Worth remembering when the dust settles.",
        "Controversial read. Clover loves a healthy disagreement.",
    ),
    "both_dull": (
        "Mercifully buried. Less noise for the morning feed.",
        "Noted — flat cards do not earn front-page ink.",
        "Dull pair retired. Clover is fetching sharper matchups.",
    ),
    "both_great": (
        "Two keepers in one round. Good problem to have.",
        "Strong slate. Clover banked both for the front row.",
    ),
    "streak": (
        "Streak still breathing — steady instincts beat lucky ones.",
        "Another clean turn on the board. Clover approves the rhythm.",
    ),
    "default": (
        "Recorded and revealed. One more sharper read for Discover.",
        "Board updated. Your pick helps surface what actually grabs people.",
        "Clean round. Real preferences beat guesswork every day.",
    ),
}


def _safe_log_value(value: Any) -> str:
    """Strip CR/LF and control characters before writing values to logs."""
    cleaned = "".join(ch for ch in str(value) if 32 <= ord(ch) < 127)
    return cleaned[:80]


def profile_identity(user_id: int) -> str:
    return f"taste-arena-profile:{int(user_id)}"


def today_pt_str(now: Optional[datetime] = None) -> str:
    stamp = now or datetime.now(timezone.utc)
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return stamp.astimezone(PT).date().isoformat()


def mask_email(email: Optional[str]) -> str:
    cleaned = (email or "").strip().lower()
    if "@" not in cleaned:
        return "helper"
    local, domain = cleaned.split("@", 1)
    if len(local) <= 2:
        masked_local = local[:1] + "…"
    else:
        masked_local = f"{local[:2]}…{local[-1]}"
    return f"{masked_local}@{domain}"


def compute_clover_stage(xp: int) -> dict[str, Any]:
    safe_xp = max(0, int(xp))
    current = CLOVER_STAGES[0]
    for stage in CLOVER_STAGES:
        if safe_xp >= stage["min_xp"]:
            current = stage
    return {
        "stage": int(current["stage"]),
        "stage_name": str(current["name"]),
        "min_xp": int(current["min_xp"]),
        "next_stage_xp": current["next_xp"],
    }


def _default_profile() -> dict[str, Any]:
    return {
        "xp": 0,
        "streak": 0,
        "last_played_day": None,
        "duels_today": 0,
        "duels_total": 0,
        "daily_counts": {},
        "earned_today_cents": 0,
        "unpaid_balance_cents": 0,
        "lifetime_paid_cents": 0,
        "last_active_at": None,
        "mood": "curious",
        "last_quip": "Two cards, zero spoilers. Guess first, judge second.",
        "recent_payouts": [],
        "checks_seen": 0,
        "checks_attentive": 0,
        "check_duel_ids": [],
        "served_duels": {},
        "served_duel_order": [],
        "last_turn": None,
    }


def _normalize_profile(raw: Any, *, today_str: str) -> dict[str, Any]:
    base = _default_profile()
    if isinstance(raw, dict):
        for key in base:
            if key in raw and raw[key] is not None:
                base[key] = deepcopy(raw[key])
    if not isinstance(base["daily_counts"], dict):
        base["daily_counts"] = {}
    if not isinstance(base["recent_payouts"], list):
        base["recent_payouts"] = []
    if not isinstance(base["check_duel_ids"], list):
        base["check_duel_ids"] = []
    if not isinstance(base["served_duels"], dict):
        base["served_duels"] = {}
    if not isinstance(base["served_duel_order"], list):
        base["served_duel_order"] = []
    if base["last_played_day"] != today_str:
        base["duels_today"] = int(base["daily_counts"].get(today_str, 0))
        base["earned_today_cents"] = 0
        # Keep streak if played yesterday PT; otherwise reset on next display
        if base["last_played_day"]:
            try:
                last_d = datetime.fromisoformat(str(base["last_played_day"])).date()
                today_d = datetime.fromisoformat(today_str).date()
                if (today_d - last_d).days > 1:
                    base["streak"] = 0
            except ValueError:
                base["streak"] = 0
    return base


def _default_config() -> dict[str, Any]:
    return {
        "default_rate_cents": DEFAULT_HELPER_RATE_CENTS,
        "owner_rate_cents": DEFAULT_OWNER_RATE_CENTS,
        "helper_rates": {},
    }


def _rate_for_user(config: dict[str, Any], user_id: int, level: str) -> int:
    rates = config.get("helper_rates") if isinstance(config.get("helper_rates"), dict) else {}
    key = str(int(user_id))
    if key in rates:
        try:
            return max(MIN_RATE_CENTS, min(MAX_RATE_CENTS, int(rates[key])))
        except (TypeError, ValueError):
            pass
    if level == "owner":
        return max(
            MIN_RATE_CENTS,
            min(MAX_RATE_CENTS, int(config.get("owner_rate_cents", DEFAULT_OWNER_RATE_CENTS))),
        )
    return max(
        MIN_RATE_CENTS,
        min(MAX_RATE_CENTS, int(config.get("default_rate_cents", DEFAULT_HELPER_RATE_CENTS))),
    )


async def load_config_with_generation(
    db: AsyncSession,
) -> tuple[dict[str, Any], Optional[int]]:
    read = await read_snapshot(
        db,
        CONFIG_IDENTITY,
        expected_version=CONFIG_SCHEMA_VERSION,
        max_age_s=PROFILE_MAX_AGE_S,
    )
    if read.ok and read.envelope and isinstance(read.envelope.payload, dict):
        merged = _default_config()
        merged.update(read.envelope.payload)
        if not isinstance(merged.get("helper_rates"), dict):
            merged["helper_rates"] = {}
        return merged, int(read.envelope.generation)
    if read.missing:
        return _default_config(), None
    raise DurableWriteError("Taste Arena configuration store is temporarily unavailable")


async def load_config(db: AsyncSession) -> dict[str, Any]:
    config, _generation = await load_config_with_generation(db)
    return config


async def save_config(db: AsyncSession, config: dict[str, Any]) -> dict[str, Any]:
    envelope = DurableEnvelope.build(
        identity=CONFIG_IDENTITY,
        schema_version=CONFIG_SCHEMA_VERSION,
        payload=config,
        source="taste_arena",
    )
    res = await publish_snapshot(db, envelope)
    if res["status"] not in PUBLISH_STATUS_DURABLE:
        logger.warning(
            "taste_arena config publish returned %s",
            _safe_log_value(res["status"]),
        )
        raise DurableWriteError("Could not persist Taste Arena configuration")
    return config


async def load_profile_with_generation(
    db: AsyncSession, user_id: int, *, today_str: Optional[str] = None
) -> tuple[dict[str, Any], Optional[int]]:
    day = today_str or today_pt_str()
    read = await read_snapshot(
        db,
        profile_identity(user_id),
        expected_version=PROFILE_SCHEMA_VERSION,
        max_age_s=PROFILE_MAX_AGE_S,
    )
    if read.ok and read.envelope and isinstance(read.envelope.payload, dict):
        return (
            _normalize_profile(read.envelope.payload, today_str=day),
            int(read.envelope.generation),
        )
    if read.missing:
        return _default_profile(), None
    raise DurableWriteError("Taste Arena profile store is temporarily unavailable")


async def load_profile(
    db: AsyncSession, user_id: int, *, today_str: Optional[str] = None
) -> dict[str, Any]:
    profile, _generation = await load_profile_with_generation(
        db, user_id, today_str=today_str
    )
    return profile


async def save_profile(
    db: AsyncSession, user_id: int, profile: dict[str, Any]
) -> dict[str, Any]:
    envelope = DurableEnvelope.build(
        identity=profile_identity(user_id),
        schema_version=PROFILE_SCHEMA_VERSION,
        payload=profile,
        source="taste_arena",
    )
    res = await publish_snapshot(db, envelope)
    if res["status"] not in PUBLISH_STATUS_DURABLE:
        logger.warning(
            "taste_arena profile publish returned %s for user %d",
            _safe_log_value(res["status"]),
            int(user_id),
        )
        raise DurableWriteError("Could not persist Taste Arena profile")
    return profile


def format_clover_state(profile: dict[str, Any]) -> dict[str, Any]:
    xp = int(profile.get("xp", 0))
    stage_info = compute_clover_stage(xp)
    return {
        "xp": xp,
        "stage": stage_info["stage"],
        "stage_name": stage_info["stage_name"],
        "min_xp": stage_info["min_xp"],
        "next_stage_xp": stage_info["next_stage_xp"],
        "streak": int(profile.get("streak", 0)),
        "duels_today": int(profile.get("duels_today", 0)),
        "duels_total": int(profile.get("duels_total", 0)),
        "mood": str(profile.get("mood") or "curious"),
        "last_quip": str(profile.get("last_quip") or ""),
    }


def format_wallet(profile: dict[str, Any], *, rate_cents: int) -> dict[str, Any]:
    return {
        "rate_cents": int(rate_cents),
        "earned_today_cents": int(profile.get("earned_today_cents", 0)),
        "unpaid_balance_cents": int(profile.get("unpaid_balance_cents", 0)),
        "lifetime_paid_cents": int(profile.get("lifetime_paid_cents", 0)),
        "recent_payouts": list(profile.get("recent_payouts", []))[-10:],
    }


async def get_arena_state(
    db: AsyncSession, *, user_id: int, level: str
) -> dict[str, Any]:
    day = today_pt_str()
    profile = await load_profile(db, user_id, today_str=day)
    config = await load_config(db)
    rate_cents = _rate_for_user(config, user_id, level)
    last_turn = profile.get("last_turn")
    has_last = isinstance(last_turn, dict) and bool(last_turn.get("duel_id"))
    return {
        "user_id": int(user_id),
        "clover": format_clover_state(profile),
        "wallet": format_wallet(profile, rate_cents=rate_cents),
        "is_owner": level == "owner",
        "has_previous_duel": has_last,
    }


def _store_pending_duel(duel_id: str, data: dict[str, Any]) -> None:
    _PENDING_DUELS[duel_id] = data
    _PENDING_DUELS.move_to_end(duel_id)
    while len(_PENDING_DUELS) > _MAX_PENDING_DUELS:
        _PENDING_DUELS.popitem(last=False)


def _format_date_line(market: FuturesMarket) -> str:
    if market.resolution_date:
        dt = market.resolution_date
        return f"Resolves {dt.strftime('%b')} {dt.day}"
    if market.commence_time:
        dt = market.commence_time
        return f"Starts {dt.strftime('%b')} {dt.day}"
    return "Open market"


def _format_category(market: FuturesMarket) -> str:
    raw = (market.llm_sport_category or market.llm_league or market.category or "Markets").strip()
    if not raw:
        return "Markets"
    return raw.replace("_", " ").title()


def _build_card_record_from_market(
    market: FuturesMarket, outcomes: list[FuturesOutcome]
) -> Optional[dict[str, Any]]:
    valid: list[tuple[str, int, str]] = []
    for idx, outcome in enumerate(outcomes):
        prob = outcome.current_probability
        if prob is None:
            continue
        try:
            fprob = float(prob)
        except (TypeError, ValueError):
            continue
        if fprob <= 0 or fprob >= 1:
            continue
        pct = max(1, min(99, round(fprob * 100)))
        name = (outcome.name or "").strip()
        if not name:
            continue
        raw_oid = getattr(outcome, "id", None)
        opt_id = f"out_{int(raw_oid)}" if raw_oid is not None else f"opt_{idx}"
        valid.append((name, pct, opt_id))
    if not valid:
        return None
    valid.sort(key=lambda item: item[1], reverse=True)
    # Binary when 1 Yes/No outcome or 2 outcomes summing near 100
    if len(valid) == 1:
        yes_pct = valid[0][1]
        options = [
            {"index": 0, "id": "yes", "label": "Yes", "pct": yes_pct},
            {"index": 1, "id": "no", "label": "No", "pct": max(1, min(99, 100 - yes_pct))},
        ]
        kind = "binary"
    elif len(valid) == 2 and valid[0][0].lower() in ("yes", "no"):
        yes_row = next((p for p in valid if p[0].lower() == "yes"), valid[0])
        no_pct = max(1, min(99, 100 - yes_row[1]))
        options = [
            {"index": 0, "id": "yes", "label": "Yes", "pct": yes_row[1]},
            {"index": 1, "id": "no", "label": "No", "pct": no_pct},
        ]
        kind = "binary"
    else:
        top = valid[:4]
        options = [
            {"index": i, "id": oid, "label": name[:160], "pct": pct}
            for i, (name, pct, oid) in enumerate(top)
        ]
        # Preserve both option names for non-Yes/No two-choice markets (e.g. Celtics vs Knicks)
        kind = "multi" if len(options) >= 2 else "binary"
    return {
        "id": int(market.id),
        "title": (market.name or "").strip()[:160],
        "category": _format_category(market)[:40],
        "date_line": _format_date_line(market)[:40],
        "kind": kind,
        "options": options,
    }


def _strip_odds_for_client(card: dict[str, Any]) -> dict[str, Any]:
    """Ensure NO probabilities leave the server before the player guesses."""
    return {
        "id": int(card["id"]),
        "title": str(card["title"]),
        "category": str(card["category"]),
        "date_line": str(card["date_line"]),
        "kind": str(card["kind"]),
        "options": [
            {
                "index": int(opt.get("index", idx)),
                "id": str(opt.get("id", f"opt_{idx}")),
                "label": str(opt["label"]),
            }
            for idx, opt in enumerate(card["options"])
        ],
    }


async def _load_live_candidate_cards(
    db: AsyncSession, *, exclude_ids: set[int]
) -> list[dict[str, Any]]:
    try:
        stmt = (
            select(FuturesMarket)
            .where(FuturesMarket.status == "open")
            .order_by(FuturesMarket.volume_24h.desc().nullslast(), FuturesMarket.id.desc())
            .limit(40)
        )
        res = await db.execute(stmt)
        markets = list(res.scalars().all())
        if not markets:
            return []
        market_ids = [int(m.id) for m in markets if int(m.id) not in exclude_ids]
        if not market_ids:
            market_ids = [int(m.id) for m in markets]
        out_res = await db.execute(
            select(FuturesOutcome).where(FuturesOutcome.market_id.in_(market_ids))
        )
        grouped: dict[int, list[FuturesOutcome]] = {}
        for outcome in out_res.scalars().all():
            grouped.setdefault(int(outcome.market_id), []).append(outcome)
        cards: list[dict[str, Any]] = []
        for market in markets:
            mid = int(market.id)
            if mid not in grouped:
                continue
            built = _build_card_record_from_market(market, grouped[mid])
            if built and built["title"]:
                cards.append(built)
        return cards
    except Exception as exc:  # noqa: BLE001 — fall back cleanly if DB sparse/unavailable
        logger.debug("taste_arena live card query failed, using fallback deck: %s", exc)
        return []


def _shuffle_multi_options(card: dict[str, Any], *, seed: str) -> dict[str, Any]:
    """Deterministically shuffle multi-option display order so the favorite is not always first."""
    if card.get("kind") == "binary":
        return deepcopy(card)
    options = list(card.get("options") or [])
    if len(options) < 2:
        return deepcopy(card)
    shuffled = [deepcopy(opt) for opt in options]
    rng = random.Random(hashlib.sha256(seed.encode("utf-8")).digest())
    rng.shuffle(shuffled)
    for idx, opt in enumerate(shuffled):
        opt["index"] = idx
    out = deepcopy(card)
    out["options"] = shuffled
    return out


async def build_next_duel(db: AsyncSession, *, user_id: int) -> dict[str, Any]:
    graded_ids: set[int] = set()
    try:
        res = await db.execute(
            select(RankingGrade.item_key)
            .where(RankingGrade.surface == TASTE_ARENA_SURFACE)
            .order_by(RankingGrade.graded_at.desc())
            .limit(60)
        )
        for key in res.scalars().all():
            if not key or ":" not in key:
                continue
            for part in key.split(":"):
                if part.isdigit():
                    graded_ids.add(int(part))
    except Exception:  # noqa: BLE001
        pass

    live_cards = await _load_live_candidate_cards(db, exclude_ids=graded_ids)
    pool = live_cards if len(live_cards) >= 2 else list(_FALLBACK_CARDS)
    unseen = [c for c in pool if c["id"] not in graded_ids]
    source_pool = unseen if len(unseen) >= 2 else pool
    chosen = random.sample(source_pool, 2) if len(source_pool) >= 2 else [
        _FALLBACK_CARDS[0],
        _FALLBACK_CARDS[1],
    ]
    duel_id = f"duel_{secrets.token_hex(8)}"
    card_a = _shuffle_multi_options(chosen[0], seed=f"{duel_id}:a")
    card_b = _shuffle_multi_options(chosen[1], seed=f"{duel_id}:b")
    is_check = random.random() < 0.15

    # Persist served duel offer AND attention-check registration durably so
    # cross-worker submits always score against the exact original ordered offer
    # and evaluate the true attention-check denominator. Fail closed (503) if
    # durable registration cannot persist safely.
    day = today_pt_str()
    compact_offer = {
        "card_a": deepcopy(card_a),
        "card_b": deepcopy(card_b),
        "is_check": bool(is_check),
    }
    persisted = False
    async with _get_user_lock(user_id):
        for _attempt in range(_CAS_MAX_RETRIES):
            profile, expected_gen = await load_profile_with_generation(
                db, user_id, today_str=day
            )
            served_duels = dict(profile.get("served_duels") or {})
            raw_order = [
                str(k)
                for k in (profile.get("served_duel_order") or [])
                if str(k) in served_duels and str(k) != duel_id
            ]
            # Backfill order for any legacy profiles that stored served_duels before served_duel_order.
            seen_order = set(raw_order)
            for existing_key in served_duels:
                ek = str(existing_key)
                if ek != duel_id and ek not in seen_order:
                    raw_order.append(ek)
                    seen_order.add(ek)
            raw_order.append(duel_id)
            served_duels[duel_id] = compact_offer
            while len(raw_order) > _MAX_SERVED_DUELS:
                oldest_key = raw_order.pop(0)
                served_duels.pop(oldest_key, None)
            keep_keys = set(raw_order)
            served_duels = {k: v for k, v in served_duels.items() if k in keep_keys}
            profile["served_duels"] = served_duels
            profile["served_duel_order"] = raw_order

            if is_check:
                check_ids = list(profile.get("check_duel_ids") or [])
                if duel_id not in check_ids:
                    check_ids.append(duel_id)
                profile["check_duel_ids"] = check_ids[-100:]

            now_dt = datetime.now(timezone.utc)
            envelope = DurableEnvelope.build(
                identity=profile_identity(user_id),
                schema_version=PROFILE_SCHEMA_VERSION,
                payload=profile,
                generated_at=now_dt,
                generation=_next_generation(expected_gen, now_dt),
                source="taste_arena",
            )
            res = await publish_cas_snapshot(
                db, envelope, expected_generation=expected_gen
            )
            if res["status"] == STATUS_CAS_MISS:
                continue
            if res["status"] not in PUBLISH_STATUS_DURABLE:
                logger.warning(
                    "taste_arena deal registration publish failed for user %d: %s",
                    int(user_id),
                    _safe_log_value(res["status"]),
                )
                raise DurableWriteError("Could not persist Taste Arena duel offer")
            persisted = True
            break
    if not persisted:
        raise DurableWriteError("Concurrent conflict while dealing duel; please retry")

    _store_pending_duel(
        duel_id,
        {
            "card_a": card_a,
            "card_b": card_b,
            "is_check": is_check,
            "user_id": int(user_id),
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )

    # Note: is_check is intentionally NEVER returned to the client.
    return {
        "duel_id": duel_id,
        "card_a": _strip_odds_for_client(card_a),
        "card_b": _strip_odds_for_client(card_b),
    }


async def _resolve_card_for_turn(
    db: AsyncSession, card_id: int, cached: Optional[dict[str, Any]]
) -> dict[str, Any]:
    if cached and int(cached.get("id", -1)) == int(card_id):
        return cached
    if card_id in _FALLBACK_BY_ID:
        return _FALLBACK_BY_ID[card_id]
    try:
        m_res = await db.execute(
            select(FuturesMarket).where(FuturesMarket.id == int(card_id))
        )
        market = m_res.scalar_one_or_none()
        if market is not None:
            o_res = await db.execute(
                select(FuturesOutcome).where(FuturesOutcome.market_id == int(card_id))
            )
            built = _build_card_record_from_market(market, list(o_res.scalars().all()))
            if built is not None:
                return built
    except Exception as exc:  # noqa: BLE001
        logger.debug(
            "taste_arena card lookup failed for %d: %s",
            int(card_id),
            type(exc).__name__,
        )
    # Deterministic safe placeholder if a card vanished between fetch and turn.
    return {
        "id": int(card_id),
        "title": f"Market #{card_id}",
        "category": "Markets",
        "date_line": "Open market",
        "kind": "binary",
        "options": [{"label": "Yes", "pct": 50}, {"label": "No", "pct": 50}],
    }


def _score_guess(card: dict[str, Any], guess: Any) -> tuple[int, Optional[int], str]:
    """Return ``(actual_pct, accuracy_pts_off, reveal_line)``."""
    options = card.get("options") or [{"label": "Yes", "pct": 50}, {"label": "No", "pct": 50}]
    leader = max(options, key=lambda o: int(o["pct"]))
    leader_label = str(leader["label"])
    leader_pct = int(leader["pct"])

    if card.get("kind") == "binary":
        yes_opt = next((o for o in options if str(o["label"]).lower() == "yes"), options[0])
        actual_pct = int(yes_opt["pct"])
        if isinstance(guess, (int, float)):
            g_pct = max(0, min(100, int(round(guess))))
            diff = abs(g_pct - actual_pct)
            if diff <= 8:
                line = f"Spot on · {diff} pts off — market is {actual_pct}% Yes."
            elif diff <= 20:
                line = f"Close read · {diff} pts off — market is {actual_pct}% Yes."
            else:
                line = f"Plot twist · {diff} pts off — market is {actual_pct}% Yes."
            return actual_pct, diff, line
        return actual_pct, None, f"Market sits at {actual_pct}% Yes."

    # Multi-option: prefer stable option index/id (avoids 60-char prefix collisions);
    # fall back to exact full label equality for backwards compatibility.
    actual_pct = leader_pct
    match = None
    match_idx = None
    if isinstance(guess, bool):
        guess = None
    if isinstance(guess, int) and 0 <= guess < len(options):
        match = options[guess]
        match_idx = guess
    elif isinstance(guess, dict):
        if isinstance(guess.get("option_index"), int) and 0 <= guess["option_index"] < len(options):
            match_idx = int(guess["option_index"])
            match = options[match_idx]
        elif isinstance(guess.get("option_id"), str) and guess["option_id"].strip():
            oid = guess["option_id"].strip()
            for idx, opt in enumerate(options):
                if str(opt.get("id", f"opt_{idx}")) == oid:
                    match = opt
                    match_idx = idx
                    break
    elif isinstance(guess, str) and guess.strip():
        picked = guess.strip()
        for idx, opt in enumerate(options):
            if str(opt.get("id", f"opt_{idx}")) == picked:
                match = opt
                match_idx = idx
                break
        if match is None:
            picked_lower = picked.lower()
            for idx, opt in enumerate(options):
                if str(opt["label"]).strip().lower() == picked_lower:
                    match = opt
                    match_idx = idx
                    break

    if match is not None:
        picked_pct = int(match["pct"])
        diff = abs(leader_pct - picked_pct)
        leader_idx = next((i for i, o in enumerate(options) if o is leader), 0)
        if match_idx == leader_idx or picked_pct == leader_pct:
            line = f"Nailed the favorite · {leader_label} leads at {leader_pct}%."
        else:
            line = f"Plot twist · {diff} pts off — {leader_label} leads at {leader_pct}%."
        return actual_pct, diff, line
    if guess is not None:
        return actual_pct, leader_pct, f"Plot twist · {leader_pct} pts off — {leader_label} leads at {leader_pct}%."
    return actual_pct, None, f"{leader_label} leads at {leader_pct}%."


def _deterministic_quip(
    *,
    accuracy_a_pts: Optional[int],
    accuracy_b_pts: Optional[int],
    verdict: str,
    streak: int,
    duel_id: str,
) -> str:
    diffs = [d for d in (accuracy_a_pts, accuracy_b_pts) if d is not None]
    if diffs and min(diffs) <= 8:
        bucket = "spot_on"
    elif diffs and max(diffs) >= 28:
        bucket = "plot_twist"
    elif verdict == "both_dull":
        bucket = "both_dull"
    elif verdict == "both_great":
        bucket = "both_great"
    elif streak >= 3:
        bucket = "streak"
    else:
        bucket = "default"
    choices = _DETERMINISTIC_QUIPS[bucket]
    idx = int(hashlib.sha256(duel_id.encode("utf-8")).hexdigest(), 16) % len(choices)
    return choices[idx]


def _pick_mood(
    *,
    accuracy_a_pts: Optional[int],
    accuracy_b_pts: Optional[int],
    verdict: str,
    streak: int,
) -> str:
    diffs = [d for d in (accuracy_a_pts, accuracy_b_pts) if d is not None]
    if diffs and min(diffs) <= 8:
        return "delighted"
    if diffs and max(diffs) >= 28:
        return "roasted"
    if streak >= 3:
        return "streak"
    if verdict == "both_dull":
        return "roasted"
    return "curious"


async def generate_clover_quip(
    *,
    card_a_title: str,
    card_b_title: str,
    verdict: str,
    accuracy_a_pts: Optional[int],
    accuracy_b_pts: Optional[int],
    streak: int,
    duel_id: str,
    enable_llm_quip: bool = True,
) -> str:
    fallback = _deterministic_quip(
        accuracy_a_pts=accuracy_a_pts,
        accuracy_b_pts=accuracy_b_pts,
        verdict=verdict,
        streak=streak,
        duel_id=duel_id,
    )
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not enable_llm_quip or not api_key:
        return fallback

    prompt = (
        "You are Clover, the dry, witty, wire-service companion inside Bain Luck "
        "(a probability discovery app — zero betting slang, never mention odds prices or dollar volume). "
        "React in ONE crisp sentence (max 16 words) to a player completing a Card A vs Card B duel.\n"
        f"Card A: {card_a_title[:100]} (off by {accuracy_a_pts} pts)\n"
        f"Card B: {card_b_title[:100]} (off by {accuracy_b_pts} pts)\n"
        f"Verdict: {verdict}, Streak: {streak}."
    )
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"maxOutputTokens": 48, "temperature": 0.7},
    }
    try:
        async with httpx.AsyncClient(timeout=GEMINI_TIMEOUT_S) as client:
            resp = await asyncio.wait_for(
                client.post(
                    GEMINI_ENDPOINT,
                    headers={
                        "x-goog-api-key": api_key,
                        "Content-Type": "application/json",
                    },
                    json=payload,
                ),
                timeout=GEMINI_TIMEOUT_S,
            )
        if resp.status_code != 200:
            return fallback
        data = resp.json()
        text = (
            data.get("candidates", [{}])[0]
            .get("content", {})
            .get("parts", [{}])[0]
            .get("text", "")
        )
        cleaned = " ".join(str(text).split()).strip().strip('"')
        if not cleaned or len(cleaned) > 160:
            return fallback
        return cleaned
    except Exception:  # noqa: BLE001 — never fail a turn over a companion quip
        return fallback


async def _find_existing_grade_row(
    db: AsyncSession, *, duel_id: str, user_id: int
) -> Optional[RankingGrade]:
    try:
        res = await db.execute(
            select(RankingGrade)
            .where(
                RankingGrade.surface == TASTE_ARENA_SURFACE,
                RankingGrade.slate_id == duel_id[:64],
            )
            .order_by(RankingGrade.graded_at.desc())
            .limit(5)
        )
        rows = res.scalars().all()
        for row in rows:
            payload = getattr(row, "served_card_json", None)
            if isinstance(payload, dict) and int(payload.get("user_id", -1)) == int(user_id):
                return row
    except Exception:  # noqa: BLE001
        return None
    return None


async def undo_last_duel_turn(
    db: AsyncSession, *, user_id: int, duel_id: Optional[str] = None
) -> Optional[dict[str, Any]]:
    """Return the immediately preceding duel turn so the grader can revise it.

    Does NOT delete the grade row or mutate XP/payout/streak yet — re-submitting
    ``POST /turn`` with the same ``duel_id`` updates that existing row in place
    with zero double payout, zero double XP, and zero duplicate rows.
    """
    day = today_pt_str()
    profile = await load_profile(db, user_id, today_str=day)
    last_turn = profile.get("last_turn")
    if not isinstance(last_turn, dict) or not last_turn.get("duel_id"):
        return None
    if duel_id and str(last_turn.get("duel_id")) != str(duel_id):
        return None
    return {
        "duel_id": str(last_turn["duel_id"]),
        "card_a": last_turn.get("card_a_public"),
        "card_b": last_turn.get("card_b_public"),
        "guess_a": last_turn.get("guess_a"),
        "guess_b": last_turn.get("guess_b"),
        "verdict": last_turn.get("verdict"),
        "issue_tags": list(last_turn.get("issue_tags") or []),
        "play_ms": int(last_turn.get("first_play_ms", 0) or 0),
        "result": last_turn.get("result"),
    }


async def submit_duel_turn(
    db: AsyncSession,
    *,
    user_id: int,
    user_email: str,
    user_display_name: str,
    level: str,
    duel_id: str,
    card_a_id: int,
    card_b_id: int,
    guess_a: Any,
    guess_b: Any,
    verdict: str,
    issue_tags: list[str],
    play_ms: int,
    enable_llm_quip: bool = True,
) -> dict[str, Any]:
    pending = _PENDING_DUELS.get(duel_id) or {}
    pending_is_check = bool(pending.get("is_check", False))
    clean_tags = sorted({t for t in issue_tags if t in VALID_ISSUE_TAGS})
    safe_play_ms = max(0, min(600_000, int(play_ms or 0)))

    # Restore any durably persisted original offer BEFORE computing companion
    # feedback (without holding _USER_LOCKS across an optional Gemini HTTP call)
    # so cold workers produce the exact same reply as warm workers.
    day = today_pt_str()
    pre_card_a = await _resolve_card_for_turn(db, card_a_id, pending.get("card_a"))
    pre_card_b = await _resolve_card_for_turn(db, card_b_id, pending.get("card_b"))
    try:
        pre_profile = await load_profile(db, user_id, today_str=day)
    except DurableWriteError:
        pre_profile = None
    pre_offer_recovered = False
    if isinstance(pre_profile, dict):
        pre_last_turn = pre_profile.get("last_turn")
        pre_served_duels = pre_profile.get("served_duels")
        pre_offer = (
            pre_served_duels.get(duel_id)
            if isinstance(pre_served_duels, dict)
            and isinstance(pre_served_duels.get(duel_id), dict)
            else None
        )
        if pre_offer is not None:
            oa = pre_offer.get("card_a")
            ob = pre_offer.get("card_b")
            if isinstance(oa, dict) and int(oa.get("id", -1)) == int(card_a_id):
                pre_card_a = oa
                pre_offer_recovered = True
            if isinstance(ob, dict) and int(ob.get("id", -1)) == int(card_b_id):
                pre_card_b = ob
                pre_offer_recovered = True
        if isinstance(pre_last_turn, dict) and str(pre_last_turn.get("duel_id")) == str(duel_id):
            if isinstance(pre_last_turn.get("card_a_full"), dict):
                pre_card_a = pre_last_turn["card_a_full"]
                pre_offer_recovered = True
            if isinstance(pre_last_turn.get("card_b_full"), dict):
                pre_card_b = pre_last_turn["card_b_full"]
                pre_offer_recovered = True

    _pre_actual_a, pre_acc_a, _pre_line_a = _score_guess(pre_card_a, guess_a)
    _pre_actual_b, pre_acc_b, _pre_line_b = _score_guess(pre_card_b, guess_b)
    quip = await generate_clover_quip(
        card_a_title=str(pre_card_a["title"]),
        card_b_title=str(pre_card_b["title"]),
        verdict=verdict,
        accuracy_a_pts=pre_acc_a,
        accuracy_b_pts=pre_acc_b,
        streak=1,
        duel_id=duel_id,
        enable_llm_quip=enable_llm_quip,
    )

    config = await load_config(db)
    rate_cents = _rate_for_user(config, user_id, level)
    grader_name = (user_display_name or user_email or f"user_{user_id}").strip()[:40]

    async with _get_user_lock(user_id):
        for _attempt in range(_CAS_MAX_RETRIES):
            profile, expected_gen = await load_profile_with_generation(
                db, user_id, today_str=day
            )
            last_turn = (
                profile.get("last_turn")
                if isinstance(profile.get("last_turn"), dict)
                else None
            )
            existing_row = await _find_existing_grade_row(
                db, duel_id=duel_id, user_id=user_id
            )
            matches_last_turn = bool(
                last_turn and str(last_turn.get("duel_id")) == str(duel_id)
            )
            is_revision = bool(existing_row is not None or matches_last_turn)

            served_duels = (
                profile.get("served_duels")
                if isinstance(profile.get("served_duels"), dict)
                else {}
            )
            served_offer = (
                served_duels.get(duel_id)
                if isinstance(served_duels.get(duel_id), dict)
                else None
            )
            check_duel_ids = list(profile.get("check_duel_ids") or [])
            is_check = (
                pending_is_check
                or (duel_id in check_duel_ids)
                or bool((served_offer or {}).get("is_check", False))
            )
            card_a = pre_card_a
            card_b = pre_card_b
            if served_offer is not None:
                oa = served_offer.get("card_a")
                ob = served_offer.get("card_b")
                if isinstance(oa, dict) and int(oa.get("id", -1)) == int(card_a_id):
                    card_a = oa
                if isinstance(ob, dict) and int(ob.get("id", -1)) == int(card_b_id):
                    card_b = ob
            if is_revision and matches_last_turn and last_turn is not None:
                if isinstance(last_turn.get("card_a_full"), dict):
                    card_a = last_turn["card_a_full"]
                if isinstance(last_turn.get("card_b_full"), dict):
                    card_b = last_turn["card_b_full"]
                is_check = bool(last_turn.get("is_check", is_check))
            elif (
                is_revision
                and existing_row is not None
                and isinstance(existing_row.served_card_json, dict)
            ):
                is_check = bool(existing_row.served_card_json.get("is_check", is_check))

            actual_a, acc_a, reveal_line_a = _score_guess(card_a, guess_a)
            actual_b, acc_b, reveal_line_b = _score_guess(card_b, guess_b)

            # If the pre-lock profile read failed and the locked read recovered the
            # original offer, recompute deterministic companion feedback so saved gap
            # and companion reply always agree.
            recovered_locked = served_offer is not None or (
                is_revision and matches_last_turn and last_turn is not None
            )
            if (
                not pre_offer_recovered
                and recovered_locked
                and (
                    acc_a != pre_acc_a
                    or acc_b != pre_acc_b
                    or str(card_a.get("title", "")) != str(pre_card_a.get("title", ""))
                    or str(card_b.get("title", "")) != str(pre_card_b.get("title", ""))
                )
            ):
                turn_quip = _deterministic_quip(
                    accuracy_a_pts=acc_a,
                    accuracy_b_pts=acc_b,
                    verdict=verdict,
                    streak=1,
                    duel_id=duel_id,
                )
            else:
                turn_quip = quip

            old_xp = int(profile.get("xp", 0))
            old_stage = compute_clover_stage(old_xp)["stage"]

            raw_turn_xp = 20
            if guess_a is not None and guess_b is not None:
                raw_turn_xp += 10
            if any(d is not None and d <= 8 for d in (acc_a, acc_b)):
                raw_turn_xp += 15

            if is_revision:
                streak = int(profile.get("streak", 0))
                had_streak_bonus = bool(
                    last_turn.get("had_streak_bonus", False)
                    if matches_last_turn and last_turn is not None
                    else streak >= 2
                )
                if had_streak_bonus:
                    raw_turn_xp += 10
                prev_xp_awarded = int(
                    last_turn.get("xp_awarded", raw_turn_xp)
                    if matches_last_turn and last_turn is not None
                    else raw_turn_xp
                )
                xp_gained = raw_turn_xp - prev_xp_awarded
                new_xp = max(0, old_xp + xp_gained)
                earned_cents = 0
                original_earned_cents = int(
                    last_turn.get("earned_cents_original", 0)
                    if matches_last_turn and last_turn is not None
                    else (
                        existing_row.served_card_json.get("earned_cents", 0)
                        if existing_row is not None
                        and isinstance(existing_row.served_card_json, dict)
                        else 0
                    )
                )
                daily_counts = dict(profile.get("daily_counts") or {})
                duels_today = int(profile.get("duels_today", 0))
                duels_total = int(profile.get("duels_total", 0))
                earned_today_cents = int(profile.get("earned_today_cents", 0))
                unpaid_balance_cents = int(profile.get("unpaid_balance_cents", 0))
                checks_seen = int(profile.get("checks_seen", 0))
                checks_attentive = int(profile.get("checks_attentive", 0))
                # Preserve original first-play timing evidence across revisions.
                if (
                    matches_last_turn
                    and last_turn is not None
                    and isinstance(last_turn.get("first_play_ms"), (int, float))
                ):
                    first_play_ms = max(0, min(600_000, int(last_turn["first_play_ms"])))
                elif existing_row is not None and isinstance(existing_row.served_card_json, dict):
                    raw_first = existing_row.served_card_json.get("first_play_ms")
                    if not isinstance(raw_first, (int, float)):
                        raw_first = existing_row.served_card_json.get("play_ms")
                    first_play_ms = (
                        max(0, min(600_000, int(raw_first)))
                        if isinstance(raw_first, (int, float))
                        else safe_play_ms
                    )
                else:
                    first_play_ms = safe_play_ms
            else:
                last_day = profile.get("last_played_day")
                if last_day == day:
                    streak = max(1, int(profile.get("streak", 0)) + 1)
                elif last_day:
                    try:
                        prev_d = datetime.fromisoformat(str(last_day)).date()
                        curr_d = datetime.fromisoformat(day).date()
                        streak = (
                            int(profile.get("streak", 0)) + 1
                            if (curr_d - prev_d).days == 1
                            else 1
                        )
                    except ValueError:
                        streak = 1
                else:
                    streak = 1

                had_streak_bonus = streak >= 2
                if had_streak_bonus:
                    raw_turn_xp += 10

                xp_gained = raw_turn_xp
                new_xp = old_xp + xp_gained
                earned_cents = int(rate_cents)
                original_earned_cents = earned_cents

                daily_counts = dict(profile.get("daily_counts") or {})
                daily_counts[day] = int(daily_counts.get(day, 0)) + 1
                if len(daily_counts) > 30:
                    for old_key in sorted(daily_counts.keys())[:-30]:
                        daily_counts.pop(old_key, None)
                duels_today = int(daily_counts[day])
                duels_total = int(profile.get("duels_total", 0)) + 1
                earned_today_cents = (
                    int(profile.get("earned_today_cents", 0)) + earned_cents
                )
                unpaid_balance_cents = (
                    int(profile.get("unpaid_balance_cents", 0)) + earned_cents
                )

                first_play_ms = safe_play_ms
                checks_seen = int(profile.get("checks_seen", 0))
                checks_attentive = int(profile.get("checks_attentive", 0))
                if is_check:
                    checks_seen += 1
                    if first_play_ms >= 800 and (
                        guess_a is not None or guess_b is not None
                    ):
                        checks_attentive += 1
                    if duel_id in check_duel_ids:
                        check_duel_ids = [cid for cid in check_duel_ids if cid != duel_id]

            new_stage = compute_clover_stage(new_xp)["stage"]
            stage_up = (not is_revision) and (new_stage > old_stage)

            mood = _pick_mood(
                accuracy_a_pts=acc_a,
                accuracy_b_pts=acc_b,
                verdict=verdict,
                streak=streak,
            )

            now_dt = datetime.now(timezone.utc)
            now_iso = now_dt.isoformat()
            result_snapshot = {
                "actual_a": actual_a,
                "actual_b": actual_b,
                "options_a": card_a.get("options", []),
                "options_b": card_b.get("options", []),
                "reveal_line_a": reveal_line_a,
                "reveal_line_b": reveal_line_b,
                "accuracy_a_pts": acc_a,
                "accuracy_b_pts": acc_b,
                "earned_cents": earned_cents,
                "xp_gained": xp_gained,
                "stage_up": stage_up,
                "revised": is_revision,
                "quip": turn_quip,
            }

            profile.update(
                {
                    "xp": new_xp,
                    "streak": streak,
                    "last_played_day": day,
                    "duels_today": duels_today,
                    "duels_total": duels_total,
                    "daily_counts": daily_counts,
                    "earned_today_cents": earned_today_cents,
                    "unpaid_balance_cents": unpaid_balance_cents,
                    "last_active_at": now_iso,
                    "mood": mood,
                    "last_quip": turn_quip,
                    "checks_seen": checks_seen,
                    "checks_attentive": checks_attentive,
                    "check_duel_ids": check_duel_ids[-100:],
                    "last_turn": {
                        "duel_id": duel_id,
                        "card_a_public": _strip_odds_for_client(card_a),
                        "card_b_public": _strip_odds_for_client(card_b),
                        "card_a_full": card_a,
                        "card_b_full": card_b,
                        "guess_a": guess_a,
                        "guess_b": guess_b,
                        "verdict": verdict,
                        "issue_tags": clean_tags,
                        "is_check": is_check,
                        "had_streak_bonus": had_streak_bonus,
                        "xp_awarded": raw_turn_xp,
                        "earned_cents_original": original_earned_cents,
                        "first_play_ms": first_play_ms,
                        "result": result_snapshot,
                    },
                }
            )

            served_card_payload = {
                "duel_id": duel_id,
                "user_id": int(user_id),
                "card_a_id": int(card_a_id),
                "card_b_id": int(card_b_id),
                "card_a_title": str(card_a["title"])[:160],
                "card_b_title": str(card_b["title"])[:160],
                "guess_a": guess_a,
                "guess_b": guess_b,
                "actual_a": actual_a,
                "actual_b": actual_b,
                "surprise_a": acc_a,
                "surprise_b": acc_b,
                "verdict": verdict,
                "issue_tags": clean_tags,
                "play_ms": first_play_ms,
                "first_play_ms": first_play_ms,
                "last_revision_play_ms": safe_play_ms if is_revision else None,
                "is_check": is_check,
                "earned_cents": original_earned_cents,
                "revised": is_revision,
            }

            if existing_row is not None:
                existing_row.grade = VERDICT_TO_RANKING_GRADE[verdict]
                existing_row.note = (
                    (",".join(clean_tags) or None)[:300] if clean_tags else None
                )
                existing_row.served_card_json = snapshot_card_or_marker(
                    served_card_payload
                )
                existing_row.graded_at = now_dt
            else:
                grade_row = build_ranking_grade(
                    slate_id=duel_id[:64],
                    surface=TASTE_ARENA_SURFACE,
                    grader=grader_name,
                    expert=level in ("admin", "owner"),
                    position=1,
                    item_key=f"{card_a_id}:{card_b_id}"[:120],
                    grade=VERDICT_TO_RANKING_GRADE[verdict],
                    served_card=served_card_payload,
                    note=(",".join(clean_tags) or None)[:300] if clean_tags else None,
                    graded_at=now_dt,
                )
                db.add(grade_row)

            envelope = DurableEnvelope.build(
                identity=profile_identity(user_id),
                schema_version=PROFILE_SCHEMA_VERSION,
                payload=profile,
                generated_at=now_dt,
                generation=_next_generation(expected_gen, now_dt),
                source="taste_arena",
            )
            cas_stage = await publish_cas_snapshot_in_txn(
                db, envelope, expected_generation=expected_gen
            )
            if cas_stage["status"] == STATUS_CAS_MISS:
                await db.rollback()
                continue
            if cas_stage["status"] not in PUBLISH_STATUS_DURABLE:
                await db.rollback()
                logger.warning(
                    "taste_arena profile CAS publish failed for user %d: %s",
                    int(user_id),
                    _safe_log_value(cas_stage["status"]),
                )
                raise DurableWriteError("Could not persist Taste Arena turn")

            try:
                await db.commit()
            except Exception as exc:  # noqa: BLE001
                await db.rollback()
                logger.warning(
                    "taste_arena RankingGrade commit failed: %s",
                    type(exc).__name__,
                )
                raise DurableWriteError("Could not save Taste Arena turn") from exc

            _PENDING_DUELS.pop(duel_id, None)
            return {
                **result_snapshot,
                "clover_state": format_clover_state(profile),
                "wallet": format_wallet(profile, rate_cents=rate_cents),
            }

        raise DurableWriteError("Concurrent update conflict; please retry")


async def get_owner_overview(db: AsyncSession) -> dict[str, Any]:
    day = today_pt_str()
    today_d = datetime.fromisoformat(day).date()
    week_days = {(today_d - timedelta(days=i)).isoformat() for i in range(7)}

    by_surface: dict[str, int] = {}
    try:
        s_res = await db.execute(
            select(RankingGrade.surface, func.count(RankingGrade.id)).group_by(
                RankingGrade.surface
            )
        )
        for surface, count in s_res.all():
            by_surface[str(surface)] = int(count)
    except Exception:  # noqa: BLE001
        pass

    duel_rows: list[dict[str, Any]] = []
    try:
        d_res = await db.execute(
            select(RankingGrade.served_card_json)
            .where(RankingGrade.surface == TASTE_ARENA_SURFACE)
            .order_by(RankingGrade.graded_at.desc())
            .limit(500)
        )
        for payload in d_res.scalars().all():
            if isinstance(payload, dict):
                duel_rows.append(payload)
    except Exception:  # noqa: BLE001
        pass

    surprise_samples: list[int] = []
    tag_counts: Counter[str] = Counter()
    for row in duel_rows:
        for key in ("surprise_a", "surprise_b"):
            val = row.get(key)
            if isinstance(val, (int, float)):
                surprise_samples.append(int(val))
        tags = row.get("issue_tags")
        if isinstance(tags, list):
            for tag in tags:
                if tag in VALID_ISSUE_TAGS:
                    tag_counts[tag] += 1

    mean_surprise = (
        round(sum(surprise_samples) / len(surprise_samples), 1)
        if surprise_samples
        else None
    )

    open_markets = 0
    total_events = 0
    try:
        m_count = await db.execute(
            select(func.count(FuturesMarket.id)).where(FuturesMarket.status == "open")
        )
        open_markets = int(m_count.scalar_one() or 0)
        e_count = await db.execute(select(func.count(Event.id)))
        total_events = int(e_count.scalar_one() or 0)
    except Exception:  # noqa: BLE001
        pass

    config = await load_config(db)
    helpers: list[dict[str, Any]] = []
    try:
        u_res = await db.execute(
            select(User)
            .where(User.access_level.in_(("labeler", "admin", "owner")))
            .order_by(User.id.asc())
        )
        users = list(u_res.scalars().all())
    except Exception:  # noqa: BLE001
        users = []

    for user in users:
        uid = int(user.id)
        level = str(getattr(user, "access_level", "labeler") or "labeler").lower()
        profile = await load_profile(db, uid, today_str=day)
        daily_counts = profile.get("daily_counts") or {}
        duels_7d = sum(
            int(v) for k, v in daily_counts.items() if k in week_days
        )
        checks_seen = int(profile.get("checks_seen", 0))
        checks_attentive = int(profile.get("checks_attentive", 0))
        attentiveness_pct = (
            round(100 * checks_attentive / checks_seen) if checks_seen > 0 else 100
        )
        helpers.append(
            {
                "user_id": uid,
                "display_name": (getattr(user, "display_name", None) or "").strip() or mask_email(user.email),
                "email_masked": mask_email(user.email),
                "access_level": level,
                "duels_today": int(profile.get("duels_today", 0)),
                "duels_7d": duels_7d,
                "duels_total": int(profile.get("duels_total", 0)),
                "attentiveness_pct": attentiveness_pct,
                "rate_cents": _rate_for_user(config, uid, level),
                "unpaid_balance_cents": int(profile.get("unpaid_balance_cents", 0)),
                "lifetime_paid_cents": int(profile.get("lifetime_paid_cents", 0)),
                "last_active_at": profile.get("last_active_at"),
                "payouts": list(profile.get("recent_payouts", []))[-5:],
            }
        )

    return {
        "impact": {
            "grades_by_surface": by_surface,
            "total_grades": sum(by_surface.values()),
            "duels_completed": by_surface.get(TASTE_ARENA_SURFACE, len(duel_rows)),
            "mean_surprise_pts": mean_surprise,
            "issue_tags": {tag: int(tag_counts.get(tag, 0)) for tag in sorted(VALID_ISSUE_TAGS)},
            "pipeline_counts": {
                "open_markets": open_markets,
                "tracked_events": total_events,
                "taste_arena_duels": by_surface.get(TASTE_ARENA_SURFACE, len(duel_rows)),
            },
        },
        "helpers": helpers,
    }


async def update_helper_rate(
    db: AsyncSession, *, helper_user_id: int, rate_cents: int
) -> dict[str, Any]:
    bounded = max(MIN_RATE_CENTS, min(MAX_RATE_CENTS, int(rate_cents)))
    async with _CONFIG_LOCK:
        for _attempt in range(_CAS_MAX_RETRIES):
            config, expected_gen = await load_config_with_generation(db)
            helper_rates = dict(config.get("helper_rates") or {})
            helper_rates[str(int(helper_user_id))] = bounded
            config["helper_rates"] = helper_rates
            now_dt = datetime.now(timezone.utc)
            envelope = DurableEnvelope.build(
                identity=CONFIG_IDENTITY,
                schema_version=CONFIG_SCHEMA_VERSION,
                payload=config,
                generated_at=now_dt,
                generation=_next_generation(expected_gen, now_dt),
                source="taste_arena",
            )
            res = await publish_cas_snapshot(
                db, envelope, expected_generation=expected_gen
            )
            if res["status"] == STATUS_CAS_MISS:
                continue
            if res["status"] not in PUBLISH_STATUS_DURABLE:
                logger.warning(
                    "taste_arena config CAS publish failed: %s",
                    _safe_log_value(res["status"]),
                )
                raise DurableWriteError("Could not persist Taste Arena configuration")
            return {
                "status": "ok",
                "user_id": int(helper_user_id),
                "rate_cents": bounded,
            }
        raise DurableWriteError("Concurrent configuration conflict; please retry")


async def mark_helper_paid(
    db: AsyncSession,
    *,
    helper_user_id: int,
    amount_cents: int,
    note: Optional[str],
    owner_user_id: int,
    idempotency_key: Optional[str] = None,
) -> dict[str, Any]:
    if amount_cents <= 0:
        raise ValueError("Payout amount must be positive")
    clean_idem_key = (idempotency_key or "").strip()[:80] or None
    day = today_pt_str()
    async with _get_user_lock(helper_user_id):
        for _attempt in range(_CAS_MAX_RETRIES):
            profile, expected_gen = await load_profile_with_generation(
                db, helper_user_id, today_str=day
            )
            unpaid = int(profile.get("unpaid_balance_cents", 0))
            lifetime = int(profile.get("lifetime_paid_cents", 0))
            payouts = list(profile.get("recent_payouts", []))
            if clean_idem_key:
                prior = next(
                    (
                        rec
                        for rec in payouts
                        if isinstance(rec, dict)
                        and rec.get("idempotency_key") == clean_idem_key
                    ),
                    None,
                )
                if prior is not None:
                    return {
                        "status": "ok",
                        "user_id": int(helper_user_id),
                        "paid_cents": int(prior.get("amount_cents", 0)),
                        "unpaid_balance_cents": unpaid,
                        "lifetime_paid_cents": lifetime,
                        "payout": prior,
                        "idempotent_replay": True,
                    }
            if unpaid <= 0:
                raise ValueError("No unpaid balance to mark paid")
            if int(amount_cents) > unpaid:
                raise ValueError("Payout amount exceeds unpaid balance")
            paid_cents = int(amount_cents)
            new_unpaid = unpaid - paid_cents
            new_lifetime = lifetime + paid_cents
            now_dt = datetime.now(timezone.utc)
            record: dict[str, Any] = {
                "at": now_dt.isoformat(),
                "amount_cents": paid_cents,
                "note": (note or "").strip()[:120] or "Recorded payout",
                "recorded_by": int(owner_user_id),
            }
            if clean_idem_key:
                record["idempotency_key"] = clean_idem_key
            payouts.append(record)
            profile["unpaid_balance_cents"] = new_unpaid
            profile["lifetime_paid_cents"] = new_lifetime
            profile["recent_payouts"] = payouts[-_MAX_PAYOUT_IDEM_KEYS:]
            envelope = DurableEnvelope.build(
                identity=profile_identity(helper_user_id),
                schema_version=PROFILE_SCHEMA_VERSION,
                payload=profile,
                generated_at=now_dt,
                generation=_next_generation(expected_gen, now_dt),
                source="taste_arena",
            )
            res = await publish_cas_snapshot(
                db, envelope, expected_generation=expected_gen
            )
            if res["status"] == STATUS_CAS_MISS:
                continue
            if res["status"] not in PUBLISH_STATUS_DURABLE:
                logger.warning(
                    "taste_arena mark_helper_paid publish failed for user %d: %s",
                    int(helper_user_id),
                    _safe_log_value(res["status"]),
                )
                raise DurableWriteError("Could not persist payout record")
            return {
                "status": "ok",
                "user_id": int(helper_user_id),
                "paid_cents": paid_cents,
                "unpaid_balance_cents": new_unpaid,
                "lifetime_paid_cents": new_lifetime,
                "payout": record,
                "idempotent_replay": False,
            }
        raise DurableWriteError("Concurrent payout conflict; please retry")
