#!/usr/bin/env python3
"""Call 383 Part 2 (#15876): Build and score the blind 40-pair Discover card-lines set.

Fetches 40 live public Discover feed markets (read-only public GETs), runs the
strong model (`discover_card_lines` -> `STRONGEST_MODEL`) ONCE per market under
`llm_request.complete_chat_detailed`, verifies every written `name_line` with
`written_title_preserves_market_facts`, shuffles 40 pairs (80 cards, gap >= 12)
with opaque keys (`cl2l-001` .. `cl2l-080`), writes:

- Public blind batch JSON: `backend/data/guess/discover_card_lines_eval_batch.json`
- Private key map (never committed): `<dev_dir>/card-lines-eval/card-lines-383-run.json`
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import time
import urllib.request
from typing import Any

import anthropic

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services import llm_request  # noqa: E402
from app.services.llm_request import JobBudget, MemoryBudgetLedger, complete_chat_detailed  # noqa: E402
from app.utils.agent_origin import tagged  # noqa: E402
from app.utils.card_lines_writer import (  # noqa: E402
    BATCH_CARD_LINES_PAIR,
    build_blind_card_lines_batch,
    build_card_lines_prompt,
    normalize_today_second_line,
    parse_card_lines_response,
    validate_card_lines,
)
from app.utils.guess_rodeo_bank import (  # noqa: E402
    RODEO_WRITER_MAX_OUTPUT_TOKENS,
    _extract_response_text,
)

DEFAULT_API_BASE = "https://api.bainluck.com"
DEFAULT_PUBLIC_BATCH_PATH = BACKEND_ROOT / "data" / "guess" / "discover_card_lines_eval_batch.json"
DEFAULT_PRIVATE_DIR = Path.home() / "bainluck-dev" / "card-lines-eval"


def _load_dotenv_if_needed() -> None:
    if os.environ.get("ANTHROPIC_API_KEY"):
        return
    env_path = BACKEND_ROOT / ".env"
    if not env_path.exists():
        env_path = Path("/Users/bain/bainluck/backend/.env")
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def fetch_public_feed_markets(api_base: str, *, need_count: int) -> list[dict[str, Any]]:
    """Fetch eligible open futures cards from public Discover feed (<= 3 GETs)."""
    selected: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for offset in (0, 80, 160):
        url = f"{api_base.rstrip('/')}/api/feed?limit=80&offset={offset}"
        req = urllib.request.Request(url, headers=tagged(url, {"User-Agent": "bainluck-eval/1.0"}))
        with urllib.request.urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        items = payload.get("items") or []
        if not items:
            break
        for it in items:
            if it.get("type") != "futures":
                continue
            data = it.get("data") or {}
            mid = data.get("id")
            if mid is None or int(mid) in seen_ids:
                continue
            if str(data.get("status") or "").lower() != "open":
                continue
            if data.get("field_price_coverage_incomplete"):
                continue
            if not (data.get("top_outcomes") or []):
                continue
            name = str(data.get("name") or "").strip()
            if not name or "..." in name:
                continue
            seen_ids.add(int(mid))
            selected.append(it)
            if len(selected) >= need_count:
                return selected
        if len(selected) >= need_count:
            break
    return selected


def _generate_one_market(
    feed_item: dict[str, Any],
    *,
    client: anthropic.Anthropic,
    budget: JobBudget,
) -> dict[str, Any]:
    data = feed_item.get("data") or {}
    mid = int(data["id"])
    source_title = str(data.get("name") or "").strip()
    today_second = normalize_today_second_line(
        market_name=source_title,
        headline=feed_item.get("headline"),
        context_summary=feed_item.get("context_summary"),
        reason=feed_item.get("reason"),
    )
    prompt = build_card_lines_prompt(feed_item)
    t0 = time.monotonic()
    chat_res = complete_chat_detailed(
        "discover_card_lines",
        client,
        messages=[{"role": "user", "content": prompt}],
        max_output_tokens=RODEO_WRITER_MAX_OUTPUT_TOKENS,
        temperature=0.1,
        job_budget=budget,
        max_retries=1,
    )
    dt = time.monotonic() - t0
    raw = _extract_response_text(chat_res.response) or "{}"
    name_line, second_line = parse_card_lines_response(raw)
    faults = validate_card_lines(
        source_title=source_title,
        name_line=name_line,
        second_line=second_line,
    )
    return {
        "market_id": mid,
        "source_title": source_title,
        "feed_item": feed_item,
        "today": {"name_line": source_title, "second_line": today_second},
        "writer": {"name_line": name_line, "second_line": second_line},
        "truth_faults": faults,
        "elapsed_s": round(dt, 2),
        "cost_usd": chat_res.cost_usd,
        "model": chat_res.model,
    }


def cmd_generate(args: argparse.Namespace) -> int:
    _load_dotenv_if_needed()
    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ANTHROPIC_API_KEY missing from environment")

    llm_request.set_ledger(MemoryBudgetLedger())
    client = anthropic.Anthropic(api_key=api_key, max_retries=0)
    budget = JobBudget(limit_usd=float(args.budget_usd))

    priv_dir = Path(args.private_dir)
    priv_dir.mkdir(parents=True, exist_ok=True)
    raw_log_path = priv_dir / "raw-responses-383.jsonl"

    pool = fetch_public_feed_markets(args.api_base, need_count=int(args.limit) + 25)
    if len(pool) < int(args.limit):
        raise RuntimeError(f"Only found {len(pool)} eligible feed markets, need {args.limit}")

    valid_pairs: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []
    total_cost = 0.0
    next_idx = int(args.limit)

    with raw_log_path.open("w", encoding="utf-8") as log_f:
        batch_slice = pool[: int(args.limit)]
        while batch_slice and len(valid_pairs) < int(args.limit):
            with ThreadPoolExecutor(max_workers=int(args.workers)) as pool_exec:
                futures = [pool_exec.submit(_generate_one_market, item, client=client, budget=budget) for item in batch_slice]
                for fut in as_completed(futures):
                    try:
                        rec = fut.result()
                    except Exception as exc:
                        err = {"error": f"{type(exc).__name__}:{str(exc)[:120]}"}
                        rejected.append(err)
                        log_f.write(json.dumps(err) + "\n")
                        log_f.flush()
                        continue
                    log_f.write(json.dumps({k: v for k, v in rec.items() if k != "feed_item"}) + "\n")
                    log_f.flush()
                    if rec.get("cost_usd"):
                        total_cost += float(rec["cost_usd"])
                    if rec["truth_faults"]:
                        rejected.append(
                            {
                                "market_id": rec["market_id"],
                                "faults": rec["truth_faults"],
                                "written_name": rec["writer"]["name_line"],
                                "written_second": rec["writer"]["second_line"],
                            }
                        )
                    else:
                        valid_pairs.append(rec)
            still_need = int(args.limit) - len(valid_pairs)
            batch_slice = pool[next_idx : next_idx + still_need] if still_need > 0 else []
            next_idx += len(batch_slice)

    if len(valid_pairs) < int(args.limit):
        raise RuntimeError(
            f"Only {len(valid_pairs)}/{args.limit} pairs cleared truth guard (rejected={len(rejected)})"
        )
    chosen = sorted(valid_pairs, key=lambda r: r["market_id"])[: int(args.limit)]

    public_items, key_map, seed = build_blind_card_lines_batch(chosen, seed=args.seed, min_pair_gap=12)
    out_batch = Path(args.out_batch)
    out_batch.parent.mkdir(parents=True, exist_ok=True)
    out_batch.write_text(
        json.dumps({"batch_id": BATCH_CARD_LINES_PAIR, "items": public_items}, indent=2) + "\n",
        encoding="utf-8",
    )

    priv_dir = Path(args.private_dir)
    priv_dir.mkdir(parents=True, exist_ok=True)
    priv_path = priv_dir / "card-lines-383-run.json"
    priv_path.write_text(
        json.dumps(
            {
                "created_at": datetime.now(timezone.utc).isoformat(),
                "batch_id": BATCH_CARD_LINES_PAIR,
                "seed": seed,
                "pair_count": len(chosen),
                "item_count": len(public_items),
                "total_cost_usd": round(total_cost, 4),
                "rejected_count": len(rejected),
                "rejected": rejected,
                "key_map": key_map,
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(
        f"wrote {len(chosen)} pairs ({len(public_items)} cards) -> {out_batch} "
        f"| rejected={len(rejected)} | cost=${total_cost:.4f} | private_map={priv_path}"
    )
    return 0


def grade_ladder_points(grade: str) -> int | None:
    norm = str(grade or "").strip().lower()
    mapping = {
        "shareable": 3,
        "keep": 3,
        "interesting": 2,
        "fix": 2,
        "dull": 1,
        "neither": 0,
        "drop": 0,
    }
    return mapping.get(norm)


def score_pairs_against_map(
    grades: list[dict[str, Any]],
    key_map: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Compare today vs writer using owner grades (`shareable=3, interesting=2, dull=1, neither=0`)."""
    by_variant: dict[str, list[int]] = {"today": [], "writer": []}
    by_market: dict[int, dict[str, int]] = {}
    for g in grades:
        k = str(g.get("item_key") or "")
        info = key_map.get(k)
        pts = grade_ladder_points(str(g.get("grade") or ""))
        if not info or pts is None:
            continue
        variant = str(info["variant"])
        mid = int(info["market_id"])
        by_variant.setdefault(variant, []).append(pts)
        by_market.setdefault(mid, {})[variant] = pts
    wins = {"writer": 0, "today": 0, "tie": 0}
    for pair in by_market.values():
        if "writer" in pair and "today" in pair:
            if pair["writer"] > pair["today"]:
                wins["writer"] += 1
            elif pair["today"] > pair["writer"]:
                wins["today"] += 1
            else:
                wins["tie"] += 1
    return {
        "today_avg": round(sum(by_variant["today"]) / len(by_variant["today"]), 3) if by_variant["today"] else None,
        "writer_avg": round(sum(by_variant["writer"]) / len(by_variant["writer"]), 3) if by_variant["writer"] else None,
        "pairs_compared": wins["writer"] + wins["today"] + wins["tie"],
        "wins": wins,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Call 383 Part 2 blind 40-pair card-lines generator")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_gen = sub.add_parser("generate")
    p_gen.add_argument("--api-base", default=DEFAULT_API_BASE)
    p_gen.add_argument("--limit", type=int, default=40)
    p_gen.add_argument("--workers", type=int, default=4)
    p_gen.add_argument("--seed", type=int, default=None)
    p_gen.add_argument("--budget-usd", type=float, default=15.0)
    p_gen.add_argument("--out-batch", default=str(DEFAULT_PUBLIC_BATCH_PATH))
    p_gen.add_argument("--private-dir", default=str(DEFAULT_PRIVATE_DIR))
    args = parser.parse_args(argv)
    if args.cmd == "generate":
        return cmd_generate(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
