"""Reusable ``window_events_closest`` producer kind and the ``roundup-closest-games-tonight`` definition (#6 in ``docs/containers/catalog-2026-11.md``).

PILLAR: DISCOVER / TRUTH · SHIP: a reusable ``window_events_closest`` producer
kind driven by a stored container definition (``membership: "time-boxed-tonight"``,
``kind: "roundup"``), with ``roundup-closest-games-tonight`` ("The closest games
tonight") as its first definition over the sports day (6 AM–6 AM ET, Alex rulings
B, C, D on NOW #11852).
"""

from __future__ import annotations

import importlib
import json
import math
import os
from dataclasses import dataclass
from datetime import datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

if TYPE_CHECKING:
    from app.utils.roundup_containers import RoundupMembers, RoundupRefusal

from app.utils.draw_priced_winner import sport_prices_a_draw
from app.utils.team_short_name import is_college_sport, school_label
from app.utils.container_presentation import MEMBER_EVENT, event_destination
from app.utils.field_band import _validate_narrative_copy
from app.utils.lopsided_group_guard import repair_lopsided_group
from app.utils.source_mark import no_source_mark
from app.utils.tonights_games import _is_eligible, _parse_dt


def _rc() -> Any:
    return importlib.import_module("app.utils.roundup_containers")

__all__ = [
    "CLOSEST_GAMES_TONIGHT_DEFINITION",
    "CLOSEST_GAMES_TONIGHT_DEFINITION_PATH",
    "CLOSEST_GAMES_TONIGHT_ID",
    "CLOSEST_GAMES_TONIGHT_PRODUCER",
    "CLOSEST_GAMES_TONIGHT_SLUG",
    "MAX_CLOSEST_LEADER_PROBABILITY",
    "PRODUCER_KIND_WINDOW_EVENTS_CLOSEST",
    "SPORTS_DAY_CUTOFF_HOUR_ET",
    "SPORTS_DAY_TZ",
    "build_window_events_closest_producer",
    "closest_games_tonight",
    "closest_games_tonight_enabled",
    "is_event_eligible_for_window",
    "load_container_definition",
    "produce_window_events_closest",
    "resolve_window",
    "select_closest_window_events",
    "sports_day_window",
]

PRODUCER_KIND_WINDOW_EVENTS_CLOSEST = "window_events_closest"
SPORTS_DAY_TZ = ZoneInfo("America/New_York")
SPORTS_DAY_CUTOFF_HOUR_ET = 6
MAX_CLOSEST_LEADER_PROBABILITY = 0.65

CLOSEST_GAMES_TONIGHT_SLUG = "roundup-closest-games-tonight"
CLOSEST_GAMES_TONIGHT_ID = "roundup:closest-games-tonight"
CLOSEST_GAMES_TONIGHT_DEFINITION_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "containers"
    / f"{CLOSEST_GAMES_TONIGHT_SLUG}.json"
)


def closest_games_tonight_enabled() -> bool:
    """One setting turns the closest-games-tonight card and container on or off together."""
    return os.getenv("CLOSEST_GAMES_TONIGHT_ENABLED", "true").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def sports_day_window(now: Optional[datetime] = None) -> tuple[datetime, datetime]:
    """Return ``(window_start_utc, window_end_utc)`` for the 6 AM–6 AM ET sports day (Alex ruling C)."""
    effective_now = (
        now
        if isinstance(now, datetime) and now.tzinfo is not None
        else (
            now.replace(tzinfo=timezone.utc)
            if isinstance(now, datetime)
            else datetime.now(timezone.utc)
        )
    )
    et_now = effective_now.astimezone(SPORTS_DAY_TZ)
    start_date = (
        (et_now - timedelta(days=1)).date()
        if et_now.hour < SPORTS_DAY_CUTOFF_HOUR_ET
        else et_now.date()
    )
    end_date = start_date + timedelta(days=1)
    start_et = datetime.combine(
        start_date, dt_time(SPORTS_DAY_CUTOFF_HOUR_ET, 0), tzinfo=SPORTS_DAY_TZ
    )
    end_et = datetime.combine(
        end_date, dt_time(SPORTS_DAY_CUTOFF_HOUR_ET, 0), tzinfo=SPORTS_DAY_TZ
    )
    return start_et.astimezone(timezone.utc), end_et.astimezone(timezone.utc)


def resolve_window(
    window_spec: Any,
    now: Optional[datetime] = None,
) -> tuple[datetime, datetime]:
    """Resolve a definition's ``rule.window`` specification into UTC ``(start, end)``."""
    if window_spec is None or window_spec == "sports-day":
        return sports_day_window(now)
    if isinstance(window_spec, Mapping):
        start = _parse_dt(window_spec.get("start"))
        end = _parse_dt(window_spec.get("end"))
        if start is not None and end is not None and end > start:
            return start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        raise ValueError(f"Invalid window mapping: {window_spec!r}")
    if isinstance(window_spec, str) and "/" in window_spec:
        left, right = [part.strip() for part in window_spec.split("/", 1)]
        start = _parse_dt(left)
        end = _parse_dt(right)
        if start is not None and end is not None and end > start:
            return start.astimezone(timezone.utc), end.astimezone(timezone.utc)
        raise ValueError(f"Invalid window range string: {window_spec!r}")
    raise ValueError(f"Unsupported window specification: {window_spec!r}")


def _matches_league_filter(sport_value: Any, league_filter: Optional[str]) -> bool:
    if not league_filter:
        return True
    sport_str = str(sport_value or "").strip().lower()
    target = str(league_filter).strip().lower()
    if not sport_str:
        return False
    if sport_str == target or sport_str.endswith(f"_{target}") or sport_str.startswith(f"{target}_"):
        return True
    return False


def _extract_event_or_card_sport_key(item: Any) -> str:
    if isinstance(item, Mapping):
        sport = item.get("sport")
        if isinstance(sport, Mapping):
            raw = sport.get("key") or sport.get("sport_key")
        else:
            raw = sport if isinstance(sport, str) else item.get("sport_key")
        return raw.strip() if isinstance(raw, str) else ""
    sport_obj = getattr(item, "sport", None)
    sport_obj_key = getattr(sport_obj, "key", None) if sport_obj is not None else None
    if isinstance(sport_obj_key, str) and sport_obj_key.strip():
        return sport_obj_key.strip()
    raw = getattr(item, "sport_key", None)
    return raw.strip() if isinstance(raw, str) else ""


def _prices_a_draw(item: Any) -> bool:
    """Ruling 758: C: two-outcome games only; draw-priced sports and 3-way markets stay out."""
    sport_key = _extract_event_or_card_sport_key(item)
    if sport_key and sport_prices_a_draw(sport_key):
        return True
    if isinstance(item, Mapping):
        draw_prob = item.get("draw_probability")
        current_odds = item.get("current_odds")
        if draw_prob is None and isinstance(current_odds, Mapping):
            draw_prob = current_odds.get("draw_probability")
        outcome_count = item.get("outcome_count")
        winner_draw = item.get("winner_market_prices_a_draw")
    else:
        draw_prob = getattr(item, "draw_probability", None)
        outcome_count = getattr(item, "outcome_count", None)
        winner_draw = getattr(item, "winner_market_prices_a_draw", None)
    if isinstance(winner_draw, bool) and winner_draw:
        return True
    if (
        isinstance(draw_prob, (int, float))
        and not isinstance(draw_prob, bool)
        and math.isfinite(float(draw_prob))
    ):
        return True
    if (
        isinstance(outcome_count, int)
        and not isinstance(outcome_count, bool)
        and outcome_count != 2
    ):
        return True
    return False


def is_event_eligible_for_window(
    card: Mapping[str, Any],
    now: datetime,
    window_start: datetime,
    window_end: datetime,
    *,
    league: Optional[str] = None,
) -> bool:
    """Whether a two-outcome event card is eligible for the window under ``tonights_games._is_eligible``."""
    if not isinstance(card, Mapping):
        return False
    if _prices_a_draw(card):
        return False
    if not _matches_league_filter(card.get("sport"), league):
        return False

    status = str(card.get("status") or "").strip().lower()
    commence = _parse_dt(card.get("commence_time"))
    if commence is None:
        return False

    if status == "live":
        # A live game belongs to the window if it kicked off before window_end
        # and not before the sports-day's live carry-in slack (6h before window_start).
        if commence >= window_end or commence < (window_start - timedelta(hours=6)):
            return False
    else:
        if commence < window_start or commence >= window_end:
            return False

    remaining_seconds = max(0.0, (window_end - now).total_seconds())
    # Subtract a tiny epsilon so a game at window_end is excluded by `< window_end`
    # above while every game inside `[max(now, window_start), window_end)` is admitted.
    remaining_hours = max(1, int(math.ceil(remaining_seconds / 3600.0)))
    return _is_eligible(
        {"type": "event", "data": dict(card)},
        now,
        soon_window_hours=remaining_hours,
    )


def _team_short_label(team_data: Any, fallback_name: Any, sport: Any = None) -> str:
    label = ""
    if isinstance(team_data, Mapping):
        for key in ("short_name", "display_name", "name"):
            val = team_data.get(key)
            if isinstance(val, str) and val.strip():
                label = val.strip()
                break
    label = label or str(fallback_name or "").strip()
    if label and is_college_sport(str(sport or "")):
        # 194-A: a college row prints the school ("Iona at UMBC"), never the
        # mascot. Pro rows are unchanged.
        location = team_data.get("location") if isinstance(team_data, Mapping) else None
        return school_label(label, location if isinstance(location, str) else None) or label
    return label


def _extract_blended_leader(
    card: Mapping[str, Any],
) -> Optional[tuple[float, str, str, Optional[str], dict[str, Any]]]:
    """Extract the leader, row label, observation and source mark from the card's hero.

    Reads ONLY ``hero_probability`` and ``hero_probability_away`` — the fields
    produced by ``resolve_hero`` in ``_format_event_with_aggregated_odds`` and
    ``get_event`` (`app/routes/events.py`). Accepts ONLY
    ``hero_probability_source == "blend"`` and refuses everything else
    (``opening``, ``final_unresolved``, ``settled``, absent). Reads the row's
    ``observed_at`` from ``hero_probability_observed_at``, never from
    ``current_odds.captured_at``. Credits the hero side that supplies the exact
    row probability even when both sides round to the same percentage.
    """
    if card.get("hero_probability_source") != "blend":
        return None
    home_prob = card.get("hero_probability")
    away_prob = card.get("hero_probability_away")
    if home_prob is None or away_prob is None:
        return None
    try:
        hp = float(home_prob)
        ap = float(away_prob)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(hp) and math.isfinite(ap)):
        return None
    if not (0.0 < hp < 1.0 and 0.0 < ap < 1.0):
        return None

    home_name = card.get("home_team") or card.get("home_team_name")
    away_name = card.get("away_team") or card.get("away_team_name")
    if not (isinstance(home_name, str) and home_name.strip() and isinstance(away_name, str) and away_name.strip()):
        return None

    from app.utils.graded_card import rendered_percent

    sport = card.get("sport")
    home_label = _team_short_label(card.get("home_team_data"), home_name, sport)
    away_label = _team_short_label(card.get("away_team_data"), away_name, sport)
    home_pct = rendered_percent(hp)
    away_pct = rendered_percent(ap)
    tied = home_pct is not None and away_pct is not None and home_pct == away_pct
    home_leads = hp >= ap
    leader_prob = hp if home_leads else ap
    leader_label = home_label if home_leads else away_label
    if tied:
        leader_label = f"{away_label} and {home_label}"
        row_label = f"{away_label} at {home_label}"
    else:
        row_label = f"{away_label} at {home_label}: {leader_label}"

    mark = card.get("source_mark" if home_leads else "away_source_mark")
    if not isinstance(mark, dict) or not mark:
        mark = no_source_mark("source_evidence_incomplete")
    observed_at = card.get("hero_probability_observed_at")
    observed_str = str(observed_at) if isinstance(observed_at, str) and observed_at.strip() else None
    return leader_prob, leader_label, row_label, observed_str, mark


@dataclass(frozen=True)
class _CandidateGame:
    event_id: int
    commence_iso: str
    leader_prob: float
    row_label: str
    observed_at: Optional[str]
    source_mark: dict[str, Any]
    card: dict[str, Any]


_LEAGUE_LABELS: dict[str, str] = {
    "basketball_nba": "NBA",
    "icehockey_nhl": "NHL",
    "americanfootball_nfl": "NFL",
    "baseball_mlb": "MLB",
    "basketball_ncaab": "NCAAB",
    "basketball_wncaab": "WNCAAB",
    "basketball_wnba": "WNBA",
    "americanfootball_ncaaf": "NCAAF",
    "soccer_epl": "Premier League",
    "soccer_uefa_champs_league": "Champions League",
    "soccer_usa_mls": "MLS",
    "soccer_spain_la_liga": "La Liga",
    "soccer_germany_bundesliga": "Bundesliga",
    "soccer_italy_serie_a": "Serie A",
    "soccer_france_ligue_one": "Ligue 1",
    "mma_mixed_martial_arts": "MMA",
}


def _candidate_sport_key(candidate: _CandidateGame) -> str:
    return str(candidate.card.get("sport") or candidate.card.get("sport_key") or "").strip().lower()


def _league_display_label(sport_key: Optional[str]) -> Optional[str]:
    clean = str(sport_key or "").strip().lower()
    return _LEAGUE_LABELS.get(clean) if clean else None


def _repair_lopsided_league_group(
    candidates: list[_CandidateGame],
    *,
    fallback_pool: list[_CandidateGame] | tuple[_CandidateGame, ...] = (),
    target_count: Optional[int] = None,
) -> tuple[list[_CandidateGame], Optional[str]]:
    """Call 217: when more than half (not all) share one league, keep that league and refill."""
    if len(candidates) < 3:
        return list(candidates), None
    from collections import Counter

    counts = Counter(_candidate_sport_key(c) for c in candidates)
    top_sport, top_count = counts.most_common(1)[0]
    if not top_sport or not (top_count * 2 > len(candidates) and top_count < len(candidates)):
        return list(candidates), None

    kept = [c for c in candidates if _candidate_sport_key(c) == top_sport]
    if target_count is not None and len(kept) < target_count:
        seen_ids = {c.event_id for c in kept}
        for c in fallback_pool:
            if c.event_id in seen_ids:
                continue
            if _candidate_sport_key(c) == top_sport:
                kept.append(c)
                seen_ids.add(c.event_id)
                if len(kept) >= target_count:
                    break
    return kept, top_sport


def _drop_singleton_league_outlier(
    candidates: list[_CandidateGame],
    *,
    fallback_pool: list[_CandidateGame] | tuple[_CandidateGame, ...] = (),
    target_count: Optional[int] = None,
) -> list[_CandidateGame]:
    kept, _ = _repair_lopsided_league_group(
        candidates,
        fallback_pool=fallback_pool,
        target_count=target_count,
    )
    return kept


def select_closest_window_events(
    event_cards: Sequence[Mapping[str, Any]],
    *,
    now: datetime,
    window_start: datetime,
    window_end: datetime,
    count: int = 4,
    minimum: int = 4,
    league: Optional[str] = None,
    footer_template: str = "The 4 closest of {n} games tonight",
    extra_eligible_count: int = 0,
    extra_window_eligible_count: Optional[int] = None,
    extra_window_eligible_by_league: Optional[Mapping[str, int]] = None,
    max_leader_probability: Optional[float] = MAX_CLOSEST_LEADER_PROBABILITY,
) -> RoundupMembers | RoundupRefusal:
    """Pure selector for ``window_events_closest``.

    Filters ``event_cards`` to two-outcome games (Ruling 758: C, excluding
    draw-priced sports and three-outcome cards) in ``[window_start, window_end)``
    passing ``tonights_games._is_eligible`` and carrying a two-sided blended win
    probability at or below ``max_leader_probability`` (65%). Requires at
    least ``minimum`` close games (refusing with ``RoundupRefusal``
    otherwise), selects the ``count`` games with the lowest blended leader
    probability, orders them closest first, and formats ``{n}`` in the footer
    with all otherwise-eligible two-outcome games in the window.
    """
    if footer_template:
        _validate_narrative_copy(footer_template)
    required = max(1, int(minimum), int(count))
    eligible: list[_CandidateGame] = []
    window_eligible_count = 0
    window_eligible_by_league: dict[str, int] = {}
    seen_ids: set[int] = set()

    for raw_card in event_cards:
        if not isinstance(raw_card, Mapping):
            continue
        raw_id = raw_card.get("id")
        if not isinstance(raw_id, int) or isinstance(raw_id, bool) or raw_id <= 0:
            continue
        if raw_id in seen_ids:
            continue
        if not is_event_eligible_for_window(
            raw_card, now, window_start, window_end, league=league
        ):
            continue
        leader = _extract_blended_leader(raw_card)
        if leader is None:
            continue
        seen_ids.add(raw_id)
        # Count every otherwise-eligible game in the window for '{n}' before
        # applying the 65% closeness cutoff used for minimum-4 and row selection.
        window_eligible_count += 1
        card_sport_key = str(
            raw_card.get("sport") or raw_card.get("sport_key") or ""
        ).strip().lower()
        if card_sport_key:
            window_eligible_by_league[card_sport_key] = (
                window_eligible_by_league.get(card_sport_key, 0) + 1
            )
        leader_prob, _leader_label, row_label, observed_at, source_mark = leader
        if (
            max_leader_probability is not None
            and leader_prob > float(max_leader_probability) + 1e-9
        ):
            continue

        card_dict = dict(raw_card)
        if "home_team" not in card_dict and card_dict.get("home_team_name"):
            card_dict["home_team"] = card_dict["home_team_name"]
        if "away_team" not in card_dict and card_dict.get("away_team_name"):
            card_dict["away_team"] = card_dict["away_team_name"]

        commence_dt = _parse_dt(card_dict.get("commence_time"))
        commence_iso = (
            commence_dt.astimezone(timezone.utc).isoformat()
            if commence_dt is not None
            else str(card_dict.get("commence_time") or "")
        )
        eligible.append(
            _CandidateGame(
                event_id=int(raw_id),
                commence_iso=commence_iso,
                leader_prob=leader_prob,
                row_label=row_label,
                observed_at=observed_at,
                source_mark=source_mark,
                card=card_dict,
            )
        )

    total_eligible = len(eligible) + max(0, int(extra_eligible_count))
    if total_eligible < required:
        return _rc().RoundupRefusal(
            (("window", f"eligible_{total_eligible}_below_minimum_{required}"),)
        )

    ranked = sorted(
        eligible,
        key=lambda g: (g.leader_prob, g.commence_iso, g.event_id),
    )
    repaired, repaired_hit = repair_lopsided_group(
        ranked[: int(count)],
        fallback_pool=ranked[int(count) :],
        traits=("league",),
        min_members=2,
        target_count=int(count),
        id_fn=lambda g: g.event_id,
    )
    if repaired is None:
        assert repaired_hit is not None
        return _rc().RoundupRefusal(
            (("window", f"lopsided_{repaired_hit.trait}_{repaired_hit.key}"),)
        )
    closest = repaired
    repaired_league: Optional[str] = (
        repaired_hit.key
        if repaired_hit is not None and repaired_hit.trait == "league"
        else None
    )
    repaired_team_label: Optional[str] = (
        repaired_hit.display_name
        if repaired_hit is not None and repaired_hit.trait == "team"
        else None
    )
    if repaired_league is not None and not (league and str(league).strip()):
        repaired_label = _league_display_label(repaired_league)
        if repaired_label is None:
            return _rc().RoundupRefusal(
                (("window", f"lopsided_unlabeled_league_{repaired_league}"),)
            )
    else:
        repaired_label = None
    shown = sorted(
        closest,
        key=lambda g: (g.leader_prob, g.commence_iso, g.event_id),
    )

    members = [
        {
            "type": MEMBER_EVENT,
            "id": g.event_id,
            "destination": event_destination(g.event_id),
            "card": g.card,
            "event_id": g.event_id,
        }
        for g in shown
    ]
    rows = [
        {
            "event_id": g.event_id,
            "label": g.row_label,
            "probability": g.leader_prob,
            "observed_at": g.observed_at,
            "source_mark": g.source_mark,
        }
        for g in shown
    ]
    if repaired_label is not None and repaired_league is not None:
        extra_for_league = (
            max(0, int(extra_window_eligible_by_league.get(repaired_league, 0)))
            if extra_window_eligible_by_league
            else 0
        )
        league_eligible = (
            window_eligible_by_league.get(repaired_league, 0) + extra_for_league
        )
        title = f"The closest {repaired_label} games tonight"
        section_title = f"The {len(shown)} closest {repaired_label} games"
        if league_eligible > len(shown):
            footer = f"The {len(shown)} closest of {league_eligible} {repaired_label} games tonight"
        else:
            footer = f"The {len(shown)} closest {repaired_label} games tonight"
        return _rc().RoundupMembers(
            members=members,
            rows=rows,
            footer=footer,
            title=title,
            sections=(
                {
                    "class": "title",
                    "title": section_title,
                    "layout": "field",
                    "members": members,
                },
            ),
        )
    if repaired_team_label is not None:
        title = f"Closest {repaired_team_label} games"
        section_title = f"The {len(shown)} closest {repaired_team_label} games"
        footer = f"The {len(shown)} closest {repaired_team_label} games tonight"
        return _rc().RoundupMembers(
            members=members,
            rows=rows,
            footer=footer,
            title=title,
            sections=(
                {
                    "class": "title",
                    "title": section_title,
                    "layout": "field",
                    "members": members,
                },
            ),
        )

    extra_window = (
        max(0, int(extra_window_eligible_count))
        if extra_window_eligible_count is not None
        else max(0, int(extra_eligible_count))
    )
    total_window_eligible = window_eligible_count + extra_window
    footer = (
        footer_template.replace("{n}", str(total_window_eligible))
        if footer_template
        else ""
    )
    if len(shown) != int(count) and footer.startswith(f"The {int(count)} "):
        footer = f"The {len(shown)} " + footer[len(f"The {int(count)} ") :]
    return _rc().RoundupMembers(members=members, rows=rows, footer=footer)


CardLoader = Callable[
    [Any, datetime, datetime], Awaitable[Sequence[Mapping[str, Any]]]
]


def _precheck_event_window_eligibility(
    ev: Any,
    *,
    effective_now: datetime,
    window_start: datetime,
    window_end: datetime,
    league: Optional[str],
    team_lookup: Any,
) -> Optional[tuple[str, str]]:
    """Cheap pre-hydration check mirroring ``is_event_eligible_for_window``.

    Returns ``(sport_key, commence_iso)`` when eligible, or ``None`` when
    ineligible before hitting ``OddsSnapshot`` hydration (#11259).
    """
    from app.routes.events import _team_for_event
    from app.utils.league_classification import get_league_class, is_not_promoted_league

    sport_key = _extract_event_or_card_sport_key(ev)
    if _prices_a_draw(ev):
        return None
    if sport_key:
        if not _matches_league_filter(sport_key, league):
            return None
        if get_league_class(sport_key) == "pro_minor":
            return None
        # Ruling 645 (#14727), as in `tonights_games._is_eligible`.
        if is_not_promoted_league(sport_key):
            return None
    elif league:
        return None

    status = str(getattr(ev, "status", None) or "").strip().lower()
    commence = _parse_dt(getattr(ev, "commence_time", None))
    if commence is None:
        return None

    if status == "live":
        if commence >= window_end or commence < (window_start - timedelta(hours=6)):
            return None
        if (
            getattr(ev, "home_score", None) is None
            and getattr(ev, "away_score", None) is None
        ):
            return None
    elif status in {"scheduled", "upcoming", "pre", ""}:
        if commence < effective_now or commence >= window_end:
            return None
    else:
        return None

    home_name = (getattr(ev, "home_team_name", None) or "").strip()
    away_name = (getattr(ev, "away_team_name", None) or "").strip()
    if not home_name or not away_name:
        return None
    if team_lookup is not None:
        home_team = _team_for_event(
            team_lookup,
            home_name,
            sport_key or None,
            team_id=getattr(ev, "home_team_id", None),
        )
        away_team = _team_for_event(
            team_lookup,
            away_name,
            sport_key or None,
            team_id=getattr(ev, "away_team_id", None),
        )
        if not (
            home_team
            and getattr(home_team, "logo_url_small", None)
            and away_team
            and getattr(away_team, "logo_url_small", None)
        ):
            return None

    return sport_key, commence.astimezone(timezone.utc).isoformat()


async def _hydrate_ordered_cards(
    db: Any,
    ids_to_hydrate: list[int],
    events_by_id: Mapping[int, Any],
    folded_map: Mapping[int, Any],
) -> tuple[Optional[list[dict[str, Any]]], Optional[Any]]:
    from app.routes.containers import _hydrate_event_cards
    from app.utils.aggregation import newest_source_reading_time
    from app.utils.proven_duplicates import FoldedBlendView

    if not ids_to_hydrate:
        return [], None
    cards_by_id, _failed = await _hydrate_event_cards(db, ids_to_hydrate)
    if _failed:
        return None, _rc().RoundupRefusal((("window", f"hydrate_failed_{len(_failed)}"),))
    ordered_cards: list[dict[str, Any]] = []
    for i in ids_to_hydrate:
        if i not in cards_by_id:
            continue
        card = dict(cards_by_id[i])
        if (
            "hero_probability_observed_at" not in card
            and card.get("hero_probability_source") == "blend"
            and i in events_by_id
        ):
            ev = events_by_id[i]
            folded = folded_map.get(i)
            blend_view = (
                FoldedBlendView(ev, folded.win_probability_sources)
                if folded is not None and folded.win_probability_sources is not None
                else ev
            )
            observed_at = newest_source_reading_time(
                blend_view, require_complete=True
            )
            card["hero_probability_observed_at"] = (
                observed_at.isoformat() if observed_at is not None else None
            )
        ordered_cards.append(card)
    return ordered_cards, None


async def produce_window_events_closest(
    definition: Mapping[str, Any],
    db: Any,
    *,
    now: Optional[datetime] = None,
    load_cards: Optional[CardLoader] = None,
) -> Any:
    """Execute a ``window_events_closest`` container definition against ``db``."""
    effective_now = (
        now
        if isinstance(now, datetime) and now.tzinfo is not None
        else (
            now.replace(tzinfo=timezone.utc)
            if isinstance(now, datetime)
            else datetime.now(timezone.utc)
        )
    )
    rule = definition.get("rule") if isinstance(definition.get("rule"), Mapping) else {}
    try:
        window_start, window_end = resolve_window(rule.get("window"), effective_now)
    except ValueError as err:
        return _rc().RoundupRefusal((("window", str(err)),))

    count = int(rule.get("count", 4))
    minimum = int(rule.get("minimum", count))
    league = rule.get("league")
    max_leader_prob_raw = rule.get("max_leader_probability")
    max_leader_probability = (
        float(max_leader_prob_raw)
        if max_leader_prob_raw is not None
        else MAX_CLOSEST_LEADER_PROBABILITY
    )
    footer_template = str(definition.get("footer") or "")
    extra_eligible_count = 0
    extra_window_eligible_count: Optional[int] = None
    extra_window_eligible_by_league: Optional[dict[str, int]] = None

    if load_cards is not None:
        ordered_cards = list(await load_cards(db, window_start, window_end))
    else:
        from sqlalchemy import and_, or_, select
        from sqlalchemy.orm import joinedload
        from app.models import Event
        from app.routes.events import _build_team_lookup
        from app.utils.hero_probability import resolve_hero
        from app.utils.proven_duplicates import (
            FoldedBlendView,
            folded_card_numbers_batch,
        )

        if not hasattr(db, "execute") or not callable(db.execute):
            return _rc().RoundupRefusal((("window", "unsupported_session"),))
        res = await db.execute(
            select(Event)
            .options(joinedload(Event.sport))
            .where(
                Event.status.notin_(
                    (
                        "completed",
                        "closed",
                        "final",
                        "finished",
                        "suspended",
                        "postponed",
                        "cancelled",
                        "canceled",
                    )
                ),
                or_(
                    and_(
                        Event.commence_time >= window_start,
                        Event.commence_time < window_end,
                    ),
                    and_(
                        Event.status == "live",
                        Event.commence_time >= (window_start - timedelta(hours=6)),
                        Event.commence_time < window_end,
                    ),
                ),
            )
            .order_by(Event.commence_time, Event.id)
        )
        raw_rows = res.scalars().all() if hasattr(res, "scalars") else []
        events_by_id: dict[int, Any] = {}
        candidate_ids: list[int] = []
        for row in raw_rows:
            if isinstance(row, int) and not isinstance(row, bool) and row > 0:
                candidate_ids.append(row)
            else:
                ev_id = getattr(row, "id", None)
                if isinstance(ev_id, int) and not isinstance(ev_id, bool) and ev_id > 0:
                    candidate_ids.append(ev_id)
                    events_by_id[ev_id] = row
        required = max(1, minimum, count)
        if len(candidate_ids) < required:
            return _rc().RoundupRefusal(
                (("window", f"candidates_{len(candidate_ids)}_below_minimum_{required}"),)
            )

        folded_map: dict[int, Any] = {}
        ids_to_hydrate = list(candidate_ids)
        backup_non_draw_ids: list[int] = []

        if events_by_id:
            team_lookup = None
            all_names = sorted(
                {
                    name
                    for ev in events_by_id.values()
                    for name in (
                        getattr(ev, "home_team_name", None),
                        getattr(ev, "away_team_name", None),
                    )
                    if name
                }
            )
            if all_names:
                try:
                    team_lookup = await _build_team_lookup(db, all_names)
                except Exception:  # noqa: BLE001 — fail open when fake DB omits Team
                    team_lookup = None

            pre_eligible: list[tuple[int, Any, str, str]] = []
            for ev_id in candidate_ids:
                ev = events_by_id.get(ev_id)
                if ev is None:
                    continue
                checked = _precheck_event_window_eligibility(
                    ev,
                    effective_now=effective_now,
                    window_start=window_start,
                    window_end=window_end,
                    league=league,
                    team_lookup=team_lookup,
                )
                if checked is not None:
                    pre_eligible.append((ev_id, ev, checked[0], checked[1]))

            if len(pre_eligible) < required:
                return _rc().RoundupRefusal(
                    (("window", f"eligible_{len(pre_eligible)}_below_minimum_{required}"),)
                )

            folded_map = await folded_card_numbers_batch(
                db, [ev for _id, ev, _sk, _ci in pre_eligible]
            )
            ranked_eligible: list[tuple[float, str, int]] = []
            total_blended_eligible = 0
            skipped_above_cap_by_league: dict[str, int] = {}
            sport_key_by_id: dict[int, str] = {}
            for ev_id, ev, sport_key, commence_iso in pre_eligible:
                folded = folded_map.get(ev_id)
                blend_view = (
                    FoldedBlendView(
                        ev, folded.win_probability_sources, opening=folded.opening
                    )
                    if folded is not None and folded.win_probability_sources is not None
                    else ev
                )
                hero = resolve_hero(blend_view)
                if hero is None or hero.source != "blend":
                    continue
                hp = float(hero.home_probability)
                ap = float(hero.away_probability)
                if not (
                    math.isfinite(hp)
                    and math.isfinite(ap)
                    and 0.0 < hp < 1.0
                    and 0.0 < ap < 1.0
                ):
                    continue
                total_blended_eligible += 1
                norm_sk = str(sport_key or "").strip().lower()
                if norm_sk:
                    sport_key_by_id[ev_id] = norm_sk
                leader_prob = max(hp, ap)
                if leader_prob > max_leader_probability + 1e-9:
                    if norm_sk:
                        skipped_above_cap_by_league[norm_sk] = (
                            skipped_above_cap_by_league.get(norm_sk, 0) + 1
                        )
                    continue
                ranked_eligible.append((leader_prob, commence_iso, ev_id))

            if len(ranked_eligible) < required:
                return _rc().RoundupRefusal(
                    (
                        (
                            "window",
                            f"eligible_{len(ranked_eligible)}_below_minimum_{required}",
                        ),
                    )
                )

            ranked_eligible.sort()
            shortlist_cap = max(count * 3, 12)
            shortlisted_ids = [
                ev_id for _p, _ci, ev_id in ranked_eligible[:shortlist_cap]
            ]
            backup_non_draw_ids = [
                ev_id for _p, _ci, ev_id in ranked_eligible[shortlist_cap:]
            ]
            selected_set = set(shortlisted_ids)
            ids_to_hydrate = [
                ev_id for ev_id in candidate_ids if ev_id in selected_set
            ]
            skipped_above_cap = max(
                0, total_blended_eligible - len(ranked_eligible)
            )
            extra_eligible_count = len(backup_non_draw_ids)
            extra_window_eligible_count = len(backup_non_draw_ids) + skipped_above_cap
            extra_window_eligible_by_league = dict(skipped_above_cap_by_league)
            for ev_id in backup_non_draw_ids:
                sk = sport_key_by_id.get(ev_id)
                if sk:
                    extra_window_eligible_by_league[sk] = (
                        extra_window_eligible_by_league.get(sk, 0) + 1
                    )

        ordered_cards, refusal = await _hydrate_ordered_cards(
            db, ids_to_hydrate, events_by_id, folded_map
        )
        if refusal is not None:
            return refusal
        ordered_cards = ordered_cards or []
        if backup_non_draw_ids:
            survived = sum(
                1
                for card in ordered_cards
                if is_event_eligible_for_window(
                    card, effective_now, window_start, window_end, league=league
                )
                and _extract_blended_leader(card) is not None
            )
            if survived < required:
                extra_cards, extra_refusal = await _hydrate_ordered_cards(
                    db, backup_non_draw_ids, events_by_id, folded_map
                )
                if extra_refusal is not None:
                    return extra_refusal
                ordered_cards.extend(extra_cards or ())
                extra_eligible_count = 0
                extra_window_eligible_count = skipped_above_cap
                extra_window_eligible_by_league = dict(skipped_above_cap_by_league)

    return select_closest_window_events(
        ordered_cards,
        now=effective_now,
        window_start=window_start,
        window_end=window_end,
        count=count,
        minimum=minimum,
        league=league,
        footer_template=footer_template,
        extra_eligible_count=extra_eligible_count,
        extra_window_eligible_count=extra_window_eligible_count,
        extra_window_eligible_by_league=extra_window_eligible_by_league,
        max_leader_probability=max_leader_probability,
    )


def load_container_definition(path: Path | str) -> dict[str, Any]:
    """Load and validate a stored container definition JSON file."""
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Container definition at {path} must be a JSON object")
    _validate_narrative_copy(
        str(raw.get("name") or ""),
        str(raw.get("footer") or ""),
        str(raw.get("kicker") or ""),
        str(raw.get("section_title") or ""),
    )
    return raw


def build_window_events_closest_producer(
    definition: Mapping[str, Any],
    *,
    enabled: Optional[Callable[[], bool]] = None,
    now_fn: Optional[Callable[[], datetime]] = None,
    load_cards: Optional[CardLoader] = None,
) -> Any:
    """Build a ``RoundupProducer`` from a declarative ``window_events_closest`` definition."""
    rule = definition.get("rule")
    if not isinstance(rule, Mapping) or rule.get("producer") != PRODUCER_KIND_WINDOW_EVENTS_CLOSEST:
        raise ValueError(
            f"Definition {definition.get('slug')!r} requires rule.producer={PRODUCER_KIND_WINDOW_EVENTS_CLOSEST!r}"
        )
    slug = str(definition["slug"])
    name = str(definition["name"])
    kind = str(definition.get("kind") or "roundup")
    membership = str(definition.get("membership") or "time-boxed-tonight")
    category = str(definition.get("category") or "sports")
    section_title = str(definition.get("section_title") or "The 4 closest games")
    footer = str(definition.get("footer") or "")
    _validate_narrative_copy(
        name,
        footer,
        str(definition.get("kicker") or ""),
        section_title,
    )
    tag = str(definition.get("tag") or category.upper())
    story_key = f"roundup:{slug.removeprefix('roundup-')}"
    frozen_def = dict(definition)
    frozen_def["rule"] = dict(rule)

    async def _produce(db: Any) -> Any:
        current_now = now_fn() if now_fn is not None else None
        return await produce_window_events_closest(
            frozen_def, db, now=current_now, load_cards=load_cards
        )

    return _rc().RoundupProducer(
        slug=slug,
        name=name,
        kind=kind,
        category=category,
        section_title=section_title,
        footer=footer,
        produce=_produce,
        membership=membership,
        relations=definition.get("relations"),
        level=definition.get("level"),
        rule=frozen_def["rule"],
        tag=tag,
        story_key=story_key,
        enabled=enabled if enabled is not None else closest_games_tonight_enabled,
    )


CLOSEST_GAMES_TONIGHT_DEFINITION: dict[str, Any] = load_container_definition(
    CLOSEST_GAMES_TONIGHT_DEFINITION_PATH
)

CLOSEST_GAMES_TONIGHT_PRODUCER: Any = build_window_events_closest_producer(
    CLOSEST_GAMES_TONIGHT_DEFINITION,
    enabled=closest_games_tonight_enabled,
)
_rc().register_roundup_producer(CLOSEST_GAMES_TONIGHT_PRODUCER)


async def closest_games_tonight(
    db: Any,
    *,
    score: float = 0.0,
    now: Optional[float] = None,
) -> tuple[Optional[dict[str, Any]], Optional[dict[str, Any]]]:
    """Evaluate ``CLOSEST_GAMES_TONIGHT_PRODUCER`` and return ``(feed_item, container_payload)``."""
    feed_item, container_payload = await _rc().evaluate_roundup_producer(
        CLOSEST_GAMES_TONIGHT_PRODUCER, db, now=now
    )
    if feed_item is not None and score:
        feed_item["score"] = float(score)
    return feed_item, container_payload
