"""#13426 — DataGolf hourly & live writer guards against next-week contamination.

Prevents the class of defect behind Masters `9230484` / Valero / Valspar /
Danish `TBD`:

* `DataGolfAPIService.get_pre_tournament_with_info`: extracts top-level and
  nested ``info`` identity metadata (`event_name`, `event_id`, `last_updated`),
  and returns ``([], {})`` on 404.
* `_poll_datagolf_markets` (hourly):
  - Rejects placeholder `event_id` values (`"TBD"`, `"none"`, etc.).
  - Verifies payload `event_name` / `event_id` against the schedule; advances to
    the matching schedule entry when present or refuses writes when absent.
  - Refuses writes onto past-end markets (`> resolution_date + 77h`) or prior-year
    editions sharing an `event_id` (`> 21d` delta).
* `_poll_datagolf_live` (90s in-play):
  - Skips open past-end markets (`skipped_past_end`).
  - Fails closed (`skipped_ambiguous_event`) when `event_name` is omitted and
    multiple open events exist on the tour.
  - Skips explicit `event_id` mismatches (`skipped_event_mismatch`).
  - Resolves ONLY `written_markets` on a final `0.0/1.0` board — never
    untouched/skipped/past-end markets.
  - Never reopens a `closed` past-end or different-edition market in recovery,
    and rejects `"TBD"` / mismatched-payload schedule rows there too.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from sqlalchemy.sql.dml import Update

import app.services.datagolf_api as datagolf_api
import app.tasks.base as task_base
import app.tasks.datagolf as datagolf
import app.tasks.redis_state as redis_state
from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from tests.test_datagolf_one_price_writer_per_phase_7935 import (  # noqa: E402
    _FakeRedis,
    _FakeResult,
    _FakeSession,
)

DataGolfPlayer = datagolf_api.DataGolfPlayer
DataGolfTournament = datagolf_api.DataGolfTournament

OLD = datetime(2026, 4, 14, 17, 26, tzinfo=timezone.utc)


def _tourn(tour: str, event_id: str, name: str, start_offset: int, *, status=None):
    now = datetime.now(timezone.utc)
    start = now + timedelta(days=start_offset)
    end = start + timedelta(days=3)
    return DataGolfTournament(
        event_id=event_id,
        event_name=name,
        course="Harbour Town",
        start_date=start.strftime("%Y-%m-%d"),
        end_date=end.strftime("%Y-%m-%d"),
        status=status,
        tour=tour,
    )


def _win_player(dg_id: int, name: str, win_prob: float) -> DataGolfPlayer:
    return DataGolfPlayer(dg_id=dg_id, player_name=name, win=win_prob)


# ---------------------------------------------------------------------------
# DataGolfAPIService.get_pre_tournament_with_info
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_pre_tournament_with_info_extracts_top_and_nested_info(monkeypatch):
    service = datagolf_api.DataGolfAPIService(api_key="test-key")
    payload = {
        "event_name": "RBC Heritage",
        "event_id": "12",
        "last_updated": "2026-04-16 12:00 UTC",
        "models_available": ["baseline_history_fit"],
        "baseline_history_fit": [
            {"dg_id": 17646, "player_name": "Matt Fitzpatrick", "win": 0.08}
        ],
    }
    monkeypatch.setattr(service, "_get", AsyncMock(return_value=payload))
    players, info = await service.get_pre_tournament_with_info(tour="pga")
    assert len(players) == 1
    assert players[0].player_name == "Matt Fitzpatrick"
    assert info["event_name"] == "RBC Heritage"
    assert info["event_id"] == "12"
    assert info["last_updated"] == "2026-04-16 12:00 UTC"

    # Nested `info` dict fallback + 404 handling
    monkeypatch.setattr(
        service,
        "_get",
        AsyncMock(
            return_value={
                "info": {"event_name": "The Masters", "event_id": "14"},
                "baseline_history_fit": [],
            }
        ),
    )
    _, info_nested = await service.get_pre_tournament_with_info(tour="pga")
    assert info_nested == {"event_name": "The Masters", "event_id": "14"}

    req = httpx.Request("GET", "https://feeds.datagolf.com/preds/pre-tournament")
    resp = httpx.Response(404, request=req)
    monkeypatch.setattr(
        service,
        "_get",
        AsyncMock(side_effect=httpx.HTTPStatusError("not found", request=req, response=resp)),
    )
    players_404, info_404 = await service.get_pre_tournament_with_info(tour="pga")
    assert players_404 == []
    assert info_404 == {}
    await service.close()


# ---------------------------------------------------------------------------
# _poll_datagolf_markets (hourly)
# ---------------------------------------------------------------------------


class _InfoPreService:
    def __init__(self, schedules, players, infos):
        self._schedules = schedules
        self._players = players
        self._infos = infos

    async def get_schedule(self, tour: str):
        return list(self._schedules.get(tour, []))

    async def get_pre_tournament_with_info(self, tour: str):
        return list(self._players.get(tour, [])), dict(self._infos.get(tour, {}))

    async def get_pre_tournament(self, tour: str):
        return list(self._players.get(tour, []))

    async def close(self):
        return None


def _run_markets(monkeypatch, *, schedules, players, infos, markets, outcomes, snapshots):
    session = _FakeSession(markets, outcomes, snapshots)
    service = _InfoPreService(schedules, players, infos)
    redis = _FakeRedis({})

    class _Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(datagolf, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(task_base, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda *a, **kw: service)
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **kw: redis)
    stats = asyncio.run(datagolf._poll_datagolf_markets())
    return stats, session


def _seed_tour_markets(
    tour: str,
    event_id: str,
    event_name: str,
    *,
    base_market_id: int = 10,
    status: str = "open",
    commence_time: datetime | None = None,
    resolution_date: datetime | None = None,
):
    markets: dict[str, FuturesMarket] = {}
    outcomes: dict[tuple[int, str], FuturesOutcome] = {}
    snapshots: dict[int, FuturesOddsSnapshot] = {}

    for idx, (market_type, _category) in enumerate(datagolf.MARKET_TYPES):
        ext_id = datagolf._external_id(tour, event_id, market_type)
        mid = base_market_id + idx
        m = FuturesMarket(
            source="datagolf",
            external_id=ext_id,
            name=f"{event_name} - {datagolf._market_label(market_type)}",
            status=status,
        )
        m.id = mid
        m.commence_time = commence_time
        m.resolution_date = resolution_date
        m.market_metadata = {}
        markets[ext_id] = m

    win_id = markets[datagolf._external_id(tour, event_id, "win")].id
    o = FuturesOutcome(
        market_id=win_id,
        external_id="dg_28237",
        name="Rory McIlroy",
        current_probability=1.0,
    )
    o.id = win_id * 10 + 1
    o.last_updated = OLD
    o.price_changed_at = OLD
    outcomes[(win_id, "dg_28237")] = o
    snapshots[o.id] = FuturesOddsSnapshot(
        outcome_id=o.id,
        bookmaker="datagolf_model",
        probability=1.0,
        reading_count=1,
    )
    return markets, outcomes, snapshots


def test_pre_tournament_event_mismatch_advances_to_matching_next_event_without_touching_masters(
    monkeypatch,
):
    now = datetime.now(timezone.utc)
    masters_ext = "datagolf:pga:14:win"
    markets, outcomes, snapshots = _seed_tour_markets(
        "pga",
        "14",
        "Masters Tournament",
        commence_time=now - timedelta(days=10),
        resolution_date=now - timedelta(days=7),
    )

    masters_sched = _tourn("pga", "14", "Masters Tournament", -10, status="in_progress")
    rbc_sched = _tourn("pga", "12", "RBC Heritage", 0, status="upcoming")

    stats, session = _run_markets(
        monkeypatch,
        schedules={"pga": [masters_sched, rbc_sched]},
        players={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.08)]},
        infos={"pga": {"event_name": "RBC Heritage", "event_id": "12"}},
        markets=markets,
        outcomes=outcomes,
        snapshots=snapshots,
    )

    # Masters is completely untouched; RBC Heritage markets were created instead.
    assert markets[masters_ext].name == "Masters Tournament - Winner"
    assert outcomes[(10, "dg_28237")].current_probability == 1.0
    assert outcomes[(10, "dg_28237")].last_updated == OLD
    created_markets = [
        o for o in session.added if isinstance(o, FuturesMarket) and o.external_id == "datagolf:pga:12:win"
    ]
    assert len(created_markets) == 1
    assert stats["markets_upserted"] == len(datagolf.MARKET_TYPES)


def test_pre_tournament_event_mismatch_refuses_when_next_event_absent_from_schedule(
    monkeypatch,
):
    now = datetime.now(timezone.utc)
    markets, outcomes, snapshots = _seed_tour_markets(
        "pga",
        "14",
        "Masters Tournament",
        commence_time=now - timedelta(days=10),
        resolution_date=now - timedelta(days=7),
    )
    masters_sched = _tourn("pga", "14", "Masters Tournament", -10, status="in_progress")

    stats, session = _run_markets(
        monkeypatch,
        schedules={"pga": [masters_sched]},
        players={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.08)]},
        infos={"pga": {"event_name": "RBC Heritage", "event_id": "12"}},
        markets=markets,
        outcomes=outcomes,
        snapshots=snapshots,
    )
    assert stats.get("pre_tournament_event_mismatch") == 1
    assert outcomes[(10, "dg_28237")].current_probability == 1.0
    assert outcomes[(10, "dg_28237")].last_updated == OLD
    assert [o for o in session.added if isinstance(o, FuturesOddsSnapshot)] == []


def test_pre_tournament_refuses_past_end_even_when_info_absent_and_cross_season_same_id(
    monkeypatch,
):
    now = datetime.now(timezone.utc)
    masters_ext = "datagolf:pga:14:win"

    # Case 1: Schedule still lists Masters 7d after end, payload omits event_name
    markets, outcomes, snapshots = _seed_tour_markets(
        "pga",
        "14",
        "Masters Tournament",
        commence_time=now - timedelta(days=10),
        resolution_date=now - timedelta(days=7),
    )
    stats, session = _run_markets(
        monkeypatch,
        schedules={"pga": [_tourn("pga", "14", "Masters Tournament", -10, status="in_progress")]},
        players={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.08)]},
        infos={"pga": {}},
        markets=markets,
        outcomes=outcomes,
        snapshots=snapshots,
    )
    assert stats.get("past_end_market_writes_refused") == len(datagolf.MARKET_TYPES)
    assert outcomes[(10, "dg_28237")].current_probability == 1.0
    assert [o for o in session.added if isinstance(o, FuturesOddsSnapshot)] == []

    # Case 2: Cross-season reuse of same event_id (a year later) never mutates the 2026
    # row. #13985: the new edition used to get no markets at all; it gets its own five.
    markets2, outcomes2, snapshots2 = _seed_tour_markets(
        "pga",
        "14",
        "Masters Tournament 2026",
        commence_time=now - timedelta(days=370),
        resolution_date=now - timedelta(days=367),
    )
    stats2, session2 = _run_markets(
        monkeypatch,
        schedules={"pga": [_tourn("pga", "14", "Masters Tournament", 1, status="upcoming")]},
        players={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.08)]},
        infos={"pga": {"event_name": "Masters Tournament", "event_id": "14"}},
        markets=markets2,
        outcomes=outcomes2,
        snapshots=snapshots2,
    )
    assert markets2[masters_ext].name == "Masters Tournament 2026 - Winner"
    assert outcomes2[(10, "dg_28237")].current_probability == 1.0
    assert outcomes2[(10, "dg_28237")].last_updated == OLD
    assert stats2.get("past_end_market_writes_refused") is None
    created = {o.external_id: o.id for o in session2.added if isinstance(o, FuturesMarket)}
    assert len(created) == len(datagolf.MARKET_TYPES)
    assert not created.keys() & markets2.keys()
    legs = [o for o in session2.added if isinstance(o, FuturesOutcome)]
    assert {leg.market_id for leg in legs} <= set(created.values())


def test_pre_tournament_rejects_placeholder_tbd_event_id(monkeypatch):
    stats, session = _run_markets(
        monkeypatch,
        schedules={"euro": [_tourn("euro", "TBD", "Danish Golf Championship", 1, status="upcoming")]},
        players={"euro": [_win_player(1, "Niklas Norgaard", 0.09)]},
        infos={"euro": {"event_name": "Danish Golf Championship"}},
        markets={},
        outcomes={},
        snapshots={},
    )
    assert stats.get("invalid_event_id_skipped") == 1
    assert [o for o in session.added if isinstance(o, FuturesMarket)] == []


# ---------------------------------------------------------------------------
# _poll_datagolf_live (90s in-play)
# ---------------------------------------------------------------------------


class _LiveSession:
    def __init__(self, markets, outcomes, snapshots):
        self.markets = markets
        self.outcomes = outcomes
        self.snapshots = snapshots
        self.added: list[object] = []
        self._next_id = 9000

    def add(self, obj) -> None:
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = self._next_id
            self._next_id += 1

    async def flush(self) -> None:
        for obj in self.added:
            if getattr(obj, "id", None) is None:
                obj.id = self._next_id
                self._next_id += 1

    async def commit(self) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def execute(self, stmt):
        if isinstance(stmt, Update):
            return _FakeResult(rowcount=0)

        entity = stmt.column_descriptions[0]["entity"]
        params = stmt.compile().params
        values: list[str] = []
        for value in params.values():
            if isinstance(value, str):
                values.append(value)
            elif isinstance(value, (list, tuple, set, frozenset)):
                values.extend(v for v in value if isinstance(v, str))

        if entity is FuturesMarket:
            prefix = next((v for v in values if v.endswith(":%")), None)
            if prefix is not None:
                head = prefix[:-1]
                return _FakeResult(
                    [
                        m
                        for ext, m in self.markets.items()
                        if ext.startswith(head) and m.status == "open"
                    ]
                )
            ext = next((v for v in values if v.count(":") == 3), None)
            m = self.markets.get(ext)
            return _FakeResult([m] if m else [])

        if entity is FuturesOddsSnapshot:
            outcome_id = next((v for v in params.values() if isinstance(v, int)), None)
            snap = self.snapshots.get(outcome_id)
            return _FakeResult([snap] if snap else [])

        if entity is FuturesOutcome:
            market_id = next((v for v in params.values() if isinstance(v, int)), None)
            if "current_probability IS NOT NULL" in str(stmt):
                fresh = {v for v in values if v.startswith("dg_")}
                return _FakeResult(
                    [
                        o
                        for (mid, ext), o in self.outcomes.items()
                        if mid == market_id
                        and o.current_probability is not None
                        and ext not in fresh
                    ]
                )
            ext = next((v for v in values if v.startswith("dg_")), None)
            return _FakeResult([self.outcomes.get((market_id, ext))] if (market_id, ext) in self.outcomes else [])

        raise AssertionError(f"unexpected select: {entity}")


class _LiveService:
    def __init__(self, players_by_tour, info_by_tour, schedule_by_tour=None):
        self._players = players_by_tour
        self._info = info_by_tour
        self._schedule = schedule_by_tour or {}

    async def get_in_play_with_info(self, tour: str):
        return list(self._players.get(tour, [])), dict(self._info.get(tour, {}))

    async def get_schedule(self, tour: str):
        return list(self._schedule.get(tour, []))

    async def close(self):
        return None


def _run_live(
    monkeypatch,
    *,
    players_by_tour,
    info_by_tour,
    markets,
    outcomes,
    snapshots,
    schedule_by_tour=None,
    redis=None,
):
    session = _LiveSession(markets, outcomes, snapshots)
    service = _LiveService(players_by_tour, info_by_tour, schedule_by_tour)
    if redis is None:
        redis = _FakeRedis({})

    class _Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(datagolf, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(task_base, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda *a, **kw: service)
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **kw: redis)
    stats = asyncio.run(datagolf._poll_datagolf_live())
    return stats, session


@pytest.mark.parametrize(
    "payload_info",
    [
        {"event_name": "RBC Heritage", "event_id": "12"},
        {"event_name": ""},  # omitted event_name while >1 open event exists -> ambiguous fail-closed
    ],
)
def test_live_poll_never_writes_or_resolves_past_end_masters_when_rbc_finishes(
    monkeypatch, payload_info
):
    now = datetime.now(timezone.utc)
    masters_ext = "datagolf:pga:14:win"
    rbc_ext = "datagolf:pga:12:win"

    masters = FuturesMarket(
        source="datagolf",
        external_id=masters_ext,
        name="Masters Tournament - Winner",
        status="open",
    )
    masters.id = 9230484
    masters.commence_time = now - timedelta(days=10)
    masters.resolution_date = now - timedelta(days=7)
    masters.market_metadata = {}

    rbc = FuturesMarket(
        source="datagolf",
        external_id=rbc_ext,
        name="RBC Heritage - Winner",
        status="open",
    )
    rbc.id = 9900012
    rbc.commence_time = now - timedelta(days=3)
    rbc.resolution_date = now
    rbc.market_metadata = {}

    m_rory = FuturesOutcome(
        market_id=masters.id,
        external_id="dg_28237",
        name="Rory McIlroy",
        current_probability=1.0,
    )
    m_rory.id = 1001
    m_rory.last_updated = OLD
    m_rory.price_changed_at = OLD

    rbc_fitz = FuturesOutcome(
        market_id=rbc.id,
        external_id="dg_17646",
        name="Matt Fitzpatrick",
        current_probability=0.45,
    )
    rbc_fitz.id = 2001
    rbc_fitz.last_updated = OLD
    rbc_fitz.price_changed_at = OLD

    markets = {masters_ext: masters, rbc_ext: rbc}
    outcomes = {
        (masters.id, "dg_28237"): m_rory,
        (rbc.id, "dg_17646"): rbc_fitz,
    }
    snapshots = {
        1001: FuturesOddsSnapshot(
            outcome_id=1001, bookmaker="datagolf_model", probability=1.0, captured_at=OLD
        ),
        2001: FuturesOddsSnapshot(
            outcome_id=2001, bookmaker="datagolf_model", probability=0.45, captured_at=OLD
        ),
    }

    board = [
        _win_player(17646, "Matt Fitzpatrick", 1.0),
        _win_player(28237, "Rory McIlroy", 0.0),
    ]
    stats, _session = _run_live(
        monkeypatch,
        players_by_tour={"pga": board},
        info_by_tour={"pga": payload_info},
        markets=markets,
        outcomes=outcomes,
        snapshots=snapshots,
    )

    # Past-end Masters MUST stay untouched & unresolved regardless of payload info!
    assert m_rory.current_probability == 1.0
    assert m_rory.last_updated == OLD
    assert (masters.id, "dg_17646") not in outcomes
    assert masters.status == "open"
    assert stats.get("skipped_past_end") == 1

    if payload_info.get("event_name") == "RBC Heritage":
        # Named RBC Heritage -> only RBC receives the write & completion resolution
        assert rbc_fitz.current_probability == 1.0
        assert rbc.status == "resolved"
        assert stats.get("markets_resolved") == 1
    else:
        # Blank event_name across multiple open events -> RBC also skipped & unresolved
        assert rbc_fitz.current_probability == 0.45
        assert rbc.status == "open"
        assert stats.get("skipped_ambiguous_event") == 1
        assert "markets_resolved" not in stats


def test_live_poll_does_not_reopen_closed_past_end_masters_during_recovery(monkeypatch):
    now = datetime.now(timezone.utc)
    masters_markets, _, _ = _seed_tour_markets(
        "pga",
        "14",
        "Masters Tournament",
        base_market_id=9230480,
        status="closed",
        commence_time=now - timedelta(days=10),
        resolution_date=now - timedelta(days=7),
    )

    stats, session = _run_live(
        monkeypatch,
        players_by_tour={"pga": [_win_player(17646, "Matt Fitzpatrick", 1.0)]},
        info_by_tour={"pga": {"event_name": "Masters Tournament", "event_id": "14"}},
        schedule_by_tour={"pga": [_tourn("pga", "14", "Masters Tournament", -10, status="in_progress")]},
        markets=masters_markets,
        outcomes={},
        snapshots={},
    )
    assert all(m.status == "closed" for m in masters_markets.values())
    assert stats.get("past_end_market_reopen_refused") == len(datagolf.MARKET_TYPES)
    assert [o for o in session.added if isinstance(o, FuturesOddsSnapshot)] == []
    assert [o for o in session.added if isinstance(o, FuturesMarket)] == []


def test_live_poll_skips_explicit_event_id_mismatch_even_when_names_overlap(monkeypatch):
    now = datetime.now(timezone.utc)
    open_2025_ext = "datagolf:pga:14:win"

    market = FuturesMarket(
        source="datagolf",
        external_id=open_2025_ext,
        name="BMW Championship - Winner",
        status="open",
    )
    market.id = 5501
    market.commence_time = now - timedelta(days=1)
    market.resolution_date = now + timedelta(days=1)
    market.market_metadata = {}

    leg = FuturesOutcome(
        market_id=market.id,
        external_id="dg_28237",
        name="Rory McIlroy",
        current_probability=0.12,
    )
    leg.id = 55011
    leg.last_updated = OLD

    stats, session = _run_live(
        monkeypatch,
        players_by_tour={"pga": [_win_player(28237, "Rory McIlroy", 0.99)]},
        # Overlapping substring name ("BMW Championship" vs "BMW Championship"), different event_id!
        info_by_tour={"pga": {"event_name": "BMW Championship", "event_id": "999"}},
        markets={open_2025_ext: market},
        outcomes={(market.id, "dg_28237"): leg},
        snapshots={},
    )
    assert leg.current_probability == 0.12
    assert stats.get("skipped_event_mismatch") == 1
    assert [o for o in session.added if isinstance(o, FuturesOddsSnapshot)] == []


def test_live_poll_recovery_skips_tbd_and_matches_payload_event(monkeypatch):
    closed_masters_ext = "datagolf:pga:14:win"
    closed_masters = FuturesMarket(
        source="datagolf",
        external_id=closed_masters_ext,
        name="Masters Tournament - Winner",
        status="closed",
    )
    closed_masters.id = 9230484
    closed_masters.commence_time = datetime.now(timezone.utc) - timedelta(days=10)
    closed_masters.resolution_date = datetime.now(timezone.utc) - timedelta(days=7)
    closed_masters.market_metadata = {}

    stats, session = _run_live(
        monkeypatch,
        players_by_tour={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.5)]},
        info_by_tour={"pga": {"event_name": "RBC Heritage", "event_id": "12"}},
        schedule_by_tour={
            "pga": [
                _tourn("pga", "TBD", "RBC Heritage", 0, status="upcoming"),
                _tourn("pga", "14", "Masters Tournament", -10, status="in_progress"),
                _tourn("pga", "12", "RBC Heritage", 0, status="upcoming"),
            ]
        },
        markets={closed_masters_ext: closed_masters},
        outcomes={},
        snapshots={},
    )
    assert closed_masters.status == "closed"
    created = [o for o in session.added if isinstance(o, FuturesMarket)]
    assert all(m.external_id.startswith("datagolf:pga:12:") for m in created)
    assert len(created) == len(datagolf.MARKET_TYPES)
    assert stats.get("markets_created") == len(datagolf.MARKET_TYPES)


def test_edition_guard_and_strict_name_match_helpers():
    ev = _tourn("pga", "14", "Masters Tournament", 0, status="upcoming")
    ev_end = datetime.strptime(ev.end_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    ev_start = datetime.strptime(ev.start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)

    # Fault 7: end-date-only difference >21 days must reject edition match.
    m_end_only_far = FuturesMarket(
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
    )
    m_end_only_far.commence_time = None
    m_end_only_far.resolution_date = ev_end - timedelta(days=22)
    assert datagolf._market_belongs_to_current_edition(m_end_only_far, ev) is False

    m_same_start_diff_end = FuturesMarket(
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
    )
    m_same_start_diff_end.commence_time = ev_start
    m_same_start_diff_end.resolution_date = ev_end + timedelta(days=22)
    assert datagolf._market_belongs_to_current_edition(m_same_start_diff_end, ev) is False

    m_end_edge_21d = FuturesMarket(
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
    )
    m_end_edge_21d.commence_time = ev_start
    m_end_edge_21d.resolution_date = ev_end + timedelta(days=21)
    assert datagolf._market_belongs_to_current_edition(m_end_edge_21d, ev) is True

    # Fault 8: empty event name on either side must never match.
    assert datagolf._event_names_match_strict("", "RBC Heritage") is False
    assert datagolf._event_names_match_strict("RBC Heritage", "") is False
    assert datagolf._event_names_match_strict(None, "RBC Heritage") is False
    assert datagolf._event_names_match_strict("RBC Heritage", None) is False
    assert datagolf._event_names_match_strict("   ", "RBC Heritage") is False
    assert datagolf._event_names_match_strict(" - Winner", "RBC Heritage") is False
    assert datagolf._event_names_match_strict("RBC Heritage - Winner", "RBC Heritage") is True


@pytest.mark.parametrize("use_matching_start", [False, True])
def test_pre_tournament_refuses_edition_when_only_end_dates_differ_even_with_future_end(
    monkeypatch, use_matching_start: bool
):
    now = datetime.now(timezone.utc)
    sched_ev = _tourn("pga", "14", "Masters Tournament", 0, status="upcoming")
    ev_start = datetime.strptime(sched_ev.start_date, "%Y-%m-%d").replace(tzinfo=timezone.utc)

    # Future resolution_date ensures _is_market_past_end_window is False, so only
    # _market_belongs_to_current_edition can catch the +45d end-date difference.
    markets, outcomes, snapshots = _seed_tour_markets(
        "pga",
        "14",
        "Masters Tournament",
        commence_time=ev_start if use_matching_start else None,
        resolution_date=now + timedelta(days=45),
    )
    stats, session = _run_markets(
        monkeypatch,
        schedules={"pga": [sched_ev]},
        players={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.08)]},
        infos={"pga": {"event_name": "Masters Tournament", "event_id": "14"}},
        markets=markets,
        outcomes=outcomes,
        snapshots=snapshots,
    )
    assert stats.get("past_end_market_writes_refused") == len(datagolf.MARKET_TYPES)
    assert outcomes[(10, "dg_28237")].current_probability == 1.0
    assert outcomes[(10, "dg_28237")].last_updated == OLD
    assert [o for o in session.added if isinstance(o, FuturesOddsSnapshot)] == []


def test_pre_tournament_blank_schedule_event_name_never_matches_named_payload(monkeypatch):
    # Blank schedule row must never match RBC Heritage payload and receive writes.
    blank_sched = _tourn("pga", "99", "", 0, status="upcoming")
    rbc_sched = _tourn("pga", "12", "RBC Heritage", 0, status="upcoming")

    # 1) When RBC Heritage is also in schedule, blank row is skipped and RBC Heritage is created.
    stats, session = _run_markets(
        monkeypatch,
        schedules={"pga": [blank_sched, rbc_sched]},
        players={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.08)]},
        infos={"pga": {"event_name": "RBC Heritage", "event_id": ""}},
        markets={},
        outcomes={},
        snapshots={},
    )
    created = [o for o in session.added if isinstance(o, FuturesMarket)]
    assert created and all(m.external_id.startswith("datagolf:pga:12:") for m in created)
    assert not any(m.external_id.startswith("datagolf:pga:99:") for m in created)
    assert stats["markets_upserted"] == len(datagolf.MARKET_TYPES)

    # 2) When only blank row is in schedule, writes are refused rather than misrouting.
    stats2, session2 = _run_markets(
        monkeypatch,
        schedules={"pga": [blank_sched]},
        players={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.08)]},
        infos={"pga": {"event_name": "RBC Heritage"}},
        markets={},
        outcomes={},
        snapshots={},
    )
    assert stats2.get("pre_tournament_event_mismatch") == 1
    assert [o for o in session2.added if isinstance(o, FuturesMarket)] == []


class _WarnFakeRedis(_FakeRedis):
    def delete(self, key):
        self.present.pop(key, None)


def test_live_poll_warns_once_per_tournament_on_all_skipped_and_stays_silent_when_any_written(
    monkeypatch, caplog
):
    now = datetime.now(timezone.utc)
    open_a = FuturesMarket(
        source="datagolf",
        external_id="datagolf:pga:14:win",
        name="Masters Tournament - Winner",
        status="open",
    )
    open_a.id = 8101
    open_a.commence_time = now - timedelta(days=1)
    open_a.resolution_date = now + timedelta(days=2)
    open_a.market_metadata = {}

    open_b = FuturesMarket(
        source="datagolf",
        external_id="datagolf:pga:12:win",
        name="RBC Heritage - Winner",
        status="open",
    )
    open_b.id = 8102
    open_b.commence_time = now - timedelta(days=1)
    open_b.resolution_date = now + timedelta(days=2)
    open_b.market_metadata = {}

    # 1) Mismatch skips all open markets -> 1 warning on beat 1, 0 warnings on beat 2.
    redis_mismatch = _WarnFakeRedis({})
    with caplog.at_level(logging.WARNING, logger="app.tasks.datagolf"):
        caplog.clear()
        s1, _ = _run_live(
            monkeypatch,
            players_by_tour={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.45)]},
            info_by_tour={"pga": {"event_name": "Travelers Championship", "event_id": "34"}},
            markets={"datagolf:pga:14:win": open_a},
            outcomes={},
            snapshots={},
            redis=redis_mismatch,
        )
        assert s1.get("skipped_event_mismatch") == 1
        warns_1 = [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "DataGolf live wrote 0/" in r.getMessage()
        ]
        assert len(warns_1) == 1
        assert f"{datagolf.INPLAY_SKIP_WARN_KEY_PREFIX}:pga:34" in redis_mismatch.present

        caplog.clear()
        s2, _ = _run_live(
            monkeypatch,
            players_by_tour={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.45)]},
            info_by_tour={"pga": {"event_name": "Travelers Championship", "event_id": "34"}},
            markets={"datagolf:pga:14:win": open_a},
            outcomes={},
            snapshots={},
            redis=redis_mismatch,
        )
        assert s2.get("skipped_event_mismatch") == 1
        warns_2 = [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "DataGolf live wrote 0/" in r.getMessage()
        ]
        assert warns_2 == []

    # 2) Ambiguous blank event_name with >1 open event -> 1 warning on beat 1, 0 on beat 2.
    redis_amb = _WarnFakeRedis({})
    with caplog.at_level(logging.WARNING, logger="app.tasks.datagolf"):
        caplog.clear()
        s3, _ = _run_live(
            monkeypatch,
            players_by_tour={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.45)]},
            info_by_tour={"pga": {"event_name": ""}},
            markets={"datagolf:pga:14:win": open_a, "datagolf:pga:12:win": open_b},
            outcomes={},
            snapshots={},
            redis=redis_amb,
        )
        assert s3.get("skipped_ambiguous_event") == 2
        warns_3 = [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "DataGolf live wrote 0/" in r.getMessage()
        ]
        assert len(warns_3) == 1

        caplog.clear()
        _run_live(
            monkeypatch,
            players_by_tour={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.45)]},
            info_by_tour={"pga": {"event_name": ""}},
            markets={"datagolf:pga:14:win": open_a, "datagolf:pga:12:win": open_b},
            outcomes={},
            snapshots={},
            redis=redis_amb,
        )
        assert not [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "DataGolf live wrote 0/" in r.getMessage()
        ]

    # 3) Control: if ANY market on the tour is written while another is skipped -> 0 skip warnings.
    redis_ok = _WarnFakeRedis({})
    with caplog.at_level(logging.WARNING, logger="app.tasks.datagolf"):
        caplog.clear()
        s_ok, _ = _run_live(
            monkeypatch,
            players_by_tour={"pga": [_win_player(17646, "Matt Fitzpatrick", 0.45)]},
            info_by_tour={"pga": {"event_name": "RBC Heritage", "event_id": "12"}},
            markets={"datagolf:pga:14:win": open_a, "datagolf:pga:12:win": open_b},
            outcomes={},
            snapshots={},
            redis=redis_ok,
        )
        assert s_ok.get("skipped_event_mismatch") == 1
        assert s_ok.get("snapshots_written") == 1
        assert not [
            r for r in caplog.records
            if r.levelno == logging.WARNING and "DataGolf live wrote 0/" in r.getMessage()
        ]


def test_pre_tournament_defers_overnight_and_post_last_day_when_owner_key_absent(
    monkeypatch,
):
    """#13426 Item 3 writer guard: overnight between rounds and Monday/Tuesday
    after the final day, Redis owner key expires; hourly poll must still not
    overwrite live/settled DataGolf odds with pre-tournament numbers."""
    now = datetime.now(timezone.utc)
    # Use a date-only midnight UTC start/end spanning [now - 2d .. now + 1d]
    start_d = (now - timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
    end_d = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    sched_live = DataGolfTournament(
        event_id="14",
        event_name="Masters Tournament",
        course="Augusta National",
        start_date=start_d.strftime("%Y-%m-%d"),
        end_date=end_d.strftime("%Y-%m-%d"),
        status="in_progress",
        tour="pga",
    )

    # Case 1: Overnight pause (`leaderboard_updated_at` set post-commence, empty Redis).
    mkts_lb, outs_lb, snaps_lb = _seed_tour_markets(
        "pga", "14", "Masters Tournament", commence_time=start_d, resolution_date=end_d
    )
    win_mkt_lb = mkts_lb["datagolf:pga:14:win"]
    win_mkt_lb.market_metadata = {
        "leaderboard_updated_at": (now - timedelta(hours=3)).isoformat(),
    }
    stats_lb, sess_lb = _run_markets(
        monkeypatch,
        schedules={"pga": [sched_live]},
        players={"pga": [_win_player(28237, "Rory McIlroy", 0.06)]},
        infos={"pga": {"event_name": "Masters Tournament", "event_id": "14"}},
        markets=mkts_lb,
        outcomes=outs_lb,
        snapshots=snaps_lb,
    )
    assert stats_lb["inplay_price_writes_deferred"] >= 1
    assert stats_lb["snapshots_written"] == 0
    assert outs_lb[(10, "dg_28237")].current_probability == 1.0
    assert outs_lb[(10, "dg_28237")].last_updated == OLD
    assert [o for o in sess_lb.added if isinstance(o, FuturesOddsSnapshot)] == []

    # Case 2: Overnight pause detected via `round_history` alone.
    mkts_rh, outs_rh, snaps_rh = _seed_tour_markets(
        "pga", "14", "Masters Tournament", commence_time=start_d, resolution_date=end_d
    )
    mkts_rh["datagolf:pga:14:win"].market_metadata = {
        "round_history": [{"round": 3, "timestamp": (now - timedelta(hours=6)).isoformat()}],
    }
    stats_rh, sess_rh = _run_markets(
        monkeypatch,
        schedules={"pga": [sched_live]},
        players={"pga": [_win_player(28237, "Rory McIlroy", 0.06)]},
        infos={"pga": {"event_name": "Masters Tournament", "event_id": "14"}},
        markets=mkts_rh,
        outcomes=outs_rh,
        snapshots=snaps_rh,
    )
    assert stats_rh["inplay_price_writes_deferred"] >= 1
    assert outs_rh[(10, "dg_28237")].current_probability == 1.0
    assert [o for o in sess_rh.added if isinstance(o, FuturesOddsSnapshot)] == []

    # Case 3 (Control): Before any live play has occurred (empty market_metadata, empty Redis),
    # hourly poll STILL writes pre-tournament probabilities.
    mkts_pre, outs_pre, snaps_pre = _seed_tour_markets(
        "pga", "14", "Masters Tournament", commence_time=start_d, resolution_date=end_d
    )
    stats_pre, sess_pre = _run_markets(
        monkeypatch,
        schedules={"pga": [sched_live]},
        players={"pga": [_win_player(28237, "Rory McIlroy", 0.06)]},
        infos={"pga": {"event_name": "Masters Tournament", "event_id": "14"}},
        markets=mkts_pre,
        outcomes=outs_pre,
        snapshots=snaps_pre,
    )
    assert stats_pre["inplay_price_writes_deferred"] == 0
    assert outs_pre[(10, "dg_28237")].current_probability == 0.06
    assert stats_pre["snapshots_written"] == 1

    # Case 4: Monday inside the +77h grace window (`now - 36h` on date-only resolution_date = yesterday)
    # Hourly pre-tournament poll refuses ALL writes (including new legs & null-out), while live beat still runs.
    mon_start = (now - timedelta(days=5)).replace(hour=0, minute=0, second=0, microsecond=0)
    mon_end = (now - timedelta(days=2)).replace(hour=0, minute=0, second=0, microsecond=0)
    sched_mon = DataGolfTournament(
        event_id="14",
        event_name="Masters Tournament",
        course="Augusta National",
        start_date=mon_start.strftime("%Y-%m-%d"),
        end_date=mon_end.strftime("%Y-%m-%d"),
        status="in_progress",
        tour="pga",
    )
    mkts_mon, outs_mon, snaps_mon = _seed_tour_markets(
        "pga", "14", "Masters Tournament", commence_time=mon_start, resolution_date=mon_end
    )
    stats_mon, sess_mon = _run_markets(
        monkeypatch,
        schedules={"pga": [sched_mon]},
        players={"pga": [_win_player(99999, "Next Week Entrant", 0.15)]},
        infos={"pga": {"event_name": "Masters Tournament", "event_id": "14"}},
        markets=mkts_mon,
        outcomes=outs_mon,
        snapshots=snaps_mon,
    )
    assert stats_mon.get("post_end_pre_tournament_writes_refused") == len(datagolf.MARKET_TYPES)
    assert stats_mon["snapshots_written"] == 0
    assert outs_mon[(10, "dg_28237")].current_probability == 1.0
    assert [o for o in sess_mon.added if isinstance(o, FuturesOutcome)] == []

    # Live poll still allowed inside +77h Monday weather finish window.
    live_stats, live_sess = _run_live(
        monkeypatch,
        players_by_tour={"pga": [_win_player(28237, "Rory McIlroy", 0.85)]},
        info_by_tour={"pga": {"event_name": "Masters Tournament", "event_id": "14"}},
        markets={"datagolf:pga:14:win": mkts_mon["datagolf:pga:14:win"]},
        outcomes=outs_mon,
        snapshots=snaps_mon,
    )
    assert live_stats["snapshots_written"] == 1
    assert outs_mon[(10, "dg_28237")].current_probability == 0.85
    assert [o for o in live_sess.added if isinstance(o, FuturesOddsSnapshot)] != []


def test_pre_tournament_allows_sunday_midday_date_only_before_24h_grace(monkeypatch):
    """PR #14026 Mutant 5 killer: date-only final day keeps +24h UTC grace through Sunday midday."""
    # Direct helper check works regardless of wall-clock UTC time of day
    sun_date_only = datetime(2026, 4, 12, 0, 0, 0, tzinfo=timezone.utc)
    mkt_stub = SimpleNamespace(resolution_date=sun_date_only)
    assert datagolf._is_market_past_last_day(mkt_stub, datetime(2026, 4, 12, 16, 0, tzinfo=timezone.utc)) is False
    assert datagolf._is_market_past_last_day(mkt_stub, datetime(2026, 4, 13, 0, 0, 1, tzinfo=timezone.utc)) is True

    # End-to-end _poll_datagolf_markets write on date-only final day before play begins
    now = datetime.now(timezone.utc)
    today_date_only = now.replace(hour=0, minute=0, second=0, microsecond=0)
    fut_start = now + timedelta(hours=2)
    sched_today = DataGolfTournament(
        event_id="14",
        event_name="Masters Tournament",
        course="Augusta National",
        start_date=today_date_only.strftime("%Y-%m-%d"),
        end_date=today_date_only.strftime("%Y-%m-%d"),
        status="scheduled",
        tour="pga",
    )
    mkts, outs, snaps = _seed_tour_markets(
        "pga",
        "14",
        "Masters Tournament",
        commence_time=fut_start,
        resolution_date=today_date_only,
    )
    stats, _sess = _run_markets(
        monkeypatch,
        schedules={"pga": [sched_today]},
        players={"pga": [_win_player(28237, "Rory McIlroy", 0.08)]},
        infos={"pga": {"event_name": "Masters Tournament", "event_id": "14"}},
        markets=mkts,
        outcomes=outs,
        snapshots=snaps,
    )
    assert stats.get("post_end_pre_tournament_writes_refused", 0) == 0
    assert stats["snapshots_written"] == 1
    assert outs[(10, "dg_28237")].current_probability == 0.08


