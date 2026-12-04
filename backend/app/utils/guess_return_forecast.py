"""Nightly return-forecast model and morning grading for /guess (#14564, Rulings 606: A, 609: A).

Privacy & cost invariants:
- No LLM call is ever executed inside an HTTP request handler; live reads only
  read stored `GuessReturnModelRun` / `GuessReturnUserForecast` rows.
- Signed-out players never have personal identity or cross-day server tracking:
  their forecast rests strictly on this session's actions and stored daily
  aggregate rules, and next-day settlement stays in device storage (569: A).
- Signed-in players may also draw on their own stored games, ratings, pins, and
  follows.
- Every forecast carries a plain-English `basis` string (never `"cohort"`).
- Nightly model budget is hard-capped at `MAX_RETURN_FORECAST_COST_USD_PER_DAY` ($0.50).
"""

from __future__ import annotations

import copy
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import (
    GuessCardRating,
    GuessCardUserRating,
    GuessGroupEntry,
    GuessReturnDailyGrade,
    GuessReturnModelRun,
    GuessReturnUserForecast,
    UserFavorite,
    UserPin,
    UserPrediction,
)
from app.services.llm_models import estimate_cost_usd, resolve_model
from app.services.llm_request import JobBudget, LLMCallRefused, complete_chat_detailed
from app.utils.guess_daily import PT_TZ

logger = logging.getLogger(__name__)

RETURN_FORECAST_TASK_NAME = "guess_return_forecast"
MAX_RETURN_FORECAST_COST_USD_PER_DAY = 0.50
RETURN_FORECAST_MAX_OUTPUT_TOKENS = 400
RETURN_FORECAST_RETENTION_DAYS = 60
RETURN_FORECAST_SMALL_SAMPLE_THRESHOLD = 20
RETURN_FORECAST_MIN_SIGNAL_SIDE = 5
DEFAULT_PLAIN_RATE_PCT = 25

_FORBIDDEN_COHORT_RE = re.compile(r"\bcohorts?\b", re.IGNORECASE)

DEFAULT_SESSION_RULES: dict[str, Any] = {
    "base_pct": 24,
    "base_basis": "Based on what you played today.",
    "deltas": {
        "easy_finished": {"delta": 6, "reason": "Finished the Easy cards."},
        "medium_finished": {"delta": 8, "reason": "Finished Medium too."},
        "all_finished": {"delta": 12, "reason": "Finished all 15 cards."},
        "rated_card": {"delta": 5, "reason": "Shared your take on a card."},
        "shared_link": {"delta": 9, "reason": "Sent a link to friends."},
        "joined_group": {"delta": 7, "reason": "Played on a group board."},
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
    pct = clamp_pct(predicted_pct, low=1, high=99, default=DEFAULT_PLAIN_RATE_PCT)
    if returned:
        return f"We said {pct}%. You came back."
    return f"We said {pct}%. You sat that one out."


def normalize_rules(raw: Optional[Mapping[str, Any]]) -> dict[str, Any]:
    """Normalize numeric forecast weights; always use our owned fixed sentences."""
    rules = copy.deepcopy(DEFAULT_SESSION_RULES)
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
    return rules


def compute_session_return_forecast(
    rules: Optional[Mapping[str, Any]],
    signals: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """Compute a live session return forecast + plain basis from stored rules and session flags."""
    norm = normalize_rules(rules)
    sig = signals or {}
    pct = int(norm["base_pct"])
    reasons: list[str] = []
    for key in (
        "easy_finished",
        "medium_finished",
        "all_finished",
        "rated_card",
        "shared_link",
        "joined_group",
    ):
        if sig.get(key):
            spec = norm["deltas"][key]
            pct += int(spec["delta"])
            reasons.append(sanitize_basis_text(spec["reason"], norm["base_basis"]))
    pct = clamp_pct(pct, low=5, high=95, default=norm["base_pct"])
    basis = sanitize_basis_text(
        " ".join(reasons) if reasons else norm["base_basis"],
        norm["base_basis"],
    )
    return {"pct": pct, "basis": basis}


def compute_brier_scores(
    rows: Sequence[tuple[int, int, bool]],
) -> tuple[Optional[float], Optional[float], Optional[bool]]:
    """Return `(model_brier, plain_brier, model_beats_plain)` over settled `(pred_pct, plain_pct, returned)` tuples."""
    if not rows:
        return None, None, None
    n = len(rows)
    model_sq = 0.0
    plain_sq = 0.0
    for pred_pct, plain_pct, returned in rows:
        actual = 1.0 if returned else 0.0
        p_m = clamp_pct(pred_pct, low=1, high=99, default=DEFAULT_PLAIN_RATE_PCT) / 100.0
        p_b = clamp_pct(plain_pct, low=1, high=99, default=DEFAULT_PLAIN_RATE_PCT) / 100.0
        model_sq += (p_m - actual) ** 2
        plain_sq += (p_b - actual) ** 2
    model_brier = round(model_sq / n, 6)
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


def _extract_json_dict(raw: str) -> Optional[dict[str, Any]]:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    return dict(parsed) if isinstance(parsed, Mapping) else None


def _build_nightly_prompt(
    *,
    target_day: date,
    plain_rate_pct: int,
    daily_games_7d: int,
    daily_ratings_7d: int,
    signal_outcomes_14d: Mapping[str, Any],
    morning_grades_14d: Sequence[Mapping[str, Any]],
    funnel_step_totals_14d: Sequence[Mapping[str, Any]],
) -> list[dict[str, str]]:
    """Build aggregate-only prompt expecting JSON NUMBERS ONLY (all UI prose is ours)."""
    system_prompt = (
        "You calibrate next-day player return weights for Bain Luck's /guess game from aggregate outcomes.\n"
        'Return JSON NUMBERS ONLY (no prose strings): '
        '{"base_pct": int (5..85), '
        '"deltas": {"easy_finished": int (-20..25), "medium_finished": int (-20..25), "all_finished": int (-20..25), "rated_card": int (-20..25), "shared_link": int (-20..25), "joined_group": int (-20..25)}, '
        '"signed_in_bonus": {"has_game_history": int (-10..20), "has_rating_history": int (-10..20), "has_follows_or_pins": int (-10..20)}}.'
    )
    user_payload: dict[str, Any] = {
        "target_day": target_day.isoformat(),
        "plain_rate_pct": int(plain_rate_pct),
        "daily_games_7d": int(daily_games_7d),
        "daily_ratings_7d": int(daily_ratings_7d),
        "signal_outcomes_14d": signal_outcomes_14d,
        "morning_grades_14d": list(morning_grades_14d),
    }
    if funnel_step_totals_14d:
        user_payload["funnel_step_totals_14d"] = list(funnel_step_totals_14d)
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": json.dumps(user_payload, separators=(",", ":"))},
    ]


async def _gather_signed_in_signals(
    db: AsyncSession, *, window_start: date, target_day: date
) -> dict[int, dict[str, Any]]:
    """Read signed-in users' own recent plays, ratings, follows, pins, and predictions (609: A)."""
    per_user: dict[int, dict[str, Any]] = {}

    def _bucket(uid: int) -> dict[str, Any]:
        return per_user.setdefault(
            uid,
            {
                "play_days": set(),
                "rating_days": set(),
                "rating_count": 0,
                "follows": 0,
                "pins": 0,
                "predictions": 0,
            },
        )

    play_rows = (
        await db.execute(
            select(GuessReturnUserForecast.user_id, GuessReturnUserForecast.day_pt).where(
                GuessReturnUserForecast.day_pt >= window_start,
                GuessReturnUserForecast.day_pt < target_day,
                GuessReturnUserForecast.played_at.is_not(None),
            )
        )
    ).all()
    for uid, p_day in play_rows:
        _bucket(int(uid))["play_days"].add(p_day)

    try:
        async with db.begin_nested():
            piece4_rows = (
                await db.execute(
                    text(
                        "SELECT user_id, day_pt FROM guess_user_plays "
                        "WHERE day_pt >= :start_day AND day_pt < :end_day"
                    ),
                    {"start_day": window_start, "end_day": target_day},
                )
            ).all()
        for uid, p_day in piece4_rows:
            if uid is not None and p_day is not None:
                _bucket(int(uid))["play_days"].add(p_day)
    except (OperationalError, ProgrammingError):
        pass

    rating_rows = (
        await db.execute(
            select(GuessCardUserRating.user_id, GuessCardUserRating.day_pt).where(
                GuessCardUserRating.day_pt >= window_start,
                GuessCardUserRating.day_pt < target_day,
            )
        )
    ).all()
    for uid, r_day in rating_rows:
        b = _bucket(int(uid))
        b["rating_days"].add(r_day)
        b["rating_count"] += 1

    fav_rows = (
        await db.execute(
            select(UserFavorite.user_id, func.count(UserFavorite.id)).group_by(UserFavorite.user_id)
        )
    ).all()
    for uid, cnt in fav_rows:
        _bucket(int(uid))["follows"] = int(cnt or 0)

    pin_rows = (
        await db.execute(select(UserPin.user_id, func.count(UserPin.id)).group_by(UserPin.user_id))
    ).all()
    for uid, cnt in pin_rows:
        _bucket(int(uid))["pins"] = int(cnt or 0)

    pred_rows = (
        await db.execute(
            select(UserPrediction.user_id, func.count(UserPrediction.id))
            .where(UserPrediction.user_id.is_not(None))
            .group_by(UserPrediction.user_id)
        )
    ).all()
    for uid, cnt in pred_rows:
        if uid is not None:
            _bucket(int(uid))["predictions"] = int(cnt or 0)

    out: dict[int, dict[str, Any]] = {}
    for uid, data in per_user.items():
        if (
            data["play_days"]
            or data["rating_count"] > 0
            or data["follows"] > 0
            or data["pins"] > 0
            or data["predictions"] > 0
        ):
            out[uid] = {
                "play_days": len(data["play_days"]),
                "rating_days": len(data["rating_days"]),
                "rating_count": int(data["rating_count"]),
                "follows": int(data["follows"]),
                "pins": int(data["pins"]),
                "predictions": int(data["predictions"]),
            }
    return out


def _score_signed_in_user(
    rules: Mapping[str, Any],
    sig: Mapping[str, Any],
    *,
    signed_in_bonus: Mapping[str, Any],
) -> tuple[int, str]:
    base_pct = int(rules["base_pct"])

    def _bonus(key: str, default: int) -> int:
        try:
            return max(-10, min(20, int(signed_in_bonus.get(key, default))))
        except (TypeError, ValueError):
            return default

    game_bonus = _bonus("has_game_history", 10)
    hist_bonus = _bonus("has_rating_history", 6)
    follow_bonus = _bonus("has_follows_or_pins", 6)

    reasons: list[str] = []
    pct = base_pct
    play_days = int(sig.get("play_days") or 0)
    rating_days = int(sig.get("rating_days") or 0)
    if play_days > 0:
        pct += game_bonus + min(15, max(0, (play_days - 1) * 4))
        reasons.append(f"You played on {play_days} recent day{'s' if play_days != 1 else ''}.")
    if rating_days > 0:
        pct += hist_bonus + (0 if play_days > 0 else min(10, max(0, (rating_days - 1) * 3)))
        if play_days == 0:
            reasons.append(f"You rated cards on {rating_days} recent day{'s' if rating_days != 1 else ''}.")
    if int(sig.get("follows") or 0) > 0 or int(sig.get("pins") or 0) > 0:
        pct += follow_bonus
        reasons.append("You follow teams or pinned topics.")
    if int(sig.get("predictions") or 0) > 0:
        pct += 4
        reasons.append("You made predictions on Discover recently.")

    basis = sanitize_basis_text(
        " ".join(reasons) if reasons else rules["base_basis"],
        str(rules["base_basis"]),
    )
    return clamp_pct(pct, low=5, high=95, default=base_pct), basis


async def _upsert_model_run(
    db: AsyncSession,
    *,
    target_day: date,
    status: str,
    model_name: str,
    plain_rate_pct: int,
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


async def _upsert_user_forecast(
    db: AsyncSession,
    *,
    target_day: date,
    user_id: int,
    predicted_pct: int,
    basis_text: str,
    signals: dict[str, Any],
    created_at: datetime,
) -> None:
    existing = await db.scalar(
        select(GuessReturnUserForecast).where(
            GuessReturnUserForecast.day_pt == target_day,
            GuessReturnUserForecast.user_id == user_id,
        )
    )
    if existing is None:
        db.add(
            GuessReturnUserForecast(
                day_pt=target_day,
                user_id=user_id,
                predicted_pct=predicted_pct,
                basis_text=basis_text,
                signals_json=signals,
                created_at=created_at,
            )
        )
    else:
        existing.predicted_pct = predicted_pct
        existing.basis_text = basis_text
        existing.signals_json = signals
        existing.created_at = created_at


async def _gather_14d_training_aggregates(
    db: AsyncSession, *, target_day: date
) -> tuple[int, dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    """Aggregate 14-day settled outcome counts, morning grades, and funnel counts (totals only)."""
    outcomes_start = target_day - timedelta(days=14)
    settled_rows = (
        await db.scalars(
            select(GuessReturnUserForecast).where(
                GuessReturnUserForecast.day_pt >= outcomes_start,
                GuessReturnUserForecast.day_pt < target_day,
                GuessReturnUserForecast.returned_next_day.is_not(None),
            )
        )
    ).all()

    def _has_signal(sig: Mapping[str, Any], key: str) -> bool:
        if key == "has_game_history":
            return int(sig.get("play_days") or 0) > 0
        if key == "has_rating_history":
            return int(sig.get("rating_days") or 0) > 0
        if key == "has_follows_or_pins":
            return (int(sig.get("follows") or 0) + int(sig.get("pins") or 0)) > 0
        if key == "has_predictions":
            return int(sig.get("predictions") or 0) > 0
        return bool(sig.get(key))

    tracked_signals = (
        "has_game_history",
        "has_rating_history",
        "has_follows_or_pins",
        "has_predictions",
        "easy_finished",
        "medium_finished",
        "all_finished",
        "rated_card",
        "shared_link",
        "joined_group",
    )
    signal_stats: dict[str, dict[str, dict[str, int]]] = {
        k: {
            "with_signal": {"n": 0, "returned": 0},
            "without_signal": {"n": 0, "returned": 0},
        }
        for k in tracked_signals
    }
    total_settled = len(settled_rows)
    total_returned = 0
    for row in settled_rows:
        returned = bool(row.returned_next_day)
        if returned:
            total_returned += 1
        sig = row.signals_json if isinstance(row.signals_json, Mapping) else {}
        for key in tracked_signals:
            bucket = signal_stats[key]["with_signal" if _has_signal(sig, key) else "without_signal"]
            bucket["n"] += 1
            if returned:
                bucket["returned"] += 1

    signal_outcomes_14d: dict[str, Any] = {
        "total_settled": total_settled,
        "total_returned": total_returned,
        "signals": {
            k: v
            for k, v in signal_stats.items()
            if v["with_signal"]["n"] >= RETURN_FORECAST_MIN_SIGNAL_SIDE
            and v["without_signal"]["n"] >= RETURN_FORECAST_MIN_SIGNAL_SIDE
        },
    }

    grade_rows = (
        await db.scalars(
            select(GuessReturnDailyGrade)
            .where(
                GuessReturnDailyGrade.day_pt >= outcomes_start,
                GuessReturnDailyGrade.day_pt < target_day,
                GuessReturnDailyGrade.model_brier.is_not(None),
            )
            .order_by(GuessReturnDailyGrade.day_pt.desc())
            .limit(14)
        )
    ).all()
    morning_grades_14d = [
        {
            "day": g.day_pt.isoformat(),
            "n_graded": int(g.n_graded or 0),
            "plain_rate_pct": int(g.plain_rate_pct or DEFAULT_PLAIN_RATE_PCT),
            "model_brier": g.model_brier,
            "plain_brier": g.plain_brier,
        }
        for g in grade_rows
    ]

    funnel_step_totals_14d: list[dict[str, Any]] = []
    try:
        async with db.begin_nested():
            funnel_rows = (
                await db.execute(
                    text(
                        "SELECT door, step, SUM(count) AS total FROM funnel_step_counters "
                        "WHERE day_pt >= :start_day AND day_pt < :end_day GROUP BY door, step"
                    ),
                    {"start_day": outcomes_start, "end_day": target_day},
                )
            ).all()
        funnel_step_totals_14d = [
            {"door": str(door), "step": str(step), "total": int(total or 0)}
            for door, step, total in sorted(funnel_rows, key=lambda r: (str(r[0]), str(r[1])))
            if int(total or 0) > 0
        ]
    except (OperationalError, ProgrammingError):
        pass

    return total_settled, signal_outcomes_14d, morning_grades_14d, funnel_step_totals_14d


async def run_nightly_return_forecast(
    db: AsyncSession,
    *,
    target_day: date,
    reference_time: datetime,
    client: Any = None,
    max_cost_usd: float = MAX_RETURN_FORECAST_COST_USD_PER_DAY,
) -> dict[str, Any]:
    """Run at most 1 nightly model call under `max_cost_usd` ($0.50) and store day + signed-in forecasts."""
    now = reference_time if reference_time.tzinfo is not None else reference_time.replace(tzinfo=timezone.utc)
    cap_usd = min(float(max_cost_usd), MAX_RETURN_FORECAST_COST_USD_PER_DAY)
    window_start = target_day - timedelta(days=7)

    daily_games_7d = int(
        await db.scalar(
            select(func.count(GuessGroupEntry.id)).where(
                GuessGroupEntry.day_pt >= window_start,
                GuessGroupEntry.day_pt < target_day,
                GuessGroupEntry.hidden_at.is_(None),
            )
        )
        or 0
    )
    rating_rows = (
        await db.execute(
            select(GuessCardRating.card_up, GuessCardRating.card_down).where(
                GuessCardRating.day_pt >= window_start,
                GuessCardRating.day_pt < target_day,
            )
        )
    ).all()
    daily_ratings_7d = sum(int(u or 0) + int(d or 0) for u, d in rating_rows)

    latest_grade = await db.scalar(
        select(GuessReturnDailyGrade).order_by(GuessReturnDailyGrade.day_pt.desc()).limit(1)
    )
    plain_rate_pct = (
        clamp_pct(latest_grade.plain_rate_pct, low=1, high=99, default=DEFAULT_PLAIN_RATE_PCT)
        if latest_grade is not None
        else DEFAULT_PLAIN_RATE_PCT
    )

    total_settled_14d, signal_outcomes_14d, morning_grades_14d, funnel_step_totals_14d = (
        await _gather_14d_training_aggregates(db, target_day=target_day)
    )

    rules = normalize_rules(None)
    signed_in_bonus: dict[str, Any] = {
        "has_game_history": 10,
        "has_rating_history": 6,
        "has_follows_or_pins": 6,
    }
    model_name = resolve_model(RETURN_FORECAST_TASK_NAME, today=now.date())
    prompt_tokens = 0
    completion_tokens = 0
    cost_usd = 0.0
    if total_settled_14d == 0:
        status = "no_outcomes_yet"
    elif total_settled_14d < RETURN_FORECAST_SMALL_SAMPLE_THRESHOLD:
        status = "too_few_outcomes"
    else:
        status = "fallback_rules"

    if total_settled_14d >= RETURN_FORECAST_SMALL_SAMPLE_THRESHOLD and client is not None:
        budget = JobBudget(cap_usd)
        messages = _build_nightly_prompt(
            target_day=target_day,
            plain_rate_pct=plain_rate_pct,
            daily_games_7d=daily_games_7d,
            daily_ratings_7d=daily_ratings_7d,
            signal_outcomes_14d=signal_outcomes_14d,
            morning_grades_14d=morning_grades_14d,
            funnel_step_totals_14d=funnel_step_totals_14d,
        )
        try:
            chat_res = complete_chat_detailed(
                RETURN_FORECAST_TASK_NAME,
                client,
                messages=messages,
                max_output_tokens=RETURN_FORECAST_MAX_OUTPUT_TOKENS,
                temperature=0.2,
                max_retries=0,
                job_budget=budget,
                today=now.date(),
                response_format={"type": "json_object"},
            )
            model_name = str(chat_res.model or model_name)
            resp = chat_res.response
            usage = getattr(resp, "usage", None)
            prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or getattr(usage, "input_tokens", 0) or 0)
            completion_tokens = int(getattr(usage, "completion_tokens", 0) or getattr(usage, "output_tokens", 0) or 0)
            est = chat_res.cost_usd if chat_res.cost_usd is not None else (estimate_cost_usd(model_name, usage) or 0.0)
            cost_usd = round(float(est), 6)
            choices = getattr(resp, "choices", None) or []
            raw_content = getattr(getattr(choices[0], "message", None), "content", "") if choices else ""
            parsed = _extract_json_dict(raw_content)
            if parsed is not None:
                rules = normalize_rules(parsed)
                if isinstance(parsed.get("signed_in_bonus"), Mapping):
                    signed_in_bonus = dict(parsed["signed_in_bonus"])
                status = "model_ready"
            else:
                status = "fallback_parse_error"
        except LLMCallRefused:
            status = "budget_refused"
        except Exception as exc:
            logger.warning("nightly return forecast fallback for %s: %s", target_day.isoformat(), exc)
            status = "fallback_error"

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

    user_signals = await _gather_signed_in_signals(db, window_start=window_start, target_day=target_day)
    users_written = 0
    for uid, sig in sorted(user_signals.items()):
        pct, basis = _score_signed_in_user(rules, sig, signed_in_bonus=signed_in_bonus)
        await _upsert_user_forecast(
            db,
            target_day=target_day,
            user_id=uid,
            predicted_pct=pct,
            basis_text=basis,
            signals=sig,
            created_at=now,
        )
        users_written += 1

    await db.commit()
    return {
        "terminal": "complete",
        "reason": status,
        "target_day": target_day.isoformat(),
        "status": status,
        "settled_outcomes_14d": total_settled_14d,
        "users_written": users_written,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "estimated_cost_usd": cost_usd,
        "cap_usd": cap_usd,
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
    prior_plain_pct = (
        int(run_row.plain_rate_pct)
        if run_row is not None
        else DEFAULT_PLAIN_RATE_PCT
    )

    n_graded = len(forecasts)
    returned_count = 0
    for f_row in forecasts:
        returned = int(f_row.user_id) in returned_user_ids
        f_row.returned_next_day = returned
        f_row.settled_at = now
        if returned:
            returned_count += 1

    actual_rate = round(returned_count / n_graded, 6) if n_graded > 0 else None
    plain_rate_pct = clamp_pct(round(actual_rate * 100), low=1, high=99, default=prior_plain_pct) if actual_rate is not None else prior_plain_pct
    score_rows = [
        (int(f_row.predicted_pct), plain_rate_pct, bool(f_row.returned_next_day))
        for f_row in forecasts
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
            .where(GuessReturnDailyGrade.day_pt <= graded_day, GuessReturnDailyGrade.model_brier.is_not(None))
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
        "terminal": "complete",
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
