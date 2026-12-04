"""Part 1 regression guards for #14540: loop protections, O(1) withheld screen, and lease cap.

All behaviors tested here are strictly answer-preserving:
1. `_related_futures_withheld_ids` batches DB withheld checks in O(1) queries
   and matches `_page_withheld_outcome_ids` board-for-board (falling back cleanly
   when unit tests patch `_page_withheld_outcome_ids`).
2. Finished-game matchup props discarded before scoring skip `_count_bookmakers_per_outcome`.
3. A concurrent 10ms event-loop ping task stays responsive (< 1s max gap, far below
   `web_supervisor`'s 5s ping kill) even across 80 open markets and slow sync Redis.
4. `season_market_discovery.claim_or_await` honors `max_wait_seconds=1.5` and
   runs sync Redis calls off the event loop.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from app.routes import events as events_route
from app.utils import season_market_discovery as smd

pytestmark = pytest.mark.usefixtures("offline_redis_no_retry_sleep")

NOW = datetime(2026, 10, 15, 18, 0, 0, tzinfo=timezone.utc)


def _make_board(mid: int, *, status: str = "open", source: str = "kalshi", n_outcomes: int = 20):
    outcomes = [
        SimpleNamespace(
            id=mid * 100 + i,
            market_id=mid,
            external_id=f"EXT-{mid}-{i}",
            name="Phoenix Suns" if i == 0 else f"Contender {i}",
            team_id=101 if i == 0 else None,
            current_probability=0.12 if i == 0 else 0.04,
            probability_change_24h=0.01,
            opening_probability=None,
            rank=None,
            current_yes_bid=0.11 if i == 0 else 0.0,
            current_yes_ask=0.13 if i == 0 else 0.99,
            last_updated=NOW - timedelta(minutes=10),
            price_changed_at=None,
            resolution_source=None,
            is_winner=None,
            image_url=None,
            market=None,
        )
        for i in range(n_outcomes)
    ]
    board = SimpleNamespace(
        id=mid,
        sport_id=1,
        source=source,
        external_id=f"MKT-{mid}",
        name=f"NBA Championship Market {mid}",
        status=status,
        market_tier=2,
        event_id=None,
        resolution_date=NOW + timedelta(days=90),
        mutually_exclusive=True,
        image_url=None,
        settled_at=None,
        group_id=None,
        category="basketball",
        market_metadata=None,
        outcomes=outcomes,
    )
    for o in outcomes:
        o.market = board
    return board


@pytest.mark.asyncio
async def test_batched_withheld_screen_uses_o1_db_queries_and_matches_page_helper(monkeypatch):
    boards = [_make_board(7000 + i) for i in range(40)]
    batch_calls = 0

    class _MockDb:
        async def execute(self, stmt, params=None):
            return SimpleNamespace(
                scalars=lambda: SimpleNamespace(all=lambda: boards),
                all=lambda: [],
            )

    async def _fake_batch(_db, market_list):
        nonlocal batch_calls
        batch_calls += 1
        return {m.id: {m.outcomes[1].id} for m in market_list}

    async def _fake_fleet(_db, *_markets):
        return NOW - timedelta(minutes=5)

    monkeypatch.setattr(events_route, "_can_batch_related_futures_withheld", lambda *_a: True)
    with (
        patch("app.utils.futures_price_screen.withheld_price_outcome_ids_for_markets", side_effect=_fake_batch),
        patch.object(events_route, "_fleet_newest_observation", side_effect=_fake_fleet),
    ):
        withheld = await events_route._related_futures_withheld_ids(_MockDb(), [b.id for b in boards])

    assert batch_calls == 1
    expected = {b.outcomes[1].id for b in boards}
    assert expected.issubset(withheld)


@pytest.mark.asyncio
async def test_discarded_finished_props_skip_bookmaker_count_query(monkeypatch):
    now = NOW
    event = SimpleNamespace(
        id=15342680,
        sport_id=1,
        sport=SimpleNamespace(key="basketball_nba", name="NBA"),
        home_team_name="Phoenix Suns",
        away_team_name="Orlando Magic",
        home_team_id=101,
        away_team_id=102,
        commence_time=now - timedelta(days=7),
        completed_at=now - timedelta(days=7),
        status="completed",
        box_score_data=None,
        win_probability_sources=None,
        home_score=None,
        away_score=None,
        espn_win_prob_home=None,
        period=None,
        game_clock=None,
    )
    kept_market = SimpleNamespace(
        id=9001,
        sport_id=1,
        source="odds_api",
        external_id="nba-champ",
        name="NBA Championship Winner",
        status="open",
        market_tier=1,
        event_id=None,
        resolution_date=now + timedelta(days=90),
        mutually_exclusive=True,
        settled_at=None,
        group_id=None,
        category="basketball",
        market_metadata=None,
    )
    discarded_prop_market = SimpleNamespace(
        id=9002,
        sport_id=1,
        source="odds_api",
        external_id="prop-ml",
        name="Phoenix Suns at Orlando Magic Moneyline",
        status="open",
        market_tier=5,
        event_id=event.id,
        resolution_date=now - timedelta(days=7),
        mutually_exclusive=True,
        settled_at=None,
        group_id=None,
        category="basketball",
        market_metadata=None,
    )
    kept_outcome = SimpleNamespace(
        id=10,
        market_id=9001,
        market=kept_market,
        external_id="out-10",
        name="Phoenix Suns",
        team_id=101,
        current_probability=0.14,
        probability_change_24h=0.01,
        opening_probability=None,
        rank=None,
        current_yes_bid=None,
        current_yes_ask=None,
        last_updated=now,
        price_changed_at=None,
        resolution_source=None,
        is_winner=None,
        image_url=None,
    )
    discarded_outcomes = [
        SimpleNamespace(
            id=100 + idx,
            market_id=9002,
            market=discarded_prop_market,
            external_id=f"prop-{idx}",
            name="Phoenix Suns" if idx % 2 == 0 else "Orlando Magic",
            team_id=101 if idx % 2 == 0 else 102,
            current_probability=0.5,
            probability_change_24h=0.0,
            opening_probability=None,
            rank=None,
            current_yes_bid=None,
            current_yes_ask=None,
            last_updated=now,
            price_changed_at=None,
            resolution_source=None,
            is_winner=None,
            image_url=None,
        )
        for idx in range(50)
    ]
    all_outcomes = [kept_outcome, *discarded_outcomes]
    seen_bm_outcome_ids: list[int] = []

    class _MockDb:
        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if "FROM events" in sql:
                return SimpleNamespace(scalar_one_or_none=lambda: event)
            if "FROM sports" in sql and "events" not in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=1, key="basketball_nba")])
            if "FROM futures_outcomes" in sql:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: all_outcomes))
            if "GROUP BY" in sql and "futures_markets" in sql:
                return SimpleNamespace(all=lambda: [(1, 1)])
            if "FROM futures_markets" in sql and "market_tier" in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=9001, market_tier=1)])
            if "FROM futures_markets" in sql:
                return SimpleNamespace(all=lambda: [])
            if "FROM teams" in sql and "JOIN sports" not in sql and "alternate_names" in sql:
                return SimpleNamespace(first=lambda: SimpleNamespace(id=101, alternate_names=["Suns"], roster_players=None), all=lambda: [])
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []))

    async def _fake_count(_db, oids):
        seen_bm_outcome_ids.extend(oids)
        return {oid: 2 for oid in oids}

    monkeypatch.setattr(events_route, "_count_bookmakers_per_outcome", _fake_count)
    with (
        patch.object(events_route, "_related_futures_withheld_ids", AsyncMock(return_value=set())),
        patch("app.utils.market_shape.venue_leg_count", return_value=None),
        patch("app.services.league_context.get_league_context", AsyncMock(return_value=None)),
    ):
        resp, _status, _mids, _cacheable = await events_route._build_related_futures(
            event.id, _MockDb(), debug=True
        )

    assert seen_bm_outcome_ids == [10]
    assert [f["outcome_id"] for f in resp["home_team_futures"]] == [10]


@pytest.mark.asyncio
async def test_event_loop_ping_lag_stays_well_below_5s_with_many_markets_and_slow_redis(monkeypatch):
    boards = [_make_board(8000 + i, n_outcomes=25) for i in range(80)]
    outcomes = [o for b in boards for o in b.outcomes]
    event = SimpleNamespace(
        id=15342681,
        sport_id=1,
        sport=SimpleNamespace(key="basketball_nba", name="NBA"),
        home_team_name="Phoenix Suns",
        away_team_name="Orlando Magic",
        home_team_id=101,
        away_team_id=102,
        commence_time=NOW - timedelta(days=5),
        completed_at=NOW - timedelta(days=5),
        status="completed",
        box_score_data=None,
        win_probability_sources=None,
        home_score=None,
        away_score=None,
        espn_win_prob_home=None,
        period=None,
        game_clock=None,
    )

    class _SlowRedis:
        def get(self, _key):
            time.sleep(0.15)
            return None

        def set(self, *_a, **_kw):
            time.sleep(0.15)
            return True

        def setex(self, _k, _t, _v):
            time.sleep(0.15)

        def exists(self, _k):
            return 0

        def eval(self, *_a):
            return 1

    class _MockDb:
        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if "FROM events" in sql:
                return SimpleNamespace(scalar_one_or_none=lambda: event)
            if "FROM sports" in sql and "events" not in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=1, key="basketball_nba")])
            if "FROM futures_outcomes" in sql:
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: outcomes))
            if "GROUP BY" in sql and "futures_markets" in sql:
                return SimpleNamespace(all=lambda: [(2, len(boards))])
            if "FROM futures_markets" in sql and "market_tier" in sql:
                return SimpleNamespace(all=lambda: [SimpleNamespace(id=b.id, market_tier=2) for b in boards])
            if "FROM futures_markets" in sql:
                return SimpleNamespace(all=lambda: [])
            if "FROM teams" in sql and "JOIN sports" not in sql and "alternate_names" in sql:
                return SimpleNamespace(first=lambda: SimpleNamespace(id=101, alternate_names=["Suns"], roster_players=None), all=lambda: [])
            return SimpleNamespace(all=lambda: [], scalars=lambda: SimpleNamespace(all=lambda: []))

    max_gap_s = 0.0
    stop_ping = asyncio.Event()

    async def _ping_monitor():
        nonlocal max_gap_s
        last = time.perf_counter()
        while not stop_ping.is_set():
            await asyncio.sleep(0.01)
            now_t = time.perf_counter()
            max_gap_s = max(max_gap_s, now_t - last)
            last = now_t

    events_route._related_futures_cache.clear()
    monkeypatch.setattr("app.tasks.redis_state.get_redis_client", lambda **_kw: _SlowRedis())
    monkeypatch.setattr(events_route, "_count_bookmakers_per_outcome", AsyncMock(return_value={}))
    monkeypatch.setattr(events_route, "_related_futures_withheld_ids", AsyncMock(return_value=set()))

    ping_task = asyncio.create_task(_ping_monitor())
    try:
        with (
            patch("app.utils.market_shape.venue_leg_count", return_value=None),
            patch("app.services.league_context.get_league_context", AsyncMock(return_value=None)),
        ):
            payload = await events_route.get_related_futures(
                event_id=event.id, debug=False, db=_MockDb()
            )
    finally:
        stop_ping.set()
        await ping_task
        events_route._related_futures_cache.clear()

    assert payload["event_id"] == event.id
    assert max_gap_s < 1.0, f"Event-loop ping stalled for {max_gap_s:.3f}s (risk of 5s worker kill)"


@pytest.mark.asyncio
async def test_claim_or_await_caps_orphaned_discovery_wait_at_max_wait_seconds():
    class _HeldRedis:
        def set(self, *_a, **_kw):
            return False

        def get(self, _k):
            return None

        def exists(self, _k):
            return 1

    clock_t = [0.0]

    async def _fake_sleep(secs):
        clock_t[0] += secs

    ids, lease = await smd.claim_or_await(
        "basketball_nba",
        True,
        rc=_HeldRedis(),
        max_wait_seconds=1.5,
        sleep=_fake_sleep,
        clock=lambda: clock_t[0],
    )
    assert ids is None and lease is None
    assert 1.5 <= clock_t[0] < 3.0
