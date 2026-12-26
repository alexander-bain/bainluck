"""#16615 — Two-tournament-week DataGolf opposite-field (`opp`) schedule matching.

DataGolf accepts ``tour="opp"`` on predictions and live in-play endpoints, but
answers ``HTTP 400`` to ``get-schedule?tour=opp``. On two-tournament weeks both
the hourly poll and the live in-play poll must read ``get-schedule?tour=pga``
and match the tournament named by the ``opp`` payload strictly by valid
``event_id`` and/or exact normalized ``event_name`` (preserving qualifiers like
``" - Coast"`` and collapsing repeated internal whitespace) — never grabbing
the first open PGA event.

All fixtures freeze the clock so dates never age past wall-clock checks.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy.sql.dml import Update

import app.services.datagolf_api as datagolf_api
import app.tasks.base as task_base
import app.tasks.datagolf as datagolf
import app.tasks.redis_state as redis_state
from app.models.models import FuturesMarket, FuturesOddsSnapshot, FuturesOutcome

DataGolfPlayer = datagolf_api.DataGolfPlayer
DataGolfTournament = datagolf_api.DataGolfTournament

_REAL_DATETIME = datetime
FIXED_NOW = _REAL_DATETIME(2026, 3, 7, 16, 0, 0, tzinfo=timezone.utc)


class _FrozenDatetimeMeta(type):
    def __instancecheck__(cls, instance):
        return isinstance(instance, _REAL_DATETIME)


class _FrozenDatetime(_REAL_DATETIME, metaclass=_FrozenDatetimeMeta):
    @classmethod
    def now(cls, tz=None):
        return FIXED_NOW if tz is None else FIXED_NOW.astimezone(tz)


def _freeze_clock(monkeypatch) -> None:
    monkeypatch.setattr(datagolf, "datetime", _FrozenDatetime)


def _event(
    event_id: str,
    event_name: str,
    *,
    tour: str = "pga",
    start_offset_days: int = -2,
    status: str | None = "in-progress",
) -> DataGolfTournament:
    start = (FIXED_NOW + timedelta(days=start_offset_days)).strftime("%Y-%m-%d")
    end = (FIXED_NOW + timedelta(days=start_offset_days + 3)).strftime("%Y-%m-%d")
    return DataGolfTournament(
        event_id=event_id,
        event_name=event_name,
        course="Test Course",
        start_date=start,
        end_date=end,
        status=status,
        tour=tour,
    )


def _full_player(dg_id: int, name: str, base_win: float) -> DataGolfPlayer:
    return DataGolfPlayer(
        dg_id=dg_id,
        player_name=name,
        win=base_win,
        top_5=min(1.0, base_win * 3.0),
        top_10=min(1.0, base_win * 4.5),
        top_20=min(1.0, base_win * 6.0),
        make_cut=0.80,
        position="1",
        total_score=-10,
        today_score=-4,
        thru="14",
        current_round=3,
    )


class _FakeResult:
    def __init__(self, rows=(), rowcount: int = 0):
        self._rows = list(rows)
        self.rowcount = rowcount

    def scalar_one_or_none(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)


def _matches_like(value: str, pattern: str) -> bool:
    if pattern.endswith("%"):
        return value.startswith(pattern[:-1])
    return value == pattern


def _extract_params(stmt) -> tuple[list[str], list[int]]:
    compiled = stmt.compile()
    strs: list[str] = []
    ints: list[int] = []
    for v in compiled.params.values():
        if isinstance(v, str):
            strs.append(v)
        elif isinstance(v, bool):
            continue
        elif isinstance(v, int):
            ints.append(v)
        elif isinstance(v, (list, tuple, set, frozenset)):
            for item in v:
                if isinstance(item, str):
                    strs.append(item)
                elif isinstance(item, int) and not isinstance(item, bool):
                    ints.append(item)
    return strs, ints


class _TwoWeekSession:
    """In-memory async session supporting both hourly and live DataGolf polls."""

    def __init__(self):
        self.markets: dict[str, FuturesMarket] = {}
        self.outcomes: dict[tuple[int, str], FuturesOutcome] = {}
        self.snapshots: list[FuturesOddsSnapshot] = []
        self.added: list[object] = []
        self._next_id = 100

    def add(self, obj) -> None:
        self.added.append(obj)
        if getattr(obj, "id", None) is None:
            obj.id = self._next_id
            self._next_id += 1
        if isinstance(obj, FuturesMarket):
            self.markets[obj.external_id] = obj
        elif isinstance(obj, FuturesOutcome):
            self.outcomes[(obj.market_id, obj.external_id)] = obj
        elif isinstance(obj, FuturesOddsSnapshot):
            if getattr(obj, "captured_at", None) is None:
                obj.captured_at = FIXED_NOW
            if getattr(obj, "reading_count", None) is None:
                obj.reading_count = 1
            self.snapshots.append(obj)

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
        sql = str(stmt)
        strs, ints = _extract_params(stmt)

        if isinstance(stmt, Update):
            if stmt.table.name == "futures_outcomes":
                return _FakeResult(rowcount=0)
            if stmt.table.name == "futures_markets":
                # Completed-event resolve UPDATE (skip #1076 restore UPDATE).
                like_pats = [s for s in strs if s.startswith("datagolf:") and s.endswith("%")]
                if not like_pats:
                    return _FakeResult(rowcount=0)
                resolved_now = 0
                for m in self.markets.values():
                    if m.status not in ("open", "closed"):
                        continue
                    if not any(_matches_like(m.external_id, p) for p in like_pats):
                        continue
                    if m.resolution_date is not None and m.resolution_date > FIXED_NOW:
                        continue
                    m.status = "resolved"
                    if m.settled_at is None:
                        m.settled_at = FIXED_NOW
                    resolved_now += 1
                return _FakeResult(rowcount=resolved_now)
            return _FakeResult(rowcount=0)

        entity = stmt.column_descriptions[0]["entity"]
        if entity is FuturesMarket:
            # Exact external_id lookup (_find_edition_market)
            exact_ext = next((s for s in strs if s.count(":") in (3,) and "%" not in s), None)
            if exact_ext and "LIKE" not in sql.upper():
                m = self.markets.get(exact_ext)
                return _FakeResult([m] if m else [])

            like_pats = [s for s in strs if s.startswith("datagolf:") and "%" in s]
            want_open_only = "status = " in sql and "IN (" not in sql.upper()
            want_open_or_closed = "IN (" in sql.upper()
            rows = []
            for m in self.markets.values():
                if like_pats and not any(_matches_like(m.external_id, p) for p in like_pats):
                    continue
                if want_open_only and m.status != "open":
                    continue
                if want_open_or_closed and m.status not in ("open", "closed"):
                    continue
                rows.append(m)
            return _FakeResult(rows)

        if entity is FuturesOutcome:
            market_id = ints[0] if ints else None
            if "current_probability IS NOT NULL" in sql:
                fresh = {s for s in strs if s.startswith("dg_")}
                return _FakeResult(
                    [
                        o
                        for (mid, ext), o in self.outcomes.items()
                        if mid == market_id
                        and o.current_probability is not None
                        and ext not in fresh
                    ]
                )
            ext = next((s for s in strs if s.startswith("dg_")), None)
            o = self.outcomes.get((market_id, ext))
            return _FakeResult([o] if o else [])

        if entity is FuturesOddsSnapshot:
            oid_set = set(ints)
            if oid_set:
                matches = [s for s in self.snapshots if s.outcome_id in oid_set]
                matches.sort(key=lambda s: s.captured_at, reverse=True)
                return _FakeResult(matches[:1] if "LIMIT" in sql.upper() else matches)
            return _FakeResult(list(self.snapshots))

        raise AssertionError(f"Unexpected SELECT entity={entity} sql={sql}")


class _FakeRedis:
    def __init__(self):
        self.store: dict[str, object] = {}

    def get(self, key):
        return self.store.get(key)

    def set(self, key, value, ex=None):
        self.store[key] = value.encode() if isinstance(value, str) else value

    def delete(self, key):
        self.store.pop(key, None)


class _StrictOppService:
    """Raises HTTP 400 if ``get_schedule(tour="opp")`` is ever requested."""

    def __init__(
        self,
        *,
        schedules: dict[str, list[DataGolfTournament]],
        pre_players: dict[str, list[DataGolfPlayer]] | None = None,
        pre_infos: dict[str, dict] | None = None,
        in_play_players: dict[str, list[DataGolfPlayer]] | None = None,
        in_play_infos: dict[str, dict] | None = None,
    ):
        self._schedules = schedules
        self._pre_players = pre_players or {}
        self._pre_infos = pre_infos or {}
        self._in_play_players = in_play_players or {}
        self._in_play_infos = in_play_infos or {}
        self.schedule_calls: list[str] = []

    async def get_schedule(self, tour: str):
        self.schedule_calls.append(tour)
        if tour == "opp":
            req = httpx.Request("GET", "https://feeds.datagolf.com/get-schedule?tour=opp")
            resp = httpx.Response(400, request=req, text="Invalid tour code: opp")
            raise httpx.HTTPStatusError("400 Bad Request", request=req, response=resp)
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
            list(self._in_play_players.get(tour, [])),
            dict(self._in_play_infos.get(tour, {})),
        )

    async def close(self):
        return None


def _run_both_polls(monkeypatch, service: _StrictOppService, session: _TwoWeekSession, *, live_only: bool = False):
    redis = _FakeRedis()

    class _Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(datagolf, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(task_base, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda *a, **kw: service)
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **kw: redis)
    monkeypatch.setattr(datagolf, "POLL_TOURS", ["pga", "opp"])

    hourly_stats = None
    if not live_only:
        hourly_stats = asyncio.run(datagolf._poll_datagolf_markets())
    live_stats = asyncio.run(datagolf._poll_datagolf_live())
    return hourly_stats, live_stats


def test_schedule_tour_maps_opp_to_pga():
    assert datagolf._schedule_tour("opp") == "pga"
    assert datagolf._schedule_tour("OPP") == "pga"
    assert datagolf._schedule_tour("pga") == "pga"
    assert datagolf._schedule_tour("euro") == "euro"


def test_extract_market_event_name_preserves_qualifiers_and_collapses_spaces():
    assert datagolf._extract_market_event_name("Aster Cup - Coast - Winner") == "aster cup - coast"
    assert datagolf._extract_market_event_name("Aster Cup - Coast - Top 10 Finish") == "aster cup - coast"
    assert datagolf._extract_market_event_name("Aster Cup - Coast - Make the Cut") == "aster cup - coast"
    assert datagolf._extract_market_event_name("Puerto Rico  Open - Winner") == "puerto rico open"
    assert datagolf._extract_market_event_name("Aster Cup - Winner") == "aster cup"


@pytest.mark.parametrize("reverse_schedule", [False, True])
def test_two_tournament_week_creates_distinct_markets_and_never_calls_opp_schedule(
    monkeypatch, reverse_schedule
):
    _freeze_clock(monkeypatch)
    primary = _event("101", "Arnold Palmer Invitational")
    opposite = _event("202", "Puerto Rico Open")
    pga_schedule = [opposite, primary] if reverse_schedule else [primary, opposite]

    primary_players = [_full_player(1, "Scottie Scheffler", 0.22)]
    opp_players = [_full_player(2, "Chris Gotterup", 0.09)]

    service = _StrictOppService(
        schedules={"pga": pga_schedule},
        pre_players={"pga": primary_players, "opp": opp_players},
        pre_infos={
            "pga": {"event_id": "101", "event_name": "Arnold Palmer Invitational"},
            "opp": {"event_id": "202", "event_name": "Puerto Rico Open"},
        },
        in_play_players={"pga": primary_players, "opp": opp_players},
        in_play_infos={
            "pga": {"event_id": "101", "event_name": "Arnold Palmer Invitational", "current_round": 3},
            "opp": {"event_id": "202", "event_name": "Puerto Rico Open", "current_round": 3},
        },
    )
    session = _TwoWeekSession()
    hourly, live = _run_both_polls(monkeypatch, service, session)

    assert "opp" not in service.schedule_calls
    assert service.schedule_calls.count("pga") >= 2
    assert "400" not in str(hourly["debug"])

    pga_ids = sorted(k for k in session.markets if k.startswith("datagolf:pga:"))
    opp_ids = sorted(k for k in session.markets if k.startswith("datagolf:opp:"))
    expected_types = [t for t, _ in datagolf.MARKET_TYPES]
    assert pga_ids == sorted(f"datagolf:pga:101:{t}" for t in expected_types)
    assert opp_ids == sorted(f"datagolf:opp:202:{t}" for t in expected_types)

    for mtype in expected_types:
        pga_m = session.markets[f"datagolf:pga:101:{mtype}"]
        opp_m = session.markets[f"datagolf:opp:202:{mtype}"]
        assert session.outcomes[(pga_m.id, "dg_1")].name == "Scottie Scheffler"
        assert session.outcomes[(opp_m.id, "dg_2")].name == "Chris Gotterup"
        assert pga_m.market_metadata["datagolf_event_id"] == "101"
        assert opp_m.market_metadata["datagolf_event_id"] == "202"
        assert pga_m.market_metadata["leaderboard"][0]["name"] == "Scottie Scheffler"
        assert opp_m.market_metadata["leaderboard"][0]["name"] == "Chris Gotterup"

    assert live["live_events"] == 2
    assert live["inplay_owned"] == {"pga": ["101"], "opp": ["202"]}


@pytest.mark.parametrize("reverse_schedule", [False, True])
def test_prefix_qualifier_name_without_id_matches_exact_opp_event_in_both_orders(
    monkeypatch, reverse_schedule
):
    """Checker #16766 regression 1: ``Aster Cup`` vs ``Aster Cup - Coast``."""
    _freeze_clock(monkeypatch)
    ev101 = _event("101", "Aster Cup")
    ev202 = _event("202", "Aster Cup - Coast")
    schedule = [ev202, ev101] if reverse_schedule else [ev101, ev202]

    pga_players = [_full_player(10, "Primary Player", 0.20)]
    opp_players = [_full_player(20, "Coast Player", 0.12)]

    service = _StrictOppService(
        schedules={"pga": schedule},
        pre_players={"pga": pga_players, "opp": opp_players},
        pre_infos={
            "pga": {"event_name": "Aster Cup"},
            "opp": {"event_name": "Aster Cup - Coast"},
        },
        in_play_players={"pga": pga_players, "opp": opp_players},
        in_play_infos={
            "pga": {"event_name": "Aster Cup", "current_round": 2},
            "opp": {"event_name": "Aster Cup - Coast", "current_round": 2},
        },
    )
    session = _TwoWeekSession()
    _run_both_polls(monkeypatch, service, session)

    assert "opp" not in service.schedule_calls
    opp_ids = sorted(k for k in session.markets if k.startswith("datagolf:opp:"))
    assert opp_ids == sorted(f"datagolf:opp:202:{t}" for t, _ in datagolf.MARKET_TYPES)
    assert not any(k.startswith("datagolf:opp:101:") for k in session.markets)
    for mtype, _ in datagolf.MARKET_TYPES:
        opp_m = session.markets[f"datagolf:opp:202:{mtype}"]
        assert session.outcomes[(opp_m.id, "dg_20")].current_probability is not None
        assert opp_m.market_metadata["leaderboard"][0]["name"] == "Coast Player"


def test_missing_opp_event_never_falls_back_to_primary_pga_event(monkeypatch):
    """Checker #16766 regression 1b: omitting ``202`` must refuse all ``opp`` writes."""
    _freeze_clock(monkeypatch)
    ev101 = _event("101", "Aster Cup")
    pga_players = [_full_player(10, "Primary Player", 0.20)]
    opp_players = [_full_player(20, "Coast Player", 0.12)]

    service = _StrictOppService(
        schedules={"pga": [ev101]},
        pre_players={"pga": pga_players, "opp": opp_players},
        pre_infos={
            "pga": {"event_id": "101", "event_name": "Aster Cup"},
            "opp": {"event_name": "Aster Cup - Coast"},
        },
        in_play_players={"pga": pga_players, "opp": opp_players},
        in_play_infos={
            "pga": {"event_id": "101", "event_name": "Aster Cup", "current_round": 2},
            "opp": {"event_name": "Aster Cup - Coast", "current_round": 2},
        },
    )
    session = _TwoWeekSession()
    hourly, live = _run_both_polls(monkeypatch, service, session)

    assert "opp" not in service.schedule_calls
    assert not any(k.startswith("datagolf:opp:") for k in session.markets)
    assert hourly["opp_schedule_unmatched"] == 1
    assert "opp" not in live["inplay_owned"]
    # Primary PGA event still works cleanly.
    assert sorted(k for k in session.markets if k.startswith("datagolf:pga:")) == sorted(
        f"datagolf:pga:101:{t}" for t, _ in datagolf.MARKET_TYPES
    )


def test_opp_with_missing_id_and_name_refuses_to_pick_first_pga_event(monkeypatch):
    _freeze_clock(monkeypatch)
    ev101 = _event("101", "Arnold Palmer Invitational")
    service = _StrictOppService(
        schedules={"pga": [ev101]},
        pre_players={"opp": [_full_player(2, "Chris Gotterup", 0.09)]},
        pre_infos={"opp": {}},
        in_play_players={"opp": [_full_player(2, "Chris Gotterup", 0.09)]},
        in_play_infos={"opp": {}},
    )
    session = _TwoWeekSession()
    hourly, live = _run_both_polls(monkeypatch, service, session)

    assert "opp" not in service.schedule_calls
    assert not any(k.startswith("datagolf:opp:") for k in session.markets)
    assert hourly["opp_schedule_unmatched"] == 1
    assert "opp" not in live["inplay_owned"]


def test_double_internal_space_on_live_opp_name_writes_all_five_prices(monkeypatch):
    """Checker #16766 regression 2: ``Puerto Rico  Open`` matches ``Puerto Rico Open``."""
    _freeze_clock(monkeypatch)
    ev101 = _event("101", "Arnold Palmer Invitational")
    ev202 = _event("202", "Puerto Rico Open")
    opp_pre = [_full_player(2, "Chris Gotterup", 0.08)]
    opp_live = [_full_player(2, "Chris Gotterup", 0.14)]

    service = _StrictOppService(
        schedules={"pga": [ev101, ev202]},
        pre_players={"opp": opp_pre},
        pre_infos={"opp": {"event_id": "202", "event_name": "Puerto Rico Open"}},
        in_play_players={"opp": opp_live},
        in_play_infos={"opp": {"event_id": "202", "event_name": "Puerto Rico  Open", "current_round": 2}},
    )
    session = _TwoWeekSession()
    _run_both_polls(monkeypatch, service, session)

    assert "opp" not in service.schedule_calls
    for mtype, _ in datagolf.MARKET_TYPES:
        opp_m = session.markets[f"datagolf:opp:202:{mtype}"]
        expected = datagolf._get_prob(opp_live[0], mtype)
        assert session.outcomes[(opp_m.id, "dg_2")].current_probability == pytest.approx(expected)


def test_quiet_week_live_poll_skips_schedule_when_no_active_opp_and_scopes_completion(monkeypatch):
    _freeze_clock(monkeypatch)
    # 1) No active opp markets -> zero schedule calls for opp (and zero 400s).
    quiet_service = _StrictOppService(schedules={"pga": []})
    quiet_session = _TwoWeekSession()
    _run_both_polls(monkeypatch, quiet_service, quiet_session, live_only=True)
    assert "opp" not in quiet_service.schedule_calls
    assert quiet_service.schedule_calls == ["pga"]

    # 2) Completed opp event 202 resolves ONLY datagolf:opp:202:*; PGA 202/101 stay open.
    completed_202 = _event("202", "Puerto Rico Open", start_offset_days=-6, status="completed")
    session = _TwoWeekSession()
    for tour, eid, name in (("pga", "101", "Players"), ("pga", "202", "Collision"), ("opp", "202", "Puerto Rico Open")):
        m = FuturesMarket(
            source="datagolf",
            external_id=datagolf._external_id(tour, eid, "win"),
            name=f"{name} - Winner",
            status="open",
            commence_time=FIXED_NOW - timedelta(days=6),
            resolution_date=FIXED_NOW - timedelta(days=3),
        )
        session.add(m)

    resolve_service = _StrictOppService(schedules={"pga": [completed_202]})
    monkeypatch.setattr(datagolf, "POLL_TOURS", ["opp"])
    redis = _FakeRedis()

    class _Ctx:
        async def __aenter__(self):
            return session

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(datagolf, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(task_base, "get_task_session", lambda: _Ctx())
    monkeypatch.setattr(datagolf_api, "DataGolfAPIService", lambda *a, **kw: resolve_service)
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **kw: redis)

    stats = asyncio.run(datagolf._poll_datagolf_live())
    assert resolve_service.schedule_calls == ["pga"]
    assert session.markets["datagolf:opp:202:win"].status == "resolved"
    assert session.markets["datagolf:pga:101:win"].status == "open"
    assert session.markets["datagolf:pga:202:win"].status == "open"
    assert stats["markets_resolved"] == 1
