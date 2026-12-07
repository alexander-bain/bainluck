"""Off-production public-pool builder & Call 187 stage-smoke runner (Decision 690: A, lesson 524).

Reads ONLY public unauthenticated market endpoints (never production DB, never
admin routes, never production secrets) at <= 1 request per 9 seconds, saves the
pool as JSON (for Actions artifact upload), and runs ``--mode smoke`` using the
nightly writer's own ``_build_choose_messages`` / ``_build_writer_messages`` and
``complete_chat_detailed`` pipeline:
- Stage 1 (``choose``): full saved pool, ``CHOOSE_MAX_OUTPUT_TOKENS``, ``max``
  effort with at most 1 retry at ``high`` on empty cutoff.
- Stage 2 (``write``): ONE step only on its planned markets, step room from
  ``WRITER_STEP_MAX_OUTPUT_TOKENS``, at most 1 retry at ``high`` on empty cutoff.

Prints one ``guess_daily_writer_call`` line per call (never any cost or secret).
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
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
from app.services.llm_models import MODELS, _UNSET, resolve_model  # noqa: E402
from app.services.llm_request import (  # noqa: E402
    JobBudget,
    LLMCallRefused,
    MemoryBudgetLedger,
    complete_chat_detailed,
    set_ledger,
)
from app.utils import guess_daily_writer as gw  # noqa: E402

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
_FORBIDDEN_PATH_TOKENS = ("/admin", "/api/admin", "/internal", "/debug")
_SMOKE_DAILY_LEDGER_CAP_USD = 25.00
_SMOKE_INPUT_TOKEN_ALLOWANCE = 120_000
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


def _smoke_token_ceiling(target_step: str) -> int:
    """Bound smoke tokens to 2x choose + 2x single-step write rooms plus prompt headroom."""
    step_room = gw.WRITER_STEP_MAX_OUTPUT_TOKENS.get(target_step, gw.WRITER_MAX_OUTPUT_TOKENS)
    return gw.CHOOSE_MAX_OUTPUT_TOKENS * 2 + step_room * 2 + _SMOKE_INPUT_TOKEN_ALLOWANCE


def run_smoke_mode(
    pool: Mapping[str, Any],
    *,
    step: str = "easy",
    client: Any = None,
    call_day: Optional[date] = None,
) -> tuple[int, list[dict[str, Any]], str]:
    """Run real Stage-1 ``choose`` (full pool) and ONE Stage-2 ``write`` step through writer helpers."""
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
    budget = JobBudget(gw.MAX_WRITER_COST_USD_PER_NIGHT)

    prior_ledger = llm_request._ledger
    prior_budget_env = os.environ.get(llm_request.DAILY_BUDGET_ENV)
    set_ledger(MemoryBudgetLedger())
    if prior_budget_env is None:
        os.environ[llm_request.DAILY_BUDGET_ENV] = str(_SMOKE_DAILY_LEDGER_CAP_USD)
    rows: list[dict[str, Any]] = []
    lines: list[str] = []
    total_tokens = 0
    step_down_effort = False

    try:
        # Stage 1: real CHOOSE call on the entire saved pool (max effort, at most 1 retry at high).
        choose_msgs = gw._build_choose_messages(
            target_day=target_day,
            candidates=candidates,
            steps=step_cycle,
            per_step_count=7,
        )
        choose_model = resolve_model("guess_daily_writer", today=today_date)
        plan_by_step: dict[str, list[dict[str, Any]]] = {}

        for effort_choice in ("max", "high"):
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
            if truncated and effort_choice == "max":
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

        # Stage 2: real WRITE call for ONE step on its planned markets (at most 1 retry at high).
        write_msgs = gw._build_writer_messages(
            target_day=target_day,
            target_step=chosen_step,
            needed_count=7,
            candidates=step_candidates,
            planned_cards=step_plan_entries,
        )
        write_model = resolve_model("guess_daily_writer", today=today_date)
        write_efforts = ("high",) if step_down_effort else ("max", "high")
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
            if extracted_cards or not truncated or effort_choice == "high":
                break
        return 0, rows, "\n".join(lines)
    finally:
        if prior_budget_env is None:
            os.environ.pop(llm_request.DAILY_BUDGET_ENV, None)
        set_ledger(prior_ledger)


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Off-prod /guess Daily public-pool & stage-smoke runner (690: A).")
    parser.add_argument("--mode", choices=("build-pool", "smoke"), required=True)
    parser.add_argument("--api-base", default=DEFAULT_PUBLIC_API_BASE)
    parser.add_argument("--min-interval", type=float, default=DEFAULT_PUBLIC_POLL_INTERVAL_SECONDS)
    parser.add_argument("--pool", default="/tmp/evals-public-pool.json")
    parser.add_argument("--out", default="/tmp/evals-public-pool.json")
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

    pool_data = json.loads(Path(args.pool).read_text(encoding="utf-8"))
    if args.day:
        pool_data["target_day"] = args.day
    rc, _, output = run_smoke_mode(pool_data, step=args.step)
    print(output)
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
