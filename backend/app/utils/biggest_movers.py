"""Biggest Movers — Slice 1 (Issue #9878).

PILLAR: DISCOVER · TRUTH
SHIP: Three window-aware movers collections (today, this week, this month) built
from the probabilities that the markets' own pages print, on an identical
basis/source set, excluding settled/closed markets, basis swaps, unbacked opening
points, newly listed markets, and 1-hour transient spikes, diversified across
leagues/events, with deterministic own-data reasons and zero model calls on the
read path. ``movement_readings`` says what a page prints now and printed then.

All three collections share one kind (``biggest_movers``) and start ``HELD`` in
``backend/data/grouping_licences.json``. Both Discover and ``/api/containers/{slug}``
gate on ``biggest_movers_licensed()``, so readers see nothing until licensed.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from itertools import pairwise
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, NamedTuple, Optional, Sequence

from app.utils.container_presentation import (
    container_public_href,
    market_destination,
)
from app.utils.discover_fun_tags import check_fun_taste_guard
from app.utils.feed_market_quality import hard_excluded_family
from app.utils.futures_liveness import BOOK_REFUSED_KEY, VENUE_SETTLED_KEY
from app.utils.futures_unsupported_price import (
    market_is_proved_exclusive_field,
    row_carries_a_verdict,
)
from app.utils.graded_card import rendered_percent
from app.utils.grouping_licence_registry import is_kind_licensed
from app.utils.hub_cross_venue_fold import is_cross_venue_copy
from app.utils.lopsided_group_guard import (
    ALL_CALL_217_TRAITS,
    repair_lopsided_group,
)
from app.utils.market_staleness import (
    _BARE_MONTH_RE,
    _EXPLICIT_MONTH_DAY_RE,
    _MONTH_YEAR_RE,
    RUNG_GRACE_DAYS,
    is_title_implied_stale,
    outcome_deadline_expired,
)
from app.utils.movement_readings import (
    ONE_SOURCE,
    RUN_GAP,
    TOLD_AFTER,
    Listed,
    PageNow,
    Reading,
    came_and_went,
    has_a_wide_book,
    holds_back,
    known_league,
    league_of,
    leave_room,
    list_an_hour_ago,
    list_at,
    lists_it_may_have_had,
    load_markets,
    movement_member,
    pages_now,
    percent_on_its_own_page,
    read_every_day,
    readings_of,
    same_words,
    says_the_same,
    shown_chance,
    stored_prices,
    stored_readings,
    traded_markets,
    whose_chance,
    without_marks,
    without_slips,
)
from app.utils.odds_math import devig_consensus
from app.utils.roundup_page_percent import (
    as_on_their_pages,
    move_on_its_page,
    nobody_bids,
    percent_on_its_page,
    percent_text,
)

if TYPE_CHECKING:
    from app.utils.roundup_containers import (
        RoundupMembers,
        RoundupProducer,
        RoundupRefusal,
    )


def _rc() -> Any:
    return importlib.import_module("app.utils.roundup_containers")

logger = logging.getLogger(__name__)

_DEFINITION_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "groupings"
    / "biggest_movers.json"
)
_KIND_DEFINITION = json.loads(_DEFINITION_PATH.read_text(encoding="utf-8"))

BIGGEST_MOVERS_KIND: str = str(_KIND_DEFINITION["kind"])
BIGGEST_MOVERS_RELATIONS: tuple[str, ...] = tuple(_KIND_DEFINITION["relations"])
BIGGEST_MOVERS_FORM_ID: str = str(_KIND_DEFINITION["form_id"])
MIN_MOVE_POINTS: int = int(_KIND_DEFINITION["min_move_points"])
MIN_ROWS: int = int(_KIND_DEFINITION["min_rows"])
MAX_ROWS: int = int(_KIND_DEFINITION["max_rows"])

TRANSIENT_REVERSION_WINDOW_SECONDS = 3600
#: A price of an hour or two says little about "yesterday". For half of the twelve hours around the
#: start the price has to be one from which two thirds of the move is true.
_AROUND_START = timedelta(hours=6)
_MOST_OF_A_MOVE = 2 / 3
#: So much of a move on the page has to be in the answer's own price. The rest came from the others'.
_OWN_PART = 0.5
# Window-specific freshness ceiling for the latest reading so stale series cannot qualify:
# - today (24h): 3h covers one 2h Kalshi + 1h Polymarket poll cycle with lag buffer (<=12.5% of day)
# - this_week (168h): 6h covers three poll cycles without serving day-old prices (~3.6% of week)
# - this_month (720h): 12h covers an overnight cycle while refusing day-old prices (~1.7% of month)
MAX_RECENT_OBSERVATION_AGE_HOURS_BY_WINDOW: dict[str, int] = {
    "today": 3,
    "this_week": 6,
    "this_month": 12,
}

_OPEN_MARKET_STATUSES = frozenset({"open", "active"})
_SETTLED_MARKET_STATUSES = frozenset(
    {"resolved", "settled", "closed", "suspended", "finalized", "determined", "void", "cancelled"}
)
_FINISHED_EVENT_STATUSES = frozenset({"completed", "final", "finished", "closed"})
#: A game that is still to be played or finished. Most games that only a venue lists never get a
#: score: once they are over, or called off, the app stores "suspended" and later "voided".
_GAME_STILL_ON = frozenset({"", "scheduled", "live"})
_VIGGED_BASES = frozenset(
    {"raw_vigged", "vigged", "raw_american", "unnormalized", "raw_implied"}
)
_ONE_NUMBER_BOOKS = frozenset(ONE_SOURCE.values())
#: So many points are the noise of a list whose prices are shared out.
_ABOUT = 2
#: How far back the result of another venue is looked for: the longest window.
_SETTLED_LATELY = timedelta(days=30)
#: How long a sportsbook list keeps the last price of an answer that the books have dropped: a day,
#: and until the next hourly poll.
_DROPPED_KEEPS_ITS_PRICE = timedelta(hours=25)
_GENERIC_OUTCOME_NAMES = frozenset({"yes", "no", "over", "under", ""})

#: Banned in the words that this module writes. ``whose_chance`` holds the shorter list for a
#: market's own title.
_FORBIDDEN_READER_COPY_RE = re.compile(
    r"\b(?:"
    r"container|containers|machinery|page|pages|question|questions|blend|blended"
    r"|kalshi|polymarket|predictit|manifold|draftkings|fanduel"
    r"|betmgm|caesars|betrivers|espnbet|pointsbet|betfair"
    r"|bookmaker|bookmakers|sportsbook|sportsbooks"
    r")\b|\u2014|\u2013",
    re.IGNORECASE,
)

_MARKET_SHORTLIST_LIMIT = 120

# Deadline phrasing stripped when collapsing multi-deadline families of one thing. A date
# counts only behind a word that makes it a deadline: "May" is also a name, and "after
# October 31" is another thing than "by October 31".
_MONTH = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
_PERIOD = (
    rf"(?:(?:mid|early|late)[- ])?(?:{_MONTH}(?:\s+\d{{1,2}}(?!\d)(?:st|nd|rd|th)?)?(?:,?\s*20\d{{2}})?"
    r"|q[1-4]\b(?:,?\s*20\d{2})?|20\d{2}(?:-\d{2})?\b|\d{1,2}/\d{1,2}(?:/\d{2,4})?\b"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)day\b|(?:week|month|quarter|season|year)\b"
    r"|thanksgiving\b|christmas\b|new year(?:'s)?\b(?: (?:day|eve)\b)?)"
)
_DEADLINE_CLAUSES_RE = re.compile(
    r"\b(?:before|by|prior to|on or before|no later than|until|through|in|during)\s+(?:the\s+|this\s+)?"
    rf"(?:(?:end|start|beginning)\s+of\s+(?:the\s+)?)?{_PERIOD}"
    r"|\bthis\s+(?:week|month|quarter|season|year)\b"
    r"|\bwithin\s+(?:the\s+next\s+)?\d+\s+(?:days?|weeks?|months?|years?)\b"
    r"|\b\d{4}-\d{2}-\d{2}\b"
    r"|\(\s*20\d{2}\s*\)",
    re.IGNORECASE,
)
_WHITESPACE_PUNCT_RE = re.compile(r"[\s\?\.\!\:\;\,]+")

TRAP_KEYS = (
    "settled_or_closed",
    "listed_inside_window",
    "missing_window_start_observation",
    "missing_recent_observation",
    "basis_or_source_changed",
    "transient_venue_correction",
    "below_min_move",
    "collapsed_deadline_duplicate",
    "nobody_bids",
    #: The page prints a dash for the answer now.
    "price_withheld",
    #: The page prints another number than the one worked out here.
    "another_number_on_the_page",
    "unknown_list_at_start",
    "moved_in_the_last_hour",
    #: A family that the owner took off Discover, or a price that we refuse to update.
    "kept_off_discover",
    "words_not_for_readers",
)


@dataclass(frozen=True)
class BiggestMoverWindowDefinition:
    slug: str
    window_key: str
    window_hours: int
    start_tolerance_hours: int
    window_label: str
    #: The start of the window in a row's words: "Up from 18% a week ago".
    then_label: str
    title: str
    kicker: str
    section_title: str
    subtitle: str
    footer: str


BIGGEST_MOVERS_DEFINITIONS: tuple[BiggestMoverWindowDefinition, ...] = tuple(
    BiggestMoverWindowDefinition(**raw) for raw in _KIND_DEFINITION["definitions"]
)
BIGGEST_MOVERS_BY_SLUG: dict[str, BiggestMoverWindowDefinition] = {
    defn.slug: defn for defn in BIGGEST_MOVERS_DEFINITIONS
}
BIGGEST_MOVERS_BY_WINDOW: dict[str, BiggestMoverWindowDefinition] = {
    defn.window_key: defn for defn in BIGGEST_MOVERS_DEFINITIONS
}


def biggest_movers_licensed() -> bool:
    """Return True only when the ``biggest_movers`` kind is licensed."""
    try:
        return is_kind_licensed(BIGGEST_MOVERS_KIND)
    except (OSError, ValueError, AttributeError):
        logger.warning("Biggest movers licence could not be read", exc_info=True)
        return False


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_utc(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
    if isinstance(value, (int, float)):
        if not math.isfinite(value):
            return None
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(raw)
        except ValueError:
            return None
        return (
            parsed.replace(tzinfo=timezone.utc)
            if parsed.tzinfo is None
            else parsed.astimezone(timezone.utc)
        )
    return None


def _normalize_sources(raw: Any) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        parts = [p.strip().lower() for p in raw.split(",") if p.strip()]
        return tuple(sorted(set(parts)))
    if isinstance(raw, (list, tuple, set, frozenset)):
        parts = [str(p).strip().lower() for p in raw if str(p).strip()]
        return tuple(sorted(set(parts)))
    return ()


def _normalize_basis(raw: Any) -> Optional[str]:
    if raw is None:
        return None
    cleaned = str(raw).strip().lower().replace("-", "_").replace(" ", "_")
    return cleaned or None


def _safe_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and not math.isfinite(value):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _max_recent_age_seconds(defn: BiggestMoverWindowDefinition) -> int:
    hours = MAX_RECENT_OBSERVATION_AGE_HOURS_BY_WINDOW.get(defn.window_key, 3)
    return hours * 3600


def _valid_probability(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        prob = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(prob) or not (0.0 <= prob <= 1.0):
        return None
    return prob


def _assert_clean_reader_copy(text: str) -> str:
    if _FORBIDDEN_READER_COPY_RE.search(text):
        raise ValueError(f"Forbidden reader copy in biggest_movers: {text!r}")
    return text


def _clean_short_sentence(text: str) -> Optional[str]:
    cleaned = str(text or "").strip()
    if not cleaned:
        return None
    if _FORBIDDEN_READER_COPY_RE.search(cleaned):
        return None
    return cleaned


@dataclass(frozen=True)
class _ParsedObservation:
    observed_at: datetime
    probability: float
    basis: Optional[str]
    sources: tuple[str, ...]
    is_vigged: bool
    de_vigged: Optional[bool]
    valid_until: Optional[datetime] = None
    reverted_within_1h: bool = False
    #: Every answer of the market at this time, when they are all known.
    answers: tuple[Mapping[str, Any], ...] = ()
    #: Nobody bid on the tracked answer, so its page printed no number at this time (418-A).
    nobody_bid: bool = False
    #: How the source arrived at the number (``movement_readings.kind_of_price``).
    kind: Optional[str] = None
    #: False when the other answers were looked for and too little is known about them.
    list_known: Optional[bool] = None
    #: False when nobody can say that the page still had this price at the start of the window.
    stood: bool = True

    def seen_by(self, moment: datetime) -> datetime:
        """The last time at or before ``moment`` when the source is known to have said this."""
        return max(self.observed_at, min(self.valid_until or self.observed_at, moment))


def _parse_observation(
    raw: Any,
    *,
    default_basis: Optional[str] = None,
    default_sources: tuple[str, ...] = (),
) -> Optional[_ParsedObservation]:
    if not isinstance(raw, Mapping):
        return None
    obs_at = _parse_utc(raw.get("observed_at") or raw.get("captured_at") or raw.get("timestamp"))
    prob = _valid_probability(raw.get("probability"))
    if obs_at is None or prob is None:
        return None
    basis = _normalize_basis(raw.get("basis") or raw.get("price_basis")) or default_basis
    sources = _normalize_sources(raw.get("sources"))
    if not sources:
        src_single = _normalize_sources(raw.get("source"))
        sources = src_single or default_sources
    de_vigged_raw = raw.get("de_vigged")
    de_vigged = bool(de_vigged_raw) if de_vigged_raw is not None else None
    is_vigged = bool(raw.get("is_vigged") or raw.get("vigged"))
    if de_vigged is False or (basis in _VIGGED_BASES):
        is_vigged = True
    valid_until = _parse_utc(raw.get("valid_until"))
    reverted = bool(raw.get("reverted_within_1h") or raw.get("transient_spike"))
    return _ParsedObservation(
        observed_at=obs_at,
        probability=prob,
        basis=basis,
        sources=sources,
        is_vigged=is_vigged,
        de_vigged=de_vigged,
        valid_until=valid_until,
        reverted_within_1h=reverted,
        answers=tuple(raw.get("outcomes") or ()),
        nobody_bid=raw.get("nobody_bid") is True,
        kind=raw.get("kind"),
        list_known=raw.get("list_known"),
        stood=raw.get("stood") is not False,
    )


def _strip_transient_spikes(
    obs_list: Sequence[_ParsedObservation],
    *,
    min_move_prob: float,
) -> tuple[list[_ParsedObservation], bool]:
    """Exclude jumps that self-correct back within 1 hour (Trap 5).

    Returns ``(cleaned_observations, saw_transient_reversion)``.
    """
    ordered = sorted(obs_list, key=lambda o: o.observed_at)
    if not ordered:
        return [], False

    spike_indices: set[int] = set()
    saw_transient = False
    for idx, obs in enumerate(ordered):
        if obs.reverted_within_1h:
            spike_indices.add(idx)
            saw_transient = True

    n = len(ordered)
    i = 0
    while i < n:
        if i in spike_indices:
            i += 1
            continue
        base = ordered[i]
        # Look forward for any excursion >= min_move_prob that reverts back toward base within 1h.
        # Handles both single-step jumps and multi-step ramps (e.g., 40 -> 44 -> 48 -> 44 -> 40 at 15m steps).
        reverted_at: Optional[int] = None
        max_dev = 0.0
        for j in range(i + 1, n):
            if j in spike_indices:
                continue
            dt_from_start = (ordered[j].observed_at - ordered[i + 1].observed_at).total_seconds()
            if dt_from_start > TRANSIENT_REVERSION_WINDOW_SECONDS:
                break
            dev = abs(ordered[j].probability - base.probability)
            if max_dev >= min_move_prob and dev <= max(0.02, max_dev * 0.40):
                reverted_at = j
                break
            if dev > max_dev:
                max_dev = dev
        if reverted_at is not None:
            for k in range(i + 1, reverted_at):
                spike_indices.add(k)
            saw_transient = True
            i = reverted_at
            continue
        i += 1

    cleaned = [obs for idx, obs in enumerate(ordered) if idx not in spike_indices]
    return cleaned, saw_transient


def _day_has_passed(words: str, closes: Optional[datetime], now: datetime) -> bool:
    """Whether the day that ``words`` name is over.

    The shared rule reads a day without a year as one of this year. On New Year's Day "by December
    31" would be a day to come. What was over on the last day of the year is over, unless the market
    has half a year to go.
    """
    if outcome_deadline_expired(words, now):
        return True
    year_end = datetime(now.year, 1, 1, tzinfo=timezone.utc) - timedelta(seconds=1)
    if closes is None or closes - year_end > timedelta(days=180):
        return False
    since = (now - year_end) / timedelta(days=1)
    return outcome_deadline_expired(words, year_end, grace_days=RUNG_GRACE_DAYS - since)


#: "Above 3.1%", "2.5 Million" and "1,037 Ft", but no name such as "21 Nightglass".
_A_FIGURE = re.compile(
    r"(?:(?:above|below|over|under|at (?:least|most)|(?:more|less|fewer) than|between|exactly)\s+)?"
    r"[^\w\s]*\d(?!\S*\s+(?!(?:thousand|[mbt]r?illion)\b)(?-i:[A-Z][a-z]{2}))",
    re.IGNORECASE,
)


def _waits_for_its_figure(title: str, answer: str) -> bool:
    """Whether this is about a month's figure, such as "Above 3.1%" of "CPI in September".

    The figure comes out after its month, so the venue's close date says when it is over.
    """
    return bool(
        _A_FIGURE.match(answer.strip())
        and (_MONTH_YEAR_RE.search(title) or _BARE_MONTH_RE.search(title))
        and not _EXPLICIT_MONTH_DAY_RE.search(title)
    )


def _date_has_passed(market: Mapping[str, Any], now: datetime) -> bool:
    """Whether the title, or the tracked answer, is about a day that is over.

    A venue's close date is often a late pad, so the row stays open for days or weeks after.
    """
    title = str(market.get("name") or market.get("title") or "")
    answer = str(market.get("outcome_name") or "")
    closes = _parse_utc(market.get("resolution_date"))
    if _day_has_passed(answer, closes, now):
        return True
    if _waits_for_its_figure(title, answer):
        return False
    if "week of" not in title.lower() and _day_has_passed(title, closes, now):
        return True
    reason = is_title_implied_stale(
        title, market.get("category"), now, resolution_date=closes
    )
    # A day without a year is left to the test above, which knows that it can be next year's.
    return reason is not None and (
        reason != "stale_explicit_title_date" or "week of" in title.lower()
    )


def _is_decided(market: Mapping[str, Any]) -> bool:
    """Whether a grade decides what the tracked answer's chance is.

    One contender who is out leaves the others open. A confirmed winner settles a list with one
    winner, and nobody else of a list whose chances stand apart.
    """
    outcomes = _iter_outcome_dicts(market)
    names = {same_words(out.get("name")) for out in outcomes}
    tracked = same_words(market.get("outcome_name"))
    for out in outcomes:
        graded = row_carries_a_verdict(out.get("resolution_source"))
        won = out.get("is_winner") is True
        if won and market.get("mutually_exclusive") is not False:
            return True
        if (won or graded) and (
            names <= {"yes", "no"} or same_words(out.get("name")) == tracked
        ):
            return True
    return market.get("outcome_is_winner") is True or row_carries_a_verdict(
        market.get("outcome_resolution_source")
    )


def _has_settlement_verdict(market: Mapping[str, Any], now: datetime) -> bool:
    """True when market or any outcome indicates settlement/closure (Trap 2)."""
    status = str(market.get("status") or "open").strip().lower()
    if status in _SETTLED_MARKET_STATUSES or status not in _OPEN_MARKET_STATUSES:
        return True
    if market.get("settled_at") is not None:
        return True
    if market.get("prices_withheld") or market.get("settled_elsewhere"):
        return True
    res_date = _parse_utc(market.get("resolution_date") or market.get("close_time"))
    if res_date is not None and res_date <= now:
        return True

    meta = market.get("market_metadata")
    if isinstance(meta, Mapping):
        meta_status = str(meta.get("status") or "").strip().lower()
        if meta_status in _SETTLED_MARKET_STATUSES:
            return True
        if meta.get("determined") is True or meta.get("finalized") is True:
            return True
        result_val = meta.get("result")
        if result_val is not None and str(result_val).strip() != "":
            return True
        if (
            meta.get("settlement_value") is not None
            or meta.get(VENUE_SETTLED_KEY) is not None
        ):
            return True

    # A game that is over decides everything asked about it, whatever the venue has graded.
    if str(market.get("event_status") or "").strip().lower() not in _GAME_STILL_ON:
        return True
    return _is_decided(market) or _date_has_passed(market, now)


def is_kept_off_discover(market: Mapping[str, Any]) -> bool:
    """The families the owner took off Discover (#968, #971), a market whose price we refuse to
    update (198-B), and a person's health or death (273: B, 623: B)."""
    meta = market.get("market_metadata")
    title = str(market.get("name") or market.get("title") or "")
    return (
        hard_excluded_family(title, market.get("external_id")) is not None
        or not check_fun_taste_guard(title)[0]
        or (isinstance(meta, Mapping) and meta.get(BOOK_REFUSED_KEY) is not None)
    )


def _iter_outcome_dicts(market: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    raw = market.get("outcomes")
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        return [o for o in raw if isinstance(o, Mapping)]
    return []


def _same_basis_and_sources(
    start_obs: _ParsedObservation,
    now_obs: _ParsedObservation,
    market: Mapping[str, Any],
) -> bool:
    """Trap 1 check: neither end vigged, both carry identical explicit basis & sources.

    One venue also swaps its basis: between the middle of its book and the last trade.
    """
    if start_obs.is_vigged or now_obs.is_vigged or market.get("another_edition"):
        return False
    if "loose" in (start_obs.kind, now_obs.kind):
        return False
    if start_obs.kind and now_obs.kind and start_obs.kind != now_obs.kind:
        return False
    if not start_obs.basis or not now_obs.basis:
        return False
    if start_obs.basis != now_obs.basis:
        return False
    if start_obs.basis in _VIGGED_BASES:
        return False

    # Require explicit non-empty identical source sets on both ends.
    start_src = start_obs.sources
    now_src = now_obs.sources
    if not start_src or not now_src:
        return False
    if start_src != now_src:
        return False

    # Check market-level source mismatch override if supplied.
    start_market_src = _normalize_sources(market.get("start_source"))
    now_market_src = _normalize_sources(market.get("now_source"))
    if (start_market_src or now_market_src) and start_market_src != now_market_src:
        return False

    return True


def _resolve_candidate_pair(
    market: Mapping[str, Any],
    defn: BiggestMoverWindowDefinition,
    now: datetime,
    min_move_points: int,
) -> tuple[Optional[tuple[_ParsedObservation, _ParsedObservation]], Optional[str]]:
    """Resolve and validate ``(start_obs, now_obs)`` or return ``(None, rejection_reason)``."""
    if _has_settlement_verdict(market, now):
        return None, "settled_or_closed"

    window_start = now - timedelta(hours=defn.window_hours)
    listed_at = _parse_utc(
        market.get("listed_at") or market.get("created_at") or market.get("opening_captured_at")
    )
    if listed_at is not None and listed_at > window_start:
        return None, "listed_inside_window"

    default_basis = _normalize_basis(market.get("basis") or market.get("price_basis"))
    default_sources = _normalize_sources(market.get("sources") or market.get("source"))
    min_move_prob = min_move_points / 100.0

    # Path A: explicit start_observation + now_observation dicts.
    if "start_observation" in market or "now_observation" in market:
        raw_start = market.get("start_observation")
        raw_now = market.get("now_observation")
        if raw_start is None:
            return None, "missing_window_start_observation"
        if raw_now is None:
            return None, "missing_recent_observation"
        start_obs = _parse_observation(
            raw_start, default_basis=default_basis, default_sources=default_sources
        )
        now_obs = _parse_observation(
            raw_now, default_basis=default_basis, default_sources=default_sources
        )
        if start_obs is None:
            return None, "missing_window_start_observation"
        if now_obs is None:
            return None, "missing_recent_observation"
        if start_obs.reverted_within_1h or now_obs.reverted_within_1h:
            return None, "transient_venue_correction"

        tol = timedelta(hours=defn.start_tolerance_hours)
        if abs((start_obs.observed_at - window_start).total_seconds()) > tol.total_seconds():
            valid_cover = (
                start_obs.valid_until is not None
                and start_obs.observed_at <= window_start <= start_obs.valid_until
            )
            if not valid_cover:
                return None, "missing_window_start_observation"
        max_now_age = _max_recent_age_seconds(defn)
        if (now - now_obs.observed_at).total_seconds() > max_now_age or now_obs.observed_at > now:
            return None, "missing_recent_observation"
        if now_obs.observed_at <= start_obs.observed_at:
            return None, "missing_window_start_observation"

        # If additional observations are also given, check for transient reversion.
        extra_raw = market.get("observations")
        if isinstance(extra_raw, Sequence) and not isinstance(extra_raw, (str, bytes)):
            parsed_extra = [
                p
                for item in extra_raw
                if (
                    p := _parse_observation(
                        item, default_basis=default_basis, default_sources=default_sources
                    )
                )
                is not None
                and p.observed_at <= now
            ]
            if parsed_extra:
                cleaned_extra, saw_transient = _strip_transient_spikes(
                    parsed_extra, min_move_prob=min_move_prob
                )
                if saw_transient:
                    # Reject if now_obs or start_obs was itself stripped as a spike.
                    cleaned_times = {o.observed_at for o in cleaned_extra}
                    if now_obs.observed_at not in cleaned_times or start_obs.observed_at not in cleaned_times:
                        return None, "transient_venue_correction"

        if not _same_basis_and_sources(start_obs, now_obs, market):
            return None, "basis_or_source_changed"
        return (start_obs, now_obs), None

    # Path B: time-series observations.
    raw_obs = market.get("observations")
    if not isinstance(raw_obs, Sequence) or isinstance(raw_obs, (str, bytes)):
        return None, "missing_window_start_observation"

    parsed = sorted(
        (
            p
            for item in raw_obs
            if (
                p := _parse_observation(
                    item, default_basis=default_basis, default_sources=default_sources
                )
            )
            is not None
            and p.observed_at <= now
        ),
        key=lambda o: o.observed_at,
    )
    if not parsed:
        return None, "missing_window_start_observation"
    cleaned, saw_transient = _strip_transient_spikes(parsed, min_move_prob=min_move_prob)

    def is_recent(obs: _ParsedObservation) -> bool:
        return (now - obs.seen_by(now)).total_seconds() <= _max_recent_age_seconds(defn)

    if not cleaned or not is_recent(cleaned[-1]):
        if saw_transient and is_recent(parsed[-1]):
            return None, "transient_venue_correction"
        return None, "missing_recent_observation"
    now_obs = cleaned[-1]

    # The page went on printing the last number it was given before the window began.
    before = [o for o in parsed if o.observed_at <= window_start]
    if not before or window_start - before[-1].seen_by(window_start) > timedelta(
        hours=defn.start_tolerance_hours
    ):
        return None, "missing_window_start_observation"
    start_obs = before[-1]
    if not start_obs.stood:
        return None, "missing_window_start_observation"
    prices = [(o.observed_at, o.probability) for o in parsed]
    if (
        not any(o is start_obs for o in cleaned)
        or came_and_went(prices, len(before) - 1) is not None
    ):
        return None, "transient_venue_correction"
    if now_obs.observed_at <= start_obs.observed_at:
        return None, "missing_recent_observation"

    if not _same_basis_and_sources(start_obs, now_obs, market):
        return None, "basis_or_source_changed"

    # One reading can be a slip that the next one takes back. The last one that is an hour old,
    # however old that is, must show the move too. One that came and went shows nothing.
    an_hour_ago = len([o for o in parsed if o.observed_at <= now - TOLD_AFTER]) - 1
    while came_and_went(prices, an_hour_ago) is not None:
        an_hour_ago -= 1
    move = now_obs.probability - start_obs.probability
    told = parsed[an_hour_ago].probability - start_obs.probability
    if abs(move) >= min_move_prob - 1e-9:
        if told * (1 if move > 0 else -1) < min_move_prob - 1e-9:
            return None, "moved_in_the_last_hour"
        if not _was_usual(parsed, window_start, now_obs.probability, move):
            return None, "transient_venue_correction"

    return (start_obs, now_obs), None


def _was_usual(
    ordered: Sequence[_ParsedObservation], start: datetime, now: float, move: float
) -> bool:
    """Whether most of ``move`` is true from half of the prices of the twelve hours around the start."""
    since, until, stood = start - _AROUND_START, start + _AROUND_START, timedelta(0)
    for one, following in pairwise(ordered):
        if (now - one.probability) / move >= _MOST_OF_A_MOVE - 1e-9:
            stood += max(
                min(following.observed_at, until) - max(one.observed_at, since),
                timedelta(0),
            )
    return stood >= _AROUND_START


def deadline_family_key(market: Mapping[str, Any]) -> str:
    """Normalize a market + outcome to its deadline-agnostic family key."""
    explicit = market.get("family_key") or market.get("subject_key") or market.get("event_family")
    if isinstance(explicit, str) and explicit.strip():
        return explicit.strip().lower()

    name = str(market.get("name") or market.get("title") or "").strip().lower()
    stripped = _DEADLINE_CLAUSES_RE.sub(" ", name)
    normalized_name = _WHITESPACE_PUNCT_RE.sub(" ", stripped).strip()

    outcome = str(market.get("outcome_name") or "").strip().lower()
    if outcome and outcome not in _GENERIC_OUTCOME_NAMES:
        normalized_outcome = _WHITESPACE_PUNCT_RE.sub(" ", outcome).strip()
        return f"{normalized_name}::{normalized_outcome}"
    return normalized_name or f"market:{market.get('market_id') or market.get('id')}"


def _result(event: Mapping[str, Any]) -> Optional[tuple[str, str, int, int, bool]]:
    """``(winner, loser, winner's score, loser's score, whether the home side won)``."""
    home = str(event.get("home_team_name") or event.get("home_team") or "").strip()
    away = str(event.get("away_team_name") or event.get("away_team") or "").strip()
    hs, aws = event.get("home_score"), event.get("away_score")
    if (
        not home
        or not away
        or not isinstance(hs, (int, float))
        or not isinstance(aws, (int, float))
    ):
        return None
    if int(hs) == int(aws):
        return None
    home_won = hs > aws
    return (
        (home, away, int(hs), int(aws), True)
        if home_won
        else (away, home, int(aws), int(hs), False)
    )


def _told_by_a_game(
    candidate: Mapping[str, Any],
    events: Sequence[Mapping[str, Any]],
    window_start: datetime,
    now: datetime,
) -> Optional[str]:
    """The latest finished game of the side that the row follows, when it goes with the move.

    An earlier game is no reason once a later one was played. ``chance_before`` is the last
    stored reading from before the game: most of the move has to have come after it.
    """
    finished: list[tuple[datetime, Mapping[str, Any]]] = []
    for event in events:
        ended = _parse_utc(event.get("completed_at") or event.get("finished_at"))
        status = str(event.get("status") or "").strip().lower()
        if (
            status in _FINISHED_EVENT_STATUSES
            and ended is not None
            and window_start <= ended <= now
        ):
            finished.append((ended, event))
    if not finished:
        return None
    event = max(finished, key=lambda pair: pair[0])[1]
    result = _result(event)
    if result is None:
        return None
    winner, loser, high, low, home_won = result
    team_id = _safe_int(candidate.get("team_id"))
    if team_id is not None and team_id in (
        _safe_int(event.get("home_team_id")),
        _safe_int(event.get("away_team_id")),
    ):
        won = (team_id == _safe_int(event.get("home_team_id"))) is home_won
    else:
        about = f"{candidate.get('outcome_name') or ''} {candidate.get('name') or ''}".lower()
        named = [side.lower() in about for side in (winner, loser)]
        if named[0] is named[1]:
            return None
        won = named[0]
    move = _safe_int(candidate.get("delta_points"))
    if move is not None and won is not (move > 0):
        return None
    before = _valid_probability(event.get("chance_before"))
    if before is not None:
        since = float(candidate["now_probability"]) - before
        whole = float(candidate["now_probability"]) - float(
            candidate["start_probability"]
        )
        if since * (1 if whole > 0 else -1) < abs(whole) / 2:
            return None
    return _clean_short_sentence(f"{winner} beat {loser} {high}-{low}.")


def derive_mover_reason(
    candidate: Mapping[str, Any],
    *,
    window_start: datetime,
    now: datetime,
    linked_events_by_id: Mapping[int, Mapping[str, Any]],
    linked_events_list: Sequence[Mapping[str, Any]],
    related_markets_list: Sequence[Mapping[str, Any]],
) -> Optional[str]:
    """Build one short deterministic reason from our own data, or None.

    Only two triggers qualify:
    1. The followed side's latest game finished inside ``[window_start, now]``.
    2. A market of the same group or game settled inside ``[window_start, now]``.

    Never calls any LLM. Omits the reason when neither exists in our data. No screen prints it
    yet: it travels with the row.
    """
    event_ids = [
        eid
        for raw in (
            candidate.get("event_id"),
            *(candidate.get("related_event_ids") or ()),
        )
        if (eid := _safe_int(raw)) is not None
    ]
    team_id, cand_id = _safe_int(candidate.get("team_id")), _safe_int(
        candidate.get("market_id")
    )
    events = [
        linked_events_by_id[eid] for eid in event_ids if eid in linked_events_by_id
    ]
    if team_id is not None:
        events += [
            ev
            for ev in linked_events_list
            if isinstance(ev, Mapping)
            and not ("id" in ev and _safe_int(ev.get("id")) is None)
            and team_id
            in (_safe_int(ev.get("home_team_id")), _safe_int(ev.get("away_team_id")))
            # Two rows can follow one team. Each has its own chance from before the game.
            and _safe_int(ev.get("market_id")) in (None, cand_id)
        ]
    try:
        sentence = _told_by_a_game(candidate, events, window_start, now)
        if sentence:
            return sentence
    except (TypeError, ValueError, KeyError, AttributeError):
        logger.warning(
            "Skipping malformed game for a biggest_movers reason", exc_info=True
        )

    cand_group = candidate.get("group_id")
    cand_event = _safe_int(candidate.get("event_id"))
    explicit_rel_ids = {
        parsed_rel
        for x in (candidate.get("related_market_ids") or ())
        if (parsed_rel := _safe_int(x)) is not None
    }

    for rel in related_markets_list:
        if not isinstance(rel, Mapping):
            continue
        try:
            rel_id_raw = rel.get("market_id") if rel.get("market_id") is not None else rel.get("id")
            rel_id = _safe_int(rel_id_raw)
            if rel_id is not None and cand_id is not None and rel_id == cand_id:
                continue
            rel_status = str(rel.get("status") or "").strip().lower()
            if rel_status not in {"resolved", "settled"}:
                continue
            settled_at = _parse_utc(rel.get("settled_at"))
            if settled_at is None or not (window_start <= settled_at <= now):
                continue

            # ``canonical_market_key`` is a bucket that unrelated races share, so it is no relation.
            matches_relation = (
                (rel_id is not None and rel_id in explicit_rel_ids)
                or (cand_group and rel.get("group_id") == cand_group)
                or (
                    cand_event is not None
                    and _safe_int(rel.get("event_id")) == cand_event
                )
            )
            if not matches_relation:
                continue

            rel_name = str(rel.get("name") or rel.get("title") or "").strip()
            winner = str(rel.get("winning_outcome") or rel.get("winner_name") or "").strip()
            if not winner:
                for out in _iter_outcome_dicts(rel):
                    if out.get("is_winner") is True and out.get("name"):
                        winner = str(out["name"]).strip()
                        break
            if (
                rel_name
                and "?" not in rel_name
                and winner.lower() not in _GENERIC_OUTCOME_NAMES
            ):
                sentence = _clean_short_sentence(f"Related market {rel_name} settled {winner}.")
                if sentence:
                    return sentence
        except (TypeError, ValueError, KeyError, AttributeError):
            continue

    return None


def _by_size(item: Mapping[str, Any]) -> tuple[Any, ...]:
    """The order of the rows: the biggest move first.

    A Polymarket list and its own member can say the same move. The member says it in a sentence.
    """
    return (
        -abs(int(item["delta_points"])),
        -abs(float(item["raw_delta_pp"])),
        item.get("group_type") != "polymarket_sub_market",
        -float(item["liquidity_score"]),
        int(item["market_id"]),
    )


def is_the_same_thing(a: Mapping[str, Any], b: Mapping[str, Any]) -> bool:
    """One strike with two deadlines, one list and its member, or one race on two venues."""
    if a["family_key"] == b["family_key"] or says_the_same(a["title"], b["title"]):
        return True
    if a.get("group_id") and a["group_id"] == b.get("group_id"):
        return True
    cards = []
    for item in (a, b):
        closes = _parse_utc(item.get("resolution_date"))
        cards.append(
            {
                "source": item.get("source"),
                "canonical_market_key": item.get("canonical_market_key"),
                "resolution_date": closes.isoformat() if closes is not None else None,
                "name": item.get("market_name"),
                "top_outcomes": [
                    {"name": out.get("name")} for out in _iter_outcome_dicts(item)
                ],
            }
        )
    return is_cross_venue_copy(*cards)


def _select_diverse_rows(
    ranked_candidates: Sequence[dict[str, Any]],
    *,
    min_rows: int,
    max_rows: int,
) -> tuple[Optional[list[dict[str, Any]]], str]:
    """Select 3-5 diverse rows so no league or event can fill the list."""
    if len(ranked_candidates) < min_rows:
        return None, "insufficient_biggest_movers"

    # First pass: cap at <= 1 per non-None event_id and <= max_rows // 2 per normalized league.
    league_cap = max(1, max_rows // 2)
    selected: list[dict[str, Any]] = []
    fallback: list[dict[str, Any]] = []
    seen_event_ids: set[int] = set()
    league_counts: Counter[str] = Counter()

    for cand in ranked_candidates:
        eid = _safe_int(cand.get("event_id"))
        league = str(cand.get("league") or "").strip().lower()
        event_blocked = eid is not None and eid in seen_event_ids
        league_blocked = bool(league) and league_counts[league] >= league_cap
        if len(selected) < max_rows and not event_blocked and not league_blocked:
            selected.append(cand)
            if eid is not None:
                seen_event_ids.add(eid)
            if league:
                league_counts[league] += 1
        else:
            fallback.append(cand)

    if len(selected) < min_rows:
        return None, "lopsided_biggest_movers"

    # Enforce strict league variety even when selected has fewer than max_rows
    # (e.g. 3 rows: at most 1 per named league; or 4 rows: at most 2 per named league).
    final_league_cap = len(selected) // 2
    if final_league_cap >= 1:
        trimmed: list[dict[str, Any]] = []
        trimmed_counts: Counter[str] = Counter()
        for cand in selected:
            league = str(cand.get("league") or "").strip().lower()
            if league and trimmed_counts[league] >= final_league_cap:
                fallback.append(cand)
                continue
            trimmed.append(cand)
            if league:
                trimmed_counts[league] += 1
        selected = trimmed

    if len(selected) < min_rows:
        return None, "lopsided_biggest_movers"

    # Apply Call 217 lopsided-group guard (league / team / title / person).
    repaired, hit = repair_lopsided_group(
        selected,
        fallback_pool=[
            c
            for c in fallback
            if c.get("event_id") is None or int(c["event_id"]) not in {
                int(s["event_id"]) for s in selected if s.get("event_id") is not None
            }
        ],
        traits=ALL_CALL_217_TRAITS,
        min_members=min_rows,
        target_count=max_rows,
        allow_narrow=False,
        allow_diversify=True,
        id_fn=lambda c: int(c["market_id"]),
    )
    if repaired is None or len(repaired) < min_rows:
        return None, f"lopsided_biggest_movers:{hit.trait if hit else 'variety'}"

    # The repair puts its replacements at the end. The biggest move stays first.
    final_rows = sorted(repaired[:max_rows], key=_by_size)
    # Final defense: no duplicate event_id and no single named league > len // 2.
    ev_seen: set[int] = set()
    final_leagues: Counter[str] = Counter()
    for row in final_rows:
        eid = _safe_int(row.get("event_id"))
        if eid is not None:
            if eid in ev_seen:
                return None, "lopsided_biggest_movers:event"
            ev_seen.add(eid)
        lg = str(row.get("league") or "").strip().lower()
        if lg:
            final_leagues[lg] += 1
    if final_leagues and max(final_leagues.values()) > len(final_rows) // 2:
        return None, "lopsided_biggest_movers:league"

    return final_rows, "ok"


def _row_display_label(market: Mapping[str, Any]) -> Optional[str]:
    """Whose chance the row is about, or None when it can't be said in plain words."""
    return whose_chance(
        str(
            market.get("page_title") or market.get("name") or market.get("title") or ""
        ),
        str(market.get("outcome_name") or ""),
        sport=market.get("title_sport"),
    )


class BothEnds(NamedTuple):
    """An answer's chance at the start of the window and now, with the percents of its page."""

    start: float
    now: float
    start_percent: int
    now_percent: int
    basis: str
    sources: tuple[str, ...]


def both_ends(
    market: Mapping[str, Any], defn: BiggestMoverWindowDefinition, now: datetime
) -> tuple[Optional[BothEnds], str]:
    """What the market's page printed at both ends of the window, or the trap that it fell into."""
    resolved, trap = _resolve_candidate_pair(market, defn, now, MIN_MOVE_POINTS)
    # A page that prints a dash has no number to move to, however recent the last reading is.
    if (
        "page_percent" in market
        and market["page_percent"] is None
        and trap != "settled_or_closed"
    ):
        return None, "price_withheld"
    if resolved is None:
        return None, trap or "missing_window_start_observation"
    start_obs, now_obs = resolved
    # Neither end may be a price that the page held back. The readings come from their history,
    # so the answer's own quote is asked for here too. What is known about the answer counts
    # also when the rest of its list is not known.
    if (
        start_obs.nobody_bid
        or now_obs.nobody_bid
        or any(
            out.get("name") == market.get("outcome_name") and nobody_bids(market, out)
            for out in _iter_outcome_dicts(market)
        )
    ):
        return None, "nobody_bids"
    # A list that was looked for and is not known: the page may have shared out 100 then.
    if (
        start_obs.list_known is False
        and market.get("mutually_exclusive") is not False
        and len(_iter_outcome_dicts(market)) > 1
    ):
        return None, "unknown_list_at_start"
    name = str(market.get("outcome_name") or "")
    is_it = name.__eq__
    lists_then = lists_it_may_have_had(market, start_obs.answers)
    if any(answers and holds_back(market, answers, name) for answers in lists_then):
        return None, "price_withheld"
    # The percent that the market's own page prints, while the page still shows this reading,
    # and the earlier one on the same scale. Without that there is no move.
    move, *others = {
        move_on_its_page(
            start_obs.probability,
            now_obs.probability,
            market,
            is_it,
            answers_then=answers,
        )
        for answers in lists_then
    }
    if others:
        return None, "unknown_list_at_start"
    if move is None:
        return None, "basis_or_source_changed"
    start_pct, now_pct = move
    own_page = any(
        out.get("own_page")
        for out in _iter_outcome_dicts(market)
        if out.get("name") == market.get("outcome_name")
    )
    if own_page:
        start_pct, now_pct = (
            percent_on_its_own_page(obs.probability) for obs in resolved
        )
    if market.get("page_percent") not in (None, now_pct):
        return None, "another_number_on_the_page"
    if abs(now_pct - start_pct) >= MIN_MOVE_POINTS and not own_page:
        # A rival's price can slip for an hour too, and then the page prints another share of 100
        # for this one. The move has to be there without that, at the start and now, and the
        # number then has to be about the usual one.
        up = 1 if now_pct > start_pct else -1
        usual = move_on_its_page(
            start_obs.probability,
            now_obs.probability,
            market,
            is_it,
            answers_then=without_slips(start_obs.answers),
        )
        if (
            usual is None
            or abs(usual.then - start_pct) > _ABOUT
            or (now_pct - usual.then) * up < MIN_MOVE_POINTS
        ):
            return None, "transient_venue_correction"
        price, listed = market.get("an_hour_ago") or (None, ())
        hour_ago = (
            percent_on_its_page(price, [{**market, "outcomes": listed}], is_it)
            if listed
            else None
        )
        if hour_ago is not None and (hour_ago - start_pct) * up < MIN_MOVE_POINTS:
            return None, "moved_in_the_last_hour"
    if (
        abs(now_obs.probability - start_obs.probability) * 100
        < _OWN_PART * abs(now_pct - start_pct) - 1e-9
    ):
        return None, "basis_or_source_changed"
    if not 0 < rendered_percent(now_obs.probability) < 100 or not 0 < now_pct < 100:
        return None, "settled_or_closed"
    return (
        BothEnds(
            start_obs.probability,
            now_obs.probability,
            int(start_pct),
            int(now_pct),
            str(now_obs.basis),
            now_obs.sources,
        ),
        "ok",
    )


def _qualify(
    market: Mapping[str, Any], defn: BiggestMoverWindowDefinition, now: datetime
) -> tuple[Optional[dict[str, Any]], str]:
    """One market as a row in the making, or the trap that it fell into."""
    ends, trap = both_ends(market, defn, now)
    if ends is None:
        return None, trap
    raw_pp = round((ends.now - ends.start) * 100.0, 6)
    pct_delta = ends.now_percent - ends.start_percent
    if abs(raw_pp) < MIN_MOVE_POINTS or abs(pct_delta) < MIN_MOVE_POINTS:
        return None, "below_min_move"
    if is_kept_off_discover(market):
        return None, "kept_off_discover"
    label = _row_display_label(market)
    if label is None:
        return None, "words_not_for_readers"

    return {
        **market,
        "market_id": _safe_int(
            market.get("market_id")
            if market.get("market_id") is not None
            else market.get("id")
        ),
        "market_name": str(market.get("name") or market.get("title") or ""),
        "title": label,
        "league": str(
            market.get("league")
            or market.get("llm_league")
            or market.get("sport_key")
            or ""
        ).strip(),
        "event_id": _safe_int(market.get("event_id")),
        "liquidity_score": float(
            market.get("liquidity")
            or market.get("volume_24h")
            or market.get("volume")
            or 0.0
        ),
        "start_probability": round(ends.start, 6),
        "now_probability": round(ends.now, 6),
        "start_shown": shown_chance(ends.start, ends.start_percent),
        "now_shown": shown_chance(ends.now, ends.now_percent),
        "start_percent": ends.start_percent,
        "now_percent": ends.now_percent,
        "delta_points": pct_delta,
        "raw_delta_pp": raw_pp,
        "basis": ends.basis,
        "sources": list(ends.sources),
        "family_key": deadline_family_key(market),
    }, "ok"


def _choose(
    markets: Sequence[Mapping[str, Any]],
    *,
    defn: BiggestMoverWindowDefinition,
    now: datetime,
    diagnostics: Optional[dict[str, Any]] = None,
) -> tuple[Optional[list[dict[str, Any]]], RoundupRefusal | None]:
    """The rows of one window's card, biggest move first, or the refusal."""
    trap_counts: dict[str, int] = {k: 0 for k in TRAP_KEYS}
    qualified: dict[int, dict[str, Any]] = {}
    qualified_count = 0
    for raw_market in as_on_their_pages(markets):
        if not isinstance(raw_market, Mapping):
            continue
        try:
            market_id_raw = (
                raw_market.get("market_id")
                if raw_market.get("market_id") is not None
                else raw_market.get("id")
            )
            if _safe_int(market_id_raw) is None:
                logger.warning("Skipping biggest_movers market with nonnumeric id: %r", market_id_raw)
                continue
            item, trap = _qualify(raw_market, defn, now)
            if item is None:
                trap_counts[trap] += 1
                continue
            qualified_count += 1
            twin = qualified.get(item["market_id"])
            if twin is None or _by_size(item) < _by_size(twin):
                qualified[item["market_id"]] = item
        except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError):
            logger.warning("Skipping malformed biggest_movers candidate row", exc_info=True)
            continue

    # One thing takes one row: its largest supported move.
    ranked: list[dict[str, Any]] = []
    for item in sorted(qualified.values(), key=_by_size):
        if any(is_the_same_thing(item, kept) for kept in ranked):
            trap_counts["collapsed_deadline_duplicate"] += 1
        else:
            ranked.append(item)

    selected, select_status = _select_diverse_rows(ranked, min_rows=MIN_ROWS, max_rows=MAX_ROWS)
    if diagnostics is not None:
        diagnostics.update(
            {
                "window_key": defn.window_key,
                "slug": defn.slug,
                "candidates_evaluated": len(markets),
                "qualified_before_dedup": qualified_count,
                "qualified_unique_families": len(ranked),
                "selected_count": len(selected) if selected is not None else 0,
                "selection_status": select_status,
                "trap_counts": trap_counts,
            }
        )
    if selected is None:
        return None, _rc().RoundupRefusal([(select_status, len(ranked), MIN_ROWS)])
    return selected, None


def _events_of(
    linked_events: Sequence[Mapping[str, Any]] | Mapping[int, Mapping[str, Any]],
) -> tuple[dict[int, Mapping[str, Any]], list[Mapping[str, Any]]]:
    """The games by id and as a list, without the ones whose id is not a number."""
    by_id: dict[int, Mapping[str, Any]] = {}
    listed: list[Mapping[str, Any]] = []
    pairs = (
        linked_events.items()
        if isinstance(linked_events, Mapping)
        else ((None, ev) for ev in linked_events)
    )
    for key, event in pairs:
        if not isinstance(event, Mapping):
            continue
        own_id = _safe_int(event.get("id"))
        if own_id is None and ("id" in event or key is None):
            continue
        event_id = own_id if _safe_int(key) is None else _safe_int(key)
        if event_id is None:
            continue
        by_id[event_id] = event
        listed.append(event)
    return by_id, listed


def _present(
    selected: Sequence[Mapping[str, Any]],
    *,
    defn: BiggestMoverWindowDefinition,
    now: datetime,
    linked_events: Sequence[Mapping[str, Any]] | Mapping[int, Mapping[str, Any]] = (),
    related_markets: Sequence[Mapping[str, Any]] = (),
) -> RoundupMembers | RoundupRefusal:
    """The chosen rows as the card and the page behind it."""
    for words in (
        defn.title,
        defn.kicker,
        defn.section_title,
        defn.subtitle,
        defn.footer,
    ):
        _assert_clean_reader_copy(words)
    dest_href = container_public_href(defn.slug)
    events_by_id, events_list = _events_of(linked_events)

    rows: list[dict[str, Any]] = []
    members: list[dict[str, Any]] = []
    for item in selected:
        try:
            mid = int(item["market_id"])
            up = item["delta_points"] > 0
            row: dict[str, Any] = {
                "id": mid,
                "market_id": mid,
                "type": "futures",
                # The website prints ``name``, the iPhone ``label``.
                "label": item["title"],
                "name": item["title"],
                "outcome_name": str(item.get("outcome_name") or ""),
                "probability": item["now_shown"],
                "rendered_percent": item["now_percent"],
                "start_probability": item["start_shown"],
                "start_percent": item["start_percent"],
                "delta_points": item["delta_points"],
                "raw_delta_pp": round(float(item["raw_delta_pp"]), 2),
                "delta_label": (
                    f"{'Up' if up else 'Down'} from"
                    f" {percent_text(item['start_probability'], item['start_percent'])} {defn.then_label}"
                ),
                "direction": "up" if up else "down",
                "window_key": defn.window_key,
                "window_label": defn.window_label,
                "basis": item["basis"],
                "sources": item["sources"],
                "league": item["league"],
                "category": str(item.get("category") or "general"),
                "destination": market_destination(mid),
            }
            reason = derive_mover_reason(
                item,
                window_start=now - timedelta(hours=defn.window_hours),
                now=now,
                linked_events_by_id=events_by_id,
                linked_events_list=events_list,
                related_markets_list=related_markets,
            )
            if reason is not None:
                row["reason"] = reason
            member = movement_member(
                item,
                title=item["title"],
                answer=row["outcome_name"] or "Yes",
                percent=item["now_percent"],
                **{
                    key: row[key]
                    for key in (
                        "rendered_percent",
                        "start_percent",
                        "delta_points",
                        "delta_label",
                    )
                },
            )
            rows.append(row)
            members.append(member)
        except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError):
            logger.warning("Skipping malformed selected biggest_movers row", exc_info=True)
            continue

    if len(rows) < MIN_ROWS:
        return _rc().RoundupRefusal([("insufficient_biggest_movers", len(rows), MIN_ROWS)])

    return _rc().RoundupMembers(
        members=members,
        rows=rows,
        footer=defn.footer,
        count_line=_assert_clean_reader_copy(f"{len(rows)} markets in this collection"),
        title=defn.title,
        kicker=defn.kicker,
        destination_href=dest_href,
        sections=[
            {
                "class": f"movers_{defn.window_key}",
                "title": defn.section_title,
                "subtitle": defn.subtitle,
                "visual_block": {
                    "form_id": BIGGEST_MOVERS_FORM_ID,
                    "item_noun": "markets",
                    "initial_visible_limit": MAX_ROWS,
                    "items": rows,
                },
                "members": members,
            }
        ],
        machinery_card={
            "slug": defn.slug,
            "form_id": BIGGEST_MOVERS_FORM_ID,
            "title": defn.title,
            "kicker": defn.kicker,
            "subtitle": defn.subtitle,
            "footer": defn.footer,
            "stage": "public",
            "section_count": 1,
            "item_count": len(rows),
            "item_noun": "markets",
            "destination_href": dest_href,
            "rows": rows,
        },
    )


def select_biggest_movers(
    markets: Sequence[Mapping[str, Any]],
    *,
    window_key: str,
    now: datetime,
    linked_events: Sequence[Mapping[str, Any]] | Mapping[int, Mapping[str, Any]] = (),
    related_markets: Sequence[Mapping[str, Any]] = (),
    diagnostics: Optional[dict[str, Any]] = None,
) -> RoundupMembers | RoundupRefusal:
    """Select one window's ``biggest_movers`` collection or refuse cleanly."""
    if window_key not in BIGGEST_MOVERS_BY_WINDOW:
        raise ValueError(f"Unknown biggest_movers window_key: {window_key!r}")
    now_utc = _parse_utc(now) or _now()
    defn = BIGGEST_MOVERS_BY_WINDOW[window_key]
    selected, refusal = _choose(
        markets,
        defn=defn,
        now=now_utc,
        diagnostics=diagnostics,
    )
    if selected is None:
        return refusal
    return _present(
        selected,
        defn=defn,
        now=now_utc,
        linked_events=linked_events,
        related_markets=related_markets,
    )


def _snapshot_series_for_market(
    market: Any,
    outcomes: Sequence[Any],
    snapshots_by_outcome: Mapping[int, Sequence[Any]],
    *,
    page: PageNow,
    answer: Mapping[str, Any],
    start: datetime,
) -> list[dict[str, Any]]:
    """The stored readings of ``answer``, one of the market's ``page`` now, as observations.

    Only the reading that is in force at ``start`` carries the whole list.

    A prediction venue stores the number that its page prints. A sportsbook stores its own
    prices, with its margin in them, and the page prints the average of all the books' shares.
    That average can be worked out again only from a poll in which every book prices every
    answer that the page still prices.
    """
    tracked = answer["id"]
    readings = {
        int(out.id): readings_of(snapshots_by_outcome.get(int(out.id), ()))
        for out in outcomes
    }
    own: dict[datetime, list[Reading]] = defaultdict(list)
    for reading in readings.get(tracked, ()):
        own[reading.at].append(reading)
    # Only this market's own answers. All the prices of one poll are stored under one time.
    columns: dict[datetime, dict[str, dict[str, float]]] = defaultdict(
        lambda: defaultdict(dict)
    )
    for outcome_id, theirs in readings.items():
        for reading in theirs:
            if reading.at in own and (
                outcome_id == tracked or reading.book not in _ONE_NUMBER_BOOKS
            ):
                columns[reading.at][reading.book][str(outcome_id)] = reading.price
    priced = {str(a["id"]) for a in page.answers if a["probability"] is not None}
    exclusive = bool(getattr(market, "mutually_exclusive", True))
    in_force = max((at for at in own if at <= start), default=None)

    observations: list[dict[str, Any]] = []
    for at in sorted(own):
        books = columns[at]
        observation: dict[str, Any] = {
            "observed_at": at,
            "probability": own[at][-1].price,
            "sources": tuple(sorted(books)),
            "nobody_bid": any(r.book == "kalshi" and r.bid == 0 for r in own[at]),
        }
        observations.append(observation)
        shares = [
            column for book, column in books.items() if book not in _ONE_NUMBER_BOOKS
        ]
        if shares and not (
            exclusive and all(priced <= set(c) and sum(c.values()) > 0 for c in shares)
        ):
            observation.update(basis="raw_vigged", is_vigged=True)
            continue
        consensus = devig_consensus(
            {book: dict(column) for book, column in books.items()},
            method="mean",
            already_normalized=tuple(
                book for book in books if book in _ONE_NUMBER_BOOKS
            ),
        )
        observation.update(
            probability=_valid_probability(consensus.get(str(tracked))),
            basis="blend" if len(books) > 1 else f"single_{next(iter(books))}",
            is_vigged=False,
            de_vigged=True,
        )
        if shares:
            names = {int(out.id): getattr(out, "name", None) for out in outcomes}
            names.update((a["id"], a["name"]) for a in page.answers)
            observation["outcomes"] = [
                {"id": int(key), "name": names[int(key)], "probability": p}
                for key, p in consensus.items()
            ]
            # The page shares 100 out with that price too. It is known only to about this margin.
            margin = max(sum(column.values()) for column in shares)
            for key, theirs in readings.items() if at == in_force else ():
                kept = [r for r in theirs if at - _DROPPED_KEEPS_ITS_PRICE <= r.at < at]
                if kept and str(key) not in consensus:
                    observation["outcomes"].append(
                        {
                            "id": key,
                            "name": names[key],
                            "probability": kept[-1].price / margin,
                            "unsure": True,
                        }
                    )
        elif len(books) == 1:
            reading = own[at][-1]
            observation.update(
                valid_until=reading.until, kind=reading.kind, nearby=reading.nearby
            )
            if at == in_force:
                listed = list_at(
                    start,
                    reading,
                    tracked,
                    page.answers,
                    readings,
                    page.taken_off,
                    one_winner=market_is_proved_exclusive_field(
                        market.market_type, market.market_metadata
                    ),
                )
                observation.update(
                    outcomes=listed, list_known=bool(listed), stood=listed is not None
                )
    return observations


def _ending_on_the_page(
    series: Sequence[dict[str, Any]], market: Any, answer: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """The stored readings, then what the page prints now.

    The page can be ahead of its own history: a fast poll writes the row at once and stores a
    reading only now and then. A reading stored after the row was last written never reached
    the page.
    """
    price, read_at = answer["probability"], answer["read_at"]
    if price is None or read_at is None:
        return []
    page = {
        "observed_at": read_at,
        "probability": price,
        "is_vigged": False,
        "de_vigged": True,
    }
    book = ONE_SOURCE.get(market.source)
    if book is not None:
        # The stream moves the price and leaves the book of the last poll beside it.
        by_stream = [s["nearby"] for s in series if s["observed_at"] <= read_at][-1:]
        kind = None if answer["wide_book"] or not by_stream else by_stream[0]
        page.update(
            basis=f"single_{book}", sources=(book,), kind=kind or answer["kind"]
        )
    elif (
        series
        and not series[-1]["is_vigged"]
        and abs(series[-1]["probability"] - price) <= 0.005
    ):
        # The sportsbooks behind the number are the ones of the poll that gives the same one.
        page.update(basis=series[-1]["basis"], sources=series[-1]["sources"])
    return [*(seen for seen in series if seen["observed_at"] < read_at), page]


async def _shortlist(db: Any, start: datetime, now: datetime) -> list[Any]:
    """The markets whose followed answer has moved most since ``start``, with all their answers.

    ``max_movement_24h`` is the largest single write of the last poll, not a day's change, so the
    move is measured here. It only orders the markets. What a row says comes from its page.
    """
    measured = [
        (each, leader)
        for each in await traded_markets(db, start=start, now=now)
        if (leader := each.leader()) is not None
        and not has_a_wide_book(leader)
        and not is_kept_off_discover(
            {"name": each.market.name, "external_id": each.market.external_id}
        )
    ]
    then = await stored_prices(db, [leader.id for _, leader in measured], start)

    def moved(pair: tuple[Listed, Any]) -> float:
        before = then.get(int(pair[1].id))
        return -1.0 if before is None else abs(float(pair[1].price) - before)

    measured.sort(key=moved, reverse=True)
    return await load_markets(
        db, leave_room((each for each, _ in measured), _MARKET_SHORTLIST_LIMIT)
    )


async def _games_of(
    db: Any, markets: Sequence[Any]
) -> dict[int, tuple[int, Optional[str]]]:
    """``{market id: (game id, its status)}``.

    Polymarket's main market of a game is never linked to it (#8430), but the other markets of
    its group are. A group that points to more than one game says nothing.
    """
    from sqlalchemy import func, select

    from app.models.models import Event, FuturesMarket

    groups = {m.group_id for m in markets if m.event_id is None and m.group_id}
    by_group: dict[str, int] = {}
    if groups:
        rows = await db.execute(
            select(
                FuturesMarket.group_id,
                func.min(FuturesMarket.event_id),
                func.max(FuturesMarket.event_id),
            )
            .where(
                FuturesMarket.group_id.in_(groups), FuturesMarket.event_id.is_not(None)
            )
            .group_by(FuturesMarket.group_id)
        )
        by_group = {group: int(low) for group, low, high in rows if low == high}
    game_of = {
        int(m.id): int(game)
        for m in markets
        if (game := m.event_id if m.event_id is not None else by_group.get(m.group_id))
        is not None
    }
    if not game_of:
        return {}
    statuses = dict(
        tuple(row)
        for row in await db.execute(
            select(Event.id, Event.status).where(Event.id.in_(set(game_of.values())))
        )
    )
    return {
        market_id: (game, statuses.get(game)) for market_id, game in game_of.items()
    }


async def movement_candidates(
    db: Any,
    markets: Sequence[Any],
    pages: Mapping[int, PageNow],
    followed: Mapping[int, Sequence[Mapping[str, Any]]],
    *,
    start: datetime,
    now: datetime,
    copies: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """One candidate for each followed answer: its page now, and the readings that led to it.
    ``copies`` are what ``copies_elsewhere`` gives for these markets."""
    told = [market for market in markets if followed.get(int(market.id))]
    tracked = {answer["id"] for answers in followed.values() for answer in answers}
    readings = await stored_readings(db, told, tracked, start=start, now=now)
    games = await _games_of(db, told)
    # A sportsbook board keeps its row for the next edition of its competition when that is
    # offered within a week. A day without a reading is the only sign of it.
    boards = {
        a["id"] for m in told if m.source not in ONE_SOURCE for a in followed[int(m.id)]
    }
    steady = await read_every_day(db, boards, start=start, now=now)
    candidates: list[dict[str, Any]] = []
    for market in told:
        page = pages[int(market.id)]
        event_id, event_status = games.get(int(market.id), (None, None))
        for answer in followed[int(market.id)]:
            try:
                series = _snapshot_series_for_market(
                    market,
                    market.outcomes,
                    readings,
                    page=page,
                    answer=answer,
                    start=start,
                )
                then = now - TOLD_AFTER
                own = [r for r in readings.get(answer["id"], ()) if r.at <= then]
                candidates.append(
                    {
                        "an_hour_ago": (
                            (
                                own[-1].price,
                                list_an_hour_ago(
                                    then, answer["id"], page.answers, readings
                                ),
                            )
                            if own and market.source in ONE_SOURCE
                            else None
                        ),
                        "id": int(market.id),
                        "external_id": market.external_id,
                        # The name as stored: the page's rule for a tie reads it.
                        "name": market.name,
                        "page_title": page.title,
                        "title_sport": page.sport,
                        "category": market.category,
                        "league": league_of(market),
                        "known_league": known_league(market),
                        "group_id": market.group_id,
                        "group_type": market.group_type,
                        "canonical_market_key": market.canonical_market_key,
                        "event_id": event_id,
                        "event_status": event_status,
                        "status": market.status,
                        "source": market.source,
                        "settled_at": market.settled_at,
                        "mutually_exclusive": market.mutually_exclusive,
                        "prices_withheld": bool(
                            (market.market_metadata or {}).get("prices_withheld")
                        ),
                        "resolution_date": market.resolution_date,
                        "created_at": market.created_at,
                        "market_metadata": market.market_metadata,
                        "volume": float(market.volume or 0),
                        # A venue that reports no trades today is not one that reports nothing.
                        "volume_24h": (
                            None
                            if market.volume_24h is None
                            else float(market.volume_24h)
                        ),
                        "outcome_id": answer["id"],
                        "outcome_name": answer["name"],
                        "team_id": answer["team_id"],
                        "page_percent": answer["percent"],
                        "outcomes": [dict(listed) for listed in page.answers],
                        "observations": _ending_on_the_page(series, market, answer),
                        "another_edition": answer["id"] in boards - steady,
                        "settled_elsewhere": is_settled_elsewhere(
                            market, event_id, answer["name"], copies, now
                        ),
                    }
                )
            except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError):
                logger.warning(
                    "Skipping malformed market %s in a movement card",
                    market.id,
                    exc_info=True,
                )
        # This runs beside the site's requests.
        await asyncio.sleep(0)
    return candidates


async def _load_db_inputs(
    db: Any, defn: BiggestMoverWindowDefinition, now: datetime
) -> list[dict[str, Any]]:
    start = now - timedelta(hours=defn.window_hours)
    markets = await _shortlist(db, start, now)
    pages = await pages_now(db, markets, now)
    followed = {
        market_id: [lead]
        for market_id, page in pages.items()
        if (lead := page.followed()) is not None
    }
    return await movement_candidates(
        db,
        markets,
        pages,
        followed,
        start=start,
        now=now,
        copies=await copies_elsewhere(db, markets, now),
    )


async def copies_elsewhere(
    db: Any, markets: Sequence[Any], now: datetime
) -> list[dict[str, Any]]:
    """The markets of another venue under one of these titles that are open or ended lately, each
    with its graded answers.

    Two venues share no id of a market, and hardly ever its closing date. They share its title,
    but for the capitals and the marks in it.
    """
    from sqlalchemy import and_, func, or_, select

    from app.models.models import FuturesMarket, FuturesOutcome

    lately = now - _SETTLED_LATELY
    sources: dict[str, set[Any]] = defaultdict(set)
    for market in markets:
        sources[same_words(market.name)].add(market.source)
    rows = await db.execute(
        select(
            FuturesMarket.id,
            FuturesMarket.name,
            FuturesMarket.source,
            FuturesMarket.status,
            FuturesMarket.settled_at,
            FuturesMarket.resolution_date,
            FuturesMarket.event_id,
            FuturesMarket.group_id,
            FuturesMarket.mutually_exclusive,
            FuturesMarket.market_metadata,
        ).where(
            or_(
                and_(
                    FuturesMarket.status.in_(_OPEN_MARKET_STATUSES),
                    FuturesMarket.settled_at.is_(None),
                    or_(
                        FuturesMarket.resolution_date.is_(None),
                        FuturesMarket.resolution_date > lately,
                    ),
                ),
                FuturesMarket.settled_at.between(lately, now),
            ),
            without_marks(func.lower(FuturesMarket.name), func.replace).in_(
                {without_marks(str(market.name).lower()) for market in markets}
            ),
        )
    )
    copies = [row for row in rows if sources[same_words(row.name)] - {row.source}]
    if not copies:
        return []
    games = await _games_of(db, copies)
    graded = await db.execute(
        select(
            FuturesOutcome.market_id,
            FuturesOutcome.name,
            FuturesOutcome.is_winner,
            FuturesOutcome.resolution_source,
        ).where(
            FuturesOutcome.market_id.in_([row.id for row in copies]),
            or_(
                FuturesOutcome.is_winner.is_(True),
                FuturesOutcome.resolution_source.is_not(None),
            ),
        )
    )
    answers: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for answer in graded:
        answers[int(answer.market_id)].append(dict(answer._mapping))
    return [
        {
            **row._mapping,
            "event_id": games.get(int(row.id), (None, None))[0],
            "outcomes": answers[int(row.id)],
        }
        for row in copies
    ]


def is_settled_elsewhere(
    market: Any,
    event_id: Optional[int],
    answer: str,
    copies: Sequence[Mapping[str, Any]],
    now: datetime,
) -> bool:
    """Settled means settled: another venue has decided the market, or this answer of its list.

    An earlier edition decides nothing. It had ended before this market was listed or long ago, or
    that venue has one that closes nearer to this one.
    """
    words, lately = same_words(market.name), now - _SETTLED_LATELY
    since = max(_parse_utc(market.created_at) or lately, lately)
    closes_at = _parse_utc(market.resolution_date)
    editions: dict[str, list[tuple[timedelta, bool]]] = defaultdict(list)
    for copy in copies:
        if (
            copy["source"] == market.source
            or len({copy["event_id"], event_id} - {None})
            > 1  # two games with one title
            or same_words(copy["name"]) != words
        ):
            continue
        ended_at = _parse_utc(copy["settled_at"] or copy["resolution_date"])
        if ended_at and ended_at <= since:
            continue
        there = _parse_utc(copy["resolution_date"] or copy["settled_at"])
        editions[copy["source"]].append(
            (
                abs(there - closes_at) if there and closes_at else timedelta.max,
                not _has_settlement_verdict({**copy, "outcome_name": answer}, now),
            )
        )
    return any(not min(found)[1] for found in editions.values())


async def _load_reasons(
    db: Any, chosen: Sequence[Mapping[str, Any]], *, start: datetime, now: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """What happened inside the window to the sides and the groups of the chosen rows."""
    from sqlalchemy import or_, select
    from sqlalchemy.orm import selectinload

    from app.models.models import Event, FuturesMarket, FuturesOddsSnapshot

    games: list[dict[str, Any]] = []
    # A sportsbook's own price is not the page's number, so no share of its move is known.
    followed = [
        item for item in chosen if item.get("team_id") and item["source"] in ONE_SOURCE
    ]
    sides = {item["team_id"] for item in followed}
    if sides:
        rows = await db.execute(
            select(Event)
            .where(
                or_(Event.home_team_id.in_(sides), Event.away_team_id.in_(sides)),
                Event.status.in_(tuple(_FINISHED_EVENT_STATUSES)),
                Event.completed_at > start,
                Event.completed_at <= now,
            )
            .order_by(Event.completed_at.desc(), Event.id.desc())
        )
        latest: dict[int, Any] = {}
        for event in rows.scalars():
            for team_id in {event.home_team_id, event.away_team_id} & sides:
                latest.setdefault(team_id, event)
        for item in followed:
            event = latest.get(item["team_id"])
            began = event and _parse_utc(event.commence_time)
            before = (
                began
                and (
                    await db.execute(
                        select(FuturesOddsSnapshot.probability)
                        .where(
                            FuturesOddsSnapshot.outcome_id == item["outcome_id"],
                            FuturesOddsSnapshot.captured_at <= began,
                            FuturesOddsSnapshot.captured_at > began - RUN_GAP,
                        )
                        .order_by(
                            FuturesOddsSnapshot.captured_at.desc(),
                            FuturesOddsSnapshot.id.desc(),
                        )
                        .limit(1)
                    )
                ).scalar_one_or_none()
            )
            if before is not None:
                games.append(
                    {
                        "id": int(event.id),
                        "market_id": item["market_id"],
                        "status": event.status,
                        "completed_at": event.completed_at,
                        "home_team_id": event.home_team_id,
                        "away_team_id": event.away_team_id,
                        "home_team_name": event.home_team_name,
                        "away_team_name": event.away_team_name,
                        "home_score": event.home_score,
                        "away_score": event.away_score,
                        "chance_before": before,
                    }
                )
    groups = {item["group_id"] for item in chosen if item.get("group_id")}
    if not groups:
        return games, []
    settled = await db.execute(
        select(FuturesMarket)
        .options(selectinload(FuturesMarket.outcomes))
        .where(
            FuturesMarket.group_id.in_(groups),
            FuturesMarket.status.in_(("resolved", "settled")),
            FuturesMarket.settled_at > start,
            FuturesMarket.settled_at <= now,
        )
        .order_by(FuturesMarket.settled_at.desc(), FuturesMarket.id)
        .limit(50)
    )
    return games, [
        {
            "id": int(market.id),
            "name": market.name,
            "status": market.status,
            "settled_at": market.settled_at,
            "group_id": market.group_id,
            "winning_outcome": next(
                (
                    str(o.name)
                    for o in market.outcomes
                    if o.is_winner is True and o.name
                ),
                None,
            ),
        }
        for market in settled.scalars()
    ]


async def produce_biggest_movers(
    window_key: str,
    db: Any,
    *,
    now: Optional[datetime] = None,
    diagnostics: Optional[dict[str, Any]] = None,
) -> RoundupMembers | RoundupRefusal:
    """Produce a ``biggest_movers`` collection from a DB session or fixture mapping."""
    if window_key not in BIGGEST_MOVERS_BY_WINDOW:
        raise ValueError(f"Unknown biggest_movers window_key: {window_key!r}")
    defn = BIGGEST_MOVERS_BY_WINDOW[window_key]
    now_utc = _parse_utc(now) or _now()

    if isinstance(db, Mapping):
        return select_biggest_movers(
            db.get("markets") or (),
            window_key=window_key,
            now=now_utc,
            linked_events=db.get("linked_events") or (),
            related_markets=db.get("related_markets") or (),
            diagnostics=diagnostics,
        )
    if isinstance(db, Sequence) and not isinstance(db, (str, bytes)):
        return select_biggest_movers(
            db,
            window_key=window_key,
            now=now_utc,
            diagnostics=diagnostics,
        )
    if db is None or not hasattr(db, "execute"):
        return _rc().RoundupRefusal([("unsupported_db_session", 0, MIN_ROWS)])

    chosen, refusal = _choose(
        await _load_db_inputs(db, defn, now_utc),
        defn=defn,
        now=now_utc,
        diagnostics=diagnostics,
    )
    if chosen is None:
        return refusal
    games, related = await _load_reasons(
        db, chosen, start=now_utc - timedelta(hours=defn.window_hours), now=now_utc
    )
    return _present(
        chosen, defn=defn, now=now_utc, linked_events=games, related_markets=related
    )


def _make_producer(defn: BiggestMoverWindowDefinition) -> RoundupProducer:

    async def _produce(
        db: Any, now: Optional[datetime] = None
    ) -> RoundupMembers | RoundupRefusal:
        return await produce_biggest_movers(defn.window_key, db, now=now)

    return _rc().RoundupProducer(
        slug=defn.slug,
        name=defn.title,
        kind="roundup",
        category="general",
        section_title=defn.section_title,
        footer=defn.footer,
        produce=_produce,
        membership=BIGGEST_MOVERS_KIND,
        relations=BIGGEST_MOVERS_RELATIONS,
        level="member",
        rule={
            "producer": BIGGEST_MOVERS_KIND,
            "window_key": defn.window_key,
            "window_hours": defn.window_hours,
            "min_move_points": MIN_MOVE_POINTS,
            "min_rows": MIN_ROWS,
            "max_rows": MAX_ROWS,
        },
        tag="MOVERS",
        kicker=defn.kicker,
        destination_href=container_public_href(defn.slug),
        order="movement_desc",
        presentation="list",
        stage="public",
        look="bars",
        enabled=biggest_movers_licensed,
    )


def build_biggest_movers_producer(
    defn: Optional[Mapping[str, Any]] = None,
) -> RoundupProducer:
    """Factory hook registered in ``roundup_containers._KIND_TO_MODULE_BUILDER``."""
    if defn is not None:
        slug = str(defn.get("slug") or "")
        if slug in BIGGEST_MOVERS_BY_SLUG:
            return _make_producer(BIGGEST_MOVERS_BY_SLUG[slug])
        window_key = str((defn.get("rule") or {}).get("window_key") or "today")
        if window_key in BIGGEST_MOVERS_BY_WINDOW:
            return _make_producer(BIGGEST_MOVERS_BY_WINDOW[window_key])
    return _make_producer(BIGGEST_MOVERS_BY_WINDOW["today"])


BIGGEST_MOVERS_TODAY_PRODUCER = _make_producer(BIGGEST_MOVERS_BY_WINDOW["today"])
BIGGEST_MOVERS_THIS_WEEK_PRODUCER = _make_producer(BIGGEST_MOVERS_BY_WINDOW["this_week"])
BIGGEST_MOVERS_THIS_MONTH_PRODUCER = _make_producer(BIGGEST_MOVERS_BY_WINDOW["this_month"])

_rc().register_roundup_producer(BIGGEST_MOVERS_TODAY_PRODUCER)
_rc().register_roundup_producer(BIGGEST_MOVERS_THIS_WEEK_PRODUCER)
_rc().register_roundup_producer(BIGGEST_MOVERS_THIS_MONTH_PRODUCER)

__all__ = [
    "BIGGEST_MOVERS_BY_SLUG",
    "BIGGEST_MOVERS_BY_WINDOW",
    "BIGGEST_MOVERS_DEFINITIONS",
    "BIGGEST_MOVERS_FORM_ID",
    "BIGGEST_MOVERS_KIND",
    "BIGGEST_MOVERS_RELATIONS",
    "BIGGEST_MOVERS_THIS_MONTH_PRODUCER",
    "BIGGEST_MOVERS_THIS_WEEK_PRODUCER",
    "BIGGEST_MOVERS_TODAY_PRODUCER",
    "MAX_ROWS",
    "MIN_MOVE_POINTS",
    "MIN_ROWS",
    "BiggestMoverWindowDefinition",
    "biggest_movers_licensed",
    "build_biggest_movers_producer",
    "deadline_family_key",
    "derive_mover_reason",
    "produce_biggest_movers",
    "select_biggest_movers",
]
