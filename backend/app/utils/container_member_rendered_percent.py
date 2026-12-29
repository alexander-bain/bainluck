"""Attach member ``rendered_percent`` onto matching parent ``field`` board rows (#15165).

A Polymarket/Kalshi decomposed ``field`` board (e.g. "Taylor Swift pregnant?")
holds one outcome per sub-market (`external_id` = condition hash) alongside a
separate two-outcome ``container_member`` market in the same ``group_id``.
On its own page, the ``container_member``'s Yes/No pair is fitted by
``normalize_display_probs(..., allocate_whole=True)`` so ``Yes: 0.795,
No: 0.205`` receives ``rendered_percent = 79`` (and ``21``). The parent
``field`` board is non-exclusive across dates/thresholds, so its outcomes
originally carried no ``rendered_percent`` and every client rounded ``0.795``
up to ``80``.

This module reads the ``container_member`` Yes/No pair in one batch query per
board pool and stamps that member's Yes ``rendered_percent`` onto matching
parent-board outcomes whenever both share the same ``group_id`` and normalized
``external_id`` and still agree on the stored ``Yes`` probability.
"""

from __future__ import annotations

import logging
import math
from typing import Iterable

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import FuturesMarket, FuturesOutcome
from app.utils.graded_card import rendered_percent
from app.utils.outcome_display import normalize_display_probs

logger = logging.getLogger(__name__)

CHUNK = 5000

_PROBABILITY_AGREEMENT_TOLERANCE = 0.005


def _normalize_member_external_id(ext: str | None) -> str | None:
    """Normalize a leg/market external identifier across ``_yes`` / ``_no`` suffixes."""
    if not ext:
        return None
    s = str(ext).strip()
    if not s:
        return None
    lowered = s.lower()
    if lowered.endswith("_yes"):
        s = s[:-4]
    elif lowered.endswith("_no"):
        s = s[:-3]
    s = s.strip()
    return s or None


def member_yes_rendered_percent(
    yes_prob: float | None, no_prob: float | None
) -> int | None:
    """Return the binary ``container_member``'s allocated ``Yes`` whole percent."""
    if yes_prob is None or no_prob is None:
        return None
    try:
        y = float(yes_prob)
        n = float(no_prob)
    except (TypeError, ValueError):
        return None
    if not (
        math.isfinite(y)
        and math.isfinite(n)
        and 0.0 < y <= 1.0
        and 0.0 <= n <= 1.0
    ):
        return None
    rows = [
        {"name": "Yes", "probability": y},
        {"name": "No", "probability": n},
    ]
    normalize_display_probs(
        rows,
        mutually_exclusive=True,
        field_complete=True,
        allocate_whole=True,
    )
    rp = rows[0].get("rendered_percent")
    return int(rp) if rp is not None else None


def yes_percent_on_its_page(yes_prob: float, no_prob: float | None = None) -> int:
    """The whole percent that a yes-or-no market's own page prints for Yes (#14071).

    For a grouped card's row. Rounding the chance there a second time prints another
    number whenever it sits on a half per cent: 79.5% is 79% on the page, because the
    spare point goes to No. ``no_prob`` is the stored price of No; without one, No is
    what Yes leaves. A pair that the page cannot share 100 between is rounded plainly.
    """
    whole = member_yes_rendered_percent(yes_prob, 1.0 - yes_prob if no_prob is None else no_prob)
    return int(rendered_percent(yes_prob)) if whole is None else whole


async def load_board_member_rendered_percents(
    db: AsyncSession, markets: Iterable[FuturesMarket]
) -> dict[int, dict[int, int]]:
    """Return ``{board_market_id: {outcome_id: rendered_percent}}``. Never raises."""
    try:
        field_markets = [
            m
            for m in markets
            if getattr(m, "market_type", None) == "field"
            and getattr(m, "group_id", None)
            and getattr(m, "mutually_exclusive", None) is not True
        ]
        if not field_markets:
            return {}
        has_external_ids = any(
            _normalize_member_external_id(getattr(o, "external_id", None)) is not None
            for m in field_markets
            for o in (getattr(m, "outcomes", None) or ())
        )
        if not has_external_ids:
            return {}
        group_ids = sorted({str(m.group_id) for m in field_markets if m.group_id})
        raw_rows = []
        for start in range(0, len(group_ids), CHUNK):
            chunk = group_ids[start : start + CHUNK]
            stmt = (
                select(
                    FuturesMarket.group_id,
                    FuturesMarket.id,
                    FuturesMarket.external_id,
                    FuturesOutcome.name,
                    FuturesOutcome.current_probability,
                )
                .join(FuturesOutcome, FuturesOutcome.market_id == FuturesMarket.id)
                .where(
                    FuturesMarket.group_id.in_(chunk),
                    FuturesMarket.market_type == "container_member",
                    FuturesMarket.status.in_(["open", "active"]),
                    func.lower(FuturesOutcome.name).in_(["yes", "no"]),
                )
            )
            query_result = await db.execute(stmt)
            if query_result is not None:
                raw_rows.extend(query_result.all())
        if not raw_rows:
            return {}

        members: dict[tuple[str, int], dict[str, object]] = {}
        for group_id, member_id, ext_id, leg_name, prob in raw_rows:
            if not group_id or member_id is None:
                continue
            entry = members.setdefault(
                (str(group_id), int(member_id)),
                {"ext": ext_id, "yes": None, "no": None},
            )
            leg = str(leg_name or "").strip().lower()
            if leg in ("yes", "no"):
                entry[leg] = prob

        by_group_and_ext: dict[tuple[str, str], tuple[float, int]] = {}
        for (group_id, _member_id), entry in members.items():
            norm_ext = _normalize_member_external_id(entry.get("ext"))  # type: ignore[arg-type]
            if norm_ext is None:
                continue
            yes_prob = entry.get("yes")
            no_prob = entry.get("no")
            rp = member_yes_rendered_percent(yes_prob, no_prob)  # type: ignore[arg-type]
            if rp is None:
                continue
            by_group_and_ext[(group_id, norm_ext)] = (float(yes_prob), rp)  # type: ignore[arg-type]

        if not by_group_and_ext:
            return {}

        result: dict[int, dict[int, int]] = {}
        for board in field_markets:
            gid = str(board.group_id)
            per_outcome: dict[int, int] = {}
            for outcome in getattr(board, "outcomes", None) or ():
                oid = getattr(outcome, "id", None)
                if oid is None:
                    continue
                norm_ext = _normalize_member_external_id(
                    getattr(outcome, "external_id", None)
                )
                if norm_ext is None:
                    continue
                hit = by_group_and_ext.get((gid, norm_ext))
                if hit is None:
                    continue
                yes_prob, rp = hit
                board_prob = getattr(outcome, "current_probability", None)
                if board_prob is None:
                    continue
                try:
                    board_p = float(board_prob)
                except (TypeError, ValueError):
                    continue
                if abs(board_p - yes_prob) < _PROBABILITY_AGREEMENT_TOLERANCE:
                    per_outcome[int(oid)] = rp
            if per_outcome:
                result[int(board.id)] = per_outcome
        return result
    except Exception:
        logger.warning(
            "board member rendered_percent read failed; keeping raw rounding",
            exc_info=True,
        )
        return {}


def apply_board_member_rendered_percents(
    rows: list[dict], outcome_rp_by_id: dict[int, int] | None
) -> None:
    """Attach member ``rendered_percent`` onto board rows that do not already carry one."""
    if not rows or not outcome_rp_by_id:
        return
    for row in rows:
        if row.get("rendered_percent") is not None or row.get("probability") is None:
            continue
        oid = row.get("id")
        if oid is None:
            continue
        rp = outcome_rp_by_id.get(oid)
        if rp is not None:
            row["rendered_percent"] = rp
