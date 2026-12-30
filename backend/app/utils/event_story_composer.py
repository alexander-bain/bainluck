"""Reusable phase-aware Story Composer & 1-hop Cross-Event Ripple builder (#16814).

Pure, deterministic, clock-injected module (zero DB, network, or model calls)
designed to be shared across team-sport event pages, live tournament pages, and
event hubs.

Contracts:
1. Phase resolution maps raw status/period/clock into one canonical phase:
   ``pre_event``, ``in_play``, ``intermission``, ``delayed``, or ``settled``.
2. Module ranking orders eligible story modules beneath the hero probability
   chart deterministically by phase and measured signal strength.
3. Prop phase expiry filters out already-decided props (``< 0.05`` or
   ``> 0.95``) while play is active, and hides unresolved open percentage props
   once an event is ``settled``.
4. 1-hop cross-event ripple pulls surface connected futures markets sharing
   ``same_division``, ``same_conference``, ``playoff_spot``, or ``title_path``
   edges — strictly gated on fresh timestamps on BOTH the game and the
   connected market, non-trivial 1-hour movement, preserved ``source_mark``
   provenance, and zero invented causal claims.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

from app.utils.source_mark import no_source_mark
from app.utils.static_divisions import (
    canonical_conference,
    canonical_division,
    lookup_division,
)

STORY_COMPOSER_SCHEMA_VERSION = 1

# Props outside (0.05, 0.95) are treated as already decided while play is active.
ACTIVE_PROP_MIN_PROB = 0.05
ACTIVE_PROP_MAX_PROB = 0.95

# Minimum 1-hour probability move (0.01 == 1.0 percentage point) to qualify as a
# non-trivial cross-event ripple.
DEFAULT_MIN_RIPPLE_MOVE_1H = 0.01

# Freshness ceilings (strictly withheld when timestamp missing or older).
DEFAULT_GAME_FRESH_MAX_AGE_HOURS = 2.0
DEFAULT_MARKET_FRESH_MAX_AGE_HOURS = 24.0

# Canonical module ranking priorities per phase (higher renders first).
_PHASE_MODULE_PRIORITIES: dict[str, dict[str, int]] = {
    "pre_event": {
        "series_picture": 90,
        "prop_spotlight": 80,
        "cross_event_ripple": 70,
        "threshold_sweat": 60,
        "live_swing": 30,
        "final_recap": 0,
    },
    "in_play": {
        "cross_event_ripple": 95,
        "live_swing": 90,
        "threshold_sweat": 85,
        "series_picture": 80,
        "prop_spotlight": 65,
        "final_recap": 0,
    },
    "intermission": {
        "cross_event_ripple": 95,
        "series_picture": 88,
        "threshold_sweat": 84,
        "live_swing": 80,
        "prop_spotlight": 72,
        "final_recap": 0,
    },
    "delayed": {
        "threshold_sweat": 85,
        "cross_event_ripple": 82,
        "series_picture": 78,
        "live_swing": 65,
        "prop_spotlight": 55,
        "final_recap": 0,
    },
    "settled": {
        "final_recap": 100,
        "cross_event_ripple": 85,
        "series_picture": 80,
        "live_swing": 0,
        "threshold_sweat": 0,
        "prop_spotlight": 0,
    },
}

_EDGE_PRIORITY: dict[str, int] = {
    "same_division": 40,
    "playoff_spot": 35,
    "same_conference": 25,
    "title_path": 20,
}

_EDGE_LABELS: dict[str, str] = {
    "same_division": "Division race",
    "playoff_spot": "Playoff race",
    "same_conference": "Conference race",
    "title_path": "Title path",
}

_PLAYOFF_MERGE_GROUPS = frozenset({
    "make_playoffs",
    "make_nfl_playoffs",
    "make_mlb_playoffs",
    "make_nhl_playoffs",
})

_INTERMISSION_MARKERS = (
    "halftime",
    "half time",
    "intermission",
    "end of",
    "end 1st",
    "end 2nd",
    "end 3rd",
    "end q",
    "int ",
)

_ACTIVE_PHASES = frozenset({"in_play", "intermission", "delayed"})
_SETTLED_STATUSES = frozenset({"completed", "final", "resolved", "closed", "settled"})
_VOIDED_OR_STOPPED_STATUSES = frozenset({
    "void", "voided", "canceled", "cancelled", "retired", "abandoned", "no_contest",
})
_DELAYED_STATUSES = frozenset({"delayed", "suspended", "postponed", "rain_delay", "weather_delay"})
_LIVE_STATUSES = frozenset({"live", "in_progress", "in-progress", "in_play", "in-play"})
_WITHHELD_SOURCE_STATES = frozenset({"withheld", "pinned", "stale", "unverified", "none"})


def _is_market_settled_or_voided(item: Mapping[str, Any]) -> bool:
    """True when a connected futures row is settled, graded, voided, or halted.

    Matches Story Composer Slice 3's verified-settlement boundary (#16814) so
    terminal/voided sibling markets never emit stale open 1-hour movement badges.
    """
    status = str(item.get("status") or "").strip().lower().replace("-", "_").replace(" ", "_")
    if status in _SETTLED_STATUSES or status in _VOIDED_OR_STOPPED_STATUSES or status in _DELAYED_STATUSES:
        return True
    if item.get("settled") is True or item.get("is_resolved") is True:
        return True
    sm = item.get("source_mark")
    if (
        isinstance(sm, Mapping)
        and str(sm.get("state") or "").strip().lower() == "none"
        and str(sm.get("reason") or "").strip().lower() == "result_unknown"
    ):
        return True
    return _is_graded_outcome(item)


def _is_price_withheld(item: Mapping[str, Any]) -> bool:
    """True when a connected futures quote is pinned or marked withheld (418-A)."""
    pinned_block = item.get("live_probability_pinned")
    if isinstance(pinned_block, Mapping) and bool(pinned_block.get("pinned")):
        return True
    sm = item.get("source_mark")
    if isinstance(sm, Mapping):
        if sm.get("withheld") is True:
            return True
        state = str(sm.get("state") or "").strip().lower()
        if state in _WITHHELD_SOURCE_STATES:
            return True
    return False


def _parse_iso_utc(raw: Any) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return raw if raw.tzinfo is not None else raw.replace(tzinfo=timezone.utc)
    text = str(raw).strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _safe_prob(raw: Any) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        return None
    return val


def _safe_delta(raw: Any) -> float | None:
    if isinstance(raw, bool) or raw is None:
        return None
    try:
        val = float(raw)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(val) or abs(val) > 1.0:
        return None
    return val


def _is_fresh(
    timestamp: Any,
    now: datetime,
    max_age_hours: float,
) -> bool:
    parsed = _parse_iso_utc(timestamp)
    if parsed is None:
        return False
    # Allow small clock skew (+5 min) without trusting far-future timestamps.
    if parsed > now + timedelta(minutes=5):
        return False
    return (now - parsed) <= timedelta(hours=max_age_hours)


def resolve_event_phase(
    status: str | None,
    *,
    period: str | None = None,
    game_clock: str | None = None,
) -> str:
    """Resolve raw event status/period/clock into one canonical story phase."""
    s = (status or "").strip().lower()
    if s in _SETTLED_STATUSES:
        return "settled"
    if s in _DELAYED_STATUSES:
        return "delayed"
    if s in _LIVE_STATUSES:
        combined = f"{period or ''} {game_clock or ''}".strip().lower()
        if any(marker in combined for marker in _INTERMISSION_MARKERS):
            return "intermission"
        if combined in {"ht", "half", "int"}:
            return "intermission"
        return "in_play"
    return "pre_event"


def _resolve_team_geo(
    sport_key: str | None,
    team_name: str | None,
    standings: Mapping[str, Any] | None = None,
) -> tuple[str | None, str | None]:
    """Return canonical ``(conference, division)`` from standings or static map."""
    conf = None
    div = None
    if isinstance(standings, Mapping):
        raw_conf = standings.get("conference")
        raw_div = standings.get("division")
        if isinstance(raw_conf, str) and raw_conf.strip():
            conf = canonical_conference(sport_key, raw_conf)
        if isinstance(raw_div, str) and raw_div.strip():
            div = canonical_division(sport_key, raw_div)
    if (conf is None or div is None) and sport_key and team_name:
        static_conf, static_div = lookup_division(sport_key, team_name)
        conf = conf or static_conf
        div = div or static_div
    return conf, div


def _classify_future_edge(
    future: Mapping[str, Any],
    *,
    shares_division: bool,
    shares_conference: bool,
) -> str | None:
    """Classify a single futures row into its strongest 1-hop relation edge."""
    mg = str(future.get("merge_group") or "").strip().lower()
    cat = str(future.get("display_category") or "").strip().lower()
    label = f"{future.get('clean_label') or ''} {future.get('market_name') or ''}".lower()

    is_division_market = mg.endswith("_division") or "division" in label
    is_playoff_market = (
        mg in _PLAYOFF_MERGE_GROUPS
        or mg.endswith(("_conf_playin", "_conf_1_seed"))
        or "make playoff" in label
        or "make the playoff" in label
        or "play-in" in label
        or "no. 1 seed" in label
        or "#1 seed" in label
    )
    is_conference_market = mg.endswith("_conf_champion") or cat == "conference" or "conference" in label
    is_title_market = (
        cat == "playoff_path"
        or "champion" in label
        or "world series" in label
        or "super bowl" in label
        or "stanley cup" in label
        or "nba finals" in label
        or "win the " in label
    )

    if is_division_market:
        return "same_division" if shares_division else "playoff_spot"
    if is_playoff_market:
        return "same_division" if shares_division else "playoff_spot"
    if is_conference_market:
        return "same_conference" if shares_conference else "playoff_spot"
    if is_title_market:
        return "same_division" if shares_division else (
            "same_conference" if shares_conference else "title_path"
        )
    return None


def filter_eligible_props(
    props: Sequence[Mapping[str, Any]],
    phase: str,
    *,
    now: datetime | None = None,
    min_prob: float = ACTIVE_PROP_MIN_PROB,
    max_prob: float = ACTIVE_PROP_MAX_PROB,
    max_age_hours: float = DEFAULT_MARKET_FRESH_MAX_AGE_HOURS,
) -> tuple[list[dict[str, Any]], int]:
    """Filter props by phase expiry.

    - Active phases (``in_play``, ``intermission``, ``delayed``): drop props
      already decided (``prob < 0.05`` or ``prob > 0.95``), unpriced, or stale.
    - ``settled``: hide unresolved open percentage props (keep only rows with
      ``settled is True``).
    - ``pre_event``: keep priced, fresh props inside ``[min_prob, max_prob]``.

    Returns ``(eligible_props, filtered_count)``.
    """
    clock = now if now is not None else datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)

    eligible: list[dict[str, Any]] = []
    filtered = 0
    for prop in props or ():
        if not isinstance(prop, Mapping):
            continue
        if phase == "settled":
            if prop.get("settled") is True:
                eligible.append(dict(prop))
            else:
                filtered += 1
            continue
        prob = _safe_prob(prop.get("probability"))
        if prob is None:
            filtered += 1
            continue
        if "last_updated" in prop and prop.get("last_updated") is not None:
            if not _is_fresh(prop.get("last_updated"), clock, max_age_hours):
                filtered += 1
                continue
        if phase in _ACTIVE_PHASES:
            if prob < min_prob or prob > max_prob:
                filtered += 1
                continue
        elif phase == "pre_event":
            if prob < min_prob or prob > max_prob:
                filtered += 1
                continue
        eligible.append(dict(prop))

    # Rank competitive props closest to 50/50 first, breaking ties deterministically.
    eligible.sort(
        key=lambda p: (
            abs((_safe_prob(p.get("probability")) or 0.5) - 0.5),
            -(abs(_safe_delta(p.get("movement_1h")) or 0.0)),
            str(p.get("market_id") or p.get("clean_label") or ""),
        )
    )
    return eligible, filtered


def build_cross_event_ripples(
    *,
    home_team: str,
    away_team: str,
    home_futures: Sequence[Mapping[str, Any]],
    away_futures: Sequence[Mapping[str, Any]],
    sport_key: str | None = None,
    phase: str = "in_play",
    home_standings: Mapping[str, Any] | None = None,
    away_standings: Mapping[str, Any] | None = None,
    game_last_updated: Any = None,
    now: datetime | None = None,
    min_movement_1h: float = DEFAULT_MIN_RIPPLE_MOVE_1H,
    game_max_age_hours: float = DEFAULT_GAME_FRESH_MAX_AGE_HOURS,
    market_max_age_hours: float = DEFAULT_MARKET_FRESH_MAX_AGE_HOURS,
    max_items: int = 6,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build 1-hop connected futures ripples meeting strict freshness & 1h-move gates.

    Preserves each candidate's ``source_mark`` (never inventing attribution),
    withholds stale or unpriced quotes on either the game or the connected
    market, and uses strictly descriptive copy with zero causal claims.
    """
    clock = now if now is not None else datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)

    home_conf, home_div = _resolve_team_geo(sport_key, home_team, home_standings)
    away_conf, away_div = _resolve_team_geo(sport_key, away_team, away_standings)

    shares_conference = bool(home_conf and away_conf and home_conf == away_conf)
    shares_division = bool(shares_conference and home_div and away_div and home_div == away_div)

    game_price_fresh = _is_fresh(game_last_updated, clock, game_max_age_hours)
    context: dict[str, Any] = {
        "edge_types": [],
        "shared_division": home_div if shares_division else None,
        "shared_conference": home_conf if shares_conference else None,
        "withheld_stale_count": 0,
        "withheld_unmoved_count": 0,
        "withheld_settled_count": 0,
        "game_price_fresh": game_price_fresh,
    }

    # Withhold all ripples if the game's own price is not demonstrably fresh.
    if not game_price_fresh:
        total_candidates = len(home_futures or ()) + len(away_futures or ())
        context["withheld_stale_count"] = total_candidates
        return [], context

    ripples: list[dict[str, Any]] = []
    seen_keys: set[tuple[Any, str]] = set()

    sides = (
        ("home", home_team, home_futures or ()),
        ("away", away_team, away_futures or ()),
    )
    for side, team_name, futures in sides:
        for item in futures:
            if not isinstance(item, Mapping):
                continue
            if _is_market_settled_or_voided(item):
                context["withheld_settled_count"] += 1
                continue
            if _is_price_withheld(item):
                context["withheld_stale_count"] += 1
                continue
            prob = _safe_prob(item.get("probability"))
            if prob is None:
                context["withheld_stale_count"] += 1
                continue
            if not _is_fresh(item.get("last_updated"), clock, market_max_age_hours):
                context["withheld_stale_count"] += 1
                continue
            edge_type = _classify_future_edge(
                item,
                shares_division=shares_division,
                shares_conference=shares_conference,
            )
            if edge_type is None:
                continue

            move_1h = _safe_delta(item.get("movement_1h"))
            if move_1h is None or abs(move_1h) < min_movement_1h:
                context["withheld_unmoved_count"] += 1
                continue

            market_id = item.get("market_id")
            dedup_key = (market_id, side)
            if dedup_key in seen_keys:
                continue
            seen_keys.add(dedup_key)

            raw_label = str(item.get("clean_label") or item.get("market_name") or "").strip()
            if not raw_label:
                continue

            source_mark = item.get("source_mark")
            if not isinstance(source_mark, Mapping):
                source_mark = no_source_mark("source_evidence_incomplete")
            else:
                source_mark = dict(source_mark)

            edge_label = _EDGE_LABELS[edge_type]
            if edge_type == "same_division" and shares_division and home_div:
                edge_label = f"{home_div} race"
            elif edge_type == "same_conference" and shares_conference and home_conf:
                edge_label = f"{home_conf} race"

            delta_pts = round(move_1h * 100.0, 1)
            ripples.append({
                "market_id": market_id,
                "outcome_id": item.get("outcome_id"),
                "side": side,
                "team_name": team_name,
                "team_logo": item.get("team_logo"),
                "edge_type": edge_type,
                "edge_label": edge_label,
                "label": raw_label,
                "market_name": str(item.get("market_name") or raw_label),
                "probability": prob,
                "delta_1h": move_1h,
                "delta_1h_points": delta_pts,
                "delta_window": "1h",
                "last_updated": item.get("last_updated"),
                "href": f"/futures/{market_id}" if market_id is not None else None,
                "source_mark": source_mark,
                "phase": phase,
                # Strictly descriptive label — never claims game-level causation.
                "attribution_note": "1-hour market movement",
                "_sort_score": (_EDGE_PRIORITY[edge_type], abs(delta_pts)),
            })

    ripples.sort(
        key=lambda r: (
            -r["_sort_score"][0],
            -r["_sort_score"][1],
            str(r["team_name"]),
            str(r["label"]),
        )
    )
    trimmed = ripples[: max(0, max_items)]
    for r in trimmed:
        r.pop("_sort_score", None)

    context["edge_types"] = sorted({r["edge_type"] for r in trimmed})
    return trimmed, context


def compose_event_story(
    *,
    status: str | None,
    home_team: str,
    away_team: str,
    home_futures: Sequence[Mapping[str, Any]] = (),
    away_futures: Sequence[Mapping[str, Any]] = (),
    props: Sequence[Mapping[str, Any]] = (),
    series_markets: Sequence[Mapping[str, Any]] = (),
    sport_key: str | None = None,
    period: str | None = None,
    game_clock: str | None = None,
    home_standings: Mapping[str, Any] | None = None,
    away_standings: Mapping[str, Any] | None = None,
    game_last_updated: Any = None,
    live_swing_points: float | None = None,
    surface: str = "team_event",
    now: datetime | None = None,
    min_movement_1h: float = DEFAULT_MIN_RIPPLE_MOVE_1H,
    game_max_age_hours: float = DEFAULT_GAME_FRESH_MAX_AGE_HOURS,
    market_max_age_hours: float = DEFAULT_MARKET_FRESH_MAX_AGE_HOURS,
) -> dict[str, Any]:
    """Compose deterministically ranked story modules and 1-hop ripples (#16814)."""
    phase = resolve_event_phase(status, period=period, game_clock=game_clock)
    priorities = _PHASE_MODULE_PRIORITIES[phase]

    eligible_props, filtered_prop_count = filter_eligible_props(
        props,
        phase,
        now=now,
    )
    ripples, ripple_context = build_cross_event_ripples(
        home_team=home_team,
        away_team=away_team,
        home_futures=home_futures,
        away_futures=away_futures,
        sport_key=sport_key,
        phase=phase,
        home_standings=home_standings,
        away_standings=away_standings,
        game_last_updated=game_last_updated,
        now=now,
        min_movement_1h=min_movement_1h,
        game_max_age_hours=game_max_age_hours,
        market_max_age_hours=market_max_age_hours,
    )

    candidates: list[dict[str, Any]] = []

    if ripples and priorities["cross_event_ripple"] > 0:
        candidates.append({
            "kind": "cross_event_ripple",
            "title": "Season Ripples",
            "score": priorities["cross_event_ripple"],
            "item_count": len(ripples),
            "reason": "fresh_1h_connected_movement",
        })

    if (
        live_swing_points is not None
        and math.isfinite(live_swing_points)
        and abs(live_swing_points) >= 5.0
        and priorities["live_swing"] > 0
    ):
        candidates.append({
            "kind": "live_swing",
            "title": "Biggest Swings",
            "score": priorities["live_swing"] + min(10.0, abs(live_swing_points) / 2.0),
            "item_count": 1,
            "reason": "non_trivial_live_swing",
        })

    if series_markets and priorities["series_picture"] > 0:
        candidates.append({
            "kind": "series_picture",
            "title": "Series Picture",
            "score": priorities["series_picture"],
            "item_count": len(series_markets),
            "reason": "active_series_context",
        })

    # Tight toss-up props (30%–70%) earn the threshold_sweat slot during live/delayed play.
    sweat_props = [
        p for p in eligible_props
        if 0.30 <= (_safe_prob(p.get("probability")) or -1.0) <= 0.70
    ]
    if sweat_props and priorities["threshold_sweat"] > 0:
        candidates.append({
            "kind": "threshold_sweat",
            "title": "On the Bubble",
            "score": priorities["threshold_sweat"],
            "item_count": len(sweat_props),
            "reason": "competitive_threshold_band",
        })

    if eligible_props and priorities["prop_spotlight"] > 0:
        candidates.append({
            "kind": "prop_spotlight",
            "title": "Key Props",
            "score": priorities["prop_spotlight"],
            "item_count": len(eligible_props),
            "reason": "phase_eligible_props",
        })

    if phase == "settled" and priorities["final_recap"] > 0:
        candidates.append({
            "kind": "final_recap",
            "title": "Final Recap",
            "score": priorities["final_recap"],
            "item_count": 1,
            "reason": "event_settled",
        })

    candidates.sort(key=lambda m: (-float(m["score"]), str(m["kind"])))
    modules = [
        {
            "kind": m["kind"],
            "title": m["title"],
            "rank": idx + 1,
            "score": round(float(m["score"]), 1),
            "item_count": m["item_count"],
            "reason": m["reason"],
        }
        for idx, m in enumerate(candidates)
    ]

    return {
        "schema_version": STORY_COMPOSER_SCHEMA_VERSION,
        "surface": surface,
        "phase": phase,
        "modules": modules,
        "filtered_prop_count": filtered_prop_count,
        "ripples": ripples,
        "ripple_context": ripple_context,
    }


def _row_field(row: Any, name: str, index: int) -> Any:
    """Read a named field from a SQLAlchemy Row/obj/dict with positional fallback."""
    if isinstance(row, Mapping):
        return row.get(name)
    val = getattr(row, name, None)
    if val is not None:
        return val
    if isinstance(row, Sequence) and not isinstance(row, (str, bytes)) and len(row) > index:
        return row[index]
    return None


def _is_cross_source_blend(entry: Mapping[str, Any]) -> bool:
    """True when ``entry['probability']`` blends multiple distinct venues."""
    sm = entry.get("source_mark")
    if not isinstance(sm, Mapping):
        return False
    return sm.get("state") == "blend" or len(sm.get("sources") or ()) > 1


def _is_graded_outcome(outcome: Any) -> bool:
    """True when a FuturesOutcome no longer needs an active quote in the field.

    ``is_winner`` defaults to ``False`` for unsettled rows on ``futures_outcomes``
    (see ``app.models.models.FuturesOutcome``), so only ``True`` or a non-empty,
    non-retracted ``resolution_source`` marks a graded leg.
    """
    from app.utils.settlement_display import RETRACTED_SOURCE

    if _row_field(outcome, "is_winner", 3) is True:
        return True
    res_src = _row_field(outcome, "resolution_source", 4)
    if isinstance(res_src, str) and res_src not in ("", RETRACTED_SOURCE):
        return True
    return False


def compute_comparable_1h_moves(
    candidates: Sequence[Mapping[str, Any]],
    *,
    market_by_id: Mapping[int, Any],
    outcomes_by_market: Mapping[int, Sequence[Any]],
    snapshot_rows: Sequence[Any],
    cutoff: datetime | None = None,
) -> dict[int, float]:
    """Compute ``now_prob - baseline_prob`` on ONE matching normalized basis.

    Uses ``app.utils.odds_math.devig_consensus`` — the exact aggregation
    ``app.tasks.futures`` stores in ``FuturesOutcome.current_probability`` — on
    the outcomes ACTUALLY PRESENT at each poll (with NO carry-forward before
    coverage verification), so vig-inclusive rows and coverage losses/recoveries
    (e.g. ``8->8->7``, ``8->7->8``, or ``7->7->8`` quotes) NEVER manufacture a
    fake 1-hour move (#16814 / #1844):

    - Only single-venue current entries are compared to that market's snapshot
      history; cross-source blended current entries are withheld.
    - Each market's full outcome field is required to verify completeness.
    - Snapshot rows are sorted deterministically by ``(captured_at, id,
      bookmaker, outcome_id)`` so reversing row/source order never alters the
      computed baseline or invents a fake move.
    - When post-cutoff snapshots (``captured_at > cutoff``) are present, the
      latest pre-cutoff poll and latest post-cutoff poll are compared using
      their ACTUAL per-poll ``(bookmaker, frozenset(outcome_ids))`` coverage
      sets (never backfilling dropped quotes from earlier polls). If coverage
      differs, the move is withheld.
    - When no post-cutoff snapshot is present, the latest pre-cutoff poll is
      compared to ``cand['probability']`` ONLY when every quoting book at that
      poll covers the full active field; any partial book causes the move to be
      withheld.
    - Incomplete polls, blank/missing bookmakers, or unmatchable inputs
      withhold the move rather than falling back to a raw snapshot.
    """
    from app.routes.playoffs import _ALREADY_PROBABILITY_SOURCES
    from app.utils.kalshi_empty_book import KALSHI_BOOKMAKER
    from app.utils.odds_math import devig_consensus

    eligible: list[tuple[int, int, float]] = []
    outcome_to_market: dict[int, int] = {}
    market_meta: dict[int, tuple[dict[int, str], set[int], set[int]]] = {}

    for cand in candidates:
        oid = cand.get("outcome_id")
        mid = cand.get("market_id")
        cur = cand.get("probability")
        if (
            not isinstance(oid, int)
            or isinstance(oid, bool)
            or not isinstance(mid, int)
            or isinstance(mid, bool)
            or cur is None
            or isinstance(cur, bool)
            or _is_cross_source_blend(cand)
        ):
            continue
        cur_f = float(cur)
        if not math.isfinite(cur_f):
            continue
        market_outcomes = outcomes_by_market.get(mid)
        if not market_outcomes:
            continue
        if mid not in market_meta:
            names: dict[int, str] = {}
            graded: set[int] = set()
            for o in market_outcomes:
                o_id = _row_field(o, "id", 0)
                if not isinstance(o_id, int) or isinstance(o_id, bool):
                    continue
                o_name = str(_row_field(o, "name", 2) or "")
                names[o_id] = o_name
                outcome_to_market[o_id] = mid
                if _is_graded_outcome(o):
                    graded.add(o_id)
            expected = set(names) - graded
            if not expected:
                continue
            market_meta[mid] = (names, graded, expected)
        if oid not in market_meta[mid][0]:
            continue
        eligible.append((mid, oid, cur_f))

    if not eligible or not snapshot_rows:
        return {}

    parsed_rows: list[tuple[datetime, int, int, str, int, float]] = []
    bad_times_by_market: dict[int, set[datetime]] = {}
    for row in snapshot_rows:
        snap_id = _row_field(row, "id", 0)
        o_id = _row_field(row, "outcome_id", 1)
        book = _row_field(row, "bookmaker", 2)
        prob = _row_field(row, "probability", 3)
        captured_at = _row_field(row, "captured_at", 4)
        yes_bid = _row_field(row, "yes_bid", 5)
        if (
            not isinstance(o_id, int)
            or isinstance(o_id, bool)
            or o_id not in outcome_to_market
        ):
            continue
        mid = outcome_to_market[o_id]
        ts = _parse_iso_utc(captured_at)
        if ts is None:
            continue
        book_key = str(book).strip().lower() if book is not None else ""
        if not book_key or prob is None or isinstance(prob, bool):
            bad_times_by_market.setdefault(mid, set()).add(ts)
            continue
        prob_f = float(prob)
        if not math.isfinite(prob_f) or prob_f < 0.0:
            bad_times_by_market.setdefault(mid, set()).add(ts)
            continue
        # Ruling 418-A: an open Kalshi snapshot with an explicit zero bid has no
        # comparable quote, so withhold the 1h move whenever either the baseline
        # or current poll carries one.
        if book_key == KALSHI_BOOKMAKER and yes_bid is not None:
            if isinstance(yes_bid, bool):
                bad_times_by_market.setdefault(mid, set()).add(ts)
                continue
            try:
                bid_f = float(yes_bid)
            except (TypeError, ValueError):
                bad_times_by_market.setdefault(mid, set()).add(ts)
                continue
            if not math.isfinite(bid_f) or bid_f == 0.0:
                bad_times_by_market.setdefault(mid, set()).add(ts)
                continue
        sid = int(snap_id) if isinstance(snap_id, int) and not isinstance(snap_id, bool) else 0
        parsed_rows.append((ts, sid, mid, book_key, o_id, prob_f))

    if not parsed_rows:
        return {}

    # Deterministic order independent of SQL return order or flipped source inserts.
    parsed_rows.sort(key=lambda item: (item[0], item[1], item[3], item[4]))

    raw_by_market: dict[int, dict[datetime, dict[str, dict[int, float]]]] = {}
    for ts, _sid, mid, book_key, o_id, prob_f in parsed_rows:
        raw_by_market.setdefault(mid, {}).setdefault(ts, {}).setdefault(book_key, {})[o_id] = prob_f

    def _coverage_sig(
        books: Mapping[str, Mapping[int, float]],
    ) -> frozenset[tuple[str, frozenset[int]]]:
        return frozenset(
            (bk, frozenset(col.keys())) for bk, col in books.items() if col
        )

    def _union_ids(books: Mapping[str, Mapping[int, float]]) -> set[int]:
        out: set[int] = set()
        for col in books.values():
            out.update(col.keys())
        return out

    def _consensus_for(
        books: Mapping[str, Mapping[int, float]],
    ) -> dict[int, float]:
        usable = {bk: col for bk, col in books.items() if col}
        if not usable:
            return {}
        return devig_consensus(
            usable,
            method="mean",
            already_normalized=_ALREADY_PROBABILITY_SOURCES,
        )

    baselines_by_market: dict[int, tuple[dict[int, float], dict[int, float] | None]] = {}
    for mid in {m for m, _o, _c in eligible}:
        raw_by_time = raw_by_market.get(mid)
        if not raw_by_time:
            continue
        _names, _graded, expected = market_meta[mid]
        bad_times = bad_times_by_market.get(mid, set())
        all_times = set(raw_by_time) | bad_times

        pre_times = sorted(
            (ts for ts in all_times if cutoff is None or ts <= cutoff),
            reverse=True,
        )
        post_times = sorted(
            (ts for ts in all_times if cutoff is not None and ts > cutoff),
            reverse=True,
        )
        if not pre_times:
            continue

        # Inspect the ACTUAL outcomes present at the latest pre-cutoff poll
        # (never carrying dropped quotes forward from earlier polls).
        base_ts = pre_times[0]
        if base_ts in bad_times or base_ts not in raw_by_time:
            continue
        base_books = raw_by_time[base_ts]
        if not (expected <= _union_ids(base_books)):
            continue

        if post_times:
            now_ts = post_times[0]
            if now_ts in bad_times or now_ts not in raw_by_time:
                continue
            now_books = raw_by_time[now_ts]
            if not (expected <= _union_ids(now_books)):
                continue
            # Require identical ACTUAL (bookmaker, outcome_set) coverage at both
            # polls so neither 8->8->7 drops nor 8->7->8 recoveries fabricate moves.
            if _coverage_sig(base_books) != _coverage_sig(now_books):
                continue
            base_point = _consensus_for(base_books)
            now_point = _consensus_for(now_books)
            if (
                base_point
                and now_point
                and expected <= base_point.keys()
                and expected <= now_point.keys()
            ):
                baselines_by_market[mid] = (base_point, now_point)
            continue

        # Without a post-cutoff snapshot we cannot verify whether current_probability
        # included a partial book, so require every quoting book at the baseline to
        # cover the full active field.
        all_books_complete = all(
            (bk in _ALREADY_PROBABILITY_SOURCES and bool(col)) or (expected <= col.keys())
            for bk, col in base_books.items()
            if col
        )
        if not all_books_complete:
            continue
        base_point = _consensus_for(base_books)
        if base_point and expected <= base_point.keys():
            baselines_by_market[mid] = (base_point, None)

    moves: dict[int, float] = {}
    for mid, oid, cur_f in eligible:
        entry = baselines_by_market.get(mid)
        if entry is None:
            continue
        base_point, now_point = entry
        if oid not in base_point:
            continue
        base_f = float(base_point[oid])
        target_f = float(now_point[oid]) if (now_point is not None and oid in now_point) else cur_f
        if math.isfinite(base_f) and math.isfinite(target_f):
            moves[oid] = target_f - base_f
    return moves
