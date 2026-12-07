"""Off-production public-pool builder + smoke/levels runner for /guess Daily evals (#14971, Decision 690: A).

Reads ONLY public unauthenticated market endpoints (never production DB, never
admin routes, never production secrets) at <= 1 request per 9 seconds, saves the
pool as JSON (for Actions artifact upload), and runs either:
- ``--mode smoke`` (lesson 524 first job): one small real call of Stage 1
  (`choose`) and Stage 2 (`write`) printing only stop_reason, output_tokens,
  answer_chars, and seconds.
- ``--mode levels``: runs requested writer levels on the saved public pool and
  formats a Markdown summary table (never printing any API key or secret).
"""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
import importlib.util
import json
import os
from pathlib import Path
import sys
import time
from typing import Any, Callable, Mapping, Optional, Sequence
from urllib.parse import urlparse

import httpx

REPO_ROOT = Path(__file__).resolve().parents[3]
_LLM_MODELS_PATH = REPO_ROOT / "backend" / "app" / "services" / "llm_models.py"
_spec = importlib.util.spec_from_file_location("eval_llm_models", _LLM_MODELS_PATH)
assert _spec is not None and _spec.loader is not None
_llm_models = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _llm_models
_spec.loader.exec_module(_llm_models)

CLAUDE_OPUS_MODEL = _llm_models.CLAUDE_OPUS_MODEL
CLAUDE_SONNET_MODEL = _llm_models.CLAUDE_SONNET_MODEL
MODELS = _llm_models.MODELS
STRONGEST_MODEL = _llm_models.STRONGEST_MODEL
estimate_cost_usd = _llm_models.estimate_cost_usd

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
SMOKE_MAX_OUTPUT_TOKENS = 1024
_FORBIDDEN_PATH_TOKENS = ("/admin", "/api/admin", "/internal", "/debug")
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
    """Convert one public `/api/futures/browse` item into a candidate dict."""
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


def _default_smoke_slice(candidates: Sequence[Mapping[str, Any]], max_items: int = 9) -> list[dict[str, Any]]:
    by_topic: dict[str, list[dict[str, Any]]] = {"Sports": [], "Stars": [], "Odd stuff": []}
    for cand in candidates:
        topic = str(cand.get("t") or "Odd stuff")
        bucket = by_topic.setdefault(topic, [])
        if len(bucket) < 3:
            bucket.append(dict(cand))
    sliced: list[dict[str, Any]] = []
    for topic in ("Sports", "Stars", "Odd stuff"):
        sliced.extend(by_topic.get(topic, []))
    if len(sliced) < max_items:
        used = {int(c["id"]) for c in sliced if isinstance(c.get("id"), int)}
        for cand in candidates:
            if cand.get("id") not in used:
                sliced.append(dict(cand))
            if len(sliced) >= max_items:
                break
    return sliced[:max_items]


def _extract_response_metrics(resp: Any, elapsed_s: float, stage: str, model_id: str) -> dict[str, Any]:
    usage = getattr(resp, "usage", None)
    input_tokens = int(getattr(usage, "input_tokens", 0) or 0)
    output_tokens = int(getattr(usage, "output_tokens", 0) or 0)
    blocks = getattr(resp, "content", None) or []
    answer_parts: list[str] = []
    for block in blocks:
        if getattr(block, "type", None) == "text":
            answer_parts.append(str(getattr(block, "text", "") or ""))
    answer_text = "".join(answer_parts).strip()
    stop_reason = str(getattr(resp, "stop_reason", "") or "unknown")
    cost = estimate_cost_usd(model_id, usage)
    return {
        "stage": stage,
        "model": model_id,
        "stop_reason": stop_reason,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "answer_chars": len(answer_text),
        "seconds": round(elapsed_s, 3),
        "cost_usd": round(cost, 4) if cost is not None else None,
    }


def _build_anthropic_client(api_key: str) -> Any:
    import anthropic

    return anthropic.Anthropic(api_key=api_key, timeout=180.0, max_retries=0)


def _smoke_stage_request(
    client: Any,
    *,
    model_id: str,
    effort: Optional[str],
    system_prompt: str,
    user_payload: Mapping[str, Any],
    max_tokens: int = SMOKE_MAX_OUTPUT_TOKENS,
) -> Any:
    kwargs: dict[str, Any] = {
        "model": model_id,
        "max_tokens": int(max_tokens),
        "system": system_prompt,
        "messages": [
            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=True, separators=(",", ":"))}
        ],
    }
    if effort:
        kwargs["output_config"] = {"effort": effort}
    return client.messages.create(**kwargs)


def run_smoke_mode(
    pool: Mapping[str, Any],
    *,
    api_key: Optional[str] = None,
    client: Any = None,
    max_tokens: int = SMOKE_MAX_OUTPUT_TOKENS,
) -> tuple[int, list[dict[str, Any]], str]:
    """Run one small real call of Stage 1 (`choose`) and Stage 2 (`write`) per lesson 524."""
    resolved_key = (os.getenv(EVALS_ANTHROPIC_API_KEY_ENV, "") if api_key is None else api_key).strip()
    if client is None and not resolved_key:
        line = f"{EVALS_ANTHROPIC_API_KEY_ENV} is not set; skipping live eval smoke calls."
        return 0, [], line

    anth_client = client if client is not None else _build_anthropic_client(resolved_key)
    candidates = _default_smoke_slice(pool.get("candidates") or [])
    if not candidates:
        return 1, [], "Saved public pool contains 0 candidates; cannot run smoke stage calls."

    target_day = str(pool.get("target_day") or "")
    model_id = STRONGEST_MODEL
    spec = MODELS.get(model_id)
    effort = spec.effort if spec and spec.effort else None

    t0 = time.monotonic()
    choose_resp = _smoke_stage_request(
        anth_client,
        model_id=model_id,
        effort=effort,
        system_prompt='Return compact JSON ONLY: {"easy":[{"market_ids":[...]}]}. Select 2 easy markets.',
        user_payload={"target_day": target_day, "candidates": candidates},
        max_tokens=max_tokens,
    )
    choose_metrics = _extract_response_metrics(
        choose_resp, time.monotonic() - t0, "choose", model_id
    )

    write_slice = candidates[:2]
    t1 = time.monotonic()
    write_resp = _smoke_stage_request(
        anth_client,
        model_id=model_id,
        effort=effort,
        system_prompt='Return compact JSON ONLY: {"cards":[...]}. Write 1 easy card grounded in the candidates.',
        user_payload={"target_day": target_day, "step": "easy", "candidates": write_slice},
        max_tokens=max_tokens,
    )
    write_metrics = _extract_response_metrics(
        write_resp, time.monotonic() - t1, "write", model_id
    )

    rows = [choose_metrics, write_metrics]
    lines = [
        f"stage={r['stage']} stop_reason={r['stop_reason']} "
        f"output_tokens={r['output_tokens']} answer_chars={r['answer_chars']} seconds={r['seconds']}"
        for r in rows
    ]
    return 0, rows, "\n".join(lines)


def resolve_eval_levels(levels_csv: str) -> list[dict[str, Any]]:
    """Map level names onto Anthropic model specs without hardcoding literal IDs outside llm_models."""
    catalog: dict[str, tuple[str, Optional[str]]] = {
        "level1": (STRONGEST_MODEL, "max"),
        "strongest": (STRONGEST_MODEL, "max"),
        "level2": (CLAUDE_OPUS_MODEL, None),
        "opus": (CLAUDE_OPUS_MODEL, None),
        "level3": (CLAUDE_SONNET_MODEL, None),
        "sonnet": (CLAUDE_SONNET_MODEL, None),
    }
    resolved: list[dict[str, Any]] = []
    for raw in levels_csv.split(","):
        key = raw.strip().lower()
        if not key:
            continue
        model_id, effort = catalog.get(key, (CLAUDE_SONNET_MODEL, None))
        resolved.append({"level": key, "model": model_id, "effort": effort})
    return resolved or [{"level": "level1", "model": STRONGEST_MODEL, "effort": "max"}]


def run_levels_mode(
    pool: Mapping[str, Any],
    *,
    levels_csv: str = "level1,level2",
    cards_limit: int = 15,
    api_key: Optional[str] = None,
    client: Any = None,
) -> tuple[int, list[dict[str, Any]], str]:
    """Evaluate requested writer levels against the saved public pool and format a Markdown table."""
    resolved_key = (os.getenv(EVALS_ANTHROPIC_API_KEY_ENV, "") if api_key is None else api_key).strip()
    if client is None and not resolved_key:
        line = f"{EVALS_ANTHROPIC_API_KEY_ENV} is not set; skipping live levels eval run."
        return 0, [], line

    anth_client = client if client is not None else _build_anthropic_client(resolved_key)
    candidates = list(pool.get("candidates") or [])[: max(3, int(cards_limit))]
    if not candidates:
        return 1, [], "Saved public pool contains 0 candidates; cannot run levels eval."

    target_day = str(pool.get("target_day") or "")
    results: list[dict[str, Any]] = []
    for cfg in resolve_eval_levels(levels_csv):
        t0 = time.monotonic()
        resp = _smoke_stage_request(
            anth_client,
            model_id=cfg["model"],
            effort=cfg["effort"],
            system_prompt=(
                'Return compact JSON ONLY: {"cards":[...]}. '
                f"Write up to {int(cards_limit)} grounded Daily cards from candidates."
            ),
            user_payload={"target_day": target_day, "cards_requested": int(cards_limit), "candidates": candidates},
            max_tokens=4096,
        )
        m = _extract_response_metrics(resp, time.monotonic() - t0, "levels", cfg["model"])
        m["level"] = cfg["level"]
        results.append(m)

    header = "| Level | Model | Stop Reason | Output Tokens | Answer Chars | Seconds | Cost USD |"
    sep = "| --- | --- | --- | ---: | ---: | ---: | ---: |"
    rows_md = [
        f"| {r['level']} | {r['model']} | {r['stop_reason']} | {r['output_tokens']} | "
        f"{r['answer_chars']} | {r['seconds']} | {r['cost_usd'] if r['cost_usd'] is not None else '-'} |"
        for r in results
    ]
    return 0, results, "\n".join([header, sep, *rows_md])


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Off-prod /guess Daily public-pool eval runner (690: A).")
    parser.add_argument("--mode", choices=("build-pool", "smoke", "levels"), required=True)
    parser.add_argument("--api-base", default=DEFAULT_PUBLIC_API_BASE)
    parser.add_argument("--min-interval", type=float, default=DEFAULT_PUBLIC_POLL_INTERVAL_SECONDS)
    parser.add_argument("--pool", default="/tmp/evals-public-pool.json")
    parser.add_argument("--out", default="/tmp/evals-public-pool.json")
    parser.add_argument("--day", default="")
    parser.add_argument("--levels", default="level1,level2")
    parser.add_argument("--cards", type=int, default=15)
    parser.add_argument("--out-table", default="")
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

    if args.mode == "smoke":
        rc, _, output = run_smoke_mode(pool_data)
        print(output)
        return rc

    rc, _, table = run_levels_mode(pool_data, levels_csv=args.levels, cards_limit=args.cards)
    print(table)
    if args.out_table and table:
        Path(args.out_table).write_text(table + "\n", encoding="utf-8")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
