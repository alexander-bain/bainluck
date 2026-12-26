"""
'The Market Was Wrong' endpoint.

Surfaces recently completed games where the pre-game favorite lost (upsets)
and futures markets with the biggest post-game shifts. Shows how the betting
market misjudged outcomes — a daily highlight reel of market surprises.
"""

import asyncio
import calendar
import json
import logging
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta, timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models import Event, Sport, FuturesMarket, FuturesOutcome
from app.services import get_db
from app.utils.highlights import LEAGUE_TIERS
from app.utils.sport_keys import sport_display_name
from app.utils import movement_pool
from app.utils.capture_census import NO_VOLUME_SOURCES
from app.utils.exceptional_discover_cards import is_discover_junk_v9
from app.utils.futures_market_snapshot import reader_change_24h  # #10248
from app.utils.market_shock_detector import (
    MarketSeries,
    Reading,
    Shock,
    detect_shock,
    group_storylines,
    storyline_payload,
)

logger = logging.getLogger(__name__)

router = APIRouter()

# Tier 1 + 2 sport keys for prioritization
_PRIORITY_SPORT_KEYS = {k for k, v in LEAGUE_TIERS.items() if v <= 2}


@router.get("")
async def get_market_was_wrong(
    hours: int = Query(48, description="Look back period in hours", ge=6, le=168),
    limit: int = Query(20, description="Max items to return", ge=1, le=50),
    db: AsyncSession = Depends(get_db),
):
    """
    Get a ranked list of recent market surprises.

    Surfaces:
    1. **Upsets**: Games where the pre-game favorite lost
    2. **Big swings**: Completed games with the largest probability errors
    3. **Futures movers**: Championship/MVP odds that shifted significantly after recent results

    Items are ranked by how wrong the market was (bigger surprise = higher rank).
    """
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=hours)

    items = []

    # === 1. FIND UPSETS AND BIG MARKET ERRORS ===
    event_query = (
        select(Event)
        .join(Sport, Event.sport_id == Sport.id)
        .options(selectinload(Event.sport))
        .where(
            Event.status.in_(["completed", "closed"]),
            Event.commence_time >= cutoff,
            Event.opening_home_probability.isnot(None),
            Event.home_score.isnot(None),
            Event.away_score.isnot(None),
        )
        .order_by(Event.commence_time.desc())
        .limit(200)  # Safety cap
    )

    result = await db.execute(event_query)
    events = result.scalars().all()

    for event in events:
        opening_home = float(event.opening_home_probability)
        opening_away = float(event.opening_away_probability) if event.opening_away_probability else 1 - opening_home

        home_score = event.home_score
        away_score = event.away_score

        # Determine who won and who was favored
        if home_score == away_score:
            continue  # Ties aren't "wrong" per se

        home_won = home_score > away_score
        home_was_favored = opening_home > 0.5
        away_was_favored = opening_away > 0.5

        # Calculate "wrongness" — how far the market was from the actual result
        # Actual result is 1.0 (home won) or 0.0 (away won)
        actual_home_prob = 1.0 if home_won else 0.0
        market_error = abs(actual_home_prob - opening_home)

        # Is this an upset? (favorite lost)
        is_upset = (home_was_favored and not home_won) or (away_was_favored and home_won)

        # Determine the winner/loser names and probabilities
        winner = event.home_team_name if home_won else event.away_team_name
        loser = event.away_team_name if home_won else event.home_team_name
        winner_prob = opening_home if home_won else opening_away
        loser_prob = opening_away if home_won else opening_home
        winner_score = home_score if home_won else away_score
        loser_score = away_score if home_won else home_score

        # Score this item: bigger upset = higher score
        # Base: market error percentage (0-100)
        wrongness_score = market_error * 100

        # Bonus for true upsets (favorite lost)
        if is_upset:
            wrongness_score += 20

        # Bonus for major league games
        sport_key = event.sport.key if event.sport else None
        if sport_key in _PRIORITY_SPORT_KEYS:
            wrongness_score += 15

        # Min threshold: at least 10% market error to be interesting
        if market_error < 0.10 and not is_upset:
            continue

        # Upsets must be real (favorite had >55% chance)
        if is_upset and max(opening_home, opening_away) < 0.55:
            continue

        # Generate description
        if is_upset:
            fav_pct = round(loser_prob * 100)
            description = f"{winner} upset {loser} ({winner_score}-{loser_score}). {loser} was a {fav_pct}% favorite."
        else:
            description = f"{winner} beat {loser} ({winner_score}-{loser_score}), but the market only gave them {round(winner_prob * 100)}%."

        items.append({
            "type": "upset" if is_upset else "market_error",
            "score": round(wrongness_score, 1),
            "event_id": event.id,
            "sport": sport_key,
            # #6444 — the same rule as every other reader-facing serializer.
            "sport_name": (
                sport_display_name(event.sport.key, event.sport.name)
                if event.sport
                else None
            ),
            "home_team": event.home_team_name,
            "away_team": event.away_team_name,
            "home_score": home_score,
            "away_score": away_score,
            "winner": winner,
            "loser": loser,
            "winner_score": winner_score,
            "loser_score": loser_score,
            "winner_opening_prob": round(winner_prob, 3),
            "loser_opening_prob": round(loser_prob, 3),
            "market_error": round(market_error, 3),
            "is_upset": is_upset,
            "description": description,
            "commence_time": event.commence_time.isoformat(),
        })

    # === 2. FIND BIGGEST FUTURES MOVERS ===
    futures_query = (
        select(FuturesMarket)
        .options(
            selectinload(FuturesMarket.outcomes),
            selectinload(FuturesMarket.sport),
        )
        .where(
            FuturesMarket.status == "open",
            FuturesMarket.market_tier.isnot(None),
            FuturesMarket.market_tier <= 3,  # Championship, conference, awards
        )
        .limit(50)
    )

    futures_result = await db.execute(futures_query)
    markets = futures_result.scalars().unique().all()

    for market in markets:
        for outcome in market.outcomes:
            # #10248 D5: a DataGolf leg states its dated day move, not a 90 s
            # poll delta; with no dated move it is 0 and the cut below drops it.
            chg = reader_change_24h(
                market, outcome.id, outcome.current_probability,
                outcome.probability_change_24h,
            )
            change_24h = float(chg) if chg else 0
            abs_change = abs(change_24h)

            # Only include significant movers (>3% in 24h)
            if abs_change < 0.03:
                continue

            current_prob = float(outcome.current_probability) if outcome.current_probability else None
            if current_prob is None:
                continue

            direction = "surged" if change_24h > 0 else "dropped"
            pct_change = round(abs_change * 100, 1)

            # Score: bigger move = higher score
            mover_score = abs_change * 100
            # Bonus for championship markets
            if market.market_tier == 1:
                mover_score += 10
            # Bonus for major leagues
            if market.llm_sport_category in ("basketball", "football", "baseball", "hockey"):
                mover_score += 5

            from app.utils.series_card_labels import market_threshold_label, reader_outcome_name

            display_outcome_name = (
                reader_outcome_name(
                    getattr(outcome, "external_id", None),
                    outcome.name,
                    market_threshold_label(market),
                    market_name=getattr(market, "name", None),
                )
                or outcome.name
            )
            description = (
                f"{display_outcome_name} {direction} {pct_change}% to {round(current_prob * 100)}% "
                f"in {market.name}"
            )

            items.append({
                "type": "futures_mover",
                "score": round(mover_score, 1),
                "market_id": market.id,
                "market_name": market.name,
                "market_tier": market.market_tier,
                "sport": market.sport.key if market.sport else None,
                # #6444 — as above, for the futures half of the same response.
                "sport_name": (
                    sport_display_name(market.sport.key, market.sport.name)
                    if market.sport
                    else None
                ),
                "llm_sport_category": market.llm_sport_category,
                "outcome_name": display_outcome_name,
                "current_probability": round(current_prob, 3),
                "change_24h": round(change_24h, 3),
                "direction": direction,
                "description": description,
            })

    # === RANK AND RETURN ===
    items.sort(key=lambda x: x["score"], reverse=True)
    items = items[:limit]

    return {
        "items": items,
        "total": len(items),
        "hours": hours,
        "generated_at": now.isoformat(),
    }


# ── Moving now: real moves, grouped into storylines ─────────────────────────
#
# The measuring and the grouping live in `app/utils/market_shock_detector.py`.
# This half only reads: a bounded pool of markets, their readings for the last
# day, and nothing else. The answer is cached, so a reader costs one Redis read.

#: Sources whose own readings ARE the number the product shows. A sportsbook
#: market shows a consensus of several books, and stored history holds each book
#: raw, so a sportsbook move cannot be measured like-for-like here.
RIPPLE_SOURCES: tuple[str, ...] = ("kalshi", "polymarket")
RIPPLES_CACHE_KEY = "bainluck:market_moves:ripples:v1"
RIPPLES_CACHE_TTL_SECONDS = 120
RIPPLES_MAX_STORYLINES = 12

#: The pool is the markets with the largest stored 24-hour change. See
#: `movement_pool.market_pool_subquery` for why that bound is index-friendly.
_RIPPLE_POOL_MARKETS = 60
_RIPPLE_OUTCOMES_PER_MARKET = 2
_RIPPLE_HISTORY = timedelta(hours=26)
#: Past this many rows the read is refused, never served in part.
_RIPPLE_ROW_CAP = 40_000
#: A history row is written when a number changes, not on every read. So "the
#: new level is still there" can only be inferred: no newer row, while the same
#: source is still writing rows for other markets. Past this silence it is not.
_RIPPLE_SOURCE_QUIET = timedelta(minutes=20)

_GENERIC_OUTCOME_RE = re.compile(
    r"^(?:yes|no|over|under|other|others|none|field|draw|tie|any other)\b|^[<>≤≥$\d]",
    re.IGNORECASE,
)

_MONTH_NUMBERS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}
_MONTH_PATTERN = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\.?"
)
_ELLIPSIS_DATE_STEM_RE = re.compile(
    r"\b(?:on|by|before|in|until|through|after|at|prior\s+to)\s*(?:\.{2,}|…)\s*\??[\"'”’\s]*$",
    re.IGNORECASE,
)
_TRAILING_ELLIPSIS_RE = re.compile(r"(?:\.{3}|…)\s*\??[\"'”’\s]*$")
_DATE_OUTCOME_RUNG_RE = re.compile(
    rf"\b{_MONTH_PATTERN}\s+(?:\d{{1,2}}(?:st|nd|rd|th)?(?:\s*,?\s*20\d{{2}})?|20\d{{2}})\b"
    r"|\b20\d{2}-\d{2}-\d{2}\b|\bQ[1-4]\s+20\d{2}\b|\b20\d{2}\b",
    re.IGNORECASE,
)
_MONTH_DAY_YEAR_RE = re.compile(
    rf"\b(?P<prep>before\s+)?(?P<month>{_MONTH_PATTERN})\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?,?\s+(?P<year>20\d{{2}})\b",
    re.IGNORECASE,
)
_DAY_MONTH_YEAR_RE = re.compile(
    rf"\b(?P<prep>before\s+)?(?P<day>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<month>{_MONTH_PATTERN})\s+(?P<year>20\d{{2}})\b",
    re.IGNORECASE,
)
_ISO_DATE_RE = re.compile(
    r"\b(?P<prep>before\s+)?(?P<year>20\d{2})-(?P<month>\d{2})-(?P<day>\d{2})\b",
    re.IGNORECASE,
)
_MONTH_YEAR_DEADLINE_RE = re.compile(
    rf"\b(?P<prep>in|by|before|through|until|during|for)\s+(?P<month>{_MONTH_PATTERN})\s+(?P<year>20\d{{2}})\b",
    re.IGNORECASE,
)
_COMPARISON_PREFIX_RE = re.compile(
    r"\b(?:since|from|after|than(?:\s+on)?|vs\.?|versus|compared\s+to)\s+$",
    re.IGNORECASE,
)
_YEAR_RE = re.compile(r"\b(20\d{2})\b")


def _is_ellipsis_date_ladder(
    title: str, outcome_labels: Sequence[str] = ()
) -> bool:
    """True for fill-in-the-blank date-ladder stems such as ``...on...?`` or ``...by...?``."""
    collapsed = " ".join((title or "").split())
    if not collapsed:
        return False
    if _ELLIPSIS_DATE_STEM_RE.search(collapsed):
        return True
    if _TRAILING_ELLIPSIS_RE.search(collapsed):
        return any(
            _DATE_OUTCOME_RUNG_RE.search(str(label or "")) for label in outcome_labels
        )
    return False


def _extract_title_dates(title: str) -> list[date]:
    """Extract non-comparison explicit 4-digit-year dates from a market title."""
    found: list[date] = []
    covered_spans: list[tuple[int, int]] = []

    def _is_comparison(start: int) -> bool:
        return bool(_COMPARISON_PREFIX_RE.search(title[:start]))

    def _record(start: int, end: int, d: date, before_deadline: bool) -> None:
        if _is_comparison(start):
            return
        found.append(d - timedelta(days=1) if before_deadline else d)
        covered_spans.append((start, end))

    for regex in (_MONTH_DAY_YEAR_RE, _DAY_MONTH_YEAR_RE):
        for match in regex.finditer(title):
            month_num = _MONTH_NUMBERS.get(match.group("month").lower().rstrip("."))
            if month_num is None:
                continue
            try:
                parsed = date(int(match.group("year")), month_num, int(match.group("day")))
            except ValueError:
                continue
            _record(
                match.start(),
                match.end(),
                parsed,
                bool(match.group("prep")),
            )

    for match in _ISO_DATE_RE.finditer(title):
        try:
            parsed = date(
                int(match.group("year")),
                int(match.group("month")),
                int(match.group("day")),
            )
        except ValueError:
            continue
        _record(
            match.start(),
            match.end(),
            parsed,
            bool(match.group("prep")),
        )

    for match in _MONTH_YEAR_DEADLINE_RE.finditer(title):
        if any(start <= match.start() < end for start, end in covered_spans):
            continue
        month_num = _MONTH_NUMBERS.get(match.group("month").lower().rstrip("."))
        if month_num is None:
            continue
        year_num = int(match.group("year"))
        prep = match.group("prep").lower()
        if prep == "before":
            parsed = date(year_num, month_num, 1) - timedelta(days=1)
        else:
            last_day = calendar.monthrange(year_num, month_num)[1]
            parsed = date(year_num, month_num, last_day)
        _record(match.start(), match.end(), parsed, False)

    return found


def _has_elapsed_title_date(
    title: str, outcome_labels: Sequence[str], now: datetime
) -> bool:
    """True when every explicit event/deadline date in the title has already elapsed.

    Uses a UTC-12 cutoff so an event dated "December 23, 2026" stays eligible
    throughout December 23 across all US timezones while "December 19, 2026" is
    dropped on December 23.
    """
    collapsed = " ".join((title or "").split())
    if not collapsed:
        return False
    dates = _extract_title_dates(collapsed)
    if not dates:
        return False

    cutoff_date = (_utc(now) - timedelta(hours=12)).date()
    if any(d >= cutoff_date for d in dates):
        return False

    # Spare markets referencing a future year in the title or any outcome rung.
    title_years = [int(y) for y in _YEAR_RE.findall(collapsed)]
    if any(y > cutoff_date.year for y in title_years):
        return False
    for label in outcome_labels:
        label_s = " ".join(str(label or "").split())
        if not label_s:
            continue
        if any(int(y) > cutoff_date.year for y in _YEAR_RE.findall(label_s)):
            return False
        if any(d >= cutoff_date for d in _extract_title_dates(label_s)):
            return False

    return max(dates) < cutoff_date

_RIPPLE_READINGS_SQL = text(
    """
    SELECT s.outcome_id, s.bookmaker, s.probability, s.yes_bid, s.yes_ask, s.captured_at
      FROM futures_odds_snapshots s
     WHERE s.outcome_id = ANY(CAST(:ids AS integer[]))
       AND s.bookmaker = ANY(CAST(:books AS text[]))
       AND s.captured_at >= :since
    UNION ALL
    SELECT fo.id, b.bookmaker, b.probability, b.yes_bid, b.yes_ask, b.captured_at
      FROM futures_outcomes fo
      JOIN LATERAL (
            SELECT bookmaker, probability, yes_bid, yes_ask, captured_at
              FROM futures_odds_snapshots
             WHERE outcome_id = fo.id
               AND bookmaker = ANY(CAST(:books AS text[]))
               AND captured_at < :since
             ORDER BY captured_at DESC
             LIMIT 1
      ) b ON TRUE
     WHERE fo.id = ANY(CAST(:ids AS integer[]))
     LIMIT :cap
    """
)

_ripples_build_lock = asyncio.Lock()


class RipplesUnavailable(RuntimeError):
    """The moves could not be read whole. Never answered as "nothing moved"."""


def _utc(moment: datetime | None) -> datetime | None:
    if moment is None:
        return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def _number(value: Any) -> float | None:
    return None if value is None else float(value)


def _ripple_candidates(
    rows: list[Any], *, now: datetime | None = None
) -> list[Any]:
    """The outcomes worth reading history for: one side of a yes-or-no market,
    the biggest stored movers of a field."""
    clock = _utc(now) or datetime.now(UTC)
    by_market: dict[int, list[Any]] = {}
    for row in rows:
        by_market.setdefault(row.market_id, []).append(row)

    chosen: list[Any] = []
    for market_rows in by_market.values():
        first = market_rows[0]
        title = first.market_name or ""
        outcome_labels = [r.name for r in market_rows if r.name]
        if is_discover_junk_v9(
            title,
            first.llm_sport_category or "",
            outcome_labels=outcome_labels,
        ):
            continue
        if any(r.is_winner is True for r in market_rows):
            # A result is in, whatever the market's status still says.
            continue
        res_date = _utc(getattr(first, "resolution_date", None))
        if res_date is not None and res_date <= clock:
            continue
        if _is_ellipsis_date_ladder(title, outcome_labels):
            continue
        if _has_elapsed_title_date(title, outcome_labels, clock):
            continue
        names = {(r.name or "").strip().lower() for r in market_rows}
        binary = len(market_rows) == 1 or names <= {"yes", "no"}
        open_rows = market_rows
        if binary:
            yes_side = [r for r in open_rows if (r.name or "").strip().lower() != "no"]
            picked = yes_side[:1]
        else:
            picked = sorted(
                open_rows,
                key=lambda r: (-abs(float(r.probability_change_24h or 0.0)), r.id),
            )[:_RIPPLE_OUTCOMES_PER_MARKET]
        chosen.extend((r, binary) for r in picked)
    return chosen


async def build_breaking_ripples(
    db: AsyncSession, *, now: datetime | None = None
) -> dict[str, Any]:
    """Read the pool, measure every candidate, and group what really moved."""
    clock = _utc(now) or datetime.now(UTC)
    pool = movement_pool.market_pool_subquery(
        pool_size=_RIPPLE_POOL_MARKETS,
        statuses=("open", "active"),
        conditions=(
            FuturesMarket.source.in_(RIPPLE_SOURCES),
            FuturesMarket.event_id.is_(None),
        ),
    )
    rows = (
        await db.execute(
            select(
                FuturesOutcome.id,
                FuturesOutcome.market_id,
                FuturesOutcome.name,
                FuturesOutcome.team_id,
                FuturesOutcome.current_probability,
                FuturesOutcome.probability_change_24h,
                FuturesOutcome.last_updated,
                FuturesOutcome.is_winner,
                FuturesMarket.name.label("market_name"),
                FuturesMarket.source,
                FuturesMarket.volume_24h,
                FuturesMarket.created_at,
                FuturesMarket.resolution_date,
                FuturesMarket.llm_league,
                FuturesMarket.llm_sport_category,
                FuturesMarket.group_id,
            )
            .join(FuturesMarket, FuturesMarket.id == FuturesOutcome.market_id)
            .where(
                FuturesOutcome.market_id.in_(pool),
                FuturesOutcome.current_probability.isnot(None),
            )
        )
    ).all()
    candidates = _ripple_candidates(list(rows), now=clock)
    counts = {
        "markets": len({row.market_id for row, _binary in candidates}),
        "outcomes": len(candidates),
        "moves": 0,
    }
    if not candidates:
        return {
            "storylines": [],
            "generated_at": clock.isoformat(),
            "considered": counts,
        }

    readings_rows = (
        await db.execute(
            _RIPPLE_READINGS_SQL,
            {
                "ids": [row.id for row, _binary in candidates],
                "books": list(RIPPLE_SOURCES),
                "since": clock - _RIPPLE_HISTORY,
                "cap": _RIPPLE_ROW_CAP + 1,
            },
        )
    ).all()
    if len(readings_rows) > _RIPPLE_ROW_CAP:
        raise RipplesUnavailable(f"more than {_RIPPLE_ROW_CAP} readings in the pool")

    readings: dict[int, list[Reading]] = {}
    newest_by_source: dict[str, datetime] = {}
    for reading_row in readings_rows:
        captured = _utc(reading_row.captured_at)
        if captured is None or reading_row.probability is None:
            continue
        readings.setdefault(reading_row.outcome_id, []).append(
            Reading(
                at=captured,
                probability=float(reading_row.probability),
                bid=_number(reading_row.yes_bid),
                ask=_number(reading_row.yes_ask),
            )
        )
        newest = newest_by_source.get(reading_row.bookmaker)
        if newest is None or captured > newest:
            newest_by_source[reading_row.bookmaker] = captured

    shocks: list[Shock] = []
    for row, binary in candidates:
        own = sorted(readings.get(row.id, []), key=lambda r: r.at)
        if not own:
            continue
        source_newest = newest_by_source.get(row.source)
        source_writing = (
            source_newest is not None and clock - source_newest <= _RIPPLE_SOURCE_QUIET
        )
        last = own[-1]
        seen = (
            clock if source_writing else max(last.at, _utc(row.last_updated) or last.at)
        )
        own[-1] = Reading(
            at=last.at,
            probability=last.probability,
            last_seen=seen,
            bid=last.bid,
            ask=last.ask,
        )
        name = (row.name or "").strip()
        subject = None if binary or _GENERIC_OUTCOME_RE.search(name) else name
        verdict = detect_shock(
            MarketSeries(
                outcome_id=row.id,
                market_id=row.market_id,
                market_title=row.market_name or "",
                outcome_name=name,
                source=row.source,
                readings=own,
                shown_probability=_number(row.current_probability),
                volume_24h=_number(row.volume_24h),
                reports_volume=row.source not in NO_VOLUME_SOURCES,
                created_at=_utc(row.created_at),
                resolves_at=_utc(row.resolution_date),
                is_binary=binary,
                league=row.llm_league,
                team_id=row.team_id,
                group_id=row.group_id,
                subject=subject,
            ),
            clock,
        )
        if verdict.shock is not None:
            shocks.append(verdict.shock)

    counts["moves"] = len(shocks)
    storylines = group_storylines(shocks, limit=RIPPLES_MAX_STORYLINES)
    return {
        "storylines": [storyline_payload(storyline) for storyline in storylines],
        "generated_at": clock.isoformat(),
        "considered": counts,
    }


def _clamp_ripples_limit(limit: int) -> int:
    return max(1, min(int(limit), RIPPLES_MAX_STORYLINES))


def _ripples_view(payload: dict[str, Any], limit: int) -> dict[str, Any]:
    return {**payload, "storylines": list(payload["storylines"])[:limit]}


@router.get("/ripples")
async def get_breaking_ripples(
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: Annotated[int, Query(description="Max storylines to return")] = 6,
) -> dict[str, Any]:
    """Moves that are real, dated and confirmed, grouped into storylines.

    A storyline is one lead move plus the related moves that came with it. It
    says they moved together and never says why. An empty list means nothing
    qualified; a read that could not be completed answers 503, never an empty
    list.
    """
    from app.tasks.redis_state import get_redis_client

    limit = _clamp_ripples_limit(limit)

    def _read_cache(client: Any) -> dict[str, Any] | None:
        if client is None:
            return None
        try:
            cached = client.get(RIPPLES_CACHE_KEY)
            parsed = json.loads(cached) if cached else None
        except Exception:  # noqa: BLE001 - a cache miss, never an outage
            return None
        # An entry without its list is damaged, and is rebuilt rather than
        # served as "nothing moved".
        if isinstance(parsed, dict) and isinstance(parsed.get("storylines"), list):
            return parsed
        return None

    redis: Any = None
    try:
        redis = get_redis_client()
    except Exception:  # noqa: BLE001 - Redis down means build, not fail
        redis = None

    cached = _read_cache(redis)
    if cached is not None:
        return _ripples_view(cached, limit)

    async with _ripples_build_lock:
        cached = _read_cache(redis)
        if cached is not None:
            return _ripples_view(cached, limit)
        try:
            payload = await build_breaking_ripples(db)
        except RipplesUnavailable as exc:
            logger.warning("market moves ripples refused: %s", exc)
            raise HTTPException(
                status_code=503, detail="Moves are unavailable right now."
            ) from exc
        if redis is not None:
            try:
                redis.setex(
                    RIPPLES_CACHE_KEY,
                    RIPPLES_CACHE_TTL_SECONDS,
                    json.dumps(payload, default=str),
                )
            except Exception:
                logger.debug("market moves ripples cache write failed", exc_info=True)
    return _ripples_view(payload, limit)
