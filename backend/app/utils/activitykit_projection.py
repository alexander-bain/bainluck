"""Pure projection of a served event-detail reading, never a raw database row.

The caller supplies one coherent response from get_event, including its folded
hero and producer clocks. No fetch time, row updated_at, or current-odds timestamp
may substitute for the clock of the selected reading. Delivery is a separate owner.
"""

from collections.abc import Mapping
from datetime import datetime, timezone
import math
import re

from app.utils.activitykit_payload import GameActivitySnapshot, Lifecycle, Result
from app.utils.card_projected_pair import (
    BOUNDARY_COMMENCE_TIME,
    KIND_IN_PLAY,
    LIVE_PROJECTION_KEY,
    soccer_regulation_in_play,
)
from app.utils.draw_priced_winner import sport_prices_a_draw
from app.utils.game_state import served_stoppage_label
from app.utils.graded_card import rendered_duel_percents, rendered_percent
from app.utils.pregame_projection import (
    BASIS_CONSENSUS_SPREAD_TOTAL,
    SOURCE_SPORTSBOOKS,
    projection_format,
)
from app.utils.settled_hero import is_finished_status

_HEX_RE = re.compile(r"^#?[0-9A-Fa-f]{6}$")
_SPORT_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")
_RESULTS: set[str] = {"home", "away", "draw"}
_MAX_SWIFT_INT = (1 << 63) - 1
_TIE_EPSILON = 1e-9


def _clean_sport(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if _SPORT_RE.match(text) else None


def _clean_badge(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if 1 <= len(text) <= 6 else None


def _clean_hex(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not _HEX_RE.match(text):
        return None
    return (text if text.startswith("#") else f"#{text}").upper()


def _suspended_source_stoppage(
    detail: Mapping[str, object], lifecycle: Lifecycle
) -> str | None:
    if lifecycle != "suspended":
        return None
    espn = detail.get("espn")
    raw = espn.get("period") if isinstance(espn, Mapping) else None
    if not isinstance(raw, str):
        return None
    return served_stoppage_label(raw)


def _clean_period(detail: Mapping[str, object], lifecycle: Lifecycle) -> str | None:
    if lifecycle not in {"live", "suspended"}:
        return None
    if lifecycle == "suspended":
        text = _suspended_source_stoppage(detail, lifecycle)
        return text if text and 1 <= len(text) <= 24 else None
    espn = detail.get("espn")
    raw = espn.get("period") if isinstance(espn, Mapping) else None
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not 1 <= len(text) <= 24 or ":" in text or "'" in text:
        return None
    return text


def _headline_tenths(home: float | None, away: float | None) -> int | None:
    """Match Swift EventHeadlineTenths10090.tenths(home / (home + away))."""
    if home is None or away is None:
        return None
    total = home + away
    if not 0.99 <= total <= 1.01:
        return None
    p_home = home / total
    scaled = round(p_home * 1000.0, 6)
    return int(math.floor(scaled + 0.5))


def _extreme_marks(
    probability: float | None, percent: int | None
) -> tuple[bool | None, bool | None]:
    """Return true-only (sub_one, above_ninety_nine) threshold marks matching iOS."""
    if percent is None:
        return (None, None)
    if (probability is not None and 0.0 <= probability < 0.01) or percent <= 0:
        return (True, None)
    if (probability is not None and 0.99 < probability <= 1.0) or percent >= 100:
        return (None, True)
    return (None, None)


def _pregame_with_marks(
    detail: Mapping[str, object], sport: str | None
) -> tuple[int | None, int | None, bool | None, bool | None, bool | None, bool | None]:
    """Strict prematch_odds pair plus true-only extreme threshold marks (ruling 209)."""
    if sport is None or sport_prices_a_draw(sport):
        return (None, None, None, None, None, None)
    prematch = detail.get("prematch_odds")
    if not isinstance(prematch, Mapping):
        return (None, None, None, None, None, None)
    away_p = _probability(prematch.get("away_probability"))
    home_p = _probability(prematch.get("home_probability"))
    if away_p is None or home_p is None:
        return (None, None, None, None, None, None)
    served = prematch.get("rendered_percents")
    if (
        isinstance(served, (list, tuple))
        and len(served) > 1
        and type(served[0]) is int
        and type(served[1]) is int
        and 0 <= served[0] <= 100
        and 0 <= served[1] <= 100
    ):
        away_pct, home_pct = served[0], served[1]
    else:
        duel = rendered_duel_percents(away_p, home_p)
        if duel[0] is None or duel[1] is None:
            return (None, None, None, None, None, None)
        away_pct, home_pct = duel[0], duel[1]
    away_sub_one, away_above_99 = _extreme_marks(away_p, away_pct)
    home_sub_one, home_above_99 = _extreme_marks(home_p, home_pct)
    return (away_pct, home_pct, away_sub_one, away_above_99, home_sub_one, home_above_99)


def _pregame_percents(
    detail: Mapping[str, object], sport: str | None
) -> tuple[int | None, int | None]:
    """Strict prematch_odds pair (never opening_odds) for two-way games (ruling 209)."""
    return _pregame_with_marks(detail, sport)[:2]


def _probability(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) and 0 <= value <= 1 else None


def _clock(value: object) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if not isinstance(value, datetime) or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


def _lifecycle(status: object) -> Lifecycle:
    normalized = status.strip().lower() if isinstance(status, str) else None
    # Same provider alias as the phone-only EventState adapter.
    canonical = "completed" if normalized == "final" else normalized
    if is_finished_status(canonical):
        return "closed" if canonical == "closed" else "final"
    if canonical == "suspended":
        return "suspended"
    if canonical in {"live", "in_progress"}:
        return "live"
    if canonical in {"scheduled", "upcoming", "pregame"}:
        return "scheduled"
    return "unknown"


def _positive_finite(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def _round_half_away(value: float) -> int | None:
    """Round a positive finite score half-away-from-zero, matching Swift Double.rounded()."""
    rounded = math.floor(value + 0.5)
    if not math.isfinite(rounded) or rounded > _MAX_SWIFT_INT:
        return None
    return int(rounded)


def _open_probability(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) and 0.0 < number < 1.0 else None


def _projection_conflicts_with_chance(
    projected_home: int,
    projected_away: int,
    home_chance: float | None,
    away_chance: float | None,
    sport: str | None,
) -> bool:
    """Mirror Swift ProjectedFinalChanceGuard240A.conflicts so card and push never diverge."""
    if abs(projected_home - projected_away) <= _TIE_EPSILON:
        return False
    prices_draw = sport_prices_a_draw(sport) if sport is not None else False
    valid_home = _open_probability(home_chance)
    valid_away = _open_probability(away_chance)
    if valid_home is not None and valid_away is not None:
        if abs(valid_home - valid_away) <= _TIE_EPSILON:
            return False
        return (valid_home > valid_away) != (projected_home > projected_away)
    if not prices_draw and valid_home is not None:
        if abs(valid_home - 0.5) <= _TIE_EPSILON:
            return False
        return (valid_home > 0.5) != (projected_home > projected_away)
    if not prices_draw and valid_away is not None:
        if abs(valid_away - 0.5) <= _TIE_EPSILON:
            return False
        return (valid_away < 0.5) != (projected_home > projected_away)
    if prices_draw and valid_home is not None and valid_home > 0.5 + _TIE_EPSILON:
        return projected_away > projected_home
    return False


def _projection_label(unit: str) -> str:
    return "Projected final (90 min)" if unit == "goals" else "Projected final"


def _projected_final(
    detail: Mapping[str, object],
    odds: Mapping[str, object],
    *,
    lifecycle: Lifecycle,
    sport: str | None,
    home_score: int | None,
    away_score: int | None,
    home_chance: float | None,
    away_chance: float | None,
) -> tuple[int | None, int | None, str | None]:
    """Resolve the Lock Screen projected final using the event card's exact rules (#14525)."""
    fmt = projection_format(sport)
    if fmt is None:
        return (None, None, None)
    unit, basis_period = fmt

    if lifecycle == "live":
        live_proj = odds.get(LIVE_PROJECTION_KEY)
        if not isinstance(live_proj, Mapping):
            return (None, None, None)
        if (
            live_proj.get("kind") != KIND_IN_PLAY
            or live_proj.get("boundary") != BOUNDARY_COMMENCE_TIME
            or live_proj.get("source") != SOURCE_SPORTSBOOKS
            or live_proj.get("basis") != BASIS_CONSENSUS_SPREAD_TOTAL
            or live_proj.get("unit") != unit
            or live_proj.get("period") != basis_period
        ):
            return (None, None, None)
        books = live_proj.get("bookmaker_count")
        if type(books) is not int or books < 1:
            return (None, None, None)
        row_start = _clock(detail.get("commence_time"))
        boundary_at = _clock(live_proj.get("boundary_at"))
        earliest = _clock(live_proj.get("earliest_confirmed_at"))
        latest = _clock(live_proj.get("latest_captured_at"))
        if (
            row_start is None
            or boundary_at is None
            or earliest is None
            or latest is None
            or boundary_at < row_start
            or earliest < boundary_at
        ):
            return (None, None, None)
        if basis_period == "regulation":
            espn = detail.get("espn")
            period_text = espn.get("period") if isinstance(espn, Mapping) else None
            if not isinstance(period_text, str) or not soccer_regulation_in_play(
                period_text
            ):
                return (None, None, None)
        if home_score is None or away_score is None:
            return (None, None, None)
        raw_home = _positive_finite(live_proj.get("projected_home_score"))
        raw_away = _positive_finite(live_proj.get("projected_away_score"))
        if raw_home is None or raw_away is None:
            return (None, None, None)
        rounded_home = _round_half_away(raw_home)
        rounded_away = _round_half_away(raw_away)
        if (
            rounded_home is None
            or rounded_away is None
            or rounded_home < home_score
            or rounded_away < away_score
        ):
            return (None, None, None)
        if _projection_conflicts_with_chance(
            rounded_home, rounded_away, home_chance, away_chance, sport
        ):
            return (None, None, None)
        return (rounded_home, rounded_away, _projection_label(unit))

    if lifecycle == "scheduled":
        raw_home = _positive_finite(odds.get("projected_home_score"))
        raw_away = _positive_finite(odds.get("projected_away_score"))
        if raw_home is None or raw_away is None:
            return (None, None, None)
        rounded_home = _round_half_away(raw_home)
        rounded_away = _round_half_away(raw_away)
        if rounded_home is None or rounded_away is None:
            return (None, None, None)
        if _projection_conflicts_with_chance(
            rounded_home, rounded_away, home_chance, away_chance, sport
        ):
            return (None, None, None)
        return (rounded_home, rounded_away, _projection_label(unit))

    return (None, None, None)


def project_activitykit_snapshot(detail: Mapping[str, object]) -> GameActivitySnapshot:
    """Project canonical detail fields with the phone's current-then-hero selection.

    The hero clock dates current_odds only if BOTH values agree with that hero.
    An opening-tagged or undated reading supplies no current forecast.
    Terminal status never follows probability extremes or score comparisons.
    """
    lifecycle = _lifecycle(detail.get("status"))
    sport = _clean_sport(detail.get("sport"))
    percent = None
    away_percent = None
    headline_tenths = None
    probability_clock = None
    home = None
    away = None
    raw_odds = detail.get("current_odds")
    odds = raw_odds if isinstance(raw_odds, Mapping) else {}
    if lifecycle in {"scheduled", "live"} and detail.get("hero_probability_source") != "opening":
        hero = _probability(detail.get("hero_probability"))
        raw_hero_away = detail.get("hero_probability_away")
        current = _probability(odds.get("home_probability"))
        home = current if current is not None else hero
        raw_away = odds.get("away_probability") if current is not None else raw_hero_away
        away = _probability(raw_away)
        if sport is None or sport_prices_a_draw(sport):
            percent = rendered_percent(home)
        else:
            duel = rendered_duel_percents(away, home)
            percent = duel[1]
            away_percent = duel[0] if percent is not None else None
            if away_percent is not None:
                headline_tenths = _headline_tenths(home, away)
        if percent is not None and home == hero and raw_away == raw_hero_away:
            probability_clock = _clock(detail.get("hero_probability_observed_at"))
        if probability_clock is None:
            percent = None
            away_percent = None
            headline_tenths = None
    home_sub_one, home_above_ninety_nine = _extreme_marks(home, percent)
    away_sub_one, away_above_ninety_nine = _extreme_marks(away, away_percent)
    home_score = detail.get("home_score")
    away_score = detail.get("away_score")
    home_score = home_score if type(home_score) is int and home_score >= 0 else None
    away_score = away_score if type(away_score) is int and away_score >= 0 else None
    # The widget prints only a complete named tuple; an orphan clock dates no display.
    score_source = detail.get("score_source")
    score_clock = (
        _clock(detail.get("score_observed_at"))
        if home_score is not None
        and away_score is not None
        and isinstance(score_source, str)
        and bool(score_source.strip())
        else None
    )
    home_team_data = detail.get("home_team_data")
    away_team_data = detail.get("away_team_data")
    home_team_data = home_team_data if isinstance(home_team_data, Mapping) else {}
    away_team_data = away_team_data if isinstance(away_team_data, Mapping) else {}
    raw_result = detail.get("hero_settled_result")
    result: Result | None = (
        raw_result
        if lifecycle == "final" and isinstance(raw_result, str) and raw_result in _RESULTS
        else None
    )
    (
        pregame_away,
        pregame_home,
        pregame_away_sub_one,
        pregame_away_above_ninety_nine,
        pregame_home_sub_one,
        pregame_home_above_ninety_nine,
    ) = _pregame_with_marks(detail, sport)
    score_source_unavailable: bool | None = (
        True
        if (
            lifecycle == "live"
            and home_score is None
            and away_score is None
            and detail.get("score_source_unavailable") is True
        )
        else None
    )
    projected_home_score, projected_away_score, projection_label = _projected_final(
        detail,
        odds,
        lifecycle=lifecycle,
        sport=sport,
        home_score=home_score,
        away_score=away_score,
        home_chance=home,
        away_chance=away,
    )
    return GameActivitySnapshot(
        event_id=detail.get("id"),
        home_team=detail.get("home_team"),
        away_team=detail.get("away_team"),
        lifecycle=lifecycle,
        home_score=home_score,
        away_score=away_score,
        home_rendered_percent=percent,
        score_observed_at=score_clock,
        probability_observed_at=probability_clock,
        away_rendered_percent=away_percent,
        home_headline_tenths=headline_tenths,
        sport=sport,
        home_abbreviation=_clean_badge(home_team_data.get("abbreviation")),
        away_abbreviation=_clean_badge(away_team_data.get("abbreviation")),
        home_color_hex=_clean_hex(home_team_data.get("primary_color")),
        away_color_hex=_clean_hex(away_team_data.get("primary_color")),
        away_secondary_color_hex=_clean_hex(away_team_data.get("secondary_color")),
        period_label=_clean_period(detail, lifecycle),
        result=result,
        pregame_away_percent=pregame_away,
        pregame_home_percent=pregame_home,
        score_source_unavailable=score_source_unavailable,
        source_stoppage=_suspended_source_stoppage(detail, lifecycle),
        home_sub_one=home_sub_one,
        home_above_ninety_nine=home_above_ninety_nine,
        away_sub_one=away_sub_one,
        away_above_ninety_nine=away_above_ninety_nine,
        pregame_home_sub_one=pregame_home_sub_one,
        pregame_home_above_ninety_nine=pregame_home_above_ninety_nine,
        pregame_away_sub_one=pregame_away_sub_one,
        pregame_away_above_ninety_nine=pregame_away_above_ninety_nine,
        projected_home_score=projected_home_score,
        projected_away_score=projected_away_score,
        projection_label=projection_label,
    )
