"""#14353 — Helpers for owner Keep/Kill feedback on proposed machinery groupings.

Stores feedback in the existing ``ranking_judgments`` table
(``surface='machinery_proposal'``, ``item_type='roundup'``) so zero schema
migration is required and answers carry both the grouping id and the day's
members snapshot.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

MACHINERY_PROPOSAL_SURFACE = "machinery_proposal"
MACHINERY_PROPOSAL_ITEM_TYPE = "roundup"
MACHINERY_PROPOSAL_PREFIX = "roundup:machinery-"
VALID_PROPOSAL_LABELS: tuple[str, ...] = ("keep", "kill")
PT_TZ = ZoneInfo("America/Los_Angeles")


def is_proposed_machinery_grouping_id(grouping_id: str | None) -> bool:
    """True iff ``grouping_id`` names a proposed machinery roundup bundle."""
    return isinstance(grouping_id, str) and grouping_id.startswith(MACHINERY_PROPOSAL_PREFIX)


def normalize_proposal_label(raw: str | None) -> str:
    """Normalize and validate a Keep/Kill proposal verdict."""
    cleaned = (raw or "").strip().lower()
    if cleaned not in VALID_PROPOSAL_LABELS:
        raise ValueError(f"label must be one of {VALID_PROPOSAL_LABELS}")
    return cleaned


def review_day_pt(raw_day: str | None = None, *, created_at: datetime | None = None) -> str:
    """Return canonical YYYY-MM-DD Pacific calendar day for a proposal judgment."""
    if raw_day and isinstance(raw_day, str) and raw_day.strip():
        return raw_day.strip()[:10]
    ts = created_at or datetime.now(timezone.utc)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(PT_TZ).date().isoformat()


def extract_proposed_groupings_from_feed(
    items: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Extract proposed machinery bundles (`roundup:machinery-*` + `machinery_card`)."""
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in items:
        if not isinstance(item, Mapping) or item.get("type") != "bundle":
            continue
        data = item.get("data")
        if not isinstance(data, Mapping):
            continue
        grouping_id = str(data.get("id") or "")
        roundup = data.get("roundup")
        if not is_proposed_machinery_grouping_id(grouping_id):
            continue
        if not isinstance(roundup, Mapping) or not isinstance(roundup.get("machinery_card"), Mapping):
            continue
        if grouping_id in seen_ids:
            continue
        seen_ids.add(grouping_id)
        card = roundup["machinery_card"]
        members = data.get("items") if isinstance(data.get("items"), list) else []
        member_ids: list[int] = []
        member_names: list[str] = []
        for member in members:
            if not isinstance(member, Mapping):
                continue
            mid = member.get("id")
            if isinstance(mid, int) and mid not in member_ids:
                member_ids.append(mid)
            name = str(member.get("name") or member.get("title") or "").strip()
            if name:
                member_names.append(name)
        slug = str(card.get("slug") or grouping_id.removeprefix("roundup:")).strip()
        title = str(card.get("title") or data.get("title") or slug).strip()
        out.append(
            {
                "grouping_id": grouping_id,
                "slug": slug,
                "title": title,
                "member_ids": member_ids,
                "member_names": member_names,
                "machinery_card": dict(card),
                "paired_metric_set": (
                    dict(roundup["paired_metric_set"])
                    if isinstance(roundup.get("paired_metric_set"), Mapping)
                    else None
                ),
                "bundle_item": dict(item),
            }
        )
    return out


def compute_keep_rate_by_day(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Compute Keep/Kill totals and Keep rate per Pacific day (latest verdict wins per day+group)."""
    # Rows may arrive oldest-first or unordered; fold in stable order while keeping latest per (day, grouping_id).
    per_day_latest: dict[tuple[str, str], dict[str, Any]] = {}
    for idx, row in enumerate(rows):
        grouping_id = str(row.get("grouping_id") or row.get("market_name") or "").strip()
        if not grouping_id:
            continue
        raw_label = str(row.get("label") or "").strip().lower()
        if raw_label not in VALID_PROPOSAL_LABELS:
            continue
        created_at = row.get("created_at")
        parsed_dt = (
            created_at
            if isinstance(created_at, datetime)
            else (
                datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
                if created_at
                else None
            )
        )
        day = review_day_pt(row.get("review_day"), created_at=parsed_dt)
        sort_key = (parsed_dt.isoformat() if parsed_dt else "", idx)
        key = (day, grouping_id)
        prev = per_day_latest.get(key)
        if prev is None or sort_key >= prev["_sort_key"]:
            per_day_latest[key] = {
                "grouping_id": grouping_id,
                "label": raw_label,
                "why": row.get("why") if row.get("why") is not None else row.get("notes"),
                "review_day": day,
                "title": row.get("title"),
                "member_ids": list(row.get("member_ids") or []),
                "member_names": list(row.get("member_names") or []),
                "reviewer": row.get("reviewer"),
                "created_at": parsed_dt.isoformat() if parsed_dt else None,
                "_sort_key": sort_key,
            }

    day_buckets: dict[str, dict[str, int]] = {}
    for entry in per_day_latest.values():
        bucket = day_buckets.setdefault(entry["review_day"], {"keep": 0, "kill": 0})
        bucket[entry["label"]] += 1

    by_day: list[dict[str, Any]] = []
    total_keep = 0
    total_kill = 0
    for day in sorted(day_buckets, reverse=True):
        k = day_buckets[day]["keep"]
        kill = day_buckets[day]["kill"]
        n = k + kill
        total_keep += k
        total_kill += kill
        by_day.append(
            {
                "day": day,
                "keep": k,
                "kill": kill,
                "total": n,
                "keep_rate": round(k / n, 4) if n else None,
            }
        )

    overall_total = total_keep + total_kill
    latest_by_grouping: dict[str, dict[str, Any]] = {}
    for entry in sorted(per_day_latest.values(), key=lambda r: (r["review_day"], r["_sort_key"])):
        clean = {k: v for k, v in entry.items() if k != "_sort_key"}
        latest_by_grouping[entry["grouping_id"]] = clean

    return {
        "by_day": by_day,
        "overall": {
            "keep": total_keep,
            "kill": total_kill,
            "total": overall_total,
            "keep_rate": round(total_keep / overall_total, 4) if overall_total else None,
        },
        "latest_by_grouping": latest_by_grouping,
    }


def format_keep_rate_table(summary: Mapping[str, Any]) -> str:
    """Format daily Keep/Kill summary as a readable CLI table."""
    lines = ["Day         Keep  Kill  Total  Keep Rate", "-" * 42]
    for row in summary.get("by_day") or []:
        rate = f"{row['keep_rate'] * 100:5.1f}%" if row.get("keep_rate") is not None else "    -"
        lines.append(
            f"{row['day']:<10}  {row['keep']:>4}  {row['kill']:>4}  {row['total']:>5}  {rate:>9}"
        )
    overall = summary.get("overall") or {"keep": 0, "kill": 0, "total": 0, "keep_rate": None}
    overall_rate = (
        f"{overall['keep_rate'] * 100:5.1f}%" if overall.get("keep_rate") is not None else "    -"
    )
    lines.append("-" * 42)
    lines.append(
        f"{'Overall':<10}  {overall['keep']:>4}  {overall['kill']:>4}  {overall['total']:>5}  {overall_rate:>9}"
    )
    return "\n".join(lines)
