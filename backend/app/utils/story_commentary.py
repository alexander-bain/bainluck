"""Phase-aware hero module ranker and grounded commentary builder (#16814 Slice 2).

Pure, deterministic, clock-injected module (zero DB, network, or LLM calls)
designed to sit cleanly beneath the hero probability chart across game pages,
tournament pages, and event hubs without modifying any Slice 1 (#16826) file.

Contracts:
1. ``rank_hero_modules`` orders candidate story modules deterministically by
   canonical phase (``pre_event``, ``in_play``, ``intermission``, ``delayed``,
   ``settled``), filters out ineligible/expired/stale/ungrounded modules, and
   returns explicit ``withheld_modules`` reasons so nothing drops silently.
2. ``build_grounded_commentary`` emits compact, number-grounded commentary lines
   referencing ONLY verified live and baseline metrics supplied by the caller:
   - Boundary-safe percentage formatting: strictly inside ``(0, 1)`` never
     prints ``0%`` or ``100%`` (renders ``<1%`` / ``>99%`` instead).
   - Explicit withholding when ``last_updated`` is missing or stale, or when
     the required primary probability is missing or non-finite.
   - Zero invented causal claims (checked against ``FORBIDDEN_CAUSAL_TERMS``).
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

_REAL_DATETIME = datetime

STORY_COMMENTARY_SCHEMA_VERSION = 1

VALID_PHASES: frozenset[str] = frozenset({
    "pre_event",
    "in_play",
    "intermission",
    "delayed",
    "settled",
})

ACTIVE_PHASES: frozenset[str] = frozenset({
    "in_play",
    "intermission",
    "delayed",
})

DEFAULT_COMMENTARY_MAX_AGE_HOURS = 2.0
DEFAULT_MIN_MEANINGFUL_DELTA_PTS = 0.5
DEFAULT_MAX_MODULES = 6

# Causal phrasing forbidden in deterministic, observation-only commentary.
FORBIDDEN_CAUSAL_TERMS: tuple[str, ...] = (
    "because",
    "due to",
    "caused by",
    "caused",
    "driven by",
    "thanks to",
    "sparked",
    "triggered",
    "reacted to",
    "in response to",
    "following a",
    "as a result of",
)

_FORBIDDEN_CAUSAL_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(t) for t in FORBIDDEN_CAUSAL_TERMS) + r")\b",
    re.IGNORECASE,
)

# Phase-specific priority scores below the hero chart (higher renders first).
# Zero means the module is ineligible in that phase and must be withheld.
_PHASE_PRIORITIES: dict[str, dict[str, float]] = {
    "pre_event": {
        "pre_game_outlook": 95.0,
        "series_picture": 90.0,
        "prop_spotlight": 82.0,
        "cross_event_ripple": 70.0,
        "threshold_sweat": 55.0,
        "live_swing": 0.0,
        "final_recap": 0.0,
    },
    "in_play": {
        "live_swing": 96.0,
        "cross_event_ripple": 92.0,
        "threshold_sweat": 88.0,
        "series_picture": 78.0,
        "prop_spotlight": 68.0,
        "pre_game_outlook": 30.0,
        "final_recap": 0.0,
    },
    "intermission": {
        "cross_event_ripple": 95.0,
        "series_picture": 90.0,
        "threshold_sweat": 86.0,
        "live_swing": 82.0,
        "prop_spotlight": 74.0,
        "pre_game_outlook": 40.0,
        "final_recap": 0.0,
    },
    "delayed": {
        "threshold_sweat": 90.0,
        "cross_event_ripple": 84.0,
        "series_picture": 80.0,
        "live_swing": 65.0,
        "prop_spotlight": 52.0,
        "pre_game_outlook": 35.0,
        "final_recap": 0.0,
    },
    "settled": {
        "final_recap": 100.0,
        "series_picture": 86.0,
        "cross_event_ripple": 78.0,
        "pre_game_outlook": 0.0,
        "live_swing": 0.0,
        "threshold_sweat": 0.0,
        "prop_spotlight": 0.0,
    },
}

_PHASE_LABELS: dict[str, str] = {
    "pre_event": "Pre-game",
    "in_play": "Live",
    "intermission": "Intermission",
    "delayed": "Delayed",
    "settled": "Final",
}


def normalize_story_phase(phase: str | None) -> str | None:
    """Map caller phase strings into one canonical phase, or ``None`` if unknown."""
    raw = (phase or "").strip().lower().replace("-", "_").replace(" ", "_")
    if raw in VALID_PHASES:
        return raw
    if raw in ("pre", "pregame", "scheduled", "upcoming", "not_started"):
        return "pre_event"
    if raw in ("live", "in_progress", "active"):
        return "in_play"
    if raw in ("halftime", "half_time", "break", "pause"):
        return "intermission"
    if raw in ("postponed", "rain_delay", "suspended", "weather_delay"):
        return "delayed"
    if raw in ("final", "completed", "closed", "resolved", "finished"):
        return "settled"
    return None


def _parse_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, _REAL_DATETIME):
        return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return parsed.astimezone(timezone.utc) if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    return None


def _finite_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _valid_prob(value: Any) -> float | None:
    num = _finite_float(value)
    if num is None or num < 0.0 or num > 1.0:
        return None
    return num


def _round_half_up_2(value: float) -> float:
    """Round ``value`` to 2 decimals half-up, matching JS ``Math.round(x * 100) / 100``."""
    scaled = value * 100.0
    if scaled >= 0.0:
        return math.floor(scaled + 0.5) / 100.0
    return -math.floor(-scaled + 0.5) / 100.0


def format_probability_pct(prob: float) -> str:
    """Format a probability in ``[0, 1]`` using the shared rendered-percent contract.

    Reuses ``app.utils.graded_card.rendered_percent`` (half-up at 1000/10 scale,
    matching ``frontend/lib/renderedPercent.ts`` and ``contracts/rendered_percent.json``)
    so commentary and headline percentages never disagree on ``.xx5`` values.
    Strictly inside ``(0, 1)``, values that round to ``0`` or ``100`` print
    ``<1%`` or ``>99%``.
    """
    from app.utils.graded_card import rendered_percent

    if prob <= 0.0:
        return "0%"
    if prob >= 1.0:
        return "100%"
    pct = rendered_percent(prob)
    if pct is None or pct <= 0:
        return "<1%"
    if pct >= 100:
        return ">99%"
    return f"{pct}%"


def format_signed_pts(pts: float) -> str:
    """Format a percentage-point delta with explicit sign and one decimal."""
    rounded = round(pts, 1)
    if abs(rounded) < 1e-9:
        return "0.0 pts"
    sign = "+" if rounded > 0 else ""
    return f"{sign}{rounded:.1f} pts"


def contains_causal_language(text: str) -> bool:
    """True when ``text`` contains any forbidden causal phrasing."""
    return bool(_FORBIDDEN_CAUSAL_RE.search(text or ""))


def rank_hero_modules(
    phase: str | None,
    modules: Sequence[Mapping[str, Any]],
    *,
    max_modules: int = DEFAULT_MAX_MODULES,
) -> dict[str, Any]:
    """Rank story modules deterministically beneath the hero probability chart.

    Each input module mapping accepts:
      - ``kind`` (str): canonical module kind (e.g. ``live_swing``, ``prop_spotlight``)
      - ``title`` (str): reader-facing title
      - ``item_count`` (int): number of items ready to render (must be > 0)
      - ``signal_boost`` (float, optional): bounded [-20, +20] strength tie-breaker
      - ``is_fresh`` (bool, optional): defaults True; False withholds as ``stale``
      - ``grounded`` (bool, optional): defaults True; False withholds as ``ungrounded``
      - ``reason`` (str, optional): short structured reason code
    """
    canonical_phase = normalize_story_phase(phase)
    if canonical_phase is None:
        withheld_unknown = sorted(
            (
                {
                    "kind": str(mod.get("kind") or "").strip().lower(),
                    "title": str(
                        mod.get("title")
                        or str(mod.get("kind") or "").strip().replace("_", " ").title()
                    ).strip(),
                    "reason": "unknown_phase",
                }
                for mod in (modules or ())
                if isinstance(mod, Mapping) and str(mod.get("kind") or "").strip()
            ),
            key=lambda w: (str(w["kind"]), str(w["title"])),
        )
        return {
            "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
            "phase": None,
            "phase_label": "Unknown",
            "modules": [],
            "withheld_modules": withheld_unknown,
        }
    priorities = _PHASE_PRIORITIES[canonical_phase]
    limit = max(0, int(max_modules))

    eligible: list[dict[str, Any]] = []
    withheld: list[dict[str, Any]] = []

    for mod in modules or ():
        if not isinstance(mod, Mapping):
            continue
        kind = str(mod.get("kind") or "").strip().lower()
        title = str(mod.get("title") or kind.replace("_", " ").title()).strip()
        if not kind:
            continue
        base_priority = priorities.get(kind, 0.0)
        if base_priority <= 0.0:
            withheld.append({
                "kind": kind,
                "title": title,
                "reason": "ineligible_for_phase",
            })
            continue
        if mod.get("is_fresh") is False:
            withheld.append({
                "kind": kind,
                "title": title,
                "reason": "stale",
            })
            continue
        if mod.get("grounded") is False:
            withheld.append({
                "kind": kind,
                "title": title,
                "reason": "ungrounded",
            })
            continue
        raw_count = mod.get("item_count")
        item_count = int(raw_count) if isinstance(raw_count, int) and not isinstance(raw_count, bool) else 0
        if item_count <= 0:
            withheld.append({
                "kind": kind,
                "title": title,
                "reason": "empty",
            })
            continue

        boost_raw = _finite_float(mod.get("signal_boost")) or 0.0
        boost = max(-20.0, min(20.0, boost_raw))
        score = _round_half_up_2(base_priority + boost)
        eligible.append({
            "kind": kind,
            "title": title,
            "score": score,
            "item_count": item_count,
            "reason": str(mod.get("reason") or f"phase_{canonical_phase}"),
        })

    eligible.sort(key=lambda m: (-float(m["score"]), str(m["kind"]), str(m["title"])))
    ranked = [
        {**item, "rank": idx + 1}
        for idx, item in enumerate(eligible[:limit])
    ]
    for dropped in eligible[limit:]:
        withheld.append({
            "kind": dropped["kind"],
            "title": dropped["title"],
            "reason": "over_display_cap",
        })

    withheld.sort(key=lambda w: (str(w["reason"]), str(w["kind"]), str(w["title"])))
    return {
        "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
        "phase": canonical_phase,
        "phase_label": _PHASE_LABELS[canonical_phase],
        "modules": ranked,
        "withheld_modules": withheld,
    }


def build_grounded_commentary(
    *,
    phase: str | None,
    subject_label: str,
    opponent_label: str | None = None,
    current_prob: float | None = None,
    baseline_prob: float | None = None,
    baseline_label: str | None = None,
    swing_1h_pts: float | None = None,
    source_label: str | None = None,
    observed_at: datetime | str | None = None,
    last_updated: datetime | str | None = None,
    max_age_hours: float = DEFAULT_COMMENTARY_MAX_AGE_HOURS,
    now: datetime | None = None,
    winner_label: str | None = None,
    margin_label: str | None = None,
    connected_moves: Sequence[Mapping[str, Any]] = (),
    min_delta_pts: float = DEFAULT_MIN_MEANINGFUL_DELTA_PTS,
) -> dict[str, Any]:
    """Build deterministic, number-grounded commentary lines with strict withholding.

    Every numeric value emitted traces directly to a validated input argument.
    Returns ``status='withheld'`` with an explicit ``withheld_reason`` whenever
    freshness or primary probability checks fail. Never invents causal claims.
    """
    canonical_phase = normalize_story_phase(phase)
    subject = (subject_label or "").strip()
    opponent = (opponent_label or "").strip() or None
    source = (source_label or "").strip() or None
    clock = _parse_utc(now) if now is not None else datetime.now(timezone.utc)
    updated_ts = _parse_utc(observed_at if observed_at is not None else last_updated)

    def _withheld(reason: str) -> dict[str, Any]:
        return {
            "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
            "phase": canonical_phase,
            "phase_label": _PHASE_LABELS[canonical_phase] if canonical_phase else "Unknown",
            "status": "withheld",
            "withheld_reason": reason,
            "as_of": updated_ts.isoformat() if updated_ts is not None else None,
            "source_label": source,
            "lines": [],
        }

    if canonical_phase is None:
        return _withheld("unknown_phase")

    if not subject:
        return _withheld("missing_subject")

    if canonical_phase == "settled":
        lines: list[dict[str, Any]] = []
        winner = (winner_label or "").strip() or None
        margin = (margin_label or "").strip() or None
        if winner and margin:
            lines.append({
                "kind": "settled_result",
                "text": f"Final: {winner} ({margin}).",
                "metrics": {"winner": winner, "margin": margin},
            })
        elif winner:
            lines.append({
                "kind": "settled_result",
                "text": f"Final: {winner}.",
                "metrics": {"winner": winner},
            })
        else:
            lines.append({
                "kind": "settled_result",
                "text": f"Final result recorded for {subject}.",
                "metrics": {},
            })

        base_p = _valid_prob(baseline_prob)
        if base_p is not None and winner:
            b_label = (baseline_label or "opening").strip()
            pct_str = format_probability_pct(base_p)
            lines.append({
                "kind": "settled_baseline",
                "text": f"{subject} entered at {pct_str} ({b_label}).",
                "metrics": {"baseline_pct": pct_str, "baseline_label": b_label},
            })

        safe_settled = [line for line in lines if not contains_causal_language(line["text"])]
        if not safe_settled:
            return _withheld("filtered_causal_language")
        return {
            "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
            "phase": canonical_phase,
            "phase_label": _PHASE_LABELS[canonical_phase],
            "status": "ready",
            "withheld_reason": None,
            "as_of": updated_ts.isoformat() if updated_ts is not None else None,
            "source_label": source,
            "lines": safe_settled,
        }

    # Active and pre-game phases require a fresh timestamp and valid probability.
    if updated_ts is None:
        return _withheld("missing_timestamp")
    age_hours = (clock - updated_ts).total_seconds() / 3600.0
    if age_hours > max_age_hours or age_hours < -0.25:
        return _withheld("stale_quote")

    cur_p = _valid_prob(current_prob)
    if cur_p is None:
        return _withheld("missing_probability")

    cur_str = format_probability_pct(cur_p)
    lines = []

    if canonical_phase == "pre_event":
        matchup = f"{subject} vs. {opponent}" if opponent else subject
        lines.append({
            "kind": "headline_prob",
            "text": f"Pre-game: {matchup} stands at {cur_str} for {subject}.",
            "metrics": {"current_prob": round(cur_p, 4), "current_pct": cur_str},
        })
    elif canonical_phase == "in_play":
        lines.append({
            "kind": "headline_prob",
            "text": f"Live: {subject} stands at {cur_str}.",
            "metrics": {"current_prob": round(cur_p, 4), "current_pct": cur_str},
        })
    elif canonical_phase == "intermission":
        lines.append({
            "kind": "headline_prob",
            "text": f"Intermission: {subject} holds at {cur_str}.",
            "metrics": {"current_prob": round(cur_p, 4), "current_pct": cur_str},
        })
    elif canonical_phase == "delayed":
        lines.append({
            "kind": "headline_prob",
            "text": f"Delayed: last verified reading puts {subject} at {cur_str}.",
            "metrics": {"current_prob": round(cur_p, 4), "current_pct": cur_str},
        })

    # Optional grounded baseline delta.
    base_p = _valid_prob(baseline_prob)
    if base_p is not None:
        b_label = (baseline_label or "opening").strip()
        delta_pts = (cur_p - base_p) * 100.0
        base_str = format_probability_pct(base_p)
        if abs(delta_pts) >= min_delta_pts or base_str != cur_str:
            signed = format_signed_pts(delta_pts)
            lines.append({
                "kind": "baseline_delta",
                "text": f"Compared with {b_label} ({base_str}), {subject} moved {signed}.",
                "metrics": {
                    "baseline_prob": round(base_p, 4),
                    "baseline_pct": base_str,
                    "delta_pts": round(delta_pts, 1),
                    "baseline_label": b_label,
                },
            })
        else:
            lines.append({
                "kind": "baseline_flat",
                "text": f"Unchanged from {b_label} ({base_str}).",
                "metrics": {
                    "baseline_prob": round(base_p, 4),
                    "baseline_pct": base_str,
                    "delta_pts": round(delta_pts, 1),
                    "baseline_label": b_label,
                },
            })

    # Optional verified 1-hour swing (active phases only).
    swing = _finite_float(swing_1h_pts)
    if canonical_phase in ACTIVE_PHASES and swing is not None and abs(swing) >= min_delta_pts:
        signed_1h = format_signed_pts(swing)
        lines.append({
            "kind": "live_swing_1h",
            "text": f"Over the past hour, {subject} shifted {signed_1h}.",
            "metrics": {"swing_1h_pts": round(swing, 1)},
        })

    # Optional verified connected market shifts (observation only, no causal claim).
    for move in (connected_moves or ())[:2]:
        if not isinstance(move, Mapping):
            continue
        label = str(move.get("label") or "").strip()
        prob = _valid_prob(move.get("probability"))
        d1h = _finite_float(move.get("delta_1h_pts"))
        if not label or prob is None or d1h is None or abs(d1h) < min_delta_pts:
            continue
        m_pct = format_probability_pct(prob)
        m_signed = format_signed_pts(d1h)
        lines.append({
            "kind": "connected_move",
            "text": f"Related market {label}: {m_pct} ({m_signed} over 1h).",
            "metrics": {
                "label": label,
                "probability": round(prob, 4),
                "probability_pct": m_pct,
                "delta_1h_pts": round(d1h, 1),
            },
        })

    # Hard safety invariant: never return invented causal prose or an empty ready payload.
    safe_lines = [line for line in lines if not contains_causal_language(line["text"])]
    if not safe_lines:
        return _withheld("filtered_causal_language")
    return {
        "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
        "phase": canonical_phase,
        "phase_label": _PHASE_LABELS[canonical_phase],
        "status": "ready",
        "withheld_reason": None,
        "as_of": updated_ts.isoformat(),
        "source_label": source,
        "lines": safe_lines,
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

# Blend-is-the-product rule: never emit venue names in commentary metadata.
_GENERIC_SOURCE_LABELS: dict[str, str] = {
    "blend": "Combined probability",
    "opening": "Opening line",
    "settled": "Final result",
}


def resolve_event_story_phase(
    status: str | None,
    *,
    period: str | None = None,
    game_clock: str | None = None,
) -> str | None:
    """Resolve event detail status/period/clock into a canonical phase or ``None``."""
    raw_status = (status or "").strip().lower().replace("-", "_").replace(" ", "_")
    if raw_status in ("live", "in_progress", "in_play", "active"):
        period_l = (period or "").strip().lower()
        clock_l = (game_clock or "").strip().lower()
        if any(marker in period_l for marker in _INTERMISSION_MARKERS) or any(
            marker in clock_l for marker in _INTERMISSION_MARKERS
        ):
            return "intermission"
        return "in_play"
    return normalize_story_phase(raw_status)


def _verified_settled_outcome(payload: Mapping[str, Any]) -> tuple[bool, str | None, str | None]:
    """Return ``(verified, winner_label, margin_label)`` using ``resolve_settled_hero``.

    Never promotes an unconfirmed score (e.g. ``closed`` or missing ``completed_at``)
    or a payload whose ``hero_probability_source`` / ``hero_settled_result`` disagrees
    with ``resolve_settled_hero``.
    """
    from app.utils.settled_hero import SETTLED_HERO_SOURCE, resolve_settled_hero

    verified = resolve_settled_hero(
        status=payload.get("status"),
        home_score=payload.get("home_score"),
        away_score=payload.get("away_score"),
        completed_at=payload.get("completed_at"),
    )
    if verified is None:
        return False, None, None
    if (
        "hero_probability_source" in payload
        and payload.get("hero_probability_source") is not None
        and str(payload.get("hero_probability_source")).strip().lower() != SETTLED_HERO_SOURCE
    ):
        return False, None, None
    if (
        "hero_settled_result" in payload
        and payload.get("hero_settled_result") is not None
        and str(payload.get("hero_settled_result")).strip().lower() != verified.result
    ):
        return False, None, None

    home = str(payload.get("home_team") or "").strip() or None
    away = str(payload.get("away_team") or "").strip() or None
    if home is None or away is None:
        return False, None, None

    def _fmt_score(val: Any) -> str:
        num = float(val)
        return str(int(num)) if num.is_integer() else str(val)

    hs_lbl = _fmt_score(payload.get("home_score"))
    aws_lbl = _fmt_score(payload.get("away_score"))
    if verified.result == "home":
        return True, f"{home} wins", f"{hs_lbl}-{aws_lbl}"
    if verified.result == "away":
        return True, f"{away} wins", f"{aws_lbl}-{hs_lbl}"
    return True, "Final tie", f"{hs_lbl}-{aws_lbl}"


def build_event_story_stack(
    event_payload: Mapping[str, Any],
    *,
    now: datetime | None = None,
    max_modules: int = DEFAULT_MAX_MODULES,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Build ``(story_ranked_modules, story_commentary)`` from an event detail payload.

    Uses only fields already present on ``GET /api/events/{id}`` (zero extra DB
    queries, zero venue names, zero causal claims, backwards-compatible).
    """
    phase = resolve_event_story_phase(
        event_payload.get("status"),
        period=event_payload.get("period"),
        game_clock=event_payload.get("game_clock"),
    )
    home = str(event_payload.get("home_team") or "").strip()
    away = str(event_payload.get("away_team") or "").strip() or None
    current_odds = (
        event_payload.get("current_odds")
        if isinstance(event_payload.get("current_odds"), Mapping)
        else {}
    )
    opening_odds = (
        event_payload.get("opening_odds")
        if isinstance(event_payload.get("opening_odds"), Mapping)
        else {}
    )

    cur_p = _valid_prob(event_payload.get("hero_probability"))
    base_p = _valid_prob(opening_odds.get("home_probability"))
    hero_src = str(event_payload.get("hero_probability_source") or "").strip().lower()
    source_label = _GENERIC_SOURCE_LABELS.get(hero_src)

    pinned_block = event_payload.get("live_probability_pinned")
    is_pinned = isinstance(pinned_block, Mapping) and bool(pinned_block.get("pinned"))

    # Use the displayed blend's own observation clock (never borrow odds captured_at
    # when the hero is a blend or when hero_probability_observed_at is provided).
    if phase == "settled":
        quote_observed_at = event_payload.get("completed_at")
    elif hero_src == "blend" or "hero_probability_observed_at" in event_payload:
        quote_observed_at = event_payload.get("hero_probability_observed_at")
    else:
        quote_observed_at = current_odds.get("captured_at")

    settled_verified = False
    winner_label: str | None = None
    margin_label: str | None = None
    if phase == "settled":
        settled_verified, winner_label, margin_label = _verified_settled_outcome(event_payload)

    if phase == "settled" and not settled_verified:
        parsed_ts = _parse_utc(quote_observed_at)
        commentary = {
            "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
            "phase": "settled",
            "phase_label": _PHASE_LABELS["settled"],
            "status": "withheld",
            "withheld_reason": "unverified_result",
            "as_of": parsed_ts.isoformat() if parsed_ts is not None else None,
            "source_label": None,
            "lines": [],
        }
    elif phase in ACTIVE_PHASES and is_pinned:
        parsed_ts = _parse_utc(quote_observed_at)
        commentary = {
            "schema_version": STORY_COMMENTARY_SCHEMA_VERSION,
            "phase": phase,
            "phase_label": _PHASE_LABELS[phase],
            "status": "withheld",
            "withheld_reason": "pinned_quote",
            "as_of": parsed_ts.isoformat() if parsed_ts is not None else None,
            "source_label": source_label,
            "lines": [],
        }
    else:
        commentary = build_grounded_commentary(
            phase=phase,
            subject_label=home,
            opponent_label=away,
            current_prob=cur_p,
            baseline_prob=base_p,
            baseline_label="opening" if base_p is not None else None,
            source_label=source_label if phase != "settled" or settled_verified else None,
            observed_at=quote_observed_at,
            now=now,
            winner_label=winner_label,
            margin_label=margin_label,
        )

    fresh_quote = commentary["status"] == "ready"
    candidates: list[dict[str, Any]] = []

    if cur_p is not None or base_p is not None:
        candidates.append({
            "kind": "pre_game_outlook",
            "title": "Matchup Preview",
            "item_count": 1,
            "is_fresh": fresh_quote,
            "grounded": True,
            "reason": "opening_and_pregame_line",
        })

    if phase in ACTIVE_PHASES and cur_p is not None and base_p is not None:
        delta_pts = (cur_p - base_p) * 100.0
        if abs(delta_pts) >= DEFAULT_MIN_MEANINGFUL_DELTA_PTS:
            candidates.append({
                "kind": "live_swing",
                "title": "Biggest Swing",
                "item_count": 1,
                "signal_boost": min(20.0, abs(delta_pts) / 2.0),
                "is_fresh": fresh_quote,
                "grounded": True,
                "reason": "delta_from_opening",
            })

    if phase in ACTIVE_PHASES and cur_p is not None and 0.35 <= cur_p <= 0.65:
        candidates.append({
            "kind": "threshold_sweat",
            "title": "Close Finish Watch",
            "item_count": 1,
            "is_fresh": fresh_quote,
            "grounded": True,
            "reason": "competitive_win_range",
        })

    if event_payload.get("has_price_history") is True:
        candidates.append({
            "kind": "prop_spotlight",
            "title": "Key Markets",
            "item_count": 1,
            "is_fresh": True,
            "grounded": True,
            "reason": "price_history_available",
        })

    if event_payload.get("tournament_round") or event_payload.get("series_context"):
        candidates.append({
            "kind": "series_picture",
            "title": "Series Picture",
            "item_count": 1,
            "is_fresh": True,
            "grounded": True,
            "reason": "series_context_present",
        })

    if phase == "settled":
        candidates.append({
            "kind": "final_recap",
            "title": "Final Recap",
            "item_count": 1,
            "is_fresh": True,
            "grounded": settled_verified,
            "reason": "event_settled" if settled_verified else "unverified_result",
        })

    ranked = rank_hero_modules(phase, candidates, max_modules=max_modules)
    return ranked, commentary
