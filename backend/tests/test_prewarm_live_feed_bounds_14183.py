"""Regression tests for #14183 entry 5: bounded DB queries & pass wall in prewarm_live_feed_shapes."""

import asyncio
import importlib
import json
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.tasks import _LIVE_PREWARM_HARD_LIMIT_S, _LIVE_PREWARM_SOFT_LIMIT_S
from app.utils import feed_cache as fc
from app.utils import roundup_containers as rc_mod

pcp = importlib.import_module("app.tasks.precompute_category_pages")


def test_outer_wall_cap_sits_strictly_below_celery_soft_limit() -> None:
    """Pass budget + grace must stay strictly below Celery's soft_time_limit (#14183)."""
    outer_cap = fc.FEED_LIVE_REPUBLISH_BUDGET_S + pcp._LIVE_PREWARM_PASS_WALL_GRACE_S
    assert outer_cap < _LIVE_PREWARM_SOFT_LIMIT_S < _LIVE_PREWARM_HARD_LIMIT_S
    assert _LIVE_PREWARM_HARD_LIMIT_S < fc.FEED_LIVE_REPUBLISH_PERIOD_S


@pytest.mark.asyncio
async def test_prewarm_feed_shape_arms_statement_timeout_when_accepted() -> None:
    """_prewarm_feed_shape forwards statement_timeout_ms to get_task_session when accepted."""
    captured_timeouts: list[int | None] = []

    @asynccontextmanager
    async def _kwarg_session(*, statement_timeout_ms=None):
        captured_timeouts.append(statement_timeout_ms)
        yield MagicMock()

    @asynccontextmanager
    async def _varkwarg_session(**kwargs):
        captured_timeouts.append(kwargs.get("statement_timeout_ms"))
        yield MagicMock()

    @asynccontextmanager
    async def _zero_arg_session():
        captured_timeouts.append(-1)
        yield MagicMock()

    async def _fake_get_feed(**kwargs):
        kwargs["request"].scope[fc.FEED_PREWARM_KEY_SCOPE_KEY] = "bainluck:feed:discover:10"
        return {
            "build_quality": "complete",
            "items": [{"id": 1}],
            "cache": {"status": "miss", "ttl_seconds": 60},
        }

    shape = dict(pcp.FEED_PREWARM_SHAPES[0])
    rc = MagicMock()
    rc.hset = MagicMock()
    rc.expire = MagicMock()
    rc.setex = MagicMock()
    rc.pipeline = MagicMock(side_effect=AttributeError("no pipeline"))

    with patch("app.routes.feed.get_feed", _fake_get_feed):
        with patch("app.tasks.base.get_task_session", _kwarg_session):
            res1 = await pcp._prewarm_feed_shape(shape, rc, deadline_s=12.4)
        with patch("app.tasks.base.get_task_session", _varkwarg_session):
            res2 = await pcp._prewarm_feed_shape(shape, rc, deadline_s=0.2)
        with patch("app.tasks.base.get_task_session", _zero_arg_session):
            res3 = await pcp._prewarm_feed_shape(shape, rc, deadline_s=9.0)

    assert res1["outcome"] == "ok"
    assert res2["outcome"] == "ok"
    assert res3["outcome"] == "ok"
    assert captured_timeouts == [12400, 1000, -1]


@pytest.mark.asyncio
async def test_standing_roundups_live_wall_budget_stops_second_wave(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When >3 standing slugs run under live wall budget, late waves skip cleanly instead of doubling wall."""
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")

    fake_producers = {
        f"standing-{i}": SimpleNamespace(
            slug=f"standing-{i}",
            enabled=None,
            valid_from=None,
            valid_until=None,
            rule={"cache": "short"},
        )
        for i in range(5)
    }
    monkeypatch.setattr(rc_mod, "ROUNDUP_PRODUCERS", fake_producers)

    kv: dict[str, tuple[str, int]] = {}
    hashes: dict[str, dict[str, str]] = {
        rc_mod.STANDING_LIVE_SLUGS_KEY: {slug: "1" for slug in fake_producers},
    }

    fake_rc = MagicMock()
    fake_rc.hgetall = lambda k: dict(hashes.get(k, {}))
    fake_rc.exists = lambda k: 1 if k in kv else 0
    fake_rc.setex = lambda k, ttl, val: kv.__setitem__(k, (val, ttl)) or True
    fake_rc.get = lambda k: kv[k][0] if k in kv else None
    fake_rc.hset = lambda k, f, v: hashes.setdefault(k, {}).__setitem__(f, v)
    fake_rc.hdel = lambda k, f: hashes.setdefault(k, {}).pop(f, None)
    fake_rc.expire = lambda _k, _ttl: True

    seen_sessions: list[tuple[str, int]] = []

    @asynccontextmanager
    async def _session(*, statement_timeout_ms=None):
        yield statement_timeout_ms

    async def _slow_eval(prod, db, *, force_refresh=False, outcome_meta=None):
        seen_sessions.append((prod.slug, int(db)))
        await asyncio.sleep(0.35)
        return {"type": "bundle"}, {
            "slug": prod.slug,
            "sections": [{"members": [{"type": "event", "card": {"status": "live"}}]}],
        }

    monkeypatch.setattr("app.tasks.base.get_task_session", _session)
    monkeypatch.setattr(rc_mod, "evaluate_roundup_producer", _slow_eval)

    res = await pcp._prewarm_live_standing_roundups(fake_rc, deadline_s=1.0)
    slug_outcomes = {s: info["outcome"] for s, info in res["slugs"].items()}

    # Wave 1 fits 3 concurrent producers (~0.35s); wave 2 has ~0.65s < 0.75s left -> skips.
    assert len(seen_sessions) == 3
    assert all(timeout <= 1000 for _, timeout in seen_sessions)
    assert list(slug_outcomes.values()).count("ok") == 3
    assert list(slug_outcomes.values()).count("skipped_no_time") == 2


@pytest.mark.asyncio
async def test_live_feed_shapes_outer_wall_cap_prevents_hang(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A stalled build or roundup hits the outer wall cap cleanly and writes pass_wall_capped."""
    kv: dict[str, tuple[str, int]] = {}
    hashes: dict[str, dict[str, str]] = {
        pcp.FEED_PREWARM_LIVE_SHAPES_KEY: {"discover": "1"},
    }
    splice_retried = False

    class _FakeRedis:
        def get(self, key: str):
            val = kv.get(key)
            return val[0] if val else None

        def setex(self, key: str, ttl: int, val: str):
            kv[key] = (val, ttl)
            return True

        def hgetall(self, key: str):
            return dict(hashes.get(key, {}))

        def exists(self, key: str):
            return 1 if key in kv else 0

        def hset(self, key: str, field: str, val: str):
            hashes.setdefault(key, {})[field] = val
            return 1

        def expire(self, key: str, ttl: int):
            return True

    fake_rc = _FakeRedis()

    async def _stalled_prewarm_shape(shape, rc, *, deadline_s=20.0):
        # Simulate a build that does not exit promptly (e.g. post-build work or slow cancel).
        pending_bases = pcp._PREWARM_PENDING_MACH_BASES_VAR.get()
        if pending_bases is not None and shape["label"] == "discover":
            pending_bases["discover"] = {"mach_base": {"items": []}, "force_retry": True}
        await asyncio.sleep(5.0)
        return {"outcome": "ok", "duration_s": 5.0}

    def _never_splice(*args, **kwargs):
        nonlocal splice_retried
        splice_retried = True
        return {"outcome": "ok"}

    monkeypatch.setattr(fc, "FEED_LIVE_REPUBLISH_BUDGET_S", 0.2)
    monkeypatch.setattr(fc, "FEED_PREWARM_MIN_VIABLE_BUILD_S", 0.05)
    monkeypatch.setattr(pcp, "_LIVE_PREWARM_PASS_WALL_GRACE_S", 0.1)
    monkeypatch.setattr(pcp, "_prewarm_feed_shape", _stalled_prewarm_shape)
    monkeypatch.setattr(pcp, "_publish_machinery_feed_from_prewarm_base", _never_splice)

    async def _idle_machinery(*args, **kwargs):
        return {"outcome": "idle", "warmed": 0}

    async def _idle_standing(*args, **kwargs):
        return {"outcome": "idle", "warmed": 0}

    monkeypatch.setattr(pcp, "_prewarm_live_machinery_roundups", _idle_machinery)
    monkeypatch.setattr(pcp, "_prewarm_live_standing_roundups", _idle_standing)

    with patch("app.tasks.redis_state.get_redis_client", lambda: fake_rc):
        published = await pcp._prewarm_live_feed_shapes()

    assert isinstance(published, int)
    assert published == 0
    assert splice_retried is False
    report = json.loads(kv[pcp.FEED_LIVE_PREWARM_STATUS_KEY][0])
    assert report.get("pass_wall_capped") is True
    assert report["shapes"]["discover"] == {
        "outcome": "timeout",
        "reason": "pass_wall_cap",
    }


def _make_live_prewarm_redis():
    kv: dict[str, tuple[str, int]] = {}
    hashes: dict[str, dict[str, str]] = {
        pcp.FEED_PREWARM_LIVE_SHAPES_KEY: {"discover": "1"},
    }

    class _FakeRedis:
        def get(self, key: str):
            val = kv.get(key)
            return val[0] if val else None

        def setex(self, key: str, ttl: int, val: str):
            kv[key] = (val, ttl)
            return True

        def hgetall(self, key: str):
            return dict(hashes.get(key, {}))

        def exists(self, key: str):
            return 1 if key in kv else 0

        def hset(self, key: str, field: str, val: str):
            hashes.setdefault(key, {})[field] = val
            return 1

        def expire(self, key: str, ttl: int):
            return True

    return _FakeRedis()


@pytest.mark.asyncio
async def test_live_feed_shapes_pass_clock_includes_redis_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Slow Redis discovery must count against the outer pass budget so total wall stays <24s."""
    clock = {"now": 100.0}
    shape_deadlines: list[float] = []
    outer_timeouts: list[float | None] = []
    orig_wait_for = asyncio.wait_for

    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(fc, "FEED_LIVE_REPUBLISH_BUDGET_S", 20.0)
    monkeypatch.setattr(fc, "FEED_PREWARM_MIN_VIABLE_BUILD_S", 1.0)
    monkeypatch.setattr(pcp, "_LIVE_PREWARM_PASS_WALL_GRACE_S", 1.5)

    def _slow_live_labels(rc):
        clock["now"] += 15.0
        return {"discover"}

    async def _fast_shape(shape, rc, *, deadline_s=20.0):
        shape_deadlines.append(deadline_s)
        return {"outcome": "ok", "duration_s": 0.1}

    async def _idle_roundup(*args, **kwargs):
        return {"outcome": "idle", "warmed": 0}

    async def _recording_wait_for(aw, *, timeout=None):
        outer_timeouts.append(timeout)
        return await orig_wait_for(aw, timeout=timeout)

    monkeypatch.setattr(pcp, "_live_prewarm_labels", _slow_live_labels)
    monkeypatch.setattr(pcp, "_absent_prewarm_labels", lambda rc, exclude=None: set())
    monkeypatch.setattr(pcp, "_prewarm_feed_shape", _fast_shape)
    monkeypatch.setattr(pcp, "_prewarm_live_machinery_roundups", _idle_roundup)
    monkeypatch.setattr(pcp, "_prewarm_live_standing_roundups", _idle_roundup)
    monkeypatch.setattr(asyncio, "wait_for", _recording_wait_for)

    with patch("app.tasks.redis_state.get_redis_client", _make_live_prewarm_redis):
        await pcp._prewarm_live_feed_shapes()

    assert outer_timeouts == [pytest.approx(6.5)]
    assert shape_deadlines == [pytest.approx(5.0)]
    assert 15.0 + outer_timeouts[0] < _LIVE_PREWARM_SOFT_LIMIT_S


@pytest.mark.asyncio
async def test_live_feed_shapes_machinery_and_standing_deadlines_shrink_with_elapsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Machinery and standing live roundup deadlines must shrink by elapsed pass wall."""
    clock = {"now": 200.0}
    recorded_machinery: list[float] = []
    recorded_standing: list[float] = []

    monkeypatch.setattr(time, "monotonic", lambda: clock["now"])
    monkeypatch.setattr(fc, "FEED_LIVE_REPUBLISH_BUDGET_S", 20.0)
    monkeypatch.setattr(fc, "FEED_PREWARM_MIN_VIABLE_BUILD_S", 1.0)
    monkeypatch.setattr(pcp, "_LIVE_PREWARM_PASS_WALL_GRACE_S", 1.5)

    discovery_cost = {"seconds": 12.0}

    def _live_labels(rc):
        clock["now"] += discovery_cost["seconds"]
        return {"discover"}

    async def _fast_shape(shape, rc, *, deadline_s=20.0):
        return {"outcome": "ok", "duration_s": 0.1}

    async def _rec_machinery(rc, *, deadline_s=18.0):
        recorded_machinery.append(deadline_s)
        return {"outcome": "ok", "warmed": 1}

    async def _rec_standing(rc, *, deadline_s=14.0):
        recorded_standing.append(deadline_s)
        return {"outcome": "ok", "warmed": 1}

    monkeypatch.setattr(pcp, "_live_prewarm_labels", _live_labels)
    monkeypatch.setattr(pcp, "_absent_prewarm_labels", lambda rc, exclude=None: set())
    monkeypatch.setattr(pcp, "_prewarm_feed_shape", _fast_shape)
    monkeypatch.setattr(pcp, "_prewarm_live_machinery_roundups", _rec_machinery)
    monkeypatch.setattr(pcp, "_prewarm_live_standing_roundups", _rec_standing)

    with patch("app.tasks.redis_state.get_redis_client", _make_live_prewarm_redis):
        await pcp._prewarm_live_feed_shapes()

        discovery_cost["seconds"] = 19.5
        await pcp._prewarm_live_feed_shapes()

    assert recorded_machinery == [pytest.approx(8.0)]
    assert recorded_standing == [pytest.approx(8.0)]


def test_outer_wall_cap_leaves_at_least_3s_headroom_below_soft_limit() -> None:
    """Default outer wall cap keeps >= 3.0s unwind headroom below Celery's 24s soft limit."""
    outer_cap = fc.FEED_LIVE_REPUBLISH_BUDGET_S + pcp._LIVE_PREWARM_PASS_WALL_GRACE_S
    assert (_LIVE_PREWARM_SOFT_LIMIT_S - outer_cap) >= 3.0


def test_absent_prewarm_labels_batches_exists_via_pipeline_and_falls_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_absent_prewarm_labels batches EXISTS probes into 1 pipeline and falls back cleanly."""
    labels = [s["label"] for s in pcp.FEED_PREWARM_SHAPES[:2]]
    shape_hash = {lbl: f"k:{lbl}" for lbl in labels}
    pb_hash = {labels[0]: f"pb:{labels[0]}"}
    direct_exists_calls: list[str] = []
    pipe_batches: list[list[str]] = []

    class _Pipe:
        def __init__(self, present: set[str], *, fail: bool = False) -> None:
            self._present = present
            self._fail = fail
            self._keys: list[str] = []

        def exists(self, key: str):
            self._keys.append(key)
            return self

        def execute(self):
            if self._fail:
                raise RuntimeError("pipeline down")
            pipe_batches.append(list(self._keys))
            return [1 if k in self._present else 0 for k in self._keys]

    class _PipeRedis:
        def __init__(self, present: set[str], *, fail_pipe: bool = False) -> None:
            self._present = present
            self._fail_pipe = fail_pipe

        def hgetall(self, key: str):
            if key == pcp.FEED_PREWARM_SHAPE_KEYS_KEY:
                return dict(shape_hash)
            if key == pcp.FEED_PREWARM_PAGE_BASE_KEYS_KEY:
                return dict(pb_hash)
            return {}

        def pipeline(self, transaction: bool = False):
            return _Pipe(self._present, fail=self._fail_pipe)

        def exists(self, key: str):
            direct_exists_calls.append(key)
            return 1 if key in self._present else 0

    present = {f"k:{labels[0]}:stale", f"pb:{labels[0]}:stale"}
    rc_ok = _PipeRedis(present)
    monkeypatch.setattr("app.routes.containers.containers_read_enabled", lambda: False)
    assert pcp._absent_prewarm_labels(rc_ok) == {labels[1]}
    assert len(pipe_batches) == 1
    assert set(pipe_batches[0]) == {
        f"k:{labels[0]}:stale",
        f"pb:{labels[0]}:stale",
        f"k:{labels[1]}:stale",
    }
    assert direct_exists_calls == []

    rc_fallback = _PipeRedis(present, fail_pipe=True)
    assert pcp._absent_prewarm_labels(rc_fallback) == {labels[1]}
    assert len(direct_exists_calls) == 3


@pytest.mark.asyncio
async def test_prewarm_live_standing_roundups_batches_exists_via_pipeline(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_prewarm_live_standing_roundups batches warm-slug existence checks via pipeline."""
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    fake_producers = {
        f"standing-{i}": SimpleNamespace(
            slug=f"standing-{i}",
            enabled=None,
            valid_from=None,
            valid_until=None,
            rule={"cache": "short"},
        )
        for i in range(3)
    }
    monkeypatch.setattr(rc_mod, "ROUNDUP_PRODUCERS", fake_producers)

    pipe_batches: list[list[str]] = []
    present_keys = {rc_mod._redis_cache_key("standing-0")}

    class _Pipe:
        def __init__(self) -> None:
            self._keys: list[str] = []

        def exists(self, key: str):
            self._keys.append(key)
            return self

        def execute(self):
            pipe_batches.append(list(self._keys))
            return [1 if k in present_keys else 0 for k in self._keys]

    class _StandingPipeRedis:
        def hgetall(self, key: str):
            if key == rc_mod.STANDING_WARM_SLUGS_KEY:
                return {slug: "1" for slug in fake_producers}
            return {}

        def pipeline(self, transaction: bool = False):
            return _Pipe()

        def exists(self, key: str):
            raise AssertionError(f"unexpected unbatched rc.exists({key})")

    seen_absent: list[list[str]] = []

    async def _fake_warm_standing(*, deadline_s: float, slugs: list[str], rc):
        seen_absent.append(list(slugs))
        return {"outcome": "ok", "warmed": len(slugs), "slugs": {}}

    monkeypatch.setattr(pcp, "_prewarm_standing_roundups", _fake_warm_standing)
    res = await pcp._prewarm_live_standing_roundups(_StandingPipeRedis(), deadline_s=10.0)
    assert len(pipe_batches) == 1
    assert seen_absent == [["standing-1", "standing-2"]]
    assert res["absent_slugs"] == ["standing-1", "standing-2"]


def test_celery_prewarm_live_feed_shapes_propagates_soft_time_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Any real overrun past the 20.5s wall still raises SoftTimeLimitExceeded for timeout accounting (#14183)."""
    from celery.exceptions import SoftTimeLimitExceeded
    from app import tasks

    def _raise_soft_limit(_name, coro):
        coro.close()
        raise SoftTimeLimitExceeded()

    monkeypatch.setattr(tasks, "_tracked_run", _raise_soft_limit)
    with pytest.raises(SoftTimeLimitExceeded):
        tasks.prewarm_live_feed_shapes()


@pytest.mark.asyncio
async def test_standing_roundups_exists_failure_excludes_key_from_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Standing warm-slug EXISTS errors must return None and never mark a slug absent (#14183)."""
    monkeypatch.setenv("CONTAINERS_READ_ENABLED", "true")
    fake_producers = {
        f"standing-{i}": SimpleNamespace(
            slug=f"standing-{i}",
            enabled=None,
            valid_from=None,
            valid_until=None,
            rule={"cache": "short"},
        )
        for i in range(3)
    }
    monkeypatch.setattr(rc_mod, "ROUNDUP_PRODUCERS", fake_producers)

    key_present = rc_mod._redis_cache_key("standing-0")
    key_error = rc_mod._redis_cache_key("standing-1")

    class _ErrRedis:
        def hgetall(self, key: str):
            if key == rc_mod.STANDING_WARM_SLUGS_KEY:
                return {slug: "1" for slug in fake_producers}
            return {}

        def pipeline(self, transaction: bool = False):
            raise RuntimeError("pipeline down")

        def exists(self, key: str):
            if key == key_error:
                raise RuntimeError("single EXISTS probe failed")
            return 1 if key == key_present else 0

    seen_absent: list[list[str]] = []

    async def _fake_warm_standing(*, deadline_s: float, slugs: list[str], rc):
        seen_absent.append(list(slugs))
        return {"outcome": "ok", "warmed": len(slugs), "slugs": {}}

    monkeypatch.setattr(pcp, "_prewarm_standing_roundups", _fake_warm_standing)
    res = await pcp._prewarm_live_standing_roundups(_ErrRedis(), deadline_s=10.0)
    assert seen_absent == [["standing-2"]]
    assert res["absent_slugs"] == ["standing-2"]


def test_absent_prewarm_labels_reader_copy_exists_failure_does_not_mark_absent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Reader-copy (pagebase/machinery) EXISTS errors must skip without marking the shape absent (#14183)."""
    labels = [s["label"] for s in pcp.FEED_PREWARM_SHAPES[:2]]
    shape_hash = {lbl: f"k:{lbl}" for lbl in labels}
    pb_hash = {labels[0]: f"pb:{labels[0]}"}
    mach_hash = {labels[1]: f"mach:{labels[1]}"}
    err_pb = f"pb:{labels[0]}:stale"
    err_mach = f"mach:{labels[1]}:stale"
    present = {f"k:{labels[0]}:stale", f"k:{labels[1]}:stale"}

    class _ReaderCopyErrRedis:
        def hgetall(self, key: str):
            if key == pcp.FEED_PREWARM_SHAPE_KEYS_KEY:
                return dict(shape_hash)
            if key == pcp.FEED_PREWARM_PAGE_BASE_KEYS_KEY:
                return dict(pb_hash)
            if key == pcp.FEED_PREWARM_MACHINERY_KEYS_KEY:
                return dict(mach_hash)
            return {}

        def pipeline(self, transaction: bool = False):
            raise RuntimeError("pipeline down")

        def exists(self, key: str):
            if key in (err_pb, err_mach):
                raise RuntimeError("reader-copy probe error")
            return 1 if key in present else 0

    monkeypatch.setattr("app.routes.containers.containers_read_enabled", lambda: True)
    monkeypatch.setattr("app.utils.container_machinery.container_machinery_enabled", lambda: True)
    assert pcp._absent_prewarm_labels(_ReaderCopyErrRedis()) == set()


def test_prewarm_live_feed_shapes_enrolled_in_task_verdict() -> None:
    """prewarm_live_feed_shapes must be enrolled in ENFORCED_TASKS (#14183)."""
    from app.utils.task_verdict import ENFORCED_TASKS

    assert "prewarm_live_feed_shapes" in ENFORCED_TASKS


@pytest.mark.asyncio
async def test_prewarm_live_feed_shapes_task_result_verdicts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Wrapper converts complete, idle, partial/wall-capped, zero-publish, and disabled runs truthfully (#14183)."""
    from app.utils.task_verdict import COMPLETE, FAILED, PARTIAL, UNKNOWN, verdict_for

    # 1. All targeted shapes published cleanly -> COMPLETE (green).
    async def _all_ok(report_out=None):
        if report_out is not None:
            report_out.update(
                {
                    "shapes": {"discover": {"outcome": "ok"}, "sports": {"outcome": "ok"}},
                    "budget_left_s": 8.4,
                    "live_labels": ["discover", "sports"],
                    "absent_labels": [],
                }
            )
        return 2

    monkeypatch.setattr(pcp, "_prewarm_live_feed_shapes", _all_ok)
    res_ok = await pcp._prewarm_live_feed_shapes_task_result()
    v_ok = verdict_for("prewarm_live_feed_shapes", res_ok)
    assert v_ok.verdict == COMPLETE
    assert v_ok.is_green is True
    assert res_ok["shapes_published"] == 2
    assert res_ok["shapes_targeted"] == 2

    # 2. Idle beat with no live shapes -> COMPLETE (healthy steady state).
    async def _idle(report_out=None):
        if report_out is not None:
            report_out.update({"shapes": {}, "budget_left_s": 20.0})
        return "no_live_shapes"

    monkeypatch.setattr(pcp, "_prewarm_live_feed_shapes", _idle)
    res_idle = await pcp._prewarm_live_feed_shapes_task_result()
    v_idle = verdict_for("prewarm_live_feed_shapes", res_idle)
    assert v_idle.verdict == COMPLETE
    assert v_idle.is_green is True
    assert res_idle["reason"] == "no_live_shapes"

    # 3. Wall-capped run with partial publish -> PARTIAL (authoritative, NOT_GREEN).
    async def _partial(report_out=None):
        if report_out is not None:
            report_out.update(
                {
                    "shapes": {"discover": {"outcome": "ok"}, "sports": {"outcome": "timeout"}},
                    "pass_wall_capped": True,
                    "budget_left_s": 0.0,
                    "live_labels": ["discover", "sports"],
                    "absent_labels": [],
                }
            )
        return 1

    monkeypatch.setattr(pcp, "_prewarm_live_feed_shapes", _partial)
    res_partial = await pcp._prewarm_live_feed_shapes_task_result()
    v_partial = verdict_for("prewarm_live_feed_shapes", res_partial)
    assert v_partial.verdict == PARTIAL
    assert v_partial.authoritative is True
    assert v_partial.blocks_success is True
    assert res_partial["reason"] == "pass_wall_cap"

    # 4. Targets selected, zero published -> FAILED (authoritative, NOT_GREEN).
    async def _failed(report_out=None):
        if report_out is not None:
            report_out.update(
                {
                    "shapes": {"discover": {"outcome": "timeout"}},
                    "pass_wall_capped": True,
                    "budget_left_s": 0.0,
                    "live_labels": ["discover"],
                    "absent_labels": [],
                }
            )
        return 0

    monkeypatch.setattr(pcp, "_prewarm_live_feed_shapes", _failed)
    res_failed = await pcp._prewarm_live_feed_shapes_task_result()
    v_failed = verdict_for("prewarm_live_feed_shapes", res_failed)
    assert v_failed.verdict == FAILED
    assert v_failed.authoritative is True
    assert v_failed.blocks_success is True

    # 5. Kill switch disabled -> UNKNOWN authoritative (blocks_success=True).
    async def _disabled(report_out=None):
        return "disabled"

    monkeypatch.setattr(pcp, "_prewarm_live_feed_shapes", _disabled)
    res_disabled = await pcp._prewarm_live_feed_shapes_task_result()
    v_disabled = verdict_for("prewarm_live_feed_shapes", res_disabled)
    assert v_disabled.verdict == UNKNOWN
    assert v_disabled.authoritative is True
    assert v_disabled.blocks_success is True
    assert res_disabled["terminal"] == "skipped"


def test_celery_prewarm_live_feed_shapes_dispatches_verdict_wrapper(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Celery task passes the dict verdict wrapper through _tracked_run (#14183)."""
    from app import tasks

    seen: list[str] = []

    def _fake_tracked_run(name, coro):
        seen.append(name)
        coro.close()
        return {"terminal": "complete", "reason": "no_live_shapes"}

    monkeypatch.setattr(tasks, "_tracked_run", _fake_tracked_run)
    out = tasks.prewarm_live_feed_shapes()
    assert seen == ["prewarm_live_feed_shapes"]
    assert out == {"terminal": "complete", "reason": "no_live_shapes"}
