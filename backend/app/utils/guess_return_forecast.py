"""Nightly first-session return forecast and morning grading for /guess (#14564, Call 134).

Privacy & cost invariants:
- No LLM call is ever executed inside an HTTP request handler; live reads only
  read stored `GuessReturnModelRun` / first-session `GuessReturnUserForecast` rows.
- The forecast shows during a person's first session only, is graded once in one
  line on their first return, and never appears again after that.
- Signed-out players never have personal identity or cross-day server tracking:
  their first-session forecast and first-return settlement stay in device storage (569: A).
- Every forecast carries one of our owned plain-English sentences (never `"cohort"`).
- Nightly model budget is hard-capped at `MAX_RETURN_FORECAST_COST_USD_PER_DAY` ($0.50).
"""

from __future__ import annotations

import copy
import logging
import math
import re
from contextlib import nullcontext
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    FunnelStepCounter,
    GuessCardUserRating,
    GuessReturnDailyGrade,
    GuessReturnModelRun,
    GuessReturnUserForecast,
    UserPin,
    UserPrediction,
)
from app.utils.guess_daily import PT_TZ
from app.utils.log_safe import log_safe

logger = logging.getLogger(__name__)

# Counts-only nightly pass spends $0.00 (Call 146 LLM off); daily cap constant remains for eval summary compatibility.
MAX_RETURN_FORECAST_COST_USD_PER_DAY = 0.50
RETURN_FORECAST_RETENTION_DAYS = 60
RETURN_FORECAST_SMALL_SAMPLE_THRESHOLD = 20
RETURN_FORECAST_REAL_MIN_N = 100
RETURN_FORECAST_OBSERVED_WINDOW_DAYS = 28
TOO_FEW_PLAYERS_LINE = (
    "Too few players so far to say. Come back tomorrow and you are one of the first we count."
)

OBSERVED_BASIS_SPECS: tuple[tuple[str, str, str, str], ...] = (
    (
        "self_yes",
        "d1_back_yes",
        "back_after_back_yes",
        "who said yes to coming back on their first day",
    ),
    (
        "self_maybe",
        "d1_back_maybe",
        "back_after_back_maybe",
        "who said maybe to coming back on their first day",
    ),
    (
        "self_no",
        "d1_back_no",
        "back_after_back_no",
        "who said no to coming back on their first day",
    ),
    (
        "ask_reminder",
        "d1_reminder_yes",
        "back_after_reminder_yes",
        "who turned on a reminder on their first day",
    ),
    (
        "ask_challenge",
        "d1_invite_sent",
        "back_after_invite_sent",
        "who sent a challenge on their first day",
    ),
    (
        "ask_follow",
        "d1_first_follow",
        "back_after_first_follow",
        "who followed something on their first day",
    ),
    (
        "ask_account",
        "d1_account_yes",
        "back_after_account_yes",
        "who made an account on their first day",
    ),
    (
        "all_finished",
        "d1_all_fifteen_finished",
        "back_after_all_fifteen_finished",
        "who finished all fifteen on their first day",
    ),
    (
        "easy_finished",
        "d1_easy_finished",
        "back_after_easy_finished",
        "who finished Easy on their first day",
    ),
)

_ALL_OBSERVED_BASIS_SPECS: tuple[tuple[str, str, str, str], ...] = (
    ("plain", "arrived", "opened_next_day", "on their first day"),
    *OBSERVED_BASIS_SPECS,
)

#: How many first days each ``guess_return_day`` pass writes to the private server log.
RETURN_COUNTS_LOG_DAYS = 14
#: Log name -> stored step. First-day steps are stored on the day a browser first opened
#: the game; next-day steps on the day after it.
_FIRST_DAY_LOG_STEPS = {"arrived": "arrived", "easy_finished": "d1_easy_finished"}
_NEXT_DAY_LOG_STEPS = {
    "returned": "opened_next_day",
    "returned_after_easy": "back_after_easy_finished",
}

_FORBIDDEN_COHORT_RE = re.compile(r"\bcohorts?\b", re.IGNORECASE)

SELF_FORECAST_VALUES: tuple[str, ...] = ("yes", "maybe", "no")
ASK_ACCEPTED_VALUES: tuple[str, ...] = ("challenge", "follow", "reminder", "account")
TRACKED_FORECAST_SIGNALS: tuple[str, ...] = (
    "easy_finished",
    "all_finished",
    "self_yes",
    "self_maybe",
    "self_no",
    "ask_challenge",
    "ask_follow",
    "ask_reminder",
    "ask_account",
)

DEFAULT_SESSION_RULES: dict[str, Any] = {
    "base_pct": 24,
    "base_basis": "Based on what you played today.",
    "deltas": {
        "easy_finished": {"delta": 6, "reason": "Finished the Easy cards."},
        "all_finished": {"delta": 12, "reason": "Finished all 15 cards."},
        "self_yes": {"delta": 18, "reason": "You said yes to tomorrow."},
        "self_maybe": {"delta": 4, "reason": "You said maybe to tomorrow."},
        "self_no": {"delta": -10, "reason": "You said not tomorrow."},
        "ask_challenge": {"delta": 6, "reason": "Sent a challenge to a friend."},
        "ask_follow": {"delta": 6, "reason": "Followed a team or market."},
        "ask_reminder": {"delta": 8, "reason": "Turned on the daily reminder."},
        "ask_account": {"delta": 8, "reason": "Saved your game to an account."},
    },
}


def clamp_pct(value: Any, *, low: int = 5, high: int = 95, default: int = 24) -> int:
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, n))


def sanitize_basis_text(text: Any, fallback: str = "Based on what you played today.") -> str:
    """Guarantee a plain-English basis string that never contains the word 'cohort'."""
    fb = str(fallback or "Based on what you played today.").strip() or "Based on what you played today."
    fb = _FORBIDDEN_COHORT_RE.sub("group", fb)
    raw = str(text or "").strip()
    if not raw:
        return fb[:240]
    if _FORBIDDEN_COHORT_RE.search(raw):
        cleaned = _FORBIDDEN_COHORT_RE.sub("group", raw)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return (cleaned or fb)[:240]
    return re.sub(r"\s+", " ", raw)[:240]


def build_settlement_line(predicted_pct: int, returned: bool) -> str:
    pct = clamp_pct(predicted_pct, low=0, high=100, default=0)
    if returned:
        return f"We said {pct}%. You came back."
    return f"We said {pct}%. You sat that one out."


def _format_observed_basis_entry(
    *,
    key: str,
    phrase: str,
    n: int,
    returned: int,
) -> dict[str, Any]:
    safe_n = max(0, int(n))
    safe_ret = max(0, min(safe_n, int(returned))) if safe_n > 0 else 0
    if safe_n > 0:
        p = safe_ret / safe_n
        margin_pct = int(round(196.0 * math.sqrt(max(0.0, p * (1.0 - p)) / safe_n)))
    else:
        margin_pct = None
    if safe_n >= RETURN_FORECAST_REAL_MIN_N:
        pct: Optional[int] = max(0, min(100, int(round((100.0 * safe_ret) / safe_n))))
        sentence: Optional[str] = (
            f"Of {safe_n} players {phrase}, {safe_ret} came back the next day."
        )
    else:
        pct = None
        sentence = None
    return {
        "key": key,
        "n": safe_n,
        "returned": safe_ret,
        "pct": pct,
        "margin_pct": margin_pct,
        "sentence": sentence,
    }


def empty_observed_bases() -> dict[str, dict[str, Any]]:
    return {
        key: _format_observed_basis_entry(key=key, phrase=phrase, n=0, returned=0)
        for key, _, _, phrase in _ALL_OBSERVED_BASIS_SPECS
    }


def normalize_observed_bases(raw: Any) -> dict[str, dict[str, Any]]:
    bases = empty_observed_bases()
    if not isinstance(raw, Mapping):
        return bases
    for key, _, _, phrase in _ALL_OBSERVED_BASIS_SPECS:
        item = raw.get(key)
        if not isinstance(item, Mapping):
            continue
        try:
            n = int(item.get("n", 0) or 0)
            returned = int(item.get("returned", 0) or 0)
        except (TypeError, ValueError):
            continue
        bases[key] = _format_observed_basis_entry(
            key=key,
            phrase=phrase,
            n=n,
            returned=returned,
        )
    return bases


async def compute_observed_return_bases(
    db: AsyncSession,
    *,
    as_of_day: Optional[date] = None,
    target_day: Optional[date] = None,
    window_days: int = RETURN_FORECAST_OBSERVED_WINDOW_DAYS,
) -> dict[str, dict[str, Any]]:
    """Aggregate 28-day Door G first-day counts and completed next-day returns into basis entries.

    On `as_of_day` (the calendar day a route or nightly run executes), only first days whose
    next day has completely finished are counted:
    - First-day window: `as_of_day - 29` .. `as_of_day - 2`
    - Return window:    `as_of_day - 28` .. `as_of_day - 1`
    """
    ref_day = as_of_day or target_day
    if ref_day is None:
        raise ValueError("as_of_day is required")
    bases = empty_observed_bases()
    d1_end = ref_day - timedelta(days=2)
    d1_start = d1_end - timedelta(days=window_days - 1)
    if d1_end < d1_start:
        return bases
    ret_start = d1_start + timedelta(days=1)
    ret_end = d1_end + timedelta(days=1)

    execute_fn = getattr(db, "execute", None)
    if not callable(execute_fn):
        return bases
    begin_nested_fn = getattr(db, "begin_nested", None)

    d1_totals: dict[str, int] = {}
    ret_totals: dict[str, int] = {}
    try:
        ctx = begin_nested_fn() if callable(begin_nested_fn) else nullcontext()
        async with ctx:
            d1_rows = (
                await execute_fn(
                    text(
                        "SELECT step, SUM(count) AS total FROM funnel_step_counters "
                        "WHERE door = 'G' AND day_pt >= :d1_start AND day_pt <= :d1_end "
                        "GROUP BY step"
                    ),
                    {"d1_start": d1_start, "d1_end": d1_end},
                )
            ).all()
            ret_rows = (
                await execute_fn(
                    text(
                        "SELECT step, SUM(count) AS total FROM funnel_step_counters "
                        "WHERE door = 'G' AND day_pt >= :ret_start AND day_pt <= :ret_end "
                        "GROUP BY step"
                    ),
                    {"ret_start": ret_start, "ret_end": ret_end},
                )
            ).all()
        for step_name, total in d1_rows:
            d1_totals[str(step_name)] = int(total or 0)
        for step_name, total in ret_rows:
            ret_totals[str(step_name)] = int(total or 0)
    except (OperationalError, ProgrammingError):
        return bases

    for key, d1_step, back_step, phrase in _ALL_OBSERVED_BASIS_SPECS:
        bases[key] = _format_observed_basis_entry(
            key=key,
            phrase=phrase,
            n=d1_totals.get(d1_step, 0),
            returned=ret_totals.get(back_step, 0),
        )
    return bases


async def log_daily_return_counts(
    db: AsyncSession,
    *,
    as_of_day: date,
    days: int = RETURN_COUNTS_LOG_DAYS,
) -> int:
    """Log each first day's website arrivals and next-day returns; return the lines written.

    Reads only the stored Door G totals (#14566, 608: A), so nothing new is recorded
    about anyone. The lines go to the private server log, like ``daily_funnel_count``,
    so a scheduled report can read them without an admin sign-in. ``return_day_over=0``
    means the next Pacific day has not finished and its return counts can still rise.
    """
    first_day = as_of_day - timedelta(days=days - 1)
    rows = (
        await db.execute(
            select(
                FunnelStepCounter.day_pt,
                FunnelStepCounter.campaign,
                FunnelStepCounter.step,
                func.sum(FunnelStepCounter.count),
            )
            .where(
                FunnelStepCounter.door == "G",
                FunnelStepCounter.day_pt >= first_day,
                FunnelStepCounter.day_pt <= as_of_day,
                FunnelStepCounter.step.in_(
                    (*_FIRST_DAY_LOG_STEPS.values(), *_NEXT_DAY_LOG_STEPS.values())
                ),
            )
            .group_by(
                FunnelStepCounter.day_pt, FunnelStepCounter.campaign, FunnelStepCounter.step
            )
        )
    ).all()
    counts = {(day, campaign, step): int(total or 0) for day, campaign, step, total in rows}
    first_days = sorted(
        {(day, campaign) for day, campaign, step in counts if step in _FIRST_DAY_LOG_STEPS.values()}
    )
    for day, campaign in first_days:
        next_day = day + timedelta(days=1)
        totals = {
            **{
                name: counts.get((day, campaign, step), 0)
                for name, step in _FIRST_DAY_LOG_STEPS.items()
            },
            **{
                name: counts.get((next_day, campaign, step), 0)
                for name, step in _NEXT_DAY_LOG_STEPS.items()
            },
        }
        logger.info(
            "guess_return_day first_day=%s campaign=%s return_day_over=%d %s",
            day.isoformat(),
            log_safe(campaign),
            next_day < as_of_day,
            " ".join(f"{name}={total}" for name, total in totals.items()),
        )
    return len(first_days)


def normalize_rules(raw: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """Normalize numeric forecast weights + observed bases; always use our owned fixed sentences."""
    rules = copy.deepcopy(DEFAULT_SESSION_RULES)
    rules["observed_bases"] = empty_observed_bases()
    if not isinstance(raw, Mapping):
        return rules
    rules["base_pct"] = clamp_pct(raw.get("base_pct"), low=5, high=85, default=DEFAULT_SESSION_RULES["base_pct"])
    raw_deltas = raw.get("deltas")
    if isinstance(raw_deltas, Mapping):
        for key, spec in rules["deltas"].items():
            cand = raw_deltas.get(key)
            raw_delta: Any = cand.get("delta", spec["delta"]) if isinstance(cand, Mapping) else cand
            if raw_delta is None:
                continue
            try:
                d_val = int(round(float(raw_delta)))
            except (TypeError, ValueError):
                d_val = spec["delta"]
            spec["delta"] = max(-20, min(25, d_val))
    if "observed_bases" in raw:
        rules["observed_bases"] = normalize_observed_bases(raw.get("observed_bases"))
    return rules


def compute_session_return_forecast(
    rules: Optional[Mapping[str, Any]],
    signals: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Compute a first-session return forecast from observed 28d bases (>=100 threshold)."""
    norm = normalize_rules(rules)
    sig = signals or {}
    active_flags: dict[str, bool] = {key: bool(sig.get(key)) for key in TRACKED_FORECAST_SIGNALS}
    raw_self = sig.get("self_forecast")
    if isinstance(raw_self, str) and raw_self in SELF_FORECAST_VALUES:
        for val in SELF_FORECAST_VALUES:
            active_flags[f"self_{val}"] = val == raw_self
    raw_asks = sig.get("asks_accepted")
    if isinstance(raw_asks, (list, tuple, set)):
        for ask in raw_asks:
            if isinstance(ask, str) and ask in ASK_ACCEPTED_VALUES:
                active_flags[f"ask_{ask}"] = True

    observed_bases = normalize_observed_bases(norm.get("observed_bases"))
    for key, _, _, _ in OBSERVED_BASIS_SPECS:
        if not active_flags.get(key):
            continue
        entry = observed_bases.get(key)
        if entry and entry.get("n", 0) >= RETURN_FORECAST_REAL_MIN_N and entry.get("pct") is not None:
            return {
                "pct": int(entry["pct"]),
                "basis": str(entry["sentence"]),
                "basis_key": key,
                "observed_n": int(entry["n"]),
                "observed_returned": int(entry["returned"]),
            }

    plain = observed_bases["plain"]
    if plain.get("n", 0) >= RETURN_FORECAST_REAL_MIN_N and plain.get("pct") is not None:
        return {
            "pct": int(plain["pct"]),
            "basis": str(plain["sentence"]),
            "basis_key": "plain",
            "observed_n": int(plain["n"]),
            "observed_returned": int(plain["returned"]),
        }

    return {
        "pct": None,
        "basis": TOO_FEW_PLAYERS_LINE,
        "basis_key": None,
        "observed_n": int(plain.get("n", 0)),
        "observed_returned": int(plain.get("returned", 0)),
    }


def compute_brier_scores(
    rows: Sequence[tuple[int, Optional[int], bool]],
) -> tuple[Optional[float], Optional[float], Optional[bool]]:
    """Return `(model_brier, plain_brier, model_beats_plain)` over settled `(pred_pct, plain_pct, returned)` tuples."""
    if not rows:
        return None, None, None
    n = len(rows)
    model_sq = 0.0
    plain_sq = 0.0
    has_all_plain = all(plain_pct is not None for _, plain_pct, _ in rows)
    for pred_pct, plain_pct, returned in rows:
        actual = 1.0 if returned else 0.0
        p_m = clamp_pct(pred_pct, low=0, high=100, default=0) / 100.0
        model_sq += (p_m - actual) ** 2
        if has_all_plain and plain_pct is not None:
            p_b = clamp_pct(plain_pct, low=0, high=100, default=0) / 100.0
            plain_sq += (p_b - actual) ** 2
    model_brier = round(model_sq / n, 6)
    if not has_all_plain:
        return model_brier, None, None
    plain_brier = round(plain_sq / n, 6)
    return model_brier, plain_brier, model_brier < plain_brier


def _pt_day_utc_bounds(day_pt: date) -> tuple[datetime, datetime]:
    start = datetime(day_pt.year, day_pt.month, day_pt.day, 0, 0, 0, tzinfo=PT_TZ).astimezone(
        timezone.utc
    )
    next_day = day_pt + timedelta(days=1)
    end = datetime(next_day.year, next_day.month, next_day.day, 0, 0, 0, tzinfo=PT_TZ).astimezone(
        timezone.utc
    )
    return start, end


async def _upsert_model_run(
    db: AsyncSession,
    *,
    target_day: date,
    status: str,
    model_name: str,
    plain_rate_pct: Optional[int],
    rules: dict[str, Any],
    prompt_tokens: int,
    completion_tokens: int,
    estimated_cost_usd: float,
    cap_usd: float,
    created_at: datetime,
) -> None:
    existing = await db.get(GuessReturnModelRun, target_day)
    if existing is None:
        db.add(
            GuessReturnModelRun(
                day_pt=target_day,
                status=status,
                model_name=model_name,
                plain_rate_pct=plain_rate_pct,
                rules_json=rules,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                estimated_cost_usd=estimated_cost_usd,
                cap_usd=cap_usd,
                created_at=created_at,
            )
        )
    else:
        existing.status = status
        existing.model_name = model_name
        existing.plain_rate_pct = plain_rate_pct
        existing.rules_json = rules
        existing.prompt_tokens = prompt_tokens
        existing.completion_tokens = completion_tokens
        existing.estimated_cost_usd = estimated_cost_usd
        existing.cap_usd = cap_usd
        existing.created_at = created_at


async def run_nightly_return_forecast(
    db: AsyncSession,
    *,
    target_day: date,
    reference_time: datetime,
    client: Any = None,
    max_cost_usd: float = MAX_RETURN_FORECAST_COST_USD_PER_DAY,
) -> dict[str, Any]:
    """Record 28-day observed Door G return counts for `target_day` with zero model calls (Call 146)."""
    del client, max_cost_usd  # Call 146: nightly model call stays off until a reader uses model output.
    now = reference_time if reference_time.tzinfo is not None else reference_time.replace(tzinfo=timezone.utc)
    cutoff_as_of_day = target_day - timedelta(days=1)

    outcomes_start = target_day - timedelta(days=14)
    total_settled_14d = int(
        await db.scalar(
            select(func.count(GuessReturnUserForecast.id)).where(
                GuessReturnUserForecast.day_pt >= outcomes_start,
                GuessReturnUserForecast.day_pt < target_day,
                GuessReturnUserForecast.returned_next_day.is_not(None),
            )
        )
        or 0
    )

    observed_bases_28d = await compute_observed_return_bases(db, as_of_day=cutoff_as_of_day)
    rules = normalize_rules({"observed_bases": observed_bases_28d})
    plain_entry = observed_bases_28d.get("plain") or {}
    plain_rate_pct: Optional[int] = (
        int(plain_entry["pct"])
        if int(plain_entry.get("n", 0) or 0) >= RETURN_FORECAST_REAL_MIN_N
        and plain_entry.get("pct") is not None
        else None
    )

    model_name = "counts_only"
    prompt_tokens = 0
    completion_tokens = 0
    cost_usd = 0.0
    cap_usd = 0.0
    has_observed_100 = any(
        int(entry.get("n", 0) or 0) >= RETURN_FORECAST_REAL_MIN_N
        for entry in observed_bases_28d.values()
    )
    status = "counts_ready" if has_observed_100 else "counts_only_under_100"

    await _upsert_model_run(
        db,
        target_day=target_day,
        status=status,
        model_name=model_name,
        plain_rate_pct=plain_rate_pct,
        rules=rules,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        estimated_cost_usd=cost_usd,
        cap_usd=cap_usd,
        created_at=now,
    )

    await db.commit()
    return {
        "terminal": "complete",
        "reason": status,
        "target_day": target_day.isoformat(),
        "status": status,
        "settled_outcomes_14d": total_settled_14d,
        "users_written": 0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "estimated_cost_usd": 0.0,
        "cap_usd": 0.0,
    }


async def run_morning_return_forecast_grade(
    db: AsyncSession,
    *,
    graded_day: date,
    reference_time: datetime,
) -> dict[str, Any]:
    """Settle `graded_day` forecasts against day+1 play/activity and prune rows > 60 days old."""
    now = reference_time if reference_time.tzinfo is not None else reference_time.replace(tzinfo=timezone.utc)
    next_day = graded_day + timedelta(days=1)
    next_start_utc, next_end_utc = _pt_day_utc_bounds(next_day)

    forecasts = (
        await db.scalars(
            select(GuessReturnUserForecast).where(GuessReturnUserForecast.day_pt == graded_day)
        )
    ).all()

    returned_user_ids: set[int] = set()
    if forecasts:
        played_uids = (
            await db.scalars(
                select(GuessReturnUserForecast.user_id).where(
                    GuessReturnUserForecast.day_pt == next_day,
                    GuessReturnUserForecast.played_at.is_not(None),
                )
            )
        ).all()
        returned_user_ids.update(int(u) for u in played_uids)

        try:
            async with db.begin_nested():
                piece4_uids = (
                    await db.execute(
                        text("SELECT user_id FROM guess_user_plays WHERE day_pt = :next_day"),
                        {"next_day": next_day},
                    )
                ).all()
            returned_user_ids.update(int(row[0]) for row in piece4_uids if row[0] is not None)
        except (OperationalError, ProgrammingError):
            # guess_user_plays may not exist in older or partial schemas.
            pass

        r_uids = (
            await db.scalars(
                select(GuessCardUserRating.user_id).where(GuessCardUserRating.day_pt == next_day)
            )
        ).all()
        returned_user_ids.update(int(u) for u in r_uids)
        p_uids = (
            await db.scalars(
                select(UserPin.user_id).where(
                    UserPin.created_at >= next_start_utc,
                    UserPin.created_at < next_end_utc,
                )
            )
        ).all()
        returned_user_ids.update(int(u) for u in p_uids)
        pr_uids = (
            await db.scalars(
                select(UserPrediction.user_id).where(
                    UserPrediction.user_id.is_not(None),
                    UserPrediction.created_at >= next_start_utc,
                    UserPrediction.created_at < next_end_utc,
                )
            )
        ).all()
        returned_user_ids.update(int(u) for u in pr_uids if u is not None)

    run_row = await db.get(GuessReturnModelRun, graded_day)
    plain_rate_pct: Optional[int] = None
    has_observed_plain = False
    if run_row is not None and isinstance(run_row.rules_json, Mapping):
        observed = run_row.rules_json.get("observed_bases")
        if isinstance(observed, Mapping):
            plain_entry = observed.get("plain")
            if isinstance(plain_entry, Mapping):
                has_observed_plain = True
                if (
                    int(plain_entry.get("n", 0) or 0) >= RETURN_FORECAST_REAL_MIN_N
                    and plain_entry.get("pct") is not None
                ):
                    plain_rate_pct = max(0, min(100, int(plain_entry["pct"])))
    if not has_observed_plain and run_row is not None and run_row.plain_rate_pct is not None:
        plain_rate_pct = max(0, min(100, int(run_row.plain_rate_pct)))

    n_graded = len(forecasts)
    returned_count = 0
    for f_row in forecasts:
        returned = int(f_row.user_id) in returned_user_ids
        f_row.returned_next_day = returned
        f_row.settled_at = now
        if returned:
            returned_count += 1

    actual_rate = round(returned_count / n_graded, 6) if n_graded > 0 else None
    score_rows = [
        (int(f_row.predicted_pct), plain_rate_pct, bool(f_row.returned_next_day))
        for f_row in forecasts
        if f_row.predicted_pct is not None
    ]
    model_brier, plain_brier, model_beats = compute_brier_scores(score_rows)

    existing_grade = await db.get(GuessReturnDailyGrade, graded_day)
    if existing_grade is None:
        existing_grade = GuessReturnDailyGrade(
            day_pt=graded_day,
            n_graded=n_graded,
            actual_return_rate=actual_rate,
            plain_rate_pct=plain_rate_pct,
            model_brier=model_brier,
            plain_brier=plain_brier,
            model_beats_plain=model_beats,
            trailing_14d_days=0,
            model_behind_plain_14d=False,
            graded_at=now,
        )
        db.add(existing_grade)
    else:
        existing_grade.n_graded = n_graded
        existing_grade.actual_return_rate = actual_rate
        existing_grade.plain_rate_pct = plain_rate_pct
        existing_grade.model_brier = model_brier
        existing_grade.plain_brier = plain_brier
        existing_grade.model_beats_plain = model_beats
        existing_grade.graded_at = now

    await db.flush()
    recent_grades = (
        await db.scalars(
            select(GuessReturnDailyGrade)
            .where(
                GuessReturnDailyGrade.day_pt <= graded_day,
                GuessReturnDailyGrade.model_brier.is_not(None),
                GuessReturnDailyGrade.plain_brier.is_not(None),
            )
            .order_by(GuessReturnDailyGrade.day_pt.desc())
            .limit(14)
        )
    ).all()
    trailing_days = len(recent_grades)
    trailing_model = (
        round(sum(float(g.model_brier) for g in recent_grades if g.model_brier is not None) / trailing_days, 6)
        if trailing_days > 0
        else None
    )
    trailing_plain = (
        round(sum(float(g.plain_brier) for g in recent_grades if g.plain_brier is not None) / trailing_days, 6)
        if trailing_days > 0
        else None
    )
    behind_14d = bool(
        trailing_days >= 14
        and trailing_model is not None
        and trailing_plain is not None
        and trailing_model > trailing_plain
    )
    existing_grade.trailing_14d_days = trailing_days
    existing_grade.trailing_14d_model_brier = trailing_model
    existing_grade.trailing_14d_plain_brier = trailing_plain
    existing_grade.model_behind_plain_14d = behind_14d

    retention_cutoff = graded_day - timedelta(days=RETURN_FORECAST_RETENTION_DAYS)
    prune_res = await db.execute(
        delete(GuessReturnUserForecast).where(GuessReturnUserForecast.day_pt < retention_cutoff)
    )
    pruned_rows = int(getattr(prune_res, "rowcount", 0) or 0)

    await db.commit()
    return {
        "terminal": "complete" if n_graded > 0 else "no_work",
        "reason": "graded" if n_graded > 0 else "no_forecasts",
        "graded_day": graded_day.isoformat(),
        "n_graded": n_graded,
        "actual_return_rate": actual_rate,
        "plain_rate_pct": plain_rate_pct,
        "model_brier": model_brier,
        "plain_brier": plain_brier,
        "model_beats_plain": model_beats,
        "trailing_14d_days": trailing_days,
        "model_behind_plain_14d": behind_14d,
        "pruned_old_forecasts": pruned_rows,
    }
