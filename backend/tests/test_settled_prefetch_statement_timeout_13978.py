"""Tests for worker-session statement_timeout arming in ``_start_settled_event_prefetch`` (#13978)."""

from __future__ import annotations

import asyncio
import datetime as dt
import itertools
import re
import time
from types import SimpleNamespace

import pytest

from app.routes import events as events_route
from app.utils import unified_game_read as ugr_utils


_TIMEOUT_SQL_RE = re.compile(r"^\s*SET LOCAL statement_timeout = (\d+)\s*$")


def _settled_event(event_id: int = 99001) -> SimpleNamespace:
    return SimpleNamespace(
        id=event_id,
        status="completed",
        commence_time=dt.datetime(2026, 11, 29, 18, 0, tzinfo=dt.timezone.utc),
        home_team_id=1,
        away_team_id=2,
        home_score=110,
        away_score=102,
        score_data=None,
        opening_home_probability=0.58,
        opening_away_probability=0.42,
        commence_time_source=None,
        period="Final",
        event_tags=["nba"],
        sport=SimpleNamespace(key="basketball_nba"),
    )


class _RecordingAsyncSession:
    """Drop-in replacement for ``AsyncSession`` that records SQL executed by worker branches."""

    def __init__(
        self,
        session_id: int,
        events_log: list[tuple[int, str, str | int]],
        active_sessions: dict[int, _RecordingAsyncSession],
        *,
        bind=None,
        expire_on_commit: bool = False,
    ) -> None:
        self.session_id = session_id
        self.bind = bind
        self.expire_on_commit = expire_on_commit
        self._events_log = events_log
        self._active_sessions = active_sessions
        self.timeout_ms_history: list[int] = []

    async def __aenter__(self) -> _RecordingAsyncSession:
        self._active_sessions[self.session_id] = self
        return self

    async def __aexit__(self, exc_type, exc, tb) -> bool:
        self._active_sessions.pop(self.session_id, None)
        return False

    async def execute(self, statement, *args, **kwargs):
        sql = str(statement)
        match = _TIMEOUT_SQL_RE.match(sql)
        if match:
            ms = int(match.group(1))
            self.timeout_ms_history.append(ms)
            self._events_log.append((self.session_id, "set_timeout", ms))
        else:
            self._events_log.append((self.session_id, "sql", sql))
        return None


def _install_worker_recorder(monkeypatch, *, pool_size: int, checkedout: int = 0):
    """Patch ``AsyncSession``, pool introspection, and the two settled read helpers."""
    events_log: list[tuple[int, str, str | int]] = []
    created_sessions: list[_RecordingAsyncSession] = []
    active_sessions: dict[int, _RecordingAsyncSession] = {}
    counter = itertools.count(1)

    def _make_session(*, bind=None, expire_on_commit: bool = False):
        sess = _RecordingAsyncSession(
            next(counter),
            events_log,
            active_sessions,
            bind=bind,
            expire_on_commit=expire_on_commit,
        )
        created_sessions.append(sess)
        return sess

    async def _fake_settled_prematch(session, snaps, **kwargs):
        sid = getattr(session, "session_id", -1)
        assert sid in active_sessions, "query ran outside an open worker AsyncSession"
        events_log.append((sid, "query", "prematch"))
        return {int(s.id): {"home": 0.58} for s in snaps}

    async def _fake_read_projections(session, snaps, loaded_sport_key_fn, **kwargs):
        sid = getattr(session, "session_id", -1)
        assert sid in active_sessions, "query ran outside an open worker AsyncSession"
        events_log.append((sid, "query", "proj"))
        return {int(s.id): {"projected": True} for s in snaps}

    monkeypatch.setattr(events_route, "AsyncSession", _make_session)
    monkeypatch.setattr(events_route, "settled_prematch_odds_by_event", _fake_settled_prematch)
    monkeypatch.setattr(events_route, "read_pregame_projections", _fake_read_projections)
    monkeypatch.setattr(events_route, "_SEARCH_STATEMENT_TIMEOUT_MS", 0)
    monkeypatch.setattr(events_route, "_SEARCH_DEADLINE_MS", 9500)

    fake_engine = SimpleNamespace(
        pool=SimpleNamespace(
            size=lambda: pool_size,
            checkedout=lambda: checkedout,
        )
    )
    return fake_engine, events_log, created_sessions


def test_split_settled_prefetch_arms_statement_timeout_on_both_worker_sessions(monkeypatch):
    """When pool headroom permits two worker sessions, each arms ``SET LOCAL statement_timeout``
    from the request deadline before issuing its query."""
    async def _run():
        fake_engine, events_log, sessions = _install_worker_recorder(
            monkeypatch, pool_size=6, checkedout=1
        )
        assert ugr_utils.parallel_pool_headroom_ok(fake_engine, needed=2, reserve=3)
        deadline = time.monotonic() + 3.5
        parallel_stage_ms: dict[str, int] = {}

        state = events_route._start_settled_event_prefetch(
            async_engine=fake_engine,
            ev_list=[_settled_event(99001)],
            folded_card_map={},
            same_orient_ids_by_ev={},
            deadline=deadline,
            parallel_stage_ms=parallel_stage_ms,
        )
        assert state["prematch_task"] is not None
        assert state["proj_task"] is not None
        assert "combined_task" not in state

        pm_out, pr_out = await asyncio.gather(state["prematch_task"], state["proj_task"])
        assert pm_out == {99001: {"home": 0.58}}
        assert pr_out == {99001: {"projected": True}}
        assert len(sessions) == 2

        by_sid: dict[int, list[tuple[str, str | int]]] = {s.session_id: [] for s in sessions}
        for sid, kind, val in events_log:
            by_sid[sid].append((kind, val))

        seen_queries: set[str] = set()
        for sid, seq in by_sid.items():
            assert len(seq) == 2, f"expected timeout then query for session {sid}, got {seq}"
            (k0, v0), (k1, v1) = seq
            assert k0 == "set_timeout" and isinstance(v0, int)
            assert events_route._SEARCH_MIN_STAGE_TIMEOUT_MS <= v0 <= 3600
            assert k1 == "query" and v1 in {"prematch", "proj"}
            seen_queries.add(str(v1))
        assert seen_queries == {"prematch", "proj"}

    asyncio.run(_run())


def test_combined_settled_prefetch_rearms_statement_timeout_before_each_query(monkeypatch):
    """When headroom only permits one worker session, it arms ``SET LOCAL statement_timeout``
    before ``prematch`` and re-arms it before ``read_pregame_projections``."""
    async def _run():
        fake_engine, events_log, sessions = _install_worker_recorder(
            monkeypatch, pool_size=5, checkedout=1
        )
        assert not ugr_utils.parallel_pool_headroom_ok(fake_engine, needed=2, reserve=3)
        assert ugr_utils.parallel_pool_headroom_ok(fake_engine, needed=1, reserve=3)
        deadline = time.monotonic() + 3.5
        parallel_stage_ms: dict[str, int] = {}

        state = events_route._start_settled_event_prefetch(
            async_engine=fake_engine,
            ev_list=[_settled_event(99002)],
            folded_card_map={},
            same_orient_ids_by_ev={},
            deadline=deadline,
            parallel_stage_ms=parallel_stage_ms,
        )
        assert state["prematch_task"] is None
        assert state["proj_task"] is None
        assert state.get("combined_task") is not None

        pm_out, pr_out = await state["combined_task"]
        assert pm_out == {99002: {"home": 0.58}}
        assert pr_out == {99002: {"projected": True}}
        assert len(sessions) == 1

        sid = sessions[0].session_id
        assert [row[:2] for row in events_log] == [
            (sid, "set_timeout"),
            (sid, "query"),
            (sid, "set_timeout"),
            (sid, "query"),
        ]
        assert events_log[1][2] == "prematch"
        assert events_log[3][2] == "proj"
        for ms in (events_log[0][2], events_log[2][2]):
            assert isinstance(ms, int)
            assert events_route._SEARCH_MIN_STAGE_TIMEOUT_MS <= ms <= 3600

    asyncio.run(_run())


@pytest.mark.parametrize("remaining_s,expected_lo,expected_hi", [
    (3.2, 2400, 3250),
    (0.4, events_route._SEARCH_MIN_STAGE_TIMEOUT_MS, events_route._SEARCH_MIN_STAGE_TIMEOUT_MS),
])
def test_settled_prefetch_worker_timeout_tracks_deadline_and_floor(
    monkeypatch, remaining_s: float, expected_lo: int, expected_hi: int
):
    """Worker timeout binds to residual deadline rather than a static default, floored at ``_SEARCH_MIN_STAGE_TIMEOUT_MS``."""
    async def _run():
        fake_engine, _events_log, sessions = _install_worker_recorder(
            monkeypatch, pool_size=6, checkedout=1
        )
        state = events_route._start_settled_event_prefetch(
            async_engine=fake_engine,
            ev_list=[_settled_event(99003)],
            folded_card_map={},
            same_orient_ids_by_ev={},
            deadline=time.monotonic() + remaining_s,
            parallel_stage_ms={},
        )
        await asyncio.gather(state["prematch_task"], state["proj_task"])
        assert len(sessions) == 2
        for sess in sessions:
            assert len(sess.timeout_ms_history) == 1
            applied = sess.timeout_ms_history[0]
            assert expected_lo <= applied <= expected_hi

    asyncio.run(_run())
