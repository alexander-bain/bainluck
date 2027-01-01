"""What the admin page says of a job agrees with the job's last run.

Each case runs the real recorder (``_tracked_run``) and the real reader
(``get_all_task_metrics``) over an in-memory stand-in for Redis that forgets keys on time.
The counters it keeps each live a day from their own first run, so a cut-off run from
yesterday used to speak for a job that had failed since.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from itertools import product

import pytest

from app.routes.admin_cockpit import _celery_health_tile
from app.tasks import _tracked_run, redis_state
from app.utils import owner_words as words
from app.utils.admin_dashboard import build_worker_section

START = datetime(2026, 1, 5, 12, 0, tzinfo=timezone.utc)
MINUTE, HOUR = 60, 3600


class Clocked:
    """Redis as the recorders use it. ``now`` is in seconds and moves only when told."""

    def __init__(self):
        self.now, self.data, self.dies = 0.0, {}, {}

    def _live(self, key):
        if self.dies.get(key, float("inf")) <= self.now:
            self.data.pop(key, None)
            self.dies.pop(key, None)
        return self.data.get(key)

    def pipeline(self):
        return self

    def execute(self):
        return []

    def hset(self, key, mapping):
        saved = self._live(key) or {}
        saved.update({k.encode(): str(v).encode() for k, v in mapping.items()})
        self.data[key] = saved

    def hgetall(self, key):
        return dict(self._live(key) or {})

    def hget(self, key, field):
        return (self._live(key) or {}).get(field.encode())

    def expire(self, key, seconds):
        self.dies[key] = self.now + seconds

    def set(self, key, value, ex=None, nx=False):
        if not (nx and self._live(key) is not None):
            self.data[key], self.dies[key] = value, self.now + (ex or float("inf"))

    def incr(self, key):
        self.data[key] = int(self._live(key) or 0) + 1

    def get(self, key):
        return self._live(key)

    def ttl(self, key):
        return -2 if self._live(key) is None else int(self.dies[key] - self.now)

    def lpush(self, key, value):
        self.data[key] = [value, *(self._live(key) or [])]

    def ltrim(self, *_):
        pass

    def lrange(self, key, *_):
        return list(self._live(key) or [])

    def keys(self, _pattern):
        return [key.encode() for key in list(self.data) if self._live(key) is not None]


@pytest.fixture
def redis(monkeypatch):
    client = Clocked()
    monkeypatch.setattr(redis_state, "get_redis_client", lambda *a, **k: client)
    monkeypatch.setattr(
        redis_state,
        "_utc_now_iso",
        lambda: (START + timedelta(seconds=client.now)).isoformat(),
    )
    return client


RETURNS = {
    "good": {"terminal": "complete"},
    "partial": {"terminal": "partial"},
    "unknown": {"phase_ledger": {"terminal": "complete", "health": "unknown"}},
    "failed": {"terminal": "failed"},
}


def run(task, how):
    async def body():
        if how == "thrown":
            raise RuntimeError("made up")
        return RETURNS[how]

    if how == "thrown":
        with pytest.raises(RuntimeError):
            _tracked_run(task, body())
    else:
        _tracked_run(task, body())


def expected(runs):
    """The start of the sentence, from the list of runs alone."""
    since_good = (
        runs[len(runs) - runs[::-1].index("good") :] if "good" in runs else runs
    )
    fails = sum(how in ("failed", "thrown") for how in since_good)
    if runs[-1] == "unknown":
        return "ran last time without showing that its work was done"
    if runs[-1] == "partial":
        return "stopped before it was done"
    if fails == 1:
        return "has failed once"
    cut_off = any(how in ("partial", "unknown") for how in since_good)
    return f"has failed {fails} times " + ("since" if cut_off else "in a row")


TASK = "precompute_calibration_main"
ORDERS = [runs for n in (1, 2, 3) for runs in product([*RETURNS, "thrown"], repeat=n)]


@pytest.mark.parametrize(
    "gap", [MINUTE, 23 * HOUR], ids=["a minute apart", "23 hours apart"]
)
def test_every_order_of_runs_is_told_by_its_last(redis, gap):
    flagged = 0
    for runs in ORDERS:
        redis.data, redis.dies = {}, {}
        for how in runs:
            redis.now += gap
            run(TASK, how)
        told = set()
        for wait in (MINUTE, 2 * HOUR, 20 * HOUR):  # nothing runs, and counters expire
            redis.now += wait
            job = redis_state.get_task_metrics(TASK)
            if job["health"] not in ("degraded", "critical"):
                continue
            said = words.trouble_words(job)
            assert said.startswith(expected(runs)), (runs, wait, said)
            told.add(said)
            flagged += 1
        if runs[-1] in ("failed", "thrown"):
            assert len(told) <= 1, (runs, told)  # time alone never changes the story
        redis.now += 100 * HOUR
    assert flagged > 200


@pytest.mark.parametrize("between", [[], ["good"]])
@pytest.mark.parametrize("gap", [MINUTE, 23 * HOUR])
def test_a_failure_is_not_hidden_behind_an_older_cut_off_run(redis, gap, between):
    for how in ["partial", *between, "failed"]:
        redis.now += gap
        run("calibration_prices", how)
    redis.set("bainluck:heartbeat", datetime.now(timezone.utc).isoformat().encode())
    tile = _celery_health_tile()
    assert tile["plain"] == "Filling in calibration prices has failed once."


def test_jobs_that_last_ran_yesterday_are_not_called_healthy(redis):
    """The records live two days and their counts one, so the rows are still there."""
    for task in ("poll_kalshi", "poll_odds"):
        run(task, "good")

    def verdicts():
        now = datetime.now(timezone.utc)
        at = (now - timedelta(seconds=11)).isoformat().encode()
        redis.set("bainluck:heartbeat", at)
        section = build_worker_section(now)
        return section["overall_health"], _celery_health_tile()["status"]

    assert verdicts() == ("healthy", "green")
    redis.now += 26 * HOUR
    assert [job["health"] for job in redis_state.get_all_task_metrics()] == [
        "no_data"
    ] * 2
    assert verdicts() == ("no_data", "unknown")
    run("poll_odds", "good")
    assert verdicts() == ("healthy", "green")
