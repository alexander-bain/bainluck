"""Unit tests for #14183 A9 saved-cursor paged PK unbank walk."""
from __future__ import annotations

import inspect
import logging
from datetime import datetime, timezone
from types import SimpleNamespace

import app.tasks as tasks_mod


def test_load_unbank_cursor_handles_missing_valid_negative_corrupt_and_error(monkeypatch):
    import app.tasks.redis_state as redis_state_mod

    store: dict[str, object] = {}
    client_kwargs: list[dict] = []

    class _FakeRedis:
        def get(self, key):
            val = store.get(key)
            if isinstance(val, Exception):
                raise val
            return val

    def _fake_get_redis(**kw):
        client_kwargs.append(kw)
        return _FakeRedis()

    monkeypatch.setattr(redis_state_mod, "get_redis_client", _fake_get_redis)

    assert tasks_mod._load_unbank_cursor() == 0
    assert client_kwargs[-1] == {"fast_fail": True}

    store[tasks_mod.MOVEMENT_UNBANK_CURSOR_KEY] = b"42"
    assert tasks_mod._load_unbank_cursor() == 42

    store[tasks_mod.MOVEMENT_UNBANK_CURSOR_KEY] = "108"
    assert tasks_mod._load_unbank_cursor() == 108

    store[tasks_mod.MOVEMENT_UNBANK_CURSOR_KEY] = "-5"
    assert tasks_mod._load_unbank_cursor() == 0

    store[tasks_mod.MOVEMENT_UNBANK_CURSOR_KEY] = "abc"
    assert tasks_mod._load_unbank_cursor() == 0

    store[tasks_mod.MOVEMENT_UNBANK_CURSOR_KEY] = RuntimeError("redis down")
    assert tasks_mod._load_unbank_cursor() == 0


def test_save_unbank_cursor_writes_ttl_and_fails_open(monkeypatch):
    import app.tasks.redis_state as redis_state_mod

    calls: list[tuple[str, str, int | None]] = []
    client_kwargs: list[dict] = []

    class _FakeRedis:
        def set(self, key, value, ex=None):
            calls.append((key, value, ex))

    def _fake_get_redis(**kw):
        client_kwargs.append(kw)
        return _FakeRedis()

    monkeypatch.setattr(redis_state_mod, "get_redis_client", _fake_get_redis)
    assert tasks_mod._save_unbank_cursor(250) is True
    assert client_kwargs[-1] == {"fast_fail": True}
    assert calls == [(tasks_mod.MOVEMENT_UNBANK_CURSOR_KEY, "250", 86400 * 7)]

    calls.clear()
    assert tasks_mod._save_unbank_cursor(-10) is True
    assert calls == [(tasks_mod.MOVEMENT_UNBANK_CURSOR_KEY, "0", 86400 * 7)]

    class _BrokenRedis:
        def set(self, key, value, ex=None):
            raise RuntimeError("redis write error")

    monkeypatch.setattr(redis_state_mod, "get_redis_client", lambda **kw: _BrokenRedis())
    assert tasks_mod._save_unbank_cursor(250) is False


class _QueryCanceledError(Exception):
    pass


def test_a9_cursor_walk_commits_per_page_stops_at_deadline_and_keeps_progress_on_timeout(
    monkeypatch, caplog
):
    import app.tasks.base as base_mod
    import app.tasks.futures_movers_warm as warm_mod
    import app.tasks.redis_state as redis_state_mod

    class _PagedSession:
        def __init__(self, *, pages: list[list[int] | Exception]):
            self.pages = list(pages)
            self.events: list[str] = []
            self.a9_cursors: list[int] = []
            self.a8_committed = False

        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            bound = dict(params or {})
            if sql.startswith("SELECT set_config("):
                return SimpleNamespace(rowcount=0, scalars=lambda: SimpleNamespace(all=lambda: []), scalar_one=lambda: 0)
            if sql.startswith("SELECT current_setting("):
                return SimpleNamespace(scalar_one=lambda: "30min")
            if "transaction_timestamp()" in sql:
                return SimpleNamespace(scalar_one=lambda: datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc))
            if sql.startswith("/* movement prepare:"):
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
            if "WHERE id > :unbank_cursor" in sql:
                self.a9_cursors.append(bound["unbank_cursor"])
                nxt = self.pages.pop(0)
                if isinstance(nxt, Exception):
                    self.events.append("A9-PAGE-ERR")
                    raise nxt
                self.events.append(f"A9-PAGE:{bound['unbank_cursor']}->{nxt[1]}")
                return SimpleNamespace(
                    rowcount=nxt[2],
                    scalars=lambda stats=nxt: SimpleNamespace(all=lambda: stats),
                    all=lambda: [],
                )
            self.events.append("OTHER")
            return SimpleNamespace(rowcount=1, scalars=lambda: SimpleNamespace(all=lambda: []), all=lambda: [])

        async def commit(self):
            self.events.append("COMMIT")

        async def rollback(self):
            self.events.append("ROLLBACK")

    def _run_case(session, *, clock_fn):
        class _Ctx:
            async def __aenter__(self):
                return session

            async def __aexit__(self, *exc):
                return False

        saved: list[int] = []
        monkeypatch.setattr(base_mod, "get_task_session", lambda: _Ctx())
        async def _warm(_session):
            return {"terminal": "complete"}
        monkeypatch.setattr(warm_mod, "warm_futures_movers", _warm)
        for fn in (
            "touch_worker_liveness",
            "record_task_started",
            "record_task_label",
            "record_task_success",
            "record_task_incomplete",
            "record_task_failure",
        ):
            monkeypatch.setattr(redis_state_mod, fn, lambda *a, **k: None)
        monkeypatch.setattr(tasks_mod, "MOVEMENT_UNBANK_PAGE_SIZE", 2)
        monkeypatch.setattr(tasks_mod, "MOVEMENT_UNBANK_BATCH", 10)
        monkeypatch.setattr(tasks_mod, "_load_unbank_cursor", lambda: 100)
        monkeypatch.setattr(tasks_mod, "_save_unbank_cursor", lambda c: (saved.append(c), True)[1])
        monkeypatch.setattr(tasks_mod, "_movement_run_clock", clock_fn)
        return tasks_mod.update_max_movement.run(heavy=False), saved

    # Case 1: Tail deadline reached cleanly after page 1 commits -> complete, no defer
    sess1 = _PagedSession(pages=[[2, 120, 1], [2, 140, 1]])

    def _clock_after_page1():
        return (
            float(tasks_mod.MOVEMENT_TAIL_DEADLINE_SECONDS - 1)
            if any(ev.startswith("A9-PAGE:") for ev in sess1.events)
            else 0.0
        )

    caplog.set_level(logging.INFO, logger=tasks_mod.logger.name)
    caplog.clear()
    res1, saved1 = _run_case(sess1, clock_fn=_clock_after_page1)
    assert res1["terminal"] == "complete", res1
    assert res1["dated_basis_unbanked"] == 1
    assert sess1.a9_cursors == [100]
    assert saved1 == [120]
    assert "ROLLBACK" not in sess1.events
    walk_logs = [r.message for r in caplog.records if "A9 unbank walk" in r.message]
    assert len(walk_logs) == 1
    assert "pages=1 ids=2 cleared=1 cursor=100->120 wrapped=False" in walk_logs[0]

    # Case 2: Page 2 hits statement_timeout -> page 1 commit & cursor remain saved, A9 deferred
    sess2 = _PagedSession(pages=[[2, 120, 2], _QueryCanceledError("statement timeout")])
    caplog.clear()
    res2, saved2 = _run_case(sess2, clock_fn=lambda: 0.0)
    assert res2["terminal"] == "partial", res2
    assert res2["dated_basis_unbanked"] == 2
    assert sess2.a9_cursors == [100, 120]
    assert saved2 == [120]
    p1_commit = sess2.events.index("COMMIT", sess2.events.index("A9-PAGE:100->120"))
    p2_err = sess2.events.index("A9-PAGE-ERR")
    assert p1_commit < p2_err
    assert sess2.events[p2_err + 1] == "ROLLBACK"


def test_a9_shrinks_cancelled_page_500_125_30_and_keeps_walking(monkeypatch, caplog):
    import app.tasks.base as base_mod
    import app.tasks.futures_movers_warm as warm_mod
    import app.tasks.redis_state as redis_state_mod

    page_sizes_tried: list[int] = []
    outcomes_iter = iter([
        _QueryCanceledError("canceling statement due to statement timeout (500)"),
        _QueryCanceledError("canceling statement due to statement timeout (125)"),
        [30, 1030, 4],
        [10, 1040, 2],
    ])
    events: list[str] = []

    class _ShrinkSession:
        async def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            bound = dict(params or {})
            if sql.startswith("SELECT set_config("):
                return SimpleNamespace(rowcount=0, scalars=lambda: SimpleNamespace(all=lambda: []), scalar_one=lambda: 0)
            if sql.startswith("SELECT current_setting("):
                return SimpleNamespace(scalar_one=lambda: "30min")
            if "transaction_timestamp()" in sql:
                return SimpleNamespace(scalar_one=lambda: datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc))
            if sql.startswith("/* movement prepare:"):
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
            if "WHERE id > :unbank_cursor" in sql:
                page_sizes_tried.append(bound["unbank_page_size"])
                nxt = next(outcomes_iter)
                if isinstance(nxt, Exception):
                    events.append(f"ERR:{bound['unbank_page_size']}")
                    raise nxt
                events.append(f"OK:{bound['unbank_page_size']}")
                return SimpleNamespace(
                    rowcount=nxt[2],
                    scalars=lambda stats=nxt: SimpleNamespace(all=lambda: stats),
                    all=lambda: [],
                )
            return SimpleNamespace(rowcount=1, scalars=lambda: SimpleNamespace(all=lambda: []), all=lambda: [])

        async def commit(self):
            events.append("COMMIT")

        async def rollback(self):
            events.append("ROLLBACK")

    class _Ctx:
        async def __aenter__(self):
            return _ShrinkSession()

        async def __aexit__(self, *exc):
            return False

    saved: list[int] = []
    monkeypatch.setattr(base_mod, "get_task_session", lambda: _Ctx())

    async def _warm(_session):
        return {"terminal": "complete"}

    monkeypatch.setattr(warm_mod, "warm_futures_movers", _warm)
    for fn in (
        "touch_worker_liveness",
        "record_task_started",
        "record_task_label",
        "record_task_success",
        "record_task_incomplete",
        "record_task_failure",
    ):
        monkeypatch.setattr(redis_state_mod, fn, lambda *a, **k: None)
    monkeypatch.setattr(tasks_mod, "MOVEMENT_UNBANK_PAGE_SIZE", 500)
    monkeypatch.setattr(tasks_mod, "MOVEMENT_UNBANK_BATCH", 500)
    monkeypatch.setattr(tasks_mod, "_load_unbank_cursor", lambda: 1000)
    monkeypatch.setattr(tasks_mod, "_save_unbank_cursor", lambda c: (saved.append(c), True)[1])
    monkeypatch.setattr(tasks_mod, "_movement_run_clock", lambda: 0.0)

    caplog.set_level(logging.INFO, logger=tasks_mod.logger.name)
    caplog.clear()
    result = tasks_mod.update_max_movement.run(heavy=False)

    assert result["terminal"] == "complete", result
    assert "A9" not in result["retire_deferred"], result
    assert result["dated_basis_unbanked"] == 6, result
    assert page_sizes_tried == [500, 125, 30, 496]
    assert saved == [0]
    walk_logs = [r.message for r in caplog.records if "A9 unbank walk" in r.message]
    assert len(walk_logs) == 1
    assert "pages=2 ids=40 cleared=6 cursor=1000->0 wrapped=True" in walk_logs[0]


def test_a9_sql_uses_cursor_walk_and_preserves_datagolf_exclusion():
    src = inspect.getsource(tasks_mod.update_max_movement)
    assert "WHERE id > :unbank_cursor" in src
    assert "ORDER BY id ASC" in src
    assert "LIMIT :unbank_page_size" in src
    assert "len(raw_stats) != 3" not in src
    assert "fm_cand.id % :unbank_slices" not in src
    assert "AND fm_cand.source IS DISTINCT FROM 'datagolf'" in src


def test_a9_page_cap_is_2000_and_fast_walk_runs_past_100_pages_until_deadline(
    monkeypatch, caplog
):
    import app.tasks.base as base_mod
    import app.tasks.futures_movers_warm as warm_mod
    import app.tasks.redis_state as redis_state_mod

    assert tasks_mod.MOVEMENT_UNBANK_MAX_PAGES == 2_000

    pages_walked = 0
    cursor_pos = 1_000
    events: list[str] = []

    class _FastWalkSession:
        async def execute(self, stmt, params=None):
            nonlocal pages_walked, cursor_pos
            sql = " ".join(str(stmt).split())
            bound = dict(params or {})
            if sql.startswith("SELECT set_config("):
                return SimpleNamespace(
                    rowcount=0,
                    scalars=lambda: SimpleNamespace(all=lambda: []),
                    scalar_one=lambda: 0,
                )
            if sql.startswith("SELECT current_setting("):
                return SimpleNamespace(scalar_one=lambda: "30min")
            if "transaction_timestamp()" in sql:
                return SimpleNamespace(
                    scalar_one=lambda: datetime(2026, 10, 15, 18, 0, tzinfo=timezone.utc)
                )
            if sql.startswith("/* movement prepare:"):
                return SimpleNamespace(scalars=lambda: SimpleNamespace(all=lambda: []))
            if "WHERE id > :unbank_cursor" in sql:
                pages_walked += 1
                page_size = bound["unbank_page_size"]
                cursor_pos = bound["unbank_cursor"] + page_size
                stats = [page_size, cursor_pos, 0]
                return SimpleNamespace(
                    rowcount=0,
                    scalars=lambda s=stats: SimpleNamespace(all=lambda: s),
                    all=lambda: [],
                )
            return SimpleNamespace(
                rowcount=1,
                scalars=lambda: SimpleNamespace(all=lambda: []),
                all=lambda: [],
            )

        async def commit(self):
            events.append("COMMIT")

        async def rollback(self):
            events.append("ROLLBACK")

    class _Ctx:
        async def __aenter__(self):
            return _FastWalkSession()

        async def __aexit__(self, *exc):
            return False

    saved: list[int] = []
    monkeypatch.setattr(base_mod, "get_task_session", lambda: _Ctx())

    async def _warm(_session):
        return {"terminal": "complete"}

    monkeypatch.setattr(warm_mod, "warm_futures_movers", _warm)
    for fn in (
        "touch_worker_liveness",
        "record_task_started",
        "record_task_label",
        "record_task_success",
        "record_task_incomplete",
        "record_task_failure",
    ):
        monkeypatch.setattr(redis_state_mod, fn, lambda *a, **k: None)
    monkeypatch.setattr(tasks_mod, "_load_unbank_cursor", lambda: 1_000)
    monkeypatch.setattr(
        tasks_mod, "_save_unbank_cursor", lambda c: (saved.append(c), True)[1]
    )

    # Run 120 fast pages (~0.012s/page), then enter the <3s headroom window.
    def _fast_clock():
        if pages_walked < 120:
            return pages_walked * 0.012
        return float(tasks_mod.MOVEMENT_TAIL_DEADLINE_SECONDS - 2)

    monkeypatch.setattr(tasks_mod, "_movement_run_clock", _fast_clock)

    caplog.set_level(logging.INFO, logger=tasks_mod.logger.name)
    caplog.clear()
    result = tasks_mod.update_max_movement.run(heavy=False)

    assert result["terminal"] == "complete", result
    assert "A9" not in result["retire_deferred"], result
    assert pages_walked == 120
    expected_cursor = 1_000 + 120 * tasks_mod.MOVEMENT_UNBANK_PAGE_SIZE
    assert saved == [expected_cursor]
    assert "ROLLBACK" not in events
    walk_logs = [r.message for r in caplog.records if "A9 unbank walk" in r.message]
    assert len(walk_logs) == 1
    assert f"pages=120 ids=60000 cleared=0 cursor=1000->{expected_cursor} wrapped=False" in walk_logs[0]
