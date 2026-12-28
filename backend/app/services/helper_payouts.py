"""Unified helper work & payout accounting across Labeling, Arena, and Invite Links (#16556).

Reads every non-skip ``ranking_grades`` row authored by a signed-in account
(``grader = 'user:<uid>'``), deduplicates revisions across each surface family,
and reconciles everything into **one** balance per helper across
``/admin/access``, ``/grade/arena``, and ``/grade/label``.

Rules:
- Invite-link rounds (``surface='taste_arena_duel'``, ``deck_mode='friends_round'``)
  are billable **only** when made by a paid helper role (``labeler`` / ``admin``).
  Picks stamped with ``friend`` / ``reader`` / ``owner`` (or untagged picks frozen
  as free before promotion) stay free permanently — even if the account is later
  removed to ``reader`` or promoted to ``labeler``.
- Non-helper roles (``friend``, ``reader``, ``owner``) default to ``$0.00`` unless
  explicitly overridden in ``helper_rates``.
- ``label_cu_abstain`` encodes both ``Skip`` (``grade='shareable'``) and
  ``Neither`` (``grade='interesting'``). ``Skip`` is excluded; ``Neither`` counts.
- Item-level settlement keys and locked per-item rates keep ``/admin/access``,
  ``/grade/arena``, and ``/grade/label`` synchronized so settling on either surface
  prevents double payment and later rate changes never reprice settled or already-
  locked work.
"""

from __future__ import annotations

import logging
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable, Mapping, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import RankingGrade, User
from app.routes.admin_utils import effective_access_level, normalize_access_level
from app.utils.unified_labeling import decode_label_grade

logger = logging.getLogger(__name__)

PT = ZoneInfo("America/Los_Angeles")
PAID_ROLES: frozenset[str] = frozenset({"labeler", "admin"})
SKIP_GRADES: frozenset[str] = frozenset({"skip", "label_cu_abstain"})
ARENA_SURFACE = "taste_arena_duel"
LABEL_CU_SURFACE = "label_cu"
LABEL_CU_ABSTAIN_SURFACE = "label_cu_abstain"
LABEL_CU_SURFACES: frozenset[str] = frozenset(
    {
        LABEL_CU_SURFACE,
        LABEL_CU_ABSTAIN_SURFACE,
        "label_cu_played_up",
        "label_cu_played_down",
    }
)

#: Clear human labels for each work bucket across every grading surface.
WORK_BUCKET_LABELS: dict[str, str] = {
    "invite_link_pair": "Invite-link pairs",
    "arena_duel": "Arena pairs",
    "label_triage": "Card reviews",
    "label_compare": "Card comparisons",
    "label_claim": "Claim checks",
    "label_fun_choice": "Fun picks",
    "label_search": "Search checks",
    "label_cu": "Inbox exercises",
    "label_private_draft": "Draft reviews",
    "label_outside_100": "Outside-100 reviews",
    "discover": "Discover grades",
    "grouping": "Grouping grades",
    "pair": "Pair grades",
    "size_pairs": "Size pairs",
    "game_nuggets": "Game nugget grades",
}


def dedup_surface_family(surface: str) -> str:
    """Group related surfaces (e.g. ``label_cu`` / ``label_cu_abstain``) for revision dedup."""
    surf = str(surface or "").strip().lower()
    if surf in LABEL_CU_SURFACES:
        return LABEL_CU_SURFACE
    return surf or "other"


def canonical_grade_key(surface: str, slate_id: str, item_key: str) -> str:
    """Stable per-item key shared by ``helper_payouts``, ``taste_arena_service``, and ``cu_label_inbox``."""
    return f"{dedup_surface_family(surface)}:{slate_id}:{item_key}"


def is_skipped_grade(surface: str, grade: Any, served_card_json: Any) -> bool:
    """Return True iff the stored vote represents ``Skip`` (never ``Neither``)."""
    surf = str(surface or "").strip().lower()
    grade_str = str(grade or "").strip().lower()
    if surf == LABEL_CU_ABSTAIN_SURFACE:
        # In cu_label_inbox.grade_code: OTHER = ("skip", "neither") -> CODES = ("shareable", "interesting")
        return grade_str != "interesting"
    if grade_str in SKIP_GRADES:
        return True
    card_kind = (
        served_card_json.get("kind")
        if isinstance(served_card_json, Mapping) and isinstance(served_card_json.get("kind"), str)
        else None
    )
    decoded = decode_label_grade(surf, grade_str, item_kind=card_kind)
    return decoded == "skip"


def bucket_for_grade(surface: str, served_card_json: Any) -> tuple[str, bool]:
    """Return ``(bucket_key, already_arena_booked)`` for one deduplicated ``RankingGrade`` row.

    A row is ``already_arena_booked`` iff ``taste_arena_service.submit_duel_turn``
    wrote it and incremented ``profile['unpaid_balance_cents']``. Rows written by
    ``friends_round_service`` (``deck_mode='friends_round'``) carry no ``earned_cents``
    and are NOT booked yet.
    """
    surf = str(surface or "").strip().lower()
    if surf == ARENA_SURFACE:
        if (
            isinstance(served_card_json, Mapping)
            and "earned_cents" in served_card_json
            and served_card_json.get("deck_mode") != "friends_round"
        ):
            return "arena_duel", True
        return "invite_link_pair", False
    if surf in LABEL_CU_SURFACES:
        return LABEL_CU_SURFACE, False
    return surf or "other", False


def label_for_bucket(bucket: str) -> str:
    if bucket in WORK_BUCKET_LABELS:
        return WORK_BUCKET_LABELS[bucket]
    cleaned = bucket.replace("_", " ").strip()
    return cleaned.capitalize() if cleaned else "Other"


def _parse_user_id(grader: Any) -> Optional[int]:
    if not isinstance(grader, str) or not grader.startswith("user:"):
        return None
    raw = grader[5:].strip()
    if not raw.isdigit():
        return None
    uid = int(raw)
    return uid if uid > 0 else None


def _as_utc(dt: Any) -> Optional[datetime]:
    if not isinstance(dt, datetime):
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _empty_work_summary() -> dict[str, Any]:
    return {
        "total_items": 0,
        "arena_booked_items": 0,
        "extra_items": 0,
        "free_items": 0,
        "items_today": 0,
        "items_7d": 0,
        "by_bucket": {},
        "extra_entries": [],
        "last_graded_at": None,
        "latest_graded_dt": None,
    }


def _is_invite_pair_billable(
    *,
    uid: int,
    grade_key: str,
    served_card_json: Any,
    user_levels: Mapping[int, str],
    free_grade_keys_by_uid: Mapping[int, set[str]],
    paid_grade_keys_by_uid: Mapping[int, set[str]] | None = None,
) -> bool:
    """Only paid-role invite-link picks accrue pay; free friend picks stay free forever."""
    recorded_level = (
        served_card_json.get("grader_level")
        if isinstance(served_card_json, Mapping)
        else None
    )
    if isinstance(recorded_level, str) and recorded_level.strip():
        return recorded_level.strip().lower() in PAID_ROLES
    if paid_grade_keys_by_uid and grade_key in paid_grade_keys_by_uid.get(uid, set()):
        return True
    if grade_key in free_grade_keys_by_uid.get(uid, set()):
        return False
    return str(user_levels.get(uid, "reader")).strip().lower() in PAID_ROLES


def summarize_grade_rows(
    rows: Iterable[tuple[Any, ...]],
    *,
    today_pt_iso: str,
    user_levels: Optional[Mapping[int, str]] = None,
    free_grade_keys_by_uid: Optional[Mapping[int, set[str]]] = None,
    paid_grade_keys_by_uid: Optional[Mapping[int, set[str]]] = None,
) -> dict[int, dict[str, Any]]:
    """Pure deduplication + summarization over ``RankingGrade`` tuples.

    Each tuple is ``(grader, surface, slate_id, item_key, grade, served_card_json, graded_at, id)``.
    Revisions sharing ``(uid, dedup_surface_family(surface), slate_id, item_key)`` collapse
    to the latest row (by ``graded_at``, then ``id``). Rows representing ``Skip`` are excluded
    while ``Neither`` on ``label_cu_abstain`` is preserved.
    """
    levels_map = user_levels or {}
    free_keys_map = free_grade_keys_by_uid or {}
    paid_keys_map = paid_grade_keys_by_uid or {}
    latest_by_key: dict[tuple[int, str, str, str], tuple[datetime, int, str, str, str, str, str, Any]] = {}
    earliest_non_skip_by_key: dict[tuple[int, str, str, str], tuple[datetime, int]] = {}
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)

    for row in rows:
        if not row or len(row) < 8:
            continue
        grader, surface, slate_id, item_key, grade, served_card_json, graded_at, row_id = row[:8]
        uid = _parse_user_id(grader)
        if uid is None:
            continue
        surf = str(surface or "").strip()
        family = dedup_surface_family(surf)
        slate = str(slate_id or "")
        ikey = str(item_key or "")
        grade_str = str(grade or "").strip().lower()
        dt = _as_utc(graded_at) or epoch
        rid = int(row_id or 0)
        dedup_key = (uid, family, slate, ikey)
        if not is_skipped_grade(surf, grade_str, served_card_json):
            first = earliest_non_skip_by_key.get(dedup_key)
            if first is None or (dt, rid) < first:
                earliest_non_skip_by_key[dedup_key] = (dt, rid)
        prev = latest_by_key.get(dedup_key)
        if prev is None or (dt, rid) >= (prev[0], prev[1]):
            latest_by_key[dedup_key] = (dt, rid, surf, family, slate, ikey, grade_str, served_card_json)

    today_d = datetime.fromisoformat(today_pt_iso).date()
    week_days = {(today_d - timedelta(days=i)).isoformat() for i in range(7)}

    summaries: dict[int, dict[str, Any]] = {}
    bucket_counters: dict[int, Counter[str]] = {}
    for dedup_key, (dt, rid, surf, family, slate, ikey, grade_str, served_card_json) in latest_by_key.items():
        uid = dedup_key[0]
        if is_skipped_grade(surf, grade_str, served_card_json):
            continue
        earned_dt, earned_rid = earliest_non_skip_by_key.get(dedup_key, (dt, rid))
        summary = summaries.setdefault(uid, _empty_work_summary())
        counter = bucket_counters.setdefault(uid, Counter())

        bucket, arena_booked = bucket_for_grade(surf, served_card_json)
        gkey = f"{family}:{slate}:{ikey}"
        pt_day = earned_dt.astimezone(PT).date().isoformat() if earned_dt > epoch else ""

        summary["total_items"] += 1
        counter[bucket] += 1

        if arena_booked:
            summary["arena_booked_items"] += 1
        elif bucket == "invite_link_pair" and not _is_invite_pair_billable(
            uid=uid,
            grade_key=gkey,
            served_card_json=served_card_json,
            user_levels=levels_map,
            free_grade_keys_by_uid=free_keys_map,
            paid_grade_keys_by_uid=paid_keys_map,
        ):
            summary["free_items"] += 1
        else:
            summary["extra_items"] += 1
            summary["extra_entries"].append(
                {
                    "key": gkey,
                    "surface": surf,
                    "slate_id": slate,
                    "item_key": ikey,
                    "bucket": bucket,
                    "pt_day": pt_day,
                    "is_label": bucket != "invite_link_pair",
                    "sort_key": (earned_dt.isoformat(), earned_rid, gkey),
                }
            )

        if earned_dt > epoch:
            if pt_day == today_pt_iso:
                summary["items_today"] += 1
            if pt_day in week_days:
                summary["items_7d"] += 1
        if dt > epoch:
            if summary["latest_graded_dt"] is None or dt > summary["latest_graded_dt"]:
                summary["latest_graded_dt"] = dt
                summary["last_graded_at"] = dt.isoformat()

    for uid, counter in bucket_counters.items():
        summaries[uid]["by_bucket"] = dict(counter)
        summaries[uid]["extra_entries"].sort(key=lambda e: e["sort_key"])
    return summaries


async def load_work_summaries(
    db: AsyncSession,
    *,
    user_ids: Optional[Iterable[int]] = None,
    user_levels: Optional[Mapping[int, str]] = None,
    free_grade_keys_by_uid: Optional[Mapping[int, set[str]]] = None,
    paid_grade_keys_by_uid: Optional[Mapping[int, set[str]]] = None,
    today_pt_iso: Optional[str] = None,
) -> dict[int, dict[str, Any]]:
    """Query ``ranking_grades`` and return deduplicated work summaries keyed by ``user_id``."""
    day = today_pt_iso or datetime.now(timezone.utc).astimezone(PT).date().isoformat()
    stmt = select(
        RankingGrade.grader,
        RankingGrade.surface,
        RankingGrade.slate_id,
        RankingGrade.item_key,
        RankingGrade.grade,
        RankingGrade.served_card_json,
        RankingGrade.graded_at,
        RankingGrade.id,
    )
    if user_ids is not None:
        grader_keys = sorted({f"user:{int(uid)}" for uid in user_ids if int(uid) > 0})
        if not grader_keys:
            return {}
        stmt = stmt.where(RankingGrade.grader.in_(grader_keys))
    else:
        stmt = stmt.where(RankingGrade.grader.like("user:%"))

    try:
        res = await db.execute(stmt)
        rows = list(res.all())
    except Exception:  # noqa: BLE001 — mock sessions or transient read gaps stay non-fatal on reads
        logger.warning("helper_payouts: could not read ranking_grades", exc_info=True)
        return {}
    return summarize_grade_rows(
        rows,
        today_pt_iso=day,
        user_levels=user_levels,
        free_grade_keys_by_uid=free_grade_keys_by_uid,
        paid_grade_keys_by_uid=paid_grade_keys_by_uid,
    )


async def find_untagged_invite_grade_keys(db: AsyncSession, user_id: int) -> list[str]:
    """Return canonical grade keys for any historical invite-link picks lacking ``grader_level``."""
    try:
        res = await db.execute(
            select(
                RankingGrade.surface,
                RankingGrade.slate_id,
                RankingGrade.item_key,
                RankingGrade.served_card_json,
            ).where(
                RankingGrade.grader == f"user:{int(user_id)}",
                RankingGrade.surface == ARENA_SURFACE,
            )
        )
        rows = list(res.all())
    except Exception:  # noqa: BLE001
        return []
    keys: list[str] = []
    seen: set[str] = set()
    for surf, slate_id, item_key, served_card_json in rows:
        bucket, arena_booked = bucket_for_grade(str(surf or ""), served_card_json)
        if arena_booked or bucket != "invite_link_pair":
            continue
        recorded_level = (
            served_card_json.get("grader_level")
            if isinstance(served_card_json, Mapping)
            else None
        )
        if isinstance(recorded_level, str) and recorded_level.strip():
            continue
        gkey = canonical_grade_key(str(surf or ""), str(slate_id or ""), str(item_key or ""))
        if gkey not in seen:
            seen.add(gkey)
            keys.append(gkey)
    return keys


def compute_legacy_label_paid_cents(payload: Any) -> int:
    """Extract cumulative ``recorded_cents`` from a legacy ``label-inbox:<uid>`` snapshot."""
    if not isinstance(payload, Mapping):
        return 0
    payments = payload.get("payments")
    if not isinstance(payments, list) or not payments:
        return 0
    last = payments[-1]
    if not isinstance(last, Mapping):
        return 0
    raw = last.get("recorded_cents", last.get("through_cents", 0))
    try:
        return max(0, int(raw or 0))
    except (TypeError, ValueError):
        return 0


def _empty_label_settlement_state() -> dict[str, Any]:
    return {
        "label_book_paid_cents": 0,
        "label_last_paid_at": None,
        "closed_day": "",
        "has_legacy_credits_payment": False,
        "work_ids": [],
        "settled_work_ids": set(),
        "settled_grade_keys": set(),
        "gkey_to_work_ids": {},
    }


def _label_cid_to_grade_key(payload: Mapping[str, Any]) -> dict[str, str]:
    """Map canonical ``label-inbox`` item IDs to ``label_cu:<batch>:<item_key>`` keys."""
    mapping: dict[str, str] = {}
    signals = payload.get("signals")
    if isinstance(signals, Mapping):
        for cid, sig in signals.items():
            if not isinstance(cid, str) or not cid or not isinstance(sig, Mapping):
                continue
            batch = str(sig.get("batch") or "")
            ikey = str(sig.get("key") or "")
            if batch and ikey:
                mapping[cid] = canonical_grade_key(LABEL_CU_SURFACE, batch, ikey)
    active = payload.get("active")
    if isinstance(active, Mapping):
        batch = str(active.get("batch") or "")
        items = active.get("items")
        if batch and isinstance(items, list):
            try:
                from app.utils import cu_label_inbox as inbox
            except Exception:  # noqa: BLE001
                inbox = None
            for item in items:
                if not isinstance(item, Mapping):
                    continue
                ikey = str(item.get("key") or "")
                task = item.get("task")
                if not ikey or not isinstance(task, Mapping) or inbox is None:
                    continue
                try:
                    cid = inbox.Exercise.model_validate(task).canonical_id()
                except Exception:  # noqa: BLE001
                    continue
                if cid:
                    mapping[cid] = canonical_grade_key(LABEL_CU_SURFACE, batch, ikey)
    return mapping


def _legacy_book_covered_cents(
    payload: Mapping[str, Any], p_closed: str, p_through: int
) -> Optional[int]:
    """Return cents already explained by ``credits`` and ``work`` on/before ``p_closed``."""
    from fractions import Fraction

    from app.utils import label_ledger as ledger

    credits = [r for r in (payload.get("credits") or ()) if isinstance(r, Mapping)]
    credits_total = 0
    for r in credits:
        try:
            credits_total += max(0, int(r.get("cents", 0) or 0))
        except (TypeError, ValueError):
            continue
    covered = min(credits_total, max(0, int(p_through)))
    work_rows = [r for r in (payload.get("work") or ()) if isinstance(r, Mapping)]
    if not work_rows:
        return covered
    try:
        work_frac = Fraction()
        schedules = payload.get("schedules") if isinstance(payload.get("schedules"), Mapping) else {}
        for row, amount, _, _ in ledger._days(dict(payload)):
            if str(row.get("day") or "") <= p_closed:
                work_frac += amount
            confirmed = row.get("confirmed")
            if confirmed and str(confirmed) <= p_closed:
                term = schedules.get(row.get("plan"))
                if isinstance(term, Mapping):
                    work_frac += Fraction(term.get("catch_bonus", 0))
        return covered + ledger._money(work_frac)["cents"]
    except (KeyError, ValueError, TypeError):
        return None


def _schedule_kind_rates_cents(sched: Any) -> dict[str, int]:
    """Map ledger kind -> rate in integer cents from a stored schedule."""
    from decimal import Decimal, InvalidOperation

    if not isinstance(sched, Mapping):
        return {}
    raw_rates = sched.get("rates")
    if not isinstance(raw_rates, Mapping):
        return {}
    out: dict[str, int] = {}
    for kind, val in raw_rates.items():
        try:
            out[str(kind)] = max(0, int((Decimal(str(val)) * 100).to_integral_value()))
        except (InvalidOperation, TypeError, ValueError):
            continue
    return out


def _legacy_entry_debit_cents(
    entry: Mapping[str, Any],
    window: Mapping[str, Any],
    fallback_cents: int,
    *,
    plan_kind_rates: Optional[Mapping[str, Any]] = None,
) -> int:
    """Rate charged against a legacy receipt's residual budget for one hydrated item.

    Priority order matches how ``01155f3738`` wrote legacy receipts:
    1. Explicit ``payment["schedule"]`` rates stored directly on the receipt.
    2. Frozen ``payment["legacy_plan_kind_rates"]`` stamped before any post-upgrade
       plan edit (keeps legacy receipts fixed across both raises and cuts).
    3. Live ``plan["rates"]`` from ``cu_label_inbox.read_plan`` (when no plan edit
       has occurred since the legacy receipt was recorded).
    4. Retained schedule rates from ``book["schedules"]`` (only when no plan exists).
    5. Caller-supplied fallback ``item_rate``.
    """
    from app.services import cu_label_inbox

    surf = str(entry.get("surface") or "").strip().lower()
    kind = cu_label_inbox._SURFACE_TO_LEDGER_KIND.get(surf)
    if kind:
        for source in (
            window.get("kind_rates"),
            window.get("legacy_plan_kind_rates"),
            plan_kind_rates,
            window.get("fallback_kind_rates"),
        ):
            if isinstance(source, Mapping) and kind in source:
                try:
                    return max(0, int(source[kind]))
                except (TypeError, ValueError):
                    continue
    return max(0, int(fallback_cents))


def extract_label_settlement_state(payload: Any) -> dict[str, Any]:
    """Extract exact item-level payment settlement metadata from ``label-inbox:<uid>``."""
    if not isinstance(payload, Mapping):
        return _empty_label_settlement_state()
    payments = payload.get("payments") if isinstance(payload.get("payments"), list) else []
    last = payments[-1] if payments and isinstance(payments[-1], Mapping) else {}
    paid_cents = compute_legacy_label_paid_cents(payload)
    closed_day = str(last.get("closed_day") or "") if last else ""
    last_paid_at = last.get("at") if isinstance(last.get("at"), str) else None
    has_legacy_credits_payment = bool(last and not closed_day and paid_cents > 0)

    cid_to_gkey = _label_cid_to_grade_key(payload)
    gkey_to_work_ids: dict[str, list[str]] = {}
    for cid, gkey in cid_to_gkey.items():
        gkey_to_work_ids.setdefault(gkey, []).append(cid)

    work_ids: list[str] = []
    settled_work_ids: set[str] = set()
    settled_grade_keys: set[str] = set()

    for payment in payments:
        if not isinstance(payment, Mapping):
            continue
        for fp in payment.get("settled_grade_fps") or []:
            if isinstance(fp, str) and fp:
                settled_work_ids.add(fp)
                mapped = cid_to_gkey.get(fp)
                if mapped:
                    settled_grade_keys.add(mapped)

    for row in payload.get("work") or []:
        if not isinstance(row, Mapping):
            continue
        rid = row.get("id")
        if isinstance(rid, str) and rid:
            work_ids.append(rid)
            rday = str(row.get("day") or "")
            if closed_day and rday and rday <= closed_day:
                settled_work_ids.add(rid)
                mapped = cid_to_gkey.get(rid)
                if mapped:
                    settled_grade_keys.add(mapped)

    through_cents = 0
    try:
        through_cents = max(0, int(last.get("through_cents", 0) or 0)) if last else 0
    except (TypeError, ValueError):
        through_cents = 0
    running_cents = 0
    for row in payload.get("credits") or []:
        if not isinstance(row, Mapping):
            continue
        rid = row.get("id")
        if not isinstance(rid, str) or not rid:
            continue
        work_ids.append(rid)
        try:
            row_cents = max(0, int(row.get("cents", 0) or 0))
        except (TypeError, ValueError):
            row_cents = 0
        running_cents += row_cents
        if through_cents > 0 and running_cents <= through_cents:
            settled_work_ids.add(rid)
            mapped = cid_to_gkey.get(rid)
            if mapped:
                settled_grade_keys.add(mapped)

    schedules = payload.get("schedules") if isinstance(payload.get("schedules"), Mapping) else {}
    work_rows = [r for r in (payload.get("work") or ()) if isinstance(r, Mapping)]
    legacy_hydrated_windows: list[dict[str, Any]] = []
    cumulative_legacy_residual = 0
    for payment in payments:
        if not isinstance(payment, Mapping):
            continue
        p_closed = str(payment.get("closed_day") or "")
        # New receipts from record_paid always carry the "settled_grade_fps" key
        # (even when empty). Older receipts created before this key existed may
        # cover hydrated items whose residual cents are not in ``work`` or
        # ``credits`` (including when the plan start date changed before the
        # legacy confirmation).
        if not p_closed or "settled_grade_fps" in payment:
            continue
        p_start = str(payment.get("legacy_plan_start_day") or "")
        explicit_sched: Optional[Mapping[str, Any]] = None
        fallback_sched: Optional[Mapping[str, Any]] = None
        sched_id = str(payment.get("schedule") or "")
        raw_sched = schedules.get(sched_id) if sched_id else None
        if isinstance(raw_sched, Mapping):
            explicit_sched = raw_sched
            if not p_start:
                p_start = str(raw_sched.get("start_day") or "")
        if not p_start and schedules:
            candidates = sorted(
                (
                    (str(s.get("start_day") or ""), s)
                    for s in schedules.values()
                    if isinstance(s, Mapping)
                    and s.get("start_day")
                    and str(s.get("start_day") or "") <= p_closed
                ),
                key=lambda pair: pair[0],
            )
            if candidates:
                p_start, fallback_sched = candidates[0]
        try:
            p_rec = int(payment.get("recorded_cents", 0) or 0)
        except (TypeError, ValueError):
            p_rec = 0
        try:
            p_through = int(payment.get("through_cents", 0) or 0)
        except (TypeError, ValueError):
            p_through = 0
        p_amt_raw = payment.get("amount")
        try:
            p_amt = int(p_amt_raw.get("cents", 0) or 0) if isinstance(p_amt_raw, Mapping) else 0
        except (TypeError, ValueError):
            p_amt = 0
        if p_rec > 0 or p_amt > 0:
            has_work_on_or_before = bool(
                work_rows
                and any(
                    str(r.get("day") or "") and str(r.get("day") or "") <= p_closed
                    for r in work_rows
                )
            )
            effective_recorded = p_rec if "recorded_cents" in payment else p_amt
            book_covered = _legacy_book_covered_cents(payload, p_closed, p_through)
            win_residual: Optional[int] = None
            if book_covered is not None:
                total_residual = max(0, effective_recorded - book_covered)
                win_residual = max(0, total_residual - cumulative_legacy_residual)
                cumulative_legacy_residual = max(cumulative_legacy_residual, total_residual)
            raw_legacy_rates = payment.get("legacy_plan_kind_rates")
            frozen_legacy_kind_rates: dict[str, int] = {}
            if isinstance(raw_legacy_rates, Mapping):
                for rk, rv in raw_legacy_rates.items():
                    try:
                        frozen_legacy_kind_rates[str(rk)] = max(0, int(rv))
                    except (TypeError, ValueError):
                        continue
            legacy_hydrated_windows.append(
                {
                    "closed_day": p_closed,
                    "start_day": p_start,
                    "has_work_on_or_before": has_work_on_or_before,
                    "residual_cents": win_residual,
                    "explicit_schedule": explicit_sched is not None,
                    "kind_rates": _schedule_kind_rates_cents(explicit_sched),
                    "legacy_plan_kind_rates": frozen_legacy_kind_rates,
                    "fallback_kind_rates": _schedule_kind_rates_cents(fallback_sched),
                }
            )
    return {
        "label_book_paid_cents": paid_cents,
        "label_last_paid_at": last_paid_at,
        "closed_day": closed_day,
        "has_legacy_credits_payment": has_legacy_credits_payment,
        "legacy_hydrated_windows": legacy_hydrated_windows,
        "legacy_hydrated_closed_day": legacy_hydrated_windows[-1]["closed_day"] if legacy_hydrated_windows else "",
        "legacy_plan_start_day": "",
        "legacy_plan_kind_rates": {},
        "work_ids": work_ids,
        "settled_work_ids": settled_work_ids,
        "settled_grade_keys": settled_grade_keys,
        "gkey_to_work_ids": gkey_to_work_ids,
    }


async def load_label_inbox_settlement_state(
    db: AsyncSession, user_id: int
) -> dict[str, Any]:
    """Read ``label-inbox:<uid>`` settlement metadata without mutating it."""
    try:
        from app.services import cu_label_inbox

        read = await cu_label_inbox.read_snapshot(
            db,
            f"{cu_label_inbox.ROOT}{int(user_id)}",
            expected_version=cu_label_inbox.SCHEMA,
            max_age_s=float("inf"),
        )
        if read.ok and read.envelope is not None:
            state = extract_label_settlement_state(read.envelope.payload)
            windows = state.get("legacy_hydrated_windows") or []
            if any(
                not w.get("start_day")
                or (not w.get("explicit_schedule") and not w.get("legacy_plan_kind_rates"))
                for w in windows
            ):
                try:
                    plan, _ = await cu_label_inbox.read_plan(db)
                    if any(not w.get("start_day") for w in windows):
                        state["legacy_plan_start_day"] = str((plan or {}).get("start_day") or "")
                    state["legacy_plan_kind_rates"] = _schedule_kind_rates_cents(plan)
                except Exception:  # noqa: BLE001 — optional plan lookup
                    if any(not w.get("start_day") for w in windows):
                        state["legacy_plan_start_day"] = ""
                    state["legacy_plan_kind_rates"] = {}
            return state
    except Exception:  # noqa: BLE001 — optional legacy read
        return _empty_label_settlement_state()
    return _empty_label_settlement_state()


async def load_legacy_label_paid_cents(db: AsyncSession, user_id: int) -> int:
    """Read legacy ``label-inbox:<uid>`` payment totals without modifying that document."""
    state = await load_label_inbox_settlement_state(db, user_id)
    return int(state["label_book_paid_cents"])


def _fingerprint_grade(surface: str, slate_id: str, item_key: str) -> str:
    from app.utils.durable_state import checksum_payload

    return checksum_payload([surface, slate_id, item_key])


def compute_unified_balance(
    *,
    profile: Mapping[str, Any],
    work: Mapping[str, Any],
    rate_cents: int,
    label_state: Optional[Mapping[str, Any]] = None,
    legacy_label_paid_cents: Optional[int] = None,
    earned_fallback_rate_cents: Optional[int] = None,
) -> dict[str, Any]:
    """Compute one unified owed / paid / earned view with item-level settlement tracking."""
    safe_rate = max(0, int(rate_cents))
    fallback_rate = (
        max(0, int(earned_fallback_rate_cents))
        if earned_fallback_rate_cents is not None
        else safe_rate
    )
    default_extra_rate = safe_rate if safe_rate > 0 else fallback_rate
    base_unpaid = max(0, int(profile.get("unpaid_balance_cents", 0) or 0))
    base_paid = max(0, int(profile.get("lifetime_paid_cents", 0) or 0))
    settled_keys = set(profile.get("settled_grade_keys") or [])
    booked_rates_raw = profile.get("booked_extra_rates")
    booked_rates: Mapping[str, Any] = booked_rates_raw if isinstance(booked_rates_raw, Mapping) else {}

    eff_label = dict(label_state) if isinstance(label_state, Mapping) else _empty_label_settlement_state()
    if legacy_label_paid_cents is not None and "label_book_paid_cents" not in (label_state or {}):
        eff_label["label_book_paid_cents"] = max(0, int(legacy_label_paid_cents))
    label_paid = max(0, int(eff_label.get("label_book_paid_cents", 0) or 0))
    label_settled_work_ids = {str(x) for x in (eff_label.get("settled_work_ids") or ()) if x}
    label_settled_grade_keys = {str(x) for x in (eff_label.get("settled_grade_keys") or ()) if x}
    gkey_to_work_ids: Mapping[str, list[str]] = (
        eff_label.get("gkey_to_work_ids")
        if isinstance(eff_label.get("gkey_to_work_ids"), Mapping)
        else {}
    )

    entries = work.get("extra_entries")
    unsettled_extra_keys: list[str] = []
    unsettled_label_keys: list[str] = []
    unsettled_label_fingerprints: list[str] = []
    unsettled_extra_items_detail: list[dict[str, Any]] = []
    unsettled_extra_cents = 0
    unsettled_label_cents = 0

    if isinstance(entries, list):
        legacy_windows = eff_label.get("legacy_hydrated_windows")
        if not isinstance(legacy_windows, list) and eff_label.get("legacy_hydrated_closed_day"):
            legacy_windows = [
                {
                    "closed_day": str(eff_label.get("legacy_hydrated_closed_day") or ""),
                    "start_day": str(eff_label.get("legacy_plan_start_day") or ""),
                }
            ]
        legacy_default_start_day = str(eff_label.get("legacy_plan_start_day") or "")
        legacy_plan_kind_rates = (
            eff_label.get("legacy_plan_kind_rates")
            if isinstance(eff_label.get("legacy_plan_kind_rates"), Mapping)
            else {}
        )
        hydratable_surfaces = (
            {"label_triage", "label_compare", "label_claim", "label_outside_100", "discover", "discover_groupings"}
            | LABEL_CU_SURFACES
        )

        # Pre-pass: match legacy pre-upgrade receipts (without settled_grade_fps)
        # against eligible hydrated items using the receipt's residual cents
        # (recorded_cents minus work/credits covered on/before closed_day).
        # Pass 1 covers in-window items oldest-first; Pass 2 only covers items
        # earlier than win_start (newest-first) when residual cents still remain
        # (plan start moved backward before the legacy confirmation).
        def _entry_rate(entry_obj: Mapping[str, Any], gkey_val: str) -> int:
            if gkey_val in booked_rates:
                try:
                    return max(0, int(booked_rates[gkey_val]))
                except (TypeError, ValueError):
                    return default_extra_rate
            return default_extra_rate

        eligible_candidates: list[tuple[Mapping[str, Any], str, str, str, int]] = []
        for entry in entries:
            gkey = str(entry.get("key") or "")
            if not gkey or gkey in settled_keys:
                continue
            is_label = bool(entry.get("is_label", False))
            if not is_label:
                continue
            fp = _fingerprint_grade(
                str(entry.get("surface") or ""),
                str(entry.get("slate_id") or ""),
                str(entry.get("item_key") or ""),
            )
            if fp in label_settled_work_ids or gkey in label_settled_grade_keys:
                continue
            surf = str(entry.get("surface") or "").strip().lower()
            pt_day = str(entry.get("pt_day") or "")
            if pt_day and surf in hydratable_surfaces:
                eligible_candidates.append((entry, gkey, pt_day, fp, _entry_rate(entry, gkey)))

        legacy_covered_gkeys: set[str] = set()
        if legacy_windows and eligible_candidates:
            for w in legacy_windows:
                if not isinstance(w, Mapping):
                    continue
                win_closed = str(w.get("closed_day") or "")
                win_start = str(w.get("start_day") or "") or legacy_default_start_day
                if not win_closed:
                    continue
                if "residual_cents" in w and w.get("residual_cents") is not None:
                    try:
                        remaining = max(0, int(w["residual_cents"]))
                    except (TypeError, ValueError):
                        remaining = 0
                    if remaining <= 0:
                        continue
                    in_window = [
                        c for c in eligible_candidates
                        if c[1] not in legacy_covered_gkeys
                        and c[2] <= win_closed
                        and (not win_start or c[2] >= win_start)
                    ]
                    for entry, gkey, _pt_day, _fp, item_rate in in_window:
                        debit = _legacy_entry_debit_cents(
                            entry, w, item_rate, plan_kind_rates=legacy_plan_kind_rates
                        )
                        if debit > 0 and debit <= remaining:
                            legacy_covered_gkeys.add(gkey)
                            remaining -= debit
                    if win_start and remaining > 0:
                        before_window = sorted(
                            (
                                c for c in eligible_candidates
                                if c[1] not in legacy_covered_gkeys and c[2] < win_start
                            ),
                            key=lambda c: c[2],
                            reverse=True,
                        )
                        for entry, gkey, _pt_day, _fp, item_rate in before_window:
                            debit = _legacy_entry_debit_cents(
                                entry, w, item_rate, plan_kind_rates=legacy_plan_kind_rates
                            )
                            if debit > 0 and debit <= remaining:
                                legacy_covered_gkeys.add(gkey)
                                remaining -= debit
                else:
                    for _entry, gkey, pt_day, _fp, _item_rate in eligible_candidates:
                        if gkey in legacy_covered_gkeys or pt_day > win_closed:
                            continue
                        if win_start:
                            if pt_day >= win_start:
                                legacy_covered_gkeys.add(gkey)
                        elif not w.get("has_work_on_or_before"):
                            legacy_covered_gkeys.add(gkey)

        for entry in entries:
            gkey = str(entry.get("key") or "")
            if not gkey or gkey in settled_keys:
                continue
            is_label = bool(entry.get("is_label", False))
            fp = (
                _fingerprint_grade(
                    str(entry.get("surface") or ""),
                    str(entry.get("slate_id") or ""),
                    str(entry.get("item_key") or ""),
                )
                if is_label
                else ""
            )
            if is_label and (
                fp in label_settled_work_ids
                or gkey in label_settled_grade_keys
                or gkey in legacy_covered_gkeys
            ):
                continue
            item_rate = _entry_rate(entry, gkey)
            unsettled_extra_keys.append(gkey)
            unsettled_extra_cents += item_rate
            matching_work_ids = (
                sorted({fp, *(str(w) for w in gkey_to_work_ids.get(gkey, ()) if w)})
                if is_label
                else []
            )
            unsettled_extra_items_detail.append(
                {
                    "key": gkey,
                    "rate_cents": item_rate,
                    "is_label": is_label,
                    "fingerprint": fp,
                    "label_work_ids": matching_work_ids,
                }
            )
            if is_label:
                unsettled_label_keys.append(gkey)
                unsettled_label_cents += item_rate
                unsettled_label_fingerprints.append(fp)
        extra_unpaid_items = len(unsettled_extra_keys)
    else:
        # Backward-compat path for unit tests supplying only ``extra_items``.
        credited_extra = max(0, int(profile.get("extra_credited_items", 0) or 0))
        extra_items = max(0, int(work.get("extra_items", 0) or 0))
        extra_unpaid_items = max(0, extra_items - credited_extra)
        unsettled_extra_cents = extra_unpaid_items * default_extra_rate

    owed_cents = base_unpaid + unsettled_extra_cents
    lifetime_paid_cents = base_paid + label_paid
    lifetime_earned_cents = lifetime_paid_cents + owed_cents

    payouts = [p for p in (profile.get("recent_payouts") or []) if isinstance(p, Mapping)]
    paid_at_candidates = [
        v
        for v in (
            payouts[-1].get("at") if payouts else None,
            eff_label.get("label_last_paid_at"),
        )
        if isinstance(v, str) and v
    ]
    last_paid_at = max(paid_at_candidates) if paid_at_candidates else None
    last_active_candidates = [
        v for v in (profile.get("last_active_at"), work.get("last_graded_at")) if isinstance(v, str) and v
    ]
    last_active_at = max(last_active_candidates) if last_active_candidates else None

    unpaid_arena_items = max(0, int(profile.get("unpaid_arena_items", 0) or 0))
    if base_unpaid > 0 and unpaid_arena_items == 0:
        unpaid_arena_items = int(work.get("arena_booked_items", 0) or 0) or (1 if base_unpaid > 0 else 0)
    items_since_last_paid = unpaid_arena_items + extra_unpaid_items

    return {
        "extra_unpaid_items": extra_unpaid_items,
        "extra_unpaid_cents": unsettled_extra_cents,
        "unsettled_extra_keys": unsettled_extra_keys,
        "unsettled_extra_items_detail": unsettled_extra_items_detail,
        "unsettled_label_keys": unsettled_label_keys,
        "unsettled_label_cents": unsettled_label_cents,
        "unsettled_label_fingerprints": unsettled_label_fingerprints,
        "unpaid_arena_items": unpaid_arena_items,
        "items_since_last_paid": items_since_last_paid,
        "label_book_paid_cents": label_paid,
        "owed_cents": owed_cents,
        "lifetime_paid_cents": lifetime_paid_cents,
        "lifetime_earned_cents": lifetime_earned_cents,
        "last_paid_at": last_paid_at,
        "last_active_at": last_active_at,
        "recent_payouts": [dict(p) for p in payouts[-10:]],
    }


def format_by_surface(by_bucket: Mapping[str, int]) -> list[dict[str, Any]]:
    """Stable, highest-count-first list of work buckets for UI display."""
    preferred_order = [
        "invite_link_pair",
        "arena_duel",
        "label_triage",
        "label_compare",
        "label_claim",
        "label_fun_choice",
        "label_search",
        "label_cu",
        "label_private_draft",
        "discover",
        "grouping",
        "pair",
        "size_pairs",
    ]
    order_rank = {k: i for i, k in enumerate(preferred_order)}
    items = [
        {"key": str(k), "label": label_for_bucket(str(k)), "count": int(v)}
        for k, v in by_bucket.items()
        if int(v) > 0
    ]
    items.sort(key=lambda row: (order_rank.get(row["key"], 999), -row["count"], row["label"]))
    return items


async def build_helper_row(
    db: AsyncSession,
    *,
    user: User,
    config: dict[str, Any],
    work: Optional[dict[str, Any]],
    today_pt_iso: str,
) -> dict[str, Any]:
    """Assemble one helper's unified record using ``taste_arena_service`` state + all grades."""
    from app.services import taste_arena_service as arena

    uid = int(user.id)
    stored_level = normalize_access_level(getattr(user, "access_level", None))
    eff_level = effective_access_level(user)
    rate_cents = arena._rate_for_user(config, uid, stored_level)
    profile = await arena.load_profile(db, uid, today_str=today_pt_iso)
    label_state = await load_label_inbox_settlement_state(db, uid)
    work_summary = work or _empty_work_summary()
    balance = compute_unified_balance(
        profile=profile,
        work=work_summary,
        rate_cents=rate_cents,
        label_state=label_state,
        earned_fallback_rate_cents=arena._fallback_earned_rate_for_user(config, uid, stored_level),
    )

    display_name = (getattr(user, "display_name", None) or "").strip() or (user.email or f"User {uid}")
    daily_counts = profile.get("daily_counts") or {}
    today_d = datetime.fromisoformat(today_pt_iso).date()
    week_days = {(today_d - timedelta(days=i)).isoformat() for i in range(7)}
    arena_7d = sum(int(v) for k, v in daily_counts.items() if k in week_days)
    total_items = max(int(work_summary["total_items"]), int(profile.get("duels_total", 0)))
    items_today = max(int(work_summary["items_today"]), int(profile.get("duels_today", 0)))
    items_7d = max(int(work_summary["items_7d"]), arena_7d)

    has_explicit_rate = str(uid) in (config.get("helper_rates") or {})
    return {
        "user_id": uid,
        "display_name": display_name,
        "email": user.email,
        "access_level": stored_level,
        "effective_level": eff_level,
        "rate_cents": rate_cents,
        "rate_is_custom": has_explicit_rate,
        "owed_cents": balance["owed_cents"],
        "lifetime_earned_cents": balance["lifetime_earned_cents"],
        "lifetime_paid_cents": balance["lifetime_paid_cents"],
        "last_paid_at": balance["last_paid_at"],
        "last_active_at": balance["last_active_at"],
        "total_items": total_items,
        "items_today": items_today,
        "items_7d": items_7d,
        "items_since_last_paid": balance["items_since_last_paid"],
        "arena_booked_items": int(work_summary["arena_booked_items"]),
        "extra_items": int(work_summary["extra_items"]),
        "free_items": int(work_summary.get("free_items", 0)),
        "by_surface": format_by_surface(work_summary["by_bucket"]),
        "recent_payouts": balance["recent_payouts"],
    }


async def list_unified_helpers(db: AsyncSession) -> dict[str, Any]:
    """Return summary totals + unified helper rows for ``/admin/access``."""
    from app.services import taste_arena_service as arena

    day = arena.today_pt_str()
    config = await arena.load_config(db)

    users = list(
        (await db.execute(select(User).order_by(User.id.asc()))).scalars().all()
    )
    user_levels: dict[int, str] = {}
    free_keys_by_uid: dict[int, set[str]] = {}
    paid_keys_by_uid: dict[int, set[str]] = {}
    for user in users:
        uid = int(user.id)
        if effective_access_level(user) == "owner":
            continue
        user_levels[uid] = normalize_access_level(getattr(user, "access_level", None))
        prof = await arena.load_profile(db, uid, today_str=day)
        raw_free = prof.get("free_grade_keys") or []
        if raw_free:
            free_keys_by_uid[uid] = {str(k) for k in raw_free if k}
        raw_paid = set(str(k) for k in (prof.get("paid_grade_keys") or []) if k)
        raw_paid.update(str(k) for k in (prof.get("booked_extra_rates") or {}).keys() if k)
        if raw_paid:
            paid_keys_by_uid[uid] = raw_paid

    work_by_uid = await load_work_summaries(
        db,
        user_levels=user_levels,
        free_grade_keys_by_uid=free_keys_by_uid,
        paid_grade_keys_by_uid=paid_keys_by_uid,
        today_pt_iso=day,
    )

    helpers: list[dict[str, Any]] = []
    for user in users:
        uid = int(user.id)
        eff_level = effective_access_level(user)
        if eff_level == "owner":
            continue
        stored_level = user_levels[uid]
        is_helper_role = stored_level in ("labeler", "admin", "friend") or eff_level in ("labeler", "admin", "friend")
        has_work = uid in work_by_uid and work_by_uid[uid]["total_items"] > 0
        if not (is_helper_role or has_work):
            continue
        row = await build_helper_row(
            db,
            user=user,
            config=config,
            work=work_by_uid.get(uid),
            today_pt_iso=day,
        )
        # A removed friend (set to reader) with zero balance and zero paid history stays out of payouts.
        if stored_level == "reader" and eff_level == "reader" and row["owed_cents"] == 0 and row["lifetime_paid_cents"] == 0:
            continue
        helpers.append(row)

    helpers.sort(
        key=lambda row: (
            -(1 if row["owed_cents"] > 0 else 0),
            -row["owed_cents"],
            -row["total_items"],
            row["user_id"],
        )
    )
    return {
        "summary": {
            "total_owed_cents": sum(int(h["owed_cents"]) for h in helpers),
            "total_paid_cents": sum(int(h["lifetime_paid_cents"]) for h in helpers),
            "active_helpers_count": sum(1 for h in helpers if h["total_items"] > 0),
            "helpers_count": len(helpers),
        },
        "helpers": helpers,
        "default_helper_rate_cents": int(config.get("default_rate_cents", arena.DEFAULT_HELPER_RATE_CENTS)),
    }
