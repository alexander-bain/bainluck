"""Offline isolation guards for #16744: keep freshness warmers ahead of backfills."""

from __future__ import annotations

import pathlib
import re

from app.tasks import (
    DISCOVER_BASE_QUEUE,
    FRESHNESS_WARMERS_QUEUE,
    FRESHNESS_WARMERS_TASKS,
    SCOUT_NIGHTLY_QUEUE,
    celery_app,
)

BACKEND = pathlib.Path(__file__).resolve().parents[1]
PROCFILE = BACKEND / "Procfile"

_BULK_BACKGROUND_TASKS = frozenset(
    {
        "app.tasks.backfill_winners",
        "app.tasks.collapse_snapshots",
        "app.tasks.audit_canonical_keys",
        "app.tasks.audit_prediction_market_links",
        "app.tasks.audit_related_futures",
        "app.tasks.poll_polymarket_markets",
        "app.tasks.compute_game_moments",
        "app.tasks.recategorize_other",
    }
)


def _worker_queues(proc: str) -> list[str]:
    line = next(ln for ln in PROCFILE.read_text().splitlines() if ln.startswith(f"{proc}:"))
    m = re.search(r"--queues=(\S+)", line)
    return m.group(1).split(",") if m else []


def test_every_freshness_warmer_beat_has_explicit_expiry_and_bounded_task_limits():
    conf = celery_app.conf
    warmer_beats = {
        name: entry
        for name, entry in conf.beat_schedule.items()
        if (entry.get("options") or {}).get("queue") == FRESHNESS_WARMERS_QUEUE
    }
    assert warmer_beats
    for name, entry in warmer_beats.items():
        expires = (entry.get("options") or {}).get("expires")
        assert isinstance(expires, (int, float)) and expires > 0, (
            f"{name} missing positive expires bound"
        )
    # Daily pre-sentinel gold-set warm must expire inside its 5-min window before 07:10.
    assert warmer_beats["warm-typeahead-gold-set"]["options"]["expires"] == 300

    for task_name in FRESHNESS_WARMERS_TASKS:
        task = celery_app.tasks[task_name]
        assert isinstance(task.soft_time_limit, int) and task.soft_time_limit > 0, task_name
        assert isinstance(task.time_limit, int) and task.time_limit <= 150, task_name
        assert task.soft_time_limit < task.time_limit, task_name


def test_short_cadence_background_beats_carry_expires_bounds():
    conf = celery_app.conf
    unbounded = []
    for name, entry in conf.beat_schedule.items():
        opts = entry.get("options") or {}
        t = entry.get("task")
        q = opts.get("queue") or (conf.task_routes.get(t) or {}).get("queue") or "background"
        sched = entry.get("schedule")
        if q == "background" and isinstance(sched, (int, float)) and sched <= 300:
            if not opts.get("expires"):
                unbounded.append((name, sched))
    assert not unbounded, f"short-cadence background beats missing expires: {unbounded}"
    assert conf.beat_schedule["sync-tournament-results"]["options"]["expires"] == 180


def test_bulk_background_tasks_are_explicitly_pinned_to_background():
    routes = celery_app.conf.task_routes
    for task_name in _BULK_BACKGROUND_TASKS:
        assert routes.get(task_name) == {"queue": "background"}, task_name
        assert task_name not in FRESHNESS_WARMERS_TASKS


def test_worker_background_priority_and_single_prefetch_prevent_backlog_hoarding():
    conf = celery_app.conf
    assert _worker_queues("worker-background") == [
        DISCOVER_BASE_QUEUE,
        SCOUT_NIGHTLY_QUEUE,
        FRESHNESS_WARMERS_QUEUE,
        "background",
    ]
    assert conf.broker_transport_options["queue_order_strategy"] == "priority"
    assert conf.worker_prefetch_multiplier == 1


def test_no_dispatch_call_overrides_freshness_warmer_onto_background():
    warmer_short = {t.rsplit(".", 1)[-1] for t in FRESHNESS_WARMERS_TASKS}
    pat = re.compile(
        r"(" + "|".join(re.escape(w) for w in warmer_short) + r")\.(apply_async|delay)\([^)]*background"
    )
    hits = []
    for p in (BACKEND / "app").rglob("*.py"):
        txt = p.read_text(errors="ignore")
        if pat.search(txt):
            hits.append(str(p.relative_to(BACKEND)))
    assert not hits, f"explicit background override for freshness warmers: {hits}"
