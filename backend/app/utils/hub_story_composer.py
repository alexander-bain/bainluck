"""Phase-aware Story Composer & grounded commentary for Collection / Event Hubs.

Refs #16814 & #12288. Strictly disjoint from ``events.py``, ``golf.py``,
``flagship_event_review.py``, and ``story_commentary.py``'s Slice 3 additions.

Hard rules:
- Pure / zero extra DB queries (reads only already-assembled container payload).
- Zero venue names in commentary lines or metadata.
- Zero invented causal claims (filters every emitted line via
  ``contains_causal_language``).
- Ruling 138 reader wording: "probability" / "chance", never "price" / "stale".
- Explicit withholding when timestamps are missing/out of date, status is
  unrecognized, or settled results are unverified.
- Uses ``observed_at`` naming (never ``last_updated=`` kwargs) to preserve
  LIVE-077 touch-stamp provenance.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

from app.utils.settled_hero import SETTLED_HERO_SOURCE, resolve_settled_hero
from app.utils.story_commentary import (
    ACTIVE_PHASES,
    DEFAULT_COMMENTARY_MAX_AGE_HOURS,
    DEFAULT_MAX_MODULES,
    STORY_COMMENTARY_SCHEMA_VERSION,
    contains_causal_language,
    format_probability_pct,
    rank_hero_modules,
)

__all__ = [
    "build_hub_story_stack",
    "resolve_hub_story_phase",
]

_PHASE_LABELS: dict[str, str] = {
    "pre_event": "Pre-game",
    "in_play": "Live",
    "intermission": "Intermission",
    "delayed": "Delayed",
    "settled": "Final",
}

_INTERMISSION_MARKERS: tuple[str, ...] = (
    "halftime",
    "half time",
    "half-time",
    "intermission",
    "end of",
    "end 1st",
    "end 2nd",
    "end 3rd",
    "end q",
)

_LIVE_STATUSES = frozenset({"live", "in_progress", "in_play", "active"})
_DELAYED_STATUSES = frozenset({"delayed", "rain_delay", "suspended", "postponed"})
_PRE_STATUSES = frozenset({"pre_event", "scheduled", "upcoming", "open", "pregame"})
_SETTLED_STATUSES = frozenset({"completed", "closed", "final", "resolved", "settled"})


def _parse_utc(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return None
        try:
            dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        except ValueError:
            return None
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    return None


def _valid_prob(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    f = float(value)
    if f != f or f < 0.0 or f > 1.0:
        return None
    return f


def _extract_members(sections: Sequence[Mapping[str, Any]]) -> tuple[list[Mapping[str, Any]], list[Mapping[str, Any]]]:
    events: list[Mapping[str, Any]] = []
    markets: list[Mapping[str, Any]] = []
    for section in sections:
        if not isinstance(section, Mapping):
            continue
        raw_members = section.get("members")
        if not isinstance(raw_members, Sequence) or isinstance(raw_members, (str, bytes)):
            continue
        for m in raw_members:
            if not isinstance(m, Mapping):
                continue
            m_type = m.get("type")
            raw_card = m.get("card")
            if not isinstance(raw_card, Mapping):
                raw_card = m.get("item")
            card = raw_card if isinstance(raw_card, Mapping) else {}
            if m_type == "event":
                events.append(card)
            elif m_type == "market":
                markets.append(card)
    return events, markets


def _event_is_intermission(card: Mapping[str, Any]) -> bool:
    espn = card.get("espn") if isinstance(card.get("espn"), Mapping) else {}
    period = str(card.get("period") or espn.get("period") or "").strip().lower()
    clock = str(card.get("game_clock") or espn.get("game_clock") or "").strip().lower()
    return any(tok in period for tok in _INTERMISSION_MARKERS) or any(
        tok in clock for tok in _INTERMISSION_MARKERS
    )


def _event_is_verified_settled(card: Mapping[str, Any]) -> bool:
    verified = resolve_settled_hero(
        status=card.get("status"),
        home_score=card.get("home_score"),
        away_score=card.get("away_score"),
        completed_at=card.get("completed_at"),
    )
    if verified is None:
        return False
    src = card.get("hero_probability_source")
    if src is not None and str(src).strip().lower() != SETTLED_HERO_SOURCE:
        return False
    res = card.get("hero_settled_result")
    if res is not None and str(res).strip().lower() != verified.result:
        return False
    return True


def _market_option_rows(card: Mapping[str, Any]) -> tuple[list[Mapping[str, Any]], bool]:
    """Return ``(rows, is_complete_board)`` reading ``outcomes`` first then ``top_outcomes``."""
    raw = card.get("outcomes")
    used_top = False
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raw = card.get("top_outcomes")
        used_top = True
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return [], False
    rows = [o for o in raw if isinstance(o, Mapping)]
    if used_top:
        outcome_count = card.get("outcome_count")
        is_complete = outcome_count is None or (
            isinstance(outcome_count, int) and not isinstance(outcome_count, bool) and len(rows) == outcome_count
        )
    else:
        is_complete = True
    return rows, is_complete


def _market_is_verified_settled(card: Mapping[str, Any]) -> bool:
    from app.utils.futures_liveness import leg_is_graded

    rows, is_complete = _market_option_rows(card)
    if not is_complete or len(rows) < 2:
        return False
    flags = [o.get("is_winner") for o in rows]
    if not all(isinstance(f, bool) for f in flags):
        return False
    if any("resolution_source" in o for o in rows):
        if not all(leg_is_graded(o.get("is_winner"), o.get("resolution_source")) for o in rows):
            return False
    return sum(1 for f in flags if f is True) == 1


def resolve_hub_story_phase(
    events: Sequence[Mapping[str, Any]],
    markets: Sequence[Mapping[str, Any]],
) -> tuple[str | None, bool]:
    """Return ``(canonical_phase, all_verified_settled)`` for a collection hub."""
    if not events and not markets:
        return None, False

    if events:
        live_cards: list[Mapping[str, Any]] = []
        delayed_count = 0
        pre_count = 0
        settled_count = 0
        verified_settled_count = 0
        unknown_count = 0

        for ev in events:
            raw_status = str(ev.get("status") or "").strip().lower().replace("-", "_").replace(" ", "_")
            if raw_status in _LIVE_STATUSES:
                live_cards.append(ev)
            elif raw_status in _DELAYED_STATUSES:
                delayed_count += 1
            elif raw_status in _PRE_STATUSES:
                pre_count += 1
            elif raw_status in _SETTLED_STATUSES:
                settled_count += 1
                if _event_is_verified_settled(ev):
                    verified_settled_count += 1
            else:
                unknown_count += 1

        if live_cards:
            if all(_event_is_intermission(c) for c in live_cards):
                return "intermission", False
            return "in_play", False
        if delayed_count > 0:
            return "delayed", False
        if settled_count > 0 and pre_count == 0 and unknown_count == 0:
            return "settled", verified_settled_count == settled_count
        if pre_count > 0:
            return "pre_event", False
        return None, False

    # Market-only hub (futures / awards / theme collection)
    open_count = 0
    settled_count = 0
    verified_settled_count = 0
    for mkt in markets:
        raw_status = str(mkt.get("status") or "open").strip().lower()
        if raw_status in _SETTLED_STATUSES:
            settled_count += 1
            if _market_is_verified_settled(mkt):
                verified_settled_count += 1
        elif raw_status in _PRE_STATUSES or raw_status in _LIVE_STATUSES:
            open_count += 1
        else:
            return None, False

    if open_count > 0:
        return "pre_event", False
    if settled_count > 0:
        return "settled", verified_settled_count == settled_count
    return None, False


def _card_probability(card: Mapping[str, Any]) -> float | None:
    for key in ("hero_probability", "current_probability", "lead_probability", "probability"):
        prob = _valid_prob(card.get(key))
        if prob is not None:
            return prob
    rows, _is_complete = _market_option_rows(card)
    if rows:
        probs = [_valid_prob(o.get("probability")) for o in rows]
        clean = [p for p in probs if p is not None]
        if clean:
            return max(clean)
    return None


def _card_observed_at(
    card: Mapping[str, Any],
    *,
    for_settled: bool = False,
    for_market: bool = False,
) -> datetime | None:
    """Return the observation clock owned by this card without borrowing unrelated clocks."""
    if for_settled:
        if for_market:
            for key in ("prices_updated_at", "observed_at", "as_of", "completed_at"):
                ts = _parse_utc(card.get(key))
                if ts is not None:
                    return ts
            return None
        return _parse_utc(card.get("completed_at"))

    if for_market:
        for key in ("prices_updated_at", "hero_probability_observed_at", "observed_at", "as_of"):
            ts = _parse_utc(card.get(key))
            if ts is not None:
                return ts
        return None

    for key in ("hero_probability_observed_at", "observed_at", "as_of"):
        ts = _parse_utc(card.get(key))
        if ts is not None:
            return ts
    hero_src = str(card.get("hero_probability_source") or "").strip().lower()
    wp_sources = card.get("win_probability_sources")
    if isinstance(wp_sources, Mapping) and wp_sources and hero_src not in ("books", "sportsbooks", "bookmaker"):
        src_times: list[datetime] = []
        for entry in wp_sources.values():
            if not isinstance(entry, Mapping):
                return None
            ts = _parse_utc(entry.get("updated_at") or entry.get("observed_at"))
            if ts is None:
                return None
            src_times.append(ts)
        # Conservative oldest-contributor clock so one stale or undated source cannot hide behind a fresh one.
        return min(src_times)
    current_odds = card.get("current_odds")
    if isinstance(current_odds, Mapping):
        # Checker #8188739777: never let a spread-only or ESPN-fallback current_odds
        # block lend its captured_at to an undated probability reading.
        espn_block = card.get("espn")
        has_espn_prob = (
            isinstance(espn_block, Mapping)
            and _valid_prob(espn_block.get("win_probability")) is not None
        )
        book_count = current_odds.get("bookmaker_count")
        bookmaker_odds = card.get("bookmaker_odds")
        has_book_win_quote = (
            isinstance(book_count, int) and not isinstance(book_count, bool) and book_count > 0
        ) or (
            isinstance(bookmaker_odds, Sequence)
            and not isinstance(bookmaker_odds, (str, bytes))
            and any(
                isinstance(b, Mapping) and _valid_prob(b.get("home_probability")) is not None
                for b in bookmaker_odds
            )
        )
        is_explicit_books = hero_src in ("books", "sportsbooks", "bookmaker")
        is_undated_espn_or_blend = (not is_explicit_books) and (
            hero_src == "blend" or has_espn_prob
        )
        has_spread_or_book_meta = (
            "bookmaker_count" in current_odds
            or "bookmaker_odds" in card
            or current_odds.get("spread") is not None
            or current_odds.get("over_under") is not None
        )
        if not is_undated_espn_or_blend and (has_book_win_quote or not has_spread_or_book_meta):
            ts = _parse_utc(current_odds.get("captured_at"))
            if ts is not None:
                return ts
    return None


def _is_fresh_ts(ts: datetime | None, *, clock: datetime, max_age_hours: float) -> bool:
    if ts is None:
        return False
    age_hours = (clock - ts).total_seconds() / 3600.0
    return -0.25 <= age_hours <= max_age_hours


def _pool_freshness(
    cards: Sequence[Mapping[str, Any]],
    *,
    clock: datetime,
    max_age_hours: float,
    for_settled: bool = False,
    for_market: bool = False,
) -> tuple[bool, datetime | None, str | None]:
    ts_pool = [
        t
        for c in cards
        if (t := _card_observed_at(c, for_settled=for_settled, for_market=for_market)) is not None
    ]
    if not ts_pool:
        return False, None, "missing_timestamp"
    newest = max(ts_pool)
    if not _is_fresh_ts(newest, clock=clock, max_age_hours=max_age_hours):
        return False, newest, "stale_quote"
    return True, newest, None


def _is_pinned(card: Mapping[str, Any]) -> bool:
    pin = card.get("live_probability_pinned")
    return isinstance(pin, Mapping) and bool(pin.get("pinned"))


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    return f"{count} {singular if count == 1 else (plural or f'{singular}s')}"


def build_hub_story_stack(
    hub_payload: Mapping[str, Any],
    *,
    now: datetime | None = None,
    max_age_hours: float = DEFAULT_COMMENTARY_MAX_AGE_HOURS,
    max_modules: int = DEFAULT_MAX_MODULES,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build ``(story_ranked_modules, story_commentary)`` for a collection/event hub."""
    clock = _parse_utc(now) if now is not None else datetime.now(timezone.utc)
    container = hub_payload.get("container") if isinstance(hub_payload.get("container"), Mapping) else {}
    title = str(container.get("name") or hub_payload.get("title") or "").strip()
    sections = hub_payload.get("sections")
    if not isinstance(sections, Sequence) or isinstance(sections, (str, bytes)):
        sections = ()
    children = hub_payload.get("children")
    children_count = len(children) if isinstance(children, Sequence) and not isinstance(children, (str, bytes)) else 0
    more_sets = hub_payload.get("more_sets")
    more_sets_count = len(more_sets) if isinstance(more_sets, Sequence) and not isinstance(more_sets, (str, bytes)) else 0

    events, markets = _extract_members(sections)
    phase, settled_verified = resolve_hub_story_phase(events, markets)

    live_events = [
        ev for ev in events
        if str(ev.get("status") or "").strip().lower().replace("-", "_").replace(" ", "_") in _LIVE_STATUSES
    ]
    delayed_events = [
        ev for ev in events
        if str(ev.get("status") or "").strip().lower().replace("-", "_").replace(" ", "_") in _DELAYED_STATUSES
    ]
    active_events = [*live_events, *delayed_events]
    pre_events = [
        ev for ev in events
        if str(ev.get("status") or "").strip().lower().replace("-", "_").replace(" ", "_") in _PRE_STATUSES
    ]
    settled_events = [
        ev for ev in events
        if str(ev.get("status") or "").strip().lower().replace("-", "_").replace(" ", "_") in _SETTLED_STATUSES
    ]
    open_markets = [
        mkt for mkt in markets
        if str(mkt.get("status") or "open").strip().lower() in (_PRE_STATUSES | _LIVE_STATUSES)
    ]
    settled_markets = [
        mkt for mkt in markets
        if str(mkt.get("status") or "open").strip().lower() in _SETTLED_STATUSES
    ]

    # Tie headline freshness strictly to the entries counted by the hub's resolved phase.
    # Keep delayed/suspended games out of the live event pool when live games are present.
    if phase == "settled":
        if events:
            headline_cards = settled_events
            headline_is_market = False
        else:
            headline_cards = settled_markets
            headline_is_market = True
        _hl_fresh, newest_ts, _hl_reason = _pool_freshness(
            headline_cards, clock=clock, max_age_hours=max_age_hours, for_settled=True, for_market=headline_is_market
        )
    elif phase in ("in_play", "intermission"):
        headline_cards = live_events
        headline_is_market = False
        _hl_fresh, newest_ts, _hl_reason = _pool_freshness(
            headline_cards, clock=clock, max_age_hours=max_age_hours, for_settled=False, for_market=False
        )
    elif phase == "delayed":
        headline_cards = delayed_events
        headline_is_market = False
        _hl_fresh, newest_ts, _hl_reason = _pool_freshness(
            headline_cards, clock=clock, max_age_hours=max_age_hours, for_settled=False, for_market=False
        )
    elif phase == "pre_event":
        if events:
            headline_cards = pre_events
            headline_is_market = False
        else:
            headline_cards = open_markets
            headline_is_market = True
        _hl_fresh, newest_ts, _hl_reason = _pool_freshness(
            headline_cards, clock=clock, max_age_hours=max_age_hours, for_settled=False, for_market=headline_is_market
        )
    else:
        headline_cards = ()
        headline_is_market = False
        _hl_fresh, newest_ts, _hl_reason = False, None, "unknown_phase"

    all_active_pinned = bool(headline_cards) and phase in ACTIVE_PHASES and all(_is_pinned(c) for c in headline_cards)

    def _withheld(reason: str) -> dict[str, Any]:
        return {
            "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
            "phase": phase,
            "phase_label": _PHASE_LABELS[phase] if phase else "Unknown",
            "status": "withheld",
            "withheld_reason": reason,
            "as_of": newest_ts.isoformat() if newest_ts is not None else None,
            "source_label": None,
            "lines": [],
        }

    if not title:
        commentary = _withheld("missing_subject")
    elif phase is None:
        commentary = _withheld("unknown_phase")
    elif phase == "settled":
        if not settled_verified:
            commentary = _withheld("unverified_result")
        else:
            count_label = _plural(len(events), "completed event") if events else _plural(len(markets), "resolved market")
            lines = [
                {
                    "kind": "hub_summary",
                    "text": f"Final: {count_label} recorded for {title}.",
                    "metrics": {"settled_count": len(events) if events else len(markets)},
                }
            ]
            safe_lines = [ln for ln in lines if not contains_causal_language(ln["text"])]
            commentary = (
                {
                    "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
                    "phase": phase,
                    "phase_label": _PHASE_LABELS[phase],
                    "status": "ready",
                    "withheld_reason": None,
                    "as_of": newest_ts.isoformat() if newest_ts is not None else None,
                    "source_label": "Final results",
                    "lines": safe_lines,
                }
                if safe_lines
                else _withheld("filtered_causal_language")
            )
    elif phase in ACTIVE_PHASES and all_active_pinned:
        commentary = _withheld("pinned_quote")
    elif newest_ts is None:
        commentary = _withheld("missing_timestamp")
    else:
        age_hours = (clock - newest_ts).total_seconds() / 3600.0
        if age_hours > max_age_hours or age_hours < -0.25:
            commentary = _withheld("stale_quote")
        else:
            lines: list[dict[str, Any]] = []
            if phase == "in_play":
                parts = [_plural(len(live_events), "live event")]
                if delayed_events:
                    parts.append(f"{len(delayed_events)} delayed")
                if pre_events:
                    parts.append(f"{len(pre_events)} upcoming")
                metrics: dict[str, Any] = {
                    "live_count": len(live_events),
                    "upcoming_count": len(pre_events),
                }
                if delayed_events:
                    metrics["delayed_count"] = len(delayed_events)
                lines.append({
                    "kind": "hub_summary",
                    "text": f"Live: {' and '.join(parts)} in {title}.",
                    "metrics": metrics,
                })
            elif phase == "intermission":
                parts = [_plural(len(live_events), "active event")]
                metrics = {"live_count": len(live_events)}
                if delayed_events:
                    parts.append(f"{len(delayed_events)} delayed")
                    metrics["delayed_count"] = len(delayed_events)
                lines.append({
                    "kind": "hub_summary",
                    "text": f"Intermission: {' and '.join(parts)} paused in {title}.",
                    "metrics": metrics,
                })
            elif phase == "delayed":
                lines.append({
                    "kind": "hub_summary",
                    "text": f"Delayed: {_plural(len(delayed_events), 'delayed event')} in {title}.",
                    "metrics": {"delayed_count": len(delayed_events)},
                })
            else:
                if events:
                    lines.append({
                        "kind": "hub_summary",
                        "text": f"Pre-game: {_plural(len(events), 'event')} tracked in {title}.",
                        "metrics": {"event_count": len(events)},
                    })
                else:
                    lines.append({
                        "kind": "hub_summary",
                        "text": f"Tracking {_plural(len(markets), 'market')} in {title}.",
                        "metrics": {"market_count": len(markets)},
                    })

            # Count probabilities strictly from fresh entries actually owned by this phase headline.
            probs = [
                p
                for c in headline_cards
                if _is_fresh_ts(
                    _card_observed_at(c, for_settled=False, for_market=headline_is_market),
                    clock=clock,
                    max_age_hours=max_age_hours,
                )
                and (not _is_pinned(c))
                and (p := _card_probability(c)) is not None
            ]
            close_count = sum(1 for p in probs if 0.35 <= p <= 0.65)
            if close_count > 0:
                lines.append({
                    "kind": "close_watch_summary",
                    "text": f"{_plural(close_count, 'entry', 'entries')} currently between 35% and 65% probability.",
                    "metrics": {"close_count": close_count},
                })
            elif probs:
                lead_pct = format_probability_pct(max(probs))
                lines.append({
                    "kind": "headline_prob",
                    "text": f"Highest displayed probability: {lead_pct}.",
                    "metrics": {"current_prob": round(max(probs), 4), "current_pct": lead_pct},
                })

            safe_lines = [ln for ln in lines if not contains_causal_language(ln["text"])]
            commentary = (
                {
                    "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
                    "phase": phase,
                    "phase_label": _PHASE_LABELS[phase],
                    "status": "ready",
                    "withheld_reason": None,
                    "as_of": newest_ts.isoformat(),
                    "source_label": "Combined probabilities",
                    "lines": safe_lines,
                }
                if safe_lines
                else _withheld("filtered_causal_language")
            )

    pre_fresh, _pre_ts, _pre_reason = _pool_freshness(
        pre_events, clock=clock, max_age_hours=max_age_hours, for_settled=False, for_market=False
    )
    live_pool = delayed_events if phase == "delayed" else live_events
    active_fresh = (
        phase in ACTIVE_PHASES
        and not all_active_pinned
        and _pool_freshness(
            live_pool, clock=clock, max_age_hours=max_age_hours, for_settled=False, for_market=False
        )[0]
    )
    markets_fresh, _mkt_ts, _mkt_reason = _pool_freshness(
        open_markets if phase != "settled" else settled_markets,
        clock=clock,
        max_age_hours=max_age_hours,
        for_settled=(phase == "settled"),
        for_market=True,
    )
    fresh_active_probs = [
        p
        for c in live_pool
        if _is_fresh_ts(
            _card_observed_at(c, for_settled=False, for_market=False),
            clock=clock,
            max_age_hours=max_age_hours,
        )
        and not _is_pinned(c)
        and (p := _card_probability(c)) is not None
    ]
    close_total = sum(1 for p in fresh_active_probs if 0.35 <= p <= 0.65)

    candidates: list[dict[str, Any]] = []
    if pre_events:
        candidates.append({
            "kind": "pre_game_outlook",
            "title": "Upcoming Matchups",
            "item_count": len(pre_events),
            "is_fresh": pre_fresh,
            "grounded": True,
            "reason": "upcoming_events",
        })
    if phase in ACTIVE_PHASES and live_pool:
        candidates.append({
            "kind": "live_swing",
            "title": "Live Games" if phase != "delayed" else "Delayed Games",
            "item_count": len(live_pool),
            "is_fresh": active_fresh,
            "grounded": True,
            "reason": "active_events",
        })
    if phase in ACTIVE_PHASES and close_total > 0:
        candidates.append({
            "kind": "threshold_sweat",
            "title": "Close Probability Watch",
            "item_count": close_total,
            "is_fresh": active_fresh,
            "grounded": True,
            "reason": "competitive_win_range",
        })
    if markets:
        candidates.append({
            "kind": "prop_spotlight",
            "title": "Key Markets",
            "item_count": len(markets),
            "is_fresh": True if phase == "settled" else markets_fresh,
            "grounded": True,
            "reason": "collection_markets",
        })
    if children_count > 0:
        candidates.append({
            "kind": "series_picture",
            "title": "Sub-Collections",
            "item_count": children_count,
            "is_fresh": True,
            "grounded": True,
            "reason": "child_collections",
        })
    if more_sets_count > 0:
        candidates.append({
            "kind": "cross_event_ripple",
            "title": "Related Collections",
            "item_count": more_sets_count,
            "is_fresh": True,
            "grounded": True,
            "reason": "related_collections",
        })
    if phase == "settled":
        candidates.append({
            "kind": "final_recap",
            "title": "Final Recap",
            "item_count": len(events) if events else len(markets),
            "is_fresh": True,
            "grounded": settled_verified,
            "reason": "hub_settled" if settled_verified else "unverified_result",
        })

    ranked = rank_hero_modules(phase, candidates, max_modules=max_modules)
    return ranked, commentary
