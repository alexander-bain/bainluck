"""Tests for the reusable ``window_events_closest`` producer kind and the
``roundup-closest-games-tonight`` definition (#6 in ``docs/containers/catalog-2026-11.md``).

Covers Alex's rulings B, C, D on NOW #11852:
* Ruling B: ``containers.kind`` stays the subject type (``"roundup"``) while the
  stored definition carries ``membership: "time-boxed-tonight"``.
* Ruling C: ``window: "sports-day"`` is 6 AM–6 AM ET (``America/New_York``).
* Ruling D: built as a stored definition over the reusable ``window_events_closest``
  producer kind so another container of that shape is a definition, not a deploy.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Sequence
from unittest.mock import AsyncMock, patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import Session


@compiles(JSONB, "sqlite")
def _jsonb_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


@compiles(ARRAY, "sqlite")
def _array_on_sqlite(type_, compiler, **kw):  # pragma: no cover - DDL shim
    return "JSON"


from app.models.models import Base, Event, OddsSnapshot, Sport, Team  # noqa: E402
from app.routes.containers import _hydrate_event_cards, get_container  # noqa: E402
from app.utils.aggregation import stamp_source_reading  # noqa: E402
from app.utils.feed_cache import dumps_feed_cache  # noqa: E402
from app.utils.hero_probability import resolve_hero  # noqa: E402
from app.utils.roundup_containers import (  # noqa: E402
    ROUNDUP_PRODUCERS,
    RoundupRefusal,
    compose_roundup_feed_item,
    reset_roundup_cache_for_tests,
    roundup_container_id,
    roundup_feed_items,
    roundup_revision,
)
from app.utils.source_mark import quote_source_mark  # noqa: E402
from app.utils.window_events_closest import (  # noqa: E402
    CLOSEST_GAMES_TONIGHT_DEFINITION,
    CLOSEST_GAMES_TONIGHT_PRODUCER,
    CLOSEST_GAMES_TONIGHT_SLUG,
    PRODUCER_KIND_WINDOW_EVENTS_CLOSEST,
    _extract_blended_leader,
    build_window_events_closest_producer,
    is_event_eligible_for_window,
    load_container_definition,
    produce_window_events_closest,
    select_closest_window_events,
    sports_day_window,
)


def _game_card(
    event_id: int,
    *,
    home: str = "Celtics",
    away: str = "Knicks",
    sport: str = "basketball_nba",
    status: str = "scheduled",
    commence_time: str = "2026-11-04T00:30:00+00:00",
    home_prob: float | None = 0.54,
    away_prob: float | None = 0.46,
    hero_source: str | None = "blend",
    hero_observed_at: str | None = "2026-11-03T22:15:00+00:00",
    home_crest: str | None = "https://cdn.example/home.png",
    away_crest: str | None = "https://cdn.example/away.png",
    home_score: int | None = None,
    away_score: int | None = None,
    captured_at: str = "2026-11-03T22:00:00+00:00",
) -> dict[str, Any]:
    card: dict[str, Any] = {
        "id": event_id,
        "home_team": home,
        "away_team": away,
        "home_team_name": home,
        "away_team_name": away,
        "sport": sport,
        "status": status,
        "commence_time": commence_time,
        "home_score": home_score,
        "away_score": away_score,
        "home_team_data": {"short_name": home, "logo_small": home_crest} if home_crest else {},
        "away_team_data": {"short_name": away, "logo_small": away_crest} if away_crest else {},
        "hero_probability": home_prob,
        "hero_probability_away": away_prob,
        "current_odds": {
            "home_probability": home_prob,
            "away_probability": away_prob,
            "captured_at": captured_at,
        },
    }
    if hero_source is not None:
        card["hero_probability_source"] = hero_source
    if hero_observed_at is not None:
        card["hero_probability_observed_at"] = hero_observed_at
    return card


def _card_loader_for(cards: Sequence[Mapping[str, Any]]):
    async def _load(_db: Any, _start: datetime, _end: datetime) -> Sequence[Mapping[str, Any]]:
        return list(cards)

    return _load


class _AsyncSessionAdapter:
    """Thin async wrapper around an in-memory SQLite ``Session`` for ``_hydrate_event_cards``."""

    def __init__(self, session: Session) -> None:
        self._s = session

    async def execute(self, statement: Any, *args: Any, **kwargs: Any) -> Any:
        res = self._s.execute(statement, *args)
        for obj in list(self._s.identity_map.values()):
            for attr in ("commence_time", "captured_at", "completed_at"):
                val = getattr(obj, attr, None)
                if isinstance(val, datetime) and val.tzinfo is None:
                    setattr(obj, attr, val.replace(tzinfo=timezone.utc))
        return res


def test_stored_definition_carries_membership_and_kind_per_ruling_b():
    """Ruling B + D: stored definition has membership='time-boxed-tonight' and kind='roundup'."""
    defn = CLOSEST_GAMES_TONIGHT_DEFINITION
    assert defn["slug"] == CLOSEST_GAMES_TONIGHT_SLUG == "roundup-closest-games-tonight"
    assert defn["membership"] == "time-boxed-tonight"
    assert defn["kind"] == "roundup"
    assert defn["name"] == "The closest games tonight"
    assert defn["category"] == "sports"
    assert defn["section_title"] == "The 4 closest games"
    assert defn["footer"] == "The 4 closest of {n} games tonight"
    assert defn["rule"]["producer"] == PRODUCER_KIND_WINDOW_EVENTS_CLOSEST
    assert defn["rule"]["window"] == "sports-day"
    assert defn["rule"]["minimum"] == 4
    assert defn["rule"]["count"] == 4
    assert defn["rule"]["relation"] == "exact"
    assert defn["rule"]["refusal"] == "all-or-nothing"

    assert CLOSEST_GAMES_TONIGHT_PRODUCER.slug == CLOSEST_GAMES_TONIGHT_SLUG
    assert CLOSEST_GAMES_TONIGHT_PRODUCER.membership == "time-boxed-tonight"
    assert CLOSEST_GAMES_TONIGHT_PRODUCER.kind == "roundup"
    assert ROUNDUP_PRODUCERS.get(CLOSEST_GAMES_TONIGHT_SLUG) is CLOSEST_GAMES_TONIGHT_PRODUCER


def test_sports_day_window_is_6am_to_6am_et_per_ruling_c():
    """Ruling C: the sports day runs 6 AM to 6 AM America/New_York."""
    # Tue Nov 3, 2026 at 7:00 PM EST (2026-11-04 00:00 UTC) -> Nov 3 06:00 EST to Nov 4 06:00 EST.
    evening_utc = datetime(2026, 11, 4, 0, 0, tzinfo=timezone.utc)
    start_utc, end_utc = sports_day_window(evening_utc)
    assert start_utc == datetime(2026, 11, 3, 11, 0, tzinfo=timezone.utc)
    assert end_utc == datetime(2026, 11, 4, 11, 0, tzinfo=timezone.utc)

    # Wed Nov 4, 2026 at 1:30 AM EST (06:30 UTC, still before 6 AM ET) -> same Nov 3 sports day.
    after_midnight_et = datetime(2026, 11, 4, 6, 30, tzinfo=timezone.utc)
    start_late, end_late = sports_day_window(after_midnight_et)
    assert (start_late, end_late) == (start_utc, end_utc)

    # Wed Nov 4, 2026 at 6:00 AM EST (11:00 UTC) -> rolls into Nov 4 sports day.
    next_morning_et = datetime(2026, 11, 4, 11, 0, tzinfo=timezone.utc)
    start_next, end_next = sports_day_window(next_morning_et)
    assert start_next == datetime(2026, 11, 4, 11, 0, tzinfo=timezone.utc)
    assert end_next == datetime(2026, 11, 5, 11, 0, tzinfo=timezone.utc)


def test_selects_four_lowest_blended_leaders_and_orders_closest_first():
    """#6 / Call 282 member rule: from tonight's eligible set with blended leader <= 65%,
    pick the 4 closest games, shown closest first, and format '{n}' with the eligible count.
    """
    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)  # 5:00 PM EST
    w_start, w_end = sports_day_window(now)

    cards = [
        # 7 eligible games in tonight's sports day (including a live game and a late 1:30 AM ET tipoff)
        _game_card(101, home="Lakers", away="Suns", home_prob=0.51, away_prob=0.49, commence_time="2026-11-04T03:00:00+00:00"),
        _game_card(102, home="Celtics", away="Bucks", home_prob=0.61, away_prob=0.39, commence_time="2026-11-04T00:30:00+00:00"),
        _game_card(103, home="Rangers", away="Devils", sport="icehockey_nhl", status="live", home_score=2, away_score=2, home_prob=0.46, away_prob=0.54, commence_time="2026-11-03T21:00:00+00:00"),
        _game_card(104, home="Avalanche", away="Wild", sport="icehockey_nhl", home_prob=0.58, away_prob=0.42, commence_time="2026-11-04T06:30:00+00:00"),  # 1:30 AM ET (inside sports day!)
        _game_card(105, home="Thunder", away="Pistons", home_prob=0.63, away_prob=0.37, commence_time="2026-11-04T01:00:00+00:00"),
        _game_card(106, home="Bruins", away="Maple Leafs", sport="icehockey_nhl", home_prob=0.64, away_prob=0.36, commence_time="2026-11-04T00:00:00+00:00"),
        _game_card(107, home="Warriors", away="Kings", home_prob=0.65, away_prob=0.35, commence_time="2026-11-04T03:30:00+00:00"),
        # 8) Lopsided game (> 65%) excluded from selection, but still counts toward tonight's '{n}':
        _game_card(108, home="Nuggets", away="Jazz", home_prob=0.78, away_prob=0.22, commence_time="2026-11-04T02:00:00+00:00"),
        # Ineligible games that must be excluded from both selection and '{n}':
        # 1) Tomorrow's sports day (after 6 AM ET Nov 4)
        _game_card(201, home="Heat", away="Bulls", home_prob=0.505, away_prob=0.495, commence_time="2026-11-04T12:00:00+00:00"),
        # 2) Finished game
        _game_card(202, home="Cavs", away="Magic", status="completed", home_prob=0.505, away_prob=0.495, commence_time="2026-11-03T18:00:00+00:00"),
        # 3) Missing away crest
        _game_card(203, home="Spurs", away="Rockets", away_crest=None, home_prob=0.505, away_prob=0.495, commence_time="2026-11-04T01:00:00+00:00"),
        # 4) pro_minor league
        _game_card(204, home="Bears", away="Wolf Pack", sport="icehockey_ahl", home_prob=0.505, away_prob=0.495, commence_time="2026-11-04T01:00:00+00:00"),
        # 5) Live game with null scores on both sides
        _game_card(205, home="Napoli", away="Juventus", status="live", home_score=None, away_score=None, home_prob=0.505, away_prob=0.495, commence_time="2026-11-03T21:00:00+00:00"),
        # 6) Three-way soccer game with withheld away_probability=None (#6960)
        _game_card(206, home="Arsenal", away="Chelsea", sport="soccer_epl", home_prob=0.505, away_prob=None, commence_time="2026-11-04T01:00:00+00:00"),
    ]

    result = select_closest_window_events(
        cards,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
        footer_template="The 4 closest of {n} games tonight",
    )
    assert not isinstance(result, RoundupRefusal)
    # 4 closest leaders <= 0.65 are 101 (0.51), 103 (0.54 Devils), 104 (0.58), 102 (0.61);
    # ordered closest first -> [101 (0.51), 103 (0.54), 104 (0.58), 102 (0.61)].
    assert [m["id"] for m in result.members] == [101, 103, 104, 102]
    assert [m["type"] for m in result.members] == ["event", "event", "event", "event"]
    assert [r["event_id"] for r in result.rows] == [101, 103, 104, 102]
    assert [r["probability"] for r in result.rows] == [0.51, 0.54, 0.58, 0.61]
    assert result.rows[3]["label"] == "Bucks at Celtics: Celtics"
    assert result.rows[1]["label"] == "Devils at Rangers: Devils"
    assert result.footer == "The 4 closest of 8 games tonight"


@pytest.mark.asyncio
async def test_fewer_than_four_eligible_games_refuses_and_404s_unavailable(monkeypatch):
    """#6 minimum=4: fewer than 4 eligible games -> RoundupRefusal, no feed card, and 404 unavailable."""
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "false")
    monkeypatch.setenv("CLOSEST_GAMES_TONIGHT_ENABLED", "true")
    reset_roundup_cache_for_tests()

    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    three_games = [
        _game_card(101, home_prob=0.52, away_prob=0.48),
        _game_card(102, home_prob=0.55, away_prob=0.45),
        _game_card(103, home_prob=0.59, away_prob=0.41),
    ]
    outcome = await produce_window_events_closest(
        CLOSEST_GAMES_TONIGHT_DEFINITION,
        None,
        now=now,
        load_cards=_card_loader_for(three_games),
    )
    assert isinstance(outcome, RoundupRefusal)

    # Register a test producer pinned to `now` on the closest-games slug and verify 404 unavailable.
    pinned_producer = build_window_events_closest_producer(
        CLOSEST_GAMES_TONIGHT_DEFINITION,
        enabled=lambda: True,
        now_fn=lambda: now,
        load_cards=_card_loader_for(three_games),
    )
    monkeypatch.setitem(ROUNDUP_PRODUCERS, CLOSEST_GAMES_TONIGHT_SLUG, pinned_producer)

    with pytest.raises(HTTPException) as exc:
        await get_container(
            slug=CLOSEST_GAMES_TONIGHT_SLUG, db=None
        )
    assert exc.value.status_code == 404
    assert exc.value.detail == {
        "state": "unavailable",
        "slug": CLOSEST_GAMES_TONIGHT_SLUG,
    }


@pytest.mark.asyncio
async def test_reusable_producer_serves_container_and_second_definition_without_new_code(
    monkeypatch,
):
    """Ruling D: a second definition using ``producer: window_events_closest`` works
    from its definition alone, and the served container matches the feed card's 4
    members and revision.
    """
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    monkeypatch.setenv("CONTAINERS_READ_CACHE_ENABLED", "true")
    monkeypatch.setenv("NFL_DIVISION_ROUNDUP_ENABLED", "false")
    monkeypatch.setattr("app.utils.roundup_containers._roundup_local_cache", {})

    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    five_games = [
        _game_card(301, home="Celtics", away="Knicks", sport="basketball_nba", home_prob=0.52, away_prob=0.48),
        _game_card(302, home="Lakers", away="Suns", sport="basketball_nba", home_prob=0.56, away_prob=0.44),
        _game_card(303, home="Bucks", away="Heat", sport="basketball_nba", home_prob=0.60, away_prob=0.40),
        _game_card(304, home="Nuggets", away="Warriors", sport="basketball_nba", home_prob=0.64, away_prob=0.36),
        _game_card(305, home="Rangers", away="Devils", sport="icehockey_nhl", home_prob=0.51, away_prob=0.49),
    ]
    celtics = five_games[0]
    observed_at = celtics["hero_probability_observed_at"]
    celtics["source_mark"] = quote_source_mark(
        [{"key": "kalshi", "probability": 0.52, "observed_at": observed_at}]
    )
    celtics["away_source_mark"] = quote_source_mark(
        [{"key": "kalshi", "probability": 0.48, "observed_at": observed_at}]
    )
    five_games[1]["away_source_mark"] = quote_source_mark(
        [{"key": "kalshi", "probability": 0.44, "observed_at": None}]
    )
    load_tonight = AsyncMock(return_value=five_games)

    pinned_tonight = build_window_events_closest_producer(
        CLOSEST_GAMES_TONIGHT_DEFINITION,
        enabled=lambda: True,
        now_fn=lambda: now,
        load_cards=load_tonight,
    )
    monkeypatch.setitem(ROUNDUP_PRODUCERS, CLOSEST_GAMES_TONIGHT_SLUG, pinned_tonight)

    # A second definition using the same reusable producer kind (filtered to NBA only):
    second_def = {
        "slug": "roundup-closest-nba-games-tonight",
        "membership": "time-boxed-tonight",
        "kind": "roundup",
        "name": "The closest NBA games tonight",
        "category": "nba",
        "tag": "NBA",
        "section_title": "The 4 closest NBA games",
        "footer": "The 4 closest of {n} NBA games tonight",
        "rule": {
            "producer": "window_events_closest",
            "window": "sports-day",
            "league": "nba",
            "count": 4,
            "minimum": 4,
            "relation": "exact",
            "refusal": "all-or-nothing",
        },
    }
    second_producer = build_window_events_closest_producer(
        second_def,
        enabled=lambda: True,
        now_fn=lambda: now,
        load_cards=_card_loader_for(five_games),
    )
    monkeypatch.setitem(ROUNDUP_PRODUCERS, second_def["slug"], second_producer)

    # 1. All-sports closest games tonight drops odd-league NHL 305 (#15084) and refills NBA 304 -> [304, 303, 302, 301],
    # and updates title/section_title/subtitle to name NBA truthfully.
    served_tonight = await get_container(slug=CLOSEST_GAMES_TONIGHT_SLUG, db=None)
    assert served_tonight["state"] == "published"
    assert served_tonight["slug"] == CLOSEST_GAMES_TONIGHT_SLUG
    assert served_tonight["container"]["name"] == "The closest NBA games tonight"
    assert served_tonight["sections"][0]["title"] == "The 4 closest NBA games"
    assert served_tonight["subtitle"] == "The 4 closest NBA games tonight"
    assert served_tonight["container"]["id"] == roundup_container_id(CLOSEST_GAMES_TONIGHT_SLUG)
    assert served_tonight["container"]["kind"] == "roundup"
    assert [m["id"] for m in served_tonight["sections"][0]["members"]] == [301, 302, 303, 304]
    assert served_tonight["revision"] == roundup_revision([301, 302, 303, 304])
    served_celtics = served_tonight["sections"][0]["members"][0]["card"]
    assert served_celtics["source_mark"] == celtics["source_mark"]
    assert served_celtics["away_source_mark"] == celtics["away_source_mark"]

    # 2. NBA-only definition excludes NHL game 305 and picks [301 (0.52), 302 (0.56), 303 (0.60), 304 (0.64)] of 4 NBA games.
    served_nba = await get_container(slug=second_def["slug"], db=None)
    assert served_nba["state"] == "published"
    assert served_nba["subtitle"] == "The 4 closest of 4 NBA games tonight"
    assert [m["id"] for m in served_nba["sections"][0]["members"]] == [301, 302, 303, 304]
    assert served_nba["revision"] == roundup_revision([301, 302, 303, 304])

    # 3. roundup_feed_items includes both definitions with matching collection_ref revisions and event items.
    feed_items = await roundup_feed_items(None)
    by_slug = {it["data"]["collection_ref"]["slug"]: it for it in feed_items}
    assert set(by_slug) == {CLOSEST_GAMES_TONIGHT_SLUG, second_def["slug"]}
    tonight_card = by_slug[CLOSEST_GAMES_TONIGHT_SLUG]
    assert tonight_card["data"]["collection_ref"]["revision"] == served_tonight["revision"]
    assert tonight_card["data"]["roundup"]["footer"] == served_tonight["subtitle"]
    assert [it["type"] for it in tonight_card["data"]["items"]] == ["event"] * 4
    assert [it["data"]["id"] for it in tonight_card["data"]["items"]] == [301, 302, 303, 304]
    load_tonight.assert_awaited_once()
    rows = {r["event_id"]: r for r in tonight_card["data"]["roundup"]["rows"]}
    assert rows[301]["source_mark"] == celtics["source_mark"]
    assert rows[302]["source_mark"] == {
        "state": "none",
        "sources": [],
        "reason": "source_evidence_incomplete",
    }


@pytest.mark.asyncio
async def test_row_probability_equals_event_page_hero_through_hydrate_event_cards_and_refuses_books_only(
    monkeypatch: pytest.MonkeyPatch,
):
    """Through ``_hydrate_event_cards`` on a fake session:
    1. Each round-up row probability comes from ``resolve_hero`` (``hero_probability`` /
       ``hero_probability_away`` on the hydrated event card — the same function that
       produces the event page's hero number), NOT from the books-only ``current_odds``.
    2. Each row's ``observed_at`` equals ``hero_probability_observed_at`` (the hero's
       blend stamp), NOT ``current_odds.captured_at``.
    3. Games whose ``hero_probability_source`` is ``"opening"``, ``"final_unresolved"``,
       ``"settled"``, or absent (books-only ``current_odds``) are refused while
       blended siblings survive.
    """
    now = datetime.now(timezone.utc)
    tipoff = now + timedelta(hours=2)
    hero_read_at = now - timedelta(minutes=3)
    hero_stamp = hero_read_at.isoformat()
    polymarket_read_at = now - timedelta(minutes=4)
    actual_reads = {
        "betting": None,
        "kalshi": hero_read_at,
        "polymarket": polymarket_read_at,
    }
    odds_captured_dt = now - timedelta(minutes=10)

    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)

    sport_id = 41
    team_pairs = [
        (401, "Boston Celtics", "Celtics", "New York Knicks", "Knicks", 0.56, 0.72, "scheduled", None),
        (402, "Los Angeles Lakers", "Lakers", "Phoenix Suns", "Suns", 0.52, 0.68, "scheduled", None),
        (403, "Milwaukee Bucks", "Bucks", "Miami Heat", "Heat", 0.43, 0.65, "scheduled", None),
        (404, "Denver Nuggets", "Nuggets", "Minnesota Timberwolves", "Timberwolves", 0.60, 0.75, "scheduled", None),
        # Event 405 has NO win_probability_sources and no opening -> resolve_hero is None (absent):
        (405, "Golden State Warriors", "Warriors", "Sacramento Kings", "Kings", None, 0.505, "scheduled", None),
        # Event 406 has an opening line but no admitted current source:
        (406, "Dallas Mavericks", "Mavericks", "Houston Rockets", "Rockets", None, 0.501, "scheduled", 0.502),
        # Event 407 has a finished status with no scores and a blend -> hero_probability_source == "final_unresolved":
        (407, "Cleveland Cavaliers", "Cavaliers", "Orlando Magic", "Magic", 0.503, 0.503, "completed", None),
    ]

    def _portable_odds_query(event_ids):
        return select(OddsSnapshot).where(OddsSnapshot.event_id.in_(event_ids))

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

    with (
        patch("app.routes.events._load_gei_percentiles", new=AsyncMock(return_value={})),
        patch("app.routes.events.latest_odds_per_bookmaker_query", new=_portable_odds_query),
        patch("app.routes.events._team_cache", {}),
        patch("app.routes.events._team_cache_time", 0.0),
        Session(eng, expire_on_commit=False) as s,
    ):
        s.add(Sport(id=sport_id, key="basketball_nba", name="NBA", group="Basketball"))
        next_team_id = 1
        for (
            eid,
            home_full,
            home_short,
            away_full,
            away_short,
            blend_home,
            book_home,
            ev_status,
            opening_home,
        ) in team_pairs:
            for full_name, short_name in ((home_full, home_short), (away_full, away_short)):
                s.add(
                    Team(
                        id=next_team_id,
                        sport_id=sport_id,
                        name=full_name,
                        abbreviation=short_name[:3].upper(),
                        logo_url=f"https://cdn.example/{short_name.lower()}.png",
                        logo_url_small=f"https://cdn.example/{short_name.lower()}-sm.png",
                    )
                )
                next_team_id += 1
            sources = {}
            if blend_home is not None:
                for key, read_at in actual_reads.items():
                    sources = stamp_source_reading(
                        sources, key, blend_home, now=hero_read_at, price_read_at=read_at
                    )
            s.add(
                Event(
                    id=eid,
                    sport_id=sport_id,
                    home_team_name=home_full,
                    away_team_name=away_full,
                    commence_time=tipoff,
                    status=ev_status,
                    win_probability_sources=sources,
                    opening_home_probability=opening_home,
                    opening_away_probability=(round(1.0 - opening_home, 4) if opening_home is not None else None),
                )
            )
            s.add(
                OddsSnapshot(
                    event_id=eid,
                    bookmaker="fanduel",
                    home_win_probability=book_home,
                    away_win_probability=round(1.0 - book_home, 4),
                    captured_at=odds_captured_dt,
                )
            )
        s.commit()

        fake_db = _AsyncSessionAdapter(s)
        hydrated_cards, failed = await _hydrate_event_cards(
            fake_db, [401, 402, 403, 404, 405, 406, 407]
        )
        assert failed == {}
        # #12824: a raw book and historical opening cannot supply a current chance.
        assert hydrated_cards[405]["current_odds"]["home_probability"] is None
        assert "hero_probability" not in hydrated_cards[405]
        assert "hero_probability" not in hydrated_cards[406]
        assert _extract_blended_leader(hydrated_cards[406]) is None
        # A real blend on an unresolved finished game keeps its honest label.
        assert hydrated_cards[407]["hero_probability_source"] == "final_unresolved"
        assert hydrated_cards[407]["hero_probability"] == pytest.approx(0.503)
        assert _extract_blended_leader(hydrated_cards[407]) is None

        outcome = await produce_window_events_closest(defn, fake_db, now=now)
        assert not isinstance(outcome, RoundupRefusal)
        # Events 405 (raw book), 406 (opening), and 407 (final_unresolved) are refused
        # while the 4 blended siblings [402, 401, 403, 404] survive closest first:
        assert outcome.footer == "The 4 closest of 4 games tonight"
        assert [r["event_id"] for r in outcome.rows] == [402, 401, 403, 404]

        # Every row's probability equals resolve_hero(event)'s leader and its observed_at
        # equals hero_probability_observed_at (not current_odds.captured_at):
        for row, member in zip(outcome.rows, outcome.members):
            eid = row["event_id"]
            ev = s.get(Event, eid)
            hero = resolve_hero(ev)
            assert hero is not None
            assert hero.source == "blend"
            expected_leader = max(hero.home_probability, hero.away_probability)
            card_leader = max(
                member["card"]["hero_probability"],
                member["card"]["hero_probability_away"],
            )
            assert row["probability"] == pytest.approx(expected_leader)
            assert row["probability"] == pytest.approx(card_leader)
            assert row["observed_at"] == member["card"]["hero_probability_observed_at"] == hero_stamp
            assert row["observed_at"] != hydrated_cards[eid]["current_odds"]["captured_at"]
            key = (
                "source_mark"
                if hero.home_probability > hero.away_probability
                else "away_source_mark"
            )
            assert row["source_mark"] == member["card"][key] == hydrated_cards[eid][key]
        # Specifically for 403 (home=0.43, away=0.57 in blend vs 0.65 home in books):
        row_403 = next(r for r in outcome.rows if r["event_id"] == 403)
        assert row_403["probability"] == pytest.approx(0.57)
        assert row_403["label"] == "Miami Heat at Milwaukee Bucks: Miami Heat"
        mark = row_403["source_mark"]
        assert mark["state"] == "blend"
        assert [
            (s["key"], s["probability"], s["observed_at"]) for s in mark["sources"]
        ] == [
            ("kalshi", 0.57, hero_stamp.replace("+00:00", "Z")),
            ("polymarket", 0.57, polymarket_read_at.isoformat().replace("+00:00", "Z")),
            ("betting", 0.57, None),
        ]
        card = compose_roundup_feed_item(CLOSEST_GAMES_TONIGHT_PRODUCER, outcome)
        feed_wire = json.loads(dumps_feed_cache({"items": [card]}))
        assert row_403 in feed_wire["items"][0]["data"]["roundup"]["rows"]

        # If any candidate event fails card hydration, produce_window_events_closest
        # refuses all-or-nothing rather than silently omitting the failed game:
        monkeypatch.setattr(
            "app.routes.containers._hydrate_event_cards",
            lambda _db, _ids: _async_return(
                (
                    {k: v for k, v in hydrated_cards.items() if k != 404},
                    {404: "hydration_error"},
                )
            ),
        )
        refused_on_hydration_failure = await produce_window_events_closest(
            defn, fake_db, now=now
        )
        assert isinstance(refused_on_hydration_failure, RoundupRefusal)
        assert refused_on_hydration_failure.reasons == (("window", "hydrate_failed_1"),)


async def _async_return(val):
    return val


def test_opening_and_final_unresolved_refused_while_blended_sibling_survives():
    """``_extract_blended_leader`` and ``select_closest_window_events`` accept only
    ``hero_probability_source == "blend"`` and refuse ``opening``, ``final_unresolved``,
    ``settled``, and absent sources, reading ``observed_at`` from ``hero_probability_observed_at``.
    """
    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    w_start, w_end = sports_day_window(now)
    hero_stamp = "2026-11-03T22:19:45+00:00"
    odds_stamp = "2026-11-03T19:00:00+00:00"

    cards = [
        # Non-blend sources with closer numbers (0.501–0.504) that must be refused:
        _game_card(501, home="Mavs", away="Rockets", home_prob=0.501, away_prob=0.499, hero_source="opening", hero_observed_at=hero_stamp, captured_at=odds_stamp),
        _game_card(502, home="Cavs", away="Magic", home_prob=0.502, away_prob=0.498, hero_source="final_unresolved", hero_observed_at=hero_stamp, captured_at=odds_stamp),
        _game_card(503, home="Nets", away="Hawks", home_prob=1.0, away_prob=0.0, hero_source="settled", hero_observed_at=hero_stamp, captured_at=odds_stamp),
        _game_card(504, home="Pacers", away="Bulls", home_prob=0.504, away_prob=0.496, hero_source=None, hero_observed_at=hero_stamp, captured_at=odds_stamp),
        # 4 blended siblings that survive:
        _game_card(511, home="Celtics", away="Knicks", home_prob=0.52, away_prob=0.48, hero_source="blend", hero_observed_at=hero_stamp, captured_at=odds_stamp),
        _game_card(512, home="Lakers", away="Suns", home_prob=0.55, away_prob=0.45, hero_source="blend", hero_observed_at=hero_stamp, captured_at=odds_stamp),
        _game_card(513, home="Bucks", away="Heat", home_prob=0.58, away_prob=0.42, hero_source="blend", hero_observed_at=hero_stamp, captured_at=odds_stamp),
        _game_card(514, home="Nuggets", away="Warriors", home_prob=0.61, away_prob=0.39, hero_source="blend", hero_observed_at=hero_stamp, captured_at=odds_stamp),
    ]

    for refused_id in (501, 502, 503, 504):
        card = next(c for c in cards if c["id"] == refused_id)
        assert _extract_blended_leader(card) is None

    result = select_closest_window_events(
        cards,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
    )
    assert not isinstance(result, RoundupRefusal)
    assert [r["event_id"] for r in result.rows] == [511, 512, 513, 514]
    assert result.footer == "The 4 closest of 4 games tonight"
    for row in result.rows:
        assert row["observed_at"] == hero_stamp
        assert row["observed_at"] != odds_stamp


@pytest.mark.parametrize(
    ("home_prob", "away_prob", "mark_key"),
    [
        (0.5, 0.5, "source_mark"),
        (0.502, 0.498, "source_mark"),
        (0.498, 0.502, "away_source_mark"),
    ],
)
def test_tied_display_keeps_the_mark_for_the_exact_leader(home_prob, away_prob, mark_key):
    # Exact 50/50 tie and whole-number-rounded 50/50 tie refuse to name a single
    # leader on the row (#11941):
    card = _game_card(
        599,
        home="Celtics",
        away="Knicks",
        home_prob=home_prob,
        away_prob=away_prob,
    )
    card["source_mark"] = quote_source_mark(
        [
            {"key": "kalshi", "probability": home_prob + 0.01},
            {"key": "polymarket", "probability": home_prob - 0.01},
        ]
    )
    card["away_source_mark"] = quote_source_mark(
        [
            {"key": "kalshi", "probability": away_prob - 0.01},
            {"key": "polymarket", "probability": away_prob + 0.01},
        ]
    )
    assert _extract_blended_leader(card) == (
        max(home_prob, away_prob),
        "Knicks and Celtics",
        "Knicks at Celtics",
        card["hero_probability_observed_at"],
        card[mark_key],
    )


def test_window_events_closest_validates_narrative_copy_against_blend(tmp_path):
    """#12148: window_events_closest loader, producer builder, and selector run
    _validate_narrative_copy and refuse 'Bain Luck blend' or any banned narrative term.
    """
    bad_def = {
        **CLOSEST_GAMES_TONIGHT_DEFINITION,
        "footer": "Bain Luck blend · the 4 closest of {n} games tonight",
    }
    bad_file = tmp_path / "bad-closest-games.json"
    bad_file.write_text(json.dumps(bad_def), encoding="utf-8")

    with pytest.raises(ValueError, match="blend"):
        load_container_definition(bad_file)

    with pytest.raises(ValueError, match="blend"):
        build_window_events_closest_producer(bad_def)

    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    w_start, w_end = sports_day_window(now)
    with pytest.raises(ValueError, match="blend"):
        select_closest_window_events(
            [],
            now=now,
            window_start=w_start,
            window_end=w_end,
            footer_template="Bain Luck blend · the 4 closest of {n} games tonight",
        )


@pytest.mark.asyncio
async def test_shortlist_preselects_closest_12_before_hydrating_20_plus_slate(
    monkeypatch: pytest.MonkeyPatch,
):
    """#11259: with 20+ eligible games tonight, shortlist the closest 12 before
    calling ``_hydrate_event_cards``, fold once, preserve exact top-4 order, and
    report all 20 eligible games in the footer.
    """
    from app.routes import events as events_route
    from app.utils import proven_duplicates as pd_mod

    monkeypatch.setattr(events_route, "_team_cache", {})
    monkeypatch.setattr(events_route, "_team_cache_time", 0.0)

    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    tipoff = now + timedelta(hours=2)
    hero_read_at = now - timedelta(minutes=2)

    eng = create_engine("sqlite://")
    Base.metadata.create_all(eng)

    sport_id = 42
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
        s.add(Sport(id=sport_id, key="basketball_nba", name="NBA", group="Basketball"))
        next_team_id = 1
        # 20 eligible blended games: event 601 (0.515) through 620 (0.648),
        # intentionally inserted in reverse closeness so the DB order disagrees
        # with the closeness shortlist.
        for idx in range(20):
            eid = 620 - idx
            # idx=19 -> eid=601 -> home_prob=0.515; idx=0 -> eid=620 -> 0.648
            home_prob = round(0.648 - idx * 0.007, 4)
            home_name = f"HomeTeam{eid}"
            away_name = f"AwayTeam{eid}"
            for nm, abbr in ((home_name, f"H{idx:02d}"), (away_name, f"A{idx:02d}")):
                s.add(
                    Team(
                        id=next_team_id,
                        sport_id=sport_id,
                        name=nm,
                        abbreviation=abbr,
                        primary_color="#112233",
                        logo_url=f"https://cdn.example/{abbr.lower()}.png",
                        logo_url_small=f"https://cdn.example/{abbr.lower()}-sm.png",
                    )
                )
                next_team_id += 1
            sources = {}
            for src_key in ("betting", "kalshi", "polymarket"):
                sources = stamp_source_reading(
                    sources, src_key, home_prob, now=hero_read_at, price_read_at=hero_read_at
                )
            s.add(
                Event(
                    id=eid,
                    sport_id=sport_id,
                    home_team_name=home_name,
                    away_team_name=away_name,
                    commence_time=tipoff + timedelta(minutes=idx),
                    status="scheduled",
                    win_probability_sources=sources,
                )
            )

        # Ineligible / unblended games that must NOT consume the 12-game shortlist:
        # 701: unblended (no win_probability_sources)
        # 702: pro_minor league (has crests + 0.501 blend; excluded solely by pro_minor check)
        # 703: completed game excluded by status filter
        from app.utils.league_classification import get_league_class

        assert get_league_class("basketball_nbl") == "pro_minor"
        s.add(Sport(id=43, key="basketball_nbl", name="NBL", group="Basketball"))
        for nm, abbr in (("HomeTeam702", "H702"), ("AwayTeam702", "A702")):
            s.add(
                Team(
                    id=next_team_id,
                    sport_id=43,
                    name=nm,
                    abbreviation=abbr,
                    primary_color="#112233",
                    logo_url=f"https://cdn.example/{abbr.lower()}.png",
                    logo_url_small=f"https://cdn.example/{abbr.lower()}-sm.png",
                )
            )
            next_team_id += 1
        for extra_id, sp_id, st, src, c_time in (
            (701, sport_id, "scheduled", {}, tipoff),
            (
                702,
                43,
                "scheduled",
                stamp_source_reading({}, "betting", 0.501, now=hero_read_at, price_read_at=hero_read_at),
                tipoff,
            ),
            (
                703,
                sport_id,
                "completed",
                stamp_source_reading({}, "betting", 0.501, now=hero_read_at, price_read_at=hero_read_at),
                tipoff,
            ),
        ):
            s.add(
                Event(
                    id=extra_id,
                    sport_id=sp_id,
                    home_team_name=f"HomeTeam{extra_id}",
                    away_team_name=f"AwayTeam{extra_id}",
                    commence_time=c_time,
                    status=st,
                    win_probability_sources=src,
                )
            )
        s.commit()

        fake_db = _AsyncSessionAdapter(s)
        hydrate_calls: list[list[int]] = []
        fold_batches: list[list[int]] = []

        orig_fold = pd_mod.folded_card_numbers_batch

        async def _tracked_fold(db_arg: Any, events_arg: Any) -> dict[int, Any]:
            for obj in list(s.identity_map.values()):
                for attr in ("commence_time", "captured_at", "completed_at"):
                    val = getattr(obj, attr, None)
                    if isinstance(val, datetime) and val.tzinfo is None:
                        setattr(obj, attr, val.replace(tzinfo=timezone.utc))
            evs_list = list(events_arg)
            fold_batches.append([int(getattr(ev, "id", 0)) for ev in evs_list])
            return await orig_fold(db_arg, evs_list)

        async def _tracked_hydrate(db_arg: Any, ids_arg: list[int]) -> tuple[dict[int, Any], dict]:
            hydrate_calls.append(list(ids_arg))
            return await _hydrate_event_cards(db_arg, ids_arg)

        def _portable_odds_query(event_ids):
            return select(OddsSnapshot).where(OddsSnapshot.event_id.in_(event_ids))

        monkeypatch.setattr("app.utils.proven_duplicates.folded_card_numbers_batch", _tracked_fold)
        monkeypatch.setattr("app.routes.containers._hydrate_event_cards", _tracked_hydrate)
        monkeypatch.setattr("app.routes.events._load_gei_percentiles", AsyncMock(return_value={}))
        monkeypatch.setattr("app.routes.events.latest_odds_per_bookmaker_query", _portable_odds_query)

        outcome = await produce_window_events_closest(defn, fake_db, now=now)
        assert not isinstance(outcome, RoundupRefusal)
        # First fold evaluates the 20 pre-eligible events once for shortlist selection;
        # second fold runs inside _hydrate_event_cards only for the 12 shortlisted IDs.
        assert [len(b) for b in fold_batches] == [20, 12]
        assert len(hydrate_calls) == 1
        assert len(hydrate_calls[0]) == 12
        # Closest 12 of [601..620] are 601..612, never 613..620 or 701..703:
        assert set(hydrate_calls[0]) == set(range(601, 613))
        # Closest 4 ordered closest leader prob first: [601 (0.515), 602 (0.522), 603 (0.529), 604 (0.536)]:
        assert [r["event_id"] for r in outcome.rows] == [601, 602, 603, 604]
        assert outcome.footer == "The 4 closest of 20 games tonight"


def test_15084_drops_singleton_league_outlier_without_refill():
    """3 NBA + 1 NCAAB with no 4th NBA in pool drops the odd NCAAB game and names NBA (#15084 / Call 217)."""
    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    w_start, w_end = sports_day_window(now)
    cards = [
        _game_card(801, home="Celtics", away="Knicks", sport="basketball_nba", home_prob=0.55, away_prob=0.45, commence_time="2026-11-04T00:00:00+00:00"),
        _game_card(802, home="Lakers", away="Suns", sport="basketball_nba", home_prob=0.58, away_prob=0.42, commence_time="2026-11-04T02:00:00+00:00"),
        _game_card(803, home="Duke", away="UNC", sport="basketball_ncaab", home_prob=0.51, away_prob=0.49, commence_time="2026-11-04T01:00:00+00:00"),
        _game_card(804, home="Bucks", away="Heat", sport="basketball_nba", home_prob=0.61, away_prob=0.39, commence_time="2026-11-04T01:30:00+00:00"),
    ]
    result = select_closest_window_events(
        cards,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
        footer_template="The 4 closest of {n} games tonight",
    )
    assert not isinstance(result, RoundupRefusal)
    assert [m["id"] for m in result.members] == [801, 802, 804]
    assert result.title == "The closest NBA games tonight"
    assert result.sections[0]["title"] == "The 3 closest NBA games"
    assert result.footer == "The 3 closest NBA games tonight"


def test_15084_drops_singleton_league_outlier_and_refills_shared_league():
    """3 NBA + 1 NCAAB refills with a 4th NBA game and names NBA truthfully when 5 NBA exist (#15084 / Call 217)."""
    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    w_start, w_end = sports_day_window(now)
    cards = [
        _game_card(811, home="Celtics", away="Knicks", sport="basketball_nba", home_prob=0.53, away_prob=0.47, commence_time="2026-11-04T00:00:00+00:00"),
        _game_card(812, home="Lakers", away="Suns", sport="basketball_nba", home_prob=0.56, away_prob=0.44, commence_time="2026-11-04T02:00:00+00:00"),
        _game_card(813, home="Duke", away="UNC", sport="basketball_ncaab", home_prob=0.51, away_prob=0.49, commence_time="2026-11-04T01:00:00+00:00"),
        _game_card(814, home="Bucks", away="Heat", sport="basketball_nba", home_prob=0.60, away_prob=0.40, commence_time="2026-11-04T01:30:00+00:00"),
        _game_card(815, home="Nuggets", away="Warriors", sport="basketball_nba", home_prob=0.63, away_prob=0.37, commence_time="2026-11-04T03:00:00+00:00"),
        _game_card(816, home="Spurs", away="Rockets", sport="basketball_nba", home_prob=0.65, away_prob=0.35, commence_time="2026-11-04T03:30:00+00:00"),
    ]
    result = select_closest_window_events(
        cards,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
        footer_template="The 4 closest of {n} games tonight",
    )
    assert not isinstance(result, RoundupRefusal)
    assert [m["id"] for m in result.members] == [811, 812, 814, 815]
    assert result.title == "The closest NBA games tonight"
    assert result.sections[0]["title"] == "The 4 closest NBA games"
    assert result.footer == "The 4 closest of 5 NBA games tonight"


def test_15084_drops_singleton_outlier_on_three_game_group_and_keeps_two_by_two():
    """Call 217 majority-not-all guard in both directions:
    - 2 NBA + 1 NCAAB -> 2 NBA
    - 3 NBA + 2 NHL (5-game group) -> 3 NBA (or refilled NBA)
    - 2 NBA + 2 NHL -> keeps all 4 intact
    - 2 NBA + 2 NHL + 1 NCAAB (5-game mixed group) -> keeps all 5 intact.
    """
    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    w_start, w_end = sports_day_window(now)

    three = [
        _game_card(821, home="Celtics", away="Knicks", sport="basketball_nba", home_prob=0.54, away_prob=0.46, commence_time="2026-11-04T00:00:00+00:00"),
        _game_card(822, home="Lakers", away="Suns", sport="basketball_nba", home_prob=0.57, away_prob=0.43, commence_time="2026-11-04T02:00:00+00:00"),
        _game_card(823, home="Duke", away="UNC", sport="basketball_ncaab", home_prob=0.51, away_prob=0.49, commence_time="2026-11-04T01:00:00+00:00"),
    ]
    res_three = select_closest_window_events(
        three,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=3,
        minimum=3,
        footer_template="The 3 closest of {n} games tonight",
    )
    assert not isinstance(res_three, RoundupRefusal)
    assert [m["id"] for m in res_three.members] == [821, 822]
    assert res_three.title == "The closest NBA games tonight"
    assert res_three.footer == "The 2 closest NBA games tonight"

    five_lopsided = [
        _game_card(841, home="Celtics", away="Knicks", sport="basketball_nba", home_prob=0.54, away_prob=0.46, commence_time="2026-11-04T00:00:00+00:00"),
        _game_card(842, home="Lakers", away="Suns", sport="basketball_nba", home_prob=0.57, away_prob=0.43, commence_time="2026-11-04T02:00:00+00:00"),
        _game_card(843, home="Bucks", away="Heat", sport="basketball_nba", home_prob=0.60, away_prob=0.40, commence_time="2026-11-04T01:00:00+00:00"),
        _game_card(844, home="Rangers", away="Devils", sport="icehockey_nhl", home_prob=0.51, away_prob=0.49, commence_time="2026-11-04T01:30:00+00:00"),
        _game_card(845, home="Bruins", away="Maple Leafs", sport="icehockey_nhl", home_prob=0.52, away_prob=0.48, commence_time="2026-11-04T02:30:00+00:00"),
    ]
    res_five_lopsided = select_closest_window_events(
        five_lopsided,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=5,
        minimum=5,
        footer_template="The 5 closest of {n} games tonight",
    )
    assert not isinstance(res_five_lopsided, RoundupRefusal)
    assert [m["id"] for m in res_five_lopsided.members] == [841, 842, 843]
    assert res_five_lopsided.title == "The closest NBA games tonight"
    assert res_five_lopsided.footer == "The 3 closest NBA games tonight"

    balanced = [
        _game_card(831, home="Celtics", away="Knicks", sport="basketball_nba", home_prob=0.54, away_prob=0.46, commence_time="2026-11-04T00:00:00+00:00"),
        _game_card(832, home="Lakers", away="Suns", sport="basketball_nba", home_prob=0.57, away_prob=0.43, commence_time="2026-11-04T02:00:00+00:00"),
        _game_card(833, home="Rangers", away="Devils", sport="icehockey_nhl", home_prob=0.51, away_prob=0.49, commence_time="2026-11-04T01:00:00+00:00"),
        _game_card(834, home="Bruins", away="Maple Leafs", sport="icehockey_nhl", home_prob=0.60, away_prob=0.40, commence_time="2026-11-04T01:30:00+00:00"),
    ]
    res_balanced = select_closest_window_events(
        balanced,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
        footer_template="The 4 closest of {n} games tonight",
    )
    assert not isinstance(res_balanced, RoundupRefusal)
    assert [m["id"] for m in res_balanced.members] == [833, 831, 832, 834]
    assert res_balanced.title is None
    assert res_balanced.footer == "The 4 closest of 4 games tonight"

    five_mixed = balanced + [
        _game_card(835, home="Duke", away="UNC", sport="basketball_ncaab", home_prob=0.63, away_prob=0.37, commence_time="2026-11-04T03:00:00+00:00"),
    ]
    res_five_mixed = select_closest_window_events(
        five_mixed,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=5,
        minimum=5,
        footer_template="The 5 closest of {n} games tonight",
    )
    assert not isinstance(res_five_mixed, RoundupRefusal)
    assert [m["id"] for m in res_five_mixed.members] == [833, 831, 832, 834, 835]
    assert res_five_mixed.title is None
    assert res_five_mixed.footer == "The 5 closest of 5 games tonight"


def test_758c_excludes_draw_priced_sports_and_three_outcome_cards() -> None:
    """Ruling 758: C: closest games tonight shows two-outcome games only.

    Draw-priced sports (soccer, MLS, EPL, UEFA, FIFA) and any card carrying a
    draw probability or non-two outcome count must be excluded even when both
    home and away blended probabilities are present and <= 65%, and must not
    inflate ``{n}`` in the footer.
    """
    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    w_start, w_end = sports_day_window(now)

    two_outcome_cards = [
        _game_card(901, home="Celtics", away="Knicks", sport="basketball_nba", home_prob=0.54, away_prob=0.46),
        _game_card(902, home="Lakers", away="Suns", sport="basketball_nba", home_prob=0.57, away_prob=0.43),
        _game_card(903, home="Rangers", away="Devils", sport="icehockey_nhl", home_prob=0.60, away_prob=0.40),
        _game_card(904, home="Bruins", away="Maple Leafs", sport="icehockey_nhl", home_prob=0.63, away_prob=0.37),
        _game_card(905, home="Nuggets", away="Jazz", sport="basketball_nba", home_prob=0.78, away_prob=0.22),
    ]
    draw_priced_cards = [
        # Three-way soccer games with both home & away probabilities <= 0.65:
        _game_card(911, home="Arsenal", away="Chelsea", sport="soccer_epl", home_prob=0.44, away_prob=0.31),
        _game_card(912, home="LAFC", away="Seattle", sport="soccer_usa_mls", home_prob=0.41, away_prob=0.33),
        _game_card(913, home="Inter", away="Bayern", sport="soccer_uefa_champs_league", home_prob=0.39, away_prob=0.35),
        _game_card(914, home="Brazil", away="France", sport="soccer_fifa_world_cup", home_prob=0.38, away_prob=0.36),
        # Explicit draw_probability / 3-outcome markers on a generic sport card:
        {**_game_card(915, home="Team A", away="Team B", sport="basketball_nba", home_prob=0.45, away_prob=0.30), "draw_probability": 0.25},
        {**_game_card(916, home="Team C", away="Team D", sport="basketball_nba", home_prob=0.45, away_prob=0.30), "outcome_count": 3},
        {**_game_card(917, home="Team E", away="Team F", sport="basketball_nba", home_prob=0.45, away_prob=0.30), "current_odds": {"draw_probability": 0.25}},
    ]

    for card in two_outcome_cards:
        assert is_event_eligible_for_window(card, now, w_start, w_end) is True
    for card in draw_priced_cards:
        assert is_event_eligible_for_window(card, now, w_start, w_end) is False

    result = select_closest_window_events(
        draw_priced_cards + two_outcome_cards,
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
        footer_template="The 4 closest of {n} games tonight",
    )
    assert not isinstance(result, RoundupRefusal)
    assert [m["id"] for m in result.members] == [901, 902, 903, 904]
    assert result.footer == "The 4 closest of 5 games tonight"

    # With only 3 two-outcome games left, soccer games cannot backfill the minimum of 4.
    refused = select_closest_window_events(
        draw_priced_cards + two_outcome_cards[:3],
        now=now,
        window_start=w_start,
        window_end=w_end,
        count=4,
        minimum=4,
        footer_template="The 4 closest of {n} games tonight",
    )
    assert isinstance(refused, RoundupRefusal)
    assert refused.reasons == (("window", "eligible_3_below_minimum_4"),)


@pytest.mark.asyncio
async def test_758c_producer_db_excludes_draw_priced_sports_before_hydration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Ruling 758: C: DB precheck rejects draw-priced sports before fold/hydration."""
    from app.routes import events as events_route
    from app.utils import proven_duplicates as pd_mod

    monkeypatch.setattr(events_route, "_team_cache", {})
    monkeypatch.setattr(events_route, "_team_cache_time", 0.0)

    now = datetime(2026, 11, 3, 22, 0, tzinfo=timezone.utc)
    tipoff = now + timedelta(hours=2)
    hero_read_at = now - timedelta(minutes=2)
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

    def _build_session(*, include_fourth_nba: bool):
        eng = create_engine("sqlite://")
        Base.metadata.create_all(eng)
        s = Session(eng, expire_on_commit=False)
        s.add(Sport(id=51, key="basketball_nba", name="NBA", group="Basketball"))
        s.add(Sport(id=52, key="soccer_epl", name="EPL", group="Soccer"))
        s.add(Sport(id=53, key="soccer_usa_mls", name="MLS", group="Soccer"))

        nba_specs = [
            (951, "Celtics", "Knicks", 0.54),
            (952, "Lakers", "Suns", 0.57),
            (953, "Bucks", "Heat", 0.60),
        ]
        if include_fourth_nba:
            nba_specs.extend(
                [
                    (954, "Warriors", "Kings", 0.63),
                    (955, "Nuggets", "Jazz", 0.78),
                ]
            )
        soccer_specs = [
            (961, 52, "Arsenal", "Chelsea", 0.505),
            (962, 52, "Liverpool", "Everton", 0.508),
            (963, 53, "LAFC", "Seattle", 0.511),
            (964, 53, "Austin", "Dallas", 0.514),
        ]
        next_team_id = 1
        all_rows = [(eid, 51, home, away, prob) for eid, home, away, prob in nba_specs] + soccer_specs
        for eid, sp_id, home, away, prob in all_rows:
            for idx_side, nm in enumerate((home, away)):
                abbr = f"{nm[:2].upper()}{eid % 10}{idx_side}"
                s.add(
                    Team(
                        id=next_team_id,
                        sport_id=sp_id,
                        name=nm,
                        abbreviation=abbr,
                        primary_color="#112233",
                        logo_url=f"https://cdn.example/{abbr.lower()}.png",
                        logo_url_small=f"https://cdn.example/{abbr.lower()}-sm.png",
                    )
                )
                next_team_id += 1
            sources = {}
            for src_key in ("betting", "kalshi"):
                sources = stamp_source_reading(
                    sources, src_key, prob, now=hero_read_at, price_read_at=hero_read_at
                )
            s.add(
                Event(
                    id=eid,
                    sport_id=sp_id,
                    home_team_name=home,
                    away_team_name=away,
                    commence_time=tipoff + timedelta(minutes=eid - 950),
                    status="scheduled",
                    win_probability_sources=sources,
                )
            )
        s.commit()
        return s

    with _build_session(include_fourth_nba=True) as s:
        fake_db = _AsyncSessionAdapter(s)
        fold_ids: list[list[int]] = []
        hydrate_ids: list[list[int]] = []
        orig_fold = pd_mod.folded_card_numbers_batch

        async def _tracked_fold(db_arg: Any, events_arg: Any) -> dict[int, Any]:
            for obj in list(s.identity_map.values()):
                for attr in ("commence_time", "captured_at", "completed_at"):
                    val = getattr(obj, attr, None)
                    if isinstance(val, datetime) and val.tzinfo is None:
                        setattr(obj, attr, val.replace(tzinfo=timezone.utc))
            evs_list = list(events_arg)
            fold_ids.append(sorted(int(getattr(ev, "id", 0)) for ev in evs_list))
            return await orig_fold(db_arg, evs_list)

        async def _tracked_hydrate(db_arg: Any, ids_arg: list[int]) -> tuple[dict[int, Any], dict]:
            hydrate_ids.append(sorted(ids_arg))
            return await _hydrate_event_cards(db_arg, ids_arg)

        monkeypatch.setattr("app.utils.proven_duplicates.folded_card_numbers_batch", _tracked_fold)
        monkeypatch.setattr("app.routes.containers._hydrate_event_cards", _tracked_hydrate)
        monkeypatch.setattr("app.routes.events._load_gei_percentiles", AsyncMock(return_value={}))
        monkeypatch.setattr(
            "app.routes.events.latest_odds_per_bookmaker_query",
            lambda event_ids: select(OddsSnapshot).where(OddsSnapshot.event_id.in_(event_ids)),
        )

        outcome = await produce_window_events_closest(defn, fake_db, now=now)
        assert not isinstance(outcome, RoundupRefusal)
        assert [m["id"] for m in outcome.members] == [951, 952, 953, 954]
        assert outcome.footer == "The 4 closest of 5 games tonight"
        assert fold_ids == [[951, 952, 953, 954, 955], [951, 952, 953, 954]]
        assert hydrate_ids == [[951, 952, 953, 954]]

    with _build_session(include_fourth_nba=False) as s_short:
        monkeypatch.setattr(events_route, "_team_cache", {})
        monkeypatch.setattr(events_route, "_team_cache_time", 0.0)
        refused = await produce_window_events_closest(
            defn, _AsyncSessionAdapter(s_short), now=now
        )
        assert isinstance(refused, RoundupRefusal)
        assert refused.reasons == (("window", "eligible_3_below_minimum_4"),)


