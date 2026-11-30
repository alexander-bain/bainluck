"""Read-side reconciliation of finished golf winner markets from in-window snapshots (#13426).

Historical DataGolf winner markets ingested before `#191` / `#11315` could
receive next week's leaderboard / probabilities on the same `FuturesMarket` row
and then be graded from those post-end rows (e.g., Masters `9230484` marked Matt
Fitzpatrick `1.0` from RBC Heritage on April 19 while Rory McIlroy held `1.0`
inside the Masters window on April 14).

This pure module detects stored winners whose latest evidence contradicts the
tournament's own end window and reconstructs a detached market view from
snapshots captured up to that end window without mutating stored database rows.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Mapping

from app.utils.futures_source_mark import _RESULT_SOURCES

#: Sunday `00:00Z + 77h` = Wednesday `05:00Z` UTC: accommodates US/Hawaii Sunday
#: finishes (+29h), Monday weather finishes (+37h+), and Tuesday settlement
#: writes (+65h) while cutting off Thursday next-week tournaments (+96h).
GOLF_FINISHED_WINNER_DATE_GRACE = timedelta(hours=77)
GOLF_FINISHED_WINNER_TS_GRACE = timedelta(hours=53)

#: Pre-tournament readings captured up to two weeks before tee-off still identify
#: legitimate tournament entrants; first readings strictly after end do not.
GOLF_FINISHED_WINNER_FIELD_LOOKBACK = timedelta(days=14)

GOLF_FINISHED_WINNER_PROB_THRESHOLD = 0.95

_BOOKMAKER_BY_SOURCE = {
    "datagolf": "datagolf_model",
    "kalshi": "kalshi",
    "polymarket": "polymarket",
}

_PREFERRED_WINNER_SOURCES = (
    "datagolf_settlement",
    "leaderboard",
    "api_settlement",
    "clob_authoritative",
    "clob_field_repair",
    "clob_ordinal",
)


def parse_golf_window_dt(raw: Any) -> tuple[datetime | None, bool]:
    """Parse a date/datetime/ISO string to ``(utc_datetime, is_date_only)``."""
    if raw is None:
        return None, False
    if isinstance(raw, datetime):
        dt = raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
        dt = dt.astimezone(timezone.utc)
        is_date_only = (
            dt.hour == 0 and dt.minute == 0 and dt.second == 0 and dt.microsecond == 0
        )
        return dt, is_date_only
    if isinstance(raw, date):
        return datetime(raw.year, raw.month, raw.day, tzinfo=timezone.utc), True
    if isinstance(raw, str):
        s = raw.strip()
        if not s:
            return None, False
        if len(s) == 10:
            try:
                parsed_d = date.fromisoformat(s)
                return (
                    datetime(
                        parsed_d.year, parsed_d.month, parsed_d.day, tzinfo=timezone.utc
                    ),
                    True,
                )
            except ValueError:
                # Non-YYYY-MM-DD 10-char string falls through to full ISO parsing below.
                pass
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None, False
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        else:
            dt = dt.astimezone(timezone.utc)
        is_date_only = (
            dt.hour == 0 and dt.minute == 0 and dt.second == 0 and dt.microsecond == 0
        )
        return dt, is_date_only
    return None, False


def snapshot_bookmaker_for_market(source: str | None) -> str | None:
    """Map a futures market source to its snapshot bookmaker key."""
    if not source:
        return None
    return _BOOKMAKER_BY_SOURCE.get(source.strip().lower())


def _resolve_finished_winner_window_parts(
    market: Any,
    *,
    start_date: Any = None,
    end_date: Any = None,
) -> tuple[datetime | None, datetime | None, datetime | None]:
    """Return ``(start_floor, end_dt, end_window)`` bounding one finished edition in UTC."""
    mkt_start, _ = parse_golf_window_dt(getattr(market, "commence_time", None))
    sched_start, _ = parse_golf_window_dt(start_date)
    mkt_end, mkt_end_date_only = parse_golf_window_dt(
        getattr(market, "resolution_date", None)
    )
    sched_end, sched_end_date_only = parse_golf_window_dt(end_date)

    if mkt_start is not None:
        start_floor = mkt_start
    elif sched_start is not None and (
        mkt_end is None or 0 <= (mkt_end.date() - sched_start.date()).days <= 30
    ):
        start_floor = sched_start
    else:
        start_floor = None

    if mkt_end is not None:
        if (
            sched_end is not None
            and abs((sched_end.date() - mkt_end.date()).days) <= 21
            and sched_end < mkt_end
        ):
            end_dt, end_is_date_only = sched_end, sched_end_date_only
        else:
            end_dt, end_is_date_only = mkt_end, mkt_end_date_only
    elif sched_end is not None and (
        start_floor is None or 0 <= (sched_end.date() - start_floor.date()).days <= 30
    ):
        end_dt, end_is_date_only = sched_end, sched_end_date_only
    elif start_floor is not None:
        end_dt = start_floor + timedelta(days=3)
        return start_floor, end_dt, end_dt + GOLF_FINISHED_WINNER_DATE_GRACE
    else:
        return None, None, None

    grace = (
        GOLF_FINISHED_WINNER_DATE_GRACE
        if end_is_date_only
        else GOLF_FINISHED_WINNER_TS_GRACE
    )
    end_window = end_dt + grace

    if start_floor is not None and end_window < start_floor:
        return None, None, None
    return start_floor, end_dt, end_window


def resolve_finished_winner_window(
    market: Any,
    *,
    start_date: Any = None,
    end_date: Any = None,
) -> tuple[datetime | None, datetime | None]:
    """Return ``(start_floor, end_window)`` bounding one finished edition in UTC."""
    start_floor, _end_dt, end_window = _resolve_finished_winner_window_parts(
        market, start_date=start_date, end_date=end_date
    )
    return start_floor, end_window


def resolve_finished_winner_end_cap(
    market: Any,
    *,
    start_date: Any = None,
    end_date: Any = None,
) -> tuple[datetime | None, datetime | None]:
    """Return ``(end_window, end_day_start)`` matching ``resolve_finished_winner_window``."""
    _start_floor, end_dt, end_window = _resolve_finished_winner_window_parts(
        market, start_date=start_date, end_date=end_date
    )
    if end_dt is None or end_window is None:
        return None, None
    return end_window, end_dt.replace(hour=0, minute=0, second=0, microsecond=0)


def leaderboard_updated_at(market: Any) -> datetime | None:
    """Return ``market_metadata['leaderboard_updated_at']`` as UTC datetime if valid."""
    meta = getattr(market, "market_metadata", None)
    if not isinstance(meta, Mapping):
        return None
    dt, _ = parse_golf_window_dt(meta.get("leaderboard_updated_at"))
    return dt


def stored_winner_is_post_end_contaminated(
    winner_probes: Mapping[int, tuple[datetime | None, float | None, datetime | None, float | None]],
    *,
    start_floor: datetime | None,
    end_window: datetime,
    lb_updated_at: datetime | None = None,
) -> bool:
    """Return True when stored ``is_winner`` rows conflict with readings up to ``end_window``."""
    if not winner_probes:
        return False

    lb_after = lb_updated_at is not None and lb_updated_at > end_window
    any_after = lb_after

    for in_win_ts, in_win_prob, last_ts, last_prob in winner_probes.values():
        last_after = last_ts is not None and last_ts > end_window
        if last_after:
            any_after = True

        valid_in_window = (
            in_win_ts is not None
            and in_win_ts <= end_window
            and (start_floor is None or in_win_ts >= start_floor)
            and in_win_prob is not None
            and in_win_prob >= GOLF_FINISHED_WINNER_PROB_THRESHOLD
        )

        # Stored winner reached 100% only after the tournament window ended, or
        # had a later non-winning price written after the window ended.
        if (last_after or lb_after) and not valid_in_window:
            return True
        if (
            last_after
            and last_prob is not None
            and last_prob < GOLF_FINISHED_WINNER_PROB_THRESHOLD
        ):
            return True

    if len(winner_probes) > 1 and any_after:
        return True

    return False


def _pick_preserved_result_source(market: Any, outcomes: list[Any]) -> str | None:
    winner_outcomes = [o for o in outcomes if getattr(o, "is_winner", None) is True]
    for group in (winner_outcomes, outcomes):
        by_src = {
            getattr(o, "resolution_source", None)
            for o in group
            if getattr(o, "resolution_source", None) in _RESULT_SOURCES
        }
        for preferred in _PREFERRED_WINNER_SOURCES:
            if preferred in by_src:
                return preferred
    non_loss_sources = _RESULT_SOURCES - {"datagolf_played_lost"}
    for outcome in outcomes:
        src = getattr(outcome, "resolution_source", None)
        if src in non_loss_sources:
            return src
    if getattr(market, "source", None) == "datagolf":
        return "leaderboard"
    return None


def _clone_outcome(
    outcome: Any,
    *,
    current_probability: float | None,
    is_winner: bool | None,
    resolution_source: str | None,
    calibration_probability: Any,
    opening_probability: Any,
) -> SimpleNamespace:
    return SimpleNamespace(
        id=getattr(outcome, "id", None),
        market_id=getattr(outcome, "market_id", None),
        external_id=getattr(outcome, "external_id", None),
        name=getattr(outcome, "name", ""),
        current_probability=current_probability,
        opening_probability=opening_probability,
        calibration_probability=calibration_probability,
        current_american_odds=getattr(outcome, "current_american_odds", None),
        is_winner=is_winner,
        resolution_source=resolution_source,
        probability_change_24h=None,
    )


def build_detached_market_from_readings(
    market: Any,
    pre_readings: Mapping[int, tuple[datetime, float]],
    *,
    start_floor: datetime | None,
    end_window: datetime,
) -> SimpleNamespace:
    """Build a detached market view derived strictly from snapshots up to ``end_window``."""
    outcomes = list(getattr(market, "outcomes", None) or ())
    field_floor = (
        start_floor - GOLF_FINISHED_WINNER_FIELD_LOOKBACK
        if start_floor is not None
        else None
    )

    in_field: list[tuple[Any, datetime, float]] = []
    in_window_winners: list[Any] = []

    for outcome in outcomes:
        oid = getattr(outcome, "id", None)
        if oid is None or oid not in pre_readings:
            continue
        pre_ts, pre_prob = pre_readings[oid]
        if pre_ts > end_window:
            continue
        if field_floor is not None and pre_ts < field_floor:
            continue
        # A >=95% winner snapshot captured before tee-off belongs to an earlier
        # week colliding on a reused/placeholder external_id (e.g. euro:TBD),
        # never to this tournament's pre-tournament field.
        if (
            start_floor is not None
            and pre_ts < start_floor
            and float(pre_prob) >= GOLF_FINISHED_WINNER_PROB_THRESHOLD
        ):
            continue
        in_field.append((outcome, pre_ts, float(pre_prob)))
        if (
            start_floor is None or pre_ts >= start_floor
        ) and float(pre_prob) >= GOLF_FINISHED_WINNER_PROB_THRESHOLD:
            in_window_winners.append(outcome)

    if len(in_window_winners) == 1:
        winner_id = getattr(in_window_winners[0], "id", None)
        res_src = _pick_preserved_result_source(market, outcomes)
        detached_outcomes = [
            _clone_outcome(
                outcome,
                current_probability=1.0 if getattr(outcome, "id", None) == winner_id else pre_prob,
                is_winner=True if getattr(outcome, "id", None) == winner_id else False,
                resolution_source=res_src,
                calibration_probability=pre_prob,
                opening_probability=getattr(outcome, "opening_probability", None),
            )
            for outcome, _pre_ts, pre_prob in in_field
        ]
    elif in_field:
        # No unique >=95% winner snapshot inside this edition's window: drop any
        # fake post-end winner grade and serve each entrant's pre-end price.
        detached_outcomes = [
            _clone_outcome(
                outcome,
                current_probability=pre_prob,
                is_winner=None,
                resolution_source=None,
                calibration_probability=pre_prob,
                opening_probability=getattr(outcome, "opening_probability", None),
            )
            for outcome, _pre_ts, pre_prob in in_field
        ]
    else:
        # Zero snapshots exist up to end_window: clear contaminated probabilities
        # and fake post-end winner grades so nothing shows a phantom 100% winner.
        detached_outcomes = [
            _clone_outcome(
                outcome,
                current_probability=None,
                is_winner=None,
                resolution_source=None,
                calibration_probability=None,
                opening_probability=None,
            )
            for outcome in outcomes
        ]

    meta = getattr(market, "market_metadata", None)
    detached_meta = dict(meta) if isinstance(meta, Mapping) else meta
    lb_at = leaderboard_updated_at(market)
    if isinstance(detached_meta, dict) and lb_at is not None and lb_at > end_window:
        detached_meta.pop("leaderboard", None)
        detached_meta.pop("leaderboard_updated_at", None)

    return SimpleNamespace(
        id=getattr(market, "id", None),
        name=getattr(market, "name", ""),
        source=getattr(market, "source", None),
        external_id=getattr(market, "external_id", None),
        status=getattr(market, "status", None),
        mutually_exclusive=getattr(market, "mutually_exclusive", None),
        market_type=getattr(market, "market_type", None),
        commence_time=getattr(market, "commence_time", None),
        resolution_date=getattr(market, "resolution_date", None),
        settled_at=getattr(market, "settled_at", None),
        market_metadata=detached_meta,
        outcomes=detached_outcomes,
    )
