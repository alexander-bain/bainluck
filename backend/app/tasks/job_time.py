"""How long every background job kept its worker busy (#3466).

A job had a recorded time only if its own code asked for one (``_tracked_run``). 37 of the 230
scheduled entries never ask, so a worker looked idle while one of them held it, and nobody
could compare the work with the room. Celery tells ``task_memory`` about the start and the end
of EVERY job; this adds the time between them to one Redis hash per hour,
``<dyno>|<task name>`` -> milliseconds, gone after 26 hours.

A job that runs over the hour is split between the hours. So one slot of a worker can never
hold more than an hour of work in an hour, and a share near 1 means that no slot was free.

Not in it, and said beside the numbers: a job that is still running, and a job whose worker
was killed (``ops-snapshot`` counts those as hard kills).
"""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone
from typing import Any

KEY_PREFIX = "bainluck:job_time"
HOUR_S = 3600
#: Full hours a report covers. The running hour is left out: it is not over yet.
HOURS = 24
KEY_TTL_S = (HOURS + 2) * HOUR_S

#: Jobs one dyno of each kind runs at the same time: ``--concurrency`` in ``backend/Procfile``.
#: ``test_every_job_has_a_recorded_time_3466`` reads that file and fails when they differ.
WORKER_SLOTS = {"worker-realtime": 3, "worker-background": 2, "worker-heavy": 2}

NOT_COUNTED = ("a job that is still running", "a job whose worker was killed")

#: The job this worker child runs now and when it began. A child runs one at a time.
_running: dict[str, float] = {}


def _dyno() -> str | None:
    """``worker-background.1``, or None off the workers (web, one-off, a test)."""
    name = os.environ.get("DYNO", "")
    return name if name.partition(".")[0] in WORKER_SLOTS else None


def _called_inside_another_job() -> bool:
    """A job that a job calls in place: its time is part of the outer job's."""
    from celery import current_task

    return bool(getattr(getattr(current_task, "request", None), "is_eager", False))


def started(task_id: str | None) -> None:
    try:
        if task_id and _dyno() and not _called_inside_another_job():
            _running.clear()  # one that was killed never said that it ended
            _running[task_id] = time.monotonic()
    except Exception:  # noqa: BLE001 - a job must never fail because of its clock
        pass


def finished(task_id: str | None, name: str | None) -> None:
    try:
        dyno = _dyno()
        if not (dyno and name and task_id in _running):
            return
        seconds = time.monotonic() - _running.pop(task_id)
        from app.tasks.redis_state import get_redis_client

        pipe = get_redis_client().pipeline()
        for hour, ms in split_by_hour(time.time(), seconds).items():
            pipe.hincrby(f"{KEY_PREFIX}:{hour}", f"{dyno}|{name}", ms)
            pipe.expire(f"{KEY_PREFIX}:{hour}", KEY_TTL_S)
        pipe.execute()
    except Exception:  # noqa: BLE001 - see above
        pass


def split_by_hour(end: float, seconds: float) -> dict[int, int]:
    """``{hour number since 1970: milliseconds}`` of a job that ended at ``end``."""
    out: dict[int, int] = {}
    at = end - max(0.0, seconds)
    while at < end:
        hour = int(at // HOUR_S)
        until = min(end, (hour + 1) * HOUR_S)
        out[hour] = round((until - at) * 1000)
        at = until
    return out


def read_hours(now: float | None = None) -> dict[int, dict[str, int]] | None:
    """The last :data:`HOURS` full hours, or None when Redis cannot be read."""
    from app.tasks.redis_state import get_redis_client

    this_hour = int((time.time() if now is None else now) // HOUR_S)
    hours = range(this_hour - HOURS, this_hour)
    try:
        pipe = get_redis_client().pipeline()
        for hour in hours:
            pipe.hgetall(f"{KEY_PREFIX}:{hour}")
        rows = pipe.execute()
    except Exception:  # noqa: BLE001 - "could not look" is an answer of its own
        return None
    return {
        hour: {(k.decode() if isinstance(k, bytes) else k): int(v) for k, v in row.items()}
        for hour, row in zip(hours, rows, strict=True)
    }


def report(hours: dict[int, dict[str, int]] | None) -> dict[str, Any] | None:
    """Seconds per job and, per worker, the share of its room that was in use. Pure.

    ``share`` is work divided by room: ``slots`` x the hours since that worker first shows up,
    an hour without any job included. That first hour itself is left out, because the worker may
    have started in the middle of it, unless it is the oldest hour asked for.
    """
    if hours is None:
        return None
    jobs: dict[str, float] = {}
    by_worker: dict[str, dict[int, dict[str, float]]] = {}
    for hour, row in sorted(hours.items()):
        for field, ms in row.items():
            dyno, _, name = field.partition("|")
            jobs[name] = jobs.get(name, 0.0) + ms / 1000
            by_worker.setdefault(dyno, {}).setdefault(hour, {})[name] = ms / 1000
    workers = {}
    for dyno, seen in sorted(by_worker.items()):
        slots = WORKER_SLOTS.get(dyno.partition(".")[0])
        first = min(seen)
        whole = [h for h in sorted(hours) if h > first or h == first == min(hours)]
        room = (slots or 0) * HOUR_S
        shares = {h: round(sum(seen.get(h, {}).values()) / room, 3) for h in whole} if room else {}
        top: dict[str, float] = {}
        for h in whole:
            for name, s in seen.get(h, {}).items():
                top[name] = top.get(name, 0.0) + s
        workers[dyno] = {
            "slots": slots,
            "hours": len(whole),
            "busy_s": round(sum(top.values()), 1),
            "share": round(sum(top.values()) / (room * len(whole)), 3) if room and whole else None,
            "share_by_hour": {_label(h): share for h, share in shares.items()},
            "jobs": [
                {"task": name, "busy_s": round(s, 1)}
                for name, s in sorted(top.items(), key=lambda kv: (-kv[1], kv[0]))
            ],
        }
    return {
        "hours_asked": len(hours),
        "not_counted": list(NOT_COUNTED),
        "busy_s_by_job": {name: round(s, 1) for name, s in sorted(jobs.items())},
        "workers": workers,
    }


def _label(hour: int) -> str:
    return datetime.fromtimestamp(hour * HOUR_S, tz=timezone.utc).strftime("%Y-%m-%dT%HZ")
