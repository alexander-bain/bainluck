"""One unified "how big is this?" score (0..100) for games, teams, and markets (#11937).

Version 1 computes entity size purely from stored database signals — zero
migrations, zero external calls, zero live-odds shrinkage traps:

- ``kind="game"``: league class + Power-4 matchup, pregame sportsbook count
  (snapshots captured at or before ``commence_time``, never the falling live
  count), dual/single prediction-market coverage (Kalshi / Polymarket), and
  whether ESPN carries a win-probability / model number.
- ``kind="team"``: median (usual) size of the team's own stored games over the
  last 30 days.
- ``kind="market"``: stored venue volume (with 24h fallback) and distinct
  supporting source count.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import math
import statistics
from types import SimpleNamespace
from typing import Any, Literal, Mapping, Sequence

from sqlalchemy import func, or_, select, text

from app.utils.league_classification import get_league_class, is_power_4_team

SizeKind = Literal["game", "team", "market"]

# Unified coarse 1..5 band thresholds shared between Item 1 (481: A) and Item 2 (#11937).
_BAND_5_MIN = 82.0  # NFL / NBA
_BAND_4_MIN = 57.0  # MLB / NHL / EPL / UCL / Slams / Golf Majors / WNBA / UFC
_BAND_3_MIN = 40.0  # Power-4 College / ESPN-covered college / mid top soccer / ATP / WTA
_BAND_2_MIN = 25.0  # Small college (NCAAB/FCS) / lower international soccer

_GAME_PRO_TOP_KEYS: frozenset[str] = frozenset(
    {
        "americanfootball_nfl",
        "basketball_nba",
    }
)

_GAME_PRO_SECOND_KEYS: frozenset[str] = frozenset(
    {
        "baseball_mlb",
        "icehockey_nhl",
        "basketball_wnba",
        "mma_mixed_martial_arts",
        "mma_ufc",
        "boxing_boxing",
        "soccer_epl",
        "soccer_uefa_champs_league",
        "soccer_fifa_world_cup",
        "tennis_us_open",
        "tennis_french_open",
        "tennis_wimbledon",
        "tennis_australian_open",
        "tennis_aus_open",
        "tennis_atp_aus_open_singles",
        "tennis_wta_aus_open_singles",
        "golf_pga",
        "golf_masters",
        "golf_masters_tournament_winner",
        "golf_pga_championship",
        "golf_pga_championship_winner",
        "golf_us_open",
        "golf_us_open_winner",
        "golf_open",
        "golf_the_open_championship_winner",
        "icehockey_olympics",
        "basketball_olympics",
        "soccer_olympics",
    }
)

_GAME_MID_INTL_KEYS: frozenset[str] = frozenset(
    {
        "soccer_spain_la_liga",
        "soccer_germany_bundesliga",
        "soccer_italy_serie_a",
        "soccer_france_ligue_one",
        "soccer_uefa_europa_league",
        "soccer_usa_mls",
        "soccer_mexico_ligamx",
        "soccer_conmebol_copa_libertadores",
        "soccer_uefa_nations_league",
        "tennis_atp",
        "tennis_wta",
        "golf_lpga",
        "cricket_t20_world_cup",
        "cricket_icc_world_cup",
        "fieldhockey_olympics",
        "curling_olympics",
    }
)

_PREDICTION_SOURCES = ("kalshi", "polymarket")
_BOOK_CAP = 22


@dataclass(frozen=True, slots=True)
class GameSizeSignals:
    """Stored inputs describing the size of a single game."""

    sport_key: str | None = None
    pregame_bookmaker_count: int = 0
    has_kalshi: bool = False
    has_polymarket: bool = False
    has_espn: bool = False
    home_team: str | None = None
    away_team: str | None = None


@dataclass(frozen=True, slots=True)
class TeamSizeSignals:
    """Stored inputs describing the size of a team over the last 30 days."""

    game_sizes: Sequence[float] = ()


@dataclass(frozen=True, slots=True)
class MarketSizeSignals:
    """Stored inputs describing the size of a prediction/futures market."""

    volume: float | None = None
    volume_24h: float | None = None
    source_count: int = 0


def _clamp_100(value: float) -> float:
    return round(min(100.0, max(0.0, float(value))), 1)


def _game_tier_profile(
    sport_key: str | None,
    *,
    home_team: str | None = None,
    away_team: str | None = None,
) -> tuple[float, float, float, float]:
    """Return ``(base, books_max, venues_max, espn_max)`` locked inside the league band.

    No major-league 481: A game ever drops below its master league band floor
    when a signal (ESPN, a prediction venue, or one sportsbook) is absent; the
    signals lift and order games strictly inside that band.
    """
    key = (sport_key or "").strip().lower()
    if key == "americanfootball_nfl":
        return 84.0, 7.0, 5.0, 4.0  # Band 5: 84.0..100.0
    if key == "basketball_nba":
        return 82.0, 7.0, 5.0, 4.0  # Band 5: 82.0..98.0

    league_cls = get_league_class(key)
    if key in _GAME_PRO_SECOND_KEYS or league_cls == "pro_major":
        return 58.0, 9.0, 8.0, 6.0  # Band 4: 58.0..81.0

    if (
        key in _GAME_MID_INTL_KEYS
        or key.startswith("tennis_atp_")
        or key.startswith("tennis_wta_")
    ):
        return 40.0, 6.0, 6.0, 4.0  # Band 3: 40.0..56.0

    if league_cls == "college":
        p4 = is_power_4_team(home_team or "") or is_power_4_team(away_team or "")
        if p4:
            if key == "americanfootball_ncaaf":
                base = 43.0
            elif key == "basketball_wncaab":
                base = 40.0
            else:
                base = 41.0
            return base, 5.5, 4.5, 3.5  # Band 3: 40.0..56.5
        if key == "americanfootball_ncaaf":
            base = 28.0
        elif key == "basketball_wncaab":
            base = 25.0
        else:
            base = 26.0
        # Non-P4 college sits in Band 2 by default (25..39), while full ESPN +
        # bookmaker backing lifts nationally televised college games into Band 3
        # (<= 48.5), always strictly below Band 4 major pro (>= 58.0).
        return base, 7.0, 4.5, 9.0

    if league_cls == "international" or (key.startswith("soccer_") and not key.endswith("_other")):
        return 15.0, 3.5, 3.5, 2.5  # Band 1: 15.0..24.5
    if league_cls == "pro_minor":
        return 10.0, 4.5, 4.0, 3.5  # Band 1: 10.0..22.0
    return 4.0, 5.0, 5.0, 4.0  # Band 1: 4.0..18.0


def _league_component(
    sport_key: str | None,
    *,
    home_team: str | None = None,
    away_team: str | None = None,
) -> float:
    """Return the stored-league base component for ``how_big_is_this``."""
    return _game_tier_profile(
        sport_key,
        home_team=home_team,
        away_team=away_team,
    )[0]


def league_baseline_size_score(
    sport_key: str | None,
    *,
    home_team: str | None = None,
    away_team: str | None = None,
) -> float:
    """Fallback 0..100 score when only league + teams are known (synthetic/bare cards).

    Placed strictly on the exact same 0..100 -> 1..5 scale as full
    ``how_big_is_this`` so fallback cards and stored-signal cards never mix
    incompatible numeric scales.
    """
    key = (sport_key or "").strip().lower()
    if key in _GAME_PRO_TOP_KEYS:
        return 90.0
    if key in _GAME_PRO_SECOND_KEYS or get_league_class(key) == "pro_major":
        return 70.0
    if get_league_class(key) == "college":
        p4 = is_power_4_team(home_team or "") or is_power_4_team(away_team or "")
        if p4 or key == "americanfootball_ncaaf":
            return 48.0
        return 32.0
    if (
        key in _GAME_MID_INTL_KEYS
        or key.startswith("tennis_atp_")
        or key.startswith("tennis_wta_")
    ):
        return 48.0
    if get_league_class(key) == "international":
        return 20.0
    return 15.0


def size_band_from_score(score: float) -> int:
    """Quantize any 0..100 size score onto the unified 1..5 live ordering band."""
    val = float(score)
    if val >= _BAND_5_MIN:
        return 5
    if val >= _BAND_4_MIN:
        return 4
    if val >= _BAND_3_MIN:
        return 3
    if val >= _BAND_2_MIN:
        return 2
    return 1


def _score_game(signals: GameSizeSignals) -> float:
    base, books_max, venues_max, espn_max = _game_tier_profile(
        signals.sport_key,
        home_team=signals.home_team,
        away_team=signals.away_team,
    )
    books = max(0, int(signals.pregame_bookmaker_count or 0))
    books_pts = books_max * min(books, _BOOK_CAP) / float(_BOOK_CAP)
    if signals.has_kalshi and signals.has_polymarket:
        venues_pts = venues_max
    elif signals.has_kalshi or signals.has_polymarket:
        venues_pts = venues_max * 0.4
    else:
        venues_pts = 0.0
    espn_pts = espn_max if signals.has_espn else 0.0
    return _clamp_100(base + books_pts + venues_pts + espn_pts)


def _score_team(signals: TeamSizeSignals) -> float:
    valid = [
        float(v)
        for v in signals.game_sizes
        if isinstance(v, (int, float))
        and not isinstance(v, bool)
        and math.isfinite(float(v))
    ]
    if not valid:
        return 0.0
    return _clamp_100(statistics.median(valid))


def _score_market(signals: MarketSizeSignals) -> float:
    vol_total = float(signals.volume) if signals.volume is not None else 0.0
    vol_24 = float(signals.volume_24h) if signals.volume_24h is not None else 0.0
    if not math.isfinite(vol_total) or vol_total < 0:
        vol_total = 0.0
    if not math.isfinite(vol_24) or vol_24 < 0:
        vol_24 = 0.0
    effective_vol = max(vol_total, vol_24 * 10.0)
    if effective_vol <= 10.0:
        vol_pts = 0.0
    else:
        vol_pts = 70.0 * min(1.0, (math.log10(effective_vol) - 1.0) / 7.0)
    srcs = max(0, int(signals.source_count or 0))
    if srcs >= 3:
        src_pts = 30.0
    elif srcs == 2:
        src_pts = 22.0
    elif srcs == 1:
        src_pts = 10.0
    else:
        src_pts = 0.0
    return _clamp_100(vol_pts + src_pts)


def how_big_is_this(
    target: GameSizeSignals | TeamSizeSignals | MarketSizeSignals | Mapping[str, Any],
    *,
    kind: SizeKind | None = None,
) -> float:
    """Compute one ``0..100`` size score for a game, team, or market from stored data."""
    if isinstance(target, GameSizeSignals):
        resolved_kind: SizeKind = kind or "game"
        if resolved_kind != "game":
            raise ValueError(f"Expected GameSizeSignals for kind={resolved_kind!r}")
        return _score_game(target)
    if isinstance(target, TeamSizeSignals):
        resolved_kind = kind or "team"
        if resolved_kind != "team":
            raise ValueError(f"Expected TeamSizeSignals for kind={resolved_kind!r}")
        return _score_team(target)
    if isinstance(target, MarketSizeSignals):
        resolved_kind = kind or "market"
        if resolved_kind != "market":
            raise ValueError(f"Expected MarketSizeSignals for kind={resolved_kind!r}")
        return _score_market(target)

    if isinstance(target, Mapping):
        if kind == "game" or (
            kind is None
            and (
                "pregame_bookmaker_count" in target
                or "sport_key" in target
                or "sport" in target
            )
        ):
            return _score_game(
                GameSizeSignals(
                    sport_key=target.get("sport_key") or target.get("sport"),
                    pregame_bookmaker_count=int(
                        target.get("pregame_bookmaker_count")
                        or target.get("bookmaker_count")
                        or 0
                    ),
                    has_kalshi=bool(target.get("has_kalshi")),
                    has_polymarket=bool(target.get("has_polymarket")),
                    has_espn=bool(target.get("has_espn")),
                    home_team=target.get("home_team"),
                    away_team=target.get("away_team"),
                )
            )
        if kind == "team" or (kind is None and "game_sizes" in target):
            return _score_team(TeamSizeSignals(game_sizes=target.get("game_sizes") or ()))
        if kind == "market" or (
            kind is None and ("volume" in target or "volume_24h" in target or "source_count" in target)
        ):
            return _score_market(
                MarketSizeSignals(
                    volume=target.get("volume"),
                    volume_24h=target.get("volume_24h"),
                    source_count=int(target.get("source_count") or 0),
                )
            )

    raise TypeError(f"Unsupported target for how_big_is_this: {type(target).__name__}")


def _extract_event_signals(
    *,
    sport_key: str | None,
    home_team: str | None,
    away_team: str | None,
    pregame_bookmaker_count: int = 0,
    win_probability_sources: Mapping[str, Any] | None = None,
    espn_win_prob_home: Any = None,
    linked_venues: set[str] | frozenset[str] | None = None,
) -> GameSizeSignals:
    wps = win_probability_sources if isinstance(win_probability_sources, Mapping) else {}
    venues = linked_venues or set()
    has_kalshi = ("kalshi" in venues) or ("kalshi" in wps and wps.get("kalshi") is not None)
    has_polymarket = ("polymarket" in venues) or (
        "polymarket" in wps and wps.get("polymarket") is not None
    )
    has_espn = (
        ("espn" in wps and wps.get("espn") is not None)
        or (espn_win_prob_home is not None)
    )
    return GameSizeSignals(
        sport_key=sport_key,
        pregame_bookmaker_count=pregame_bookmaker_count,
        has_kalshi=has_kalshi,
        has_polymarket=has_polymarket,
        has_espn=has_espn,
        home_team=home_team,
        away_team=away_team,
    )


def game_size_signals_from_feed_item(
    data: Mapping[str, Any] | None,
) -> tuple[GameSizeSignals, bool]:
    """Build ``GameSizeSignals`` from an event card dict when stored signals are present.

    Returns ``(signals, has_stored_signals)``; when ``has_stored_signals`` is False,
    callers fall back on :func:`league_baseline_size_score` so synthetic or minimal
    cards without attached signal counts still land on the unified 0..100 scale.
    """
    if not isinstance(data, Mapping):
        return GameSizeSignals(), False

    sport_key = str(data.get("sport") or "").strip().lower() or None
    home_team = str(data.get("home_team") or "") or None
    away_team = str(data.get("away_team") or "") or None

    raw_pregame = data.get("pregame_bookmaker_count")
    has_pregame_field = isinstance(raw_pregame, int) and not isinstance(raw_pregame, bool)
    wps = data.get("win_probability_sources")
    # Real feed cards always carry `win_probability_sources` without an attached
    # pregame count when the live stored lookup was skipped or timed out; only
    # treat a card as carrying stored signals when `pregame_bookmaker_count` is
    # explicitly attached, otherwise let callers use `league_baseline_size_score`.
    if not has_pregame_field:
        return GameSizeSignals(
            sport_key=sport_key,
            home_team=home_team,
            away_team=away_team,
        ), False

    if isinstance(wps, Mapping):
        signals = _extract_event_signals(
            sport_key=sport_key,
            home_team=home_team,
            away_team=away_team,
            pregame_bookmaker_count=int(raw_pregame) if has_pregame_field else 0,
            win_probability_sources=wps,
            espn_win_prob_home=data.get("espn_win_prob_home"),
        )
        # Allow explicit boolean overrides if present alongside wps
        return GameSizeSignals(
            sport_key=signals.sport_key,
            pregame_bookmaker_count=signals.pregame_bookmaker_count,
            has_kalshi=bool(data.get("has_kalshi", signals.has_kalshi)),
            has_polymarket=bool(data.get("has_polymarket", signals.has_polymarket)),
            has_espn=bool(data.get("has_espn", signals.has_espn)),
            home_team=home_team,
            away_team=away_team,
        ), True

    return GameSizeSignals(
        sport_key=sport_key,
        pregame_bookmaker_count=int(raw_pregame) if has_pregame_field else 0,
        has_kalshi=bool(data.get("has_kalshi")),
        has_polymarket=bool(data.get("has_polymarket")),
        has_espn=bool(data.get("has_espn")),
        home_team=home_team,
        away_team=away_team,
    ), True


async def load_pregame_bookmaker_counts(
    db: Any,
    event_ids: Sequence[int],
    *,
    commence_by_id: Mapping[int, datetime] | None = None,
) -> dict[int, int]:
    """Count distinct sportsbooks that listed each event before/at ``commence_time``.

    On PostgreSQL, walks ``ix_odds_snap_evt_bk_time`` ``(event_id, bookmaker, captured_at)``
    with a recursive loose-index-scan (one probe per distinct sportsbook per event)
    so runtime depends on sportsbooks per event (~15) rather than snapshots per event.
    """
    clean_ids = sorted({int(eid) for eid in event_ids if eid is not None})
    if not clean_ids:
        return {}

    from app.models.models import Event, OddsSnapshot

    if commence_by_id is None:
        commence_map_rows = (
            await db.execute(
                select(Event.id, Event.commence_time).where(Event.id.in_(clean_ids))
            )
        ).all()
        resolved_commence = {int(eid): ct for eid, ct in commence_map_rows if ct is not None}
    else:
        resolved_commence = {
            int(eid): commence_by_id[eid]
            for eid in clean_ids
            if commence_by_id.get(eid) is not None
        }
    if not resolved_commence:
        return {eid: 0 for eid in clean_ids}

    valid_ids = sorted(resolved_commence.keys())
    counts: dict[int, int] = {eid: 0 for eid in clean_ids}

    if _is_postgres_session(db):
        from sqlalchemy import DateTime, Integer, bindparam
        from sqlalchemy.dialects.postgresql import ARRAY

        valid_times = [
            ct if ct.tzinfo is not None else ct.replace(tzinfo=timezone.utc)
            for eid in valid_ids
            for ct in (resolved_commence[eid],)
        ]
        pg_stmt = text(
            """
            WITH RECURSIVE bounds AS (
                SELECT eid, ct FROM unnest(:event_ids, :commence_times) AS t(eid, ct)
            ),
            bk AS (
                (
                    SELECT b.eid, b.ct, o.bookmaker
                    FROM bounds b
                    JOIN LATERAL (
                        SELECT os.bookmaker
                        FROM odds_snapshots os
                        WHERE os.event_id = b.eid
                          AND os.bookmaker IS NOT NULL
                          AND os.captured_at <= b.ct
                        ORDER BY os.bookmaker
                        LIMIT 1
                    ) o ON TRUE
                )
                UNION ALL
                (
                    SELECT bk.eid, bk.ct, o.bookmaker
                    FROM bk
                    JOIN LATERAL (
                        SELECT os.bookmaker
                        FROM odds_snapshots os
                        WHERE os.event_id = bk.eid
                          AND os.bookmaker > bk.bookmaker
                          AND os.bookmaker IS NOT NULL
                          AND os.captured_at <= bk.ct
                        ORDER BY os.bookmaker
                        LIMIT 1
                    ) o ON TRUE
                )
            )
            SELECT bk.eid, COUNT(*)::int
            FROM bk
            GROUP BY bk.eid
            """
        ).bindparams(
            bindparam("event_ids", type_=ARRAY(Integer)),
            bindparam("commence_times", type_=ARRAY(DateTime(timezone=True))),
        )
        rows = (
            await db.execute(
                pg_stmt,
                {"event_ids": valid_ids, "commence_times": valid_times},
            )
        ).all()
        for eid, bk_count in rows:
            if eid is not None:
                counts[int(eid)] = int(bk_count or 0)
        return counts

    rows = (
        await db.execute(
            select(
                OddsSnapshot.event_id,
                OddsSnapshot.bookmaker,
                func.min(OddsSnapshot.captured_at),
            )
            .where(
                OddsSnapshot.event_id.in_(valid_ids),
                OddsSnapshot.bookmaker.isnot(None),
            )
            .group_by(OddsSnapshot.event_id, OddsSnapshot.bookmaker)
        )
    ).all()
    for eid, _bk, min_cap in rows:
        if eid is None or min_cap is None:
            continue
        eid_int = int(eid)
        ct = resolved_commence.get(eid_int)
        if ct is None:
            continue
        cap_cmp = min_cap.replace(tzinfo=timezone.utc) if min_cap.tzinfo is None else min_cap
        ct_cmp = ct.replace(tzinfo=timezone.utc) if ct.tzinfo is None else ct
        if cap_cmp <= ct_cmp:
            counts[eid_int] = counts.get(eid_int, 0) + 1
    return counts


async def load_linked_prediction_venues(
    db: Any,
    event_ids: Sequence[int],
) -> dict[int, set[str]]:
    """Return stored prediction-market venues (``kalshi``, ``polymarket``) linked per event."""
    clean_ids = sorted({int(eid) for eid in event_ids if eid is not None})
    if not clean_ids:
        return {}

    from app.models.models import FuturesMarket

    rows = (
        await db.execute(
            select(FuturesMarket.event_id, FuturesMarket.source)
            .where(
                FuturesMarket.event_id.in_(clean_ids),
                FuturesMarket.source.in_(_PREDICTION_SOURCES),
            )
            .distinct()
        )
    ).all()
    venues: dict[int, set[str]] = {}
    for eid, src in rows:
        if eid is None or not src:
            continue
        venues.setdefault(int(eid), set()).add(str(src).lower())
    return venues


async def compute_game_size_scores(
    db: Any,
    events: Sequence[Any],
    *,
    sport_keys_by_id: Mapping[int, str] | None = None,
    pregame_counts: Mapping[int, int] | None = None,
    linked_venues: Mapping[int, set[str]] | None = None,
    out_pregame_counts: dict[int, int] | None = None,
) -> dict[int, float]:
    """Compute stored ``how_big_is_this(..., kind='game')`` for a batch of events."""
    ev_list = [ev for ev in events if getattr(ev, "id", None) is not None]
    if not ev_list:
        return {}

    event_ids = [int(ev.id) for ev in ev_list]
    if sport_keys_by_id is None:
        from app.models.models import Sport

        sport_ids = sorted(
            {
                int(ev.sport_id)
                for ev in ev_list
                if getattr(ev, "sport_id", None) is not None
            }
        )
        resolved_sports: dict[int, str] = {}
        if sport_ids:
            s_rows = (
                await db.execute(select(Sport.id, Sport.key).where(Sport.id.in_(sport_ids)))
            ).all()
            resolved_sports = {int(sid): str(skey) for sid, skey in s_rows if skey}
    else:
        resolved_sports = {int(k): str(v) for k, v in sport_keys_by_id.items()}

    if pregame_counts is None:
        missing_events = ev_list
        resolved_pregame: dict[int, int] = {}
    else:
        resolved_pregame = {int(k): int(v) for k, v in pregame_counts.items()}
        missing_events = [ev for ev in ev_list if int(ev.id) not in resolved_pregame]

    if missing_events:
        missing_ids = [int(ev.id) for ev in missing_events]
        commence_map = {
            int(ev.id): ev.commence_time
            for ev in missing_events
            if getattr(ev, "commence_time", None) is not None
        }
        fetched_counts = await load_pregame_bookmaker_counts(
            db,
            missing_ids,
            commence_by_id=commence_map if len(commence_map) == len(missing_events) else None,
        )
        resolved_pregame.update(fetched_counts)

    if out_pregame_counts is not None:
        out_pregame_counts.update(resolved_pregame)

    resolved_venues = (
        linked_venues
        if linked_venues is not None
        else await load_linked_prediction_venues(db, event_ids)
    )

    scores: dict[int, float] = {}
    for ev in ev_list:
        eid = int(ev.id)
        sid = getattr(ev, "sport_id", None)
        sport_key = (
            resolved_sports.get(int(sid))
            if sid is not None
            else getattr(ev, "sport_key", None)
        )
        signals = _extract_event_signals(
            sport_key=sport_key,
            home_team=getattr(ev, "home_team_name", None),
            away_team=getattr(ev, "away_team_name", None),
            pregame_bookmaker_count=resolved_pregame.get(eid, 0),
            win_probability_sources=getattr(ev, "win_probability_sources", None),
            espn_win_prob_home=getattr(ev, "espn_win_prob_home", None),
            linked_venues=resolved_venues.get(eid),
        )
        scores[eid] = how_big_is_this(signals, kind="game")
    return scores


def _is_postgres_session(db: Any) -> bool:
    try:
        bind = getattr(db, "bind", None)
        if bind is None and hasattr(db, "get_bind"):
            bind = db.get_bind()
    except Exception:
        return False
    dialect = getattr(getattr(bind, "dialect", None), "name", None)
    return str(dialect or "").lower().startswith("postgres")


def _row_to_event_signal_obj(row: Any) -> SimpleNamespace:
    return SimpleNamespace(
        id=int(row.id),
        sport_id=row.sport_id,
        home_team_id=getattr(row, "home_team_id", None),
        away_team_id=getattr(row, "away_team_id", None),
        home_team_name=row.home_team_name,
        away_team_name=row.away_team_name,
        status=getattr(row, "status", None),
        commence_time=row.commence_time,
        win_probability_sources=row.win_probability_sources,
        espn_win_prob_home=row.espn_win_prob_home,
    )


async def compute_team_size_scores_30d(
    db: Any,
    *,
    now: datetime | None = None,
    team_ids: Sequence[int] | None = None,
    max_events: int = 1000,
) -> list[dict[str, Any]]:
    """Compute each team's usual (median) game size over the last 30 days."""
    from app.models.models import Event, Sport, Team

    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    window_start = clock - timedelta(days=30)

    filters: list[Any] = [
        Event.commence_time >= window_start,
        Event.commence_time <= clock,
    ]
    clean_team_ids = (
        sorted({int(tid) for tid in team_ids if tid is not None})
        if team_ids is not None
        else None
    )
    if clean_team_ids is not None:
        if not clean_team_ids:
            return []
        filters.append(
            or_(
                Event.home_team_id.in_(clean_team_ids),
                Event.away_team_id.in_(clean_team_ids),
            )
        )

    event_rows = (
        await db.execute(
            select(
                Event.id,
                Event.sport_id,
                Event.home_team_id,
                Event.away_team_id,
                Event.home_team_name,
                Event.away_team_name,
                Event.commence_time,
                Event.win_probability_sources,
                Event.espn_win_prob_home,
            )
            .where(*filters)
            .order_by(Event.commence_time.desc(), Event.id.desc())
            .limit(max(1, min(int(max_events), 4000)))
        )
    ).all()
    if not event_rows:
        return []
    events = [_row_to_event_signal_obj(r) for r in event_rows]

    sport_rows = (await db.execute(select(Sport.id, Sport.key))).all()
    sport_keys_by_id = {int(sid): str(skey) for sid, skey in sport_rows if skey}

    game_scores = await compute_game_size_scores(
        db,
        events,
        sport_keys_by_id=sport_keys_by_id,
    )

    referenced_team_ids = sorted(
        {
            int(tid)
            for ev in events
            for tid in (getattr(ev, "home_team_id", None), getattr(ev, "away_team_id", None))
            if tid is not None
        }
    )
    team_meta: dict[int, tuple[str, str | None]] = {}
    if referenced_team_ids:
        t_rows = (
            await db.execute(
                select(Team.id, Team.name, Team.sport_id).where(
                    Team.id.in_(referenced_team_ids)
                )
            )
        ).all()
        for tid, tname, tsid in t_rows:
            team_meta[int(tid)] = (
                str(tname or ""),
                sport_keys_by_id.get(int(tsid)) if tsid is not None else None,
            )

    team_buckets: dict[tuple[str, str], dict[str, Any]] = {}
    clean_set = set(clean_team_ids) if clean_team_ids is not None else None
    for ev in events:
        eid = int(ev.id)
        g_score = game_scores.get(eid)
        if g_score is None:
            continue
        ev_sport = sport_keys_by_id.get(int(ev.sport_id)) if ev.sport_id is not None else None
        sides = (
            (getattr(ev, "home_team_id", None), getattr(ev, "home_team_name", None)),
            (getattr(ev, "away_team_id", None), getattr(ev, "away_team_name", None)),
        )
        for tid, raw_name in sides:
            if clean_set is not None and (tid is None or int(tid) not in clean_set):
                continue
            if tid is not None:
                key = ("id", str(int(tid)))
                meta_name, meta_sport = team_meta.get(int(tid), (str(raw_name or ""), ev_sport))
                label = meta_name or str(raw_name or "")
                sp_key = meta_sport or ev_sport
            else:
                label = str(raw_name or "").strip()
                if not label:
                    continue
                key = ("name", f"{ev_sport or ''}:{label.lower()}")
                sp_key = ev_sport
            bucket = team_buckets.setdefault(
                key,
                {
                    "team_id": int(tid) if tid is not None else None,
                    "team_name": label,
                    "sport_key": sp_key,
                    "game_sizes": [],
                },
            )
            bucket["game_sizes"].append(g_score)

    out: list[dict[str, Any]] = []
    for bucket in team_buckets.values():
        g_sizes = bucket["game_sizes"]
        if not g_sizes:
            continue
        out.append(
            {
                "team_id": bucket["team_id"],
                "team_name": bucket["team_name"],
                "sport_key": bucket["sport_key"],
                "size_score": how_big_is_this(TeamSizeSignals(game_sizes=g_sizes), kind="team"),
                "game_count": len(g_sizes),
            }
        )
    return out


async def build_size_report(
    db: Any,
    *,
    now: datetime | None = None,
    limit: int = 20,
    max_games: int = 400,
    max_team_events: int = 1000,
    timeout_ms: int = 4000,
) -> dict[str, Any]:
    """Build today's bounded read-only top/bottom game and team size lists (#11937)."""
    from app.models.models import Event, Sport

    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)

    n = max(1, min(int(limit), 100))
    slate_start = clock - timedelta(hours=24)
    slate_end = clock + timedelta(hours=48)

    nested = None
    try:
        if hasattr(db, "begin_nested"):
            nested = await db.begin_nested()
        if _is_postgres_session(db):
            await db.execute(
                text("SELECT set_config('statement_timeout', CAST(:ms AS text), true)"),
                {"ms": f"{int(timeout_ms)}ms"},
            )

        sport_rows = (await db.execute(select(Sport.id, Sport.key))).all()
        sport_keys_by_id = {int(sid): str(skey) for sid, skey in sport_rows if skey}

        event_rows = (
            await db.execute(
                select(
                    Event.id,
                    Event.sport_id,
                    Event.home_team_id,
                    Event.away_team_id,
                    Event.home_team_name,
                    Event.away_team_name,
                    Event.status,
                    Event.commence_time,
                    Event.win_probability_sources,
                    Event.espn_win_prob_home,
                )
                .where(
                    Event.commence_time >= slate_start,
                    Event.commence_time <= slate_end,
                )
                .order_by(Event.commence_time.asc(), Event.id.asc())
                .limit(max(1, min(int(max_games), 1500)))
            )
        ).all()
        events = [_row_to_event_signal_obj(r) for r in event_rows]

        event_ids = [int(e.id) for e in events]
        pregame_counts = await load_pregame_bookmaker_counts(db, event_ids)
        linked_venues = await load_linked_prediction_venues(db, event_ids)
        game_scores = await compute_game_size_scores(
            db,
            events,
            sport_keys_by_id=sport_keys_by_id,
            pregame_counts=pregame_counts,
            linked_venues=linked_venues,
        )

        game_rows: list[dict[str, Any]] = []
        for ev in events:
            eid = int(ev.id)
            wps = getattr(ev, "win_probability_sources", None)
            wps = wps if isinstance(wps, Mapping) else {}
            venues = linked_venues.get(eid, set())
            has_espn = ("espn" in wps and wps.get("espn") is not None) or (
                getattr(ev, "espn_win_prob_home", None) is not None
            )
            game_rows.append(
                {
                    "event_id": eid,
                    "sport_key": sport_keys_by_id.get(int(ev.sport_id))
                    if ev.sport_id is not None
                    else None,
                    "away_team": ev.away_team_name,
                    "home_team": ev.home_team_name,
                    "status": ev.status,
                    "commence_time": ev.commence_time.isoformat()
                    if isinstance(ev.commence_time, datetime)
                    else None,
                    "pregame_bookmaker_count": pregame_counts.get(eid, 0),
                    "has_kalshi": ("kalshi" in venues) or ("kalshi" in wps),
                    "has_polymarket": ("polymarket" in venues) or ("polymarket" in wps),
                    "has_espn": bool(has_espn),
                    "size_score": game_scores.get(eid, 0.0),
                }
            )

        biggest_games = sorted(
            game_rows,
            key=lambda r: (-r["size_score"], -r["pregame_bookmaker_count"], r["event_id"]),
        )[:n]
        smallest_games = sorted(
            game_rows,
            key=lambda r: (r["size_score"], r["pregame_bookmaker_count"], r["event_id"]),
        )[:n]

        team_rows = await compute_team_size_scores_30d(
            db,
            now=clock,
            max_events=max_team_events,
        )
        biggest_teams = sorted(
            team_rows,
            key=lambda r: (-r["size_score"], -r["game_count"], r["team_name"]),
        )[:n]
        smallest_teams = sorted(
            team_rows,
            key=lambda r: (r["size_score"], -r["game_count"], r["team_name"]),
        )[:n]

        return {
            "as_of": clock.isoformat(),
            "game_count": len(game_rows),
            "team_count": len(team_rows),
            "biggest_games": biggest_games,
            "smallest_games": smallest_games,
            "biggest_teams": biggest_teams,
            "smallest_teams": smallest_teams,
        }
    finally:
        if nested is not None:
            try:
                await nested.rollback()
            except Exception:  # noqa: BLE001 — read-only report never leaks GUC/txn state
                pass


__all__ = [
    "GameSizeSignals",
    "TeamSizeSignals",
    "MarketSizeSignals",
    "how_big_is_this",
    "size_band_from_score",
    "league_baseline_size_score",
    "game_size_signals_from_feed_item",
    "load_pregame_bookmaker_counts",
    "load_linked_prediction_venues",
    "compute_game_size_scores",
    "compute_team_size_scores_30d",
    "build_size_report",
]
