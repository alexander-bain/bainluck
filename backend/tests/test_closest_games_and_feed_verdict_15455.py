"""Two-way guards for #15455 (Call 282 closest-games rule) and #15454 (Discover/container verdict)."""

from __future__ import annotations

import asyncio
import copy
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.dependencies.auth import get_optional_user  # noqa: E402
from app.main import app  # noqa: E402
from app.services.database import get_db, get_db_rw  # noqa: E402
from app.utils import request_cache as rc  # noqa: E402
from app.utils import roundup_containers as roundup_mod  # noqa: E402
from app.utils.principal_independent_cache import wire_decode  # noqa: E402
from app.utils.roundup_containers import (  # noqa: E402
    ROUNDUP_PRODUCERS,
    RoundupProducer,
    RoundupRefusal,
    _roundup_local_cache,
    add_roundup_feed_items,
    reset_roundup_cache_for_tests,
    serve_roundup,
)
from app.utils.window_events_closest import (  # noqa: E402
    CLOSEST_GAMES_TONIGHT_DEFINITION,
    CLOSEST_GAMES_TONIGHT_SLUG,
    MAX_CLOSEST_LEADER_PROBABILITY,
    build_window_events_closest_producer,
    produce_window_events_closest,
    select_closest_window_events,
    sports_day_window,
)


def _game_card(
    event_id: int,
    *,
    home: str = "Celtics",
    away: str = "Bucks",
    sport: str = "basketball_nba",
    home_prob: float,
    commence_time: datetime,
    observed_at: datetime,
    status: str = "scheduled",
) -> dict[str, Any]:
    away_prob = round(1.0 - home_prob, 4)
    return {
        "id": event_id,
        "sport": sport,
        "status": status,
        "commence_time": commence_time.isoformat(),
        "home_team": home,
        "away_team": away,
        "home_team_data": {
            "name": home,
            "short_name": home,
            "logo_small": f"https://cdn.example/{home.lower()}.png",
        },
        "away_team_data": {
            "name": away,
            "short_name": away,
            "logo_small": f"https://cdn.example/{away.lower()}.png",
        },
        "hero_probability": home_prob,
        "hero_probability_away": away_prob,
        "hero_probability_source": "blend",
        "hero_probability_observed_at": observed_at.isoformat(),
        "current_odds": {
            "home_probability": home_prob,
            "away_probability": away_prob,
            "captured_at": observed_at.isoformat(),
        },
        "source_mark": {
            "state": "blended",
            "sources": ["betting", "kalshi", "polymarket"],
            "reason": None,
        },
        "away_source_mark": {
            "state": "blended",
            "sources": ["betting", "kalshi", "polymarket"],
            "reason": None,
        },
    }


def _empty_async_session() -> Any:
    class _EmptyResult:
        def scalars(self) -> Any:
            return self

        def all(self) -> list[Any]:
            return []

    class _Sess:
        async def execute(self, *_a: Any, **_k: Any) -> _EmptyResult:
            return _EmptyResult()

        async def scalar(self, *_a: Any, **_k: Any) -> Any:
            return None

        async def rollback(self) -> None:
            return None

    return _Sess()


class _SeededRedis:
    def __init__(self) -> None:
        self.contents: dict[str, str] = {}
        self.ttls: dict[str, int] = {}

    async def get(self, key: str) -> str | None:
        return self.contents.get(key)

    async def mget(self, keys: list[str]) -> list[str | None]:
        return [self.contents.get(k) for k in keys]

    async def set(
        self,
        key: str,
        value: str,
        ex: int | None = None,
        nx: bool = False,
    ) -> bool:
        if nx and key in self.contents:
            return False
        self.contents[key] = value
        if ex is not None:
            self.ttls[key] = int(ex)
        return True

    async def setex(self, key: str, ttl: int, value: str) -> bool:
        self.contents[key] = value
        self.ttls[key] = int(ttl)
        return True

    async def hgetall(self, _key: str) -> dict[str, str]:
        return {}


def test_15455_definition_carries_closest_first_and_65_percent_cap() -> None:
    rule = CLOSEST_GAMES_TONIGHT_DEFINITION["rule"]
    assert rule["select"] == "lowest_leader_probabilities_closest_first"
    assert rule["max_leader_probability"] == pytest.approx(MAX_CLOSEST_LEADER_PROBABILITY)
    assert MAX_CLOSEST_LEADER_PROBABILITY == pytest.approx(0.65)
    assert rule["minimum"] == 4
    assert rule["count"] == 4


def test_15455_excludes_lopsided_games_and_refuses_below_four_qualifiers() -> None:
    now = datetime(2025, 11, 4, 22, 0, tzinfo=timezone.utc)
    w_start, w_end = sports_day_window(now)
    observed = now - timedelta(minutes=2)

    # 3 games <= 65% plus 4 lopsided games (> 65%, including 65.05% just above cap).
    cards = [
        _game_card(1, home="Lakers", away="Suns", home_prob=0.52, commence_time=w_start + timedelta(hours=14), observed_at=observed),
        _game_card(2, home="Celtics", away="Knicks", home_prob=0.58, commence_time=w_start + timedelta(hours=15), observed_at=observed),
        _game_card(3, home="Rangers", away="Devils", sport="icehockey_nhl", home_prob=0.65, commence_time=w_start + timedelta(hours=16), observed_at=observed),
        _game_card(4, home="Nuggets", away="Jazz", home_prob=0.6505, commence_time=w_start + timedelta(hours=17), observed_at=observed),
        _game_card(5, home="Heat", away="Wizards", home_prob=0.77, commence_time=w_start + timedelta(hours=18), observed_at=observed),
        _game_card(6, home="Oilers", away="Sharks", sport="icehockey_nhl", home_prob=0.84, commence_time=w_start + timedelta(hours=19), observed_at=observed),
        _game_card(7, home="Thunder", away="Hornets", home_prob=0.92, commence_time=w_start + timedelta(hours=20), observed_at=observed),
    ]

    refused = select_closest_window_events(cards, now=now, window_start=w_start, window_end=w_end)
    assert isinstance(refused, RoundupRefusal)
    assert refused.reasons == (("window", "eligible_3_below_minimum_4"),)


@pytest.mark.asyncio
async def test_15455_four_close_games_qualify_and_sort_closest_first() -> None:
    now = datetime(2025, 11, 4, 22, 0, tzinfo=timezone.utc)
    w_start, w_end = sports_day_window(now)
    observed = now - timedelta(minutes=2)

    cards = [
        _game_card(11, home="Celtics", away="Bucks", home_prob=0.61, commence_time=w_start + timedelta(hours=15), observed_at=observed),
        _game_card(12, home="Bruins", away="Maple Leafs", sport="icehockey_nhl", home_prob=0.53, commence_time=w_start + timedelta(hours=14), observed_at=observed),
        _game_card(13, home="Lakers", away="Suns", home_prob=0.51, commence_time=w_start + timedelta(hours=16), observed_at=observed),
        # Away side leads at exact 65% boundary:
        _game_card(14, home="Devils", away="Rangers", sport="icehockey_nhl", home_prob=0.35, commence_time=w_start + timedelta(hours=17), observed_at=observed),
        # Lopsided games are excluded from selection, but count toward tonight's '{n}':
        _game_card(15, home="Thunder", away="Pistons", home_prob=0.66, commence_time=w_start + timedelta(hours=18), observed_at=observed),
        _game_card(16, home="Warriors", away="Jazz", home_prob=0.92, commence_time=w_start + timedelta(hours=19), observed_at=observed),
    ]

    async def _load_cards(_db: Any, _ws: datetime, _we: datetime) -> list[dict[str, Any]]:
        return cards

    outcome = await produce_window_events_closest(
        CLOSEST_GAMES_TONIGHT_DEFINITION,
        None,
        now=now,
        load_cards=_load_cards,
    )
    assert not isinstance(outcome, RoundupRefusal)
    assert [m["id"] for m in outcome.members] == [13, 12, 11, 14]
    assert [r["event_id"] for r in outcome.rows] == [13, 12, 11, 14]
    assert [r["probability"] for r in outcome.rows] == pytest.approx([0.51, 0.53, 0.61, 0.65])
    assert outcome.footer == "The 4 closest of 6 games tonight"


def test_15455_twelve_eligible_five_close_counts_all_twelve_in_footer() -> None:
    """Fable's footer check: 12 eligible games tonight with 5 at or under 65% selects
    4 rows closest first and formats '{n}' as 12 (not 5).
    """
    now = datetime(2025, 11, 4, 22, 0, tzinfo=timezone.utc)
    w_start, w_end = sports_day_window(now)
    observed = now - timedelta(minutes=2)

    close_specs = [
        (301, "basketball_nba", 0.52),
        (302, "icehockey_nhl", 0.55),
        (303, "basketball_nba", 0.58),
        (304, "icehockey_nhl", 0.62),
        (305, "basketball_nba", 0.65),
    ]
    lopsided_specs = [
        (306, "basketball_nba", 0.66),
        (307, "icehockey_nhl", 0.71),
        (308, "basketball_nba", 0.75),
        (309, "icehockey_nhl", 0.80),
        (310, "basketball_nba", 0.85),
        (311, "icehockey_nhl", 0.90),
        (312, "basketball_nba", 0.94),
    ]
    cards = [
        _game_card(
            eid,
            home=f"Home{eid}",
            away=f"Away{eid}",
            sport=sport,
            home_prob=prob,
            commence_time=w_start + timedelta(hours=13, minutes=idx * 10),
            observed_at=observed,
        )
        for idx, (eid, sport, prob) in enumerate([*close_specs, *lopsided_specs])
    ]
    # Ineligible games must NOT inflate '{n}':
    unblended = _game_card(
        399,
        home="NoBlendHome",
        away="NoBlendAway",
        sport="basketball_nba",
        home_prob=0.51,
        commence_time=w_start + timedelta(hours=14),
        observed_at=observed,
    )
    unblended["hero_probability_source"] = "opening"
    tomorrow = _game_card(
        400,
        home="TomorrowHome",
        away="TomorrowAway",
        sport="basketball_nba",
        home_prob=0.51,
        commence_time=w_end + timedelta(hours=2),
        observed_at=observed,
    )
    cards.extend([unblended, tomorrow])

    res = select_closest_window_events(
        cards,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
        footer_template="The 4 closest of {n} games tonight",
    )
    assert not isinstance(res, RoundupRefusal)
    assert [r["event_id"] for r in res.rows] == [301, 302, 303, 304]
    assert [r["probability"] for r in res.rows] == pytest.approx([0.52, 0.55, 0.58, 0.62])
    assert res.footer == "The 4 closest of 12 games tonight"


async def _run_closest_db_slate(
    monkeypatch: pytest.MonkeyPatch,
    *,
    now: datetime,
    specs: list[tuple[int, int, float]],
    include_unblended_event: bool = False,
) -> tuple[Any, list[list[int]]]:
    """Run ``produce_window_events_closest`` on an in-memory SQLite slate via the DB precheck path."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.dialects.postgresql import ARRAY, JSONB
    from sqlalchemy.ext.compiler import compiles
    from sqlalchemy.orm import Session

    from app.models.models import Base, Event, OddsSnapshot, Sport, Team
    from app.routes import events as events_route
    from app.routes.containers import _hydrate_event_cards
    from app.utils import proven_duplicates as pd_mod
    from app.utils.aggregation import stamp_source_reading

    @compiles(JSONB, "sqlite")
    def _jsonb_sqlite(_t: Any, _c: Any, **_kw: Any) -> str:
        return "JSON"

    @compiles(ARRAY, "sqlite")
    def _array_sqlite(_t: Any, _c: Any, **_kw: Any) -> str:
        return "JSON"

    monkeypatch.setattr(events_route, "_team_cache", {})
    monkeypatch.setattr(events_route, "_team_cache_time", 0.0)

    tipoff = now + timedelta(hours=2)
    hero_read_at = now - timedelta(minutes=2)

    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)

    defn = {
        **CLOSEST_GAMES_TONIGHT_DEFINITION,
        "rule": {
            **CLOSEST_GAMES_TONIGHT_DEFINITION["rule"],
            "window": {
                "start": (now - timedelta(hours=1)).isoformat(),
                "end": (now + timedelta(hours=6)).isoformat(),
            },
        },
    }

    with Session(eng, expire_on_commit=False) as s:
        s.add(Sport(id=41, key="basketball_nba", name="NBA", group="Basketball"))
        s.add(Sport(id=42, key="icehockey_nhl", name="NHL", group="Ice Hockey"))
        next_tid = 1
        for idx, (eid, sp_id, prob) in enumerate(specs):
            hname = f"Home{eid}"
            aname = f"Away{eid}"
            for nm, abbr in ((hname, f"H{idx:02d}"), (aname, f"A{idx:02d}")):
                s.add(
                    Team(
                        id=next_tid,
                        sport_id=sp_id,
                        name=nm,
                        abbreviation=abbr,
                        primary_color="#112233",
                        logo_url=f"https://cdn.example/{abbr.lower()}.png",
                        logo_url_small=f"https://cdn.example/{abbr.lower()}-sm.png",
                    )
                )
                next_tid += 1
            sources: dict[str, Any] = {}
            for src_key in ("betting", "kalshi", "polymarket"):
                sources = stamp_source_reading(
                    sources, src_key, prob, now=hero_read_at, price_read_at=hero_read_at
                )
            s.add(
                Event(
                    id=eid,
                    sport_id=sp_id,
                    home_team_name=hname,
                    away_team_name=aname,
                    commence_time=tipoff + timedelta(minutes=idx),
                    status="scheduled",
                    win_probability_sources=sources,
                )
            )
        if include_unblended_event:
            s.add(
                Event(
                    id=599,
                    sport_id=41,
                    home_team_name="NoBlendH",
                    away_team_name="NoBlendA",
                    commence_time=tipoff + timedelta(minutes=30),
                    status="scheduled",
                    win_probability_sources={},
                )
            )
        s.commit()

        class _SqliteAsyncAdapter:
            def __init__(self, sess: Session) -> None:
                self._s = sess

            async def execute(self, statement: Any, *args: Any, **_kw: Any) -> Any:
                res = self._s.execute(statement, *args)
                for obj in list(self._s.identity_map.values()):
                    for attr in ("commence_time", "captured_at", "completed_at"):
                        val = getattr(obj, attr, None)
                        if isinstance(val, datetime) and val.tzinfo is None:
                            setattr(obj, attr, val.replace(tzinfo=timezone.utc))
                return res

        fake_db = _SqliteAsyncAdapter(s)
        hydrate_calls: list[list[int]] = []
        orig_fold = pd_mod.folded_card_numbers_batch

        async def _tracked_fold(db_arg: Any, events_arg: Any) -> dict[int, Any]:
            for obj in list(s.identity_map.values()):
                for attr in ("commence_time", "captured_at", "completed_at"):
                    val = getattr(obj, attr, None)
                    if isinstance(val, datetime) and val.tzinfo is None:
                        setattr(obj, attr, val.replace(tzinfo=timezone.utc))
            return await orig_fold(db_arg, list(events_arg))

        async def _tracked_hydrate(db_arg: Any, ids_arg: list[int]) -> tuple[dict[int, Any], dict]:
            hydrate_calls.append(list(ids_arg))
            return await _hydrate_event_cards(db_arg, ids_arg)

        monkeypatch.setattr("app.utils.proven_duplicates.folded_card_numbers_batch", _tracked_fold)
        monkeypatch.setattr("app.routes.containers._hydrate_event_cards", _tracked_hydrate)
        monkeypatch.setattr("app.routes.events._load_gei_percentiles", AsyncMock(return_value={}))
        monkeypatch.setattr(
            "app.routes.events.latest_odds_per_bookmaker_query",
            lambda event_ids: select(OddsSnapshot).where(OddsSnapshot.event_id.in_(event_ids)),
        )

        outcome = await produce_window_events_closest(defn, fake_db, now=now)
        return outcome, hydrate_calls


@pytest.mark.asyncio
async def test_15455_producer_db_twelve_eligible_five_close_counts_all_twelve_in_footer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """DB precheck path: 12 eligible games in DB with 5 at or under 65% only hydrates
    the 5 close games, selects 4 closest first, and preserves 'of 12' in the footer.
    """
    now = datetime(2025, 11, 4, 22, 0, tzinfo=timezone.utc)
    specs = [
        (501, 41, 0.52),
        (502, 42, 0.55),
        (503, 41, 0.58),
        (504, 42, 0.62),
        (505, 41, 0.65),
        (506, 42, 0.66),
        (507, 41, 0.71),
        (508, 42, 0.75),
        (509, 41, 0.80),
        (510, 42, 0.85),
        (511, 41, 0.90),
        (512, 42, 0.94),
    ]
    outcome, hydrate_calls = await _run_closest_db_slate(
        monkeypatch, now=now, specs=specs, include_unblended_event=True
    )
    assert not isinstance(outcome, RoundupRefusal)
    assert hydrate_calls == [[501, 502, 503, 504, 505]]
    assert [r["event_id"] for r in outcome.rows] == [501, 502, 503, 504]
    assert [r["probability"] for r in outcome.rows] == pytest.approx([0.52, 0.55, 0.58, 0.62])
    assert outcome.footer == "The 4 closest of 12 games tonight"


@pytest.mark.asyncio
async def test_15455_producer_db_narrowed_league_counts_all_nine_in_league_footer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Fable's narrowed-league check: 9 NBA games (5 at or under 65%, 4 above 65%) plus
    3 NHL games (1 close, 2 above 65%) narrows to NBA and formats 'of 9 NBA games tonight'
    in BOTH the DB producer path and the full-card selector path.
    """
    now = datetime(2025, 11, 4, 22, 0, tzinfo=timezone.utc)
    # Sport 41 = basketball_nba (9 games: 5 close <= 0.65, 4 lopsided > 0.65)
    # Sport 42 = icehockey_nhl (3 games: 1 close <= 0.65 at 0.51 triggers 3 NBA + 1 NHL -> narrows to NBA; 2 lopsided > 0.65)
    specs = [
        (601, 41, 0.52),
        (602, 41, 0.55),
        (603, 41, 0.58),
        (604, 41, 0.62),
        (605, 41, 0.65),
        (606, 41, 0.68),
        (607, 41, 0.74),
        (608, 41, 0.81),
        (609, 41, 0.90),
        (610, 42, 0.51),
        (611, 42, 0.72),
        (612, 42, 0.86),
    ]
    outcome, hydrate_calls = await _run_closest_db_slate(
        monkeypatch, now=now, specs=specs, include_unblended_event=True
    )
    assert not isinstance(outcome, RoundupRefusal)
    assert hydrate_calls == [[601, 602, 603, 604, 605, 610]]
    assert outcome.title == "The closest NBA games tonight"
    assert [r["event_id"] for r in outcome.rows] == [601, 602, 603, 604]
    assert [r["probability"] for r in outcome.rows] == pytest.approx([0.52, 0.55, 0.58, 0.62])
    assert outcome.footer == "The 4 closest of 9 NBA games tonight"

    # Match the full-card selector path identically:
    w_start, w_end = sports_day_window(now)
    observed = now - timedelta(minutes=2)
    selector_cards = [
        _game_card(
            eid,
            home=f"Home{eid}",
            away=f"Away{eid}",
            sport="basketball_nba" if sp_id == 41 else "icehockey_nhl",
            home_prob=prob,
            commence_time=now + timedelta(hours=2, minutes=idx),
            observed_at=observed,
        )
        for idx, (eid, sp_id, prob) in enumerate(specs)
    ]
    sel = select_closest_window_events(
        selector_cards,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
        footer_template="The 4 closest of {n} games tonight",
    )
    assert not isinstance(sel, RoundupRefusal)
    assert sel.title == outcome.title
    assert [r["event_id"] for r in sel.rows] == [r["event_id"] for r in outcome.rows]
    assert sel.footer == outcome.footer == "The 4 closest of 9 NBA games tonight"


@pytest.mark.asyncio
async def test_15454_discover_and_container_share_one_verdict_both_directions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the read-time container would refuse, Discover must not serve a cached or
    stale-resurrected card; when it succeeds, Discover serves it and the container returns 200.
    """
    saved_producers = dict(ROUNDUP_PRODUCERS)
    now_dt = datetime.now(timezone.utc)
    w_start, w_end = sports_day_window(now_dt)
    remaining_s = max(120.0, (w_end - now_dt).total_seconds())
    tipoff = w_start + (now_dt - w_start) + timedelta(seconds=remaining_s * 0.5)
    if tipoff >= w_end:
        tipoff = w_end - timedelta(minutes=1)
    observed = now_dt - timedelta(minutes=2)

    four_close_games = [
        _game_card(201, home="Celtics", away="Knicks", sport="basketball_nba", home_prob=0.52, commence_time=tipoff, observed_at=observed),
        _game_card(202, home="Lakers", away="Suns", sport="basketball_nba", home_prob=0.56, commence_time=tipoff + timedelta(minutes=1), observed_at=observed),
        _game_card(203, home="Rangers", away="Devils", sport="icehockey_nhl", home_prob=0.59, commence_time=tipoff + timedelta(minutes=2), observed_at=observed),
        _game_card(204, home="Avalanche", away="Wild", sport="icehockey_nhl", home_prob=0.64, commence_time=tipoff + timedelta(minutes=3), observed_at=observed),
    ]
    lopsided_game = _game_card(
        205,
        home="Thunder",
        away="Jazz",
        sport="basketball_nba",
        home_prob=0.92,
        commence_time=tipoff + timedelta(minutes=4),
        observed_at=observed,
    )

    state = {"cards": list(four_close_games)}

    async def _load_cards(_db: Any, _ws: datetime, _we: datetime) -> list[dict[str, Any]]:
        return list(state["cards"])

    closest_prod = build_window_events_closest_producer(
        CLOSEST_GAMES_TONIGHT_DEFINITION,
        enabled=lambda: True,
        load_cards=_load_cards,
    )

    # Provide enough standing/ordinary cards (>= seat_floor) across diverse topics
    # so Discover builds a full 20-card page with roundup-closest-games-tonight seated.
    cats = ("tech", "politics", "entertainment", "economics", "science")
    scored_futures = [
        {
            "type": "futures",
            "score": 80.0 - idx,
            "reason": f"Market {idx}",
            "headline": f"Market {idx}",
            "data": {
                "id": 9800 + idx,
                "name": f"Open Market {idx}",
                "status": "open",
                "category": cats[idx % len(cats)],
                "llm_sport_category": cats[idx % len(cats)],
                "top_outcomes": [
                    {"id": 98000 + idx * 2, "name": "Yes", "probability": 0.45},
                    {"id": 98000 + idx * 2 + 1, "name": "No", "probability": 0.55},
                ],
            },
        }
        for idx in range(15)
    ]

    redis = _SeededRedis()
    session = _empty_async_session()

    async def _mock_db():
        yield session

    async def _mock_user():
        return None

    async def _mock_redis():
        return redis

    app.dependency_overrides[get_db] = _mock_db
    app.dependency_overrides[get_db_rw] = _mock_db
    app.dependency_overrides[get_optional_user] = _mock_user

    def _closest_in_feed(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [
            it
            for it in items
            if (it.get("data") or {}).get("id") == "roundup:closest-games-tonight"
            or ((it.get("data") or {}).get("collection_ref") or {}).get("slug")
            == CLOSEST_GAMES_TONIGHT_SLUG
        ]

    try:
        ROUNDUP_PRODUCERS.clear()
        ROUNDUP_PRODUCERS[CLOSEST_GAMES_TONIGHT_SLUG] = closest_prod
        reset_roundup_cache_for_tests()

        monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
        monkeypatch.setenv("CLOSEST_GAMES_TONIGHT_ENABLED", "true")
        monkeypatch.setenv("CONTAINER_MACHINERY_SLICE1_ENABLED", "false")
        monkeypatch.setattr("app.utils.roundup_containers.ensure_optional_roundup_candidates", lambda: None)
        monkeypatch.setattr("app.utils.feed_collections.feed_collections_enabled", lambda **kw: False)
        monkeypatch.setattr("app.utils.theme_collection_ref.theme_collection_refs_enabled", lambda **kw: False)
        monkeypatch.setattr(rc, "get_shared_async_redis", _mock_redis)
        monkeypatch.setattr(rc, "schedule_background", lambda coro: asyncio.ensure_future(coro))
        monkeypatch.setattr(
            "app.routes.feed._score_futures",
            AsyncMock(side_effect=lambda *_a, **_k: copy.deepcopy(scored_futures)),
        )
        monkeypatch.setattr(
            "app.routes.feed._score_sports_mode_futures",
            AsyncMock(return_value=[]),
        )

        with patch("app.main.init_db", new_callable=AsyncMock):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                # 1. With 4 close games <= 65%: Discover serves the card AND container returns 200.
                resp_ok = await ac.get("/api/feed?limit=20&event_pct=0.15")
                assert resp_ok.status_code == 200
                body_ok = resp_ok.json()
                assert len(_closest_in_feed(body_ok["items"])) == 1
                container_ok = await ac.get(f"/api/containers/{CLOSEST_GAMES_TONIGHT_SLUG}")
                assert container_ok.status_code == 200
                assert [m["id"] for m in container_ok.json()["sections"][0]["members"]] == [
                    201,
                    202,
                    203,
                    204,
                ]

                await asyncio.sleep(0)
                await asyncio.sleep(0)

                # Confirm Discover actually cached a response/page_base payload holding the card.
                import json as _json

                cached_blobs = []
                for k, v in redis.contents.items():
                    if k.startswith(("feed_cache:", "feed:")):
                        raw = wire_decode(v) if isinstance(v, bytes) else v
                        decoded = _json.loads(raw)
                        if isinstance(decoded, dict) and any(
                            (it.get("data") or {}).get("id") == "roundup:closest-games-tonight"
                            for it in (decoded.get("items") or [])
                        ):
                            cached_blobs.append(k)
                assert cached_blobs

                # 2. Slate drops to 3 qualifying games + 1 lopsided (92%) game, while
                # Discover response/page caches STILL hold the old serialized card and the
                # container cache expires. Neither Discover nor container may serve it.
                state["cards"] = list(four_close_games[:3]) + [lopsided_game]
                _roundup_local_cache.clear()
                for k in list(redis.contents):
                    if CLOSEST_GAMES_TONIGHT_SLUG in k:
                        redis.contents.pop(k, None)

                container_refused = await ac.get(f"/api/containers/{CLOSEST_GAMES_TONIGHT_SLUG}")
                assert container_refused.status_code == 404

                resp_cached_after_refusal = await ac.get("/api/feed?limit=20&event_pct=0.15")
                assert resp_cached_after_refusal.status_code == 200
                assert _closest_in_feed(resp_cached_after_refusal.json()["items"]) == []

                # Even with a last-good Redis snapshot present (timeout/budget path),
                # add_roundup_feed_items must not resurrect a time-boxed-tonight card.
                saved_produce = closest_prod.produce

                async def _boom(_db: Any) -> Any:
                    raise RuntimeError("simulated container read failure")

                closest_prod = RoundupProducer(
                    slug=closest_prod.slug,
                    name=closest_prod.name,
                    kind=closest_prod.kind,
                    category=closest_prod.category,
                    section_title=closest_prod.section_title,
                    footer=closest_prod.footer,
                    produce=_boom,
                    membership=closest_prod.membership,
                    relations=closest_prod.relations,
                    level=closest_prod.level,
                    rule=closest_prod.rule,
                    tag=closest_prod.tag,
                    story_key=closest_prod.story_key,
                    enabled=closest_prod.enabled,
                )
                ROUNDUP_PRODUCERS[CLOSEST_GAMES_TONIGHT_SLUG] = closest_prod
                redis.contents[f"roundup_last_good:v1:{CLOSEST_GAMES_TONIGHT_SLUG}"] = (
                    '{"feed_item": {"type": "bundle", "data": {"id": "roundup:closest-games-tonight"}}, '
                    '"container_payload": {"state": "published"}, "built_at": '
                    + str(time.time() - 3600.0)
                    + "}"
                )
                _roundup_local_cache.clear()
                with pytest.raises(RuntimeError, match="simulated container read failure"):
                    await serve_roundup(CLOSEST_GAMES_TONIGHT_SLUG, session)
                rebuilt = await add_roundup_feed_items(session, [])
                assert _closest_in_feed(rebuilt) == []

                # 3. Restore 4 close games -> Discover and container both recover together.
                ROUNDUP_PRODUCERS[CLOSEST_GAMES_TONIGHT_SLUG] = RoundupProducer(
                    slug=closest_prod.slug,
                    name=closest_prod.name,
                    kind=closest_prod.kind,
                    category=closest_prod.category,
                    section_title=closest_prod.section_title,
                    footer=closest_prod.footer,
                    produce=saved_produce,
                    membership=closest_prod.membership,
                    relations=closest_prod.relations,
                    level=closest_prod.level,
                    rule=closest_prod.rule,
                    tag=closest_prod.tag,
                    story_key=closest_prod.story_key,
                    enabled=closest_prod.enabled,
                )
                state["cards"] = list(four_close_games)
                _roundup_local_cache.clear()
                for k in list(redis.contents):
                    if "roundup" in k:
                        redis.contents.pop(k, None)

                resp_recovered = await ac.get("/api/feed?limit=20&event_pct=0.15")
                assert resp_recovered.status_code == 200
                served_cards = _closest_in_feed(resp_recovered.json()["items"])
                assert len(served_cards) == 1
                served_card = served_cards[0]
                assert [it["data"]["id"] for it in served_card["data"]["items"]] == [
                    201,
                    202,
                    203,
                    204,
                ]
                container_recovered = await ac.get(f"/api/containers/{CLOSEST_GAMES_TONIGHT_SLUG}")
                assert container_recovered.status_code == 200
                assert [m["id"] for m in container_recovered.json()["sections"][0]["members"]] == [
                    201,
                    202,
                    203,
                    204,
                ]
    finally:
        app.dependency_overrides.clear()
        ROUNDUP_PRODUCERS.clear()
        ROUNDUP_PRODUCERS.update(saved_producers)
        reset_roundup_cache_for_tests()
        roundup_mod._roundup_local_cache.clear()
