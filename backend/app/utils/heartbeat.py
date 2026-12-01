"""Best-effort Better Stack (or HTTP GET) heartbeat ping helper (#14164 / #14103).

Every scheduled check-in calls :func:`ping_heartbeat` / :func:`ping_heartbeat_async`
only on a real finished run — never on caught-error, incomplete, or skipped paths.
When the configured environment variable is unset or blank, the call is a no-op
that performs no network I/O and never raises into the caller.
"""

from __future__ import annotations

import asyncio
import logging
import os
import urllib.request
from urllib.parse import urlparse

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_S = 5.0
_ALLOWED_SCHEMES = frozenset({"http", "https"})


def ping_heartbeat(
    env_var: str,
    *,
    fallback_env_var: str | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> bool:
    """Ping the Better Stack heartbeat URL named by ``env_var`` if set.

    Returns ``True`` on a 2xx response, ``False`` when unconfigured, invalid,
    or if the HTTP check-in fails (never raises).
    """
    raw = os.getenv(env_var, "").strip()
    active_var = env_var
    if not raw and fallback_env_var:
        raw = os.getenv(fallback_env_var, "").strip()
        active_var = fallback_env_var
    if not raw:
        return False

    parsed = urlparse(raw)
    if parsed.scheme not in _ALLOWED_SCHEMES or not parsed.netloc:
        logger.warning(
            "heartbeat skipped: %s has unsupported URL scheme %r",
            active_var,
            parsed.scheme,
        )
        return False

    req = urllib.request.Request(
        raw,
        method="GET",
        headers={"User-Agent": "bainluck-heartbeat/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_s) as resp:  # nosec B310 — scheme validated above
            status = getattr(resp, "status", 200)
            if 200 <= int(status) < 300:
                return True
            logger.warning(
                "heartbeat failed: %s returned HTTP %s",
                active_var,
                status,
            )
            return False
    except Exception as exc:  # noqa: BLE001 — check-in must never fail a finished task
        logger.warning(
            "heartbeat failed for %s: %s",
            active_var,
            exc,
        )
        return False


async def ping_heartbeat_async(
    env_var: str,
    *,
    fallback_env_var: str | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> bool:
    """Async wrapper running :func:`ping_heartbeat` in a worker thread."""
    return await asyncio.to_thread(
        ping_heartbeat,
        env_var,
        fallback_env_var=fallback_env_var,
        timeout_s=timeout_s,
    )
