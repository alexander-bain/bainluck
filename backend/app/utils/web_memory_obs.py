"""Read-only per-worker and supervisor memory observability for `web.1` (#14137).

Reads Linux ``/proc/<pid>/status`` and ``/proc/self/statm`` plus counts/byte
sizes of already-imported in-process caches so production logs attribute memory
to individual Uvicorn worker PIDs, recycle-overlap windows, and specific routes
without touching Redis, Postgres, Heroku settings, or response payloads.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

WEB_MEMORY_OBS_ENV = "WEB_MEMORY_OBS_ENABLED"
DEFAULT_WEB_MEMORY_INTERVAL_S = 300.0
DEFAULT_WEB_MEMORY_GROWTH_MB = 5.0

_BYTES_PER_MIB = 1024.0 * 1024.0
_BYTES_PER_KIB = 1024.0


@dataclass(frozen=True, slots=True)
class ProcMemSnapshot:
    """Point-in-time Linux ``/proc/<pid>/status`` memory readings in MiB."""

    rss_mb: float
    swap_mb: float
    hwm_mb: float


def web_memory_obs_enabled() -> bool:
    """Return True unless ``WEB_MEMORY_OBS_ENABLED`` is explicitly turned off."""
    raw = os.getenv(WEB_MEMORY_OBS_ENV, "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw.strip())
    except ValueError:
        return default


def web_memory_interval_seconds(default: float = DEFAULT_WEB_MEMORY_INTERVAL_S) -> float:
    """Return non-negative sampling interval in seconds (``0`` disables periodic logs)."""
    return max(0.0, _env_float("WEB_MEMORY_OBS_INTERVAL_SECONDS", default))


def web_memory_growth_threshold_mb(default: float = DEFAULT_WEB_MEMORY_GROWTH_MB) -> float:
    """Return minimum single-request RSS delta (MiB) required to emit a growth log."""
    return max(0.1, _env_float("WEB_MEMORY_GROWTH_THRESHOLD_MB", default))


def _parse_proc_status_kb(line: str) -> float | None:
    parts = line.split(":", 1)
    if len(parts) != 2:
        return None
    fields = parts[1].strip().split()
    if not fields:
        return None
    try:
        val_kb = float(fields[0])
    except ValueError:
        return None
    return val_kb / _BYTES_PER_KIB


def read_proc_mem_mb(
    pid: int | None = None,
    *,
    proc_root: Path = Path("/proc"),
) -> ProcMemSnapshot | None:
    """Read VmRSS, VmSwap, and VmHWM (MiB) for ``pid`` (or ``self``).

    Returns ``None`` cleanly on non-Linux hosts or missing/unreadable processes.
    """
    target = "self" if pid is None else str(int(pid))
    status_path = proc_root / target / "status"
    try:
        text = status_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    rss_mb: float | None = None
    swap_mb = 0.0
    hwm_mb: float | None = None
    for line in text.splitlines():
        if line.startswith("VmRSS:"):
            rss_mb = _parse_proc_status_kb(line)
        elif line.startswith("VmSwap:"):
            parsed = _parse_proc_status_kb(line)
            if parsed is not None:
                swap_mb = parsed
        elif line.startswith("VmHWM:"):
            hwm_mb = _parse_proc_status_kb(line)

    if rss_mb is None:
        return None
    return ProcMemSnapshot(
        rss_mb=rss_mb,
        swap_mb=swap_mb,
        hwm_mb=rss_mb if hwm_mb is None else hwm_mb,
    )


def _page_size_bytes() -> int:
    try:
        size = os.sysconf("SC_PAGE_SIZE")
        if isinstance(size, int) and size > 0:
            return size
    except (ValueError, OSError, AttributeError):
        # Default to standard 4 KiB pages on platforms without SC_PAGE_SIZE.
        return 4096
    return 4096


def read_self_rss_mb(*, proc_root: Path = Path("/proc")) -> float | None:
    """Fast resident-memory read (MiB) for request-delta attribution."""
    statm_path = proc_root / "self" / "statm"
    try:
        raw = statm_path.read_text(encoding="utf-8", errors="replace").split()
        if len(raw) >= 2:
            return (int(raw[1]) * _page_size_bytes()) / _BYTES_PER_MIB
    except (OSError, ValueError):
        # Fall through to /proc/self/status when statm is unavailable or malformed.
        logger.debug("Falling back from %s to status", statm_path, exc_info=True)
    snap = read_proc_mem_mb(None, proc_root=proc_root)
    return None if snap is None else snap.rss_mb


def _safe_len(obj: Any) -> int:
    if obj is None:
        return 0
    try:
        return len(obj)
    except Exception:  # noqa: BLE001
        return 0


def _pic_summary(mod: Any) -> str | None:
    store = getattr(mod, "_store", None)
    if not isinstance(store, Mapping):
        return None
    try:
        items = list(store.items())
    except RuntimeError:
        return None
    counts: list[tuple[str, int]] = []
    total = 0
    for ns, entries in items:
        n = _safe_len(entries)
        total += n
        if n > 0:
            counts.append((str(ns), n))
    counts.sort(key=lambda pair: (-pair[1], pair[0]))
    top = ",".join(f"{ns}:{n}" for ns, n in counts[:5])
    return f"{total}({top})" if top else str(total)


def _encoded_bytes_summary(mod: Any) -> str | None:
    cache = getattr(mod, "_game_markets_encoded_cache", None)
    if not isinstance(cache, Mapping):
        return None
    try:
        values = list(cache.values())
    except RuntimeError:
        return None
    total_kb = sum(
        len(v[1]) for v in values if isinstance(v, tuple) and len(v) >= 2 and isinstance(v[1], (bytes, bytearray))
    ) / _BYTES_PER_KIB
    return f"{len(values)}/{total_kb:.0f}KB"


def collect_worker_cache_summary() -> dict[str, str]:
    """Summarize entry counts of already-imported process-local caches.

    Reads ``sys.modules`` directly and never triggers lazy imports.
    """
    summary: dict[str, str] = {}

    events_mod = sys.modules.get("app.routes.events")
    if events_mod is not None:
        summary["gm"] = str(_safe_len(getattr(events_mod, "_game_markets_cache", None)))
        gm_enc = _encoded_bytes_summary(events_mod)
        if gm_enc is not None:
            summary["gm_enc"] = gm_enc
        summary["rf"] = str(_safe_len(getattr(events_mod, "_related_futures_cache", None)))
        summary["ed"] = str(_safe_len(getattr(events_mod, "_event_detail_cache", None)))
        summary["teams"] = str(_safe_len(getattr(events_mod, "_team_cache", None)))
        summary["ei"] = str(_safe_len(getattr(events_mod, "_ei_cache", None)))

    pic_mod = sys.modules.get("app.utils.principal_independent_cache")
    if pic_mod is not None:
        pic_str = _pic_summary(pic_mod)
        if pic_str is not None:
            summary["pic"] = pic_str

    user_mod = sys.modules.get("app.routes.user")
    if user_mod is not None:
        tf = _safe_len(getattr(user_mod, "_team_futures_cache", None))
        stf = _safe_len(getattr(user_mod, "_shared_team_futures_cache", None))
        summary["tf"] = f"{tf}+{stf}"

    tf_shared_mod = sys.modules.get("app.utils.team_futures_shared_cache")
    if tf_shared_mod is not None:
        idx_n = _safe_len(getattr(tf_shared_mod, "_l1_open_fk_index", None))
        mkts_n = _safe_len(getattr(tf_shared_mod, "_l1_open_fk_markets", None))
        stats_n = _safe_len(getattr(tf_shared_mod, "_l1_stats", None))
        summary["tf_shared"] = f"{idx_n}/{mkts_n}/{stats_n}"

    single_mod_specs = (
        ("app.utils.prematch_reading", "_prematch_cache", "prematch"),
        ("app.utils.roundup_containers", "_roundup_local_cache", "roundup"),
        ("app.utils.pregame_projection", "_l1_cache", "pregame_proj"),
        ("app.utils.withheld_trades_cache", "_l1_cache", "withheld"),
        ("app.utils.feed_snapshot_fallback", "_empty_l1_cache", "snap_fb"),
        ("app.utils.request_cache", "_last_good", "req_lkg"),
        ("app.routes.calibration", "_examples_cache", "cal_ex"),
        ("app.routes.golf", "_leaderboard_cache", "golf_lb"),
    )
    for mod_name, attr, label in single_mod_specs:
        mod = sys.modules.get(mod_name)
        if mod is not None:
            val = getattr(mod, attr, None)
            if val is not None:
                summary[label] = str(_safe_len(val))

    ugr_mod = sys.modules.get("app.utils.unified_game_read")
    if ugr_mod is not None:
        u1 = _safe_len(getattr(ugr_mod, "_ugr_l1_cache", None))
        u2 = _safe_len(getattr(ugr_mod, "_ugr_ext_l1_cache", None))
        summary["ugr"] = f"{u1}+{u2}"

    return summary


def format_cache_summary(caches: Mapping[str, str]) -> str:
    """Render cache summary as space-delimited ``k=v`` pairs."""
    return " ".join(f"{k}={v}" for k, v in caches.items())


def log_worker_memory_snapshot(
    *,
    started_at: float,
    trigger: str,
    proc_root: Path = Path("/proc"),
    now: float | None = None,
) -> bool:
    """Emit one ``web_memory_worker`` log line with RSS/swap/HWM and cache counts."""
    if not web_memory_obs_enabled():
        return False
    snap = read_proc_mem_mb(None, proc_root=proc_root)
    if snap is None:
        return False
    cur_now = time.monotonic() if now is None else float(now)
    uptime_s = max(0.0, cur_now - float(started_at))
    caches_str = format_cache_summary(collect_worker_cache_summary())
    logger.info(
        "web_memory_worker trigger=%s pid=%d uptime_s=%.0f rss_mb=%.1f swap_mb=%.1f hwm_mb=%.1f caches=[%s]",
        trigger,
        os.getpid(),
        uptime_s,
        snap.rss_mb,
        snap.swap_mb,
        snap.hwm_mb,
        caches_str,
    )
    return True


async def run_worker_memory_logger(
    *,
    started_at: float,
    interval_s: float | None = None,
    initial_delay_s: float = 5.0,
    proc_root: Path = Path("/proc"),
) -> None:
    """Periodically log per-worker RSS and L1 cache counts while worker is alive."""
    period = web_memory_interval_seconds() if interval_s is None else max(0.0, float(interval_s))
    if period <= 0 or not web_memory_obs_enabled():
        return
    try:
        if initial_delay_s > 0:
            await asyncio.sleep(initial_delay_s)
        log_worker_memory_snapshot(started_at=started_at, trigger="startup", proc_root=proc_root)
        while True:
            await asyncio.sleep(period)
            log_worker_memory_snapshot(started_at=started_at, trigger="periodic", proc_root=proc_root)
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 — observability must never crash worker lifespan
        logger.debug("web_memory_worker logger stopped", exc_info=True)


def maybe_log_request_memory_growth(
    rss_before_mb: float | None,
    rss_after_mb: float | None,
    *,
    method: str,
    route: str,
    status_code: int,
    elapsed_ms: float,
    threshold_mb: float | None = None,
) -> bool:
    """Log when one request increases process RSS by at least ``threshold_mb``."""
    if not web_memory_obs_enabled():
        return False
    if rss_before_mb is None or rss_after_mb is None:
        return False
    limit = web_memory_growth_threshold_mb() if threshold_mb is None else max(0.1, float(threshold_mb))
    delta = float(rss_after_mb) - float(rss_before_mb)
    if delta < limit:
        return False
    caches_str = format_cache_summary(collect_worker_cache_summary())
    logger.info(
        "web_memory_growth pid=%d delta_rss_mb=+%.1f rss_mb=%.1f method=%s route=%s status=%d elapsed_ms=%.0f caches=[%s]",
        os.getpid(),
        delta,
        float(rss_after_mb),
        method,
        route[:80],
        int(status_code),
        float(elapsed_ms),
        caches_str,
    )
    return True
