"""#16615 — DataGolf opposite-field (`opp`) schedule lookup, matching, and live pricing.

DataGolf's `get-schedule` endpoint rejects `tour=opp` with HTTP 400 Bad Request,
while `preds/pre-tournament` and `preds/in-play` accept `tour=opp`. Opposite-field
tournaments live on the `pga` schedule alongside the marquee event of the week.

Guards both directions:
* Neither `_poll_datagolf_markets` nor `_poll_datagolf_live` ever calls
  `get_schedule(tour="opp")`.
* In a two-tournament week, `pga` and `opp` each get their own 5 markets
  (`datagolf:pga:{marquee_id}:*` and `datagolf:opp:{opp_id}:*`), matched by
  valid `event_id` or exact normalized `event_name`.
* Distinguishing qualifiers (e.g. ``"Aster Cup"`` vs ``"Aster Cup - Coast"``)
  are preserved through both schedule matching and live updates in either
  schedule row order.
* Missing, ambiguous, or unidentified `opp` events fail closed (zero markets
  created, zero prices written).
* Internal whitespace is normalized consistently across schedule matching and
  live price updates (e.g. ``"Puerto Rico  Open"`` with valid ID).
* Quiet-week live completion sweeps use the `pga` schedule for `opp` only when
  an active `datagolf:opp:*` row exists, without emitting 400 errors.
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
from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome
from tests.test_datagolf_next_week_write_guard import (
    _LiveSession,
    _tourn,
)
from tests.test_datagolf_one_price_writer_per_phase_7935 import (
    _FakeResult,
    _FakeSession,
)

DataGolfPlayer = datagolf_api.DataGolfPlayer

ALL_FIVE_PROBS = {
    "win": 0.14,
    "top_5": 0.34,
    "top_10": 0.51,
    "top_20": 0.72,
    "make_cut": 0.88,
}


def _full_player(dg_id: int, name: str, scale: float = 1.0) -> DataGolfPlayer:
    return DataGolfPlayer(
        dg_id=dg_id,
        player_name=name,
        win=round(ALL_FIVE_PROBS["win"] * scale, 4),
        top_5=round(ALL_FIVE_PROBS["top_5"] * scale, 4),
        top_10=round(ALL_FIVE_PROBS["top_10"] * scale, 4),
        top_20=round(ALL_FIVE_PROBS["top_20"] * scale, 4),
        make_cut=round(ALL_FIVE_PROBS["make_cut"] * scale, 4),
        position="1",
        total_score=-5,
        today_score=-5,
        thru="18",
        current_round=2,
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


class _LiveRedis:
    def __init__(self, initial: dict | None = None):
        self._data: dict[str, str] = dict(initial or {})

    def get(self, key: str):
        return self._data.get(key)

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self._data[key] = value

    def delete(self, key: str) -> None:
        self._data.pop(key, None)


class _RecordingHourlySession(_FakeSession):
    """Records newly added markets so subsequent queries inside the same run see them."""

    def add(self, obj) -> None:
        super().add(obj)
        if isinstance(obj, FuturesMarket) and getattr(obj, "external_id", None):
            self.markets.setdefault(obj.external_id, obj)


class _TrackingLiveSession(_LiveSession):
    """Records newly added markets and `UPDATE` statements for completion sweeps."""

    def __init__(self, markets, outcomes, snapshots):
        super().__init__(markets, outcomes, snapshots)
        self.updates: list[str] = []

    def add(self, obj) -> None:
        super().add(obj)
        if isinstance(obj, FuturesMarket) and getattr(obj, "external_id", None):
            self.markets.setdefault(obj.external_id, obj)

    async def execute(self, stmt):
        if isinstance(stmt, Update):
            compiled = stmt.compile()
            self.updates.append(f"{compiled} | params={compiled.params}")
            return _FakeResult(rowcount=1 if "datagolf:opp:202:" in str(compiled.params) else 0)
        return await super().execute(stmt)


def _run_hourly(monkeypatch, service: _StrictOppService, markets=None, outcomes=None, snapshots=None):
    session = _RecordingHourlySession(markets or {}, outcomes or {}, snapshots or {})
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
    stats = asyncio.run(datagolf._poll_datagolf_markets())
    return stats, session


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


def _written_probs_by_ext(session, prefix: str) -> dict[str, list[float]]:
    id_to_ext = {
        m.id: ext for ext, m in session.markets.items() if ext.startswith(prefix)
    }
    by_ext: dict[str, list[float]] = {}
    for obj in session.added:
        if isinstance(obj, FuturesOutcome) and obj.market_id in id_to_ext:
            by_ext.setdefault(id_to_ext[obj.market_id], []).append(float(obj.current_probability))
    return by_ext


def _assert_all_five_prices_written(session, prefix: str, expected_scale: float = 1.0) -> None:
    by_ext = _written_probs_by_ext(session, prefix)
    assert len(by_ext) == len(datagolf.MARKET_TYPES), f"expected 5 markets for {prefix}, got {by_ext}"
    for mtype, base_prob in ALL_FIVE_PROBS.items():
        ext = f"{prefix}{mtype}"
        assert by_ext[ext] == [round(base_prob * expected_scale, 4)], (ext, by_ext.get(ext))
    snaps = [o for o in session.added if isinstance(o, FuturesOddsSnapshot)]
    assert len(snaps) >= len(datagolf.MARKET_TYPES)


def _open_market(market_id: int, ext_id: str, name: str) -> FuturesMarket:
    now = datetime.now(timezone.utc)
    m = FuturesMarket(source="datagolf", external_id=ext_id, name=name, status="open")
    m.id = market_id
    m.commence_time = now - timedelta(hours=4)
    m.resolution_date = now + timedelta(days=2)
    m.market_metadata = {}
    return m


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
            "pga": [_full_player(1001, "Owen Mercer", 1.0)],
            "opp": [_full_player(2001, "Nolan Vance", 0.9)],
        },
        pre_infos={
            "pga": {"event_name": "Bay Harbor Invitational", "event_id": "101"},
            "opp": {"event_name": "Coral Coast Open"},
        },
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:101:") for k in session.markets)
    assert session.markets["datagolf:opp:202:win"].name == "Coral Coast Open - Winner"
    _assert_all_five_prices_written(session, "datagolf:pga:101:", 1.0)
    _assert_all_five_prices_written(session, "datagolf:opp:202:", 0.9)


def test_hourly_two_tournament_week_matches_opp_by_event_id(monkeypatch):
    marquee = _tourn("pga", "101", "Bay Harbor Invitational", 1, status="upcoming")
    opposite = _tourn("pga", "202", "Coral Coast Open", 1, status="upcoming")
    service = _StrictOppService(
        schedules={"pga": [marquee, opposite]},
        pre_players={
            "pga": [_full_player(1001, "Owen Mercer", 1.0)],
            "opp": [_full_player(2001, "Nolan Vance", 0.9)],
        },
        pre_infos={
            "pga": {"event_name": "Bay Harbor Invitational", "event_id": "101"},
            "opp": {"event_id": "202"},
        },
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:101:") for k in session.markets)
    _assert_all_five_prices_written(session, "datagolf:opp:202:", 0.9)


@pytest.mark.parametrize("reverse_order", [False, True])
def test_hourly_preserves_qualifier_in_both_schedule_orders(monkeypatch, reverse_order):
    base_ev = _tourn("pga", "101", "Aster Cup", 1, status="upcoming")
    qual_ev = _tourn("pga", "202", "Aster Cup - Coast", 1, status="upcoming")
    rows = [qual_ev, base_ev] if reverse_order else [base_ev, qual_ev]
    service = _StrictOppService(
        schedules={"pga": rows},
        pre_players={
            "pga": [_full_player(1001, "Owen Mercer", 1.0)],
            "opp": [_full_player(2001, "Nolan Vance", 0.8)],
        },
        pre_infos={
            "pga": {"event_name": "Aster Cup", "event_id": "101"},
            "opp": {"event_name": "Aster Cup - Coast"},
        },
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:101:") for k in session.markets)
    assert session.markets["datagolf:opp:202:win"].name == "Aster Cup - Coast - Winner"
    _assert_all_five_prices_written(session, "datagolf:opp:202:", 0.8)


def test_hourly_missing_qualified_event_refuses_writes(monkeypatch):
    base_ev = _tourn("pga", "101", "Aster Cup", 1, status="upcoming")
    service = _StrictOppService(
        schedules={"pga": [base_ev]},
        pre_players={
            "pga": [_full_player(1001, "Owen Mercer", 1.0)],
            "opp": [_full_player(2001, "Nolan Vance", 0.8)],
        },
        pre_infos={
            "pga": {"event_name": "Aster Cup", "event_id": "101"},
            "opp": {"event_name": "Aster Cup - Coast"},
        },
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:") for k in session.markets)
    assert stats.get("pre_tournament_event_mismatch", 0) == 1


def test_hourly_ambiguous_duplicate_schedule_names_refuse_writes(monkeypatch):
    ev_a = _tourn("pga", "101", "Aster Cup", 1, status="upcoming")
    ev_b = _tourn("pga", "202", "Aster Cup", 1, status="upcoming")
    service = _StrictOppService(
        schedules={"pga": [ev_a, ev_b]},
        pre_players={"opp": [_full_player(2001, "Nolan Vance", 0.8)]},
        pre_infos={"opp": {"event_name": "Aster Cup"}},
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:") for k in session.markets)
    assert stats.get("pre_tournament_event_mismatch", 0) == 1


@pytest.mark.parametrize(
    "opp_info",
    [
        {},
        {"event_name": "Unlisted Classic"},
        {"event_name": "Open"},
    ],
)
def test_hourly_opp_never_falls_back_to_first_open_pga_event(monkeypatch, opp_info):
    marquee = _tourn("pga", "101", "Bay Harbor Open", 1, status="upcoming")
    opposite = _tourn("pga", "202", "Coral Coast Open", 1, status="upcoming")
    service = _StrictOppService(
        schedules={"pga": [marquee, opposite]},
        pre_players={
            "pga": [_full_player(1001, "Owen Mercer", 1.0)],
            "opp": [_full_player(2001, "Nolan Vance", 0.8)],
        },
        pre_infos={
            "pga": {"event_name": "Bay Harbor Open", "event_id": "101"},
            "opp": opp_info,
        },
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:") for k in session.markets)
    assert stats.get("pre_tournament_event_mismatch", 0) >= 1


def test_hourly_single_tournament_week_skips_opp_without_400(monkeypatch):
    marquee = _tourn("pga", "101", "Bay Harbor Invitational", 1, status="upcoming")
    service = _StrictOppService(
        schedules={"pga": [marquee]},
        pre_players={"pga": [_full_player(1001, "Owen Mercer", 1.0)]},
        pre_infos={"pga": {"event_name": "Bay Harbor Invitational", "event_id": "101"}},
    )

    stats, session = _run_hourly(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert stats["debug"].get("opp") == "no_pre_tournament_data"
    _assert_all_five_prices_written(session, "datagolf:pga:101:", 1.0)


# ---------------------------------------------------------------------------
# Live job (_poll_datagolf_live)
# ---------------------------------------------------------------------------


def test_live_two_tournament_week_creates_opp_markets_from_pga_schedule(monkeypatch):
    marquee = _tourn("pga", "101", "Bay Harbor Invitational", 0, status="in_progress")
    opposite = _tourn("pga", "202", "Coral Coast Open", 0, status="in_progress")
    service = _StrictOppService(
        schedules={"pga": [marquee, opposite]},
        live_players={
            "pga": [_full_player(1001, "Owen Mercer", 1.0)],
            "opp": [_full_player(2001, "Nolan Vance", 0.9)],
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
    assert not any(k.startswith("datagolf:opp:101:") for k in session.markets)
    assert session.markets["datagolf:opp:202:win"].name == "Coral Coast Open - Winner"
    _assert_all_five_prices_written(session, "datagolf:pga:101:", 1.0)
    _assert_all_five_prices_written(session, "datagolf:opp:202:", 0.9)


@pytest.mark.parametrize("reverse_order", [False, True])
def test_live_preserves_qualifier_in_both_schedule_orders(monkeypatch, reverse_order):
    base_ev = _tourn("pga", "101", "Aster Cup", 0, status="in_progress")
    qual_ev = _tourn("pga", "202", "Aster Cup - Coast", 0, status="in_progress")
    rows = [qual_ev, base_ev] if reverse_order else [base_ev, qual_ev]
    service = _StrictOppService(
        schedules={"pga": rows},
        live_players={"opp": [_full_player(2001, "Nolan Vance", 0.85)]},
        live_infos={"opp": {"event_name": "Aster Cup - Coast"}},
    )

    stats, session = _run_live(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:101:") for k in session.markets)
    assert session.markets["datagolf:opp:202:win"].name == "Aster Cup - Coast - Winner"
    _assert_all_five_prices_written(session, "datagolf:opp:202:", 0.85)


def test_live_missing_qualified_event_refuses_writes(monkeypatch):
    base_ev = _tourn("pga", "101", "Aster Cup", 0, status="in_progress")
    service = _StrictOppService(
        schedules={"pga": [base_ev]},
        live_players={"opp": [_full_player(2001, "Nolan Vance", 0.85)]},
        live_infos={"opp": {"event_name": "Aster Cup - Coast"}},
    )

    stats, session = _run_live(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:") for k in session.markets)
    assert not [o for o in session.added if isinstance(o, FuturesOutcome)]


def test_live_ambiguous_duplicate_schedule_names_refuse_writes(monkeypatch):
    ev_a = _tourn("pga", "101", "Aster Cup", 0, status="in_progress")
    ev_b = _tourn("pga", "202", "Aster Cup", 0, status="in_progress")
    service = _StrictOppService(
        schedules={"pga": [ev_a, ev_b]},
        live_players={"opp": [_full_player(2001, "Nolan Vance", 0.85)]},
        live_infos={"opp": {"event_name": "Aster Cup"}},
    )

    stats, session = _run_live(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:") for k in session.markets)


def test_live_normalizes_internal_whitespace_for_opp_with_valid_id(monkeypatch):
    ev = _tourn("pga", "202", "Puerto Rico Open", 0, status="in_progress")
    service = _StrictOppService(
        schedules={"pga": [ev]},
        live_players={"opp": [_full_player(2001, "Nolan Vance", 0.95)]},
        live_infos={"opp": {"event_id": "202", "event_name": "Puerto Rico  Open"}},
    )

    stats, session = _run_live(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert stats.get("skipped_event_mismatch", 0) == 0
    _assert_all_five_prices_written(session, "datagolf:opp:202:", 0.95)


def test_live_normalizes_internal_whitespace_after_hourly_creates_markets(monkeypatch):
    ev = _tourn("pga", "202", "Puerto Rico Open", 0, status="in_progress")
    existing = {
        datagolf._external_id("opp", "202", mt): _open_market(
            2020 + i,
            datagolf._external_id("opp", "202", mt),
            f"Puerto Rico Open - {datagolf._market_label(mt)}",
        )
        for i, (mt, _) in enumerate(datagolf.MARKET_TYPES)
    }
    service = _StrictOppService(
        schedules={"pga": [ev]},
        live_players={"opp": [_full_player(2001, "Nolan Vance", 0.75)]},
        live_infos={"opp": {"event_id": "202", "event_name": "Puerto Rico  Open"}},
    )

    stats, session = _run_live(monkeypatch, service, markets=existing)

    assert stats.get("errors", []) == []
    assert stats.get("skipped_event_mismatch", 0) == 0
    _assert_all_five_prices_written(session, "datagolf:opp:202:", 0.75)


def test_live_qualified_name_updates_only_matching_open_opp_markets(monkeypatch):
    existing = {}
    for i, (mt, _) in enumerate(datagolf.MARKET_TYPES):
        ext_101 = datagolf._external_id("opp", "101", mt)
        ext_202 = datagolf._external_id("opp", "202", mt)
        existing[ext_101] = _open_market(
            1010 + i, ext_101, f"Aster Cup - {datagolf._market_label(mt)}"
        )
        existing[ext_202] = _open_market(
            2020 + i, ext_202, f"Aster Cup - Coast - {datagolf._market_label(mt)}"
        )
    service = _StrictOppService(
        schedules={},
        live_players={"opp": [_full_player(2001, "Nolan Vance", 0.7)]},
        live_infos={"opp": {"event_name": "Aster Cup - Coast"}},
    )

    stats, session = _run_live(monkeypatch, service, markets=existing)

    assert stats.get("errors", []) == []
    assert stats.get("skipped_event_mismatch") == len(datagolf.MARKET_TYPES)
    assert _written_probs_by_ext(session, "datagolf:opp:101:") == {}
    _assert_all_five_prices_written(session, "datagolf:opp:202:", 0.7)


def test_live_opp_without_event_identity_refuses_open_market_writes(monkeypatch):
    existing = {
        datagolf._external_id("opp", "202", mt): _open_market(
            2020 + i,
            datagolf._external_id("opp", "202", mt),
            f"Coral Coast Open - {datagolf._market_label(mt)}",
        )
        for i, (mt, _) in enumerate(datagolf.MARKET_TYPES)
    }
    service = _StrictOppService(
        schedules={},
        live_players={"opp": [_full_player(2001, "Nolan Vance", 0.7)]},
        live_infos={"opp": {}},
    )

    stats, session = _run_live(monkeypatch, service, markets=existing)

    assert stats.get("errors", []) == []
    assert stats.get("skipped_ambiguous_event") == len(datagolf.MARKET_TYPES)
    assert not [o for o in session.added if isinstance(o, FuturesOutcome)]


def test_live_opp_without_event_identity_never_falls_back_to_marquee_pga_event(
    monkeypatch,
):
    marquee = _tourn("pga", "101", "Bay Harbor Invitational", 0, status="in_progress")
    opposite = _tourn("pga", "202", "Coral Coast Open", 0, status="in_progress")
    service = _StrictOppService(
        schedules={"pga": [marquee, opposite]},
        live_players={"opp": [_full_player(2001, "Nolan Vance", 0.7)]},
        live_infos={"opp": {}},
    )

    stats, session = _run_live(monkeypatch, service)

    assert "opp" not in service.schedule_calls
    assert stats.get("errors", []) == []
    assert not any(k.startswith("datagolf:opp:") for k in session.markets)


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
