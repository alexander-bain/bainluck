"""#15398: the week ranks its own screened game props."""

from __future__ import annotations

import json
from collections import namedtuple
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

# Imported for its side effect, before any test here patches the licence registry.
# ``app.utils.grouping_licences`` re-exports the registry's functions with
# ``from ... import name``. If its first import in a worker happens while a test
# has ``grouping_licence_registry.load_grouping_licences`` patched, the patched
# function is bound into ``grouping_licences`` for the rest of the process and every
# later test that reads a licence fails (master b9a4cdfeab, seven tests in one shard).
import app.utils.grouping_licences  # noqa: F401
from app.routes import containers as route
from app.tasks import container_hub_warmer, container_week_leaders
from app.utils import request_cache
from app.utils.container_nfl_leaders import (
    WeekGameProps,
    build_week_leaders,
    compose_week_leader_card,
)
from app.utils.container_nfl_leaders_cache import (
    WEEK_LEADERS_DISCOVER_KEY,
    WEEK_PROP_LEADERS_KIND,
    decode_week_leaders,
    filter_week_leader_cards,
    is_week_leader_card,
    week_game_ids,
    week_leaders_key,
    week_prop_leaders_licensed,
)
from tests.test_container_week_preview_12337 import WeekSession

NOW = datetime(2026, 12, 9, 23, tzinfo=timezone.utc)
PLAYERS = (
    "Mara Quill",
    "Iona Vale",
    "Kit Arden",
    "Nell Ember",
    "Rune Moss",
    "Ari Grove",
)
HOME = "Port City 88ers"
AWAY = "Cedar Bay Owls"
RUNGS = (
    ("passing_touchdowns", 3),
    ("rushing_yards", 100),
    ("receiving_yards", 100),
    ("touchdowns", 1),
)


def _prop(
    name: str,
    market_id: int,
    probability: float = 0.4312,
    stat: str = "passing_touchdowns",
    value: int = 3,
) -> dict:
    return {
        "_market_id": market_id,
        "player": {"name": name, "key": name.casefold()},
        "player_team": "home",
        "stat": {"key": stat},
        "line": {"kind": "count_at_least", "value": value},
        "side": "over",
        "period": "full_game",
        "over_probability": probability,
        "source_mark": {"state": "single"},
        "observed_at": (NOW - timedelta(minutes=5)).isoformat(),
    }


def _game(
    event_id: int, *props: dict, offset_hours: int | None = None
) -> WeekGameProps:
    return WeekGameProps(
        NOW + timedelta(hours=offset_hours if offset_hours is not None else event_id),
        {
            "event_id": event_id,
            "home_team": HOME,
            "away_team": AWAY,
            "status": "scheduled",
            "player_props": list(props),
        },
        {prop["_market_id"] for prop in props},
        NOW.timestamp() + 90,
    )


def _top(section: dict) -> list[dict]:
    return section["visual_block"]["items"]


def test_week_builds_four_lists_with_five_rows_and_game_time_breaks_ties():
    probabilities = [0.4312, 0.4349, 0.285, 0.27, 0.18, 0.18]
    games = {}
    for event_id, (name, probability) in enumerate(
        zip(PLAYERS, probabilities), start=1
    ):
        games[event_id] = _game(
            event_id,
            *(
                _prop(name, event_id * 10 + i, probability, stat=stat, value=value)
                for i, (stat, value) in enumerate(RUNGS)
            ),
        )

    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    assert leaders.summary == {
        "status": "ready",
        "game_count": 6,
        "evaluated_game_count": 6,
        "unavailable_game_ids": [],
        "omitted": [],
    }
    assert [section["class"] for section in leaders.sections] == [
        f"week_{stat}" for stat, _ in RUNGS
    ]
    for section in leaders.sections:
        items = _top(section)
        assert section["layout"] == section["visual_block"]["form_id"] == "leader_bars"
        assert section["members"] == []
        assert section["count"] == len(items) == 5
        assert [row["name"] for row in items] == list(PLAYERS[:5])
        assert [row["probability"] for row in items] == probabilities[:5]
        assert [row["rendered_percent"] for row in items] == [43, 43, 29, 27, 18]
        assert [row["rank"] for row in items] == [1, 1, 3, 4, 5]
        assert [row["tied"] for row in items] == [True, True, False, False, True]
        assert all(row["team"] == HOME for row in items)


def test_minimum_games_and_distinct_players_are_independent():
    games = {
        1: _game(1, *(_prop(name, 10 + i) for i, name in enumerate(PLAYERS))),
        2: _game(2, _prop(PLAYERS[0], 20)),
        3: _game(3),
        4: _game(4),
        5: _game(5),
    }
    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    assert leaders.sections == []
    assert leaders.summary["omitted"][0] == {
        "class": "week_passing_touchdowns",
        "reason": "insufficient_game_coverage",
        "qualifying_games": 2,
        "qualifying_players": 6,
    }

    for event_id, name in enumerate((PLAYERS[0], PLAYERS[0], PLAYERS[1]), start=1):
        games[event_id] = _game(event_id, _prop(name, event_id))
    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    assert leaders.sections == []
    assert leaders.summary["omitted"][0] == {
        "class": "week_passing_touchdowns",
        "reason": "insufficient_players",
        "qualifying_games": 3,
        "qualifying_players": 2,
    }
    games[3] = _game(3, _prop(PLAYERS[1], 31), _prop(PLAYERS[2], 32))
    [section] = build_week_leaders(set(games), games, now=NOW.timestamp()).sections
    assert [row["name"] for row in _top(section)] == list(PLAYERS[:3])


@pytest.mark.parametrize(
    "change",
    [
        {"observed_at": (NOW - timedelta(days=2)).isoformat()},
        {"observed_at": None},
        {"source_mark": {"state": "none", "reason": "no_probability"}},
        {"price_withheld": True},
        {"hit": False},
        {"side": "under"},
        {"line": {"kind": "count_at_least", "value": 2}},
        {"player_team": None},
    ],
)
def test_refused_price_or_wrong_rung_never_counts(change):
    games = {
        i: _game(i, {**_prop(name, i), **change})
        for i, name in enumerate(PLAYERS[:3], start=1)
    }
    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    assert leaders.sections == []
    assert leaders.summary["status"] == "ready"
    assert leaders.summary["omitted"][0]["qualifying_games"] == 0


def test_live_requires_a_game_time_reading_and_caps_the_snapshot_at_its_expiry():
    games = {
        i: _game(i, _prop(name, i), offset_hours=-1)
        for i, name in enumerate(PLAYERS[:3], start=1)
    }
    for i, game in games.items():
        game.body["status"] = "live"
        game.body["player_props"][0]["observed_at"] = (
            NOW - timedelta(minutes=29, seconds=45)
        ).isoformat()
    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    assert len(leaders.sections) == 1
    assert leaders.valid_until == NOW.timestamp() + 15

    for game in games.values():
        game.body["player_props"][0]["observed_at"] = (
            game.kickoff - timedelta(seconds=1)
        ).isoformat()
    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    assert leaders.sections == []


def test_unlinked_and_finished_games_cannot_supply_a_price():
    games = {
        1: replace(_game(1, _prop(PLAYERS[0], 1, 0.7)), linked_market_ids=set()),
        2: _game(2, _prop(PLAYERS[1], 2, 0.8)),
        3: _game(3, _prop(PLAYERS[2], 3, 0.9)),
    }
    games[2].body["status"] = "completed"
    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    assert leaders.sections == []
    assert leaders.summary["omitted"][0]["qualifying_games"] == 1


@pytest.mark.parametrize("malformed_reply", [False, True])
async def test_worker_reports_one_broken_game_and_keeps_healthy_rows(
    monkeypatch, malformed_reply
):
    event_ids = {1, 2, 3, 4}
    EventRow = namedtuple("EventRow", "id commence_time status")
    games = {i: _game(i, _prop(name, i)) for i, name in enumerate(PLAYERS[:4], start=1)}
    fixtures = [EventRow(i, g.kickoff, "scheduled") for i, g in games.items()]
    db = SimpleNamespace(
        execute=AsyncMock(
            side_effect=[
                SimpleNamespace(all=lambda: fixtures),
                SimpleNamespace(all=lambda: [(i, i) for i in event_ids]),
            ]
        )
    )

    @asynccontextmanager
    async def session():
        yield db

    async def read_game(event_id, kickoff, status, client):
        game = games[event_id]
        if event_id == 4:
            if malformed_reply:
                return {**game.body, "status": None}, game.valid_until
            raise RuntimeError("fixture game unavailable")
        return game.body, game.valid_until

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    monkeypatch.setattr("app.services.database.async_session_maker", session)
    monkeypatch.setattr(container_week_leaders, "_read_game_markets", read_game)
    monkeypatch.setattr(container_week_leaders, "datetime", Clock)
    leaders = await container_week_leaders.prepare_week_leaders(
        event_ids, None, budget_s=1
    )
    [section] = leaders.sections
    assert [row["event_id"] for row in _top(section)] == [1, 2, 3]
    assert leaders.summary["status"] == "partial"
    assert leaders.summary["unavailable_game_ids"] == [4]
    assert db.execute.await_count == 2


async def test_worker_snapshot_is_served_after_games_and_before_markets(
    monkeypatch, active_licence
):
    session = WeekSession(count=24)
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    published = await route.read_published(
        session, session.hub.slug, include_headers=True
    )
    ids = week_game_ids(published.members, published.container_id)
    assert len(ids) == 14

    games = {i: _game(i) for i in ids}
    for i, name in enumerate(PLAYERS, start=1):
        games[i] = _game(i, _prop(name, i))
    games[7] = _game(7, _prop("Lark Winter", 7))
    leaders = build_week_leaders(ids, games, now=NOW.timestamp())
    monkeypatch.setattr(route.time, "time", lambda: NOW.timestamp())

    class WorkerRedis(dict):
        def set(self, key, body, *, ex):
            assert 0 < ex <= 90
            self[key] = body

    class ReaderRedis:
        async def get(self, key):
            return store.get(key)

    store = WorkerRedis()
    prepare = AsyncMock(return_value=leaders)
    monkeypatch.setattr(container_week_leaders, "prepare_week_leaders", prepare)
    await container_hub_warmer._warm_week_leaders(store, published, 1)
    key = week_leaders_key(published.slug, published.revision)
    assert decode_week_leaders(store[key], NOW.timestamp()) == leaders

    monkeypatch.setattr(
        request_cache, "get_shared_async_redis", AsyncMock(return_value=ReaderRedis())
    )
    entry = await route._build_reader_entry(session, published, True, compact=True)
    payload = json.loads(entry.body)
    classes = [section["class"] for section in payload["sections"]]
    leader_index = classes.index("week_passing_touchdowns")
    assert classes.index("match_winner") < leader_index < len(classes) - 1
    assert payload["member_count"] == 26
    assert payload["week_leaders"] == leaders.summary
    assert sum(len(ids) for ids in session.hydrated) == 12
    assert entry.stale_until <= leaders.valid_until
    assert prepare.await_count == 1

    # Expired or malformed sidecars also leave ordinary hydration bounded.
    store[key] = json.dumps({**json.loads(leaders.encode()), "sections": [None]})
    cold = json.loads(
        (await route._build_reader_entry(session, published, True, compact=True)).body
    )
    assert cold["week_leaders"]["status"] == "unavailable"
    assert cold["week_leaders"]["omitted"][0]["qualifying_games"] is None
    assert all(
        section["class"] != "week_passing_touchdowns" for section in cold["sections"]
    )
    assert prepare.await_count == 1


@pytest.mark.parametrize(
    ("bid", "ask", "has_price"), [(0.4, 0.45, True), (0, 0.38, False)]
)
async def test_week_uses_the_real_games_book_screen(monkeypatch, bid, ask, has_price):
    from app.routes import events
    from app.utils import latest_observation
    from tests.integration.test_route_events_seeded import (
        _make_event,
        _make_event_detail_session,
        _make_futures_market,
        _make_outcome,
    )
    from tests.test_container_hydrated_reader_9636 import _Result

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz)

    event = _make_event(
        id=1,
        home_team=HOME,
        away_team=AWAY,
        sport_key="americanfootball_nfl",
        status="scheduled",
        home_score=None,
        away_score=None,
    )
    event.commence_time = NOW + timedelta(hours=1)
    event.box_score_data = None
    market = _make_futures_market(
        id=11,
        name=f"{AWAY} at {HOME}: Passing Touchdowns",
        sport_category="football",
    )
    market.category = "game_prop"
    market.external_id = "KXNFLPASSTDS"
    market.event_id = event.id
    market.commence_time = event.commence_time
    leg = _make_outcome(
        id=111, market_id=market.id, name=f"{PLAYERS[0]}: 3+", probability=0.4312
    )
    leg.current_yes_bid = bid
    leg.current_yes_ask = ask
    db = _make_event_detail_session(event=event, futures=[market], outcomes=[leg])
    execute = db.execute

    async def execute_with_roster(stmt, *args, **kwargs):
        if str(stmt).startswith("SELECT teams.name, teams.roster_players"):
            return _Result([(HOME, [{"name": PLAYERS[0]}]), (AWAY, [])])
        return await execute(stmt, *args, **kwargs)

    db.execute = execute_with_roster
    monkeypatch.setattr(events, "datetime", Clock)
    monkeypatch.setattr(
        latest_observation,
        "load_latest_observed_at",
        AsyncMock(return_value={leg.id: NOW - timedelta(minutes=2)}),
    )
    body, _, _ = await events._build_game_markets(event.id, db)

    games = {
        1: WeekGameProps(event.commence_time, body, {market.id}, NOW.timestamp() + 90),
        2: _game(2, _prop(PLAYERS[1], 2, 0.4)),
        3: _game(3, _prop(PLAYERS[2], 3, 0.3)),
    }
    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    if not has_price:
        assert body["player_props"] == []
        assert leaders.sections == []
        assert leaders.summary["omitted"][0]["qualifying_players"] == 2
    else:
        [game_row] = body["player_props"]
        [section] = leaders.sections
        assert _top(section)[0]["name"] == PLAYERS[0]
        assert _top(section)[0]["probability"] == game_row["over_probability"] == 0.4312


def _patch_licence_loader(monkeypatch, loader):
    """Replace the licence loader for one test, in both modules that hold the name.

    Both are restored at teardown. The stand-in must accept the optional path the
    real loader takes, because callers pass it positionally.
    """
    from app.utils import grouping_licence_registry, grouping_licences

    monkeypatch.setattr(grouping_licence_registry, "load_grouping_licences", loader)
    monkeypatch.setattr(grouping_licences, "load_grouping_licences", loader)


@pytest.fixture
def active_licence(monkeypatch):
    entry = {"status": "PASS", "exam_receipt": "fixture-only receipt"}
    _patch_licence_loader(
        monkeypatch,
        lambda *args, **kwargs: {"kinds": {WEEK_PROP_LEADERS_KIND: entry}},
    )
    return entry


def test_one_definition_renders_the_same_set_and_card(active_licence):
    games = {i: _game(i, _prop(name, i)) for i, name in enumerate(PLAYERS, start=1)}
    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    reversed_games = dict(reversed(list(games.items())))
    assert (
        build_week_leaders(set(games), reversed_games, now=NOW.timestamp()) == leaders
    )
    slug = "nfl-2026-week-14"
    href = f"/collections/{slug}"
    bundle = compose_week_leader_card(
        slug, 4, leaders, destination_href=href, now=NOW.timestamp()
    )
    assert bundle is not None
    card = bundle["data"]["roundup"]["machinery_card"]
    assert card["form_id"] == "leader_bars"
    assert card["rows"] == _top(leaders.sections[0])
    assert bundle["data"]["collection_ref"] == {
        "slug": slug,
        "href": href,
        "name": "NFL Week 14",
        "revision": 4,
        "collection_count": len(card["rows"]),
    }
    assert card["destination_href"].endswith(f"/{slug}")
    playoffs = compose_week_leader_card(  # #12609: a playoff round is named, not numbered
        "nfl-2026-postseason-week-1", 4, leaders, destination_href=href, now=NOW.timestamp()
    )
    assert playoffs["data"]["collection_ref"]["name"] == "NFL Wild Card"
    assert (
        compose_week_leader_card(
            slug, None, leaders, destination_href=href, now=NOW.timestamp()
        )
        is None
    )

    other = {"type": "event", "data": {"id": 80}}
    payload = {"items": [bundle, other]}
    assert filter_week_leader_cards(payload, NOW.timestamp()) is payload
    assert filter_week_leader_cards(payload, leaders.valid_until)["items"] == [other]
    active_licence["status"] = "SUSPENDED"
    assert filter_week_leader_cards(payload, NOW.timestamp())["items"] == [other]


async def test_held_kind_withholds_the_feature_and_keeps_the_prior_week_body(
    monkeypatch,
):
    from app.utils.container_read_cache import container_read_cache_key

    session = WeekSession(count=20)
    published = await route.read_published(
        session, session.hub.slug, include_headers=True
    )
    ids = week_game_ids(published.members, published.container_id)
    games = {i: _game(i, _prop(f"Player {i}", i)) for i in ids}
    leaders = build_week_leaders(ids, games, now=NOW.timestamp())
    monkeypatch.setattr(route.time, "time", lambda: NOW.timestamp())
    assert not week_prop_leaders_licensed()
    held_key = container_read_cache_key(published.slug, published.revision, True, True)
    entry = await route._build_entry(
        session, published, True, compact=True, week_leaders=leaders
    )
    assert "week_leaders" not in json.loads(entry.body)
    assert ":v4:" in held_key

    _patch_licence_loader(
        monkeypatch,
        lambda *args, **kwargs: {"kinds": {WEEK_PROP_LEADERS_KIND: {"status": "PASS"}}},
    )
    assert not week_prop_leaders_licensed()


async def test_licensed_worker_card_uses_the_same_week_on_discover(
    monkeypatch, active_licence
):
    from app.utils import roundup_containers as roundup
    from tests.test_machinery_quiet_grouping_prewarm_13183 import (
        _fake_mach_base,
        _patch_bundle_renderer,
    )

    prewarm = import_module("app.tasks.precompute_category_pages")
    games = {i: _game(i, _prop(name, i)) for i, name in enumerate(PLAYERS, start=1)}
    leaders = build_week_leaders(set(games), games, now=NOW.timestamp())
    slug = "nfl-2026-week-14"
    published = SimpleNamespace(slug=slug, revision=4)

    class WorkerRedis(dict):
        def set(self, key, body, *, ex):
            assert 0 < ex <= 90
            self[key] = body

        def setex(self, key, ttl, body):
            self[key] = body

    class ReaderRedis:
        async def get(self, key):
            return store.get(key)

    store = WorkerRedis()
    monkeypatch.setattr(container_hub_warmer.time, "time", lambda: NOW.timestamp())
    await container_hub_warmer._publish_discover_week_card(store, published, leaders)
    assert store[WEEK_LEADERS_DISCOVER_KEY]
    monkeypatch.setattr(
        request_cache, "get_shared_async_redis", AsyncMock(return_value=ReaderRedis())
    )
    monkeypatch.setattr(roundup, "ensure_optional_roundup_candidates", lambda: None)
    monkeypatch.setattr(roundup, "ROUNDUP_PRODUCERS", {})
    items = [
        {"type": "event", "data": {"id": i, "home_team": HOME, "away_team": AWAY}}
        for i in range(20)
    ]
    out = await roundup.add_roundup_feed_items(
        {}, items, now=NOW, include_machinery=True, machinery_only=True
    )
    [card] = [item for item in out if is_week_leader_card(item)]
    assert card["data"]["collection_ref"]["slug"] == slug
    assert card["data"]["member_ids"] == [1, 2, 3, 4, 5]
    assert len(
        filter_week_leader_cards({"items": out}, NOW.timestamp())["items"]
    ) == len(out)
    assert await roundup.add_roundup_feed_items({}, items, now=NOW) == items

    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    rendered = _patch_bundle_renderer(monkeypatch)
    base = _fake_mach_base(NOW.timestamp())
    result = prewarm._publish_machinery_feed_from_prewarm_base(
        store, mach_base=base, label="discover", killed_slugs=set()
    )
    assert result["outcome"] == "ok"
    assert rendered == [1]
    killed = prewarm._publish_machinery_feed_from_prewarm_base(
        store, mach_base=base, label="discover", killed_slugs={slug}
    )
    assert killed["outcome"] == "empty"
    assert rendered == [1]


def test_discover_selects_the_week_in_progress_or_the_next_slate():
    collections = [
        {"slug": "nfl-2026-week-13", "status": "final"},
        {"slug": "nfl-2026-week-16", "status": "scheduled"},
        {"slug": "nfl-2026-week-14", "status": "live"},
        {"slug": "nfl-2026-week-15", "status": "scheduled"},
    ]
    assert container_hub_warmer._discover_week_slug(collections) == "nfl-2026-week-14"
    collections[2]["status"] = "final"
    assert container_hub_warmer._discover_week_slug(collections) == "nfl-2026-week-15"
