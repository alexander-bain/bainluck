"""#3466: every background job has a recorded time, whether or not its code asks for one.

37 of the 230 scheduled entries never call ``_tracked_run``. They had no time under any name,
so a worker they held for minutes read as idle. The jobs here run through Celery's own runner,
with the signals the app connects, so nothing in a job's code can opt out.
"""

import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from celery.app.trace import build_tracer

from app.routes.admin_celery import build_schedule_adherence
from app.tasks import celery_app, job_time, redis_state
from tests.lib_buffered_redis import BufferedPipeline, BufferedRedis

HOUR = 3600
#: 20 minutes into some hour.
NOW = 500_000 * HOUR + 1200.0
BACKGROUND = "worker-background.1"
JOB = "tests.job_3466"


class _Pipeline(BufferedPipeline):
    def hincrby(self, key, field, amount):
        return self._q(("hincrby", key, field, amount))

    def hgetall(self, key):
        return self._q(("hgetall", key))


class _Redis(BufferedRedis):
    def pipeline(self, *args, **kwargs):
        pipe = _Pipeline(self)
        pipe.execute_raises = self.fail_all_executes
        return pipe

    def _apply(self, op):
        if op[0] == "hincrby":
            row = self.hashes.setdefault(op[1], {})
            field = op[2].encode()
            row[field] = str(int(row.get(field, b"0")) + op[3]).encode()
            return int(row[field])
        if op[0] == "hgetall":
            return dict(self.hashes.get(op[1], {}))
        return super()._apply(op)


class _Clock:
    """Both clocks of the module; a job moves them on instead of waiting."""

    def __init__(self):
        self.now = NOW

    def time(self):
        return self.now

    def monotonic(self):
        return self.now - NOW + 77.0


@pytest.fixture
def redis(monkeypatch):
    fake = _Redis()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **k: fake)
    monkeypatch.setattr(job_time, "_running", None)
    monkeypatch.setenv("DYNO", BACKGROUND)
    return fake


@pytest.fixture
def clock(monkeypatch):
    clock = _Clock()
    monkeypatch.setattr(job_time, "time", clock)
    return clock


@pytest.fixture
def job():
    """Register a job that never asks for a time, and run it the way a worker does."""

    def run(body, task_id="id-1"):
        body.__name__ = "body"  # Celery writes a def line from it
        task = celery_app.task(name=JOB, ignore_result=True)(body)
        try:
            request = {"id": task_id, "is_eager": False, "delivery_info": {}, "ignore_result": True}
            return build_tracer(JOB, task, app=celery_app)(task_id, (), {}, request)
        finally:
            celery_app.tasks.pop(JOB)

    return run


def _kept(redis):
    prefix = f"{job_time.KEY_PREFIX}:"
    return {
        int(key[len(prefix) :]) - 500_000: {f.decode(): int(v) for f, v in row.items()}
        for key, row in redis.hashes.items()
        if key.startswith(prefix)
    }


def test_a_job_that_never_asks_still_gets_its_time(redis, clock, job):
    def body():
        clock.now += 90

    job(body)
    job(body, task_id="id-2")
    assert _kept(redis) == {0: {f"{BACKGROUND}|{JOB}": 180_000}}
    assert redis.ttls[f"{job_time.KEY_PREFIX}:500000"] == 26 * HOUR


def test_a_job_that_fails_is_counted_too(redis, clock, job):
    def body():
        clock.now += 30
        raise ValueError("made up")

    job(body)
    assert _kept(redis) == {0: {f"{BACKGROUND}|{JOB}": 30_000}}


def test_a_job_called_inside_a_job_is_not_counted_twice(redis, clock, job):
    def inner_body():
        clock.now += 40

    inner = celery_app.task(name="tests.inner_3466", ignore_result=True)(inner_body)

    def outer():
        clock.now += 10
        inner.apply()
        clock.now += 10

    try:
        job(outer)
    finally:
        celery_app.tasks.pop("tests.inner_3466", None)
    assert _kept(redis) == {0: {f"{BACKGROUND}|{JOB}": 60_000}}


@pytest.mark.parametrize("dyno", ["", "web.1", "run.4321", "worker-ws.1"])
def test_only_the_job_workers_write(redis, clock, job, monkeypatch, dyno):
    monkeypatch.setenv("DYNO", dyno)
    job(lambda: setattr(clock, "now", clock.now + 5))
    assert _kept(redis) == {}


def test_a_dead_redis_never_reaches_the_job(redis, clock, job):
    redis.fail_all_executes = ConnectionError("down")
    done = []
    job(lambda: done.append(1))
    assert done == [1] and _kept(redis) == {}


@pytest.mark.parametrize(
    ("minutes", "split"),
    [
        (0, {}),
        (20, {0: 20}),
        (30, {0: 20, -1: 10}),
        (145, {0: 20, -1: 60, -2: 60, -3: 5}),
    ],
)
def test_a_job_over_the_hour_is_split_between_the_hours(minutes, split):
    got = job_time.split_by_hour(NOW, minutes * 60)
    assert {h - 500_000: ms / 60_000 for h, ms in got.items()} == split


def _hours(**rows):
    """24 full hours; ``h3`` is three hours before the running one, times in minutes."""
    out = {500_000 - back: {} for back in range(24, 0, -1)}
    for hour, row in rows.items():
        out[500_000 - int(hour[1:])] = {k: round(m * 60_000) for k, m in row.items()}
    return out


def test_the_share_is_work_against_room():
    report = job_time.report(
        _hours(
            h4={f"{BACKGROUND}|a": 5},  # the hour the worker first shows up in: left out
            h3={f"{BACKGROUND}|a": 60, f"{BACKGROUND}|b": 48},
            h1={f"{BACKGROUND}|b": 24, "worker-realtime.2|a": 1},
        )
    )
    background = report["workers"][BACKGROUND]
    assert (background["slots"], background["hours"], background["busy_s"]) == (2, 3, 132 * 60)
    # 108 of 120 minutes, an idle hour, 24 of 120 minutes
    assert list(background["share_by_hour"].values()) == [0.9, 0.0, 0.2]
    assert background["share"] == round(132 / 360, 3)
    assert background["jobs"] == [{"task": "b", "busy_s": 4320.0}, {"task": "a", "busy_s": 3600.0}]
    # One started inside the last hour: seen, and no share claimed for it yet.
    assert report["workers"]["worker-realtime.2"]["share"] is None
    # A job's own seconds are all of them, on every worker.
    assert report["busy_s_by_job"] == {"a": 66 * 60.0, "b": 72 * 60.0}


def test_a_worker_seen_since_the_oldest_hour_keeps_all_its_hours():
    report = job_time.report(_hours(h24={f"{BACKGROUND}|a": 12}))
    background = report["workers"][BACKGROUND]
    assert background["hours"] == 24 and max(background["share_by_hour"].values()) == 0.1


def test_the_running_hour_is_not_read(redis, clock, job):
    job(lambda: setattr(clock, "now", clock.now + 60))
    assert not any(job_time.read_hours(NOW).values())
    read = job_time.read_hours(NOW + HOUR)
    assert read[500_000] == {f"{BACKGROUND}|{JOB}": 60_000} and len(read) == 24


def test_the_slots_are_the_ones_the_workers_start_with():
    procfile = (Path(__file__).resolve().parents[1] / "Procfile").read_text(encoding="utf-8")
    started = {
        name: int(slots)
        for name, slots in re.findall(
            r"^([\w-]+): celery .*? worker .*?--concurrency=(\d+)", procfile, re.MULTILINE
        )
    }
    assert started == job_time.WORKER_SLOTS


SCHEDULE = {
    name: {"task": f"app.tasks.{name}", "schedule": 3600.0} for name in ("tracked", "silent", "new")
}


def _page(report):
    metrics = [{"task": "tracked", "starts_24h": 24, "starts_window_s": 86400, "successes_24h": 24}]
    return build_schedule_adherence(
        SCHEDULE, metrics, {"app.tasks.tracked": "tracked"}, now_epoch=NOW, job_time=report
    )


def test_the_page_gives_a_job_that_never_asks_its_time():
    page = _page(
        job_time.report(
            _hours(h24={f"{BACKGROUND}|app.tasks.silent": 30, f"{BACKGROUND}|app.tasks.tracked": 6})
        )
    )
    assert page["all"]["app.tasks.tracked"]["busy_s"] == 360.0
    unmapped = {row["task"]: row["busy_s"] for row in page["unmapped"]}
    assert unmapped == {"app.tasks.silent": 1800.0, "app.tasks.new": None}
    assert page["worker_time"]["workers"][BACKGROUND]["share_by_hour"]
    # What the total can't speak for is on the page, not in a comment.
    assert page["worker_time"]["scheduled_without_time"] == ["app.tasks.new"]
    assert page["worker_time"]["not_counted"]


def test_the_page_says_when_it_could_not_look(redis):
    redis.fail_all_executes = ConnectionError("down")
    page = _page(job_time.report(job_time.read_hours(NOW)))
    assert page["worker_time"] is None and page["all"]["app.tasks.tracked"]["busy_s"] is None


@pytest.mark.asyncio
async def test_the_address_serves_it(redis, clock, monkeypatch):
    from app.routes import admin_celery

    last_hour = f"{job_time.KEY_PREFIX}:{500_000 - 1}"
    redis.hashes[last_hour] = {f"{BACKGROUND}|app.tasks.sync_sports".encode(): b"60000"}
    monkeypatch.setattr(admin_celery, "_check_admin_secret", lambda *a, **k: None)
    monkeypatch.setattr(redis_state, "get_all_task_metrics", list)
    monkeypatch.setattr(redis_state, "get_task_label_map", dict)
    monkeypatch.setattr(redis_state, "get_all_task_deliveries", dict)
    monkeypatch.setattr(redis_state, "get_matched_emit_delivery", dict)
    monkeypatch.setattr(redis_state, "get_all_lease_declines", dict)
    page = await admin_celery.celery_schedule_adherence(SimpleNamespace(), secret=None)
    assert {r["task"]: r["busy_s"] for r in page["unmapped"]}["app.tasks.sync_sports"] == 60.0
