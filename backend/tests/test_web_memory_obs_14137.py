"""Tests for #14137 read-only web.1 per-worker/recycle/request memory observability."""

from __future__ import annotations

import logging
import socket
import sys
import types
from pathlib import Path
from unittest.mock import patch

import uvicorn.config

from app import web_supervisor
from app.utils import web_memory_obs


def _write_proc_status(
    proc_root: Path,
    pid: int | str,
    *,
    rss_kb: int,
    swap_kb: int = 0,
    hwm_kb: int | None = None,
) -> None:
    pdir = proc_root / str(pid)
    pdir.mkdir(parents=True, exist_ok=True)
    lines = [
        "Name:\tpython3",
        f"VmRSS:\t{rss_kb:8d} kB",
        f"VmSwap:\t{swap_kb:8d} kB",
    ]
    if hwm_kb is not None:
        lines.append(f"VmHWM:\t{hwm_kb:8d} kB")
    (pdir / "status").write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_read_proc_mem_mb_and_statm(tmp_path: Path) -> None:
    proc_root = tmp_path / "proc"
    _write_proc_status(proc_root, 42, rss_kb=262_144, swap_kb=10_240, hwm_kb=307_200)
    snap = web_memory_obs.read_proc_mem_mb(42, proc_root=proc_root)
    assert snap is not None
    assert abs(snap.rss_mb - 256.0) < 1e-6
    assert abs(snap.swap_mb - 10.0) < 1e-6
    assert abs(snap.hwm_mb - 300.0) < 1e-6

    # Non-existent pid returns None cleanly.
    assert web_memory_obs.read_proc_mem_mb(999999, proc_root=proc_root) is None

    # /proc/self/statm page-size math + fallback to status.
    self_dir = proc_root / "self"
    self_dir.mkdir(parents=True, exist_ok=True)
    (self_dir / "statm").write_text("100000 50000 1000 1 0 1 0\n", encoding="utf-8")
    with patch.object(web_memory_obs, "_page_size_bytes", return_value=4096):
        rss_statm = web_memory_obs.read_self_rss_mb(proc_root=proc_root)
    expected_mb = (50000 * 4096) / (1024.0 * 1024.0)
    assert rss_statm is not None
    assert abs(rss_statm - expected_mb) < 1e-6

    (self_dir / "statm").unlink()
    _write_proc_status(proc_root, "self", rss_kb=131_072, swap_kb=0)
    rss_fallback = web_memory_obs.read_self_rss_mb(proc_root=proc_root)
    assert rss_fallback is not None
    assert abs(rss_fallback - 128.0) < 1e-6


def test_collect_worker_cache_summary_never_lazy_imports_and_counts_entries(monkeypatch) -> None:
    fake_mod_name = "app.routes.calibration"
    fake_events_name = "app.routes.events"
    fake_pic_name = "app.utils.principal_independent_cache"

    cal_mod = types.ModuleType(fake_mod_name)
    cal_mod._examples_cache = {"a": (1, 0.0), "b": (2, 0.0)}

    events_mod = types.ModuleType(fake_events_name)
    events_mod._game_markets_cache = {10: (0.0, "live", "v3", {})}
    events_mod._game_markets_encoded_cache = {10: (1, b"x" * 2048)}
    events_mod._related_futures_cache = {}
    events_mod._event_detail_cache = {1: (0.0, "open", {}), 2: (0.0, "open", {})}
    events_mod._team_cache = {"nba": 1}
    events_mod._ei_cache = {"nfl": 1}

    pic_mod = types.ModuleType(fake_pic_name)
    pic_mod._store = {
        "market_load": {"k1": (0.0, {})},
        "concepts": {"a": (0.0, {}), "b": (0.0, {})},
    }

    with patch.dict(
        sys.modules,
        {
            fake_mod_name: cal_mod,
            fake_events_name: events_mod,
            fake_pic_name: pic_mod,
        },
    ):
        # Remove an optional module from sys.modules to confirm no lazy import runs.
        saved_golf = sys.modules.pop("app.routes.golf", None)
        try:
            summary = web_memory_obs.collect_worker_cache_summary()
            assert "app.routes.golf" not in sys.modules
        finally:
            if saved_golf is not None:
                sys.modules["app.routes.golf"] = saved_golf

    assert summary["cal_ex"] == "2"
    assert summary["gm"] == "1"
    assert summary["gm_enc"] == "1/2KB"
    assert summary["ed"] == "2"
    assert summary["pic"] == "3(concepts:2,market_load:1)"


def test_request_growth_threshold_and_kill_switch(caplog, monkeypatch) -> None:
    caplog.set_level(logging.INFO, logger=web_memory_obs.logger.name)
    monkeypatch.setenv("WEB_MEMORY_OBS_ENABLED", "1")
    monkeypatch.setenv("WEB_MEMORY_GROWTH_THRESHOLD_MB", "5.0")

    # Below threshold -> silent
    assert not web_memory_obs.maybe_log_request_memory_growth(
        200.0,
        204.9,
        method="GET",
        route="/api/feed",
        status_code=200,
        elapsed_ms=42.0,
    )
    assert not caplog.records

    # At/above threshold -> emits growth log with normalized route only
    assert web_memory_obs.maybe_log_request_memory_growth(
        200.0,
        206.5,
        method="GET",
        route="/api/events/{event_id}/game-markets",
        status_code=200,
        elapsed_ms=115.0,
    )
    assert len(caplog.records) == 1
    msg = caplog.records[0].message
    assert "web_memory_growth" in msg
    assert "delta_rss_mb=+6.5" in msg
    assert "route=/api/events/{event_id}/game-markets" in msg

    # Kill switch disables both request growth and worker snapshot logs.
    monkeypatch.setenv("WEB_MEMORY_OBS_ENABLED", "0")
    assert not web_memory_obs.maybe_log_request_memory_growth(
        200.0,
        250.0,
        method="GET",
        route="/api/feed",
        status_code=200,
        elapsed_ms=50.0,
    )
    assert not web_memory_obs.log_worker_memory_snapshot(started_at=0.0, trigger="startup")


def test_supervisor_logs_periodic_and_three_worker_overlap(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("WEB_MEMORY_OBS_ENABLED", "1")
    recorded: list[str] = []

    class _CaptureHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            recorded.append(self.format(record))

    proc_root = tmp_path / "proc"
    sup_pid = 90001
    _write_proc_status(proc_root, sup_pid, rss_kb=30_720, swap_kb=0, hwm_kb=30_720)
    _write_proc_status(proc_root, 1001, rss_kb=256_000, swap_kb=10_240, hwm_kb=280_000)
    _write_proc_status(proc_root, 1002, rss_kb=266_240, swap_kb=20_480, hwm_kb=290_000)
    _write_proc_status(proc_root, 1003, rss_kb=204_800, swap_kb=0, hwm_kb=204_800)

    class _FakeProc:
        def __init__(self, pid: int) -> None:
            self.pid = pid
            self.exitcode = None
            self.alive = True

        def is_alive(self, timeout: float = 0.0) -> bool:
            return self.alive

    now_val = [1_000.0]

    def fake_mono() -> float:
        return now_val[0]

    cfg = uvicorn.config.Config("app.main:app", host="127.0.0.1", port=8000, workers=2)
    # Attach after Config() so uvicorn's logging dictConfig does not clear our handler.
    handler = _CaptureHandler()
    handler.setLevel(logging.INFO)
    web_supervisor.logger.addHandler(handler)
    prev_level = web_supervisor.logger.level
    web_supervisor.logger.setLevel(logging.INFO)
    with patch("app.web_supervisor.os.getpid", return_value=sup_pid):
        sup = web_supervisor.StaggeredClockMultiprocess(
            cfg,
            target=lambda sockets=None: None,
            sockets=[socket.socket(socket.AF_INET, socket.SOCK_STREAM)],
            max_age_seconds=1800.0,
            min_stagger_seconds=300.0,
            memory_sample_interval_seconds=300.0,
            proc_root=proc_root,
            monotonic_fn=fake_mono,
        )
        try:
            for s in sup.sockets:
                s.close()
        except OSError:
            pass

        w0 = _FakeProc(1001)
        w1 = _FakeProc(1002)
        w2 = _FakeProc(1003)
        sup.processes = [w0, w1]
        sup._started_at = [1_000.0, 1_000.0]
        sup._next_recycle_at = [1_900.0, 2_800.0]

        # Advance past periodic interval before first recycle.
        try:
            now_val[0] = 1_305.0
            sup.keep_subprocess_alive()
            assert any("web_memory_supervisor event=periodic" in msg for msg in recorded)

            # Advance to recycle time; overlap_ready must sum supervisor + w0 + w1 + w2 (3 workers).
            now_val[0] = 1_905.0
            with (
                patch.object(sup, "_spawn_process", return_value=w2),
                patch.object(sup, "_wait_until_worker_ready", return_value=True),
                patch.object(sup, "_terminate_and_join_worker", side_effect=lambda p: setattr(p, "alive", False)),
            ):
                recycled = sup.recycle_aged_worker_if_due()

            assert recycled == 0
            overlap_msgs = [msg for msg in recorded if "web_memory_supervisor event=overlap_ready" in msg]
            assert len(overlap_msgs) == 1
            assert "workers=3" in overlap_msgs[0]
            assert "new:1003=200.0MB" in overlap_msgs[0]
            assert any("web_memory_supervisor event=after_retire" in msg and "workers=2" in msg for msg in recorded)
        finally:
            web_supervisor.logger.removeHandler(handler)
            web_supervisor.logger.setLevel(prev_level)
