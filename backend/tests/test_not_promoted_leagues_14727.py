"""#14727, ruling 645: the AHL, Liiga and Mestis are not promoted.

What master did, measured through the real scorer and display chain before the
change. The Discover deck already dropped every single game a reader does not
follow (ruling 301: A), these three leagues included. The same request without
Discover's low game share is another matter: the Watch asks for
``/api/feed?limit=5&event_pct=0.3`` and the phone's Daily Challenge for
``limit=30&offset=0&event_pct=0.35``, and neither runs that rule. There a live
AHL, Liiga or Mestis game whose favourite had flipped was served to a
signed-out reader beside the NHL game, and a reader who picked the NHL got any
close live one, because an NHL pick reaches every ``icehockey_*`` key.

Both directions, every time: the three leagues are absent AND the NHL game
beside them is still there, so no test here can pass on a feed that serves
nothing. The requests that are not the main feed (the Sports lists, My Stuff,
a sport, category or tag browse, a price refresh) keep all four.
"""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import ASGITransport, AsyncClient

import app.routes.feed as feed_mod
from app.routes.feed import _score_events, apply_discover_display_chain
from app.utils.league_classification import (
    NOT_PROMOTED_SPORT_KEYS,
    get_league_class,
    is_not_promoted_league,
)
from app.utils.personalization import (
    STANDING_TEAM_RELATIONSHIPS,
    PersonalizationContext,
)
from app.utils.tonights_games import select_tonights_games
from app.utils.window_events_closest import (
    _precheck_event_window_eligibility,
    is_event_eligible_for_window,
    sports_day_window,
)

NOW = datetime(2020, 2, 14, 2, 30, tzinfo=timezone.utc)

NHL = "icehockey_nhl"
AHL = "icehockey_ahl"
LIIGA = "icehockey_liiga"
MESTIS = "icehockey_mestis"
THE_THREE = (AHL, LIIGA, MESTIS)
ALL_FOUR = {NHL, *THE_THREE}

#: One live game per league. Ids and team ids are derived from the position so
#: a test can name "the AHL game's home side" without a lookup table.
EVENT_ID = {NHL: 1472701, AHL: 1472702, LIIGA: 1472703, MESTIS: 1472704}
HOME_TEAM_ID = {key: event_id * 10 + 1 for key, event_id in EVENT_ID.items()}


# --------------------------------------------------------------------------
# The set
# --------------------------------------------------------------------------


def test_the_set_is_the_three_leagues_the_ruling_names():
    assert NOT_PROMOTED_SPORT_KEYS == frozenset(THE_THREE)


@pytest.mark.parametrize("sport_key", [*THE_THREE, " Icehockey_Liiga "])
def test_the_three_are_not_promoted(sport_key):
    assert is_not_promoted_league(sport_key) is True


@pytest.mark.parametrize(
    "sport_key",
    [NHL, "icehockey_sweden_hockey_league", "icehockey_other", "", None, 14727],
)
def test_a_neighbouring_league_or_no_league_is_untouched(sport_key):
    """The SHL is the specimen that matters: it is ``pro_minor`` like the AHL
    and the Liiga, and the ruling does not name it."""
    assert is_not_promoted_league(sport_key) is False


def test_league_class_could_not_have_carried_this():
    """Why this is its own set: Mestis was never ``pro_minor``, and ``pro_minor``
    holds leagues the ruling does not name."""
    assert get_league_class(MESTIS) != "pro_minor"
    assert get_league_class("icehockey_sweden_hockey_league") == "pro_minor"


# --------------------------------------------------------------------------
# The main feed, through the real `_score_events`
# --------------------------------------------------------------------------


def _game(sport_key: str, now: datetime, *, flipped: bool = True):
    """A live, close hockey game priced by three sources.

    ``flipped`` opens it with the away side a heavy favourite, which is what
    lifts a tier-4 game over the signed-out admission floor."""
    event_id = EVENT_ID[sport_key]
    e = MagicMock()
    e.id = event_id
    e.status = "live"
    e.commence_time = now - timedelta(hours=1)
    e.completed_at = None
    e.statpal_end_time = None
    e.home_team_id = HOME_TEAM_ID[sport_key]
    e.away_team_id = event_id * 10 + 2
    e.home_team_name = f"Home {event_id}"
    e.away_team_name = f"Away {event_id}"
    e.opening_home_probability = 0.25 if flipped else 0.50
    e.opening_away_probability = 0.75 if flipped else 0.50
    e.opening_favorite = e.away_team_name if flipped else None
    e.opening_home_spread = None
    e.opening_over_under = None
    e.win_probability_sources = {
        "betting": {"home_probability": 0.52},
        "kalshi": {"home_probability": 0.53},
        "polymarket": {"home_probability": 0.51},
    }
    e.llm_importance = "regular"
    e.llm_gender = None
    e.llm_level = None
    e.llm_league = None
    e.sport = SimpleNamespace(key=sport_key, name=sport_key)
    e.period = "2nd"
    e.raw_ei = 0.6
    e.ei_metadata = None
    e.home_score = 2
    e.away_score = 2
    e.score_source = None
    e.score_observed_at = None
    e.external_id = f"ext-{event_id}"
    e.game_clock = None
    e.broadcast_info = None
    e.event_tags = []
    return e


def _games(now: datetime = NOW, *, flipped: bool = True):
    return [_game(key, now, flipped=flipped) for key in (NHL, *THE_THREE)]


def _mock_db(events):
    db = AsyncMock()

    def make_result(rows):
        r = MagicMock()
        r.scalars.return_value.all.return_value = rows
        r.all.return_value = []
        return r

    async def execute(stmt, *a, **k):
        s = str(stmt).lower()
        if "win_prob_snapshots" in s:
            return make_result([])
        if "events" in s:
            return make_result(events)
        return make_result([])

    db.execute = AsyncMock(side_effect=execute)
    return db


async def _scored(ctx=None, *, sport_filter=None, flipped=True, **kwargs) -> list[dict]:
    with patch(
        "app.routes.feed._get_championship_probabilities",
        new=AsyncMock(return_value={}),
    ):
        return await _score_events(
            _mock_db(_games(flipped=flipped)),
            NOW,
            sport_filter,
            ctx or PersonalizationContext(),
            **kwargs,
        )


def _sports(items) -> set[str]:
    return {i["data"]["sport"] for i in items if i.get("type") == "event"}


def _reader(**kwargs) -> PersonalizationContext:
    return PersonalizationContext(is_authenticated=True, **kwargs)


def _relation(sport_key: str, relation: str) -> dict:
    team_id = HOME_TEAM_ID[sport_key]
    return {"team_relations": {team_id: {relation}}, "team_weights": {team_id: 1.0}}


@pytest.mark.asyncio
async def test_the_main_feed_offers_the_nhl_game_and_none_of_the_three():
    """THE ARM, signed out. Before the change this set was all four."""
    assert _sports(await _scored()) == {NHL}


@pytest.mark.asyncio
async def test_a_reader_who_picked_the_nhl_is_not_offered_them_either():
    """The second way in. A picked NHL lowers the admission floor for every
    ``icehockey_*`` key, so before the change a plain close game was enough."""
    fan = _reader(sport_affinities={NHL: 1.0})
    assert _sports(await _scored(fan, flipped=False)) == {NHL}


@pytest.mark.asyncio
@pytest.mark.parametrize("relation", sorted(STANDING_TEAM_RELATIONSHIPS))
async def test_a_reader_with_a_standing_tie_to_a_side_keeps_that_game(relation):
    """Followed teams still work: the AHL game is kept for this reader, and the
    two leagues they have no tie to are still withheld."""
    ctx = _reader(**_relation(AHL, relation))
    assert _sports(await _scored(ctx)) == {NHL, AHL}


@pytest.mark.asyncio
async def test_a_follow_counts_before_sign_in_too():
    """The same test Hide uses (`followed_team_ids_from_ctx`), which reads the
    relations and not the sign-in."""
    ctx = PersonalizationContext(**_relation(MESTIS, "follow"))
    assert _sports(await _scored(ctx)) == {NHL, MESTIS}


@pytest.mark.asyncio
async def test_a_rival_is_not_a_tie_the_reader_made():
    """THE CONTROL on the exemption: a rival is inferred from a follow, so it
    keeps nothing. Without it the exemption could be `bool(team_relations)`."""
    ctx = _reader(**_relation(AHL, "rival"))
    assert _sports(await _scored(ctx)) == {NHL}


@pytest.mark.asyncio
async def test_a_pinned_game_is_kept():
    ctx = _reader(pinned_event_ids={EVENT_ID[LIIGA]})
    assert _sports(await _scored(ctx)) == {NHL, LIIGA}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "request_shape",
    [
        {"sports_mode": True},
        {"sport_filter": "icehockey"},
        {"sport_filter": LIIGA},
        {"static_tag_filter": ["sport:hockey"]},
        {"tag_filter": ["status:live"]},
    ],
    ids=["sports-lists", "sport-browse", "league-browse", "static-tag", "tag"],
)
async def test_every_other_request_keeps_all_four(request_shape):
    """THE OTHER DIRECTION. The Sports lists hold every game (Call 266) and
    order the minor leagues themselves (267: A); a browse is a reader looking.
    None of them is decided by this rule. (The mock database applies no SQL
    filter, which is why a browse returns all four here.)"""
    assert _sports(await _scored(**request_shape)) == ALL_FOUR


@pytest.mark.asyncio
async def test_a_price_refresh_of_a_painted_card_is_not_decided_here():
    assert _sports(await _scored(price_refresh_events=_games())) == ALL_FOUR


@pytest.mark.asyncio
async def test_my_stuff_is_not_decided_here():
    """A rival is the specimen, as in #1927's guard: My Stuff selects the game
    on the relation, and a rival earns no exemption above, so only the
    ``my_teams_only`` clause can be what keeps it. (Production's My Stuff query
    also carries its own sport allowlist, which this mock does not run.)"""
    ctx = _reader(**_relation(AHL, "rival"))
    assert _sports(await _scored(ctx, my_teams_only=True)) == {AHL}


@pytest.mark.asyncio
async def test_the_watch_list_carries_the_nhl_game_and_none_of_the_three():
    """End to end for the request the Watch sends: scorer, then display chain
    at ``event_pct=0.3``, where no Discover rule runs after the scorer."""
    ctx = PersonalizationContext()
    served, _meta = apply_discover_display_chain(
        await _scored(ctx), limit=5, ctx=ctx, event_pct=0.3, now=NOW
    )
    assert _sports(served) == {NHL}


# --------------------------------------------------------------------------
# The route: which requests are the main feed
# --------------------------------------------------------------------------


@pytest.fixture
async def feed_client(monkeypatch):
    """The real route over a mocked DB. `_score_events` is the real scorer, fed
    the four games at the route's own clock; what it returned is recorded and
    the route is handed nothing, so no later stage needs a database."""
    monkeypatch.setenv("BYPASS_RATE_LIMITS", "1")

    from app.dependencies.auth import get_optional_user
    from app.main import app
    from app.services.database import get_db, get_db_rw
    from app.utils import request_cache as rc
    from app.utils.principal_independent_cache import clear_shared_builds

    clear_shared_builds()
    monkeypatch.setattr(rc, "get_shared_async_redis", AsyncMock(return_value=None))
    monkeypatch.setattr(
        feed_mod, "_get_championship_probabilities", AsyncMock(return_value={})
    )
    served: list[set[str]] = []
    real_score_events = feed_mod._score_events
    depth = 0

    async def _recording(db, now, sport_filter, ctx, **kw):
        nonlocal depth
        if depth:
            # The scorer's shared build re-enters through the module name; that
            # inner call is the scorer's own business and is passed straight on.
            return await real_score_events(db, now, sport_filter, ctx, **kw)
        depth += 1
        try:
            items = await real_score_events(
                _mock_db(_games(now)), now, sport_filter, ctx, **kw
            )
        finally:
            depth -= 1
        served.append(_sports(items))
        return []

    async def _none(*a, **kw):
        return []

    monkeypatch.setattr(feed_mod, "_score_events", _recording)
    monkeypatch.setattr(feed_mod, "_score_futures", _none)
    monkeypatch.setattr(feed_mod, "_score_sports_mode_futures", _none)
    monkeypatch.setattr(feed_mod, "_score_golf_tournaments", _none)
    monkeypatch.setattr(feed_mod, "_score_event_concepts", _none)

    session = AsyncMock()
    result = MagicMock()
    result.scalars.return_value.all.return_value = []
    result.scalars.return_value.first.return_value = None
    result.scalar_one_or_none.return_value = None
    result.scalar.return_value = None
    result.fetchall.return_value = []
    result.all.return_value = []
    result.first.return_value = None
    session.execute.return_value = result

    async def _mock_get_db():
        yield session

    async def _no_user():
        return None

    app.dependency_overrides[get_db] = _mock_get_db
    app.dependency_overrides[get_db_rw] = _mock_get_db
    app.dependency_overrides[get_optional_user] = _no_user
    with patch("app.main.init_db", new_callable=AsyncMock):
        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as ac:
            yield ac, served
    app.dependency_overrides.clear()
    clear_shared_builds()


#: The request each surface sends, read from the clients on master.
MAIN_FEED_REQUESTS = {
    "discover-deck": {"limit": 50, "event_pct": 0.15},
    "bare-main-feed": {"limit": 50},
    "watch-list": {"limit": 5, "event_pct": 0.3},
    "daily-challenge": {"limit": 30, "offset": 0, "event_pct": 0.35},
}
OTHER_REQUESTS = {
    "sports-tab": {"limit": 50, "mode": "sports"},
    "games-only-backfill": {"limit": 200, "include_futures": "false"},
    "league-browse": {"limit": 50, "sport": LIIGA},
    "category-browse": {"limit": 50, "category": "hockey"},
    "league-rail": {"limit": 9, "tags": '["sport:hockey", "league:liiga"]'},
}


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", sorted(MAIN_FEED_REQUESTS))
async def test_the_route_withholds_the_three_on_the_main_feed(feed_client, surface):
    client, served = feed_client
    resp = await client.get(
        "/api/feed",
        params=MAIN_FEED_REQUESTS[surface],
        headers={"x-session-id": f"t14727-{surface}"},
    )
    assert resp.status_code == 200, resp.text
    assert served == [{NHL}], f"{surface} reached the scorer and got {served}"


@pytest.mark.asyncio
@pytest.mark.parametrize("surface", sorted(OTHER_REQUESTS))
async def test_the_route_leaves_every_other_request_alone(feed_client, surface):
    client, served = feed_client
    resp = await client.get(
        "/api/feed",
        params=OTHER_REQUESTS[surface],
        headers={"x-session-id": f"t14727-{surface}"},
    )
    assert resp.status_code == 200, resp.text
    assert served == [ALL_FOUR], f"{surface} reached the scorer and got {served}"


# --------------------------------------------------------------------------
# The lead slot and "The closest games tonight"
# --------------------------------------------------------------------------

CRESTS = {
    "home_team_data": {"logo_small": "home.png"},
    "away_team_data": {"logo_small": "away.png"},
}


def _card(sport_key: str) -> dict:
    return {
        "id": EVENT_ID[sport_key],
        "sport": sport_key,
        "status": "live",
        "commence_time": (NOW - timedelta(hours=1)).isoformat(),
        "home_team": "Home",
        "away_team": "Away",
        "home_score": 1,
        "away_score": 0,
        **CRESTS,
    }


def _lead_item(sport_key: str) -> dict:
    return {"type": "event", "score": 60, "data": _card(sport_key)}


def test_none_of_the_three_can_lead_and_the_nhl_game_still_does():
    """Mestis is the one this changes: it sits in no league class, so the
    ``pro_minor`` refusal that already stopped the AHL and the Liiga let it
    through whenever both crests painted."""
    feed = [_lead_item(key) for key in (*THE_THREE, NHL)]
    led = [item["data"]["sport"] for item in select_tonights_games(feed, NOW)]
    assert led == [NHL]


@pytest.mark.parametrize("sport_key", THE_THREE)
def test_none_of_the_three_is_a_closest_games_row(sport_key):
    w_start, w_end = sports_day_window(NOW)
    assert is_event_eligible_for_window(_card(sport_key), NOW, w_start, w_end) is False
    assert _precheck(sport_key, w_start, w_end) is None


def test_the_nhl_game_is_still_a_closest_games_row():
    w_start, w_end = sports_day_window(NOW)
    assert is_event_eligible_for_window(_card(NHL), NOW, w_start, w_end) is True
    assert _precheck(NHL, w_start, w_end) is not None


def _precheck(sport_key: str, w_start: datetime, w_end: datetime):
    event = SimpleNamespace(
        status="live",
        commence_time=NOW - timedelta(hours=1),
        home_score=1,
        away_score=0,
        home_team_name="Home",
        away_team_name="Away",
        sport=SimpleNamespace(key=sport_key),
    )
    return _precheck_event_window_eligibility(
        event,
        effective_now=NOW,
        window_start=w_start,
        window_end=w_end,
        league=None,
        team_lookup=None,
    )
