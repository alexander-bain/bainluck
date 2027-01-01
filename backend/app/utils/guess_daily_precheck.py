"""Night-before live-market precheck for tomorrow's PT /guess set (c7737226608 item 3).

Runs the real ``build_daily_pack`` gate against tomorrow's scheduled (or staged
draft) set the evening before midnight PT. When any step is short, logs loudly
and files one deduped ``alert-intake`` issue with slot ids and refusal codes
only (never card copy), closing it automatically if a subsequent pass is green.
"""

from __future__ import annotations

import hashlib
import logging
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Mapping, Optional, Sequence

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import GuessDailyEdition
from app.utils.guess_daily import (
    _STEP_KEYS,
    PT_TZ,
    GuessEditionUnavailableError,
    _build_stock_pack,
    _collect_bank_resolution_report,
    _is_draft_edition,
    _recent_frozen_bank_fps,
    _repair_written_pack,
    _schedule_market_ids,
    build_daily_pack,
    load_daily_schedule,
    load_site_market_details,
    resolve_card_from_markets,
    synthesize_daily_schedule_day,
    today_pt,
)
from app.utils.guess_day_rules import day_rule_faults

logger = logging.getLogger(__name__)

_PRECHECK_MARKER = "daily-precheck-fingerprint"
_STEP_PLAYABLE_FLOOR = 5
_FREEZE_MINUTE_PT = 5
_WRITER_FAILURE_REASONS = frozenset({
    "llm_client_unavailable",
    "candidate_load_statement_timeout",
    "soft_time_limit_exceeded",
    "insufficient_valid_cards",
    "no_candidate_markets",
    "token_ceiling_reached",
    "empty_day_plan",
    "second_look_unavailable",
    "llm_refused",
    "provider_refused",
    "second_look_refused",
    "cut off before any plan was written",
    "cut off before any card was written",
    "cut off between cards",
})
_NUMERIC_PART_RE = re.compile(r"^\d+(?:\.\d+)?h?$")
_BUILDER_STEP_RE = re.compile(r"\bstep '([a-z]+)'")


def _precheck_fingerprint(day_pt: date) -> str:
    return hashlib.sha256(f"daily-precheck:{day_pt.isoformat()}".encode("utf-8")).hexdigest()[:12]


def _freeze_moment_utc(day_pt: date) -> datetime:
    """Return the PT freeze moment shortly after midnight Pacific on ``day_pt``."""
    return datetime(
        day_pt.year, day_pt.month, day_pt.day, 0, _FREEZE_MINUTE_PT, tzinfo=PT_TZ
    ).astimezone(timezone.utc)


def _sanitize_refusal_reason(reason: str) -> str:
    """Keep reason code and numeric tokens only; replace any text label with ``redacted``."""
    parts = str(reason or "unplayable").split(":")
    code = parts[0] if parts and re.fullmatch(r"[A-Za-z0-9_]+", parts[0]) else "unplayable"
    sanitized = [code]
    for part in parts[1:]:
        sanitized.append(part if _NUMERIC_PART_RE.fullmatch(part) else "redacted")
    return ":".join(sanitized)


def _step_from_builder_error(error: str) -> Optional[str]:
    m = _BUILDER_STEP_RE.search(error or "")
    if m and m.group(1) in _STEP_KEYS:
        return m.group(1)
    return None


def _staged_writer_failure(pack: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """Read only aggregate codes from a failed draft. Provider errors can contain card copy."""
    metrics = pack.get("writer_metrics")
    if not isinstance(metrics, Mapping):
        metrics = {}
    raw = pack.get("writer_failure_reason") or metrics.get("stopped_reason")
    if not isinstance(raw, str) or not raw.strip():
        return None, None
    reason = raw.strip().partition(":")[0]
    code = reason.replace(" ", "_") if reason in _WRITER_FAILURE_REASONS else "unclassified"
    step = metrics.get("assembly_failed_step")
    return code, step if isinstance(step, str) and step in _STEP_KEYS else None


def _step_summary(
    day_pt: date,
    entry: Mapping[str, Any],
    market_details: Mapping[int, Mapping[str, Any]],
    now: datetime,
) -> dict[str, dict[str, int]]:
    """Count playable primaries and spares per step without loosening builder rules."""
    day_str = day_pt.isoformat()
    step_cards = entry.get("step_cards") or {}
    spares = entry.get("spares") or {}
    out: dict[str, dict[str, int]] = {}
    for step in _STEP_KEYS:
        prim_ok = 0
        prim_list = step_cards.get(step) or ()
        for tmpl in prim_list:
            if isinstance(tmpl, Mapping) and resolve_card_from_markets(
                tmpl, market_details, now, day_seed=day_str
            ) is not None:
                prim_ok += 1
        spare_ok = 0
        spare_list = spares.get(step) or ()
        for tmpl in spare_list:
            if isinstance(tmpl, Mapping) and resolve_card_from_markets(
                tmpl, market_details, now, day_seed=day_str
            ) is not None:
                spare_ok += 1
        total_ok = prim_ok + spare_ok
        out[step] = {
            "primaries_playable": prim_ok,
            "primaries_total": len(prim_list),
            "spares_playable": spare_ok,
            "spares_total": len(spare_list),
            "total_playable": total_ok,
            "short_by": max(0, _STEP_PLAYABLE_FLOOR - total_ok),
        }
    return out


def _format_issue_body(
    *,
    day_str: str,
    fingerprint: str,
    source: str,
    error: str,
    step_counts: Mapping[str, Mapping[str, int]],
    refusals: Mapping[str, str],
    fallback_ready: Optional[bool],
    fallback_error: Optional[str],
    builder_step: Optional[str] = None,
    rule_faults: Sequence[str] = (),
) -> str:
    lines = [
        "**PILLAR: TRUTH · SHIP:** tomorrow's Daily set is verified against live markets the night before, so a short step alerts hours before midnight instead of serving 503 on a player's first tap.",
        "",
        f"Tomorrow's PT Daily check failed for **`{day_str}`** (source=`{source}`). Slot ids and reason codes only (no card copy).",
        "",
        f"**Builder error:** `{error}`",
        "",
        "| Step | Playable primaries | Playable spares | Total playable | Short by |",
        "|---|---|---|---|---|",
    ]
    for step in _STEP_KEYS:
        c = step_counts.get(step) or {}
        short_val = c.get("short_by", 0)
        short_cell = "builder short" if short_val == 0 and step == builder_step else str(short_val)
        lines.append(
            f"| `{step}` | {c.get('primaries_playable', 0)}/{c.get('primaries_total', 0)} "
            f"| {c.get('spares_playable', 0)}/{c.get('spares_total', 0)} "
            f"| {c.get('total_playable', 0)} | {short_cell} |"
        )
    if refusals:
        lines.extend(["", "**Refused slots:**", "| Slot id | Reason code |", "|---|---|"])
        for cid, reason in sorted(refusals.items()):
            lines.append(f"| `{cid}` | `{reason}` |")
    if fallback_ready is True:
        lines.append("\n**Call 116 stock fallback check:** currently builds 15/15.")
    elif fallback_ready is False:
        lines.append(f"\n**Call 116 stock fallback check:** ALSO failing (`{fallback_error or 'unavailable'}`).")
    if rule_faults:
        lines.extend(["", "**Writing rules broken in the set that would be served, as it is written:**"])
        lines.extend(f"- `{fault}`" for fault in rule_faults)
    lines.append("")
    lines.append(f"`{_PRECHECK_MARKER}:{fingerprint}`  (dedupe key for `{day_str}` PT daily precheck)")
    return "\n".join(lines)


def _broken_day_rules(
    day_str: str,
    source: str,
    entry: Mapping[str, Any],
    details: Mapping[int, Mapping[str, Any]],
) -> list[str]:
    """The writers' countable rules this set breaks, by slot (#15070).

    A playable set can still break them. Counting is a remark beside the live-market
    check, so a fault in the count never costs that check its answer.
    """
    try:
        faults = day_rule_faults(entry, details)
    except Exception:
        logger.exception("Daily rules could not be counted for %s PT", day_str)
        return []
    if faults:
        logger.warning(
            "Daily set for %s PT breaks the writers' rules (source=%s): %s",
            day_str,
            source,
            "; ".join(faults),
        )
    return faults


async def precheck_tomorrow_daily_pack(
    db: AsyncSession,
    *,
    target_day: Optional[date] = None,
    now_utc: Optional[datetime] = None,
    schedule: Optional[Mapping[str, Any]] = None,
    market_details: Optional[Mapping[int, Mapping[str, Any]]] = None,
    file_issues: bool = True,
    open_issues: Any = None,
) -> dict[str, Any]:
    """Verify tomorrow's PT /guess set against live markets without mutating DB state."""
    from app.tasks.sentinel_filing import reconcile_issue

    now = now_utc or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    day = target_day or (today_pt(now) + timedelta(days=1))
    day_str = day.isoformat()
    freeze_at = _freeze_moment_utc(day)
    fingerprint = _precheck_fingerprint(day)

    existing = None
    try:
        existing = await db.scalar(
            select(GuessDailyEdition).where(GuessDailyEdition.day_pt == day)
        )
    except (OperationalError, ProgrammingError):
        existing = None

    if existing is not None and not _is_draft_edition(existing):
        filing = (
            reconcile_issue(
                red=False,
                fingerprint=fingerprint,
                marker_key=_PRECHECK_MARKER,
                open_issues=open_issues,
                green_comment=f"Daily pack precheck resolved: `{day_str}` PT edition is frozen.",
            )
            if file_issues
            else {"action": "disabled"}
        )
        return {
            "terminal": "complete",
            "status": "already_frozen",
            "day_pt": day_str,
            "source": "frozen",
            "red": False,
            "filing": filing,
        }

    sched = schedule if schedule is not None else load_daily_schedule()
    raw_day_entry = (sched.get("days") or {}).get(day_str)
    kept_draft_entry: Optional[Mapping[str, Any]] = None
    writer_failure_reason = assembly_failed_step = None
    if existing is not None and _is_draft_edition(existing) and isinstance(existing.pack_json, Mapping):
        raw_draft = existing.pack_json.get("draft_day_entry")
        if isinstance(raw_draft, Mapping):
            kept_draft_entry = raw_draft

    selected: dict[str, list[Mapping[str, Any]]] = {}

    async def _build_error(
        candidate: Mapping[str, Any],
        candidate_details: dict[int, Mapping[str, Any]],
        kind: str,
    ) -> Optional[str]:
        """Apply the same repairs as freeze and retain the winning templates for the rule count."""
        try:
            if kind == "stock_bank":
                await _build_stock_pack(
                    db, day, candidate, candidate_details, freeze_at, selected,
                    seeded_fallback=lambda: synthesize_daily_schedule_day(
                        day, sched, extra_recent_fps=extra_recent, market_details=market_details,
                        allow_scheduled_target=isinstance(raw_day_entry, Mapping), _seeded_only=True,
                    ),
                )
            else:
                build_daily_pack(day, candidate, candidate_details, freeze_at, selected)
            return None
        except GuessEditionUnavailableError as exc:
            if kind == "written_draft":
                result = await _repair_written_pack(
                    db,
                    day,
                    candidate,
                    sched,
                    candidate_details,
                    freeze_at,
                    failure=exc,
                    load_missing=market_details is None,
                    selected_out=selected,
                )
                if result is not None:
                    return None
            return str(exc.__cause__ or exc)

    def _served(original: Mapping[str, Any]) -> Mapping[str, Any]:
        return {"step_cards": selected} if selected else original

    entry: Optional[Mapping[str, Any]]
    source: str
    if isinstance(raw_day_entry, Mapping):
        entry = raw_day_entry
        source = "schedule"
    elif kept_draft_entry is not None:
        entry = kept_draft_entry
        source = "written_draft"
    else:
        entry = None
        source = "none"

    if entry is None:
        error = f"No scheduled entry or staged written draft configured for {day_str} PT."
        if existing is not None:
            writer_failure_reason, assembly_failed_step = _staged_writer_failure(existing.pack_json)
            if writer_failure_reason:
                error += f" Recorded writer failure ({writer_failure_reason})."
            if assembly_failed_step:
                error += f" Assembly failed at the {assembly_failed_step} step."
        step_counts = {
            s: {
                "primaries_playable": 0,
                "primaries_total": 0,
                "spares_playable": 0,
                "spares_total": 0,
                "total_playable": 0,
                "short_by": _STEP_PLAYABLE_FLOOR,
            }
            for s in _STEP_KEYS
        }
        refusals: dict[str, str] = {}
        red = True
    else:
        market_ids = _schedule_market_ids(entry)
        details = (
            dict(market_details)
            if market_details is not None
            else await load_site_market_details(db, market_ids)
        )
        error = await _build_error(entry, details, source) or ""
        red = bool(error)
        refusals = {}
        if red:
            _, raw_refusals = _collect_bank_resolution_report(day, entry, details, freeze_at)
            refusals = {cid: _sanitize_refusal_reason(r) for cid, r in raw_refusals.items()}
        step_counts = _step_summary(day, entry, details, freeze_at)

    rule_faults: list[str] = []
    if not red:
        rule_faults = _broken_day_rules(day_str, source, _served(entry), details)
        filing = (
            reconcile_issue(
                red=False,
                fingerprint=fingerprint,
                marker_key=_PRECHECK_MARKER,
                open_issues=open_issues,
                green_comment=f"Daily pack precheck passed for `{day_str}` PT (`source={source}`).",
            )
            if file_issues
            else {"action": "disabled"}
        )
        return {
            "terminal": "complete",
            "status": "green",
            "day_pt": day_str,
            "source": source,
            "red": False,
            "rule_faults": rule_faults,
            "step_counts": step_counts,
            "filing": filing,
        }

    # Check backup readiness (written draft or Call 116 stock fallback) without writing.
    fallback_ready: Optional[bool] = None
    fallback_error: Optional[str] = None
    if source == "schedule" and kept_draft_entry is not None:
        draft_details = (
            dict(market_details)
            if market_details is not None
            else await load_site_market_details(db, _schedule_market_ids(kept_draft_entry))
        )
        draft_error = await _build_error(kept_draft_entry, draft_details, "written_draft")
        if draft_error is None:
            fallback_ready = True
        else:
            fallback_error = f"written_draft:{draft_error}"

    if fallback_ready is None:
        try:
            extra_recent = await _recent_frozen_bank_fps(
                db, day, schedule=sched, market_details=market_details
            )
        except (OperationalError, ProgrammingError):
            extra_recent = set()
        bank_entry = synthesize_daily_schedule_day(
            day,
            sched,
            extra_recent_fps=extra_recent,
            market_details=market_details,
            allow_scheduled_target=isinstance(raw_day_entry, Mapping),
        )
        if not isinstance(bank_entry, Mapping):
            fallback_ready = False
            fallback_error = "stock_bank_insufficient"
        else:
            bank_details = (
                dict(market_details)
                if market_details is not None
                else await load_site_market_details(db, _schedule_market_ids(bank_entry))
            )
            bank_error = await _build_error(bank_entry, bank_details, "stock_bank")
            fallback_ready = bank_error is None
            if bank_error is not None:
                fallback_error = bank_error

    if fallback_ready:
        # Midnight takes the writer's set when it builds, else the stock's.
        from_draft = kept_draft_entry is not None and source == "schedule"
        rule_faults = (
            _broken_day_rules(day_str, "written_draft", _served(kept_draft_entry), draft_details)
            if from_draft and fallback_error is None
            else _broken_day_rules(day_str, "stock_bank", _served(bank_entry), bank_details)
        )

    builder_step = _step_from_builder_error(error)
    short_steps = [s for s in _STEP_KEYS if (step_counts.get(s) or {}).get("short_by", 0) > 0]
    if builder_step and builder_step not in short_steps:
        short_steps.append(builder_step)
    logger.error(
        "Night-before Daily precheck RED for %s PT (source=%s, short_steps=%s, fallback_ready=%s): %s; refusals=%s",
        day_str,
        source,
        short_steps,
        fallback_ready,
        error,
        refusals,
    )

    body = _format_issue_body(
        day_str=day_str,
        fingerprint=fingerprint,
        source=source,
        error=error,
        step_counts=step_counts,
        refusals=refusals,
        fallback_ready=fallback_ready,
        fallback_error=fallback_error,
        builder_step=builder_step,
        rule_faults=rule_faults,
    )
    title_prefix = f"Daily pack precheck RED for {day_str} PT:"
    short_label = ", ".join(short_steps) if short_steps else "pack invariants"
    title = f"{title_prefix} {source} short on {short_label}"
    filing = (
        reconcile_issue(
            red=True,
            fingerprint=fingerprint,
            marker_key=_PRECHECK_MARKER,
            labels=["alert-intake", "needs-agent", "area:guess", "priority:p0"],
            title=title,
            body=body,
            title_prefix=title_prefix,
            red_comment=(
                f"Night-before precheck still RED for `{day_str}` PT (`source={source}`, "
                f"short={short_label}, fallback_ready={fallback_ready}): `{error}`"
            ),
            red_body=body,
            open_issues=open_issues,
        )
        if file_issues
        else {"action": "disabled"}
    )
    return {
        "terminal": "failed",
        "status": "red",
        "day_pt": day_str,
        "source": source,
        "red": True,
        "error": error,
        "writer_failure_reason": writer_failure_reason,
        "assembly_failed_step": assembly_failed_step,
        "rule_faults": rule_faults,
        "short_steps": short_steps,
        "step_counts": step_counts,
        "refusals": refusals,
        "fallback_ready": fallback_ready,
        "fallback_error": fallback_error,
        "filing": filing,
    }
