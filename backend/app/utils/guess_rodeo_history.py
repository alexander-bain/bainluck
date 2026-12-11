"""Bounded 30-day historical market-page percent and reveal-chart loader (#14919, Decision 673).

Reads ``futures_odds_snapshots`` (plus folded snapshot keepers) for any list of
``FuturesOutcome.id`` values in a fixed, bounded number of SQL queries (0 when
empty; at most 5 queries when ``withheld_ids_by_market`` is supplied, or at
most 7 standalone including ``withheld_price_outcome_ids_for_markets`` across
Kalshi and Polymarket), and reconstructs each market's historical probabilities
on the SAME scale and against the SAME refused/withheld set as the market page:

  1. Field cleanup (dedup external IDs, drop superseded twins, drop unbacked
     open legs, drop placeholder names) over a read-only ``_MarketView`` so
     caller-loaded ``FuturesMarket`` instances in ``db`` are never mutated.
  2. Full page-refusal parity (``withheld_price_outcome_ids_for_markets``,
     ``stale_observation_keys``, unpriced legs, ``board_uses_scaled_display``
     forwarded as ``omit_over_sum_cap``).
  3. Folded keeper expansion (including pre-window straddling keepers).
  4. Per-point support filtering (empty-book midpoints, book/trade-refuted
     quotes) without changing the underlying field's exclusion verdicts.
  5. Write-dedup carry-forward across books (``carry_forward_quotes`` +
     ``carried_endpoint``), excluding graded or cleared outcomes.
  6. Per-book de-vig consensus (``devigged_consensus_by_time``) + #23 display
     normalization with largest-remainder whole-percent allocation
     (``normalize_display_probs(..., allocate_whole=True)``) and half-up
     ``rendered_percent`` fallback when a field is non-exclusive or unscaled.
  7. Compact reveal chart series (value-change ``compact_series``, zero
     smoothing) that preserves endpoints and the chosen 30-day anchor point.

Note on open-market scope vs ``routes/futures.py``: Rodeo cards only deal
open markets, so ``graded_ids`` reads each outcome's own ``resolution_source`` /
``is_winner`` rather than ``routes/futures._settled_graded_values`` (which
withholds contradictory multi-winner grades), and post-decision republication
dropping (``_drop_post_decision_republication``) is not run here.

Zero ``app.routes`` imports so route AST guards stay clean and callers in tasks,
services, or routes can share one implementation.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Collection, Mapping, Optional, Sequence

from sqlalchemy import bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.types import Integer

from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from app.utils.duplicate_condition_outcomes import drop_duplicate_legs
from app.utils.feed_market_quality import is_empty_book_midpoint
from app.utils.folded_futures_snapshots import (
    FoldedSnapshotPoint,
    expand_folded_snapshot_rows,
    fetch_straddling_folded_rows,
)
from app.utils.futures_chart_budget import _session_is_postgres
from app.utils.futures_chart_series import compact_series
from app.utils.futures_history_basis import (
    carried_endpoint,
    carry_forward_quotes,
    devigged_consensus_by_time,
)
from app.utils.futures_price_screen import (
    MarketPriceScreen,
    dated_trade_points,
    withheld_price_outcome_ids_for_markets,
)
from app.utils.futures_unsupported_price import (
    market_is_proved_exclusive_field,
    row_carries_a_verdict,
    snapshot_price_is_unsupported,
)
from app.utils.graded_card import rendered_percent as whole_rendered_percent
from app.utils.market_staleness import stale_observation_keys
from app.utils.outcome_display import (
    board_uses_scaled_display,
    display_field_is_complete,
    drop_unbacked_legs,
    fresh_kalshi_no_bid_outcome_ids,
    is_placeholder_outcome_name,
    normalize_display_probs,
)
from app.utils.superseded_name_twins import drop_superseded_name_twins

HISTORY_TARGET_DAYS: int = 30
HISTORY_WINDOW_MIN_DAYS: int = 25
HISTORY_WINDOW_MAX_DAYS: int = 35
DEFAULT_CHART_DAYS: int = 35
DEFAULT_CHART_MAX_POINTS: int = 32
DEFAULT_BUCKET_SECONDS: int = 21600

logger = logging.getLogger(__name__)

_OUTCOME_MARKET_SQL = text(
    """
    SELECT id, market_id
    FROM futures_outcomes
    WHERE id = ANY(:outcome_ids)
    """
).bindparams(bindparam("outcome_ids", type_=ARRAY(Integer)))

_BUCKETED_SNAPSHOTS_PG_SQL = text(
    """
    SELECT DISTINCT ON (
        outcome_id,
        bookmaker,
        floor(extract(epoch from captured_at) / :bucket_seconds)
    )
        id,
        outcome_id,
        bookmaker,
        probability::float8 AS probability,
        captured_at,
        yes_bid::float8 AS yes_bid,
        yes_ask::float8 AS yes_ask,
        last_price::float8 AS last_price,
        valid_until,
        COALESCE(reading_count, 1) AS reading_count
    FROM futures_odds_snapshots
    WHERE outcome_id = ANY(:all_oids)
      AND captured_at >= :window_start
      AND captured_at <= :window_end
      AND probability IS NOT NULL
    ORDER BY
        outcome_id,
        bookmaker,
        floor(extract(epoch from captured_at) / :bucket_seconds),
        captured_at DESC,
        id DESC
    """
).bindparams(bindparam("all_oids", type_=ARRAY(Integer)))


@dataclass(slots=True)
class _MarketView:
    """Read-only market projection so caller-held ORM ``FuturesMarket`` rows are never mutated."""

    id: int
    name: Optional[str]
    source: Optional[str]
    external_id: Optional[str]
    status: Optional[str]
    mutually_exclusive: Optional[bool]
    market_type: Optional[str]
    market_metadata: Any
    outcomes: list[FuturesOutcome]


def _make_market_view(
    market: FuturesMarket, outcomes: list[FuturesOutcome]
) -> _MarketView:
    return _MarketView(
        id=int(market.id),
        name=getattr(market, "name", None),
        source=getattr(market, "source", None),
        external_id=getattr(market, "external_id", None),
        status=getattr(market, "status", None),
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        market_type=getattr(market, "market_type", None),
        market_metadata=getattr(market, "market_metadata", None),
        outcomes=outcomes,
    )


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _as_float(value: Any) -> Optional[float]:
    return None if value is None else float(value)


def _clean_market_outcomes(market: FuturesMarket, raw_outcomes: Sequence[FuturesOutcome]) -> list[FuturesOutcome]:
    """Apply the same structural outcome-list cleanup as the market detail route."""
    market_open = getattr(market, "status", None) == "open"
    cleaned = [
        o
        for o in drop_unbacked_legs(
            drop_superseded_name_twins(
                drop_duplicate_legs(list(raw_outcomes), lambda o: o.external_id),
                name_of=lambda o: o.name,
                external_id_of=lambda o: o.external_id,
                is_winner_of=lambda o: o.is_winner,
                resolution_source_of=lambda o: o.resolution_source,
            ),
            lambda o: o.external_id,
            market_is_open=market_open,
            is_winner_of=lambda o: bool(o.is_winner),
        )
        if not is_placeholder_outcome_name(o.name)
    ]
    return cleaned


def _drop_unsupported_rows(
    rows: Sequence[Any],
    outcomes: Sequence[FuturesOutcome],
    in_exclusive_field_ids: set[int],
) -> list[Any]:
    """Mirror ``routes/futures._drop_unsupported_snapshot_points`` for historical fields."""
    grades = {int(o.id): (o.resolution_source, o.is_winner) for o in outcomes}
    kept: list[Any] = []
    for row in rows:
        oid = int(row.outcome_id)
        if oid in grades:
            resolution_source, is_winner = grades[oid]
            if not row_carries_a_verdict(resolution_source) and is_empty_book_midpoint(
                _as_float(row.probability),
                _as_float(getattr(row, "yes_bid", None)),
                _as_float(getattr(row, "yes_ask", None)),
            ):
                continue
            if snapshot_price_is_unsupported(
                getattr(row, "bookmaker", None),
                resolution_source,
                _as_float(row.probability),
                _as_float(getattr(row, "yes_bid", None)),
                _as_float(getattr(row, "yes_ask", None)),
                _as_float(getattr(row, "last_price", None)),
                is_winner=is_winner,
                in_exclusive_field=oid in in_exclusive_field_ids,
            ):
                continue
        kept.append(row)
    return kept


def _allocate_rendered_percents_at_instant(
    market: FuturesMarket,
    point: dict[int, float],
    *,
    outcome_names: dict[int, str],
    field_complete: bool,
    book_columns: dict[str, dict[int, float]],
    no_bid_by_book: dict[str, dict[int, bool]],
    no_bid_ids: set[int],
) -> dict[int, tuple[float, int]]:
    """Run ``normalize_display_probs(..., allocate_whole=True)`` for one field instant."""
    entries: list[dict[str, Any]] = []
    kalshi_no_bid_at_t = no_bid_by_book.get("kalshi", {})
    for oid, prob in point.items():
        row: dict[str, Any] = {
            "id": oid,
            "name": outcome_names.get(oid, ""),
            "probability": float(prob),
        }
        if oid in kalshi_no_bid_at_t and all(
            bookmaker == "kalshi"
            for bookmaker, col in book_columns.items()
            if oid in col
        ):
            row["kalshi_no_bid"] = bool(kalshi_no_bid_at_t[oid])
        entries.append(row)
    for oid in sorted(no_bid_ids - set(point)):
        entries.append(
            {
                "id": oid,
                "name": outcome_names.get(oid, ""),
                "probability": None,
                "kalshi_no_bid": True,
            }
        )

    normalize_display_probs(
        entries,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        field_complete=field_complete,
        question=getattr(market, "name", None),
        allocate_whole=True,
        cap_over_100=False,
    )

    out: dict[int, tuple[float, int]] = {}
    for entry in entries:
        oid = entry.get("id")
        prob = entry.get("probability")
        if oid is None or prob is None or entry.get("kalshi_no_bid"):
            continue
        rp = entry.get("rendered_percent")
        if rp is None or isinstance(rp, bool):
            rp = whole_rendered_percent(float(prob))
        if rp is not None:
            out[int(oid)] = (float(prob), int(rp))
    return out


def _select_then_point(
    points: Sequence[tuple[datetime, float, int]],
    *,
    target_ts: datetime,
    win_start: datetime,
    win_end: datetime,
) -> Optional[tuple[datetime, float, int]]:
    """Select closest observation in ``[win_start, win_end]`` to ``target_ts``."""
    best: Optional[tuple[float, datetime, float, int]] = None
    for ts, prob, rp in points:
        if not (win_start <= ts <= win_end):
            continue
        dist = abs((ts - target_ts).total_seconds())
        cand = (dist, ts, prob, rp)
        if best is None or (cand[0], cand[1]) < (best[0], best[1]):
            best = cand
    if best is None:
        return None
    _, ts, prob, rp = best
    return ts, prob, rp


def _compact_reveal_points(
    points: Sequence[tuple[datetime, float, int]],
    *,
    chart_cutoff: datetime,
    max_points: int,
    anchor_point: Optional[tuple[datetime, float, int]],
) -> list[dict[str, Any]]:
    """Compact points via value-change ``compact_series`` while keeping ``anchor_point``."""
    in_chart = [pt for pt in points if pt[0] >= chart_cutoff]
    if not in_chart:
        return []

    by_ts = {ts: (ts, prob, rp) for ts, prob, rp in in_chart}
    budget = max(3, int(max_points))
    kept_pairs = compact_series(
        [(ts, prob) for ts, prob, _ in in_chart],
        target_points=budget,
    )
    kept: list[tuple[datetime, float, int]] = [by_ts[ts] for ts, _ in kept_pairs if ts in by_ts]

    if anchor_point is not None and anchor_point[0] >= chart_cutoff:
        anchor_ts = anchor_point[0]
        if all(pt[0] != anchor_ts for pt in kept):
            kept.append(anchor_point)
            kept.sort(key=lambda pt: pt[0])
            while len(kept) > budget and len(kept) > 3:
                drop_idx: Optional[int] = None
                smallest_importance: Optional[float] = None
                for idx in range(1, len(kept) - 1):
                    if kept[idx][0] == anchor_ts:
                        continue
                    importance = abs(kept[idx][1] - kept[idx - 1][1]) + abs(
                        kept[idx + 1][1] - kept[idx][1]
                    )
                    if smallest_importance is None or importance < smallest_importance:
                        smallest_importance = importance
                        drop_idx = idx
                if drop_idx is None:
                    break
                kept.pop(drop_idx)

    return [
        {
            "timestamp": ts.isoformat(),
            "probability": round(float(prob), 6),
            "rendered_percent": int(rp),
        }
        for ts, prob, rp in kept
    ]


def _build_market_outcome_series(
    market: _MarketView,
    market_rows: Sequence[Any],
    requested_outcome_ids: Sequence[int],
    *,
    market_withheld_ids: Collection[int],
    now: datetime,
    window_start: datetime,
    bucket_seconds: int,
) -> dict[int, list[tuple[datetime, float, int]]]:
    """Reconstruct chronological ``(ts, prob, rendered_percent)`` for requested legs."""
    cleaned_outcomes = market.outcomes
    if not cleaned_outcomes:
        return {}

    trades = dated_trade_points(market_withheld_ids)
    trade_series = {
        oid: [
            (p.observed_at, p.probability, whole_rendered_percent(p.probability))
            for p in market_withheld_ids.history.get(oid, ())
            if window_start <= p.observed_at <= now
        ]
        for oid in requested_outcome_ids
        if isinstance(market_withheld_ids, MarketPriceScreen) and oid in trades
    }
    sorted_rows = sorted(
        (row for row in market_rows if row.outcome_id not in trades),
        key=lambda r: (_as_utc(r.captured_at) or now, int(getattr(r, "id", 0) or 0)),
    )
    for row in sorted_rows:
        row.captured_at = _as_utc(row.captured_at) or now
        if getattr(row, "valid_until", None) is not None:
            row.valid_until = _as_utc(row.valid_until)

    expanded_rows = expand_folded_snapshot_rows(
        sorted_rows,
        cutoff=window_start,
        upper_bound=now,
        step_floor_seconds=max(3600, int(bucket_seconds)),
        max_points_per_run=360,
        align_interior_to_grid=True,
    )
    if not expanded_rows:
        return trade_series

    in_exclusive_field_ids = (
        {int(o.id) for o in cleaned_outcomes}
        if market_is_proved_exclusive_field(
            getattr(market, "market_type", None),
            getattr(market, "market_metadata", None),
        )
        else set()
    )
    supported_rows = _drop_unsupported_rows(
        expanded_rows, cleaned_outcomes, in_exclusive_field_ids
    )
    if not supported_rows:
        return trade_series

    stale_outcome_ids: set[int] = set()
    if getattr(market, "status", None) == "open":
        stale_outcome_ids = stale_observation_keys(
            (int(o.id), _as_utc(getattr(o, "last_updated", None)))
            for o in cleaned_outcomes
        )
    unpriced_ids = {
        int(o.id)
        for o in cleaned_outcomes
        if getattr(o, "current_probability", None) is None
    }
    withheld_ids = set(market_withheld_ids) | stale_outcome_ids | unpriced_ids
    no_bid_ids = fresh_kalshi_no_bid_outcome_ids(
        market, cleaned_outcomes, stale_outcome_ids=stale_outcome_ids
    )
    field_complete = not trades and display_field_is_complete(
        market,
        cleaned_outcomes,
        withheld_ids=withheld_ids,
        stale_outcome_ids=stale_outcome_ids,
    )
    board_uses_scaled = not trades and board_uses_scaled_display(
        market,
        cleaned_outcomes,
        withheld_ids=withheld_ids,
        stale_outcome_ids=stale_outcome_ids,
        no_bid_ids=no_bid_ids,
    )

    raw_by_time: dict[datetime, dict[str, dict[int, float]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    raw_kalshi_no_bid_by_time: dict[datetime, dict[str, dict[int, bool]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    own_instants: dict[int, set[datetime]] = defaultdict(set)
    observed_at: dict[int, set[datetime]] = defaultdict(set)

    resolved_ids = {
        int(o.id)
        for o in cleaned_outcomes
        if row_carries_a_verdict(getattr(o, "resolution_source", None))
    }
    kalshi_no_bid_exempt_ids = {
        int(o.id)
        for o in cleaned_outcomes
        if row_carries_a_verdict(getattr(o, "resolution_source", None))
        or getattr(o, "is_winner", None) is True
    }
    market_is_open = getattr(market, "status", None) in {"open", "active"}

    supported_keys = {
        (int(r.outcome_id), str(r.bookmaker or ""), r.captured_at)
        for r in supported_rows
    }
    for row in supported_rows:
        oid = int(row.outcome_id)
        own_instants[oid].add(row.captured_at)

    for row in expanded_rows:
        if row.probability is None:
            continue
        oid = int(row.outcome_id)
        bk = str(row.bookmaker or "")
        ts = row.captured_at
        raw_by_time[ts][bk][oid] = float(row.probability)
        observed_at[oid].add(ts)
        if market_is_open and bk == "kalshi" and oid not in kalshi_no_bid_exempt_ids:
            bid = getattr(row, "yes_bid", None)
            if bid is not None:
                raw_kalshi_no_bid_by_time[ts][bk][oid] = float(bid) == 0.0

    incomplete_times = {
        row.captured_at
        for row in expanded_rows
        if (int(row.outcome_id), str(row.bookmaker or ""), row.captured_at)
        not in supported_keys
        and not (
            market_is_open
            and str(row.bookmaker or "") == "kalshi"
            and int(row.outcome_id) not in kalshi_no_bid_exempt_ids
            and getattr(row, "yes_bid", None) is not None
            and float(row.yes_bid) == 0.0
        )
    }

    graded_ids = {
        int(o.id)
        for o in cleaned_outcomes
        if row_carries_a_verdict(getattr(o, "resolution_source", None))
        or getattr(o, "is_winner", None) is not None
    }
    cleared_until: dict[int, datetime] = {}
    never_carried = set(graded_ids)
    for outcome in cleaned_outcomes:
        oid = int(outcome.id)
        if getattr(outcome, "current_probability", None) is not None or oid in never_carried:
            continue
        stamp = _as_utc(getattr(outcome, "price_changed_at", None))
        if stamp is None:
            never_carried.add(oid)
        else:
            cleared_until[oid] = stamp

    carried_quotes = carry_forward_quotes(
        raw_by_time,
        do_not_carry=never_carried,
        carry_until=cleared_until,
    )
    carried_no_bid = carry_forward_quotes(
        raw_kalshi_no_bid_by_time,
        do_not_carry=never_carried,
        carry_until=cleared_until,
    )
    outcome_names = {int(o.id): str(o.name or "") for o in cleaned_outcomes}
    incomplete_for_devig = set(incomplete_times)
    devigged = devigged_consensus_by_time(
        carried_quotes,
        mutually_exclusive=getattr(market, "mutually_exclusive", True),
        field_complete=field_complete,
        incomplete_times=incomplete_for_devig,
        graded_outcome_ids=graded_ids,
        outcome_names=outcome_names,
        question=getattr(market, "name", None),
        kalshi_no_bid_by_time=carried_no_bid,
        no_bid_outcome_ids=no_bid_ids,
        omit_over_sum_cap=board_uses_scaled,
    )
    if not devigged:
        return {}

    rendered_cache: dict[datetime, dict[int, tuple[float, int]]] = {}

    def _rendered_at(ts: datetime) -> dict[int, tuple[float, int]]:
        cached = rendered_cache.get(ts)
        if cached is not None:
            return cached
        point = devigged.get(ts)
        if not point:
            rendered_cache[ts] = {}
            return {}
        instant_complete = field_complete and (ts not in incomplete_for_devig)
        allocated = _allocate_rendered_percents_at_instant(
            market,
            point,
            outcome_names=outcome_names,
            field_complete=instant_complete,
            book_columns=carried_quotes.get(ts, {}),
            no_bid_by_book=carried_no_bid.get(ts, {}),
            no_bid_ids=no_bid_ids,
        )
        rendered_cache[ts] = allocated
        return allocated

    per_outcome: dict[int, list[tuple[datetime, float, int]]] = {}
    for oid in requested_outcome_ids:
        ts_list = sorted(own_instants.get(oid, ()))
        series: list[tuple[datetime, float, int]] = []
        for ts in ts_list:
            rendered = _rendered_at(ts).get(oid)
            if rendered is None:
                continue
            series.append((ts, rendered[0], rendered[1]))

        if oid not in resolved_ids and series:
            closing = carried_endpoint(
                oid,
                devigged,
                own=own_instants.get(oid, ()),
                observed=observed_at.get(oid, ()),
                drawn_last=series[-1][1],
                ordered=True,
            )
            if closing is not None:
                closing_rendered = _rendered_at(closing[0]).get(oid)
                if closing_rendered is not None and closing[0] != series[-1][0]:
                    series.append((closing[0], closing_rendered[0], closing_rendered[1]))

        per_outcome[oid] = series
    per_outcome.update(trade_series)
    return per_outcome


async def load_rodeo_outcome_history(
    db: AsyncSession,
    outcome_ids: Sequence[int],
    *,
    now_utc: Optional[datetime] = None,
    chart_days: int = DEFAULT_CHART_DAYS,
    chart_max_points: int = DEFAULT_CHART_MAX_POINTS,
    bucket_seconds: int = DEFAULT_BUCKET_SECONDS,
    withheld_ids_by_market: Optional[Mapping[int, Collection[int]]] = None,
) -> dict[int, dict[str, Any]]:
    """Load 30-day (25-35d) whole percent + reveal chart points for ``outcome_ids``.

    Uses at most 5 SQL queries when ``withheld_ids_by_market`` is supplied, or
    at most 7 queries standalone (0 queries when ``outcome_ids`` is empty),
    regardless of ``len(outcome_ids)`` or market count. Never mutates loaded
    ``FuturesMarket`` instances in ``db``.
    """
    requested_ids = list(dict.fromkeys(int(oid) for oid in outcome_ids if oid is not None))
    if not requested_ids:
        return {}

    now = _as_utc(now_utc) or datetime.now(timezone.utc)
    lookback_days = max(int(chart_days), HISTORY_WINDOW_MAX_DAYS)
    window_start = now - timedelta(days=lookback_days)
    chart_cutoff = now - timedelta(days=int(chart_days))
    target_ts = now - timedelta(days=HISTORY_TARGET_DAYS)
    win_start = now - timedelta(days=HISTORY_WINDOW_MAX_DAYS)
    win_end = now - timedelta(days=HISTORY_WINDOW_MIN_DAYS)
    is_pg = _session_is_postgres(db)

    # Query 1: resolve requested outcomes -> parent markets.
    if is_pg:
        pair_rows = (
            await db.execute(_OUTCOME_MARKET_SQL, {"outcome_ids": requested_ids})
        ).all()
    else:
        pair_rows = (
            await db.execute(
                select(FuturesOutcome.id, FuturesOutcome.market_id).where(
                    FuturesOutcome.id.in_(requested_ids)
                )
            )
        ).all()

    outcome_to_market = {int(oid): int(mid) for oid, mid in pair_rows if mid is not None}
    if not outcome_to_market:
        return {}

    market_ids = sorted(set(outcome_to_market.values()))

    # Query 2: load parent FuturesMarket rows.
    markets = (
        await db.scalars(select(FuturesMarket).where(FuturesMarket.id.in_(market_ids)))
    ).all()
    markets_by_id = {int(m.id): m for m in markets}

    # Query 3: load ALL outcomes for those markets so field de-vig, #23 squeeze,
    # and largest-remainder allocation see the complete market board.
    all_outcomes = (
        await db.scalars(
            select(FuturesOutcome)
            .where(FuturesOutcome.market_id.in_(market_ids))
            .order_by(FuturesOutcome.market_id.asc(), FuturesOutcome.id.asc())
        )
    ).all()
    outcomes_by_market: dict[int, list[FuturesOutcome]] = defaultdict(list)
    for outcome in all_outcomes:
        outcomes_by_market[int(outcome.market_id)].append(outcome)

    market_views_by_id: dict[int, _MarketView] = {}
    field_outcome_to_market: dict[int, int] = {}
    for mid in market_ids:
        market = markets_by_id.get(mid)
        if market is None:
            continue
        cleaned = _clean_market_outcomes(market, outcomes_by_market.get(mid, ()))
        market_views_by_id[mid] = _make_market_view(market, cleaned)
        for outcome in cleaned:
            field_outcome_to_market[int(outcome.id)] = mid
    for oid, mid in outcome_to_market.items():
        field_outcome_to_market.setdefault(oid, mid)

    all_field_oids = sorted(field_outcome_to_market.keys())
    if not all_field_oids:
        return {}

    # Optional Queries 6-7 (0 when caller supplies withheld_ids_by_market, or 0-2
    # batched trade queries across all candidate markets): page-parity price screen.
    resolved_withheld_by_market: dict[int, set[int]] = {}
    failed_withheld_markets: set[int] = set()
    missing_views: list[_MarketView] = []
    for mid, m_view in market_views_by_id.items():
        if withheld_ids_by_market is not None and mid in withheld_ids_by_market:
            supplied = withheld_ids_by_market[mid]
            resolved_withheld_by_market[mid] = (
                supplied if isinstance(supplied, MarketPriceScreen)
                else {int(oid) for oid in supplied}
            )
        elif m_view.outcomes:
            missing_views.append(m_view)
        else:
            resolved_withheld_by_market[mid] = set()
    if missing_views:
        computed_withheld = await withheld_price_outcome_ids_for_markets(
            db, missing_views
        )
        for m_view in missing_views:
            if m_view.id in computed_withheld:
                resolved_withheld_by_market[m_view.id] = computed_withheld[m_view.id]
            else:
                failed_withheld_markets.add(m_view.id)
                logger.warning(
                    "rodeo_history_withheld_screen_failed market_id=%s; omitting "
                    "history rather than falling back to partial refusals",
                    m_view.id,
                )

    # Query 4: bounded snapshot fetch across all field outcomes in window.
    snapshot_rows: list[FoldedSnapshotPoint] = []
    if is_pg:
        snap_res = await db.execute(
            _BUCKETED_SNAPSHOTS_PG_SQL,
            {
                "all_oids": all_field_oids,
                "window_start": window_start,
                "window_end": now,
                "bucket_seconds": max(60, int(bucket_seconds)),
            },
        )
        for raw in snap_res.all():
            snapshot_rows.append(
                FoldedSnapshotPoint(
                    id=int(raw[0]),
                    outcome_id=int(raw[1]),
                    bookmaker=str(raw[2] or ""),
                    probability=float(raw[3]),
                    captured_at=raw[4],
                    yes_bid=_as_float(raw[5]),
                    yes_ask=_as_float(raw[6]),
                    last_price=_as_float(raw[7]),
                    valid_until=raw[8],
                    reading_count=int(raw[9] or 1),
                )
            )
        # Query 5: include pre-window folded keeper rows straddling window_start.
        straddling = await fetch_straddling_folded_rows(
            db, all_field_oids, window_start, snapshot_rows
        )
        if straddling:
            snapshot_rows.extend(straddling)
    else:
        orm_rows = (
            await db.scalars(
                select(FuturesOddsSnapshot)
                .where(
                    FuturesOddsSnapshot.outcome_id.in_(all_field_oids),
                    FuturesOddsSnapshot.captured_at >= window_start,
                    FuturesOddsSnapshot.captured_at <= now,
                    FuturesOddsSnapshot.probability.isnot(None),
                )
                .order_by(
                    FuturesOddsSnapshot.captured_at.asc(),
                    FuturesOddsSnapshot.id.asc(),
                )
            )
        ).all()
        for row in orm_rows:
            snapshot_rows.append(
                FoldedSnapshotPoint(
                    id=int(row.id),
                    outcome_id=int(row.outcome_id),
                    bookmaker=str(row.bookmaker or ""),
                    probability=float(row.probability),
                    captured_at=row.captured_at,
                    american_odds=row.american_odds,
                    yes_bid=_as_float(row.yes_bid),
                    yes_ask=_as_float(row.yes_ask),
                    last_price=_as_float(row.last_price),
                    valid_until=row.valid_until,
                    reading_count=int(getattr(row, "reading_count", 1) or 1),
                )
            )

    rows_by_market: dict[int, list[FoldedSnapshotPoint]] = defaultdict(list)
    for row in snapshot_rows:
        mid = field_outcome_to_market.get(int(row.outcome_id))
        if mid is not None:
            rows_by_market[mid].append(row)

    requested_by_market: dict[int, list[int]] = defaultdict(list)
    for oid in requested_ids:
        mid = outcome_to_market.get(oid)
        if mid is not None:
            requested_by_market[mid].append(oid)

    results: dict[int, dict[str, Any]] = {}
    for mid, req_oids in requested_by_market.items():
        m_view = market_views_by_id.get(mid)
        if m_view is None:
            continue
        if mid in failed_withheld_markets:
            series_by_oid = {}
        else:
            series_by_oid = _build_market_outcome_series(
                m_view,
                rows_by_market.get(mid, ()),
                req_oids,
                market_withheld_ids=resolved_withheld_by_market.get(mid, ()),
                now=now,
                window_start=window_start,
                bucket_seconds=bucket_seconds,
            )
        for oid in req_oids:
            series = series_by_oid.get(oid, [])
            then_pt = _select_then_point(
                series,
                target_ts=target_ts,
                win_start=win_start,
                win_end=win_end,
            )
            chart_points = _compact_reveal_points(
                series,
                chart_cutoff=chart_cutoff,
                max_points=chart_max_points,
                anchor_point=then_pt,
            )
            results[oid] = {
                "outcome_id": oid,
                "market_id": mid,
                "then_percent": int(then_pt[2]) if then_pt is not None else None,
                "then_at": then_pt[0].isoformat() if then_pt is not None else None,
                "then_probability": (
                    round(float(then_pt[1]), 6) if then_pt is not None else None
                ),
                "chart_points": chart_points,
            }

    return results
