"""Pure builder for the signed-in "Your calls moved & settled" recap strip.

Privacy & truth guarantees:
- Signed-in own-history only (caller enforces authentication and filters by user_id).
- Resolves legacy ``srv-<n>`` Rodeo/Showdown card IDs via ``guess_served_cards``
  so card numbers never collide with unrelated markets (#16675).
- Uses exact server-allocated whole percents (``rendered_percent``) and boundary
  strings (``_pct_display``, so open ``0.996`` prints ``">99%"`` and never ``"100%"``).
- Never settles an open market: ``status == "settled"`` requires an explicit
  boolean ``is_winner`` on a settled/resolved outcome.
- Never fabricates a delta when market/outcome/timestamp/price data is missing,
  stale, out of range, or ambiguous.
- Normalizes mixed naive and timezone-aware timestamps to UTC and orders
  deterministically so reversed input order produces identical output.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace
from typing import Any

from app.utils.futures_price_screen import free_per_leg_withheld_outcome_ids
from app.utils.graded_card import rendered_percent
from app.utils.guess_served_cards import Target, bank_card_number, true_target
from app.utils.kit_container_page_builder import _pct_display
from app.utils.outcome_display import (
    display_field_is_complete,
    mark_kalshi_ask_ceilings,
    normalize_display_probs,
    open_kalshi_yes_bid,
)
from app.utils.resolution_authority import CALIBRATION_TRUTH_ELIGIBLE_SOURCES
from app.utils.settlement_display import (
    RETRACTED_SOURCE,
    VERDICT_LOST,
    VERDICT_WON,
    settlement_display,
    voided_market_display,
)

MIN_SWING_PP = 5
MAX_OPEN_QUOTE_AGE_S = 24 * 3600
DEFAULT_LIMIT = 3
MAX_LIMIT = 6
DEFAULT_LOOKBACK_DAYS = 14
SINGLE_MARKET_PROB_KINDS = frozenset({"chance", "side", "four"})
WITHHELD_STATUSES = frozenset(
    {"cancelled", "canceled", "void", "voided", "refunded", "suspended"}
)
SETTLED_STATUSES = frozenset({"resolved", "settled"})


def _to_utc(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return (
            value.astimezone(timezone.utc)
            if value.tzinfo is not None
            else value.replace(tzinfo=timezone.utc)
        )
    if isinstance(value, str):
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except ValueError:
            return None
        return (
            dt.astimezone(timezone.utc)
            if dt.tzinfo is not None
            else dt.replace(tzinfo=timezone.utc)
        )
    return None


def _get(obj: Any, key: str, default: Any = None) -> Any:
    if isinstance(obj, Mapping):
        return obj.get(key, default)
    return getattr(obj, key, default)


def _as_attr_view(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        return SimpleNamespace(**obj)
    return obj


def _as_outcome_screen_view(obj: Any) -> Any:
    if isinstance(obj, Mapping):
        data = {
            "id": None,
            "current_probability": None,
            "current_yes_bid": None,
            "current_yes_ask": None,
            "volume": None,
            "price_changed_at": None,
            "resolution_source": None,
            "is_winner": None,
        }
        data.update(obj)
        return SimpleNamespace(**data)
    return obj


def _strict_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _finite_prob(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        if not value.is_finite():
            return None
        try:
            f = float(value)
        except (InvalidOperation, ValueError, OverflowError):
            return None
        return f if math.isfinite(f) else None
    if not isinstance(value, (int, float)):
        return None
    f = float(value)
    if not math.isfinite(f):
        return None
    return f


def _answer_sort_key(answer: Any) -> tuple[float, int]:
    ts = _to_utc(_get(answer, "answered_at"))
    aid = _strict_int(_get(answer, "id")) or 0
    return (ts.timestamp() if ts is not None else float("-inf"), aid)


def _resolve_target(
    answer: Any, bank_targets: Mapping[int, Target]
) -> tuple[int | None, int | None]:
    raw_mid = _strict_int(_get(answer, "market_id"))
    raw_oid = _strict_int(_get(answer, "outcome_id"))
    card_num = bank_card_number(_get(answer, "card_id"))
    if card_num is not None:
        return true_target(card_num, (raw_mid, raw_oid), dict(bank_targets))
    if raw_mid is None or raw_mid <= 0:
        return (None, None)
    return (raw_mid, raw_oid if raw_oid is not None and raw_oid > 0 else None)


def _resolve_outcome(
    market_id: int,
    outcome_id: int | None,
    outcomes_by_market: Mapping[int, list[Any]],
    outcomes_by_id: Mapping[int, Any],
) -> Any | None:
    if outcome_id is not None:
        outcome = outcomes_by_id.get(outcome_id)
        if outcome is None:
            return None
        omid = _strict_int(_get(outcome, "market_id"))
        if omid != market_id:
            return None
        return outcome
    # When no outcome_id was saved, allow only unambiguous binary Yes/No markets.
    candidates = outcomes_by_market.get(market_id) or []
    if len(candidates) != 2:
        return None
    by_name = {
        str(_get(o, "name") or "").strip().casefold(): o for o in candidates
    }
    if set(by_name) != {"yes", "no"}:
        return None
    return by_name["yes"]


def _format_pct(prob: float, pct: int) -> str:
    return _pct_display(prob, pct)


def _direction_verdict(
    card_kind: str, guess_value: int, is_winner: bool
) -> str | None:
    if card_kind == "chance":
        if guess_value == 50:
            return None
        return "nailed" if (guess_value > 50) == is_winner else "plot_twist"
    if card_kind == "side":
        if guess_value not in (0, 1):
            return None
        return "nailed" if (guess_value == 1) == is_winner else "plot_twist"
    return None


def _is_zero_bid_open_kalshi(market_view: Any, outcome_view: Any) -> bool:
    """Ruling 418-A: open Kalshi outcome with zero bid has no current quote."""
    bid = open_kalshi_yes_bid(market_view, outcome_view)
    if bid is None or isinstance(bid, bool):
        return False
    f_bid = _finite_prob(bid)
    return f_bid is not None and f_bid == 0.0


def _compute_open_field_allocation(
    market: Any,
    market_outcomes: Iterable[Any],
    *,
    now_utc: datetime,
    max_open_quote_age_s: int,
) -> tuple[dict[int, int], set[int]]:
    """Compute whole-field display percents and per-leg withheld IDs for an open market.

    Reuses the detail page's full zero-DB per-leg price screen
    (``free_per_leg_withheld_outcome_ids``: book-refuted, empty-book midpoint, and
    Ruling 418-A zero-bid) plus ``mark_kalshi_ask_ceilings``,
    ``display_field_is_complete``, and ``normalize_display_probs`` before the
    5-point recap cutoff is checked.
    """
    market_view = _as_attr_view(market)
    source_views: dict[int, Any] = {}
    screen_views: dict[int, Any] = {}
    rows: list[dict[str, Any]] = []
    screen_withheld_ids: set[int] = set()
    withheld_ids: set[int] = set()
    stale_ids: set[int] = set()

    for outcome in market_outcomes:
        oid = _strict_int(_get(outcome, "id"))
        if oid is None or oid <= 0:
            continue
        o_view = _as_attr_view(outcome)
        source_views[oid] = o_view
        screen_views[oid] = _as_outcome_screen_view(outcome)

    market_screen_view = SimpleNamespace(
        source=_get(market, "source"),
        status=_get(market, "status", "open"),
        outcomes=list(screen_views.values()),
    )
    screen_withheld_ids |= free_per_leg_withheld_outcome_ids(market_screen_view)

    for outcome in market_outcomes:
        oid = _strict_int(_get(outcome, "id"))
        if oid is None or oid <= 0:
            continue
        o_view = source_views[oid]
        updated_utc = _to_utc(_get(outcome, "last_updated"))
        is_fresh = (
            updated_utc is not None
            and 0 <= (now_utc - updated_utc).total_seconds() <= max_open_quote_age_s
        )
        if not is_fresh:
            stale_ids.add(oid)

        prob = _finite_prob(_get(outcome, "current_probability"))
        bad_prob = prob is None or not (0.0 < prob < 1.0)
        is_no_bid = _is_zero_bid_open_kalshi(market_view, o_view)
        if is_no_bid:
            screen_withheld_ids.add(oid)
        is_screened_out = oid in screen_withheld_ids
        if is_screened_out or bad_prob or not is_fresh:
            withheld_ids.add(oid)

        rows.append(
            {
                "id": oid,
                "name": str(_get(outcome, "name") or "").strip(),
                "probability": None
                if (is_screened_out or bad_prob or not is_fresh)
                else prob,
                "is_winner": _get(outcome, "is_winner"),
                "resolution_source": _get(outcome, "resolution_source"),
            }
        )

    rows.sort(key=lambda r: (r["id"], r["name"]))
    mark_kalshi_ask_ceilings(
        market_view,
        rows,
        source_views,
        stale_outcome_ids=stale_ids,
    )
    field_complete = display_field_is_complete(
        market_view,
        list(source_views.values()),
        withheld_ids=withheld_ids,
        stale_outcome_ids=stale_ids,
    )
    me_raw = _get(market, "mutually_exclusive")
    mutually_exclusive = True if me_raw is None else bool(me_raw)
    normalize_display_probs(
        rows,
        key="probability",
        mutually_exclusive=mutually_exclusive,
        field_complete=field_complete,
        question=str(_get(market, "name") or ""),
    )

    percents: dict[int, int] = {}
    for row in rows:
        pct = row.get("rendered_percent")
        if isinstance(pct, int) and not isinstance(pct, bool) and 0 <= pct <= 100:
            percents[int(row["id"])] = pct
    return percents, screen_withheld_ids


def _build_item(
    *,
    answer: Any,
    market: Any,
    outcome: Any,
    market_outcomes: Iterable[Any],
    market_id: int,
    outcome_id: int,
    now_utc: datetime,
    min_swing_pp: int,
    max_open_quote_age_s: int,
    open_field_cache: dict[int, tuple[dict[int, int], set[int]]] | None = None,
) -> dict[str, Any] | None:
    card_kind = str(_get(answer, "card_kind") or "").strip().lower()
    if card_kind not in SINGLE_MARKET_PROB_KINDS:
        return None
    then_pct = _strict_int(_get(answer, "answer_value"))
    guess_value = _strict_int(_get(answer, "guess_value"))
    if then_pct is None or not 0 <= then_pct <= 100:
        return None
    if guess_value is None or not 0 <= guess_value <= 100:
        return None
    if card_kind == "side" and guess_value not in (0, 1):
        return None

    title = str(_get(market, "name") or "").strip()
    if not title:
        return None
    topic = str(_get(answer, "topic") or "Other").strip() or "Other"
    game_kind = str(_get(answer, "game_kind") or "daily").strip().lower()
    answered_utc = _to_utc(_get(answer, "answered_at"))
    day_val = _get(answer, "day_pt")
    day_pt_str = (
        day_val.isoformat()
        if hasattr(day_val, "isoformat")
        else str(day_val or "")
    )

    outcome_name = str(_get(outcome, "name") or "").strip() or None
    market_status = str(_get(market, "status") or "open").strip().lower()
    if market_status in WITHHELD_STATUSES:
        return None
    market_view = _as_attr_view(market)
    outcome_views = [_as_attr_view(o) for o in market_outcomes]
    # Reuse the detail page's venue-void check (#12656): voided markets and
    # stepped-payout unknowns never print a won/lost verdict on any outcome.
    if voided_market_display(market_view, outcome_views) is not None:
        return None
    settled_at_utc = _to_utc(_get(market, "settled_at"))
    is_winner = _get(outcome, "is_winner")
    resolution_source = _get(outcome, "resolution_source")
    has_bool_winner = type(is_winner) is bool

    # Explicit settled path: require real boolean is_winner, a real settlement
    # signal, an eligible non-retracted resolution source, and terminal price
    # agreement from the detail page's settlement_display contract. Open rows
    # in Postgres carry server_default=false on is_winner, so is_winner=False
    # alone must NEVER settle an open market.
    if has_bool_winner and (
        market_status in SETTLED_STATUSES
        or settled_at_utc is not None
        or (is_winner is True and resolution_source in CALIBRATION_TRUTH_ELIGIBLE_SOURCES)
    ):
        if resolution_source == RETRACTED_SOURCE:
            return None
        if resolution_source not in CALIBRATION_TRUTH_ELIGIBLE_SOURCES:
            return None
        detail_verdict = settlement_display(
            is_winner=is_winner,
            resolution_source=resolution_source,
            stored_probability=_get(outcome, "current_probability"),
        )["verdict"]
        expected_verdict = VERDICT_WON if is_winner else VERDICT_LOST
        if detail_verdict != expected_verdict:
            return None
        now_pct = 100 if is_winner else 0
        now_display = "100%" if is_winner else "0%"
        verdict = _direction_verdict(card_kind, guess_value, is_winner)
        status = "settled"
        delta_pp = now_pct - then_pct
    elif market_status == "open" and settled_at_utc is None and is_winner is not True:
        prob = _finite_prob(_get(outcome, "current_probability"))
        if prob is None or not (0.0 < prob < 1.0):
            return None
        updated_utc = _to_utc(_get(outcome, "last_updated"))
        if updated_utc is None:
            return None
        age_s = (now_utc - updated_utc).total_seconds()
        if age_s < 0 or age_s > max_open_quote_age_s:
            return None
        if open_field_cache is not None and market_id in open_field_cache:
            field_percents, no_bid_ids = open_field_cache[market_id]
        else:
            field_percents, no_bid_ids = _compute_open_field_allocation(
                market,
                market_outcomes,
                now_utc=now_utc,
                max_open_quote_age_s=max_open_quote_age_s,
            )
            if open_field_cache is not None:
                open_field_cache[market_id] = (field_percents, no_bid_ids)
        if outcome_id in no_bid_ids:
            return None
        allocated_pct = field_percents.get(outcome_id)
        now_pct = allocated_pct if allocated_pct is not None else rendered_percent(prob)
        if now_pct is None or not 0 <= now_pct <= 100:
            return None
        delta_pp = now_pct - then_pct
        if abs(delta_pp) < min_swing_pp:
            return None
        now_display = _format_pct(prob, now_pct)
        verdict = None
        status = "moved"
    else:
        # Closed without winner, inconsistent open+winner state, etc.: withhold.
        return None

    item: dict[str, Any] = {
        "market_id": market_id,
        "outcome_id": outcome_id,
        "outcome_name": outcome_name,
        "title": title,
        "topic": topic,
        "game_kind": game_kind,
        "card_kind": card_kind,
        "day_pt": day_pt_str,
        "answered_at": answered_utc.isoformat() if answered_utc is not None else None,
        "status": status,
        "then_pct": then_pct,
        "then_display": f"{then_pct}%",
        "now_pct": now_pct,
        "now_display": now_display,
        "delta_pp": delta_pp,
        "you_picked_pct": guess_value if card_kind == "chance" else None,
        "you_picked_side": (
            ("above_50" if guess_value == 1 else "below_50")
            if card_kind == "side"
            else None
        ),
        "verdict": verdict,
        "settled_winner": is_winner if status == "settled" else None,
        "href": f"/futures/{market_id}",
    }
    return item


def build_calls_recap(
    answers: Iterable[Any],
    markets_by_id: Mapping[int, Any],
    outcomes_by_id: Mapping[int, Any],
    bank_targets: Mapping[int, Target] | None = None,
    *,
    now: datetime,
    limit: int = DEFAULT_LIMIT,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    min_swing_pp: int = MIN_SWING_PP,
    max_open_quote_age_s: int = MAX_OPEN_QUOTE_AGE_S,
) -> dict[str, Any]:
    """Build deterministic, verified movement and settlement recap cards."""
    now_utc = _to_utc(now) or datetime.now(timezone.utc)
    clamped_limit = max(1, min(MAX_LIMIT, int(limit)))
    targets = bank_targets or {}
    cutoff_utc = now_utc - timedelta(days=max(1, int(lookback_days)))

    outcomes_by_market: dict[int, list[Any]] = {}
    for outcome in outcomes_by_id.values():
        mid = _strict_int(_get(outcome, "market_id"))
        if mid is not None and mid > 0:
            outcomes_by_market.setdefault(mid, []).append(outcome)

    # Sort descending by (answered_at_utc, id) so reversed inputs match identically.
    ordered = sorted(answers, key=_answer_sort_key, reverse=True)
    seen_targets: set[tuple[int, int]] = set()
    open_field_cache: dict[int, tuple[dict[int, int], set[int]]] = {}
    candidates: list[tuple[tuple[int, int, float, int, int], dict[str, Any]]] = []
    checked_count = 0
    withheld_count = 0
    settled_count = 0
    moved_count = 0

    for answer in ordered:
        answered_utc = _to_utc(_get(answer, "answered_at"))
        if answered_utc is not None and answered_utc < cutoff_utc:
            continue
        checked_count += 1
        market_id, outcome_id = _resolve_target(answer, targets)
        if market_id is None:
            withheld_count += 1
            continue
        market = markets_by_id.get(market_id)
        if market is None:
            withheld_count += 1
            continue
        outcome = _resolve_outcome(market_id, outcome_id, outcomes_by_market, outcomes_by_id)
        if outcome is None:
            withheld_count += 1
            continue
        resolved_oid = _strict_int(_get(outcome, "id"))
        if resolved_oid is None or resolved_oid <= 0:
            withheld_count += 1
            continue
        target_key = (market_id, resolved_oid)
        if target_key in seen_targets:
            continue
        seen_targets.add(target_key)

        item = _build_item(
            answer=answer,
            market=market,
            outcome=outcome,
            market_outcomes=outcomes_by_market.get(market_id) or (),
            market_id=market_id,
            outcome_id=resolved_oid,
            now_utc=now_utc,
            min_swing_pp=min_swing_pp,
            max_open_quote_age_s=max_open_quote_age_s,
            open_field_cache=open_field_cache,
        )
        if item is None:
            withheld_count += 1
            continue
        if item["status"] == "settled":
            settled_count += 1
        else:
            moved_count += 1
        ts_val = answered_utc.timestamp() if answered_utc is not None else 0.0
        rank_key = (
            0 if item["status"] == "settled" else 1,
            -abs(int(item["delta_pp"])),
            -ts_val,
            market_id,
            resolved_oid,
        )
        candidates.append((rank_key, item))

    candidates.sort(key=lambda pair: pair[0])
    items = [item for _, item in candidates[:clamped_limit]]
    return {
        "available": True,
        "generated_at": now_utc.isoformat(),
        "lookback_days": max(1, int(lookback_days)),
        "min_swing_pp": int(min_swing_pp),
        "checked_count": checked_count,
        "withheld_count": withheld_count,
        "settled_count": settled_count,
        "moved_count": moved_count,
        "items": items,
    }
