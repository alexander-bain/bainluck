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
