"""#14652: Stdlib-only live `identity_changed` clean-exit coordination.

Kept dependency-free so `run_kalshi_ws.py` venue children can arm the restart
controller before consumers start without eagerly importing SQLAlchemy/app DB.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Callable

logger = logging.getLogger(__name__)

FAILED_PRIMARY_ENV = "_DNPL_FAILED_PRIMARY"
STAY_COMMITTED_SENTINEL = "stay_committed"
MIN_RESTART_UPTIME_S = 60.0
_REDIS_ID = re.compile(r"^[0-9a-f]{40}\Z")


def format_primary(primary: tuple[str, str]) -> str:
    return f"{primary[0]}:{primary[1]}"


def is_stay_committed_latch(raw: str | None) -> bool:
    return (raw or "").strip() == STAY_COMMITTED_SENTINEL


def parse_failed_primary(raw: str | None) -> tuple[str, str] | None:
    if not raw or ":" not in raw:
        return None
    run_id, replid = raw.strip().split(":", 1)
    if _REDIS_ID.fullmatch(run_id) and _REDIS_ID.fullmatch(replid):
        return run_id, replid
    return None


class IdentityChangedRestartController:
    """Bounds live `identity_changed` exits to at most once after min uptime."""

    def __init__(
        self,
        *,
        min_uptime_s: float = MIN_RESTART_UPTIME_S,
        clock: Callable[[], float] = time.monotonic,
        latched_failed_primary: tuple[str, str] | None = None,
        stay_committed: bool = False,
    ) -> None:
        self.min_uptime_s = float(min_uptime_s)
        self._clock = clock
        self._started_at = clock()
        self._triggered = False
        self._suppressed_logged = False
        self._latched_failed_primary = latched_failed_primary
        self._stay_committed = bool(stay_committed)
        self.restart_event = asyncio.Event()
        self.trigger_source: str | None = None

    @property
    def uptime_s(self) -> float:
        return max(0.0, self._clock() - self._started_at)

    @property
    def triggered(self) -> bool:
        return self._triggered

    def latch_failed_primary(self, primary: tuple[str, str]) -> None:
        self._latched_failed_primary = primary

    def notify(
        self, source: str, *, current_primary: tuple[str, str] | None = None
    ) -> bool:
        """Request clean drain+exit on live `identity_changed` iff safe."""
        if self._triggered:
            return False
        if self._stay_committed:
            if not self._suppressed_logged:
                self._suppressed_logged = True
                logger.warning(
                    "DNPL identity_changed (%s) suppressed: startup auto-rebind did not bind; staying on committed delivery",
                    source,
                )
            return False
        if self._latched_failed_primary is not None and (
            current_primary is None or current_primary == self._latched_failed_primary
        ):
            if not self._suppressed_logged:
                self._suppressed_logged = True
                logger.warning(
                    "DNPL identity_changed (%s) suppressed: primary %s already failed startup auto-rebind; staying on committed delivery",
                    source,
                    format_primary(self._latched_failed_primary),
                )
            return False
        uptime = self.uptime_s
        if uptime < self.min_uptime_s:
            if not self._suppressed_logged:
                self._suppressed_logged = True
                logger.warning(
                    "DNPL identity_changed (%s) suppressed: uptime %.1fs < %.0fs minimum; staying on committed delivery",
                    source,
                    uptime,
                    self.min_uptime_s,
                )
            return False
        self._triggered = True
        self.trigger_source = source
        logger.warning(
            "DNPL identity_changed (%s) after %.1fs uptime; draining buffers and exiting for clean startup auto-rebind",
            source,
            uptime,
        )
        self.restart_event.set()
        return True


_ACTIVE_RESTART_CONTROLLER: IdentityChangedRestartController | None = None


def register_identity_changed_controller(
    controller: IdentityChangedRestartController | None,
) -> None:
    """Register or clear the process-wide live restart controller."""
    global _ACTIVE_RESTART_CONTROLLER
    _ACTIVE_RESTART_CONTROLLER = controller


def get_identity_changed_controller() -> IdentityChangedRestartController | None:
    return _ACTIVE_RESTART_CONTROLLER


def notify_preview_identity_changed(
    source: str, *, current_primary: tuple[str, str] | None = None
) -> bool:
    """Hook called by `LiveBlendRefresher` when preview halts on `identity_changed`."""
    controller = _ACTIVE_RESTART_CONTROLLER
    if controller is None:
        return False
    return controller.notify(source, current_primary=current_primary)
