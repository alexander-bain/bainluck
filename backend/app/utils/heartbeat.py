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
import threading
import urllib.request
from urllib.parse import urlsplit, urlunsplit

logger = logging.getLogger(__name__)

_DEFAULT_TIMEOUT_S = 5.0
_ALLOWED_SCHEMES = frozenset({"http", "https"})


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse to follow HTTP redirects on failure heartbeats."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002
        return None


_NO_REDIRECT_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _ping_heartbeat_url(
    env_var: str,
    *,
    fallback_env_var: str | None = None,
    suffix: str = "",
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> bool:
    """Resolve and GET the Better Stack heartbeat URL named by ``env_var``.

    Returns ``True`` on a 2xx response, ``False`` when unconfigured, invalid,
    or if the HTTP check-in fails (never raises, never logs the secret URL).
    """
    raw = os.getenv(env_var, "").strip()
    active_var = env_var
    if not raw and fallback_env_var:
        raw = os.getenv(fallback_env_var, "").strip()
        active_var = fallback_env_var
    if not raw:
        return False

    try:
        parsed = urlsplit(raw)
        _ = parsed.port
    except ValueError:
        logger.warning(
            "heartbeat skipped: %s has invalid URL",
            active_var,
        )
        return False
    if parsed.scheme not in _ALLOWED_SCHEMES or not parsed.netloc:
        logger.warning(
            "heartbeat skipped: %s has invalid URL",
            active_var,
        )
        return False

    if suffix:
        base_path = parsed.path.rstrip("/")
        if not base_path.endswith(suffix):
            base_path = f"{base_path}{suffix}"
        target = urlunsplit((parsed.scheme, parsed.netloc, base_path, parsed.query, parsed.fragment))
    else:
        target = raw
    try:
        req = urllib.request.Request(
            target,
            method="GET",
            headers={"User-Agent": "bainluck-heartbeat/1.0"},
        )
        open_fn = _NO_REDIRECT_OPENER.open if suffix else urllib.request.urlopen
        with open_fn(req, timeout=timeout_s) as resp:  # nosec B310 — scheme validated above
            status = getattr(resp, "status", 200)
            if suffix and hasattr(resp, "geturl"):
                final_url = resp.geturl()
                if isinstance(final_url, str) and not urlsplit(final_url).path.rstrip("/").endswith(suffix):
                    logger.warning(
                        "heartbeat failed: %s redirected off failure path",
                        active_var,
                    )
                    return False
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
            type(exc).__name__,
        )
        return False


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
    return _ping_heartbeat_url(
        env_var,
        fallback_env_var=fallback_env_var,
        timeout_s=timeout_s,
    )


def ping_heartbeat_fail(
    env_var: str,
    *,
    fallback_env_var: str | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> bool:
    """Send a Better Stack ``/fail`` signal to the heartbeat URL in ``env_var``.

    Returns ``True`` on a 2xx response, ``False`` when unconfigured, invalid,
    or if the HTTP call fails (never raises, never logs the secret URL).
    """
    return _ping_heartbeat_url(
        env_var,
        fallback_env_var=fallback_env_var,
        suffix="/fail",
        timeout_s=timeout_s,
    )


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


async def ping_heartbeat_fail_async(
    env_var: str,
    *,
    fallback_env_var: str | None = None,
    timeout_s: float = _DEFAULT_TIMEOUT_S,
) -> bool:
    """Run :func:`ping_heartbeat_fail` on a dedicated daemon thread.

    Avoids queueing behind a saturated default ``asyncio.to_thread`` executor
    when an independent fail-only alert must fire during degraded shutdown.
    """
    raw = os.getenv(env_var, "").strip()
    if not raw and fallback_env_var:
        raw = os.getenv(fallback_env_var, "").strip()
    if not raw:
        return False

    loop = asyncio.get_running_loop()
    result_fut: asyncio.Future[bool] = loop.create_future()

    def _finish(value: bool) -> None:
        if not loop.is_closed() and not result_fut.done():
            result_fut.set_result(value)

    def _worker() -> None:
        ok = ping_heartbeat_fail(
            env_var,
            fallback_env_var=fallback_env_var,
            timeout_s=timeout_s,
        )
        try:
            loop.call_soon_threadsafe(_finish, bool(ok))
        except RuntimeError:
            # Event loop already closed after timeout or cancellation; late reply stays unconfirmed.
            pass

    thread = threading.Thread(
        target=_worker,
        name="heartbeat-fail-ping",
        daemon=True,
    )
    thread.start()
    try:
        return bool(await asyncio.wait_for(result_fut, timeout=max(0.05, float(timeout_s))))
    except asyncio.TimeoutError:
        return False
