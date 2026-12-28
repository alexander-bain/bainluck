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
import re
import secrets
import unicodedata
from collections import Counter, OrderedDict
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import case, func, select, tuple_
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
from app.utils.fun_label_batch import (
    FUN_SINGLES,
    fun_item_key,
    fun_manifest,
    fun_reserved,
)
from app.utils.ranking_grade_card import build_ranking_grade, snapshot_card_or_marker

logger = logging.getLogger(__name__)

_CAS_MAX_RETRIES = 4
_MAX_SERVED_DUELS = 20
_MAX_OFFERED_CARD_IDS = 5000
_MAX_OFFERED_TITLE_KEYS = 5000
_MAX_PAYOUT_IDEM_KEYS = 200
_STOP_PLACEHOLDER_CARD: dict[str, Any] = {
    "id": 0,
    "title": "",
    "category": "",
    "date_line": "",
    "kind": "binary",
    "options": [],
}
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
        "unpaid_arena_items": 0,
        "lifetime_paid_cents": 0,
        "extra_credited_items": 0,
        "legacy_label_paid_cents": 0,
        "settled_grade_keys": [],
        "booked_extra_rates": {},
        "free_grade_keys": [],
        "paid_grade_keys": [],
        "settled_label_work_ids": [],
        "arena_settled_label_cents": 0,
        "arena_partial_label_by_key": {},
        "arena_partial_label_items": {},
        "last_active_at": None,
        "mood": "curious",
        "last_quip": "Two cards, zero spoilers. Guess first, judge second.",
        "recent_payouts": [],
        "checks_seen": 0,
        "checks_attentive": 0,
        "check_duel_ids": [],
        "served_duels": {},
        "served_duel_order": [],
        "seen_card_ids": [],
        "offered_card_ids": [],
        "offered_title_keys": [],
        "offered_draft_keys": [],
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
    if not isinstance(base["settled_grade_keys"], list):
        base["settled_grade_keys"] = []
    if not isinstance(base["booked_extra_rates"], dict):
        base["booked_extra_rates"] = {}
    if not isinstance(base["free_grade_keys"], list):
        base["free_grade_keys"] = []
    if not isinstance(base["paid_grade_keys"], list):
        base["paid_grade_keys"] = []
    if not isinstance(base["settled_label_work_ids"], list):
        base["settled_label_work_ids"] = []
    if not isinstance(base["arena_partial_label_by_key"], dict):
        base["arena_partial_label_by_key"] = {}
    if not isinstance(base["arena_partial_label_items"], dict):
        base["arena_partial_label_items"] = {}
    if not isinstance(base["check_duel_ids"], list):
        base["check_duel_ids"] = []
    if not isinstance(base["served_duels"], dict):
        base["served_duels"] = {}
    if not isinstance(base["served_duel_order"], list):
        base["served_duel_order"] = []
    if not isinstance(base["seen_card_ids"], list):
        base["seen_card_ids"] = []
    if not isinstance(base["offered_card_ids"], list):
        base["offered_card_ids"] = []
    else:
        norm_offered: list[int] = []
        seen_offered_ints: set[int] = set()
        for raw_id in base["offered_card_ids"]:
            if isinstance(raw_id, bool):
                continue
            try:
                oid = int(raw_id)
            except (TypeError, ValueError):
                continue
            if oid > 0 and oid not in seen_offered_ints:
                norm_offered.append(oid)
                seen_offered_ints.add(oid)
        base["offered_card_ids"] = norm_offered[-_MAX_OFFERED_CARD_IDS:]
    if not isinstance(base["offered_title_keys"], list):
        base["offered_title_keys"] = []
    else:
        norm_titles: list[str] = []
        seen_title_set: set[str] = set()
        for raw_t in base["offered_title_keys"]:
            tk = _normalize_arena_title_key(raw_t)
            if tk and tk not in seen_title_set:
                norm_titles.append(tk)
                seen_title_set.add(tk)
        base["offered_title_keys"] = norm_titles[-_MAX_OFFERED_TITLE_KEYS:]
    if not isinstance(base["offered_draft_keys"], list):
        base["offered_draft_keys"] = []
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
            raw_rate = int(rates[key])
            if raw_rate == 0:
                return 0
            return max(MIN_RATE_CENTS, min(MAX_RATE_CENTS, raw_rate))
        except (TypeError, ValueError):
            pass
    norm_level = str(level or "").strip().lower()
    if norm_level in ("labeler", "admin"):
        return max(
            MIN_RATE_CENTS,
            min(MAX_RATE_CENTS, int(config.get("default_rate_cents", DEFAULT_HELPER_RATE_CENTS))),
        )
    if norm_level == "owner":
        return max(
            MIN_RATE_CENTS,
            min(MAX_RATE_CENTS, int(config.get("owner_rate_cents", DEFAULT_OWNER_RATE_CENTS))),
        )
    # Non-helper roles (friend, reader, etc.) default to $0 unless explicitly overridden.
    return 0


def _fallback_earned_rate_for_user(
    config: dict[str, Any], user_id: int, level: str
) -> Optional[int]:
    """Default rate for already-earned billable work when a helper is removed to ``reader``."""
    rates = config.get("helper_rates") if isinstance(config.get("helper_rates"), dict) else {}
    if str(int(user_id)) in rates:
        return None
    norm_level = str(level or "").strip().lower()
    if norm_level in ("labeler", "admin", "owner"):
        return None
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
    from app.services import helper_payouts

    day = today_pt_str()
    profile = await load_profile(db, user_id, today_str=day)
    config = await load_config(db)
    rate_cents = _rate_for_user(config, user_id, level)
    wallet = format_wallet(profile, rate_cents=rate_cents)
    if int(user_id) > 0 and level != "owner":
        raw_free = {str(k) for k in (profile.get("free_grade_keys") or []) if k}
        raw_paid = {str(k) for k in (profile.get("paid_grade_keys") or []) if k} | {
            str(k) for k in (profile.get("booked_extra_rates") or {}).keys() if k
        }
        work_by_uid = await helper_payouts.load_work_summaries(
            db,
            user_ids=[int(user_id)],
            user_levels={int(user_id): str(level or "reader").lower()},
            free_grade_keys_by_uid={int(user_id): raw_free} if raw_free else None,
            paid_grade_keys_by_uid={int(user_id): raw_paid} if raw_paid else None,
            today_pt_iso=day,
        )
        label_state = await helper_payouts.load_label_inbox_settlement_state(db, int(user_id))
        balance = helper_payouts.compute_unified_balance(
            profile=profile,
            work=work_by_uid.get(int(user_id)) or {},
            rate_cents=rate_cents,
            label_state=label_state,
            earned_fallback_rate_cents=_fallback_earned_rate_for_user(config, int(user_id), level),
        )
        wallet["unpaid_balance_cents"] = balance["owed_cents"]
        wallet["lifetime_paid_cents"] = balance["lifetime_paid_cents"]
    last_turn = profile.get("last_turn")
    has_last = isinstance(last_turn, dict) and bool(last_turn.get("duel_id"))
    return {
        "user_id": int(user_id),
        "clover": format_clover_state(profile),
        "wallet": wallet,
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


_STAGED_ID_BASE = 800_000_000
_STAGED_ID_SPAN = 100_000_000
_MAX_SEEN_CARD_IDS = 600
_MAX_OFFERED_DRAFT_KEYS = 2000
# Chips are [10, 30, 50, 70, 90] (20 pts apart), so max error of the nearest chip is 10 pts.
SPOT_ON_PTS = 10
_WAVE_BATCH_RE = re.compile(r"-w(\d+)(b)?-", re.IGNORECASE)

_CUMULATIVE_TITLE_RE = re.compile(
    r"^\s*(?:when\s+will|by\s+when|how\s+soon)\b",
    re.IGNORECASE,
)
_CUMULATIVE_OUTCOME_RE = re.compile(
    r"^\s*(?:before|by|prior\s+to|on\s+or\s+before|no\s+later\s+than|through|above|over|"
    r"at\s+least|more\s+than|under|below|at\s+most|less\s+than|fewer\s+than)\b|"
    r"^\s*[<>≥≤]=?\s*\$?\d|^\s*\$?\d[\d,.]*\+",
    re.IGNORECASE,
)

_GAME_MATCHUP_TITLE_RE = re.compile(
    r"(?:\bvs\.?\b|\sv\.?\s|\s@\s|\b1st\s+half\b|\b2nd\s+half\b|\bfirst\s+half\b|\bsecond\s+half\b|"
    r"\brace\s+to\s+\d+\b|\bspread\b|\bmoneyline\b|\bover/under\b|\bo/u\b|\btotal\s+points\b|"
    r"\bmargin\s+of\s+victory\b|\bpoint\s+spread\b|\bfirst\s+to\s+score\b|\bexact\s+score\b)",
    re.IGNORECASE,
)
_PROP_OUTCOME_RE = re.compile(
    r"(?:\bo/u\b|\bover/under\b|\bover\s+\d|\bunder\s+\d|\bpoints\s+o/u\b|\brebounds\s+o/u\b|"
    r"\bassists\s+o/u\b|\b3-pointers\b|\bthree-pointers\b|\bthrees\s+made\b|\bstrikeouts\b|"
    r"\brushing\s+yards\b|\bpassing\s+yards\b|\breceiving\s+yards\b|\btouchdowns?\s+o/u\b|"
    r"\bshots\s+on\s+goal\b|\bsaves\s+o/u\b|\bhome\s+runs?\s+o/u\b)",
    re.IGNORECASE,
)
_ARENA_JUNK_TITLE_RE = re.compile(
    r"(?:\b(bitcoin|btc|ethereum|eth|solana|sol|xrp|ripple|dogecoin|doge|sui|cardano|ada|bnb|"
    r"avax|polkadot|chainlink|litecoin|memecoin|altcoin|stablecoin|tether|usdc|crypto|token\s+launch|"
    r"\bfdv\b|airdrop|market\s+cap\s+above)\b|"
    r"\b(stock\s+price|share\s+price|close\s+above|close\s+below|week\s+of\s+|hit\s*\(high\)|"
    r"hit\s*\(low\)|spot\s+silver|spot\s+gold|crude\s+oil|natural\s+gas|wti|brent|s&p\s*500\s+(above|below|close)|"
    r"nasdaq\s+(above|below|close)|dow\s+jones\s+(above|below|close)|eur/usd|usd/jpy|treasury\s+yield)\b|"
    r"\b(esports?|e-sports?|league\s+of\s+legends|valorant|cs2|cs:go|counter-strike|dota\s*2?|lck|lpl|lcs)\b|"
    r"\b(darts|pdc\s+world|europa\s+league|conference\s+league|premier\s+league|la\s+liga|serie\s+a|"
    r"bundesliga|ligue\s+1|champions\s+league|efl\s+cup|mls\s+cup)\b|"
    r"\b(mayor\s+of|mayoral|governor\s+of|gubernatorial|city\s+council|school\s+board|ballot\s+measure|"
    r"state\s+senate|state\s+house|district\s+attorney|ca-\d+|ny-\d+|tx-\d+|fl-\d+|pa-\d+|oh-\d+|"
    r"ga-\d+|nc-\d+|va-\d+|il-\d+|mi-\d+|az-\d+|nv-\d+|wi-\d+|mn-\d+|co-\d+|wa-\d+)\b|"
    r"\b(high\s+temp(?:erature)?|low\s+temp(?:erature)?|temperature\s+of\s+\d+|degrees?\s*[cf]\b|\d+\s*°[cf])\b|"
    r"\b(?:french|france|uk|britain|british|german|germany|italian|italy|spanish|spain|canadian|canada|"
    r"australian|australia|brazilian|brazil|mexican|mexico|argentine|argentina|japanese|japan|"
    r"south\s+korean|korean|indian|india|turkish|turkey|polish|poland|hungarian|hungary|romanian|romania|"
    r"dutch|netherlands|taiwanese|taiwan|venezuelan|venezuela|colombian|colombia|chilean|chile|"
    r"peruvian|peru|philippine|thai|irish|scottish)\b.*"
    r"\b(?:presidential|election|prime\s+minister|chancellor|parliament|parliamentary|coalition|"
    r"mayor|governor|premier|referendum|party\s+leader)\b|"
    r"\b(?:prime\s+minister|chancellor|premier)\s+of\b|"
    r"\bbetween\s+\$?\d[\d,]*\s+and\s+\$?\d[\d,]*\b)",
    re.IGNORECASE,
)


def _is_prop_outcome_label(label: str) -> bool:
    return bool(_PROP_OUTCOME_RE.search(label or ""))


def _is_disallowed_arena_market_title(title: str, category: str = "") -> bool:
    text = f"{title or ''}".strip()
    if not text or len(text) < 10:
        return True
    cat_low = (category or "").strip().lower()
    if cat_low in ("crypto", "esports", "soccer"):
        return True
    if _GAME_MATCHUP_TITLE_RE.search(text):
        return True
    if _CUMULATIVE_TITLE_RE.search(text):
        return True
    if _ARENA_JUNK_TITLE_RE.search(text):
        return True
    return False


def _draft_card_id(batch_id: str, item_key: str) -> int:
    digest = hashlib.sha256(f"{batch_id}:{item_key}".encode("utf-8")).digest()
    return _STAGED_ID_BASE + (int.from_bytes(digest[:8], "big") % _STAGED_ID_SPAN)


def _extract_wave_rank(batch_id: str) -> Optional[tuple[int, int]]:
    match = _WAVE_BATCH_RE.search(batch_id or "")
    if match is None:
        return None
    return (int(match.group(1)), 1 if match.group(2) else 0)


def _draft_item_to_duel_card(
    batch_id: str, item: dict[str, Any]
) -> Optional[dict[str, Any]]:
    card = item.get("card") if isinstance(item.get("card"), dict) else None
    if not card:
        return None
    item_key = str(item.get("item_key") or "").strip()
    if not item_key:
        return None
    raw_headline = str(card.get("headline") or "").strip()
    raw_title = str(card.get("title") or "").strip()
    raw_subtitle = str(card.get("subtitle") or "").strip()
    if raw_headline:
        title = raw_headline
        subtitle = raw_title or raw_subtitle or None
    else:
        title = raw_title
        subtitle = raw_subtitle or None
    if not title:
        return None
    raw_rows = list(card.get("preview_rows") or [])
    if len(raw_rows) > 12:
        return None
    options: list[dict[str, Any]] = []
    for idx, row in enumerate(raw_rows):
        if not isinstance(row, dict):
            return None
        label = str(row.get("label") or "").strip()
        if not label:
            return None
        pct_val: Optional[int] = None
        if isinstance(row.get("percent"), (int, float)):
            pct_val = max(1, min(99, int(round(row["percent"]))))
        else:
            dv = str(row.get("display_value") or "").strip().replace("%", "")
            if dv.startswith("<"):
                pct_val = 1
            elif dv.startswith(">"):
                pct_val = 99
            elif dv.isdigit():
                pct_val = max(1, min(99, int(dv)))
        if pct_val is None:
            return None
        options.append(
            {
                "index": idx,
                "id": f"opt_{idx}",
                "label": label[:240],
                "pct": pct_val,
            }
        )
    if len(options) < 2:
        return None
    # Treat as binary ONLY for actual Yes/No pairs; preserve named 2-option labels
    # verbatim even when the upstream draft sets layout="binary".
    is_yes_no_pair = len(options) == 2 and {o["label"].lower() for o in options} == {"yes", "no"}
    if is_yes_no_pair:
        yes_opt = next((o for o in options if o["label"].lower() == "yes"), options[0])
        no_opt = next((o for o in options if o is not yes_opt), options[1])
        options = [
            {"index": 0, "id": "yes", "label": "Yes", "pct": int(yes_opt["pct"])},
            {"index": 1, "id": "no", "label": "No", "pct": int(no_opt["pct"])},
        ]
        kind = "binary"
    else:
        kind = "multi"
    category = str(card.get("category") or "Discover").strip()[:60]
    date_line = str(card.get("date_line") or "Open market").strip()[:80]
    footer_note = str(card.get("footer_note") or "").strip()[:600] or None
    record: dict[str, Any] = {
        "id": _draft_card_id(batch_id, item_key),
        "title": title[:500],
        "category": category,
        "date_line": date_line,
        "kind": kind,
        "options": options,
        "footer_note": footer_note,
        "draft_batch_id": batch_id,
        "draft_item_key": item_key,
    }
    if subtitle:
        record["subtitle"] = subtitle[:700]
    return record


def _build_card_record_from_market(
    market: FuturesMarket,
    outcomes: list[FuturesOutcome],
    *,
    enforce_quality: bool = True,
) -> Optional[dict[str, Any]]:
    if not outcomes:
        return None
    normalized_names: list[str] = []
    for outcome in outcomes:
        name = (outcome.name or "").strip()
        if not name:
            return None
        if enforce_quality and _is_prop_outcome_label(name):
            return None
        normalized_names.append(name.lower())

    has_yes_no = any(n in ("yes", "no") for n in normalized_names)
    has_named = any(n not in ("yes", "no") for n in normalized_names)
    if has_yes_no and has_named:
        return None

    if has_yes_no and not has_named:
        if len(outcomes) > 2 or len(set(normalized_names)) != len(normalized_names):
            return None
        valid_yn: dict[str, tuple[float, int]] = {}
        for outcome, side in zip(outcomes, normalized_names):
            prob = outcome.current_probability
            if prob is None:
                continue
            try:
                fprob = float(prob)
            except (TypeError, ValueError):
                return None
            if fprob <= 0.0 or fprob >= 1.0:
                return None
            valid_yn[side] = (fprob, max(1, min(99, round(fprob * 100))))
        if not valid_yn:
            return None
        if len(valid_yn) == 2:
            if set(valid_yn) != {"yes", "no"}:
                return None
            yes_fprob, yes_pct = valid_yn["yes"]
            no_fprob, no_pct = valid_yn["no"]
            if enforce_quality and not (0.80 <= (yes_fprob + no_fprob) <= 1.20):
                return None
        else:
            side, (_fprob, side_pct) = next(iter(valid_yn.items()))
            if side == "yes":
                yes_pct = side_pct
                no_pct = max(1, min(99, 100 - yes_pct))
            else:
                no_pct = side_pct
                yes_pct = max(1, min(99, 100 - no_pct))
        if enforce_quality and not (8 <= yes_pct <= 92):
            return None
        options = [
            {"index": 0, "id": "yes", "label": "Yes", "pct": yes_pct},
            {"index": 1, "id": "no", "label": "No", "pct": no_pct},
        ]
        kind = "binary"
    else:
        # Named-contestant / multi-choice branch: never fabricate Yes/No.
        if len(outcomes) < 2:
            return None
        valid: list[tuple[str, int, str]] = []
        total_fprob = 0.0
        for idx, outcome in enumerate(outcomes):
            name = (outcome.name or "").strip()
            prob = outcome.current_probability
            if prob is None:
                return None
            try:
                fprob = float(prob)
            except (TypeError, ValueError):
                return None
            if fprob < 0.0 or fprob >= 1.0:
                return None
            if fprob == 0.0:
                # Eliminated 0% entrant is excluded from display if >=2 active remain.
                continue
            total_fprob += fprob
            pct = max(1, min(99, round(fprob * 100)))
            raw_oid = getattr(outcome, "id", None)
            opt_id = f"out_{int(raw_oid)}" if raw_oid is not None else f"opt_{idx}"
            valid.append((name, pct, opt_id))
        if len(valid) < 2:
            return None
        valid.sort(key=lambda item: item[1], reverse=True)
        if enforce_quality:
            if sum(1 for name, _, _ in valid if _CUMULATIVE_OUTCOME_RE.search(name)) >= 2:
                return None
            if len(valid) == 2 and not (0.80 <= total_fprob <= 1.20):
                return None
            if len(valid) >= 3 and not (0.45 <= total_fprob <= 1.45):
                return None
            if not (10 <= valid[0][1] <= 88):
                return None
        top = valid[:4]
        options = [
            {"index": i, "id": oid, "label": name[:160], "pct": pct}
            for i, (name, pct, oid) in enumerate(top)
        ]
        kind = "multi"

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
    payload: dict[str, Any] = {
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
    subtitle = str(card.get("subtitle") or "").strip()
    if subtitle:
        payload["subtitle"] = subtitle
    return payload


async def _load_staged_draft_cards(
    db: AsyncSession,
    *,
    user_id: int,
    level: str,
    seen_ids: set[int],
    prior_offered_draft_keys: set[str],
    eligibility_known: bool = True,
    target_card_id: Optional[int] = None,
    raise_on_error: bool = False,
) -> tuple[list[dict[str, Any]], Optional[dict[str, Any]]]:
    """Deal curated wave-matched draft cards strictly scoped to the designated owner.

    Fails closed (returns ``([], None)``) whenever eligibility is unknown, the
    caller is not the designated owner, or any snapshot/grade check fails. When
    ``raise_on_error`` is True, transient/non-missing read failures raise
    ``DurableWriteError`` so callers return a retryable HTTP 503 instead of
    falling through to Practice or declaring the pool empty.
    """
    if not eligibility_known:
        if raise_on_error:
            raise DurableWriteError(
                "Taste Arena grading history is temporarily unavailable"
            )
        return [], None
    if str(level or "").strip().lower() != "owner":
        return [], None
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return [], None
    if uid <= 0:
        return [], None

    try:
        from app.services import private_card_drafts as drafts_svc

        if not drafts_svc.designated(uid):
            return [], None

        batches_identity = drafts_svc._identity(uid)
        batches_res = await read_snapshot(
            db,
            batches_identity,
            expected_version=drafts_svc.VERSION,
            max_age_s=float("inf"),
        )
        if batches_res.missing:
            return [], None
        if (
            not batches_res.ok
            or batches_res.envelope is None
            or batches_res.envelope.identity != batches_identity
            or not isinstance(batches_res.envelope.payload, dict)
        ):
            if raise_on_error:
                raise DurableWriteError(
                    "Taste Arena staged draft store is temporarily unavailable"
                )
            return [], None
        batches = batches_res.envelope.payload
        if not batches:
            return [], None

        archive_identity = drafts_svc._archive_identity(uid)
        arch_res = await read_snapshot(
            db,
            archive_identity,
            expected_version=drafts_svc.ARCHIVE_VERSION,
            max_age_s=float("inf"),
        )
        if arch_res.missing:
            archived_keys: set[str] = set()
        elif (
            arch_res.ok
            and arch_res.envelope is not None
            and arch_res.envelope.identity == archive_identity
            and isinstance(arch_res.envelope.payload, dict)
            and isinstance(arch_res.envelope.payload.get("archived"), dict)
        ):
            archived_keys = {str(k) for k in arch_res.envelope.payload["archived"]}
        else:
            if raise_on_error:
                raise DurableWriteError(
                    "Taste Arena draft archive store is temporarily unavailable"
                )
            return [], None

        wave_ranks: dict[str, tuple[int, int]] = {}
        for raw_bid, raw_items in batches.items():
            bid = str(raw_bid)
            if bid in archived_keys or not isinstance(raw_items, list):
                continue
            wr = _extract_wave_rank(bid)
            if wr is None or wr[0] < 8:
                continue
            wave_ranks[bid] = wr

        if not wave_ranks:
            return [], None

        active_batch_ids = sorted(wave_ranks)

        if target_card_id is not None:
            for bid in active_batch_ids:
                for raw_item in batches[bid]:
                    if not isinstance(raw_item, dict):
                        continue
                    converted = _draft_item_to_duel_card(bid, raw_item)
                    if converted is not None and int(converted["id"]) == int(target_card_id):
                        return [converted], None
            return [], None

        max_wave = max(wave_ranks.values())
        eligible_batches = [bid for bid in active_batch_ids if wave_ranks[bid] == max_wave]
        # Prefer combos before discover within the active wave for maximum play-first delight.
        eligible_batches.sort(key=lambda b: (0 if "combo" in b.lower() else 1, b))

        # Fail-closed per-grader grade & prior-offer checks (no swallowed exceptions).
        # Separate uid's SAVED answers strictly from withheld/unattributed exclusions
        # so withheld or unanswered-offered cards never inflate answered_cards.
        draft_answered_by_uid: dict[str, set[str]] = {b: set() for b in eligible_batches}
        draft_withheld_by_batch: dict[str, set[str]] = {b: set() for b in eligible_batches}
        owner_grader_tag = f"user:{uid}"
        g_res = await db.execute(
            select(RankingGrade.slate_id, RankingGrade.item_key, RankingGrade.grader).where(
                RankingGrade.surface == drafts_svc.SURFACE,
                RankingGrade.slate_id.in_(eligible_batches),
            )
        )
        for slate_id, item_key, grader in g_res.all():
            sb = str(slate_id or "")
            ik = str(item_key or "").strip()
            if sb not in draft_answered_by_uid or not ik:
                continue
            grader_str = str(grader or "").strip()
            if grader_str == owner_grader_tag:
                draft_answered_by_uid[sb].add(ik)
            elif not grader_str or not grader_str.startswith("user:"):
                draft_withheld_by_batch[sb].add(ik)

        arena_answered_by_uid_ids: set[int] = set()
        arena_answered_by_uid_draft_keys: set[str] = set()
        arena_withheld_ids: set[int] = set()
        arena_withheld_draft_keys: set[str] = set()
        a_res = await db.execute(
            select(RankingGrade.item_key, RankingGrade.served_card_json).where(
                RankingGrade.surface == TASTE_ARENA_SURFACE
            )
        )
        for item_key, served in a_res.all():
            bucket_ids: Optional[set[int]] = None
            bucket_keys: Optional[set[str]] = None
            if not isinstance(served, dict) or served.get("user_id") is None:
                bucket_ids = arena_withheld_ids
                bucket_keys = arena_withheld_draft_keys
            else:
                try:
                    if int(served["user_id"]) == uid:
                        bucket_ids = arena_answered_by_uid_ids
                        bucket_keys = arena_answered_by_uid_draft_keys
                except (TypeError, ValueError):
                    bucket_ids = arena_withheld_ids
                    bucket_keys = arena_withheld_draft_keys
            if bucket_ids is None or bucket_keys is None:
                continue
            if item_key:
                for part in str(item_key).split(":"):
                    if part.isdigit():
                        bucket_ids.add(int(part))
            if isinstance(served, dict):
                for cid_key in ("card_a_id", "card_b_id"):
                    raw_cid = served.get(cid_key)
                    if isinstance(raw_cid, int) or (isinstance(raw_cid, str) and raw_cid.isdigit()):
                        bucket_ids.add(int(raw_cid))
                for b_key, k_key in (
                    ("draft_batch_a", "draft_key_a"),
                    ("draft_batch_b", "draft_key_b"),
                ):
                    b_val = str(served.get(b_key) or "").strip()
                    k_val = str(served.get(k_key) or "").strip()
                    if b_val and k_val:
                        bucket_keys.add(f"{b_val}:{k_val}")

        all_by_batch: dict[str, list[dict[str, Any]]] = {}
        unseen_by_batch: dict[str, list[dict[str, Any]]] = {}
        answered_cards = 0
        offered_unanswered_cards = 0
        for bid in eligible_batches:
            valid_cards: list[dict[str, Any]] = []
            unseen_cards: list[dict[str, Any]] = []
            for raw_item in batches[bid]:
                if not isinstance(raw_item, dict):
                    continue
                converted = _draft_item_to_duel_card(bid, raw_item)
                if converted is None:
                    continue
                valid_cards.append(converted)
                ik = str(converted["draft_item_key"])
                cid = int(converted["id"])
                pair_key = f"{bid}:{ik}"
                is_answered = (
                    ik in draft_answered_by_uid[bid]
                    or pair_key in arena_answered_by_uid_draft_keys
                    or cid in arena_answered_by_uid_ids
                )
                if is_answered:
                    answered_cards += 1
                    continue
                is_offered_or_withheld = (
                    ik in draft_withheld_by_batch[bid]
                    or pair_key in prior_offered_draft_keys
                    or pair_key in arena_withheld_draft_keys
                    or cid in seen_ids
                    or cid in arena_withheld_ids
                )
                if is_offered_or_withheld:
                    offered_unanswered_cards += 1
                    continue
                unseen_cards.append(converted)
            all_by_batch[bid] = valid_cards
            unseen_by_batch[bid] = unseen_cards

        total_cards = sum(len(v) for v in all_by_batch.values())
        if total_cards == 0:
            return [], None

        wave_label = f"Wave {max_wave[0]}{'B' if max_wave[1] else ''}"
        remaining_cards = 0
        unpaired_cards = 0
        for unseen in unseen_by_batch.values():
            bins = sum(1 for c in unseen if c.get("kind") == "binary")
            multis = len(unseen) - bins
            pairable_in_batch = (bins if bins >= 2 else 0) + (multis if multis >= 2 else 0)
            remaining_cards += pairable_in_batch
            unpaired_cards += len(unseen) - pairable_in_batch

        all_answered = total_cards > 0 and answered_cards == total_cards

        for bid in eligible_batches:
            unseen = unseen_by_batch[bid]
            if _has_same_kind_pair(unseen):
                kind_label = "Combos" if "combo" in bid.lower() else "Discover"
                return unseen, {
                    "mode": "staged_wave",
                    "wave_label": wave_label,
                    "batch_id": bid,
                    "batch_label": f"{wave_label} · {kind_label}",
                    "completed_cards": answered_cards,
                    "answered_cards": answered_cards,
                    "offered_unanswered_cards": offered_unanswered_cards,
                    "unpaired_cards": unpaired_cards,
                    "total_cards": total_cards,
                    "remaining_cards": remaining_cards,
                    "all_answered": False,
                    "no_pairs_available": False,
                    "wave_complete": False,
                }

        if all_answered:
            return [], {
                "mode": "wave_complete",
                "wave_label": wave_label,
                "batch_id": None,
                "batch_label": f"{wave_label} Complete",
                "completed_cards": total_cards,
                "answered_cards": total_cards,
                "offered_unanswered_cards": 0,
                "unpaired_cards": 0,
                "total_cards": total_cards,
                "remaining_cards": 0,
                "all_answered": True,
                "no_pairs_available": False,
                "wave_complete": True,
            }

        return [], {
            "mode": "no_pairs_left",
            "wave_label": wave_label,
            "batch_id": None,
            "batch_label": f"{wave_label} · No pairs left",
            "completed_cards": answered_cards,
            "answered_cards": answered_cards,
            "offered_unanswered_cards": offered_unanswered_cards,
            "unpaired_cards": unpaired_cards,
            "total_cards": total_cards,
            "remaining_cards": 0,
            "all_answered": False,
            "no_pairs_available": True,
            "wave_complete": False,
        }
    except DurableWriteError:
        if raise_on_error:
            raise
        return [], None
    except Exception as exc:  # noqa: BLE001 — fail closed on any unknown eligibility error
        logger.debug("taste_arena staged draft load skipped: %s", type(exc).__name__)
        if raise_on_error:
            raise DurableWriteError(
                "Taste Arena staged wave history is temporarily unavailable"
            ) from exc
        return [], None


def _normalize_arena_title_key(title: Any) -> str:
    """Canonical wording key so punctuation/ampersand variants collapse across venues."""
    text = unicodedata.normalize("NFKC", str(title or "")).lower()
    text = text.replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def _append_offered_title_keys(profile: dict[str, Any], titles: list[Any]) -> None:
    keys: list[str] = []
    seen: set[str] = set()
    for raw in profile.get("offered_title_keys") or []:
        tk = _normalize_arena_title_key(raw)
        if tk and tk not in seen:
            keys.append(tk)
            seen.add(tk)
    for title in titles:
        tk = _normalize_arena_title_key(title)
        if tk and tk not in seen:
            keys.append(tk)
            seen.add(tk)
    profile["offered_title_keys"] = keys[-_MAX_OFFERED_TITLE_KEYS:]


async def _load_live_candidate_cards(
    db: AsyncSession,
    *,
    exclude_ids: set[int],
    seen_title_keys: Optional[set[str]] = None,
    raise_on_error: bool = False,
) -> list[dict[str, Any]]:
    page_size = 250
    max_pages = 40
    try:
        tier_priority = case((FuturesMarket.market_tier <= 3, 0), else_=1)
        base_stmt = (
            select(FuturesMarket)
            .where(FuturesMarket.status == "open", FuturesMarket.event_id.is_(None))
            .order_by(
                tier_priority.asc(),
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.id.desc(),
            )
        )
        queried_raw_ids: set[int] = set()
        cards: list[dict[str, Any]] = []
        seen_batch_title_keys: set[str] = set(seen_title_keys or ())
        for page_idx in range(max_pages):
            offset = page_idx * page_size
            res = await db.execute(base_stmt.limit(page_size).offset(offset))
            markets = list(res.scalars().all())
            if not markets:
                break
            new_markets = [
                m
                for m in markets
                if getattr(m, "id", None) is not None and int(m.id) not in queried_raw_ids
            ]
            if not new_markets:
                # Prevents repeated scans on mock DBs that ignore OFFSET.
                break
            queried_raw_ids.update(int(m.id) for m in new_markets)
            clean_markets: list[FuturesMarket] = []
            for m in new_markets:
                mid = int(m.id)
                if mid in exclude_ids or mid in _FALLBACK_BY_ID:
                    continue
                if _is_disallowed_arena_market_title(m.name or "", _format_category(m)):
                    continue
                src = getattr(m, "source", None)
                ext = getattr(m, "external_id", None)
                if src and ext:
                    fk = fun_item_key((str(src).strip().lower(), str(ext).strip()))
                    if fun_reserved(FUN_SINGLES, fk):
                        continue
                tkey = _normalize_arena_title_key(m.name)
                if tkey and tkey in seen_batch_title_keys:
                    continue
                clean_markets.append(m)
            if clean_markets:
                market_ids = [int(m.id) for m in clean_markets]
                out_res = await db.execute(
                    select(FuturesOutcome).where(FuturesOutcome.market_id.in_(market_ids))
                )
                grouped: dict[int, list[FuturesOutcome]] = {}
                for outcome in out_res.scalars().all():
                    grouped.setdefault(int(outcome.market_id), []).append(outcome)
                for market in clean_markets:
                    mid = int(market.id)
                    if mid in exclude_ids or mid not in grouped:
                        continue
                    built = _build_card_record_from_market(
                        market, grouped[mid], enforce_quality=True
                    )
                    if not built or not built["title"]:
                        continue
                    tkey = _normalize_arena_title_key(built["title"])
                    if not tkey or tkey in seen_batch_title_keys:
                        continue
                    seen_batch_title_keys.add(tkey)
                    cards.append(built)
            if (_has_same_kind_pair(cards) and len(cards) >= 20) or len(markets) < page_size:
                break
        return cards
    except DurableWriteError:
        if raise_on_error:
            raise
        return []
    except Exception as exc:  # noqa: BLE001 — fall back cleanly if DB sparse/unavailable
        logger.debug("taste_arena live card query failed, using fallback deck: %s", exc)
        if raise_on_error:
            raise DurableWriteError(
                "Taste Arena market inventory is temporarily unavailable"
            ) from exc
        return []


def _has_same_kind_pair(cards: list[dict[str, Any]]) -> bool:
    """True when ``cards`` holds at least 2 binary OR at least 2 multi cards."""
    bins = sum(1 for c in cards if c.get("kind") == "binary")
    multis = len(cards) - bins
    return bins >= 2 or multis >= 2


def _pick_same_kind_pair(pool: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Prefer apples-to-apples duels (binary vs binary, or multi vs multi)."""
    if len(pool) < 2:
        raise ValueError("Need at least two compatible cards")
    binaries = [c for c in pool if c.get("kind") == "binary"]
    multis = [c for c in pool if c.get("kind") != "binary"]
    eligible_groups = [grp for grp in (binaries, multis) if len(grp) >= 2]
    if not eligible_groups:
        raise ValueError("Need at least two compatible cards")
    return random.sample(random.choice(eligible_groups), 2)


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


def _collect_draft_key_from_card(card: Any, target: set[str]) -> None:
    if not isinstance(card, dict):
        return
    bid = str(card.get("draft_batch_id") or "").strip()
    ik = str(card.get("draft_item_key") or "").strip()
    if bid and ik:
        target.add(f"{bid}:{ik}")


def _collect_card_id_from_card(card: Any, target: set[int]) -> None:
    if not isinstance(card, dict):
        return
    raw_cid = card.get("id")
    if isinstance(raw_cid, int) or (isinstance(raw_cid, str) and raw_cid.isdigit()):
        target.add(int(raw_cid))


def _practice_exhausted_stop_response() -> dict[str, Any]:
    return {
        "duel_id": f"stop_{secrets.token_hex(6)}",
        "card_a": deepcopy(_STOP_PLACEHOLDER_CARD),
        "card_b": deepcopy(_STOP_PLACEHOLDER_CARD),
        "deck": {
            "mode": "practice_exhausted",
            "wave_label": "Open Practice",
            "batch_id": None,
            "batch_label": "Open Practice · No eligible pairs left",
            "completed_cards": None,
            "answered_cards": None,
            "offered_unanswered_cards": None,
            "unpaired_cards": None,
            "total_cards": None,
            "remaining_cards": 0,
            "all_answered": False,
            "no_pairs_available": True,
            "wave_complete": False,
        },
    }


def _collect_title_key(value: Any, target: set[str]) -> None:
    if isinstance(value, str):
        tk = _normalize_arena_title_key(value)
        if tk:
            target.add(tk)


def _collect_market_ref_token(
    raw_val: Any,
    direct_ids: set[int],
    venue_ext_pairs: set[tuple[str, str]],
) -> None:
    if isinstance(raw_val, bool) or raw_val is None:
        return
    if isinstance(raw_val, int):
        if raw_val > 0:
            direct_ids.add(raw_val)
        return
    if isinstance(raw_val, (tuple, list)) and len(raw_val) == 2:
        venue = str(raw_val[0] or "").strip().lower()
        ext = str(raw_val[1] or "").strip()
        if venue and ext and venue in ("kalshi", "polymarket"):
            venue_ext_pairs.add((venue, ext))
        return
    raw_key = str(raw_val).strip()
    if not raw_key:
        return
    lower_key = raw_key.lower()
    if raw_key.isdigit():
        val = int(raw_key)
        if val > 0:
            direct_ids.add(val)
    elif lower_key.startswith("fun:kalshi:") or lower_key.startswith("fun:polymarket:"):
        parts = raw_key.split(":", 2)
        if len(parts) == 3 and parts[2].strip():
            venue_ext_pairs.add((parts[1].lower(), parts[2].strip()))
    elif lower_key.startswith("kalshi:") or lower_key.startswith("polymarket:"):
        parts = raw_key.split(":", 1)
        if len(parts) == 2 and parts[1].strip():
            venue_ext_pairs.add((parts[0].lower(), parts[1].strip()))
    elif (
        lower_key.startswith("mid:")
        or lower_key.startswith("fun:")
        or lower_key.startswith("market:")
    ):
        suffix = raw_key.split(":", 1)[1].strip()
        if suffix.isdigit():
            val = int(suffix)
            if val > 0:
                direct_ids.add(val)


def _extract_non_arena_grade_refs(
    item_key: Any,
    served: Any,
    direct_ids: set[int],
    venue_ext_pairs: set[tuple[str, str]],
    title_keys: set[str],
) -> None:
    """Extract Practice-only exclusion refs from non-Arena saved grades.

    Includes Fun-pair members nested at ``served["card"]["card_a"]`` /
    ``card_b`` strictly for Practice exclusion — never converts a pair grade
    into standalone single grades anywhere else.
    """
    _collect_market_ref_token(item_key, direct_ids, venue_ext_pairs)
    if not isinstance(served, dict):
        return
    card_node = served.get("card")
    containers: list[dict[str, Any]] = [served]
    if isinstance(card_node, dict):
        containers.append(card_node)
    for key in ("card_a", "card_b"):
        top_side = served.get(key)
        if isinstance(top_side, dict):
            containers.append(top_side)
        if isinstance(card_node, dict):
            nested_side = card_node.get(key)
            if isinstance(nested_side, dict):
                containers.append(nested_side)

    for node in containers:
        _collect_title_key(node.get("title"), title_keys)
        _collect_title_key(node.get("headline"), title_keys)
        raw_titles = node.get("titles")
        if isinstance(raw_titles, list):
            for t_item in raw_titles:
                _collect_title_key(t_item, title_keys)
        raw_mkeys = node.get("_market_keys")
        if isinstance(raw_mkeys, (list, tuple, set)):
            for mk in raw_mkeys:
                _collect_market_ref_token(mk, direct_ids, venue_ext_pairs)
        for ref_list_key in ("pair_members", "markets"):
            raw_refs = node.get(ref_list_key)
            if isinstance(raw_refs, (list, tuple, set)):
                for ref in raw_refs:
                    if isinstance(ref, dict):
                        r_src = str(ref.get("source") or ref.get("venue") or "").strip().lower()
                        r_ext = str(ref.get("external_id") or ref.get("ext") or "").strip()
                        if r_src in ("kalshi", "polymarket") and r_ext:
                            venue_ext_pairs.add((r_src, r_ext))
                    else:
                        _collect_market_ref_token(ref, direct_ids, venue_ext_pairs)
        node_src = str(node.get("source") or node.get("venue") or "").strip().lower()
        node_ext = str(node.get("external_id") or "").strip()
        if node_src in ("kalshi", "polymarket") and node_ext:
            venue_ext_pairs.add((node_src, node_ext))
        raw_mid = node.get("market_id")
        if not isinstance(raw_mid, bool) and (
            isinstance(raw_mid, int) or (isinstance(raw_mid, str) and raw_mid.strip().isdigit())
        ):
            direct_ids.add(int(raw_mid))
        members = node.get("member_market_ids")
        if isinstance(members, list):
            for m_id in members:
                if not isinstance(m_id, bool) and (
                    isinstance(m_id, int) or (isinstance(m_id, str) and m_id.strip().isdigit())
                ):
                    direct_ids.add(int(m_id))


async def _collect_non_arena_practice_exclusions(
    db: AsyncSession,
    *,
    user_id: int,
    excluded_ids: set[int],
    excluded_titles: set[str],
) -> set[tuple[str, str]]:
    """Collect per-grader non-Arena Practice exclusions including venue keys and Fun pairs.

    Strictly for Practice exclusion — never converts a pair judgment into single grades.
    """
    non_arena_res = await db.execute(
        select(RankingGrade.item_key, RankingGrade.served_card_json).where(
            RankingGrade.surface != TASTE_ARENA_SURFACE,
            RankingGrade.grader == f"user:{int(user_id)}",
        )
    )
    venue_ext_pairs: set[tuple[str, str]] = set()
    fun_pair_keys: list[str] = []
    for key, served in non_arena_res.all():
        raw_key = str(key or "").strip()
        if raw_key.startswith("fun-"):
            fun_pair_keys.append(raw_key)
        _extract_non_arena_grade_refs(
            key, served, excluded_ids, venue_ext_pairs, excluded_titles
        )
    if fun_pair_keys:
        # Resolve hashed Fun-pair keys back to stable (venue, external_id)
        # member identities strictly for Practice exclusion so venue title
        # refreshes never reopen a previously judged pair or its members.
        _singles, manifest_pairs = fun_manifest()
        pair_key_map = {
            fun_item_key(left, right): (left, right) for left, right in manifest_pairs
        }
        for fp_key in fun_pair_keys:
            matched_pair = pair_key_map.get(fp_key)
            if matched_pair is None:
                continue
            left, right = matched_pair
            venue_ext_pairs.add((str(left[0]).strip().lower(), str(left[1]).strip()))
            venue_ext_pairs.add((str(right[0]).strip().lower(), str(right[1]).strip()))
    if venue_ext_pairs:
        fm_res = await db.execute(
            select(FuturesMarket.id, FuturesMarket.name).where(
                tuple_(FuturesMarket.source, FuturesMarket.external_id).in_(
                    sorted(venue_ext_pairs)
                )
            )
        )
        for fm_id, fm_name in fm_res.all():
            if fm_id is not None:
                excluded_ids.add(int(fm_id))
            _collect_title_key(fm_name, excluded_titles)
    return venue_ext_pairs


def _normalize_offer_request_key(value: Optional[str]) -> Optional[str]:
    """Normalize an optional client request key for idempotent offer recovery."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        return None
    return text[:80]


def dealt_draft_keys(profile: dict[str, Any], batch_id: str) -> tuple[set[str], bool]:
    """Item keys of one draft set that this profile was ever dealt (#16355).

    The flag is False when the list has reached its limit, so an older deal may
    have dropped off the end.
    """
    offered = profile.get("offered_draft_keys")
    offered = offered if isinstance(offered, list) else []
    found = {str(k) for k in offered}
    served = profile.get("served_duels")
    for offer in served.values() if isinstance(served, dict) else ():
        if isinstance(offer, dict):
            _collect_draft_key_from_card(offer.get("card_a"), found)
            _collect_draft_key_from_card(offer.get("card_b"), found)
    last_turn = profile.get("last_turn")
    if isinstance(last_turn, dict):
        _collect_draft_key_from_card(last_turn.get("card_a_full"), found)
        _collect_draft_key_from_card(last_turn.get("card_b_full"), found)
    prefix = f"{batch_id}:"
    return (
        {k.removeprefix(prefix) for k in found if k.startswith(prefix)},
        len(offered) < _MAX_OFFERED_DRAFT_KEYS,
    )


async def _record_offer_first_shown(
    db: AsyncSession, *, user_id: int, card_a: dict[str, Any], card_b: dict[str, Any]
) -> None:
    """Stamp the first time each staged draft in an offer is shown (#16355).

    It is the inbox's own write-once record, so whichever place shows a card
    first sets the time, and offering the same pair again never moves it. If the
    record cannot be written the pair is not sent: a card shown with no time
    could later look as if it had been sealed before its first look. The offer
    is already saved, so asking again with the same key returns this pair.
    """
    keys_by_batch: dict[str, list[str]] = {}
    for card in (card_a, card_b):
        bid = str(card.get("draft_batch_id") or "").strip()
        ik = str(card.get("draft_item_key") or "").strip()
        if bid and ik:
            keys_by_batch.setdefault(bid, []).append(ik)
    if not keys_by_batch:
        return
    from app.services import private_card_drafts as drafts_svc

    try:
        for bid, keys in keys_by_batch.items():
            await drafts_svc._record_first_shown(
                db, int(user_id), bid, keys, in_arena=True
            )
    except Exception as exc:  # noqa: BLE001 — private detail stays out of the reply
        logger.warning("taste_arena first-shown write failed: %s", type(exc).__name__)
        raise DurableWriteError("Could not save Taste Arena duel offer") from exc


_WAVE_COUNT_KEYS = (
    "completed_cards",
    "answered_cards",
    "offered_unanswered_cards",
    "unpaired_cards",
    "total_cards",
    "remaining_cards",
)


async def _wave_counts_now(
    db: AsyncSession,
    *,
    user_id: int,
    level: str,
    profile: dict[str, Any],
    deck: dict[str, Any],
    pair_ids: set[int],
    pair_draft_keys: set[str],
) -> dict[str, Any]:
    """The wave's progress today, for a pair dealt earlier that comes back (#16313).

    Cards answered elsewhere since then are counted. The pair itself counts as
    open, as it did when it was dealt. Empty when the wave cannot be read or has
    moved on, and the pair then keeps the counts it was dealt with.
    """
    seen_ids = {
        int(raw)
        for name in ("seen_card_ids", "offered_card_ids")
        for raw in profile.get(name) or []
        if str(raw).isdigit()
    }
    offered = {str(key) for key in profile.get("offered_draft_keys") or []}
    _cards, now = await _load_staged_draft_cards(
        db,
        user_id=user_id,
        level=level,
        seen_ids=seen_ids - pair_ids,
        prior_offered_draft_keys=offered - pair_draft_keys,
    )
    if now is None or now.get("wave_label") != deck.get("wave_label"):
        return {}
    return {key: now[key] for key in _WAVE_COUNT_KEYS}


async def _find_recoverable_offer(
    db: AsyncSession,
    *,
    user_id: int,
    level: str,
    profile: dict[str, Any],
    req_key: str,
    free_play: bool,
) -> Optional[dict[str, Any]]:
    """Recover an unanswered, unwithheld offer matching ``req_key`` for this grader.

    Fail-closed: returns ``None`` if the offer was already saved (in ``last_turn``
    or ``RankingGrade``), if either card was answered/withheld in Arena or Classic,
    if a staged batch was archived/removed, or if any verification read fails.
    """
    served_duels = profile.get("served_duels")
    if not isinstance(served_duels, dict) or not served_duels:
        return None
    candidate_ids: list[str] = []
    seen_ids: set[str] = set()
    for raw_id in reversed(profile.get("served_duel_order") or []):
        did = str(raw_id)
        if did in served_duels and did not in seen_ids:
            candidate_ids.append(did)
            seen_ids.add(did)
    for raw_id in served_duels:
        did = str(raw_id)
        if did not in seen_ids:
            candidate_ids.append(did)
            seen_ids.add(did)

    matched_id: Optional[str] = None
    matched_offer: Optional[dict[str, Any]] = None
    for did in candidate_ids:
        offer = served_duels.get(did)
        if not isinstance(offer, dict):
            continue
        if offer.get("client_request_id") != req_key:
            continue
        offer_free_play = (
            bool(offer["requested_free_play"])
            if "requested_free_play" in offer
            else bool(offer.get("is_practice", False))
        )
        if offer_free_play != bool(free_play):
            continue
        matched_id = did
        matched_offer = offer
        break
    if matched_id is None or matched_offer is None:
        return None

    card_a = matched_offer.get("card_a")
    card_b = matched_offer.get("card_b")
    if not isinstance(card_a, dict) or not isinstance(card_b, dict):
        return None
    try:
        card_a_id = int(card_a.get("id", -1))
        card_b_id = int(card_b.get("id", -1))
    except (TypeError, ValueError):
        return None
    if card_a_id <= 0 or card_b_id <= 0:
        return None

    last_turn = profile.get("last_turn")
    if isinstance(last_turn, dict) and str(last_turn.get("duel_id") or "") == matched_id:
        return None

    try:
        uid = int(user_id)
        existing_row = await _find_existing_grade_row(db, duel_id=matched_id, user_id=uid)
        if existing_row is not None:
            return None

        target_cids = {card_a_id, card_b_id}
        target_draft_keys: set[str] = set()
        staged_batch_to_keys: dict[str, set[str]] = {}
        for side_card in (card_a, card_b):
            bid = str(side_card.get("draft_batch_id") or "").strip()
            ik = str(side_card.get("draft_item_key") or "").strip()
            if bid and ik:
                target_draft_keys.add(f"{bid}:{ik}")
                staged_batch_to_keys.setdefault(bid, set()).add(ik)

        a_res = await db.execute(
            select(RankingGrade.item_key, RankingGrade.served_card_json).where(
                RankingGrade.surface == TASTE_ARENA_SURFACE
            )
        )
        for item_key, served in a_res.all():
            include_row = False
            if not isinstance(served, dict) or served.get("user_id") is None:
                include_row = True
            else:
                try:
                    if int(served["user_id"]) == uid:
                        include_row = True
                except (TypeError, ValueError):
                    include_row = True
            if not include_row:
                continue
            if item_key:
                for part in str(item_key).split(":"):
                    if part.isdigit() and int(part) in target_cids:
                        return None
            if isinstance(served, dict):
                for cid_key in ("card_a_id", "card_b_id"):
                    raw_cid = served.get(cid_key)
                    if not isinstance(raw_cid, bool) and (
                        isinstance(raw_cid, int)
                        or (isinstance(raw_cid, str) and raw_cid.isdigit())
                    ):
                        if int(raw_cid) in target_cids:
                            return None
                for b_key, k_key in (
                    ("draft_batch_a", "draft_key_a"),
                    ("draft_batch_b", "draft_key_b"),
                ):
                    b_val = str(served.get(b_key) or "").strip()
                    k_val = str(served.get(k_key) or "").strip()
                    if b_val and k_val and f"{b_val}:{k_val}" in target_draft_keys:
                        return None

        deck_mode = str(matched_offer.get("deck_mode") or "live_pool")
        if staged_batch_to_keys or deck_mode == "staged_wave":
            from app.services import private_card_drafts as drafts_svc

            owner_grader_tag = f"user:{uid}"
            if staged_batch_to_keys:
                g_res = await db.execute(
                    select(
                        RankingGrade.slate_id,
                        RankingGrade.item_key,
                        RankingGrade.grader,
                    ).where(
                        RankingGrade.surface == drafts_svc.SURFACE,
                        RankingGrade.slate_id.in_(sorted(staged_batch_to_keys)),
                    )
                )
                for slate_id, item_key, grader in g_res.all():
                    sb = str(slate_id or "")
                    ik = str(item_key or "").strip()
                    if sb not in staged_batch_to_keys or ik not in staged_batch_to_keys[sb]:
                        continue
                    grader_str = str(grader or "").strip()
                    if (
                        grader_str == owner_grader_tag
                        or not grader_str
                        or not grader_str.startswith("user:")
                    ):
                        return None

            if deck_mode == "staged_wave":
                if (
                    str(level or "").strip().lower() != "owner"
                    or uid <= 0
                    or not drafts_svc.designated(uid)
                    or len(staged_batch_to_keys) == 0
                ):
                    return None
                batches_identity = drafts_svc._identity(uid)
                batches_res = await read_snapshot(
                    db,
                    batches_identity,
                    expected_version=drafts_svc.VERSION,
                    max_age_s=float("inf"),
                )
                if (
                    batches_res.missing
                    or not batches_res.ok
                    or batches_res.envelope is None
                    or batches_res.envelope.identity != batches_identity
                    or not isinstance(batches_res.envelope.payload, dict)
                ):
                    return None
                batches = batches_res.envelope.payload
                archive_identity = drafts_svc._archive_identity(uid)
                arch_res = await read_snapshot(
                    db,
                    archive_identity,
                    expected_version=drafts_svc.ARCHIVE_VERSION,
                    max_age_s=float("inf"),
                )
                if arch_res.missing:
                    archived_keys: set[str] = set()
                elif (
                    arch_res.ok
                    and arch_res.envelope is not None
                    and arch_res.envelope.identity == archive_identity
                    and isinstance(arch_res.envelope.payload, dict)
                    and isinstance(arch_res.envelope.payload.get("archived"), dict)
                ):
                    archived_keys = {str(k) for k in arch_res.envelope.payload["archived"]}
                else:
                    return None
                for bid in staged_batch_to_keys:
                    if bid in archived_keys or not isinstance(batches.get(bid), list):
                        return None
        else:
            target_title_keys = {
                tk
                for tk in (
                    _normalize_arena_title_key(card_a.get("title")),
                    _normalize_arena_title_key(card_b.get("title")),
                )
                if tk
            }
            target_venue_ext: set[tuple[str, str]] = set()
            for side_card in (card_a, card_b):
                c_src = str(side_card.get("source") or side_card.get("venue") or "").strip().lower()
                c_ext = str(side_card.get("external_id") or "").strip()
                if c_src and c_ext:
                    target_venue_ext.add((c_src, c_ext))
            excluded_ids: set[int] = set()
            excluded_titles: set[str] = set()
            excluded_venue_ext = await _collect_non_arena_practice_exclusions(
                db,
                user_id=uid,
                excluded_ids=excluded_ids,
                excluded_titles=excluded_titles,
            )
            if excluded_ids:
                names_res = await db.execute(
                    select(FuturesMarket.name).where(
                        FuturesMarket.id.in_(sorted(excluded_ids))
                    )
                )
                for (fm_name,) in names_res.all():
                    _collect_title_key(fm_name, excluded_titles)
            if not target_cids.isdisjoint(excluded_ids):
                return None
            if target_title_keys and not target_title_keys.isdisjoint(excluded_titles):
                return None
            if target_venue_ext and not target_venue_ext.isdisjoint(excluded_venue_ext):
                return None
    except Exception:  # noqa: BLE001 — fail closed so saved/unverifiable offers never replay
        return None

    # An offer saved before first looks were kept may already have been on screen,
    # so bringing it back must not pass for its first look (#16355).
    if matched_offer.get("first_shown_kept") is True:
        await _record_offer_first_shown(
            db, user_id=user_id, card_a=card_a, card_b=card_b
        )
    is_practice = bool(matched_offer.get("is_practice", False))
    _store_pending_duel(
        matched_id,
        {
            "card_a": deepcopy(card_a),
            "card_b": deepcopy(card_b),
            "is_check": bool(matched_offer.get("is_check", False)),
            "deck_mode": str(matched_offer.get("deck_mode") or "live_pool"),
            "is_practice": is_practice,
            "user_id": int(user_id),
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )
    response: dict[str, Any] = {
        "duel_id": matched_id,
        "card_a": _strip_odds_for_client(card_a),
        "card_b": _strip_odds_for_client(card_b),
    }
    deck = matched_offer.get("deck")
    if isinstance(deck, dict):
        response["deck"] = deepcopy(deck)
        if deck_mode == "staged_wave":
            response["deck"].update(
                await _wave_counts_now(
                    db,
                    user_id=uid,
                    level=level,
                    profile=profile,
                    deck=deck,
                    pair_ids=target_cids,
                    pair_draft_keys=target_draft_keys,
                )
            )
    return response


async def build_next_duel(
    db: AsyncSession,
    *,
    user_id: int,
    level: str = "labeler",
    free_play: bool = False,
    client_request_id: Optional[str] = None,
) -> dict[str, Any]:
    day = today_pt_str()
    req_key = _normalize_offer_request_key(client_request_id)
    eligibility_known = True
    pre_profile: Optional[dict[str, Any]] = None
    profile_seen: set[int] = set()
    seen_title_keys: set[str] = set()
    prior_offered_draft_keys: set[str] = set()
    try:
        pre_profile = await load_profile(db, user_id, today_str=day)
        for raw_cid in pre_profile.get("seen_card_ids") or []:
            if not isinstance(raw_cid, bool) and (
                isinstance(raw_cid, int) or (isinstance(raw_cid, str) and raw_cid.isdigit())
            ):
                profile_seen.add(int(raw_cid))
        for raw_cid in pre_profile.get("offered_card_ids") or []:
            if not isinstance(raw_cid, bool) and (
                isinstance(raw_cid, int) or (isinstance(raw_cid, str) and raw_cid.isdigit())
            ):
                profile_seen.add(int(raw_cid))
        for raw_tk in pre_profile.get("offered_title_keys") or []:
            _collect_title_key(raw_tk, seen_title_keys)
        for raw_dk in pre_profile.get("offered_draft_keys") or []:
            dk = str(raw_dk or "").strip()
            if dk:
                prior_offered_draft_keys.add(dk)
        served_duels_map = pre_profile.get("served_duels")
        if isinstance(served_duels_map, dict):
            for offer in served_duels_map.values():
                if not isinstance(offer, dict):
                    continue
                for side_key in ("card_a", "card_b"):
                    side_card = offer.get(side_key)
                    _collect_card_id_from_card(side_card, profile_seen)
                    _collect_draft_key_from_card(side_card, prior_offered_draft_keys)
                    if isinstance(side_card, dict):
                        _collect_title_key(side_card.get("title"), seen_title_keys)
        last_turn = pre_profile.get("last_turn")
        if isinstance(last_turn, dict):
            for side_key in ("card_a_full", "card_b_full", "card_a_public", "card_b_public"):
                side_card = last_turn.get(side_key)
                if side_key in ("card_a_full", "card_b_full"):
                    _collect_card_id_from_card(side_card, profile_seen)
                    _collect_draft_key_from_card(side_card, prior_offered_draft_keys)
                if isinstance(side_card, dict):
                    _collect_title_key(side_card.get("title"), seen_title_keys)
    except Exception:  # noqa: BLE001 — fail closed for private staged drafts and practice pool
        eligibility_known = False

    if req_key and eligibility_known and isinstance(pre_profile, dict):
        recovered = await _find_recoverable_offer(
            db,
            user_id=user_id,
            level=level,
            profile=pre_profile,
            req_key=req_key,
            free_play=free_play,
        )
        if recovered is not None:
            return recovered

    graded_ids: set[int] = set(profile_seen)
    try:
        res = await db.execute(
            select(RankingGrade.item_key, RankingGrade.served_card_json).where(
                RankingGrade.surface == TASTE_ARENA_SURFACE
            )
        )
        for key, served in res.all():
            include_row = False
            if not isinstance(served, dict) or served.get("user_id") is None:
                # Unattributed rows fail closed (Rulings 879–880).
                include_row = True
            else:
                try:
                    if int(served["user_id"]) == int(user_id):
                        include_row = True
                except (TypeError, ValueError):
                    include_row = True
            if not include_row:
                continue
            if key:
                for part in str(key).split(":"):
                    if part.isdigit():
                        graded_ids.add(int(part))
            if isinstance(served, dict):
                for cid_key in ("card_a_id", "card_b_id"):
                    raw_cid = served.get(cid_key)
                    if not isinstance(raw_cid, bool) and (
                        isinstance(raw_cid, int)
                        or (isinstance(raw_cid, str) and raw_cid.isdigit())
                    ):
                        graded_ids.add(int(raw_cid))
                _collect_title_key(served.get("card_a_title"), seen_title_keys)
                _collect_title_key(served.get("card_b_title"), seen_title_keys)

        await _collect_non_arena_practice_exclusions(
            db,
            user_id=user_id,
            excluded_ids=graded_ids,
            excluded_titles=seen_title_keys,
        )

        if graded_ids:
            names_res = await db.execute(
                select(FuturesMarket.name).where(FuturesMarket.id.in_(sorted(graded_ids)))
            )
            for (fm_name,) in names_res.all():
                _collect_title_key(fm_name, seen_title_keys)
    except Exception:  # noqa: BLE001
        eligibility_known = False

    staged_cards: list[dict[str, Any]] = []
    deck_meta: Optional[dict[str, Any]] = None
    if not free_play:
        staged_cards, deck_meta = await _load_staged_draft_cards(
            db,
            user_id=user_id,
            level=level,
            seen_ids=profile_seen,
            prior_offered_draft_keys=prior_offered_draft_keys,
            eligibility_known=eligibility_known,
            raise_on_error=True,
        )

    if deck_meta is not None and (
        deck_meta.get("wave_complete") or deck_meta.get("no_pairs_available")
    ):
        return {
            "duel_id": f"stop_{secrets.token_hex(6)}",
            "card_a": deepcopy(_STOP_PLACEHOLDER_CARD),
            "card_b": deepcopy(_STOP_PLACEHOLDER_CARD),
            "deck": deck_meta,
        }

    if len(staged_cards) >= 2:
        chosen = _pick_same_kind_pair(staged_cards)
    else:
        if not eligibility_known:
            raise DurableWriteError(
                "Taste Arena grading history is temporarily unavailable"
            )
        live_cards = await _load_live_candidate_cards(
            db,
            exclude_ids=graded_ids,
            seen_title_keys=seen_title_keys,
            raise_on_error=True,
        )
        unseen: list[dict[str, Any]] = []
        unseen_title_keys: set[str] = set()
        for c in live_cards:
            if int(c["id"]) in graded_ids or int(c["id"]) in _FALLBACK_BY_ID:
                continue
            tkey = _normalize_arena_title_key(c.get("title"))
            if not tkey or tkey in seen_title_keys or tkey in unseen_title_keys:
                continue
            unseen_title_keys.add(tkey)
            unseen.append(c)
        if not _has_same_kind_pair(unseen):
            return _practice_exhausted_stop_response()
        chosen = _pick_same_kind_pair(unseen)
        deck_meta = {
            "mode": "live_pool",
            "wave_label": None,
            "batch_id": None,
            "batch_label": "Open Practice · Live Markets",
            "completed_cards": None,
            "answered_cards": None,
            "offered_unanswered_cards": None,
            "unpaired_cards": None,
            "total_cards": None,
            "remaining_cards": None,
            "all_answered": False,
            "no_pairs_available": False,
            "wave_complete": False,
        }
    duel_id = f"duel_{secrets.token_hex(8)}"
    card_a = _shuffle_multi_options(chosen[0], seed=f"{duel_id}:a")
    card_b = _shuffle_multi_options(chosen[1], seed=f"{duel_id}:b")
    is_check = random.random() < 0.15
    dealt_draft_keys: list[str] = []
    for dealt_card in (card_a, card_b):
        bid = str(dealt_card.get("draft_batch_id") or "").strip()
        ik = str(dealt_card.get("draft_item_key") or "").strip()
        if bid and ik:
            dealt_draft_keys.append(f"{bid}:{ik}")

    # Persist served duel offer AND attention-check registration durably so
    # cross-worker submits always score against the exact original ordered offer
    # and evaluate the true attention-check denominator. Fail closed (503) if
    # durable registration cannot persist safely.
    deck_mode = str((deck_meta or {}).get("mode") or "live_pool")
    is_practice = bool(free_play or deck_mode == "live_pool")
    compact_offer: dict[str, Any] = {
        "card_a": deepcopy(card_a),
        "card_b": deepcopy(card_b),
        "is_check": bool(is_check),
        "deck_mode": deck_mode,
        "is_practice": is_practice,
        "requested_free_play": bool(free_play),
        "deck": deepcopy(deck_meta),
        "first_shown_kept": True,
    }
    if req_key:
        compact_offer["client_request_id"] = req_key
    persisted = False
    async with _get_user_lock(user_id):
        for _attempt in range(_CAS_MAX_RETRIES):
            profile, expected_gen = await load_profile_with_generation(
                db, user_id, today_str=day
            )
            if req_key:
                recovered_locked = await _find_recoverable_offer(
                    db,
                    user_id=user_id,
                    level=level,
                    profile=profile,
                    req_key=req_key,
                    free_play=free_play,
                )
                if recovered_locked is not None:
                    return recovered_locked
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

            offered_card_ids: list[int] = []
            seen_offered_cids: set[int] = set()
            for raw_cid in profile.get("offered_card_ids") or []:
                if not isinstance(raw_cid, bool):
                    try:
                        cid_val = int(raw_cid)
                    except (TypeError, ValueError):
                        continue
                    if cid_val > 0 and cid_val not in seen_offered_cids:
                        offered_card_ids.append(cid_val)
                        seen_offered_cids.add(cid_val)
            for dealt_card in (card_a, card_b):
                dealt_cid = int(dealt_card["id"])
                if dealt_cid > 0 and dealt_cid not in seen_offered_cids:
                    offered_card_ids.append(dealt_cid)
                    seen_offered_cids.add(dealt_cid)
            profile["offered_card_ids"] = offered_card_ids[-_MAX_OFFERED_CARD_IDS:]
            _append_offered_title_keys(profile, [card_a.get("title"), card_b.get("title")])

            if dealt_draft_keys:
                offered_keys = [
                    str(k) for k in (profile.get("offered_draft_keys") or []) if str(k).strip()
                ]
                seen_offered = set(offered_keys)
                for dk in dealt_draft_keys:
                    if dk not in seen_offered:
                        offered_keys.append(dk)
                        seen_offered.add(dk)
                profile["offered_draft_keys"] = offered_keys[-_MAX_OFFERED_DRAFT_KEYS:]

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
    await _record_offer_first_shown(db, user_id=user_id, card_a=card_a, card_b=card_b)

    _store_pending_duel(
        duel_id,
        {
            "card_a": card_a,
            "card_b": card_b,
            "is_check": is_check,
            "deck_mode": deck_mode,
            "is_practice": is_practice,
            "user_id": int(user_id),
            "created_at": datetime.now(timezone.utc).isoformat(),
        },
    )

    # Note: is_check is intentionally NEVER returned to the client.
    return {
        "duel_id": duel_id,
        "card_a": _strip_odds_for_client(card_a),
        "card_b": _strip_odds_for_client(card_b),
        "deck": deck_meta,
    }


async def _resolve_card_for_turn(
    db: AsyncSession,
    card_id: int,
    cached: Optional[dict[str, Any]],
    *,
    user_id: int = 0,
    level: str = "labeler",
) -> dict[str, Any]:
    if cached and int(cached.get("id", -1)) == int(card_id):
        return cached
    if card_id in _FALLBACK_BY_ID:
        return _FALLBACK_BY_ID[card_id]
    if _STAGED_ID_BASE <= int(card_id) < (_STAGED_ID_BASE + _STAGED_ID_SPAN):
        matched, _meta = await _load_staged_draft_cards(
            db,
            user_id=user_id,
            level=level,
            seen_ids=set(),
            prior_offered_draft_keys=set(),
            eligibility_known=True,
            target_card_id=int(card_id),
        )
        if matched:
            return matched[0]
    try:
        m_res = await db.execute(
            select(FuturesMarket).where(FuturesMarket.id == int(card_id))
        )
        market = m_res.scalar_one_or_none()
        if market is not None:
            o_res = await db.execute(
                select(FuturesOutcome).where(FuturesOutcome.market_id == int(card_id))
            )
            built = _build_card_record_from_market(
                market, list(o_res.scalars().all()), enforce_quality=False
            )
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


def _append_footer_context(line: str, card: dict[str, Any]) -> str:
    raw = str(card.get("footer_note") or "").strip()
    if not raw:
        return line
    if raw.lower().startswith("at the reveal:"):
        raw = raw[len("at the reveal:") :].strip()
    if not raw:
        return line
    return f"{line} {raw}"[:420]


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
            if diff <= SPOT_ON_PTS:
                line = f"Spot on · {diff} pts off — market is {actual_pct}% Yes."
            elif diff <= 20:
                line = f"Close read · {diff} pts off — market is {actual_pct}% Yes."
            else:
                line = f"Plot twist · {diff} pts off — market is {actual_pct}% Yes."
            return actual_pct, diff, _append_footer_context(line, card)
        return actual_pct, None, _append_footer_context(f"Market sits at {actual_pct}% Yes.", card)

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
        return actual_pct, diff, _append_footer_context(line, card)
    if guess is not None:
        return (
            actual_pct,
            leader_pct,
            _append_footer_context(
                f"Plot twist · {leader_pct} pts off — {leader_label} leads at {leader_pct}%.",
                card,
            ),
        )
    return actual_pct, None, _append_footer_context(f"{leader_label} leads at {leader_pct}%.", card)


def _deterministic_quip(
    *,
    accuracy_a_pts: Optional[int],
    accuracy_b_pts: Optional[int],
    verdict: str,
    streak: int,
    duel_id: str,
) -> str:
    diffs = [d for d in (accuracy_a_pts, accuracy_b_pts) if d is not None]
    if diffs and min(diffs) <= SPOT_ON_PTS:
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
    if diffs and min(diffs) <= SPOT_ON_PTS:
        return "delighted"
    if diffs and max(diffs) >= 28:
        return "roasted"
    if streak >= 3:
        return "streak"
    if verdict == "both_dull":
        return "roasted"
    return "curious"


def _compute_next_streak(
    profile: dict[str, Any],
    *,
    day: str,
    is_revision: bool,
) -> int:
    if is_revision:
        return int(profile.get("streak", 0))
    last_day = profile.get("last_played_day")
    if last_day == day:
        return max(1, int(profile.get("streak", 0)) + 1)
    if last_day:
        try:
            prev_d = datetime.fromisoformat(str(last_day)).date()
            curr_d = datetime.fromisoformat(day).date()
            return (
                int(profile.get("streak", 0)) + 1
                if (curr_d - prev_d).days == 1
                else 1
            )
        except ValueError:
            return 1
    return 1


async def generate_clover_quip(
    *,
    card_a_title: str,
    card_b_title: str,
    verdict: str,
    accuracy_a_pts: Optional[int],
    accuracy_b_pts: Optional[int],
    streak: Optional[int] = None,
    duel_id: str,
    enable_llm_quip: bool = True,
) -> str:
    fallback = _deterministic_quip(
        accuracy_a_pts=accuracy_a_pts,
        accuracy_b_pts=accuracy_b_pts,
        verdict=verdict,
        streak=streak or 0,
        duel_id=duel_id,
    )
    api_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    if not enable_llm_quip or not api_key:
        return fallback

    def _acc_label(pts: Optional[int]) -> str:
        if pts is None:
            return "unanswered"
        if pts <= SPOT_ON_PTS:
            return f"spot-on hit ({pts} pts off)"
        if pts <= 20:
            return f"close read ({pts} pts off)"
        return f"missed ({pts} pts off)"

    streak_clause = (
        f", Streak: {streak}" if streak is not None and streak > 0 else ""
    )
    prompt = (
        "You are Clover, the dry, witty, wire-service companion inside Bain Luck "
        "(a probability discovery app — zero betting slang, never mention odds prices or dollar volume). "
        "React in ONE crisp sentence (max 16 words) to a player completing a Card A vs Card B duel. "
        "If mentioning the streak, use the exact Streak number below; never guess or change it.\n"
        f"Card A: {card_a_title[:100]} — {_acc_label(accuracy_a_pts)}\n"
        f"Card B: {card_b_title[:100]} — {_acc_label(accuracy_b_pts)}\n"
        f"Verdict: {verdict}{streak_clause}."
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


def _first_answered_at(existing_row: Any, now: datetime) -> Optional[str]:
    """When this turn was first answered; a revision keeps it (#16355).

    ``graded_at`` moves with every revision. A turn saved before this was kept
    gives its ``graded_at`` only if it was never revised, and ``None`` otherwise.
    """
    if existing_row is None:
        return now.isoformat()
    prior = getattr(existing_row, "served_card_json", None)
    prior = prior if isinstance(prior, dict) else {}
    if prior.get("first_answered_at"):
        return str(prior["first_answered_at"])
    graded_at = getattr(existing_row, "graded_at", None)
    if prior.get("revised") or not isinstance(graded_at, datetime):
        return None
    if graded_at.tzinfo is None:
        graded_at = graded_at.replace(tzinfo=timezone.utc)
    return graded_at.isoformat()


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
    if (
        str(duel_id or "").startswith("stop_")
        or int(card_a_id) <= 0
        or int(card_b_id) <= 0
        or int(card_a_id) in _FALLBACK_BY_ID
        or int(card_b_id) in _FALLBACK_BY_ID
    ):
        raise ValueError("Stop screen cannot be submitted as a duel")
    pending = _PENDING_DUELS.get(duel_id) or {}
    pending_is_check = bool(pending.get("is_check", False))
    clean_tags = sorted({t for t in issue_tags if t in VALID_ISSUE_TAGS})
    safe_play_ms = max(0, min(600_000, int(play_ms or 0)))

    # Restore any durably persisted original offer BEFORE computing companion
    # feedback (without holding _USER_LOCKS across an optional Gemini HTTP call)
    # so cold workers produce the exact same reply as warm workers.
    day = today_pt_str()
    pre_card_a = await _resolve_card_for_turn(
        db, card_a_id, pending.get("card_a"), user_id=user_id, level=level
    )
    pre_card_b = await _resolve_card_for_turn(
        db, card_b_id, pending.get("card_b"), user_id=user_id, level=level
    )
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

    pre_streak: Optional[int] = None
    if isinstance(pre_profile, dict):
        pre_last_turn_check = pre_profile.get("last_turn")
        pre_is_revision = bool(
            isinstance(pre_last_turn_check, dict)
            and str(pre_last_turn_check.get("duel_id")) == str(duel_id)
        )
        if not pre_is_revision:
            pre_existing_row = await _find_existing_grade_row(
                db, duel_id=duel_id, user_id=user_id
            )
            pre_is_revision = pre_existing_row is not None
        pre_streak = _compute_next_streak(
            pre_profile, day=day, is_revision=pre_is_revision
        )

    _pre_actual_a, pre_acc_a, _pre_line_a = _score_guess(pre_card_a, guess_a)
    _pre_actual_b, pre_acc_b, _pre_line_b = _score_guess(pre_card_b, guess_b)
    quip = await generate_clover_quip(
        card_a_title=str(pre_card_a["title"]),
        card_b_title=str(pre_card_b["title"]),
        verdict=verdict,
        accuracy_a_pts=pre_acc_a,
        accuracy_b_pts=pre_acc_b,
        streak=pre_streak,
        duel_id=duel_id,
        enable_llm_quip=enable_llm_quip,
    )

    config = await load_config(db)
    rate_cents = _rate_for_user(config, user_id, level)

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

            # Preserve Practice origin durably across cold workers, Back, and revisions.
            # Default to live_pool/is_practice=True when origin is unknown so Practice
            # turns can never leak as curated non-practice grades.
            turn_deck_mode = "live_pool"
            turn_is_practice = True
            origin_source: Optional[dict[str, Any]] = None
            if is_revision and matches_last_turn and last_turn is not None and "is_practice" in last_turn:
                origin_source = last_turn
            elif served_offer is not None and ("is_practice" in served_offer or "deck_mode" in served_offer):
                origin_source = served_offer
            elif (
                is_revision
                and existing_row is not None
                and isinstance(existing_row.served_card_json, dict)
                and ("is_practice" in existing_row.served_card_json or "deck_mode" in existing_row.served_card_json)
            ):
                origin_source = existing_row.served_card_json
            elif pending and ("is_practice" in pending or "deck_mode" in pending):
                origin_source = pending
            if origin_source is not None:
                raw_mode = str(origin_source.get("deck_mode") or "").strip()
                if raw_mode:
                    turn_deck_mode = raw_mode
                if "is_practice" in origin_source:
                    turn_is_practice = bool(origin_source["is_practice"])
                else:
                    turn_is_practice = turn_deck_mode == "live_pool"

            actual_a, acc_a, reveal_line_a = _score_guess(card_a, guess_a)
            actual_b, acc_b, reveal_line_b = _score_guess(card_b, guess_b)
            locked_streak = _compute_next_streak(
                profile, day=day, is_revision=is_revision
            )

            # Recompute deterministic companion feedback when the pre-lock read
            # missed the original offer OR the locked streak changed (e.g., transient
            # read outage or concurrent turn), so badge streak and speech bubble agree.
            recovered_locked = served_offer is not None or (
                is_revision and matches_last_turn and last_turn is not None
            )
            offer_drifted = (
                not pre_offer_recovered
                and recovered_locked
                and (
                    acc_a != pre_acc_a
                    or acc_b != pre_acc_b
                    or str(card_a.get("title", "")) != str(pre_card_a.get("title", ""))
                    or str(card_b.get("title", "")) != str(pre_card_b.get("title", ""))
                )
            )
            streak_drifted = pre_streak != locked_streak
            if offer_drifted or streak_drifted:
                turn_quip = _deterministic_quip(
                    accuracy_a_pts=acc_a,
                    accuracy_b_pts=acc_b,
                    verdict=verdict,
                    streak=locked_streak,
                    duel_id=duel_id,
                )
            else:
                turn_quip = quip

            old_xp = int(profile.get("xp", 0))
            old_stage = compute_clover_stage(old_xp)["stage"]

            raw_turn_xp = 20
            if guess_a is not None and guess_b is not None:
                raw_turn_xp += 10
            if any(d is not None and d <= SPOT_ON_PTS for d in (acc_a, acc_b)):
                raw_turn_xp += 15

            if is_revision:
                streak = locked_streak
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
                unpaid_arena_items = int(profile.get("unpaid_arena_items", 0) or 0)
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
                streak = locked_streak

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
                unpaid_arena_items = int(profile.get("unpaid_arena_items", 0) or 0) + (
                    1 if earned_cents > 0 else 0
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

            seen_card_ids = [
                int(x)
                for x in (profile.get("seen_card_ids") or [])
                if isinstance(x, int) or (isinstance(x, str) and x.isdigit())
            ]
            seen_set = set(seen_card_ids)
            for cid in (int(card_a_id), int(card_b_id)):
                if cid not in seen_set:
                    seen_card_ids.append(cid)
                    seen_set.add(cid)
            _append_offered_title_keys(profile, [card_a.get("title"), card_b.get("title")])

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
                    "unpaid_arena_items": unpaid_arena_items,
                    "last_active_at": now_iso,
                    "mood": mood,
                    "last_quip": turn_quip,
                    "checks_seen": checks_seen,
                    "checks_attentive": checks_attentive,
                    "check_duel_ids": check_duel_ids[-100:],
                    "seen_card_ids": seen_card_ids[-_MAX_SEEN_CARD_IDS:],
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
                        "deck_mode": turn_deck_mode,
                        "is_practice": turn_is_practice,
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
                "grader_id": int(user_id),
                "audience": "owner" if level == "owner" else "helpers",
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
                "deck_mode": turn_deck_mode,
                "is_practice": turn_is_practice,
                "earned_cents": original_earned_cents,
                "revised": is_revision,
                "first_answered_at": _first_answered_at(existing_row, now_dt),
            }
            if card_a.get("draft_batch_id"):
                served_card_payload["draft_batch_a"] = str(card_a["draft_batch_id"])
                served_card_payload["draft_key_a"] = str(card_a.get("draft_item_key") or "")
            if card_b.get("draft_batch_id"):
                served_card_payload["draft_batch_b"] = str(card_b["draft_batch_id"])
                served_card_payload["draft_key_b"] = str(card_b.get("draft_item_key") or "")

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
                    grader=f"user:{int(user_id)}",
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
            wallet = format_wallet(profile, rate_cents=rate_cents)
            if int(user_id) > 0 and level != "owner":
                from app.services import helper_payouts

                raw_free = {str(k) for k in (profile.get("free_grade_keys") or []) if k}
                raw_paid = {str(k) for k in (profile.get("paid_grade_keys") or []) if k} | {
                    str(k) for k in (profile.get("booked_extra_rates") or {}).keys() if k
                }
                work_by_uid = await helper_payouts.load_work_summaries(
                    db,
                    user_ids=[int(user_id)],
                    user_levels={int(user_id): str(level or "reader").lower()},
                    free_grade_keys_by_uid={int(user_id): raw_free} if raw_free else None,
                    paid_grade_keys_by_uid={int(user_id): raw_paid} if raw_paid else None,
                    today_pt_iso=day,
                )
                label_state = await helper_payouts.load_label_inbox_settlement_state(db, int(user_id))
                balance = helper_payouts.compute_unified_balance(
                    profile=profile,
                    work=work_by_uid.get(int(user_id)) or {},
                    rate_cents=rate_cents,
                    label_state=label_state,
                    earned_fallback_rate_cents=_fallback_earned_rate_for_user(config, int(user_id), level),
                )
                wallet["unpaid_balance_cents"] = balance["owed_cents"]
                wallet["lifetime_paid_cents"] = balance["lifetime_paid_cents"]
            return {
                **result_snapshot,
                "clover_state": format_clover_state(profile),
                "wallet": wallet,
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

    from app.services import helper_payouts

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

    user_levels: dict[int, str] = {}
    profiles_by_uid: dict[int, dict[str, Any]] = {}
    free_keys_by_uid: dict[int, set[str]] = {}
    paid_keys_by_uid: dict[int, set[str]] = {}
    for user in users:
        uid = int(user.id)
        user_levels[uid] = str(getattr(user, "access_level", "labeler") or "labeler").lower()
        prof = await load_profile(db, uid, today_str=day)
        profiles_by_uid[uid] = prof
        raw_free = prof.get("free_grade_keys") or []
        if raw_free:
            free_keys_by_uid[uid] = {str(k) for k in raw_free if k}
        raw_paid = {str(k) for k in (prof.get("paid_grade_keys") or []) if k} | {
            str(k) for k in (prof.get("booked_extra_rates") or {}).keys() if k
        }
        if raw_paid:
            paid_keys_by_uid[uid] = raw_paid

    work_by_uid = await helper_payouts.load_work_summaries(
        db,
        user_ids=[int(u.id) for u in users if getattr(u, "id", None) is not None],
        user_levels=user_levels,
        free_grade_keys_by_uid=free_keys_by_uid,
        paid_grade_keys_by_uid=paid_keys_by_uid,
        today_pt_iso=day,
    )

    for user in users:
        uid = int(user.id)
        level = user_levels[uid]
        profile = profiles_by_uid[uid]
        rate_cents = _rate_for_user(config, uid, level)
        work = work_by_uid.get(uid) or {}
        label_state = await helper_payouts.load_label_inbox_settlement_state(db, uid)
        balance = helper_payouts.compute_unified_balance(
            profile=profile,
            work=work,
            rate_cents=rate_cents,
            label_state=label_state,
            earned_fallback_rate_cents=_fallback_earned_rate_for_user(config, uid, level),
        )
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
                "duels_today": max(int(profile.get("duels_today", 0)), int(work.get("items_today", 0))),
                "duels_7d": max(duels_7d, int(work.get("items_7d", 0))),
                "duels_total": max(int(profile.get("duels_total", 0)), int(work.get("total_items", 0))),
                "attentiveness_pct": attentiveness_pct,
                "rate_cents": rate_cents,
                "unpaid_balance_cents": balance["owed_cents"],
                "lifetime_paid_cents": balance["lifetime_paid_cents"],
                "last_active_at": balance["last_active_at"],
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


async def _lock_unsettled_extra_rates(
    db: AsyncSession, *, helper_user_id: int, old_rate: int, level: str
) -> None:
    """Stamp ``old_rate`` onto any currently unsettled extra items so a rate change is prospective."""
    from app.services import helper_payouts

    day = today_pt_str()
    async with _get_user_lock(helper_user_id):
        for _attempt in range(_CAS_MAX_RETRIES):
            profile, expected_gen = await load_profile_with_generation(
                db, helper_user_id, today_str=day
            )
            raw_free = {str(k) for k in (profile.get("free_grade_keys") or []) if k}
            raw_paid = {str(k) for k in (profile.get("paid_grade_keys") or []) if k} | {
                str(k) for k in (profile.get("booked_extra_rates") or {}).keys() if k
            }
            work_by_uid = await helper_payouts.load_work_summaries(
                db,
                user_ids=[int(helper_user_id)],
                user_levels={int(helper_user_id): level},
                free_grade_keys_by_uid={int(helper_user_id): raw_free} if raw_free else None,
                paid_grade_keys_by_uid={int(helper_user_id): raw_paid} if raw_paid else None,
                today_pt_iso=day,
            )
            work = work_by_uid.get(int(helper_user_id)) or {}
            label_state = await helper_payouts.load_label_inbox_settlement_state(
                db, int(helper_user_id)
            )
            balance = helper_payouts.compute_unified_balance(
                profile=profile,
                work=work,
                rate_cents=old_rate,
                label_state=label_state,
            )
            booked = dict(profile.get("booked_extra_rates") or {})
            changed = False
            for gkey in balance["unsettled_extra_keys"]:
                if gkey not in booked:
                    booked[gkey] = int(old_rate)
                    changed = True
            if not changed:
                return
            profile["booked_extra_rates"] = booked
            now_dt = datetime.now(timezone.utc)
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
                raise DurableWriteError("Could not lock existing item rates")
            return


async def update_helper_rate(
    db: AsyncSession,
    *,
    helper_user_id: int,
    rate_cents: int,
    allow_zero: bool = False,
) -> dict[str, Any]:
    raw = int(rate_cents)
    if allow_zero and raw == 0:
        bounded = 0
    else:
        bounded = max(MIN_RATE_CENTS, min(MAX_RATE_CENTS, raw))
    async with _CONFIG_LOCK:
        for _attempt in range(_CAS_MAX_RETRIES):
            config, expected_gen = await load_config_with_generation(db)
            level = "labeler"
            try:
                u_row = (
                    await db.execute(select(User).where(User.id == int(helper_user_id)))
                ).scalar_one_or_none()
                if u_row is not None:
                    level = str(getattr(u_row, "access_level", "labeler") or "labeler").lower()
            except Exception:  # noqa: BLE001 — mock sessions without users rows
                pass
            old_rate = _rate_for_user(config, int(helper_user_id), level)
            if old_rate != bounded:
                await _lock_unsettled_extra_rates(
                    db,
                    helper_user_id=int(helper_user_id),
                    old_rate=old_rate,
                    level=level,
                )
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
    from app.services import helper_payouts

    if amount_cents <= 0:
        raise ValueError("Payout amount must be positive")
    clean_idem_key = (idempotency_key or "").strip()[:80] or None
    day = today_pt_str()
    async with _get_user_lock(helper_user_id):
        for _attempt in range(_CAS_MAX_RETRIES):
            profile, expected_gen = await load_profile_with_generation(
                db, helper_user_id, today_str=day
            )
            config = await load_config(db)
            level = "labeler"
            try:
                u_row = (
                    await db.execute(select(User).where(User.id == int(helper_user_id)))
                ).scalar_one_or_none()
                if u_row is not None:
                    level = str(getattr(u_row, "access_level", "labeler") or "labeler").lower()
            except Exception:  # noqa: BLE001 — mock sessions without users rows
                pass
            rate_cents = _rate_for_user(config, int(helper_user_id), level)
            raw_free = {str(k) for k in (profile.get("free_grade_keys") or []) if k}
            raw_paid = {str(k) for k in (profile.get("paid_grade_keys") or []) if k} | {
                str(k) for k in (profile.get("booked_extra_rates") or {}).keys() if k
            }
            work_by_uid = await helper_payouts.load_work_summaries(
                db,
                user_ids=[int(helper_user_id)],
                user_levels={int(helper_user_id): level},
                free_grade_keys_by_uid={int(helper_user_id): raw_free} if raw_free else None,
                paid_grade_keys_by_uid={int(helper_user_id): raw_paid} if raw_paid else None,
                today_pt_iso=day,
            )
            work = work_by_uid.get(int(helper_user_id)) or {}
            label_state = await helper_payouts.load_label_inbox_settlement_state(
                db, int(helper_user_id)
            )
            balance = helper_payouts.compute_unified_balance(
                profile=profile,
                work=work,
                rate_cents=rate_cents,
                label_state=label_state,
                earned_fallback_rate_cents=_fallback_earned_rate_for_user(
                    config, int(helper_user_id), level
                ),
            )
            unpaid = balance["owed_cents"]
            lifetime = balance["lifetime_paid_cents"]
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
            base_unpaid = max(0, int(profile.get("unpaid_balance_cents", 0) or 0))
            pay_from_base = min(base_unpaid, paid_cents)
            new_base_unpaid = base_unpaid - pay_from_base
            new_base_lifetime = int(profile.get("lifetime_paid_cents", 0) or 0) + paid_cents
            new_lifetime = new_base_lifetime + int(balance["label_book_paid_cents"])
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
            profile["unpaid_balance_cents"] = new_base_unpaid
            profile["lifetime_paid_cents"] = new_base_lifetime
            if new_base_unpaid == 0:
                profile["unpaid_arena_items"] = 0
            elif pay_from_base > 0:
                eff_rate = max(1, rate_cents or int(config.get("default_rate_cents", DEFAULT_HELPER_RATE_CENTS)))
                profile["unpaid_arena_items"] = max(
                    1, int(profile.get("unpaid_arena_items", 0) or 0) - (pay_from_base // eff_rate)
                )

            settled_keys = set(profile.get("settled_grade_keys") or [])
            booked_rates = dict(profile.get("booked_extra_rates") or {})
            settled_label_ids = set(profile.get("settled_label_work_ids") or [])
            partial_label_by_key: dict[str, int] = {}
            for pk, pv in (profile.get("arena_partial_label_by_key") or {}).items():
                if not pk:
                    continue
                try:
                    partial_label_by_key[str(pk)] = max(0, int(pv or 0))
                except (TypeError, ValueError):
                    continue
            partial_label_items: dict[str, dict[str, Any]] = {}
            for pk, pv in (profile.get("arena_partial_label_items") or {}).items():
                if not pk or not isinstance(pv, dict):
                    continue
                try:
                    cents_val = max(0, int(pv.get("cents", 0) or 0))
                except (TypeError, ValueError):
                    continue
                wids = sorted({str(w) for w in (pv.get("work_ids") or []) if w})
                partial_label_items[str(pk)] = {"cents": cents_val, "work_ids": wids}
            newly_settled_label_cents = 0
            rem = paid_cents - pay_from_base
            for item in balance.get("unsettled_extra_items_detail") or []:
                gkey = item["key"]
                item_rate = max(0, int(item["rate_cents"]))
                is_label = bool(item.get("is_label"))
                if rem <= 0:
                    booked_rates.setdefault(gkey, item_rate)
                elif rem >= item_rate:
                    rem -= item_rate
                    settled_keys.add(gkey)
                    booked_rates.pop(gkey, None)
                    if is_label:
                        fp = item.get("fingerprint") or ""
                        if fp:
                            settled_label_ids.add(fp)
                        for wid in item.get("label_work_ids") or []:
                            if wid:
                                settled_label_ids.add(str(wid))
                        prior_partial = partial_label_by_key.pop(gkey, 0)
                        partial_label_items.pop(gkey, None)
                        newly_settled_label_cents += prior_partial + item_rate
                else:
                    booked_rates[gkey] = item_rate - rem
                    if is_label:
                        partial_label_by_key[gkey] = partial_label_by_key.get(gkey, 0) + rem
                        item_wids = sorted(
                            {
                                *(str(w) for w in (item.get("label_work_ids") or ()) if w),
                                *([str(item["fingerprint"])] if item.get("fingerprint") else []),
                            }
                        )
                        partial_label_items[gkey] = {
                            "cents": partial_label_by_key[gkey],
                            "work_ids": item_wids,
                        }
                    rem = 0
            profile["settled_grade_keys"] = sorted(settled_keys)
            profile["booked_extra_rates"] = booked_rates
            profile["settled_label_work_ids"] = sorted(settled_label_ids)
            profile["arena_partial_label_by_key"] = partial_label_by_key
            profile["arena_partial_label_items"] = partial_label_items
            if newly_settled_label_cents > 0:
                profile["arena_settled_label_cents"] = (
                    int(profile.get("arena_settled_label_cents", 0) or 0)
                    + newly_settled_label_cents
                )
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
