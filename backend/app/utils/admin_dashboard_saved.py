"""The database half of ``/api/admin/dashboard``: counted behind the page, and saved.

These panels read large tables. They used to be counted one after another inside the
request, each with its own 10 to 15 second limit, while the host cuts every request off at
30 seconds. On 2027-01-01 three in a row ran to their limits, so every load in two days of
production logs was cut off. A cut-off answer carries no cross-origin header, which Safari
reports as "Load failed", and the page retried for ever.

Now a request never counts anything. It serves what was last saved and, when that is more
than ``FRESH`` old, starts one background count. Each panel is saved as soon as it is
counted, with its own time. A failed count is saved beside the last good numbers and never
over them, so no failure of anything can lose them, and the page can say both.

==================  ==============================  =================================
saved panels        nobody counting                 somebody counting
==================  ==============================  =================================
newer than FRESH    served; nothing starts          served; nothing starts
older               served; one count starts        served; no second count
never counted       "waiting"; one count starts     "waiting"; no second count
Redis unreadable    "unavailable"; nothing starts   "unavailable"; nothing starts
==================  ==============================  =================================
"""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy.ext.asyncio import AsyncSession

from app.utils import admin_dashboard as dashboard

logger = logging.getLogger(__name__)

SAVED_KEY = "bainluck:admin:dashboard_panels:v1"
LOCK_KEY = "bainluck:admin:dashboard_panels:counting"

FRESH = timedelta(minutes=15)
_SAVED_TTL_SECONDS = 7 * 24 * 3600

# No request waits on these any more, so a panel may take longer than the 10 seconds it
# used to get. STATEMENT bounds one query, PANEL_SECONDS the whole panel (one runs several
# queries), and the lock outlives every panel together, so a dead process cannot hold it
# long and a slow one cannot lose it.
_STATEMENT_TIMEOUT = "45s"
_PANEL_SECONDS = 60
_LOCK_SECONDS = 360

WAITING = "Not counted yet."
UNREADABLE = "The saved numbers could not be read."
TOO_SLOW = "This took too long to count."
FAILED = "This could not be counted."

#: Strong references: the event loop keeps only weak ones to its tasks.
_TASKS: set[asyncio.Task[None]] = set()


@dataclass(frozen=True)
class Panel:
    """One panel, and whether its answer is a list or an object."""

    build: Callable[[AsyncSession, datetime], Awaitable[Any]]
    kind: type = list

    def marker(self, words: str) -> Any:
        """The dashboard's own way to say "no number here, and why". Never an empty list,
        which would read as "counted, and there is nothing" (gotcha #53)."""
        return [{"error": words}] if self.kind is list else {"error": words}


async def _source_coverage(db: AsyncSession, now: datetime) -> list[dict[str, Any]]:
    rows = await dashboard._query_event_source_coverage(db)
    activity = await dashboard.run_db_panel(
        db,
        "sport_activity",
        lambda: dashboard._query_sport_activity(db),
        on_error=lambda _e: None,
        statement_timeout=_STATEMENT_TIMEOUT,
    )
    for row in rows:
        # None, not 0: this count can fail on its own, and a 0 would say that nothing was
        # recorded for the sport all day.
        row["snapshots_24h"] = (
            None if activity is None else activity.get(row["sport"], 0)
        )
    return rows


# Quickest first, so an empty page starts to fill within seconds.
PANELS: dict[str, Panel] = {
    "database": Panel(lambda db, _now: dashboard.build_database_section(db), dict),
    "source_coverage": Panel(_source_coverage),
    "futures_coverage": Panel(lambda db, _now: dashboard._query_futures_coverage(db)),
    "coverage_trend": Panel(lambda db, now: dashboard._query_coverage_trend(db, now)),
    "game_state_coverage": Panel(
        lambda db, _now: dashboard.build_game_state_section(db)
    ),
}


def _redis():
    from app.tasks.redis_state import get_redis_client

    return get_redis_client()


def _parse_time(value: Any) -> datetime | None:
    try:
        when = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return when if when.tzinfo else when.replace(tzinfo=timezone.utc)


def _failed_field(name: str) -> str:
    """Where a failed count is saved: beside the good numbers, in a field of its own."""
    return f"{name}:failed"


def _loads(raw: Any) -> dict[str, Any] | None:
    """A saved field, or None when it is missing or damaged."""
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return None
    if not isinstance(value, dict) or _parse_time(value.get("tried_at")) is None:
        return None
    return value


def _entry(name: str, good: Any, failed: Any) -> dict[str, Any] | None:
    """One panel: its last good numbers, and why the latest try gave none, if it did.

    None when neither is there. Damaged counts as not there, so it is counted again."""
    counted, failure = _loads(good), _loads(failed)
    if counted is not None and not (
        isinstance(counted.get("data"), PANELS[name].kind)
        and _parse_time(counted.get("as_of"))
    ):
        counted = None
    if (
        counted
        and failure
        and _parse_time(failure["tried_at"]) < _parse_time(counted["tried_at"])
    ):
        failure = None  # a good count made after the failure answers it
    if counted is None and failure is None:
        return None
    latest = failure or counted
    return {
        "data": counted["data"] if counted else None,
        "as_of": counted["as_of"] if counted else None,
        "tried_at": latest["tried_at"],
        "error": (failure.get("error") or FAILED) if failure else None,
    }


def _read_saved() -> dict[str, dict[str, Any]] | None:
    """Every saved panel by name. None when Redis itself could not be read."""
    try:
        raw = _redis().hgetall(SAVED_KEY) or {}
    except Exception as exc:  # noqa: BLE001
        logger.warning(
            "admin dashboard: saved panels unreadable: %s", type(exc).__name__
        )
        return None
    found = {k.decode() if isinstance(k, bytes) else k: v for k, v in raw.items()}
    entries = {
        name: _entry(name, found.get(name), found.get(_failed_field(name)))
        for name in PANELS
    }
    return {name: entry for name, entry in entries.items() if entry is not None}


def _save(field: str, value: dict[str, Any]) -> None:
    client = _redis()
    client.hset(SAVED_KEY, field, json.dumps(value))
    client.expire(SAVED_KEY, _SAVED_TTL_SECONDS)


def _take_lock(token: str) -> bool:
    return bool(_redis().set(LOCK_KEY, token, nx=True, ex=_LOCK_SECONDS))


def _release_lock(token: str) -> None:
    client = _redis()
    held = client.get(LOCK_KEY)
    if (held.decode() if isinstance(held, bytes) else held) == token:
        client.delete(LOCK_KEY)


async def _count(name: str) -> tuple[Any, str | None]:
    """``(data, None)``, or ``(None, why)`` in words a person can read.

    Its own session: a request's session must not outlive the request, and a query that is
    cut off half-way leaves its connection unusable for the next panel."""
    from app.services.database import async_session_maker

    problem: list[str] = []

    def failed(error: str) -> None:
        problem.append(error)

    async def run() -> Any:
        async with async_session_maker() as db:
            return await dashboard.run_db_panel(
                db,
                name,
                lambda: PANELS[name].build(db, datetime.now(timezone.utc)),
                on_error=failed,
                statement_timeout=_STATEMENT_TIMEOUT,
            )

    try:
        data = await asyncio.wait_for(run(), _PANEL_SECONDS)
    except (TimeoutError, asyncio.TimeoutError):
        logger.warning("admin dashboard: %s ran past %ss", name, _PANEL_SECONDS)
        return None, TOO_SLOW
    except Exception as exc:  # noqa: BLE001
        logger.warning("admin dashboard: %s failed: %s", name, type(exc).__name__)
        return None, FAILED
    if problem:
        # The database's own text can hold the whole query, so it goes to the log only.
        logger.warning("admin dashboard: %s failed: %s", name, problem[0][:200])
        slow = "statement timeout" in problem[0] or "QueryCanceled" in problem[0]
        return None, TOO_SLOW if slow else FAILED
    return jsonable_encoder(data), None


async def _count_all(names: Iterable[str], token: str) -> None:
    try:
        for name in names:
            tried_at = datetime.now(timezone.utc).isoformat()
            data, problem = await _count(name)
            if problem is None:
                field = name
                value = {"data": data, "as_of": tried_at, "tried_at": tried_at}
            else:
                field = _failed_field(name)
                value = {"tried_at": tried_at, "error": problem}
            await asyncio.to_thread(_save, field, value)
    except Exception as exc:  # noqa: BLE001
        logger.warning("admin dashboard: counting stopped: %s", type(exc).__name__)
    finally:
        try:
            _release_lock(token)
        except Exception:  # noqa: BLE001
            logger.debug("admin dashboard: lock left to expire", exc_info=True)


async def _start_count(names: list[str]) -> bool:
    """True when a count is running: this one, or one that another request started."""
    token = secrets.token_hex(8)
    try:
        ours = await asyncio.to_thread(_take_lock, token)
    except Exception as exc:  # noqa: BLE001
        logger.warning("admin dashboard: no lock, no count: %s", type(exc).__name__)
        return False
    if ours:
        task = asyncio.get_running_loop().create_task(_count_all(names, token))
        _TASKS.add(task)
        task.add_done_callback(_TASKS.discard)
    return True


async def saved_panels(now: datetime) -> dict[str, Any]:
    """Every database panel under its usual name, plus ``panels``: how fresh each one is."""
    saved = await asyncio.to_thread(_read_saved)
    if saved is None:
        return {
            **{name: panel.marker(UNREADABLE) for name, panel in PANELS.items()},
            "panels": {"status": "unavailable", "refreshing": False, "items": {}},
        }

    due = [
        name
        for name in PANELS
        if name not in saved or now - _parse_time(saved[name]["tried_at"]) > FRESH
    ]
    refreshing = await _start_count(due) if due else False

    body: dict[str, Any] = {}
    items: dict[str, dict[str, Any]] = {}
    for name, panel in PANELS.items():
        entry = saved.get(name)
        if entry is None:
            state, note, data = "waiting", WAITING, None
        else:
            note, data = entry["error"], entry["data"]
            state = "failed" if data is None else "ready"
        body[name] = panel.marker(note) if data is None else data
        items[name] = {
            "state": state,
            "as_of": (entry or {}).get("as_of"),
            "note": note,
        }

    waiting = any(item["state"] == "waiting" for item in items.values())
    body["panels"] = {
        "status": "building" if waiting else "ready",
        "refreshing": refreshing,
        "items": items,
    }
    return body
