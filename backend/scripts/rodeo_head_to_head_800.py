#!/usr/bin/env python3
"""Call 359 Item 4 (Decisions 800: A / 801: B): Blind Rodeo Writer Head-to-Head Harness.

Compares the production Rodeo writer (`guess_rodeo_writer` / `claude-fable-5-2`) against
the challenger (`gpt-6.3-astra`) on the exact same >=60 fresh eligible candidates:
- Keeps the OpenAI client strictly inside this eval script (never `backend/app/`).
- Mutates nothing in production or `guess_rodeo_cards`.
- Validates both outputs identically through `guess_rodeo_rules`.
- Writes ONE shuffled, blind keep/fix/drop batch (`backend/data/guess/rodeo_h2h_eval_batch.json`)
  using opaque keys (`rh2h-001`, ...), and keeps the key -> writer map strictly local.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import random
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import anthropic
from openai import OpenAI

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_ROOT.parent
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.llm_models import chat_request_kwargs, estimate_cost_usd  # noqa: E402
from app.services.llm_request import _anthropic_payload  # noqa: E402
from app.utils.guess_rodeo_bank import (  # noqa: E402
    RODEO_WRITER_CALL_TIMEOUT_S,
    RODEO_WRITER_MAX_OUTPUT_TOKENS,
    _build_writer_prompt,
    _extract_response_text,
    _handed_inputs_for_market,
    _parse_writer_proposal,
)
from app.utils.guess_rodeo_rules import (  # noqa: E402
    ground_rodeo_sub,
    machine_sub_faults,
    rodeo_sub_label_faults,
    statement_faults,
    statement_market_faults,
)
from app.utils.owner_card_ratings import is_owner_rated_statement  # noqa: E402

DEFAULT_CANDIDATES_PATH = Path("/Users/bain/bainluck-dev/rodeo-h2h/candidates_verified_live.json")
DEFAULT_OUT_DIR = Path("/Users/bain/bainluck-dev/rodeo-h2h")
DEFAULT_PUBLIC_BATCH_PATH = BACKEND_ROOT / "data" / "guess" / "rodeo_h2h_eval_batch.json"

CHALLENGER_MODEL = "gpt-6.3-astra"
# Conservative upper-bound local pricing estimate for budget guard (USD per 1M tokens)
ASTRA_INPUT_USD_PER_M = 10.0
ASTRA_OUTPUT_USD_PER_M = 40.0

# One-pass instruction refinement tuned on 6 synthetic test cases (M1..M6) only.
CHALLENGER_SYSTEM_PROMPT = (
    "You write crisp /guess Rodeo cards for casual fans.\n"
    "Rules for `sub`:\n"
    "- Write natural casual-fan English, never legal/rulebook phrasing like 'resolves to Yes', "
    "'determines the winner', or 'the nomination must be formal'.\n"
    "- When Description is 'none', do NOT invent facts or dates from memory: state only the scope "
    "from the handed Market, Outcome, Field size, and Resolution date, citing those exact keys in `sub_sources`.\n"
    "- For cumulative deadline rungs ('by <date>' ladders), state explicitly that reaching the milestone "
    "on or before the deadline counts, never 'on <date>' alone.\n"
    "- Always return valid JSON matching the exact requested keys."
)

WHAT_TO_CHECK = "Would you want to guess this? Is it clear on one read? Is the reveal line fair and fun?"


def _load_env_file(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw in env_path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def _parse_iso_dt(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _build_market_ns(cand: dict[str, Any]) -> SimpleNamespace:
    return SimpleNamespace(
        id=int(cand["market_id"]),
        name=str(cand["name"]),
        description=str(cand.get("description") or ""),
        market_metadata={},
        resolution_date=_parse_iso_dt(cand.get("resolution_date")),
        source=str(cand.get("source") or ""),
        external_id=str(cand.get("venue_id") or ""),
        group_type="future",
        event_id=None,
    )


def _validate_proposal(
    *,
    raw_text: str,
    market: Any,
    outcome_name: str,
    outcomes_count: int,
    is_cum_ladder: bool,
) -> dict[str, Any]:
    try:
        card_prompt, card_sub, sub_sources, is_skip, skip_reason = _parse_writer_proposal(raw_text)
    except Exception as exc:
        return {"status": "rejected", "faults": [f"parse_error:{type(exc).__name__}"]}

    if is_skip:
        return {"status": "skipped", "skip_reason": skip_reason or "writer_skipped"}

    handed_inputs = _handed_inputs_for_market(
        market=market,
        outcome_name=outcome_name,
        event=None,
        outcomes_count=outcomes_count,
    )
    raw_sub = card_sub
    if not rodeo_sub_label_faults(card_sub):
        grounded_sub = ground_rodeo_sub(card_sub, sub_sources=sub_sources, handed_inputs=handed_inputs)
    else:
        grounded_sub = ""

    sub_faults = machine_sub_faults(grounded_sub)
    if raw_sub.strip() and not grounded_sub.strip():
        sub_faults = ["ungrounded_sub", *[f for f in sub_faults if f != "empty_sub"]]

    faults = (
        statement_faults(
            card_prompt,
            grounded_sub,
            market_name=market.name,
            outcome_name=outcome_name,
        )
        + statement_market_faults(
            card_prompt,
            market_name=market.name,
            outcome_name=outcome_name,
            resolution_date=getattr(market, "resolution_date", None),
            event_commence_time=None,
            edition_year=None,
            is_cumulative_date_ladder=is_cum_ladder,
        )
        + list(sub_faults)
    )
    if faults:
        return {
            "status": "rejected",
            "faults": faults,
            "prompt": card_prompt,
            "sub": grounded_sub or raw_sub,
        }
    if is_owner_rated_statement(card_prompt):
        return {"status": "rejected", "faults": ["already_owner_rated"], "prompt": card_prompt, "sub": grounded_sub}

    return {
        "status": "written",
        "prompt": card_prompt,
        "sub": grounded_sub,
        "sub_sources": sub_sources,
    }


def _run_current_writer(
    *,
    anth_client: anthropic.Anthropic,
    prompt_text: str,
    now: datetime,
) -> tuple[str, float, int, int, float]:
    t0 = time.monotonic()
    req = chat_request_kwargs(
        "guess_rodeo_writer",
        max_output_tokens=RODEO_WRITER_MAX_OUTPUT_TOKENS,
        temperature=0.1,
        today=now.date(),
    )
    payload = _anthropic_payload(
        req,
        [{"role": "user", "content": prompt_text}],
        {"response_format": {"type": "json_object"}},
    )
    resp = anth_client.messages.create(**payload)
    dt = time.monotonic() - t0
    in_tok = int(getattr(resp.usage, "input_tokens", 0) or 0)
    out_tok = int(getattr(resp.usage, "output_tokens", 0) or 0)
    cost = estimate_cost_usd(req["model"], getattr(resp, "usage", None))
    if cost is None:
        cost = (in_tok * 8.0 + out_tok * 40.0) / 1_000_000.0
    return _extract_response_text(resp) or "{}", dt, in_tok, out_tok, float(cost)


def _run_challenger(
    *,
    oai_client: OpenAI,
    prompt_text: str,
) -> tuple[str, float, int, int, float]:
    t0 = time.monotonic()
    resp = oai_client.chat.completions.create(
        model=CHALLENGER_MODEL,
        messages=[
            {"role": "system", "content": CHALLENGER_SYSTEM_PROMPT},
            {"role": "user", "content": prompt_text},
        ],
        response_format={"type": "json_object"},
        max_completion_tokens=2048,
    )
    dt = time.monotonic() - t0
    usage = getattr(resp, "usage", None)
    in_tok = int(getattr(usage, "prompt_tokens", 0) or 0)
    out_tok = int(getattr(usage, "completion_tokens", 0) or 0)
    cost = (in_tok * ASTRA_INPUT_USD_PER_M + out_tok * ASTRA_OUTPUT_USD_PER_M) / 1_000_000.0
    content = (resp.choices[0].message.content if resp.choices else "") or "{}"
    return content, dt, in_tok, out_tok, float(cost)


def cmd_run(args: argparse.Namespace) -> None:
    _load_env_file(Path("/Users/bain/bainluck/backend/.env"))
    _load_env_file(REPO_ROOT / "backend" / ".env")

    candidates = json.loads(Path(args.candidates).read_text(encoding="utf-8"))
    if args.limit:
        candidates = candidates[: args.limit]
    if len(candidates) < 60:
        raise SystemExit(f"Need >=60 fresh candidates (Call 359); got {len(candidates)}")

    anth_key = (os.getenv("ANTHROPIC_API_KEY") or "").strip()
    oai_key = (os.getenv("OPENAI_API_KEY") or "").strip()
    if not anth_key or not oai_key:
        raise SystemExit("Missing ANTHROPIC_API_KEY or OPENAI_API_KEY")

    anth_client = anthropic.Anthropic(
        api_key=anth_key,
        timeout=float(RODEO_WRITER_CALL_TIMEOUT_S),
        max_retries=0,
    )
    oai_client = OpenAI(api_key=oai_key, timeout=float(RODEO_WRITER_CALL_TIMEOUT_S))
    now = datetime.now(timezone.utc)

    reuse_challenger: dict[int, dict[str, Any]] = {}
    if args.reuse_challenger:
        prev = json.loads(Path(args.reuse_challenger).read_text(encoding="utf-8"))
        for r in prev.get("results") or ():
            ch = (r.get("writers") or {}).get("challenger")
            if ch and ch.get("status") in ("written", "skipped", "rejected"):
                reuse_challenger[int(r["candidate"]["market_id"])] = ch

    spend_lock = threading.Lock()
    total_spend_usd = 0.0
    max_usd = float(args.max_usd)

    def _eval_one(cand: dict[str, Any]) -> dict[str, Any]:
        nonlocal total_spend_usd
        mkt = _build_market_ns(cand)
        oname = str(cand["outcome_name"])
        topic = str(cand["topic"])
        tags = {"subtopic": str(cand.get("llm_sport_category") or topic).lower()}
        ocount = int(cand.get("outcome_count") or 2)
        is_cum = False
        prompt_text = _build_writer_prompt(
            market=mkt,
            outcome_name=oname,
            topic=topic,
            tags=tags,
            now=now,
            event=None,
            is_cum_ladder=is_cum,
            outcomes_count=ocount,
            feedback_summary="",
        )

        with spend_lock:
            if total_spend_usd >= max_usd:
                return {"market_id": cand["market_id"], "aborted_budget": True}

        writers_out: dict[str, Any] = {}
        mid_key = int(cand["market_id"])
        for writer_key in ("current", "challenger"):
            if writer_key == "challenger" and mid_key in reuse_challenger:
                writers_out["challenger"] = reuse_challenger[mid_key]
                continue
            try:
                if writer_key == "current":
                    txt, dt, in_tok, out_tok, cost = _run_current_writer(
                        anth_client=anth_client, prompt_text=prompt_text, now=now
                    )
                else:
                    txt, dt, in_tok, out_tok, cost = _run_challenger(
                        oai_client=oai_client, prompt_text=prompt_text
                    )
                with spend_lock:
                    total_spend_usd += cost
                parsed = _validate_proposal(
                    raw_text=txt,
                    market=mkt,
                    outcome_name=oname,
                    outcomes_count=ocount,
                    is_cum_ladder=is_cum,
                )
                writers_out[writer_key] = {
                    **parsed,
                    "latency_s": round(dt, 3),
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "est_cost_usd": round(cost, 6),
                }
            except Exception as exc:
                writers_out[writer_key] = {
                    "status": "error",
                    "error": f"{type(exc).__name__}: {exc}"[:200],
                    "latency_s": 0.0,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "est_cost_usd": 0.0,
                }
        return {"candidate": cand, "writers": writers_out}

    results: list[dict[str, Any]] = []
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    with ThreadPoolExecutor(max_workers=int(args.workers)) as pool:
        futs = [pool.submit(_eval_one, c) for c in candidates]
        for idx, fut in enumerate(as_completed(futs), start=1):
            row = fut.result()
            if row.get("aborted_budget"):
                print(f"[BUDGET STOP] hit --max-usd={max_usd:.2f} at candidate {idx}/{len(candidates)}", flush=True)
                continue
            results.append(row)
            if idx % 10 == 0 or idx == len(candidates):
                with spend_lock:
                    cur_spend = total_spend_usd
                print(f"progress {idx}/{len(candidates)} est_spend=${cur_spend:.2f}", flush=True)

    # Order results deterministically by candidate market_id for reproducibility
    results.sort(key=lambda r: int(r["candidate"]["market_id"]))

    stats: dict[str, dict[str, Any]] = {}
    for writer_key in ("current", "challenger"):
        entries = [r["writers"][writer_key] for r in results if writer_key in r["writers"]]
        written = [e for e in entries if e["status"] == "written"]
        skipped = [e for e in entries if e["status"] == "skipped"]
        rejected = [e for e in entries if e["status"] in ("rejected", "error")]
        total_s = sum(float(e.get("latency_s") or 0.0) for e in entries)
        written_s = sum(float(e.get("latency_s") or 0.0) for e in written)
        in_tok = sum(int(e.get("input_tokens") or 0) for e in entries)
        out_tok = sum(int(e.get("output_tokens") or 0) for e in entries)
        stats[writer_key] = {
            "candidates": len(entries),
            "cards_written": len(written),
            "skips": len(skipped),
            "rejected_or_error": len(rejected),
            "seconds_total": round(total_s, 2),
            "seconds_per_candidate": round(total_s / len(entries), 2) if entries else 0.0,
            "seconds_per_written_card": round(written_s / len(written), 2) if written else 0.0,
            "tokens_in": in_tok,
            "tokens_out": out_tok,
            "est_cost_usd": round(sum(float(e.get("est_cost_usd") or 0.0) for e in entries), 4),
        }

    # Build one shuffled blind keep/fix/drop batch from both writers' valid written cards
    rng = random.Random(int(args.seed))
    blind_cards: list[dict[str, Any]] = []
    for r in results:
        cand = r["candidate"]
        pct = int(cand["rendered_percent"])
        mid = int(cand["market_id"])
        oid = int(cand["outcome_id"])
        mname = str(cand["name"])
        oname = str(cand["outcome_name"])
        topic = str(cand["topic"])
        res_iso = str(cand.get("resolution_date") or "")[:10]
        for writer_key in ("current", "challenger"):
            w = r["writers"].get(writer_key) or {}
            if w.get("status") != "written":
                continue
            card_prompt = str(w["prompt"]).strip()
            card_sub = str(w["sub"]).strip()
            # Ensure no newcomer-forbidden or venue terms leak into visible batch fields
            footer_text = mname
            for forbidden in ("polymarket", "kalshi", "container", "house rule", "ranking_slate_"):
                if forbidden in footer_text.lower():
                    footer_text = topic
                    break
            blind_cards.append(
                {
                    "_writer": writer_key,
                    "_market_id": mid,
                    "_outcome_id": oid,
                    "_topic": topic,
                    "kind": "keep_fix_drop",
                    "prompt": "Keep, fix, or drop this game card?",
                    "card": {
                        "title": card_sub if card_sub else card_prompt,
                        "headline": card_prompt if card_sub else None,
                        "source": "",
                        "category": f"Rodeo · {topic}",
                        "date_line": res_iso or "Rodeo",
                        "layout": "rows",
                        "preview_rows": [
                            {"label": "The answer", "percent": pct, "display_value": None},
                            {"label": "Outcome", "percent": None, "display_value": oname},
                        ],
                        "footer_note": footer_text,
                        "probability_text": None,
                        "outcomes": ["The answer", "Outcome"],
                        "issue_context": "",
                        "what_to_check": [WHAT_TO_CHECK],
                    },
                }
            )

    rng.shuffle(blind_cards)
    public_items: list[dict[str, Any]] = []
    key_map: dict[str, dict[str, Any]] = {}
    for idx, entry in enumerate(blind_cards, start=1):
        ikey = f"rh2h-{idx:03d}"
        key_map[ikey] = {
            "writer": entry.pop("_writer"),
            "market_id": entry.pop("_market_id"),
            "outcome_id": entry.pop("_outcome_id"),
            "topic": entry.pop("_topic"),
            "prompt": entry["card"].get("headline") or entry["card"]["title"],
        }
        public_items.append({"item_key": ikey, **entry})

    (out_dir / "run_results.json").write_text(
        json.dumps({"generated_at": now.isoformat(), "stats": stats, "results": results}, indent=2),
        encoding="utf-8",
    )
    (out_dir / "blind_key_map.json").write_text(
        json.dumps({"generated_at": now.isoformat(), "items": key_map}, indent=2),
        encoding="utf-8",
    )
    Path(args.public_batch).parent.mkdir(parents=True, exist_ok=True)
    Path(args.public_batch).write_text(
        json.dumps({"batch_id": "label-rodeo-pair-v1", "items": public_items}, indent=2),
        encoding="utf-8",
    )

    print("=== HEAD-TO-HEAD SUMMARY ===", flush=True)
    for wk in ("current", "challenger"):
        print(wk, json.dumps(stats[wk]), flush=True)
    print(f"shuffled_batch_items={len(public_items)} saved_to={args.public_batch}", flush=True)


def cmd_score(args: argparse.Namespace) -> None:
    key_map = json.loads(Path(args.key_map).read_text(encoding="utf-8"))["items"]
    grades_payload = json.loads(Path(args.grades).read_text(encoding="utf-8"))
    rows = grades_payload.get("grades") if isinstance(grades_payload, dict) else grades_payload
    tally: dict[str, dict[str, int]] = {
        "current": {"keep": 0, "fix": 0, "drop": 0},
        "challenger": {"keep": 0, "fix": 0, "drop": 0},
    }
    grade_norm = {"shareable": "keep", "keep": "keep", "interesting": "fix", "fix": "fix", "neither": "drop", "drop": "drop"}
    for row in rows or ():
        if args.batch_id and row.get("slate_id") != args.batch_id:
            continue
        meta = key_map.get(str(row.get("item_key") or ""))
        if not meta:
            continue
        g = grade_norm.get(str(row.get("grade") or row.get("answer") or "").lower())
        if g:
            tally[meta["writer"]][g] += 1
    print(json.dumps(tally, indent=2))


def main() -> None:
    parser = argparse.ArgumentParser(description="Call 359 item 4 Rodeo writer head-to-head")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_run = sub.add_parser("run")
    p_run.add_argument("--candidates", default=str(DEFAULT_CANDIDATES_PATH))
    p_run.add_argument("--out-dir", default=str(DEFAULT_OUT_DIR))
    p_run.add_argument("--public-batch", default=str(DEFAULT_PUBLIC_BATCH_PATH))
    p_run.add_argument("--workers", type=int, default=4)
    p_run.add_argument("--seed", type=int, default=800)
    p_run.add_argument("--limit", type=int, default=0)
    p_run.add_argument("--max-usd", type=float, default=60.0)
    p_run.add_argument("--reuse-challenger", default="")

    p_score = sub.add_parser("score")
    p_score.add_argument("--grades", required=True)
    p_score.add_argument("--key-map", default=str(DEFAULT_OUT_DIR / "blind_key_map.json"))
    p_score.add_argument("--batch-id", default="label-rodeo-pair-v1")

    args = parser.parse_args()
    if args.cmd == "run":
        cmd_run(args)
    else:
        cmd_score(args)


if __name__ == "__main__":
    main()
