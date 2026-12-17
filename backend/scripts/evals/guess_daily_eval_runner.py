"""Off-production public-pool builder & Call 187 stage-smoke runner (Decision 690: A, lesson 524).

Reads ONLY public unauthenticated market endpoints (never production DB, never
admin routes, never production secrets) at <= 1 request per 9 seconds, saves the
pool as JSON (for Actions artifact upload), and runs ``--mode smoke`` using the
nightly writer's own ``_build_choose_messages`` / ``_build_writer_messages`` and
``complete_chat_detailed`` pipeline:
- Stage 1 (``choose``): full saved pool, ``CHOOSE_MAX_OUTPUT_TOKENS``, ``high``
  effort with at most 1 retry at ``medium`` on empty cutoff (Call 205).
- Stage 2 (``write``): ONE step only on its planned markets, step room from
  ``WRITER_STEP_MAX_OUTPUT_TOKENS``, ``high`` effort with at most 1 retry at ``medium`` on empty cutoff (Call 205).

Prints one ``guess_daily_writer_call`` line per call (never any cost or secret).
"""

from __future__ import annotations

import argparse
import asyncio
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import urlparse

import httpx

REPO_ROOT = Path(__file__).resolve().parents[3]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services import llm_request  # noqa: E402
from app.services.llm_models import (  # noqa: E402
    CLAUDE_OPUS_MODEL,
    CLAUDE_SONNET_MODEL,
    MODELS,
    STRONGEST_MODEL,
    _UNSET,
    extract_advisor_iteration_tokens,
    prompt_tokens_upper_bound,
    resolve_model,
)
from app.services.llm_request import (  # noqa: E402
    JobBudget,
    LLMCallRefused,
    MemoryBudgetLedger,
    complete_chat_detailed,
    set_ledger,
)
from app.utils import guess_daily_writer as gw  # noqa: E402
from app.utils.guess_card_quality import (  # noqa: E402
    CARD_FIELDS,
    load_judge_rubric,
    parse_fan_count_answer,
    score_day,
    uses_fan_count,
)
from app.utils.guess_daily import PT_TZ  # noqa: E402
from scripts.evals.guess_card_quality import load_gold, load_hand_written_days  # noqa: E402
from scripts.evals.owner_card_ratings import TASTE_REASONS  # noqa: E402

logger = logging.getLogger(__name__)

DEFAULT_PUBLIC_API_BASE = "https://api.bainluck.com"
DEFAULT_PUBLIC_POLL_INTERVAL_SECONDS = 9.0
DEFAULT_PUBLIC_CATEGORIES: tuple[Optional[str], ...] = (
    None,
    "entertainment",
    "politics",
    "economics",
    "weather",
    "tech",
)
EVALS_ANTHROPIC_API_KEY_ENV = "EVALS_ANTHROPIC_API_KEY"
_MISSING_SMOKE_KEY_MSG = "EVALS_ANTHROPIC_API_KEY is not set; failing smoke run instead of skipping live eval calls."
_MISSING_EVAL_KEY_MSG = "EVALS_ANTHROPIC_API_KEY is not set; failing eval run instead of skipping calls."
_FORBIDDEN_PATH_TOKENS = ("/admin", "/api/admin", "/internal", "/debug")
SMOKE_RUN_STOP = 8.0
AGREEMENT_RUN_STOP = 30.0
LEVELS_RUN_STOP = 50.0
_SMOKE_INPUT_TOKEN_ALLOWANCE = 120_000
_PINNED_RODEO_ARCHIVE_COMMIT = "39812bdd185540c20a73d3e09feeac8eb719638c"
_PINNED_JUDGE_EFFORT = "high"
_DEFAULT_LEVELS_MAX_CALLS_PER_LEVEL = 12
_DEFAULT_LEVELS_MAX_TOKENS_PER_LEVEL = 450_000
_DEFAULT_JUDGE_MAX_CALLS = 120
_DEFAULT_JUDGE_MAX_TOKENS = 300_000
_JUDGED_RATE_THRESHOLD = 0.80
_AGREEMENT_OWNER_GOLD_QUESTIONS: tuple[str, ...] = (
    "familiar_subject",
    "can_be_reasoned",
    "worth_guessing",
    "clear_on_one_read",
)
_OWNER_DIAGNOSTIC_REASONS = {
    "subject_has_a_cue": "subject",
    "number_has_a_stake": "boring",
}
_OWNER_REASON_BY_QUESTION = {
    **TASTE_REASONS,
    **_OWNER_DIAGNOSTIC_REASONS,
    "keeps_the_guess": "obvious",
}
JudgeValue = bool | int | None
_STARS_HINTS = (
    "entertainment",
    "oscar",
    "grammy",
    "emmy",
    "movie",
    "film",
    "box_office",
    "music",
    "celebrity",
    "culture",
    "tv",
)
_SPORTS_HINTS = (
    "sport",
    "football",
    "basketball",
    "baseball",
    "hockey",
    "soccer",
    "tennis",
    "golf",
    "mma",
    "ufc",
    "boxing",
    "nfl",
    "nba",
    "mlb",
    "nhl",
)


def validate_public_api_url(url: str) -> str:
    """Reject non-HTTP(S) URLs and any admin/internal path."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid public API URL: {url!r}")
    lowered = parsed.path.lower()
    for token in _FORBIDDEN_PATH_TOKENS:
        if token in lowered:
            raise ValueError(f"Refusing non-public API path in evals runner: {url!r}")
    return url.rstrip("/")


def classify_public_topic(name: str, category: str) -> str:
    """Map public market metadata into the Daily trio (`Sports`, `Stars`, `Odd stuff`)."""
    text = f"{name} {category}".lower()
    if any(tok in text for tok in _SPORTS_HINTS):
        return "Sports"
    if any(tok in text for tok in _STARS_HINTS):
        return "Stars"
    return "Odd stuff"


def normalize_public_browse_item(item: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    """Convert one public `/api/futures/browse` item into a candidate stub."""
    raw_id = item.get("id")
    if not isinstance(raw_id, int):
        return None
    name = " ".join(str(item.get("name") or "").split())
    if not name:
        return None
    category = str(item.get("llm_sport_category") or "other").strip() or "other"
    res_raw = str(item.get("resolution_date") or "").strip()
    end_day = res_raw[:10] if len(res_raw) >= 10 else None
    outcomes_raw = item.get("top_outcomes") or []
    outcomes: list[list[Any]] = []
    for o in outcomes_raw:
        if not isinstance(o, Mapping):
            continue
        oname = " ".join(str(o.get("name") or "").split())
        prob = o.get("probability")
        if not oname or not isinstance(prob, (int, float)):
            continue
        pct = int(round(float(prob) * 100))
        if 1 <= pct <= 99:
            outcomes.append([oname, pct])
    if len(outcomes) == 1 and outcomes[0][0].lower() in ("yes", "no"):
        first_name, first_pct = outcomes[0]
        other_name = "No" if first_name.lower() == "yes" else "Yes"
        outcomes.append([other_name, max(1, min(99, 100 - first_pct))])
    if not outcomes:
        return None
    return {
        "id": raw_id,
        "t": classify_public_topic(name, category),
        "cat": category,
        "q": name,
        "end": end_day,
        "o": outcomes,
    }


def build_public_pool(
    *,
    base_url: str = DEFAULT_PUBLIC_API_BASE,
    categories: Sequence[Optional[str]] = DEFAULT_PUBLIC_CATEGORIES,
    limit_per_category: int = 25,
    min_interval_seconds: float = DEFAULT_PUBLIC_POLL_INTERVAL_SECONDS,
    target_day: Optional[date] = None,
    http_get: Optional[Callable[..., Any]] = None,
    sleep_fn: Optional[Callable[[float], None]] = None,
) -> dict[str, Any]:
    """Build a saved market-facts pool exclusively from public API routes at <= 1 req / 9s."""
    clean_base = validate_public_api_url(base_url)
    interval = max(float(min_interval_seconds), DEFAULT_PUBLIC_POLL_INTERVAL_SECONDS)
    getter = http_get or httpx.get
    sleeper = sleep_fn or time.sleep

    seen_ids: set[int] = set()
    candidates: list[dict[str, Any]] = []
    routes_queried: list[str] = []
    day_value = (target_day or (datetime.now(timezone.utc).date() + timedelta(days=1))).isoformat()

    for idx, cat in enumerate(categories):
        if idx > 0:
            sleeper(interval)
        endpoint = f"{clean_base}/api/futures/browse"
        validate_public_api_url(endpoint)
        params: dict[str, Any] = {"limit": int(limit_per_category)}
        if cat:
            params["category"] = cat
        resp = getter(endpoint, params=params, timeout=20.0)
        resp.raise_for_status()
        payload = resp.json()
        routes_queried.append(f"/api/futures/browse?category={cat or 'all'}&limit={limit_per_category}")
        for raw in payload.get("items") or []:
            if not isinstance(raw, Mapping):
                continue
            cand = normalize_public_browse_item(raw)
            if cand is None or cand["id"] in seen_ids:
                continue
            seen_ids.add(cand["id"])
            candidates.append(cand)

    return {
        "schema_version": 1,
        "source": "public_api_only",
        "api_base": clean_base,
        "target_day": day_value,
        "routes_queried": routes_queried,
        "candidate_count": len(candidates),
        "candidates": candidates,
    }


def _build_anthropic_client() -> Any:
    """Build an Anthropic client with production timeouts from ``EVALS_ANTHROPIC_API_KEY``."""
    import anthropic

    secret_val = (os.getenv(EVALS_ANTHROPIC_API_KEY_ENV) or "").strip()
    if not secret_val:
        return None
    http_lib = gw._anthropic_http_lib()
    return anthropic.Anthropic(
        api_key=secret_val,
        timeout=http_lib.Timeout(
            timeout=gw.WRITER_ANTHROPIC_TOTAL_TIMEOUT_SECONDS,
            connect=30.0,
            read=gw.WRITER_ANTHROPIC_READ_TIMEOUT_SECONDS,
            write=60.0,
            pool=60.0,
        ),
        max_retries=0,
    )


def _format_writer_call_line(
    target_day: date,
    *,
    stage: str,
    step: str,
    model: str,
    effort: Optional[str],
    pool_candidates: int,
    input_tokens: int,
    output_tokens: int,
    thinking_chars: int,
    answer_chars: int,
    elapsed_seconds: float,
    stop_reason: Optional[str],
) -> str:
    """Emit via the writer's own ``_log_writer_call`` and return the matching stdout line (no cost)."""
    gw._log_writer_call(
        target_day,
        stage=stage,
        step=step,
        model=model,
        effort=effort,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        thinking_chars=thinking_chars,
        answer_chars=answer_chars,
        elapsed_seconds=elapsed_seconds,
        stop_reason=stop_reason,
    )
    return (
        f"guess_daily_writer_call day={target_day.isoformat()} stage={stage} step={step} "
        f"model={model} effort={effort or 'none'} pool_candidates={pool_candidates} "
        f"input_tokens={input_tokens} output_tokens={output_tokens} "
        f"thinking_chars={thinking_chars} answer_chars={answer_chars} "
        f"seconds={round(max(0.0, elapsed_seconds), 3):.3f} stop_reason={stop_reason or 'unknown'}"
    )


def _enter_eval_run_ledger(run_stop_usd: float) -> tuple[Any, Optional[str], Optional[str]]:
    """Install an in-memory budget ledger and force BOTH env caps to ``run_stop_usd`` for this run."""
    prior_ledger = llm_request._ledger
    prior_daily_env = os.environ.get(llm_request.DAILY_BUDGET_ENV)
    prior_writer_env = os.environ.get(llm_request.CARD_WRITER_BUDGET_ENV)
    set_ledger(MemoryBudgetLedger())
    os.environ[llm_request.DAILY_BUDGET_ENV] = str(run_stop_usd)
    os.environ[llm_request.CARD_WRITER_BUDGET_ENV] = str(run_stop_usd)
    return prior_ledger, prior_daily_env, prior_writer_env


def _exit_eval_run_ledger(state: tuple[Any, Optional[str], Optional[str]]) -> None:
    prior_ledger, prior_daily_env, prior_writer_env = state
    if prior_daily_env is None:
        os.environ.pop(llm_request.DAILY_BUDGET_ENV, None)
    else:
        os.environ[llm_request.DAILY_BUDGET_ENV] = prior_daily_env
    if prior_writer_env is None:
        os.environ.pop(llm_request.CARD_WRITER_BUDGET_ENV, None)
    else:
        os.environ[llm_request.CARD_WRITER_BUDGET_ENV] = prior_writer_env
    set_ledger(prior_ledger)


def _smoke_token_ceiling(target_step: str) -> int:
    """Bound smoke tokens to 2x choose + 2x single-step write rooms plus advisor/prompt headroom."""
    step_room = gw.WRITER_STEP_MAX_OUTPUT_TOKENS.get(target_step, gw.WRITER_MAX_OUTPUT_TOKENS)
    return gw.CHOOSE_MAX_OUTPUT_TOKENS * 2 + step_room * 2 + _SMOKE_INPUT_TOKEN_ALLOWANCE


def _count_advisor_blocks(resp: Any) -> tuple[int, int]:
    """Return ``(server_tool_use_count, advisor_tool_result_count)`` in ``resp.content``."""
    tool_use = 0
    tool_res = 0
    for block in getattr(resp, "content", None) or ():
        btype = block.get("type") if isinstance(block, dict) else getattr(block, "type", None)
        if btype == "server_tool_use":
            tool_use += 1
        elif btype == "advisor_tool_result":
            tool_res += 1
    return tool_use, tool_res


def run_smoke_mode(
    pool: Mapping[str, Any],
    *,
    step: str = "easy",
    client: Any = None,
    call_day: Optional[date] = None,
) -> tuple[int, list[dict[str, Any]], str]:
    """Run real Stage-1 ``choose``, ONE Stage-2 ``write``, and ONE ``advisor_smoke`` call."""
    anth_client = client if client is not None else _build_anthropic_client()
    if anth_client is None:
        return 1, [], _MISSING_SMOKE_KEY_MSG

    candidates = [dict(c) for c in (pool.get("candidates") or ()) if isinstance(c, Mapping)]
    if not candidates:
        return 1, [], "Saved public pool contains 0 candidates; cannot run smoke stage calls."

    target_day_str = str(pool.get("target_day") or "").strip()
    target_day = (
        date.fromisoformat(target_day_str)
        if target_day_str
        else (datetime.now(timezone.utc).date() + timedelta(days=1))
    )
    today_date = call_day or datetime.now(timezone.utc).date()
    step_cycle = ("easy", "medium", "hard")
    target_step = step if step in step_cycle else "easy"

    candidates_by_id = {int(c["id"]): c for c in candidates if isinstance(c.get("id"), int)}
    max_tokens = _smoke_token_ceiling(target_step)
    budget = JobBudget(SMOKE_RUN_STOP)

    ledger_state = _enter_eval_run_ledger(SMOKE_RUN_STOP)
    rows: list[dict[str, Any]] = []
    lines: list[str] = []
    total_tokens = 0
    step_down_effort = False

    try:
        # Stage 1: real CHOOSE call on the entire saved pool (Call 205: high effort, at most 1 retry at medium).
        choose_msgs = gw._build_choose_messages(
            target_day=target_day,
            candidates=candidates,
            steps=step_cycle,
            per_step_count=7,
        )
        choose_model = resolve_model("guess_daily_writer", today=today_date)
        plan_by_step: dict[str, list[dict[str, Any]]] = {}

        for effort_choice in gw.WRITER_DEFAULT_EFFORT_ORDER:
            if total_tokens >= max_tokens:
                break
            choose_room = min(gw.CHOOSE_MAX_OUTPUT_TOKENS, max(1, max_tokens - total_tokens))
            effort_arg = effort_choice if MODELS[choose_model].provider == "anthropic" else _UNSET
            t0 = time.monotonic()
            try:
                chat_res = complete_chat_detailed(
                    "guess_daily_writer",
                    anth_client,
                    messages=choose_msgs,
                    max_output_tokens=choose_room,
                    temperature=gw.WRITER_TEMPERATURE,
                    max_retries=0,
                    job_budget=budget,
                    today=today_date,
                    stream=True,
                    effort_override=effort_arg,
                    response_format={"type": "json_object"},
                )
            except LLMCallRefused as exc:
                lines.append(f"stage=choose step=all refused={exc.__class__.__name__}")
                return 1, rows, "\n".join(lines)

            elapsed_s = time.monotonic() - t0
            resp = chat_res.response
            p_tok, c_tok = gw._extract_usage_tokens(resp)
            total_tokens += p_tok + c_tok
            content = gw._extract_response_text(resp)
            stop_reason = gw._response_stop_reason(resp)
            truncated = gw._is_response_truncated(resp)
            thinking_chars = gw._extract_thinking_chars(resp)
            line = _format_writer_call_line(
                target_day,
                stage="choose",
                step="all",
                model=chat_res.model,
                effort=effort_choice,
                pool_candidates=len(candidates),
                input_tokens=p_tok,
                output_tokens=c_tok,
                thinking_chars=thinking_chars,
                answer_chars=len(content),
                elapsed_seconds=elapsed_s,
                stop_reason=stop_reason,
            )
            lines.append(line)
            rows.append(
                {
                    "stage": "choose",
                    "step": "all",
                    "model": chat_res.model,
                    "effort": effort_choice,
                    "pool_candidates": len(candidates),
                    "input_tokens": p_tok,
                    "output_tokens": c_tok,
                    "thinking_chars": thinking_chars,
                    "answer_chars": len(content),
                    "seconds": round(max(0.0, elapsed_s), 3),
                    "stop_reason": stop_reason or "unknown",
                }
            )
            extracted = gw._extract_day_plan(
                content,
                candidates_by_id=candidates_by_id,
                steps=step_cycle,
            )
            if any(extracted.get(s) for s in step_cycle):
                plan_by_step = extracted
                break
            if truncated and effort_choice == gw.WRITER_PRIMARY_EFFORT:
                step_down_effort = True
                continue
            break

        if not any(plan_by_step.get(s) for s in step_cycle):
            lines.append("stage=write skipped=empty_day_plan")
            return 1, rows, "\n".join(lines)

        chosen_step = target_step if plan_by_step.get(target_step) else next(
            s for s in step_cycle if plan_by_step.get(s)
        )
        step_candidates, step_plan_entries = gw._planned_candidates_for_step(
            plan_by_step[chosen_step],
            candidates_by_id=candidates_by_id,
            accepted_market_ids=set(),
        )
        if not step_candidates:
            lines.append(f"stage=write step={chosen_step} skipped=no_planned_candidates")
            return 1, rows, "\n".join(lines)

        # Stage 2: real WRITE call for ONE step on its planned markets (Call 205: high, at most 1 retry at medium).
        write_msgs = gw._build_writer_messages(
            target_day=target_day,
            target_step=chosen_step,
            needed_count=7,
            candidates=step_candidates,
            planned_cards=step_plan_entries,
        )
        write_model = resolve_model("guess_daily_writer", today=today_date)
        write_efforts = (gw.WRITER_RETRY_EFFORT,) if step_down_effort else gw.WRITER_DEFAULT_EFFORT_ORDER
        step_room = gw.WRITER_STEP_MAX_OUTPUT_TOKENS.get(chosen_step, gw.WRITER_MAX_OUTPUT_TOKENS)

        for effort_choice in write_efforts:
            if total_tokens >= max_tokens:
                break
            write_room = min(step_room, max(1, max_tokens - total_tokens))
            effort_arg = effort_choice if MODELS[write_model].provider == "anthropic" else _UNSET
            t1 = time.monotonic()
            try:
                chat_res = complete_chat_detailed(
                    "guess_daily_writer",
                    anth_client,
                    messages=write_msgs,
                    max_output_tokens=write_room,
                    temperature=gw.WRITER_TEMPERATURE,
                    max_retries=0,
                    job_budget=budget,
                    today=today_date,
                    stream=True,
                    effort_override=effort_arg,
                    response_format={"type": "json_object"},
                )
            except LLMCallRefused as exc:
                lines.append(f"stage=write step={chosen_step} refused={exc.__class__.__name__}")
                return 1, rows, "\n".join(lines)

            elapsed_s = time.monotonic() - t1
            resp = chat_res.response
            p_tok, c_tok = gw._extract_usage_tokens(resp)
            total_tokens += p_tok + c_tok
            content = gw._extract_response_text(resp)
            stop_reason = gw._response_stop_reason(resp)
            truncated = gw._is_response_truncated(resp)
            thinking_chars = gw._extract_thinking_chars(resp)
            line = _format_writer_call_line(
                target_day,
                stage="write",
                step=chosen_step,
                model=chat_res.model,
                effort=effort_choice,
                pool_candidates=len(candidates),
                input_tokens=p_tok,
                output_tokens=c_tok,
                thinking_chars=thinking_chars,
                answer_chars=len(content),
                elapsed_seconds=elapsed_s,
                stop_reason=stop_reason,
            )
            lines.append(line)
            rows.append(
                {
                    "stage": "write",
                    "step": chosen_step,
                    "model": chat_res.model,
                    "effort": effort_choice,
                    "pool_candidates": len(candidates),
                    "input_tokens": p_tok,
                    "output_tokens": c_tok,
                    "thinking_chars": thinking_chars,
                    "answer_chars": len(content),
                    "seconds": round(max(0.0, elapsed_s), 3),
                    "stop_reason": stop_reason or "unknown",
                }
            )
            extracted_cards = gw._extract_json_cards(content)
            if extracted_cards or not truncated or effort_choice == gw.WRITER_RETRY_EFFORT:
                break

        # Stage 3 (lesson 524): ONE real call with advisor_20260301 + response_format
        # + stream=True proving server_tool_use / advisor_tool_result + advisor tokens.
        advisor_smoke_room = min(1024, max(1, max_tokens - total_tokens))
        advisor_msgs = [
            write_msgs[0],
            {
                "role": "user",
                "content": json.dumps(
                    {
                        "stage": "advisor_smoke",
                        "step": chosen_step,
                        "instruction": (
                            "Consult the advisor tool once on writing one concise card for the first candidate, "
                            "then return strict JSON {\"cards\": [...]}."
                        ),
                        "candidates": step_candidates[:1],
                    },
                    ensure_ascii=True,
                ),
            },
        ]
        adv_smoke_model = resolve_model(
            "guess_daily_writer",
            today=today_date,
            model_override=CLAUDE_SONNET_MODEL,
        )
        adv_effort = None if MODELS[adv_smoke_model].provider == "anthropic" else _UNSET
        t2 = time.monotonic()
        try:
            adv_res = complete_chat_detailed(
                "guess_daily_writer",
                anth_client,
                messages=advisor_msgs,
                max_output_tokens=advisor_smoke_room,
                temperature=gw.WRITER_TEMPERATURE,
                max_retries=0,
                job_budget=budget,
                today=today_date,
                stream=True,
                model_override=adv_smoke_model,
                effort_override=adv_effort,
                response_format={"type": "json_object"},
                tools=[
                    {
                        "type": "advisor_20260301",
                        "name": "advisor",
                        "model": STRONGEST_MODEL,
                        "max_uses": 1,
                        "max_tokens": 1024,
                    }
                ],
                extra_headers={"anthropic-beta": "advisor-tool-2026-03-01"},
            )
        except LLMCallRefused as exc:
            lines.append(f"stage=advisor_smoke step={chosen_step} refused={exc.__class__.__name__}")
            return 1, rows, "\n".join(lines)

        adv_elapsed = time.monotonic() - t2
        adv_resp = adv_res.response
        adv_p_tok, adv_c_tok = gw._extract_usage_tokens(adv_resp)
        adv_in_tok, adv_out_tok = extract_advisor_iteration_tokens(getattr(adv_resp, "usage", None))
        stu_cnt, atr_cnt = _count_advisor_blocks(adv_resp)
        adv_content = gw._extract_response_text(adv_resp)
        adv_stop = gw._response_stop_reason(adv_resp)
        adv_think = gw._extract_thinking_chars(adv_resp)
        adv_line = (
            _format_writer_call_line(
                target_day,
                stage="advisor_smoke",
                step=chosen_step,
                model=adv_res.model,
                effort="none",
                pool_candidates=len(candidates),
                input_tokens=adv_p_tok,
                output_tokens=adv_c_tok,
                thinking_chars=adv_think,
                answer_chars=len(adv_content),
                elapsed_seconds=adv_elapsed,
                stop_reason=adv_stop,
            )
            + f" server_tool_use={stu_cnt} advisor_tool_result={atr_cnt}"
            + f" advisor_in={adv_in_tok} advisor_out={adv_out_tok}"
        )
        lines.append(adv_line)
        rows.append(
            {
                "stage": "advisor_smoke",
                "step": chosen_step,
                "model": adv_res.model,
                "effort": "none",
                "pool_candidates": len(candidates),
                "input_tokens": adv_p_tok,
                "output_tokens": adv_c_tok,
                "advisor_input_tokens": adv_in_tok,
                "advisor_output_tokens": adv_out_tok,
                "server_tool_use": stu_cnt,
                "advisor_tool_result": atr_cnt,
                "thinking_chars": adv_think,
                "answer_chars": len(adv_content),
                "seconds": round(max(0.0, adv_elapsed), 3),
                "stop_reason": adv_stop or "unknown",
            }
        )
        return 0, rows, "\n".join(lines)
    finally:
        _exit_eval_run_ledger(ledger_state)


# ---------------------------------------------------------------------------
# Shared Judge Client + Call 195 `agreement` and `levels` modes
# ---------------------------------------------------------------------------


@dataclass
class AnthropicCardJudgeClient:
    """Bounded ``JudgeClient`` backed by ``complete_chat_detailed`` (never prints spend)."""

    client: Any
    call_day: date = field(default_factory=lambda: datetime.now(timezone.utc).date())
    model_override: Optional[str] = None
    effort: Optional[str] = _PINNED_JUDGE_EFFORT
    max_calls: int = _DEFAULT_JUDGE_MAX_CALLS
    max_tokens: int = _DEFAULT_JUDGE_MAX_TOKENS
    max_output_tokens: int = 2048
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    elapsed_seconds: float = 0.0
    last_model: Optional[str] = None
    last_stop_reason: str = "unknown"
    last_truncated: bool = False
    last_input_tokens: int = 0
    last_output_tokens: int = 0
    last_parsed_ok: bool = False
    _budget: JobBudget = field(default_factory=lambda: JobBudget(gw.MAX_WRITER_COST_USD_PER_NIGHT))

    @property
    def total_tokens(self) -> int:
        return self.input_tokens + self.output_tokens

    def resolved_model(self) -> str:
        return self.last_model or resolve_model(
            "guess_daily_second_look",
            today=self.call_day,
            model_override=self.model_override,
        )

    @staticmethod
    def build_agreement_payload(
        *,
        card: Mapping[str, Any],
        questions: Mapping[str, Mapping[str, str]],
        markets: Sequence[Mapping[str, Any]] = (),
        step: str = "side",
        day: str = "",
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "day": day,
            "step": step,
            "card": {k: card[k] for k in CARD_FIELDS if k in card},
            "questions": questions,
            "markets": list(markets),
            "facts": [],
        }
        if not markets:
            payload["evidence_note"] = "Card alone; no archived market record is attached."
        return payload

    def _call_raw(self, prompt: str, payload: Mapping[str, Any]) -> object:
        if self.calls >= self.max_calls:
            raise RuntimeError("eval_judge_call_cap_reached")
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=True, separators=(",", ":"))},
        ]
        room = self.max_tokens - self.total_tokens - prompt_tokens_upper_bound(messages)
        if room <= 0:
            raise RuntimeError("eval_judge_token_cap_reached")
        t0 = time.monotonic()
        res = complete_chat_detailed(
            "guess_daily_second_look",
            self.client,
            messages=messages,
            max_output_tokens=min(self.max_output_tokens, room),
            temperature=0.0,
            max_retries=1,
            job_budget=self._budget,
            today=self.call_day,
            model_override=self.model_override,
            effort_override=self.effort,
            response_format={"type": "json_object"},
        )
        self.last_model = res.model
        self.elapsed_seconds += max(0.0, time.monotonic() - t0)
        self.calls += 1
        p_tok, c_tok = gw._extract_usage_tokens(res.response)
        adv_in, adv_out = extract_advisor_iteration_tokens(getattr(res.response, "usage", None))
        self.last_input_tokens = p_tok + adv_in
        self.last_output_tokens = c_tok + adv_out
        self.input_tokens += self.last_input_tokens
        self.output_tokens += self.last_output_tokens
        self.last_stop_reason = gw._response_stop_reason(res.response) or "unknown"
        self.last_truncated = gw._is_response_truncated(res.response)
        text = gw._extract_response_text(res.response)
        parsed = gw._extract_json_payload(text)
        self.last_parsed_ok = isinstance(parsed, Mapping) and bool(parsed)
        return parsed if isinstance(parsed, Mapping) else {}

    def judge(self, prompt: str, payload: Mapping[str, Any]) -> object:
        """Return ``score_day``-compatible answers (coercing rubric keys cleanly)."""
        raw = self._call_raw(prompt, payload)
        if not isinstance(raw, Mapping):
            return raw
        inner = raw.get("answers") if isinstance(raw.get("answers"), Mapping) else raw
        return dict(inner)

    def judge_agreement(
        self,
        rubric_prompt: str,
        *,
        card: Mapping[str, Any],
        questions: Mapping[str, Mapping[str, str]],
        markets: Sequence[Mapping[str, Any]] = (),
        card_id: str = "",
        step: str = "side",
        day: str = "",
    ) -> dict[str, JudgeValue]:
        """Judge one archived card using the answer type of each question."""
        payload = self.build_agreement_payload(
            card=card,
            questions=questions,
            markets=markets,
            step=step,
            day=day,
        )
        raw = self._call_raw(rubric_prompt, payload)
        inner = raw.get("answers") if isinstance(raw, Mapping) and isinstance(raw.get("answers"), Mapping) else raw
        parsed: dict[str, JudgeValue] = {}
        if not isinstance(inner, Mapping):
            inner = {}
        for qid, question in questions.items():
            val = inner.get(qid)
            if uses_fan_count(question):
                parsed[qid] = parse_fan_count_answer(val).fan_count
                continue
            if isinstance(val, bool):
                parsed[qid] = val
                continue
            if not isinstance(val, Mapping):
                parsed[qid] = None
                continue
            raw_ans = val.get("yes", val.get("answer"))
            if isinstance(raw_ans, bool):
                parsed[qid] = raw_ans
            elif isinstance(raw_ans, str):
                low = raw_ans.strip().lower()
                if low == "yes" or low == "true":
                    parsed[qid] = True
                elif low == "no" or low == "false":
                    parsed[qid] = False
                else:
                    parsed[qid] = None
            else:
                parsed[qid] = None
        return parsed


def _normalized_statement_hash(statement: str) -> str:
    """First 16 hex of SHA-256 over lowercased alphanumeric-space-collapsed statement."""
    norm = re.sub(r"[^a-z0-9]+", " ", (statement or "").lower()).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:16]


def _load_archived_card_indexes(
    gold: Mapping[str, Any],
    *,
    schedule_path: Optional[Path] = None,
    rodeo_path: Optional[Path] = None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    """Index archived repository cards by statement hash (`by_hash`) and `day/card_id` (`by_day_id`)."""
    by_hash: dict[str, dict[str, Any]] = {}
    by_day_id: dict[str, dict[str, Any]] = {}

    def _register(
        card: Mapping[str, Any],
        *,
        day: str = "",
        step: str = "",
        card_id: str = "",
        markets: Sequence[Any] = (),
    ) -> None:
        stmt = str(card.get("prompt") or "").strip()
        if not stmt:
            return
        h = _normalized_statement_hash(stmt)
        rec = {
            "h": h,
            "day": day,
            "step": step,
            "id": card_id or h,
            "card": dict(card),
            "markets": list(markets) if isinstance(markets, Sequence) and not isinstance(markets, (str, bytes)) else [],
        }
        if h not in by_hash:
            by_hash[h] = rec
        if day and card_id:
            day_key = f"{day}/{card_id}"
            if day_key not in by_day_id:
                by_day_id[day_key] = rec

    try:
        hw_days = load_hand_written_days(schedule_path=schedule_path)
    except Exception:
        hw_days = {}
    for day_obj, entry in hw_days.items():
        day_iso = day_obj.isoformat()
        step_cards = entry.get("step_cards") or {}
        if isinstance(step_cards, Mapping):
            for step_key, cards in step_cards.items():
                if isinstance(cards, Sequence):
                    for c in cards:
                        if isinstance(c, Mapping):
                            _register(c, day=day_iso, step=str(step_key), card_id=str(c.get("id") or ""))

    for section in ("checker_review", "writer_review", "retired_writer_review", "owner_ratings"):
        sec = gold.get(section) or {}
        for case in sec.get("cases") or ():
            if isinstance(case, Mapping) and isinstance(case.get("card"), Mapping):
                _register(
                    case["card"],
                    day=str(case.get("day") or ""),
                    step=str(case.get("step") or ""),
                    card_id=str(case.get("id") or ""),
                    markets=case.get("markets") if isinstance(case.get("markets"), Sequence) else (),
                )

    rodeo_text = ""
    if rodeo_path is not None:
        if rodeo_path.exists():
            rodeo_text = rodeo_path.read_text(encoding="utf-8")
    else:
        try:
            rodeo_text = subprocess.check_output(
                ["git", "show", f"{_PINNED_RODEO_ARCHIVE_COMMIT}:frontend/lib/guess/rodeoBank.ts"],
                cwd=str(REPO_ROOT),
                text=True,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            rodeo_file = REPO_ROOT / "frontend" / "lib" / "guess" / "rodeoBank.ts"
            if rodeo_file.exists():
                rodeo_text = rodeo_file.read_text(encoding="utf-8")
    if rodeo_text:
        # Parse exported RodeoCard objects `{ id: "...", ..., prompt: "...", sub: "..." }`
        # (and optional `short:` / `context:` variants if present).
        for obj_match in re.finditer(r'\{[^{}]*\bid:\s*"([^"]+)"[^{}]*\}', rodeo_text, re.DOTALL):
            obj_txt = obj_match.group(0)
            rid = obj_match.group(1)
            pm = re.search(r'\bprompt:\s*"((?:[^"\\]|\\.)*)"', obj_txt)
            if not pm:
                continue
            sm = re.search(r'\bshort:\s*"((?:[^"\\]|\\.)*)"', obj_txt)
            cm = re.search(r'\b(?:context|sub):\s*"((?:[^"\\]|\\.)*)"', obj_txt)
            raw_prompt = pm.group(1)
            raw_short = sm.group(1) if sm else raw_prompt
            raw_ctx = cm.group(1) if cm else ""
            try:
                rprompt_u = json.loads(f'"{raw_prompt}"')
                rshort_u = json.loads(f'"{raw_short}"')
                rctx_u = json.loads(f'"{raw_ctx}"')
            except Exception:
                rprompt_u, rshort_u, rctx_u = raw_prompt, raw_short, raw_ctx
            _register(
                {"kind": "side", "prompt": rprompt_u, "short": rshort_u, "context": rctx_u},
                day="rodeo",
                step="side",
                card_id=rid,
            )

    return by_hash, by_day_id


def _load_archived_cards_by_hash(
    gold: Mapping[str, Any],
    *,
    schedule_path: Optional[Path] = None,
    rodeo_path: Optional[Path] = None,
) -> dict[str, dict[str, Any]]:
    """Index all archived repository cards (`hand_written`, `writer_review`, `rodeoBank`) by statement hash."""
    by_hash, _ = _load_archived_card_indexes(
        gold,
        schedule_path=schedule_path,
        rodeo_path=rodeo_path,
    )
    return by_hash


def _tally_question_agreement(
    pairs: Sequence[tuple[bool, Optional[bool]]],
    *,
    counts_only: bool = False,
) -> dict[str, Any]:
    """Compute fail-recall, pass-specificity, and judged share for one `(expected, actual)` slice."""
    gold_fail = sum(1 for exp, _ in pairs if exp is False)
    gold_pass = sum(1 for exp, _ in pairs if exp is True)
    judged = sum(1 for _, act in pairs if act is not None)
    total = len(pairs)
    not_judged = total - judged

    judged_fail = [act for exp, act in pairs if exp is False and act is not None]
    judged_pass = [act for exp, act in pairs if exp is True and act is not None]
    agreed_fail = sum(1 for act in judged_fail if act is False)
    agreed_pass = sum(1 for act in judged_pass if act is True)

    counts = {
        "total": total,
        "judged": judged,
        "not_judged": not_judged,
        "gold_fail": gold_fail,
        "judged_fail": len(judged_fail),
        "agreed_fail": agreed_fail,
        "gold_pass": gold_pass,
        "judged_pass": len(judged_pass),
        "agreed_pass": agreed_pass,
    }
    if counts_only:
        return counts

    judged_share = (judged / total) if total else 0.0
    fail_recall = (agreed_fail / len(judged_fail)) if (judged_fail and judged_share >= _JUDGED_RATE_THRESHOLD) else None
    pass_spec = (agreed_pass / len(judged_pass)) if (judged_pass and judged_share >= _JUDGED_RATE_THRESHOLD) else None
    return {
        **counts,
        "judged_share": round(judged_share, 4),
        "fail_recall": round(fail_recall, 4) if fail_recall is not None else None,
        "pass_specificity": round(pass_spec, 4) if pass_spec is not None else None,
    }


def _owner_row_expected_labels(row: Mapping[str, Any], questions: Sequence[str]) -> dict[str, bool]:
    """Derive per-question gold booleans from Call 189 owner ratings (Good=Yes; tapped Meh/Bad why=No; other=unlabelled)."""
    if isinstance(row.get("expected"), Mapping):
        return {
            str(k): bool(v)
            for k, v in row["expected"].items()
            if k in questions and isinstance(v, bool)
        }
    verdict = str(row.get("v") or "").strip().lower()
    why_codes = {str(w).strip().lower() for w in (row.get("why") or ()) if str(w).strip()}
    if verdict in ("good", "great") or (not verdict and not why_codes.intersection(_OWNER_REASON_BY_QUESTION.values())):
        return {q: True for q in questions}
    return {q: False for q in questions if _OWNER_REASON_BY_QUESTION.get(q) in why_codes}


def _fit_taste_line(pairs: Sequence[tuple[bool, JudgeValue]]) -> int | None:
    """Fit a minimum passing fan count on the tuning labels."""
    good = [score for label, score in pairs if label]
    marked = [score for label, score in pairs if not label and type(score) is int]
    if not good or not marked:
        return None

    best = None
    for line in range(101):
        kept = sum(type(score) is int and score >= line for score in good)
        if 10 * kept >= 9 * len(good):
            caught = sum(score < line for score in marked)
            # Preserve more good cards on a tie, then use the lowest line.
            candidate = (caught, kept, -line)
            if best is None or candidate > best:
                best = candidate
    return -best[2] if best is not None else None


def _judge_passes(answer: JudgeValue, line: int | None) -> bool | None:
    if type(answer) is int:
        return answer >= line if line is not None else None
    return answer


def _whole_card_verdict(
    answers: Mapping[str, JudgeValue], lines: Mapping[str, int | None]
) -> bool | None:
    verdicts = [
        _judge_passes(answers.get(question), lines.get(question))
        for question in _AGREEMENT_OWNER_GOLD_QUESTIONS
    ]
    if False in verdicts:
        return False
    return None if None in verdicts else True


def _collect_checker_entries(
    gold_data: Mapping[str, Any],
    archived_by_hash: Mapping[str, Mapping[str, Any]],
    rubric_questions: Mapping[str, str],
    *,
    archived_by_day_id: Mapping[str, Mapping[str, Any]] = (),
) -> list[dict[str, Any]]:
    """Collect checker cases preferring `checker_review.labels` (with fallback to `writer_review.cases`)."""
    entries: list[dict[str, Any]] = []
    checker_sec = gold_data.get("checker_review")
    raw_labels = checker_sec.get("labels") if isinstance(checker_sec, Mapping) else None
    day_id_index = archived_by_day_id if isinstance(archived_by_day_id, Mapping) else {}

    def _resolve_card(raw_key: str, item: Mapping[str, Any]) -> tuple[Optional[Mapping[str, Any]], str, str, Sequence[Any]]:
        explicit_markets = item.get("markets") if isinstance(item.get("markets"), Sequence) else None
        if isinstance(item.get("card"), Mapping):
            c = item["card"]
            return c, str(item.get("day") or ""), str(item.get("id") or raw_key or ""), (explicit_markets or ())
        day_id_cands: list[str] = [str(raw_key or ""), str(item.get("key") or ""), str(item.get("day_id") or "")]
        if item.get("day") and item.get("id"):
            day_id_cands.append(f"{item['day']}/{item['id']}")
        for cand_dk in day_id_cands:
            dk = cand_dk.strip()
            if dk and dk in day_id_index:
                rec = day_id_index[dk]
                return (
                    rec["card"],
                    str(item.get("day") or rec.get("day") or ""),
                    str(item.get("id") or rec.get("id") or dk),
                    explicit_markets if explicit_markets is not None else (rec.get("markets") or ()),
                )
        for cand_h in (item.get("h"), item.get("hash"), raw_key, item.get("id")):
            h_clean = str(cand_h or "").strip().lower()
            if h_clean and h_clean in archived_by_hash:
                rec = archived_by_hash[h_clean]
                return (
                    rec["card"],
                    str(item.get("day") or rec.get("day") or ""),
                    str(item.get("id") or rec.get("id") or h_clean),
                    explicit_markets if explicit_markets is not None else (rec.get("markets") or ()),
                )
        return None, "", "", ()

    if isinstance(raw_labels, Mapping):
        for raw_key, raw_val in raw_labels.items():
            if not isinstance(raw_val, Mapping):
                continue
            label_map = (
                raw_val.get("labels")
                if isinstance(raw_val.get("labels"), Mapping)
                else (raw_val.get("expected") if isinstance(raw_val.get("expected"), Mapping) else raw_val)
            )
            card_obj, day_val, cid_val, mkts_val = _resolve_card(str(raw_key), raw_val)
            if card_obj is None:
                continue
            expected = {
                str(k): v
                for k, v in label_map.items()
                if str(k) in rubric_questions and isinstance(v, bool)
            }
            if expected:
                entries.append(
                    {
                        "id": cid_val,
                        "day": day_val,
                        "card": card_obj,
                        "expected": expected,
                        "markets": mkts_val,
                    }
                )
    elif isinstance(raw_labels, Sequence) and not isinstance(raw_labels, (str, bytes)):
        for idx, raw_val in enumerate(raw_labels):
            if not isinstance(raw_val, Mapping):
                continue
            label_map = (
                raw_val.get("labels")
                if isinstance(raw_val.get("labels"), Mapping)
                else (raw_val.get("expected") if isinstance(raw_val.get("expected"), Mapping) else raw_val)
            )
            card_obj, day_val, cid_val, mkts_val = _resolve_card(f"checker_{idx}", raw_val)
            if card_obj is None:
                continue
            expected = {
                str(k): v
                for k, v in label_map.items()
                if str(k) in rubric_questions and isinstance(v, bool)
            }
            if expected:
                entries.append(
                    {
                        "id": cid_val,
                        "day": day_val,
                        "card": card_obj,
                        "expected": expected,
                        "markets": mkts_val,
                    }
                )

    if entries:
        return entries

    for section in ("checker_review", "writer_review"):
        sec = gold_data.get(section)
        if not isinstance(sec, Mapping):
            continue
        for case in sec.get("cases") or ():
            if not isinstance(case, Mapping) or not isinstance(case.get("card"), Mapping):
                continue
            label_map = (
                case.get("labels")
                if isinstance(case.get("labels"), Mapping)
                else (case.get("expected") if isinstance(case.get("expected"), Mapping) else {})
            )
            expected = {
                str(k): v
                for k, v in label_map.items()
                if str(k) in rubric_questions and isinstance(v, bool)
            }
            if expected:
                entries.append(
                    {
                        "id": str(case.get("id") or ""),
                        "day": str(case.get("day") or ""),
                        "card": case["card"],
                        "expected": expected,
                        "markets": case.get("markets") if isinstance(case.get("markets"), Sequence) else (),
                    }
                )
        if entries:
            return entries
    return entries


def _fmt_agreement_cell(stats: Mapping[str, Any]) -> str:
    if stats["total"] == 0:
        return "0/0 (no items)"
    judged_pct = f"{stats['judged_share'] * 100:.1f}%"
    if stats["judged_share"] < _JUDGED_RATE_THRESHOLD:
        return f"suppressed (judged={stats['judged']}/{stats['total']} {judged_pct} < 80%)"
    fail_txt = (
        f"{stats['agreed_fail']}/{stats['judged_fail']} ({stats['fail_recall'] * 100:.1f}%)"
        if stats["fail_recall"] is not None
        else "n/a"
    )
    pass_txt = (
        f"{stats['agreed_pass']}/{stats['judged_pass']} ({stats['pass_specificity'] * 100:.1f}%)"
        if stats["pass_specificity"] is not None
        else "n/a"
    )
    return f"fail_recall={fail_txt} pass_spec={pass_txt} judged={stats['judged']}/{stats['total']} ({judged_pct})"


def _fmt_agreement_counts(stats: Mapping[str, Any]) -> str:
    return (
        f"marks_caught={stats['agreed_fail']}/{stats['gold_fail']} "
        f"good_kept={stats['agreed_pass']}/{stats['gold_pass']} "
        f"judged={stats['judged']}/{stats['total']}"
    )


def run_agreement_mode(
    *,
    client: Any = None,
    call_day: Optional[date] = None,
    ratings_path: Optional[Path] = None,
    gold: Optional[Mapping[str, Any]] = None,
    schedule_path: Optional[Path] = None,
    rodeo_path: Optional[Path] = None,
    max_calls: Optional[int] = None,
    max_tokens: Optional[int] = None,
) -> tuple[int, dict[str, Any], str]:
    """Judge the archived owner ratings (0-9 tuning, a-f held out) and Checker cases."""
    anth_client = client if client is not None else _build_anthropic_client()
    if anth_client is None:
        return 1, {}, _MISSING_EVAL_KEY_MSG

    today_date = call_day or datetime.now(timezone.utc).date()
    rubric = load_judge_rubric()
    gold_data = dict(gold) if gold is not None else load_gold()
    archived_by_hash, archived_by_day_id = _load_archived_card_indexes(
        gold_data,
        schedule_path=schedule_path,
        rodeo_path=rodeo_path,
    )

    if ratings_path is not None:
        ratings_file = ratings_path
    else:
        data_ratings = BACKEND_DIR / "data" / "guess" / "owner_card_ratings.json"
        eval_ratings = BACKEND_DIR / "scripts" / "evals" / "guess_cards" / "owner_card_ratings.json"
        ratings_file = data_ratings if data_ratings.exists() else eval_ratings
    owner_rows: list[Mapping[str, Any]] = []
    if ratings_file.exists():
        raw_ratings = json.loads(ratings_file.read_text(encoding="utf-8"))
        owner_rows = [r for r in (raw_ratings.get("rows") or ()) if isinstance(r, Mapping)]
    elif isinstance((gold_data.get("owner_ratings") or {}).get("cases"), list):
        owner_rows = [r for r in gold_data["owner_ratings"]["cases"] if isinstance(r, Mapping)]

    owner_questions = [q for q in _AGREEMENT_OWNER_GOLD_QUESTIONS if q in rubric.questions]
    if not owner_questions:
        owner_questions = list(rubric.questions.keys())[:4]
    owner_questions.extend(
        q
        for q in _OWNER_DIAGNOSTIC_REASONS
        if q in rubric.questions and uses_fan_count(rubric.questions[q])
    )
    owner_q_map = {q: rubric.questions[q] for q in owner_questions}
    numeric_questions = tuple(q for q in owner_questions if uses_fan_count(owner_q_map[q]))
    count_mode = bool(numeric_questions)

    seen_hashes: set[str] = set()
    owner_work: list[dict[str, Any]] = []
    for row in owner_rows:
        h = str(row.get("h") or "").strip().lower()
        card_rec: Optional[Mapping[str, Any]] = None
        if isinstance(row.get("card"), Mapping):
            card_rec = row["card"]
            if not h:
                h = _normalized_statement_hash(str(card_rec.get("prompt") or ""))
        elif h and h in archived_by_hash:
            card_rec = archived_by_hash[h]["card"]
        if not h or card_rec is None or h in seen_hashes:
            continue
        seen_hashes.add(h)
        expected = _owner_row_expected_labels(row, owner_questions)
        verdict = str(row.get("v") or "").strip().lower()
        is_good = verdict in {"good", "great"} if verdict in {"great", "good", "meh", "bad"} else None
        if not expected and not (count_mode and is_good is not None):
            continue
        owner_work.append(
            {
                "kind": "owner",
                "id": h,
                "h": h,
                "card": card_rec,
                "questions": owner_q_map,
                "markets": (),
                "day": str(row.get("day") or ""),
                "expected": expected,
                "is_good": is_good,
            }
        )

    checker_cases = _collect_checker_entries(
        gold_data,
        archived_by_hash,
        rubric.questions,
        archived_by_day_id=archived_by_day_id,
    )
    checker_questions = sorted(
        {
            str(q)
            for c in checker_cases
            for q in c["expected"].keys()
            if str(q) in rubric.questions
        }
    )
    checker_work: list[dict[str, Any]] = []
    for case in checker_cases:
        c_expected = dict(case["expected"])
        if not c_expected:
            continue
        case_markets = case.get("markets") if isinstance(case.get("markets"), Sequence) else ()
        q_subset = {q: rubric.questions[q] for q in c_expected if q in rubric.questions}
        checker_work.append(
            {
                "kind": "checker",
                "id": str(case.get("id") or ""),
                "card": case["card"],
                "questions": q_subset,
                "markets": case_markets,
                "day": str(case.get("day") or ""),
                "expected": c_expected,
            }
        )

    work_items = owner_work + checker_work
    cards_planned = len(work_items)
    if cards_planned == 0:
        return 1, {"calls": 0, "cards_planned": 0}, "eval_agreement cards_planned=0 (failed closed)"

    judge_output_room = 2048
    sized_tokens = 0
    for item in work_items:
        payload = AnthropicCardJudgeClient.build_agreement_payload(
            card=item["card"],
            questions=item["questions"],
            markets=item["markets"],
            step=str(item["card"].get("kind") or "side"),
            day=item["day"],
        )
        sized_tokens += (
            prompt_tokens_upper_bound(
                [
                    {"role": "system", "content": rubric.prompt},
                    {"role": "user", "content": json.dumps(payload, ensure_ascii=True, separators=(",", ":"))},
                ]
            )
            + judge_output_room
        )

    effective_max_calls = int(max_calls) if max_calls is not None else cards_planned
    effective_max_tokens = int(max_tokens) if max_tokens is not None else max(1, sized_tokens)

    ledger_state = _enter_eval_run_ledger(AGREEMENT_RUN_STOP)

    judge_adapter = AnthropicCardJudgeClient(
        client=anth_client,
        call_day=today_date,
        max_calls=effective_max_calls,
        max_tokens=effective_max_tokens,
        max_output_tokens=judge_output_room,
        _budget=JobBudget(AGREEMENT_RUN_STOP),
    )

    try:
        owner_answers: dict[str, dict[str, JudgeValue]] = {}
        checker_pairs: dict[str, list[tuple[bool, JudgeValue]]] = {q: [] for q in checker_questions}
        owner_judged_cards = 0
        checker_judged_cards = 0
        owner_attempted = 0
        checker_attempted = 0
        owner_errors = 0
        checker_errors = 0
        stopped_which: Optional[str] = None
        preflight_checked = False

        for item in work_items:
            if item["kind"] == "owner":
                owner_attempted += 1
            else:
                checker_attempted += 1
            try:
                ans = judge_adapter.judge_agreement(
                    rubric.prompt,
                    card=item["card"],
                    questions=item["questions"],
                    markets=item["markets"],
                    card_id=item["id"],
                    step=str(item["card"].get("kind") or "side"),
                    day=item["day"],
                )
            except Exception as exc:
                err_txt = str(exc)
                if "call_cap" in err_txt:
                    stopped_which = "call_cap"
                    break
                if "token_cap" in err_txt or "cap_reached" in err_txt:
                    stopped_which = "token_cap"
                    break
                if isinstance(exc, LLMCallRefused):
                    stopped_which = exc.__class__.__name__
                    break
                if not preflight_checked:
                    fail_line = (
                        f"eval_judge_preflight_failed mode=agreement "
                        f"stop_reason={judge_adapter.last_stop_reason} "
                        f"input_tokens={judge_adapter.last_input_tokens} "
                        f"output_tokens={judge_adapter.last_output_tokens}"
                    )
                    return 1, {
                        "mode": "agreement",
                        "preflight_failed": True,
                        "calls": judge_adapter.calls,
                        "input_tokens": judge_adapter.last_input_tokens,
                        "output_tokens": judge_adapter.last_output_tokens,
                    }, fail_line
                if item["kind"] == "owner":
                    owner_errors += 1
                else:
                    checker_errors += 1
                logger.warning(
                    "eval_agreement_error kind=%s err=%s",
                    item["kind"],
                    type(exc).__name__,
                )
                continue

            if not preflight_checked:
                preflight_checked = True
                if judge_adapter.last_truncated or not judge_adapter.last_parsed_ok:
                    fail_line = (
                        f"eval_judge_preflight_failed mode=agreement "
                        f"stop_reason={judge_adapter.last_stop_reason} "
                        f"input_tokens={judge_adapter.last_input_tokens} "
                        f"output_tokens={judge_adapter.last_output_tokens}"
                    )
                    return (
                        1,
                        {
                            "mode": "agreement",
                            "preflight_failed": True,
                            "stop_reason": judge_adapter.last_stop_reason,
                            "input_tokens": judge_adapter.last_input_tokens,
                            "output_tokens": judge_adapter.last_output_tokens,
                            "calls": judge_adapter.calls,
                        },
                        fail_line,
                    )

            if item["kind"] == "owner":
                owner_judged_cards += 1
                owner_answers[item["h"]] = ans
            else:
                checker_judged_cards += 1
                for q, exp_val in item["expected"].items():
                    checker_pairs[q].append((exp_val, ans.get(q)))

        cards_attempted = owner_attempted + checker_attempted
        judged_done = owner_judged_cards + checker_judged_cards
        judge_errors = owner_errors + checker_errors
        too_many_errors = cards_attempted > 0 and (judge_errors * 10 > cards_attempted)

        if judge_adapter.calls == 0 and judge_errors == 0 and stopped_which is None:
            return 1, {"calls": 0, "judge_errors": 0}, "eval_agreement calls=0 (failed closed)"

        tuning_pairs: dict[str, list[tuple[bool, JudgeValue]]] = {q: [] for q in owner_questions}
        held_out_pairs: dict[str, list[tuple[bool, JudgeValue]]] = {q: [] for q in owner_questions}
        held_out_cards = []
        for item in owner_work:
            h = item["h"]
            answers = owner_answers.get(h)
            if answers is None and not count_mode:
                continue
            answers = answers or {}
            tuning = h[0] in "0123456789"
            bucket = tuning_pairs if tuning else held_out_pairs
            for q, expected in item["expected"].items():
                bucket[q].append((expected, answers.get(q)))
            if not tuning and item["is_good"] is not None:
                held_out_cards.append((item["is_good"], answers))

        thresholds = {q: _fit_taste_line(tuning_pairs[q]) for q in numeric_questions}

        def tally(q: str, pairs: Sequence[tuple[bool, JudgeValue]]) -> dict[str, Any]:
            line = thresholds.get(q)
            return _tally_question_agreement(
                [(label, _judge_passes(answer, line)) for label, answer in pairs],
                counts_only=count_mode,
            )

        judge_model_used = judge_adapter.resolved_model()
        owner_tuning_report = {q: tally(q, tuning_pairs[q]) for q in owner_questions}
        owner_held_out_report = {q: tally(q, held_out_pairs[q]) for q in owner_questions}
        checker_report = {q: tally(q, checker_pairs[q]) for q in checker_questions}
        whole_card = (
            _tally_question_agreement(
                [(good, _whole_card_verdict(answers, thresholds)) for good, answers in held_out_cards],
                counts_only=True,
            )
            if count_mode
            else None
        )
        all_rows = (
            list(owner_tuning_report.values())
            + list(owner_held_out_report.values())
            + list(checker_report.values())
        )
        any_row_reached_80 = any(
            row["total"] > 0 and 5 * row["judged"] >= 4 * row["total"] for row in all_rows
        )

        report = {
            "mode": "agreement",
            "rubric_version": rubric.version,
            "judge_model": judge_model_used,
            "judge_effort": judge_adapter.effort,
            "rodeo_archive_commit": _PINNED_RODEO_ARCHIVE_COMMIT if rodeo_path is None else "custom",
            "ratings_source": str(ratings_file),
            "cards_planned": cards_planned,
            "cards_attempted": cards_attempted,
            "owner_cards_judged": owner_judged_cards,
            "checker_cards_judged": checker_judged_cards,
            "judge_errors": judge_errors,
            "owner_errors": owner_errors,
            "checker_errors": checker_errors,
            "max_calls": effective_max_calls,
            "max_tokens": effective_max_tokens,
            "stopped": stopped_which,
            "calls": judge_adapter.calls,
            "input_tokens": judge_adapter.input_tokens,
            "output_tokens": judge_adapter.output_tokens,
            "owner_tuning": owner_tuning_report,
            "owner_held_out": owner_held_out_report,
            "checker": checker_report,
        }
        if count_mode:
            report["owner_thresholds"] = thresholds
            report["owner_whole_card"] = whole_card
        else:
            report["seconds"] = round(judge_adapter.elapsed_seconds, 3)
        lines = [
            f"guess_eval_agreement rubric={rubric.version} judge={judge_model_used}:{judge_adapter.effort} "
            f"rodeo_commit={_PINNED_RODEO_ARCHIVE_COMMIT[:10] if rodeo_path is None else 'custom'} "
            f"max_calls={effective_max_calls} max_tokens={effective_max_tokens} "
            f"planned={cards_planned} attempted={cards_attempted} owner_cards={owner_judged_cards} "
            f"checker_cards={checker_judged_cards} judge_errors={judge_errors} calls={report['calls']} "
            f"input_tokens={report['input_tokens']} output_tokens={report['output_tokens']}"
        ]
        if not count_mode:
            lines[0] += f" seconds={report['seconds']:.3f}"
        for q in owner_questions:
            if count_mode:
                reason = _OWNER_DIAGNOSTIC_REASONS.get(q)
                reason_text = f" reason={reason}" if reason else ""
                line = thresholds.get(q)
                line_text = "unavailable" if line is None else str(line)
                lines.append(
                    f"  owner[{q}] line={line_text}{reason_text} "
                    f"tuning: {_fmt_agreement_counts(owner_tuning_report[q])} | "
                    f"held_out: {_fmt_agreement_counts(owner_held_out_report[q])}"
                )
                continue
            lines.append(
                f"  owner[{q}] tuning: {_fmt_agreement_cell(report['owner_tuning'][q])} | "
                f"held_out: {_fmt_agreement_cell(report['owner_held_out'][q])}"
            )
        if whole_card is not None:
            lines.append(f"  owner[whole_card] held_out: {_fmt_agreement_counts(whole_card)}")
        for q in checker_questions:
            row = checker_report[q]
            if count_mode and 5 * row["judged"] < 4 * row["total"]:
                reading = f"suppressed judged={row['judged']}/{row['total']}"
            else:
                reading = _fmt_agreement_counts(row) if count_mode else _fmt_agreement_cell(row)
            lines.append(f"  checker[{q}]: {reading}")
        if stopped_which is not None:
            lines.append(f"stopped={stopped_which} judged={judged_done} of {cards_planned}")
            return 1, report, "\n".join(lines)
        if not any_row_reached_80:
            lines.append("eval_agreement_no_row_reached_80_percent")
            return 1, report, "\n".join(lines)
        if too_many_errors or judge_adapter.calls == 0:
            lines.append(
                f"eval_agreement_error_rate_exceeded judge_errors={judge_errors} attempted={cards_attempted}"
            )
            return 1, report, "\n".join(lines)
        return 0, report, "\n".join(lines)
    finally:
        _exit_eval_run_ledger(ledger_state)


def _public_pool_market_details(
    candidates: Sequence[Mapping[str, Any]],
    *,
    reference_time: datetime,
) -> dict[int, dict[str, Any]]:
    """Construct in-memory `market_details` for `write_guess_daily_day` & `score_day` (no DB)."""
    details: dict[int, dict[str, Any]] = {}
    stamp = (reference_time - timedelta(minutes=5)).isoformat()
    for cand in candidates:
        mid = cand.get("id")
        if not isinstance(mid, int):
            continue
        end_str = str(cand.get("end") or "").strip()
        close_iso = f"{end_str}T23:59:59+00:00" if end_str else (reference_time + timedelta(days=30)).isoformat()
        raw_outs = cand.get("o") or ()
        outcomes = []
        for o_idx, item in enumerate(raw_outs):
            if not isinstance(item, (list, tuple)) or len(item) < 2:
                continue
            oname = str(item[0])
            pct = float(item[1])
            outcomes.append(
                {
                    "id": mid * 100 + o_idx,
                    "name": oname,
                    "probability": round(max(0.0, min(1.0, pct / 100.0)), 4),
                    "rendered_percent": int(round(pct)),
                    "last_updated": stamp,
                }
            )
        if outcomes:
            details[mid] = {
                "id": mid,
                "name": str(cand.get("q") or ""),
                "status": "open",
                "source": "public_api",
                "llm_sport_category": str(cand.get("cat") or "general"),
                "description": str(cand.get("desc") or cand.get("q") or ""),
                "rules": str(cand.get("rules") or ""),
                "resolution_date": close_iso,
                "close_time": close_iso,
                "end_date": close_iso,
                "outcomes": outcomes,
            }
            if cand.get("market_type") is not None:
                details[mid]["market_type"] = cand["market_type"]
            if isinstance(cand.get("market_metadata"), Mapping):
                details[mid]["market_metadata"] = dict(cand["market_metadata"])
    return details


def default_call195_levels() -> tuple[dict[str, Any], ...]:
    """Return the five Call 195 writer comparison levels (Call 188 advisor included)."""
    return (
        {"label": f"{STRONGEST_MODEL}:max", "model": STRONGEST_MODEL, "effort": "max", "advisor_config": None},
        {"label": f"{STRONGEST_MODEL}:high", "model": STRONGEST_MODEL, "effort": "high", "advisor_config": None},
        {"label": CLAUDE_OPUS_MODEL, "model": CLAUDE_OPUS_MODEL, "effort": None, "advisor_config": None},
        {"label": CLAUDE_SONNET_MODEL, "model": CLAUDE_SONNET_MODEL, "effort": None, "advisor_config": None},
        {
            "label": f"{CLAUDE_SONNET_MODEL}+advisor",
            "model": CLAUDE_SONNET_MODEL,
            "effort": None,
            "advisor_config": {
                "model": STRONGEST_MODEL,
                "max_uses": 2,
                "max_tokens": 2048,
                "beta_header": "advisor-tool-2026-03-01",
            },
        },
    )


def run_levels_mode(
    pool: Mapping[str, Any],
    *,
    client: Any = None,
    judge_client: Any = None,
    levels: Optional[Sequence[Mapping[str, Any]]] = None,
    call_day: Optional[date] = None,
    max_calls_per_level: int = _DEFAULT_LEVELS_MAX_CALLS_PER_LEVEL,
    max_tokens_per_level: int = _DEFAULT_LEVELS_MAX_TOKENS_PER_LEVEL,
) -> tuple[int, dict[str, Any], str]:
    """Write one whole day per level on the public pool (no DB, unserved) and score with judge."""
    anth_client = client if client is not None else _build_anthropic_client()
    if anth_client is None:
        return 1, {}, _MISSING_EVAL_KEY_MSG

    candidates = [dict(c) for c in (pool.get("candidates") or ()) if isinstance(c, Mapping)]
    if not candidates:
        return 1, {}, "Saved public pool contains 0 candidates; cannot run levels eval."

    target_day_str = str(pool.get("target_day") or "").strip()
    target_day = (
        date.fromisoformat(target_day_str)
        if target_day_str
        else (datetime.now(timezone.utc).date() + timedelta(days=1))
    )
    today_date = call_day or datetime.now(timezone.utc).date()
    ref_time = datetime.combine(target_day - timedelta(days=1), datetime.min.time(), tzinfo=PT_TZ) + timedelta(hours=18)
    market_details = _public_pool_market_details(candidates, reference_time=ref_time)
    rubric = load_judge_rubric()
    level_specs = list(levels) if levels is not None else list(default_call195_levels())

    ledger_state = _enter_eval_run_ledger(LEVELS_RUN_STOP)

    try:
        # Lesson 524: prove one real judge answer parses cleanly within room before running level 1.
        preflight_judge = AnthropicCardJudgeClient(
            client=judge_client or anth_client,
            call_day=today_date,
            max_calls=1,
            max_tokens=max_tokens_per_level,
        )
        preflight_q = dict(list(rubric.questions.items())[:2])
        preflight_cand = candidates[0]
        preflight_card = {
            "kind": "side",
            "prompt": str(preflight_cand.get("q") or "Preflight market statement"),
            "short": str(preflight_cand.get("q") or "Preflight")[:48],
            "context": str(preflight_cand.get("desc") or preflight_cand.get("q") or "Preflight check."),
        }
        try:
            preflight_judge.judge_agreement(
                rubric.prompt,
                card=preflight_card,
                questions=preflight_q,
                markets=(),
                card_id=str(preflight_cand.get("id") or "preflight"),
                step="side",
                day=target_day.isoformat(),
            )
        except Exception as exc:
            fail_line = (
                f"eval_judge_preflight_failed mode=levels "
                f"stop_reason={type(exc).__name__} input_tokens=0 output_tokens=0"
            )
            return 1, {"mode": "levels", "preflight_failed": True, "calls": preflight_judge.calls}, fail_line
        if preflight_judge.last_truncated or not preflight_judge.last_parsed_ok:
            fail_line = (
                f"eval_judge_preflight_failed mode=levels "
                f"stop_reason={preflight_judge.last_stop_reason} "
                f"input_tokens={preflight_judge.last_input_tokens} "
                f"output_tokens={preflight_judge.last_output_tokens}"
            )
            return (
                1,
                {
                    "mode": "levels",
                    "preflight_failed": True,
                    "stop_reason": preflight_judge.last_stop_reason,
                    "input_tokens": preflight_judge.last_input_tokens,
                    "output_tokens": preflight_judge.last_output_tokens,
                    "calls": preflight_judge.calls,
                },
                fail_line,
            )

        rows: list[dict[str, Any]] = []
        lines: list[str] = []
        total_calls = preflight_judge.calls

        for spec in level_specs:
            label = str(spec["label"])
            model_name = str(spec["model"])
            effort_val = spec.get("effort")
            advisor_cfg = spec.get("advisor_config")
            t0 = time.monotonic()
            day_entry, metrics = asyncio.run(
                gw.write_guess_daily_day(
                    target_day=target_day,
                    candidates=candidates,
                    market_details=market_details,
                    played_fps=set(),
                    reference_time=ref_time,
                    client=anth_client,
                    second_look_client=judge_client or anth_client,
                    second_look_enabled=True,
                    max_calls=max_calls_per_level,
                    max_tokens=max_tokens_per_level,
                    max_cost_usd=gw.MAX_WRITER_COST_USD_PER_NIGHT,
                    today=today_date,
                    model_override=model_name,
                    effort_override=effort_val,
                    advisor_config=advisor_cfg,
                )
            )
            writer_elapsed = max(0.0, time.monotonic() - t0)
            level_calls = int(metrics.get("llm_calls") or 0) + int(metrics.get("second_look_calls") or 0)
            writer_in = int(metrics.get("writer_prompt_tokens") or 0)
            writer_out = int(metrics.get("writer_completion_tokens") or 0)
            second_look_in = int(metrics.get("second_look_prompt_tokens") or 0)
            second_look_out = int(metrics.get("second_look_completion_tokens") or 0)
            adv_in = int(metrics.get("advisor_input_tokens") or 0)
            adv_out = int(metrics.get("advisor_output_tokens") or 0)
            cut_off = bool(
                int(metrics.get("truncated_calls") or 0) > 0
                or "cut off" in str(metrics.get("stopped_reason") or "").lower()
            )
            question_rates: dict[str, dict[str, Any]] = {}
            judge_calls = 0
            judge_in = 0
            judge_out = 0
            if day_entry is not None:
                judge_adapter = AnthropicCardJudgeClient(
                    client=judge_client or anth_client,
                    call_day=today_date,
                    max_calls=30,
                    max_tokens=max_tokens_per_level,
                )
                scored = score_day(
                    day_entry,
                    judge_adapter,
                    day=target_day,
                    reference_time=ref_time,
                    market_details=market_details,
                    rubric=rubric,
                )
                judge_calls = judge_adapter.calls
                judge_in = judge_adapter.input_tokens
                judge_out = judge_adapter.output_tokens
                total_cards = max(1, len(scored.cards))
                for qid in rubric.questions:
                    pr = scored.pass_rates.get(qid) or {"yes": 0, "answered": 0, "percent": None}
                    question_rates[qid] = {
                        "yes": int(pr["yes"]),
                        "answered": int(pr["answered"]),
                        "total": total_cards,
                        "judged_share": round(int(pr["answered"]) / total_cards, 4),
                        "percent": round(float(pr["percent"]), 2) if pr["percent"] is not None else None,
                    }

            total_calls += level_calls + judge_calls
            row_elapsed = round(writer_elapsed, 3)
            notes_list = list(metrics.get("advisor_notes") or ())
            adv_model_name = (
                str(advisor_cfg.get("model") or STRONGEST_MODEL)
                if isinstance(advisor_cfg, Mapping)
                else ""
            )
            if advisor_cfg is not None and not notes_list and adv_model_name == STRONGEST_MODEL:
                notes_note = "encrypted (strongest-model advisor)"
                notes_token = "encrypted"
            elif advisor_cfg is not None:
                notes_note = None
                notes_token = str(len(notes_list))
            else:
                notes_note = None
                notes_token = None
            in_tok = writer_in + second_look_in + adv_in + judge_in
            out_tok = writer_out + second_look_out + adv_out + judge_out
            row = {
                "level": label,
                "model": model_name,
                "effort": effort_val,
                "complete": day_entry is not None,
                "cards_written": int(metrics.get("cards_written") or 0),
                "calls": level_calls + judge_calls,
                "writer_input_tokens": writer_in,
                "writer_output_tokens": writer_out,
                "second_look_input_tokens": second_look_in,
                "second_look_output_tokens": second_look_out,
                "advisor_input_tokens": adv_in,
                "advisor_output_tokens": adv_out,
                "judge_input_tokens": judge_in,
                "judge_output_tokens": judge_out,
                "input_tokens": in_tok,
                "output_tokens": out_tok,
                "seconds": row_elapsed,
                "cut_off": cut_off,
                "stopped_reason": metrics.get("stopped_reason"),
                "question_rates": question_rates,
                "advisor_notes": notes_list,
                "advisor_notes_note": notes_note,
            }
            rows.append(row)
            q_summary = " ".join(
                f"{qid}={qr['yes']}/{qr['answered']}(judged={qr['judged_share']*100:.0f}%)"
                for qid, qr in question_rates.items()
            )
            adv_notes_part = f" advisor_notes={notes_token}" if notes_token is not None else ""
            stopped_part = f" stopped_reason={metrics.get('stopped_reason') or 'none'}"
            lines.append(
                f"guess_eval_level level={label} complete={'yes' if row['complete'] else 'no'} "
                f"cards={row['cards_written']} calls={row['calls']} "
                f"writer_in={writer_in} writer_out={writer_out} "
                f"second_look_in={second_look_in} second_look_out={second_look_out} "
                f"advisor_in={adv_in} advisor_out={adv_out} "
                f"judge_in={judge_in} judge_out={judge_out} "
                f"seconds={row_elapsed:.3f} cut_off={'yes' if cut_off else 'no'}"
                + stopped_part
                + adv_notes_part
                + (f" {q_summary}" if q_summary else "")
            )

        if total_calls == 0:
            return 1, {"rows": rows}, "eval_levels calls=0 (failed closed)"

        completed_levels = sum(1 for r in rows if r.get("complete"))
        report = {
            "mode": "levels",
            "target_day": target_day.isoformat(),
            "pool_candidates": len(candidates),
            "total_calls": total_calls,
            "completed_levels": completed_levels,
            "rows": rows,
        }
        if completed_levels == 0:
            lines.append(f"eval_levels_none_completed completed=0 of {len(rows)}")
            return 1, report, "\n".join(lines)
        return 0, report, "\n".join(lines)
    finally:
        _exit_eval_run_ledger(ledger_state)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Off-prod /guess Daily eval runner (690: A / Call 195).")
    parser.add_argument("--mode", choices=("build-pool", "smoke", "agreement", "levels"), required=True)
    parser.add_argument("--api-base", default=DEFAULT_PUBLIC_API_BASE)
    parser.add_argument("--min-interval", type=float, default=DEFAULT_PUBLIC_POLL_INTERVAL_SECONDS)
    parser.add_argument("--pool", default="/tmp/evals-public-pool.json")
    parser.add_argument("--out", default="/tmp/evals-public-pool.json")
    parser.add_argument("--ratings", default="")
    parser.add_argument("--day", default="")
    parser.add_argument("--step", default="easy", choices=("easy", "medium", "hard"))
    args = parser.parse_args(argv)

    if args.mode == "build-pool":
        parsed_day = date.fromisoformat(args.day) if args.day else None
        pool = build_public_pool(
            base_url=args.api_base,
            min_interval_seconds=args.min_interval,
            target_day=parsed_day,
        )
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(pool, indent=2), encoding="utf-8")
        print(f"Saved public pool ({pool['candidate_count']} candidates) to {out_path}")
        return 0

    if args.mode == "agreement":
        ratings_file = Path(args.ratings) if args.ratings else None
        rc, report, output = run_agreement_mode(ratings_path=ratings_file)
        print(output)
        if args.out and report:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return rc

    pool_data = json.loads(Path(args.pool).read_text(encoding="utf-8"))
    if args.day:
        pool_data["target_day"] = args.day

    if args.mode == "levels":
        rc, report, output = run_levels_mode(pool_data)
        print(output)
        if args.out and report:
            out_path = Path(args.out)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
        return rc

    rc, _, output = run_smoke_mode(pool_data, step=args.step)
    print(output)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
