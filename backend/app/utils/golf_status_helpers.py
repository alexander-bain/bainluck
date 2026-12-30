"""Pure stdlib golf tournament lifecycle and player-name helpers.

Extracted from ``app.utils.event_concept`` as a zero-dependency leaf module so
``app.utils.golf_live_leaderboard``, ``app.utils.event_concept``, and
``app.routes.golf`` can share these helpers without cyclic imports.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta, timezone

logger = logging.getLogger(__name__)

# Longest commence→resolution span a real golf tournament can plausibly have.
# Measured over the 8,242 golf markets carrying both fields: the mass ends at 34.9
# days and the next populated bucket starts at 74, so 180 sits in open space on both
# sides (Ryder Cup 2027, the row that prompted this, spans 398).
_MAX_PLAUSIBLE_TOURNAMENT_SPAN = timedelta(days=180)


def _commence_is_market_opening(tournament: dict, now_date: date) -> bool:
    """True when ``commence_time`` is a market's OPENING, not the event's start (#8141)."""
    if tournament.get("start_date"):
        return False
    commence_time = tournament.get("commence_time")
    resolution_date = tournament.get("resolution_date")
    if not commence_time or not resolution_date:
        return False
    try:
        resolves = datetime.fromisoformat(resolution_date)
        commences = datetime.fromisoformat(commence_time)
    except (ValueError, TypeError):
        return False
    return (
        resolves.date() >= now_date
        and resolves - commences > _MAX_PLAUSIBLE_TOURNAMENT_SPAN
    )


def _golf_status(tournament: dict, now: datetime | None = None) -> str:
    """Normalize golf's schedule_status into upcoming/live/settled (#14704, #8141)."""
    if tournament.get("champion"):
        return "settled"
    raw = (tournament.get("schedule_status") or "").lower().replace("-", "_")
    if raw in ("in_progress", "live", "active"):
        return "live"
    if raw in ("completed", "closed", "resolved", "final", "settled"):
        return "settled"

    now_date = (now or datetime.now(timezone.utc)).date()
    end_date = tournament.get("end_date")
    start_date = tournament.get("start_date") or tournament.get("commence_time")
    resolution_date = tournament.get("resolution_date")
    if _commence_is_market_opening(tournament, now_date):
        return "upcoming"
    if end_date:
        try:
            if datetime.fromisoformat(end_date).date() < now_date - timedelta(days=1):
                return "settled"
        except (ValueError, TypeError):
            # Fail open on malformed end_date so the tournament keeps its upcoming fallback.
            logger.debug("_golf_status: ignoring unparseable end_date=%r", end_date)
    elif start_date:
        try:
            if datetime.fromisoformat(start_date).date() < now_date - timedelta(days=7):
                return "settled"
        except (ValueError, TypeError):
            # Fail open on malformed start_date so the tournament keeps its upcoming fallback.
            logger.debug("_golf_status: ignoring unparseable start_date=%r", start_date)
    elif resolution_date:
        try:
            if datetime.fromisoformat(resolution_date).date() < now_date - timedelta(days=7):
                return "settled"
        except (ValueError, TypeError):
            # Fail open on malformed resolution_date so the tournament keeps its upcoming fallback.
            logger.debug("_golf_status: ignoring unparseable resolution_date=%r", resolution_date)
    return "upcoming"


def _golf_leaderboard_has_live_rows(leaderboard: list[dict] | None) -> bool:
    """True if the stored leaderboard proves play is underway (#144)."""
    for e in leaderboard or []:
        if (
            e.get("position")
            or e.get("thru")
            or e.get("total_score") is not None
            or e.get("today_score") is not None
        ):
            return True
    return False


def _golf_within_play_window(
    start_date: str | None,
    end_date: str | None,
    now: datetime,
) -> bool:
    """True if ``now`` falls within ``[start, end+1d]`` (1-day tail grace for tz skew)."""
    try:
        s = datetime.fromisoformat(start_date).date() if start_date else None
        e = datetime.fromisoformat(end_date).date() if end_date else None
    except (ValueError, TypeError):
        return False
    if s is None or e is None:
        return False
    return s <= now.date() <= (e + timedelta(days=1))


def _golf_start_in_future(start_date: str | None, now: datetime) -> bool:
    """True iff a KNOWN tournament start date is still in the future."""
    if not start_date:
        return False
    try:
        s = datetime.fromisoformat(start_date).date()
    except (ValueError, TypeError):
        return False
    return now.date() < s


def _golf_leaderboard_is_fresh(
    updated_at: str | None,
    now: datetime,
    *,
    max_age_hours: float = 12.0,
) -> bool:
    """True if the leaderboard was updated within ``max_age_hours`` of ``now``."""
    if not updated_at:
        return False
    try:
        ts = datetime.fromisoformat(updated_at.replace("Z", "+00:00"))
    except (ValueError, TypeError, AttributeError):
        return False
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return (now - ts).total_seconds() <= max_age_hours * 3600


def _norm_player_name(s: str | None) -> str:
    return re.sub(r"\s+", " ", (s or "").strip().lower())
