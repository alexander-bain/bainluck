"""Contract tests for GET /api/events/{id} with seeded mock data.

Tests the full event detail response shape, related futures structure,
and game-markets sections when the DB returns pre-built event rows.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

from app.dependencies.auth import get_optional_user
from app.services.database import get_db, get_db_rw


def _make_event(
    id: int = 1,
    home_team: str = "Celtics",
    away_team: str = "76ers",
    status: str = "live",
    sport_key: str = "basketball_nba",
    home_prob: float = 0.65,
    home_score: int | None = 88,
    away_score: int | None = 82,
    opening_home_spread: float | None = -4.5,
):
    event = MagicMock()
    event.id = id
    event.external_id = f"ext-{id}"
    event.home_team_name = home_team
    event.away_team_name = away_team
    event.status = status
    event.sport_key = sport_key
    event.sport_id = 1
    event.sport = MagicMock()
    event.sport.key = sport_key
    event.sport.name = "Basketball"
    event.commence_time = datetime.now(timezone.utc) - timedelta(hours=1)
    event.completed_at = None
    event.home_score = home_score
    event.away_score = away_score
    event.win_probability_sources = {
        "betting": {"value": home_prob, "home_probability": home_prob},
        "espn": 0.62,
    }
    event.current_home_probability = home_prob
    event.current_away_probability = 1 - home_prob
    event.espn_game_id = None
    event.espn_id = f"espn-{id}"
    event.espn_data = None
    event.espn_win_prob_home = 0.62
    event.game_clock = "6:32"
    event.period = "3rd Quarter"
    event.broadcast_info = "ESPN"
    event.event_tags = ["narrative:rivalry", "legacy:ignored"]
    event.pulse_score = None
    event.pulse_label = None
    event.excite_index = None
    event.raw_ei = None
    event.ei_metadata = None
    event.home_team_id = None
    event.away_team_id = None
    event.llm_gender = None
    event.llm_level = "professional"
    event.llm_league = "NBA"
    event.llm_importance = "regular"
    event.opening_home_probability = 0.58
    event.opening_away_probability = 0.42
    event.opening_favorite = home_team
    # #5414: set explicitly, and not only so the assertions below have a value to
    # pin. These are MagicMock attributes — left unset they are truthy mocks, so
    # a serializer that reads them raises TypeError inside `float()` rather than
    # serving a wrong number. A fixture narrower than the row does not fail
    # softly here; it fails as a 500 that reads like a route bug.
    event.opening_home_spread = opening_home_spread
    event.opening_over_under = 210.5
    event.box_score_data = {
        "players": [
            {"name": "Jayson Tatum", "team": home_team, "points": 31},
        ],
    }
    return event


def _make_futures_market(
    id: int = 100,
    name: str = "NBA Championship Winner 2025-26",
    source: str = "kalshi",
    sport_category: str = "basketball",
    leader_name: str = "Celtics",
    leader_prob: float = 0.25,
):
    market = MagicMock()
    market.id = id
    market.name = name
    market.source = source
    market.status = "open"
    market.llm_sport_category = sport_category
    market.market_tier = 1
    market.category = "championship"
    market.event_id = None
    market.sport_id = 1
    market.volume_24h = 5000.0
    market.commence_time = datetime.now(timezone.utc) - timedelta(hours=1)
    market.resolution_date = datetime.now(timezone.utc) + timedelta(days=60)
    market.image_url = None
    market.hook_description = None
    market.external_id = f"{source}-{id}"
    market.canonical_market_key = None
    market.outcome_count = 10
    market.group_id = None
    market.group_type = None
    market.market_type = None
    return market


def _make_outcome(
    id: int = 1,
    name: str = "Celtics",
    probability: float = 0.25,
    market_id: int = 100,
    is_winner=None,
    resolution_source=None,
):
    outcome = MagicMock()
    outcome.id = id
    outcome.name = name
    outcome.probability = probability
    outcome.current_probability = probability
    outcome.market_id = market_id
    outcome.opening_probability = probability - 0.05
    outcome.is_winner = is_winner
    outcome.resolution_source = resolution_source
    return outcome


def _make_event_detail_session(event=None, snapshots=None, futures=None, outcomes=None):
    """Create a mock DB session that routes queries to the right data."""
    session = AsyncMock()

    def make_scalar_result(data):
        result = MagicMock()
        result.scalar_one_or_none.return_value = data
        result.scalars.return_value.all.return_value = [data] if data else []
        result.scalars.return_value.first.return_value = data
        result.fetchall.return_value = []
        result.all.return_value = []
        result.first.return_value = None
        return result

    def make_list_result(data):
        result = MagicMock()
        result.scalars.return_value.all.return_value = data or []
        result.scalars.return_value.first.return_value = (data[0]) if data else None
        result.scalar_one_or_none.return_value = len(data) if data else 0
        result.scalar.return_value = len(data) if data else 0
        result.fetchall.return_value = data or []
        result.all.return_value = [(r,) for r in (data or [])]
        result.first.return_value = (data[0],) if data else None
        return result

    empty_result = MagicMock()
    empty_result.scalars.return_value.all.return_value = []
    empty_result.scalars.return_value.first.return_value = None
    empty_result.scalar_one_or_none.return_value = None
    empty_result.scalar.return_value = None
    empty_result.fetchall.return_value = []
    empty_result.all.return_value = []
    empty_result.first.return_value = None

    async def mock_execute(stmt, *args, **kwargs):
        stmt_str = str(stmt).lower() if hasattr(stmt, "__str__") else ""
        # LAT-P107/#1605: `odds_snapshots` is tested BEFORE `events`, and the order
        # is load-bearing. The odds-enrichment query is now the shared
        # `latest_odds_per_bookmaker_query`, whose recursive bookmaker walk SEEDS
        # FROM `events` — so its SQL names both tables. Under the old order it
        # matched the `events` arm and this double handed the route the Event
        # object where it expected snapshots, which surfaced 30 rows away as
        # `TypeError: '>=' not supported between MagicMock and datetime` inside the
        # staleness filter. The old `row_number()` query named only
        # `odds_snapshots`, which is the only reason the old order worked.
        #
        # `odds_snapshots` first is also strictly the more specific test: the
        # event-fetch statement (`SELECT events ... WHERE events.id = :id`) does not
        # mention `odds_snapshots`, so it still falls through to the arm below.
        if "odds_snapshots" in stmt_str:
            return make_list_result(snapshots or [])
        if "from futures_outcomes" in stmt_str:
            return make_list_result(outcomes or [])
        if "from futures_markets" in stmt_str:
            return make_list_result(futures or [])
        if "events" in stmt_str and event:
            return make_scalar_result(event)
        if "futures_outcomes" in stmt_str:
            return make_list_result(outcomes or [])
        if "futures_markets" in stmt_str:
            return make_list_result(futures or [])
        if "teams" in stmt_str:
            return empty_result
        return empty_result

    session.execute = AsyncMock(side_effect=mock_execute)
    return session


@pytest.fixture
async def event_detail_client():
    """Client with a seeded live event for detail page tests."""
    from app.main import app
    from app.routes.events import _event_detail_cache, _game_markets_cache

    _game_markets_cache.clear()
    # `/api/events/{id}` also has an in-process payload cache keyed by event id, and
    # this fixture's event is id=1 — the same id `test_event_detail_duel_percents_2085`
    # uses for every one of its specimens. Without this clear the two files are
    # order-dependent: run duel-percents first and these tests read a 0.505 hero
    # probability out of that file's last specimen and fail asserting 0.65. They pass
    # in CI only because `integration/` sorts before `test_e…`, which is luck, not
    # isolation. Found by LAT-P107 running the two files together.
    _event_detail_cache.clear()

    event = _make_event(id=1, home_team="Celtics", away_team="76ers", status="live")
    mock_session = _make_event_detail_session(event=event)

    async def _mock_get_db():
        yield mock_session

    async def _mock_get_optional_user():
        return None

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_get_optional_user

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac

    _game_markets_cache.clear()
    app.dependency_overrides.clear()


@pytest.fixture
async def game_markets_client():
    """Client with a seeded event plus linked game markets and outcomes."""
    from app.main import app
    from app.routes.events import _game_markets_cache

    _game_markets_cache.clear()

    event = _make_event(id=2, home_team="Celtics", away_team="76ers", status="live")
    total_market = _make_futures_market(
        id=201,
        name="Celtics at 76ers Total Points",
        source="kalshi",
    )
    spread_market = _make_futures_market(
        id=202,
        name="Celtics at 76ers Spread",
        source="kalshi",
    )
    player_market = _make_futures_market(
        id=203,
        name="Celtics at 76ers: Jayson Tatum Points",
        source="kalshi",
    )
    period_market = _make_futures_market(
        id=204,
        name="Celtics at 76ers Total Points",
        source="kalshi",
    )
    period_market.external_id = "KXNBA2HTOTAL-26MAY17BOSPHI"
    markets = [total_market, spread_market, player_market, period_market]
    for market in markets:
        market.event_id = event.id

    outcomes = [
        _make_outcome(id=301, market_id=201, name="Over 224.5", probability=0.57),
        _make_outcome(id=302, market_id=202, name="Celtics -4.5", probability=0.54),
        _make_outcome(id=303, market_id=203, name="Jayson Tatum: 30+", probability=0.41),
        _make_outcome(id=304, market_id=204, name="Over 105.5", probability=0.52),
    ]
    mock_session = _make_event_detail_session(
        event=event,
        futures=markets,
        outcomes=outcomes,
    )

    async def _mock_get_db():
        yield mock_session

    async def _mock_get_optional_user():
        return None

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_get_optional_user

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac

    _game_markets_cache.clear()
    app.dependency_overrides.clear()


@pytest.fixture
async def upcoming_event_detail_client():
    """Client with a seeded event that has NOT started yet (#3922).

    Everything about it matches ``event_detail_client``'s specimen except the two
    columns ``_maybe_set_opening_odds`` guards on, which is the whole comparison:
    that fixture is ``live`` with a start an hour past, so its ``opening_*`` has
    frozen and ``test_optional_nested_detail_blocks`` asserts the route serves it.
    This one is still scheduled, so the same column is still being rewritten on
    every poll and the route must withhold it.

    A distinct event id, and the detail cache cleared: ``/api/events/{id}`` keys
    an in-process payload cache by id, so reusing id 1 would serve this test the
    other fixture's banked body and it would pass on a stale payload.
    """
    from app.main import app
    from app.routes.events import _event_detail_cache, _game_markets_cache

    _game_markets_cache.clear()
    _event_detail_cache.clear()

    event = _make_event(
        id=6, home_team="Celtics", away_team="76ers", status="scheduled"
    )
    # Relative to the clock, never an absolute date: a literal future stamp is a
    # fixture that goes red on its own anniversary (gotcha #44).
    event.commence_time = datetime.now(timezone.utc) + timedelta(hours=8)
    event.home_score = None
    event.away_score = None
    mock_session = _make_event_detail_session(event=event)

    async def _mock_get_db():
        yield mock_session

    async def _mock_get_optional_user():
        return None

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_get_optional_user

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac

    _game_markets_cache.clear()
    _event_detail_cache.clear()
    app.dependency_overrides.clear()


@pytest.fixture
async def pickem_event_detail_client():
    """A live event that opened at a spread of exactly 0.0 — a pick'em (#5414).

    The whole point is the zero. `float(x) if x else None` reads 0.0 as absent,
    so a pick'em was published as "no opening line". Measured on production
    2026-09-11 over 90 days: 557 of the 7,717 events carrying an opening spread
    (7.2%) opened at 0.

    Distinct event id and the caches cleared, for `event_detail_client`'s
    reason: `/api/events/{id}` keys an in-process payload cache by id, so
    reusing id 1 would serve this test the other fixture's banked body and it
    would pass on a stale payload.
    """
    from app.main import app
    from app.routes.events import _event_detail_cache, _game_markets_cache

    _game_markets_cache.clear()
    _event_detail_cache.clear()

    event = _make_event(
        id=7, home_team="Celtics", away_team="76ers", status="live",
        opening_home_spread=0.0,
    )
    mock_session = _make_event_detail_session(event=event)

    async def _mock_get_db():
        yield mock_session

    async def _mock_get_optional_user():
        return None

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_get_optional_user

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac

    _game_markets_cache.clear()
    _event_detail_cache.clear()
    app.dependency_overrides.clear()


class TestThePregameLineReachesThePage:
    """#5414 — the event page had no pre-game spread or total on its payload.

    `opening_odds` is built in two places in `routes/events.py`: the LIST
    formatter (`_format_event_with_aggregated_odds`) has always carried `spread`
    and `over_under`, and the DETAIL route (`get_event`) carried only the
    probability pair and the favourite. So the margin card's PRE-GAME tile had
    nothing correct to read and fell back to "whichever quoted rung priced
    closest to a coin flip" — right by coincidence on Cubs–Pirates (opened -1.5,
    tile read "CHC by 1.5+"), wrong on Zverev–Khachanov (opened -5.5, tile read
    "ZVE by 2.5+"). Two serializers of one object, one of them incomplete.
    """

    async def test_the_detail_route_serves_the_opening_spread_and_total(
        self, event_detail_client
    ):
        resp = await event_detail_client.get("/api/events/1")
        opening = resp.json()["opening_odds"]

        assert opening["spread"] == -4.5, (
            "the event page has no pre-game spread again, so the margin card's "
            "PRE-GAME tile is back to guessing from the rung ladder"
        )
        assert opening["over_under"] == 210.5

    async def test_a_pickem_opening_is_zero_not_missing(
        self, pickem_event_detail_client
    ):
        """The falsy-zero bug, pinned by VALUE and by TYPE.

        `is not None` and truthiness differ on exactly one input, so this is the
        only fixture that can tell the two implementations apart. Asserting
        `== 0.0` alone is not enough: `None == 0.0` is False but so is a missing
        key's `.get()`, so the key's presence is asserted separately.
        """
        resp = await pickem_event_detail_client.get("/api/events/7")
        opening = resp.json()["opening_odds"]

        assert "spread" in opening
        assert opening["spread"] is not None, (
            "a pick'em game is published as having no opening line — the "
            "serializer is testing truthiness again, and 0.0 is falsy"
        )
        assert opening["spread"] == 0.0


class TestUpcomingEventDetailWithholdsTheOpening:
    """#3922 — the hero's "Opened X – Y" line and its "since open" arrow.

    Both frontend blocks are gated on a non-null opening, so withholding the
    object is what removes the two sentences. Measured on production 2026-09-08:
    ``/events/15306813`` printed "Opened 24% – 76%" and "−2% Shelton since open"
    while the books had actually opened him at 26.99% and the real move was −5pp.
    """

    async def test_an_upcoming_event_serves_no_opening_odds(
        self, upcoming_event_detail_client
    ):
        resp = await upcoming_event_detail_client.get("/api/events/6")
        body = resp.json()

        assert resp.status_code == 200
        assert "opening_odds" not in body, (
            "the route published a pregame consensus that is still being "
            "rewritten on every poll, which the page renders as an opening"
        )
        # THE CONTROL. Withholding the claim must not withhold the number it was
        # sitting under — a change that blanked the hero would satisfy the
        # assertion above and ship an empty page.
        assert body["id"] == 6
        assert body.get("hero_probability") is not None


@pytest.fixture
async def settled_game_markets_client():
    """Client with a COMPLETED event + a player-prop market, seeded with a
    production-shaped box score so the endpoint grades the prop (Queue #190
    Item 3)."""
    from app.main import app
    from app.routes.events import _game_markets_cache

    _game_markets_cache.clear()

    event = _make_event(id=5, home_team="Celtics", away_team="76ers", status="completed")
    # PRODUCTION box_score_data shape: players is a DICT keyed by name (gotcha #37).
    event.box_score_data = {
        "source": "espn",
        "players": {
            "Jayson Tatum": {"points": 31.0, "rebounds": 8.0, "assists": 5.0},
        },
    }
    player_market = _make_futures_market(
        id=205,
        name="Celtics at 76ers: Jayson Tatum Points",
        source="kalshi",
    )
    player_market.status = "resolved"
    player_market.event_id = event.id

    outcomes = [
        _make_outcome(
            id=305,
            market_id=205,
            name="Jayson Tatum: 30+",
            probability=0.41,
            is_winner=True,
            resolution_source="box_score",
        ),
    ]
    mock_session = _make_event_detail_session(
        event=event,
        futures=[player_market],
        outcomes=outcomes,
    )

    async def _mock_get_db():
        yield mock_session

    async def _mock_get_optional_user():
        return None

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_get_optional_user

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac

    _game_markets_cache.clear()
    app.dependency_overrides.clear()


class TestEventDetailShape:
    """Event detail should return the full response shape for a live event."""

    async def test_returns_200(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        assert resp.status_code == 200

    async def test_has_core_fields(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        for field in ["id", "home_team", "away_team", "status", "commence_time"]:
            assert field in body, f"Missing field: {field}"

    async def test_id_matches_request(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        assert body["id"] == 1

    async def test_teams_are_strings(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        assert isinstance(body["home_team"], str)
        assert isinstance(body["away_team"], str)
        assert body["home_team"] == "Celtics"
        assert body["away_team"] == "76ers"

    async def test_status_is_valid(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        assert body["status"] in {"live", "scheduled", "completed", "closed"}

    async def test_live_event_has_scores(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        assert body["home_score"] is not None
        assert body["away_score"] is not None

    async def test_commence_time_is_iso_string(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        assert isinstance(body["commence_time"], str)
        assert "T" in body["commence_time"]

    async def test_sport_field_present(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        assert "sport" in body
        assert body["sport"] == "basketball_nba"

    async def test_nested_espn_contract(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        espn = body["espn"]
        assert espn["espn_id"] == "espn-1"
        assert espn["game_clock"] == "6:32"
        assert espn["broadcast"] == "ESPN"
        assert espn["win_probability"] == 0.62
        assert "probability_sources" in espn

    async def test_win_probability_sources_include_display_metadata(
        self, event_detail_client
    ):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        betting = body["win_probability_sources"]["betting"]
        # #1829: `value` is a bare NUMBER on the wire.
        #
        # This assertion used to read `betting["value"]["home_probability"]`,
        # which is to say it PINNED the double-nesting: the serializer assigned
        # the raw JSONB entry, so a dict-shaped entry arrived as
        # `{"value": {"value": 0.65, ...}}`. iOS types the field
        # `[String: WinProbValue]?` and `WinProbValue` THROWS on an object; the
        # throw propagates out of `decodeIfPresent` and fails the whole `Event`.
        #
        # MEASURED, so the severity is not overstated: production held ZERO
        # dict-shaped entries on 2026-08-13 (46,224 events, every entry
        # `jsonb_typeof` = number), so this was LATENT, not live. #1829's
        # writers are what would have made it universal — which is why the
        # serializer normalises rather than the writers backing off.
        assert betting["value"] == 0.65
        assert betting["display_name"] == "Betting Odds"
        assert betting["type"] == "market"
        assert betting["color"].startswith("#")

    async def test_espn_probability_sources_are_plain_numbers(
        self, event_detail_client
    ):
        """`espn.probability_sources` passed the raw JSONB column through.

        That column also holds `statpal_plays` / `statpal_injuries` as ARRAYS,
        so the raw pass-through could hand the iOS decoder a list and fail the
        whole event. Numbers only.
        """
        resp = await event_detail_client.get("/api/events/1")
        sources = resp.json()["espn"]["probability_sources"]
        assert sources, "expected at least one source"
        for key, value in sources.items():
            assert isinstance(value, (int, float)), f"{key} -> {value!r}"

    async def test_optional_nested_detail_blocks(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        assert body["metadata"] == {
            "gender": None,
            "level": "professional",
            "league": "NBA",
            "importance": "regular",
        }
        assert body["opening_odds"] == {
            "home_probability": 0.58,
            "away_probability": 0.42,
            # #5414: the detail route served three of the five opening columns
            # and omitted the two a PRE-GAME tile needs, while the LIST
            # formatter for this same object always carried them. The event page
            # therefore had no pre-game spread or total on its payload at all.
            "spread": -4.5,
            "over_under": 210.5,
            "favorite": "Celtics",
        }
        assert body["box_score_data"]["players"][0]["name"] == "Jayson Tatum"
        assert "narrative:rivalry" in body["event_tags"]


class TestEventDetailCurrentOdds:
    """When bookmaker snapshots exist, current_odds should be present."""

    async def test_current_odds_structure(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        if "current_odds" in body:
            odds = body["current_odds"]
            assert "home_probability" in odds
            assert "away_probability" in odds
            if odds["home_probability"] is not None:
                assert 0 <= odds["home_probability"] <= 1
            if odds["away_probability"] is not None:
                assert 0 <= odds["away_probability"] <= 1

    async def test_aggregate_current_odds_fallback_contract(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        # Live blend, matching the chart's blend line. RESTATED for #10764: the
        # live hero is the weighted AVERAGE again — betting=0.65 (w=3.0),
        # espn=0.62 (w=1.5) -> 0.64. (The #240 median read 0.65.)
        # #2085: `*_rendered_percent` are the two whole percents the page PRINTS,
        # served so both sides round once against each other instead of
        # independently (which prints 101 on a half-percent blend). The
        # probabilities themselves are unchanged — that is the point of the pair.
        assert body["current_odds"] == {
            "home_probability": 0.64,
            "away_probability": 0.36,
            "away_rendered_percent": 36,
            "home_rendered_percent": 64,
            "source": "aggregate",
            "bookmaker_count": 0,
        }

    async def test_hero_probability_field_present_and_is_blend(self, event_detail_client):
        """#240 Item 1: the event payload emits a single, unambiguous hero
        probability (the blend), and it matches the displayed current_odds."""
        resp = await event_detail_client.get("/api/events/1")
        body = resp.json()
        assert body["hero_probability"] == 0.64  # #10764 live average
        assert body["hero_probability_away"] == 0.36
        assert body["hero_probability_source"] == "blend"
        assert body["hero_probability"] == body["current_odds"]["home_probability"]


class TestEventDetailNotFound:
    """Non-existent events should return 404."""

    async def test_404_for_missing_event(self, client):
        resp = await client.get("/api/events/999999")
        assert resp.status_code == 404
        body = resp.json()
        assert body["detail"] == "Event not found"

    async def test_422_for_non_integer_event_id(self, client):
        resp = await client.get("/api/events/not-an-id")
        assert resp.status_code == 422
        body = resp.json()
        assert body["detail"][0]["loc"][-1] == "event_id"


class TestGameMarketsShape:
    """GET /api/events/{id}/game-markets should have structured sections."""

    async def test_returns_200_or_404(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1/game-markets")
        assert resp.status_code in (200, 404)

    async def test_sections_present_on_200(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1/game-markets")
        if resp.status_code == 200:
            body = resp.json()
            for section in ["totals", "player_props", "spreads", "matchups", "other"]:
                assert section in body, f"Missing section: {section}"
            assert isinstance(body["totals"], list)
            assert isinstance(body["player_props"], list)
            assert isinstance(body["spreads"], list)
            assert isinstance(body["matchups"], list)
            assert isinstance(body["other"], list)

    async def test_has_event_context(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1/game-markets")
        if resp.status_code == 200:
            body = resp.json()
            assert body.get("event_id") == 1

    async def test_404_for_missing_event(self, client):
        resp = await client.get("/api/events/999999/game-markets")
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Event not found"

    async def test_422_for_non_integer_event_id(self, client):
        resp = await client.get("/api/events/not-an-id/game-markets")
        assert resp.status_code == 422


class TestGameMarketsPopulatedShape:
    """Seeded linked markets should populate typed game-market sections."""

    async def test_populated_sections_have_event_context(self, game_markets_client):
        resp = await game_markets_client.get("/api/events/2/game-markets")
        assert resp.status_code == 200
        body = resp.json()
        assert body["event_id"] == 2
        assert body["home_team"] == "Celtics"
        assert body["away_team"] == "76ers"
        assert body["status"] == "live"
        assert body["home_score"] == 88
        assert body["away_score"] == 82

    async def test_total_market_item_contract(self, game_markets_client):
        resp = await game_markets_client.get("/api/events/2/game-markets")
        total = resp.json()["totals"][0]
        assert total["threshold"] == 224.5
        assert total["over_probability"] == 0.57
        assert total["source"] == "kalshi"
        assert total["market_type"] == "game_total"
        assert total["market_name"] == "Celtics at 76ers Total Points"
        assert total["outcome_name"] == "Over 224.5"
        assert total["movement"] == 0.05

    async def test_player_prop_item_contract(self, game_markets_client):
        resp = await game_markets_client.get("/api/events/2/game-markets")
        prop = resp.json()["player_props"][0]
        assert prop["market_name"] == "Celtics at 76ers: Jayson Tatum Points"
        assert prop["outcome_name"] == "Jayson Tatum: 30+"
        assert prop["threshold"] == 30.0
        assert prop["over_probability"] == 0.41
        assert prop["opening_over_probability"] == 0.36
        assert prop["movement"] == 0.05
        # Live event: no settled-grade keys leak into the payload.
        assert "actual" not in prop
        assert "hit" not in prop

    async def test_settled_player_prop_is_graded(self, settled_game_markets_client):
        """Queue #190 Item 3: a completed event with a box score returns the
        real actual stat + hit/miss, not 'grading unavailable'."""
        resp = await settled_game_markets_client.get("/api/events/5/game-markets")
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "completed"
        prop = body["player_props"][0]
        assert prop["market_name"] == "Celtics at 76ers: Jayson Tatum Points"
        assert prop["outcome_name"] == "Jayson Tatum: 30+"
        assert prop["threshold"] == 30.0
        # Jayson Tatum scored 31 points -> over the 30+ line -> hit.
        assert prop["actual"] == 31.0
        assert prop["hit"] is True
        assert prop["is_winner"] is True
        assert prop["resolution_source"] == "box_score"

    async def test_spread_and_period_market_contracts(self, game_markets_client):
        resp = await game_markets_client.get("/api/events/2/game-markets")
        body = resp.json()
        spread = body["spreads"][0]
        # #2089: every game-market row now carries the settlement verdict. Both
        # keys are None here because this fixture's market is `status='open'` —
        # an ungraded row must state NO verdict, never a bare `false` (gotcha #33).
        # #4189: every rendered row also carries `_market_id`, the row-level
        # provenance the container-parent suppression reads off the assembled
        # payload. `totals` has carried it for far longer; this is the same key
        # on the rest of the sections. 202 is the seeded spread market above —
        # spelled out, because a row that stamped the WRONG market would let a
        # container's suppression reach somebody else's row, and a self-derived
        # expectation could not tell the difference.
        # #4970: every priced leg states when its price was last OBSERVED.
        # `None` here because this fixture seeds no `futures_odds_snapshots`
        # rows, and an outcome that was never priced says so rather than
        # borrowing a fresh-looking time from somewhere else. Its presence in
        # this whole-dict contract is the part that matters: it proves the key
        # survives the full HTTP serialization path, not just the build.
        assert spread == {
            "market_name": "Celtics at 76ers Spread",
            "outcome_name": "Celtics -4.5",
            "observed_at": None,
            "threshold": 4.5,
            "probability": 0.54,
            # #13529 — every served row declares whether its baseline is a kickoff pin or opening reading.
            "pregame_mark": 0.49,
            "pregame_mark_source": "opening",
            "source": "kalshi",
            "is_winner": None,
            "resolution_source": None,
            "_market_id": 202,
            "contributor_outcome_ids": [302],
            "source_mark": {
                "state": "single",
                "sources": [{
                    "key": "kalshi",
                    "name": "Kalshi",
                    "probability": 0.54,
                    "observed_at": None,
                    "reason": "observation_unknown",
                }],
            },
        }
        period = body["period_markets"][0]
        assert period["market_type"] == "half_total"
        assert period["period"] == "2H"
        assert period["threshold"] == 105.5
        assert period["over_probability"] == 0.52

    async def test_empty_sections_and_pace_keep_stable_types(self, game_markets_client):
        resp = await game_markets_client.get("/api/events/2/game-markets")
        body = resp.json()
        assert body["team_totals"] == []
        assert body["other"] == []
        assert body["pace"] == {
            "total_scored": 170,
            "projected_total": 277,
            "fraction_elapsed": 0.614,
            "time_remaining_display": "18:31 left",
        }


@pytest.fixture
async def no_price_markets_client():
    """Event with a real total market + a no-real-price market + a placeholder-
    team market — only the real one should render (#921 slice 2)."""
    from app.main import app
    from app.routes.events import _game_markets_cache

    _game_markets_cache.clear()

    event = _make_event(id=3, home_team="Celtics", away_team="76ers", status="live")
    real_market = _make_futures_market(
        id=401, name="Celtics at 76ers Total Points", source="kalshi"
    )
    no_price_market = _make_futures_market(
        id=402, name="Celtics at 76ers Total Rebounds", source="kalshi"
    )
    placeholder_market = _make_futures_market(
        id=403, name="TBD vs TBD Total Points", source="kalshi"
    )
    markets = [real_market, no_price_market, placeholder_market]
    for market in markets:
        market.event_id = event.id

    outcomes = [
        # real: top outcome well above the 0.5% floor → kept
        _make_outcome(id=501, market_id=401, name="Over 224.5", probability=0.57),
        # no real price: top outcome 0.3% (<0.5%) → dropped
        _make_outcome(id=502, market_id=402, name="Over 44.5", probability=0.003),
        # placeholder teams → dropped (even with a real price)
        _make_outcome(id=503, market_id=403, name="Over 200.5", probability=0.55),
    ]
    mock_session = _make_event_detail_session(
        event=event, futures=markets, outcomes=outcomes
    )

    async def _mock_get_db():
        yield mock_session

    async def _mock_get_optional_user():
        return None

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_get_optional_user

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac

    _game_markets_cache.clear()
    app.dependency_overrides.clear()


class TestGameMarketsNoRealPriceDrop:
    """#921 slice 2: no-real-price + placeholder-team markets must not render on
    event pages; legitimate priced markets stay."""

    async def test_real_market_kept_junk_dropped(self, no_price_markets_client):
        resp = await no_price_markets_client.get("/api/events/3/game-markets")
        assert resp.status_code == 200
        body = resp.json()
        # Collect every market_name across all sections.
        names = set()
        for section in body.values():
            if isinstance(section, list):
                for item in section:
                    if isinstance(item, dict) and item.get("market_name"):
                        names.add(item["market_name"])
        assert "Celtics at 76ers Total Points" in names  # real → kept
        assert "Celtics at 76ers Total Rebounds" not in names  # no price → dropped
        assert "TBD vs TBD Total Points" not in names  # placeholder → dropped


@pytest.fixture
async def deep_otm_spread_client():
    """Event with a spread market carrying a near-the-money line + deep-OTM
    alternate rungs — only the meaningful lines should render (#921 residual)."""
    from app.main import app
    from app.routes.events import _game_markets_cache

    _game_markets_cache.clear()

    event = _make_event(id=4, home_team="Celtics", away_team="76ers", status="live")
    spread_market = _make_futures_market(
        id=601, name="Celtics at 76ers Spread", source="kalshi"
    )
    spread_market.event_id = event.id
    markets = [spread_market]

    outcomes = [
        _make_outcome(id=701, market_id=601, name="Celtics -1.5", probability=0.46),  # near-money → kept
        _make_outcome(id=702, market_id=601, name="Celtics +1.5", probability=0.54),  # near-money → kept
        _make_outcome(id=703, market_id=601, name="Celtics -12.5", probability=0.001),  # deep-OTM → dropped
        _make_outcome(id=704, market_id=601, name="Celtics -15.5", probability=0.001),  # deep-OTM → dropped
    ]
    mock_session = _make_event_detail_session(
        event=event, futures=markets, outcomes=outcomes
    )

    async def _mock_get_db():
        yield mock_session

    async def _mock_get_optional_user():
        return None

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _mock_get_optional_user

    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as ac:
            yield ac

    _game_markets_cache.clear()
    app.dependency_overrides.clear()


class TestDeepOtmSpreadCollapse:
    """#921 residual: deep-OTM alternate spread rungs (cover prob < 2%) are
    collapsed; near-the-money lines stay."""

    async def test_deep_otm_rungs_dropped_near_money_kept(self, deep_otm_spread_client):
        resp = await deep_otm_spread_client.get("/api/events/4/game-markets")
        assert resp.status_code == 200
        spreads = resp.json()["spreads"]
        names = {s["outcome_name"] for s in spreads}
        assert "Celtics -1.5" in names  # 46% near-money → kept
        assert "Celtics +1.5" in names  # 54% near-money → kept
        assert "Celtics -12.5" not in names  # 0.1% deep-OTM → dropped
        assert "Celtics -15.5" not in names  # 0.1% deep-OTM → dropped
        # every surviving spread line is at or above the 2% floor
        assert all(
            s["probability"] is None or s["probability"] >= 0.02 for s in spreads
        )


class TestRelatedFuturesShape:
    """GET /api/events/{id}/related-futures response shape."""

    async def test_returns_200_or_404(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1/related-futures")
        assert resp.status_code in (200, 404)

    async def test_response_has_futures_list(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1/related-futures")
        if resp.status_code == 200:
            body = resp.json()
            assert isinstance(body, dict)
            if "futures" in body:
                assert isinstance(body["futures"], list)

    async def test_empty_related_futures_contract(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1/related-futures")
        assert resp.status_code == 200
        assert resp.json() == {
            "event_id": 1,
            "home_team": "Celtics",
            "away_team": "76ers",
            "home_team_futures": [],
            "away_team_futures": [],
            "series_markets": [],
            "total_count": 0,
        }

    async def test_404_for_missing_event(self, client):
        resp = await client.get("/api/events/999999/related-futures")
        assert resp.status_code == 404
        assert resp.json()["detail"] == "Event not found"

    async def test_422_for_non_integer_event_id(self, client):
        resp = await client.get("/api/events/not-an-id/related-futures")
        assert resp.status_code == 422


class TestEventHistoryShape:
    """GET /api/events/{id}/history should return chart-ready data."""

    async def test_returns_200_or_404(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1/history")
        assert resp.status_code in (200, 404)

    async def test_response_is_dict(self, event_detail_client):
        resp = await event_detail_client.get("/api/events/1/history")
        if resp.status_code == 200:
            body = resp.json()
            assert isinstance(body, dict)

    async def test_time_domain_present_and_floored(self, event_detail_client):
        """#240 Item 2a: the history payload carries an explicit server-side time
        domain so clients don't derive a sliver x-axis. For live games the window
        is floored to a minimum width."""
        resp = await event_detail_client.get("/api/events/1/history")
        if resp.status_code != 200:
            return
        body = resp.json()
        assert "time_domain" in body
        td = body["time_domain"]
        if td is None:
            return  # no commence_time / data extent to anchor a domain
        from datetime import datetime

        start = datetime.fromisoformat(td["start"])
        end = datetime.fromisoformat(td["end"])
        assert end >= start
        assert isinstance(td["is_live"], bool)
        if td["is_live"]:
            assert (end - start).total_seconds() >= td["min_window_seconds"]
