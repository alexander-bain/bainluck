"""Biggest Movers — Slice 1 (Issue #9878).

PILLAR: DISCOVER · TRUTH
SHIP: Three window-aware movers collections (today, this week, this month) built
from displayed blended probabilities on an identical basis/source set, excluding
settled/closed markets, basis swaps, unbacked opening points, newly listed
markets, and 1-hour transient spikes, diversified across leagues/events, with
deterministic own-data reasons and zero model calls on the read path.

All three collections share one kind (``biggest_movers``) and start ``HELD`` in
``backend/data/grouping_licences.json``. Both Discover and ``/api/containers/{slug}``
gate on ``biggest_movers_licensed()``, so readers see nothing until licensed.
"""

from __future__ import annotations

import importlib
import json
import logging
import math
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Mapping, Optional, Sequence

from app.utils.container_presentation import (
    container_public_href,
    market_destination,
)
from app.utils.futures_unsupported_price import row_carries_a_verdict
from app.utils.graded_card import rendered_percent
from app.utils.grouping_licence_registry import is_kind_licensed
from app.utils.lopsided_group_guard import (
    ALL_CALL_217_TRAITS,
    repair_lopsided_group,
)
from app.utils.odds_math import devig_consensus
from app.utils.outcome_display import open_kalshi_yes_bid
from app.utils.roundup_page_percent import (
    as_on_their_pages,
    book_columns,
    move_on_its_page,
    nobody_bids,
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
_SNAPSHOT_BUCKET = timedelta(minutes=15)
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
_VIGGED_BASES = frozenset(
    {"raw_vigged", "vigged", "raw_american", "unnormalized", "raw_implied"}
)
_PREDICTION_MARKET_SOURCES = frozenset({"kalshi", "polymarket"})
_GENERIC_OUTCOME_NAMES = frozenset({"yes", "no", "over", "under", ""})

_FORBIDDEN_READER_COPY_RE = re.compile(
    r"\b(?:"
    r"container|containers|machinery|page|pages|question|questions"
    r"|kalshi|polymarket|predictit|manifold|draftkings|fanduel"
    r"|betmgm|caesars|betrivers|espnbet|pointsbet|betfair"
    r"|bookmaker|bookmakers|sportsbook|sportsbooks"
    r")\b|\u2014|\u2013",
    re.IGNORECASE,
)

_MARKET_SHORTLIST_LIMIT = 120
_PER_OUTCOME_ENDPOINT_SNAPSHOT_LIMIT = 80

# Deadline phrasing stripped when collapsing multi-deadline families of one thing.
_DEADLINE_CLAUSES_RE = re.compile(
    r"(?:"
    r"\b(?:before|by|prior to|on or before|until|through|in|during)\s+"
    r"(?:"
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
    r"(?:\s+\d{1,2}(?:st|nd|rd|th)?)?(?:,?\s*\d{4})?"
    r"|q[1-4]\s*\d{4}"
    r"|(?:the\s+)?end\s+of\s+(?:the\s+)?(?:week|month|year|\d{4}|q[1-4](?:\s*\d{4})?)"
    r"|(?:20\d{2}(?:-\d{2})?)"
    r"|this\s+(?:week|month|year|season)"
    r")"
    r"|\b\d{4}-\d{2}-\d{2}\b"
    r"|\(\s*20\d{2}\s*\)"
    r")",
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
)


@dataclass(frozen=True)
class BiggestMoverWindowDefinition:
    slug: str
    window_key: str
    window_hours: int
    start_tolerance_hours: int
    window_label: str
    title: str
    kicker: str
    section_title: str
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


def _has_settlement_verdict(market: Mapping[str, Any], now: datetime) -> bool:
    """True when market or any outcome indicates settlement/closure (Trap 2)."""
    status = str(market.get("status") or "open").strip().lower()
    if status in _SETTLED_MARKET_STATUSES or status not in _OPEN_MARKET_STATUSES:
        return True
    if market.get("settled_at") is not None:
        return True
    if market.get("prices_withheld"):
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
        if meta.get("settlement_value") is not None:
            return True

    # Outcome-level settlement indicators (Kalshi open-row-with-verdict #1540).
    for outcome in _iter_outcome_dicts(market):
        if outcome.get("is_winner") is True:
            return True
        res_src = outcome.get("resolution_source")
        if row_carries_a_verdict(res_src):
            return True
        if outcome.get("is_winner") is False and res_src is not None and str(res_src).strip():
            return True

    if market.get("outcome_is_winner") is True:
        return True
    out_res_src = market.get("outcome_resolution_source")
    if row_carries_a_verdict(out_res_src):
        return True
    if (
        market.get("outcome_is_winner") is False
        and out_res_src is not None
        and str(out_res_src).strip()
    ):
        return True

    # Single-game market whose linked game already finished.
    group_type = str(market.get("group_type") or market.get("market_type") or "").strip().lower()
    event_status = str(market.get("event_status") or "").strip().lower()
    if group_type == "game" and event_status in _FINISHED_EVENT_STATUSES:
        return True

    return False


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
    """Trap 1 check: neither end vigged, both carry identical explicit basis & sources."""
    if start_obs.is_vigged or now_obs.is_vigged:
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

    parsed = [
        p
        for item in raw_obs
        if (
            p := _parse_observation(
                item, default_basis=default_basis, default_sources=default_sources
            )
        )
        is not None
        and p.observed_at <= now
    ]
    if not parsed:
        return None, "missing_window_start_observation"

    tol_seconds = defn.start_tolerance_hours * 3600
    raw_near_start = [
        o
        for o in parsed
        if abs((o.observed_at - window_start).total_seconds()) <= tol_seconds
        or (o.valid_until is not None and o.observed_at <= window_start <= o.valid_until)
    ]
    raw_best_start = (
        min(raw_near_start, key=lambda o: abs((o.observed_at - window_start).total_seconds()))
        if raw_near_start
        else None
    )
    raw_latest = max(parsed, key=lambda o: o.observed_at)

    cleaned, saw_transient = _strip_transient_spikes(parsed, min_move_prob=min_move_prob)
    if not cleaned:
        return None, "transient_venue_correction" if saw_transient else "missing_window_start_observation"

    near_start = [
        o
        for o in cleaned
        if abs((o.observed_at - window_start).total_seconds()) <= tol_seconds
        or (o.valid_until is not None and o.observed_at <= window_start <= o.valid_until)
    ]
    if not near_start:
        if saw_transient and raw_near_start:
            return None, "transient_venue_correction"
        return None, "missing_window_start_observation"

    start_obs = min(
        near_start,
        key=lambda o: (abs((o.observed_at - window_start).total_seconds()), o.observed_at),
    )

    max_now_age = _max_recent_age_seconds(defn)
    recent_now = [
        o
        for o in cleaned
        if o.observed_at > start_obs.observed_at
        and (now - o.observed_at).total_seconds() <= max_now_age
    ]
    if not recent_now:
        if saw_transient and (now - raw_latest.observed_at).total_seconds() <= max_now_age:
            return None, "transient_venue_correction"
        return None, "missing_recent_observation"

    now_obs = max(recent_now, key=lambda o: o.observed_at)

    # If the unstripped endpoints looked like >=5pp only because of a transient spike
    # that reverted within 1h, classify accurately under transient_venue_correction.
    if (
        saw_transient
        and abs(now_obs.probability - start_obs.probability) < min_move_prob
        and raw_best_start is not None
        and abs(raw_latest.probability - raw_best_start.probability) >= min_move_prob
    ):
        return None, "transient_venue_correction"

    if not _same_basis_and_sources(start_obs, now_obs, market):
        return None, "basis_or_source_changed"

    return (start_obs, now_obs), None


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


def _format_score_clause(event: Mapping[str, Any]) -> Optional[str]:
    home = str(event.get("home_team_name") or event.get("home_team") or "").strip()
    away = str(event.get("away_team_name") or event.get("away_team") or "").strip()
    if not home or not away:
        title = str(event.get("name") or event.get("title") or "").strip()
        return f"{title} finished" if title else None
    hs = event.get("home_score")
    aws = event.get("away_score")
    if isinstance(hs, (int, float)) and isinstance(aws, (int, float)):
        h_int, a_int = int(hs), int(aws)
        if a_int > h_int:
            return f"{away} beat {home} {a_int}-{h_int}"
        if h_int > a_int:
            return f"{home} beat {away} {h_int}-{a_int}"
        return f"{away} and {home} tied {a_int}-{h_int}"
    return f"{away} vs {home} finished"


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
    1. A linked game finished inside ``[window_start, now]``.
    2. A related market settled inside ``[window_start, now]``.

    Never calls any LLM. Omits the reason when neither exists in our data.
    """
    # 1. Explicit linked game finished inside window.
    candidate_event_ids: list[int] = []
    parsed_cand_event = _safe_int(candidate.get("event_id"))
    if parsed_cand_event is not None:
        candidate_event_ids.append(parsed_cand_event)
    for eid in candidate.get("related_event_ids") or ():
        parsed_eid = _safe_int(eid)
        if parsed_eid is not None:
            candidate_event_ids.append(parsed_eid)

    cand_team_id = _safe_int(candidate.get("team_id"))
    matching_events: list[Mapping[str, Any]] = []
    for eid in candidate_event_ids:
        ev = linked_events_by_id.get(eid)
        if ev is not None:
            matching_events.append(ev)
    if cand_team_id is not None:
        for ev in linked_events_list:
            if not isinstance(ev, Mapping):
                continue
            if "id" in ev and _safe_int(ev.get("id")) is None:
                continue
            if (
                _safe_int(ev.get("home_team_id")) == cand_team_id
                or _safe_int(ev.get("away_team_id")) == cand_team_id
            ):
                matching_events.append(ev)

    for ev in matching_events:
        try:
            ev_status = str(ev.get("status") or "").strip().lower()
            if ev_status not in _FINISHED_EVENT_STATUSES:
                continue
            finished_at = _parse_utc(
                ev.get("completed_at") or ev.get("finished_at") or ev.get("commence_time") or ev.get("updated_at")
            )
            if finished_at is None or not (window_start <= finished_at <= now):
                continue
            clause = _format_score_clause(ev)
            if clause:
                sentence = _clean_short_sentence(f"{clause}.")
                if sentence:
                    return sentence
        except (TypeError, ValueError, KeyError, AttributeError):
            continue

    # 2. Related market settled inside window.
    cand_id = _safe_int(candidate.get("market_id"))
    cand_group = candidate.get("group_id")
    cand_canon = candidate.get("canonical_market_key")
    cand_event = parsed_cand_event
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

            rel_event = _safe_int(rel.get("event_id"))
            matches_relation = (
                (rel_id is not None and rel_id in explicit_rel_ids)
                or (cand_group and rel.get("group_id") == cand_group)
                or (cand_canon and rel.get("canonical_market_key") == cand_canon)
                or (cand_event is not None and rel_event == cand_event)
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
            if rel_name and winner:
                sentence = _clean_short_sentence(f"Related market {rel_name} settled {winner}.")
                if sentence:
                    return sentence
            elif rel_name:
                sentence = _clean_short_sentence(f"Related market {rel_name} settled.")
                if sentence:
                    return sentence
        except (TypeError, ValueError, KeyError, AttributeError):
            continue

    return None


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

    final_rows = list(repaired[:max_rows])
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


def _row_display_label(market: Mapping[str, Any]) -> str:
    short = str(market.get("short_title") or market.get("short") or "").strip()
    if short:
        return short
    name = str(market.get("name") or market.get("title") or "").strip()
    outcome = str(market.get("outcome_name") or "").strip()
    if outcome and outcome.lower() not in _GENERIC_OUTCOME_NAMES and outcome.lower() not in name.lower():
        return f"{outcome}: {name}"
    return name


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
    window_start = now_utc - timedelta(hours=defn.window_hours)

    trap_counts: dict[str, int] = {k: 0 for k in TRAP_KEYS}
    qualified_raw: list[dict[str, Any]] = []

    for raw_market in as_on_their_pages(markets):
        if not isinstance(raw_market, Mapping):
            continue
        try:
            market_id_raw = (
                raw_market.get("market_id")
                if raw_market.get("market_id") is not None
                else raw_market.get("id")
            )
            market_id = _safe_int(market_id_raw)
            if market_id is None:
                logger.warning("Skipping biggest_movers market with nonnumeric id: %r", market_id_raw)
                continue

            resolved, reject_reason = _resolve_candidate_pair(
                raw_market, defn, now_utc, MIN_MOVE_POINTS
            )
            if resolved is None:
                trap_counts[reject_reason or "missing_window_start_observation"] = (
                    trap_counts.get(reject_reason or "missing_window_start_observation", 0) + 1
                )
                continue

            start_obs, now_obs = resolved
            # Neither end may be a price that the page held back. The readings come from their
            # history, so the answer's own quote is asked for here too. What is known about
            # the answer counts also when the rest of its list is not known.
            if start_obs.nobody_bid or now_obs.nobody_bid or any(
                out.get("name") == raw_market.get("outcome_name") and nobody_bids(raw_market, out)
                for out in _iter_outcome_dicts(raw_market)
            ):
                trap_counts["nobody_bids"] += 1
                continue
            # The percent that the market's own page prints, while the page still shows this
            # reading, and the earlier one on the same scale. Without that there is no move.
            move = move_on_its_page(
                start_obs.probability,
                now_obs.probability,
                raw_market,
                str(raw_market.get("outcome_name") or "").__eq__,
                answers_then=start_obs.answers,
            )
            if move is None:
                trap_counts["basis_or_source_changed"] += 1
                continue
            start_pct, now_pct = move
            if not 0 < rendered_percent(now_obs.probability) < 100 or not 0 < now_pct < 100:
                trap_counts["settled_or_closed"] += 1
                continue

            raw_pp = round((now_obs.probability - start_obs.probability) * 100.0, 6)
            pct_delta = int(now_pct - start_pct)
            if abs(raw_pp) < MIN_MOVE_POINTS or abs(pct_delta) < MIN_MOVE_POINTS:
                trap_counts["below_min_move"] += 1
                continue

            raw_name = str(raw_market.get("name") or raw_market.get("title") or "").strip()
            raw_label = _row_display_label(raw_market)
            clean_label = _clean_short_sentence(raw_label)
            clean_name = _clean_short_sentence(raw_name)
            if clean_label is None or clean_name is None:
                continue

            league_val = str(
                raw_market.get("league")
                or raw_market.get("llm_league")
                or raw_market.get("sport_key")
                or ""
            ).strip()
            raw_event_id = raw_market.get("event_id")
            event_id_val = _safe_int(raw_event_id)
            liquidity_val = float(
                raw_market.get("liquidity")
                or raw_market.get("volume_24h")
                or raw_market.get("volume")
                or 0.0
            )

            enriched = dict(raw_market)
            enriched.update(
                {
                    "id": market_id,
                    "market_id": market_id,
                    "name": clean_name,
                    "title": clean_label,
                    "clean_label": clean_label,
                    "league": league_val,
                    "event_id": event_id_val,
                    "liquidity_score": liquidity_val,
                    "start_probability": round(start_obs.probability, 6),
                    "now_probability": round(now_obs.probability, 6),
                    "start_percent": int(start_pct),
                    "now_percent": int(now_pct),
                    "delta_points": pct_delta,
                    "raw_delta_pp": raw_pp,
                    "basis": str(now_obs.basis),
                    "sources": list(now_obs.sources),
                    "family_key": deadline_family_key(raw_market),
                }
            )
            qualified_raw.append(enriched)
        except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError):
            logger.warning("Skipping malformed biggest_movers candidate row", exc_info=True)
            continue

    # Collapse multi-deadline families & duplicate markets: keep largest supported dated move.
    by_family: dict[str, dict[str, Any]] = {}
    by_market_id: dict[int, dict[str, Any]] = {}
    for item in qualified_raw:
        mid = int(item["market_id"])
        existing_mid = by_market_id.get(mid)
        score_key = (abs(item["delta_points"]), abs(item["raw_delta_pp"]), item["liquidity_score"], -mid)
        if existing_mid is not None:
            old_key = (
                abs(existing_mid["delta_points"]),
                abs(existing_mid["raw_delta_pp"]),
                existing_mid["liquidity_score"],
                -int(existing_mid["market_id"]),
            )
            if score_key <= old_key:
                continue
        by_market_id[mid] = item

    for item in by_market_id.values():
        fkey = str(item["family_key"])
        prev = by_family.get(fkey)
        score_key = (
            abs(item["delta_points"]),
            abs(item["raw_delta_pp"]),
            item["liquidity_score"],
            -int(item["market_id"]),
        )
        if prev is None:
            by_family[fkey] = item
        else:
            prev_key = (
                abs(prev["delta_points"]),
                abs(prev["raw_delta_pp"]),
                prev["liquidity_score"],
                -int(prev["market_id"]),
            )
            trap_counts["collapsed_deadline_duplicate"] += 1
            if score_key > prev_key:
                by_family[fkey] = item

    ranked = sorted(
        by_family.values(),
        key=lambda c: (
            -abs(int(c["delta_points"])),
            -abs(float(c["raw_delta_pp"])),
            -float(c["liquidity_score"]),
            int(c["market_id"]),
        ),
    )

    selected, select_status = _select_diverse_rows(ranked, min_rows=MIN_ROWS, max_rows=MAX_ROWS)

    events_by_id: dict[int, Mapping[str, Any]] = {}
    events_list: list[Mapping[str, Any]] = []
    if isinstance(linked_events, Mapping):
        for k, v in linked_events.items():
            try:
                if not isinstance(v, Mapping):
                    continue
                eid_parsed = _safe_int(k)
                if "id" in v:
                    explicit_vid = _safe_int(v.get("id"))
                    if explicit_vid is None:
                        continue
                    if eid_parsed is None:
                        eid_parsed = explicit_vid
                if eid_parsed is None:
                    continue
                events_by_id[eid_parsed] = v
                events_list.append(v)
            except (TypeError, ValueError, OverflowError, KeyError, AttributeError):
                logger.warning("Skipping malformed linked event entry", exc_info=True)
                continue
    else:
        for ev in linked_events:
            try:
                if not isinstance(ev, Mapping):
                    continue
                eid_parsed = _safe_int(ev.get("id"))
                if eid_parsed is None:
                    continue
                events_by_id[eid_parsed] = ev
                events_list.append(ev)
            except (TypeError, ValueError, OverflowError, KeyError, AttributeError):
                logger.warning("Skipping malformed linked event entry", exc_info=True)
                continue

    if diagnostics is not None:
        diagnostics.update(
            {
                "window_key": window_key,
                "slug": defn.slug,
                "candidates_evaluated": len(markets),
                "qualified_before_dedup": len(qualified_raw),
                "qualified_unique_families": len(ranked),
                "selected_count": len(selected) if selected is not None else 0,
                "selection_status": select_status,
                "trap_counts": trap_counts,
            }
        )

    if selected is None:
        return _rc().RoundupRefusal([(select_status, len(ranked), MIN_ROWS)])

    dest_href = container_public_href(defn.slug)
    _assert_clean_reader_copy(defn.title)
    _assert_clean_reader_copy(defn.kicker)
    _assert_clean_reader_copy(defn.section_title)
    _assert_clean_reader_copy(defn.footer)

    rows: list[dict[str, Any]] = []
    members: list[dict[str, Any]] = []
    for item in selected:
        try:
            mid = _safe_int(item.get("market_id"))
            if mid is None:
                continue
            reason = derive_mover_reason(
                item,
                window_start=window_start,
                now=now_utc,
                linked_events_by_id=events_by_id,
                linked_events_list=events_list,
                related_markets_list=related_markets,
            )
            raw_label = item.get("clean_label") or _row_display_label(item)
            label = _clean_short_sentence(str(raw_label))
            clean_name = _clean_short_sentence(str(item.get("name") or ""))
            if label is None or clean_name is None:
                continue
            label = _assert_clean_reader_copy(label)
            clean_name = _assert_clean_reader_copy(clean_name)

            delta_pts = int(item["delta_points"])
            direction = "up" if delta_pts > 0 else "down"
            dest = market_destination(mid)

            row_entry: dict[str, Any] = {
                "id": mid,
                "market_id": mid,
                "type": "futures",
                "label": label,
                "name": clean_name,
                "outcome_name": str(item.get("outcome_name") or ""),
                "probability": float(item["now_probability"]),
                "rendered_percent": int(item["now_percent"]),
                "start_probability": float(item["start_probability"]),
                "start_percent": int(item["start_percent"]),
                "delta_points": delta_pts,
                "raw_delta_pp": round(float(item["raw_delta_pp"]), 2),
                "direction": direction,
                "window_key": defn.window_key,
                "window_label": defn.window_label,
                "basis": str(item["basis"]),
                "sources": list(item["sources"]),
                "event_id": item.get("event_id"),
                "league": str(item.get("league") or ""),
                "category": str(item.get("category") or "general"),
                "destination": dest,
            }
            if reason is not None:
                row_entry["reason"] = _assert_clean_reader_copy(reason)

            rows.append(row_entry)
            members.append(
                {
                    "id": mid,
                    "type": "futures",
                    "card": {
                        "id": mid,
                        "name": clean_name,
                        "title": label,
                        "outcome_name": str(item.get("outcome_name") or ""),
                        "status": "open",
                        "probability": float(item["now_probability"]),
                        "rendered_percent": int(item["now_percent"]),
                        "start_probability": float(item["start_probability"]),
                        "start_percent": int(item["start_percent"]),
                        "delta_points": delta_pts,
                        "direction": direction,
                        "window_key": defn.window_key,
                        "window_label": defn.window_label,
                        "basis": str(item["basis"]),
                        "sources": list(item["sources"]),
                        "reason": row_entry.get("reason"),
                        "event_id": item.get("event_id"),
                        "league": str(item.get("league") or ""),
                        "category": str(item.get("category") or "general"),
                        "destination": dest,
                    },
                }
            )
        except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError):
            logger.warning("Skipping malformed selected biggest_movers row", exc_info=True)
            continue

    if len(rows) < MIN_ROWS:
        return _rc().RoundupRefusal([("insufficient_biggest_movers", len(rows), MIN_ROWS)])

    subtitle = _assert_clean_reader_copy(f"Open markets with the biggest blended shifts {defn.window_label}.")
    count_line = _assert_clean_reader_copy(f"{len(rows)} markets in this collection")

    return _rc().RoundupMembers(
        members=members,
        rows=rows,
        footer=defn.footer,
        count_line=count_line,
        title=defn.title,
        kicker=defn.kicker,
        destination_href=dest_href,
        sections=[
            {
                "class": f"movers_{defn.window_key}",
                "title": defn.section_title,
                "subtitle": subtitle,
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
            "subtitle": subtitle,
            "footer": defn.footer,
            "stage": "public",
            "section_count": 1,
            "item_count": len(rows),
            "item_noun": "markets",
            "destination_href": dest_href,
            "rows": rows,
        },
    )


def _answers_at(
    bucket: datetime,
    book: str,
    outcomes: Sequence[Any],
    snapshots_by_outcome: Mapping[int, Sequence[Any]],
) -> list[dict[str, Any]]:
    """Every answer as this venue priced it at the time, or nothing if one is unknown.

    A price that did not change is stored once, with the time until which it held.
    """
    answers = []
    for out in outcomes:
        held = [
            (cap, snap)
            for snap in snapshots_by_outcome.get(int(out.id), ())
            if str(getattr(snap, "bookmaker", "") or "").strip().lower() == book
            and (cap := _parse_utc(getattr(snap, "captured_at", None))) is not None
            and cap < bucket + _SNAPSHOT_BUCKET
            and (_parse_utc(getattr(snap, "valid_until", None)) or cap) >= bucket
        ]
        if not held:
            return []
        snap = max(held, key=lambda pair: pair[0])[1]
        answers.append(
            {
                "id": int(out.id),
                "name": getattr(out, "name", None),
                "probability": _valid_probability(getattr(snap, "probability", None)),
                "current_yes_bid": getattr(snap, "yes_bid", None),
                "current_yes_ask": getattr(snap, "yes_ask", None),
            }
        )
    return answers


def _snapshot_series_for_market(
    market: Any,
    outcomes: Sequence[Any],
    snapshots_by_outcome: Mapping[int, Sequence[Any]],
) -> tuple[Optional[str], list[dict[str, Any]]]:
    """Build de-vigged blended observations per timestamp bucket from DB snapshots."""
    if not outcomes:
        return None, []
    outcome_by_id = {int(o.id): o for o in outcomes}
    mutually_exclusive = bool(getattr(market, "mutually_exclusive", True))

    # Pick the tracked outcome: Yes if binary, otherwise highest-current-probability non-Other outcome.
    target_outcome = None
    for out in outcomes:
        if str(getattr(out, "name", "") or "").strip().lower() == "yes":
            target_outcome = out
            break
    if target_outcome is None:
        ranked_outcomes = sorted(
            outcomes,
            key=lambda o: (
                # An answer that nobody bids on has no number on the page, so it can't lead.
                open_kalshi_yes_bid(market, o) == 0,
                -(float(getattr(o, "current_probability", None) or 0.0)),
                int(getattr(o, "id", 0)),
            ),
        )
        for out in ranked_outcomes:
            if str(getattr(out, "name", "") or "").strip().lower() not in {"other", "others", "the field", "field"}:
                target_outcome = out
                break
        if target_outcome is None:
            target_outcome = ranked_outcomes[0]

    target_id = int(target_outcome.id)
    target_snaps = snapshots_by_outcome.get(target_id, ())
    if not target_snaps:
        return str(getattr(target_outcome, "name", "") or ""), []

    # Only read snapshots belonging to this market's own outcomes (never cross-market pools).
    bucketed: dict[datetime, dict[str, dict[int, float]]] = defaultdict(lambda: defaultdict(dict))
    raw_valid_until: dict[datetime, Optional[datetime]] = {}
    unbid: dict[tuple[datetime, str], bool] = {}
    for oid in outcome_by_id:
        for snap in snapshots_by_outcome.get(oid, ()):
            cap = _parse_utc(getattr(snap, "captured_at", None))
            prob = _valid_probability(getattr(snap, "probability", None))
            book = str(getattr(snap, "bookmaker", "") or "").strip().lower()
            if cap is None or prob is None or not book:
                continue
            bucket = cap.replace(minute=(cap.minute // 15) * 15, second=0, microsecond=0)
            bucketed[bucket][book][int(oid)] = prob
            if int(oid) == target_id:
                unbid[bucket, book] = (
                    book == "kalshi" and getattr(snap, "yes_bid", None) == 0
                )
            vu = _parse_utc(getattr(snap, "valid_until", None))
            if int(oid) == target_id and vu is not None:
                prev_vu = raw_valid_until.get(bucket)
                if prev_vu is None or vu > prev_vu:
                    raw_valid_until[bucket] = vu

    observations: list[dict[str, Any]] = []
    for bucket_ts in sorted(bucketed.keys()):
        books_map = bucketed[bucket_ts]
        eligible_books: dict[str, dict[str, Optional[float]]] = {}
        already_norm: list[str] = []
        raw_vigged_only = False
        for book, oid_probs in books_map.items():
            if target_id not in oid_probs:
                continue
            if book in _PREDICTION_MARKET_SOURCES:
                eligible_books[book] = {str(target_id): oid_probs[target_id]}
                already_norm.append(book)
            elif not mutually_exclusive:
                # Non-exclusive traditional sportsbook snapshot lacks a full column to de-vig.
                raw_vigged_only = True
            else:
                # Require full outcome coverage for traditional books before de-vigging.
                if len(oid_probs) >= len(outcome_by_id) and sum(oid_probs.values()) > 0:
                    eligible_books[book] = {str(k): v for k, v in oid_probs.items()}
                else:
                    raw_vigged_only = True

        if not eligible_books:
            if raw_vigged_only:
                raw_prob = next(
                    (probs[target_id] for probs in books_map.values() if target_id in probs),
                    None,
                )
                observations.append(
                    {
                        "observed_at": bucket_ts,
                        "probability": raw_prob,
                        "basis": "raw_vigged",
                        "sources": sorted(books_map.keys()),
                        "is_vigged": True,
                        "valid_until": raw_valid_until.get(bucket_ts),
                    }
                )
            continue

        consensus = devig_consensus(
            eligible_books, method="mean", already_normalized=tuple(already_norm)
        )
        p = _valid_probability(consensus.get(str(target_id)))
        if p is None:
            continue
        sorted_books = tuple(sorted(eligible_books.keys()))
        basis = "blend" if len(sorted_books) >= 2 else f"single_{sorted_books[0]}"
        observations.append(
            {
                "observed_at": bucket_ts,
                "probability": p,
                "basis": basis,
                "sources": sorted_books,
                "is_vigged": False,
                "de_vigged": True,
                "valid_until": raw_valid_until.get(bucket_ts),
                "nobody_bid": any(unbid[bucket_ts, book] for book in sorted_books),
                "outcomes": (
                    _answers_at(bucket_ts, already_norm[0], outcomes, snapshots_by_outcome)
                    if len(sorted_books) == 1 and already_norm
                    else ()
                ),
            }
        )

    return str(getattr(target_outcome, "name", "") or ""), observations


async def _load_db_inputs(
    db: Any,
    defn: BiggestMoverWindowDefinition,
    now_utc: datetime,
) -> tuple[list[dict[str, Any]], dict[int, dict[str, Any]], list[dict[str, Any]]]:
    from sqlalchemy import and_, case, func, or_, select, union
    from sqlalchemy.orm import selectinload

    from app.models.models import Event, FuturesMarket, FuturesOddsSnapshot, FuturesOutcome

    window_start = now_utc - timedelta(hours=defn.window_hours)
    earliest = window_start - timedelta(hours=defn.start_tolerance_hours)
    start_band_end = window_start + timedelta(hours=defn.start_tolerance_hours)
    recent_cutoff = now_utc - timedelta(seconds=_max_recent_age_seconds(defn))

    eligible_filter = (
        FuturesMarket.status.in_(tuple(_OPEN_MARKET_STATUSES)),
        FuturesMarket.settled_at.is_(None),
        FuturesMarket.created_at <= window_start,
        or_(FuturesMarket.resolution_date.is_(None), FuturesMarket.resolution_date > now_utc),
    )

    if defn.window_hours > 24:
        # Weekly and monthly windows shortlist by observed move across that window's own endpoints
        # rather than 24-hour movement, so quiet-today multi-day movers stay in scope.
        per_outcome = (
            select(
                FuturesOutcome.market_id.label("market_id"),
                func.abs(
                    func.avg(
                        case(
                            (
                                FuturesOddsSnapshot.captured_at >= recent_cutoff,
                                FuturesOddsSnapshot.probability,
                            ),
                            else_=None,
                        )
                    )
                    - func.avg(
                        case(
                            (
                                or_(
                                    and_(
                                        FuturesOddsSnapshot.captured_at >= earliest,
                                        FuturesOddsSnapshot.captured_at <= start_band_end,
                                    ),
                                    and_(
                                        FuturesOddsSnapshot.captured_at <= window_start,
                                        FuturesOddsSnapshot.valid_until >= window_start,
                                    ),
                                ),
                                FuturesOddsSnapshot.probability,
                            ),
                            else_=None,
                        )
                    )
                ).label("outcome_move"),
            )
            .join(FuturesOddsSnapshot, FuturesOddsSnapshot.outcome_id == FuturesOutcome.id)
            .where(
                FuturesOddsSnapshot.captured_at <= now_utc,
                or_(
                    and_(
                        FuturesOddsSnapshot.captured_at >= earliest,
                        FuturesOddsSnapshot.captured_at <= start_band_end,
                    ),
                    and_(
                        FuturesOddsSnapshot.captured_at <= window_start,
                        FuturesOddsSnapshot.valid_until >= window_start,
                    ),
                    FuturesOddsSnapshot.captured_at >= recent_cutoff,
                ),
            )
            .group_by(FuturesOutcome.id, FuturesOutcome.market_id)
            .subquery()
        )
        window_move_sq = (
            select(
                per_outcome.c.market_id.label("market_id"),
                func.max(per_outcome.c.outcome_move).label("window_move"),
            )
            .group_by(per_outcome.c.market_id)
            .subquery()
        )
        mkt_stmt = (
            select(FuturesMarket)
            .outerjoin(window_move_sq, window_move_sq.c.market_id == FuturesMarket.id)
            .options(selectinload(FuturesMarket.outcomes))
            .where(*eligible_filter)
            .order_by(
                window_move_sq.c.window_move.desc().nullslast(),
                FuturesMarket.max_movement_24h.desc().nullslast(),
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.volume.desc().nullslast(),
                FuturesMarket.id.asc(),
            )
            .limit(_MARKET_SHORTLIST_LIMIT)
        )
    else:
        mkt_stmt = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(*eligible_filter)
            .order_by(
                FuturesMarket.max_movement_24h.desc().nullslast(),
                FuturesMarket.volume_24h.desc().nullslast(),
                FuturesMarket.volume.desc().nullslast(),
                FuturesMarket.id.asc(),
            )
            .limit(_MARKET_SHORTLIST_LIMIT)
        )

    markets = list((await db.execute(mkt_stmt)).scalars().all())
    if not markets:
        return [], {}, []

    outcome_ids = [
        oid
        for mkt in markets
        for out in (getattr(mkt, "outcomes", None) or ())
        if (oid := _safe_int(getattr(out, "id", None))) is not None
    ]
    snaps_by_outcome: dict[int, list[Any]] = defaultdict(list)
    if outcome_ids:
        # Bound snapshot reads per outcome at each window anchor so dense early outcomes
        # never crowd out later markets' start or current endpoints.
        pre_start_sub = (
            select(
                FuturesOddsSnapshot.id.label("id"),
                func.row_number()
                .over(
                    partition_by=FuturesOddsSnapshot.outcome_id,
                    order_by=(FuturesOddsSnapshot.captured_at.desc(), FuturesOddsSnapshot.id.desc()),
                )
                .label("rn"),
            )
            .where(
                FuturesOddsSnapshot.outcome_id.in_(outcome_ids),
                FuturesOddsSnapshot.captured_at <= window_start,
                or_(
                    FuturesOddsSnapshot.captured_at >= earliest,
                    FuturesOddsSnapshot.valid_until >= window_start,
                ),
            )
            .subquery()
        )
        post_start_sub = (
            select(
                FuturesOddsSnapshot.id.label("id"),
                func.row_number()
                .over(
                    partition_by=FuturesOddsSnapshot.outcome_id,
                    order_by=(FuturesOddsSnapshot.captured_at.asc(), FuturesOddsSnapshot.id.asc()),
                )
                .label("rn"),
            )
            .where(
                FuturesOddsSnapshot.outcome_id.in_(outcome_ids),
                FuturesOddsSnapshot.captured_at >= window_start,
                FuturesOddsSnapshot.captured_at <= now_utc,
            )
            .subquery()
        )
        recent_sub = (
            select(
                FuturesOddsSnapshot.id.label("id"),
                func.row_number()
                .over(
                    partition_by=FuturesOddsSnapshot.outcome_id,
                    order_by=(FuturesOddsSnapshot.captured_at.desc(), FuturesOddsSnapshot.id.desc()),
                )
                .label("rn"),
            )
            .where(
                FuturesOddsSnapshot.outcome_id.in_(outcome_ids),
                FuturesOddsSnapshot.captured_at >= recent_cutoff,
                FuturesOddsSnapshot.captured_at <= now_utc,
            )
            .subquery()
        )
        bounded_ids_sq = union(
            select(pre_start_sub.c.id).where(pre_start_sub.c.rn <= _PER_OUTCOME_ENDPOINT_SNAPSHOT_LIMIT),
            select(post_start_sub.c.id).where(post_start_sub.c.rn <= _PER_OUTCOME_ENDPOINT_SNAPSHOT_LIMIT),
            select(recent_sub.c.id).where(recent_sub.c.rn <= _PER_OUTCOME_ENDPOINT_SNAPSHOT_LIMIT),
        ).subquery()
        snap_stmt = (
            select(FuturesOddsSnapshot)
            .join(bounded_ids_sq, FuturesOddsSnapshot.id == bounded_ids_sq.c.id)
            .order_by(
                FuturesOddsSnapshot.outcome_id.asc(),
                FuturesOddsSnapshot.captured_at.asc(),
                FuturesOddsSnapshot.id.asc(),
            )
        )
        for snap in (await db.execute(snap_stmt)).scalars().all():
            snap_oid = _safe_int(getattr(snap, "outcome_id", None))
            if snap_oid is not None:
                snaps_by_outcome[snap_oid].append(snap)

    event_ids = sorted({int(m.event_id) for m in markets if m.event_id is not None})
    team_ids = sorted(
        {
            int(out.team_id)
            for m in markets
            for out in (getattr(m, "outcomes", None) or ())
            if getattr(out, "team_id", None) is not None
        }
    )
    events_by_id: dict[int, dict[str, Any]] = {}
    if event_ids or team_ids:
        clauses = []
        if event_ids:
            clauses.append(Event.id.in_(event_ids))
        if team_ids:
            clauses.append(Event.home_team_id.in_(team_ids))
            clauses.append(Event.away_team_id.in_(team_ids))
        ev_stmt = select(Event).where(or_(*clauses)).limit(250)
        for ev in (await db.execute(ev_stmt)).scalars().all():
            events_by_id[int(ev.id)] = {
                "id": int(ev.id),
                "status": ev.status,
                "home_team_id": ev.home_team_id,
                "away_team_id": ev.away_team_id,
                "home_team_name": ev.home_team_name,
                "away_team_name": ev.away_team_name,
                "home_score": ev.home_score,
                "away_score": ev.away_score,
                "commence_time": ev.commence_time,
                "updated_at": ev.updated_at,
            }

    group_ids = sorted({str(m.group_id) for m in markets if m.group_id})
    canon_keys = sorted({str(m.canonical_market_key) for m in markets if m.canonical_market_key})
    related_markets: list[dict[str, Any]] = []
    rel_clauses = []
    if group_ids:
        rel_clauses.append(FuturesMarket.group_id.in_(group_ids))
    if canon_keys:
        rel_clauses.append(FuturesMarket.canonical_market_key.in_(canon_keys))
    if event_ids:
        rel_clauses.append(FuturesMarket.event_id.in_(event_ids))
    if rel_clauses:
        rel_stmt = (
            select(FuturesMarket)
            .options(selectinload(FuturesMarket.outcomes))
            .where(
                or_(*rel_clauses),
                FuturesMarket.status.in_(("resolved", "settled")),
                FuturesMarket.settled_at.is_not(None),
                FuturesMarket.settled_at >= window_start,
                FuturesMarket.settled_at <= now_utc,
            )
            .limit(200)
        )
        for rm in (await db.execute(rel_stmt)).scalars().all():
            winner_name = next(
                (
                    str(o.name)
                    for o in (getattr(rm, "outcomes", None) or ())
                    if o.is_winner is True and o.name
                ),
                None,
            )
            related_markets.append(
                {
                    "id": int(rm.id),
                    "name": rm.name,
                    "status": rm.status,
                    "settled_at": rm.settled_at,
                    "group_id": rm.group_id,
                    "canonical_market_key": rm.canonical_market_key,
                    "event_id": rm.event_id,
                    "winning_outcome": winner_name,
                }
            )

    candidate_dicts: list[dict[str, Any]] = []
    for mkt in markets:
        try:
            mkt_id = _safe_int(getattr(mkt, "id", None))
            if mkt_id is None:
                continue
            outcomes = list(getattr(mkt, "outcomes", None) or ())
            outcome_name, obs_series = _snapshot_series_for_market(mkt, outcomes, snaps_by_outcome)
            ev_id = _safe_int(getattr(mkt, "event_id", None))
            ev = events_by_id.get(ev_id) if ev_id is not None else None
            candidate_dicts.append(
                {
                    "id": mkt_id,
                    "name": mkt.name,
                    "category": mkt.category,
                    "league": mkt.llm_league,
                    "group_id": mkt.group_id,
                    "group_type": mkt.group_type,
                    "market_type": mkt.market_type,
                    "canonical_market_key": mkt.canonical_market_key,
                    "event_id": ev_id,
                    "event_status": ev.get("status") if ev else None,
                    "status": mkt.status,
                    "source": mkt.source,
                    "settled_at": mkt.settled_at,
                    "mutually_exclusive": getattr(mkt, "mutually_exclusive", None),
                    "prices_withheld": bool(
                        getattr(mkt, "prices_withheld", False)
                        or (isinstance(mkt.market_metadata, Mapping) and mkt.market_metadata.get("prices_withheld"))
                    ),
                    "resolution_date": mkt.resolution_date,
                    "created_at": mkt.created_at,
                    "market_metadata": mkt.market_metadata,
                    "volume": float(mkt.volume) if mkt.volume is not None else 0.0,
                    "volume_24h": float(mkt.volume_24h) if mkt.volume_24h is not None else 0.0,
                    "outcome_name": outcome_name,
                    "outcomes": [
                        {
                            "id": oid,
                            "name": o.name,
                            "probability": getattr(o, "current_probability", None),
                            "is_winner": o.is_winner,
                            "resolution_source": o.resolution_source,
                            "team_id": _safe_int(getattr(o, "team_id", None)),
                            **book_columns(mkt, o),
                        }
                        for o in outcomes
                        if (oid := _safe_int(getattr(o, "id", None))) is not None
                    ],
                    "team_id": next(
                        (
                            tid
                            for o in outcomes
                            if (tid := _safe_int(getattr(o, "team_id", None))) is not None
                        ),
                        None,
                    ),
                    "observations": obs_series,
                }
            )
        except (TypeError, ValueError, KeyError, ArithmeticError, AttributeError):
            logger.warning("Skipping malformed FuturesMarket row in _load_db_inputs", exc_info=True)
            continue

    return candidate_dicts, events_by_id, related_markets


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

    markets, events_by_id, related_markets = await _load_db_inputs(db, defn, now_utc)
    return select_biggest_movers(
        markets,
        window_key=window_key,
        now=now_utc,
        linked_events=events_by_id,
        related_markets=related_markets,
        diagnostics=diagnostics,
    )


def _make_producer(defn: BiggestMoverWindowDefinition) -> RoundupProducer:
    async def _produce(db: Any) -> RoundupMembers | RoundupRefusal:
        return await produce_biggest_movers(defn.window_key, db)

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
