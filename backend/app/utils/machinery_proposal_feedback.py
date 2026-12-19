"""#14353 — Helpers for owner Keep/Kill feedback on proposed machinery groupings.

Stores feedback in the existing ``ranking_judgments`` table
(``surface='machinery_proposal'``, ``item_type='roundup'``) so zero schema
migration is required and answers carry both the grouping id and the day's
members snapshot.
"""

from __future__ import annotations

from datetime import datetime, timezone
import inspect
import logging
from typing import Any, Mapping, Sequence
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

MACHINERY_PROPOSAL_SURFACE = "machinery_proposal"
MACHINERY_PROPOSAL_ITEM_TYPE = "roundup"
MACHINERY_PROPOSAL_PREFIX = "roundup:machinery-"
MACHINERY_KILLED_SLUGS_KEY = "roundup:machinery:killed_slugs"
MACHINERY_KILLED_STATE_KEY = "roundup:machinery:killed_state:v1"
MACHINERY_KILLED_SLUGS_TTL_S = 86_400
_KILLED_LOADER_FAIL_COUNTS: dict[str, int] = {"db": 0, "redis": 0}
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
    for day in sorted(day_buckets, reverse=True):
        k = day_buckets[day]["keep"]
        kill = day_buckets[day]["kill"]
        n = k + kill
        by_day.append(
            {
                "day": day,
                "keep": k,
                "kill": kill,
                "total": n,
                "keep_rate": round(k / n, 4) if n else None,
            }
        )

    latest_by_grouping: dict[str, dict[str, Any]] = {}
    for entry in sorted(per_day_latest.values(), key=lambda r: (r["review_day"], r["_sort_key"])):
        clean = {k: v for k, v in entry.items() if k != "_sort_key"}
        latest_by_grouping[entry["grouping_id"]] = clean

    distinct_keep = sum(1 for e in latest_by_grouping.values() if e["label"] == "keep")
    distinct_kill = sum(1 for e in latest_by_grouping.values() if e["label"] == "kill")
    overall_total = distinct_keep + distinct_kill

    return {
        "by_day": by_day,
        "overall": {
            "keep": distinct_keep,
            "kill": distinct_kill,
            "total": overall_total,
            "keep_rate": round(distinct_keep / overall_total, 4) if overall_total else None,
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


def killed_machinery_state_from_rows(
    rows: Sequence[Mapping[str, Any]],
) -> tuple[frozenset[str], dict[str, frozenset[int]]]:
    """Return ``(killed_slugs, killed_member_ids_by_slug)`` from verdict rows (Call 239)."""
    if not rows:
        return frozenset(), {}
    latest = compute_keep_rate_by_day(rows).get("latest_by_grouping") or {}
    killed: set[str] = set()
    member_sets: dict[str, frozenset[int]] = {}
    for grouping_id, entry in latest.items():
        if not isinstance(entry, Mapping):
            continue
        if str(entry.get("label") or "").strip().lower() != "kill":
            continue
        slug = str(grouping_id or "").strip().removeprefix("roundup:")
        if not slug:
            continue
        killed.add(slug)
        mids = frozenset(
            int(x)
            for x in (entry.get("member_ids") or ())
            if isinstance(x, int) and not isinstance(x, bool)
        )
        if mids:
            member_sets[slug] = mids
    return frozenset(killed), member_sets


def killed_machinery_grouping_slugs_from_rows(rows: Sequence[Mapping[str, Any]]) -> frozenset[str]:
    """Return machinery grouping slugs whose latest owner verdict is ``kill`` (572: C)."""
    killed, _ = killed_machinery_state_from_rows(rows)
    return killed


def _coerce_killed_loader_row(row: Any) -> dict[str, Any] | None:
    """Normalize a 4-column DB tuple/Row or ORM mock into ``compute_keep_rate_by_day`` shape."""
    if isinstance(row, tuple) and not hasattr(row, "_mapping"):
        if len(row) < 4:
            return None
        market_name, label, label_metadata, created_at = row[0], row[1], row[2], row[3]
    else:
        market_name = getattr(row, "market_name", None)
        label = getattr(row, "label", None)
        label_metadata = getattr(row, "label_metadata", None)
        created_at = getattr(row, "created_at", None)
    meta = label_metadata if isinstance(label_metadata, dict) else {}
    return {
        "grouping_id": meta.get("grouping_id") or market_name or "",
        "label": label or "",
        "review_day": meta.get("review_day"),
        "member_ids": [
            int(x)
            for x in (meta.get("member_ids") or ())
            if isinstance(x, int) and not isinstance(x, bool)
        ],
        "created_at": created_at,
    }


def _is_non_db_or_mock_session(db: Any) -> bool:
    if db is None:
        return True
    exec_fn = getattr(db, "execute", None)
    if not callable(exec_fn):
        return True
    # Unconfigured sync MagicMock/Mock session doubles fail with `'MagicMock' can't be used in
    # 'await' expression` on unrelated feed tests; treat them as non-DB cleanly without warning.
    return type(exec_fn).__name__ in ("MagicMock", "Mock", "NonCallableMock")


async def _query_killed_machinery_state(
    db: Any,
) -> tuple[frozenset[str], dict[str, frozenset[int]], bool, bool]:
    """Read latest ``kill``ed slugs + member sets from ``ranking_judgments``.

    Returns ``(slugs, member_sets_by_slug, query_succeeded, is_real_db)``.
    """
    if _is_non_db_or_mock_session(db):
        return frozenset(), {}, False, False
    exec_fn = getattr(db, "execute")
    try:
        from sqlalchemy import func, select
        from app.models.models import RankingJudgment

        latest_ids = (
            select(func.max(RankingJudgment.id).label("max_id"))
            .where(RankingJudgment.surface == MACHINERY_PROPOSAL_SURFACE)
            .group_by(RankingJudgment.market_name)
            .subquery()
        )
        stmt = select(
            RankingJudgment.market_name,
            RankingJudgment.label,
            RankingJudgment.label_metadata,
            RankingJudgment.created_at,
        ).join(latest_ids, RankingJudgment.id == latest_ids.c.max_id)
        db_res = await exec_fn(stmt)
        if callable(getattr(db_res, "all", None)):
            rows = db_res.all()
        else:
            rows = db_res.scalars().all()
        if inspect.iscoroutine(rows):
            rows.close()
            raise TypeError("non-iterable coroutine from mock db result")
        raw_rows: list[dict[str, Any]] = []
        for row in rows:
            coerced = _coerce_killed_loader_row(row)
            if coerced is not None:
                raw_rows.append(coerced)
        slugs, member_sets = killed_machinery_state_from_rows(raw_rows)
        return slugs, member_sets, True, True
    except Exception as exc:  # noqa: BLE001 — callers decide fail-open vs fail-closed
        _KILLED_LOADER_FAIL_COUNTS["db"] += 1
        logger.warning(
            "load_killed_machinery_grouping_slugs failed open to empty set (fail_count=%d): %s",
            _KILLED_LOADER_FAIL_COUNTS["db"],
            exc,
            exc_info=True,
        )
        return frozenset(), {}, False, True


async def _query_killed_machinery_grouping_slugs(db: Any) -> tuple[frozenset[str], bool]:
    """Read latest ``kill``ed grouping slugs from ``ranking_judgments``, returning ``(slugs, ok)``."""
    slugs, _, ok, _ = await _query_killed_machinery_state(db)
    return slugs, ok


async def load_killed_machinery_grouping_slugs(db: Any) -> frozenset[str]:
    """Load latest ``kill``ed grouping slugs from ``ranking_judgments`` (fail-open on non-DB/errors)."""
    killed, _ = await _query_killed_machinery_grouping_slugs(db)
    return killed


def machinery_feed_item_has_percentage_title(item: Mapping[str, Any]) -> bool:
    """True when an emitted machinery feed card's title contains ``%`` or ``<N> percent`` (572: C)."""
    import re

    data = item.get("data") if isinstance(item.get("data"), Mapping) else {}
    roundup = data.get("roundup") if isinstance(data.get("roundup"), Mapping) else {}
    card = roundup.get("machinery_card") if isinstance(roundup.get("machinery_card"), Mapping) else {}
    title = str(card.get("title") or data.get("title") or item.get("headline") or "").strip()
    if not title:
        return False
    return bool(re.search(r"(?:%|\b\d+(?:\.\d+)?\s*percent\b)", title, re.IGNORECASE))


def parse_killed_machinery_grouping_slugs_raw(raw: Any) -> frozenset[str]:
    """Decode cached ``kill``ed grouping slugs from a raw Redis value (fails open with warning)."""
    import json

    if not raw:
        return frozenset()
    try:
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", errors="ignore")
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(parsed, list):
            _KILLED_LOADER_FAIL_COUNTS["redis"] += 1
            logger.warning(
                "load_killed_machinery_grouping_slugs_sync saw unexpected payload type=%s; "
                "failing open to empty set (fail_count=%d)",
                type(parsed).__name__,
                _KILLED_LOADER_FAIL_COUNTS["redis"],
            )
            return frozenset()
        return frozenset(str(s).strip() for s in parsed if str(s).strip())
    except Exception as exc:  # noqa: BLE001 — fail open
        _KILLED_LOADER_FAIL_COUNTS["redis"] += 1
        logger.warning(
            "load_killed_machinery_grouping_slugs_sync failed open to empty set (fail_count=%d): %s",
            _KILLED_LOADER_FAIL_COUNTS["redis"],
            exc,
            exc_info=True,
        )
        return frozenset()


def load_killed_machinery_grouping_slugs_sync(rc: Any) -> frozenset[str]:
    """Read cached ``kill``ed grouping slugs from sync Redis (fails open to empty)."""
    if rc is None or not callable(getattr(rc, "get", None)):
        return frozenset()
    try:
        raw = rc.get(MACHINERY_KILLED_SLUGS_KEY)
    except Exception as exc:  # noqa: BLE001 — fail open
        _KILLED_LOADER_FAIL_COUNTS["redis"] += 1
        logger.warning(
            "load_killed_machinery_grouping_slugs_sync failed open to empty set (fail_count=%d): %s",
            _KILLED_LOADER_FAIL_COUNTS["redis"],
            exc,
            exc_info=True,
        )
        return frozenset()
    return parse_killed_machinery_grouping_slugs_raw(raw)


def parse_killed_machinery_state_raw(
    raw: Any,
) -> tuple[frozenset[str], dict[str, frozenset[int]], bool]:
    """Decode cached ``(slugs, member_sets, ok)`` from ``MACHINERY_KILLED_STATE_KEY``."""
    import json

    if not raw:
        return frozenset(), {}, False
    try:
        if isinstance(raw, (bytes, bytearray)):
            raw = raw.decode("utf-8", errors="ignore")
        parsed = json.loads(raw) if isinstance(raw, str) else raw
        if not isinstance(parsed, dict):
            _KILLED_LOADER_FAIL_COUNTS["redis"] += 1
            logger.warning(
                "load_killed_machinery_state_sync saw unexpected payload type=%s (fail_count=%d)",
                type(parsed).__name__,
                _KILLED_LOADER_FAIL_COUNTS["redis"],
            )
            return frozenset(), {}, False
        raw_slugs = parsed.get("slugs")
        raw_members = parsed.get("member_sets")
        if not isinstance(raw_slugs, list) or (
            raw_members is not None and not isinstance(raw_members, dict)
        ):
            _KILLED_LOADER_FAIL_COUNTS["redis"] += 1
            logger.warning(
                "load_killed_machinery_state_sync saw malformed structure (fail_count=%d)",
                _KILLED_LOADER_FAIL_COUNTS["redis"],
            )
            return frozenset(), {}, False
        slugs = frozenset(str(s).strip() for s in raw_slugs if str(s).strip())
        member_sets: dict[str, frozenset[int]] = {}
        for k, vals in (raw_members or {}).items():
            if not isinstance(vals, list):
                continue
            mids = frozenset(
                int(x) for x in vals if isinstance(x, int) and not isinstance(x, bool)
            )
            if mids:
                member_sets[str(k).strip()] = mids
        return slugs, member_sets, True
    except Exception as exc:  # noqa: BLE001 — callers fail closed on ok=False
        _KILLED_LOADER_FAIL_COUNTS["redis"] += 1
        logger.warning(
            "load_killed_machinery_state_sync parse failed (fail_count=%d): %s",
            _KILLED_LOADER_FAIL_COUNTS["redis"],
            exc,
            exc_info=True,
        )
        return frozenset(), {}, False


def load_killed_machinery_state_sync(
    rc: Any,
) -> tuple[frozenset[str], dict[str, frozenset[int]], bool]:
    """Read cached killed slugs and member sets from sync Redis."""
    if rc is None or not callable(getattr(rc, "get", None)):
        return frozenset(), {}, False
    try:
        raw_state = rc.get(MACHINERY_KILLED_STATE_KEY)
    except Exception as exc:  # noqa: BLE001
        _KILLED_LOADER_FAIL_COUNTS["redis"] += 1
        logger.warning(
            "load_killed_machinery_state_sync failed (fail_count=%d): %s",
            _KILLED_LOADER_FAIL_COUNTS["redis"],
            exc,
            exc_info=True,
        )
        return frozenset(), {}, False
    if raw_state is not None:
        return parse_killed_machinery_state_raw(raw_state)
    # Fallback to legacy slugs key if v1 state key has not been written yet.
    try:
        raw_slugs = rc.get(MACHINERY_KILLED_SLUGS_KEY)
    except Exception:  # noqa: BLE001
        return frozenset(), {}, False
    if raw_slugs is None:
        return frozenset(), {}, True
    return parse_killed_machinery_grouping_slugs_raw(raw_slugs), {}, True


def store_killed_machinery_grouping_slugs_sync(rc: Any, killed_slugs: frozenset[str] | set[str]) -> bool:
    """Cache latest ``kill``ed grouping slugs in sync Redis for prewarm (<1ms reads)."""
    import json

    if rc is None or not callable(getattr(rc, "setex", None)):
        return False
    try:
        payload = json.dumps(sorted(str(s).strip() for s in killed_slugs if str(s).strip()))
        rc.setex(MACHINERY_KILLED_SLUGS_KEY, MACHINERY_KILLED_SLUGS_TTL_S, payload)
        return True
    except Exception:  # noqa: BLE001 — best effort
        return False


def store_killed_machinery_state_sync(
    rc: Any,
    killed_slugs: frozenset[str] | set[str],
    killed_member_sets: Mapping[str, frozenset[int] | set[int]] | None = None,
) -> bool:
    """Cache latest killed slugs and killed member sets in sync Redis."""
    import json

    if rc is None or not callable(getattr(rc, "setex", None)):
        return False
    try:
        slugs_payload = sorted(str(s).strip() for s in killed_slugs if str(s).strip())
        members_payload = {
            str(k).strip(): sorted(
                int(x) for x in v if isinstance(x, int) and not isinstance(x, bool)
            )
            for k, v in (killed_member_sets or {}).items()
            if str(k).strip() and v
        }
        body = json.dumps({"slugs": slugs_payload, "member_sets": members_payload})
        rc.setex(MACHINERY_KILLED_STATE_KEY, MACHINERY_KILLED_SLUGS_TTL_S, body)
        return True
    except Exception:  # noqa: BLE001 — best effort
        return False


async def sync_killed_machinery_grouping_slugs_cache(
    db: Any,
    *,
    rc: Any | None = None,
) -> frozenset[str] | None:
    """Refresh Redis cache of killed grouping slugs + member sets from Postgres ``ranking_judgments``.

    Returns the refreshed slug set when the DB read succeeded, or ``None`` if the DB read
    failed (without overwriting any still-valid cached kill list in Redis).
    """
    killed, killed_member_sets, ok, _ = await _query_killed_machinery_state(db)
    if not ok:
        return None
    try:
        sync_rc = rc
        if sync_rc is None:
            from app.tasks.redis_state import get_redis_client

            sync_rc = get_redis_client()
        store_killed_machinery_grouping_slugs_sync(sync_rc, killed)
        store_killed_machinery_state_sync(sync_rc, killed, killed_member_sets)
    except Exception:  # noqa: BLE001 — tests/local without Redis
        pass
    return killed
