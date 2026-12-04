"""Regression guards for #14540: finished-game /related-futures latency & worker ping safety.

Production incident (2026-12-04 1:50:45 AM PT, event 15342680 Phoenix Suns vs
Orlando Magic, finished Nov 6): `/related-futures` caused a web worker kill
after 7.5s (`web_supervisor` 5-second ping) and three consecutive 30s timeouts.

These unit tests verify all mechanisms without requiring a live Postgres server:
1. Finished game with teams appearing across 80 open markets (2,000+ outcomes)
   plus 150 discarded finished-game props runs withheld checks in O(1) batched
   queries, skips bookmaker snapshot lookups for discarded props, skips inline
   25s playoff-grid rebuilds on cache miss, and completes well under 2 seconds.
2. Event-loop responsiveness under a concurrent 10ms ping monitor (modelling
   `web_supervisor.py` `_CompatReadyProcess.ping(timeout=5)`) stays far below 5s
   even across 100 open markets (3,000 outcomes) and slow sync Redis I/O.
3. Orphaned 75s `season_market_discovery` leases are bounded by
   `_RELATED_FUTURES_FINISHED_DISCOVERY_WAIT_S` (1.0s) so a killed peer never
   stalls a finished-game request into a 30s H12 timeout.
4. A Postgres statement timeout on the primary `_tier_query` rolls back its
   savepoint cleanly, falls back to the open-only query, and returns
   `cacheable=False` without poisoning the 300s discovery cache.
5. Finished-game `_tier_query` SQL pairs `status IN ('resolved', 'closed')` with
   indexed `sport_id IN (...)` rather than unindexable `external_id ILIKE`.
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.dialects import postgresql

from app.routes import events as events_route
from app.utils import related_futures_cache as rfc
from app.utils import season_market_discovery as smd
from app.utils import single_flight
from app.utils.withheld_trades_cache import clear_withheld_trades_cache


class _SlowRedis:
    """In-memory Redis that optionally sleeps synchronously to verify to_thread offloading."""

    def __init__(self, delay_s: float = 0.0):
        self.store: dict[str, bytes] = {}
        self.ttls: dict[str, int] = {}
        self.delay_s = delay_s

    def get(self, k):
        if self.delay_s:
            time.sleep(self.delay_s)
        return self.store.get(k)

    def setex(self, k, ttl, v):
        if self.delay_s:
            time.sleep(self.delay_s)
        self.ttls[k] = ttl
        self.store[k] = v.encode() if isinstance(v, str) else v
        return True

    def set(self, k, v, nx=False, ex=None):
        if nx and k in self.store:
            return None
        self.store[k] = v.encode() if isinstance(v, str) else v
        if ex is not None:
            self.ttls[k] = ex
        return True

    def exists(self, k):
        return 1 if k in self.store else 0

    def delete(self, k):
        self.ttls.pop(k, None)
        return int(self.store.pop(k, None) is not None)

    def eval(self, script, numkeys, key, token):
        stored = self.store.get(key)
        tok = token.encode() if isinstance(token, str) else token
        if stored == tok:
            del self.store[key]
            return 1
        return 0

    def pipeline(self):
        return self


class _QueryCanceledError(Exception):
    sqlstate = "57014"


class _MockResult:
    def __init__(self, *, rows=None, scalar=None, scalar_rows=None):
        self._rows = rows or []
        self._scalar = scalar
        self._scalar_rows = scalar_rows if scalar_rows is not None else self._rows

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None

    def scalar_one_or_none(self):
        return self._scalar

    def scalar(self):
        return self._scalar

    def scalars(self):
        res = MagicMock()
        res.all.return_value = list(self._scalar_rows)
        res.first.return_value = self._scalar_rows[0] if self._scalar_rows else None
        return res


def _build_many_open_markets_fixture(
    num_open_markets: int = 80,
    outcomes_per_market: int = 25,
    num_discarded_props: int = 150,
):
    now = datetime.now(timezone.utc)
    event = SimpleNamespace(
        id=15342680,
        home_team_name="Phoenix Suns",
        away_team_name="Orlando Magic",
        home_team_id=101,
        away_team_id=102,
        status="completed",
        sport_id=4,
        sport=SimpleNamespace(id=4, key="basketball_nba", name="NBA"),
        commence_time=now - timedelta(days=28),
        completed_at=now - timedelta(days=28),
        box_score_data=None,
        period=None,
        game_clock=None,
        win_probability_sources=None,
        llm_gender=None,
        llm_league=None,
    )

    open_markets: list[SimpleNamespace] = []
    season_outcomes: list[SimpleNamespace] = []
    oid = 100000
    for i in range(num_open_markets):
        mid = 50000 + i
        is_kalshi = i % 2 == 0
        mkt = SimpleNamespace(
            id=mid,
            name=(
                f"NBA Western Conference Seed {i + 1}"
                if i % 3 == 0
                else (
                    f"NBA Championship Race {i + 1}"
                    if i % 3 == 1
                    else f"NBA Eastern Conference Playoff {i + 1}"
                )
            ),
            source="kalshi" if is_kalshi else "polymarket",
            status="open",
            category="championship",
            market_tier=1 + (i % 4),
            market_type="claim",
            market_metadata={},
            mutually_exclusive=True,
            event_id=None,
            external_id=f"KXNBARACE{i}" if is_kalshi else f"0xpm{i:04x}",
            group_id=f"grp_open_{i}",
            commence_time=None,
            resolution_date=now + timedelta(days=90),
            updated_at=now - timedelta(minutes=15),
            sport_id=4,
        )
        outcomes_for_mkt = []
        for j in range(outcomes_per_market):
            oid += 1
            if j == 0:
                name = "Phoenix Suns"
                team_id = 101
                prob = 0.12 + (i % 5) * 0.01
                bid = None if i < 2 else prob - 0.01  # 2 boards trigger trade lookup
                ask = prob + 0.01
            elif j == 1:
                name = "Orlando Magic"
                team_id = 102
                prob = 0.08 + (i % 4) * 0.01
                bid = prob - 0.01
                ask = prob + 0.01
            else:
                name = f"Other Contender {j}"
                team_id = None
                prob = 0.02
                bid = 0.01
                ask = 0.03
            out = SimpleNamespace(
                id=oid,
                market_id=mid,
                market=mkt,
                name=name,
                team_id=team_id,
                current_probability=prob,
                probability_change_24h=0.005,
                opening_probability=prob,
                current_yes_bid=bid,
                current_yes_ask=ask,
                rank=j + 1,
                is_winner=False,
                resolution_source=None,
                external_id=f"{mkt.external_id}-{j}",
                last_updated=now - timedelta(minutes=10),
                volume_24h=5000,
                volume_24h_at=now - timedelta(minutes=10),
            )
            outcomes_for_mkt.append(out)
            if j in (0, 1):
                season_outcomes.append(out)
        mkt.outcomes = outcomes_for_mkt
        open_markets.append(mkt)

    discarded_prop_outcomes: list[SimpleNamespace] = []
    prop_markets: list[SimpleNamespace] = []
    for k in range(num_discarded_props):
        pid = 90000 + k
        pmkt = SimpleNamespace(
            id=pid,
            name="Phoenix Suns vs. Orlando Magic",
            source="kalshi",
            status="closed",
            category="game",
            market_tier=5,
            market_type="matchup",
            market_metadata={},
            mutually_exclusive=True,
            event_id=event.id,
            external_id=f"KXNBAGAME-SUNSORL-{k}",
            group_id=None,
            commence_time=event.commence_time,
            resolution_date=now + timedelta(days=1),
            updated_at=now - timedelta(days=28),
            sport_id=4,
            outcomes=[],
        )
        oid += 1
        pout = SimpleNamespace(
            id=oid,
            market_id=pid,
            market=pmkt,
            name="Phoenix Suns",
            team_id=101,
            current_probability=0.55,
            probability_change_24h=0.0,
            opening_probability=0.5,
            current_yes_bid=0.54,
            current_yes_ask=0.56,
            rank=1,
            is_winner=None,
            resolution_source=None,
            external_id=f"{pmkt.external_id}-SUNS",
            last_updated=now - timedelta(days=28),
            volume_24h=100,
            volume_24h_at=now - timedelta(days=28),
        )
        pmkt.outcomes = [pout]
        prop_markets.append(pmkt)
        discarded_prop_outcomes.append(pout)

    return event, open_markets, prop_markets, season_outcomes, discarded_prop_outcomes


def _make_perf_session(
    event,
    open_markets,
    prop_markets,
    season_outcomes,
    discarded_prop_outcomes,
):
    counts = {
        "total": 0,
        "tier_discovery": 0,
        "boards_load": 0,
        "snapshot_or_fleet": 0,
    }
    team_rows = [
        SimpleNamespace(
            id=101,
            sport_id=4,
            name="Phoenix Suns",
            abbreviation="PHX",
            location="Phoenix",
            alternate_names=["Suns", "Phoenix", "PHX"],
            roster_players=[],
            logo_url_small="https://img.test/phx.png",
            logo_url="https://img.test/phx.png",
        ),
        SimpleNamespace(
            id=102,
            sport_id=4,
            name="Orlando Magic",
            abbreviation="ORL",
            location="Orlando",
            alternate_names=["Magic", "Orlando", "ORL"],
            roster_players=[],
            logo_url_small="https://img.test/orl.png",
            logo_url="https://img.test/orl.png",
        ),
    ]
    boards_by_id = {m.id: m for m in open_markets + prop_markets}
    all_matched_outcomes = season_outcomes + discarded_prop_outcomes

    team_lookup_calls = [0]

    async def execute(stmt, params=None):
        counts["total"] += 1
        sql = str(stmt).lower()
        if "from events" in sql:
            return _MockResult(scalar=event)
        if "select sports.id" in sql:
            return _MockResult(rows=[SimpleNamespace(id=4)])
        if "select teams.id, teams.alternate_names" in sql:
            idx = min(team_lookup_calls[0], len(team_rows) - 1)
            team_lookup_calls[0] += 1
            return _MockResult(rows=[team_rows[idx]])
        if "select teams.roster_players" in sql:
            return _MockResult(rows=[])
        if "from teams" in sql and "join sports" in sql:
            return _MockResult(rows=team_rows)
        if "from futures_odds_snapshots" in sql or "max(futures_outcomes.last_updated)" in sql:
            counts["snapshot_or_fleet"] += 1
            return _MockResult(rows=[])
        if "select futures_outcomes.market_id, count" in sql:
            return _MockResult(rows=[(m.id, len(m.outcomes)) for m in open_markets])
        if "from futures_outcomes" in sql:
            return _MockResult(scalar_rows=all_matched_outcomes)
        if "from line_movement_analyses" in sql:
            return _MockResult(scalar=None)
        if sql.startswith("select futures_markets.id, futures_markets.market_tier"):
            counts["tier_discovery"] += 1
            return _MockResult(
                rows=[SimpleNamespace(id=m.id, market_tier=m.market_tier) for m in open_markets]
            )
        if "futures_markets.mutually_exclusive" in sql and "from futures_markets" in sql:
            counts["boards_load"] += 1
            return _MockResult(scalar_rows=list(boards_by_id.values()))
        if "select futures_markets.id" in sql:
            if "futures_markets.event_id =" in sql:
                return _MockResult(rows=[SimpleNamespace(id=m.id) for m in prop_markets])
            if "not (futures_markets.name ilike" in sql:
                return _MockResult(
                    rows=[SimpleNamespace(id=m.id) for m in open_markets]
                )
            return _MockResult(rows=[])
        return _MockResult()

    async def scalar(stmt, *args, **kwargs):
        return None

    session = MagicMock()
    session.execute = AsyncMock(side_effect=execute)
    session.scalar = AsyncMock(side_effect=scalar)
    return session, counts


@pytest.fixture(autouse=True)
def _clean_caches():
    clear_withheld_trades_cache()
    events_route._related_futures_cache.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()
    yield
    clear_withheld_trades_cache()
    events_route._related_futures_cache.clear()
    events_route._STALE_REFRESH_INFLIGHT.clear()


@pytest.mark.asyncio
async def test_finished_game_with_many_open_markets_batches_withheld_and_skips_discarded_bookmakers(
    monkeypatch,
):
    """Finished game (Suns vs Magic shape) across 80 open markets + 150 discarded props:
    - withheld evaluation runs in O(1) snapshot/fleet queries (not 80x N+1),
    - bookmaker count queries ONLY surviving outcomes (never discarded props),
    - inline playoff grid rebuild is NOT invoked for a finished game,
    - finishes well under 2 seconds."""
    monkeypatch.setenv("WITHHELD_TRADES_CACHE_SHARED_ENABLED", "0")
    event, open_markets, prop_markets, season_outcomes, discarded_props = (
        _build_many_open_markets_fixture(
            num_open_markets=80, outcomes_per_market=25, num_discarded_props=150
        )
    )
    session, counts = _make_perf_session(
        event, open_markets, prop_markets, season_outcomes, discarded_props
    )

    seen_bookmaker_outcome_ids: list[int] = []
    orig_bm = events_route._count_bookmakers_per_outcome

    async def _spy_bookmakers(db, outcome_ids):
        seen_bookmaker_outcome_ids.extend(outcome_ids)
        return {oid: 2 for oid in outcome_ids}

    assert orig_bm is not None
    inline_context_calls: list[str] = []

    async def _fail_if_inline_context(slug, db):
        inline_context_calls.append(slug)
        return None

    rc = _SlowRedis(delay_s=0.0)
    with (
        patch.object(smd, "_client", lambda: rc),
        patch.object(events_route, "_count_bookmakers_per_outcome", _spy_bookmakers),
        patch(
            "app.services.league_context.enrich_event_with_cached_context",
            return_value=None,
        ),
        patch(
            "app.services.league_context.get_league_context",
            _fail_if_inline_context,
        ),
    ):
        t0 = time.monotonic()
        resp, status, _mids, cacheable = await events_route._build_related_futures(
            event.id, session
        )
        elapsed_s = time.monotonic() - t0

    assert cacheable is True
    assert status == "completed"
    assert elapsed_s < 2.0, f"finished build took {elapsed_s:.3f}s (>= 2.0s)"
    assert resp["total_count"] > 0
    assert len(resp["home_team_futures"]) > 0
    assert len(resp["away_team_futures"]) > 0
    # Finished game on cache miss must NOT invoke inline playoff grid rebuild.
    assert inline_context_calls == []
    # 80 open markets must NOT issue N+1 snapshot/fleet SQL queries.
    assert counts["snapshot_or_fleet"] <= 4, counts
    # None of the 150 discarded finished-game prop outcomes may reach bookmaker counting.
    discarded_ids = {o.id for o in discarded_props}
    assert seen_bookmaker_outcome_ids, "expected surviving outcomes"
    assert not (set(seen_bookmaker_outcome_ids) & discarded_ids)


@pytest.mark.asyncio
async def test_finished_game_route_keeps_worker_event_loop_responsive_under_5s_ping(
    monkeypatch,
):
    """While get_related_futures builds a 100-market / 3,000-outcome finished game with
    slow synchronous Redis (0.25s per call), the asyncio event loop still services
    a concurrent 10ms ping monitor far inside web_supervisor's 5-second timeout."""
    monkeypatch.setenv("WITHHELD_TRADES_CACHE_SHARED_ENABLED", "0")
    event, open_markets, prop_markets, season_outcomes, discarded_props = (
        _build_many_open_markets_fixture(
            num_open_markets=100, outcomes_per_market=30, num_discarded_props=100
        )
    )
    session, _counts = _make_perf_session(
        event, open_markets, prop_markets, season_outcomes, discarded_props
    )
    slow_rc = _SlowRedis(delay_s=0.25)

    max_ping_gap_s = 0.0
    stop_ping = asyncio.Event()

    async def _ping_monitor():
        nonlocal max_ping_gap_s
        last = time.monotonic()
        while not stop_ping.is_set():
            await asyncio.sleep(0.01)
            now = time.monotonic()
            gap = now - last
            if gap > max_ping_gap_s:
                max_ping_gap_s = gap
            last = now

    async def _noop_watermark(_db, _mids):
        return None

    with (
        patch.object(smd, "_client", lambda: slow_rc),
        patch.object(rfc, "get_client", return_value=slow_rc),
        patch.object(rfc, "compute_watermark", _noop_watermark),
        patch.object(
            events_route,
            "_count_bookmakers_per_outcome",
            AsyncMock(return_value={}),
        ),
        patch(
            "app.services.league_context.enrich_event_with_cached_context",
            return_value=None,
        ),
    ):
        monitor = asyncio.create_task(_ping_monitor())
        try:
            t0 = time.monotonic()
            body = await events_route.get_related_futures(
                event.id, debug=False, db=session
            )
            route_elapsed_s = time.monotonic() - t0
        finally:
            stop_ping.set()
            await monitor

    assert body["event_id"] == event.id
    assert body["total_count"] > 0
    assert route_elapsed_s < 2.0, f"route took {route_elapsed_s:.3f}s (>= 2.0s)"
    assert max_ping_gap_s < 0.5, (
        f"event loop blocked for {max_ping_gap_s:.3f}s (risking web_supervisor 5s ping kill)"
    )


@pytest.mark.asyncio
async def test_orphaned_75s_discovery_lease_does_not_stall_finished_game_past_1s():
    """An orphaned 75s discovery lease (peer killed mid-scan) must stop waiting at
    `_RELATED_FUTURES_FINISHED_DISCOVERY_WAIT_S` (1.0s) rather than blocking up to
    30s H12."""
    rc = _SlowRedis()
    lease_key = single_flight.lease_key(smd.build_task_name("basketball_nba", True))
    rc.set(lease_key, "dead-worker-token", nx=True, ex=smd.BUILD_LEASE_TTL_SECONDS)

    clock_val = [100.0]

    async def _fake_sleep(secs: float):
        clock_val[0] += secs

    ids, lease = await smd.claim_or_await(
        "basketball_nba",
        True,
        rc=rc,
        max_wait_seconds=events_route._RELATED_FUTURES_FINISHED_DISCOVERY_WAIT_S,
        sleep=_fake_sleep,
        clock=lambda: clock_val[0],
    )

    waited_s = clock_val[0] - 100.0
    assert (ids, lease) == (None, None)
    assert events_route._RELATED_FUTURES_FINISHED_DISCOVERY_WAIT_S <= waited_s < 2.0


@pytest.mark.asyncio
async def test_finished_discovery_statement_timeout_degrades_to_open_only_without_caching():
    """When primary finished discovery hits Postgres SQLSTATE 57014, the build falls
    back to open-only season markets and returns cacheable=False without writing
    the partial list into season_market_discovery."""
    event, open_markets, prop_markets, season_outcomes, _discarded = (
        _build_many_open_markets_fixture(
            num_open_markets=3, outcomes_per_market=3, num_discarded_props=0
        )
    )
    session, _counts = _make_perf_session(
        event, open_markets, prop_markets, season_outcomes, []
    )
    orig_execute = session.execute.side_effect
    discovery_sqls: list[str] = []

    async def execute_with_timeout(stmt, params=None):
        sql = str(stmt).lower()
        if sql.startswith("select futures_markets.id, futures_markets.market_tier"):
            discovery_sqls.append(sql)
            if len(discovery_sqls) == 1:
                raise _QueryCanceledError(
                    "canceling statement due to statement timeout"
                )
        return await orig_execute(stmt, params)

    session.execute = AsyncMock(side_effect=execute_with_timeout)
    rc = _SlowRedis()

    with (
        patch.object(smd, "_client", lambda: rc),
        patch.object(
            events_route,
            "_count_bookmakers_per_outcome",
            AsyncMock(return_value={}),
        ),
        patch(
            "app.services.league_context.enrich_event_with_cached_context",
            return_value=None,
        ),
    ):
        resp, _status, _mids, cacheable = await events_route._build_related_futures(
            event.id, session
        )

    assert len(discovery_sqls) == 2, "expected primary discovery + open-only fallback"
    assert "in ('resolved', 'closed')" not in discovery_sqls[1]
    assert cacheable is False, "degraded fallback must not publish to full L1/L2 cache"
    assert smd.read("basketball_nba", True, rc=rc) is None
    assert resp["total_count"] > 0


@pytest.mark.asyncio
async def test_finished_tier_query_restricts_resolved_closed_to_indexed_sport_id():
    """Finished-game _tier_query SQL must pair resolved/closed with sport_id IN (...)
    instead of scanning all resolved rows with unindexable external_id ILIKE."""
    event, open_markets, _prop_markets, season_outcomes, _discarded = (
        _build_many_open_markets_fixture(
            num_open_markets=2, outcomes_per_market=2, num_discarded_props=0
        )
    )
    session, _counts = _make_perf_session(
        event, open_markets, [], season_outcomes, []
    )
    orig_execute = session.execute.side_effect
    compiled_tier_sql: list[str] = []

    async def capture_execute(stmt, params=None):
        sql = str(stmt).lower()
        if sql.startswith("select futures_markets.id, futures_markets.market_tier"):
            compiled_tier_sql.append(
                str(stmt.compile(dialect=postgresql.dialect())).lower()
            )
        return await orig_execute(stmt, params)

    session.execute = AsyncMock(side_effect=capture_execute)
    rc = _SlowRedis()

    with (
        patch.object(smd, "_client", lambda: rc),
        patch.object(
            events_route,
            "_count_bookmakers_per_outcome",
            AsyncMock(return_value={}),
        ),
        patch(
            "app.services.league_context.enrich_event_with_cached_context",
            return_value=None,
        ),
    ):
        await events_route._build_related_futures(event.id, session)

    assert len(compiled_tier_sql) == 1
    pg_sql = compiled_tier_sql[0]
    assert "futures_markets.status in" in pg_sql
    assert "futures_markets.sport_id in" in pg_sql
    assert "futures_markets.status = %(status_1)s or futures_markets.status is null" in pg_sql
