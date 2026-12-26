"""#16615 — DataGolf opposite-field (`opp`) schedule lookup and matching.

DataGolf's `get-schedule` endpoint rejects `tour=opp` with HTTP 400 Bad Request,
while `preds/pre-tournament` and `preds/in-play` accept `tour=opp`. Opposite-field
tournaments live on the `pga` schedule alongside the marquee event of the week.

Guards both directions:
* Neither `_poll_datagolf_markets` nor `_poll_datagolf_live` ever calls
  `get_schedule(tour="opp")`.
* In a two-tournament week, `pga` and `opp` each get their own 5 markets
  (`datagolf:pga:{marquee_id}:*` and `datagolf:opp:{opp_id}:*`), matched by
  valid `event_id` or exact normalized `event_name`.
* `opp` never falls back to the first open PGA tournament (which is the marquee
  event) when event identity is missing, unlisted, or only a substring match.
* Quiet-week live completion sweeps use the `pga` schedule for `opp` without
  emitting 400 errors.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from sqlalchemy.sql.dml import Update

import app.services.datagolf_api as datagolf_api
import app.tasks.base as task_base
import app.tasks.datagolf as datagolf
import app.tasks.redis_state as redis_state
from app.models.models import FuturesMarket
from tests.test_datagolf_next_week_write_guard import (
    _LiveSession,
    _tourn,
    _win_player,
)
from tests.test_datagolf_one_price_writer_per_phase_7935 import (
    _FakeRedis,
    _FakeResult,
    _FakeSession,
)


def _opp_schedule_400() -> httpx.HTTPStatusError:
    req = httpx.Request("GET", "https://feeds.datagolf.com/get-schedule?tour=opp")
    resp = httpx.Response(400, request=req, text="Invalid tour: opp")
    return httpx.HTTPStatusError("400 Bad Request", request=req, response=resp)


class _StrictOppService:
    """Service stub that rejects `get_schedule(tour='opp')` with HTTP 400."""

    def __init__(
        self,
        *,
        schedules: dict[str, list],
        pre_players: dict[str, list] | None = None,
        pre_infos: dict[str, dict] | None = None,
        live_players: dict[str, list] | None = None,
        live_infos: dict[str, dict] | None = None,
    ):
        self._schedules = schedules
        self._pre_players = pre_players or {}
        self._pre_infos = pre_infos or {}
        self._live_players = live_players or {}
        self._live_infos = live_infos or {}
        self.schedule_calls: list[str] = []

    async def get_schedule(self, tour: str):
        self.schedule_calls.append(tour)
        if tour == "opp":
            raise _opp_schedule_400()
        return list(self._schedules.get(tour, []))

    async def get_pre_tournament_with_info(self, tour: str):
        return (
            list(self._pre_players.get(tour, [])),
            dict(self._pre_infos.get(tour, {})),
        )

    async def get_pre_tournament(self, tour: str):
        return list(self._pre_players.get(tour, []))

    async def get_in_play_with_info(self, tour: str):
        return (
            list(self._live_players.get(tour, [])),
            dict(self._live_infos.get(tour, {})),
        )

    async def close(self):
        return None


def _run_hourly(monkeypatch, service: _StrictOppService, markets=None, outcomes=None, snapshots=None):
    session = _FakeSession(markets or {}, outcomes or {}, snapshots or {})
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


class _TrackingLiveSession(_LiveSession):
    """Extends `_LiveSession` to record `UPDATE` statements for completion sweeps."""

    def __init__(self, markets, outcomes, snapshots):
        super().__init__(markets, outcomes, snapshots)
        self.updates: list[str] = []

    async def execute(self, stmt):
        if isinstance(stmt, Update):
            compiled = stmt.compile()
            self.updates.append(f"{compiled} | params={compiled.params}")
            return _FakeResult(rowcount=1 if "datagolf:opp:202:" in str(compiled.params) else 0)
        return await super().execute(stmt)


class _LiveRedis:
    def __init__(self, initial: dict | None = None):
        self._data: dict[str, str] = dict(initial or {})

    def get(self, key: str):
        return self._data.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self._data[key] = value

    def delete(self, key: str) -> None:
        self._data.pop(key, None)


def _run_live(monkeypatch, service: _StrictOppService, markets=None, outcomes=None, snapshots=None):
    session = _TrackingLiveSession(markets or {}, outcomes or {}, snapshots or {})
    redis = _LiveRedis({})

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


# ---------------------------------------------------------------------------
# Hourly job (_poll_datagolf_markets)
# ---------------------------------------------------------------------------


def test_hourly_two_tournament_week_mints_separate_markets_for_pga_and_opp_by_name(
    monkeypatch,
):
    marquee = _tourn("pga", "101", "Bay Harbor Invitational", 1, status="upcoming")
    opposite = _tourn("pga", "202", "Coral Coast Open", 1, status="upcoming")
    service = _StrictOppService(
        schedules={"pga": [marquee, opposite]},
        pre_players={
            "pga": [_win_player(1001, "Owen Mercer", 0.14)],
            "opp": [_win_player(2001, "Nolan Vance", 0.11)],
        },
        pre_infos={
            "pga": {"event_name": "Bay Harbor Invitational", "event_id": "101"},
            # Real DataGolf pre-tournament payloads often carry event_name without event_id.
            "opp": {"event_name": "Coral Coast Open"},
        },
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    created = {
        m.external_id: m
        for m in session.added
        if isinstance(m, FuturesMarket)
    }
    pga_ids = {k for k in created if k.startswith("datagolf:pga:101:")}
    opp_ids = {k for k in created if k.startswith("datagolf:opp:202:")}
    assert len(pga_ids) == len(datagolf.MARKET_TYPES)
    assert len(opp_ids) == len(datagolf.MARKET_TYPES)
    assert not any(k.startswith("datagolf:opp:101:") for k in created)
    assert created["datagolf:opp:202:win"].name == "Coral Coast Open - Winner"


def test_hourly_two_tournament_week_matches_opp_by_event_id(monkeypatch):
    marquee = _tourn("pga", "101", "Bay Harbor Invitational", 1, status="upcoming")
    opposite = _tourn("pga", "202", "Coral Coast Open", 1, status="upcoming")
    service = _StrictOppService(
        schedules={"pga": [marquee, opposite]},
        pre_players={
            "pga": [_win_player(1001, "Owen Mercer", 0.14)],
            "opp": [_win_player(2001, "Nolan Vance", 0.11)],
        },
        pre_infos={
            "pga": {"event_name": "Bay Harbor Invitational", "event_id": "101"},
            "opp": {"event_id": "202"},
        },
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    created_opp = [
        m.external_id
        for m in session.added
        if isinstance(m, FuturesMarket) and m.external_id.startswith("datagolf:opp:")
    ]
    assert len(created_opp) == len(datagolf.MARKET_TYPES)
    assert all(ext.startswith("datagolf:opp:202:") for ext in created_opp)


@pytest.mark.parametrize(
    "opp_info",
    [
        {},
        {"event_name": "Unlisted Classic"},
        # Exact name match only: substring "Open" must not steal "Bay Harbor Open".
        {"event_name": "Open"},
    ],
)
def test_hourly_opp_never_falls_back_to_first_open_pga_event(monkeypatch, opp_info):
    marquee = _tourn("pga", "101", "Bay Harbor Open", 1, status="upcoming")
    opposite = _tourn("pga", "202", "Coral Coast Open", 1, status="upcoming")
    service = _StrictOppService(
        schedules={"pga": [marquee, opposite]},
        pre_players={
            "pga": [_win_player(1001, "Owen Mercer", 0.14)],
            "opp": [_win_player(2001, "Nolan Vance", 0.11)],
        },
        pre_infos={
            "pga": {"event_name": "Bay Harbor Open", "event_id": "101"},
            "opp": opp_info,
        },
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    created_opp = [
        m
        for m in session.added
        if isinstance(m, FuturesMarket) and m.external_id.startswith("datagolf:opp:")
    ]
    assert created_opp == []
    assert stats.get("pre_tournament_event_mismatch", 0) >= 1


def test_hourly_single_tournament_week_skips_opp_without_400(monkeypatch):
    marquee = _tourn("pga", "101", "Bay Harbor Invitational", 1, status="upcoming")
    service = _StrictOppService(
        schedules={"pga": [marquee]},
        pre_players={"pga": [_win_player(1001, "Owen Mercer", 0.14)]},
        pre_infos={"pga": {"event_name": "Bay Harbor Invitational", "event_id": "101"}},
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert stats["debug"].get("opp") == "no_pre_tournament_data"
    created_pga = [
        m
        for m in session.added
        if isinstance(m, FuturesMarket) and m.external_id.startswith("datagolf:pga:101:")
    ]
    assert len(created_pga) == len(datagolf.MARKET_TYPES)


# ---------------------------------------------------------------------------
# Live job (_poll_datagolf_live)
# ---------------------------------------------------------------------------


def test_live_two_tournament_week_creates_opp_markets_from_pga_schedule(monkeypatch):
    marquee = _tourn("pga", "101", "Bay Harbor Invitational", 0, status="in_progress")
    opposite = _tourn("pga", "202", "Coral Coast Open", 0, status="in_progress")
    service = _StrictOppService(
        schedules={"pga": [marquee, opposite]},
        live_players={
            "pga": [_win_player(1001, "Owen Mercer", 0.22)],
            "opp": [_win_player(2001, "Nolan Vance", 0.19)],
        },
        live_infos={
            "pga": {"event_name": "Bay Harbor Invitational", "event_id": "101"},
            "opp": {"event_name": "Coral Coast Open"},
        },
    )

    stats, session = _run_live(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert "pga" in service.schedule_calls
    assert stats.get("errors", []) == []
    created = {
        m.external_id: m
        for m in session.added
        if isinstance(m, FuturesMarket)
    }
    assert len([k for k in created if k.startswith("datagolf:pga:101:")]) == len(datagolf.MARKET_TYPES)
    assert len([k for k in created if k.startswith("datagolf:opp:202:")]) == len(datagolf.MARKET_TYPES)
    assert not any(k.startswith("datagolf:opp:101:") for k in created)
    assert created["datagolf:opp:202:win"].name == "Coral Coast Open - Winner"


def test_live_opp_without_event_identity_never_falls_back_to_marquee_pga_event(
    monkeypatch,
):
    marquee = _tourn("pga", "101", "Bay Harbor Invitational", 0, status="in_progress")
    opposite = _tourn("pga", "202", "Coral Coast Open", 0, status="in_progress")
    service = _StrictOppService(
        schedules={"pga": [marquee, opposite]},
        live_players={"opp": [_win_player(2001, "Nolan Vance", 0.19)]},
        live_infos={"opp": {}},
    )

    stats, session = _run_live(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    created_opp = [
        m
        for m in session.added
        if isinstance(m, FuturesMarket) and m.external_id.startswith("datagolf:opp:")
    ]
    assert created_opp == []


def test_live_quiet_week_opp_completion_sweep_uses_pga_schedule_without_400(
    monkeypatch, caplog
):
    completed_opp = _tourn("pga", "202", "Coral Coast Open", -6, status="completed")
    stale_opp_market = FuturesMarket(
        source="datagolf",
        external_id="datagolf:opp:202:win",
        name="Coral Coast Open - Winner",
        status="open",
    )
    stale_opp_market.id = 2021
    stale_opp_market.resolution_date = datetime.now(timezone.utc) - timedelta(days=3)
    service = _StrictOppService(
        schedules={"pga": [completed_opp]},
        live_players={},
        live_infos={},
    )

    with caplog.at_level(logging.WARNING, logger="app.tasks.datagolf"):
        stats, session = _run_live(
            monkeypatch,
            service,
            markets={"datagolf:opp:202:win": stale_opp_market},
        )

    assert "opp" not in service.schedule_calls
    assert "pga" in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any("schedule check failed for tour=opp" in rec.message for rec in caplog.records)
    assert any("datagolf:opp:202:" in u for u in session.updates)
