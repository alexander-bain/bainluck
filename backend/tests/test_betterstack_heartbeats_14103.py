"""Tests for #14103 Better Stack Wave-1 heartbeat check-ins.

Verifies:
1. Shared `app.utils.heartbeat` helper (unset env var = no-op, invalid scheme
   rejected, 2xx check-in succeeds, HTTP/network failure swallowed).
2. Each of the six backend Wave-1 jobs pings its exact env var ONLY on a real
   finish path — never on caught-error, skipped, zero-work, or failed paths.
"""

from __future__ import annotations

import importlib
from contextlib import asynccontextmanager, contextmanager
from types import SimpleNamespace

import pytest

from app import tasks as tasks_mod
from app.tasks import guess_daily
from app.utils import heartbeat as hb_mod
from app.utils.task_verdict import TaskFailedVerdictError

precompute_category_pages = importlib.import_module("app.tasks.precompute_category_pages")


class _FakeResp:
    def __init__(self, status: int = 200):
        self.status = status

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def test_heartbeat_helper_contract(monkeypatch):
    monkeypatch.delenv("HEARTBEAT_URL_UNIT_UNSET", raising=False)
    monkeypatch.setattr(
        hb_mod.urllib.request,
        "urlopen",
        lambda *_a, **_kw: (_ for _ in ()).throw(AssertionError("must not call network")),
    )
    assert hb_mod.ping_heartbeat("HEARTBEAT_URL_UNIT_UNSET") is False

    monkeypatch.setenv("HEARTBEAT_URL_UNIT_BAD_SCHEME", "ftp://example.com/hb")
    assert hb_mod.ping_heartbeat("HEARTBEAT_URL_UNIT_BAD_SCHEME") is False

    seen: list[str] = []
    monkeypatch.setenv("HEARTBEAT_URL_UNIT_OK", "https://uptime.betterstack.com/api/v1/heartbeat/abc")
    monkeypatch.setattr(
        hb_mod.urllib.request,
        "urlopen",
        lambda req, timeout=0: seen.append(req.full_url) or _FakeResp(200),
    )
    assert hb_mod.ping_heartbeat("HEARTBEAT_URL_UNIT_OK") is True
    assert seen == ["https://uptime.betterstack.com/api/v1/heartbeat/abc"]

    monkeypatch.setattr(
        hb_mod.urllib.request,
        "urlopen",
        lambda *_a, **_kw: (_ for _ in ()).throw(TimeoutError("timed out")),
    )
    assert hb_mod.ping_heartbeat("HEARTBEAT_URL_UNIT_OK") is False


def _stub_lease(acquired: bool):
    @contextmanager
    def _lease(*_a, **_kw):
        yield SimpleNamespace(
            acquired=acquired,
            key="lease:test",
            skipped_result=lambda: {"skipped": True, "reason": "lease_busy"},
        )

    return _lease


def test_poll_kalshi_markets_heartbeat_only_on_real_finish(monkeypatch):
    from app.tasks import heavy_memory_turns, kalshi
    from app.utils import single_flight as sf_mod

    pings: list[str] = []
    monkeypatch.setattr(hb_mod, "ping_heartbeat", lambda env, **_kw: pings.append(env) or True)
    monkeypatch.setattr(sf_mod, "single_flight", _stub_lease(True))
    monkeypatch.setattr(heavy_memory_turns, "rss_mb", lambda: 100.0)
    monkeypatch.setattr(heavy_memory_turns, "clear_poll_pending", lambda: None)
    monkeypatch.setattr(heavy_memory_turns, "log_memory", lambda *_a, **_kw: None)

    monkeypatch.setattr(kalshi, "_poll_kalshi_markets", lambda **_kw: "coro")
    monkeypatch.setattr(
        tasks_mod,
        "_tracked_run",
        lambda _name, _coro: {"events_processed": 12},
    )
    tasks_mod.poll_kalshi_markets()
    assert pings == ["HEARTBEAT_URL_POLL_KALSHI"]

    # Targeted manual event_ticker call does not check in on the scheduled feed heartbeat.
    pings.clear()
    tasks_mod.poll_kalshi_markets(event_ticker="KX-TEST")
    assert pings == []

    # Caught/zero-event finish does not check in.
    monkeypatch.setattr(
        tasks_mod,
        "_tracked_run",
        lambda _name, _coro: {"events_processed": 0},
    )
    tasks_mod.poll_kalshi_markets()
    assert pings == []


def test_match_prediction_markets_heartbeat_only_on_real_finish(monkeypatch):
    from app.tasks import heavy_memory_turns, prediction_market_matching as pmm
    from app.utils import single_flight as sf_mod

    pings: list[str] = []
    monkeypatch.setattr(hb_mod, "ping_heartbeat", lambda env, **_kw: pings.append(env) or True)
    monkeypatch.setattr(heavy_memory_turns, "rss_mb", lambda: 100.0)
    monkeypatch.setattr(heavy_memory_turns, "log_memory", lambda *_a, **_kw: None)
    monkeypatch.setattr(pmm, "_match_prediction_markets", lambda _limit: "coro")

    monkeypatch.setattr(heavy_memory_turns, "poll_is_pending", lambda: False)
    monkeypatch.setattr(heavy_memory_turns, "calibration_is_pending", lambda: False)
    monkeypatch.setattr(sf_mod, "single_flight", _stub_lease(True))
    monkeypatch.setattr(tasks_mod, "_tracked_run", lambda _n, _c: {"markets_scanned": 50})

    tasks_mod.match_prediction_markets()
    assert pings == ["HEARTBEAT_URL_MATCH_PM"]

    # Skipped paths never check in.
    pings.clear()
    monkeypatch.setattr(heavy_memory_turns, "poll_is_pending", lambda: True)
    assert tasks_mod.match_prediction_markets()["skipped"] is True
    assert pings == []

    monkeypatch.setattr(heavy_memory_turns, "poll_is_pending", lambda: False)
    monkeypatch.setattr(heavy_memory_turns, "calibration_is_pending", lambda: True)
    assert tasks_mod.match_prediction_markets()["skipped"] is True
    assert pings == []

    monkeypatch.setattr(heavy_memory_turns, "calibration_is_pending", lambda: False)
    monkeypatch.setattr(sf_mod, "single_flight", _stub_lease(False))
    assert tasks_mod.match_prediction_markets()["skipped"] is True
    assert pings == []

    monkeypatch.setattr(sf_mod, "single_flight", _stub_lease(True))
    monkeypatch.setattr(tasks_mod, "_tracked_run", lambda _n, _c: {"skipped": True})
    tasks_mod.match_prediction_markets()
    assert pings == []


@pytest.mark.asyncio
async def test_guess_daily_heartbeat_only_when_edition_frozen(monkeypatch):
    pings: list[str] = []

    async def _hb(env, **_kw):
        pings.append(env)
        return True

    @asynccontextmanager
    async def _session(**_kw):
        yield object()

    async def _sweep(_db, **_kw):
        return {"editions_deleted": 0, "guesses_deleted": 0}

    monkeypatch.setattr(hb_mod, "ping_heartbeat_async", _hb)
    monkeypatch.setattr(guess_daily, "get_task_session", _session)
    monkeypatch.setattr(guess_daily, "sweep_expired_guess_data", _sweep)

    async def _freeze_ok(_db, _today, **_kw):
        return None

    monkeypatch.setattr(guess_daily, "get_or_freeze_daily_edition", _freeze_ok)
    out_ok = await guess_daily.run_guess_daily_maintenance()
    assert out_ok["edition_frozen"] is True
    assert pings == ["HEARTBEAT_URL_GUESS_DAILY"]

    pings.clear()

    async def _freeze_err(_db, _today, **_kw):
        raise guess_daily.GuessEditionUnavailableError("no games ready")

    monkeypatch.setattr(guess_daily, "get_or_freeze_daily_edition", _freeze_err)
    out_err = await guess_daily.run_guess_daily_maintenance()
    assert out_err["edition_frozen"] is False
    assert pings == []


def test_kalshi_cliff_drain_heartbeat_only_on_complete_or_partial(monkeypatch):
    from app.tasks import kalshi_cliff

    pings: list[str] = []
    monkeypatch.setattr(hb_mod, "ping_heartbeat", lambda env, **_kw: pings.append(env) or True)
    monkeypatch.setattr(kalshi_cliff, "run_cliff_drain", lambda **_kw: "coro")

    for terminal in ("complete", "partial"):
        pings.clear()
        monkeypatch.setattr(tasks_mod, "_tracked_run", lambda _n, _c: {"terminal": terminal})
        tasks_mod.kalshi_cliff_drain()
        assert pings == ["HEARTBEAT_URL_KALSHI_CLIFF"]

    pings.clear()
    monkeypatch.setattr(tasks_mod, "_tracked_run", lambda _n, _c: {"terminal": "no_work"})
    tasks_mod.kalshi_cliff_drain()
    assert pings == []

    monkeypatch.setattr(
        tasks_mod, "_tracked_run", lambda _n, _c: {"terminal": "failed", "errors": ["err"]}
    )
    with pytest.raises(TaskFailedVerdictError):
        tasks_mod.kalshi_cliff_drain()
    assert pings == []


def test_celery_realtime_heartbeat_only_when_redis_write_succeeds(monkeypatch):
    from app.tasks import redis_state

    pings: list[str] = []
    monkeypatch.setattr(hb_mod, "ping_heartbeat", lambda env, **_kw: pings.append(env) or True)

    class _OkRedis:
        def set(self, *_a, **_kw):
            return True

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: _OkRedis())
    assert tasks_mod.heartbeat() == {"status": "ok"}
    assert pings == ["HEARTBEAT_URL_CELERY_REALTIME"]

    pings.clear()

    class _BadRedis:
        def set(self, *_a, **_kw):
            raise RuntimeError("redis unreachable")

    monkeypatch.setattr(redis_state, "get_redis_client", lambda: _BadRedis())
    assert tasks_mod.heartbeat()["status"] == "error"
    assert pings == []


@pytest.mark.asyncio
async def test_discover_candidate_base_heartbeat_only_when_published(monkeypatch):
    pings: list[str] = []

    async def _hb(env, **_kw):
        pings.append(env)
        return True

    async def _ok_noop():
        return {"ok": True}

    monkeypatch.setattr(hb_mod, "ping_heartbeat_async", _hb)
    monkeypatch.setattr(precompute_category_pages, "_prewarm_championship_probabilities", _ok_noop)
    monkeypatch.setattr(precompute_category_pages, "_prewarm_standing_roundups", _ok_noop)
    monkeypatch.setattr(precompute_category_pages, "_prewarm_discover_feed_responses", _ok_noop)

    async def _base_ok():
        return 145

    monkeypatch.setattr(precompute_category_pages, "_publish_discover_candidate_base", _base_ok)
    out = await precompute_category_pages._precompute_discover_candidate_base()
    assert out["candidate_base"] == 145
    assert pings == ["HEARTBEAT_URL_DISCOVER_BASE"]

    for bad_val in ("disabled", "timeout", "empty", 0):
        pings.clear()

        async def _base_non_int(v=bad_val):
            return v

        monkeypatch.setattr(precompute_category_pages, "_publish_discover_candidate_base", _base_non_int)
        await precompute_category_pages._precompute_discover_candidate_base()
        assert pings == []

    pings.clear()

    async def _base_raises():
        raise RuntimeError("db error")

    monkeypatch.setattr(precompute_category_pages, "_publish_discover_candidate_base", _base_raises)
    out_err = await precompute_category_pages._precompute_discover_candidate_base()
    assert out_err["candidate_base"] == "error"
    assert pings == []


def test_heartbeat_never_logs_address_on_exception_space_or_bad_scheme(monkeypatch, caplog):
    import logging

    # Case 1: Exception message embeds full URL / token -> only exception class name logged.
    secret_token = "secret-token-xyz"
    secret_url = f"https://uptime.betterstack.com/api/v1/heartbeat/{secret_token}"
    with monkeypatch.context() as mp:
        mp.setenv("HEARTBEAT_URL_REDACT_ERR", secret_url)
        mp.setattr(
            hb_mod.urllib.request,
            "urlopen",
            lambda *_a, **_kw: (_ for _ in ()).throw(
                RuntimeError(f"GET {secret_url} timed out")
            ),
        )
        with caplog.at_level(logging.WARNING):
            assert hb_mod.ping_heartbeat("HEARTBEAT_URL_REDACT_ERR") is False
    assert secret_token not in caplog.text
    assert secret_url not in caplog.text
    assert "RuntimeError" in caplog.text

    # Case 2: Address with spaces in path triggers real http.client InvalidURL -> zero URL text logged.
    caplog.clear()
    space_token = "secret-space-path-token"
    space_url = f"https://uptime.betterstack.com/api/v1/heartbeat/{space_token} tail"
    monkeypatch.setenv("HEARTBEAT_URL_REDACT_SPACE", space_url)
    with caplog.at_level(logging.WARNING):
        assert hb_mod.ping_heartbeat("HEARTBEAT_URL_REDACT_SPACE") is False
    assert space_token not in caplog.text
    assert "uptime.betterstack.com" not in caplog.text
    assert "InvalidURL" in caplog.text or "ValueError" in caplog.text

    # Case 3: Unsupported scheme -> logs env var name only, never scheme or secret token.
    caplog.clear()
    bad_scheme_token = "secret-ftp-scheme-token"
    bad_scheme_url = f"ftp://uptime.betterstack.com/{bad_scheme_token}"
    monkeypatch.setenv("HEARTBEAT_URL_REDACT_SCHEME", bad_scheme_url)
    with caplog.at_level(logging.WARNING):
        assert hb_mod.ping_heartbeat("HEARTBEAT_URL_REDACT_SCHEME") is False
    assert bad_scheme_token not in caplog.text
    assert "ftp" not in caplog.text
    assert "HEARTBEAT_URL_REDACT_SCHEME" in caplog.text
