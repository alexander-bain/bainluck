"""Daily time from GitHub receiving a change to its CI passing."""

import sys
from datetime import date, datetime, time, timedelta, timezone
from http.client import HTTPException
from statistics import median

from ci_queue import RUN_SEARCH_LIMIT, _complete_pages, _page
from model import PACIFIC, instant, iso


def _passing_runs(
    api, endpoint: str, first_second: int, last_second: int
) -> list[dict]:
    query = {
        "event": "pull_request",
        "status": "success",
        "created": "..".join(
            iso(datetime.fromtimestamp(second, timezone.utc))
            for second in (first_second, last_second)
        ),
    }
    first = _page(api, endpoint, query, 1)
    if first["total_count"] < RUN_SEARCH_LIMIT:
        return _complete_pages(api, endpoint, query, "workflow_runs", first)
    # The API caps filtered workflow searches. Split at a second boundary so
    # every run on a busy day is counted once.
    if first_second == last_second:
        raise ValueError("GitHub capped one second of CI history")
    middle = (first_second + last_second) // 2
    return _passing_runs(api, endpoint, first_second, middle) + _passing_runs(
        api, endpoint, middle + 1, last_second
    )


def _read_day(api, endpoint: str, day: date, now: datetime) -> dict:
    start = int(datetime.combine(day, time.min, PACIFIC).timestamp())
    next_day = datetime.combine(day + timedelta(days=1), time.min, PACIFIC)
    end = min(int(next_day.timestamp()) - 1, int(now.timestamp()))
    waits = []
    for run in _passing_runs(api, endpoint, start, end):
        if (
            run["event"] != "pull_request"
            or run["status"] != "completed"
            or run["conclusion"] != "success"
        ):
            raise ValueError("Unexpected run in passing CI history")
        created, finished = instant(run["created_at"]), instant(run["updated_at"])
        if created.astimezone(PACIFIC).date() != day or finished < created:
            raise ValueError("Inconsistent GitHub run times")
        if finished <= now:
            waits.append((finished - created).total_seconds())
    return {
        "runs": len(waits),
        "median_minutes": int((median(waits) + 30) // 60) if waits else None,
        "read_at": iso(now),
    }


def _cached_day(record, now: datetime) -> tuple[dict | None, datetime | None]:
    if not isinstance(record, dict):
        return None, None
    try:
        read_at = instant(record["read_at"])
        runs = record["runs"]
        minutes = record["median_minutes"]
        if not (
            read_at <= now
            and type(runs) is int
            and (
                (runs == 0 and minutes is None)
                or (runs > 0 and type(minutes) is int and minutes >= 0)
            )
        ):
            return None, None
    except (AttributeError, KeyError, TypeError, ValueError):
        return None, None
    return record, read_at


def read_test_wait(
    api, repo: str, now: datetime, saved: dict | None = None
) -> tuple[list[dict], dict]:
    """Read today's CI and keep a small cache for the preceding seven days."""
    saved = saved if isinstance(saved, dict) else {}
    endpoint = f"repos/{repo}/actions/workflows/ci.yml/runs"
    today = now.astimezone(PACIFIC).date()
    records, cache = [], {}
    network_failed = False
    for offset in range(8):
        day = today - timedelta(days=offset)
        key = day.isoformat()
        record, read_at = _cached_day(saved.get(key), now)
        last_known = False
        # Today's number can change every five minutes. Refresh yesterday
        # sooner because a late pass can still complete one of its runs.
        interval = timedelta(minutes=20) if offset == 1 else timedelta(hours=12)
        if read_at is None or offset == 0 or now - read_at >= interval:
            last_known = record is not None
            if not network_failed:
                try:
                    record = _read_day(api, endpoint, day, now)
                    last_known = False
                except (OSError, HTTPException):
                    # The collector already retries network failures. Stop here
                    # so an outage cannot block the floor for eight sets of retries.
                    network_failed = True
                except (KeyError, TypeError, ValueError) as error:
                    print(
                        f"Factory could not read test waits for {key} ({type(error).__name__})",
                        file=sys.stderr,
                    )
        view = {"day": key, "runs": None, "median_minutes": None}
        if record:
            cache[key] = record
            view.update(runs=record["runs"], median_minutes=record["median_minutes"])
            if last_known:
                view["last_known"] = True
        records.append(view)
    return records, cache
