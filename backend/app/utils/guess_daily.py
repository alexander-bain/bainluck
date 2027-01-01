"""Server logic for the daily /guess challenge, group boards, and public board (#12619, 443: A, 446: B).

Freezes once per Pacific Time calendar day from live site-formatted futures
details (`get_futures_market(..., representation="verified_title")`), never
fabricated numbers, with zero LLM calls. Group boards and the daily public board
filter out `hidden_at` rows while storing only
`(day_pt, group_code, nickname, answers, step_times)` permanently (470: A).
"""

from __future__ import annotations

import copy
import hashlib
import hmac
import json
import logging
import math
import os
import random
import re
import statistics
import unicodedata
from collections import Counter
from collections.abc import Callable
from contextlib import nullcontext
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from functools import lru_cache
from itertools import chain, permutations
from pathlib import Path
from typing import Any, Collection, Iterable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError, OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    FuturesMarket,
    GuessDailyEdition,
    GuessGroupEntry,
    GuessUserAnswer,
    GuessUserGame,
)
from app.utils.behavioral_taste_signals import (
    BehavioralTasteProfile,
    _confidence_from_n_eff,
    rank_taste_adjustment,
)
from app.utils.graded_card import rendered_percent as site_rendered_percent
from app.utils.guess_daily_templates import (
    required_template_families,
    template_family_key,
)
from app.utils.guess_day_rules import (
    LEADER_PROMPT_ACCEPTED_PHRASES as _LEADER_PHRASES,
)
from app.utils.guess_day_rules import (
    MAX_AWARDS_SHOW_CARDS,
    CardRules,
    card_rules,
    leader_prompt_is_valid,
    selection_faults,
)
from app.utils.guess_sheet_v3_pairings import validate_daily_versus_reveal
from app.utils.guess_story_clusters import story_clusters
from app.utils.live_taste_model import (
    _template_text_parts,
    extract_standalone_features,
    is_live_taste_scoring_enabled,
    score_daily_card_taste,
)
from app.utils.market_staleness import is_title_implied_stale

PT_TZ = ZoneInfo("America/Los_Angeles")
SCHEDULE_PATH = Path(__file__).resolve().parents[2] / "data" / "guess" / "daily_schedule.json"
PUBLIC_BOARD_NAMES_PATH = (
    Path(__file__).resolve().parents[2] / "data" / "guess" / "public_board_names.json"
)
logger = logging.getLogger(__name__)

# `guess_user_games.game_kind` of a day someone played only the first five Daily cards.
# It counts for the streak (570: A) and is not a finished game, so nothing that reads "daily" sees it.
FIVE_CARD_DAY_KIND = "daily_five"

FULL_POINTS = 20
TWO_WAY_POINTS = 10
FOUR_WAY_POINTS = 15
DUO_BASE = 101
MAX_CARD_SECONDS = 120
MAX_OUTCOME_AGE = timedelta(hours=48)

SIDE_GAP = 8
VERSUS_GAP = 8
LEAD_GAP = 5
OPTION_GAP = 10
CHANCE_MID_GAP = 5
EARNED_MISS = 20
LONGEST_LINE = 110

MAX_GROUP_ENTRIES = 30
# 10,000 finished games per PT day is >100x a busy family week yet bounds each
# day's storage if a script floods across new group codes.
MAX_DAILY_ENTRIES = 10_000
RANDOM_GAMES_CURVE_SAMPLE_COUNT = 10_000
REAL_PLAYERS_CURVE_THRESHOLD = 30
GROUP_CODE_RE = re.compile(r"^[a-z0-9]{8,24}$")

_TAP_KINDS = frozenset({"side", "versus", "four", "leader"})
# Preserve the original public import path for callers of guess_daily.
LEADER_PROMPT_ACCEPTED_PHRASES = _LEADER_PHRASES
VERSUS_REQUIRED_PROMPT: str = "Which is more likely?"


def versus_prompt_is_valid(prompt: str) -> bool:
    """Return True iff a ``versus`` prompt uses 'Which is more likely?' or a valid review-score form."""
    from app.utils.guess_review_score_cards import is_review_score_versus_prompt

    cleaned = " ".join(str(prompt or "").split())
    return cleaned == VERSUS_REQUIRED_PROMPT or is_review_score_versus_prompt(cleaned)
_RESERVED_NICKNAMES = frozenset({"the coin", "together", "pure luck"})
_RESERVED_NICKNAME_KEYS = frozenset(
    re.sub(r"\s+", "", name.casefold()) for name in _RESERVED_NICKNAMES
)


def _is_reserved_nickname(clipped: str) -> bool:
    """Return True when `clipped` matches a reserved house name after folding case and spaces."""
    return re.sub(r"\s+", "", clipped.casefold()) in _RESERVED_NICKNAME_KEYS
_EXTRA_LATIN_FOLDS = str.maketrans(
    {
        "ø": "o",
        "ð": "d",
        "đ": "d",
        "þ": "th",
        "ł": "l",
        "ß": "ss",
        "æ": "ae",
        "œ": "oe",
        "ı": "i",
    }
)
_RUDE_WHOLE_TOKENS = frozenset(
    {
        "anal",
        "anus",
        "arse",
        "ass",
        "bastard",
        "bitch",
        "boob",
        "boobs",
        "cock",
        "coon",
        "crap",
        "cum",
        "cunt",
        "damn",
        "dick",
        "dildo",
        "dyke",
        "fag",
        "fgt",
        "fuk",
        "fuck",
        "hell",
        "hoe",
        "homo",
        "jerk",
        "jizz",
        "kike",
        "kunt",
        "milf",
        "nazi",
        "nig",
        "niga",
        "nigg",
        "piss",
        "poop",
        "porn",
        "prick",
        "pube",
        "puss",
        "pussy",
        "rape",
        "retard",
        "semen",
        "sex",
        "shit",
        "slut",
        "spic",
        "suck",
        "tit",
        "tits",
        "tranny",
        "turd",
        "twat",
        "wank",
        "wetback",
        "whore",
        "xxx",
    }
)
_RUDE_SUBSTRINGS = (
    "asshole",
    "bastard",
    "bitch",
    "blowjob",
    "boner",
    "bullshit",
    "cocksuck",
    "cumshot",
    "cunt",
    "dildo",
    "dumbass",
    "faggot",
    "fuck",
    "goddam",
    "handjob",
    "jackoff",
    "jizz",
    "motherfuck",
    "nigga",
    "nigger",
    "penis",
    "porn",
    "pussy",
    "retard",
    "scrotum",
    "shit",
    "slut",
    "testicle",
    "titty",
    "twat",
    "vagina",
    "wanker",
    "whore",
)
_LEET_MAP = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b"})
_LEGACY_EDITION_CODES = frozenset({"c1", "d1"})
_NON_PLAYABLE_OUTCOME_STATUSES = frozenset({"settled", "closed", "voided", "cancelled"})
_EDITION_LOCK_NS = 0x47554553  # 'GUES'
GROUP_LOCK_NS = 0x47525053  # 'GRPS'
_BASE36_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"


class GuessError(Exception):
    """Base domain error for daily /guess."""


class GuessEditionNotFoundError(GuessError):
    """Requested PT day is outside the active window or has no stored edition."""


class GuessEditionUnavailableError(GuessError):
    """Daily schedule cannot produce 15 playable live cards without fabricating."""


class GuessEditionUnscheduledError(GuessEditionUnavailableError):
    """No schedule entry is configured for the requested PT day yet."""


class GuessInvalidGroupCodeError(GuessError):
    """Group code fails format requirements."""


class GuessInvalidSubmissionError(GuessError):
    """Submission fails nickname, answers, or step_times validation."""


class GuessGroupFullError(GuessError):
    """Group already holds the daily per-group ceiling of finished entries."""


class GuessNicknameConflictError(GuessError):
    """Nickname is already taken in this (day, group) with different answers."""


def today_pt(now_utc: Optional[datetime] = None) -> date:
    """Return current Pacific Time calendar date."""
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.astimezone(PT_TZ).date()


def _to_base36(value: int) -> str:
    if value < 0:
        raise ValueError("negative value")
    if value == 0:
        return "0"
    digits: list[str] = []
    n = value
    while n:
        n, rem = divmod(n, 36)
        digits.append(_BASE36_ALPHABET[rem])
    return "".join(reversed(digits))


def edition_code_for_day(day_pt: date) -> str:
    """Short [a-z0-9]{4,6} daily edition code, strictly disjoint from c1/d1."""
    offset = (day_pt - date(2026, 1, 1)).days
    if offset >= 0:
        code = f"p{_to_base36(offset).rjust(3, '0')}"
    else:
        code = f"q{_to_base36(-offset).rjust(3, '0')}"
    if code in _LEGACY_EDITION_CODES or len(code) < 4:
        raise AssertionError(f"Invalid edition code generated: {code!r}")
    return code


def format_as_of_pt(frozen_at: datetime) -> str:
    """Format timestamp in Pacific Time matching `guessPack.test.ts` (`... PT`)."""
    if frozen_at.tzinfo is None:
        frozen_at = frozen_at.replace(tzinfo=timezone.utc)
    local = frozen_at.astimezone(PT_TZ)
    hour_12 = local.hour % 12 or 12
    ampm = "AM" if local.hour < 12 else "PM"
    return local.strftime(f"%a %b {local.day}, {hour_12}:%M {ampm} PT")


def _normalize_nickname_input(raw: Any) -> str:
    if not isinstance(raw, str):
        return ""
    stripped = unicodedata.normalize("NFC", re.sub(r"[\x00-\x1f\x7f]+", " ", raw))
    stripped = stripped.replace("’", "'").replace("‘", "'").replace("ʼ", "'")
    collapsed = re.sub(r"\s+", " ", stripped).strip()
    if not collapsed:
        return ""
    return collapsed[:12].strip()


def clean_nickname(raw: Any) -> str:
    """Mirror daily nickname cleanup while preserving accented Latin letters and periods."""
    clipped = _normalize_nickname_input(raw)
    if not clipped or _is_reserved_nickname(clipped):
        return ""
    return clipped


def _fold_nickname_letter(ch: str) -> str:
    if not unicodedata.category(ch).startswith("L"):
        return ""
    nfd = unicodedata.normalize("NFD", ch.lower().translate(_EXTRA_LATIN_FOLDS))
    plain = "".join(c for c in nfd if unicodedata.category(c) != "Mn")
    if plain and all("a" <= c <= "z" for c in plain):
        return plain
    return ""


def _is_allowed_nickname_char(ch: str) -> bool:
    if ch in " .'-" or (ch.isascii() and ch.isdigit()):
        return True
    return bool(_fold_nickname_letter(ch))


def is_allowed_nickname_chars(raw: Any) -> bool:
    """Return True when normalized nickname uses only digits, punctuation, or a-z-folding letters."""
    clipped = _normalize_nickname_input(raw)
    if not clipped:
        return False
    return all(_is_allowed_nickname_char(ch) for ch in clipped) and any(
        (ch.isascii() and ch.isdigit()) or bool(_fold_nickname_letter(ch))
        for ch in clipped
    )


def _fold_latin_to_ascii(text: str) -> str:
    folded = text.lower().translate(_EXTRA_LATIN_FOLDS)
    nfd = unicodedata.normalize("NFD", folded)
    return "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")


def _token_hits_rude(tok: str) -> bool:
    if not tok:
        return False
    tok_leet = tok.translate(_LEET_MAP)
    if tok in _RUDE_WHOLE_TOKENS or tok_leet in _RUDE_WHOLE_TOKENS:
        return True
    return any(stem in tok or stem in tok_leet for stem in _RUDE_SUBSTRINGS)


def _is_rude_nickname(nickname: str) -> bool:
    folded = _fold_latin_to_ascii(nickname)
    tokens = re.findall(r"[a-z0-9]+", folded)
    if not tokens:
        return False

    # Check each whole token as written (plus leetspeak), never joining full words
    # like "Matt Watson" -> "mattwatson".
    for tok in tokens:
        if _token_hits_rude(tok):
            return True

    # Join contiguous runs ONLY of 1–2 character tokens to catch spaced-out evasion
    # such as "f u c k", "fu ck", "f.u.c.k", or "5 h 1 7".
    short_run: list[str] = []
    for tok in tokens:
        if len(tok) <= 2:
            short_run.append(tok)
        else:
            if len(short_run) >= 2 and _token_hits_rude("".join(short_run)):
                return True
            short_run = []
    if len(short_run) >= 2 and _token_hits_rude("".join(short_run)):
        return True

    return False


def validate_nickname(raw: Any) -> tuple[str, Optional[str]]:
    """Validate and clean a board nickname, returning `(clean, refusal_reason)`."""
    if not isinstance(raw, str):
        return "", "Please pick a nickname using letters or numbers."
    clipped = _normalize_nickname_input(raw)
    if not clipped:
        return "", "Please type a valid nickname."
    if _is_reserved_nickname(clipped):
        return "", "That name is taken by the house. Please pick another nickname."
    if not is_allowed_nickname_chars(clipped):
        return (
            "",
            "Names can use only letters, numbers, spaces, periods, apostrophes, and hyphens. Please pick another.",
        )
    if _is_rude_nickname(clipped):
        return "", "Please pick another nickname for the board."
    return clipped, None


def validate_group_code(group_code: str) -> str:
    """Validate and return canonical lowercase group code."""
    if not isinstance(group_code, str) or not GROUP_CODE_RE.fullmatch(group_code):
        raise GuessInvalidGroupCodeError(
            "Group code must be 8 to 24 lowercase letters or digits."
        )
    return group_code


_SCHEDULE_CACHE: dict[Path, tuple[int, int, dict[str, Any]]] = {}
_OVERRIDE_COOLDOWN: dict[tuple[Any, ...], datetime] = {}
_OVERRIDE_RETRY_COOLDOWN = timedelta(minutes=10)


def load_daily_schedule(path: Optional[Path] = None) -> dict[str, Any]:
    """Load the repo-checked weekly schedule JSON (cached per path by mtime and size)."""
    target_path = SCHEDULE_PATH if path is None else path
    try:
        st = target_path.stat()
    except OSError:
        st = None
    cache_key = target_path.resolve() if hasattr(target_path, "resolve") else target_path
    if st is not None:
        cached = _SCHEDULE_CACHE.get(cache_key)
        if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
            return cached[2]
    with target_path.open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict) or not isinstance(data.get("days"), dict):
        raise GuessEditionUnavailableError("Invalid daily schedule structure.")
    if st is not None:
        _SCHEDULE_CACHE[cache_key] = (st.st_mtime_ns, st.st_size, data)
    return data


def _override_cooldown_key(
    db: AsyncSession,
    day: date,
    existing: GuessDailyEdition,
    raw_day_entry: Mapping[str, Any],
) -> tuple[Any, ...]:
    """Build a per-process cooldown key scoped to this frozen row and scheduled entry."""
    bind = None
    if hasattr(db, "get_bind"):
        try:
            bind = db.get_bind()
        except Exception:
            bind = None
    elif hasattr(db, "bind"):
        bind = db.bind
    frozen_stamp = existing.frozen_at.isoformat() if existing.frozen_at is not None else ""
    entry_sig = hashlib.sha256(
        json.dumps(raw_day_entry, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:16]
    return (
        day,
        id(bind) if bind is not None else 0,
        int(getattr(existing, "id", None) or 0),
        str(getattr(existing, "edition_code", "")),
        frozen_stamp,
        entry_sig,
    )


def _override_in_cooldown(key: tuple[Any, ...], now: datetime) -> bool:
    tried_at = _OVERRIDE_COOLDOWN.get(key)
    if tried_at is None:
        return False
    return timedelta(0) <= (now - tried_at) < _OVERRIDE_RETRY_COOLDOWN


def _seeded_rng(seed_str: str):
    """Mulberry32-style seeded pseudo-random generator for reproducible draws."""
    digest = hashlib.sha256(seed_str.encode("utf-8")).digest()
    state = int.from_bytes(digest[:4], "big")

    def _next() -> float:
        nonlocal state
        state = (state + 0x6D2B79F5) & 0xFFFFFFFF
        t = state
        t = ((t ^ (t >> 15)) * (t | 1)) & 0xFFFFFFFF
        t = (t ^ ((t + (((t ^ (t >> 7)) * (t | 61)) & 0xFFFFFFFF)) & 0xFFFFFFFF)) & 0xFFFFFFFF
        return ((t ^ (t >> 14)) & 0xFFFFFFFF) / 4294967296.0

    return _next


# ---------------------------------------------------------------------------
# Scoring — exact mirror of frontend/lib/guess/engine.ts
# ---------------------------------------------------------------------------


def is_tap(card: Mapping[str, Any]) -> bool:
    return card.get("kind") in _TAP_KINDS


def option_count(card: Mapping[str, Any]) -> int:
    if card.get("kind") == "side":
        return 2
    return len(card.get("options") or ())


def full_points(card: Mapping[str, Any]) -> int:
    if not is_tap(card):
        return FULL_POINTS
    return TWO_WAY_POINTS if option_count(card) <= 2 else FOUR_WAY_POINTS


def max_guess(card: Mapping[str, Any]) -> int:
    if is_tap(card):
        return option_count(card) - 1
    kind = card.get("kind")
    if kind == "chance":
        return 100
    if kind == "count":
        return int(card["max"])
    if kind == "duo":
        return 100 * DUO_BASE + 100
    raise ValueError(f"Unknown card kind: {kind!r}")


def is_valid_guess(card: Mapping[str, Any], guess: Any) -> bool:
    if isinstance(guess, bool) or not isinstance(guess, int):
        return False
    if guess < 0 or guess > max_guess(card):
        return False
    if card.get("kind") == "duo":
        return (guess // DUO_BASE) <= 100 and (guess % DUO_BASE) <= 100
    return True


def full_guess(card: Mapping[str, Any]) -> int:
    kind = card.get("kind")
    if kind == "side":
        return 1 if int(card["answer"]) > 50 else 0
    if kind in {"versus", "leader"}:
        options = card["options"]
        best = 0
        for idx, opt in enumerate(options):
            if int(opt["percent"]) > int(options[best]["percent"]):
                best = idx
        return best
    if kind == "four":
        return list(card["options"]).index(int(card["answer"]))
    if kind == "duo":
        parts = card["parts"]
        return int(parts[0]["answer"]) * DUO_BASE + int(parts[1]["answer"])
    return int(card["answer"])


def _slider_points(miss: int, step: int) -> int:
    return max(0, FULL_POINTS - step * miss)


def points_for(card: Mapping[str, Any], guess: Any) -> int:
    if not is_valid_guess(card, guess):
        return 0
    if is_tap(card):
        return full_points(card) if guess == full_guess(card) else 0
    kind = card.get("kind")
    if kind == "chance":
        return _slider_points(abs(guess - int(card["answer"])), 1)
    if kind == "count":
        return _slider_points(abs(guess - int(card["answer"])), int(card["step"]))
    if kind == "duo":
        a, b = divmod(guess, DUO_BASE)
        first = _slider_points(abs(a - int(card["parts"][0]["answer"])), 1)
        second = _slider_points(abs(b - int(card["parts"][1]["answer"])), 1)
        # Match JS Math.round((first + second) / 2) half-up behavior.
        return (first + second + 1) // 2
    return 0


def clean_step_times(pack: Mapping[str, Any], raw_times: Any) -> list[int]:
    """Validate and cap per-step decision seconds to MAX_CARD_SECONDS per card."""
    steps = pack.get("steps") or []
    per_round = int(pack.get("perRound") or 5)
    cap = per_round * MAX_CARD_SECONDS
    if not isinstance(raw_times, Sequence) or isinstance(raw_times, (str, bytes)):
        raise GuessInvalidSubmissionError("step_times must be a list of integers.")
    if len(raw_times) != len(steps):
        raise GuessInvalidSubmissionError(f"Expected {len(steps)} step_times.")
    cleaned: list[int] = []
    for val in raw_times:
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise GuessInvalidSubmissionError("Each step time must be a non-negative integer.")
        cleaned.append(min(cap, val))
    return cleaned


def score_step_labels(
    pack: Mapping[str, Any],
    answers: Sequence[int],
    step_points: Sequence[int],
) -> list[str]:
    """Mirror frontend `stepScoreLabel`: 'R of C' for all-tap steps, else step points."""
    cards = pack.get("cards") or []
    steps = pack.get("steps") or []
    per_round = int(pack.get("perRound") or 5)
    labels: list[str] = []
    for step_idx in range(len(steps)):
        start = step_idx * per_round
        end = min(len(cards), start + per_round)
        step_cards = cards[start:end]
        if step_cards and all(is_tap(c) for c in step_cards):
            right = 0
            for offset, card in enumerate(step_cards):
                idx = start + offset
                guess = answers[idx] if idx < len(answers) else None
                if points_for(card, guess) == full_points(card):
                    right += 1
            labels.append(f"{right} of {len(step_cards)}")
        else:
            pts = int(step_points[step_idx]) if step_idx < len(step_points) else 0
            labels.append(str(pts))
    return labels


def score_answers(
    pack: Mapping[str, Any],
    answers: Sequence[Any],
    step_times: Sequence[Any],
) -> dict[str, Any]:
    """Server-side validation and scoring of a completed game submission."""
    cards = pack.get("cards") or []
    steps = pack.get("steps") or []
    per_round = int(pack.get("perRound") or 5)
    if (
        not isinstance(answers, Sequence)
        or isinstance(answers, (str, bytes))
        or len(answers) != len(cards)
    ):
        raise GuessInvalidSubmissionError(f"Expected exactly {len(cards)} answers.")

    validated_answers: list[int] = []
    card_points: list[int] = []
    for idx, (card, guess) in enumerate(zip(cards, answers, strict=True)):
        if not is_valid_guess(card, guess):
            raise GuessInvalidSubmissionError(f"Invalid answer at card index {idx}.")
        validated_answers.append(guess)
        card_points.append(points_for(card, guess))

    validated_times = clean_step_times(pack, step_times)
    step_points = [
        sum(card_points[s * per_round : (s + 1) * per_round])
        for s in range(len(steps))
    ]
    step_labels = score_step_labels(pack, validated_answers, step_points)
    return {
        "answers": validated_answers,
        "step_times": validated_times,
        "card_points": card_points,
        "step_points": step_points,
        "step_labels": step_labels,
        "points": sum(step_points),
        "total_time_seconds": sum(validated_times),
    }


def score_solo_answers(
    pack: Mapping[str, Any],
    answers: Sequence[Any],
    step_times: Sequence[Any],
) -> dict[str, Any]:
    """Server-side validation & scoring for a solo finish (5 Easy cards or full 15)."""
    cards = pack.get("cards") or []
    steps = pack.get("steps") or []
    per_round = int(pack.get("perRound") or 5)
    if (
        not isinstance(answers, Sequence)
        or isinstance(answers, (str, bytes))
        or len(answers) not in (per_round, len(cards))
    ):
        raise GuessInvalidSubmissionError(
            f"Expected {per_round} answers (Step 1) or {len(cards)} answers (full game)."
        )

    completed_steps = 1 if len(answers) == per_round else len(steps)
    if completed_steps < 1 or len(steps) < completed_steps or len(cards) < len(answers):
        raise GuessInvalidSubmissionError("Edition pack is incomplete.")

    if not isinstance(step_times, Sequence) or isinstance(step_times, (str, bytes)):
        raise GuessInvalidSubmissionError("step_times must be a list of integers.")
    if len(step_times) != completed_steps:
        raise GuessInvalidSubmissionError(f"Expected {completed_steps} step_times.")

    cap = per_round * MAX_CARD_SECONDS
    validated_times: list[int] = []
    for val in step_times:
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise GuessInvalidSubmissionError("Each step time must be a non-negative integer.")
        validated_times.append(min(cap, val))

    target_cards = cards[: len(answers)]
    validated_answers: list[int] = []
    card_points: list[int] = []
    for idx, (card, guess) in enumerate(zip(target_cards, answers, strict=True)):
        if not is_valid_guess(card, guess):
            raise GuessInvalidSubmissionError(f"Invalid answer at card index {idx}.")
        validated_answers.append(guess)
        card_points.append(points_for(card, guess))

    step_points = [
        sum(card_points[s * per_round : (s + 1) * per_round])
        for s in range(completed_steps)
    ]
    step_labels = score_step_labels(
        {"cards": target_cards, "steps": steps[:completed_steps], "perRound": per_round},
        validated_answers,
        step_points,
    )
    return {
        "completed_steps": completed_steps,
        "cards_scored": len(validated_answers),
        "played_today": True,
        "answers": validated_answers,
        "step_times": validated_times,
        "card_points": card_points,
        "step_points": step_points,
        "step_labels": step_labels,
        "points": sum(step_points),
        "total_time_seconds": sum(validated_times),
    }


def attach_follow_targets_to_pack(
    pack: Mapping[str, Any],
    source_snapshot: Optional[Sequence[Mapping[str, Any]]],
) -> dict[str, Any]:
    """Return a non-mutating copy of `pack` with answer-free `follow_targets` on every card.

    Each target exposes ONLY `(market_id, short, topic)` derived from the day's frozen
    provenance record and public card label/topic — never percent, probability, or answer.
    """
    pack_copy = copy.deepcopy(dict(pack))
    mids_by_card: dict[str, list[int]] = {}
    for row in source_snapshot or ():
        if not isinstance(row, Mapping) or row.get("_writer_meta"):
            continue
        card_id = row.get("card_id")
        market_id = row.get("market_id")
        if (
            not isinstance(card_id, str)
            or not card_id
            or isinstance(market_id, bool)
            or not isinstance(market_id, int)
        ):
            continue
        bucket = mids_by_card.setdefault(card_id, [])
        if market_id not in bucket:
            bucket.append(market_id)

    for card in pack_copy.get("cards") or ():
        if not isinstance(card, dict):
            continue
        card_id = str(card.get("id") or "")
        topic = str(card.get("topic") or "")
        short_default = str(card.get("short") or "")
        unique_mids = mids_by_card.get(card_id, [])
        options = card.get("options")
        if (
            card.get("kind") == "versus"
            and len(unique_mids) == 2
            and isinstance(options, Sequence)
            and len(options) == 2
        ):
            follow_targets = [
                {
                    "market_id": mid,
                    "short": str(
                        (opt.get("short") if isinstance(opt, Mapping) else None) or short_default
                    ),
                    "topic": topic,
                }
                for mid, opt in zip(unique_mids, options, strict=True)
            ]
        else:
            follow_targets = [
                {
                    "market_id": mid,
                    "short": short_default,
                    "topic": topic,
                }
                for mid in unique_mids
            ]
        card["follow_targets"] = follow_targets

    return pack_copy


# ---------------------------------------------------------------------------
# Resolving live site-printed market details into a frozen daily pack
# ---------------------------------------------------------------------------


async def load_site_market_details(
    db: AsyncSession, market_ids: Sequence[int]
) -> dict[int, dict[str, Any]]:
    """Fetch each referenced market via the site's verified-title detail reader."""
    from app.routes.futures import REPRESENTATION_VERIFIED_TITLE, get_futures_market

    details: dict[int, dict[str, Any]] = {}
    for mid in sorted({int(m) for m in market_ids}):
        try:
            detail = await get_futures_market(
                market_id=mid, db=db, representation=REPRESENTATION_VERIFIED_TITLE
            )
        except HTTPException as exc:
            if exc.status_code == 404:
                continue
            raise
        if isinstance(detail, dict):
            details[mid] = detail
    return details


def _parse_utc_datetime(raw: Any) -> Optional[datetime]:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    if isinstance(raw, str):
        text_val = raw.strip()
        if not text_val:
            return None
        try:
            parsed = datetime.fromisoformat(text_val.replace("Z", "+00:00"))
        except ValueError:
            return None
        return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
    return None


def _norm_outcome_name(name: Any) -> str:
    if not isinstance(name, str):
        return ""
    return re.sub(r"\s+", " ", name.replace("’", "'").replace("‘", "'")).strip().casefold()


def _detail_is_open(detail: Mapping[str, Any], reference_time: datetime) -> bool:
    if detail.get("status") != "open":
        return False
    end_date = _parse_utc_datetime(detail.get("end_date"))
    resolution_date = _parse_utc_datetime(detail.get("resolution_date"))
    if any(
        deadline is not None and deadline <= reference_time
        for deadline in (end_date, resolution_date)
    ):
        return False
    sport_cat = detail.get("sport_category") or detail.get("llm_sport_category")
    return is_title_implied_stale(
        detail.get("name"),
        sport_cat,
        reference_time,
        resolution_date=resolution_date or end_date,
    ) is None


def _read_outcome_percent(
    market_details: Mapping[int, Mapping[str, Any]],
    market_id: int,
    outcome_name: str,
    reference_time: datetime,
    *,
    refusal_reason_out: Optional[list[str]] = None,
) -> Optional[tuple[int, float, int, str, str]]:
    """Return `(pct_1_99, raw_prob, outcome_id, representation, last_updated_iso)` from site detail."""
    def _reject(reason: str) -> None:
        if refusal_reason_out is not None:
            refusal_reason_out.append(reason)

    ref_utc = reference_time if reference_time.tzinfo is not None else reference_time.replace(tzinfo=timezone.utc)
    detail = market_details.get(int(market_id))
    if not isinstance(detail, Mapping) or not _detail_is_open(detail, ref_utc):
        _reject(f"market_not_playable:{market_id}")
        return None

    target_norm = _norm_outcome_name(outcome_name)
    if not target_norm:
        _reject(f"missing_outcome_name:{market_id}")
        return None

    for outcome in detail.get("outcomes") or ():
        if not isinstance(outcome, Mapping):
            continue
        if _norm_outcome_name(outcome.get("name")) != target_norm:
            continue
        oid_label = outcome.get("id") or outcome_name
        if outcome.get("is_winner") is True or outcome.get("is_out") is True:
            _reject(f"outcome_settled:{market_id}:{oid_label}")
            return None
        if outcome.get("status") in _NON_PLAYABLE_OUTCOME_STATUSES:
            _reject(f"outcome_inactive:{market_id}:{oid_label}")
            return None
        if outcome.get("kalshi_no_bid"):
            _reject(f"kalshi_no_bid:{market_id}:{oid_label}")
            return None
        source_mark = outcome.get("source_mark")
        if isinstance(source_mark, Mapping) and source_mark.get("state") in {
            "unsupported",
            "settled",
        }:
            _reject(f"source_mark_unsupported:{market_id}:{oid_label}")
            return None

        lu_dt = _parse_utc_datetime(outcome.get("last_updated"))
        if lu_dt is None:
            _reject(f"missing_or_invalid_last_updated:{market_id}:{oid_label}")
            return None
        age = ref_utc - lu_dt
        if age > MAX_OUTCOME_AGE:
            age_hours = round(age.total_seconds() / 3600.0, 2)
            _reject(f"stale_last_updated:{market_id}:{oid_label}:{age_hours}h")
            return None

        raw_p = outcome.get("probability")
        if (
            raw_p is None
            or isinstance(raw_p, bool)
            or not isinstance(raw_p, (int, float, Decimal))
            or not math.isfinite(float(raw_p))
        ):
            _reject(f"invalid_probability:{market_id}:{oid_label}")
            return None
        prob = float(raw_p)
        if not (0.0 < prob < 1.0):
            _reject(f"probability_out_of_range:{market_id}:{oid_label}")
            return None

        rp = outcome.get("rendered_percent")
        if isinstance(rp, str) and rp.strip() in {"<1%", ">99%"}:
            _reject(f"extreme_percent:{market_id}:{oid_label}")
            return None
        if isinstance(rp, int) and not isinstance(rp, bool):
            pct: Optional[int] = rp
        elif isinstance(rp, float) and math.isfinite(rp) and rp.is_integer():
            pct = int(rp)
        elif rp is None:
            pct = site_rendered_percent(prob)
        else:
            _reject(f"invalid_rendered_percent:{market_id}:{oid_label}")
            return None

        if pct is None or pct <= 0 or pct >= 100:
            _reject(f"extreme_percent:{market_id}:{oid_label}")
            return None
        rep = str(detail.get("representation") or "source")
        return pct, prob, int(outcome.get("id") or 0), rep, lu_dt.isoformat()
    _reject(f"outcome_not_found:{market_id}:{outcome_name}")
    return None


def _build_four_options(
    answer: int, seed_str: str, answer_slot: Optional[int] = None
) -> Optional[list[int]]:
    """Build 4 ascending percentages in [1..99] with >= OPTION_GAP separation."""
    if not (1 <= answer <= 99):
        return None

    def _fits_slot(slot: int) -> bool:
        return answer - slot * OPTION_GAP >= 1 and answer + (3 - slot) * OPTION_GAP <= 99

    if answer_slot is not None:
        if (
            isinstance(answer_slot, bool)
            or not isinstance(answer_slot, int)
            or not (0 <= answer_slot <= 3)
            or not _fits_slot(answer_slot)
        ):
            return None
        slot = answer_slot
    else:
        valid_slots = [s for s in range(4) if _fits_slot(s)]
        if not valid_slots:
            return None
        rng_pick = _seeded_rng(f"four-slot:{seed_str}:{answer}")
        slot = valid_slots[int(rng_pick() * len(valid_slots)) % len(valid_slots)]

    rng = _seeded_rng(f"four:{seed_str}:{answer}:{slot}")
    opts = [0, 0, 0, 0]
    opts[slot] = answer
    for i in range(slot - 1, -1, -1):
        max_here = opts[i + 1] - OPTION_GAP
        min_here = 1 + i * OPTION_GAP
        span = max(0, max_here - min_here)
        step_down = min(span, 2 + int(rng() * 10))
        opts[i] = max(min_here, max_here - step_down)
    for i in range(slot + 1, 4):
        min_here = opts[i - 1] + OPTION_GAP
        max_here = 99 - (3 - i) * OPTION_GAP
        span = max(0, max_here - min_here)
        step_up = min(span, 2 + int(rng() * 10))
        opts[i] = min(max_here, min_here + step_up)
    if (
        len(set(opts)) != 4
        or opts.count(answer) != 1
        or any(not (1 <= x <= 99) for x in opts)
        or any(b - a < OPTION_GAP for a, b in zip(opts, opts[1:]))
    ):
        return None
    return opts


def _base_card_dict(template: Mapping[str, Any]) -> dict[str, Any]:
    card: dict[str, Any] = {
        "id": str(template["id"]),
        "kind": str(template["kind"]),
        "flavor": "straight" if template["kind"] == "chance" else str(template["kind"]),
        "ours": str(template["kind"]) == "versus",
        "topic": str(template["topic"]),
        "emoji": str(template["emoji"]),
        "prompt": str(template["prompt"]),
        "short": str(template["short"]),
        "context": str(template["context"]),
    }
    if template.get("sub"):
        from app.utils.daily_label_set import is_placeholder_card_text

        if not is_placeholder_card_text(template["sub"]):
            card["sub"] = str(template["sub"])
    return card


def _place_winner_at_slot(
    built_opts: Sequence[dict[str, Any]],
    provenance: Sequence[dict[str, Any]],
    *,
    winner_idx: int,
    target_slot: int,
    seed_str: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Place `(built_opts[winner_idx], provenance[winner_idx])` at `target_slot` cleanly."""
    pairs = list(zip(built_opts, provenance))
    winner = pairs.pop(winner_idx)
    if len(pairs) > 1:
        rng = _seeded_rng(seed_str)
        for i in range(len(pairs) - 1, 0, -1):
            j = int(rng() * (i + 1)) % (i + 1)
            pairs[i], pairs[j] = pairs[j], pairs[i]
    pairs.insert(target_slot, winner)
    return [dict(p[0]) for p in pairs], [dict(p[1]) for p in pairs]


def resolve_card_from_markets(
    template: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
    reference_time: datetime,
    *,
    day_seed: str,
    answer_slot_override: Optional[int] = None,
    refusal_reasons_out: Optional[list[str]] = None,
) -> Optional[tuple[dict[str, Any], list[dict[str, Any]]]]:
    """Resolve one scheduled card template against live site-printed market details."""
    def _reject_card(reason: str) -> None:
        if refusal_reasons_out is not None:
            refusal_reasons_out.append(reason)

    from app.utils.daily_label_set import is_placeholder_card_text

    kind = str(template["kind"])
    card = _base_card_dict(template)
    if is_placeholder_card_text(card["prompt"]):
        _reject_card(f"card_no_words:{card['id']}")
        return None
    provenance: list[dict[str, Any]] = []

    if kind == "side":
        extras = list(template.get("extras") or [])
        if len(extras) != 2:
            _reject_card(f"invalid_extras:{card['id']}")
            return None
        src = template["source"]
        resolved = _read_outcome_percent(
            market_details,
            int(src["market_id"]),
            str(src["outcome_name"]),
            reference_time,
            refusal_reason_out=refusal_reasons_out,
        )
        if resolved is None:
            return None
        pct, raw_prob, outcome_id, rep, lu_iso = resolved
        if abs(pct - 50) < SIDE_GAP:
            _reject_card(f"side_gap:{card['id']}")
            return None
        card["extras"] = [str(e) for e in extras]
        card["answer"] = pct
        provenance.append(
            {
                "card_id": card["id"],
                "market_id": int(src["market_id"]),
                "outcome_id": outcome_id,
                "outcome_name": str(src["outcome_name"]),
                "probability": raw_prob,
                "percent": pct,
                "representation": rep,
                "outcome_last_updated": lu_iso,
            }
        )
        return card, provenance

    if kind == "versus":
        if not versus_prompt_is_valid(card["prompt"]):
            _reject_card(f"versus_prompt_wrong_form:{card['id']}")
            return None
        raw_opts = template.get("options") or []
        if len(raw_opts) != 2:
            _reject_card(f"invalid_options:{card['id']}")
            return None
        built_opts: list[dict[str, Any]] = []
        for opt in raw_opts:
            resolved = _read_outcome_percent(
                market_details,
                int(opt["market_id"]),
                str(opt["outcome_name"]),
                reference_time,
                refusal_reason_out=refusal_reasons_out,
            )
            if resolved is None:
                return None
            pct, raw_prob, outcome_id, rep, lu_iso = resolved
            built_opts.append(
                {
                    "label": str(opt["label"]),
                    "short": str(opt["short"]),
                    "emoji": str(opt["emoji"]),
                    "percent": pct,
                }
            )
            provenance.append(
                {
                    "card_id": card["id"],
                    "market_id": int(opt["market_id"]),
                    "outcome_id": outcome_id,
                    "outcome_name": str(opt["outcome_name"]),
                    "probability": raw_prob,
                    "percent": pct,
                    "representation": rep,
                    "outcome_last_updated": lu_iso,
                }
            )
        if abs(built_opts[0]["percent"] - built_opts[1]["percent"]) < VERSUS_GAP:
            _reject_card(f"versus_gap:{card['id']}")
            return None
        if answer_slot_override is not None:
            if (
                isinstance(answer_slot_override, bool)
                or not isinstance(answer_slot_override, int)
                or not (0 <= answer_slot_override <= 1)
            ):
                _reject_card(f"invalid_answer_slot:{card['id']}")
                return None
            winner_idx = 0 if built_opts[0]["percent"] >= built_opts[1]["percent"] else 1
            built_opts, provenance = _place_winner_at_slot(
                built_opts,
                provenance,
                winner_idx=winner_idx,
                target_slot=answer_slot_override,
                seed_str=f"{day_seed}:{card['id']}:versus",
            )
        card["options"] = built_opts
        reveal_faults = validate_daily_versus_reveal(card)
        if reveal_faults:
            _reject_card(f"{reveal_faults[0]}:{card['id']}")
            return None
        return card, provenance

    if kind == "four":
        extras = list(template.get("extras") or [])
        if len(extras) != 2:
            _reject_card(f"invalid_extras:{card['id']}")
            return None
        src = template["source"]
        resolved = _read_outcome_percent(
            market_details,
            int(src["market_id"]),
            str(src["outcome_name"]),
            reference_time,
            refusal_reason_out=refusal_reasons_out,
        )
        if resolved is None:
            return None
        pct, raw_prob, outcome_id, rep, lu_iso = resolved
        slot = answer_slot_override if answer_slot_override is not None else template.get("answer_slot")
        four_opts = _build_four_options(pct, f"{day_seed}:{card['id']}", answer_slot=slot)
        if four_opts is None:
            _reject_card(f"four_options:{card['id']}")
            return None
        card["extras"] = [str(e) for e in extras]
        card["answer"] = pct
        card["options"] = four_opts
        provenance.append(
            {
                "card_id": card["id"],
                "market_id": int(src["market_id"]),
                "outcome_id": outcome_id,
                "outcome_name": str(src["outcome_name"]),
                "probability": raw_prob,
                "percent": pct,
                "representation": rep,
                "outcome_last_updated": lu_iso,
            }
        )
        return card, provenance

    if kind == "leader":
        from app.utils.guess_review_score_cards import is_low_end_review_leader_prompt

        if not leader_prompt_is_valid(card["prompt"]):
            _reject_card(f"leader_prompt_wrong_form:{card['id']}")
            return None
        allow_cross_market_leader = is_low_end_review_leader_prompt(card["prompt"])
        top_market_id = template.get("market_id")
        if not allow_cross_market_leader and top_market_id is None:
            _reject_card(f"missing_leader_market_id:{card['id']}")
            return None
        raw_opts = template.get("options") or []
        if len(raw_opts) != 4:
            _reject_card(f"invalid_options:{card['id']}")
            return None
        built_opts = []
        for opt in raw_opts:
            opt_raw_mid = opt.get("market_id") if isinstance(opt, Mapping) else None
            if not allow_cross_market_leader and opt_raw_mid is not None and int(opt_raw_mid) != int(top_market_id):
                _reject_card(f"leader_cross_market_not_allowed:{card['id']}")
                return None
            raw_mid = opt_raw_mid if opt_raw_mid is not None else top_market_id
            if raw_mid is None:
                _reject_card(f"missing_leader_market_id:{card['id']}")
                return None
            opt_market_id = int(raw_mid)
            resolved = _read_outcome_percent(
                market_details,
                opt_market_id,
                str(opt["outcome_name"]),
                reference_time,
                refusal_reason_out=refusal_reasons_out,
            )
            if resolved is None:
                return None
            pct, raw_prob, outcome_id, rep, lu_iso = resolved
            built_opts.append(
                {
                    "label": str(opt["label"]),
                    "short": str(opt["short"]),
                    "emoji": str(opt["emoji"]),
                    "percent": pct,
                }
            )
            provenance.append(
                {
                    "card_id": card["id"],
                    "market_id": opt_market_id,
                    "outcome_id": outcome_id,
                    "outcome_name": str(opt["outcome_name"]),
                    "probability": raw_prob,
                    "percent": pct,
                    "representation": rep,
                    "outcome_last_updated": lu_iso,
                }
            )
        if len({o["label"] for o in built_opts}) != 4:
            _reject_card(f"leader_duplicate_labels:{card['id']}")
            return None
        independent = bool(template.get("independent", False))
        if not independent and sum(o["percent"] for o in built_opts) > 100:
            _reject_card(f"leader_sum_over_100:{card['id']}")
            return None
        top_two = sorted((o["percent"] for o in built_opts), reverse=True)[:2]
        if top_two[0] - top_two[1] < LEAD_GAP:
            _reject_card(f"leader_gap:{card['id']}")
            return None
        if answer_slot_override is not None:
            if (
                isinstance(answer_slot_override, bool)
                or not isinstance(answer_slot_override, int)
                or not (0 <= answer_slot_override <= 3)
            ):
                _reject_card(f"invalid_answer_slot:{card['id']}")
                return None
            winner_idx = max(range(4), key=lambda i: built_opts[i]["percent"])
            built_opts, provenance = _place_winner_at_slot(
                built_opts,
                provenance,
                winner_idx=winner_idx,
                target_slot=answer_slot_override,
                seed_str=f"{day_seed}:{card['id']}:leader",
            )
        card["independent"] = independent
        card["options"] = built_opts
        return card, provenance

    if kind == "chance":
        extras = list(template.get("extras") or [])
        if len(extras) != 2:
            _reject_card(f"invalid_extras:{card['id']}")
            return None
        src = template["source"]
        resolved = _read_outcome_percent(
            market_details,
            int(src["market_id"]),
            str(src["outcome_name"]),
            reference_time,
            refusal_reason_out=refusal_reasons_out,
        )
        if resolved is None:
            return None
        pct, raw_prob, outcome_id, rep, lu_iso = resolved
        if abs(pct - 50) < CHANCE_MID_GAP:
            _reject_card(f"chance_mid_gap:{card['id']}")
            return None
        want_high = pct + EARNED_MISS <= 100
        want_low = pct - EARNED_MISS >= 0
        raw_high = str(template.get("roastHigh") or "").strip()
        raw_low = str(template.get("roastLow") or "").strip()
        if want_high and (not raw_high or len(raw_high) > LONGEST_LINE):
            _reject_card(f"roast_high_invalid:{card['id']}")
            return None
        if want_low and (not raw_low or len(raw_low) > LONGEST_LINE):
            _reject_card(f"roast_low_invalid:{card['id']}")
            return None
        card["extras"] = [str(e) for e in extras]
        card["answer"] = pct
        if want_high:
            card["roastHigh"] = raw_high
        if want_low:
            card["roastLow"] = raw_low
        provenance.append(
            {
                "card_id": card["id"],
                "market_id": int(src["market_id"]),
                "outcome_id": outcome_id,
                "outcome_name": str(src["outcome_name"]),
                "probability": raw_prob,
                "percent": pct,
                "representation": rep,
                "outcome_last_updated": lu_iso,
            }
        )
        return card, provenance

    _reject_card(f"unknown_kind:{card['id']}")
    return None


def _draw_coin_taps(cards: Sequence[Mapping[str, Any]], seed_str: str) -> list[Optional[int]]:
    """Draw fair ordinary coin flips (2-3/5 Easy, exact 1/5 Medium, None Hard)."""
    rng = _seeded_rng(f"coin:{seed_str}")
    # Step 0: indices 0..4 (2-way taps)
    for _ in range(128):
        easy = [1 if rng() >= 0.5 else 0 for _ in range(5)]
        right = sum(1 for i in range(5) if easy[i] == full_guess(cards[i]))
        if right in (2, 3) and 0 < sum(easy) < 5:
            break
    else:
        easy = [
            full_guess(cards[0]),
            full_guess(cards[1]),
            1 - full_guess(cards[2]),
            1 - full_guess(cards[3]),
            1 - full_guess(cards[4]),
        ]

    # Step 1: indices 5..9 (4-way taps) -> ordinary coin gets 1 of 5 right.
    for _ in range(256):
        med = [int(rng() * 4) % 4 for _ in range(5)]
        right = sum(1 for i in range(5, 10) if med[i - 5] == full_guess(cards[i]))
        if right == 1:
            break
    else:
        med = [
            full_guess(cards[5]),
            *((full_guess(cards[i]) + 1) % 4 for i in range(6, 10)),
        ]

    return [*easy, *med, None, None, None, None, None]


def _draw_coin_sliders(cards: Sequence[Mapping[str, Any]], seed_str: str) -> list[Optional[int]]:
    """Draw one deterministic slider guess per slider card (None on tap cards).

    Decision 742: plain draw — draw once from the day's seeded generator and
    keep it as it falls, with no redraw loop and no read of any card's answer.
    """
    rng = _seeded_rng(f"coin_sliders:{seed_str}")
    out: list[Optional[int]] = [None] * len(cards)
    for idx, card in enumerate(cards):
        if is_tap(card):
            continue
        upper = max_guess(card)
        out[idx] = min(upper, int(rng() * (upper + 1)))
    return out


def _slider_middle_guess(card: Mapping[str, Any]) -> int:
    """Return the middle slider guess used by sets built before Call 212."""
    kind = card.get("kind")
    if kind == "count":
        return max(0, max_guess(card) // 2)
    if kind == "duo":
        return 50 * DUO_BASE + 50
    return 50


def pure_luck_answers_for_pack(pack: Mapping[str, Any]) -> list[int]:
    """Resolve Pure Luck's 15 guesses from ``coinTaps`` and ``coinSliders`` (50 fallback)."""
    cards = pack.get("cards") or ()
    coin_taps = pack.get("coinTaps") or ()
    coin_sliders = pack.get("coinSliders") or ()
    seed_base = str(pack.get("code") or pack.get("id") or "")
    answers: list[int] = []
    for idx, card in enumerate(cards):
        if is_tap(card):
            drawn = coin_taps[idx] if idx < len(coin_taps) else None
            if is_valid_guess(card, drawn):
                answers.append(int(drawn))
            else:
                rng = _seeded_rng(f"{seed_base}:coin:{card.get('id') or idx}")
                count = max(1, option_count(card))
                answers.append(int(rng() * count) % count)
        else:
            drawn = coin_sliders[idx] if idx < len(coin_sliders) else None
            if is_valid_guess(card, drawn):
                answers.append(int(drawn))
            else:
                answers.append(_slider_middle_guess(card))
    return answers


def build_pure_luck_board_row(
    pack: Mapping[str, Any],
    human_entries: Sequence[Mapping[str, Any]],
) -> Optional[dict[str, Any]]:
    """Build Pure Luck's marked public-board row and whole-game total without storing answers."""
    cards = pack.get("cards") or ()
    if not cards:
        return None
    answers = pure_luck_answers_for_pack(pack)
    steps = pack.get("steps") or ()
    scored = score_answers(pack, answers, [0] * len(steps))
    rank = 1 + sum(1 for item in human_entries if int(item.get("points") or 0) > scored["points"])
    return {
        "nickname": "Pure Luck",
        "is_pure_luck": True,
        "rank": rank,
        "points": scored["points"],
        "step_points": scored["step_points"],
        "step_labels": scored["step_labels"],
        "total_time_seconds": 0,
    }


def _build_card_point_sampler(card: Mapping[str, Any]):
    """Build a fast per-card uniform-random-guess point sampler for curve simulation."""
    if is_tap(card):
        count = max(1, option_count(card))
        table = [points_for(card, g) for g in range(count)]
        return lambda rng: table[rng.randrange(count)]
    if card.get("kind") == "duo":
        ans_a = int(card["parts"][0]["answer"])
        ans_b = int(card["parts"][1]["answer"])
        first = [_slider_points(abs(a - ans_a), 1) for a in range(101)]
        second = [_slider_points(abs(b - ans_b), 1) for b in range(101)]
        return lambda rng: (first[rng.randrange(101)] + second[rng.randrange(101)] + 1) // 2
    upper = max_guess(card)
    table = [points_for(card, g) for g in range(upper + 1)]
    size = len(table)
    return lambda rng: table[rng.randrange(size)]


def _draw_random_games_curve(
    cards: Sequence[Mapping[str, Any]],
    seed_str: str,
    *,
    sample_count: int = RANDOM_GAMES_CURVE_SAMPLE_COUNT,
) -> dict[str, int]:
    """Simulate ``sample_count`` random games on ``cards`` and return counts by integer score."""
    if not cards or sample_count <= 0:
        return {}
    seed_bytes = hashlib.sha256(f"random_curve:{seed_str}".encode("utf-8")).digest()
    rng = random.Random(int.from_bytes(seed_bytes[:8], "big"))
    samplers = [_build_card_point_sampler(card) for card in cards]
    counts: Counter[int] = Counter()
    for _ in range(sample_count):
        total = 0
        for sampler in samplers:
            total += sampler(rng)
        counts[total] += 1
    return {str(score): count for score, count in sorted(counts.items())}


def random_score_counts_for_pack(pack: Mapping[str, Any]) -> dict[str, int]:
    """Return the stored 10,000 random-games score counts, or compute deterministically for older packs."""
    raw = pack.get("randomScoreCounts")
    if isinstance(raw, Mapping):
        clean: dict[int, int] = {}
        for k, v in raw.items():
            try:
                score = int(k)
                count = int(v)
            except (TypeError, ValueError):
                continue
            if count > 0:
                clean[score] = count
        if clean:
            return {str(score): count for score, count in sorted(clean.items())}
    cards = pack.get("cards") or ()
    seed_str = str(pack.get("id") or pack.get("code") or "")
    return _draw_random_games_curve(cards, seed_str)


def build_score_curve(
    pack: Mapping[str, Any],
    human_entries: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Build the 704: A score curve metadata and counts for GET /api/guess/board."""
    random_counts = random_score_counts_for_pack(pack)
    random_games_count = sum(random_counts.values())
    player_counter = Counter(int(item.get("points") or 0) for item in human_entries)
    player_counts = {str(score): count for score, count in sorted(player_counter.items())}
    player_count = len(human_entries)
    source = "players" if player_count >= REAL_PLAYERS_CURVE_THRESHOLD else "random_games"
    return {
        "source": source,
        "sample_count": player_count if source == "players" else random_games_count,
        "player_count": player_count,
        "player_threshold": REAL_PLAYERS_CURVE_THRESHOLD,
        "random_games_count": random_games_count,
        "random_counts": random_counts,
        "player_counts": player_counts,
    }


def _resolve_with_step_fit(
    template: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
    frozen_at: datetime,
    *,
    day_seed: str,
    step_key: str,
    kept_in_step: Sequence[Mapping[str, Any]],
    prev_global_card: Optional[Mapping[str, Any]],
    refusal_reasons_out: Optional[list[str]] = None,
) -> Optional[tuple[dict[str, Any], list[dict[str, Any]]]]:
    kind = str(template.get("kind") or "")
    if step_key == "easy" and kind not in {"side", "versus"}:
        return None
    if step_key == "medium" and kind not in {"four", "leader"}:
        return None
    if step_key == "hard" and kind != "chance":
        return None
    if kind == "versus" and prev_global_card is not None and prev_global_card.get("ours"):
        return None

    used_versus = {full_guess(c) for c in kept_in_step if c["kind"] == "versus"}
    used_leader = {full_guess(c) for c in kept_in_step if c["kind"] == "leader"}
    used_four = {full_guess(c) for c in kept_in_step if c["kind"] == "four"}

    if kind == "four" and template.get("answer_slot") is None:
        # Spare `four` cards pick a valid slot not yet used in this step when available.
        for candidate_slot in range(4):
            if candidate_slot in used_four:
                continue
            outcome = resolve_card_from_markets(
                template,
                market_details,
                frozen_at,
                day_seed=day_seed,
                answer_slot_override=candidate_slot,
                refusal_reasons_out=refusal_reasons_out,
            )
            if outcome is not None:
                return outcome
        return None

    if kind in {"leader", "versus"}:
        all_slots = [0, 1] if kind == "versus" else [0, 1, 2, 3]
        used_slots = used_versus if kind == "versus" else used_leader
        seeded_slots = list(all_slots)
        rng = _seeded_rng(f"{day_seed}:{template.get('id') or ''}:{kind}:{len(kept_in_step)}")
        for i in range(len(seeded_slots) - 1, 0, -1):
            j = int(rng() * (i + 1)) % (i + 1)
            seeded_slots[i], seeded_slots[j] = seeded_slots[j], seeded_slots[i]
        unused = [s for s in seeded_slots if s not in used_slots]
        if unused:
            candidate_slots = unused
        else:
            last_ans = full_guess(kept_in_step[-1]) if kept_in_step else None
            candidate_slots = [s for s in seeded_slots if s != last_ans] + [
                s for s in seeded_slots if s == last_ans
            ]
        for candidate_slot in candidate_slots:
            outcome = resolve_card_from_markets(
                template,
                market_details,
                frozen_at,
                day_seed=day_seed,
                answer_slot_override=candidate_slot,
                refusal_reasons_out=refusal_reasons_out,
            )
            if outcome is not None:
                return outcome
        return None

    outcome = resolve_card_from_markets(
        template,
        market_details,
        frozen_at,
        day_seed=day_seed,
        refusal_reasons_out=refusal_reasons_out,
    )
    if outcome is None:
        return None
    card, prov = outcome
    ans = full_guess(card)
    if kind == "versus" and ans in used_versus:
        return None
    if kind == "leader" and ans in used_leader:
        return None
    if kind == "four" and ans in used_four:
        return None
    return card, prov


class _EasySidesError(GuessEditionUnavailableError):
    """Only changes in the first step can repair a one-sided set."""


class _TopicFloorError(GuessEditionUnavailableError):
    """Keep the missing topic private, including in the precheck alert."""

    def __init__(self, day_str: str, topic: str) -> None:
        super().__init__(f"Pack {day_str} topic fell below 3 cards.")
        self.topic = topic


def _validate_pack_invariants(pack: Mapping[str, Any], day_str: str) -> None:
    cards = list(pack.get("cards") or [])
    topics = list(pack.get("topics") or [])
    if len(cards) != 15 or len(topics) != 3:
        raise GuessEditionUnavailableError(f"Pack {day_str} must have 15 cards and 3 topics.")
    for topic in topics:
        if sum(1 for c in cards if c.get("topic") == topic) < 3:
            raise _TopicFloorError(day_str, topic)
    ours_count = sum(1 for c in cards if c.get("ours"))
    if ours_count < 1 or ours_count > 7:
        raise GuessEditionUnavailableError(f"Pack {day_str} has invalid ours count {ours_count}.")
    for a, b in zip(cards, cards[1:]):
        if a.get("ours") and b.get("ours"):
            raise GuessEditionUnavailableError(f"Pack {day_str} places two ours cards in a row.")

    sides = [c for c in cards[:5] if c.get("kind") == "side"]
    if len(sides) < 2 or len({full_guess(c) for c in sides}) != 2:
        raise _EasySidesError(f"Pack {day_str} Easy step must have both <50 and >50 sides.")


def _rematch_four_slots(
    fours: Sequence[tuple[dict[str, Any], int | None]], day_seed: str
) -> bool:
    """Reposition flexible choices if an earlier card took a required slot."""
    # There are at most 4! assignments. Work with the already resolved values,
    # preserving pinned positions, source data and the normal spacing rule.
    for slots in permutations(range(4), len(fours)):
        if any(pin is not None and pin != slot for (_, pin), slot in zip(fours, slots)):
            continue
        rows = [
            _build_four_options(card["answer"], f"{day_seed}:{card['id']}", answer_slot=slot)
            for (card, _), slot in zip(fours, slots)
        ]
        if all(rows):
            for (card, _), options in zip(fours, rows):
                card["options"] = options
            return True
    return False


def build_daily_pack(
    day_pt: date,
    schedule_day: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
    frozen_at: datetime,
    selected_out: dict[str, list[Mapping[str, Any]]] | None = None,
    *,
    fresh_only: bool = False,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Resolve 15 live cards (5 per step), trying alternate spares on whole-day failure."""
    steps = list(schedule_day.get("steps") or [])
    if len(steps) != 3:
        raise GuessEditionUnavailableError(f"Schedule for {day_pt} must define 3 steps.")
    step_cards = schedule_day.get("step_cards") or {}
    spares = schedule_day.get("spares") or {}
    day_str = day_pt.isoformat()
    code = edition_code_for_day(day_pt)

    step_keys = ("easy", "medium", "hard")
    slots: list[tuple[int, str, int, Mapping[str, Any]]] = []
    spare_pools: list[list[Mapping[str, Any]]] = []
    recent = set(schedule_day.get("_recent_clusters") or ())
    clusters: dict[int, frozenset[str]] = {}
    for step_idx, step_key in enumerate(step_keys):
        primaries = list(step_cards.get(step_key) or [])
        if len(primaries) != 5:
            raise GuessEditionUnavailableError(
                f"Expected 5 cards for {day_str} step '{step_key}', got {len(primaries)}."
            )
        spare_pools.append(list(spares.get(step_key) or []))
        templates = [*primaries, *spare_pools[-1]]
        clusters.update((id(t), story_clusters(t, market_details)) for t in templates)
        # Fewer than five usable cards can never fill a step. Say so before the search, which
        # would first go through every order of the other steps' spares: hours, with a full
        # stock (#16635).
        usable = sum(
            _resolve_with_step_fit(
                tmpl,
                market_details,
                frozen_at,
                day_seed=day_str,
                step_key=step_key,
                kept_in_step=(),
                prev_global_card=None,
            )
            is not None
            for tmpl in templates
            if not fresh_only or clusters[id(tmpl)].isdisjoint(recent)
        )
        if usable < 5:
            raise GuessEditionUnavailableError(
                f"Insufficient live playable cards for {day_str} step '{step_key}'."
            )
        for primary_idx, tmpl in enumerate(primaries):
            slots.append((step_idx, step_key, primary_idx, tmpl))

    families = {
        id(t): template_family_key(t, market_details)
        for t in chain((slot[3] for slot in slots), *spare_pools)
    }
    used_clusters: set[str] = set()
    blocked_clusters: set[str] = set()
    used_families: set[str] = set()
    blocked_families: set[str] = set()
    kept_fours: list[tuple[dict[str, Any], int | None]] = []
    consumed_by_step: list[set[int]] = [set(), set(), set()]
    kept_by_step: list[list[dict[str, Any]]] = [[], [], []]
    selected: list[Mapping[str, Any]] = []
    resolved_cards: list[dict[str, Any]] = []
    provenance: list[dict[str, Any]] = []
    used_ids: set[str] = set()
    needed_topics: set[str] = set()
    writing_conflicts: set[str] = set()
    check_writing = schedule_day.get("_check_writing", False)
    check_spares = schedule_day.get("_check_spares", False)
    primary_ids = {template["id"] for _, _, _, template in slots}
    rule_cache: dict[int, CardRules] = {}

    def _rules(template: Mapping[str, Any]) -> CardRules:
        # Templates live in the schedule for the duration of this search.
        key = id(template)
        if key not in rule_cache:
            rule_cache[key] = card_rules(template, market_details)
        return rule_cache[key]

    last_invariant_error: Optional[GuessEditionUnavailableError] = None
    first_writing_fault: str | None = None
    first_short_step: Optional[str] = None
    invariant_attempts = 0
    retry_easy = False
    max_invariant_attempts = 64
    # The orders of the spares grow without end when no set exists. About ten seconds' worth of
    # them, a hundred times what a day needs, and the search says that there is none (#16635).
    cards_looked_at = 0
    max_cards_looked_at = 50_000

    def _finish_pack() -> Optional[tuple[dict[str, Any], list[dict[str, Any]]]]:
        nonlocal invariant_attempts, last_invariant_error, retry_easy
        if invariant_attempts >= max_invariant_attempts:
            return None
        invariant_attempts += 1
        topics = list(schedule_day["topics"])
        try:
            _validate_pack_invariants({"cards": resolved_cards, "topics": topics}, day_str)
        except _TopicFloorError as exc:
            needed_topics.add(exc.topic)
            last_invariant_error = exc
            return None
        except GuessEditionUnavailableError as exc:
            last_invariant_error = exc
            retry_easy = isinstance(exc, _EasySidesError)
            return None
        if selected_out is not None:
            # Rendered choices no longer carry all the references precheck needs.
            for idx, key in enumerate(step_keys):
                selected_out[key] = selected[5 * idx : 5 * (idx + 1)]
        # The draws take nearly all the time of a try, so only a valid set gets them.
        candidate_pack: dict[str, Any] = {
            "id": day_str,
            "code": code,
            "asOf": format_as_of_pt(frozen_at),
            "perRound": 5,
            "steps": [{"name": str(s["name"]), "how": str(s["how"])} for s in steps],
            "coinTaps": _draw_coin_taps(list(resolved_cards), day_str),
            "coinSliders": _draw_coin_sliders(list(resolved_cards), day_str),
            "randomScoreCounts": _draw_random_games_curve(list(resolved_cards), day_str),
            "topics": topics,
            "cards": list(resolved_cards),
        }
        return candidate_pack, [dict(p) for p in provenance]

    def _writing_ok(candidate: Mapping[str, Any]) -> bool:
        nonlocal first_writing_fault
        if not (check_writing or check_spares or needed_topics):
            return True
        if candidate["id"] in used_ids:
            return False
        # A prefix conflict cannot be healed by adding more cards. Reopen a
        # contributing slot before spending the bounded whole-pack attempts.
        for fault in selection_faults(_rules(c) for c in (*selected, candidate)):
            affected = set(fault.partition(":")[2].split(","))
            if check_writing:
                writing_conflicts.update(affected)
            elif affected <= primary_ids:
                # Preserve healthy written slots during a bank fill (#15843).
                continue
            if first_writing_fault is None:
                first_writing_fault = fault
            return False
        return True

    def _search(depth: int) -> Optional[tuple[dict[str, Any], list[dict[str, Any]]]]:
        nonlocal first_short_step, cards_looked_at, retry_easy
        if depth == len(slots):
            return _finish_pack()
        if invariant_attempts >= max_invariant_attempts or cards_looked_at >= max_cards_looked_at:
            return None

        step_idx, step_key, primary_idx, tmpl = slots[depth]
        prev_card = resolved_cards[-1] if resolved_cards else None
        kept_step = kept_by_step[step_idx]
        primary_refusals: list[str] = []
        found = False
        primary_playable = False
        pool = spare_pools[step_idx]
        indices = sorted(
            range(len(pool)),
            key=lambda i: (
                not clusters[id(pool[i])].isdisjoint(recent),
                pool[i].get("topic") != tmpl.get("topic"),
                pool[i].get("kind") != tmpl.get("kind"),
            ),
        )
        # A title may only become available at freeze. Try fresh stock spares
        # before a recent primary, leaving the primary available if none fit.
        order = [None, *indices]
        if not clusters[id(tmpl)].isdisjoint(recent):
            order.sort(key=lambda i: i is None or not clusters[id(pool[i])].isdisjoint(recent))
        for s_idx in order:
            if cards_looked_at >= max_cards_looked_at or invariant_attempts >= max_invariant_attempts:
                break
            if s_idx is not None and s_idx in consumed_by_step[step_idx]:
                continue
            candidate = tmpl if s_idx is None else pool[s_idx]
            if fresh_only and not clusters[id(candidate)].isdisjoint(recent):
                continue
            reason = primary_refusals[0] if primary_refusals else "step_fit_rejected"
            if s_idx is not None and not primary_refusals and not clusters[id(tmpl)].isdisjoint(recent):
                reason = "recent_story_cluster"
            if s_idx is not None and primary_playable:
                # After a floor failure, another step may promote a spare
                # in its own difficulty, replacing a healthy donor slot.
                if tmpl["id"] in writing_conflicts:
                    reason = "writing_rule"
                elif (
                    candidate.get("topic") in needed_topics
                    and candidate.get("topic") != tmpl.get("topic")
                ):
                    reason = "topic_floor"
                else:
                    continue
            cards_looked_at += 1
            keys = clusters[id(candidate)]
            if not keys.isdisjoint(used_clusters):
                blocked_clusters.update(keys & used_clusters)
                if s_idx is None:
                    primary_refusals.append("repeated_story_cluster")
                continue
            family = families[id(candidate)]
            if family and family in used_families:
                blocked_families.add(family)
                if s_idx is None:
                    primary_refusals.append("repeated_template_family")
                continue
            outcome = _resolve_with_step_fit(
                candidate,
                market_details,
                frozen_at,
                day_seed=day_str,
                step_key=step_key,
                kept_in_step=kept_step,
                prev_global_card=prev_card,
                refusal_reasons_out=primary_refusals if s_idx is None else None,
            )
            is_four = candidate.get("kind") == "four"
            original_options = []
            if outcome is None and is_four and kept_fours and len(kept_fours) < 4:
                # A standalone failure is still final. Only reconsider position
                # conflicts, with the same sources, gaps and explicit pins.
                outcome = _resolve_with_step_fit(
                    candidate,
                    market_details,
                    frozen_at,
                    day_seed=day_str,
                    step_key=step_key,
                    kept_in_step=(),
                    prev_global_card=prev_card,
                )
                if outcome is not None:
                    original_options = [c["options"] for c, _ in kept_fours]
            if outcome is None:
                continue
            if not _writing_ok(candidate):
                found = True
                if s_idx is None:
                    primary_refusals.append("writing_rule")
                continue
            if original_options and not _rematch_four_slots(
                [*kept_fours, (outcome[0], candidate.get("answer_slot"))], day_str
            ):
                continue
            found = True
            card, prov = outcome
            if s_idx is not None:
                if card["id"] in used_ids:
                    card = {**card, "id": f"{card['id']}_{step_idx}_{primary_idx}"}
                prov = [
                    {
                        **p,
                        "card_id": card["id"],
                        "swapped_from_slot": str(tmpl.get("id") or ""),
                        "swapped_reason": reason,
                    }
                    for p in prov
                ]
            if family:
                used_families.add(family)
                blocked_families.discard(family)
            used_clusters.update(keys)
            blocked_clusters.difference_update(keys)
            if is_four:
                kept_fours.append((card, candidate.get("answer_slot")))
            added_id = card["id"] not in used_ids
            if s_idx is not None:
                consumed_by_step[step_idx].add(s_idx)
            if added_id:
                used_ids.add(card["id"])
            selected.append(candidate)
            kept_step.append(card)
            resolved_cards.append(card)
            provenance.extend(prov)

            result = _search(depth + 1)
            if result is not None:
                return result

            if family:
                used_families.remove(family)
            used_clusters.difference_update(keys)
            if is_four:
                kept_fours.pop()
                for (earlier, _), options in zip(kept_fours, original_options):
                    earlier["options"] = options
            if prov:
                del provenance[-len(prov) :]
            resolved_cards.pop()
            kept_step.pop()
            selected.pop()
            if added_id:
                used_ids.discard(card["id"])
            if s_idx is not None:
                consumed_by_step[step_idx].discard(s_idx)
            if retry_easy and step_idx > 0:
                # Trying different Medium or Hard spares would consume the
                # entire search budget without changing the Easy answers.
                return None
            retry_easy = False
            if s_idx is not None:
                continue
            if not keys.isdisjoint(blocked_clusters):
                primary_refusals.append("repeated_story_cluster")
            elif family and family in blocked_families:
                primary_refusals.append("repeated_template_family")
            elif needed_topics or tmpl["id"] in writing_conflicts:
                primary_playable = True
            else:
                break

        if not found and first_short_step is None:
            first_short_step = step_key
        return None

    built = _search(0)
    if built is not None:
        return built
    if last_invariant_error is not None:
        raise last_invariant_error
    # A rejected candidate elsewhere must not mask an unfillable step.
    if first_short_step is None and first_writing_fault:
        raise GuessEditionUnavailableError(first_writing_fault)
    raise GuessEditionUnavailableError(
        f"Insufficient live playable cards for {day_str} step '{first_short_step or 'easy'}'."
    )


def _schedule_market_ids(schedule_day: Mapping[str, Any]) -> list[int]:
    ids: set[int] = set()
    for bucket_name in ("step_cards", "spares"):
        bucket = schedule_day.get(bucket_name) or {}
        for tmpls in bucket.values():
            for tmpl in tmpls or ():
                if "market_id" in tmpl:
                    ids.add(int(tmpl["market_id"]))
                src = tmpl.get("source")
                if isinstance(src, Mapping) and "market_id" in src:
                    ids.add(int(src["market_id"]))
                for opt in tmpl.get("options") or ():
                    if isinstance(opt, Mapping) and "market_id" in opt:
                        ids.add(int(opt["market_id"]))
    return sorted(ids)


async def _acquire_advisory_lock(db: AsyncSession, ns: int, key_int: int) -> None:
    try:
        bind = db.get_bind()
    except Exception:
        bind = None
    if bind is not None and bind.dialect.name != "postgresql":
        return
    try:
        await db.execute(
            text("SELECT pg_advisory_xact_lock(:ns, :key)"),
            {"ns": int(ns), "key": int(key_int)},
        )
    except Exception:
        # Non-Postgres test stubs may not implement pg_advisory_xact_lock.
        return


def group_lock_key(day_pt: date, group_code: str) -> int:
    digest = hashlib.sha256(f"{day_pt.isoformat()}:{group_code}".encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") & 0x7FFFFFFF


_STEP_KEYS: tuple[str, str, str] = ("easy", "medium", "hard")
_SYNTH_STEP_KINDS: dict[str, tuple[str, ...]] = {
    "easy": ("side", "versus", "side", "versus", "side"),
    "medium": ("four", "four", "four", "leader", "leader"),
    "hard": ("chance", "chance", "chance", "chance", "chance"),
}
_BANK_NO_REPEAT_WINDOW_DAYS = 7
#: How many spares of each step a stock day is tried with before all of them are read (#16635).
_STOCK_SPARES_READ_FIRST: tuple[int, ...] = (6, 24)


def _template_fingerprint(template: Mapping[str, Any]) -> str:
    """Stable content fingerprint ignoring the day-local slot ``id``."""
    canonical = json.dumps(
        {k: v for k, v in template.items() if k != "id"},
        sort_keys=True,
        ensure_ascii=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:12]


def _extract_schedule_bank(
    sched: Mapping[str, Any],
    *,
    before_day: Optional[date] = None,
) -> tuple[dict[str, list[tuple[str, dict[str, Any]]]], dict[str, dict[str, Any]]]:
    """Collect deduplicated card templates across ``step_cards`` and ``spares``.

    When ``before_day`` is given, only scheduled days strictly before
    ``before_day`` contribute templates so synthesis never draws from a coming
    hand-written day before it has been played (#14358, Call 183).
    """
    days = sched.get("days") or {}
    by_step: dict[str, list[tuple[str, dict[str, Any]]]] = {k: [] for k in _STEP_KEYS}
    seen_by_step: dict[str, set[str]] = {k: set() for k in _STEP_KEYS}
    ref_meta: dict[str, Any] = {}

    for day_key in sorted(days.keys()):
        if before_day is not None:
            try:
                if date.fromisoformat(str(day_key)) >= before_day:
                    continue
            except ValueError:
                continue
        day_obj = days[day_key]
        if not isinstance(day_obj, Mapping):
            continue
        if not ref_meta and day_obj.get("steps") and len(day_obj.get("topics") or ()) == 3:
            ref_meta = {
                "steps": copy.deepcopy(list(day_obj["steps"])),
                "topics": list(day_obj["topics"]),
            }
        for bucket_name in ("step_cards", "spares"):
            bucket = day_obj.get(bucket_name) or {}
            for step_key in _STEP_KEYS:
                for tmpl in bucket.get(step_key) or ():
                    if not isinstance(tmpl, Mapping):
                        continue
                    fp = _template_fingerprint(tmpl)
                    if fp in seen_by_step[step_key]:
                        continue
                    seen_by_step[step_key].add(fp)
                    clone = copy.deepcopy(dict(tmpl))
                    clone["id"] = f"b_{step_key[0]}_{fp}"
                    # Let synthesized `four` cards pick an unused slot 0..3 instead of
                    # colliding with another day's hardcoded primary `answer_slot`.
                    if clone.get("kind") == "four":
                        clone.pop("answer_slot", None)
                    by_step[step_key].append((fp, clone))
    return by_step, ref_meta


def _scheduled_primary_fps(day_obj: Mapping[str, Any]) -> set[str]:
    fps: set[str] = set()
    step_cards = day_obj.get("step_cards") or {}
    for step_key in _STEP_KEYS:
        for tmpl in step_cards.get(step_key) or ():
            if isinstance(tmpl, Mapping):
                fps.add(_template_fingerprint(tmpl))
    return fps


def _primary_clusters(
    entry: Mapping[str, Any],
    details: Mapping[int, Mapping[str, Any]] | None = None,
) -> set[str]:
    return {
        key
        for cards in (entry.get("step_cards") or {}).values()
        for card in cards or ()
        if isinstance(card, Mapping)
        for key in story_clusters(card, details)
    }


def _deterministic_rank(day_str: str, fp: str) -> str:
    return hashlib.sha256(f"{day_str}:{fp}".encode("utf-8")).hexdigest()


_TasteRank = tuple[int, float, float, float]
_Profiles = Mapping[str, BehavioralTasteProfile]


def card_taste_rank_key(
    template: Mapping[str, Any], profile: BehavioralTasteProfile | None = None
) -> _TasteRank:
    """Lower sorts first. Callers gate this pure Daily/Rodeo comparison.

    Use the profile's shrunk interest estimate so wording complaints stay
    craft feedback. Only observations of interest can increase its weight.
    """
    taste = score_daily_card_taste(template)
    if profile is not None:
        interest = replace(
            profile,
            taste_score=profile.interest_score,
            confidence=_confidence_from_n_eff(profile.interest_n_eff),
        )
        taste += rank_taste_adjustment(interest)
    tier = 0 if taste >= 0.52 else 1 if taste >= 0.35 else 2
    prompt, labels = _template_text_parts(template)
    probability = template.get("probability", template.get("top_prob"))
    # Unpriced stock gets the model's neutral suspense. Only a side or
    # chance answer is a percent, other kinds can carry a choice index.
    if probability is None and template.get("kind") in ("side", "chance"):
        answer = template.get("answer")
        if isinstance(answer, (int, float)) and not isinstance(answer, bool):
            probability = answer / 100
    features = extract_standalone_features(
        prompt,
        str(template.get("topic") or template.get("category") or ""),
        top_prob=probability,
        outcome_labels=labels,
    )
    return tier, -taste, -features["familiarity"], -features["suspense"]


def _daily_taste_bucket(tmpl: Mapping[str, Any]) -> int:
    """Keep the original three-tier interface for callers inspecting the bank."""
    return card_taste_rank_key(tmpl)[0] if is_live_taste_scoring_enabled() else 0


def _bank_taste_ranks(
    pool: Iterable[tuple[str, dict[str, Any]]], profiles: _Profiles | None
) -> dict[str, _TasteRank]:
    """Score once per fingerprint for the entire rotation, including spares."""
    if not is_live_taste_scoring_enabled():
        return {}
    return {
        fp: card_taste_rank_key(card, profiles.get(fp) if profiles is not None else None)
        for fp, card in pool
    }


def _promote_best_easy_opener(
    chosen: list[tuple[str, dict[str, Any]]],
    *,
    behavioral_profiles: _Profiles | None = None,
    taste_ranks: Mapping[str, _TasteRank] | None = None,
) -> list[tuple[str, dict[str, Any]]]:
    """Ensure Card #1 (slot 0) leads with the highest-taste ``side`` opener in Easy.

    Swaps only among ``side`` slots that preserve the ``ours`` non-adjacency rule
    and the ``(side, versus, side, versus, side)`` cadence.
    """
    if not is_live_taste_scoring_enabled():
        return chosen
    if len(chosen) < 3 or str(chosen[0][1].get("kind") or "") != "side":
        return chosen
    if taste_ranks is None:
        taste_ranks = _bank_taste_ranks(chosen, behavioral_profiles)
    if not taste_ranks:
        return chosen
    best_idx = 0
    for idx in range(1, len(chosen)):
        tmpl = chosen[idx][1]
        if str(tmpl.get("kind") or "") != "side":
            continue
        trial = list(chosen)
        trial[0], trial[idx] = trial[idx], trial[0]
        if any(
            bool(a[1].get("ours")) and bool(b[1].get("ours"))
            for a, b in zip(trial, trial[1:])
        ):
            continue
        if taste_ranks[chosen[idx][0]] < taste_ranks[chosen[best_idx][0]]:
            best_idx = idx
    if best_idx == 0:
        return chosen
    reordered = list(chosen)
    reordered[0], reordered[best_idx] = reordered[best_idx], reordered[0]
    return reordered


def _story_capacity(
    pool: Iterable[frozenset[str]], taken: set[str], limit: int
) -> int:
    """Count distinct options up to the number of remaining slots."""
    occupied = taken.copy()
    count = 0
    for keys in pool:
        if keys.isdisjoint(occupied):
            occupied.update(keys)
            count += 1
            if count == limit:
                break
    return count


def _fresh_story_needs(
    later_pools: Sequence[Sequence[frozenset[str]]],
    taken: set[str],
    recent: Collection[str],
) -> list[tuple[list[frozenset[str]], int]]:
    """Protect up to five fresh choices per later step, even if one step is thin."""
    if not recent or not later_pools:
        return []
    fresh = [[keys for keys in pool if keys.isdisjoint(recent)] for pool in later_pools]
    if all(len(f) == len(pool) for f, pool in zip(fresh, later_pools)):
        return []  # The ordinary capacity check already covers every fresh choice.
    needs = []
    for pool in fresh:
        capacity = _story_capacity(pool, taken, 5)
        if capacity:
            needs.append((pool, capacity))
    if len(needs) > 1:
        # A shared board can fill one position across Medium and Hard.
        combined = list(chain(*fresh))
        target = sum(capacity for _, capacity in needs)
        needs.append((combined, _story_capacity(combined, taken, target)))
    return needs


def _pick_step_primaries(
    day_str: str,
    step_key: str,
    pool: Sequence[tuple[str, dict[str, Any]]],
    *,
    desired_kinds: tuple[str, ...],
    recent_fps: set[str],
    topic_counts: dict[str, int],
    topics: Sequence[str],
    used_families: set[str] | None = None,
    family_by_fp: Mapping[str, str | None] | None = None,
    later_steps: Sequence[Sequence[str | None]] = (),
    rules: Mapping[str, CardRules] | None = None,
    earlier: Sequence[CardRules] = (),
    reserved_awards: int = 0,
    clusters_by_fp: Mapping[str, frozenset[str]] | None = None,
    used_clusters: set[str] | None = None,
    recent_clusters: Collection[str] = (),
    later_clusters: Sequence[Sequence[frozenset[str]]] = (),
    behavioral_profiles: _Profiles | None = None,
    taste_ranks: Mapping[str, _TasteRank] | None = None,
) -> Optional[list[tuple[str, dict[str, Any]]]]:
    """Select 5 primaries for ``step_key``, preferring non-recent cards and balanced topics."""
    if not is_live_taste_scoring_enabled():
        taste_ranks = {}
    elif taste_ranks is None:
        taste_ranks = _bank_taste_ranks(pool, behavioral_profiles)
    if used_families is None:
        used_families = set()
    if used_clusters is None:
        used_clusters = set()
    if clusters_by_fp is None:
        clusters_by_fp = {fp: story_clusters(card) for fp, card in pool}
    cooling = {fp for fp, _ in pool if not clusters_by_fp[fp].isdisjoint(recent_clusters)}
    used_fps: set[str] = set()
    chosen: list[tuple[str, dict[str, Any]]] = []
    if rules is None:
        rules = {fp: card_rules(card) for fp, card in pool}
    if family_by_fp is None:
        family_by_fp = {fp: rule.family for fp, rule in rules.items()}
    selected_rules = list(earlier)
    awards_left = (
        MAX_AWARDS_SHOW_CARDS - reserved_awards - sum(c.awards for c in earlier)
    )
    allowed_kinds = {
        "easy": {"side", "versus"},
        "medium": {"four", "leader"},
        "hard": {"chance"},
    }[step_key]

    # The Easy sides must span both answers. Reserve them before a versus
    # card can claim their subject, then restore the original play order.
    positions = sorted(
        range(len(desired_kinds)), key=lambda i: desired_kinds[i] != "side"
    )

    later_needs = [(later, 5) for later in later_clusters]
    if len(later_clusters) > 1:
        later_needs.append((list(chain(*later_clusters)), 5 * len(later_clusters)))
    fresh_needs = _fresh_story_needs(later_clusters, used_clusters, recent_clusters)

    def _leaves_room_for_later_steps(after: set[str], *, protect_fresh: bool = True) -> bool:
        needs = chain(later_needs, fresh_needs) if protect_fresh else later_needs
        return all(
            _story_capacity(later, after, needed) == needed for later, needed in needs
        )

    for position in positions:
        target_kind = desired_kinds[position]
        required = required_template_families(later_steps, used_families)
        eligible = [
            (fp, tmpl)
            for fp, tmpl in pool
            if fp not in used_fps
            and clusters_by_fp[fp].isdisjoint(used_clusters)
            and family_by_fp[fp] not in used_families
            and tmpl.get("kind") in allowed_kinds
            and not rules[fp].faults
            and (awards_left > 0 or not rules[fp].awards)
        ]
        if not eligible:
            return None
        if required:
            eligible = [item for item in eligible if family_by_fp[item[0]] not in required] or eligible

        min_topic_count = min(topic_counts.get(t, 0) for t in topics)

        def _sort_key(item: tuple[str, dict[str, Any]]) -> tuple[int, int, int, _TasteRank | None, str]:
            fp, tmpl = item
            recent_penalty = 1 if fp in recent_fps else 0
            topic = str(tmpl.get("topic") or "")
            tc = topic_counts.get(topic, 0)
            # Strongly favor topics below the 3-card floor, then keep topics balanced.
            under_floor = 0 if tc < 3 else 1
            spread_penalty = 0 if tc == min_topic_count else tc - min_topic_count
            return (
                recent_penalty,
                under_floor,
                spread_penalty,
                taste_ranks.get(fp),
                _deterministic_rank(day_str, fp),
            )

        ranked = sorted(
            eligible,
            key=lambda item: (
                item[0] in cooling,
                item[1]["kind"] != target_kind,
                _sort_key(item),
            ),
        )

        slots = len(positions) - len(chosen)
        fresh = [item for item in ranked if item[0] not in cooling] if cooling else ranked

        # Five disjoint stories could all be singles. Until Easy has an
        # "ours", require each new single to leave at least one legal pair.
        # Re-evaluate against the growing prefix instead of pinning a pair.
        protect_pair = bool(taste_ranks) and step_key == "easy" and not any(
            card["kind"] == "versus" for _, card in chosen
        )
        pairs = [fp for fp, card in eligible if card["kind"] == "versus"] if protect_pair else []

        def _keeps_pair(
            fp: str, *, pairs: Sequence[str] = pairs, slots: int = slots, budget: int = awards_left
        ) -> bool:
            if not pairs or fp in pairs:
                return True
            after = used_clusters | clusters_by_fp[fp]
            return slots > 1 and any(
                clusters_by_fp[pair].isdisjoint(after)
                and rules[fp].awards + rules[pair].awards <= budget
                and not selection_faults((*selected_rules, rules[fp], rules[pair]))
                and _leaves_room_for_later_steps(after | clusters_by_fp[pair], protect_fresh=False)
                for pair in pairs
            )

        def _fresh_choice(
            start: int, needed: int, taken: set[str], prefix: list[CardRules], budget: int,
        ) -> tuple[str, dict[str, Any]] | None:
            # A greedy count can take A+C before A+B and C+D. Search combinations
            # of at most five fresh cards, then re-rank for the next position.
            for i in range(start, len(fresh) - needed + 1):
                fp, _ = fresh[i]
                if start == 0 and not _keeps_pair(fp):
                    continue
                keys = clusters_by_fp[fp]
                rule = rules[fp]
                if not keys.isdisjoint(taken) or (rule.awards and budget <= 0):
                    continue
                after = taken | keys
                if not _leaves_room_for_later_steps(after):
                    continue
                trial = [*prefix, rule]
                if selection_faults(trial):
                    continue
                if needed == 1 or _fresh_choice(
                    i + 1, needed - 1, after, trial, budget - int(rule.awards)
                ):
                    return fresh[i]
            return None

        pick = None
        if slots <= len(fresh) and (len(fresh) < len(ranked) or fresh_needs):
            pick = _fresh_choice(0, slots, used_clusters, selected_rules, awards_left)
        if pick is None:
            # No all-fresh completion, or no cooling cards to choose between.
            # Preserve the thin-bank fallback and bounded repair at freeze.
            def _leaves_room(fp: str, protect_fresh: bool) -> bool:
                if not _keeps_pair(fp):
                    return False
                after = used_clusters | clusters_by_fp[fp]
                remaining = (clusters_by_fp[k] for k, _ in eligible if k != fp)
                if slots > 1 and _story_capacity(remaining, after, slots - 1) < slots - 1:
                    return False
                return _leaves_room_for_later_steps(after, protect_fresh=protect_fresh)

            viable = (item for item in ranked if _leaves_room(item[0], True))
            first = next(viable, None)
            if first is None and fresh_needs:
                # Even mixed choices here cannot protect all the later steps.
                viable = (item for item in ranked if _leaves_room(item[0], False))
                first = next(viable, None)
            first = first or ranked[0]
            pick = next(
                (item for item in chain((first,), viable)
                 if not selection_faults((*selected_rules, rules[item[0]]))),
                first,
            )
        picked_fp, picked_tmpl = pick
        selected_rules.append(rules[picked_fp])
        awards_left -= int(rules[picked_fp].awards)
        used_fps.add(picked_fp)
        used_clusters.update(clusters_by_fp[picked_fp])
        if family := family_by_fp[picked_fp]:
            used_families.add(family)
        chosen.append((picked_fp, picked_tmpl))
        picked_topic = str(picked_tmpl.get("topic") or "")
        if picked_topic in topic_counts:
            topic_counts[picked_topic] += 1

    if step_key == "easy":
        chosen = [item for _, item in sorted(zip(positions, chosen))]
        chosen = _promote_best_easy_opener(chosen, taste_ranks=taste_ranks)
    return chosen


def _fill_short_slots_from_bank(
    day_pt: date,
    day_entry: Mapping[str, Any],
    sched: Mapping[str, Any],
    *,
    extra_recent_fps: Optional[set[str]] = None,
    per_step_cap: int = 15,
    only_topics: set[str] | None = None,
    only_steps: Collection[str] = (),
    behavioral_profiles: _Profiles | None = None,
) -> tuple[dict[str, Any], int]:
    """Append deduplicated Call 116 bank spares so short steps fill only empty slots (#15843).

    With `only_topics`, a card is borrowed when its topic is named there, or when its step is in
    `only_steps` and its topic is one of the day's three. Each reason has its own
    `per_step_cap`, so that neither can crowd out the other's only card.
    """
    bank, _ref_meta = _extract_schedule_bank(sched, before_day=day_pt)
    augmented = copy.deepcopy(dict(day_entry))
    augmented["_check_spares"] = True
    step_cards = augmented.get("step_cards") or {}
    spares = augmented.setdefault("spares", {})

    existing_fps: set[str] = set()
    for bucket in (step_cards, spares):
        for step_key in _STEP_KEYS:
            for tmpl in bucket.get(step_key) or ():
                if isinstance(tmpl, Mapping):
                    existing_fps.add(_template_fingerprint(tmpl))

    recent_fps: set[str] = set(extra_recent_fps or ())
    days_map = sched.get("days") or {}
    for offset in range(1, _BANK_NO_REPEAT_WINDOW_DAYS + 1):
        prior_obj = days_map.get((day_pt - timedelta(days=offset)).isoformat())
        if isinstance(prior_obj, Mapping):
            recent_fps.update(_scheduled_primary_fps(prior_obj))
            recent_fps.update(_primary_clusters(prior_obj))

    day_str = day_pt.isoformat()
    day_topics = set(augmented.get("topics") or ())
    added = 0
    for step_key in _STEP_KEYS:
        pool = [
            (fp, tmpl)
            for fp, tmpl in bank.get(step_key) or ()
            if fp not in existing_fps
            and (
                only_topics is None
                or tmpl.get("topic") in only_topics
                or (step_key in only_steps and tmpl.get("topic") in day_topics)
            )
        ]
        taste_ranks = _bank_taste_ranks(pool, behavioral_profiles)
        pool.sort(
            key=lambda item: (
                0 if item[1].get("topic") in day_topics else 1,
                not story_clusters(item[1]).isdisjoint(recent_fps),
                item[0] in recent_fps,
                taste_ranks.get(item[0]),
                _deterministic_rank(day_str, item[0]),
            )
        )
        templates = [tmpl for _, tmpl in pool]
        if only_topics is None:
            picked = templates[:per_step_cap]
        else:
            for_topic = [t for t in templates if t.get("topic") in only_topics]
            for_step = [t for t in templates if t.get("topic") not in only_topics]
            picked = for_topic[:per_step_cap] + for_step[:per_step_cap]
        extras = [copy.deepcopy(tmpl) for tmpl in picked]
        if extras:
            step_spares = list(spares.get(step_key) or ())
            step_spares.extend(extras)
            spares[step_key] = step_spares
            added += len(extras)
    return augmented, added


def synthesize_daily_schedule_day(
    day_pt: date,
    sched: Mapping[str, Any],
    *,
    extra_recent_fps: Optional[set[str]] = None,
    allow_scheduled_target: bool = False,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
    behavioral_profiles: _Profiles | None = None,
    _seeded_only: bool = False,
) -> Optional[dict[str, Any]]:
    """Build a 15-card day plus spares. Optional profiles use the original template fingerprint."""
    bank, ref_meta = _extract_schedule_bank(sched, before_day=day_pt)
    # Screen the bank once, before simulating the rotation. Assembly checks
    # again with market aliases and the actual spares used at freeze time.
    rules = {fp: card_rules(card, market_details) for pool in bank.values() for fp, card in pool}
    for step, pool in bank.items():
        bank[step] = [(fp, card) for fp, card in pool if not rules[fp].faults]
    if not ref_meta or any(len(bank[step]) < 5 for step in _STEP_KEYS):
        return None
    # Leave room for later steps that cannot supply five non-awards cards.
    min_awards = {
        step: max(0, 5 - sum(not rules[fp].awards for fp, _ in pool))
        for step, pool in bank.items()
    }
    if sum(min_awards.values()) > MAX_AWARDS_SHOW_CARDS:
        return None

    days_map = sched.get("days") or {}
    parsed_sched: dict[date, Mapping[str, Any]] = {}
    for raw_k, raw_v in days_map.items():
        if not isinstance(raw_v, Mapping):
            continue
        try:
            parsed_sched[date.fromisoformat(str(raw_k))] = raw_v
        except ValueError:
            continue

    topics: list[str] = list(ref_meta["topics"])
    steps: list[dict[str, str]] = copy.deepcopy(ref_meta["steps"])
    prior_sched_dates = [d for d in parsed_sched if d < day_pt]
    if prior_sched_dates:
        latest_prior = parsed_sched[max(prior_sched_dates)]
        if latest_prior.get("steps") and len(latest_prior.get("topics") or ()) == 3:
            steps = copy.deepcopy(list(latest_prior["steps"]))
            topics = list(latest_prior["topics"])

    lookback_start = day_pt - timedelta(days=49)
    if prior_sched_dates:
        first_after_sched = max(prior_sched_dates) + timedelta(days=1)
        if first_after_sched > lookback_start:
            lookback_start = first_after_sched
    # Include the last scheduled week just before lookback_start so Day 1 unscheduled avoids it too.
    history_fps: dict[date, set[str]] = {
        d: _scheduled_primary_fps(v) | _primary_clusters(v, market_details)
        for d, v in parsed_sched.items() if d < day_pt
    }

    clusters_by_fp = {
        fp: story_clusters(card, market_details)
        for pool in bank.values() for fp, card in pool
    }
    step_clusters = [[clusters_by_fp[fp] for fp, _ in bank[step]] for step in _STEP_KEYS]
    family_by_fp = {fp: rule.family for fp, rule in rules.items()}
    taste_ranks = {} if _seeded_only else _bank_taste_ranks(
        chain.from_iterable(bank.values()), behavioral_profiles
    )
    step_families = [[family_by_fp[fp] for fp, _ in bank[step]] for step in _STEP_KEYS]
    last_primaries: Optional[dict[str, list[tuple[str, dict[str, Any]]]]] = None
    last_recent: set[str] = set()
    cur = min(lookback_start, day_pt)
    while cur <= day_pt:
        if cur in parsed_sched and not (allow_scheduled_target and cur == day_pt):
            cur += timedelta(days=1)
            continue
        recent_fps: set[str] = set()
        for offset in range(1, _BANK_NO_REPEAT_WINDOW_DAYS + 1):
            recent_fps.update(history_fps.get(cur - timedelta(days=offset), ()))
        if cur == day_pt and extra_recent_fps:
            recent_fps.update(extra_recent_fps)
        topic_counts = {t: 0 for t in topics}
        cur_str = cur.isoformat()
        picked_for_day: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        day_fps: set[str] = set()
        used_families: set[str] = set()
        used_clusters: set[str] = set()
        for step_index, step_key in enumerate(_STEP_KEYS):
            chosen = _pick_step_primaries(
                cur_str,
                step_key,
                bank[step_key],
                desired_kinds=_SYNTH_STEP_KINDS[step_key],
                recent_fps=recent_fps,
                topic_counts=topic_counts,
                topics=topics,
                used_families=used_families,
                family_by_fp=family_by_fp,
                clusters_by_fp=clusters_by_fp,
                used_clusters=used_clusters,
                recent_clusters=recent_fps,
                later_clusters=step_clusters[step_index + 1:],
                later_steps=step_families[step_index + 1:],
                rules=rules,
                earlier=[rules[fp] for fp in day_fps],
                reserved_awards=sum(min_awards[s] for s in _STEP_KEYS[step_index + 1 :]),
                taste_ranks=taste_ranks,
            )
            if chosen is None:
                if taste_ranks:
                    # Reproduce the entire seeded rotation, including its own
                    # simulated history, without changing a process-wide flag.
                    return synthesize_daily_schedule_day(
                        day_pt, sched, extra_recent_fps=extra_recent_fps,
                        allow_scheduled_target=allow_scheduled_target,
                        market_details=market_details, _seeded_only=True,
                    )
                return None
            picked_for_day[step_key] = chosen
            day_fps.update(fp for fp, _ in chosen)
        # Simulated days rotate exact templates only. They were never served
        # and cannot put every story in a small bank on cooldown.
        history_fps[cur] = day_fps
        last_primaries = picked_for_day
        last_recent = recent_fps
        cur += timedelta(days=1)

    if last_primaries is None:
        return None

    day_str = day_pt.isoformat()
    step_cards_out: dict[str, list[dict[str, Any]]] = {}
    spares_out: dict[str, list[dict[str, Any]]] = {}
    for step_key in _STEP_KEYS:
        chosen = last_primaries[step_key]
        chosen_fps = {fp for fp, _ in chosen}
        step_cards_out[step_key] = [copy.deepcopy(tmpl) for _, tmpl in chosen]
        remaining = [(fp, tmpl) for fp, tmpl in bank[step_key] if fp not in chosen_fps]
        remaining.sort(
            key=lambda item: (
                not clusters_by_fp[item[0]].isdisjoint(last_recent),
                item[0] in last_recent,
                taste_ranks.get(item[0]),
                _deterministic_rank(day_str, item[0]),
            )
        )
        spares_out[step_key] = [copy.deepcopy(tmpl) for _, tmpl in remaining]

    return {
        "_check_writing": True,
        "_recent_clusters": sorted(key for key in last_recent if ":" in key),
        "steps": steps,
        "topics": topics,
        "step_cards": step_cards_out,
        "spares": spares_out,
    }


def _repair_auto_bank_entry(
    day_pt: date,
    schedule_day: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
    frozen_at: datetime,
) -> Optional[dict[str, Any]]:
    """Replace conflicting primaries with playable spares so live invariants hold."""
    day_str = day_pt.isoformat()
    repaired = copy.deepcopy(dict(schedule_day))
    step_cards = repaired["step_cards"]
    spares = repaired["spares"]
    topics: list[str] = list(repaired["topics"])

    resolved_cache: dict[str, Optional[dict[str, Any]]] = {}

    def _preview(tmpl: Mapping[str, Any]) -> Optional[dict[str, Any]]:
        cid = str(tmpl.get("id") or "")
        if cid not in resolved_cache:
            out = resolve_card_from_markets(tmpl, market_details, frozen_at, day_seed=day_str)
            resolved_cache[cid] = out[0] if out is not None else None
        return resolved_cache[cid]

    # Ensure Easy has both <50 and >50 playable `side` primaries when spares provide one.
    easy_sides = [
        (idx, tmpl, _preview(tmpl))
        for idx, tmpl in enumerate(step_cards["easy"])
        if tmpl.get("kind") == "side"
    ]
    playable_easy_sides = [(i, t, c) for i, t, c in easy_sides if c is not None]
    if len(playable_easy_sides) >= 2:
        has_lt50 = any(c["answer"] < 50 for _, _, c in playable_easy_sides)
        has_gt50 = any(c["answer"] > 50 for _, _, c in playable_easy_sides)
        if not (has_lt50 and has_gt50):
            want_gt = not has_gt50
            for s_idx, s_tmpl in enumerate(spares["easy"]):
                if s_tmpl.get("kind") != "side":
                    continue
                sc = _preview(s_tmpl)
                if sc is None:
                    continue
                if (want_gt and sc["answer"] > 50) or (not want_gt and sc["answer"] < 50):
                    swap_pos = playable_easy_sides[-1][0]
                    old = step_cards["easy"][swap_pos]
                    step_cards["easy"][swap_pos] = s_tmpl
                    spares["easy"][s_idx] = old
                    break

    # Ensure each of the 3 topics meets the >=3 floor using playable spares of matching kind.
    for _ in range(9):
        counts = {t: 0 for t in topics}
        for step_key in _STEP_KEYS:
            for tmpl in step_cards[step_key]:
                t = str(tmpl.get("topic") or "")
                if t in counts:
                    counts[t] += 1
        short = [t for t in topics if counts[t] < 3]
        if not short:
            break
        need_topic = min(short, key=lambda t: counts[t])
        swapped = False
        for step_key in ("hard", "easy", "medium"):
            for p_idx, p_tmpl in enumerate(step_cards[step_key]):
                pt = str(p_tmpl.get("topic") or "")
                if counts.get(pt, 0) <= 3:
                    continue
                for s_idx, s_tmpl in enumerate(spares[step_key]):
                    if str(s_tmpl.get("topic") or "") != need_topic:
                        continue
                    if str(s_tmpl.get("kind") or "") != str(p_tmpl.get("kind") or ""):
                        continue
                    if _preview(s_tmpl) is None:
                        continue
                    step_cards[step_key][p_idx] = s_tmpl
                    spares[step_key][s_idx] = p_tmpl
                    swapped = True
                    break
                if swapped:
                    break
            if swapped:
                break
        if not swapped:
            break

    return repaired


def _collect_bank_resolution_report(
    day_pt: date,
    schedule_day: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
    frozen_at: datetime,
) -> tuple[int, dict[str, str]]:
    """Measure how many unique templates resolve cleanly vs refusal reason per refused card."""
    day_str = day_pt.isoformat()
    resolved_count = 0
    refusals: dict[str, str] = {}
    seen_ids: set[str] = set()
    for bucket_name in ("step_cards", "spares"):
        bucket = schedule_day.get(bucket_name) or {}
        for step_key in _STEP_KEYS:
            for tmpl in bucket.get(step_key) or ():
                if not isinstance(tmpl, Mapping):
                    continue
                cid = str(tmpl.get("id") or "")
                if cid in seen_ids:
                    continue
                seen_ids.add(cid)
                reasons: list[str] = []
                outcome = resolve_card_from_markets(
                    tmpl,
                    market_details,
                    frozen_at,
                    day_seed=day_str,
                    refusal_reasons_out=reasons,
                )
                if outcome is not None:
                    resolved_count += 1
                else:
                    refusals[cid] = reasons[0] if reasons else "unplayable"
    return resolved_count, refusals


def _is_draft_edition(edition: Optional[GuessDailyEdition]) -> bool:
    if edition is None or not isinstance(edition.pack_json, Mapping):
        return False
    return edition.pack_json.get("status") == "draft"


def extract_edition_writer_meta(edition: Optional[GuessDailyEdition]) -> dict[str, Any]:
    """Return any `_writer_meta` dict stored inside `edition.source_snapshot`."""
    if edition is None or not isinstance(edition.source_snapshot, Sequence) or isinstance(edition.source_snapshot, (str, bytes)):
        return {}
    for item in reversed(edition.source_snapshot):
        if isinstance(item, Mapping) and item.get("_writer_meta"):
            return dict(item)
    return {}


def _is_writer_or_fallback_frozen(edition: GuessDailyEdition) -> bool:
    """True only when a frozen edition came from nightly writer or bank fallback (676: A)."""
    meta = extract_edition_writer_meta(edition)
    return bool(meta.get("draft_used") is True or meta.get("fallback_used") is True)


async def recent_story_clusters(
    db: AsyncSession,
    target_day: date,
    schedule: Mapping[str, Any],
    editions: Sequence[GuessDailyEdition],
    *,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> set[str]:
    """Use only scheduled primaries and served cards in the seven prior PT dates."""
    start = target_day - timedelta(days=_BANK_NO_REPEAT_WINDOW_DAYS)
    scheduled = schedule.get("days") or {}
    keys: set[str] = set()
    for offset in range(_BANK_NO_REPEAT_WINDOW_DAYS):
        entry = scheduled.get((start + timedelta(days=offset)).isoformat())
        if isinstance(entry, Mapping):
            keys.update(_primary_clusters(entry, market_details))

    for edition in editions:
        if not start <= edition.day_pt < target_day or _is_draft_edition(edition):
            continue
        if not isinstance(edition.pack_json, Mapping):
            continue
        for card in edition.pack_json.get("cards") or ():
            if isinstance(card, Mapping):
                keys.update(story_clusters(card, market_details, provenance=edition.source_snapshot))

    if market_details is not None:
        return keys
    # Old snapshots carry IDs, but may have no board title. Read only the
    # identifying columns in one batch, without repricing prior cards.
    ids = {
        int(mid) for key in keys
        if key.startswith("market:") and (mid := key.removeprefix("market:")).isdecimal()
    }
    if not ids:
        return keys
    try:
        # Isolate this optional lookup so a failed read cannot poison freeze.
        async with getattr(db, "begin_nested", nullcontext)():
            rows = await db.execute(
                select(
                    FuturesMarket.id,
                    FuturesMarket.name,
                    FuturesMarket.external_id,
                    FuturesMarket.event_id,
                    FuturesMarket.group_id,
                    FuturesMarket.market_metadata["event_title"].as_string().label("group_title"),
                    FuturesMarket.market_metadata["canonical_market_id"].as_string().label("canonical_market_id"),
                ).where(FuturesMarket.id.in_(ids))
            )
            for row in rows:
                keys.update(story_clusters({"market_id": row.id}, {row.id: row}))
    except (OperationalError, ProgrammingError):
        logger.warning("Daily story history: market_metadata_unavailable")
    return keys


async def _recent_frozen_bank_fps(
    db: AsyncSession, day: date, *, schedule: Mapping[str, Any] | None = None,
    market_details: Mapping[int, Mapping[str, Any]] | None = None,
) -> set[str]:
    """Recent bank content hashes and disjoint, namespaced story keys."""
    window_start = day - timedelta(days=_BANK_NO_REPEAT_WINDOW_DAYS)
    window_end = day - timedelta(days=1)
    rows = (
        await db.scalars(
            select(GuessDailyEdition).where(
                GuessDailyEdition.day_pt >= window_start,
                GuessDailyEdition.day_pt <= window_end,
            )
        )
    ).all()
    fps = await recent_story_clusters(
        db, day, schedule or {}, rows, market_details=market_details
    )
    for row in rows:
        pack = row.pack_json
        if not isinstance(pack, Mapping) or pack.get("status") == "draft":
            continue
        for card in pack.get("cards") or ():
            if not isinstance(card, Mapping):
                continue
            cid = str(card.get("id") or "")
            if cid.startswith("b_") and len(cid) >= 16:
                fps.add(cid.split("_", 2)[2].split("_", 1)[0])
    return fps


def _merged_passed_cards(*stores: Any, dropped_ids: set[str] | frozenset[str] = frozenset()) -> dict[str, list[dict[str, Any]]]:
    """Every stored card once, by step, in the order the tries passed them, without the dropped ones."""
    merged: dict[str, list[dict[str, Any]]] = {"easy": [], "medium": [], "hard": []}
    seen: set[str] = set(dropped_ids)
    for store in stores:
        if not isinstance(store, Mapping):
            continue
        for step, cards in merged.items():
            for card in store.get(step) or ():
                if isinstance(card, Mapping) and str(card.get("id")) not in seen:
                    seen.add(str(card.get("id")))
                    cards.append(dict(card))
    return merged if any(merged.values()) else {}


async def _upsert_draft_row(
    db: AsyncSession,
    target_day: date,
    *,
    now: datetime,
    draft_pack: dict[str, Any],
    draft_snap: list[dict[str, Any]],
    preserve_valid_draft: bool = False,
) -> GuessDailyEdition:
    """Insert or update a status='draft' edition row without touching frozen editions."""
    code = edition_code_for_day(target_day)
    existing = await db.scalar(
        select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
    )
    if existing is not None:
        if not _is_draft_edition(existing):
            return existing
        if (
            preserve_valid_draft
            and isinstance(existing.pack_json, Mapping)
            and isinstance(existing.pack_json.get("draft_day_entry"), Mapping)
        ):
            return existing
        if preserve_valid_draft and isinstance(existing.pack_json, Mapping):
            # Two tries can overlap, and one can stop before it writes anything. Neither may lose what
            # another passed, so the cards add up across the night.
            # A card the whole-day review took out stays out, whichever try still holds a copy.
            dropped_ids = {
                str(card_id)
                for store in (existing.pack_json, draft_pack)
                for card_id in store.get("dropped_card_ids") or ()
            }
            merged = _merged_passed_cards(
                existing.pack_json.get("passed_cards"), draft_pack.get("passed_cards"), dropped_ids=dropped_ids
            )
            draft_pack = {k: v for k, v in draft_pack.items() if k != "passed_cards"}
            if merged:
                draft_pack["passed_cards"] = merged
            if dropped_ids:
                draft_pack["dropped_card_ids"] = sorted(dropped_ids)
        existing.edition_code = code
        existing.frozen_at = now
        existing.pack_json = draft_pack
        existing.source_snapshot = draft_snap
        await db.commit()
        return existing

    try:
        bind = db.get_bind()
    except Exception:
        bind = None
    dialect_name = bind.dialect.name if bind is not None else ""
    if dialect_name == "postgresql":
        stmt = (
            pg_insert(GuessDailyEdition)
            .values(
                day_pt=target_day,
                edition_code=code,
                frozen_at=now,
                pack_json=draft_pack,
                source_snapshot=draft_snap,
            )
            .on_conflict_do_nothing(index_elements=["day_pt"])
        )
        await db.execute(stmt)
        await db.commit()
    else:
        db.add(
            GuessDailyEdition(
                day_pt=target_day,
                edition_code=code,
                frozen_at=now,
                pack_json=draft_pack,
                source_snapshot=draft_snap,
            )
        )
        await db.commit()
    edition = await db.scalar(
        select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
    )
    assert edition is not None
    return edition


async def stage_written_daily_draft(
    db: AsyncSession,
    target_day: date,
    day_entry: Mapping[str, Any],
    *,
    written_at: Optional[datetime] = None,
    writer_metrics: Optional[Mapping[str, Any]] = None,
) -> GuessDailyEdition:
    """Stage tomorrow's evening-written /guess draft in `GuessDailyEdition` (470: A/574: A)."""
    now = written_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    draft_pack = {
        "status": "draft",
        "day_pt": target_day.isoformat(),
        "draft_day_entry": copy.deepcopy(dict(day_entry)),
        "writer_metrics": dict(writer_metrics or {}),
        "cards": [],
    }
    draft_snap = [
        {
            "_writer_meta": True,
            "status": "draft",
            "written_at": now.isoformat(),
        }
    ]
    return await _upsert_draft_row(
        db, target_day, now=now, draft_pack=draft_pack, draft_snap=draft_snap
    )


async def load_passed_writer_cards(db: AsyncSession, target_day: date) -> dict[str, list[dict[str, Any]]]:
    """Cards an earlier failed try for ``target_day`` wrote and passed, by step. Empty when there are none."""
    if not callable(getattr(db, "scalar", None)):
        return {}
    existing = await db.scalar(
        select(GuessDailyEdition).where(GuessDailyEdition.day_pt == target_day)
    )
    if existing is None or not _is_draft_edition(existing) or not isinstance(existing.pack_json, Mapping):
        return {}
    stored = existing.pack_json.get("passed_cards")
    if not isinstance(stored, Mapping):
        return {}
    return {
        step: [copy.deepcopy(dict(card)) for card in stored.get(step) or () if isinstance(card, Mapping)]
        for step in ("easy", "medium", "hard")
    }


async def stage_written_daily_failure(
    db: AsyncSession,
    target_day: date,
    *,
    reason: str,
    written_at: Optional[datetime] = None,
    writer_metrics: Optional[Mapping[str, Any]] = None,
    passed_cards: Optional[Mapping[str, Sequence[Mapping[str, Any]]]] = None,
    dropped_card_ids: Optional[set[str]] = None,
) -> Optional[GuessDailyEdition]:
    """Record why the nightly writer missed `target_day` without clobbering any valid draft or frozen day (#14970).

    ``passed_cards`` are the cards the failed try wrote and passed. They wait in the draft row, which no
    player is served, for the next try of the same night (`load_passed_writer_cards`). ``dropped_card_ids``
    are the ones its whole-day review took out, which no later try gets back.
    """
    if not callable(getattr(db, "scalar", None)):
        return None
    now = written_at or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    clean_reason = str(reason or "insufficient_valid_cards").strip() or "insufficient_valid_cards"
    draft_pack = {
        "status": "draft",
        "day_pt": target_day.isoformat(),
        "draft_day_entry": None,
        "writer_failure_reason": clean_reason,
        "writer_metrics": dict(writer_metrics or {}),
        "cards": [],
    }
    if passed_cards and any(passed_cards.values()):
        draft_pack["passed_cards"] = {step: [dict(c) for c in cards] for step, cards in passed_cards.items()}
    if dropped_card_ids:
        draft_pack["dropped_card_ids"] = sorted(dropped_card_ids)
    draft_snap = [
        {
            "_writer_meta": True,
            "status": "draft_failed",
            "writer_failure_reason": clean_reason,
            "written_at": now.isoformat(),
        }
    ]
    return await _upsert_draft_row(
        db,
        target_day,
        now=now,
        draft_pack=draft_pack,
        draft_snap=draft_snap,
        preserve_valid_draft=True,
    )


def _repair_or_raise_auto_bank_pack(
    day: date,
    bank_entry: Mapping[str, Any],
    bank_details: Mapping[int, Mapping[str, Any]],
    now: datetime,
    initial_exc: GuessEditionUnavailableError,
    selected_out: dict[str, list[Mapping[str, Any]]] | None = None,
    *,
    report_failure: bool = True,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Repair an auto-bank entry after build failure or log and raise unscheduled."""
    repaired_entry = _repair_auto_bank_entry(day, bank_entry, bank_details, now)
    try:
        if repaired_entry is None:
            raise initial_exc
        return build_daily_pack(day, repaired_entry, bank_details, now, selected_out)
    except GuessEditionUnavailableError as repaired_exc:
        if not report_failure:
            raise
        resolved_count, refusals = _collect_bank_resolution_report(
            day, bank_entry, bank_details, now
        )
        logger.warning(
            "Guess auto-daily fallback for %s PT: resolved=%d card(s) across bank (<15 playable set); error=%s; refusals=%s",
            day.isoformat(),
            resolved_count,
            repaired_exc,
            refusals,
        )
        raise GuessEditionUnscheduledError(
            f"No daily schedule configured for {day.isoformat()} PT."
        ) from repaired_exc


async def _build_stock_pack(
    db: AsyncSession,
    day: date,
    bank_entry: Mapping[str, Any],
    market_details: Optional[Mapping[int, Mapping[str, Any]]],
    now: datetime,
    selected_out: dict[str, list[Mapping[str, Any]]] | None = None,
    *,
    seeded_fallback: Callable[[], Mapping[str, Any] | None] | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Build a stock day from as few market reads as it takes (#16635).

    A stock day carries every card ever played as a spare: over 400 markets, one read each.
    All of them first took 50 seconds, more than a web request may last. The first cards and
    a few spares are nearly always enough; the rest is read only when no valid day comes out.
    """
    known: Mapping[int, Mapping[str, Any]] = market_details or {}
    recent = set(bank_entry.get("_recent_clusters") or ())
    best = None
    best_repeats = 0
    asked: set[int] = set()
    for count in (*_STOCK_SPARES_READ_FIRST, None):
        if best and count is None and market_details is None:
            # Never reprice the entire bank just to improve a playable pack.
            break
        spares = {k: list(v or ())[:count] for k, v in (bank_entry.get("spares") or {}).items()}
        entry = {**bank_entry, "spares": spares, "_check_writing": True}
        unread = [mid for mid in _schedule_market_ids(entry) if mid not in asked]
        if market_details is None and unread:
            asked.update(unread)
            known = {**known, **await load_site_market_details(db, unread)}
        picks: dict[str, list[Mapping[str, Any]]] = {}
        try:
            built = build_daily_pack(day, entry, known, now, picks)
        except GuessEditionUnavailableError as exc:
            refusal = exc
            if count is None:
                break
            repaired = _repair_auto_bank_entry(day, entry, known, now)
            if not repaired:
                continue
            try:
                built = build_daily_pack(day, repaired, known, now, picks)
            except GuessEditionUnavailableError:
                continue

        repeated = sum(
            not story_clusters(card, known).isdisjoint(recent)
            for cards in picks.values() for card in cards if recent
        )
        if repeated:
            # An event link may appear only at pricing. Withhold recent spares
            # so a blocked later slot can reopen an earlier choice. Keep the
            # playable pack if the same batch cannot supply 15 fresh cards.
            try:
                built = build_daily_pack(day, entry, known, now, picks, fresh_only=True)
            except GuessEditionUnavailableError:
                logger.debug("Daily stock: fresh_batch_insufficient")
            else:
                repeated = 0
        if best is None or repeated < best_repeats:
            best, best_repeats = built, repeated
            if selected_out is not None:
                selected_out.update(picks)
        # A spare in an earlier step can release the only fresh option in
        # another. Stop once fresh, or once every step has exhausted its pool.
        if not best_repeats or count is None or not any(
            len(pool or ()) > count for pool in (bank_entry.get("spares") or {}).values()
        ):
            break
    if best is not None:
        return best
    # At this point every spare has been priced. A market can close or
    # reveal a conflict after selection. Replay the seeded order once on
    # the same prices, without new reads or relaxing any pack invariant.
    seeded = seeded_fallback() if seeded_fallback and is_live_taste_scoring_enabled() else None
    if seeded is None or seeded == bank_entry:
        return _repair_or_raise_auto_bank_pack(day, entry, known, now, refusal, selected_out)
    try:
        return _repair_or_raise_auto_bank_pack(
            day, entry, known, now, refusal, selected_out, report_failure=False
        )
    except GuessEditionUnavailableError:
        return await _build_stock_pack(db, day, seeded, known, now, selected_out)


async def _repair_written_pack(
    db: AsyncSession,
    day: date,
    entry: Mapping[str, Any],
    schedule: Mapping[str, Any],
    details: dict[int, Mapping[str, Any]],
    now: datetime,
    *,
    failure: GuessEditionUnavailableError,
    load_missing: bool,
    selected_out: dict[str, list[Mapping[str, Any]]] | None = None,
    behavioral_profiles: _Profiles | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    """Try the draft's own repairs first, then borrow from prior days only what is missing.

    That is a card of a topic that fell below three, or a card for a step with fewer than five
    left that can be played (#15273).
    """
    if len(entry.get("topics") or ()) != 3 or len(entry.get("steps") or ()) != 3:
        return None
    repaired = _repair_auto_bank_entry(day, entry, details, now)
    if repaired and repaired != entry:
        try:
            return build_daily_pack(day, repaired, details, now, selected_out)
        except GuessEditionUnavailableError:
            pass

    mains = [card for cards in entry["step_cards"].values() for card in cards]
    counts = Counter(card["topic"] for card in mains)
    playable = Counter(
        card["topic"]
        for card in mains
        if resolve_card_from_markets(card, details, now, day_seed=day.isoformat())
        is not None
    )
    threatened = {
        topic for topic in entry["topics"] if playable[topic] < 3 <= counts[topic]
    }
    if isinstance(failure, _TopicFloorError):
        threatened.add(failure.topic)
    short_steps = {
        step
        for step, cards in entry["step_cards"].items()
        if sum(
            _resolve_with_step_fit(
                card,
                details,
                now,
                day_seed=day.isoformat(),
                step_key=step,
                kept_in_step=(),
                prev_global_card=None,
            )
            is not None
            for card in chain(cards, (entry.get("spares") or {}).get(step) or ())
        )
        < 5
    }
    if not threatened and not short_steps:
        return None

    recent = await _recent_frozen_bank_fps(
        db, day, schedule=schedule, market_details=None if load_missing else details
    )
    # A missing topic first, by itself. The search tries a limited number of sets, so cards for
    # a short step come in only when that one finds none.
    rounds: list[Collection[str]] = [()] if threatened else []
    if short_steps:
        rounds.append(short_steps)
    for steps in rounds:
        topped, added = _fill_short_slots_from_bank(
            day,
            entry,
            schedule,
            extra_recent_fps=recent,
            only_topics=threatened,
            only_steps=steps,
            behavioral_profiles=behavioral_profiles,
        )
        if not added:
            continue
        if load_missing:
            unread = sorted(
                set(_schedule_market_ids(topped)) - set(_schedule_market_ids(entry)) - details.keys()
            )
            if unread:
                details.update(await load_site_market_details(db, unread))
        try:
            return build_daily_pack(day, topped, details, now, selected_out)
        except GuessEditionUnavailableError:
            continue
    return None


async def _try_freeze_written_draft(
    db: AsyncSession,
    existing: GuessDailyEdition,
    day: date,
    kept_draft_entry: Mapping[str, Any],
    market_details: Optional[Mapping[int, Mapping[str, Any]]],
    now: datetime,
    writer_metrics: Optional[dict[str, Any]],
    *,
    schedule: Mapping[str, Any],
    fallback_used: bool = False,
    fallback_reason: Optional[str] = None,
    behavioral_profiles: _Profiles | None = None,
) -> tuple[Optional[GuessDailyEdition], Optional[GuessEditionUnavailableError]]:
    """Freeze a written draft (with auto-bank repair if needed) into `existing`."""
    market_ids = _schedule_market_ids(kept_draft_entry)
    resolved_details = (
        market_details
        if market_details is not None
        else await load_site_market_details(db, market_ids)
    )
    try:
        pack, provenance = build_daily_pack(day, kept_draft_entry, resolved_details, now)
    except GuessEditionUnavailableError as draft_exc:
        repaired = await _repair_written_pack(
            db,
            day,
            kept_draft_entry,
            schedule,
            dict(resolved_details),
            now,
            failure=draft_exc,
            load_missing=market_details is None,
            behavioral_profiles=behavioral_profiles,
        )
        if repaired is None:
            return None, draft_exc
        pack, provenance = repaired

    meta: dict[str, Any] = {
        "_writer_meta": True,
        "status": "frozen",
        "draft_used": True,
        "fallback_used": fallback_used,
        "writer_metrics": writer_metrics,
    }
    if fallback_reason is not None:
        meta["fallback_reason"] = fallback_reason
    existing.edition_code = str(pack["code"])
    existing.frozen_at = now
    existing.pack_json = pack
    existing.source_snapshot = [*provenance, meta]
    await db.commit()
    return existing, None


async def get_or_freeze_daily_edition(
    db: AsyncSession,
    requested_day: Optional[date] = None,
    *,
    now_utc: Optional[datetime] = None,
    schedule: Optional[Mapping[str, Any]] = None,
    market_details: Optional[Mapping[int, Mapping[str, Any]]] = None,
    behavioral_profiles: _Profiles | None = None,
) -> GuessDailyEdition:
    """Return the frozen edition for `requested_day`, freezing today on first read.

    Never makes any model call on the reading path (574: A). If an evening-written
    draft exists for `today`, freezes live morning prices into it; otherwise falls
    back to the schedule or least-recently-played bank cards (Call 116).
    """
    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    today = today_pt(now)
    day = requested_day or today
    if day > today:
        raise GuessEditionNotFoundError(f"Edition day {day} is outside the active window.")

    existing = await db.scalar(
        select(GuessDailyEdition).where(GuessDailyEdition.day_pt == day)
    )
    sched: Optional[Mapping[str, Any]] = None
    raw_day_entry: Any = None
    if existing is not None and not _is_draft_edition(existing):
        if day != today or not _is_writer_or_fallback_frozen(existing):
            return existing
        sched = schedule or load_daily_schedule()
        raw_day_entry = (sched.get("days") or {}).get(day.isoformat())
        if not isinstance(raw_day_entry, Mapping):
            return existing
        if _override_in_cooldown(
            _override_cooldown_key(db, day, existing, raw_day_entry), now
        ):
            return existing

    if day != today:
        raise GuessEditionNotFoundError(f"No edition stored for {day}.")

    await _acquire_advisory_lock(
        db, _EDITION_LOCK_NS, int(day.strftime("%Y%m%d"))
    )
    existing = await db.scalar(
        select(GuessDailyEdition)
        .where(GuessDailyEdition.day_pt == day)
        .execution_options(populate_existing=True)
    )
    if existing is not None and not _is_draft_edition(existing):
        if not _is_writer_or_fallback_frozen(existing):
            return existing
        if sched is None:
            sched = schedule or load_daily_schedule()
            raw_day_entry = (sched.get("days") or {}).get(day.isoformat())
        if not isinstance(raw_day_entry, Mapping):
            return existing
        cooldown_key = _override_cooldown_key(db, day, existing, raw_day_entry)
        if _override_in_cooldown(cooldown_key, now):
            return existing
        entry_count = await db.scalar(
            select(func.count(GuessGroupEntry.id)).where(
                GuessGroupEntry.day_pt == day
            )
        )
        if int(entry_count or 0) > 0:
            _OVERRIDE_COOLDOWN[cooldown_key] = now
            logger.error(
                "GuessDailyEdition schedule override refused for %s PT: %d GuessGroupEntry row(s) already stored.",
                day.isoformat(),
                int(entry_count),
            )
            return existing
        market_ids = _schedule_market_ids(raw_day_entry)
        resolved_details = (
            market_details
            if market_details is not None
            else await load_site_market_details(db, market_ids)
        )
        try:
            pack, provenance = build_daily_pack(
                day, raw_day_entry, resolved_details, now
            )
        except GuessEditionUnavailableError as exc:
            _OVERRIDE_COOLDOWN[cooldown_key] = now
            logger.error(
                "GuessDailyEdition schedule override failed for %s PT (%s): %s",
                day.isoformat(),
                type(exc).__name__,
                exc,
            )
            return existing
        _OVERRIDE_COOLDOWN.pop(cooldown_key, None)
        prev_meta = extract_edition_writer_meta(existing)
        # Keep writer_metrics absent from override_meta so guess_quality reports source_kind='scheduled'.
        override_meta = {
            "_writer_meta": True,
            "status": "frozen",
            "draft_used": False,
            "fallback_used": False,
            "scheduled_precedence": True,
            "scheduled_override": True,
            "previous_draft_used": bool(prev_meta.get("draft_used")),
            "previous_fallback_used": bool(prev_meta.get("fallback_used")),
        }
        existing.edition_code = str(pack["code"])
        existing.frozen_at = now
        existing.pack_json = pack
        existing.source_snapshot = [*provenance, override_meta]
        await db.commit()
        return existing

    if sched is None:
        sched = schedule or load_daily_schedule()
        raw_day_entry = (sched.get("days") or {}).get(day.isoformat())
    has_scheduled_day = isinstance(raw_day_entry, Mapping)
    fallback_used = False
    fallback_reason: Optional[str] = None
    writer_metrics: Optional[dict[str, Any]] = None
    writer_failure_reason: Optional[str] = None
    kept_draft_entry: Optional[dict[str, Any]] = None

    if existing is not None and _is_draft_edition(existing):
        draft_payload = existing.pack_json
        raw_draft_entry = draft_payload.get("draft_day_entry")
        if isinstance(raw_draft_entry, Mapping):
            kept_draft_entry = copy.deepcopy(dict(raw_draft_entry))
        raw_wm = draft_payload.get("writer_metrics")
        writer_metrics = dict(raw_wm) if isinstance(raw_wm, Mapping) else None
        raw_wfr = draft_payload.get("writer_failure_reason") or (
            writer_metrics.get("stopped_reason") if isinstance(writer_metrics, Mapping) else None
        )
        if kept_draft_entry is None and isinstance(raw_wfr, str) and raw_wfr.strip():
            writer_failure_reason = raw_wfr.strip()

    # Call 117: a day the schedule already holds is served as scheduled; keep the
    # evening draft readable in metadata without replacing the scheduled set.
    if not has_scheduled_day and kept_draft_entry is not None:
        frozen_draft, draft_exc = await _try_freeze_written_draft(
            db,
            existing,
            day,
            kept_draft_entry,
            market_details,
            now,
            writer_metrics,
            schedule=sched,
            behavioral_profiles=behavioral_profiles,
        )
        if frozen_draft is not None:
            return frozen_draft
        fallback_used = True
        fallback_reason = f"draft_freeze_failed:{draft_exc}"
        logger.error(
            "Guess written draft for %s PT failed morning freeze (%s); falling back to bank.",
            day.isoformat(),
            draft_exc,
        )

    def _stock_day(*, seeded_only: bool = False) -> dict[str, Any] | None:
        return synthesize_daily_schedule_day(
            day, sched, extra_recent_fps=extra_recent, allow_scheduled_target=has_scheduled_day,
            market_details=market_details, behavioral_profiles=behavioral_profiles,
            _seeded_only=seeded_only,
        )

    is_auto_bank = not has_scheduled_day
    if is_auto_bank:
        extra_recent = await _recent_frozen_bank_fps(
            db, day, schedule=sched, market_details=market_details
        )
        day_entry = _stock_day()
        if not fallback_used:
            fallback_used = True
            fallback_reason = fallback_reason or (
                f"writer_failed:{writer_failure_reason}"
                if writer_failure_reason
                else "no_written_draft"
            )
            logger.error(
                "Guess nightly writer missed %s PT; serving Call 116 stock fallback (reason=%s).",
                day.isoformat(),
                fallback_reason,
            )
        if not isinstance(day_entry, Mapping):
            logger.warning(
                "Guess auto-daily fallback for %s PT: stock bank could not form 5 cards per step.",
                day.isoformat(),
            )
            raise GuessEditionUnscheduledError(
                f"No daily schedule configured for {day.isoformat()} PT."
            )
    else:
        day_entry = raw_day_entry

    if is_auto_bank:
        pack, provenance = await _build_stock_pack(
            db, day, day_entry, market_details, now, seeded_fallback=lambda: _stock_day(seeded_only=True)
        )
    else:
        market_ids = _schedule_market_ids(day_entry)
        resolved_details = (
            market_details
            if market_details is not None
            else await load_site_market_details(db, market_ids)
        )
        try:
            pack, provenance = build_daily_pack(day, day_entry, resolved_details, now)
        except GuessEditionUnavailableError as exc:
            fallback_used = True
            fallback_reason = f"scheduled_freeze_failed:{exc}"
            if existing is not None and kept_draft_entry is not None:
                frozen_draft, _draft_exc = await _try_freeze_written_draft(
                    db,
                    existing,
                    day,
                    kept_draft_entry,
                    market_details,
                    now,
                    writer_metrics,
                    schedule=sched,
                    fallback_used=True,
                    fallback_reason=fallback_reason,
                    behavioral_profiles=behavioral_profiles,
                )
                if frozen_draft is not None:
                    logger.error(
                        "Guess scheduled day for %s PT failed freeze (%s); serving evening written draft.",
                        day.isoformat(),
                        exc,
                    )
                    return frozen_draft
            logger.error(
                "Guess scheduled day for %s PT failed freeze (%s); checking short-slot Call 116 bank fill.",
                day.isoformat(),
                exc,
            )
            extra_recent = await _recent_frozen_bank_fps(
                db, day, schedule=sched, market_details=market_details
            )
            day_str_pt = day.isoformat()
            all_steps_have_written = all(
                any(
                    isinstance(tmpl, Mapping)
                    and resolve_card_from_markets(
                        tmpl, resolved_details, now, day_seed=day_str_pt
                    )
                    is not None
                    for tmpl in (
                        list((day_entry.get("step_cards") or {}).get(sk) or ())
                        + list((day_entry.get("spares") or {}).get(sk) or ())
                    )
                )
                for sk in _STEP_KEYS
            )
            filled_pack: Optional[tuple[dict[str, Any], list[dict[str, Any]]]] = None
            if all_steps_have_written:
                topped_entry, added_spares = _fill_short_slots_from_bank(
                    day,
                    day_entry,
                    sched,
                    extra_recent_fps=extra_recent,
                    behavioral_profiles=behavioral_profiles,
                )
                if added_spares > 0:
                    if market_details is not None:
                        topped_details = market_details
                    else:
                        missing_ids = [
                            mid
                            for mid in _schedule_market_ids(topped_entry)
                            if mid not in resolved_details
                        ]
                        if missing_ids:
                            extra_details = await load_site_market_details(db, missing_ids)
                            topped_details = {**resolved_details, **extra_details}
                        else:
                            topped_details = resolved_details
                    try:
                        filled_pack = build_daily_pack(day, topped_entry, topped_details, now)
                    except GuessEditionUnavailableError as fill_exc:
                        logger.warning(
                            "Guess short-slot Call 116 bank fill could not repair %s PT (%s); trying full stock fallback.",
                            day.isoformat(),
                            fill_exc,
                        )
            if filled_pack is not None:
                pack, provenance = filled_pack
                fallback_reason = f"scheduled_freeze_failed:short_slot_bank_fill:{exc}"
            else:
                logger.error(
                    "Guess scheduled day for %s PT failed freeze (%s); attempting Call 116 stock fallback.",
                    day.isoformat(),
                    exc,
                )
                bank_entry = _stock_day()
                if not isinstance(bank_entry, Mapping):
                    logger.warning(
                        "Guess auto-daily fallback for %s PT: stock bank could not form 5 cards per step.",
                        day.isoformat(),
                    )
                    raise
                try:
                    pack, provenance = await _build_stock_pack(
                        db, day, bank_entry, market_details, now,
                        seeded_fallback=lambda: _stock_day(seeded_only=True),
                    )
                except GuessEditionUnscheduledError as unsched_exc:
                    raise exc from unsched_exc
                logger.error(
                    "Guess scheduled day for %s PT failed freeze (%s); serving Call 116 stock fallback.",
                    day.isoformat(),
                    exc,
                )
    code = str(pack["code"])
    snapshot_out: list[dict[str, Any]] = list(provenance)
    if fallback_used:
        snapshot_out.append(
            {
                "_writer_meta": True,
                "status": "frozen",
                "draft_used": False,
                "fallback_used": True,
                "fallback_reason": fallback_reason,
                "writer_metrics": writer_metrics,
            }
        )
    elif has_scheduled_day and kept_draft_entry is not None:
        snapshot_out.append(
            {
                "_writer_meta": True,
                "status": "frozen",
                "draft_used": False,
                "draft_kept": True,
                "scheduled_precedence": True,
                "fallback_used": False,
                "kept_draft_day_entry": kept_draft_entry,
                "writer_metrics": writer_metrics,
            }
        )

    if existing is not None and _is_draft_edition(existing):
        existing.edition_code = code
        existing.frozen_at = now
        existing.pack_json = pack
        existing.source_snapshot = snapshot_out
        await db.commit()
        return existing

    try:
        bind = db.get_bind()
    except Exception:
        bind = None
    dialect_name = bind.dialect.name if bind is not None else ""

    if dialect_name == "postgresql":
        stmt = (
            pg_insert(GuessDailyEdition)
            .values(
                day_pt=day,
                edition_code=code,
                frozen_at=now,
                pack_json=pack,
                source_snapshot=snapshot_out,
            )
            .on_conflict_do_nothing(index_elements=["day_pt"])
        )
        await db.execute(stmt)
        await db.commit()
    else:
        try:
            async with db.begin_nested():
                db.add(
                    GuessDailyEdition(
                        day_pt=day,
                        edition_code=code,
                        frozen_at=now,
                        pack_json=pack,
                        source_snapshot=snapshot_out,
                    )
                )
            await db.commit()
        except IntegrityError:
            await db.rollback()

    edition = await db.scalar(
        select(GuessDailyEdition).where(GuessDailyEdition.day_pt == day)
    )
    if edition is None:
        raise GuessEditionUnavailableError(f"Failed to freeze edition for {day}.")
    return edition


async def _signed_in_entry_ids_for_day(db: AsyncSession, day_pt: date) -> set[int]:
    """Return board entry IDs attributed to signed-in games (zero PII)."""
    try:
        ids = (
            await db.scalars(
                select(GuessUserGame.board_entry_id).where(
                    GuessUserGame.day_pt == day_pt,
                    GuessUserGame.board_entry_id.is_not(None),
                )
            )
        ).all()
    except (OperationalError, ProgrammingError) as exc:
        if "guess_user_games" in str(exc):
            return set()
        raise
    return {int(eid) for eid in ids if eid is not None}


async def build_group_board_payload(
    db: AsyncSession,
    edition: GuessDailyEdition,
    group_code: str,
) -> dict[str, Any]:
    """Load one group's visible entries and score them server-side from answers."""
    rows = (
        await db.scalars(
            select(GuessGroupEntry)
            .where(
                GuessGroupEntry.day_pt == edition.day_pt,
                GuessGroupEntry.group_code == group_code,
                GuessGroupEntry.hidden_at.is_(None),
            )
            .order_by(GuessGroupEntry.id.asc())
        )
    ).all()
    signed_in_ids = await _signed_in_entry_ids_for_day(db, edition.day_pt)
    pack = edition.pack_json
    entries_out: list[dict[str, Any]] = []
    for row in rows:
        scored = score_answers(pack, row.answers, row.step_times)
        entries_out.append(
            {
                "entry_id": int(row.id),
                "nickname": row.nickname,
                "answers": scored["answers"],
                "step_times": scored["step_times"],
                "points": scored["points"],
                "step_points": scored["step_points"],
                "step_labels": scored["step_labels"],
                "total_time_seconds": scored["total_time_seconds"],
                "is_signed_in": int(row.id) in signed_in_ids,
            }
        )
    entries_out.sort(key=lambda e: (-e["points"], e["total_time_seconds"], e["nickname"].casefold()))
    return {
        "day": edition.day_pt.isoformat(),
        "edition_code": edition.edition_code,
        "group_code": group_code,
        "entries": entries_out,
    }


@lru_cache(maxsize=1)
def _load_public_board_name_lists() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Load the two plain-word lists used to label public board rows (#15330, 744: A)."""
    raw = json.loads(PUBLIC_BOARD_NAMES_PATH.read_text(encoding="utf-8"))
    adjectives = tuple(
        str(w).strip() for w in (raw.get("adjectives") or ()) if str(w).strip()
    )
    nouns = tuple(
        str(w).strip() for w in (raw.get("nouns") or ()) if str(w).strip()
    )
    if not adjectives or not nouns:
        raise ValueError("public_board_names.json must define non-empty adjectives and nouns")
    return adjectives, nouns


def assign_public_board_name(day_iso: str, entry_id: int, used_names: set[str]) -> str:
    """Assign a deterministic, per-day unique '<Adjective> <Noun>' label from (day, entry_id).

    Nothing is persisted on the row: the public board computes the same name for every
    viewer on any day (including past days) while never exposing typed nicknames (#15330).
    """
    adjectives, nouns = _load_public_board_name_lists()
    noun_count = len(nouns)
    total = len(adjectives) * noun_count
    digest = hashlib.sha256(f"{day_iso}:{int(entry_id)}".encode("utf-8")).digest()
    start = int.from_bytes(digest[:8], "big") % total
    step = ((int.from_bytes(digest[8:12], "big") * 2) + 1) % total
    if step == 0 or math.gcd(step, total) != 1:
        step = 1
        while math.gcd(step, total) != 1:
            step += 1

    base_candidate = ""
    for attempt in range(total):
        idx = (start + attempt * step) % total
        candidate = f"{adjectives[idx // noun_count]} {nouns[idx % noun_count]}"
        if not base_candidate:
            base_candidate = candidate
        if candidate not in used_names and candidate.casefold() != "pure luck":
            used_names.add(candidate)
            return candidate

    suffix = 2
    while True:
        candidate = f"{base_candidate} {suffix}"
        if candidate not in used_names:
            used_names.add(candidate)
            return candidate
        suffix += 1


TYPED_NAMES_SWITCH_DAY = date(2026, 12, 15)


def _public_board_placeholder(entry_id: int) -> str:
    return f"Player {entry_id % 10000:04d}"


async def build_public_board_snapshot(
    db: AsyncSession,
    edition: GuessDailyEdition,
) -> dict[str, Any]:
    """Build one PT day's public board snapshot across all visible finished games.

    Omit group codes. Cache the assigned name and keep the first entry's typed
    name internal until the page is rendered for a particular request.
    """
    rows = (
        await db.scalars(
            select(GuessGroupEntry)
            .where(
                GuessGroupEntry.day_pt == edition.day_pt,
                GuessGroupEntry.hidden_at.is_(None),
            )
            .order_by(GuessGroupEntry.id.asc())
        )
    ).all()
    signed_in_ids = await _signed_in_entry_ids_for_day(db, edition.day_pt)
    pack = edition.pack_json
    entries_out: list[dict[str, Any]] = []
    entries_by_id: dict[int, dict[str, Any]] = {}
    seen_games: dict[tuple[tuple[int, ...], tuple[int, ...]], int] = {}
    aliases: dict[str, int] = {}
    used_names: set[str] = set()
    day_iso = edition.day_pt.isoformat()
    for row in rows:
        scored = score_answers(pack, row.answers, row.step_times)
        dedup_key = (tuple(scored["answers"]), tuple(scored["step_times"]))
        row_id = int(row.id)
        if dedup_key in seen_games:
            canon_id = seen_games[dedup_key]
            aliases[str(row_id)] = canon_id
            if row_id in signed_in_ids:
                entries_by_id[canon_id]["is_signed_in"] = True
            continue
        seen_games[dedup_key] = row_id
        assigned_name = assign_public_board_name(day_iso, row_id, used_names)
        typed_name = (
            str(getattr(row, "nickname", None) or "").strip() or _public_board_placeholder(row_id)
        )
        entry_dict = {
            "entry_id": row_id,
            "nickname": assigned_name,
            "_typed_nickname": typed_name,
            "points": scored["points"],
            "step_points": scored["step_points"],
            "step_labels": scored["step_labels"],
            "total_time_seconds": scored["total_time_seconds"],
            "is_signed_in": row_id in signed_in_ids,
        }
        entries_by_id[row_id] = entry_dict
        entries_out.append(entry_dict)
    entries_out.sort(key=lambda e: (-e["points"], e["total_time_seconds"], e["entry_id"]))

    prev_points: Optional[int] = None
    prev_rank = 0
    for idx, item in enumerate(entries_out, start=1):
        if prev_points is None or item["points"] != prev_points:
            prev_points = item["points"]
            prev_rank = idx
        item["rank"] = prev_rank

    steps_meta = [
        {"name": str(step.get("name") or "")}
        for step in (pack.get("steps") or ())
    ]
    pure_luck_row = build_pure_luck_board_row(pack, entries_out)
    score_curve = build_score_curve(pack, entries_out)
    return {
        "day": edition.day_pt.isoformat(),
        "edition_code": edition.edition_code,
        "steps": steps_meta,
        "entries": entries_out,
        "pure_luck": pure_luck_row,
        "score_curve": score_curve,
        "_entry_id_aliases": aliases,
    }


def slice_public_board_page(
    snapshot: Mapping[str, Any],
    *,
    page: int = 1,
    page_size: int = 25,
    entry_id: Optional[int] = None,
    include_typed_names: bool = False,
) -> dict[str, Any]:
    """Slice one page plus optional ``me`` lookup from a cached public board snapshot."""
    entries = list(snapshot.get("entries") or ())
    total_count = len(entries)
    safe_size = max(1, min(100, int(page_size)))
    total_pages = max(1, math.ceil(total_count / safe_size)) if total_count > 0 else 1
    safe_page = max(1, min(int(page), total_pages))
    start = (safe_page - 1) * safe_size

    try:
        day_ok = date.fromisoformat(str(snapshot.get("day") or "")) >= TYPED_NAMES_SWITCH_DAY
    except ValueError:
        day_ok = False
    show_typed = bool(include_typed_names and day_ok)
    target_id = entry_id
    if entry_id is not None:
        aliases = snapshot.get("_entry_id_aliases") or {}
        target_id = int(aliases.get(str(entry_id), entry_id))
    shared_id = target_id if target_id != entry_id else None

    def _public_row(item: Mapping[str, Any]) -> dict[str, Any]:
        out = dict(item)
        typed_val = out.pop("_typed_nickname", None)
        # Equal games share a rank. The first player's name may belong to
        # someone else, so use the same neutral label on the page and in me.
        if show_typed and shared_id is not None and item.get("entry_id") == shared_id:
            out["nickname"] = _public_board_placeholder(shared_id)
        elif show_typed and isinstance(typed_val, str) and typed_val:
            out["nickname"] = typed_val
        return out

    page_entries = [_public_row(item) for item in entries[start : start + safe_size]]

    me_entry = None
    if target_id is not None:
        for item in entries:
            if int(item.get("entry_id") or -1) == target_id:
                me_entry = _public_row(item)
                break

    return {
        "day": snapshot["day"],
        "edition_code": snapshot["edition_code"],
        "steps": list(snapshot.get("steps") or ()),
        "total_count": total_count,
        "player_count": total_count,
        "page": safe_page,
        "page_size": safe_size,
        "total_pages": total_pages,
        "entries": page_entries,
        "me": me_entry,
        "pure_luck": snapshot.get("pure_luck"),
        "score_curve": snapshot.get("score_curve"),
    }


async def sweep_expired_guess_data(
    db: AsyncSession,
    *,
    today: Optional[date] = None,
) -> dict[str, Any]:
    """Keep all stored editions and group entries permanently (470: A)."""
    _ = (db, today)
    return {
        "cutoff_day_pt": None,
        "deleted_entries": 0,
        "deleted_editions": 0,
    }


PURE_LUCK_LEAD_MIN_DAYS = 3
SLIDER_BIAS_MIN_CARDS = 5
SLIDER_BIAS_MIN_ABS_POINTS = 2
ALL_TOPIC_MIN_CARDS = 5
ALL_TOPIC_MIN_OTHER_PLAYERS = 5
FRIEND_RECORD_MIN_GAMES = 2
_PLACEHOLDER_OPPONENT_RE = re.compile(r"^player\s+\d+$", re.IGNORECASE)


def _pure_luck_topic_points_by_day(
    editions_by_day: Mapping[date, Mapping[str, Any]],
) -> dict[date, dict[str, dict[str, int]]]:
    """Return {day: {card_id: {'topic': str, 'points': int}}} for Pure Luck's pack draws."""
    per_day: dict[date, dict[str, dict[str, int]]] = {}
    for day_val, pack in editions_by_day.items():
        if not isinstance(pack, Mapping):
            continue
        cards = pack.get("cards") or ()
        if not cards:
            continue
        pl_answers = pure_luck_answers_for_pack(pack)
        card_map: dict[str, dict[str, int]] = {}
        for idx, card in enumerate(cards):
            if not isinstance(card, Mapping):
                continue
            card_id = str(card.get("id") or "")
            if not card_id:
                continue
            pl_guess = pl_answers[idx] if idx < len(pl_answers) else None
            card_map[card_id] = {
                "topic": str(card.get("topic") or "Other").strip() or "Other",
                "points": int(points_for(card, pl_guess)),
            }
        per_day[day_val] = card_map
    return per_day


def _summarize_friend_record(
    friend_entries: Optional[Sequence[Mapping[str, Any]]],
) -> Optional[dict[str, Any]]:
    """Aggregate unique group-board wins against named friends (#15642 Slice 5)."""
    if not friend_entries:
        return None
    seen_matchups: set[tuple[date, str, str]] = set()
    by_friend: dict[tuple[str, str], dict[str, Any]] = {}
    for item in friend_entries:
        group_code = str(item.get("group_code") or "").strip()
        raw_name = str(item.get("nickname") or "").strip()
        day_val = item.get("day_pt")
        if not group_code or not raw_name or not isinstance(day_val, date):
            continue
        key = raw_name.lower()
        board_key = group_code.lower()
        if key in {"you", "pure luck"} or _PLACEHOLDER_OPPONENT_RE.match(raw_name):
            continue
        matchup_key = (day_val, board_key, key)
        if matchup_key in seen_matchups:
            continue
        seen_matchups.add(matchup_key)
        entry = by_friend.setdefault(
            (board_key, key),
            {
                "nickname": raw_name,
                "wins": 0,
                "games": 0,
                "latest_day": day_val,
            },
        )
        entry["games"] += 1
        if int(item.get("my_points") or 0) > int(item.get("opp_points") or 0):
            entry["wins"] += 1
        if day_val >= entry["latest_day"]:
            entry["latest_day"] = day_val
            entry["nickname"] = raw_name

    eligible = [
        item for item in by_friend.values() if int(item["games"]) >= FRIEND_RECORD_MIN_GAMES
    ]
    if not eligible:
        return None
    best = max(
        eligible,
        key=lambda item: (
            1 if int(item["wins"]) > 0 else 0,
            int(item["games"]),
            int(item["wins"]),
            item["latest_day"].toordinal(),
            item["nickname"],
        ),
    )
    return {
        "nickname": str(best["nickname"]),
        "wins": int(best["wins"]),
        "games": int(best["games"]),
    }


async def load_five_card_days(
    db: AsyncSession, *, user_id: int, today: date
) -> set[date]:
    """The earlier days this account played the first five Daily cards (570: A, #15273).

    Today's is left out: the app adds today to these numbers itself while
    ``daily_played`` is false (#15310). It is in them from tomorrow.
    """
    days = await db.scalars(
        select(GuessUserGame.day_pt).where(
            GuessUserGame.user_id == user_id,
            GuessUserGame.game_kind == FIVE_CARD_DAY_KIND,
            GuessUserGame.day_pt < today,
        )
    )
    return set(days.all())


def summarize_user_game_stats(
    daily_games: Sequence[GuessUserGame],
    answers: Sequence[GuessUserAnswer],
    *,
    today: Optional[date] = None,
    editions_by_day: Optional[Mapping[date, Mapping[str, Any]]] = None,
    all_topic_totals: Optional[Mapping[str, Mapping[str, Any]]] = None,
    friend_entries: Optional[Sequence[Mapping[str, Any]]] = None,
    five_card_days: Collection[date] = (),
) -> dict[str, Any]:
    """Compute Pacific-day Daily streaks, scores, topic accuracy, and #15642 comparisons.

    ``five_card_days`` count as days played. They have no score or answers of their own.
    """
    effective_today = today or today_pt()
    ordered = sorted(daily_games, key=lambda row: (row.day_pt, int(row.id or 0)))
    days_set = {row.day_pt for row in ordered} | set(five_card_days)
    sorted_days = sorted(days_set)

    best_streak = 0
    run_len = 0
    prev_day: Optional[date] = None
    for d in sorted_days:
        if prev_day is not None and (d - prev_day).days == 1:
            run_len += 1
        else:
            run_len = 1
        if run_len > best_streak:
            best_streak = run_len
        prev_day = d

    current_streak = 0
    cursor: Optional[date] = None
    if effective_today in days_set:
        cursor = effective_today
    elif (effective_today - timedelta(days=1)) in days_set:
        cursor = effective_today - timedelta(days=1)
    while cursor is not None and cursor in days_set:
        current_streak += 1
        cursor = cursor - timedelta(days=1)

    if not ordered:
        return {
            "days_played": len(days_set),
            "current_streak": current_streak,
            "best_streak": best_streak,
            "best_score": None,
            "average_score": None,
            "accuracy_by_topic": {},
            "recent_plays": [],
            "pure_luck_lead": None,
            "slider_bias": None,
            "friend_record": None,
        }

    scores = [int(row.score or 0) for row in ordered]
    best_score = max(scores)
    avg_score = round(sum(scores) / len(scores), 1)

    pl_by_day = _pure_luck_topic_points_by_day(editions_by_day or {})
    day_topic_points: dict[tuple[date, str], list[int]] = {}
    bias_totals: dict[str, list[float | int]] = {}

    topic_totals: dict[str, dict[str, Any]] = {}
    for ans in answers:
        topic = str(ans.topic or "Other").strip() or "Other"
        earned = int(ans.points or 0)
        max_pts = max(FULL_POINTS, earned)
        is_hit = bool(ans.is_correct) if ans.is_correct is not None else earned > 0
        bucket = topic_totals.setdefault(
            topic,
            {
                "hits": 0,
                "cards": 0,
                "earned_points": 0,
                "max_points": 0,
                "accuracy": 0.0,
                "all_accuracy": None,
                "all_cards": None,
                "slider_bias": None,
                "slider_cards": 0,
            },
        )
        bucket["cards"] += 1
        if is_hit:
            bucket["hits"] += 1
        bucket["earned_points"] += earned
        bucket["max_points"] += max_pts

        kind = str(ans.card_kind or "").strip().lower()
        if ans.signed_bias is not None and kind not in _TAP_KINDS and kind != "tap":
            bt = bias_totals.setdefault(topic, [0.0, 0])
            bt[0] = float(bt[0]) + float(ans.signed_bias)
            bt[1] = int(bt[1]) + 1

        day_map = pl_by_day.get(ans.day_pt)
        if day_map is not None:
            pl_card = day_map.get(str(ans.card_id or ""))
            if pl_card is not None:
                pair = day_topic_points.setdefault((ans.day_pt, topic), [0, 0])
                pair[0] += earned
                pair[1] += int(pl_card["points"])

    for topic, bucket in topic_totals.items():
        cards = bucket["cards"]
        bucket["accuracy"] = round(bucket["hits"] / cards, 4) if cards > 0 else 0.0
        if all_topic_totals and topic in all_topic_totals:
            all_row = all_topic_totals[topic]
            all_cards = int(all_row.get("cards") or 0)
            all_hits = int(all_row.get("hits") or 0)
            all_players = all_row.get("players")
            if (
                all_players is not None
                and int(all_players) >= ALL_TOPIC_MIN_OTHER_PLAYERS
                and all_cards >= ALL_TOPIC_MIN_CARDS
                and all_cards > 0
            ):
                bucket["all_accuracy"] = round(all_hits / all_cards, 4)
                bucket["all_cards"] = all_cards
        if topic in bias_totals:
            bias_sum, bias_cards = float(bias_totals[topic][0]), int(bias_totals[topic][1])
            if bias_cards > 0:
                bucket["slider_bias"] = round(bias_sum / bias_cards, 1)
                bucket["slider_cards"] = bias_cards

    pl_topic_days: dict[str, list[int]] = {}
    for (_day_val, topic), (user_pts, pl_pts) in day_topic_points.items():
        counts = pl_topic_days.setdefault(topic, [0, 0])
        counts[1] += 1
        if user_pts > pl_pts:
            counts[0] += 1

    pure_luck_lead: Optional[dict[str, Any]] = None
    eligible_pl = [
        (topic, beat_days, total_days)
        for topic, (beat_days, total_days) in pl_topic_days.items()
        if total_days >= PURE_LUCK_LEAD_MIN_DAYS and beat_days > 0
    ]
    if eligible_pl:
        best_topic, beat_days, total_days = max(
            eligible_pl,
            key=lambda item: (item[1] / item[2], item[1], item[2], item[0]),
        )
        pure_luck_lead = {
            "topic": best_topic,
            "beat_days": beat_days,
            "total_days": total_days,
        }

    slider_bias: Optional[dict[str, Any]] = None
    eligible_bias = []
    for topic, bucket in topic_totals.items():
        mean_bias = bucket.get("slider_bias")
        bias_cards = int(bucket.get("slider_cards") or 0)
        if mean_bias is None or bias_cards < SLIDER_BIAS_MIN_CARDS:
            continue
        rounded_pts = round(float(mean_bias))
        if abs(rounded_pts) < SLIDER_BIAS_MIN_ABS_POINTS:
            continue
        eligible_bias.append((topic, float(mean_bias), int(rounded_pts), bias_cards))
    if eligible_bias:
        b_topic, b_mean, b_rounded, b_cards = max(
            eligible_bias,
            key=lambda item: (abs(item[1]), item[3], item[0]),
        )
        slider_bias = {
            "topic": b_topic,
            "mean_points": round(b_mean, 1),
            "rounded_points": abs(b_rounded),
            "direction": "high" if b_rounded > 0 else "low",
            "cards": b_cards,
        }

    friend_record = _summarize_friend_record(friend_entries)

    recent_plays = [
        {
            "day": row.day_pt.isoformat(),
            "score": int(row.score or 0),
            "correct_count": int(row.correct_count or 0),
        }
        for row in reversed(ordered[-14:])
    ]

    return {
        "days_played": len(days_set),
        "current_streak": current_streak,
        "best_streak": best_streak,
        "best_score": best_score,
        "average_score": avg_score,
        "accuracy_by_topic": topic_totals,
        "recent_plays": recent_plays,
        "pure_luck_lead": pure_luck_lead,
        "slider_bias": slider_bias,
        "friend_record": friend_record,
    }


def _row_field(row: Any, name: str, default: Any = None) -> Any:
    if isinstance(row, Mapping):
        return row.get(name, default)
    return getattr(row, name, default)


def _is_int_value(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _edition_carries_slider_answers(pack: Mapping[str, Any]) -> bool:
    cards = pack.get("cards")
    if not isinstance(cards, Sequence) or isinstance(cards, (str, bytes)):
        return False
    for card in cards:
        if not isinstance(card, Mapping):
            continue
        kind = card.get("kind")
        if kind == "chance" and _is_int_value(card.get("answer")):
            return True
        if kind == "duo":
            parts = card.get("parts")
            if (
                isinstance(parts, Sequence)
                and not isinstance(parts, (str, bytes))
                and len(parts) >= 2
                and isinstance(parts[0], Mapping)
                and isinstance(parts[1], Mapping)
                and _is_int_value(parts[0].get("answer"))
                and _is_int_value(parts[1].get("answer"))
            ):
                return True
    return False


def summarize_guess_eval_window(
    editions_by_day: Mapping[date, Mapping[str, Any]],
    entries: Sequence[Any],
    *,
    end_day: date,
    days: int = 7,
    ratings: Optional[Sequence[Any]] = None,
    signed_in_level_counts: Optional[Mapping[str, int]] = None,
) -> dict[str, Any]:
    """Aggregate read-only /guess eval counts across stored tables (#14082, #12619, #14482).

    Privacy invariant: NEVER returns nicknames, group codes, raw answers, or
    individual entry/rating rows — aggregate counts, shares, and step medians only.
    """
    safe_days = max(1, min(30, int(days)))
    start_day = end_day - timedelta(days=safe_days - 1)
    day_list = [start_day + timedelta(days=offset) for offset in range(safe_days)]

    entries_by_day: dict[date, list[Any]] = {d: [] for d in day_list}
    boards_by_day: dict[date, dict[str, int]] = {d: {} for d in day_list}
    day_pairs: dict[date, set[tuple[str, str]]] = {d: set() for d in day_list}
    ratings_by_day: dict[date, list[dict[str, Any]]] = {d: [] for d in day_list}

    for r_row in ratings or ():
        r_day = _row_field(r_row, "day_pt", None)
        if not isinstance(r_day, date) or r_day < start_day or r_day > end_day:
            continue
        cid = str(_row_field(r_row, "card_id", "") or "").strip()
        if not cid:
            continue
        ratings_by_day[r_day].append(
            {
                "card_id": cid,
                "card_up": max(0, int(_row_field(r_row, "card_up", 0) or 0)),
                "card_down": max(0, int(_row_field(r_row, "card_down", 0) or 0)),
                "roast_no": max(0, int(_row_field(r_row, "roast_no", 0) or 0)),
                "roast_okay": max(0, int(_row_field(r_row, "roast_okay", 0) or 0)),
                "roast_good": max(0, int(_row_field(r_row, "roast_good", 0) or 0)),
                "roast_funny": max(0, int(_row_field(r_row, "roast_funny", 0) or 0)),
                "roast_too_good": max(0, int(_row_field(r_row, "roast_too_good", 0) or 0)),
            }
        )
    for d in day_list:
        ratings_by_day[d].sort(key=lambda item: item["card_id"])

    for row in entries:
        if _row_field(row, "hidden_at", None) is not None:
            continue
        day_val = _row_field(row, "day_pt", None)
        if not isinstance(day_val, date) or day_val < start_day or day_val > end_day:
            continue
        entries_by_day[day_val].append(row)
        group_code = str(_row_field(row, "group_code", "") or "")
        if group_code:
            boards_by_day[day_val][group_code] = boards_by_day[day_val].get(group_code, 0) + 1
            nick_lower = str(_row_field(row, "nickname_lower", "") or "").strip().lower()
            if nick_lower:
                day_pairs[day_val].add((group_code, nick_lower))

    per_day: list[dict[str, Any]] = []
    for d in day_list:
        board_counts = boards_by_day[d]
        day_card_ratings = ratings_by_day[d]
        per_day.append(
            {
                "day": d.isoformat(),
                "finished_games_joined_board": len(entries_by_day[d]),
                "boards_with_two_or_more": sum(1 for c in board_counts.values() if c >= 2),
                "total_boards": len(board_counts),
                "card_ratings": day_card_ratings,
            }
        )

    total_card_up = sum(c["card_up"] for d in day_list for c in ratings_by_day[d])
    total_card_down = sum(c["card_down"] for d in day_list for c in ratings_by_day[d])
    total_roast_by_face = {
        "no": sum(c["roast_no"] for d in day_list for c in ratings_by_day[d]),
        "okay": sum(c["roast_okay"] for d in day_list for c in ratings_by_day[d]),
        "good": sum(c["roast_good"] for d in day_list for c in ratings_by_day[d]),
        "funny": sum(c["roast_funny"] for d in day_list for c in ratings_by_day[d]),
        "too_good": sum(c["roast_too_good"] for d in day_list for c in ratings_by_day[d]),
    }
    total_roast_ratings = sum(total_roast_by_face.values())
    rated_cards_in_window = sum(len(ratings_by_day[d]) for d in day_list)

    finished_in_window = sum(item["finished_games_joined_board"] for item in per_day)
    boards_2plus_in_window = sum(item["boards_with_two_or_more"] for item in per_day)
    total_boards_in_window = sum(item["total_boards"] for item in per_day)

    # Metric 2: share of guesses within 10 percentage points on frozen chance/duo cards.
    within_10_count = 0
    evaluable_guesses = 0
    any_edition_has_answers = any(
        _edition_carries_slider_answers(pack)
        for day_val, pack in editions_by_day.items()
        if start_day <= day_val <= end_day and isinstance(pack, Mapping)
    )
    entries_with_evaluable_pack = 0
    entries_without_slider_answers = 0

    # Metric 3: per-step and total completion step times.
    total_times: list[int] = []
    step_buckets: dict[int, list[int]] = {}

    for d in day_list:
        pack = editions_by_day.get(d)
        cards = pack.get("cards") if isinstance(pack, Mapping) else None
        pack_has_answers = isinstance(pack, Mapping) and _edition_carries_slider_answers(pack)
        for row in entries_by_day[d]:
            step_times = _row_field(row, "step_times", None)
            if isinstance(step_times, Sequence) and not isinstance(step_times, (str, bytes)):
                valid_steps = [int(t) for t in step_times if _is_int_value(t) and int(t) >= 0]
                if len(valid_steps) == len(step_times) and valid_steps:
                    total_times.append(sum(valid_steps))
                    for idx, val in enumerate(valid_steps):
                        step_buckets.setdefault(idx, []).append(val)

            answers = _row_field(row, "answers", None)
            if (
                not pack_has_answers
                or not isinstance(cards, Sequence)
                or isinstance(cards, (str, bytes))
            ):
                entries_without_slider_answers += 1
                continue
            if not isinstance(answers, Sequence) or isinstance(answers, (str, bytes)):
                continue

            entries_with_evaluable_pack += 1
            for idx, card in enumerate(cards):
                if idx >= len(answers) or not isinstance(card, Mapping):
                    continue
                guess_val = answers[idx]
                if not _is_int_value(guess_val) or int(guess_val) < 0:
                    continue
                kind = card.get("kind")
                if kind == "chance":
                    ans = card.get("answer")
                    if _is_int_value(ans) and 0 <= int(guess_val) <= 100:
                        evaluable_guesses += 1
                        if abs(int(guess_val) - int(ans)) <= 10:
                            within_10_count += 1
                elif kind == "duo":
                    parts = card.get("parts")
                    if (
                        isinstance(parts, Sequence)
                        and not isinstance(parts, (str, bytes))
                        and len(parts) >= 2
                        and isinstance(parts[0], Mapping)
                        and isinstance(parts[1], Mapping)
                        and _is_int_value(parts[0].get("answer"))
                        and _is_int_value(parts[1].get("answer"))
                    ):
                        a, b = divmod(int(guess_val), DUO_BASE)
                        if 0 <= a <= 100 and 0 <= b <= 100:
                            evaluable_guesses += 2
                            if abs(a - int(parts[0]["answer"])) <= 10:
                                within_10_count += 1
                            if abs(b - int(parts[1]["answer"])) <= 10:
                                within_10_count += 1

    share_within_10 = (
        round(within_10_count / evaluable_guesses, 4) if evaluable_guesses > 0 else None
    )
    if evaluable_guesses > 0:
        within_10_note = (
            f"{within_10_count} of {evaluable_guesses} guesses landed within 10 points."
        )
    elif not any_edition_has_answers:
        within_10_note = (
            "Frozen set does not carry answers for finished percentage-slider cards in this window."
        )
    else:
        within_10_note = "No finished percentage-slider guesses in this window yet."

    max_step_idx = max(step_buckets.keys(), default=-1)
    step_medians_seconds: list[Optional[float]] = [
        round(float(statistics.median(step_buckets[idx])), 1)
        if step_buckets.get(idx)
        else None
        for idx in range(max_step_idx + 1)
    ]
    median_total_seconds: Optional[float] = (
        round(float(statistics.median(total_times)), 1) if total_times else None
    )

    # Metric 4: same nickname on the same board on the next PT day (a floor, not unique people).
    repeat_count = 0
    prior_day_pairs = 0
    for idx in range(len(day_list) - 1):
        prev_pairs = day_pairs[day_list[idx]]
        next_pairs = day_pairs[day_list[idx + 1]]
        prior_day_pairs += len(prev_pairs)
        repeat_count += len(prev_pairs & next_pairs)

    repeat_share = (
        round(repeat_count / prior_day_pairs, 4) if prior_day_pairs > 0 else None
    )

    total_ratings_in_window = (
        total_card_up + total_card_down + total_roast_ratings
    )
    level_counts = signed_in_level_counts or {}
    owner_ratings = max(0, int(level_counts.get("owner", 0) or 0))
    helper_ratings = max(0, int(level_counts.get("helper", 0) or 0))
    other_signed_in_ratings = max(0, int(level_counts.get("other", 0) or 0))
    signed_out_ratings = max(
        0,
        total_ratings_in_window - (owner_ratings + helper_ratings + other_signed_in_ratings),
    )

    return {
        "window_days": safe_days,
        "start_day": start_day.isoformat(),
        "end_day": end_day.isoformat(),
        "per_day": per_day,
        "today": per_day[-1],
        "yesterday": per_day[-2] if len(per_day) >= 2 else None,
        "finished_games_in_window": finished_in_window,
        "boards_with_two_or_more_in_window": boards_2plus_in_window,
        "total_boards_in_window": total_boards_in_window,
        "within_10_points": {
            "label": "share of guesses within 10 points",
            "share": share_within_10,
            "within_10_count": within_10_count,
            "evaluable_guesses": evaluable_guesses,
            "frozen_set_carries_answers": any_edition_has_answers,
            "entries_without_slider_answers": entries_without_slider_answers,
            "covered_card_kinds": ["chance", "duo"],
            "note": within_10_note,
        },
        "step_times": {
            "sample_entries": len(total_times),
            "median_total_seconds": median_total_seconds,
            "step_medians_seconds": step_medians_seconds,
        },
        "same_nickname_next_day": {
            "label": "same nickname, next day",
            "count": repeat_count,
            "prior_day_pairs": prior_day_pairs,
            "share": repeat_share,
            "note": "A nickname is not a person, so this is a floor on returning to the same board the next day.",
        },
        "card_ratings": {
            "total_card_up": total_card_up,
            "total_card_down": total_card_down,
            "total_roast_by_face": total_roast_by_face,
            "total_roast_ratings": total_roast_ratings,
            "rated_cards": rated_cards_in_window,
            "by_account_level": {
                "owner": owner_ratings,
                "helper": helper_ratings,
                "other": other_signed_in_ratings,
                "signed_out": signed_out_ratings,
            },
        },
        "cannot_count_note": (
            "Server tables hold finished games that joined a board only; starts, "
            "solo finishes, share opens and post-result taps live in consent-gated analytics."
        ),
    }


def _get_entry_rename_secret() -> Optional[str]:
    """Return HMAC secret derived from an existing server secret, or None to fail closed."""
    for env_key in ("ADMIN_SECRET", "ADMIN_TOKEN", "EMAIL_HMAC_SECRET"):
        raw = (os.getenv(env_key) or "").strip()
        if raw:
            return hashlib.sha256(f"guess-entry-rename:{raw}".encode("utf-8")).hexdigest()
    return None


def make_entry_rename_key(entry_id: int) -> Optional[str]:
    """Derive a deterministic per-entry rename key, or None when unconfigured."""
    if int(entry_id) <= 0:
        return None
    secret = _get_entry_rename_secret()
    if not secret:
        return None
    payload = f"guess-entry-rename:v1:{int(entry_id)}".encode("utf-8")
    return hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_entry_rename_key(entry_id: int, key: Any) -> bool:
    """Constant-time check that `key` was issued by this server for `entry_id`."""
    if not isinstance(key, str) or int(entry_id) <= 0:
        return False
    candidate = key.strip()
    if not candidate:
        return False
    expected = make_entry_rename_key(int(entry_id))
    if not expected:
        return False
    return hmac.compare_digest(expected.encode("utf-8"), candidate.encode("utf-8"))
