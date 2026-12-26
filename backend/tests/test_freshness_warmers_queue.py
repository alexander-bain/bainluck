"""Guards for the `freshness_warmers` priority lane on `worker-background`.

Measured live in production Redis: `background` held 2,820 queued jobs while
`heavy` held 0, and 161/300 (54%) of `background`'s head were short-cadence
Search & Related-Markets warmers queueing behind slow backfills and expiring
before running. Moving those five tasks onto `freshness_warmers` (consumed
after `discover_base` and `scout_nightly`, strictly ahead of `background`)
lets them drain promptly without touching `realtime` or `heavy`.
"""

from __future__ import annotations

import pathlib
import re

from app.tasks import (
    DISCOVER_BASE_QUEUE,
    FRESHNESS_WARMERS_QUEUE,
    FRESHNESS_WARMERS_TASKS,
    HEAVY_TASKS,
    SCOUT_NIGHTLY_QUEUE,
    _HEAVY_KEEP_ON_BACKGROUND,
    celery_app,
)

PROCFILE = pathlib.Path(__file__).resolve().parents[1] / "Procfile"

EXPECTED_WARMER_BEATS = {
    "warm-typeahead": "app.tasks.warm_typeahead",
    "warm-typeahead-gold-set": "app.tasks.warm_typeahead_gold_set",
    "warm-search-head": "app.tasks.warm_search_head",
    "flush-search-gin-pending-lists": "app.tasks.flush_search_gin_pending_lists",
    "warm-related-futures": "app.tasks.warm_related_futures",
    "warm-related-futures-hour-10": "app.tasks.warm_related_futures",
}


def _queues(proc: str) -> list[str]:
    line = next(ln for ln in PROCFILE.read_text().splitlines() if ln.startswith(f"{proc}:"))
    found = re.search(r"--queues=(\S+)", line)
    return found.group(1).split(",") if found else []


def test_freshness_warmers_queue_is_declared_and_ordered_ahead_of_background():
    conf = celery_app.conf
    assert FRESHNESS_WARMERS_QUEUE == "freshness_warmers"
    assert FRESHNESS_WARMERS_QUEUE in {q.name for q in conf.task_queues}
    assert conf.broker_transport_options["queue_order_strategy"] == "priority"

    assert _queues("worker-background") == [
        DISCOVER_BASE_QUEUE,
        SCOUT_NIGHTLY_QUEUE,
        FRESHNESS_WARMERS_QUEUE,
        "background",
    ]
    for proc in ("worker-realtime", "worker-heavy"):
        assert FRESHNESS_WARMERS_QUEUE not in _queues(proc), proc


def test_exact_warmer_tasks_and_beats_ride_freshness_warmers_and_nothing_else():
    conf = celery_app.conf

    assert FRESHNESS_WARMERS_TASKS == set(EXPECTED_WARMER_BEATS.values())

    for task_name in FRESHNESS_WARMERS_TASKS:
        assert conf.task_routes[task_name] == {"queue": FRESHNESS_WARMERS_QUEUE}, task_name

    routed = {
        task_name
        for task_name, route in conf.task_routes.items()
        if route.get("queue") == FRESHNESS_WARMERS_QUEUE
    }
    assert routed == FRESHNESS_WARMERS_TASKS

    on_lane = {
        name: entry["task"]
        for name, entry in conf.beat_schedule.items()
        if (entry.get("options") or {}).get("queue") == FRESHNESS_WARMERS_QUEUE
    }
    assert on_lane == EXPECTED_WARMER_BEATS

    # No task overlap with heavy, background-pinned, discover_base, or scout_nightly.
    assert not (FRESHNESS_WARMERS_TASKS & HEAVY_TASKS)
    assert not (FRESHNESS_WARMERS_TASKS & _HEAVY_KEEP_ON_BACKGROUND)
    for task_name in FRESHNESS_WARMERS_TASKS:
        assert conf.task_routes[task_name]["queue"] not in {
            DISCOVER_BASE_QUEUE,
            SCOUT_NIGHTLY_QUEUE,
            "heavy",
            "realtime",
            "background",
        }


def test_expiring_warmers_keep_their_expires_bounds():
    schedule = celery_app.conf.beat_schedule
    expected_expires = {
        "warm-typeahead": 120,
        "warm-search-head": 600,
        "flush-search-gin-pending-lists": 110,
        "warm-related-futures": 110,
        "warm-related-futures-hour-10": 110,
    }
    for beat_name, expires_s in expected_expires.items():
        opts = schedule[beat_name]["options"]
        assert opts["queue"] == FRESHNESS_WARMERS_QUEUE, beat_name
        assert opts["expires"] == expires_s, beat_name
