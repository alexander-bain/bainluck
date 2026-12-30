"""#10090 — the 30-second venue poll: dark switch, budgets, rotation, history
bound, hand-off reading, Kalshi refusals, 429 back-off and the time budget.

The SQL and the write path are proved against real Postgres in
``tests/integration/test_futures_price_refresh_writes_pg.py`` (the ``#10090``
section at its end, run by CI's search-recall step).
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.tasks import venue_poll_30s as v


# ── the switch ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "raw, expected",
    [
        # Unset is `polymarket` since the settings freeze (docs/live-settings.md);
        # set and empty is still off.
        (None, {"polymarket"}),
        ("", set()),
        ("0", set()),
        ("off", set()),
        ("1", {"kalshi", "polymarket"}),
        ("all", {"kalshi", "polymarket"}),
        ("kalshi", {"kalshi"}),
        ("polymarket, kalshi", {"kalshi", "polymarket"}),
        ("bogus", set()),
    ],
)
def test_the_switch_is_off_unless_it_names_a_venue_and_unset_is_polymarket(raw, expected):
    env = {} if raw is None else {v.ENABLED_ENV: raw}
    assert v.enabled_venues(env) == expected


def test_a_dark_tick_body_touches_neither_redis_nor_the_database(monkeypatch):
    from app import tasks

    monkeypatch.setenv(v.ENABLED_ENV, "0")

    def explode(*_a, **_k):
        raise AssertionError("a dark tick must not take a lease or open a session")

    monkeypatch.setattr("app.utils.single_flight.single_flight", explode)
    monkeypatch.setattr("app.tasks.base.get_task_session", explode)
    assert tasks.poll_venue_prices_30s.run() == {"status": "disabled", "terminal": "complete"}


def test_the_beat_entry_is_30_seconds_on_realtime_and_expires_in_one_period():
    from app.tasks import celery_app

    entry = celery_app.conf.beat_schedule["poll-venue-prices-30s"]
    assert entry["task"] == "app.tasks.poll_venue_prices_30s"
    assert entry["schedule"] == 30.0
    assert entry["options"]["expires"] == 30
    assert celery_app.conf.task_routes["app.tasks.poll_venue_prices_30s"] == {"queue": "realtime"}


# ── budgets and rotation ──────────────────────────────────────────────────────


def _unit(key, n, market=None):
    market = int(key) if market is None else market
    return v.Unit(key, {market: [(market * 1000 + i, f"T{key}-{i}") for i in range(n)]})


def test_kalshi_requests_pack_whole_markets_within_the_ticker_and_request_budgets():
    units = [_unit(str(k), 30) for k in range(1, 11)]  # 300 tickers
    groups = v.kalshi_requests(units, budget=2)
    chunks = [c for _u, cs in groups for c in cs]
    assert len(chunks) == 2
    assert all(len(c) <= v.KALSHI_TICKERS_PER_REQUEST for c in chunks)
    # A market is never split: each group's tickers are exactly its markets'.
    for group_units, cs in groups:
        assert sum(u.leg_count() for u in group_units) == sum(len(c) for c in cs)
    assert [g[0][0].key for g in groups] == ["1", "4"]


def test_a_market_larger_than_one_request_spans_requests_and_counts_against_the_budget():
    big = _unit("1", 250)
    groups = v.kalshi_requests([big, _unit("2", 5)], budget=3)
    assert len(groups[0][1]) == 3 and groups[0][0] == [big]
    assert len(groups) == 1  # the budget is spent; market 2 waits for the next pass
    assert v.kalshi_requests([big], budget=2) == []  # never half a market


def test_a_market_larger_than_the_whole_budget_is_skipped_and_counted_not_a_wedge():
    # lane1's R2 second instance: at the head of the rotation it packed nothing,
    # the pass read as `done` and the cursor never moved.
    stats: dict = {}
    small = _unit("2", 5)
    groups = v.kalshi_requests([_unit("1", 300), small], 2, stats)
    assert groups == [([small], [[ext for _o, ext in small.legs[2]]])]
    assert stats == {"units_oversize": 1}


def test_polymarket_requests_batch_events_within_the_budget():
    units = [_unit(str(k), 2) for k in range(1, 46)]
    groups = v.polymarket_requests(units, budget=2)
    assert [len(cs[0]) for _u, cs in groups] == [v.PM_EVENTS_PER_REQUEST] * 2


def test_rotation_starts_after_the_cursor_and_wraps():
    units = [_unit(str(k), 1) for k in (3, 10, 25)]
    assert [u.key for u in v.rotate(units, "10")] == ["25", "3", "10"]
    assert [u.key for u in v.rotate(units, None)] == ["3", "10", "25"]
    assert [u.key for u in v.rotate(units, "99")] == ["3", "10", "25"]


def test_build_units_groups_polymarket_markets_by_gamma_event():
    rows = [(1, "500", 11, "0xa_yes"), (1, "500", 12, "0xa_no"), (2, "500", 21, "0xb"), (3, None, 31, "0xc")]
    (unit,) = v.build_units("polymarket", rows)
    assert unit.key == "500" and unit.legs == {1: [(11, "0xa_yes"), (12, "0xa_no")], 2: [(21, "0xb")]}


def test_items_for_a_polymarket_market_are_its_own_conditions_only():
    found = [{"external_id": "0xa"}, {"external_id": "0xb"}]
    assert v._items_for_market("polymarket", [(1, "0xa_yes"), (2, "0xa_no")], found) == [{"external_id": "0xa"}]


# ── the history bound ─────────────────────────────────────────────────────────


def _poll(stored=None, now=None):
    now = now or datetime(2026, 10, 30, 14, 0, tzinfo=timezone.utc)
    return v.PollWrite(
        fetched_at=now,
        now=now,
        stored=stored or {},
        allowed=frozenset({1, 2}),
    )


def test_a_leg_whose_price_and_book_are_unchanged_is_not_written():
    poll = _poll(stored={1: (0.4, 0.39, 0.41)})
    stats = {}
    assert poll.admit(1, 0.4, 0.39, 0.41, stats) is False
    assert stats == {"legs_unchanged": 1} and 1 in poll.unchanged
    assert poll.admit(1, 0.4, 0.38, 0.41, stats) is True  # the book moved


def test_a_leg_the_pass_does_not_poll_is_never_admitted():
    stats = {}
    assert _poll().admit(99, 0.5, 0.49, 0.51, stats) is False
    assert stats == {"legs_not_polled": 1}


def test_history_points_on_change_at_most_one_per_interval_unless_the_move_is_big():
    now = datetime(2026, 10, 30, 14, 0, tzinfo=timezone.utc)
    recent = now - timedelta(seconds=10)
    old = now - timedelta(seconds=v.HISTORY_MIN_INTERVAL_S + 1)
    poll = _poll(now=now)
    assert poll.point_due(None, 0.5) == "first"
    assert poll.point_due((recent, 0.5), 0.5) is None  # no change
    assert poll.point_due((recent, 0.5), 0.51) == "deferred"
    assert poll.point_due((recent, 0.5), 0.5 + v.HISTORY_BIG_MOVE) == "big_move"
    assert poll.point_due((old, 0.5), 0.51) == "interval"


class _FakeRedis:
    def __init__(self):
        self.sets: dict = {}
        self.hashes: dict = {}

    def smismember(self, key, ids):
        held = self.sets.get(key, set())
        return [1 if i in held else 0 for i in ids]

    def sadd(self, key, *ids):
        self.sets.setdefault(key, set()).update(ids)

    def srem(self, key, *ids):
        self.sets.setdefault(key, set()).difference_update(ids)

    def expire(self, *_a):
        return True

    def hmget(self, key, fields):
        return [self.hashes.get(key, {}).get(f) for f in fields]

    def hset(self, key, mapping):
        self.hashes.setdefault(key, {}).update(mapping)


def test_deferred_points_round_trip_through_redis(monkeypatch):
    fake = _FakeRedis()
    monkeypatch.setattr(v, "_redis", lambda: fake)
    first = v.DeferredPoints.read([1, 2])
    assert first.members == set()
    first.add |= {1, 2}
    first.save()
    second = v.DeferredPoints.read([1, 2, 3])
    assert second.members == {1, 2}
    second.remove.add(1)
    second.save()
    assert v.DeferredPoints.read([1, 2]).members == {2}


def test_unreadable_deferred_points_read_as_none(monkeypatch):
    def boom():
        raise ConnectionError("redis down")

    monkeypatch.setattr(v, "_redis", boom)
    points = v.DeferredPoints.read([1])
    assert points.members == set()
    points.add.add(1)
    points.save()  # logged, never raised


def test_a_polymarket_market_is_skipped_only_when_every_priced_leg_is_unchanged():
    item = {
        "external_id": "0xa", "probability": 0.46, "yes_bid": 0.42, "yes_ask": 0.5,
        "no": {"probability": 0.54, "yes_bid": 0.5, "yes_ask": 0.58},
    }
    legs = [(1, "0xa_yes"), (2, "0xa_no"), (3, "0xb")]  # 0xb: not priced, not judged
    stored = {1: (0.46, 0.42, 0.5), 2: (0.54, 0.5, 0.58)}
    none = v.DeferredPoints()
    assert v._pm_market_unchanged(legs, [item], stored, none) is True
    # the second leg takes item["no"] — `_write_prices`' own `_legs` convention
    assert v._pm_market_unchanged(legs, [item], {**stored, 2: (0.46, 0.42, 0.5)}, none) is False
    assert v._pm_market_unchanged([(4, "0xa"), (5, "0xa_side1")], [item],
                                  {4: (0.46, 0.42, 0.5), 5: (0.54, 0.5, 0.58)}, none) is True
    assert v._pm_market_unchanged(legs, [item], {1: stored[1]}, none) is False  # no row
    assert v._pm_market_unchanged(legs, [item], stored, v.DeferredPoints(frozenset({2}))) is False


# ── hand-off: the sockets' own windows ────────────────────────────────────────


def test_both_socket_windows_read_their_hours_with_the_band_inside_them(monkeypatch):
    """If a socket's window changes shape this goes red, rather than the band
    silently emptying (see ``_handoff_band_sql``). Kalshi's window is 6 h; the
    Polymarket window is `PM_WS_UPCOMING_HOURS`, 1 h by default since the
    settings freeze (docs/live-settings.md), 6 h at most."""
    from app.tasks import polymarket_ws
    from app.tasks.kalshi_ws import SUBSCRIPTION_REFRESH_SECONDS, _kalshi_slate_event_window
    from app.tasks.polymarket_ws import _slate_event_window

    def check(window, hours):
        sql = v._render(window)
        assert v._upcoming_hours(sql) == hours
        band = v._handoff_band_sql(sql)
        assert f"secs => {hours * 3600 - SUBSCRIPTION_REFRESH_SECONDS - v.HANDOFF_SLACK_S}" in band

    check(_kalshi_slate_event_window(), 6)
    check(_slate_event_window(), 1)  # the module's own (default) setting
    monkeypatch.setattr(polymarket_ws, "PM_WS_UPCOMING_HOURS", 6)
    check(_slate_event_window(), 6)


def test_the_population_sql_carries_the_shipped_socket_predicates_verbatim():
    from app.tasks.kalshi_ws import _kalshi_slate_event_window
    from app.tasks.ws_open_contracts import kalshi_open_contract_stmt

    sql = v.kalshi_population_sql(open_arm=True)
    assert v._render(_kalshi_slate_event_window()) in sql
    assert v._render(kalshi_open_contract_stmt().whereclause) in sql
    assert v._render(kalshi_open_contract_stmt().whereclause) not in v.kalshi_population_sql(open_arm=False)


def test_an_unreadable_window_hands_off_exactly_at_the_predicate():
    assert v._handoff_band_sql("(e.status = 'live')") == "FALSE"


# ── Kalshi pricing rules ──────────────────────────────────────────────────────


def _raw(ticker, *, bid="0.4500", ask="0.4700", last="0.4600", status="active", result=""):
    return {
        "ticker": ticker,
        "event_ticker": "KXE",
        "title": ticker,
        "status": status,
        "result": result,
        "yes_bid_dollars": bid,
        "yes_ask_dollars": ask,
        "last_price_dollars": last,
    }


def test_kalshi_items_price_by_the_2_hour_poll_rules_and_refuse_settled_and_withdrawn():
    from app.services.kalshi_api import KalshiAPIService

    raw = [
        _raw("kxe-open"),
        _raw("KXE-SETTLED", result="yes"),
        _raw("KXE-GONE", status="inactive"),
        _raw("KXE-WIDE", bid="0.0100", ask="0.9900", last=None),
    ]
    stats = {}
    items = v.kalshi_items(KalshiAPIService(api_key="x"), raw, stats)
    assert set(items) == {"KXE-OPEN"}
    assert items["KXE-OPEN"]["probability"] == pytest.approx(0.46)
    assert stats["refused_settled"] == 1 and stats["refused_withdrawn"] == 1
    assert stats["no_price"] == 1


def test_kalshi_tickers_ride_one_comma_separated_read():
    from app.services.kalshi_api import KalshiAPIService

    seen = {}

    class _Client:
        async def get(self, url, params):
            seen.update(params)
            return httpx.Response(200, json={"markets": []}, request=httpx.Request("GET", url))

    service = KalshiAPIService(api_key="x")
    service.client = _Client()
    import asyncio

    asyncio.run(service.get_markets(status=None, tickers=["A", "B"], limit=2))
    assert seen == {"limit": 2, "tickers": "A,B"}


# ── one venue's pass: 429 and the budget ──────────────────────────────────────


class _Session:
    def __init__(self):
        self.commits = 0

    async def execute(self, *_a, **_k):
        class _R:
            def scalar_one(self):
                return datetime.now(timezone.utc)

        return _R()

    async def commit(self):
        self.commits += 1

    async def rollback(self):
        pass


def _wire_pass(monkeypatch, *, units, fetch):
    @asynccontextmanager
    async def _session(**_k):
        yield _Session()

    async def _population(_session, _venue, *, now_mono, **_k):
        return units

    async def _no_write(*_a, **_k):
        raise AssertionError("nothing may be written")

    class _Service:
        async def close(self):
            pass

    calls = {"backoff": 0, "cursor": []}
    monkeypatch.setattr("app.tasks.base.get_task_session", _session)
    monkeypatch.setattr(v, "load_population", _population)
    monkeypatch.setattr(v, "_new_service", lambda _venue: _Service())
    monkeypatch.setattr(v, "_fetch_group", fetch)
    monkeypatch.setattr(v, "_write_group", _no_write)
    monkeypatch.setattr(v, "backoff_remaining", lambda _venue: 0.0)
    monkeypatch.setattr(v, "read_cursor", lambda _venue: None)
    monkeypatch.setattr(v, "write_cursor", lambda _venue, key: calls["cursor"].append(key))
    monkeypatch.setattr(v, "clear_backoff", lambda _venue: None)

    def _start(_venue):
        calls["backoff"] += 1
        return 30

    monkeypatch.setattr(v, "start_backoff", _start)
    return calls


@pytest.mark.asyncio
async def test_a_429_stops_the_venue_backs_it_off_and_writes_nothing(monkeypatch):
    async def _fetch(*_a, **_k):
        request = httpx.Request("GET", "https://api.elections.kalshi.com/trade-api/v2/markets")
        raise httpx.HTTPStatusError("429", request=request, response=httpx.Response(429, request=request))

    calls = _wire_pass(monkeypatch, units=[_unit("1", 3)], fetch=_fetch)
    import time

    stats = await v.poll_venue("kalshi", deadline=time.monotonic() + 20)
    assert stats["stopped"] == "rate_limited" and stats["backoff_started_s"] == 30
    assert calls["backoff"] == 1 and calls["cursor"] == [None]  # the cursor does not move


@pytest.mark.asyncio
async def test_a_venue_in_backoff_is_not_read(monkeypatch):
    async def _fetch(*_a, **_k):
        raise AssertionError("a backed-off venue is not read")

    _wire_pass(monkeypatch, units=[_unit("1", 3)], fetch=_fetch)
    monkeypatch.setattr(v, "backoff_remaining", lambda _venue: 42.0)
    stats = await v.poll_venue("kalshi", deadline=10**9)
    assert stats == {"errors": [], "unknown_outcomes": 0, "backoff_s": 42.0, "stopped": "backoff"}


@pytest.mark.asyncio
async def test_the_pass_starts_no_request_past_its_time_budget(monkeypatch):
    async def _fetch(*_a, **_k):
        raise AssertionError("no request after the budget")

    _wire_pass(monkeypatch, units=[_unit("1", 3)], fetch=_fetch)
    import time

    stats = await v.poll_venue("kalshi", deadline=time.monotonic() + v._MIN_REQUEST_S - 0.5)
    assert stats["stopped"] == "budget" and "units_done" not in stats


@pytest.mark.asyncio
async def test_one_venue_failing_never_takes_the_other_down(monkeypatch):
    async def _kalshi(venue, *, deadline):
        if venue == "kalshi":
            return {"stopped": "error", "errors": ["boom"]}
        return {"stopped": "done", "errors": []}

    monkeypatch.setattr(v, "poll_venue", _kalshi)
    summary = await v.poll_venue_prices({"kalshi", "polymarket"})
    assert summary["polymarket"]["stopped"] == "done"
    assert summary["terminal"] == "partial"


def _wire_rotation(monkeypatch, *, units, fail_key, exc):
    """lane1's R2 probe rig: a real cursor store, a group that keeps failing."""
    store = {"cursor": None}
    visited = []

    @asynccontextmanager
    async def _session(**_k):
        yield _Session()

    async def _population(_session, _venue, *, now_mono, **_k):
        return units

    async def _fetch(_venue, _service, chunks, _stats, _timeout):
        (ids,) = chunks
        visited.append(tuple(ids))
        if fail_key in ids:
            raise exc()
        return {}

    async def _write(*_a, **_k):
        pass

    class _Service:
        async def close(self):
            pass

    monkeypatch.setattr("app.tasks.base.get_task_session", _session)
    monkeypatch.setattr(v, "load_population", _population)
    monkeypatch.setattr(v, "_new_service", lambda _venue: _Service())
    monkeypatch.setattr(v, "_fetch_group", _fetch)
    monkeypatch.setattr(v, "_write_group", _write)
    monkeypatch.setattr(v, "backoff_remaining", lambda _venue: 0.0)
    monkeypatch.setattr(v, "read_cursor", lambda _venue: store["cursor"])
    monkeypatch.setattr(
        v, "write_cursor",
        lambda _venue, key: store.__setitem__("cursor", key) if key is not None else None,
    )
    monkeypatch.setattr(v, "clear_backoff", lambda _venue: None)
    monkeypatch.setattr(v, "PM_EVENTS_PER_REQUEST", 1)
    monkeypatch.setattr(v, "PM_REQUEST_SPACING_S", 0.0)
    return store, visited


def _unprocessable():
    request = httpx.Request("GET", "https://gamma-api.polymarket.com/events")
    return httpx.HTTPStatusError("422", request=request, response=httpx.Response(422, request=request))


@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [_unprocessable, TimeoutError], ids=["422", "timeout"])
async def test_a_group_that_keeps_failing_never_wedges_the_rotation(monkeypatch, exc):
    # lane1's probe (`test_l1rev_probe_wedge.py`), inverted: on b4261c5d the
    # fetch log read [1, 2, 2, 2, 2, 2] and units 3 and 4 were never read again.
    import asyncio
    import time

    exc = asyncio.TimeoutError if exc is TimeoutError else exc
    units = [v.Unit(str(k), {k: [(k * 10, f"c{k}")]}) for k in (1, 2, 3, 4)]
    store, visited = _wire_rotation(monkeypatch, units=units, fail_key="2", exc=exc)
    first = await v.poll_venue("polymarket", deadline=time.monotonic() + 20)
    assert first["groups_failed"] == 1 and store["cursor"] == "2"
    assert first["stopped"] in ("fetch_error", "timeout")
    second = await v.poll_venue("polymarket", deadline=time.monotonic() + 20)
    # Pass 2 starts PAST the failure and reaches it again only at the end of the
    # rotation: one failed read per rotation, every other unit still read.
    assert visited == [("1",), ("2",), ("3",), ("4",), ("1",), ("2",)]
    assert second["units_done"] == 3 and store["cursor"] == "2"


@pytest.mark.asyncio
async def test_a_read_the_pass_clock_cut_short_keeps_its_place(monkeypatch):
    # A timeout under a wall shorter than REQUEST_TIMEOUT_S, AFTER an earlier
    # group in the same pass used up the clock, is the pass's budget, not the
    # group's failure: group 2 never had its full read, so it is first next pass.
    import asyncio
    import time

    units = [v.Unit(str(k), {k: [(k * 10, f"c{k}")]}) for k in (1, 2, 3)]
    store, visited = _wire_rotation(monkeypatch, units=units, fail_key="2", exc=asyncio.TimeoutError)
    stats = await v.poll_venue("polymarket", deadline=time.monotonic() + v.REQUEST_TIMEOUT_S - 1)
    assert stats["stopped"] == "budget" and "groups_failed" not in stats
    assert stats["units_done"] == 1 and store["cursor"] == "1"
    assert visited == [("1",), ("2",)]
    await v.poll_venue("polymarket", deadline=time.monotonic() + 20)
    # Pass 2 starts at the clipped group.
    assert visited[2] == ("2",)


@pytest.mark.asyncio
async def test_a_first_group_the_pass_clock_always_clips_never_wedges(monkeypatch):
    # lane1's R5 probe (`test_l1rev_probe_clipped_wedge.py`), inverted: with a
    # 9 s pass budget every wall is under REQUEST_TIMEOUT_S, and on 1a10e4e9 the
    # fetch log read [1, 1, 1, 1, 1] with `budget` x5 and a `complete` terminal.
    # The pass's FIRST group had all the time there was: it fails and moves on.
    import asyncio
    import time

    units = [v.Unit(str(k), {k: [(k * 10, f"c{k}")]}) for k in (1, 2, 3)]
    store, visited = _wire_rotation(monkeypatch, units=units, fail_key="1", exc=asyncio.TimeoutError)
    first = await v.poll_venue("polymarket", deadline=time.monotonic() + 9)
    assert first["stopped"] == "timeout" and first["groups_failed"] == 1
    assert store["cursor"] == "1"
    await v.poll_venue("polymarket", deadline=time.monotonic() + 9)
    assert visited[:3] == [("1",), ("2",), ("3",)]


@pytest.mark.asyncio
async def test_a_clipped_first_group_makes_the_terminal_partial(monkeypatch):
    # The R5 probe's terminal read `complete`; a failed first group is loud.
    import asyncio
    import time

    units = [v.Unit(str(k), {k: [(k * 10, f"c{k}")]}) for k in (1, 2)]
    _wire_rotation(monkeypatch, units=units, fail_key="1", exc=asyncio.TimeoutError)
    real = v.poll_venue

    async def _short(venue, *, deadline):
        return await real(venue, deadline=time.monotonic() + 9)

    monkeypatch.setattr(v, "poll_venue", _short)
    summary = await v.poll_venue_prices({"polymarket"})
    assert summary["polymarket"]["stopped"] == "timeout"
    assert summary["terminal"] == "partial"


@pytest.mark.asyncio
async def test_an_oversize_market_makes_the_pass_partial_not_healthy(monkeypatch):
    async def _poll(venue, *, deadline):
        return {"stopped": "done", "errors": [], **({"units_oversize": 1} if venue == "kalshi" else {})}

    monkeypatch.setattr(v, "poll_venue", _poll)
    summary = await v.poll_venue_prices({"kalshi", "polymarket"})
    assert summary["terminal"] == "partial"


@pytest.mark.asyncio
async def test_the_local_clock_is_read_after_the_database_clock_answers(monkeypatch):
    # lane1 R4: read before the await, `fetched_at` overstates the database clock
    # by the query's send latency, the unsafe side of the newer-writer guard.
    import time as real_time

    order = []

    async def _db_clock(_session):
        order.append("db")
        return datetime.now(timezone.utc)

    class _Clock:
        monotonic = staticmethod(real_time.monotonic)

        @staticmethod
        def time():
            order.append("local")
            return real_time.time()

    async def _fetch(*_a, **_k):
        return {}

    _wire_pass(monkeypatch, units=[_unit("1", 3)], fetch=_fetch)
    monkeypatch.setattr(v, "_write_group", lambda *_a, **_k: _noop())
    monkeypatch.setattr(v, "db_clock", _db_clock)
    monkeypatch.setattr(v, "time", _Clock)
    stats = await v.poll_venue("kalshi", deadline=real_time.monotonic() + 20)
    assert stats["stopped"] == "done"
    assert order[:2] == ["db", "local"]


async def _noop():
    return None


@pytest.mark.parametrize("scope, leaves_tokened_to_socket", [
    # Unset is `slate` since the settings freeze (docs/live-settings.md).
    (None, False), ("all", True), ("slate", False), ("SLATE", False),
])
def test_under_the_slate_scope_tokened_markets_are_polled(monkeypatch, scope, leaves_tokened_to_socket):
    """#10090 (Alex 11/01): the slate scope drops most tokened markets from the
    open socket, and the poll excluded every tokened market, so those fell to
    the hourly refresh. Under slate the poll covers them (overlap with a seed
    the socket still streams is safe by the hand-off rules)."""
    from app.tasks import polymarket_open_contracts as poc

    monkeypatch.setattr(poc, "open_contract_prices_enabled", lambda: True)
    if scope is None:
        monkeypatch.delenv("POLYMARKET_WS_OPEN_SCOPE", raising=False)
    else:
        monkeypatch.setenv("POLYMARKET_WS_OPEN_SCOPE", scope)
    assert v._polymarket_open_arm() is leaves_tokened_to_socket
    sql = v.polymarket_population_sql(v._polymarket_open_arm())
    assert ("clob_token_ids" in sql) is leaves_tokened_to_socket


def test_with_the_open_arm_off_every_tokened_market_is_polled(monkeypatch):
    from app.tasks import polymarket_open_contracts as poc

    monkeypatch.setattr(poc, "open_contract_prices_enabled", lambda: False)
    monkeypatch.setenv("POLYMARKET_WS_OPEN_SCOPE", "all")
    assert v._polymarket_open_arm() is False


# ── unchanged-leg restamp (a quiet leg never reaches the 6h age mark) ───────


def test_no_quiet_leg_the_poll_reads_reaches_the_age_the_clients_print():
    """#11964: a card says "6h ago" once its reading is six hours old.

    The limit is `STALE_PRICE_HOURS`, the number the website's `sourceAge.ts`
    and the app's `SourceAge.swift` both took over.
    """
    from app.utils.tournament_register import STALE_PRICE_HOURS

    longest = v.UNCHANGED_RESTAMP_AFTER_S + v.UNCHANGED_RESTAMP_SPREAD_S
    assert longest + 2 * v.PASS_BUDGET_S < STALE_PRICE_HOURS * 3600
    assert max(v._leg_restamp_interval_s(oid) for oid in range(1, 2001)) < longest


def test_unchanged_leg_restamps_only_after_leg_spread_and_caps_three_day_cadence():
    t0 = datetime(2026, 12, 15, 0, 0, tzinfo=timezone.utc)
    just_under = t0 - timedelta(hours=2, minutes=59)
    past_max = t0 - timedelta(hours=5, minutes=1)

    poll = _poll(
        stored={
            1: (0.4, 0.39, 0.41, just_under),
            2: (0.6, 0.59, 0.61, past_max),
        },
        now=t0,
    )
    stats = {}
    assert poll.admit(1, 0.4, 0.39, 0.41, stats, volume_24h=250.0) is False
    assert poll.admit(2, 0.6, 0.59, 0.61, stats, volume_24h=250.0) is False
    assert stats["legs_unchanged"] == 2
    assert poll.moved == []
    assert poll.restamp == {2: 250.0}

    # Unchanged prices across 3 full days (hourly checks for 72h): restamps at
    # most eight times per 24h day and keeps last_updated inside 5h.
    last_updated = t0
    restamp_count = 0
    for hour in range(1, 73):
        now = t0 + timedelta(hours=hour)
        p = _poll(stored={1: (0.4, 0.39, 0.41, last_updated)}, now=now)
        assert p.admit(1, 0.4, 0.39, 0.41, {}, volume_24h=None) is False
        if 1 in p.restamp:
            restamp_count += 1
            last_updated = now
        assert (now - last_updated) < timedelta(hours=5)
    assert 14 <= restamp_count <= 24


def test_pm_market_unchanged_queues_aged_healthy_legs_and_skips_refused_aged_legs():
    now = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    restamp_before = now - timedelta(seconds=v.UNCHANGED_RESTAMP_AFTER_S)
    fresh = now - timedelta(hours=2)
    aged = now - timedelta(hours=13)

    item = {
        "external_id": "0xa",
        "probability": 0.46,
        "yes_bid": 0.42,
        "yes_ask": 0.50,
        "no": {"probability": 0.54, "yes_bid": 0.50, "yes_ask": 0.58},
    }
    legs = [(1, "0xa_yes"), (2, "0xa_no")]
    none = v.DeferredPoints()

    assert (
        v._pm_market_unchanged(
            legs,
            [item],
            {1: (0.46, 0.42, 0.50, fresh), 2: (0.54, 0.50, 0.58, fresh)},
            none,
            restamp_before=restamp_before,
        )
        is True
    )
    assert (
        v._pm_market_unchanged(
            legs,
            [item],
            {1: (0.46, 0.42, 0.50, aged), 2: (0.54, 0.50, 0.58, fresh)},
            none,
            restamp_before=restamp_before,
        )
        is False
    )

    refused_item = {
        "external_id": "0xb",
        "probability": None,
        "yes_bid": 0.05,
        "yes_ask": 0.95,
        "parent_book_refused": True,
        "no": {"probability": None, "yes_bid": 0.05, "yes_ask": 0.95},
    }
    assert (
        v._pm_market_unchanged(
            [(3, "0xb_yes"), (4, "0xb_no")],
            [refused_item],
            {3: (None, 0.05, 0.95, aged), 4: (None, 0.05, 0.95, aged)},
            none,
            restamp_before=restamp_before,
        )
        is True
    )


@pytest.mark.asyncio
async def test_write_market_restamps_aged_unchanged_leg_with_volume_without_moving_or_reranking(
    monkeypatch,
):
    from sqlalchemy.dialects import postgresql

    t0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    aged = t0 - timedelta(hours=5)
    executed_sql: list[tuple[str, dict]] = []

    class _FakeResult:
        def __init__(self, rowcount=1):
            self.rowcount = rowcount

        def fetchall(self):
            return []

        def scalars(self):
            return self

        def all(self):
            return []

    class _FakeSession:
        async def execute(self, stmt, params=None):
            compiled = stmt.compile(dialect=postgresql.dialect())
            executed_sql.append((str(compiled), dict(compiled.params or {})))
            return _FakeResult(rowcount=1)

        async def commit(self):
            pass

    monkeypatch.setattr(v, "_redis", lambda: _FakeRedis())
    poll = v.PollWrite(
        fetched_at=t0 - timedelta(seconds=1),
        now=t0,
        stored={
            10: (0.40, 0.39, 0.41, aged),
            11: (0.60, 0.59, 0.61, t0 - timedelta(hours=2)),
        },
        allowed=frozenset({10, 11}),
    )
    stats: dict = {}
    priced = [
        {
            "external_id": "KXT-A",
            "probability": 0.40,
            "yes_bid": 0.39,
            "yes_ask": 0.41,
            "volume_24h": 420.0,
        },
        {
            "external_id": "KXT-B",
            "probability": 0.60,
            "yes_bid": 0.59,
            "yes_ask": 0.61,
            "volume_24h": 420.0,
        },
    ]

    # Route _write_prices through futures_price_refresh.legs helper contract:
    from app.tasks import futures_price_refresh as fpr

    # Use write_market via mocked _write_prices returning PollWrite decisions
    async def _fake_write_prices(session, market_id, venue, items, s, *, poll=None):
        for idx, item in enumerate(items, start=10):
            poll.admit(
                idx,
                item["probability"],
                item["yes_bid"],
                item["yes_ask"],
                s,
                volume_24h=item.get("volume_24h"),
            )

    monkeypatch.setattr(fpr, "_write_prices", _fake_write_prices)

    await v.write_market(
        _FakeSession(),
        venue="kalshi",
        market_id=77,
        priced=priced,
        poll=poll,
        deferred=v.DeferredPoints(),
        stats=stats,
    )

    assert poll.moved == [] and poll.withdrawn == set()
    assert stats["legs_restamped"] == 1
    assert "markets_moved" not in stats and "rows_updated" not in stats
    assert "history_points" not in stats and "history_trailing_points" not in stats
    # Only the restamp UPDATE ran (no snapshot INSERT, no rerank UPDATE)
    assert len(executed_sql) == 1
    sql_text, params = executed_sql[0]
    set_clause = sql_text.split(" WHERE ")[0]
    assert "UPDATE futures_outcomes SET" in set_clause
    assert "last_updated=now()" in set_clause
    assert "volume_24h=" in set_clause and "volume_24h_at=now()" in set_clause
    assert "current_probability" not in set_clause
    assert "price_changed_at" not in set_clause
    assert "FOR NO KEY UPDATE SKIP LOCKED" in sql_text
    assert poll.restamp == {10: 420.0}
    assert any(val == [10] for val in params.values())


def test_restamp_interval_spreads_legs_across_the_3h_to_5h_band():
    intervals = [v._leg_restamp_interval_s(oid) for oid in range(1, 101)]
    assert min(intervals) >= 3 * 3600
    assert max(intervals) < 5 * 3600
    assert len(set(round(x, 3) for x in intervals)) >= 95

    # Two legs last stamped together at t0 do not fall due together at t0 + 4h:
    # one in the first bucket restamps while one in the second bucket stays unchanged.
    low_oid = min(range(1, 50), key=v._leg_restamp_interval_s)
    high_oid = max(range(1, 50), key=v._leg_restamp_interval_s)
    assert v._leg_restamp_interval_s(low_oid) < 3.5 * 3600
    assert v._leg_restamp_interval_s(high_oid) > 4.5 * 3600
    t0 = datetime(2025, 11, 15, 0, 0, tzinfo=timezone.utc)
    now = t0 + timedelta(hours=4)
    p = v.PollWrite(
        fetched_at=now,
        now=now,
        stored={
            low_oid: (0.4, 0.39, 0.41, t0),
            high_oid: (0.6, 0.59, 0.61, t0),
        },
        allowed=frozenset({low_oid, high_oid}),
    )
    p.admit(low_oid, 0.4, 0.39, 0.41, {})
    p.admit(high_oid, 0.6, 0.59, 0.61, {})
    assert set(p.restamp) == {low_oid}


@pytest.mark.asyncio
async def test_per_pass_restamp_cap_keeps_pass_counts_flat_and_never_caps_moved_markets(
    monkeypatch,
):
    from app.tasks import futures_price_refresh as fpr

    monkeypatch.setattr(v, "WRITERS", 1)
    monkeypatch.setattr(v, "UNCHANGED_RESTAMP_MAX_MARKETS_PER_PASS", 4)
    monkeypatch.setattr(v.DeferredPoints, "read", classmethod(lambda cls, ids: v.DeferredPoints()))
    monkeypatch.setattr(v.DeferredPoints, "save", lambda self: None)

    t0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    stale_at = t0 - timedelta(hours=30)
    # 10 stale unchanged markets + 1 moved market at the tail (market 999).
    units = [
        v.Unit(f"ev{i}", {100 + i: [(1000 + i, f"0xc{i}_yes")]})
        for i in range(10)
    ]
    units.append(v.Unit("ev999", {999: [(9999, "0xc999_yes")]}))
    found = {
        f"ev{i}": [{"external_id": f"0xc{i}", "probability": 0.45, "yes_bid": 0.44, "yes_ask": 0.46}]
        for i in range(10)
    }
    found["ev999"] = [{"external_id": "0xc999", "probability": 0.55, "yes_bid": 0.54, "yes_ask": 0.56}]

    stored = {1000 + i: [0.45, 0.44, 0.46, stale_at] for i in range(10)}
    stored[9999] = [0.40, 0.39, 0.41, stale_at]

    monkeypatch.setattr(
        v,
        "load_state",
        lambda _s, oids: _async_val({oid: tuple(stored[oid]) for oid in oids if oid in stored}),
    )

    async def _fake_write_prices(_s, market_id, venue, items, s, *, poll=None):
        oid = next(iter(poll.allowed))
        item = items[0]
        if poll.admit(oid, item["probability"], item["yes_bid"], item["yes_ask"], s):
            stored[oid][0] = item["probability"]
            stored[oid][1] = item["yes_bid"]
            stored[oid][2] = item["yes_ask"]
            stored[oid][3] = poll.now
            poll.moved.append((oid, item))

    async def _fake_write_market(_s, *, venue, market_id, priced, poll, deferred, stats):
        await fpr._write_prices(_s, market_id, venue, priced, stats, poll=poll)
        if poll.restamp:
            restamp_only = not poll.moved and not poll.withdrawn
            cap = v.UNCHANGED_RESTAMP_MAX_MARKETS_PER_PASS
            if restamp_only and cap > 0 and stats.get("restamp_only_markets_written", 0) >= cap:
                stats["restamp_markets_deferred"] = stats.get("restamp_markets_deferred", 0) + 1
            else:
                for oid in poll.restamp:
                    stored[oid][3] = poll.now
                    stats["legs_restamped"] = stats.get("legs_restamped", 0) + 1
                if restamp_only:
                    stats["restamp_only_markets_written"] = (
                        stats.get("restamp_only_markets_written", 0) + 1
                    )
        if poll.moved:
            stats["markets_moved"] = stats.get("markets_moved", 0) + 1

    from app.tasks import pm_hot_props

    monkeypatch.setattr(fpr, "_write_prices", _fake_write_prices)
    monkeypatch.setattr(v, "write_market", _fake_write_market)
    monkeypatch.setattr(pm_hot_props, "enabled", lambda: False)

    class _DummySession:
        async def commit(self):
            pass

        async def rollback(self):
            pass

    pass_results = []
    for pass_idx in range(4):
        stats = {"errors": [], "unknown_outcomes": 0}
        await v._write_group(
            _DummySession(),
            "polymarket",
            units,
            found,
            t0 + timedelta(seconds=30 * pass_idx),
            stats,
        )
        pass_results.append(stats)

    # Pass 1: 4 restamp-only markets written + moved market 999 NOT blocked, 6 deferred.
    assert pass_results[0]["legs_restamped"] == 4
    assert pass_results[0]["markets_moved"] == 1
    assert pass_results[0]["restamp_markets_deferred"] == 6
    # Pass 2: next 4 restamp-only markets written flat, 2 deferred.
    assert pass_results[1]["legs_restamped"] == 4
    assert pass_results[1]["restamp_markets_deferred"] == 2
    # Pass 3: remaining 2 restamped, 0 deferred.
    assert pass_results[2]["legs_restamped"] == 2
    assert pass_results[2].get("restamp_markets_deferred", 0) == 0
    # Pass 4: steady state — 0 writes, all 11 markets skipped cleanly on unchanged fast path.
    assert pass_results[3].get("legs_restamped", 0) == 0
    assert pass_results[3]["markets_unchanged"] == 11


@pytest.mark.asyncio
async def test_forty_one_zero_row_restamps_do_not_consume_cap_before_healthy_market(
    monkeypatch,
):
    """41 zero-row restamp markets in a pass never spend the 40-market cap blocking #42."""
    from sqlalchemy.dialects import postgresql

    from app.tasks import futures_price_refresh as fpr
    from app.tasks import pm_hot_props

    monkeypatch.setattr(v, "WRITERS", 1)
    monkeypatch.setattr(v, "UNCHANGED_RESTAMP_MAX_MARKETS_PER_PASS", 40)
    monkeypatch.setattr(v, "_redis", lambda: _FakeRedis())
    monkeypatch.setattr(v.DeferredPoints, "read", classmethod(lambda cls, ids: v.DeferredPoints()))
    monkeypatch.setattr(v.DeferredPoints, "save", lambda self: None)
    monkeypatch.setattr(pm_hot_props, "enabled", lambda: False)

    async def _fake_write_prices(_s, _market_id, _venue, items, s, *, poll=None):
        oid = next(iter(poll.allowed))
        item = items[0]
        poll.admit(
            oid,
            item["probability"],
            item["yes_bid"],
            item["yes_ask"],
            s,
            volume_24h=item.get("volume_24h"),
        )
        return 0

    monkeypatch.setattr(fpr, "_write_prices", _fake_write_prices)

    t0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    stale_at = t0 - timedelta(hours=30)
    units = [
        v.Unit(f"ev{i}", {200 + i: [(2000 + i, f"0xz{i}_yes")]})
        for i in range(42)
    ]
    found = {
        f"ev{i}": [{"external_id": f"0xz{i}", "probability": 0.45, "yes_bid": 0.44, "yes_ask": 0.46}]
        for i in range(42)
    }
    stored = {2000 + i: (0.45, 0.44, 0.46, stale_at) for i in range(42)}
    monkeypatch.setattr(
        v,
        "load_state",
        lambda _s, oids: _async_val({oid: stored[oid] for oid in oids if oid in stored}),
    )

    class _ZeroOrOneResult:
        def __init__(self, rowcount: int):
            self.rowcount = rowcount

        def fetchall(self):
            return []

    attempted_oids: list[int] = []
    restamped_oids: list[int] = []

    class _CountingSession:
        async def execute(self, stmt, _params=None):
            compiled = stmt.compile(dialect=postgresql.dialect())
            sql_str = str(compiled)
            if not sql_str.lstrip().upper().startswith("UPDATE"):
                return _ZeroOrOneResult(0)
            params = compiled.params or {}
            oid_lists = [val for val in params.values() if isinstance(val, list)]
            oids = oid_lists[0] if oid_lists else []
            attempted_oids.extend(oids)
            if 2041 in oids:
                restamped_oids.extend(oids)
                return _ZeroOrOneResult(len(oids))
            return _ZeroOrOneResult(0)

        async def commit(self):
            pass

        async def rollback(self):
            pass

    stats = {"errors": [], "unknown_outcomes": 0}
    session = _CountingSession()
    # Call per unit group (mirroring poll()) so all 41 zero-row markets run before healthy #42.
    for unit in units:
        await v._write_group(session, "polymarket", [unit], found, t0, stats)

    assert stats["errors"] == []
    assert attempted_oids == list(range(2000, 2042))
    assert restamped_oids == [2041]
    assert stats["legs_restamped"] == 1
    assert stats["restamp_only_markets_written"] == 1
    assert stats.get("restamp_markets_deferred", 0) == 0


@pytest.mark.asyncio
async def test_500_stale_markets_in_one_group_bounds_queue_to_4x_write_cap(
    monkeypatch,
):
    """One 500-market group caps write jobs at 4x write cap (160) and writes 40 per pass."""
    from sqlalchemy.dialects import postgresql

    from app.tasks import futures_price_refresh as fpr
    from app.tasks import pm_hot_props

    monkeypatch.setattr(v, "WRITERS", 1)
    monkeypatch.setattr(v, "UNCHANGED_RESTAMP_MAX_MARKETS_PER_PASS", 40)
    monkeypatch.setattr(v.DeferredPoints, "read", classmethod(lambda cls, ids: v.DeferredPoints()))
    monkeypatch.setattr(v.DeferredPoints, "save", lambda self: None)
    monkeypatch.setattr(v, "_redis", lambda: _FakeRedis())
    monkeypatch.setattr(pm_hot_props, "enabled", lambda: False)

    t0 = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)
    stale_at = t0 - timedelta(hours=30)
    units = [
        v.Unit(f"ev{i}", {500 + i: [(5000 + i, f"0xh{i}_yes")]})
        for i in range(500)
    ]
    found = {
        f"ev{i}": [{"external_id": f"0xh{i}", "probability": 0.45, "yes_bid": 0.44, "yes_ask": 0.46}]
        for i in range(500)
    }
    stored = {5000 + i: [0.45, 0.44, 0.46, stale_at] for i in range(500)}
    monkeypatch.setattr(
        v,
        "load_state",
        lambda _s, oids: _async_val({oid: tuple(stored[oid]) for oid in oids if oid in stored}),
    )

    current_now = [t0]

    class _FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return current_now[0] if tz is None else current_now[0].astimezone(tz)

    monkeypatch.setattr(v, "datetime", _FrozenDatetime)

    async def _fake_write_prices(_s, _market_id, _venue, items, s, *, poll=None):
        oid = next(iter(poll.allowed))
        item = items[0]
        poll.admit(
            oid,
            item["probability"],
            item["yes_bid"],
            item["yes_ask"],
            s,
            volume_24h=item.get("volume_24h"),
        )
        return 0

    monkeypatch.setattr(fpr, "_write_prices", _fake_write_prices)

    class _FakeResult:
        def __init__(self, rowcount: int):
            self.rowcount = rowcount

        def fetchall(self):
            return []

    write_jobs_run = [0]

    class _GroupSession:
        async def execute(self, stmt, _params=None):
            compiled = stmt.compile(dialect=postgresql.dialect())
            if not str(compiled).lstrip().upper().startswith("UPDATE"):
                return _FakeResult(0)
            params = compiled.params or {}
            oid_lists = [val for val in params.values() if isinstance(val, list)]
            oids = oid_lists[0] if oid_lists else []
            for oid in oids:
                stored[oid][3] = current_now[0]
            return _FakeResult(len(oids))

        async def commit(self):
            pass

        async def rollback(self):
            pass

    real_write_market = v.write_market

    async def _counting_write_market(job_session, **kw):
        write_jobs_run[0] += 1
        return await real_write_market(job_session, **kw)

    monkeypatch.setattr(v, "write_market", _counting_write_market)

    for pass_idx in range(3):
        current_now[0] = t0 + timedelta(seconds=30 * pass_idx)
        write_jobs_run[0] = 0
        stats = {"errors": [], "unknown_outcomes": 0}
        await v._write_group(_GroupSession(), "polymarket", units, found, current_now[0], stats)
        assert stats["errors"] == []
        assert write_jobs_run[0] == 40 * v.UNCHANGED_RESTAMP_QUEUE_MULTIPLIER
        assert stats["restamp_markets_queued"] == 40 * v.UNCHANGED_RESTAMP_QUEUE_MULTIPLIER
        assert stats["restamp_only_markets_written"] == 40
        assert stats["legs_restamped"] == 40
        assert stats["restamp_markets_deferred"] == 500 - (pass_idx + 1) * 40
        assert stats.get("markets_unchanged", 0) == pass_idx * 40


async def _async_val(val):
    return val
