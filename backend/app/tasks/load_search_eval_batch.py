"""Single-command loader for the owner-only 200-search grading set (#15675, Call 363).

Dry-run by default (prints only aggregate counts and optionally writes the
non-sensitive manifest JSON). Pass ``--apply`` (under the owner's own line) to
upsert the single ``RankingSlateSnapshot`` row (``surface="label_search"``,
``slate_id="search-first-200-v1"``).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.models.models import RankingGrade, RankingSlateSnapshot
from app.tasks.base import get_task_session
from app.utils.search_eval_batch import (
    DEFAULT_SEARCH_BASE_URL,
    SEARCH_EVAL_SEED,
    SEARCH_EVAL_SLATE_ID,
    SEARCH_EVAL_SURFACE,
    draw_first_200_searches,
    fetch_served_search_pass,
    load_catalog_snapshot_items,
    mix_served_and_wide_cards,
    wide_lookup_candidates,
)


def build_search_eval_snapshot_payload(
    *,
    search_log_path: Path,
    catalog_dir: Path,
    served_by_key: dict[str, dict[str, Any]] | None = None,
    pass_day_pt: str | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build the RankingSlateSnapshot payload + non-sensitive summary."""
    raw_log = json.loads(search_log_path.read_text(encoding="utf-8"))
    rows = raw_log.get("queries") if isinstance(raw_log, dict) else raw_log
    drawn_items, stats = draw_first_200_searches(rows or [])
    catalog_items, skipped_files = load_catalog_snapshot_items(catalog_dir)

    effective_served = served_by_key or {}
    effective_pass_day = pass_day_pt
    if isinstance(effective_served, dict) and "items" in effective_served and isinstance(effective_served["items"], dict):
        effective_pass_day = effective_pass_day or effective_served.get("pass_day_pt")
        effective_served = effective_served["items"]

    candidates: list[dict[str, Any]] = []
    served_order: list[str] = []
    cards_total = 0
    zero_card_items = 0
    served_incomplete_count = 0

    for item in drawn_items:
        served_entry = effective_served.get(item["item_key"]) or {}
        served_cards = list(served_entry.get("cards") or [])
        served_first_card_id = served_entry.get("served_first_card_id")
        served_incomplete = bool(served_entry.get("served_incomplete", False))
        if served_incomplete:
            served_incomplete_count += 1
        wide_cards = wide_lookup_candidates(item["query"], catalog_items, limit=5)
        cards = mix_served_and_wide_cards(
            item["query"],
            served_cards,
            wide_cards,
            served_first_card_id=served_first_card_id,
            limit=6,
        )
        cards_total += len(cards)
        if not cards:
            zero_card_items += 1
        served_order.append(item["item_key"])
        candidates.append(
            {
                "item_key": item["item_key"],
                "draw_index": item["draw_index"],
                "group": item["group"],
                "holdout": item["holdout"],
                "count_band": item["count_band"],
                "count": item["count"],
                "query": item["query"],
                "served_first_card_id": served_first_card_id,
                "served_incomplete": served_incomplete,
                "cards": cards,
            }
        )

    summary = {
        "seed": SEARCH_EVAL_SEED,
        "pass_day_pt": effective_pass_day,
        "owner_only": True,
        "drawn_total": stats["drawn_total"],
        "holdout_count": stats["holdout_count"],
        "pii_skipped": stats["pii_skipped"],
        "prefix_count": stats["prefix_count"],
        "prefix_share": stats["prefix_share"],
        "group_counts": stats["group_counts"],
        "catalog_items_loaded": len(catalog_items),
        "catalog_files_skipped": skipped_files,
        "served_loaded": len(effective_served),
        "served_incomplete_count": served_incomplete_count,
        "cards_total": cards_total,
        "zero_card_items": zero_card_items,
        "served_count": len(served_order),
        "candidate_count": len(candidates),
    }
    snapshot_payload = {
        "surface": SEARCH_EVAL_SURFACE,
        "slate_id": SEARCH_EVAL_SLATE_ID,
        "ranker_version": SEARCH_EVAL_SEED,
        "served_order": served_order,
        "candidates": candidates,
        "summary": summary,
    }
    manifest_payload = {
        "seed": SEARCH_EVAL_SEED,
        "drawn_total": stats["drawn_total"],
        "holdout_count": stats["holdout_count"],
        "pii_skipped": stats["pii_skipped"],
        "prefix_count": stats["prefix_count"],
        "prefix_share": stats["prefix_share"],
        "group_counts": stats["group_counts"],
        "manifest": stats["manifest"],
    }
    return snapshot_payload, manifest_payload


async def upsert_search_eval_snapshot(snapshot_payload: dict[str, Any]) -> str:
    """Upsert the owner-only search eval snapshot into ranking_slate_snapshots."""
    now = datetime.now(timezone.utc)
    async with get_task_session() as db:
        existing_grade = (
            await db.execute(
                select(RankingGrade.id)
                .where(
                    RankingGrade.surface == snapshot_payload["surface"],
                    RankingGrade.slate_id == snapshot_payload["slate_id"],
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if existing_grade is not None:
            raise RuntimeError(
                "refusing --apply: grades already exist for this eval set"
            )
        existing = (
            await db.execute(
                select(RankingSlateSnapshot).where(
                    RankingSlateSnapshot.surface == snapshot_payload["surface"],
                    RankingSlateSnapshot.slate_id == snapshot_payload["slate_id"],
                )
            )
        ).scalar_one_or_none()
        if existing is not None:
            existing.captured_at = now
            existing.ranker_version = snapshot_payload["ranker_version"]
            existing.served_order = snapshot_payload["served_order"]
            existing.candidates = snapshot_payload["candidates"]
            existing.summary = snapshot_payload["summary"]
            action = f"updated:{existing.id}"
        else:
            row_id = str(uuid.uuid4())
            db.add(
                RankingSlateSnapshot(
                    id=row_id,
                    surface=snapshot_payload["surface"],
                    slate_id=snapshot_payload["slate_id"],
                    captured_at=now,
                    ranker_version=snapshot_payload["ranker_version"],
                    served_order=snapshot_payload["served_order"],
                    candidates=snapshot_payload["candidates"],
                    summary=snapshot_payload["summary"],
                )
            )
            action = f"inserted:{row_id}"
        await db.commit()
    return action


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Build/load the owner-only 200-search eval batch (#15675, Call 363)."
    )
    parser.add_argument("--search-log", required=True, type=Path)
    parser.add_argument("--catalog", required=True, type=Path)
    parser.add_argument("--served-cache", type=Path, default=None)
    parser.add_argument("--fetch-served", action="store_true")
    parser.add_argument("--base-url", default=DEFAULT_SEARCH_BASE_URL)
    parser.add_argument("--manifest-out", type=Path, default=None)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    served_by_key: dict[str, dict[str, Any]] | None = None
    pass_day_pt: str | None = None
    if args.served_cache is not None and args.served_cache.is_file() and not args.fetch_served:
        cached = json.loads(args.served_cache.read_text(encoding="utf-8"))
        if isinstance(cached, dict) and "items" in cached and isinstance(cached["items"], dict):
            pass_day_pt = cached.get("pass_day_pt")
            served_by_key = cached["items"]
        else:
            served_by_key = cached
    elif args.fetch_served:
        from zoneinfo import ZoneInfo

        raw_log = json.loads(args.search_log.read_text(encoding="utf-8"))
        rows = raw_log.get("queries") if isinstance(raw_log, dict) else raw_log
        drawn_items, _stats = draw_first_200_searches(rows or [])
        pass_day_pt = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
        served_by_key = fetch_served_search_pass(drawn_items, base_url=args.base_url)
        if args.served_cache is not None:
            args.served_cache.parent.mkdir(parents=True, exist_ok=True)
            args.served_cache.write_text(
                json.dumps({"pass_day_pt": pass_day_pt, "items": served_by_key}, indent=2) + "\n",
                encoding="utf-8",
            )

    snapshot_payload, manifest_payload = build_search_eval_snapshot_payload(
        search_log_path=args.search_log,
        catalog_dir=args.catalog,
        served_by_key=served_by_key,
        pass_day_pt=pass_day_pt,
    )
    if args.manifest_out is not None:
        args.manifest_out.parent.mkdir(parents=True, exist_ok=True)
        args.manifest_out.write_text(
            json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8"
        )

    output: dict[str, Any] = {
        "mode": "apply" if args.apply else "dry_run",
        **snapshot_payload["summary"],
    }
    if args.apply:
        if snapshot_payload["summary"].get("catalog_files_skipped", 0) > 0:
            output["error"] = "refusing --apply: unreadable/invalid catalog snapshot files"
            print(json.dumps(output, indent=2))
            return 2
        if not snapshot_payload["summary"].get("pass_day_pt"):
            output["error"] = "refusing --apply: pass_day_pt missing from served pass"
            print(json.dumps(output, indent=2))
            return 2
        if snapshot_payload["summary"].get("served_loaded", 0) < snapshot_payload["summary"].get("drawn_total", 0):
            output["error"] = "refusing --apply: served search pass not loaded"
            print(json.dumps(output, indent=2))
            return 2
        output["db_action"] = asyncio.run(upsert_search_eval_snapshot(snapshot_payload))
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
